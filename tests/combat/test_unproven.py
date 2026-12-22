"""
Enemies that may be a special kibo and look ordinary: what enemy_proof() says and what the tasks do with SpecialKibo
Unproven strict. The rule: a plain name is no proof, only the enemy group (groupType 1「不能刷出特殊奇波」) is.
"""
from types import SimpleNamespace

import numpy as np
import pytest

from dev_tools.ordinary_extract import has_odds, ordinary_groups
from module.config.config import Config
from tasks.combat.field import FieldCombat
from tasks.combat.world_fight import WorldFight, elite_options
from tasks.explore import collectibles
from tasks.explore.collectibles import WorldCollectibles
from tasks.kibo.farm import FarmSpot
from tasks.kibo.kibo import KiboCatch
from tasks.kibo.shiny import PROOF_ORDINARY, PROOF_SPECIAL, PROOF_UNPROVEN, enemy_proof
from tasks.map.route.planner import RouteStop
from tasks.map.route.target import RouteTarget
from tasks.particle.farm import ParticleFarm
from tasks.particle.keywords import ParticleCamp
from tasks.world.keywords import WorldBoss
from tests.sim import SimDevice

# 23110: the kibo of the scarecrow challenge, groupType 0; 105 / 113 / 114: 巨刺凶鸟, 柯瑞夏, 阿玛尔蒂亚, groupType 1
OPEN_GROUP, SAFE_GROUP = 23110, 105
OPEN_BOSS = next(b.enemy_group for b in WorldBoss.all() if b.enemy_group not in (105, 113, 114))


class TestProof:
    def test_group_is_the_proof(self):
        assert enemy_proof(groups=(SAFE_GROUP,)) == PROOF_ORDINARY
        assert enemy_proof(groups=(OPEN_GROUP,)) == PROOF_UNPROVEN
        # One open group among them is enough, and nothing known is no proof
        assert enemy_proof(groups=(SAFE_GROUP, OPEN_GROUP)) == PROOF_UNPROVEN
        assert enemy_proof() == PROOF_UNPROVEN

    def test_name(self):
        assert enemy_proof(name='异色小浮蝶', groups=(SAFE_GROUP,)) == PROOF_SPECIAL
        # 闪光 小浮蝶 has a name of its own, 闪光 柔风鹰 has none
        assert enemy_proof(name='小浮蝶', species=(500043, 500044)) == PROOF_ORDINARY
        assert enemy_proof(name='小浮蝶', species=(500043, 500082)) == PROOF_UNPROVEN
        assert enemy_proof(name='雷冠牦') == PROOF_UNPROVEN
        # The species alone, without a name read
        assert enemy_proof(species=(500043,)) == PROOF_UNPROVEN

    def test_marker(self):
        assert enemy_proof(groups=(SAFE_GROUP,), special=True) == PROOF_SPECIAL

    def test_bosses_and_camps(self):
        safe = {b.enemy_group for b in WorldBoss.all() if enemy_proof(groups=(b.enemy_group,)) == PROOF_ORDINARY}
        assert safe == {105, 113, 114}
        # The list of 锄大地 holds the groups of bosses and elites as well: no other one than those three is proven
        proven = {c.id for c in ParticleCamp.instances.values() if enemy_proof(groups=(c.id,)) != PROOF_UNPROVEN}
        assert proven == safe
        assert not proven & {e.enemy_group for e in elite_options()}


class TestExtract:
    def test_odds(self):
        assert has_odds('0#997084|1#875|2#582')
        assert not has_odds('0#1000000|1#0|2#0', '', None)

    def test_groups(self):
        groups = {i: {'groupType': kind, 'enemyList': members}
                  for i, (kind, members) in enumerate([(1, '1'), (0, '1'), (0, '2|2'), (0, '2|3'), (0, '9'), (0, '')])}
        packs = {i: {'enemyId': i} for i in (1, 2, 3)}
        enemies = {1: {'id': 1, 'petId': 50}, 2: {'id': 2, 'petId': 0}, 3: {'id': 3, 'petId': 0}}
        pets = {50: {'petDailyRefreshProb': '0#1|2#5', 'petOnceRefreshProb': ''}}
        bosses = {3: {'petProb': '0#1|2#5', 'petOnceRefreshProb': ''}}
        # type 1, and the group without a kibo; not: a kibo with odds, a boss with odds, an unknown or no member
        assert ordinary_groups(groups, packs, enemies, pets, bosses) == [0, 2]


PUZZLE = RouteStop(kind='kibo_puzzle', position=(10., 10.), target=RouteTarget(
    position=(10., 10.), kind='kibo_puzzle', object_id=400257, spawner=6021110, plane=100000, region=100001))


