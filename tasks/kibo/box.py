"""
奇波小屋整理 (task KiboBox): the 盘点 of 奇波小屋, what each kibo is worth, and 自动放生 by the player's strategy.

A run counts the kibo of every house, looks through the houses that were not looked through for a week (BoxPages of them
a run, all of them on a full 奇波小屋), locks what is worth keeping and reports the best kibo with house and slot. Slots
that still show the score they had are not read again, so only the first round takes time.

自动放生 is off by default. What may go is decided by tasks/kibo/release.py on the record of the whole 奇波小屋; here
every kibo of the plan is read a second time, the status pills of the 放生 mode are looked at, and the first run with
new settings only lists what would go.
"""
import re

from alasio.base.scheduler.task_entry import alasio_task
from alasio.logger import logger

from tasks.base.page import page_kibo
from tasks.kibo.box_inspector import (
    KIBO_BOX_NEXT, KIBO_BOX_PREV, PET_BOX_LIMIT, PET_BOX_MAX, KiboBoxInspector, box_occupied_slots,
    kibo_slot_has_crown, kibo_slot_has_pill, kibo_slot_is_locked, kibo_slot_release_status,
    kibo_slot_score)
from tasks.kibo.box_record import BoxKibo, BoxRecord
from tasks.kibo.box_rules import BoxReleasePolicy, evaluate_kibo
from tasks.kibo.keywords import KiboSpecies
from tasks.kibo.release import (
    OFF, PREVIEW, ReleasePolicy, needed_families, release_due, release_plan)
from tasks.kibo.value import judge

# A house is looked through once in this many days
INVENTORY_DAYS = 7
# Kibo named in the report
REPORT_COUNT = 20
# Part of the slots taken, %, from which the player is told
NEARLY_FULL = 90


def species_named(text) -> tuple[frozenset, list]:
    """
    Args:
        text (str): Names of kibo, one a line or with commas between them

    Returns:
        tuple[frozenset[int], list[str]]: KiboSpecies ids, and the names that are no kibo
    """
    found, wrong = set(), []
    for name in re.split(r'[\n,，、;；]+', str(text or '')):
        name = name.strip()
        if name:
            species = KiboSpecies.find_or_none(name)
            found.add(species.id) if species is not None else wrong.append(name)
    return frozenset(found), wrong


def policy_of(config) -> ReleasePolicy:
    """The settings of 自动放生"""
    cfg = config.KiboBox
    return ReleasePolicy(
        mode=cfg.ReleaseMode, threshold=cfg.ReleaseThreshold, grade_ceiling=cfg.ReleaseGrade,
        keep_species=species_named(cfg.ReleaseKeepSpecies)[0], keep_count=cfg.ReservePerSpecies,
        per_run=cfg.ReleasePerRun, keep_purple=cfg.KeepPurpleGenes)


def worth_locking(kibo: BoxKibo, context) -> tuple:
    """Why a kibo is locked, () if it is not worth it"""
    record = kibo.kibo_record()
    value = judge(record, context)
    if value.lock:
        return value.reasons
    decision = evaluate_kibo(record, BoxReleasePolicy())
    return decision.reasons if decision.lock else ()


