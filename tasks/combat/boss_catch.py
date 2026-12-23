"""
WorldBoss / elite top HP bar meter, shiny/special boss guard, and weaken-and-catch orchestration.

Verified against 3325092 client tables (`world_bosses.json`, `pet.json`, `cellBattleBossHp.lua`,
`petManager.lua`) and calibrated against real combat screenshots in `collection/combat/`:
- Top boss HP bar (`cellBattleBossHp`): x=434..845 (412 px), y=47..54 (8 px), with the Star-link card
  threshold tick on the last bar of catchable open-world bosses & elites, see `boss_catch_hp_ratio`.
- Boss / species name above the bar (`OCR_BOSS_NAME`): displays `pet.nameSp` (`异色...`) / special
  variant names when a special/shiny boss spawns.
- Catchable open-world bosses/elites: 26/27 in `WorldBoss` (`pet > 0` and `catch_hp > 0`); `1001001 巨刺凶鸟`
  is uncatchable (`pet=0, catch_hp=0`).
"""
from dataclasses import dataclass, field
import os
import re
import time

import numpy as np
from alasio.base.image.imfile import image_save
from alasio.base.timer import Timer
from alasio.ext import env
from alasio.logger import logger

from assets.kibo.catch.asset import STARLINK_SUCCESS
from module.base.private import privacy_mask
from module.base.words import has_any_word
from module.ocr.ocr import Ocr
from tasks.kibo.card import CARDS, FAMILIES
from tasks.kibo.shiny import is_shiny_name
from tasks.kibo.stock import CardStockRecord

# Top boss / elite HP bar (`cellBattleBossHp`), 412 px wide by 8 px tall
BOSS_HP_BAR = (434, 47, 845, 54)
BOSS_HP_WIDTH = BOSS_HP_BAR[2] - BOSS_HP_BAR[0] + 1
# Its light outline: step from the row inside to the row outside, and the share of the width that has it. 1,185 bars
# have 0.39 and more (all but 5 over 0.6), other screens up to 0.17
BOSS_OUTLINE_STEP = 22
BOSS_OUTLINE_SHARE = 0.35
# Lightest a column of the empty part gets, over a white sky
BOSS_TRACK_LIGHT = 200
# Widest the card mark covers, and the white rest a big hit leaves behind the fill for a moment
BOSS_MARK_WIDTH = 26
BOSS_HIT_WIDTH = 60
# The dots of a boss with two bars
BOSS_LIFE_DOTS = ((828, 29), (845, 29))
# Name above the top boss HP bar (element icon sits to the left of the name)
OCR_BOSS_NAME = (480, 14, 800, 44)
# Stage 2 throttling window: tap gently while `catch_hp < hp <= catch_hp + STAGE2_MARGIN`
STAGE2_MARGIN = 0.30
# Seconds the top HP bar is waited for after star-link closed without a catch
HP_BAR_WAIT = 4
# Max realign/re-entry retries for flying bosses (e.g. 森彩灵蝶) on crosshair loss or knockback
MAX_BOSS_REALIGNS = 3

# Non-negotiable shiny / special keywords that must NEVER be attacked
SPECIAL_BOSS_KEYWORDS = ('异色', '星彩', '珍迹', '闪光', '特殊')
# Boss-tier Star-link cards (`bossStartNum == 1`, purple & gold: 4/6/5/9; never 1000091 幻彩)
BOSS_CARD_FAMILIES = ('purple', 'gold')
BOSS_CARDS = tuple(
    card for card in CARDS
    if card.boss_start_num and min(card.boss_start_num) == 1
)
# Letters of a name: kanji / hanzi and kana (without the middle dot), 々 and the long vowel mark
_CJK_RE = re.compile(r'[^\u4e00-\u9fff\u3041-\u3096\u30a1-\u30fa\u30fc\u3005]')


@dataclass(frozen=True)
class BossBar:
    """
    The HP bar at the top of the screen, see boss_bar()

    Attributes:
        ratio (float | None): Fill of the bar shown, 0.0 to 1.0, None if it cannot be told: something covers it, or it
            still slides in
        lives (int): Bars left, this one included. 0 if the dots cannot be told
        shield (bool): If a shield lies over it. The HP below it stay readable
    """
    ratio: float | None
    lives: int = 1
    shield: bool = False

    @property
    def last(self):
        """
        Returns:
            float | None: Fill of the last bar, 1.0 while a whole one is left below the one shown. None if it cannot be
                told
        """
        if not self.lives:
            return None
        return 1. if self.lives > 1 else self.ratio


