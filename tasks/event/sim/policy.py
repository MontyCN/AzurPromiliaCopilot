"""
What to do in a run of a training sim, from the numbers on the screen and the tables.

Everything is counted in one unit, a point of an attribute that is not the goal of the run. A decision takes the option
worth most: the gain of a training as its page shows it, the stamina it costs, the odds of failing, the effects of an
event option. No list of good events or options is written down here.

The prices (Weights) were found with dev_tools/event_sim_bench.py, which plays whole runs from the same tables; what
the tables do not say was read off runs of 2026-12-22 (JP), with the numbers at the place they are used.
"""
from dataclasses import dataclass, field, replace

from tasks.event.sim import data as d

# Share of the actions left that will be a training, the others a rest
TRAIN_SHARE = 0.72
# Stamina of an average training
TRAIN_STAMINA = 22
# What an outing point brings on an ordinary event
OUTING_WORTH = 30
# Part of the price of stamina and money in a run for the first ending, which asks for no attribute
NO_GOAL = 0.7
# Failing starts below this stamina after the training and grows with every point below it, faster near 0.
# Read: 100 -> 82 none, 63 -> 43 1 %, 60 -> 40 6 %, 45 -> 27 22 %, 45 -> 25 24 %, 40 -> 20 33 %, 20 -> 0 100 %
FAIL_FROM = 45
# Kinds of goods with one of each a day, 菜肴 and 甜品
FOOD = (3, 4)


@dataclass
class Weights:
    """Prices, in points of an attribute"""
    # The attribute of the ending, until it is safe
    goal: float = 1.6
    # A point of stamina
    stamina: float = 1.08
    # A point of the bond with a supporter on the first day, it falls to 0 at the last
    bond: float = 1.44
    # One step of mood, as a part of all that is still to train
    mood: float = 0.115
    # An exp of a training facility, for each training of it left
    level: float = 0.38
    # An event that may come later, as part of what it is worth
    later: float = 0.3
    # Money of the sim, as part of what the shops of the run make of it
    money: float = 0.6


# Found for each sim on its own, a new one starts from the defaults
WEIGHTS = {
    60002: Weights(stamina=0.64, later=0.18, money=0.45),
}


@dataclass
class RunState:
    """
    A run as far as it is known. The page shows nearly all of it, what it does not show keeps its default.
    """
    sim: d.SimData
    # Days done over the whole run, 0 on the first one
    day: int = 0
    actions: int = 3
    stamina: int = 100
    mood: int = 2
    attrs: dict = field(default_factory=dict)
    # Status id -> number of trainings or days left, None without an end
    status: dict = field(default_factory=dict)
    money: int = 0
    # To pay after the next trial
    debt: int = 0
    # On the outing map, with points left
    outing: bool = False
    # The ending this run is for
    end: int = 0
    # Average gain of a training, from the pages seen
    gain: float = 38

    def key(self):
        return (self.day, self.actions, self.stamina, self.mood, self.money, self.debt, self.outing, self.end,
                round(self.gain), *self.attrs.values(), *self.status)

    @property
    def phase(self):
        """
        Returns:
            int: 0, 1, 2
        """
        done = 0
        for index, days in enumerate(self.sim.days):
            done += days
            if self.day < done:
                return index
        return len(self.sim.days) - 1

    @property
    def phase_days(self):
        """
        Returns:
            int: Days to the next trial, today included
        """
        return max(sum(self.sim.days[:self.phase + 1]) - self.day, 0)

    @property
    def days_left(self):
        """
        Returns:
            int: Days after today
        """
        return max(sum(self.sim.days) - self.day - 1, 0)

    @property
    def actions_left(self):
        return self.days_left * self.sim.actions + self.actions

    @property
    def trains_left(self):
        return self.actions_left * TRAIN_SHARE

    @property
    def outings_left(self):
        """
        Returns:
            int: Outing points of the days to come, there is an outing after every day but the last
        """
        return self.days_left * self.sim.outings