class KiboBox(KiboBoxInspector):
    def box_goto(self, index: int) -> bool:
        """
        Pages:
            in: page_kibo
            out: page_kibo, box `index` if it returns True
        """
        now = self.box_index_still()
        for _ in range(PET_BOX_MAX):
            if now == index:
                return True
            if now is None:
                break
            now = self.box_turn(KIBO_BOX_NEXT if now < index else KIBO_BOX_PREV, now)
        logger.warning(f'KiboBox: box {index} not reached')
        return False

    def box_read(self, house: int, row: int, col: int) -> BoxKibo:
        """
        Read a kibo of the box on screen.

        Pages:
            in: page_kibo, box `house`
        """
        score = kibo_slot_score(self.device.image, row, col)
        return BoxKibo.of_record(self.box_inspect_slot(row, col), house=house, row=row, col=col, score=score)

    def box_house_look(self, house: int, record: BoxRecord, auto_lock: bool):
        """
        Look through the box on screen: kibo that were read before are known by the score of their slot.

        Returns:
            bool: If the box was `house` all the time, else nothing is recorded

        Pages:
            in: page_kibo, box `house`
        """
        image = self.device.image
        out, read = [], 0
        context = record.context()
        for row, col in box_occupied_slots(image):
            score = kibo_slot_score(image, row, col)
            locked = kibo_slot_is_locked(image, row, col)
            kibo = record.at(house, row, col)
            shown = kibo is None or not score or kibo.score != score or bool(kibo.unread)
            if shown:
                kibo = self.box_read(house, row, col)
                read += 1
                if 'panel' in kibo.unread and not self.box_is(house):
                    return False
            else:
                # Who carries it is asked again before a release
                kibo.locked, kibo.used, kibo.working = locked, False, False
            if auto_lock and not kibo.locked and worth_locking(kibo, context):
                if not shown:
                    # Known from an earlier run: the lock is of the kibo on the panel, so it is read first
                    kibo = self.box_read(house, row, col)
                reasons = worth_locking(kibo, context)
                if reasons and not kibo.locked and 'panel' not in kibo.unread:
                    kibo.locked = self.box_lock_current()
                    logger.info(f'KiboBox: lock {kibo.name} at {row + 1}-{col + 1}: {kibo.locked}, {reasons}')
            out.append(kibo)
        if not self.box_is(house):
            return False
        record.house_set(house, out)
        logger.info(f'KiboBox box {house}: {len(out)} kibo, {read} read')
        return True

    def box_is(self, house: int) -> bool:
        """If the box on screen is `house`, a warning if not"""
        now = self.box_index_still()
        if now != house:
            logger.warning(f'KiboBox: box {now} is on screen, not {house}, what was read of it is not kept')
        return now == house

    def box_inventory(self, record: BoxRecord, fill: dict, houses: int, auto_lock: bool):
        """
        Look through the houses that are due, at most `houses` of them, the longest ago first.

        Pages:
            in: page_kibo
            out: page_kibo
        """
        record.keep_houses(fill)
        for house in sorted(record.due(list(fill), INVENTORY_DAYS)[:houses]):
            if not fill[house]:
                record.house_set(house, [])
            elif self.box_goto(house):
                self.box_house_look(house, record, auto_lock)
            # A run that is cut short continues with the next house
            record.save()
        record.judge(keep=self.config.KiboBox.ReservePerSpecies)
        record.save()

    def box_report(self, record: BoxRecord, fill: dict):
        left = len(record.due(list(fill), INVENTORY_DAYS))
        logger.hr('奇波盘点', level=2)
        logger.attr('KiboBoxValue', record.verdict_counts())
        if left:
            logger.info(f'还有 {left} 个小屋没有盘点，之后的运行继续')
        for kibo in record.best(REPORT_COUNT):
            logger.info(kibo.text())
        self.config.KiboBoxValuable.set(record.valuable())

    def box_pills(self) -> dict | None:
        """
        The status pills of the box on screen, only the 放生 mode shows them; nothing is selected.

        Returns:
            dict[tuple[int, int], str] | None: (row, col) -> pill for the slots with one, None if the mode did not open

        Pages:
            in: page_kibo
            out: page_kibo
        """
        try:
            if not self.box_release_open():
                return None
            image = self.device.image
            return {(row, col): kibo_slot_release_status(image, row, col) or '?' for row, col in
                    box_occupied_slots(image) if kibo_slot_has_pill(image, row, col)}
        finally:
            self.box_release_close()

    def box_confirm_reads(self, house: int, kibo: list, record: BoxRecord) -> bool:
        """
        Look at the kibo of a plan again: the pills of their house, and the panel of the ones read once.

        Returns:
            bool: If the house was reached and its pills were seen

        Pages:
            in: page_kibo
            out: page_kibo, box `house`
        """
        if not self.box_goto(house):
            return False
        pills = self.box_pills()
        if pills is None:
            return False
        read = []
        for old in kibo:
            pill = pills.get((old.row, old.col), '')
            new = self.box_read(house, old.row, old.col)
            new.locked = new.locked or kibo_slot_is_locked(self.device.image, old.row, old.col)
            new.crown = new.crown or kibo_slot_has_crown(self.device.image, old.row, old.col)
            new.rare = new.rare or pill == '特殊'
            new.used = pill in ('出战中', '编队中', '骑乘中')
            new.working = bool(pill) and not new.used
            new.reads = old.reads + 1 if old.same_read(new) else 1
            read.append(new)
        if not self.box_is(house):
            return False
        for new in read:
            record.replace(new)
        return True

    def box_strategy(self, record: BoxRecord, fill: dict) -> int:
        """
        自动放生 by the player's strategy, nothing without it.

        Returns:
            int: Kibo released

        Pages:
            in: page_kibo
            out: page_kibo
        """
        cfg = self.config.KiboBox
        if cfg.AutoRelease:
            # The switch of the versions before the strategy: nobody's old "on" releases by rules he never saw
            cfg.AutoRelease = False
            if cfg.ReleaseMode == OFF:
                cfg.ReleaseMode = PREVIEW
            logger.warning('自动放生已改为策略：旧的开关是开着的，现在改成「只预览」。'
                           '在你选择「快满时放生」或「每次都放生」之前，APC 不会放生任何奇波')
        policy = policy_of(self.config)
        if policy.mode == OFF:
            # Switched on again later, the first run lists again
            if cfg.ReleasePreviewed:
                cfg.ReleasePreviewed = ''
            return 0
        preview = policy.mode == PREVIEW or cfg.ReleasePreviewed != policy.key()
        occupied, capacity = sum(fill.values()), len(fill) * PET_BOX_LIMIT
        if not preview and not release_due(policy, occupied, capacity):
            logger.info(f'自动放生：{occupied}/{capacity}，未到 {policy.threshold}%，不放生')
            return 0
        unseen = [house for house, count in fill.items() if count and not record.times.get(house)]
        if unseen:
            logger.info(f'自动放生：还有 {len(unseen)} 个小屋没有盘点，盘点完再决定')
            return 0
        wrong = species_named(cfg.ReleaseKeepSpecies)[1]
        if wrong:
            logger.warning(f'自动放生：保留的种类里有认不出的名字 {wrong}，请改正，这次不放生')
            return 0

        families = needed_families(self.config)
        if families is None:
            logger.warning('自动放生：没有奇波规划，不知道哪些种类还要用，请先运行奇波规划')
            return 0
        checked = set()
        first = release_plan(record.kibo, policy, families, reads=1)
        for house in sorted({k.house for k in first.go}):
            if self.box_confirm_reads(house, [k for k in first.go if k.house == house], record):
                checked |= {k.slot for k in first.go if k.house == house}
        record.judge(keep=policy.keep_count)
        record.save()
        plan = release_plan(record.kibo, policy, families, only=checked)

        logger.hr('自动放生预览' if preview else '自动放生', level=2)
        logger.attr('KiboReleaseStay', plan.stay_counts())
        for kibo in plan.go:
            logger.info(f'{"会放生" if preview else "放生"}：{kibo.full_text()}')
        logger.info(f'共 {len(plan.go)} 只')
        if preview:
            if policy.mode != PREVIEW:
                logger.warning('放生设置改动后的第一次运行只列出名单，没有放生；下次运行按此策略放生')
                cfg.ReleasePreviewed = policy.key()
            return 0
        return self.box_release_plan(plan.go, record)

    def box_release_plan(self, kibo: list, record: BoxRecord) -> int:
        """
        Pages:
            in: page_kibo
            out: page_kibo
        """
        total = 0
        rules = BoxReleasePolicy(min_purple_genes=1 if self.config.KiboBox.KeepPurpleGenes else 0)
        for house in sorted({k.house for k in kibo}):
            if not self.box_goto(house):
                continue
            rows = [k for k in kibo if k.house == house]
            total += self.box_safe_release([(k.row, k.col, k.kibo_record()) for k in rows], policy=rules, dry_run=False)
            left = set(box_occupied_slots(self.device.image))
            gone = [k for k in rows if (k.row, k.col) not in left]
            for k in gone:
                logger.info(f'已放生：{k.full_text()}')
            record.released(house, gone)
            record.save()
        return total

    @alasio_task('KiboBox')
    def run(self):
        cfg = self.config.KiboBox
        self.ui_ensure(page_kibo)
        fill = self.box_fill_scan()
        occupied, capacity = sum(fill.values()), len(fill) * PET_BOX_LIMIT
        self.config.KiboBoxFill.set(occupied, capacity)
        full = capacity > 0 and occupied >= capacity
        if full:
            logger.warning(f'奇波小屋已满 ({occupied}/{capacity})：星结与孵化会停下，请整理')
        elif capacity > 0 and occupied * 100 >= NEARLY_FULL * capacity:
            logger.warning(f'奇波小屋快满了 ({occupied}/{capacity})')

        record = BoxRecord.for_config(self.config)
        self.box_inventory(record, fill, houses=len(fill) if full else cfg.BoxPages, auto_lock=cfg.AutoLockPrecious)
        self.box_report(record, fill)
        released = self.box_strategy(record, fill)
        if released:
            self.config.KiboBoxFill.set(occupied - released, capacity)
        self.ui_goto_main()
        self.config.task_delay(server_update=True)
