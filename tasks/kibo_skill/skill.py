"""
奇波技能调查: casts the kibo skill for the survey tasks of 星临图志, 累计释放<kibo>主动战斗技能 3/10/15/25/50 次 (each
10 survey exp; the survey levels pay 尤尼 and 源脉果, the claim is 调查奖励). Issue #57.

What counts and where it is free (live 12-18):
- A cast counts for the species of the kibo of the member on the field. The kibo skill is the button at (970, 401) of
  the fight HUD (the controller calls that ring its ultimate); it is dim out of a fight in the world.
- In a daily commission stage every member's kibo is charged when the stage starts, and the cast needs no enemy: the
  stage is entered (单人挑战), each member casts once, the door leaves it. Entering and leaving cost nothing, the
  stamina is only spent by 领取结算 of the chest, which never comes. About 3 casts in 30-50 s.

The kibo are put on a preset of their own (KiboSkill.Preset, an empty one by default: squads 1-4 are the player's and
TeamSet's), made active for the casts, and the squad active before is made active again at the end. A kibo can be on
several presets at once, the player's squads keep theirs. The plan is in
tasks/kibo_skill/plan.py.
"""
import time

import numpy as np
from alasio.base.scheduler.task_entry import alasio_task
from alasio.logger import logger

from assets.combat.finish.asset import CHEST_CHECK
from assets.kibo_skill.asset import CODEX_DETAIL_CHECK, KIBO_SLOT_EMPTY
from assets.team.asset import SQUAD_LIST_CHECK
from module.base.button import ClickButton, get_button
from module.base.lang import game_lang
from module.base.server_day import server_day
from module.ocr.ocr import Ocr
from tasks.base.page import MENU_CLOSE, page_codex, page_dungeon_daily, page_menu
from tasks.codex.codex import CARDS_PER_PAGE, KiboCodexUI, card_origin
from tasks.codex.keywords import CodexEntry
from tasks.combat.field import ring_fill
from tasks.combat.team import SIDE_PORTRAITS
from tasks.dungeon.dungeon import Dungeon
from tasks.dungeon.keywords import DailyDungeon
from tasks.freebies.codex import CodexReward
from tasks.kibo_skill.plan import SLOTS, SkillProgress, SkillRecord, choose, goals, parse_counter
from tasks.tool.team import (
    KIBO_CARD_CLOSE, KIBO_CELL_DX, KIBO_CELL_X0, KIBO_CELL_Y, KIBO_ICON_X, KIBO_NEXT, KIBO_PAGE_MAX, LIST_BLANK,
    OCR_KIBO_CELLS, PRESET_X, SLOT_X, SLOT_Y, Card, TeamSet, team_file)

# The kibo skill of the member on the field and the ring of its charge, full when it can be cast
KIBO_SKILL = ClickButton((958, 389, 982, 413), name='KIBO_SKILL')
KIBO_SKILL_RING = ((970, 401), 36)
# The stage the casts are made in: the first daily commission, open to every account that has the dailies
CAST_STAGE = DailyDungeon.find(101)
# Seconds a batch needs at least: its kibo changes and one stage visit
BATCH_MIN = 120
# Seconds to wait for a charged kibo, and for its ring to empty after the tap
CAST_READY_WAIT = 4
CAST_DONE_WAIT = 3
# Squad list: the numbers 01-10 at the left of its rows, the title row of a squad is tapped
OCR_PRESET_ROWS = Ocr((40, 95, 110, 690), name='OCR_PRESET_ROWS')
# Cards of the codex, still once they stopped sliding in
CODEX_CARDS = ClickButton((60, 140, 1220, 580), name='CODEX_CARDS')
# Codex detail page: the label NO.x, 下一等级(a/b), the a/N under the skill task (the first card of 生态记录, one line
# of text or two), the check over AXP of a finished task
OCR_DETAIL_LABEL = Ocr((30, 100, 135, 140), name='OCR_CODEX_DETAIL_LABEL')
OCR_SURVEY_EXP = Ocr((975, 122, 1100, 146), name='OCR_CODEX_SURVEY_EXP')
OCR_SKILL_COUNTER_ONE = Ocr((965, 305, 1060, 325), name='OCR_CODEX_SKILL_COUNTER')
OCR_SKILL_COUNTER_TWO = Ocr((965, 316, 1060, 340), name='OCR_CODEX_SKILL_COUNTER_2')
SKILL_TEXT_TOP = (966, 280, 1100, 287)
SKILL_CHECK_AREA = (864, 292, 906, 318)


