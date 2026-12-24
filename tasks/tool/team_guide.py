"""
奇波按攻略配: which kibo suits which character, read from the game's own texts, the way the guides reason.

The community guides (TapTap / Bilibili / NGA / 巴哈姆特 奇波搭配, read 2026-12-21) agree on one method, and every
part of it is in the game data:
- a kibo gives a squad its 奇波特技 (the signature skill: damage of its element, buffs, marks) and its 固定特性
  (passives, always on while it is carried);
- the damage dealer takes the kibo that raises its own damage: its element's damage or attack (提高暗属性友方攻击力,
  使自身与暗属性搭档暴击率提高), crit for a direct-damage dealer (源千代: 星云伊欧 / 怯影之翼, crit up to ~100 %),
  超限强度 for an overload dealer (涂山小玉 / 末音: 森彩灵蝶 / 电音花; overload does not crit);
- the supports carry what the damage dealer needs from the team: the marks it spends and nobody makes, a team-wide
  buff or a debuff on the enemy for its element (嗔怨坊: 敌方受到的暗与火属性伤害提高), healing when nobody heals;
- the kibo's element is the damage dealer's (优先确保主输出与核心奇波属性一致), the higher tier and the evolved form
  are stronger, and a kibo far below its character's level gives little: its buffs scale with its own stats.

So a kibo is profiled from its texts into effects (what, for whom, which element), a squad from its CharacterKits
(tasks/tool/team_plan.py), and every owned kibo is scored for every member; nothing is a hard-coded name, a kibo or
character added by a data update is placed by the same rules.
"""
from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from tasks.combat.keywords import CharacterKit, CombatSkill, KiboSpecial
from tasks.kibo.keywords import KiboSpecies
from tasks.tool.team_plan import _descriptions, profile_of

# element_type id -> the character of its name in the texts, and the mark icon name
ELEMENT_CHAR = {1: '火', 2: '风', 3: '地', 4: '木', 5: '冰', 6: '水', 7: '雷', 8: '光', 9: '暗'}
CHAR_ELEMENT = {v: k for k, v in ELEMENT_CHAR.items()}
ELEMENT_MARK = {1: 'fire', 2: 'wind', 3: 'earth', 4: 'wood', 5: 'ice', 6: 'water', 7: 'thunder', 8: 'light', 9: 'dark'}
MARK_ELEMENT = {v: k for k, v in ELEMENT_MARK.items()}
MARK_RE = re.compile(r'<img name="tex_icon_skilldesc_([a-z]+)"[^>]*>')
ELEMENTS = '火风地木冰水雷光暗'

