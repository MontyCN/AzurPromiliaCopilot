import cv2
import numpy as np
from alasio.base.timer import Timer
from alasio.ext.cache import cached_property
from alasio.logger import logger

from assets.base.page.asset import MENU_CLOSE
from assets.base.popup.asset import (
    ADVENTURE_MAP_CHECK,
    APPEARANCE_CHECK,
    GET_REWARD,
    GUIDE_BUBBLE_NEXT,
    GUIDE_CARD_CHECK,
    GUIDE_CARD_CLOSE,
    GUIDE_SPOT,
    IME_CHECK,
    ITEM_DETAIL_CLOSE,
    KIBO_EXCHANGE_CHECK,
    KIBO_EXCHANGE_CLOSE,
    POPUP_CANCEL,
    POPUP_CLOSE,
    POPUP_CONFIRM,
    PREMIUM_FURNITURE_CHECK,
    TEAM_LEAVE_CHECK,
    TRADE_ERROR_CHECK,
)
from assets.explore.asset import EXPLORE_PANEL_CHECK, MG_DRAWER_HEADER_JP
from assets.freebies.asset import SIGNIN_CHECK
from assets.kiboduel.asset import (
    DUEL_FORFEIT_CHECK, DUEL_FORFEIT_CONFIRM, DUEL_GUIDE_DRAG, DUEL_GUIDE_NEXT, DUEL_GUIDE_REPLACE, DUEL_PAUSE)
from assets.map.control.asset import MOUNT_ROULETTE_CHECK, SNACK_BAG_CHECK, SNACK_BAG_CLOSE
from assets.story.asset import (
    STORY_AUTO, STORY_HIDE, STORY_REMIND_OFF, STORY_SKIP, STORY_SKIP_QUESTION, STORY_SUMMARY_CHECK)
from module.base.base import ModuleBase
from module.base.button import ClickButton, get_button
from module.base.lang import game_lang
from module.base.words import has_any_word, has_word, new_kanji
from module.ocr.ocr import Ocr

# Sign-in page 来自星海的礼赠: x centres of the day tiles 01..07
SIGNIN_TILE_X = (347, 444, 541, 639, 736, 833, 931)
# The X of 星愿家私
PREMIUM_SHOP_CLOSE = ClickButton((1220, 20, 1255, 55), name='PREMIUM_SHOP_CLOSE')
# 剧情梗概, the synopsis card of a chapter: where its button 跳过剧情 is looked for, and its label
OCR_STORY_SUMMARY = Ocr((560, 440, 1280, 690), name='OCR_STORY_SUMMARY')
# The right arrow of a guide card, dimmed on its last page
GUIDE_CARD_NEXT = ClickButton((1105, 295, 1155, 340), name='GUIDE_CARD_NEXT')
STORY_SUMMARY_SKIP = '跳过剧情'
# 返回 of the page that shows a new 外观, left of 前往更换
APPEARANCE_BACK = ClickButton((800, 638, 994, 668), name='APPEARANCE_BACK')
# Full-screen overlays with "点击空白处继续" / "点击空白处关闭" at bottom-center (e.g. 普罗米利亚奇波乘骑天赋)
OCR_CLICK_BLANK = Ocr((540, 650, 740, 712), name='OCR_CLICK_BLANK')
CLICK_BLANK_CONTINUE = ClickButton((560, 660, 720, 700), name='CLICK_BLANK_CONTINUE')
# JP: 任意の場所をタップして閉じる (the abyss relic overlay), …して続ける
# CN 点击任意处关闭: the abyss 星沙颂痕 buff card when 深渊 opens (12-21: production stuck on it every 7 min)
CLICK_BLANK_TOKENS = (
    '点击空白处继续', '点击空白处关闭', '点击任意处关闭', '点击任意处继续', 'タップして閉', 'タップして続',
)
# Wild Kibo Egg obtained full-screen starburst splash (live-calibrated 2026-12-06: '获得!' + '稀有的恩赞奇波蛋',
# no '点击空白处继续' text, dismissed by tapping blank area)
OCR_EGG_OBTAINED_TITLE = Ocr((570, 110, 720, 180), name='OCR_EGG_OBTAINED_TITLE')
OCR_EGG_OBTAINED_NAME = Ocr((460, 495, 820, 548), name='OCR_EGG_OBTAINED_NAME')
# Open-world minigame intro drawer (live-calibrated 2026-12-06 on 奇波好伙伴 & 2026-12-08 on 坐骑挑战:
# right translucent panel with '奖励条件'/'30s内收集...', bottom '开始', and white X at (1213, 13, 1263, 60))
OCR_MINIGAME_REWARD = Ocr((760, 262, 955, 322), name='OCR_MINIGAME_REWARD')
OCR_MINIGAME_START = Ocr((920, 636, 1095, 698), name='OCR_MINIGAME_START')
MINIGAME_START_BUTTON = ClickButton((945, 645, 1065, 690), name='MINIGAME_START_BUTTON')
MINIGAME_INTRO_CLOSE = ClickButton((1218, 18, 1258, 56), name='MINIGAME_INTRO_CLOSE')
_MINIGAME_FORBIDDEN_TOKENS = ('秘虹晶', '购买', '抽取', '放生', '解散', '删除', '移出编队', '星结卡', '体力',
                              '購入', '課金', 'お別れ', '解散', '削除', 'ステラカード', 'スタミナ')
