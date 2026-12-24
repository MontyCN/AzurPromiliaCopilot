"""
One run of a training sim, from whatever page it stands on to its end.

A day of a run (seen live on JP 2026-12-22): three actions, each a training or a rest; the card of the new day; the
outing with its points; the next day. After the last action before a trial comes the day of the trial, then its result.
Every page is told by an icon, everything else in a run goes on with a tap anywhere (results, banners, day cards).
"""
import re
from difflib import SequenceMatcher

from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.page.asset import MENU_CLOSE
from assets.base.popup.asset import POPUP_CONFIRM
from assets.event.sim.asset import (
    SIM_CARD_LEAVE,
    SIM_CARD_START,
    SIM_ENDING_GO,
    SIM_OUTING_CHECK,
    SIM_SHOP_LEAVE,
    SIM_TEXT_BUTTON,
    SIM_TEXT_NEXT,
    SIM_TRIAL_SKIP,
    SIM_TRIAL_START,
)
from module.base.button import ClickButton
from module.base.words import has_any_word
from module.exception import GameNotRunningError, GameStuckError, GuideWaitsError, server_notice
from tasks.base.guide import GUIDE_LEFT_WORDS, GUIDE_SPOT_TRIES, GUIDE_SPOT_WAIT, read_guide
from tasks.base.page import Page, page_event_sim
from tasks.event.page import EventPage
from tasks.event.sim.data import SimData
from tasks.event.sim.fight import SimFight
from tasks.event.sim.page import (
    OCR_SIM_END_SCORE,
    OCR_SIM_TRAIN_STAMINA,
    SIM_END_BACK,
    SIM_ENDING_XY,
    SIM_FAILED_AGAIN,
    SIM_FAILED_BACK,
    SIM_REST,
    SIM_RESULT_BACK,
    SIM_TAP,
    SIM_TRAIN,
    SIM_TRAIN_MOOD_AREA,
    SIM_TRIAL_GO,
)
from tasks.event.sim.policy import RunState, SimPolicy
from tasks.event.sim.shop import HUNT_LABELS, SIM_SHOP, SIM_VOUCHER, SimShop

# Seconds until 离开 of a card or a shop is tapped again if the page is still there, 3.7 were seen on CN
SIM_LEFT = 6
# Seconds after a tap on the text in which its last button is left alone. The panel was gone 1.8 s after a tap at most
# (13 events, CN 12-23), the button tapped then was 结束游历 of the map
SIM_TEXT_TAPPED = 2
# The star of a guide, over a shop of the run it was 0.935. The text has to be one of the data anyway
SIM_GUIDE_SIMILARITY = 0.9
# Seconds on a page nobody knows before the task counts as stuck, the way to the ending is the longest with 50
SIM_UNKNOWN = 120
# Seconds in which such a page is tapped once a second, then now and then: the game may be gone
SIM_TAPPING = 30
# Seconds on a page until what is not readable there is taken from what is known. 4 are usual, 12 were seen once
SIM_LATE = 8
# Lost ones cost nothing but time
SIM_FIGHTS_LOST = 6
# No attribute gets this high, 1,370 is what the runs of the bench reach on average
SIM_ATTR_MAX = 2000
# For a run somebody else began, if neither of its pages shows them
SIM_ATTR_GUESS = 100
# An event nobody can name on the outing map
UNKNOWN = -1
# 本日的行动力尚未用尽, 退出后将无法继续游历, 是否继续? Both words, CN and JP
SIM_OUTING_QUESTION = (('行动力', '行動力'), ('游历', '遊歴'))
# A tap in a story that was seen before asks to skip it (words ui_repeat_skip), with a row to tick below about the
# stories of this login
SIM_STORY_SEEN = ('您已观看过该段剧情是否直接跳过', 'このストーリーは閲覧済みですスキップしますか')
SIM_STORY_TICK = re.compile('剧情|物語|ストーリー')
SIM_STORY_COSTS = re.compile(r'消耗|花费|支付|扣除|消費|虹晶|\d')


