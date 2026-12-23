"""Kibo for a squad from the marks the squad spends."""
from tasks.planner.model import AVATAR
from tasks.tool.team import parse_names, resolve_card_names
from tasks.tool.team_kibo import kibo_assign, kibo_score, squad_needs

OWNED = ['森彩灵蝶', '小浮蝶', '摩空球', '驮驮龙', '浮云', '音霸蛙', '雷灵苞', '电音花', '水岩卫', '蓬尾狐']


def test_missing_marks_are_the_ones_the_damage_dealer_spends_and_nobody_makes():
    # 末音 spends thunder and wind; 莉莉 makes wind, nobody makes thunder
    needs = squad_needs(('末音', '兰香子', '莉莉'))
    assert needs['missing'] == {'thunder'}
    # 涂山小玉's light comes from 枫糖 and its wind from 米砂: nothing is missing
    assert squad_needs(('涂山小玉', '米砂', '枫糖'))['missing'] == set()


def test_the_kibo_that_brings_a_missing_mark_wins_for_the_damage_dealer():
    squad = ('末音', '兰香子', '莉莉')
    assert kibo_score('音霸蛙', '末音', squad) > kibo_score('驮驮龙', '末音', squad)
    assignment = kibo_assign(squad, OWNED)
    assert assignment['末音'] in ('音霸蛙', '雷灵苞', '电音花')
    assert len({v for v in assignment.values() if v}) == len([v for v in assignment.values() if v])


def test_a_damage_dealer_with_both_marks_covered_takes_the_kibo_of_those_elements():
    assignment = kibo_assign(('涂山小玉', '米砂', '枫糖'), OWNED)
    assert assignment['涂山小玉'] == '森彩灵蝶'


def test_unknown_kibo_and_empty_pools_leave_a_member_without_one():
    assert kibo_score('不存在的奇波', '末音', ('末音',)) < 0
    assert kibo_assign(('末音', '兰香子'), []) == {'末音': None, '兰香子': None}


def test_names_are_read_forgivingly():
    assert parse_names('涂山小玉，米砂, 枫糖、 ') == ['涂山小玉', '米砂', '枫糖']
    # The stream slips a character (夏儿 -> 复儿), the one text of no character is the player's avatar
    names = resolve_card_names(['末音', 'Wanderer', '涂山小王', '复儿', '米蒂', ''])
    assert names == ['末音', AVATAR, '涂山小玉', '夏儿', '米蒂', '']
    # Two cards that read the same character are not both given to it
    assert resolve_card_names(['末音', '末音']).count('末音') == 1


def test_a_damage_dealer_that_spends_no_mark_wants_more_of_its_own():
    # 源千代 makes 暗印记 and spends none: a held 暗印记 raises the team's damage, a dark kibo adds to them
    squad = ('源千代', '兰香子', '星临者')
    needs = squad_needs(squad)
    assert needs['spent'] == set() and needs['held'] == {'dark'}
    assert kibo_score('夜蝠', '源千代', squad) > kibo_score('驮驮龙', '源千代', squad)
    assignment = kibo_assign(squad, OWNED + ['夜蝠', '笑面蝠', '影蝠'])
    assert {assignment[n] for n in squad} == {'夜蝠', '笑面蝠', '影蝠'}
    # A squad with a mark spender keeps wanting the missing marks only
    assert squad_needs(('末音', '兰香子', '莉莉'))['held'] == set()


def test_the_wanted_kibo_go_to_the_members_first_in_their_order_the_higher_level_first():
    from tasks.tool.team_guide import Owned
    from tasks.tool.team_kibo import TAUNT_KIBO, prefer_kibo

    pool = [Owned(name=n, level=lv, house=1, row=0, col=i, home=False)
            for i, (n, lv) in enumerate([('目绒兔', 80), ('水岩灵', 60), ('叶冠驼', 30), ('叶冠驼', 55)])]
    got = prefer_kibo(['涂山小玉', '兰香子', '莉莉'], pool, TAUNT_KIBO)
    assert {m: (k.name, k.level) for m, k in got.items()} == {
        '涂山小玉': ('叶冠驼', 55), '兰香子': ('叶冠驼', 30), '莉莉': ('水岩灵', 60)}
    assert prefer_kibo(['涂山小玉'], pool, ()) == {}