# What one effect is worth to a damage dealer that profits from it, by stat
DAMAGE_WEIGHT = {
    'atk': 3.0, 'dmg': 3.0, 'vuln': 3.0, 'crit': 3.0, 'critdmg': 2.5, 'overload': 3.5, 'break': 1.0,
    'energy': 1.5, 'def': 0.3, 'heal': 0.3, 'shield': 0.3, 'taunt': 0.0,
}
# A direct-damage dealer does not use 超限强度, an overload dealer's overload hits do not crit
OVERLOAD_ONLY = {'overload'}
CRIT_ONLY = {'crit', 'critdmg'}
# What sustain is worth to the squad, once (a second healer adds little)
SUSTAIN_WEIGHT = {'heal': 2.0, 'shield': 1.2, 'def': 0.6, 'taunt': 0.4}
# A member that is no damage dealer profits this much of a damage buff on itself
SUPPORT_SHARE = 0.25
# The kibo's own damage: a buff only the kibo gets
KIBO_SELF_SHARE = 0.3
# Marks the squad's damage dealer spends: nobody else makes them / somebody does / it makes and holds them
MARK_MISSING, MARK_SPENT, MARK_HELD = 4.0, 1.5, 2.0
ELEMENT_MATCH_DPS, ELEMENT_MATCH_SELF = 1.5, 0.5
RARITY_WEIGHT = 0.8
EVOLUTION_WEIGHT = 0.7
# A usual buff of each kind, %: a bigger one counts more (up to 1.5 times), a smaller one less (down to 0.4)
USUAL_SIZE = {'atk': 15.0, 'dmg': 15.0, 'vuln': 10.0, 'crit': 10.0, 'critdmg': 20.0, 'overload': 15.0}
# A buff lasting this many seconds or less (after each 奇波特技) counts 0.7
SHORT_BUFF = 8.0
# A buff that stacks counts its average number of layers over a fight of this many seconds. A squad is chosen for the
# fights that are hard: the easy ones are over in about a minute whoever carries what, a boss takes three and more
FIGHT_SECONDS = 180.0
# Seconds between two layers, by what the text says adds one: 奇波特技 has the cooldown of the kibo's signature (this
# one when it has none), its two ordinary skills (奇波技能, cooldowns of 3 to 17 s) come about every 5 s together, and
# a hit, a mark or a second about every second
SIGNATURE_COOLDOWN = 24.0
SKILL_GAP = 5.0
HIT_GAP = 1.0
# The level rule of swap_allowed: a kibo at most this many levels below may still replace a kibo when its fit is
# this much higher; a kibo at or below this level, or below this share of its character's level, is replaced freely
SWAP_SLACK = 5
CLEARLY_BETTER = 1.5
LOW_KIBO_LEVEL = 10
LOW_KIBO = 0.5
# A kibo goes on the leveling queue when it fits this much better than the one chosen
QUEUE_GAIN = 2.0
# What the kibo a member carries counts extra: a swap has to gain more than a hair
KEEP_BONUS = 0.6
# Level: a kibo at the character's level counts full, a Lv.1 one this much of it
LEVEL_FLOOR = 0.25


@dataclass(frozen=True)
class Effect:
    # atk dmg vuln crit critdmg overload break energy heal shield def taunt mark
    stat: str
    # partner (the character carrying it), team, enemy (a debuff: profits whoever hits with that element), self
    scope: str
    # element_type id the effect is limited to (X属性搭档 / X属性友方 / X属性伤害), 0 for any
    element: int = 0
    # the mark icon name for stat 'mark'
    mark: str = ''
    # how big against a usual buff of its kind (see _magnitude)
    size: float = 1.0

    @property
    def key(self) -> tuple:
        return self.stat, self.scope, self.element, self.mark


@dataclass
class KiboProfile:
    name: str
    species: int
    element: Tuple[int, ...]
    rarity: int
    stage: int
    effects: List[Effect] = field(default_factory=list)


def _plain(text: str) -> str:
    text = MARK_RE.sub(lambda m: '{' + m.group(1) + '}', text)
    return re.sub(r'<[^>]+>', '', text)


# How a value scales with the kibo's own stats ("本奇波每有100点基础超限强度，额外提高{1}"): no effect of its own
SCALING_RE = re.compile(r'(本奇波|自身|赋予者)每有\d+点基础[^，。]*，?(额外提高[^，。]*)?'
                        r'|，增幅为[\d.]+%(本奇波|自身)基础[^，。]*')
# No buff either: the part of a stat a hit deals (每秒造成4%攻击力的火属性伤害), and what a trait takes away
# (自身造成的暴击伤害降低10%，自身与搭档的超限强度提高13%)
NO_BUFF_RE = re.compile(r'[\d.]+%(自身|本奇波)?攻击力的|(?:^|(?<=[，。；\n]))[^，。；\n]*降低[\d.]+%(?=[，。；\n]|$)')


def _clause_scope(clause: str, last: str) -> Tuple[str, int]:
    gate = re.search(rf'([{ELEMENTS}])属性(搭档|友方)', clause)
    element = CHAR_ELEMENT[gate.group(1)] if gate else 0
    if re.search(r'(敌方|持有者|目标)[^，。]{0,8}受到', clause):
        return 'enemy', element
    if '搭档' in clause:
        return 'partner', element
    if re.search(r'友方|全体|队伍|全队|领域内|范围内', clause):
        return 'team', element
    if '自身' in clause:
        return 'self', element
    return last, element