def _boss_bar_offset(image):
    """
    Returns:
        int | None: Pixels the bar is off its place (a hit shakes it), None if there is no bar

    The empty part of the bar is see-through and only 30 % darker than what is behind it, so nothing about its colour
    says that a bar is there. Its light outline does: the row outside stands out from the row inside on any background.
    """
    light = image[40:62, 440:840].max(axis=2).astype(np.int16)
    for dy in (0, 1):
        top = (light[3 + dy] - light[5 + dy] >= BOSS_OUTLINE_STEP).mean()
        bottom = (light[18 + dy] - light[15 + dy] >= BOSS_OUTLINE_STEP).mean()
        if min(top, bottom) >= BOSS_OUTLINE_SHARE:
            return dy
    return None


def _boss_bar_lives(image, dy):
    """
    Returns:
        int: Bars left by the dots right above the bar: a red one per bar left, the right one goes out first. A boss
            with a single bar has none. 0 if an effect covers them
    """
    cores = [np.median(image[y - 2 + dy:y + 3 + dy, x - 2:x + 3].reshape(-1, 3).astype(np.int16), axis=0)
             for x, y in BOSS_LIFE_DOTS]
    left, right = (r >= 190 and r - g >= 80 and r - b >= 70 for r, g, b in cores)
    if left and right:
        return 2
    if right or left and cores[1].max() > BOSS_TRACK_LIGHT:
        # The right one is never the last one, and is dark once it is out
        return 0
    return 1


def boss_bar(image):
    """
    Read the HP bar of a boss or elite at the top of the screen.

    A boss with several bars (`hpIndex` of its enemy row, 「3|7」 are 30 % and 70 % of its HP) loses them one after the
    other: each looks the same, and the next one starts full.

    Args:
        image (np.ndarray | None): 1280x720 RGB screenshot

    Returns:
        BossBar | None: None if there is no such bar
    """
    if image is None or len(image.shape) < 3 or image.shape[0] < 75 or image.shape[1] < 860:
        return None
    dy = _boss_bar_offset(image)
    if dy is None:
        return None
    lives = _boss_bar_lives(image, dy)
    x1, _, x2, _ = BOSS_HP_BAR
    middle = image[49 + dy:53 + dy, x1:x2 + 1].astype(np.int16)
    r, g, b = middle[..., 0], middle[..., 1], middle[..., 2]
    # The track lets 70 % of the light through: what is behind it never gets as light as the fill. The brush strokes of
    # a boss that gets angry, drawn over the bar, have no blue at all
    fill = ((r >= 205) & (r - g >= 65) & (r - b >= 65) & (b >= 45)).sum(axis=0) >= 3
    track = np.median(middle.max(axis=2), axis=0) <= BOSS_TRACK_LIGHT
    xs = np.where(fill)[0]
    if not len(xs):
        return BossBar(0. if track.mean() >= 0.8 else None, lives)
    end = int(xs[-1])
    gaps = np.diff(xs, prepend=-1) - 1
    # The card mark at the catch HP is one gap of up to 22 columns, the cracks of a shield are many
    solid = len(xs) / (end + 1 - min(int(gaps.max()), BOSS_MARK_WIDTH))
    shield = solid < 0.93 and gaps.max() <= 45 and bool(
        np.median(image[47 + dy:55 + dy, 428:437].min(axis=2), axis=0).max() >= 205)
    if not shield:
        # Slides in from the middle, or an effect covers a part of it
        if xs[0] > 25 or solid < 0.93 or gaps.max() > BOSS_MARK_WIDTH:
            return BossBar(None, lives)
        # Behind the fill comes the track, or the white rest of the hit first. Anything else hides where it ends
        rest = track[end + 1:end + 1 + BOSS_HIT_WIDTH]
        if len(rest) >= 12 and np.convolve(rest, np.ones(4), 'valid').max() < 4:
            return BossBar(None, lives)
    return BossBar(round((end + 1) / BOSS_HP_WIDTH, 4), lives, shield)


