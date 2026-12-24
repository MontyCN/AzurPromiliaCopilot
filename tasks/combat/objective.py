"""
The 挑战目标 line of a dungeon HUD, and fights driven by it.

Under the title 挑战目标 (top left of the HUD) a dungeon writes what to do now: 击败敌人波次 0/2 in a commission, a move
to learn in 入门训练 (切换角色，施放入场型星携技 0/1, then 再次切换…, then 使用传送阵，继续前进, live 12-17). The texts
are the game's words dungeon_show_<n> (tasks/combat/keywords DungeonObjective); a text of a newer client that the
table does not have yet is classified by its words the same way.

    objective = read_objective(self.device.image)       # Objective('切换角色，施放入场型星携技', 0/1, dungeon_show_86)
    objective_action(objective.text)                    # ObjectiveAction('switch')

ObjectiveFight (a mixin of Combat) does the move a step asks for on each look of a fight by hand (combat_manual_step),
with the techniques of tasks/combat/technique.py and the marker walk of tasks/combat/marker_walk.py; a step it has no
move for is fought as any fight.
"""
import re
import time
from dataclasses import dataclass

from alasio.logger import logger

from assets.combat.objective.asset import OBJECTIVE_CHECK
from module.base.lang import game_lang
from module.base.words import has_any_word, has_word
from module.ocr.keyword import normalize
from module.ocr.ocr import Ocr
from tasks.combat.keywords import DungeonObjective
from tasks.combat.marker_walk import MarkerWalk
from tasks.combat.technique import CombatTechnique

# The first goal line under 挑战目标 (live 12-17: y 114-129, up to x ~600 for the longest texts)
OCR_OBJECTIVE = Ocr((24, 108, 640, 134), name='OCR_OBJECTIVE')
# A look reads the line at most this often, the steps last seconds
OBJECTIVE_READ_EVERY = 1.0
# ... and while a dodge / parry step waits for the enemy's wind-up
OBJECTIVE_READ_REACT = 6.0
# The first characters of a line that name its step
STEP_CHARS = 10
PROGRESS = re.compile(r'(\d+)\s*[/／]\s*(\d+)')
# The number fields of a words row, {1}/{2} or {3}
FIELDS = re.compile(r'\{\d+\}\s*[/／]\s*\{\d+\}|\{\d+\}')
# Holds and taps of the moves of 角色训练 (live 12-18): a guard held past its 3 s, a held attack released at its flash,
# a third attack held, a whole attack chain, the taps of a follow-up in its timing
HOLD_GUARD = 3600
HOLD_FLASH = 1600
HOLD_KEEP = 2500
HOLD_THROW = 1800
CHAIN_FULL = 9
FOLLOWUP_TAPS = 5
FOLLOWUP_GAP = 550
# The second line of a goal that wraps (the link 重新观看引导 below it at y ~163)
OCR_OBJECTIVE_NEXT = Ocr((24, 133, 640, 155), name='OCR_OBJECTIVE_NEXT')
# Seconds between two tries of a move that the game may not take at once (a switch has a cooldown, 切换角色冷却中)
MOVE_EVERY = {
    'switch': 3.5,
    'skill': 2.5,
    'ultimate': 2.5,
    'heavy': 2.5,
    'charge': 4.5,
    'chain': 3.0,
    'move_chain': 3.5,
    'kibo': 2.0,
    'special': 2.5,
    # A dodge / parry without a flash read: every second, the enemy swings every 2-3 s
    'react_dodge': 1.0,
    'react_parry': 1.0,
    # A hit to draw an enemy that does not come at her, while she waits for its swing to dodge
    'engage': 8.0,
}


@dataclass
class Objective:
    # The line as read, without its progress
    text: str
    done: int = 0
    total: int = 0
    keyword: DungeonObjective = None

    @property
    def step(self):
        """
        Returns:
            str: What tells one step from another: its words row, else its first words (a long line is read with the
                label of an enemy behind it now and then, 闪避,触Lv.20, live 12-17)
        """
        if self.keyword is not None:
            return self.keyword.key
        return normalize(self.text)[:STEP_CHARS]

    @property
    def words(self):
        """
        Returns:
            str: The CN words of the step, what objective_action reads: a line of the JP client reads as the CN text
                of its words row, a CN line (or one the table does not have) as read
        """
        if self.keyword is not None and game_lang() != 'cn':
            return FIELDS.sub('', self.keyword.cn).strip()
        return self.text

    def same(self, other):
        # The count of the total is not compared: an enemy's Lv.20 read into it gives 0/120 (live 12-18)
        return other is not None and self.step == other.step and self.done == other.done

    def __str__(self):
        key = self.keyword.key if self.keyword is not None else '-'
        return f'Objective({self.text!r}, {self.done}/{self.total}, {key})'


