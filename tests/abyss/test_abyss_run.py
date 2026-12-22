import numpy as np
import pytest
from alasio.testing.screenshot_device import ScreenshotDevice

from module.config.config import Config
from tasks.abyss import abyss as abyss_module
from tasks.abyss.abyss import Abyss, AbyssCard, misses_load
from tasks.abyss.keywords import AbyssMode, AbyssStage

SULIU = AbyssMode.find(1)
STAGES = [AbyssStage.find(i) for i in SULIU.stages]


class StubAbyss(Abyss):
    """
    Abyss without the device: the stage list is `stars` (None for a locked stage), a fight of a stage gives what
    `results` says (stars, or 0 for a loss)
    """

    def __init__(self, stars, results):
        super().__init__(config=Config('template', task='Abyss'),
                         device=ScreenshotDevice(np.zeros((720, 1280, 3), dtype=np.uint8)))
        self.stars = list(stars)
        self.results = dict(results)
        self.fights = []

    def abyss_mode_enter(self, mode, skip_first_screenshot=True):
        return True

    def abyss_cards_all(self, mode, skip_first_screenshot=True):
        cards = {}
        for index, stars in enumerate(self.stars, start=1):
            cards[index] = AbyssCard(index=index, label=(0, 0, 0, 0), locked=stars is None, stars=stars or 0)
        return cards

    def abyss_stars(self):
        return sum(s or 0 for s in self.stars)

    def abyss_stage_open(self, mode, index, skip_first_screenshot=True):
        self._index = index
        return True

    def abyss_teams_fill(self, stage, skip_first_screenshot=True):
        return True

    def abyss_fight(self):
        index = self._index
        got = self.results.get(index, 0)
        self.fights.append((index, got))
        if not got:
            return False
        self.stars[index - 1] = max(self.stars[index - 1] or 0, got)
        if index < 7 and self.stars[index] is None:
            self.stars[index] = 0
        return True

    def abyss_boxes_claim(self, mode, skip_first_screenshot=True):
        return 0

    def abyss_rewards_claim(self, skip_first_screenshot=True):
        return 0


@pytest.fixture
def make(monkeypatch):
    def make(stars, results, lost=(0, 0, 0, ''), level=0):
        main = StubAbyss(stars, results)
        # The expiry check of a counter needs the server time of a real config
        for group in (main.config.AbyssLossesToday, main.config.AbyssRetriesToday):
            monkeypatch.setattr(type(group), 'update', lambda self: None)
        if lost[0]:
            # Stage id, times in a row, weakest team level then, game day of the last
            main.config.Abyss.Misses = ':'.join(str(v) for v in lost)
        else:
            main.config.Abyss.Misses = ''
        main.config.GrowTeamLevel.Value = level
        return main

    monkeypatch.setattr(abyss_module, 'server_day', lambda now=None: '2026-12-05')
    return make