_MINIGAME_HEADER_TOKENS = ('奖励条件', '奖动条', '奖励条', '挑战条件', '达成条件', '挑战目标', '報酬条件')


def read_minigame_reward_header(img) -> str:
    """The text of the drawer header, read where the language of the game puts it."""
    text = OCR_MINIGAME_REWARD.ocr_single_line(img).replace(' ', '')
    # JP: the description above the header is longer, 報酬条件 sits lower than the box reads: a template tells it
    if not is_minigame_reward_header(text) and game_lang() == 'jp' and get_button(MG_DRAWER_HEADER_JP).match(img):
        return '報酬条件'
    return text


def is_minigame_reward_header(text: str) -> bool:
    """True when `OCR_MINIGAME_REWARD` matches the challenge preview drawer header (incl. OCR `奖动条30s内收`)."""
    clean = str(text or '').replace(' ', '')
    if not clean or any(bad in clean for bad in _MINIGAME_FORBIDDEN_TOKENS):
        return False
    if any(tok in clean for tok in _MINIGAME_HEADER_TOKENS):  # cn-only: holds 報酬条件
        return True
    # 奖动条30s内收: the CN header read together with the line below it, the JP one has an area of its own
    return ('s内' in clean.lower() or '秒内' in clean) and any(ch.isdigit() for ch in clean)  # cn-only: see above


def is_minigame_start_label(text: str) -> bool:
    """True when `OCR_MINIGAME_START` reads the bottom-right challenge start pill (`开始` / `开启挑战`)."""
    clean = str(text or '').replace(' ', '')
    if not clean or len(clean) > 10 or any(bad in clean for bad in _MINIGAME_FORBIDDEN_TOKENS):
        return False
    return any(tok in clean for tok in ('开始', '开启', '挑战', '開始', '挑戦'))  # cn-only: 開始 / 挑戦 are the JP ones


