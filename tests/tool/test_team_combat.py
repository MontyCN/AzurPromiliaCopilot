"""The combat preset: the strongest trio by level in the squad after the growth squads, switched in and back."""
from types import SimpleNamespace

import pytest

from module.config.config_file import ConfigFile
from tasks.combat.keywords import CharacterKit
from tasks.tool import team as team_module
from tasks.tool.team import TeamSet, combat_pending, combat_slot, kibo_taken
from tasks.tool.team_plan import combat_squad, plan_squads, profile_of

# The roster TeamSet read on 2026-12-12
ROSTER = {
    '涂山小玉': 70, '末音': 70, '星临者': 70, '忒拉拉': 30, '枫糖': 30, '莉莉': 12, '兰香子': 8, '佩佩': 1,
    '米砂': 1, '夏儿': 1, '芃芃': 1, '西芙莉雅': 1, '米蒂': 1, '卡塔露': 1, '艾妮丝': 1, '诺诺': 1,
}


def test_the_combat_squad_is_the_three_highest_levels_damage_dealers_first():
    squad = combat_squad(ROSTER)
    assert set(squad) == {'涂山小玉', '末音', '星临者'}
    # 星临者 (the avatar, 增幅) after the two damage dealers
    assert squad[-1] == '星临者'
    # It takes both Lv.70 damage dealers, the growth squads split them
    assert {s[0] for s in plan_squads(ROSTER, 2)} == {'涂山小玉', '末音'}


def test_equal_levels_are_settled_by_what_the_trio_makes_together():
    # Two Lv.30 for the last seat: 枫糖 (增幅, feeds 涂山小玉's light) beats 忒拉拉, a third damage dealer
    squad = combat_squad({'涂山小玉': 70, '末音': 70, '忒拉拉': 30, '枫糖': 30, '莉莉': 12})
    assert set(squad) == {'涂山小玉', '末音', '枫糖'}
    assert not profile_of(CharacterKit.find_or_none('枫糖')).is_damage


def test_levels_come_first_and_the_plan_follows_the_roster():
    # A character raised past the others takes a seat on the next run, no name is fixed
    raised = {**ROSTER, '莉莉': 75}
    assert '莉莉' in combat_squad(raised)
    assert '星临者' not in combat_squad(ROSTER, exclude=['星临者'])
    assert combat_squad({'末音': 70, '莉莉': 12}) == ('末音', '莉莉')
    assert combat_squad({}) == ()


def test_the_combat_preset_is_the_squad_after_the_growth_squads():
    assert combat_slot(2) == 3
    assert combat_slot(3) == 4
    assert combat_slot(1) == 2
    assert combat_slot(9) == 4


def test_the_kibo_of_the_other_squads_are_kept_away():
    state = {'kibo': {'1': {'涂山小玉': '森彩灵蝶', '米砂': None}, '2': {'末音': '乐乐蛙', '莉莉': '乐乐蛙'},
                      '3': {'末音': '音霸蛙'}}}
    assert sorted(kibo_taken(state, 3)) == ['乐乐蛙', '乐乐蛙', '森彩灵蝶']
    assert kibo_taken({}, 3) == []