# The limit of a buff that stacks: 至多可叠加6层 / 最多叠加10层 / 最多累计6层, or 至多提高29% for all layers together
LAYERS_RE = re.compile(r'[至最]多可?(?:叠加|累计)(\d+)层')
TOTAL_RE = re.compile(r'[至最]多提高(\d+(?:\.\d+)?)%')


def _layers(clause: str, percent: float, cooldown: float) -> float:
    """
    Average layers of a stacking buff over a fight, 1.0 for a buff that does not stack.

    Each cast adds one layer and renews the others: 磷粉 lasts 30 s, stacks to 6 and comes with a skill of 24 s
    cooldown, with layers that run out one by one it never had more than 2.

    Args:
        clause:
        percent: what one layer gives
        cooldown: seconds between two 奇波特技 of the kibo
    """
    layers, total = LAYERS_RE.search(clause), TOTAL_RE.search(clause)
    if layers:
        limit = float(layers.group(1))
    elif total and percent:
        limit = float(total.group(1)) / percent
    else:
        return 1.0
    gap = cooldown if '奇波特技' in clause else SKILL_GAP if '奇波技能' in clause else HIT_GAP
    lasting = re.search(r'持续(\d+(?:\.\d+)?)秒', clause)
    if lasting and float(lasting.group(1)) < gap:
        # gone before the next one comes
        return 1.0
    # layer n is there from the n-th cast to the end
    count = max(int(round(limit)), 1)
    return max(sum(max(1 - n * gap / FIGHT_SECONDS, 0.0) for n in range(count)), 1.0)


def _magnitude(stat: str, clause: str, keyword: str, cooldown: float = SIGNATURE_COOLDOWN) -> float:
    """
    How big a buff is against a usual one: the first percentage after its keyword in the clause (times its layers when
    it stacks), 1.0 when the text gives none; a buff of a few seconds (after each 奇波特技) counts less than one that
    lasts.
    """
    size = 1.0
    at = clause.find(keyword) if keyword else -1
    if at >= 0 and stat in USUAL_SIZE:
        number = re.search(r'(\d+(?:\.\d+)?)%', clause[at:])
        if number:
            percent = float(number.group(1))
            percent *= _layers(clause, percent, cooldown)
            size = min(max(percent / USUAL_SIZE[stat], 0.4), 1.5)
    lasting = re.search(r'持续(\d+(?:\.\d+)?)秒', clause)
    if lasting and float(lasting.group(1)) <= SHORT_BUFF:
        size *= 0.7
    return round(size, 2)


def parse_effects(text: str, values: Sequence[str] = (), cooldown: float = SIGNATURE_COOLDOWN) -> List[Effect]:
    """
    Effects of one skill text: the buffs, debuffs, sustain and marks it gives and to whom.

    Args:
        text: the description
        values: the values of its {0}, {1} ... (SkillLevel.value of the highest level)
        cooldown: seconds between two 奇波特技 of the kibo, for the buffs that stack with each one

    >>> [e.stat for e in parse_effects('提高暗属性友方攻击力。「黑暗星云」：使持有者受到的暗属性伤害提高。')]
    ['atk', 'vuln']
    """
    plain = _plain(text)
    for i, value in enumerate(values):
        plain = plain.replace('{' + str(i) + '}', value)
    plain = NO_BUFF_RE.sub('', SCALING_RE.sub('', plain))
    out: List[Effect] = []
    scope = 'self'
    for clause in re.split(r'[。；\n]|，(?=并|随后|同时|之后|且)', plain):
        if not clause.strip():
            continue
        scope, gate = _clause_scope(clause, scope)

        def add(stat, sc=None, element=None, keyword='', mark=''):
            sc = scope if sc is None else sc
            element = gate if element is None else element
            out.append(Effect(stat, sc, element, mark, _magnitude(stat, clause, keyword, cooldown)))

        for mark in re.findall(r'获得\d+枚\{([a-z]+)\}', clause):
            add('mark', 'team' if scope in ('self', 'enemy') else scope, 0, mark=mark)
        if '提高' in clause or '增加' in clause:
            dmg = re.search(rf'造成的([{ELEMENTS}])?(?:与([{ELEMENTS}]))?属性?伤害', clause)
            vuln = re.search(rf'受到的([{ELEMENTS}])(?:与([{ELEMENTS}]))?属性伤害', clause)
            if vuln and scope == 'enemy':
                for ch in filter(None, vuln.groups()):
                    add('vuln', 'enemy', CHAR_ELEMENT[ch], '受到')
            elif scope == 'enemy' and '受到的伤害' in clause:
                add('vuln', 'enemy', 0, '受到')
            if '超限强度' in clause:
                add('overload', keyword='超限强度')
            if '暴击伤害' in clause:
                add('critdmg', keyword='暴击伤害')
            if '暴击率' in clause:
                add('crit', keyword='暴击率')
            atk = re.search(r'攻击力|攻击提高|攻击与', clause)
            if atk:
                add('atk', keyword=atk.group(0))
            if dmg and scope != 'enemy':
                elements = [CHAR_ELEMENT[ch] for ch in dmg.groups() if ch]
                for element in elements or [gate]:
                    add('dmg', element=element, keyword='造成的')
            if '架势' in clause and '效率' in clause and scope != 'enemy':
                add('break')
            if '能量' in clause:
                add('energy')
            if '防御力' in clause and scope != 'enemy':
                add('def')
        elif re.search(r'恢复[^，。]{0,4}能量', clause):
            add('energy')
        if re.search(r'恢复[^。]{0,16}生命值|治疗', clause) and scope in ('team', 'partner'):
            add('heal')
        if '护盾' in clause and scope in ('team', 'partner'):
            add('shield')
        if '嘲讽' in clause:
            add('taunt', 'self', 0)
    return out


