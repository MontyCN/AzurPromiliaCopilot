"""奇波按攻略配: kibo profiled from their texts, scored for each member of a squad, assigned by level too."""
from tasks.tool.team_guide import (
    Owned,
    guide_assign,
    kibo_fit,
    kibo_profile,
    level_factor,
    make_squad,
    parse_effects,
)

DARK = ('源千代', '兰香子', '星临者')
WIND = ('涂山小玉', '米砂', '枫糖')
THUNDER = ('末音', '兰香子', '莉莉')


def stats(text, values=()):
    return [(e.stat, e.scope, e.element) for e in parse_effects(text, values)]


def test_effects_say_what_for_whom_and_which_element():
    # 星云伊欧: dark attack for dark allies, and a debuff that makes the enemy take more dark damage
    text = ('连续攻击敌方，对敌方造成<color=#7d5bbc>暗属性伤害</color>。提高暗属性友方攻击力，并赋予敌方「黑暗星云」'
            '效果。\n「黑暗星云」：使持有者受到的暗属性伤害提高。')
    assert stats(text) == [('atk', 'team', 9), ('vuln', 'enemy', 9)]
    # 怯影之翼: crit for itself and a dark partner only
    assert stats('使自身与暗属性搭档暴击率提高，连续攻击敌方，造成暗属性伤害') == [('crit', 'partner', 9)]
    # a mark for the whole team
    assert stats('使友方全体获得1枚<img name="tex_icon_skilldesc_wood" width=24 height=24>木印记。') == [
        ('mark', 'team', 0)]
    # how a value scales with the kibo's own stats is no buff of its own
    assert stats('每层使持有者造成的火属性伤害提高0.3%，赋予者每有100点基础超限强度，额外提高0.2%') == [
        ('dmg', 'self', 1)]


def test_buff_sizes_come_from_the_numbers_of_the_text():
    small = parse_effects('施放奇波特技时，自身与搭档恢复15%生命值上限的生命值，并使暴击率提高4%，持续5秒。')
    crit = next(e for e in small if e.stat == 'crit')
    # 4 % for 5 seconds is far below a usual 10 % crit buff
    assert crit.size < 0.5
    # placeholders take the values of the highest level
    big = parse_effects('使风属性搭档的超限强度提高{0}', ('27%',))
    assert big[0].stat == 'overload' and big[0].size == 1.5


def test_a_buff_that_stacks_counts_its_layers_over_a_fight():
    def size(text, stat, cooldown=24.0):
        return next(e.size for e in parse_effects(text, cooldown=cooldown) if e.stat == stat)

    # one layer with each 奇波特技: 6 layers of 1.7 % are not there at the start, 10.2 % would be 0.68
    dust = '施放奇波特技后，自身与搭档的攻击力提高1.7%，至多可叠加6层，持续30秒。'
    assert 0.4 < size(dust, 'atk') < 0.68
    # a skill that comes sooner stacks sooner, one that comes after the buff ran out never does
    assert size(dust, 'atk', cooldown=12.0) > size(dust, 'atk')
    assert size(dust, 'atk', cooldown=40.0) == 0.4
    # the limit given for all layers together, no duration
    splash = '自身施放奇波特技后，友方全体造成的水属性伤害提高2.9%，至多提高29%。'
    assert 0.6 < size(splash, 'dmg') < 1.0
    # the ordinary skills come much more often
    crystal = '自身每次施放奇波技能，使友方全体超限强度提高1.3%，持续30秒，最多叠加10层'
    assert 0.6 < size(crystal, 'overload') < 0.87
    # what does not stack is the number of the text
    assert size('使风属性搭档的超限强度提高12%，持续30秒', 'overload') == 0.8
    # 24 % is the limit already, not one layer of it
    assert size('自身每秒提高0.6%攻击力与防御力，至多提高24%，离场时清除此增幅。', 'atk') == 1.5


def test_a_direct_damage_dealer_wants_crit_and_its_element_not_overload():
    squad = make_squad(DARK)
    assert squad.main.name == '源千代' and not squad.main.overload
    # the guides: 星云伊欧 / 怯影之翼 / 黑白无安 on 源千代's team, the bats and the low-tier chickens far below
    for good in ('星云伊欧', '怯影之翼', '黑白无安'):
        assert kibo_fit(good, '源千代', squad).score > kibo_fit('影蝠', '源千代', squad).score
        assert kibo_fit(good, '源千代', squad).score > kibo_fit('菜鸡', '源千代', squad).score + 5
    # overload is of no use to her
    assert kibo_fit('森彩灵蝶', '源千代', squad).score < kibo_fit('星云伊欧', '源千代', squad).score