def boss_hp_ratio(image):
    """
    Fill of the last bar of a boss or elite: what the catch HP is compared with.

    Args:
        image (np.ndarray | None): 1280x720 RGB screenshot

    Returns:
        float | None: 0.0 to 1.0, 1.0 while a whole bar is left below the one shown. None if there is no bar or it
            cannot be told, see boss_bar() for which
    """
    bar = boss_bar(image)
    return None if bar is None else bar.last


def boss_active_layer_ratio(image):
    """
    Fill of the bar shown, whichever it is: falls with every hit, and jumps up when the next bar starts.

    Args:
        image (np.ndarray | None): 1280x720 RGB screenshot

    Returns:
        float | None: 0.0 to 1.0, None if there is no bar or it cannot be told
    """
    bar = boss_bar(image)
    return None if bar is None else bar.ratio


def boss_name_ocr(image):
    """
    Read the top boss/elite name text above the boss HP bar.

    Args:
        image (np.ndarray): 1280x720 RGB screenshot

    Returns:
        str: OCR text ('' if unreadable)
    """
    return Ocr(OCR_BOSS_NAME, name='OCR_BOSS_NAME').ocr_single_line(image).strip()


def _cjk_only(text):
    return _CJK_RE.sub('', text or '')


def boss_name_says_special(text):
    """
    Args:
        text (str): Name of a boss read off the screen

    Returns:
        bool: If it holds a word of the special variants, CN or JP (異彩の.. / 星彩の..)
    """
    return has_any_word(text or '', *SPECIAL_BOSS_KEYWORDS) or is_shiny_name(text)


def boss_name_is_special(text, boss=None):
    """
    Check whether a boss/elite OCR name indicates a special / shiny variant (`异色`, `星彩`, `珍迹`, `闪光`).

    Checks:
    1. Any special/shiny word of either client (`异色` / `異彩`, `星彩`, `珍迹`, `闪光`, `特殊`) anywhere in `text`.
    2. `KiboSpecial` / `KiboSpecies` names combined with special prefixes/suffixes.
    3. When `boss` (`WorldBoss`) is given, detects a >=2-CJK-char prefix/suffix attached to the CN or JP
       name of `boss` or its pet (handles minor OCR misreads of the `异色`/`星彩` prefix like `异也森彩灵蝶`).

    Args:
        text (str): OCR string read from `OCR_BOSS_NAME`
        boss (WorldBoss | None): Expected boss keyword if known

    Returns:
        bool: True if special/shiny (MUST NOT BE ATTACKED), False otherwise
    """
    text = (text or '').strip()
    if not text:
        return False
    if boss_name_says_special(text):
        return True

    clean_text = _cjk_only(text)
    if not clean_text:
        return False

    if boss is not None:
        normal_names = set()
        for keyword in (boss, getattr(boss, 'pet_keyword', None)):
            for lang in ('cn', 'jp'):
                normal_names.add(_cjk_only(getattr(keyword, lang, '')))
        normal_names.discard('')
        if clean_text in normal_names:
            return False
        for base in normal_names:
            if len(base) >= 2 and base in clean_text and len(clean_text) - len(base) >= 2:
                return True
    return False


def is_boss_catchable(boss):
    """
    Whether a `WorldBoss` can be caught with Star-link cards (`pet > 0` and `catch_hp > 0`).
    """
    if boss is None or not getattr(boss, 'pet', 0) or not getattr(boss, 'catch_hp', 0):
        return False
    pet_kw = getattr(boss, 'pet_keyword', None)
    if pet_kw is not None and not getattr(pet_kw, 'catchable', True):
        return False
    return True


def boss_catch_hp_ratio(boss):
    """
    Fill of the last HP bar `(0.0..1.0)` at or below which `boss` becomes catchable, where the game draws its card mark.
    `boss.catch_hp` is a share of the whole HP, the last of several bars holds only a part of it (阿玛尔蒂亚 「3|7」:
    18 % of the whole are 25.7 % of the bar).
    Returns 0.0 if `boss` is None or uncatchable.
    """
    if not is_boss_catchable(boss):
        return 0.0
    ratio = float(boss.catch_hp) / 10000.0
    if boss.hp_bars:
        ratio *= sum(boss.hp_bars) / boss.hp_bars[-1]
    return round(min(ratio, 1.0), 4)