def _skill_text(ident: int) -> Tuple[str, Tuple[str, ...]]:
    """The description of a skill at its highest level with a text, and the values of that level"""
    skill = CombatSkill.instances.get(ident)
    if skill is None or not skill.descriptions:
        return '', ()
    level, text = skill.descriptions[-1]
    values = ()
    for lv in skill.levels:
        if lv.value and lv.level >= level:
            values = tuple(lv.value.split('|'))
    return text, values


def _stage(species: KiboSpecies) -> int:
    stage, seen = 0, set()
    while species.evo_from and species.evo_from not in seen:
        seen.add(species.evo_from)
        species = KiboSpecies.instances.get(species.evo_from)
        if species is None:
            break
        stage += 1
    return stage


@lru_cache(maxsize=None)
def kibo_profile(name: str) -> Optional[KiboProfile]:
    """The profile of a kibo species by its name, None if no species of that name can fight"""
    species = [s for s in KiboSpecies.instances.values() if s.cn == name]
    specials = {k.id: k for k in KiboSpecial.instances.values()}
    for s in sorted(species, key=lambda s: (s.id not in specials, s.id)):
        special = specials.get(s.id)
        # tier 0: the kibo forms of characters (兰香子 198003), no kibo of the account
        if special is None or not s.rarity:
            continue
        p = KiboProfile(name=name, species=s.id, element=tuple(s.element), rarity=int(s.rarity), stage=_stage(s))
        cooldowns = [k.cool_down for k in map(CombatSkill.instances.get, special.signature) if k and k.cool_down]
        cooldown = min(cooldowns) / 1000 if cooldowns else SIGNATURE_COOLDOWN
        for ident in tuple(special.signature) + tuple(getattr(special, 'traits', ()) or ()):
            for effect in parse_effects(*_skill_text(ident), cooldown=cooldown):
                # the same buff told twice (the signature and the trait that explains it) is one buff, the bigger
                same = next((i for i, e in enumerate(p.effects) if e.key == effect.key), None)
                if same is None:
                    p.effects.append(effect)
                elif effect.size > p.effects[same].size:
                    p.effects[same] = effect
        return p
    return None


@dataclass
class Member:
    name: str
    element: int
    damage: bool
    overload: bool
    spends: set
    makes: set
    heals: bool
    level: int = 0