def puzzle_collector(monkeypatch, unproven):
    """Next to a puzzle without a trigger in sight, enemies around"""
    main = WorldCollectibles.__new__(WorldCollectibles)
    image = np.zeros((720, 1280, 3), dtype=np.uint8)
    # stuck_record_add: what collect_puzzle() takes for a real device
    main.device = SimpleNamespace(image=image, screenshot=lambda: image, stuck_record_add=lambda *args: None)
    main.config = SimpleNamespace(
        WorldExplore=SimpleNamespace(PuzzleGrid='auto_setup', PuzzleGridOrder='火,风,地,木,冰,水,雷,光,暗'),
        SpecialKibo=SimpleNamespace(Unproven=unproven))
    main.minimap = SimpleNamespace(plane=100000, position=PUZZLE.position)
    main.collected_counts = {'puzzle': 0}
    for name, value in {
        'is_in_main': True, '_is_puzzle_in_battle': True, 'interact_row': None, '_open_puzzle_reward_chest': False,
        'ensure_on_foot': None, 'field_special_kibo': None, '_minimap_stop_icon_state': None,
        '_aim_at_puzzle_target': 0, '_should_blind_cast_puzzle': True, '_verify_minimap_icon_cleared': True,
        'goto_no_chest_detour': None, '_is_standing_on_overhead_roof': False, '_nudge_goto': None,
        'close_overlay_to_main': None,
    }.items():
        monkeypatch.setattr(main, name, lambda *args, value=value, **kwargs: value)
    main.loop = lambda *args, **kwargs: iter(range(4))
    monkeypatch.setattr(collectibles, 'is_puzzle_button_ready', lambda image: False)
    monkeypatch.setattr(collectibles.OCR_PUZZLE_HINT, 'ocr_single_line', lambda image: '')
    monkeypatch.setattr(collectibles, 'puzzle_spawner_meta', lambda spawner: {'name': '菜鸡喷泉', 'element': '水'})
    monkeypatch.setattr(collectibles.Timer, 'reached', lambda self: True)
    return main


class FieldDevice(SimDevice):
    def screenshot_interval_set(self, interval=None):
        pass


class Fighter(FieldCombat):
    def __init__(self, clock, unproven):
        config = Config('template')
        config.SpecialKibo.Unproven = unproven
        super().__init__(config, device=FieldDevice(clock))
        self.calls = []

    def field_leave_combat(self, *args, **kwargs):
        self.calls.append('leave')
        return True

    def field_timers_reset(self):
        # The first thing a fight does
        raise RuntimeError('fight started')

    def is_auto_fighting(self):
        return True

    def hp_ratio(self):
        return self.hp

    hp = 1.
    FLEE_HP = 0.4


class TestStrict:
    @pytest.mark.parametrize('kwargs', [{}, {'provoke': True}, {'groups': (OPEN_GROUP,), 'provoke': True}])
    def test_unproven_is_left(self, clock, kwargs):
        main = Fighter(clock, 'strict')
        assert main.field_fight(**kwargs) == 'unproven'
        assert main.calls == ['leave']

    def test_proven_is_fought(self, clock):
        main = Fighter(clock, 'strict')
        for kwargs in ({'groups': (SAFE_GROUP,)}, {'boss': next(b for b in WorldBoss.all() if b.enemy_group == 113)}):
            with pytest.raises(RuntimeError, match='fight started'):
                main.field_fight(**kwargs)

    def test_usual_is_as_before(self, clock):
        main = Fighter(clock, 'usual')
        assert Config('template').SpecialKibo.Unproven == 'usual'
        assert main.is_world_combat() is True
        with pytest.raises(RuntimeError, match='fight started'):
            main.field_fight()

    def test_walks_run_on(self, clock):
        main = Fighter(clock, 'strict')
        # The walk is not stopped for a fight, it keeps running while HP lasts
        assert main.is_world_combat() is False
        assert main.handle_walk_combat() is True
        main.hp = 0.2
        assert main.handle_walk_combat() is False
        assert main.calls == []