class FakeTeam:
    """TeamSet.team_combat with the UI steps replaced by a record of them."""

    def __init__(self, tmp_path, monkeypatch, active=2, fill=True, squads=2):
        self.file = ConfigFile('test', 'team', folder=str(tmp_path))
        monkeypatch.setattr(team_module, 'team_file', lambda _name: self.file)
        # tasks/combat/squad_record.py: the levels the fights are weighed against
        self.record = [60, 60, 60]
        self.saved = []
        monkeypatch.setattr(team_module.squad_record, 'squad_levels', lambda _name: self.record)
        monkeypatch.setattr(team_module.squad_record, 'squad_save', lambda _name, levels: self.saved.append(levels))
        self.ui = TeamSet.__new__(TeamSet)
        values = {'Squads': squads, 'Exclude': '', 'Kibo': True}
        self.ui.config = SimpleNamespace(
            config_name='test', cross_get=lambda task, group, arg, default=None: values.get(arg, default))
        self.steps = []
        self.active = active
        ui = self.ui
        ui.team_land = lambda: self.steps.append('land') or True
        ui.team_goto = lambda: self.steps.append('team') or True
        ui.ui_goto_main = lambda: self.steps.append('main')
        ui.team_keep_frame = lambda tag: None
        ui.team_squad_active = lambda: self.active
        ui.team_squad_select = lambda index: self.steps.append(f'select{index}') or True

        def activate():
            self.steps.append('activate')
            return True

        def combat_fill(slot, state, **kw):
            self.steps.append(f'fill{slot}')
            if fill:
                state.setdefault('combat', {}).update(names=['涂山小玉', '末音', '星临者'], kibo={})
                state['roster'] = ROSTER
                state['planned'] = [['涂山小玉', '米砂', '枫糖'], ['末音', '兰香子', '莉莉']]
            return fill

        ui.team_squad_activate = activate
        ui.team_combat_fill = combat_fill

    @property
    def state(self):
        return self.file.load()


def test_switch_in_remembers_the_active_squad_and_back_restores_it(tmp_path, monkeypatch):
    team = FakeTeam(tmp_path, monkeypatch, active=2)
    assert team.ui.team_combat(True)
    assert team.steps == ['land', 'team', 'fill3', 'activate', 'main']
    assert team.state['combat']['restore'] == 2 and team.state['combat']['slot'] == 3
    assert combat_pending('test') == 2
    # The squad record follows the active squad: the trio now, squad 2 of the growth plan after
    assert team.saved == [[70, 70, 70]]
    assert team.state['combat']['restore_levels'] == [70, 8, 12]
    team.steps.clear()
    assert team.ui.team_combat(False)
    assert team.steps == ['land', 'team', 'select2', 'activate', 'main']
    assert team.saved[-1] == [70, 8, 12]
    assert team.state['combat']['restore'] == 0 and combat_pending('test') == 0
    # Nothing to go back to: no landing, no page
    team.steps.clear()
    assert team.ui.team_combat(False)
    assert team.steps == []


def test_a_run_cut_short_keeps_the_squad_to_go_back_to(tmp_path, monkeypatch):
    team = FakeTeam(tmp_path, monkeypatch, active=2)
    team.ui.team_combat(True)
    # The next sweep finds the combat preset still active: it is refreshed, not activated again, and the squad
    # from before stays the one to go back to
    team.active = 3
    team.steps.clear()
    assert team.ui.team_combat(True)
    assert team.steps == ['land', 'team', 'fill3', 'main']
    assert team.state['combat']['restore'] == 2


def test_growth_squads_three_put_the_combat_preset_in_squad_four(tmp_path, monkeypatch):
    team = FakeTeam(tmp_path, monkeypatch, active=1, squads=3)
    assert team.ui.team_combat(True)
    assert 'fill4' in team.steps and team.state['combat']['restore'] == 1


def test_a_squad_outside_the_growth_plan_gets_back_the_record_from_before(tmp_path, monkeypatch):
    # Squad 4 is the player's own: its levels are the record grow read before the switch
    team = FakeTeam(tmp_path, monkeypatch, active=4)
    team.record = [55, 50, 48]
    assert team.ui.team_combat(True)
    assert team.saved == [[70, 70, 70]]
    assert team.ui.team_combat(False)
    assert team.saved[-1] == [55, 50, 48]


@pytest.mark.parametrize('active,fill', [(0, True), (2, False)])
def test_no_switch_when_the_active_squad_or_the_trio_cannot_be_set(tmp_path, monkeypatch, active, fill):
    team = FakeTeam(tmp_path, monkeypatch, active=active, fill=fill)
    assert not team.ui.team_combat(True)
    assert 'activate' not in team.steps
    assert not team.state['combat'].get('restore')
    assert team.saved == []
    assert team.steps[-1] == 'main'


