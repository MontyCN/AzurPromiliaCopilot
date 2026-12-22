"""
KiboGrow (奇波养成执行): grows the battle kibo KiboPlanner names, on the device, within the plan and the reserves.

Order for each kibo of the active squad (the plan's combat goals), all on 奇波喂食 opened from 角色 like Grow's
TeamKibo, and on 奇波小屋 for 因子突变:
1. 进化 to the next stage on the way to the plan's final species, when the level allows and the item is there.
2. 源脉 (星魂) up to the plan's stage, a press only while 尤尼 stays above the reserve after the most the stage's
   node can take; 前往升级 (the kibo level) or a press the game refuses (源脉果, 回响 short) ends it.
3. 因子果实 of a planned or recommended factor the kibo does not hold as good, into a free slot.
4. 因子突变 charges, while the plan's target factor is missing and up to the run's budget.
Levels are Grow's (TeamKibo), 潜能训练 is never done (it releases its partner kibo).

Follows Grow (tasks/grow/grow.py): one state loop per screen, the plan decides in tasks/kibo_grow/plan.py.
"""
import re

import numpy as np

from alasio.base.scheduler.task_entry import alasio_task
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.page.asset import MENU_BACK
from assets.base.popup.asset import POPUP_CONFIRM
from assets.grow.character.asset import DETAIL_TAB_ON
from assets.grow.kibo.asset import FEED_BUTTON, FEED_CHECK, KIBO_CHECK, KIBO_DETAIL, TEAM_CHECK
from assets.grow.kibo.asset import FEED_CONFIRM, FRUIT_CHECK
from assets.kibo_grow.asset import (
    EVOLVE_CHECK, FACTOR_DETAIL, FACTOR_FRUIT, FACTOR_NEW, ITEM_TIP, MUTATION_APPLY, MUTATION_BUTTON, MUTATION_KEEP,
    MUTATION_REPLACE, MUTATION_RESULT, VEIN_BREAK, VEIN_INFUSE, VEIN_LEVEL, VEIN_STAGE, VEIN_TAB_ON)
from module.base.button import ClickButton
from module.base.words import has_any_word, variants
from module.config.config_file import ConfigFile
from module.ocr.ocr import Digit, DigitCounter, Ocr
from tasks.base.page import page_kibo
from tasks.grow.character import POPUP_BLANK
from tasks.grow.kibo import KIBO_SPRITE, OCR_FEED_LEVEL, GrowKibo
from tasks.kibo_planner.model import kibo_plan_load
from tasks.planner.model import UNI

from .plan import (
    FACTOR_SLOTS, GrowLog, GrowTarget, MutationStop, VeinBudget, dna_by_name, factor_fruit_wanted, fruit_dna,
    mutation_keep, evolve_items as evolve_items_of, evolve_next,
    grow_targets, species_by_name,
    target_of, vein_cost, vein_target, vein_track, vein_unlock_level)

# 奇波喂食: name and score of the kibo, its evolution badge on the portrait
OCR_FEED_NAME = Ocr((898, 104, 1030, 136), name='OCR_FEED_NAME')
OCR_FEED_SCORE = Digit((942, 142, 1002, 164), name='OCR_FEED_SCORE')
EVOLVE_BADGE = ClickButton((1212, 158, 1246, 194), name='EVOLVE_BADGE')
# 奇波喂食: the factor chips under the radar open 因子详情, every factor in 2 columns. The popup moves with its rows
# (title y 248 / 349 / 436 for 4 / 3 / 2 rows), each row's names 52 + 101 * row below the title. The chips themselves
# show 3 rows and the 星识 notice of a capped kibo covers the third, so the popup is what is read.
FACTOR_LIST = ClickButton((790, 532, 1000, 558), name='FACTOR_LIST')
FACTOR_DETAIL_CLOSE = ClickButton((960, 190, 1060, 250), name='FACTOR_DETAIL_CLOSE')
FACTOR_COLUMNS = (230, 465)
# 奇波喂食 fruits: the cards of 因子果实 below their label, 2 per row
FACTOR_CARD_X = (40, 315)
FACTOR_CARD_PITCH = 125
# Tabs of 奇波喂食
FRUIT_TAB = ClickButton((460, 18, 640, 48), name='FRUIT_TAB')
VEIN_TAB = ClickButton((640, 18, 830, 48), name='VEIN_TAB')
# 源脉: the stage (蜕变阶段 1/5), the attack it shows (each press raises it), the first material
OCR_VEIN_STAGE = DigitCounter((1022, 79, 1052, 96), name='OCR_VEIN_STAGE')
OCR_VEIN_ATK = Digit((1000, 414, 1080, 440), name='OCR_VEIN_ATK')
VEIN_MATERIALS = tuple(ClickButton((x - 30, 552, x + 30, 592), name=f'VEIN_MATERIAL_{i}')
                       for i, x in enumerate((1012, 1045, 979, 1078, 946)))