@dataclass
class ObjectiveAction:
    # walk, switch, skill, ultimate, heavy, charge, chain, react, kibo, special
    move: str
    # heavy / charge: attacks first; switch: the member's name; react: 'dodge' / 'parry'
    arg: object = None
    # heavy / charge: ms the attack is held, 0 for the move's own; chain: taps
    hold: int = 0
    # The skill first, its effect is what the move needs (施放星鸣技或星决技获得「蓄电」效果。「蓄电」效果期间，…)
    skill_first: bool = False
    # The skill after it (施放派生重击后，施放强化星鸣技)
    skill_after: bool = False
    # chain: ms between taps, 0 for the move's own (a follow-up in its timing: 看准时机点按攻击键)
    gap: int = 0


def match_objective(text):
    """
    Returns:
        DungeonObjective | None: The words row of a line, None for a text the table does not have
    """
    flat = normalize(text)
    lang = game_lang()
    found = []
    for keyword in DungeonObjective.instances.values():
        if not keyword.cn:
            continue
        pattern = keyword.pattern(lang)
        if pattern.search(text) or pattern.search(flat):
            found.append(keyword)
    # A short row inside a longer line (击败当前敌人) gives way to the row of the whole line
    return max(found, key=lambda k: len(k.text(lang)), default=None)


def read_objective(image):
    """
    Returns:
        Objective | None: The goal line, None if the HUD shows no 挑战目标
    """
    text = OCR_OBJECTIVE.ocr_single_line(image).strip()
    if not text:
        return None
    if not PROGRESS.search(text):
        # A long goal wraps, its progress on the second line (敌人攻击时，在恰当的时机进行闪避，触 / 发完美闪避 0/1)
        more = OCR_OBJECTIVE_NEXT.ocr_single_line(image).strip()
        if more and not has_word(more, '重新观看'):
            text = text + more
    progress = PROGRESS.search(text)
    done, total = (int(progress.group(1)), int(progress.group(2))) if progress else (0, 0)
    bare = PROGRESS.sub('', text).strip()
    return Objective(text=bare, done=done, total=total, keyword=match_objective(text))


CN_DIGITS = {'一': 1, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6}


def _after(text):
    """
    Returns:
        int: The attack of the chain a heavy attack comes after: 普攻第二段 -> 2, 普攻第四/五段 -> 4, 0 if none
    """
    # Objective.words is the CN line of the table for a JP line too
    found = re.search(r'普攻第([一二三四五六])', text)  # cn-only: Objective.words
    if found:
        return CN_DIGITS[found.group(1)]
    if '普攻最后一段' in text:  # cn-only: Objective.words
        return 5
    if '派生重击' in text:  # cn-only: Objective.words
        # 连按攻击键触发持续攻击，期间长按攻击键，施放派生重击 (芃芃, 芃式截拳: 在普攻第四段过程中长按攻击键)
        return 4
    return 0