class TestTasks:
    def test_world_fight_ends(self, clock, monkeypatch):
        config = Config('template', task='WorldFight')
        config.SpecialKibo.Unproven = 'strict'
        config.WorldFight.Count = 3
        main = WorldFight(config, device=SimDevice(clock))
        monkeypatch.setattr(type(config.WorldFightToday), 'update', lambda self: None)
        assert elite_options() and all(main.field_must_leave(boss=b) for b in elite_options())
        monkeypatch.setattr(main, 'world_fight_quests_left', lambda: 2)
        monkeypatch.setattr(main, 'world_fight_hunt', lambda need: pytest.fail('hunted'))
        delays = []
        monkeypatch.setattr(config, 'task_delay', lambda **kwargs: delays.append(kwargs))
        main.run()
        assert delays == [{'server_update': True}]

    @pytest.mark.parametrize('clear', [True, False])
    def test_particle_camp_needs_a_scan(self, clock, monkeypatch, clear):
        config = Config('template', task='ParticleFarm')
        config.SpecialKibo.Unproven = 'strict'
        main = ParticleFarm(config, device=FieldDevice(clock))
        monkeypatch.setattr(main, 'special_clear_scan', lambda: clear)
        monkeypatch.setattr(main, 'field_leave_combat', lambda: True)

        def started():
            raise RuntimeError('fight started')
        monkeypatch.setattr(main, 'field_timers_reset', started)
        if clear:
            with pytest.raises(RuntimeError):
                main.particle_camp_fight(None, provoke=True)
        else:
            assert main.particle_camp_fight(None, provoke=True) == 'unproven'

    @pytest.mark.parametrize('unproven, fight, result, casts', [
        # The fight around the puzzle is refused: no kibo skill, it hits what stands there as well
        ('strict', 'unproven', 'skip', 0),
        ('usual', 'avoid', 'skip', 0),
        ('usual', 'win', 'done', 1),
    ])
    def test_no_puzzle_cast_after_a_refused_fight(self, monkeypatch, unproven, fight, result, casts):
        main = puzzle_collector(monkeypatch, unproven)
        done = []
        monkeypatch.setattr(main, 'field_fight', lambda **kwargs: fight)
        monkeypatch.setattr(main, '_try_puzzle_grid_slots', lambda *args, **kwargs: done.append(1) or True)
        assert main.collect_puzzle(PUZZLE) == result
        assert len(done) == casts

    @pytest.mark.parametrize('unproven', ['strict', 'usual'])
    def test_no_puzzle_cast_next_to_enemies(self, monkeypatch, unproven):
        # A puzzle that is ready to be solved: the cast itself asks too
        main = puzzle_collector(monkeypatch, unproven)
        monkeypatch.setattr(collectibles, 'is_puzzle_button_ready', lambda image: True)
        opened = []
        monkeypatch.setattr(main, '_open_puzzle_grid', lambda **kwargs: opened.append(1) and False)
        monkeypatch.setattr(main, 'ensure_puzzle_grid_ready', lambda **kwargs: False)
        monkeypatch.setattr(main, '_puzzle_trigger_still_present', lambda: True)
        assert main._try_puzzle_grid_slots('test', element='水') is False
        assert len(opened) == (0 if unproven == 'strict' else 1)
        if unproven == 'strict':
            assert main.collect_puzzle(PUZZLE) == 'skip'
            assert not opened

    def test_boss_is_not_weakened(self, clock, monkeypatch):
        config = Config('template', task='WorldFight')
        config.SpecialKibo.Unproven = 'strict'
        main = WorldFight(config, device=SimDevice(clock))
        monkeypatch.setattr(main, 'field_fight', lambda **kwargs: pytest.fail('attacked'))
        assert main.boss_weaken_and_catch(elite_options()[0]).status == 'avoid'


class TestFarm:
    """The farm mode uses cards only, whatever the setting says; the boss of the route follows it"""

    @staticmethod
    def farm(clock, monkeypatch, kinds, method='auto', unproven='usual'):
        config = Config('template', task='KiboCatch')
        config.SpecialKibo.Unproven = unproven
        config.KiboCatch.Mode = 'farm'
        config.KiboCatch.FarmMethod = method
        main = KiboCatch(config, device=SimDevice(clock))
        bosses = {group: next(b for b in WorldBoss.all() if b.enemy_group == group) for group in kinds if group}
        spots = [FarmSpot(key=str(i), kind='boss' if group else 'wild', species=None, plane=100000,
                          position=(float(i), 0.), boss=bosses.get(group)) for i, group in enumerate(kinds)]
        left = []

        def select(state, spots, now, blocked, *args):
            left.append([s.boss.enemy_group if s.boss else 0 for s in spots if s.key not in blocked])
            return None, 0

        monkeypatch.setattr('tasks.kibo.farm.resolve_farm_spots', lambda *args, **kwargs: spots)
        monkeypatch.setattr('tasks.kibo.farm.boss_card_choice', lambda **kwargs: (1000004, 9))
        monkeypatch.setattr(main, 'ui_goto_main', lambda: None)
        monkeypatch.setattr(main, '_farm_select', select)
        monkeypatch.setattr(config, 'task_delay', lambda **kwargs: None)
        monkeypatch.setattr(config, 'task_call', lambda *args, **kwargs: None)
        assert main.field_must_leave() is (unproven == 'strict')
        main.kibo_farm_run()
        # Whatever attacks on the way and is no boss of the route is run away from
        assert main.field_must_leave()
        return left

    @pytest.mark.parametrize('kinds, method', [((0, OPEN_BOSS, 113), 'auto'), ((OPEN_BOSS,), 'boss_only')])
    def test_bosses_follow_the_setting(self, clock, monkeypatch, kinds, method):
        # A boss can only be caught after it was weakened. 113 柯瑞夏 is proven ordinary
        assert self.farm(clock, monkeypatch, kinds, method) == [list(kinds)]
        assert self.farm(clock, monkeypatch, kinds, method, 'strict') == [[k for k in kinds if k != OPEN_BOSS]]

    def test_boss_fight(self, clock):
        boss = next(b for b in WorldBoss.all() if b.enemy_group == OPEN_BOSS)
        main = KiboCatch(Config('template', task='KiboCatch'), device=SimDevice(clock))
        assert not main.field_must_leave() and not main.field_must_leave(boss=boss)
        main.farm_cards_only = True
        assert main.field_must_leave() and not main.field_must_leave(boss=boss)
        main.config.SpecialKibo.Unproven = 'strict'
        assert main.field_must_leave(boss=boss)
