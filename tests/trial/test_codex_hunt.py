from contextlib import contextmanager
from types import SimpleNamespace

import tasks.kibo.kibo as kibo_module
from tasks.kibo.keywords import KiboSpecies
from tasks.kibo.kibo import KiboCatch


def make_kibo(monkeypatch, codex_hunt, missing):
    kibo = KiboCatch.__new__(KiboCatch)
    kibo.config = SimpleNamespace(config_name='codex_hunt', KiboCatch=SimpleNamespace(CodexHunt=codex_hunt,
                                                                                        Species='any'))
    monkeypatch.setattr(kibo_module, 'missing_species',
                        lambda record, catches=None: [KiboSpecies.find(s) for s in missing])
    monkeypatch.setattr(kibo_module.CodexRecord, 'for_config', classmethod(lambda cls, config: None))
    held = []

    @contextmanager
    def hold(plane, level):
        held.append(('in', plane, level))
        try:
            yield True
        finally:
            held.append(('out', plane, level))

    kibo._catch_record = SimpleNamespace(count=lambda species: None)
    kibo.map_level_hold = hold
    kibo.ui_goto_main = lambda: None
    return kibo, held


def test_hold_for_missing(monkeypatch):
    # 汐灵偶 only lives in 新芽山谷 from map level II on
    kibo, held = make_kibo(monkeypatch, True, [500004, 500001])
    with kibo.kibo_codex_level():
        assert held == [('in', 100000, 2)]
    assert held == [('in', 100000, 2), ('out', 100000, 2)]


def test_back_on_error(monkeypatch):
    kibo, held = make_kibo(monkeypatch, True, [500004])
    try:
        with kibo.kibo_codex_level():
            raise RuntimeError('stuck')
    except RuntimeError:
        pass
    assert held[-1] == ('out', 100000, 2)


def test_no_hold(monkeypatch):
    # Off, or nothing of the higher level missing
    kibo, held = make_kibo(monkeypatch, False, [500004])
    with kibo.kibo_codex_level():
        pass
    kibo, held2 = make_kibo(monkeypatch, True, [500001])
    with kibo.kibo_codex_level():
        pass
    assert held == [] and held2 == []