# 源脉: the panel of what the next press gives (stats of a 注能, skills of a 源脉蜕变)
VEIN_PANEL = (790, 405, 1240, 545)
# Item tip: 拥有数量 and its title (尤尼)
OCR_TIP_COUNT = Digit((164, 207, 320, 229), name='OCR_TIP_COUNT')
OCR_TIP_NAME = Ocr((524, 212, 760, 246), name='OCR_TIP_NAME')
TIP_CLOSE = ClickButton((1138, 186, 1174, 222), name='TIP_CLOSE')
# 编队 of a kibo: its box, "05奇波小屋5号"
OCR_TEAM_BOX = Ocr((190, 520, 340, 552), name='OCR_TEAM_BOX')
# 奇波小屋: the box (05奇波小屋), its arrows, the selected kibo's name and 因子突变 charges (x2)
OCR_BOX_INDEX = Ocr((62, 652, 190, 686), name='OCR_BOX_INDEX')
BOX_PREV = ClickButton((22, 340, 62, 384), name='BOX_PREV')
BOX_NEXT = ClickButton((708, 340, 748, 384), name='BOX_NEXT')
OCR_BOX_NAME = Ocr((840, 102, 1010, 128), name='OCR_BOX_NAME')
OCR_MUTATION_CHARGES = Digit((898, 657, 930, 680), name='OCR_MUTATION_CHARGES')
# Box grid 6 x 5, the score under each kibo
BOX_COLUMNS = tuple(125 + round(104.4 * i) for i in range(6))
BOX_ROWS = tuple(154 + round(110.75 * i) for i in range(5))
BOX_SCORES = tuple(Digit((x - 12, y - 11, x + 38, y + 11), name='OCR_BOX_SCORE') for y in BOX_ROWS for x in BOX_COLUMNS)
# 因子突变 result: the factor it added; a full kibo's roll: the old factor above, the new one below
OCR_MUTATION_FACTOR = Ocr((452, 364, 870, 394), name='OCR_MUTATION_FACTOR')
OCR_MUTATION_OLD = Ocr((445, 248, 700, 276), name='OCR_MUTATION_OLD')
OCR_MUTATION_NEW = Ocr((445, 428, 700, 456), name='OCR_MUTATION_NEW')
# The text of a 提示 dialog, read only once the dialog is there, to confirm only the dialog expected
OCR_POPUP_TEXT = Ocr((300, 338, 980, 374), name='OCR_POPUP_TEXT')


def cjk(text):
    """Text of a label without the icons OCR reads around it: CJK, the kana of a JP name and the dot of 好胜·优良."""
    for dot in '.・-—一':
        if dot != '一':
            text = (text or '').replace(dot, '·')
    return ''.join(c for c in (text or '') if '一' <= c <= '鿿' or '぀' <= c <= 'ヿ' or c == '·')