def skill_text_two_lines(image):
    """The text of the skill task takes two lines (a long kibo name): it starts higher, its counter is lower"""
    x1, y1, x2, y2 = SKILL_TEXT_TOP
    return int((image[y1:y2, x1:x2].max(axis=2) < 130).sum()) > 60


def skill_task_checked(image):
    """The green check over AXP: the task on the card is done, the 50-cast one once the chain is finished"""
    x1, y1, x2, y2 = SKILL_CHECK_AREA
    area = image[y1:y2, x1:x2].astype(np.int16)
    green = (area[..., 1] - area[..., 0] > 50) & (area[..., 1] - area[..., 2] > 50)
    return int(green.sum()) > 30


def parse_survey_exp(text):
    """'下一等级(10/30)' -> (10, 30), None if unreadable"""
    digits = ''.join(ch if ch.isdigit() else ' ' for ch in str(text).split('(')[-1].split('（')[-1])
    parts = digits.split()
    if len(parts) >= 2:
        return int(parts[0]), int(parts[1])
    return None


def species_by_name():
    """
    Returns:
        dict[str, int]: Name in the game's language -> codex species, names of two cards (苗鸡, the plain one and
            its special one) left out: the kibo list does not tell which one a kibo is
    """
    lang = game_lang()
    names = {}
    for entry in CodexEntry.instances.values():
        name = getattr(entry, lang, '') or ''
        if name:
            names.setdefault(name, []).append(entry.species)
    return {name: species[0] for name, species in names.items() if len(species) == 1}


def resolve_species(text, table):
    """A kibo name of the kibo list: exact, or one wrong character of a name as long"""
    text = (text or '').strip().lstrip('「『[(（')
    # a 星彩 kibo carries the colour before its name (JP 星彩のクロディーメ, live 12-19)
    for prefix in ('星彩の', '星彩'):
        if text.startswith(prefix) and text[len(prefix):] in table:
            text = text[len(prefix):]
    if not text:
        return None
    if text in table:
        return table[text]
    near = [n for n in table if len(n) == len(text) and sum(1 for a, b in zip(text, n) if a != b) <= 1]
    return table[near[0]] if len(near) == 1 else None