class SimRun(SimShop, EventPage):
    policy: SimPolicy
    state: RunState

    def sim_load(self, ident):
        """
        Args:
            ident (int): Event id
        """
        self.sim = SimData.load(ident)
        self.policy = SimPolicy(self.sim)
        self.state = RunState(self.sim)
        self.sim_attrs_read = None
        # Day the next run page shows, None if it is not known
        self.sim_day_next = None
        # Another day than that one, read once
        self.sim_day_other = None
        self.sim_levels = {}
        # What was not readable on this page for SIM_LATE
        self.sim_late = Timer(SIM_LATE, count=6)
        self.sim_late_told = set()
        # No training stands out
        self.sim_moving = Timer(SIM_LATE, count=6)
        # Page of the run, for a stop that repeats
        self.sim_at = 'hub'
        self.sim_guide_timer = Timer(3, count=4)
        self.sim_guild_timer = Timer(1.5, count=3)
        self.sim_guild_close = 0
        # 完了, for the rest of the run
        self.sim_hunts_done = set()
        # Articles of the shop and the pictures of their names
        self.sim_goods_seen = []
        self.sim_reset_day()
        self.sim_pins = []
        # Without the lines below the options the text is read after a while anyway
        self.sim_text_timer = Timer(3, count=4)
        self.sim_option_timer = Timer(2)
        self.sim_options_seen = False
        # A card that closes looks like a text without its button for a moment, and a tap there hits 游历结束
        self.sim_card_closing = Timer(2, count=2)
        # What a button left closes slowly on a busy game, and the map behind has 结束游历 in the same place
        self.sim_left = Timer(SIM_LEFT, count=4)
        # 下一步 of a text and its last button share their place: the tap on the one may have taken the other
        self.sim_text_tapped = Timer(SIM_TEXT_TAPPED, count=3)
        # Its panel fades without the button and looks like a text that is still written
        self.sim_text_closing = Timer(1, count=2)
        # The pages of the ending come in slowly
        self.sim_result_timer = Timer(4, count=6)
        # The question to skip a story, it is read as another one while it fades
        self.sim_story_asked = Timer(1.5, count=2)
        self.sim_trial_timer = Timer(4, count=6)
        # If the way into a fight is on screen
        self.sim_fighting = False
        self.sim_ending_taps = 0
        # The trial was lost too often, the sim is over for today
        self.sim_lost = False
        # A guide that nobody answers is on screen
        self.sim_guide_wait = Timer(GUIDE_SPOT_WAIT, count=5)
        # Final score, from the last page of the run
        self.sim_score = 0

    def sim_reset_day(self):
        # Trainings seen for the next action, index -> SimTraining, and what was decided from them
        self.sim_views = {}
        self.sim_view = None
        self.sim_chosen = None
        # The numbers come in with a tap, those of the training before stay up for a moment. No count of looks: these
        # are asked once the numbers were read twice the same, more looks cost two seconds for each training
        self.sim_view_timer = Timer(0.5)
        self.sim_view_late = Timer(2, count=1)
        self.sim_gauge_timer = Timer(3, count=3)
        self.sim_plan = None
        self.sim_read = False
        # Fights of the trial of the day
        self.sim_fights = 0
        # What only a new day changes was read
        self.sim_day_read = False
        self.sim_day_asked = False
        self.sim_actions = 0
        self.sim_points = self.sim.outings
        self.sim_acted = False
        # Outing: the pins of today were read, the one to look at, the one to start
        self.sim_pins_read = False
        self.sim_pin = None
        self.sim_goal_pin = None
        self.sim_event = None
        self.sim_shopped = False
        self.sim_hunted = False
        self.sim_guild_seen = False
        self.sim_hunts_shut = set()
        self.sim_hunt_tries = 0
        self.sim_hunting = False
        self.sim_pins_again = 0
        self.sim_leaving = False

    """
    State
    """

    def sim_is_late(self, what):
        """
        A number that is not readable must not stop a run: the first 1 of a CN run was none for OCR and took the game
        down (12-24).

        Args:
            what (str): The number, for the log

        Returns:
            bool: If the page was looked at long enough, the run goes on with what is known
        """
        if not self.sim_late.start().reached():
            return False
        if what not in self.sim_late_told:
            self.sim_late_told.add(what)
            logger.warning(f'{what} not readable for {SIM_LATE} s, go on with what is known')
        return True

    def sim_find_day(self, rank, left):
        """
        The page only shows the days to the next trial. Which trial that is tells the 境界 it recommends, but the
        trials of two phases may ask for the same one. The day before, or the page of the sim, tells the rest.

        Args:
            rank (int | None): 境界 of the next trial
            left (int | None): Days to it, today included

        Returns:
            int | None: Days of the run before today, None to look again
        """
        phases = {t['phase'] - 1 for t in self.sim.trials.values() if t['rank'] == rank}
        fits, start = [], 0
        for phase, days in enumerate(self.sim.days):
            if rank is None or phase in phases:
                fits += [start + i for i in range(days) if left is None or days - i == left]
            start += days
        known = self.sim_day_next
        if left is not None and known in fits:
            return known
        if left is not None and rank is not None and len(fits) == 1:
            if known is None or fits[0] == self.sim_day_other:
                return fits[0]
            # Against what is known it has to be read twice
            self.sim_day_other = fits[0]
            return None
        if not self.sim_is_late('The day'):
            return None
        if known is None:
            return fits[0] if fits else self.state.day
        return known if known in fits or not fits else min(fits, key=lambda day: abs(day - known))

    def sim_attrs_odd(self, attrs):
        """
        The values count up after a training.

        Args:
            attrs (dict[int, int]):

        Returns:
            bool: If they cannot be, or were not read the same twice
        """
        twice = attrs == self.sim_attrs_read
        self.sim_attrs_read = attrs
        return not twice or any(not 10 <= value <= SIM_ATTR_MAX for value in attrs.values())

    def sim_guess_end(self, attrs):
        """
        A run somebody else began: its attribute got 20 points at the start and the most training since.

        Returns:
            int: The ending that asks for the highest attribute, the first one with all equal
        """
        ends = {goal[0]: end for end in sorted(self.sim.ends, reverse=True) if (goal := self.sim.goal(end))}
        best = max(attrs, key=attrs.get)
        end = ends.get(best) if attrs[best] > min(attrs.values()) else None
        end = end or min(self.sim.ends)
        logger.info(f'This run seems to go for {self.sim.ends[end]["name"]["cn"]}')
        return end

    def sim_update_state(self):
        """
        Pages:
            in: run page

        Returns:
            bool: If all of it was read
        """
        if self.sim_day_read and (actions := self.sim_read_actions()) is not None:
            # The training page shows the rest, and nobody talks over it there
            self.state.actions = min(actions, self.sim_actions)
            return True
        state = self.state
        attrs = self.sim_read_attrs()
        if attrs is None or self.sim_attrs_odd(attrs):
            if not self.sim_is_late('The attributes'):
                return False
            # The training page shows them again
            attrs = state.attrs
        stamina, actions = self.sim_read_stamina(), self.sim_read_actions()
        if stamina is None:
            if not self.sim_is_late('The stamina'):
                return False
            stamina = state.stamina
        if actions is None:
            if not self.sim_is_late('The actions left'):
                return False
            actions = self.sim_actions if self.sim_day_read else self.sim.actions
        if not self.sim_day_read:
            day = self.sim_find_day(self.sim_read_trial_rank(), self.sim_read_days())
            if day is None:
                return False
            state.day, self.sim_day_next, self.sim_day_other = day, day + 1, None
            if self.sim.has_money:
                state.debt = self.sim_read_debt()
            state.status = dict.fromkeys(self.sim_read_status())
            self.sim_day_read, self.sim_actions = True, actions
        if not state.end and attrs:
            state.end = self.sim_guess_end(attrs)
        state.attrs, state.stamina, state.actions, state.mood = attrs, stamina, actions, self.sim_read_mood()
        if self.sim.has_money:
            state.money = self.sim_read_money() or state.money
        logger.attr('SimDay', f'day {state.day + 1}, {actions} actions, stamina {stamina}, mood {state.mood}, '
                                f'{attrs}, {state.money}')
        return True

    """
    Pages
    """

    def sim_on_run(self):
        """
        A day of training: look at the trainings, then train or rest
        """
        if self.sim_plan == 'rest':
            if self.click_interval(SIM_REST, interval=3):
                self.sim_acted = True
            return
        if not self.sim_read:
            self.sim_read = self.sim_update_state()
            if not self.sim_read:
                return
        self.click_interval(SIM_TRAIN, interval=3)

    def sim_on_train(self):
        if self.sim_plan == 'rest':
            self.appear_then_click(MENU_CLOSE, interval=2)
            return
        chosen = self.sim_training_chosen()
        if chosen is None:
            # Open the page again, a tap on a training that may be the chosen one would train
            if self.sim_moving.start().reached() and self.appear_then_click(MENU_CLOSE, interval=4):
                logger.warning(f'No training stands out for {SIM_LATE} s, open the page again')
            return
        self.sim_moving.clear()
        if chosen != self.sim_chosen:
            self.sim_chosen, self.sim_view = chosen, None
            self.sim_view_timer.reset()
            self.sim_view_late.reset()
            self.sim_late.reset()
        if self.sim_plan is None and chosen not in self.sim_views:
            late = self.sim_late.start().reached()
            view = self.sim_read_training(late=late)
            # The numbers count up while the page comes in: the same twice
            if view is None or view != self.sim_view:
                if view and self.sim_view:
                    logger.info(f'The numbers of training {chosen + 1} moved: {self.sim_view.gains} -> {view.gains}')
                self.sim_view = view
                if view is None or not self.sim_is_late(f'Training {chosen + 1}'):
                    return
            if not self.sim_view_timer.reached():
                return
            if any(view.gains == other.gains for other in self.sim_views.values()) and not self.sim_view_late.reached():
                return
            self.sim_views[chosen], self.sim_levels[chosen] = view, view.level
            self.sim_gauge_timer.reset()
        missing = self.sim_trainings_left()
        if self.sim_plan is None and missing:
            # A second tap trains, so it waits for a page that is slow to show the first one
            self.click_interval(self.sim_training_button(missing[0]), interval=4)
            return
        if self.sim_plan is None:
            if not self.sim_update_gauges():
                return
            self.sim_plan = self.sim_decide_action()
            if self.sim_plan == 'rest':
                return
        # A tap on the chosen one trains, so it is always told apart on this very screenshot, not on what was read
        go = chosen == self.sim_plan
        if self.click_interval(self.sim_training_button(self.sim_plan, chosen=go), interval=2) and go:
            self.sim_acted = True

    def sim_trainings_left(self):
        """
        Returns:
            list[int]: Trainings to look at, the one of the goal last: it is chosen most, then one tap trains
        """
        goal = self.sim.goal(self.state.end) if self.state.end else None
        last = self.sim.attrs.index(goal[0]) if goal else None
        return sorted((i for i in range(len(self.sim.trains)) if i not in self.sim_views), key=lambda i: (i == last, i))

    def sim_update_gauges(self):
        """
        Pages:
            in: training page

        Returns:
            bool: If the state is the one of this action
        """
        state = self.state
        attrs = self.sim_read_gauges()
        if attrs is None and not self.sim_gauge_timer.reached():
            return False
        state.attrs = attrs or state.attrs or dict.fromkeys(self.sim.attrs, SIM_ATTR_GUESS)
        state.end = state.end or self.sim_guess_end(state.attrs)
        state.stamina = self.sim_read_stamina(OCR_SIM_TRAIN_STAMINA) or state.stamina
        state.mood = self.sim_read_mood(SIM_TRAIN_MOOD_AREA)
        if self.sim.has_money:
            state.money = self.sim_read_money() or state.money
        logger.attr('SimState', f'day {state.day + 1}, {state.actions} actions, stamina {state.stamina}, '
                                f'mood {state.mood}, {state.attrs}, {state.money}')
        return True

    def sim_decide_action(self):
        """
        Returns:
            int | str: Index of a training, or 'rest'
        """
        state = self.state
        worth = {}
        for index, view in self.sim_views.items():
            option = index + 1
            level = self.sim.trains[option][min(view.level, len(self.sim.trains[option])) - 1]
            worth[index] = self.policy.train_worth(
                state, view.gains, view.fail, supports=view.supports, stamina=level['stamina'], option=option,
                money=level['money'])
            # 修行遇到瓶颈, at 100 % the game only lets you rest
            if self.sim.has_money and level['money'] > state.money or view.fail >= 1:
                worth[index] = -999.
        best = max(worth, key=worth.get)
        rest = self.policy.rest_worth(state)
        state.gain = state.gain * 0.8 + sum(self.sim_views[best].gains.values()) * 0.2
        logger.attr('SimWorth', {**{i + 1: round(v, 1) for i, v in sorted(worth.items())}, 'rest': round(rest, 1)})
        return 'rest' if rest > worth[best] else best

    def sim_on_outing(self):
        points = self.sim_read_points()
        if points is None:
            if not self.sim_is_late('The outing points'):
                return
            points = self.sim_points
        self.sim_points = points
        self.sim_plan, self.sim_read, self.sim_views = None, False, {}
        self.state.outing = bool(points)
        if self.sim_guild_seen:
            # The voucher bought is on the map now
            self.sim_guild_seen, self.sim_hunted, self.sim_pins_read, self.sim_hunt_tries = False, True, False, 0
            self.sim_pins_again = 3 if self.sim_hunting else 0
        if not self.sim_pins_read:
            pins = self.sim_read_pins()
            if self.sim_pins_again and not any(p.label in HUNT_LABELS for p in pins):
                # Its 悬赏令 comes in after the others
                self.sim_pins_again -= 1
                return
            for pin in pins:
                old = [p for p in self.sim_pins if p.same(pin) and p.label == pin.label]
                pin.event = old[0].event if old else None
            self.sim_pins, self.sim_pins_read = pins, True
            return
        if points and self.sim_hunt_wanted():
            self.click_interval(SIM_VOUCHER, interval=3)
            return
        unknown = [p for p in self.sim_pins if p.event is None]
        if points and unknown:
            self.sim_pin, self.sim_goal_pin = unknown[0], None
            if self.click_interval(unknown[0].button, interval=2):
                unknown[0].tries += 1
                if unknown[0].tries > 3:
                    unknown[0].event = UNKNOWN
            return
        known = [p for p in self.sim_pins if p.event != UNKNOWN]
        if not points or not known:
            if self.sim.has_money and not self.sim_shopped:
                self.click_interval(SIM_SHOP, interval=3)
                return
            self.sim_leaving = True
            self.click_interval(SIM_OUTING_CHECK, interval=3)
            return
        worth = {i: self.policy.event_worth(self.state, p.event) for i, p in enumerate(known)}
        best = max(worth, key=worth.get)
        self.sim_pin = self.sim_goal_pin = known[best]
        if self.click_interval(known[best].button, interval=2):
            logger.attr('SimEvents', {self.sim.events[p.event]['name']['cn']: round(worth[i], 1)
                                      for i, p in enumerate(known)})

    def sim_on_card(self):
        pin = self.sim_pin
        leaving = not self.sim_left.reached()
        if leaving and (pin is None or pin.event is not None):
            return
        event = self.sim_read_event()
        if pin is not None and event is not None and pin.event != event:
            # A new card was read, the next pin starts over
            pin.event = event
            self.device.click_record_clear()
        if leaving:
            return
        if event is None and pin is not None and pin is self.sim_goal_pin:
            # Its card was read before
            if not self.sim_is_late('The event of the card'):
                return
            event = pin.event
        if pin is not None and pin is self.sim_goal_pin and event is not None:
            # Its own pin is gone after the tap on start
            best = max((self.policy.event_worth(self.state, p.event) for p in self.sim_pins
                        if p.event not in (None, UNKNOWN)), default=float('-inf'))
            if self.policy.event_worth(self.state, event) >= best:
                if self.click_interval(SIM_CARD_START, interval=3):
                    self.sim_event = event
                    # With a hunt over the next one can be had
                    self.sim_hunted = False
                    if pin in self.sim_pins:
                        self.sim_pins.remove(pin)
                        self.sim_points = max(self.sim_points - 1, 0)
                return
        if self.appear_then_click(SIM_CARD_LEAVE, interval=2):
            self.sim_card_closing.reset()
            self.sim_left.reset()

    def sim_on_text(self):
        """
        The text of an event waits for one of its options
        """
        ready, self.sim_options_seen = self.sim_options_seen, self.sim_options_ready()
        if self.sim_options_seen:
            # Twice, and not again while the one taken fades
            if not ready or not self.sim_option_timer.reached():
                return
        elif not self.sim_late.start().reached() and not self.sim_text_timer.reached():
            # The text is still written, a tap below it shows all of it and does nothing to the options
            if self.click_interval(SIM_TEXT_NEXT, interval=0.6):
                # SIM_LATE ends it before the click limit
                self.device.click_record_remove(SIM_TEXT_NEXT)
                self.sim_text_tapped.reset()
            return
        options = self.sim_read_options()
        if not options and self.sim_is_late('The options'):
            options = self.sim_last_option()
            if not options:
                self.click_interval(SIM_TEXT_NEXT, interval=3)
        if not options:
            self.sim_text_timer.reset()
            return
        event = self.sim_event or self.sim_read_event()
        if self.click_interval(self.sim_pick_option(event, options).button, interval=2.5):
            self.sim_text_timer.reset()
            self.sim_option_timer.reset()
            self.sim_late.clear()

    def sim_pick_option(self, event, options):
        """
        Args:
            event (int | None):
            options (list[SimOption]): As they stand on the screen

        Returns:
            SimOption: The one worth most. Nothing outside the run depends on it, so the first one if none is known
        """
        rows = self.sim.event_options(event)
        worth = []
        for option in options:
            ident = self.sim.match_option(option.text, rows)
            if ident is not None:
                worth.append((self.policy.pick_worth(self.state, event, ident), option, ident))
        logger.attr('SimOptions', {o.number: (i, round(w, 1)) for w, o, i in worth})
        if not worth:
            logger.warning(f'No option of event {event} is known: {[o.text for o in options]}')
            return options[0]
        return max(worth, key=lambda row: row[0])[1]

    def sim_on_shop(self):
        if not self.sim_shopped:
            self.sim_shop_visit()
            self.sim_shopped = True
        if self.sim_left.reached() and self.appear_then_click(SIM_SHOP_LEAVE, interval=2):
            self.sim_left.reset()

    def sim_on_trial(self):
        self.sim_plan, self.sim_read, self.sim_views = None, False, {}
        if self.sim_trial_can_skip():
            self.appear_then_click(SIM_TRIAL_SKIP, interval=5)
            return
        # The skip comes in a moment after the page
        if not self.sim_trial_timer.reached():
            return
        self.appear_then_click(SIM_TRIAL_START, interval=5)

    def sim_on_trial_team(self):
        """
        The team of the trial is fixed
        """
        if self.click_interval(SIM_TRIAL_GO, interval=5):
            self.sim_fighting = True

    def sim_fight(self):
        """
        Pages:
            in: the way into a trial
            out: its result, or CHALLENGE FAILED
        """
        self.sim_fighting = False
        self.sim_fights += 1
        # Two fights of one trial skip six stories, with their questions that is the click limit (CN 12-24)
        self.device.click_record_clear()
        SimFight(config=self.config, device=self.device).combat_execute()

    def sim_on_result(self):
        """
        A trial that was won is not fought again for its last goal. Three stars let later runs skip it, but the next run
        has to fight it at worst, which is the same try for the same time. The goal itself pays ten points of each
        attribute, a training, and nothing for the final score, an ending or a mission.
        """
        self.click_interval(SIM_RESULT_BACK, interval=2)

    def sim_on_ending(self):
        """
        The run is good for more than one ending: the one it was played for
        """
        if not self.sim_result_timer.reached():
            return
        wanted = sorted(self.sim.ends).index(self.state.end) if self.state.end else None
        if wanted is not None and self.sim_ending_chosen() != wanted and self.sim_ending_taps < 3:
            x, y = self.sim_layout(SIM_ENDING_XY)[wanted]
            if self.click_interval(ClickButton((x - 12, y - 12, x + 12, y + 12), name='SIM_ENDING'), interval=2):
                self.sim_ending_taps += 1
            return
        self.appear_then_click(SIM_ENDING_GO, interval=4)

    def sim_on_end(self):
        """
        The ending with its grade and score
        """
        if not self.sim_result_timer.reached():
            return
        if self.click_interval(SIM_END_BACK, interval=4):
            text = self.sim_layout(OCR_SIM_END_SCORE).ocr_single_line(self.device.image)
            self.sim_score = int(''.join(re.findall(r'\d', text)) or 0)
            logger.attr('SimScore', f'{self.sim_score} {self.state.attrs}')

    def sim_on_defeat(self):
        if self.sim_fights >= SIM_FIGHTS_LOST:
            if not self.sim_lost:
                logger.warning(f'The trial was lost {self.sim_fights} times, leave this sim for today')
            self.sim_lost = True
            self.click_interval(SIM_FAILED_BACK, interval=3)
            return
        if self.click_interval(SIM_FAILED_AGAIN, interval=5):
            self.sim_fighting = True

    """
    The run
    """

    def handle_sim_guide(self, page=''):
        """
        The guides of the first runs. Every step of them is in the data. The three that buy something are answered on
        their page of a run and for the money of the run, which ends with it; any other text is left to the player.

        Args:
            page (str): Of the run in progress, '' outside of one

        Returns:
            bool: If touched, or if the guide keeps the page from its own touches

        Raises:
            GuideWaitsError: If a guide nobody answers stands for GUIDE_SPOT_WAIT
        """
        if not self.sim_guide_timer.reached():
            return False
        if self.handle_guide_bubble():
            return True
        if page == 'card' or page.startswith('text'):
            # An event only costs what the run has, and nothing else on its panel reacts
            lit = self.sim_lit_button()
            if lit is not None:
                if self.click_interval(ClickButton(lit, name='SIM_GUIDE_LIT'), interval=2.5):
                    logger.info(f'Guide of the sim on {page}: the button it lights')
                return True
        found = read_guide(self.device.image, similarity=SIM_GUIDE_SIMILARITY)
        if found is None or not found[0]:
            # It takes as long to look for one as everything else on a page together
            self.sim_guide_timer.reset()
            self.sim_guide_wait.clear()
            return False
        text, target = found
        ident = self.sim_guide_step(text, page, target)
        step = self._guide_step(ident, target) if ident else None
        if step is None or step[2] >= GUIDE_SPOT_TRIES:
            # The text is written letter by letter
            if not self.sim_guide_wait.started():
                self.sim_guide_wait.start()
            elif self.sim_guide_wait.reached():
                raise GuideWaitsError(text)
            return True
        self.sim_guide_wait.clear()
        if self.click_interval(ClickButton(target, name='SIM_GUIDE'), interval=2.5):
            step[2] += 1
            self.device.click_record_clear()
            logger.info(f'Guide of the sim {ident}: {text}')
        return True

    def sim_guide_step(self, text, page='', target=(0, 0, 0, 0)):
        """
        Args:
            text (str): Of a forced guide
            page (str): Of the run in progress, '' outside of one
            target (tuple): Area to touch

        Returns:
            int | None: Its id if it is a step of this sim that spends nothing but the money of the run
        """
        if has_any_word(text, *GUIDE_LEFT_WORDS):
            return None
        ident = self.sim.match_guide(text)
        step = self.sim.guides.get(ident)
        if step is None or not step['buys']:
            return ident
        if (page and page == step['buys'] and self.sim.is_guide(text, ident)
                and self.sim_sells_for_coins(page, target, text=step.get('text', False))):
            return ident
        return None

    def handle_sim_popup(self):
        """
        The questions of a run are the one on leaving an outing with points left and the one on skipping a story
        that was seen before. Any other one is cancelled.

        Returns:
            bool: If a dialog is up
        """
        if not self.appear(POPUP_CONFIRM):
            return False
        if not self.sim_story_asked.reached():
            return True
        text = self.sim_question()
        if self.sim_is_story_seen(text) or self.sim_leaving and all(
                any(word in text for word in words) for words in SIM_OUTING_QUESTION):
            self.appear_then_click(POPUP_CONFIRM, interval=2)
        else:
            self.handle_popup_cancel()
        return True

    @staticmethod
    def sim_is_story_seen(text):
        """
        Args:
            text (str): What a dialog says

        Returns:
            bool: If it asks to skip a story that was seen before, and nothing else
        """
        text = re.sub(r'\W', '', text)
        for known in SIM_STORY_SEEN:
            asked, rest = text[:len(known)], text[len(known):]
            if SequenceMatcher(None, asked, known, autojunk=False).ratio() >= 0.9:
                return not SIM_STORY_COSTS.search(text) and (not rest or SIM_STORY_TICK.search(rest) is not None)
        return False

    def sim_question(self):
        """
        Returns:
            str: What the dialog on screen says

        Raises:
            GameNotRunningError: If it says that the game is over: the connection is gone, maintenance, another device
            NeedPlayerError: If the game reports the client
        """
        text = self.dialog_text()
        logger.attr('Dialog', text)
        if (error := server_notice(text)) is not None:
            raise error
        return text

    def sim_check_game(self):
        """
        On a page that is none of the sim.

        Raises:
            GameNotRunningError: If the game died
            GameStuckError: If the game is somewhere else, twice in a row
        """
        if not self.device.app_is_running():
            raise GameNotRunningError('Game died')
        page = next((page.name for page in Page.iter_pages() if page.check_button is not None
                     and page != page_event_sim and self.ui_page_appear(page)), '')
        if page and page == self.sim_elsewhere:
            raise GameStuckError(f'The game left the training sim for {page}')
        self.sim_elsewhere = page

    def sim_day_ends_turn(self):
        """
        The start of a day is where a run is left for the ordinary tasks, they come before this one.

        Returns:
            bool: If one of them is due, looked up once a day
        """
        if self.sim_day_asked:
            return False
        self.sim_day_asked = True
        return self.config.task_switched()

    def sim_run(self, until=None):
        """
        Plays the run on screen.

        Args:
            until (Timer): Leave the run before the next action after it is up, or at a new day if another task is due

        Returns:
            str: 'hub' when the run is over, 'time' when the time is up, 'lost' if the trial is too hard

        Raises:
            GameStuckError: On a page that is not known, or if the game left the sim
            GameNotRunningError: If the game died
            GuideWaitsError: If a guide asks for what only the player decides

        Pages:
            in: any page of a run
            out: hub of the event, or a page of the run
        """
        handlers = {
            'run': self.sim_on_run, 'train': self.sim_on_train, 'outing': self.sim_on_outing,
            'card': self.sim_on_card, 'text': self.sim_on_text, 'shop': self.sim_on_shop,
            'guild': self.sim_on_guild,
            'trial': self.sim_on_trial, 'trial_team': self.sim_on_trial_team, 'result': self.sim_on_result,
            'defeat': self.sim_on_defeat, 'ending': self.sim_on_ending, 'end': self.sim_on_end,
        }
        unknown = Timer(SIM_UNKNOWN, count=30).start()
        look = Timer(4, count=3).start()
        self.sim_elsewhere = ''
        quiet = Timer(0.6, count=1).start()
        lost = Timer(4, count=6).start()
        last = ''
        for _ in self.loop():
            # The talks of the event day before each trial and of the ending
            if self.handle_story_skip():
                self.sim_story_asked.reset()
                unknown.reset()
                quiet.reset()
                lost.reset()
                continue
            if self.handle_sim_popup():
                unknown.reset()
                continue
            page = self.sim_page()
            if page != last:
                logger.attr('SimPage', page or '-')
                self.sim_elsewhere, self.sim_at = '', page or 'unknown'
                look.reset()
                self.sim_late.clear()
                self.sim_moving.clear()
                self.sim_late_told.clear()
                if last == 'day' and page == 'outing' or page == 'day' and last != 'day':
                    self.sim_reset_day()
                if last in ('train', 'run') and page in ('', 'day') and self.sim_acted:
                    # The action was taken, the run page shows the old number for a moment
                    self.sim_actions, self.sim_acted = max(self.state.actions - 1, 0), False
                    self.sim_plan, self.sim_read, self.sim_views = None, False, {}
                if page == 'run' and self.sim_plan != 'rest':
                    # A page that was only lost for a moment keeps what was read of it
                    self.sim_plan, self.sim_read, self.sim_views = None, False, {}
                if page == 'text':
                    self.sim_text_timer.reset()
                    self.sim_options_seen = False
                if page == 'trial':
                    self.sim_trial_timer.reset()
                if page == 'guild':
                    self.sim_guild_timer.reset()
                    self.sim_guild_close = 0
                if page in ('outing', 'run'):
                    self.sim_left.clear()
                if page in ('ending', 'end'):
                    self.sim_result_timer.reset()
                if page not in ('outing', ''):
                    self.sim_leaving = False
                if page in ('day', 'text'):
                    # A day or an event went on
                    self.device.click_record_clear()
                last = page
            if page == 'hub':
                return 'hub'
            if self.handle_sim_guide(page):
                unknown.reset()
                continue
            if page.startswith('text') and not self.sim_card_closing.reached():
                continue
            if page in ('text', 'text_next') and not self.sim_text_closing.reached():
                continue
            if page in handlers:
                unknown.reset()
                quiet.reset()
                lost.reset()
                if page == 'trial' and self.sim_lost:
                    return 'lost'
                if page == 'run' and until is not None and self.sim_plan is None and (
                        until.reached() or self.sim_day_ends_turn()):
                    return 'time'
                handlers[page]()
                continue
            if page == 'text_next':
                # Many in a row are a long talk
                if self.click_interval(SIM_TEXT_NEXT, interval=0.6):
                    self.device.click_record_remove(SIM_TEXT_NEXT)
                    self.sim_text_tapped.reset()
                unknown.reset()
                continue
            if page == 'text_button':
                if self.sim_text_tapped.reached() and self.appear_then_click(SIM_TEXT_BUTTON, interval=1.5):
                    self.sim_text_closing.reset()
                unknown.reset()
                continue
            if self.sim_fighting:
                self.sim_fight()
                unknown.reset()
                continue
            if unknown.reached():
                raise GameStuckError('A page of the training sim that is not known')
            if look.reached():
                self.sim_check_game()
                look.reset()
            if self.sim_elsewhere:
                continue
            # A page the guide led to, 剑技
            if lost.reached() and self.appear_then_click(MENU_CLOSE, interval=2):
                continue
            taps = 1 if unknown.current_time() < SIM_TAPPING else 10
            if quiet.reached() and self.click_interval(SIM_TAP, interval=taps):
                self.device.click_record_remove(SIM_TAP)
