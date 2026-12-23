"""
The side files of a config (config/<name>.<what>.json) after an update: not there yet, cut off, of another version or
written before a key was added. Each reader starts over and never keeps its task from running.
"""
import json
from types import SimpleNamespace

import pytest
from alasio.base.servertime import ServerTime
from alasio.ext import env
from alasio.ext.path import PathStr

from module.base.server_day import server_day
from module.turns import TurnRecord
from tasks.combat.tiers import TierMemory
from tasks.event.record import event_keep, event_record_set, event_records, event_window
from tasks.home.building import BuildingLayoutRecord
from tasks.home.recipe_record import RecipeRecord
from tasks.kiboduel.record import DuelRecord
from tasks.story.side_story import SideQuestSkipStore


def duel(config):
    record = DuelRecord.for_config(config)
    record.away(1068), record.parked(1068), record.lesson_wait('LESSON')
    record.save()


def events(config):
    event_window(config, 10001, 'cn'), event_keep(config)
    event_record_set(config, 10001, seen=1)
    assert event_records(config)['10001']['seen'] == 1


def tiers(config):
    memory = TierMemory(config)
    memory.cap('crisis'), memory.opened('crisis'), memory.clear_opens('crisis')
    memory.lost('crisis', 5)


def side_story(config):
    store = SideQuestSkipStore(config)
    store.is_skipped(203004)
    store.add_try(SimpleNamespace(id=203004))


def buildings(config):
    record = BuildingLayoutRecord.for_config(config)
    record.gatherers_today(), record.known_absent(3)
    record.save()


def recipes(config):
    record = RecipeRecord.for_config(config)
    record.cells('cn:1:0'), record.is_whole('cn:1:0')
    record.update('cn:1:0', [])


def turns(config):
    TurnRecord(config).add('SideQuest', 3)


LOST = {'losses': 2, 'lost_day': '2026-12-22', 'strength': 5, 'by': 'squad', 'day': '2026-12-22', 'today': 2}
FILES = {
    'duel': (duel, {
        'losses': {'1068': [2, 60, 1]}, 'absences': {'1068': [1, 1, 2]}, 'left': {'1068': [1, 'other', 1]},
        'blocked': [], 'quests': [], 'power': 1, 'lessons': True, 'lesson_tries': {'LESSON': 1},
        'lesson_times': {'LESSON': [1, 1]}}),
    'events': (events, {'events': {'10001': {'end': 1799092740, 'seen': 1, 'delivered': [101]}}}),
    'tiers': (tiers, {'tiers': {'crisis': {'won': 4, 'lost': {'5': LOST}}}, 'fights': {}, 'unproven': {}}),
    'side_story': (side_story, {'day': server_day(), 'skipped': {'203004': {}}, 'tries': {'203004': 1}}),
    'buildings': (buildings, {
        'time': 1, 'scan_time': 1, 'slots': {'3': 5}, 'absent': {'3': 1}, 'gather_day': server_day(),
        'gather_idle': {'3': True}}),
    'recipes': (recipes, {'lists': {'cn:1:0': {'cells': [['a', 'b', [1, 2, 3, 4], 1, 1, 1, 1]], 'whole': ''}}}),
    'turns': (turns, {'day': '', 'used': {'Chest': 3}}),
}


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setattr(env, 'PROJECT_ROOT', PathStr.new(str(tmp_path)))
    (tmp_path / 'config').mkdir()
    return SimpleNamespace(config_name='ut_side', is_template_config=False, servertime=ServerTime(8),
                           cross_get=lambda *args, default=None, **kwargs: default)


@pytest.mark.parametrize('name', FILES)
def test_a_reader_starts_over(config, tmp_path, name):
    read, whole = FILES[name]
    file = tmp_path / 'config' / f'ut_side.{name}.json'
    text = json.dumps({'version': 1, **whole})
    cases = [None, '', text[:-9], '[]', '{}', json.dumps({'version': 9, **whole}), text]
    # Of a release that did not write one of the keys yet
    cases += [json.dumps({k: v for k, v in whole.items() if k != key}) for key in whole]
    for case in cases:
        if case is None:
            assert not file.exists()
        else:
            file.write_text(case, encoding='utf-8')
        read(config)
        # What it wrote is whole again
        assert json.loads(file.read_text(encoding='utf-8'))['version'] == 1 if file.exists() else name == 'recipes'