def objective_action(text):
    """
    The move a step asks for, from its words.

    Args:
        text (str): The goal line, both of its lines when it wraps

    Returns:
        ObjectiveAction | None: None for a step fought as any fight (defeat the enemies, marks, bursts)
    """
    if not text:
        return None
    # A line of a newer client is not in the table yet: its words in either language
    if has_any_word(text, '传送阵', '继续前进', '前往', '到达', '进入指定位置'):
        return ObjectiveAction('walk')
    if has_word(text, '切换') and has_any_word(text, '星携技', '入场', '留场', '切换至'):
        found = re.search(r'切换(?:至)?([一-龥]{2,4}?)[，,并]', text)  # cn-only: Objective.words
        name = found.group(1) if found and found.group(1) not in ('角色',) else None
        return ObjectiveAction('switch', name)
    if has_word(text, '被敌方命中'):
        # 「意志」效果存在期间，被敌方命中，自动触发1次精准防御 (莉莉): stand in the enemy's way, it hits her
        return ObjectiveAction('take_hit')
    if has_word(text, '方向键') and has_word(text, '攻击'):
        # 按住任意方向键并连按攻击键，施放普攻连段中的移动射击 (西芙莉雅): walking and attacking at once
        return ObjectiveAction('move_chain', hold=CHAIN_FULL)
    if has_word(text, '闪避'):
        return ObjectiveAction('react', 'dodge')
    if has_word(text, '防御姿态') and has_word(text, '持续'):
        # 长按攻击键进入防御姿态，持续3秒或者被攻击后，松开攻击键，发动反击 (卡塔露, live 12-18)
        return ObjectiveAction('charge', 0, hold=HOLD_GUARD)
    if has_word(text, '招架') or has_word(text, '精准防御') or has_word(text, '防御姿态'):
        return ObjectiveAction('react', 'parry')
    if has_word(text, '星结合击') or has_word(text, '合击') or has_word(text, '架势槽'):
        return ObjectiveAction('kibo')
    if has_word(text, '奇波特技'):
        # 施放炎晶甲的奇波特技与忒拉拉的星鸣技，获得2枚火印记
        return ObjectiveAction('special', skill_first=has_word(text, '星鸣技'))
    skill_name = re.search(  # cn-only: Objective.words
        r'^(?:施放|使用|释放)?星鸣技(?:[或、]星决技)?(?:后|获得|[，,])', text)
    skill_first = bool(skill_name) and (
        has_word(text, '重击') or has_word(text, '蓄力') or has_word(text, '长按') or has_word(text, '连按'))
    if has_word(text, '蓄力'):
        return ObjectiveAction('charge', 3 if has_word(text, '普攻第三段') else 0, skill_first=skill_first)
    if has_word(text, '闪光后松开'):
        # 长按攻击键至闪光后松开 (佩佩): the release at the flash of a held attack
        return ObjectiveAction('charge', 0, hold=HOLD_FLASH, skill_first=skill_first)
    if has_word(text, '普攻第三段时') and has_word(text, '长按'):
        # 施放普攻第三段时，长按攻击键并保持 (艾妮丝): the third attack held
        return ObjectiveAction('heavy', 2, hold=HOLD_KEEP, skill_first=skill_first)
    if has_word(text, '投枪'):
        # 已获得「勇毅」效果时，长按攻击键触发1次投枪攻击 (夏儿): a long hold
        return ObjectiveAction('heavy', 0, hold=HOLD_THROW)
    if has_word(text, '重击') or text.endswith('长按') or has_word(text, '长按攻击键'):
        # A line wrapped after 长按 (普攻最后一段、星鸣技、星决技后，长按 / 攻击键，施放特殊重击, live 12-18)
        skill_after = bool(re.search(r'重击后[，,]施放[^，,]*星鸣技', text))  # cn-only: Objective.words
        return ObjectiveAction('heavy', _after(text), skill_first=skill_first, skill_after=skill_after)
    if has_word(text, '追击'):
        # 施放追击第一段后，继续看准时机点按攻击键 (法兰塔): taps in the follow-up's own timing
        return ObjectiveAction('chain', hold=FOLLOWUP_TAPS, gap=FOLLOWUP_GAP, skill_first=has_word(text, '星鸣技'))
    if has_word(text, '星决技') and not has_word(text, '星鸣技'):
        return ObjectiveAction('ultimate')
    if has_word(text, '星鸣技') and not has_word(text, '星决技'):
        return ObjectiveAction('skill')
    if has_any_word(text, '连按', '普攻连段', '普攻最后一段', '完整的'):
        return ObjectiveAction('chain', hold=CHAIN_FULL)
    found = re.search(r'普攻第([一二三四五六])段', text)  # cn-only: Objective.words
    if found:
        # 获得火印记后，施放普攻第五段，消耗火印记 (忒拉拉): the chain to that attack
        return ObjectiveAction('chain', hold=CN_DIGITS[found.group(1)])
    return None