def member_of(name: str, level: int = 0) -> Optional[Member]:
    kit = CharacterKit.find_or_none(name)
    if kit is None:
        return None
    p = profile_of(kit)
    text = ' '.join(_plain(t) for t in _descriptions(kit))
    return Member(name=kit.cn, element=int(kit.element or 0), damage=p.is_damage,
                  overload=p.is_damage and '超限' in text, spends=set(p.spends), makes=set(p.makes), heals=p.heals,
                  level=level)


@dataclass
class Squad:
    members: List[Member]

    @property
    def dealers(self) -> List[Member]:
        return [m for m in self.members if m.damage]

    @property
    def main(self) -> Optional[Member]:
        """The damage dealer the squad is built around: the first one (team_plan puts it first)"""
        dealers = self.dealers
        return dealers[0] if dealers else None

    def mark_needs(self) -> Dict[str, float]:
        """Mark icon name -> what one more source of it is worth to the squad"""
        main = self.main
        if main is None:
            return {}
        made = set().union(*(m.makes for m in self.members if m is not main)) if len(self.members) > 1 else set()
        needs = {}
        for mark in main.spends:
            needs[mark] = MARK_MISSING if mark not in made else MARK_SPENT
        if not main.spends:
            for mark in main.makes:
                needs[mark] = MARK_HELD
        return needs

    def heals(self) -> bool:
        return any(m.heals for m in self.members)


def make_squad(names: Sequence[str], levels: Optional[Dict[str, int]] = None) -> Squad:
    levels = levels or {}
    members = [m for m in (member_of(n, levels.get(n, 0)) for n in names) if m is not None]
    # the damage dealer first, the stronger-built one when there are two
    members.sort(key=lambda m: (not m.damage, not m.overload and not m.spends and not m.makes))
    return Squad(members)


def _benefit(effect: Effect, member: Member, carrier: Member) -> float:
    """What `effect` of a kibo carried by `carrier` is worth for the damage of `member`"""
    if effect.scope == 'partner' and member is not carrier:
        return 0.0
    if effect.scope == 'self':
        return 0.0
    if effect.element and effect.element != member.element:
        return 0.0
    if effect.stat in OVERLOAD_ONLY and not member.overload:
        return 0.0
    weight = DAMAGE_WEIGHT.get(effect.stat, 0.0) * effect.size
    if effect.stat in CRIT_ONLY and member.overload:
        weight *= 0.3
    return weight if member.damage else weight * SUPPORT_SHARE


@dataclass
class Fit:
    score: float
    reasons: List[str]


def kibo_fit(kibo: str, carrier_name: str, squad: Squad) -> Fit:
    """
    What a kibo species is worth on `carrier_name` in `squad`, before its level.

    Returns:
        Fit: score (higher is better, < 0 for a kibo that cannot fight) and the reasons in words for the report
    """
    profile = kibo_profile(kibo)
    carrier = next((m for m in squad.members if m.name == carrier_name), None)
    if profile is None:
        return Fit(-1.0, ['不能出战'])
    if carrier is None:
        carrier = member_of(carrier_name) or Member(carrier_name, 0, False, False, set(), set(), False)
    reasons, score = [], 0.0
    sustain = {}
    needs = squad.mark_needs()
    marks_given = set()
    for e in profile.effects:
        if e.stat == 'mark':
            if e.mark in needs and e.mark not in marks_given:
                marks_given.add(e.mark)
                score += needs[e.mark]
                reasons.append(f'补{ELEMENT_CHAR.get(MARK_ELEMENT.get(e.mark, 0), "?")}印记')
            continue
        if e.stat in SUSTAIN_WEIGHT and e.scope in ('team', 'partner'):
            sustain[e.stat] = max(sustain.get(e.stat, 0.0), SUSTAIN_WEIGHT[e.stat] * (0.5 if squad.heals() else 1.0))
            continue
        if e.scope == 'self':
            score += DAMAGE_WEIGHT.get(e.stat, 0.0) * KIBO_SELF_SHARE * 0.3
            continue
        gained = sum(_benefit(e, m, carrier) for m in squad.members)
        if gained > 0:
            score += gained
            reasons.append(_reason(e))
    score += sum(sustain.values())
    reasons += [{'heal': '治疗', 'shield': '护盾', 'def': '防御', 'taunt': '嘲讽'}[k] for k in sustain]
    main = squad.main
    if main is not None and profile.element and profile.element[0] == main.element:
        score += ELEMENT_MATCH_DPS
        reasons.append(f'与主C同为{ELEMENT_CHAR.get(main.element, "")}属性')
    if profile.element and profile.element[0] == carrier.element:
        # a kibo of its carrier's element: the guides put 星云伊欧 on 源千代 herself (its trait helps its carrier)
        score += ELEMENT_MATCH_SELF
    score += RARITY_WEIGHT * min(profile.rarity, 6) + EVOLUTION_WEIGHT * profile.stage
    # the same reason twice reads as noise
    seen, unique = set(), []
    for r in reasons:
        if r not in seen:
            seen.add(r)
            unique.append(r)
    return Fit(round(score, 2), unique)


