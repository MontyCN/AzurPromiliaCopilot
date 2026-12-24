import re
from dataclasses import dataclass
from typing import NamedTuple, Optional, Tuple

from module.ocr.keyword import Keyword


class KitSlot(NamedTuple):
    """A skill slot of a character's kit"""
    # The game's slot number (hero_battle_info.skillList 'slot#skill'), 1 for the attack
    slot: int
    # attack, heavy_attack, skill (星鸣技), ultimate (星决技), command_kibo, dodge_forward, dodge_back, limit_evade,
    # double_jump, exit / entry (星携技, 离场 / 入场时触发), dodge_attack, extreme_counter, coop, counter (反制),
    # aerial; '' for a slot of unknown role
    role: str
    # CombatSkill id
    skill: int


class SkillLevel(NamedTuple):
    """A level of a skill (skill_level)"""
    level: int
    # Cooldown (ms) and energy as the skill page shows them at this level
    cool_down: int
    sp_cost: int
    # The values of {0}, {1} ... in the description, '|' between them
    value: str
    # The level its description is kept at: the first one with the same text, 0 if the client has none
    text_level: int


@dataclass(repr=False, eq=False)
class CombatSkill(Keyword):
    """A skill of a character's kit or of a kibo special, with the combat logic of skillsub_logic"""

    skill_type: int
    display_type: int
    # skill.skillElement (element_type id), 0 if none
    element: int
    # skill.parentSkill, 0 if none
    parent: int
    # Battle HUD icon (skill.battleSkillIcon, else skill.icon) and its template, '' if the client has none
    icon: str
    icon_file: str
    # skillsub_logic: cooldown (ms), its charges (段数) and the charges at the start, the cooldown at the start,
    # the hint time, energy cost (0: none), input trigger type, hold time out (ms), interrupt priority
    cool_down: int
    cool_down_count: int
    cool_down_count_default: int
    cool_down_default: int
    cool_down_hint: int
    sp_cost: int
    input_trigger_type: int
    hold_trigger_time: int
    priority: int
    logic_type: int
    # skillsub_logic.skillTag: 1 attack, 2 heavy attack, 3 skill, 4 ultimate, 5 command kibo, 6 dodge, 8 exit,
    # 9 aerial, 10 dodge attack, 11 extreme counter, 12 limit evade, 14 kibo signature, 15 kibo joint strike,
    # 17 coop, 18 / 19 counter, 22 entry ('|' between several)
    tag: str
    levels: Tuple[SkillLevel, ...]
    # Descriptions by the first level that has them: ((level, text), ...), {0} .. are the values of each level
    descriptions: Tuple[Tuple[int, str], ...] = ()

    def level(self, level) -> Optional[SkillLevel]:
        for step in self.levels:
            if step.level == level:
                return step
        return None

    def description(self, level=1) -> str:
        """Description shown at `level`, '' if the client has none"""
        step = self.level(level)
        source = step.text_level if step else 0
        for text_level, text in self.descriptions:
            if text_level == source:
                return text
        return ''


@dataclass(repr=False, eq=False)
class CharacterKit(Keyword):
    """
    The combat kit of a playable character (hero with a hero_battle_info row): elements, position, slots.
    Id domains: element / sub_element are Element (element_type) ids, position a profession id.
    """

    element: int
    # 0 if none
    sub_element: int
    position: int
    # Name of the position (profession): 爆发, 破坏, 猛攻, 增幅, 赋予
    position_name: str
    # 'female' (199001) / 'male' (199002) for the two avatars, '' for the others
    gender: str
    rarity: int
    battle_info: int
    # Other hero_battle_info rows of the character (hero * 100 + n)
    battle_info_variants: Tuple[int, ...]
    slots: Tuple[KitSlot, ...]
    # The swap skill: 'entry' (入场时触发) or 'exit' (离场时触发)
    swap: str
    # hero_battle_info._LimitEvade, 0 if none
    limit_evade: int
    # Battle HUD portrait templates per clothing: ((clothing id, file), ...); the avatars have none in the client
    portraits: Tuple[Tuple[int, str], ...] = ()

    def slot(self, role) -> Optional[KitSlot]:
        for slot in self.slots:
            if slot.role == role:
                return slot
        return None

    def skill(self, role) -> Optional[CombatSkill]:
        """The skill in the slot of a role, e.g. kit.skill('ultimate')"""
        slot = self.slot(role)
        return CombatSkill.find_or_none(slot.skill) if slot else None

    @property
    def swap_skill(self) -> Optional[CombatSkill]:
        return self.skill(self.swap) if self.swap else None

    @property
    def element_keyword(self) -> 'Element':
        return Element.find(self.element)


@dataclass(repr=False, eq=False)
class KiboSpecial(Keyword):
    """A kibo's special skills, named after the kibo (pet id): its signature skill (专属技能, the kibo ultimate) and
    its joint strike (合击)"""

    # CombatSkill ids
    signature: Tuple[int, ...]
    joint: Tuple[int, ...]
    # The battle HUD's kibo button: the battle icon of the signature skill (PetUltra) and its template
    button_icon: str
    button_icon_file: str
    # The joint strike's battle icon, the same for every kibo
    joint_icon: str = ''
    # CombatSkill ids of its fixed traits (固定特性), the passives every kibo of the species has while carried
    traits: Tuple[int, ...] = ()


@dataclass(repr=False, eq=False)
class Element(Keyword):
    """An element (element_type): 1 火 2 风 3 地 4 木 5 冰 6 水 7 雷 8 光 9 暗, 0 无属性. cn is e.g. '火属性'"""

    # Short name, e.g. '火'
    abbr: str
    # Damage modifier against each defending element, ‱: ((element, value), ...)
    restraint: Tuple[Tuple[int, int], ...]
    kibo_restraint: Tuple[Tuple[int, int], ...] = ()

    def against(self, defender) -> int:
        """Damage modifier in ‱ when this element hits `defender` (an element id)"""
        return dict(self.restraint).get(defender, 0)

    @property
    def mark(self) -> Optional['ElementMark']:
        for mark in ElementMark.instances.values():
            if mark.element == self.id:
                return mark
        return None


@dataclass(repr=False, eq=False)
class ElementMark(Keyword):
    """
    An element mark (印记, common_annotation 1-9, its own ids: 1 风 2 水 3 火 4 地 5 木 6 冰 7 雷 8 光 9 暗), e.g.
    风印记, with the Element it belongs to
    """

    # Element (element_type) id
    element: int
    # What holding marks does, what spending them does (the two lines of the annotation)
    held: str
    spent: str
    # Colour of the mark's name, e.g. 'd2915d'
    color: str


@dataclass(repr=False, eq=False)
class DungeonObjective(Keyword):
    """
    A 挑战目标 text of the dungeon HUD from the game's words table (dungeon_show_<n>), e.g. 切换角色，施放入场型星携技
    {0}/{1}: the steps of 入门训练 and the goals of other stages; {n} is a number
    """

    # Title of the words row, e.g. 'dungeon_show_86'
    key: str

    def pattern(self, lang='cn') -> re.Pattern:
        """The text as a regular expression, each {n} a number group, punctuation and spaces optional"""
        out = []
        for part in re.split(r'(\{\d+\})', self.text(lang)):
            if re.fullmatch(r'\{\d+\}', part):
                out.append(r'(\d+)')
                continue
            for char in part:
                out.append(r'\W?' if not char.isalnum() else re.escape(char))
        return re.compile(''.join(out))