class ObjectiveFight(CombatTechnique, MarkerWalk):
    """
    Mixin of Combat: a fight by hand whose 挑战目标 asks for moves. combat_manual_step does the move of the step on
    screen, the fight of Combat when the step asks for none.
    """
    # A step done is the progress here: a dummy can be hit for ever by the wrong move
    combat_combo_progress = False
    objective = None
    _objective_read_at = 0.
    _objective_moves = None
    _objective_walking = False

    def objective_reset(self):
        self.objective = None
        self._objective_read_at = 0.
        self._objective_moves = {}
        self._objective_walking = False
        self.marker_walk_reset()

    def objective_update(self):
        """
        Read the goal line on this frame if it is time

        Returns:
            Objective | None: The step now
        """
        now = time.time()
        every = OBJECTIVE_READ_EVERY
        if self.objective is not None:
            action = objective_action(self.objective.words)
            if action is not None and action.move == 'react':
                # Waiting for a wind-up: a read of the line takes 0.3-1 s, the ring shows for ~0.5 s
                every = OBJECTIVE_READ_REACT
        if now - self._objective_read_at < every:
            return self.objective
        self._objective_read_at = now
        if not self.match_white(OBJECTIVE_CHECK):
            return self.objective
        objective = read_objective(self.device.image)
        if objective is not None and not objective.same(self.objective):
            logger.attr('Objective', objective)
            self._objective_moves = {}
        if objective is not None:
            self.objective = objective
        return self.objective

    def _objective_due(self, move):
        now = time.time()
        if self._objective_moves is None:
            self._objective_moves = {}
        last = self._objective_moves.get(move, 0.)
        if now - last < MOVE_EVERY.get(move, 2.):
            return False
        self._objective_moves[move] = now
        return True

    def objective_step(self):
        """
        One look of a fight by hand driven by the goal line.

        Returns:
            str: The move done, '' if the step asks for none (the caller fights)
        """
        objective = self.objective_update()
        action = objective_action(objective.words) if objective is not None else None
        if action is None or action.move != 'walk':
            if self._objective_walking:
                self.marker_walk_release()
                self._objective_walking = False
        if action is None:
            return ''
        move = action.move
        if move == 'walk':
            self._objective_walking = True
            return f'walk:{self.marker_walk_step()}'
        if move == 'take_hit':
            # Close to the enemy, no move of her own but a hit now and then to keep it at her
            if self._objective_due('engage'):
                self.tech_chain(taps=1)
                return 'engage'
            return 'wait'
        if move == 'react':
            if action.arg in ('dodge', 'parry'):
                done = self.tech_react_window(action.arg)
            else:
                done = self.tech_react(action.arg)
            if done and '反击' in objective.words:
                # 触发完美闪避后，按攻击键进行极限反击 / 触发完美招架后，按攻击键进行反击: the attack right after
                self.tech_chain(taps=2)
            if action.arg in ('dodge', 'parry'):
                # Wait for the enemy's swing without keeping on hitting it: an enemy that is hit does not wind up
                # (live 12-17, 闪避反制's wolf lunged every 7 s at a character standing still, once in 4 min at one
                # attacking), one that was never hit does not come (once in 3 min): a hit now and then to keep it
                # coming
                if not done and self._objective_due('engage'):
                    self.tech_chain(taps=1)
                    return 'engage'
                return done or 'wait'
        if move == 'kibo':
            # Attacks fill the stance gauge to the joint point, then the joint button shows
            if self._objective_due('kibo') and self.tech_joint():
                return 'joint'
            return ''
        if move == 'ultimate' and not self.is_ultimate_ready():
            return ''
        if not self._objective_due(move):
            return ''
        if action.skill_first:
            self.tech_skill()
        if move == 'switch':
            self.tech_switch()
        elif move == 'skill':
            self.tech_skill()
        elif move == 'ultimate':
            self.tech_ultimate()
        elif move == 'heavy':
            if action.hold:
                self.tech_heavy(after=action.arg or 0, hold_ms=action.hold)
            else:
                self.tech_heavy(after=action.arg or 0)
            if action.skill_after:
                self.tech_skill()
        elif move == 'special':
            self.tech_kibo()
        elif move == 'charge':
            if action.hold:
                self.tech_charge(after=action.arg or 0, hold_ms=action.hold)
            else:
                self.tech_charge(after=action.arg or 0)
        elif move == 'chain':
            self.tech_chain(taps=action.hold or 6, gap_ms=action.gap or None)
        elif move == 'move_chain':
            self.tech_move_chain(taps=action.hold or 6)
        logger.info(f'Objective move: {move}{"" if action.arg is None else f" {action.arg}"}')
        return move

    def combat_manual_step(self):
        if self.objective_step():
            self.device.stuck_record_clear()
            return
        super().combat_manual_step()
