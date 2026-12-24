"""A lost tray must not masquerade as confirmed card exhaustion."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tasks.combat.boss_catch import BossCatchOutcome
from tasks.combat.world_fight import WorldFight, WorldFightOver
from tasks.explore.collectibles import WorldCollectibles
from tasks.kibo import catch, farm, kibo
from tasks.kibo.catch import CardSlot, KiboCatchUI
from tasks.kibo.farm import FarmSpot
from tasks.map.route.planner import RouteStop
from tasks.map.world.world import SKIP
from tasks.world.keywords import WorldBoss
from tests.combat.test_boss_catch import StubBossCatch
from tests.kibo.test_catch import _StubCatchUI, _StubTimer
from tests.kibo.test_farm import StubFarmKibo
from tests.kibo.test_kibo import StubKibo

pytestmark = pytest.mark.usefixtures('activity_unread')


class _Frames(_StubTimer):
    def __init__(self, limit, count=0):
        # Asked more often than `count`, like the real one
        super().__init__(count + 1 if limit in (1., 9) else limit, count=count)


class _Column(_StubCatchUI):
    starlink_card_set = KiboCatchUI.starlink_card_set

    def __init__(self, frames):
        super().__init__()
        self.frames = list(frames)
        self.reads = 0
        self._stock.known = True
        self._stock.update_slots = Mock(return_value={})
        self.device = Mock()
        self.interval_reset = Mock()

    def starlink_cards(self):
        self.reads += 1
        return self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]

    def get_interval_timer(self, *args, **kwargs):
        return SimpleNamespace(reached=lambda: True)


def _slots(*entries):
    return [CardSlot(i, family, count, selected, f'card_{i}') for i, (family, count, selected) in enumerate(entries)]


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(catch, 'Timer', _Frames)


@pytest.mark.parametrize('step_up', [0, 1])
def test_one_partial_read_then_fifteen_empty_frames_never_calls_a_fallback(step_up):
    # 06:49:09.794, followed by fifteen empty frames through 06:49:18.691.
    column = _slots(('purple', 116, True), ('purple', 6, False), ('gold', 4, False))
    ui = _Column([column] + [[]] * 15)
    assert ui.catch(card='cheapest', reserve=5, card_min_index=step_up) == 'card_unreadable'
    assert ui.reads == 16 and ui.exit_calls == 1
    assert not ui.throws_log and not ui.aim_offsets and not ui._stock.saved
    ui.device.click.assert_not_called()
    ui._stock.update_slots.assert_not_called()


@pytest.mark.parametrize('frames', [
    [[]],
    [_slots(('blue', 7, False))],
    [_slots(('blue', 0, True))],
    [_slots(('', 28, True))],
    [_slots(('unknown', 28, True))],
    [_slots(('green', 6, True), ('blue', 7, True))],
    [_slots(('green', 5, True))] * 2 + [[]],
    [_slots(('purple', 5, True)), _slots(('purple', 4, True))] * 9,
])
def test_ambiguous_moving_or_unreadable_column_cannot_establish_a_shortage(frames):
    ui = _Column(frames)
    assert ui.catch(reserve=5) == 'card_unreadable'
    assert not ui.throws_log and not ui._stock.saved
    ui._stock.update_slots.assert_not_called()
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('remaining', [
    _slots(('green', 3, False)),
    _slots(('green', 3, True)),
    _slots(('green', 3, True), ('chromatic', 59, False)),
])
def test_disappearing_clicked_slot_is_not_proof_of_selection_or_a_shortage(remaining):
    before = _slots(('green', 3, True), ('blue', 7, False))
    ui = _Column([before, before, remaining])
    assert ui.catch(reserve=5) == 'card_unreadable'
    ui.device.click.assert_called_once_with('card_1')
    assert not ui.aim_offsets and not ui.throws_log and not ui._stock.saved


def test_confirmed_reserve_still_returns_no_card_and_excludes_chromatic():
    ui = _Column([_slots(('green', 5, True), ('blue', 3, False), ('chromatic', 59, False))])
    assert ui.catch(reserve=5) == 'no_card'
    assert ui.reads == 3 and ui._stock.saved == 1
    assert not ui.throws_log
    ui.device.click.assert_not_called()


def test_count_misread_in_the_click_frame_still_confirms_the_slot():
    # Live 12-17 01:49: the white card read 17 in the frame of the click, 7 after; waiting for 17 timed out
    clicked = _slots(('white', 17, False), ('green', 92, True), ('green', 37, False), ('blue', 39, False),
                     ('blue', 220, False))
    selected = _slots(('white', 7, True), ('green', 92, False), ('green', 37, False), ('blue', 39, False),
                      ('blue', 220, False))
    ui = _Column([clicked, selected, selected, selected])
    slot = ui.starlink_card_set(card='cheapest', reserve=5)
    assert (slot.index, slot.family, slot.count) == (0, 'white', 7)
    ui.device.click.assert_called_once_with('card_0')


@pytest.mark.parametrize('count', [None, 0])
def test_selection_lost_after_a_throw_stops_without_another_attempt(count):
    ui = _StubCatchUI(aim_rate=42., card_counts=(7, count))
    assert ui.catch(reserve=5, throws=4) == 'card_unreadable'
    assert len(ui.throws_log) == 1 and ui.throws_log[0]['result'] == 'unknown'
    assert ui._stock.counts[1000083] == 7


@pytest.mark.parametrize('result', ['card_unreadable', 'no_card'])
def test_codex_stops_without_visiting_the_next_spot_and_only_real_shortage_queues_home(result, monkeypatch):
    ui = StubKibo(results=[result, 'caught'])
    ui.kibo_log = Mock()
    ui.ui_goto_main = Mock()
    ui.kibo_plans = Mock(return_value=['leg', 'leg'])
    ui.route_run = Mock(side_effect=lambda plan, visit, **kw: visit(RouteStop((0., 0.), 'kibo')))
    monkeypatch.setattr(ui.config, 'task_call', Mock())
    monkeypatch.setattr(ui.config, 'task_delay', Mock())
    monkeypatch.setattr(ui.config, 'cross_get', Mock(return_value=True))
    monkeypatch.setattr(kibo.CardStockRecord, 'for_config', Mock())
    assert ui.kibo_hunt(1, record=Mock()) == 0
    assert ui.catches == ui.route_run.call_count == 1
    ui._kibo_post_run(0, 1)
    if result == 'no_card':
        assert ui.kibo_no_card and not ui.kibo_card_unreadable
        ui.config.task_call.assert_called_once_with('HomeProduce', force_call=False)
        ui.config.task_delay.assert_called_once_with(server_update=True)
    else:
        assert not ui.kibo_no_card and ui.kibo_card_unreadable
        ui.config.task_call.assert_not_called()
        ui.config.task_delay.assert_called_once_with(minute=kibo.RETRY_HOURS * 60, server_update=True)


@pytest.mark.parametrize('kind', ['boss', 'wild'])
def test_unreadable_aborts_the_whole_planner_queue_without_switching_spots(kind, tmp_path, monkeypatch):
    ui = StubFarmKibo(tmp_path, outcomes=[BossCatchOutcome('card_unreadable')], wild_results=['card_unreadable'])
    ui.config.KiboCatch.Mode = 'planner'
    entry = dict(species='森彩灵蝶', count=2, family=True, method='auto', boss_id=0)
    monkeypatch.setattr(kibo, 'load_planner_catch_queue', lambda _: [entry, entry])
    boss = WorldBoss.find('WorldBoss_1001004')
    spots = [FarmSpot('wild', 'wild', None, 100000, (0., 0.))]
    if kind == 'boss':
        spots.insert(0, FarmSpot('boss', 'boss', None, 100000, (0., 0.), boss=boss))
    resolved = Mock(return_value=spots)
    monkeypatch.setattr(farm, 'resolve_farm_spots', resolved)
    monkeypatch.setattr(ui.config, 'task_call', Mock())
    monkeypatch.setattr(ui.config, 'task_delay', Mock())
    ui.run()
    assert resolved.call_count == 1 and ui.kibo_card_unreadable and not ui.kibo_no_card
    assert len(ui.boss_calls) == int(kind == 'boss') and len(ui.wild_calls) == int(kind == 'wild')
    ui.config.task_call.assert_not_called()
    ui.config.task_delay.assert_called_once_with(minute=kibo.RETRY_HOURS * 60, server_update=True)


@pytest.mark.parametrize('prior_shortage', [False, True])
def test_prior_catches_and_confirmed_boss_shortages_remain_independent(prior_shortage, monkeypatch):
    ui = StubKibo()
    ui.ui_goto_main = Mock()
    ui.kibo_card_unreadable = True
    ui.kibo_boss_no_card = prior_shortage
    monkeypatch.setattr(ui.config, 'task_call', Mock())
    monkeypatch.setattr(ui.config, 'task_delay', Mock())
    monkeypatch.setattr(ui.config, 'cross_get', Mock(return_value=True))
    monkeypatch.setattr(kibo.CardStockRecord, 'for_config', Mock(side_effect=AssertionError('No unverified stock')))
    ui._kibo_post_run(1, 3)
    tasks = [c.args[0] for c in ui.config.task_call.call_args_list]
    assert tasks == ['DailyQuest', 'BattlePass'] + (['HomeProduce'] if prior_shortage else [])
    ui.config.task_delay.assert_called_once_with(minute=kibo.RETRY_HOURS * 60, server_update=True)


def test_boss_callers_stop_without_realigning_attacking_or_marking_cards_depleted(tmp_path):
    boss = WorldBoss.find('WorldBoss_1001004')
    stub = StubBossCatch(tmp_path, ['catch_ready'], [('card_unreadable', [], None, None)])
    result = stub.boss_weaken_and_catch(boss)
    assert result.status == 'card_unreadable' and not result.cards_spent
    assert stub.catch_calls == stub.fight_calls == 1

    wf = WorldFight.__new__(WorldFight)
    wf.config = SimpleNamespace(WorldFight=SimpleNamespace(CatchBoss=True, CatchCard='boss', CardReserve=5,
                                                           MaxThrows=5, ShinyBossAction='abort'))
    wf.world_fight_team_ok = lambda: True
    wf._world_fight_follower_away = Mock()
    wf.boss_weaken_and_catch = Mock(return_value=result)
    with pytest.raises(WorldFightOver, match='card_unreadable'):
        wf.world_fight_stop(SimpleNamespace(target=SimpleNamespace(ref=boss.enemy_group)))
    assert not wf.world_fight_no_cards

    wc = WorldCollectibles.__new__(WorldCollectibles)
    wc.config = SimpleNamespace(WorldExplore=SimpleNamespace(BossAction='catch_all', BossCardReserve=5))
    wc.device = SimpleNamespace(image=None)
    wc.ensure_on_foot = Mock()
    wc.field_special_kibo = lambda: None
    wc.follower_state = lambda: 'in'
    wc.loop = lambda **kwargs: ()
    wc.boss_weaken_and_catch = Mock(return_value=result)
    wc.field_fight = Mock(side_effect=AssertionError('No fallback attack'))
    stop = SimpleNamespace(target=SimpleNamespace(ref=boss.id), position=boss.position)
    assert wc.collect_boss(stop) == wc.collect_boss(stop) == SKIP
    wc.boss_weaken_and_catch.assert_called_once()
    wc.field_fight.assert_not_called()
    assert not getattr(wc, '_boss_cards_below_reserve', False)