def _reason(e: Effect) -> str:
    who = {'partner': '搭档', 'team': '全队', 'enemy': '敌方'}.get(e.scope, '')
    element = ELEMENT_CHAR.get(e.element, '')
    what = {'atk': '攻击', 'dmg': '伤害', 'vuln': '易伤', 'crit': '暴击率', 'critdmg': '暴击伤害',
            'overload': '超限强度', 'break': '破架势', 'energy': '能量'}.get(e.stat, e.stat)
    if e.stat == 'vuln':
        return f'敌方{element}属性易伤'
    return f'{who}{element and element + "属性"}{what}'


def level_factor(level: int, reference: int) -> float:
    """A kibo at its character's level counts full, a lower one less (its buffs scale with its own stats)"""
    if level <= 0:
        # unknown level: counted like a kibo of half the character's level
        return LEVEL_FLOOR + (1 - LEVEL_FLOOR) * 0.5
    reference = max(reference, 1)
    return LEVEL_FLOOR + (1 - LEVEL_FLOOR) * min(level / reference, 1.0)


@dataclass(frozen=True)
class Owned:
    """One kibo of the account as the picker shows it"""
    house: int
    row: int
    col: int
    name: str
    level: int = 0
    # crowns above the icon (潜能 tiers), 0 if none read
    crown: int = 0
    home: bool = False

    @property
    def key(self) -> Tuple[int, int, int]:
        return self.house, self.row, self.col


def instance_score(kibo: Owned, carrier: str, squad: Squad, reference: int, by_fit: bool = False) -> float:
    fit = kibo_fit(kibo.name, carrier, squad)
    if fit.score < 0:
        return fit.score
    factor = 1.0 if by_fit else level_factor(kibo.level, reference)
    return round(fit.score * factor + 0.3 * kibo.crown, 3)


def swap_allowed(new: Owned, now: Optional[Owned], carrier: str, squad: Squad, level: int) -> bool:
    """
    If `new` may replace the kibo a member carries now. The owner (12-21): "给我配了一堆低级的" - a kibo is only
    swapped for one of at least its level, or one at most SWAP_SLACK levels below that fits clearly better; a member
    without a kibo, or with one of Lv.1 or far below its own level (LOW_KIBO of the character's level), takes the
    best right away. A better kibo of lower level goes on the leveling queue instead (guide_targets).
    """
    if now is None or new.key == now.key:
        return True
    if now.level <= max(LOW_KIBO_LEVEL, int(level * LOW_KIBO)) or kibo_fit(now.name, carrier, squad).score < 0:
        return True
    if new.level >= now.level:
        return True
    if new.level >= now.level - SWAP_SLACK:
        return kibo_fit(new.name, carrier, squad).score >= kibo_fit(now.name, carrier, squad).score + CLEARLY_BETTER
    return False