def test_a_partner_only_buff_belongs_on_the_damage_dealer():
    squad = make_squad(DARK)
    assert kibo_fit('怯影之翼', '源千代', squad).score > kibo_fit('怯影之翼', '兰香子', squad).score


def test_an_overload_dealer_takes_overload_of_its_element():
    squad = make_squad(WIND)
    assert squad.main.overload
    assert kibo_fit('森彩灵蝶', '涂山小玉', squad).score > kibo_fit('黑白无安', '涂山小玉', squad).score
    best = max(('森彩灵蝶', '摩空球', '驮驮龙', '菜鸡', '火花雀'), key=lambda k: kibo_fit(k, '涂山小玉', squad).score)
    assert best == '森彩灵蝶'


def test_a_missing_mark_counts_for_the_squad():
    squad = make_squad(THUNDER)
    # nobody makes 雷印记 for 末音: a thunder-mark kibo beats a same-tier one without
    assert kibo_fit('电音花', '末音', squad).score > kibo_fit('驮驮龙', '末音', squad).score


def test_profiles_skip_what_cannot_fight():
    assert kibo_profile('不存在的奇波') is None
    assert kibo_fit('不存在的奇波', '源千代', make_squad(DARK)).score < 0


def test_level_counts_a_kibo_far_below_its_character_little():
    assert level_factor(80, 80) == 1.0
    assert level_factor(1, 80) < 0.3
    assert level_factor(40, 80) < level_factor(60, 80)


def test_assignment_prefers_fitting_kibo_of_high_level_and_never_one_twice():
    owned = [
        Owned(1, 0, 0, '星云伊欧', 70), Owned(1, 0, 1, '怯影之翼', 60), Owned(1, 0, 2, '黑白无安', 65),
        Owned(1, 0, 3, '菜鸡', 80), Owned(1, 0, 4, '火花雀', 80), Owned(1, 0, 5, '影蝠', 31),
    ]
    got = guide_assign(DARK, owned, {'源千代': 80, '兰香子': 80, '星临者': 80})
    assert {k.name for k in got.values()} == {'星云伊欧', '怯影之翼', '黑白无安'}
    # 幽暗氛围 of 星云伊欧 raises the dark damage of its carrier: the guides put it on 源千代 too
    assert got['源千代'].name == '星云伊欧'
    assert len({k.key for k in got.values()}) == 3
    # without it the partner-only crit goes to the damage dealer
    got = guide_assign(DARK, owned[1:], {'源千代': 80, '兰香子': 80, '星临者': 80})
    assert got['源千代'].name == '怯影之翼'


def test_what_a_trait_takes_away_or_scales_with_is_no_buff():
    def effects(text):
        return [(e.stat, e.scope, e.element, e.size) for e in parse_effects(text)]

    assert effects('自身造成的暴击伤害降低10%，自身与搭档的超限强度提高13%。') == [('overload', 'partner', 0, 0.87)]
    # 30% of its defence is no buff of 30%
    assert effects('提高地属性友方攻击力，增幅为30%本奇波基础防御力。') == [('atk', 'team', 3, 1.0)]
    assert effects('自身防御力提高18%，受到伤害时，对敌方赋予「燃烧」效果，每秒造成4%攻击力的火属性伤害。') == [
        ('def', 'self', 0, 1.0)]


def test_a_fitting_kibo_of_level_one_loses_to_a_decent_one_at_the_character_level():
    owned = [Owned(1, 0, 0, '星云伊欧', 1), Owned(1, 0, 1, '笑面蝠', 75)]
    got = guide_assign(('源千代',), owned, {'源千代': 80})
    assert got['源千代'].name == '笑面蝠'


def test_two_of_a_species_take_the_higher_level_first():
    owned = [Owned(1, 0, 0, '黑白无安', 20), Owned(2, 1, 3, '黑白无安', 70)]
    got = guide_assign(('源千代',), owned, {'源千代': 80})
    assert got['源千代'].level == 70


def test_nothing_left_gives_none():
    assert guide_assign(DARK, []) == {n: None for n in DARK}