def _stock_known_for_pool(stock_record, pool):
    """
    Whether `stock_record` has authoritative information for at least one card in `pool`
    (from a full bag scan or an explicit count/bottom-of-column update), rather than only
    cheaper cards observed in a truncated 5-slot Star-link viewport.
    """
    if stock_record is None or not stock_record.known:
        return False
    if getattr(stock_record, 'bag_time', 0) > 0:
        return True
    has_fn = getattr(stock_record, 'has', None)
    if has_fn is None:
        return True
    return any(not c.fixed and has_fn(c) for c in pool)


def boss_card_families(card='boss', stock_record=None, reserve=0):
    """
    Ordered Star-link card families eligible for `card` choice, excluding `1000091 幻彩的星结卡`.

    Args:
        card (str | tuple[str, ...]): 'boss' (purple then gold), 'cheapest', one of FAMILIES, or a sequence of families
        stock_record (CardStockRecord | None): Optional card stock cache
        reserve (int): Minimum cards of a kind to keep

    Returns:
        list[str]: Candidate card family colours in throw order
    """
    if isinstance(card, (tuple, list)):
        families = [f for f in card if f in FAMILIES]
        if not families:
            raise ValueError(f'Unknown boss card choice: {card}')
        pool = tuple(c for c in CARDS if c.colour in families)
    elif card == 'boss':
        families = list(BOSS_CARD_FAMILIES)
        pool = BOSS_CARDS
    elif card == 'cheapest':
        families = list(FAMILIES)
        pool = CARDS
    elif card in FAMILIES:
        families = [card]
        pool = tuple(c for c in CARDS if c.colour == card)
    else:
        raise ValueError(f'Unknown boss card choice: {card}')

    if _stock_known_for_pool(stock_record, pool):
        return [
            fam for fam in families
            if any(not c.fixed and c.colour == fam and stock_record.count(c) > reserve for c in pool)
        ]
    return families


def boss_card_choice(stock_record=None, reserve=0, card='boss'):
    """
    Select the best available Star-link card family (and specific `StarlinkCardKind` when stock is known).

    For `card == 'boss'`, strictly selects from `bossStartNum == 1` purple/gold cards (`4/6/5/9`),
    preferring purple (`闪耀`/`卓然`) before gold (`鎏光`/`无瑕`), and NEVER `1000091 幻彩的星结卡`.

    Returns:
        tuple[str, StarlinkCardKind | None]: `(family, kind)` where `family == ''` if known out of stock
    """
    if card == 'boss':
        pool = BOSS_CARDS
        default_family = BOSS_CARD_FAMILIES[0]
    elif card == 'cheapest':
        pool = CARDS
        default_family = FAMILIES[0]
    elif card in FAMILIES:
        pool = tuple(c for c in CARDS if c.colour == card)
        default_family = card
    else:
        raise ValueError(f'Unknown boss card choice: {card}')

    if _stock_known_for_pool(stock_record, pool):
        for c in pool:
            if not c.fixed and stock_record.count(c) > reserve:
                return c.colour, c
        return '', None
    return default_family, None


def mask_and_save_boss_screenshot(image, prefix='shiny_boss'):
    """
    Save a UID-masked screenshot under `log/bug/` when a shiny/special boss is encountered.

    Returns:
        str: Saved file path, or '' if saving failed / image invalid
    """
    if image is None or len(image.shape) < 2 or image.shape[0] < 720 or image.shape[1] < 280:
        return ''
    try:
        masked = image.copy()
        h, w = masked.shape[:2]
        masked[max(0, h - 32):h, :min(280, w)] = 0
        masked[max(0, h - 32):h, max(0, w - 280):w] = 0
        folder = os.path.join(str(env.PROJECT_ROOT), 'log', 'bug')
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f'{prefix}_{time.strftime("%Y%m%d_%H%M%S")}.webp')
        image_save(path, privacy_mask(masked))
        logger.warning(f'Saved masked boss screenshot: {path}')
        return path
    except Exception as e:
        logger.warning(f'Failed to save masked boss screenshot: {e}')
        return ''


@dataclass
class BossCatchOutcome:
    """Result of a weaken-and-catch attempt against a WorldBoss / elite."""
    status: str
    throws: int = 0
    cards_spent: int = 0
    shiny_name: str = ''
    screenshot: str = ''
    caught_kibo: object = None
    throw_results: list = field(default_factory=list)