def guide_assign(names: Sequence[str], owned: Iterable[Owned], levels: Optional[Dict[str, int]] = None,
                 top: int = 8, current: Optional[Dict[str, Optional[Owned]]] = None,
                 by_fit: bool = False) -> Dict[str, Optional[Owned]]:
    """
    The best kibo for each member of a squad, none twice: every combination of each member's best `top` kibo is
    tried, the damage dealer's share counts a little more (the guides build around it).

    Args:
        names: members, slot order
        owned: kibo free to take (the ones other squads keep or the player keeps out already removed)
        levels: character levels, the reference a kibo's level is measured against
        current: member -> the kibo it carries now (found in `owned`): only swapped by swap_allowed(), kept when
            nothing is allowed and when nothing beats it by KEEP_BONUS (no churn over a hair); None to choose freely
        by_fit: rank by fit alone, the level left out (the leveling queue: which kibo is worth raising)

    Returns:
        dict[str, Owned | None]: member -> kibo, None when nothing that can fight is left (or the member keeps a
            kibo `owned` does not hold)
    """
    levels = levels or {}
    current = current or {}
    squad = make_squad(names, levels)
    pool = list(owned)
    ranked = {}
    for name in names:
        reference = levels.get(name) or 80
        now = current.get(name)
        if now is not None and not any(k.key == now.key for k in pool):
            now = None
        allowed = [k for k in pool if current.get(name) is None or swap_allowed(k, now, name, squad, reference)]
        if current.get(name) is not None and now is None:
            # it carries a kibo the scan did not tell: only a kibo of a clearly higher level replaces it
            allowed = [k for k in allowed if k.level >= current[name].level]
        scored = [(instance_score(k, name, squad, reference, by_fit)
                   + (KEEP_BONUS if now is not None and k.key == now.key else 0.0), k) for k in allowed]
        scored = [s for s in scored if s[0] > 0 or (now is not None and s[1].key == now.key)]
        scored.sort(key=lambda s: (-s[0], -s[1].level, s[1].key))
        options = scored[:top]
        if now is not None and not any(k.key == now.key for _, k in options):
            options.append((instance_score(now, name, squad, reference, by_fit) + KEEP_BONUS, now))
        ranked[name] = options + [(-0.5 if now is not None else 0.0, None)]
    main = squad.main.name if squad.main else ''
    best, best_total = {n: None for n in names}, -1e9
    for combo in itertools.product(*(ranked[n] for n in names)):
        keys = [k.key for _, k in combo if k is not None]
        if len(keys) != len(set(keys)):
            continue
        # a member left with nothing keeps its kibo: nobody else may take that one then
        kept = {current[n].key for n, (_, k) in zip(names, combo) if k is None and current.get(n) is not None}
        if kept & set(keys):
            continue
        total = sum(s * (1.2 if n == main else 1.0) for n, (s, _) in zip(names, combo))
        if total > best_total:
            best_total = total
            best = {n: k for n, (_, k) in zip(names, combo)}
    return best


def guide_targets(names: Sequence[str], owned: Iterable[Owned], levels: Optional[Dict[str, int]],
                  chosen: Dict[str, Optional[Owned]]) -> Dict[str, Owned]:
    """
    The leveling queue of a squad: the kibo the guide picks by fit alone (the level left out) where a kibo of higher
    level was chosen instead, the one that gains the most only (raising a kibo costs a lot of kibo EXP), and only when
    it fits clearly better (QUEUE_GAIN). It is swapped in by a later run once its level is high enough.

    Returns:
        dict[str, Owned]: member -> kibo to raise, one entry at most
    """
    levels = levels or {}
    squad = make_squad(names, levels)
    free = guide_assign(names, owned, levels, by_fit=True)
    carried = {k.key for k in chosen.values() if k is not None}
    best, best_gain = None, QUEUE_GAIN
    for name in names:
        want, got = free.get(name), chosen.get(name)
        if want is None or want.key in carried or (got is not None and want.level >= got.level):
            # a squadmate carries it already, or nothing waits for a level
            continue
        gain = kibo_fit(want.name, name, squad).score - (kibo_fit(got.name, name, squad).score if got else 0.0)
        if gain >= best_gain:
            best, best_gain = (name, want), gain
    return {best[0]: best[1]} if best else {}


def explain(name: str, kibo: str, names: Sequence[str]) -> str:
    """Why `kibo` suits `name` in the squad `names`, in a few words for the log and the report"""
    fit = kibo_fit(kibo, name, make_squad(names))
    return '、'.join(fit.reasons[:4]) or '阶别高'