def panel_changed(before, after, pixels=100):
    """
    If two crops of the same panel differ: more than `pixels` pixels changed strongly. Live 12-18: a 注能 changing
    the stats' digits 271, a 源脉蜕变 489, the glow of the same panel 20, a still one 0.
    """
    if before is None or after is None or before.shape != after.shape:
        return False
    diff = np.abs(before.astype(np.int16) - after.astype(np.int16)).max(axis=2)
    return int((diff > 60).sum()) > pixels


def leading_number(text):
    found = re.match(r'\D*(\d+)', text or '')
    return int(found.group(1)) if found else 0


class KiboGrow(GrowKibo):
    """
    Pages:
        in: Any
        out: page_kibo or page_character
    """

    plan = None

    @property
    def record(self):
        return ConfigFile(self.config, 'kibo_grow')

    """
    Reading 奇波喂食
    """

    def feed_kibo_read(self):
        """
        Returns:
            tuple[KiboSpecies | None, int, int]: The kibo (species by its name), level, score

        Pages:
            in: 奇波喂食
        """
        last, stable = None, Timer(0.6, count=2).start()
        species, level, score = None, 0, 0
        for _ in self.loop(timeout=8):
            species, level, score = now = self.feed_kibo_parse()
            if now != last:
                last = now
                stable.reset()
                continue
            if species is not None and stable.reached():
                break
        logger.attr('Kibo', f'{species.cn if species else None} Lv{level} score {score}')
        return species, level, score

    def feed_kibo_parse(self):
        """
        Returns:
            tuple[KiboSpecies | None, int, int]: The kibo on the current screenshot, level, score
        """
        image = self.device.image
        species = species_by_name(cjk(OCR_FEED_NAME.ocr_single_line(image)))
        return species, OCR_FEED_LEVEL.ocr_single_line(image), OCR_FEED_SCORE.ocr_single_line(image)

    def factors_parse(self):
        """
        Returns:
            list[KiboDna]: The factors of 因子详情 on the current screenshot
        """
        titles = self.match_multi(FACTOR_DETAIL, search=None)
        if not titles:
            return []
        title = (titles[0].area[1] + titles[0].area[3]) // 2
        image = self.device.image
        out = []
        for row in range(4):
            y = title + 52 + 101 * row
            if y > 660:
                break
            for x in FACTOR_COLUMNS:
                ocr = Ocr((x, y - 11, x + 192, y + 11), name='OCR_FACTOR_NAME')
                dna = dna_by_name(cjk(ocr.ocr_single_line(image)))
                if dna is not None and dna not in out:
                    out.append(dna)
        return out

    def factors_read(self):
        """
        Factors of the kibo, from 因子详情.

        Returns:
            list[KiboDna]:

        Pages:
            in: 奇波喂食, tab 果实
            out: 奇波喂食, tab 果实
        """
        factors = []
        for _ in self.loop(timeout=15):
            if self.appear(FACTOR_DETAIL):
                factors = self.factors_parse()
                break
            if self.appear(FEED_CHECK):
                self.click_interval(FACTOR_LIST, interval=3)
        for _ in self.loop(timeout=15):
            if not self.appear(FACTOR_DETAIL):
                break
            self.click_interval(FACTOR_DETAIL_CLOSE, interval=2)
        logger.attr('Factors', [d.cn for d in factors])
        return factors

    def screen_settle(self, seconds=1.0):
        """Screenshots until `seconds` passed, after a swipe or a page flip whose end shows nothing to wait for."""
        timer = Timer(seconds, count=2).start()
        for _ in self.loop(timeout=seconds + 5):
            if timer.reached():
                break

    def kibo_enter(self, row):
        """
        Open 奇波喂食 of the kibo of a team member through 编队, reading on the way the box it lives in.

        Returns:
            int: Box number of the kibo (05 of 05奇波小屋5号), 0 if not read

        Pages:
            in: Any
            out: 奇波喂食 of that kibo
        """
        logger.info(f'Kibo of character {row}')
        self.character_enter()
        self.character_select(row)
        box = 0
        # The box label fades in with 编队; without it after a while the kibo is still grown, only not mutated
        box_wait = Timer(3, count=5)
        for _ in self.loop(timeout=30):
            if self.appear(FEED_CHECK):
                break
            if self.appear(TEAM_CHECK):
                if not box:
                    box = leading_number(OCR_TEAM_BOX.ocr_single_line(self.device.image))
                    box_wait.start()
                if (box or box_wait.reached()) and self.is_kibo_detail():
                    if self.get_interval_timer(KIBO_DETAIL, interval=3).reached():
                        self.device.click(KIBO_DETAIL)
                        self.interval_reset(KIBO_DETAIL, interval=3)
                continue
            if self.appear(DETAIL_TAB_ON):
                if self.get_interval_timer(KIBO_SPRITE, interval=3).reached():
                    self.device.click(KIBO_SPRITE)
                    self.interval_reset(KIBO_SPRITE, interval=3)
                continue
        self.wait_until_stable(FEED_BUTTON)
        logger.attr('KiboBox', box)
        return box

    def tab_set(self, vein):
        """
        Pages:
            in: 奇波喂食
            out: 奇波喂食, tab 源脉 if vein else 果实
        """
        for _ in self.loop(timeout=15):
            if vein and self.appear(VEIN_TAB_ON) and self.appear(VEIN_STAGE):
                break
            if not vein and self.appear(FEED_CHECK) and not self.appear(VEIN_TAB_ON) and self.appear(FEED_BUTTON):
                break
            if self.appear(FEED_CHECK):
                self.click_interval(VEIN_TAB if vein else FRUIT_TAB, interval=3)

    """
    Evolution
    """

    def evolve(self, target: GrowTarget, species, level, log: GrowLog):
        """
        Evolve the kibo one stage on the way to the plan's final species, again while the next one is allowed.

        Returns:
            KiboSpecies: The species after

        Pages:
            in: 奇波喂食, tab 果实
            out: 奇波喂食, tab 果实
        """
        for _ in range(3):
            nxt = evolve_next(species, target, level)
            if nxt is None:
                return species
            logger.hr(f'Evolve {species.cn} -> {nxt.cn}', level=3)
            if species.evo_items and not self.items_owned(species):
                log.add(f'进化 {species.cn}->{nxt.cn}: 缺 {species.evo_items}')
                return species
            confirmed = False
            timeout = Timer(20).start()
            for _ in self.loop(timeout=60):
                if self.appear(EVOLVE_CHECK):
                    if self.appear_then_click(POPUP_CONFIRM, interval=3):
                        confirmed = True
                        timeout.reset()
                    continue
                if self.appear(FEED_CHECK) and self.appear(FEED_BUTTON):
                    if confirmed:
                        now, level, _ = self.feed_kibo_read()
                        if now is not None and now.id != species.id:
                            break
                        continue
                    if self.click_interval(EVOLVE_BADGE, interval=4):
                        continue
                if timeout.reached():
                    logger.warning('Evolution did not start')
                    return species
                if confirmed and self.click_interval(POPUP_BLANK, interval=3):
                    # Evolution show and its result, closed by taps below
                    continue
            log.add(f'进化 {species.cn} -> {now.cn} (Lv{level}, 消耗 {species.evo_items or "无"})')
            logger.info(f'Evolved {species.cn} -> {now.cn}')
            self.team_record_rename(species.cn, now.cn)
            species = now
        return species

    def items_owned(self, species):
        """
        If the stock KiboPlanner last read (the bag, BagBox / Planner) holds the items of an evolution: 499xxx
        are bought in 闪亮奇珍, an evolution without them is not tried.
        """
        stock = self.plan.stock if self.plan is not None else {}
        for key, count in evolve_items_of(species).items():
            if stock.get(key, 0) < count:
                logger.info(f'Evolution item {key} {stock.get(key, 0)}/{count}')
                return False
        return True

    def team_record_rename(self, old, new):
        """TeamSet's record of the squads names the kibo: an evolved kibo keeps its place under its new name."""
        file = ConfigFile(self.config, 'team')
        data = file.load()
        changed = False
        for squad in (data.get('kibo') or {}).values():
            for name, kibo in list((squad or {}).items()):
                if kibo == old:
                    squad[name] = new
                    changed = True
        if changed:
            file.save(data)

    """
    源脉 (星魂)
    """

    def tip_count(self, button, name):
        """
        Owned count of the material behind `button`, from its item tip, if the tip is `name`.

        Returns:
            int | None:
        """
        count = None
        opened = False
        # A tap between two icons opens nothing
        for _ in self.loop(timeout=4):
            if self.appear(ITEM_TIP):
                image = self.device.image
                if not opened:
                    opened = True
                    title = cjk(OCR_TIP_NAME.ocr_single_line(image))
                    if title in variants(name):
                        count = OCR_TIP_COUNT.ocr_single_line(image)
                self.click_interval(TIP_CLOSE, interval=2)
                continue
            if opened:
                break
            self.click_interval(button, interval=3)
        return count

    def uni_read(self):
        """
        尤尼 owned, from the tip of the 尤尼 among the materials of 源脉.

        Pages:
            in: 奇波喂食, tab 源脉, a node to press
        """
        for button in VEIN_MATERIALS:
            count = self.tip_count(button, '尤尼')
            if count:
                logger.attr('Uni', count)
                return count
        return 0

    def vein_panel(self):
        x1, y1, x2, y2 = VEIN_PANEL
        return self.device.image[y1:y2, x1:x2].copy()

    def vein_state(self):
        """
        Returns:
            tuple[int, str, int]: stage, button ('infuse', 'break', 'level', '' none), attack shown
        """
        image = self.device.image
        stage, _, total = OCR_VEIN_STAGE.ocr_single_line(image)
        if self.appear(VEIN_INFUSE):
            button = 'infuse'
        elif self.appear(VEIN_BREAK):
            button = 'break'
        elif self.appear(VEIN_LEVEL):
            button = 'level'
        else:
            button = ''
        return stage, button, OCR_VEIN_ATK.ocr_single_line(image)

    def vein_stable(self):
        last, stable = None, Timer(0.6, count=2).start()
        state = (0, '', 0)
        for _ in self.loop(timeout=8):
            state = self.vein_state()
            if state != last:
                last = state
                stable.reset()
                continue
            if state[0] and stable.reached():
                break
        return state

    def vein_grow(self, target: GrowTarget, species, log: GrowLog):
        """
        Press 注能 / 源脉蜕变 up to the plan's stage while 尤尼 stays above the reserve.

        Returns:
            int: Presses done

        Pages:
            in: 奇波喂食
            out: 奇波喂食, tab 源脉
        """
        track = vein_track(species)
        stop_stage, stop_break = vein_target(track, target.starsoul)
        if not stop_stage:
            return 0
        self.tab_set(vein=True)
        stage, button, atk = self.vein_stable()
        logger.attr('Vein', f'stage {stage}/{STAGES_TEXT} {button}, plan stage {stop_stage} break {stop_break}')
        if button not in ('infuse', 'break'):
            need = vein_unlock_level(track, stage + 1)
            log.add(f'源脉 阶段{stage}: ' + (f'需奇波等级 {need}' if button == 'level' else '无可注能'))
            return 0
        # 尤尼 from the tip of the material (a 注能 node shows it; the skills of a 源脉蜕变 cover the materials),
        # else the stock Planner read last
        uni = self.uni_read() if button == 'infuse' else 0
        if not uni and self.plan is not None:
            uni = int(self.plan.stock.get(UNI, 0))
            logger.attr('Uni', f'{uni} (planner stock)')
        budget = VeinBudget(uni=uni, reserve=self.config.KiboGrow.UniReserve)
        done = 0
        for _ in range(30):
            if stage > stop_stage or (stage == stop_stage and button == 'break' and not stop_break):
                logger.info('源脉 at the plan')
                break
            if button not in ('infuse', 'break'):
                if button == 'level':
                    log.add(f'源脉 阶段{stage}: 需奇波等级 {vein_unlock_level(track, stage + 1)}')
                break
            cost = vein_cost(track, stage)
            if not budget.allows(cost):
                log.add(f'源脉 停在阶段{stage}: 尤尼 {budget.uni - budget.spent} 留 {budget.reserve}')
                break
            what = '注能' if button == 'infuse' else '源脉蜕变'
            before = self.vein_panel()
            self.device.click(VEIN_INFUSE if button == 'infuse' else VEIN_BREAK)
            # A press taken changes the panel (the stats a node adds, the skills of a stage, the next stage); one
            # the game refuses (源脉果, 回响 short) leaves it and shows a toast above
            changed = False
            for _ in self.loop(timeout=6):
                if panel_changed(before, self.vein_panel()):
                    changed = True
                    break
            if not changed:
                log.add(f'源脉 阶段{stage} {what} 未生效 (源脉果 / 回响 不足)')
                break
            self.screen_settle(1.5)
            budget.pay(cost)
            done += 1
            log.add(f'源脉 阶段{stage} {what} (尤尼至多 {cost})')
            stage, button, atk = self.vein_stable()
        return done

    """
    因子突变 on 奇波小屋
    """

    def box_index(self):
        return leading_number(OCR_BOX_INDEX.ocr_single_line(self.device.image))

    def box_goto(self, box):
        """
        Pages:
            in: page_kibo
            out: page_kibo, box `box` on show
        """
        # up to 80 boxes (1.1), 2 s a turn
        for _ in self.loop(timeout=200):
            now = self.box_index()
            if now == box:
                break
            if not now:
                continue
            self.click_interval(BOX_NEXT if now < box else BOX_PREV, interval=2)
        self.screen_settle()

    def box_select(self, species, score):
        """
        Select the kibo of `score` (its score under the sprite) in the box on show and check its name.

        Returns:
            bool: If selected
        """
        image = self.device.image
        for index, ocr in enumerate(BOX_SCORES):
            if ocr.ocr_single_line(image) != score:
                continue
            x, y = BOX_COLUMNS[index % 6], BOX_ROWS[index // 6] - 40
            button = ClickButton((x - 30, y - 30, x + 30, y + 30), name=f'BOX_CELL_{index}')
            for _ in self.loop(timeout=10):
                if species_by_name(cjk(OCR_BOX_NAME.ocr_single_line(self.device.image))) == species:
                    return True
                self.click_interval(button, interval=2)
        logger.warning(f'No kibo of score {score} in the box')
        return False

    def popup_confirm_if(self, *words):
        """
        Confirm the 提示 dialog on screen only if its text has one of `words`, else cancel it.

        Returns:
            bool: If confirmed
        """
        text = OCR_POPUP_TEXT.ocr_single_line(self.device.image)
        if has_any_word(text, *words):
            return self.handle_popup_confirm(interval=3)
        logger.warning(f'Unexpected dialog: {text}')
        self.handle_popup_cancel(interval=3)
        return False

    def mutation_roll(self, target: GrowTarget):
        """
        One 因子突变 of the selected kibo. A kibo with a free slot gets a factor; a full one is offered a new factor in
        place of an old one, taken only if mutation_keep() says so (保持 keeps the old one, after a 提示).

        Returns:
            tuple[KiboDna | None, KiboDna | None] | None: (factor gone, factor come); (None, new) for an added factor,
                (old, None) for a roll that kept the old factor; None if no result showed

        Pages:
            in: page_kibo, the kibo selected
            out: page_kibo
        """
        result, choice = None, None
        for _ in self.loop(timeout=40):
            if self.appear(MUTATION_REPLACE):
                if choice is None:
                    image = self.device.image
                    old = dna_by_name(cjk(OCR_MUTATION_OLD.ocr_single_line(image)))
                    new = dna_by_name(cjk(OCR_MUTATION_NEW.ocr_single_line(image)))
                    choice = 'apply' if mutation_keep(old, new, target) else 'keep'
                    result = (old, new) if choice == 'apply' else (old, None)
                    logger.info(f'Mutation {old.cn if old else "?"} -> {new.cn if new else "?"}: {choice}')
                self.appear_then_click(MUTATION_APPLY if choice == 'apply' else MUTATION_KEEP, interval=3)
                continue
            if self.appear(POPUP_CONFIRM):
                # 保持: 放弃后新的因子将消失，您确认要放弃突变吗?
                self.popup_confirm_if('突变')
                continue
            if self.appear(MUTATION_RESULT):
                if result is None:
                    result = (None, dna_by_name(cjk(OCR_MUTATION_FACTOR.ocr_single_line(self.device.image))))
                self.click_interval(POPUP_BLANK, interval=2)
                continue
            if self.appear(KIBO_CHECK):
                # The button is gone with the last charge
                if result is not None:
                    break
                self.appear_then_click(MUTATION_BUTTON, interval=4)
        return result

    def mutate(self, target: GrowTarget, species, factors, log: GrowLog):
        """
        Roll the kibo's 因子突变 charges under the stop rule.

        Pages:
            in: page_kibo, the kibo selected
            out: page_kibo
        """
        stop = MutationStop(budget=self.config.KiboGrow.MutationBudget)
        owned = list(factors)
        for _ in range(stop.budget + 1):
            self.device.screenshot()
            charges = OCR_MUTATION_CHARGES.ocr_single_line(self.device.image) if self.appear(MUTATION_BUTTON) else 0
            if not stop.next_roll(charges, owned, target):
                logger.info(f'Mutation stops: {stop.reason}')
                break
            rolled = self.mutation_roll(target)
            if rolled is None:
                logger.warning('Mutation stops: the result of the roll did not show')
                break
            gone, come = rolled
            stop.used += 1
            if gone is None:
                log.add(f'因子突变 新增 {come.cn if come else "?"} (突变次数 {charges} -> {charges - 1})')
            elif come is None:
                log.add(f'因子突变 {gone.cn} 保持 (新因子更差, 突变次数 {charges} -> {charges - 1})')
            else:
                log.add(f'因子突变 {gone.cn} -> {come.cn} (突变次数 {charges} -> {charges - 1})')
            if gone is not None and come is not None and gone in owned:
                owned.remove(gone)
            if come is not None:
                owned.append(come)
                if come.id in target.target_dna:
                    log.add(f'因子突变 命中目标因子 {come.cn}')
        return owned

    """
    因子果实
    """

    def factor_cards(self):
        """
        The 因子果实 cards on the fruits of 奇波喂食.

        Returns:
            list[tuple[KiboDna, ClickButton]]: The factor each card gives and where to tap it
        """
        labels = self.match_multi(FACTOR_FRUIT, search=None)
        if not labels:
            return []
        top = labels[0].area[3] + 18
        image = self.device.image
        out = []
        for row in range(3):
            y0 = top + FACTOR_CARD_PITCH * row
            if y0 + 100 > 700:
                break
            for x0 in FACTOR_CARD_X:
                lines = [Ocr((x0 + 12, y0 + y, x0 + 185, y0 + y + 19), name='OCR_FACTOR_CARD').ocr_single_line(image)
                         for y in (39, 57)]
                dna = fruit_dna(''.join(lines).replace(' ', ''))
                if dna is not None:
                    out.append((dna, ClickButton((x0 + 20, y0 + 20, x0 + 200, y0 + 90), name=f'FACTOR_CARD_{dna.id}')))
        logger.attr('FactorFruits', [d.cn for d, _ in out])
        return out

    def fruit_panel_open(self):
        for _ in self.loop(timeout=20):
            if self.appear(FRUIT_CHECK):
                break
            if self.appear(FEED_CHECK) and self.appear_then_click(FEED_BUTTON, interval=3):
                continue
        self.wait_until_stable(FEED_CONFIRM)

    def factor_fruit_feed(self, target: GrowTarget, factors, log: GrowLog):
        """
        Feed the 因子果实 the plan wants, one at a time, each into a free slot.

        Returns:
            list[KiboDna]: Factors after

        Pages:
            in: 奇波喂食, tab 果实
            out: 奇波喂食, tab 果实
        """
        owned = list(factors)
        for _ in range(FACTOR_SLOTS):
            if len(owned) >= FACTOR_SLOTS:
                break
            self.fruit_panel_open()
            pick = next(((dna, button) for dna, button in self.factor_cards()
                         if factor_fruit_wanted(dna, owned, target)), None)
            if pick is None:
                self.fruit_close()
                break
            dna, button = pick
            logger.info(f'Feed 因子果实 {dna.cn}')
            fed = False
            self.device.click(button)
            self.screen_settle(1.5)
            for _ in self.loop(timeout=30):
                if self.appear(FACTOR_NEW):
                    fed = True
                    self.click_interval(POPUP_BLANK, interval=2)
                    continue
                if self.appear(FRUIT_CHECK):
                    if fed:
                        continue
                    self.appear_then_click(FEED_CONFIRM, interval=3)
                    continue
                if self.appear(POPUP_CONFIRM):
                    self.popup_confirm_if('因子', '喂食')
                    continue
                if self.appear(FEED_CHECK) and self.appear(FEED_BUTTON):
                    break
            if not fed:
                log.add(f'因子果实 {dna.cn} 未喂上')
                break
            owned.append(dna)
            log.add(f'因子果实 +{dna.cn} (消耗 1 个)')
        return owned

    def fruit_close(self):
        for _ in self.loop(timeout=15):
            if self.appear(FEED_CHECK) and self.appear(FEED_BUTTON):
                break
            if self.appear(FRUIT_CHECK):
                self.appear_then_click(MENU_BACK, interval=3)

    """
    The task
    """

    def grow_one(self, row, targets):
        box = self.kibo_enter(row)
        species, level, score = self.feed_kibo_read()
        target = target_of(targets, species)
        if target is None:
            logger.info(f'{species.cn if species else "?"} is not in the plan, not grown')
            return None
        log = GrowLog(kibo=f'{target.goal.owner}:{species.cn}')
        logger.hr(f'{target.goal.owner}: {species.cn} Lv{level} -> {target.final.cn}', level=2)
        factors = self.factors_read()
        if self.config.KiboGrow.FactorFruit:
            factors = self.factor_fruit_feed(target, factors, log)
        if self.config.KiboGrow.Vein:
            self.vein_grow(target, species, log)
            self.tab_set(vein=False)
        # Last of this page: a training partner must be of the same form, an evolved kibo has lost the common ones of
        # its first form for good. 源脉 and factors are the same before and after
        if self.config.KiboGrow.Evolve:
            species = self.evolve(target, species, level, log)
        else:
            nxt = evolve_next(species, target, level)
            if nxt is not None:
                log.add(f'可进化 {species.cn} -> {nxt.cn}，未开启进化（先练完潜能再进化）')
        if self.config.KiboGrow.Mutation and box:
            _, _, score = self.feed_kibo_read()
            self.ui_ensure(page_kibo)
            self.box_goto(box)
            if self.box_select(species, score):
                self.mutate(target, species, factors, log)
        for line in log.actions:
            logger.info(f'[{log.kibo}] {line}')
        return log

    @alasio_task('KiboGrow')
    def run(self):
        plan = self.plan = kibo_plan_load(self.config)
        targets = grow_targets(plan)
        logger.attr('GrowTargets', [f'{t.goal.owner}:{t.name}->{t.final.cn}' for t in targets])
        logs = []
        if targets:
            self.character_enter()
            rows = self.roster_team_rows()
            for row in rows:
                log = self.grow_one(row, targets)
                if log is not None:
                    logs.append(log)
            self.kibo_leave()
        self.record.save({'kibo': {log.kibo: log.actions for log in logs}})
        self.config.task_delay(server_update=True)


STAGES_TEXT = 5