# 冒险地图 (bigmap exploration detail overlay) & 山谷/城邦秘藏 reward modal:
# Top-left 冒险地图 badge (ADVENTURE_MAP_CHECK) toggles back to page_bigmap; 山谷/城邦秘藏 has a white X at top-right
OCR_EXPLORE_SECRET = Ocr((790, 38, 950, 84), name='OCR_EXPLORE_SECRET')
ADVENTURE_MAP_EXIT = ClickButton((48, 22, 165, 58), name='ADVENTURE_MAP_EXIT')
EXPLORE_SECRET_CLOSE = ClickButton((1222, 24, 1254, 56), name='EXPLORE_SECRET_CLOSE')
# 奇波解谜网格 overlay (opened by long-pressing KIBO_PUZZLE_BUTTON): dimmed screen with
# '点击直接释放奇波解谜技能' at top-center and no top-right X; closes via outside margin tap or BACK
OCR_PUZZLE_GRID = Ocr((500, 88, 780, 130), name='OCR_PUZZLE_GRID')
PUZZLE_GRID_CLOSE = ClickButton((1100, 160, 1180, 220), name='PUZZLE_GRID_CLOSE')
# 奇波解谜网格 -> 编辑网格 editor screen ('EXCHANGE' / '从左侧列表内选择奇波替换'): closes via top-right circular X
PUZZLE_GRID_EDITOR_CLOSE = ClickButton((1224, 6, 1264, 46), name='PUZZLE_GRID_EDITOR_CLOSE')
# 坐骑轮盘 overlay (opened by long-pressing MOUNT_BUTTON): empty upper-right scenery away from all HUD icons
MOUNT_ROULETTE_DISMISS = ClickButton((880, 160, 960, 220), name='MOUNT_ROULETTE_DISMISS')

# Forced guides that are answered, by a word of their bubble (guide_words of the client): the four steps of the mount
# roulette, the duelist to select and to let go on the duel map, the snack bag, the explored share of the map.
# The guides of the other pages stay for the player, a touch they ask for may spend something.
GUIDE_SPOT_WORDS = ('坐骑轮盘', '进行骑乘', '这位对决者', '坐骑零食袋', '区域探索度')
# From the star of a bubble to the button it points at, the ring of the smallest one (the mount button) is 35 px
GUIDE_SPOT_REACH = 57
# Mean brightness of a frame, no more than this under a guide (40 and 50 seen, a bright day in the world 110 to 150)
GUIDE_SPOT_DIMMED = 90


def guide_spot(image, star):
    """
    A forced guide dims the screen but for one button. A white bubble says what to do with it, and the star
    (GUIDE_SPOT) sits on the side of the bubble that faces the button.

    Args:
        image (np.ndarray):
        star (tuple[int, int, int, int]): Area of the star

    Returns:
        tuple[tuple, tuple] | None: Area of the bubble, area to touch; None if no bubble hangs on the star
    """
    x, y = (star[0] + star[2]) // 2, (star[1] + star[3]) // 2
    left, top = max(x - 420, 0), max(y - 160, 0)
    white = (image[top:y + 160, left:x + 420].min(axis=2) > 200).astype(np.uint8)
    count, _, stats, _ = cv2.connectedComponentsWithStats(white, connectivity=4)
    best = None
    for x1, y1, width, height, size in stats[1:count].tolist():
        if width < 120 or not 45 <= height <= 200 or size < width * height * 0.6:
            continue
        area = (left + x1, top + y1, left + x1 + width, top + y1 + height)
        # Distance of the star to the four sides, and where the button is from there
        sides = [
            (abs(x - area[0]), area[1] <= y <= area[3], (-1, 0)),
            (abs(x - area[2]), area[1] <= y <= area[3], (1, 0)),
            (abs(y - area[1]), area[0] <= x <= area[2], (0, -1)),
            (abs(y - area[3]), area[0] <= x <= area[2], (0, 1)),
        ]
        near = [(distance, way) for distance, beside, way in sides if beside and distance <= 24]
        if near and (best is None or min(near)[0] < best[0]):
            best = (*min(near), area)
    if best is None:
        return None
    _, (dx, dy), area = best
    tx, ty = x + dx * GUIDE_SPOT_REACH, y + dy * GUIDE_SPOT_REACH
    if not (8 <= tx < 1272 and 8 <= ty < 712):
        return None
    return area, (tx - 6, ty - 6, tx + 6, ty + 6)