class SimPolicy:
    def __init__(self, sim, weights=None):
        """
        Args:
            sim (SimData):
            weights (Weights):
        """
        self.sim = sim
        self.w = weights or WEIGHTS.get(sim.id) or Weights()
        self._memo_key, self._memo = None, {}
        # What the shops sell that is nothing but attributes: price, attributes
        self.attr_goods = {(goods['cost'], tuple(map(tuple, parts))) for goods in sim.goods.values()
                           for kind, parts in goods.get('gives', ()) if kind == d.ATTR_ADD and goods['cost']}

    """
    Prices
    """

    def attr_price(self, state, attr):
        """
        The goal comes first until what the days left bring by themselves reaches it.
        """
        goal = self.sim.goal(state.end) if state.end else None
        if goal is None or goal[0] != attr:
            return 1.0
        have = state.attrs.get(attr, 0)
        if have >= goal[1] + 20:
            # Its score factor keeps rising with the grade
            return 1.1
        return self.w.goal

    def price_level(self, state):
        """
        Stamina and money buy less in a run without an attribute to aim at
        """
        return 1.0 if state.end and self.sim.goal(state.end) else NO_GOAL

    def stamina_price(self, state):
        # What is left after the last action is worth nothing
        need = state.trains_left * TRAIN_STAMINA
        return self.w.stamina * min(1.0, need / 60) * self.price_level(state)

    def money_price(self, state):
        """
        The shops sell attributes at a fixed price (神秘绘彩, 25 for 1,600), one of each kind a day. So money is worth
        that until there is enough of it for all outings left, and nothing when the last one is over.

        Returns:
            float: Of 1 尤尼
        """
        if not self.sim.has_money or not state.outings_left and not state.outing:
            return 0.0
        room = sum(cost for cost, _ in self.attr_goods) * (state.days_left + state.outing)
        spare = min(max(room - state.money + state.debt * 0.3, 0) / room, 1.0) if room else 0.0
        best = max((sum(p[1] * self.attr_price(state, p[0]) for p in parts) / cost for cost, parts in self.attr_goods),
                   default=0.0)
        return self.w.money * spare * self.price_level(state) * best

    def bond_price(self, state):
        return self.w.bond * state.actions_left / (sum(self.sim.days) * self.sim.actions)

    """
    Effects
    """

    def check_odds(self, state, check, dice=0):
        """
        A check rolls the dice of the sim and adds the bonus of the attribute's grade; it is passed from the difficulty
        on.

        Args:
            check (list[int]): Attribute, difficulty, its class
            dice (int): Bonus of effects

        Returns:
            float:
        """
        attr, need, _ = check
        if not attr:
            return 1.0
        bonus = self.sim.rates[self.sim.rate(state.attrs.get(attr, 0)) - 1][1] + dice
        for ident in state.status:
            for kind, parts in self.status_effects(ident):
                if kind == d.DICE_ADD:
                    bonus += parts[0][0]
                elif kind == d.DICE_CUT:
                    bonus -= parts[0][0]
        rolls = [0]
        for _ in range(self.sim.dice):
            rolls = [r + side for r in rolls for side in range(1, 7)]
        return sum(r + bonus >= need for r in rolls) / len(rolls)

    def status_effects(self, ident):
        """
        Returns:
            list[tuple[int, list[list[int]]]]:
        """
        row = self.sim.status.get(ident)
        return [self.sim.effects[i] for i in row['effects'] if i in self.sim.effects] + row.get('own', []) \
            if row else []

    def status_worth(self, state, ident):
        row = self.sim.status.get(ident)
        if row is None or ident in state.status:
            return 0.0
        return self.lasting_worth(state, self.status_effects(ident), row['charge'], row['days'])

    def lasting_worth(self, state, effects, charge=0, days=0):
        """
        Args:
            state (RunState):
            effects (list[tuple[int, list[list[int]]]]): Kinds and their numbers
            charge (int): Trainings it lasts
            days (int): Days it lasts, if not trainings
        """
        trains = state.trains_left
        outings = state.outings_left
        if charge:
            trains = min(trains, charge)
        elif days < 100:
            trains = min(trains, days * self.sim.actions * TRAIN_SHARE)
            outings = min(outings, days * self.sim.outings)
        gain = state.gain
        worth = 0.0
        for kind, parts in effects:
            value = parts[0][-1] / 10000 if parts and parts[0] else 0
            if kind == d.TRAIN_GAIN:
                for attr, ratio in (p for p in parts if len(p) == 2):
                    # A training brings half its gain to its own attribute; for a single one it is chosen on purpose
                    share = 0.6 if charge and len(parts) == 1 else 0.3
                    worth += ratio / 10000 * gain * share * trains * self.attr_price(state, attr)
            elif kind == d.FAIL_RATE:
                worth += (1 - value) * 0.05 * gain * trains
            elif kind == d.TRAIN_STAMINA:
                worth += (1 - value) * TRAIN_STAMINA * trains * self.stamina_price(state)
            elif kind == d.BOND_GAIN:
                worth += value * 14 * trains * self.bond_price(state)
            elif kind == d.OUTING_GAIN:
                worth += value * 20 * outings
            elif kind == d.REST_GAIN:
                worth += value * 66 * trains / 3 * self.stamina_price(state)
            elif kind == d.TRIAL_GAIN:
                # 36 of each attribute for three stars at the first trial
                worth += value * 200 * (len(self.sim.days) - state.phase)
            elif kind == d.TRAIN_PRICE:
                worth += (1 - value) * 800 * trains * self.money_price(state)
            elif kind == d.MONEY_GAIN:
                worth += value * 2000 * outings * self.money_price(state)
            elif kind in (d.DICE_ADD, d.DICE_CUT):
                worth += (4 if kind == d.DICE_ADD else -4) * min(outings, 8)
        return worth

    def effect_worth(self, state, ident, depth=2):
        effect = self.sim.effects.get(ident)
        return 0.0 if effect is None else self.kind_worth(state, *effect, depth=depth)

    def kind_worth(self, state, kind, parts, depth=2):
        first = parts[0] if parts and parts[0] else [0]
        if kind == d.STAMINA_ADD:
            return min(first[0], self.sim.stamina_max - state.stamina) * self.stamina_price(state)
        if kind == d.STAMINA_CUT:
            return -min(first[0], state.stamina) * self.stamina_price(state)
        if kind in (d.ATTR_ADD, d.ATTR_CUT):
            value = sum(p[1] * self.attr_price(state, p[0]) for p in parts if len(p) > 1)
            return value if kind == d.ATTR_ADD else -value
        if kind == d.MOOD_ADD:
            if state.mood >= len(self.sim.moods):
                return 0.0
            return self.w.mood * state.gain * state.trains_left
        if kind == d.MOOD_CUT:
            return -self.w.mood * state.gain * state.trains_left if state.mood > 1 else 0.0
        if kind == d.STATUS:
            return self.status_worth(state, first[0])
        if kind == d.BOND:
            return first[1] * self.bond_price(state) if len(first) > 1 else 0.0
        if kind == d.HERO:
            # A supporter more on the trainings of the days to come
            return 40 * self.bond_price(state)
        if kind == d.WANTED and depth and (state.outing or state.days_left):
            # The rest of a hunt, there at once
            return max(self.event_worth(state, first[0], depth=depth - 1) - OUTING_WORTH, 0.0)
        if kind == d.EVENT and depth and state.days_left:
            return self.w.later * self.event_worth(state, first[0], depth=depth - 1) if first[0] in self.sim.events \
                else 0.0
        if kind == d.MONEY_ADD:
            return first[0] * self.money_price(state)
        if kind == d.MONEY_CUT:
            return -first[0] * self.money_price(state)
        if kind == d.TRAIN_EXP:
            return first[1] * self.w.level * state.trains_left / 4 * 5 if len(first) > 1 else 0.0
        if kind in (d.AFTER_DAYS, d.AFTER_TRAINS) and depth:
            return sum(self.effect_worth(state, p[-1], depth - 1) for p in parts if p)
        if kind == d.ONE_OF:
            total = sum(p[1] for p in parts if len(p) > 1)
            return sum(self.effect_worth(state, p[0], depth) * p[1] for p in parts if len(p) > 1) / (total or 1)
        return 0.0

    def effects_worth(self, state, idents, depth=2):
        return sum(self.effect_worth(state, i, depth) for i in idents)

    """
    Events
    """

    def outing_effects_worth(self, state, idents, depth=2):
        """
        A status like 明察秋毫 raises the points of attributes an outing gives, JP 2026-12-23: 75 points became 82
        """
        more = sum(parts[0][0] / 10000 for ident in state.status for kind, parts in self.status_effects(ident)
                   if kind == d.OUTING_GAIN)
        return sum(self.effect_worth(state, i, depth) * (1 + more * (self.sim.effects.get(i, [0])[0] == d.ATTR_ADD))
                   for i in idents)

    def option_worth(self, state, ident, depth=2, marks=()):
        """
        Args:
            ident (int): Option
            marks (tuple): What the checks passed before it in the event left, see SimData.marks()

        Returns:
            float: What an option brings on average, with what follows it
        """
        option = self.sim.options[ident]
        event = self.option_event(ident)
        odds = self.check_odds(state, option['check'])
        won = self.outing_effects_worth(state, option['effects'], depth) \
            + self.step_worth(state, event, option['next'], depth, self.sim.marks(marks, option['effects']))
        if odds >= 1:
            return won
        lost = self.outing_effects_worth(state, option['fail'], depth) \
            + self.step_worth(state, event, option['fail_next'], depth, marks)
        return odds * won + (1 - odds) * lost

    def pick_worth(self, state, event, ident):
        """
        Args:
            event (int | None): None if its title was not read

        Returns:
            float: Of an option on the screen. How many checks of the event were passed is not known, so on average
        """
        counts = {(cond[2], n) for cond in self.sim.conditions(event) for n in range(cond[3] + 1)}
        cases = [((counter, n),) for counter, n in counts] or [()]
        return sum(self.option_worth(state, ident, marks=marks) for marks in cases) / len(cases)

    def option_event(self, ident):
        if not hasattr(self, '_owner'):
            self._owner = {i: key for key, event in self.sim.events.items()
                           for picks in event['choices'].values() for i in picks}
        return self._owner.get(ident)

    def step_worth(self, state, event, step, depth=2, marks=()):
        picks = self.sim.events[event]['choices'].get(str(step)) if step and event else None
        picks = [i for i in picks or () if self.sim.is_open(i, marks)]
        if not picks:
            return 0.0
        # The branches of an event meet again, each step is counted once for a state
        key = state.key()
        if key != self._memo_key:
            self._memo_key, self._memo = key, {}
        memo = event, step, depth, marks
        if memo not in self._memo:
            self._memo[memo] = self._step_worth(state, picks, depth, marks)
        return self._memo[memo]

    def _step_worth(self, state, picks, depth, marks):
        worths = sorted((self.option_worth(state, i, depth, marks) for i in picks), reverse=True)
        if len(worths) <= 3:
            return worths[0]
        # Three of them come up
        n = len(worths)
        total, left = 0.0, 1.0
        for index, worth in enumerate(worths[:n - 2]):
            odds = 3 / (n - index)
            total += left * odds * worth
            left *= 1 - odds
        return total

    def event_worth(self, state, ident, depth=2):
        """
        Returns:
            float: What an event brings on average with the best options
        """
        event = self.sim.events[ident]
        return self.step_worth(state, ident, event['start'], depth)

    """
    Shops of a run
    """

    def goods_worth(self, state, ident):
        """
        Returns:
            float: What an article brings, its price not counted. 0 if its text says nothing known
        """
        goods = self.sim.goods[ident]
        if goods.get('train'):
            attr, points, stamina, money = goods['train']
            goal = self.sim.goal(state.end) if state.end else None
            trains = state.trains_left * (0.5 if goal and goal[0] == attr else 0.17 if goal else 0.25)
            gain = sum(self.attr_price(state, a) for a in self.sim.attrs) * points
            return trains * (gain - stamina * self.stamina_price(state) - money * self.money_price(state))
        now = (d.STAMINA_ADD, d.ATTR_ADD, d.MOOD_ADD)
        gives = goods.get('gives', ())
        worth = sum(self.kind_worth(state, kind, parts) for kind, parts in gives if kind in now)
        for kind, parts in gives:
            if kind == d.EVENT:
                # 狩猎凭证: its hunt takes a point of an outing, of this one or of the next
                worth += max(self.event_worth(state, parts[0][0]) - OUTING_WORTH, 0.0)
        rest = [g for g in gives if g[0] not in (*now, d.EVENT)]
        return worth + self.lasting_worth(state, rest, goods.get('charge', 0), goods.get('for', 0))

    def money_free(self, state):
        """
        Returns:
            int: Money for the shops: not that of the trainings of tomorrow, nor what the next debt takes beyond what
                a trial with two of its three goals pays
        """
        tomorrow = self.sim.actions * max(rows[0]['money'] for rows in self.sim.trains.values()) if state.days_left \
            else 0
        pays = [part[0] for trial in self.sim.trials.values()
                if trial['phase'] == state.phase + 1 and not trial['hard'] and trial['effects']
                for kind, parts in (self.sim.effects.get(i, (0, ())) for i in trial['effects'][-2])
                if kind == d.MONEY_ADD for part in parts]
        return int(state.money - tomorrow - max(state.debt - min(pays, default=0), 0))

    def goods_choice(self, state, offers):
        """
        Args:
            state (RunState):
            offers (dict[int, int]): Article -> what it costs, with what is still to pay later

        Returns:
            int | None: The article that brings most for its money, None if none is worth it or the money is short
        """
        free = self.money_free(state)
        # Nothing can be bought after the last outing
        price = self.money_price(state) if state.days_left > 1 else 0.0
        worth = {i: self.goods_worth(state, i) / cost for i, cost in offers.items() if 0 < cost <= free}
        best = max(worth, key=worth.get, default=None)
        return best if best is not None and worth[best] > price else None

    def goods_list(self, state, offers):
        """
        Args:
            state (RunState):
            offers (dict[int, int]): Article -> what it costs, with what is still to pay later

        Returns:
            list[int]: Articles to buy, best first. Each is sold once a day, of the food (kinds 3 and 4) one of a kind
        """
        state, offers, out = replace(state, attrs=dict(state.attrs)), dict(offers), []
        while (pick := self.goods_choice(state, offers)) is not None:
            out.append(pick)
            goods = self.sim.goods[pick]
            state.money -= offers[pick]
            gives = goods.get('gives', ())
            for kind, parts in gives:
                if kind == d.ATTR_ADD:
                    for attr, points in parts:
                        state.attrs[attr] = state.attrs.get(attr, 0) + points
                elif kind == d.STAMINA_ADD:
                    state.stamina = min(state.stamina + parts[0][0], self.sim.stamina_max)
                elif kind == d.MOOD_ADD:
                    state.mood = min(state.mood + 1, len(self.sim.moods))
            if goods['kind'] in FOOD:
                offers = {i: cost for i, cost in offers.items() if self.sim.goods[i]['kind'] != goods['kind']}
            else:
                offers.pop(pick)
        return out

    """
    Actions of a day
    """

    @staticmethod
    def fail_odds(left):
        """
        Args:
            left (float): Stamina after the training

        Returns:
            float:
        """
        below = min(max(FAIL_FROM - left, 0), FAIL_FROM)
        return min(below * 0.011 + (below / FAIL_FROM) ** 4 * 0.505, 1.0)

    def train_worth(self, state, gains, fail, supports=0, stamina=TRAIN_STAMINA, option=None, money=0):
        """
        Args:
            gains (dict[int, int]): Attribute -> gain, as the page shows it
            fail (float): Odds of failing, as the page shows them
            supports (int): Supporters at the training
            stamina (float): It costs
            option (int): Which training, for the exp of its facility
            money (int): It costs

        Returns:
            float:
        """
        won = sum(gain * self.attr_price(state, attr) for attr, gain in gains.items())
        won += supports * 7 * self.bond_price(state)
        if option in self.sim.trains and self.sim.trains[option][0]['gives']:
            won += self.w.level * state.trains_left / 4 * 5
        # A failed one brings a part of it and may cost the mood
        lost = won * self.sim.fail_factor - self.w.mood * state.gain * state.trains_left * 0.5
        worth = (1 - fail) * won + fail * lost
        return worth - min(stamina, state.stamina) * self.stamina_price(state) - money * self.money_price(state)

    def rest_worth(self, state):
        total = sum(r['weight'] for r in self.sim.rests) or 1
        worth = 0.0
        for rest in self.sim.rests:
            gain = min(rest['stamina'], self.sim.stamina_max - state.stamina)
            pays = gain * self.stamina_price(state) + rest['money'] * self.money_price(state)
            worth += rest['weight'] / total * pays
        return worth