class TestAbyssRun:
    def test_progress_until_loss(self, make):
        # The state of 12-04: I-IV three stars, V and VI two, VII open and lost on its timer
        main = make([3, 3, 3, 3, 2, 2, 0], {7: 0, 5: 3})
        main.abyss_mode_run(SULIU)
        # VII is lost: not fought again today, the star retries go on
        assert main.fights == [(7, 0), (5, 3), (6, 0)]
        assert main.config.AbyssLossesToday.Value == 2
        assert misses_load(main.config.Abyss.Misses) == {STAGES[6].id: (1, 0, '2026-12-05'),
                                                         STAGES[5].id: (1, 0, '2026-12-05')}

    def test_progress_then_retry(self, make):
        # V and VI cleared by hand today with two stars, then VII won with three: V, then VI, both gain
        main = make([3, 3, 3, 3, 2, 2, 0], {7: 3, 5: 3, 6: 3})
        main.abyss_mode_run(SULIU)
        assert main.fights == [(7, 3), (5, 3), (6, 3)]
        assert main.config.AbyssRetriesToday.Value == 0
        assert main.config.AbyssStars.Value == 21

    def test_progress_chain(self, make):
        # A fresh mode: I to IV won in a row, V lost
        main = make([0, None, None, None, None, None, None], {1: 3, 2: 3, 3: 3, 4: 3})
        main.abyss_mode_run(SULIU)
        assert main.fights == [(1, 3), (2, 3), (3, 3), (4, 3), (5, 0)]

    def test_lost_twice_waits(self, make):
        # VII lost on 12-04 and 12-05: it waits, the star retry of V still runs
        main = make([3, 3, 3, 3, 2, 3, 0], {5: 3}, lost=(STAGES[6].id, 2, 51, '2026-12-05'), level=51)
        main.abyss_mode_run(SULIU)
        assert main.fights == [(5, 3)]

    def test_lost_twice_team_grew(self, make):
        # The weakest member went from Lv.51 to Lv.52 since: VII is fought again
        main = make([3, 3, 3, 3, 2, 3, 0], {7: 3, 5: 3}, lost=(STAGES[6].id, 2, 51, '2026-12-04'), level=52)
        main.abyss_mode_run(SULIU)
        assert main.fights == [(7, 3), (5, 3)]
        # Won: forgotten
        assert misses_load(main.config.Abyss.Misses) == {}

    def test_lost_twice_two_days(self, make):
        # Lost twice, the last time two game days ago: fought again
        main = make([3, 3, 3, 3, 3, 3, 0], {7: 0}, lost=(STAGES[6].id, 2, 51, '2026-12-03'), level=51)
        main.abyss_mode_run(SULIU)
        assert main.fights == [(7, 0)]
        assert misses_load(main.config.Abyss.Misses)[STAGES[6].id][0] == 3

    def test_lost_once_tries(self, make):
        # Lost once yesterday: tried again today
        main = make([3, 3, 3, 3, 3, 3, 0], {7: 0}, lost=(STAGES[6].id, 1, 51, '2026-12-04'), level=51)
        main.abyss_mode_run(SULIU)
        assert main.fights == [(7, 0)]
        assert misses_load(main.config.Abyss.Misses)[STAGES[6].id][0] == 2

    def test_all_three_stars(self, make):
        main = make([3] * 7, {})
        main.abyss_mode_run(SULIU)
        assert main.fights == []

    def test_stars_do_not_add_up(self, make, monkeypatch):
        # A misread card: nothing is fought on a list that does not add up to the counter
        main = make([3, 3, 3, 3, 2, 2, 0], {7: 3})
        monkeypatch.setattr(StubAbyss, 'abyss_stars', lambda self: 15)
        main.abyss_mode_run(SULIU)
        assert main.fights == []


class TestAbyssRetry:
    def test_retry_without_gain(self, make):
        # V fought again by hand in 207 s (live 12-04): won, still two stars, once in a row
        main = make([3, 3, 3, 3, 2, 3, 0], {5: 2}, lost=(STAGES[6].id, 2, 0, '2026-12-05'))
        main.abyss_mode_run(SULIU)
        assert main.fights == [(5, 2)]
        # VII keeps its two misses, V has one
        assert misses_load(main.config.Abyss.Misses) == {STAGES[6].id: (2, 0, '2026-12-05'),
                                                         STAGES[4].id: (1, 0, '2026-12-05')}
        assert main.config.AbyssLossesToday.Value == 0
        assert main.config.AbyssRetriesToday.Value == 1

    def test_tries_of_the_day(self, make):
        # Three fights without a gain end the day (Abyss.DailyTries), a gain in between does not count
        main = make([2, 2, 2, 2, 2, 2, 0], {1: 2, 2: 3, 3: 2, 4: 3})
        main.abyss_mode_run(SULIU)
        assert main.fights == [(7, 0), (1, 2), (2, 3), (3, 2)]
        assert (main.config.AbyssLossesToday.Value, main.config.AbyssRetriesToday.Value) == (1, 2)
        # The next run of the day fights nothing
        main.fights.clear()
        main.abyss_mode_run(SULIU)
        assert main.fights == []

    def test_a_lost_stage_waits_for_tomorrow(self, make):
        # The team grew meanwhile: still tomorrow
        main = make([3, 3, 3, 3, 3, 3, 0], {7: 3}, lost=(STAGES[6].id, 1, 51, '2026-12-05'), level=52)
        main.abyss_mode_run(SULIU)
        assert main.fights == []

    def test_retry_twice_without_gain_waits(self, make):
        # V gained nothing on 12-04 and 12-05: it waits, VI is the retry of the day
        main = make([3, 3, 3, 3, 2, 2, 3], {6: 3}, lost=(STAGES[4].id, 2, 0, '2026-12-05'))
        main.abyss_mode_run(SULIU)
        assert main.fights == [(6, 3)]
        # VI gained a star, the record of V stays
        assert set(misses_load(main.config.Abyss.Misses)) == {STAGES[4].id}

    def test_retry_gain_forgets(self, make):
        # V gained nothing once before, now its third star
        main = make([3, 3, 3, 3, 2, 3, 3], {5: 3}, lost=(STAGES[4].id, 1, 0, '2026-12-04'))
        main.abyss_mode_run(SULIU)
        assert main.fights == [(5, 3)]
        assert misses_load(main.config.Abyss.Misses) == {}