class PopupHandler(ModuleBase):
    def handle_reward(self, interval=2):
        """
        The "获得" popup that lists obtained items, closed by clicking the blank area below

        Returns:
            bool: If clicked
        """
        if self.appear_then_click(GET_REWARD, interval=interval):
            return True
        return self.handle_appearance(interval=interval)

    def handle_appearance(self, interval=2):
        """
        The full page of a new 外观 (skin, weapon, headwear) a reward gave, with 返回 and 前往更换 (12-14, 12-15 and
        12-16 04:0x: Freebies waited on it after 新露的赠礼 until GameStuckError). 返回, what she wears stays.

        Returns:
            bool: If clicked
        """
        if self.appear(APPEARANCE_CHECK) and self.click_interval(APPEARANCE_BACK, interval=interval):
            logger.info('New appearance on show, back')
            return True
        return False

    def handle_item_detail(self, interval=2):
        """
        The info card of an item over a list of rewards, opened by a tap that came late (12-22: the second tap on the
        chest of a stage reached 尤尼 of its 打开宝箱)

        Returns:
            bool: If closed
        """
        if self.appear_then_click(ITEM_DETAIL_CLOSE, interval=interval):
            logger.info('Info card of an item open, close it')
            return True
        return False

    def handle_ime(self, interval=2):
        """
        The input box of Android (a number field of the game, its keyboard) left open over the game, e.g. by a run
        stopped while it typed (production 2026-12-04 06:34, the furnace): BACK closes it, the game keeps what its
        field had.

        Returns:
            bool: If closed
        """
        if self.appear(IME_CHECK, interval=interval):
            logger.info('The input box of Android is open, close it')
            self.device.key_back()
            return True
        return False

    def handle_premium_shop(self, interval=2):
        """
        星愿家私, the furniture shop of the homestead (an icon next to the home level in the homestead scene),
        sells for premium currency only. APC never buys there: if it ever opens, close it at once.

        Returns:
            bool: If closed
        """
        # its X is drawn darker than MENU_CLOSE, tapped where it is (seen live)
        if self.appear(PREMIUM_FURNITURE_CHECK, interval=interval):
            logger.warning('The premium furniture shop 星愿家私 is open, close it')
            self.device.click(PREMIUM_SHOP_CLOSE)
            return True
        return False

    def handle_popup_confirm(self, interval=2):
        """
        The confirm dialog 提示 with 取消 and 确认, click 确认.
        Call it where a task expects the dialog, e.g. leaving a dungeon.

        Returns:
            bool: If clicked
        """
        if self.appear_then_click(POPUP_CONFIRM, interval=interval):
            return True
        return False

    def handle_team_leave(self, interval=2):
        """
        编队 left with a preset on show that is not the active one asks 当前队伍预设尚未启用，您要直接退出吗？: 确认
        leaves and the active preset stays, nothing of the teams changes. 12-21: KiboSkill left 编队 from its preset
        10, the way to page_main waited under the question until GameStuckError, three times.

        Returns:
            bool: If clicked
        """
        if self.appear(TEAM_LEAVE_CHECK) and self.appear_then_click(POPUP_CONFIRM, interval=interval):
            logger.info('Leave 编队, the active preset stays')
            return True
        return False

    def handle_trade_error(self, interval=2):
        """
        提示 交易站操作错误, a message without buttons: the trading post refused a tap (12-22 00:51: the second of two
        镜铁工艺特级委托 cards submitted right after the first, its card not yet refreshed). Its X closes it, nothing
        was traded.

        Returns:
            bool: If closed
        """
        if self.appear(TRADE_ERROR_CHECK) and self.appear_then_click(POPUP_CLOSE, interval=interval):
            logger.warning('The trading post refused the tap (交易站操作错误), close the message')
            return True
        return False

    def handle_popup_cancel(self, interval=2):
        """
        The confirm dialog 提示 with 取消 and 确认, click 取消

        Returns:
            bool: If clicked
        """
        if self.appear_then_click(POPUP_CANCEL, interval=interval):
            return True
        return False

    def signin_ready_tile(self):
        """
        The day tile of the sign-in page that can be claimed today.
        Its number sits on a bright tile and is brown, (235, 228, 221) on average;
        tiles of later days have greenish numbers, (200, 212, 207); claimed tiles are grey, (100, 106, 101).

        Returns:
            ClickButton | None:
        """
        for day, x in enumerate(SIGNIN_TILE_X, start=1):
            r, g, b = self.image_color((x - 14, 550, x + 14, 571))
            if r > 215 and r > g:
                return ClickButton((x - 25, 585, x + 25, 625), name=f'SIGNIN_DAY_{day}')
        return None

    @cached_property
    def signin_settle_timer(self):
        # The highlight of today's tile shows up after the entry animation
        return Timer(1.5, count=3)

    def handle_signin(self):
        """
        The sign-in page 来自星海的礼赠, opened from the events page or by itself
        on the first login after the daily reset. Claim today's tile, then close it.

        Returns:
            bool: If handled
        """
        if not self.appear(SIGNIN_CHECK):
            self.signin_settle_timer.clear()
            return False

        tile = self.signin_ready_tile()
        if tile is not None:
            timer = self.get_interval_timer(tile, interval=3)
            if timer.reached():
                logger.info(f'Sign-in claim {tile}')
                self.device.click(tile)
                timer.reset()
            # Wait for the tile to turn grey
            self.signin_settle_timer.reset()
            return True

        if not self.signin_settle_timer.started():
            self.signin_settle_timer.start()
        if not self.signin_settle_timer.reached():
            return True
        # Nothing to claim, or claimed
        if self.appear_then_click(MENU_CLOSE, interval=3):
            return True
        return False

    """
    Story skip (extras): any task may run into a story dialogue, a narration or a cutscene
    """

    @cached_property
    def story_skip_timer(self):
        # Runs for a moment after SKIP, the time a chapter needs to show its 剧情梗概
        return Timer(5)

    @cached_property
    def story_summary_timer(self):
        # Between two reads of the synopsis card
        return Timer(1)

    def handle_story_skip(self, interval=2):
        """
        Skip story dialogues, narrations and cutscenes:
        - SKIP at the top right, with AUTO next to it or the hide-UI eye at the top left
        - the dialog 提示 that SKIP may open, "普罗米利亚之上，旅途还将继续，是否确认跳过本段剧情？":
          tick 本次登录不再提示 (SKIP then skips at once until the next login) and confirm.
          No other dialog is confirmed here.
        - 剧情梗概, the synopsis a chapter shows instead: its button 跳过剧情

        Returns:
            bool: If clicked
        """
        if self.appear(STORY_SKIP_QUESTION):
            # Tick first, confirm once the tick shows. Without the row, confirm right away.
            if self.appear(STORY_REMIND_OFF):
                if self.appear_then_click(STORY_REMIND_OFF, interval=interval):
                    logger.info('Story skip: no more asking in this login')
                    return True
                return False
            if self.appear_then_click(POPUP_CONFIRM, interval=interval):
                logger.info('Story skip: confirm')
                return True
            return False
        if self.appear(STORY_SKIP) and (self.appear(STORY_AUTO) or self.appear(STORY_HIDE)):
            if self.appear_then_click(STORY_SKIP, interval=interval):
                logger.info('Story skip')
                self.story_skip_timer.reset()
                return True
            return False
        # Chapters with a synopsis (isSkip=2 in the story table, 575 of 3209 stories) answer SKIP with
        # 剧情梗概 and the buttons 继续观看 / 跳过剧情, its button found by its label. The card is told by
        # its title whenever it shows (live 12-04: it came up after the 5 s following SKIP, behind the first
        # load of the OCR model, and stayed an unknown page), by the moment after SKIP too
        if (self.appear(STORY_SUMMARY_CHECK) or not self.story_skip_timer.reached()) \
                and self.story_summary_timer.reached():
            self.story_summary_timer.reset()
            for result in OCR_STORY_SUMMARY.matched_ocr(self.device.image, STORY_SUMMARY_SKIP):
                logger.info('Story skip: 剧情梗概')
                self.device.click(result.button)
                self.story_skip_timer.reset()
                # A chapter skipped is progress: a scene of several chapters repeats SKIP and 跳过剧情 (live 12-04,
                # 到达领主宅 took four, GameTooManyClickError between the two buttons); the callers' timeouts end
                # a skip that does not take
                self.device.click_record_remove(STORY_SKIP)
                self.device.click_record_remove(result.button)
                return True
        return False

    """
    Guide cards (extras): the rules of a mini-game an area shows when she passes by it (滚地飞犰, live 12-04 on a walk
    through 迷迹森林), the first time 耕作模式 opens
    """

    def handle_guide_card(self, interval=1):
        """
        A guide card is paged with its right arrow until 关闭 shows on its last page, as its hint asks
        (请点击左右箭头翻页，阅读完成后即可关闭).

        Returns:
            bool: If clicked
        """
        if not self.appear(GUIDE_CARD_CHECK):
            return False
        if self.appear_then_click(GUIDE_CARD_CLOSE, interval=interval):
            logger.info('Guide card: close')
            return True
        if self.click_interval(GUIDE_CARD_NEXT, interval=interval):
            logger.info('Guide card: next page')
            return True
        return False

    def handle_guide_bubble(self, interval=1):
        """
        The guide of a page on its first visit: speech bubbles one after another, each with an arrow in its
        corner once its text is written. The page is drawn beneath them and matches, a tap only turns the bubble.

        Returns:
            bool: If clicked
        """
        if self.appear_then_click(GUIDE_BUBBLE_NEXT, interval=interval):
            logger.info('Guide bubble: next')
            return True
        return False

    @cached_property
    def guide_spot_timer(self):
        return Timer(1)

    def handle_guide_spot(self, interval=2.5):
        """
        The forced guide of a first visit: the screen is dimmed, the game takes nothing but the touch its bubble asks
        for (12-22 a new player: 长按打开坐骑轮盘 at the first mount of a walk, GameStuckError; 请取消选择这位对决者 on
        the duel map, GameTooManyClickError).

        Returns:
            bool: If touched
        """
        if not self.guide_spot_timer.reached():
            return False
        self.guide_spot_timer.reset()
        image = self.device.image
        # The search over the whole frame takes 50 ms, only a dimmed screen is worth it
        if image is None or float(image[::16, ::16].mean()) > GUIDE_SPOT_DIMMED or not self.appear(GUIDE_SPOT):
            return False
        for star in self.match_multi(GUIDE_SPOT, search=None):
            spot = guide_spot(image, star.area)
            if spot is None:
                continue
            bubble, target = spot
            text = ''.join(row.ocr_text for row in Ocr(bubble, name='OCR_GUIDE_SPOT').detect_and_ocr(image))
            text = text.replace(' ', '')
            if not has_any_word(text, *GUIDE_SPOT_WORDS):
                logger.warning(f'A guide of the game waits for the player: {text}')
                return False
            button = ClickButton(target, name='GUIDE_SPOT_TARGET')
            if not self.interval_is_reached(button, interval=interval):
                return False
            logger.info(f'Guide of the first visit: {text}')
            if has_word(text, '长按'):
                self.device.long_click(button)
            else:
                self.device.click(button)
            self.interval_reset(button, interval=interval)
            return True
        return False

    """
    Kibo duel left running (extras): KiboDuel only takes part, a duel found running is given up
    """

    def handle_duel_leftover(self, interval=3):
        """
        A kibo duel still running when a task starts: pause it and give it up, the result page DUEL DEFEAT is
        then left through the page graph. Only the dialog 是否放弃对决？ is confirmed.

        Returns:
            bool: If clicked
        """
        if self.appear(DUEL_FORFEIT_CHECK):
            if self.appear_then_click(DUEL_FORFEIT_CONFIRM, interval=interval):
                logger.info('Kibo duel left running: give it up')
                return True
            return False
        # A duel lesson held by its guide takes no pause: left to KiboDuel, which plays it
        if self.appear(DUEL_GUIDE_DRAG) or self.appear(DUEL_GUIDE_NEXT) or self.appear(DUEL_GUIDE_REPLACE):
            return False
        if self.appear_then_click(DUEL_PAUSE, interval=interval):
            return True
        return False

    @cached_property
    def click_blank_timer(self):
        return Timer(1.8)

    def handle_click_blank(self, interval=2):
        """
        Dismiss full-screen reward/egg/license overlays and open-world minigame intro drawers that have no
        standard page_menu/GET_REWARD template:
        1. Bottom-center '点击空白处继续' / '点击空白处关闭' overlays (e.g. mount saddle license).
        2. Wild Kibo Egg obtained splash ('获得!' at top-center + '...奇波蛋' pill at bottom-center).
        3. Open-world minigame intro drawer ('奖励条件' + '开始', closed via top-right white X).

        Returns:
            bool: If clicked
        """
        if not self.click_blank_timer.reached():
            return False
        self.click_blank_timer.reset()
        img = self.device.image
        if img is not None and getattr(img, 'ndim', 0) == 3 and int(img.max()) < 40:
            return False
        text = OCR_CLICK_BLANK.ocr_single_line(img).replace(' ', '')
        if any(tok in text for tok in CLICK_BLANK_TOKENS):
            if self.click_interval(CLICK_BLANK_CONTINUE, interval=interval):
                logger.info(f'Dismiss click-blank overlay: {text}')
                return True
        # Wild Kibo Egg splash & open-world minigame drawer never occur during pre-world Login
        if self.__class__.__name__ == 'Login':
            return False
        # Skip sub-OCRs on dark loading screens (where the right minigame Start pill & top egg starburst are dark)
        if img is not None and getattr(img, 'ndim', 0) == 3 and img.shape[0] >= 700 and img.shape[1] >= 1080:
            egg_mocked = 'ocr_single_line' in OCR_EGG_OBTAINED_TITLE.__dict__
            mg_mocked = 'ocr_single_line' in OCR_MINIGAME_REWARD.__dict__
            top_patch = img[110:180, 570:720]
            btn_patch = img[642:695, 940:1070]
            # The name of the egg on its white pill: a pale starburst leaves the title patch calm (12-22 火花雀蛋 std
            # 17.7, Gather waited under it until GameStuckError)
            pill = img[508:532, 540:740]
            can_check_egg = egg_mocked or (int(top_patch.max()) >= 195 and (
                float(top_patch.std()) >= 18.0 or (float(pill.mean()) >= 215 and int(pill.min()) < 120)))
            can_check_mg = mg_mocked or (int(btn_patch.max()) >= 175 and float(btn_patch.std()) >= 16.0)
        else:
            can_check_egg = True
            can_check_mg = True
        # Wild Kibo Egg obtained starburst splash (获得! + 稀有的...奇波蛋)
        if can_check_egg:
            egg_title = OCR_EGG_OBTAINED_TITLE.ocr_single_line(img).replace(' ', '')
            # JP: the splash says GET! and names the egg ...のタマゴ (普通のキボのタマゴ・闇)
            if '获得' in egg_title or '獲得' in egg_title or 'GET' in egg_title.upper():
                egg_name = OCR_EGG_OBTAINED_NAME.ocr_single_line(img).replace(' ', '')
                if any(tok in egg_name for tok in ('蛋', '奇波', 'タマゴ', 'キボ')):
                    if self.click_interval(CLICK_BLANK_CONTINUE, interval=interval):
                        logger.info(f'Dismiss wild Kibo egg obtained splash: {egg_name}')
                        return True
        # Open-world minigame intro drawer (奖励条件 / 奖动条30s内收 + 开始, e.g. 奇波好伙伴 / 坐骑挑战).
        # Suppressed while WorldMinigames is actively clicking MINIGAME_START_BUTTON to enter a challenge.
        if can_check_mg and not getattr(self, '_mg_entering_challenge', False):
            reward_hdr = read_minigame_reward_header(img)
            if is_minigame_reward_header(reward_hdr):
                start_lbl = OCR_MINIGAME_START.ocr_single_line(img).replace(' ', '')
                if is_minigame_start_label(start_lbl) or ('s内' in reward_hdr.lower() and not start_lbl):
                    if self.click_interval(MINIGAME_INTRO_CLOSE, interval=interval):
                        logger.info('Dismiss open-world minigame intro drawer via top-right X')
                        return True
        return False

    def handle_kibo_exchange(self, interval=1.5):
        """
        Dismiss an unexpected Kibo puzzle grid editor (`EXCHANGE` / `从左侧列表内选择奇波替换`).
        Suppressed while `ensure_puzzle_grid_ready` is intentionally auto-equipping the 9-slot grid.

        Returns:
            bool: If clicked
        """
        if getattr(self, '_editing_puzzle_grid', False):
            return False
        if not self.appear(KIBO_EXCHANGE_CHECK):
            return False
        if self.appear_then_click(KIBO_EXCHANGE_CLOSE, interval=interval):
            logger.info('Kibo exchange overlay open, click top-right close X')
            return True
        if self.click_interval(PUZZLE_GRID_EDITOR_CLOSE, interval=interval):
            logger.info('Kibo exchange overlay open, click fallback close X')
            return True
        return False

    def handle_mount_snack_overlay(self, interval=1.5):
        """
        Dismiss an unexpected Mount Snack Bag (`坐骑零食袋`) or Mount Roulette (`坐骑轮盘`) overlay.
        Suppressed while `ensure_mount_fed` is actively restocking the snack bag.

        Returns:
            bool: If clicked
        """
        if getattr(self, '_feeding_mount_snack', False):
            return False
        if self.appear(SNACK_BAG_CHECK):
            if self.appear_then_click(SNACK_BAG_CLOSE, interval=interval):
                logger.info('Mount snack bag overlay open, click top-right close X')
                return True
            return False
        if self.appear(MOUNT_ROULETTE_CHECK):
            if self.click_interval(MOUNT_ROULETTE_DISMISS, interval=interval):
                logger.info('Mount roulette overlay open, click blank area to dismiss')
                return True
            return False
        return False

    @cached_property
    def adventure_map_timer(self):
        return Timer(1.5)

    def handle_adventure_map(self, interval=2):
        """
        Exit the bigmap exploration detail overlay (冒险地图) or its reward modal (山谷秘藏 / 城邦秘藏).
        Live-verified: Android BACK is ignored on both screens; 山谷/城邦秘藏 closes via its white top-right X
        (1222, 24, 1254, 56), and 冒险地图 exits to page_bigmap by tapping its top-left badge (48, 22, 165, 58).

        Returns:
            bool: If clicked
        """
        if self.handle_kibo_exchange(interval=interval):
            return True
        if not self.adventure_map_timer.reached():
            return False
        self.adventure_map_timer.reset()
        if self.appear(EXPLORE_PANEL_CHECK) or (self.appear(ADVENTURE_MAP_CHECK) and not self.appear(MENU_CLOSE)):
            secret = OCR_EXPLORE_SECRET.ocr_single_line(self.device.image).replace(' ', '')
            # explore_map_group: 山谷秘藏 / 城邦秘藏, JP 谷の秘宝 / 都市の秘蔵品
            if any(word in new_kanji(secret) for word in ('秘蔵', 'の秘宝')):
                if self.click_interval(EXPLORE_SECRET_CLOSE, interval=interval):
                    logger.info(f'Explore secret modal ({secret}) open, click close X')
                    return True
                return False
            if self.click_interval(ADVENTURE_MAP_EXIT, interval=interval):
                logger.info('Adventure map (冒险地图) open, click top-left exit badge')
                return True
            return False
        img = self.device.image
        if img is not None and float(img.mean()) < 105.0:
            grid_txt = OCR_PUZZLE_GRID.ocr_single_line(img).replace(' ', '')
            if has_word(grid_txt, '奇波解谜') or has_word(grid_txt, '解谜技能'):
                if self.click_interval(PUZZLE_GRID_CLOSE, interval=interval):
                    logger.info(f'Kibo puzzle grid ({grid_txt}) open, dismiss via outside tap')
                    if hasattr(self.device, 'key_back'):
                        self.device.key_back()
                    return True
        return False