class KiboSkill(Dungeon, TeamSet, CodexReward, KiboCodexUI):
    """
    Codex
    """

    def skill_codex_close_detail(self):
        """
        Pages:
            in: page_codex, a detail page or the cards
            out: page_codex, the cards
        """
        for _ in self.loop(skip_first=False, timeout=15):
            if not self.appear(CODEX_DETAIL_CHECK) and self.ui_page_appear(page_codex):
                return True
            if self.appear(CODEX_DETAIL_CHECK):
                self.click_interval(MENU_CLOSE, interval=2)
                continue
        return False

    def skill_codex_open(self, entry):
        """
        Open the detail page of a codex card: the cards page by page to its page, then the card.

        Returns:
            bool: If its detail page shows

        Pages:
            in: any
            out: the detail page of `entry`
        """
        if self.ui_page_appear(page_codex):
            self.skill_codex_close_detail()
        else:
            self.ui_ensure(page_codex)
        # the cards slide in
        self.wait_until_stable(CODEX_CARDS)
        first = self.codex_label(0)
        if first is None or first.order > entry.order:
            # the codex opens on its first page
            self.ui_goto(page_menu)
            self.ui_goto(page_codex)
            self.wait_until_stable(CODEX_CARDS)
            first = self.codex_label(0)
        for _ in range(len(CodexEntry.instances) // CARDS_PER_PAGE + 2):
            if first is None:
                return False
            if entry.order - first.order < CARDS_PER_PAGE:
                break
            if not self.codex_page_next(first):
                return False
            first = self.codex_label(0)
        slot = entry.order - first.order
        if not 0 <= slot < CARDS_PER_PAGE:
            return False
        x, y = card_origin(slot)
        card = ClickButton((x + 20, y + 40, x + 120, y + 140), name=f'CODEX_CARD_{slot}')
        for _ in self.loop(timeout=10):
            if self.appear(CODEX_DETAIL_CHECK):
                shown = CodexEntry.find_label(OCR_DETAIL_LABEL.ocr_single_line(self.device.image))
                if shown is entry:
                    return True
                if shown is not None:
                    logger.warning(f'Codex shows {shown.label}, not {entry.label}')
                    return False
                continue
            self.click_interval(card, interval=3)
        return False

    def skill_codex_read(self, species):
        """
        Returns:
            SkillProgress | None: The skill chain of a species as its detail page shows it, None if unread

        Pages:
            in: any
            out: page_codex, the detail page of the species
        """
        entry = next((e for e in CodexEntry.instances.values() if e.species == species), None)
        if entry is None or not self.skill_codex_open(entry):
            return None
        # the cards of 生态记录 slide in
        self.wait_until_stable(ClickButton((860, 270, 1225, 420), name='CODEX_TASKS'))
        progress = self.skill_detail_read(species)
        if progress is None:
            logger.warning(f'{entry.label} {entry.cn}: skill task not read')
            return None
        logger.attr('KiboSkillCodex', f'{entry.label} {entry.cn}: '
                                      f'{"done" if progress.done else f"{progress.casts}/{progress.tier}"}, '
                                      f'survey {progress.exp}/{progress.need}')
        return progress

    def skill_detail_read(self, species):
        """
        Returns:
            SkillProgress | None: The skill chain on the detail page on screen, None if its counter is unread

        Pages:
            in: a detail page of the codex
        """
        image = self.device.image
        progress = SkillProgress(species=species, read=True)
        exp = parse_survey_exp(OCR_SURVEY_EXP.ocr_single_line(image))
        if exp is not None:
            progress.exp, progress.need = exp
        if skill_task_checked(image):
            progress.done = True
            return progress
        ocr = OCR_SKILL_COUNTER_TWO if skill_text_two_lines(image) else OCR_SKILL_COUNTER_ONE
        counter = parse_counter(ocr.ocr_single_line(image))
        if counter is None:
            return None
        progress.casts, progress.tier = counter
        return progress

    def skill_codex_update(self, record, species_list):
        """Read the detail pages of species, in the order of the codex"""
        order = {e.species: e.order for e in CodexEntry.instances.values()}
        for species in sorted(species_list, key=lambda s: order.get(s, 0)):
            progress = self.skill_codex_read(species)
            if progress is not None:
                record.set(progress)
        record.save()

    """
    Squad
    """

    def skill_preset_rows(self):
        """
        Returns:
            dict[int, int]: Preset number -> y of its title row on the squad list (the rows slide, a list of 10)

        Pages:
            in: 预设编队 open
        """
        rows = {}
        for result in OCR_PRESET_ROWS.detect_and_ocr(self.device.image):
            text = result.ocr_text.strip()
            if len(text) >= 2 and text[:2].isdigit():
                rows[int(text[:2])] = result.center[1]
        return rows

    def skill_preset_select(self, index):
        """
        Show preset `index` of the squad list, scrolled to its row. The big number at the top right is a faint
        watermark under the edit pencil (05 read as 02, 09 as 00) and the name can be renamed: the list is read.

        Returns:
            bool: If its row was tapped

        Pages:
            in: page_team
            out: page_team, preset `index` on show
        """
        if index <= 4:
            return self.team_squad_select(index)
        if not self.team_squad_list_open():
            return False
        for _ in range(5):
            self.device.screenshot()
            rows = self.skill_preset_rows()
            logger.attr('PresetRows', rows)
            if index in rows:
                y = rows[index]
                self.device.click(ClickButton((PRESET_X - 200, y - 8, PRESET_X + 200, y + 8), name=f'PRESET_{index}'))
                self.team_settle(1.0)
                for _ in self.loop(timeout=10):
                    if not self.appear(SQUAD_LIST_CHECK):
                        return True
                    self.click_interval(LIST_BLANK, interval=2)
                return False
            # the rows past the ones read: drag the list up for a higher number, down for a lower one
            if not rows or max(rows) < index:
                self.device.swipe((PRESET_X, 600), (PRESET_X, 150))
            else:
                self.device.swipe((PRESET_X, 150), (PRESET_X, 600))
            # dragged on purpose, out of the record of repeated actions
            self.device.click_record_clear()
            self.team_settle(1.2)
        logger.warning(f'Preset {index} not found on the squad list')
        return False

    def skill_preset_activate(self, index):
        """
        Pages:
            in: page_team
            out: page_team, preset `index` active
        """
        return self.skill_preset_select(index) and self.team_squad_activate()

    def skill_team_members(self):
        """
        A preset with a free slot gets the first characters of 快捷编队 that are not in it (the highest levels come
        first). The casts need no fight, any member does; a card is found by its place and its slot badge, the same
        on every server. A full preset is kept as it is.

        Returns:
            bool: If the three slots hold a member

        Pages:
            in: 快捷编队
        """
        for _ in range(6):
            self.device.screenshot()
            cards = [Card(r, c, '') for r in range(2) for c in range(10) if self.team_cell_has_card(r, c)]
            for card in cards:
                card.slot = self.team_badge_read(card)
            filled = {card.slot for card in cards if card.slot}
            free = [card for card in cards if not card.slot]
            missing = [i for i in range(1, SLOTS + 1) if i not in filled]
            if not missing:
                return True
            if not free:
                return False
            i = missing[0]
            logger.info(f'Slot {i}: the card at ({free[0].row}, {free[0].col}) of 快捷编队')
            self.device.click(ClickButton((SLOT_X[i - 1] - 50, SLOT_Y - 55, SLOT_X[i - 1] + 50, SLOT_Y + 55),
                                          name=f'TEAM_SLOT_{i}'))
            self.team_settle(0.8)
            self.device.click(free[0].button)
            self.team_settle(0.8)
        return False

    def skill_kibo_scan(self):
        """
        Every kibo at hand by species. A kibo can be on several presets at once (live 12-19: 星云伊欧 put on squad 10
        stayed on squad 3), so the kibo of the player's squads are taken too, nothing changes for them.

        Returns:
            dict[int, tuple]: species -> (house, row, col) of a kibo of it

        Pages:
            in: 快捷编队
            out: the kibo list of slot 1
        """
        if not self.team_kibo_open(1):
            return {}
        table = species_by_name()
        found = {}
        self.team_kibo_goto(1)
        house = self.team_kibo_page()
        houses = 0
        while house and houses < KIBO_PAGE_MAX:
            houses += 1
            for r in range(3):
                for c in range(10):
                    species = resolve_species(OCR_KIBO_CELLS[r][c].ocr_single_line(self.device.image), table)
                    if species is not None:
                        found.setdefault(species, (house, r, c))
            # the next house, tapped again while the number on show stays; the last house stays (or goes round to
            # the first). 12-21: team_kibo_flip() took the house on show, the call without it raised TypeError under
            # the restore of the squad, which then stood in 编队's question until GameStuckError
            page = self.team_kibo_flip(KIBO_NEXT, house) if self.team_kibo_arrow(KIBO_NEXT) else house
            house = page if page > house else 0
        logger.info(f'[KiboSkill] {len(found)} species at hand in {houses} houses')
        return found

    def skill_kibo_slot_empty(self, slot):
        """
        Returns:
            bool: If squad slot `slot` has no kibo (the rabbit with a plus beside the member)

        Pages:
            in: 快捷编队, no stats card open
        """
        ix = KIBO_ICON_X[slot - 1]
        return get_button(KIBO_SLOT_EMPTY).match(self.device.image, search=(ix - 45, 125, ix + 45, 235)).match

    def skill_kibo_set(self, slot, spot):
        """
        Put the kibo at `spot` (house, row, col) on squad slot `slot`. A tap on the kibo the slot has takes it off
        (live 12-19, a second batch with the same species left the slots empty): an empty slot after the tap gets the
        tap again.

        Returns:
            bool: If the slot holds a kibo

        Pages:
            in: 快捷编队
        """
        _, row, col = spot
        cell = ClickButton((KIBO_CELL_X0 + col * KIBO_CELL_DX - 35, KIBO_CELL_Y[row] - 55,
                            KIBO_CELL_X0 + col * KIBO_CELL_DX + 35, KIBO_CELL_Y[row] - 5), name=f'TEAM_KIBO_{slot}')
        for _ in range(2):
            if not self.team_kibo_open(slot) or not self.team_kibo_goto(spot[0]):
                return False
            self.device.click(cell)
            self.team_settle(1.2)
            # its stats card covers the other slots until a tap on the scenery
            self.device.click(KIBO_CARD_CLOSE)
            self.team_settle(0.8)
            if not self.skill_kibo_slot_empty(slot):
                logger.info(f'Slot {slot}: kibo of house {spot[0]} ({row}, {col})')
                return True
            logger.info(f'Slot {slot}: the tap took its kibo off, again')
        return False

    def skill_team_open(self, preset):
        """
        Show the preset of the casts and open its editor, remember the squad to make active again.

        Returns:
            bool:

        Pages:
            in: any
            out: 快捷编队 of `preset`
        """
        if not self.team_land() or not self.team_goto():
            return False
        state = team_file(self.config.config_name).load().get('kiboskill') or {}
        if not int(state.get('restore') or 0):
            # The player's squad, 1-4; the casts never start without knowing where to go back to
            restore = self.team_squad_active()
            if not restore:
                logger.warning('The active squad is not one of 1-4, the kibo are not changed')
                return False
            if restore != preset:
                self.team_state_save({'kiboskill': {'restore': restore, 'preset': preset}})
            logger.attr('KiboSkillRestore', restore)
        if not self.skill_preset_select(preset):
            return False
        return self.team_quick_open()

    def skill_team_restore(self):
        """
        Make the squad active before the casts active again.

        Pages:
            in: any
            out: page_main
        """
        state = team_file(self.config.config_name).load().get('kiboskill') or {}
        restore = int(state.get('restore') or 0)
        if not restore:
            return True
        logger.hr('KiboSkill squad back', level=2)
        if not self.team_land() or not self.team_goto():
            return False
        ok = self.skill_preset_activate(restore)
        if ok:
            self.team_state_save({'kiboskill': {}})
            logger.info(f'Squad {restore} active again')
        self.ui_goto_main()
        return ok

    """
    Casts
    """

    def skill_on_field(self, slot):
        """
        Put squad slot `slot` on the field: its portrait at the side is tapped.

        Returns:
            bool: If it is the member on the field

        Pages:
            in: dungeon HUD
        """
        for _ in self.loop(skip_first=False, timeout=6):
            side = self.team_side_slots()
            if None not in side and slot not in side:
                return True
            if slot in side:
                self.click_interval(SIDE_PORTRAITS[side.index(slot)], interval=2)
        return False

    def skill_cast(self):
        """
        Cast the kibo skill of the member on the field once its ring is full.

        Returns:
            bool: If cast

        Pages:
            in: dungeon HUD
        """
        center, radius = KIBO_SKILL_RING
        tapped = False
        for _ in self.loop(skip_first=False, timeout=CAST_READY_WAIT + CAST_DONE_WAIT):
            fill = ring_fill(self.device.image, center, radius)
            if tapped and fill < 0.5:
                return True
            if fill > 0.9:
                self.click_interval(KIBO_SKILL, interval=1.5)
                tapped = True
        return False

    def skill_stage_leave(self):
        """
        Leave the stage without its reward, nothing is spent.

        Pages:
            in: dungeon HUD, or its chest when the fight went on by itself (native auto battle)
            out: the catalog of the stage
        """
        self.device.screenshot()
        if self.appear(CHEST_CHECK) or self.combat_execute_end() is not None:
            # combat_claim is False: 不领取结算
            self.combat_finish()
            return
        self.combat_leave()
        self.combat_defeat_exit()

    def skill_cast_run(self, slots, wanted, deadline):
        """
        Enter the stage, cast with each member whose kibo still wants casts, leave; again until done or the deadline.

        Args:
            slots (dict[int, int]): species -> squad slot of its kibo
            wanted (dict[int, int]): species -> casts wanted
            deadline (float): time.time() to stop at

        Returns:
            dict[int, int]: species -> casts done
        """
        logger.hr('KiboSkill casts', level=2)
        self.ui_ensure(page_dungeon_daily)
        if not self.dungeon_stage_set(CAST_STAGE) or self.dungeon_difficulty_set(CAST_STAGE, 'I') is None:
            return {}
        self.combat_cost = 30
        self.combat_limit = 0
        self.combat_claim = False
        self.combat_reserve = 0
        self.combat_done = 0
        done = {s: 0 for s in wanted}
        stamina = None
        misses = 0
        while any(done[s] < wanted[s] for s in wanted) and time.time() < deadline and misses < 3:
            if not self.combat_prepare():
                break
            if stamina is None:
                stamina = self.combat_resource
            cast = 0
            for species, slot in sorted(slots.items(), key=lambda kv: kv[1]):
                if done.get(species, 0) >= wanted.get(species, 0):
                    continue
                if self.skill_on_field(slot) and self.skill_cast():
                    done[species] += 1
                    cast += 1
            misses = 0 if cast else misses + 1
            logger.attr('KiboSkillCasts', done)
            self.skill_stage_leave()
        self.device.screenshot()
        after = self.stamina_get() if self.is_combat_ready() else None
        logger.attr('KiboSkillStamina', f'{stamina} -> {after}')
        return done

    """
    Run
    """

    def skill_batches(self, record, preset, deadline, day):
        """
        Set up the preset, then batch after batch: choose three species, read the pages of the ones never read, put
        their kibo on the preset, cast until their goals or the deadline.

        Pages:
            in: any
            out: anywhere, the preset of the casts active
        """
        if not self.skill_team_open(preset):
            logger.warning(f'Preset {preset} could not be opened')
            return
        if not self.skill_team_members():
            logger.warning(f'Preset {preset}: members not set')
            self.team_quick_close()
            return
        at_hand = self.skill_kibo_scan()
        if not self.team_confirm() or not self.team_squad_activate():
            logger.warning(f'Preset {preset} could not be made active')
            return

        start = time.time()
        while deadline - time.time() > BATCH_MIN:
            # Read the pages of the chosen ones first, a species never read is assumed at 0/3
            for _ in range(5):
                targets = choose(record, at_hand)
                unread = [p.species for p in targets if not p.read]
                if not unread:
                    break
                self.skill_codex_update(record, unread)
                for species in unread:
                    if not record.get(species).read:
                        # unreadable: not taken again in this run
                        at_hand.pop(species, None)
            if not targets:
                logger.info('No kibo at hand has a skill task left')
                return
            logger.attr('KiboSkillTargets', ', '.join(f'{p.species} {p.casts}/{p.tier}' for p in targets))

            # Their kibo on the preset
            if not self.skill_team_open(preset):
                return
            slots = {}
            for slot, progress in enumerate(targets, 1):
                if self.skill_kibo_set(slot, at_hand[progress.species]):
                    slots[progress.species] = slot
            if not self.team_confirm():
                self.team_quick_close()
                return
            self.ui_goto_main()

            wanted = goals([p for p in targets if p.species in slots])
            logger.attr('KiboSkillWanted', wanted)
            done = self.skill_cast_run(slots, wanted, deadline)
            # Counted by the casts seen, the codex pages agreed on every one (live 12-19)
            for species, count in done.items():
                progress = record.get(species)
                progress.cast(count)
                record.set(progress)
            record.spend(day, time.time() - start)
            start = time.time()
            record.save()
            if not any(done.values()):
                logger.warning('No cast counted, stop')
                return

    @alasio_task('KiboSkill')
    def run(self):
        conf = self.config.KiboSkill
        record = SkillRecord.for_config(self.config.config_name)
        day = server_day()
        spent = record.spent(day)
        budget = int(conf.TimeLimit) * 60 - spent
        start = time.time()
        logger.attr('KiboSkillBudget', f'{max(budget, 0):.0f}s')
        try:
            if budget > BATCH_MIN:
                self.skill_batches(record, int(conf.Preset), start + budget, day)
            logger.attr('KiboSkillClaimed', self.codex_claim())
        finally:
            # the batches counted their own time as they went, the rest (setup, claim, the way back) goes on top
            record.spend(day, max(time.time() - start - (record.spent(day) - spent), 0))
            record.save()
            self.skill_team_restore()
        self.config.task_delay(server_update=True)