class BossCatchMixin:
    """
    Mixin shared by `WorldFight` and `KiboCatch` (requires `FieldCombat`, `KiboCatchUI`).
    """

    def boss_lock_camera(self):
        """
        Lock on to the boss so the camera faces it, a moment for the camera to turn.

        Pages:
            in: page_main, in the boss fight
        """
        if not hasattr(self, 'is_field_locked_on') or not hasattr(self.device, 'screenshot'):
            return
        from tasks.combat.field import FIGHT_LOCKON
        timer = Timer(1.2, count=3).start()
        tapped = False
        for _ in self.loop(timeout=4):
            if self.is_field_locked_on():
                if timer.reached():
                    break
                continue
            if not tapped:
                self.field_tap(FIGHT_LOCKON)
                tapped = True
                timer.reset()
                continue
            if timer.reached():
                logger.info('Boss lock-on not shown, star-link from here')
                break

    def boss_weaken_and_catch(
        self,
        boss,
        card='boss',
        reserve=5,
        max_throws=5,
        shiny_action='abort',
        on_shiny=None,
    ):
        """
        Weaken a catchable open-world boss/elite to its card mark (`boss_catch_hp_ratio`) with 2-stage attack
        throttling, enforcing the zero-attack shiny/special guard, then switch into in-battle Star-link mode
        and throw `boss`-tier Star-link cards (`4/6/5/9`, never `1000091`).

        Args:
            boss (WorldBoss): Target boss or elite
            card (str): 'boss' | 'purple' | 'gold' | 'cheapest'
            reserve (int): Minimum cards of each kind to keep
            max_throws (int): Max card-consuming throws before giving up
            shiny_action (str): 'abort' (retreat safely without attacking) | 'starlink_only'
            on_shiny (callable | None): Optional callback `(name: str, screenshot: str) -> None`

        Returns:
            BossCatchOutcome:
        """
        if not is_boss_catchable(boss):
            logger.info(f'Boss {getattr(boss, "cn", boss)} is not catchable')
            return BossCatchOutcome(status='uncatchable')

        if self.field_must_leave(boss=boss):
            # A boss is caught below its catch HP only, there is no star-link without hitting it first
            self.field_unproven_log(f'头目 {boss.cn}', f'Boss {boss.cn}')
            return BossCatchOutcome(status='avoid')

        stock = self.kibo_card_stock() if hasattr(self, 'kibo_card_stock') else CardStockRecord.for_config(self.config)
        if not boss_card_choice(stock_record=stock, reserve=reserve, card=card)[0]:
            logger.warning(f'No {card} Star-link cards left above reserve {reserve}, skip catching {boss.cn}')
            return BossCatchOutcome(status='no_boss_cards')

        target_hp = boss_catch_hp_ratio(boss)
        throws_spent = 0
        throw_results = []
        first_card_hp = None
        shiny_starlink = False
        skip_next_weaken = False
        realigns = 0
        shiny_info = {'name': '', 'screenshot': ''}

        def _on_shiny(name, screenshot=''):
            shiny_info['name'] = name
            shiny_info['screenshot'] = screenshot
            if on_shiny is not None:
                on_shiny(name, screenshot)

        self.combat_enemies = getattr(boss, 'element', ()) or ()
        if hasattr(self, 'kibo_follower_away'):
            # The follower fights on its own and finishes a boss near its catch threshold
            self.kibo_follower_away()
        attempts = 0
        try:
            while throws_spent < max_throws:
                attempts += 1
                if attempts > max_throws + MAX_BOSS_REALIGNS + 2:
                    # Star-link opened and left again without a throw that counts (JP live 12-20: ナイトフォール at
                    # ~10 %, STARLINK_ENTER / EXIT until GameTooManyClickError)
                    logger.warning(f'Boss {boss.cn}: {attempts - 1} star-link attempts without a catch, giving up')
                    break
                # Each attempt is a new star-link on purpose, not the same button tapped into a stuck screen
                if hasattr(self.device, 'click_record_clear'):
                    self.device.click_record_clear()
                if not skip_next_weaken and not shiny_starlink:
                    fight_res = self.field_fight(
                        timeout=300,
                        provoke=True,
                        catch_hp=target_hp,
                        boss=boss,
                        shiny_action=shiny_action,
                        on_shiny=_on_shiny,
                    )
                    if fight_res == 'shiny':
                        return BossCatchOutcome(
                            status='shiny',
                            throws=len(throw_results),
                            cards_spent=throws_spent,
                            shiny_name=shiny_info['name'],
                            screenshot=shiny_info['screenshot'],
                            throw_results=throw_results,
                        )
                    if fight_res == 'shiny_starlink':
                        shiny_starlink = True
                    elif fight_res == 'win':
                        return BossCatchOutcome(
                            status='died',
                            throws=len(throw_results),
                            cards_spent=throws_spent,
                            throw_results=throw_results,
                        )
                    elif fight_res in ('none', 'retreat', 'avoid', 'timeout', 'unproven'):
                        return BossCatchOutcome(
                            status=fight_res,
                            throws=len(throw_results),
                            cards_spent=throws_spent,
                            throw_results=throw_results,
                        )

                # The camera on the boss before star-link mode opens: star-link aims along the camera, a flying boss
                # is often above or behind it after the fight (live 12-20: 森彩灵蝶 at 5 %, star-link swept the
                # ground)
                self.boss_lock_camera()

                stock = self.kibo_card_stock()
                if not boss_card_choice(stock_record=stock, reserve=reserve, card=card)[0]:
                    logger.warning(f'Out of {card} cards above reserve {reserve}')
                    return BossCatchOutcome(
                        status='no_boss_cards',
                        throws=len(throw_results),
                        cards_spent=throws_spent,
                        throw_results=throw_results,
                    )

                if not throws_spent:
                    first_card_hp = boss_hp_ratio(self.device.image)
                remaining = max(1, max_throws - throws_spent)
                catch_res = self.catch(
                    card=card,
                    reserve=reserve,
                    throws=remaining,
                    boss=True,
                    stop_on_escape=True,
                )
                for entry in self.throws_log:
                    res_tag = entry.get('result', 'unknown')
                    throw_results.append(res_tag)
                    if res_tag in ('hit_failed', 'caught'):
                        throws_spent += 1

                if catch_res == 'caught':
                    logger.info(f'Boss {boss.cn} caught ({self.caught_kibo}) after {len(throw_results)} throws')
                    return BossCatchOutcome(
                        status='caught',
                        throws=len(throw_results),
                        cards_spent=throws_spent,
                        caught_kibo=self.caught_kibo,
                        shiny_name=shiny_info['name'],
                        screenshot=shiny_info['screenshot'],
                        throw_results=throw_results,
                    )
                if catch_res == 'no_card':
                    return BossCatchOutcome(
                        status='no_boss_cards',
                        throws=len(throw_results),
                        cards_spent=throws_spent,
                        throw_results=throw_results,
                    )
                if catch_res == 'box_full':
                    logger.warning('奇波小屋已满，停止星结（不会自动放生）')
                    return BossCatchOutcome(
                        status='box_full',
                        throws=len(throw_results),
                        cards_spent=throws_spent,
                        shiny_name=shiny_info['name'],
                        screenshot=shiny_info['screenshot'],
                        throw_results=throw_results,
                    )
                if catch_res == 'none' and not shiny_starlink and realigns < MAX_BOSS_REALIGNS:
                    realigns += 1
                    logger.info(
                        f'Boss {boss.cn} out of crosshair, re-locking via field_fight '
                        f'({realigns}/{MAX_BOSS_REALIGNS})'
                    )
                    skip_next_weaken = False
                    continue
                if catch_res == 'missed' and realigns < MAX_BOSS_REALIGNS:
                    realigns += 1
                    logger.info(
                        f'Boss {boss.cn} Star-link interrupted/missed, re-checking HP '
                        f'({realigns}/{MAX_BOSS_REALIGNS})'
                    )
                elif catch_res in ('refused', 'none', 'missed', 'card_unreadable'):
                    return BossCatchOutcome(
                        status=catch_res,
                        throws=len(throw_results),
                        cards_spent=throws_spent,
                        shiny_name=shiny_info['name'],
                        screenshot=shiny_info['screenshot'],
                        throw_results=throw_results,
                    )

                # Back on world HUD after escape/knockback: wait briefly for the top boss HP bar (or catch notice)
                bar = boss_bar(self.device.image)
                hp = bar.last if bar is not None else None
                if hp is None and hasattr(self.device, 'screenshot'):
                    # The bar comes back once the camera is on the boss again (live 12-21: 森彩灵蝶 left at 12 %
                    # after 1.5 s without its bar); locking on is no attack
                    hp_wait = Timer(HP_BAR_WAIT, count=10).start()
                    relocked = False
                    frames = self.loop(timeout=HP_BAR_WAIT + 2) if hasattr(self, 'loop') else range(5)
                    for _ in frames:
                        if (hasattr(self, 'handle_catch_notice') and self.handle_catch_notice()) or (
                                hasattr(self, 'appear') and self.appear(STARLINK_SUCCESS)):
                            logger.info(f'Boss {boss.cn} catch notice seen on HUD after Star-link exit -> caught')
                            return BossCatchOutcome(
                                status='caught',
                                throws=len(throw_results),
                                cards_spent=throws_spent,
                                caught_kibo=self.caught_kibo or getattr(boss, 'pet_keyword', None),
                                shiny_name=shiny_info['name'],
                                screenshot=shiny_info['screenshot'],
                                throw_results=throw_results,
                            )
                        if not hasattr(self, 'loop'):
                            self.device.screenshot()
                        bar = boss_bar(self.device.image)
                        hp = bar.last if bar is not None else None
                        if hp is not None or hp_wait.reached():
                            break
                        if not relocked and hasattr(self, 'is_field_locked_on') and hasattr(self, 'loop'):
                            relocked = True
                            self.boss_lock_camera()
                if bar is None:
                    last_entry = self.throws_log[-1] if getattr(self, 'throws_log', None) else {}
                    if last_entry.get('result') == 'hit_failed' and float(last_entry.get('rate') or 0.0) >= 99.0:
                        logger.info(
                            f'Boss {boss.cn} vanished after {last_entry.get("rate")}% card hit -> caught'
                        )
                        return BossCatchOutcome(
                            status='caught',
                            throws=len(throw_results),
                            cards_spent=throws_spent,
                            caught_kibo=self.caught_kibo or getattr(boss, 'pet_keyword', None),
                            shiny_name=shiny_info['name'],
                            screenshot=shiny_info['screenshot'],
                            throw_results=throw_results,
                        )
                    if catch_res == 'missed':
                        logger.info(f'Boss {boss.cn} HP bar gone after missed Star-link -> missed')
                        return BossCatchOutcome(
                            status='missed',
                            throws=len(throw_results),
                            cards_spent=throws_spent,
                            shiny_name=shiny_info['name'],
                            screenshot=shiny_info['screenshot'],
                            throw_results=throw_results,
                        )
                    logger.info(f'Boss {boss.cn} HP bar gone after throw without capture -> died')
                    return BossCatchOutcome(
                        status='died',
                        throws=len(throw_results),
                        cards_spent=throws_spent,
                        throw_results=throw_results,
                    )
                name = boss_name_ocr(self.device.image)
                if boss_name_is_special(name, boss=boss):
                    self.control_release()
                    logger.warning(f'发现异色/特殊头目 {name}')
                    path = mask_and_save_boss_screenshot(self.device.image)
                    self._notify_shiny_boss(name, shot=path, shiny_action=shiny_action)
                    _on_shiny(name, path)
                    if shiny_action != 'starlink_only':
                        self.field_retreat()
                        return BossCatchOutcome(
                            status='shiny',
                            throws=len(throw_results),
                            cards_spent=throws_spent,
                            shiny_name=name,
                            screenshot=path,
                            throw_results=throw_results,
                        )
                    shiny_starlink = True
                    continue
                if hp is None:
                    # It is there, how much is left cannot be told: cards, no more hits
                    logger.info(f'Boss {boss.cn} escaped, its HP is not readable')
                elif not shiny_starlink and hp > target_hp:
                    logger.info(f'Boss {boss.cn} escaped with HP {hp:.1%} > {target_hp:.1%}, re-weakening')
                    skip_next_weaken = False
                    continue
                skip_next_weaken = True
        finally:
            self.combat_enemies = ()
            if throws_spent:
                hp = 'unread' if first_card_hp is None else f'{first_card_hp:.1%}'
                logger.attr('BossCatchCost',
                            f'{boss.cn}: {throws_spent} cards, first at HP {hp} (mark {target_hp:.1%})')

        return BossCatchOutcome(
            status='escaped',
            throws=len(throw_results),
            cards_spent=throws_spent,
            shiny_name=shiny_info['name'],
            screenshot=shiny_info['screenshot'],
            throw_results=throw_results,
        )