def test_still_flying_leaves_the_squads_alone(tmp_path, monkeypatch):
    team = FakeTeam(tmp_path, monkeypatch)
    team.ui.team_land = lambda: False
    assert not team.ui.team_combat(True)
    assert team.steps == []


class MenuScreen:
    """TeamSet.team_goto over the menu: 编队 opens on tap `opens` (0 for never)."""

    def __init__(self, opens=0):
        from tasks.base.page import page_menu, page_team

        self.ui = TeamSet.__new__(TeamSet)
        self.taps = 0
        self.steps = []
        ui = self.ui
        ui.ui_goto = lambda page: self.steps.append('menu')
        ui.ui_goto_main = lambda: self.steps.append('main')
        ui.ui_additional = lambda: False
        ui.team_keep_frame = lambda tag: self.steps.append(tag)
        ui.device = SimpleNamespace(click_record_clear=lambda: self.steps.append('clear'))
        ui.loop = lambda skip_first=False, timeout=None: iter(range(50))
        ui.ui_page_appear = lambda page: (page is page_team) == bool(opens and self.taps >= opens)

        def tap(button, interval=0):
            self.taps += 1
            return True

        ui.appear_then_click = tap
        self.page_menu = page_menu


def test_team_page_opens_on_a_tap_that_works():
    screen = MenuScreen(opens=2)
    assert screen.ui.team_goto()
    assert screen.taps == 2 and 'clear' not in screen.steps


def test_a_refused_team_page_gives_up_after_a_few_taps_without_an_error():
    # Live 12-16 02:03: 11 taps on MENU_GOTO_TEAM inside a running T28 rescue, then GameTooManyClickError
    screen = MenuScreen(opens=0)
    assert not screen.ui.team_goto()
    assert screen.taps == TeamSet.TEAM_OPEN_TRIES
    assert screen.steps[-3:] == ['combat_refused', 'clear', 'main']


def test_team_combat_stops_when_the_team_page_is_refused(tmp_path, monkeypatch):
    team = FakeTeam(tmp_path, monkeypatch, active=2)
    team.ui.team_goto = lambda: False
    assert not team.ui.team_combat(True)
    assert team.steps == ['land'] and not (team.state.get('combat') or {}).get('restore')


def test_squad_four_is_tapped_on_its_title_row():
    # The cards of squad 4 sit on the list's bottom edge, a tap there leaves the squad on show (12-18 live)
    from tasks.tool.team import PRESET_TAP_Y, PRESET_Y
    assert len(PRESET_TAP_Y) == len(PRESET_Y) == 4
    assert PRESET_TAP_Y[:3] == PRESET_Y[:3] and PRESET_TAP_Y[3] < PRESET_Y[3] - 40


def test_abyss_second_team_while_the_tide_mode_is_open(tmp_path, monkeypatch):
    from datetime import datetime
    from tasks.tool.team import abyss_second_team, abyss_tide_open
    file = ConfigFile('test', 'team', folder=str(tmp_path))
    monkeypatch.setattr(team_module, 'team_file', lambda _name: file)
    file.save({'combat': {'names': ['末音', '涂山小玉', '莉莉'], 'abyss': {
        'first': 4, 'names': [['源千代', '兰香子', '星临者'], ['末音', '涂山小玉', '莉莉']]}}})
    now = datetime(2026, 12, 18, 12, 0)
    # 恒溯 VII not cleared yet: 汐变 never entered, no focus
    assert abyss_second_team('test', now=now) == []
    abyss_tide_open('test', 1)
    assert abyss_second_team('test', now=now) == ['末音', '涂山小玉', '莉莉']
    # The combat preset's own names are kept
    assert file.load()['combat']['names'] == ['末音', '涂山小玉', '莉莉']
