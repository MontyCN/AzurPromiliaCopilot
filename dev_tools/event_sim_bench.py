"""
Plays whole runs of a training sim from its tables, to compare policies (tasks/event/sim/policy.py) without the game.

    python -m dev_tools.event_sim_bench 60001 --end 103 --runs 200
    python -m dev_tools.event_sim_bench 60001 --end 103 --runs 200 --set goal=2.0 --set stamina=0.5
    python -m dev_tools.event_sim_bench 60001 --end 103 --runs 200 --greedy      # the largest gain, rest below 40

The rules are those of the tables. What they do not say is read off a run on JP on 2026-12-22: supporters add up,
a training of a bond is a very good one (x1.2), the odds of failing (policy.FAIL_FROM), three stars at each trial.
"""
import argparse
import copy
import random
from statistics import mean

from tasks.event.sim import data as d
from tasks.event.sim.policy import RunState, SimPolicy, Weights

# Kinds that are a factor, the others add up
RATIOS = (d.TRAIN_STAMINA, d.FAIL_RATE, d.TRAIN_PRICE)
# Bonds with the supporters of the cultivation between the runs
LEAD_BOND, EXTRA_BOND = 20, 16


class Run:
    def __init__(self, sim, start, end, policy, greedy=False, rng=random, extra=None):
        self.sim, self.policy, self.greedy, self.rng = sim, policy, greedy, rng
        self.start = sim.starts[start]
        self.state = RunState(sim, actions=sim.actions, stamina=sim.stamina, mood=sim.mood, end=end,
                              attrs={a: 0 for a in sim.attrs})
        self.exp = {t: 0 for t in sim.trains}
        helpers = list(self.start['assists']) + self.pick_extra(extra)
        self.bonds = {a: LEAD_BOND if a % 100 <= 1 else EXTRA_BOND for a in helpers}
        self.pins = {}
        self.unlocked = set()
        self.done = set()
        self.late = []
        # Articles of the shops of the run: which vouchers are on sale, trainings put up for good
        self.vouchers = {i for i, g in sim.goods.items() if self.sold(i) and g['kind'] == 2 and g['order'] <= 2}
        self.hunted = set()
        self.built = {}
        self.debts = {}
        self.log = {'spent': 0, 'hunt': 0, 'train': 0, 'rest': 0, 'fail': 0, 'outing': 0, 'gain': []}
        self.apply(self.start['effects'])
        self.state.debt = self.debts.get(1, 0)

    def pick_extra(self, extra):
        pool = [a for a, row in self.sim.assists.items()
                if a not in self.start['assists'] and a not in self.start['locked'] and not row['kibo']]
        return list(extra or self.rng.sample(pool, min(self.start['extra'], len(pool))))

    def level(self, assist):
        """The level of a supporter: as many as its bond has passed"""
        levels = self.sim.assists[assist]['levels']
        done = sum(self.bonds[assist] >= x['need'] for x in levels)
        return levels[min(done, len(levels) - 1)]

    def status_ratio(self, kind, attr=None):
        out = 1.0 if kind in RATIOS else 0.0
        for ident in self.state.status:
            for k, parts in self.policy.status_effects(ident):
                if k != kind:
                    continue
                if kind in RATIOS:
                    out *= parts[0][-1] / 10000
                elif kind == d.TRAIN_GAIN:
                    out += sum(p[1] for p in parts if p[0] == attr) / 10000
                else:
                    out += parts[0][-1] / 10000
        return out

    def add_bond(self, assist, points):
        if assist not in self.bonds:
            return
        before = self.level(assist)
        self.bonds[assist] += points * (1 + self.status_ratio(d.BOND_GAIN))
        after = self.level(assist)
        if after is not before:
            self.apply(after['effects'])

    def apply(self, idents, outing=False):
        self.apply_rows([self.sim.effects[i] for i in idents if i in self.sim.effects], outing)

    def apply_rows(self, rows, outing=False):
        s = self.state
        for kind, parts in rows:
            first = parts[0] if parts and parts[0] else [0]
            if kind == d.STAMINA_ADD:
                s.stamina = min(s.stamina + first[0], self.sim.stamina_max)
            elif kind == d.STAMINA_CUT:
                s.stamina = max(s.stamina - first[0], 0)
            elif kind in (d.ATTR_ADD, d.ATTR_CUT):
                ratio = 1 + self.status_ratio(d.OUTING_GAIN) if outing else 1
                for p in parts:
                    s.attrs[p[0]] += int(p[1] * ratio) if kind == d.ATTR_ADD else -p[1]
            elif kind == d.MOOD_ADD:
                s.mood = min(s.mood + 1, len(self.sim.moods))
            elif kind == d.MOOD_CUT:
                s.mood = max(s.mood - 1, 1)
            elif kind == d.STATUS and first[0] in self.sim.status:
                row = self.sim.status[first[0]]
                s.status[first[0]] = ['charge', row['charge']] if row['charge'] else ['days', row['days']]
            elif kind == d.BOND and len(first) > 1:
                self.add_bond(first[0], first[1])
            elif kind == d.HERO:
                self.bonds.setdefault(first[0], 0)
            elif kind == d.EVENT:
                if first[0] in self.sim.events:
                    self.unlocked.add(first[0])
            elif kind == d.DEBT_PHASE:
                # Due after the trial of that phase
                self.debts[first[1]] = self.debts.get(first[1], 0) + first[0]
            elif kind == d.WANTED:
                self.pins[first[0]] = 999
            elif kind == d.GOODS:
                self.vouchers |= {p[0] for p in parts if p and self.sold(p[0])} - self.hunted
            elif kind == d.AFTER_DAYS:
                self.late.append([first[0], first[1:]])
            elif kind == d.MONEY_ADD:
                s.money += first[0]
            elif kind == d.MONEY_CUT:
                s.money -= first[0]
            elif kind == d.TRAIN_EXP:
                self.exp[first[0]] += first[1]
            elif kind == d.ONE_OF:
                pick = self.rng.choices([p[0] for p in parts], [p[1] for p in parts])[0]
                self.apply([pick], outing)

    """
    Shops
    """

    def sold(self, ident):
        return ident in self.sim.goods and self.start['start'] in self.sim.goods[ident]['starts']

    def offers(self, food):
        """The attributes are always there, of the food three dishes and three sweets a day, one of each to buy"""
        out, built = {}, self.next_built()
        for ident, goods in self.sim.goods.items():
            if not self.sold(ident) or goods['kind'] == 2:
                continue
            if goods['kind'] in (3, 4) and ident not in food.get(goods['kind'], ()):
                continue
            if goods.get('train') and ident not in built:
                continue
            out[ident] = self.sim.price(ident)
        return out

    def next_built(self):
        out = {}
        for ident, goods in self.sim.goods.items():
            if self.sold(ident) and goods.get('train') and ident not in self.built:
                out.setdefault(goods['train'][0], ident)
        return set(out.values())

    def buy(self, ident, cost):
        goods = self.sim.goods[ident]
        self.state.money -= cost
        self.log['spent'] += cost
        if goods.get('train'):
            self.built[ident] = goods['train']
        lasting = [g for g in goods.get('gives', ()) if g[0] not in (d.STAMINA_ADD, d.ATTR_ADD, d.MOOD_ADD, d.EVENT)]
        self.apply_rows([g for g in goods.get('gives', ()) if g not in lasting])
        if lasting:
            # As a status of its own
            row = {'effects': [], 'charge': goods.get('charge', 0), 'days': goods.get('for', 0), 'own': lasting}
            self.sim.status[-ident] = row
            self.state.status[-ident] = ['charge', row['charge']] if row['charge'] else ['days', row['days'] + 1]

    def shop(self):
        food = {}
        for kind in (3, 4):
            pool = [i for i, g in self.sim.goods.items() if g['kind'] == kind and self.sold(i)]
            food[kind] = self.rng.sample(pool, min(3, len(pool)))
        offers = self.offers(food)
        for pick in self.policy.goods_list(self.state, offers):
            self.buy(pick, offers[pick])

    def shop_voucher(self):
        """One voucher at a time"""
        if any(self.sim.events[i]['name']['cn'].startswith('高级狩猎') for i in self.pins):
            return
        pick = self.policy.goods_choice(self.state, {i: self.sim.goods[i]['cost'] for i in self.vouchers})
        if pick is not None:
            self.vouchers.discard(pick)
            self.hunted.add(pick)
            self.log['hunt'] += 1
            self.state.money -= self.sim.goods[pick]['cost']
            self.pins[self.sim.goods[pick]['gives'][0][1][0][0]] = 999

    """
    A training
    """

    def place(self):
        """Where the supporters stand for this action, and if it is a training of a bond"""
        out = {t: [] for t in self.sim.trains}
        for assist in self.bonds:
            level = self.level(assist)
            spots, weights = zip(*[(w[0], w[1]) for w in level['weights'] if len(w) > 1])
            spot = self.rng.choices(spots, weights)[0]
            if spot in out:
                out[spot].append((assist, self.rng.random() < level['bond_odds']))
        return out

    def preview(self, option, helpers):
        levels = self.sim.trains[option]
        row = levels[sum(self.exp[option] >= x['exp'] for x in levels) - 1]
        s = self.state
        ratio, add = 1.0, {}
        great = 1.0
        stamina = row['stamina'] * self.status_ratio(d.TRAIN_STAMINA)
        for assist, bond in helpers:
            level = self.level(assist)
            ratio += level['gain']
            if len(level['add']) == 2:
                # '101|1'
                add[level['add'][0][0]] = add.get(level['add'][0][0], 0) + level['add'][1][0]
            for p in level['add']:
                if len(p) == 2:
                    add[p[0]] = add.get(p[0], 0) + p[1]
            if bond:
                great *= level['bond_gain'] * self.sim.great_factor
        ratio *= great * self.sim.moods[s.mood - 1]
        for attr, points, more, _ in self.built.values():
            if attr % 100 == option:
                stamina += more
                add = {a: add.get(a, 0) + points for a in s.attrs}
        gains = {a: int(g * (ratio + self.status_ratio(d.TRAIN_GAIN, a))) + add.get(a, 0) for a, g in row['gain']}
        fail = SimPolicy.fail_odds(s.stamina - stamina) * self.status_ratio(d.FAIL_RATE)
        return gains, fail, stamina, row

    def action(self):
        s = self.state
        spots = self.place()
        views = {t: self.preview(t, spots[t]) for t in self.sim.trains}
        if self.greedy:
            best = max(views, key=lambda t: sum(views[t][0].values()))
            rest = s.stamina < 40
        else:
            worth = {t: self.policy.train_worth(s, v[0], v[1], supports=len(spots[t]), stamina=v[2], option=t,
                                                money=v[3]['money'])
                     # The game does not start one that must fail
                     if v[1] < 1 else -999. for t, v in views.items()}
            best = max(worth, key=worth.get)
            rest = self.policy.rest_worth(s) > worth[best]
        if rest:
            self.log['rest'] += 1
            pick = self.rng.choices(self.sim.rests, [r['weight'] for r in self.sim.rests])[0]
            s.stamina = min(int(s.stamina + pick['stamina'] * (1 + self.status_ratio(d.REST_GAIN))),
                            self.sim.stamina_max)
            s.money += pick['money']
            return
        gains, fail, stamina, row = views[best]
        self.log['train'] += 1
        failed = self.rng.random() < fail
        for attr, gain in gains.items():
            s.attrs[attr] += int(gain * self.sim.fail_factor) if failed else gain
        self.log['gain'].append(sum(gains.values()))
        s.gain = s.gain * 0.8 + sum(gains.values()) * 0.2
        s.stamina = max(s.stamina - stamina, 0)
        s.money -= int((row['money'] + sum(b[3] for b in self.built.values() if b[0] % 100 == best))
                       * self.status_ratio(d.TRAIN_PRICE))
        self.exp[best] += row['gives']
        if failed:
            self.log['fail'] += 1
            if self.rng.random() < 0.5:
                s.mood = max(s.mood - 1, 1)
        for assist, _ in spots[best]:
            self.add_bond(assist, row['bond_kibo'] if self.sim.assists[assist]['kibo'] else row['bond'])
        for ident in [i for i, left in s.status.items() if left[0] == 'charge']:
            s.status[ident][1] -= 1
            if s.status[ident][1] <= 0:
                del s.status[ident]

    """
    A day
    """

    def appears(self, event):
        for part in event['cond'].split('|'):
            v = [int(x) for x in part.split('#')] if part else []
            if v and v[0] == 80005 and v[2] != self.start['start']:
                return False
            if v and v[0] == 80001 and self.state.attrs[v[2]] < v[3]:
                return False
            if v and v[0] not in (80001, 80005):
                return False
        return True

    def spread(self):
        """The events of this evening"""
        self.pins = {i: left - 1 for i, left in self.pins.items() if left > 1}
        always = {i for i, e in self.sim.events.items() if e['type'] == 2 and e['weight'] >= 1000}
        for ident in always | self.unlocked:
            event = self.sim.events[ident]
            if ident in self.pins or ident in self.done or not self.appears(event):
                continue
            if event['type'] == 3 and event['weight'] >= 1000 and event['days'] >= 999:
                continue
            if self.rng.random() * 1000 < event['weight']:
                self.pins[ident] = event['days']

    def outing(self):
        self.spread()
        for _ in range(self.sim.outings):
            s = self.state
            s.outing = True
            if self.sim.has_money and not self.greedy:
                self.shop_voucher()
            if not self.pins:
                break
            if self.greedy:
                ident = self.rng.choice(list(self.pins))
            else:
                ident = max(self.pins, key=lambda i: self.policy.event_worth(s, i))
            del self.pins[ident]
            event = self.sim.events[ident]
            if event['days'] < 999:
                self.done.add(ident)
            self.log['outing'] += 1
            step, marks = event['start'], ()
            while step:
                picks = [i for i in event['choices'].get(str(step)) or () if self.sim.is_open(i, marks)]
                if not picks:
                    break
                picks = self.rng.sample(picks, min(3, len(picks)))
                best = self.rng.choice(picks) if self.greedy else \
                    max(picks, key=lambda i: self.policy.option_worth(s, i, marks=marks))
                option = self.sim.options[best]
                won = self.rng.random() < self.policy.check_odds(s, option['check'])
                self.apply(option['effects' if won else 'fail'], outing=True)
                marks = self.sim.marks(marks, option['effects'] if won else ())
                step = option['next' if won else 'fail_next']
        if self.sim.has_money and not self.greedy:
            self.shop()
        self.state.outing = False

    def trial(self, phase):
        s = self.state
        for trial in self.sim.trials.values():
            if trial['phase'] == phase + 1 and (not trial['starts'] or self.start['start'] in trial['starts']) \
                    and (phase < 2 or trial['ending'] == s.end) and not trial['hard']:
                before = dict(s.attrs)
                self.apply(trial['effects'][-1])
                ratio = self.status_ratio(d.TRIAL_GAIN)
                for a in s.attrs:
                    s.attrs[a] += int((s.attrs[a] - before[a]) * ratio)
                s.money -= self.debts.pop(phase + 1, 0)
                s.debt = self.debts.get(phase + 2, 0)
                return

    def play(self):
        s = self.state
        total = sum(self.sim.days)
        for day in range(total):
            s.day = day
            for (kind, sub, mode, *rest), odds, rows in self.sim.triggers:
                if kind == 2 and sub == 2 and mode == 1 and rest[0] == day + 1:
                    self.apply(rows[0][1])
            for item in self.late:
                item[0] -= 1
                if item[0] == 0:
                    self.apply(item[1])
            for left in range(self.sim.actions, 0, -1):
                s.actions = left
                self.action()
            s.actions = 0
            for ident in [i for i, left in s.status.items() if left[0] == 'days']:
                s.status[ident][1] -= 1
                if s.status[ident][1] <= 0:
                    del s.status[ident]
            if day + 1 in (3, 7, total):
                self.trial((3, 7, total).index(day + 1))
            if day + 1 < total:
                self.outing()
        return s

    def score(self):
        """The final score: 894, 572, 521, 721 made 9,818 (JP 2026-12-22). The 境界 only multiplies points of a fight"""
        total = sum(v * self.sim.rates[self.sim.rate(v) - 1][2] for v in self.state.attrs.values())
        return total + sum(self.level(a)['score'] for a in self.bonds)


def bench(sim, start, end, runs, weights=None, greedy=False, seed=1, extra=None):
    """
    Returns:
        dict[str, float]:
    """
    # A run adds rows for what an article does for some days, and the task loads the same data
    sim = copy.copy(sim)
    sim.status = dict(sim.status)
    rng = random.Random(seed)
    rows = []
    goal = sim.goal(end)
    for _ in range(runs):
        run = Run(sim, start, end, SimPolicy(sim, weights), greedy=greedy, rng=rng, extra=extra)
        attrs = run.play().attrs
        rows.append({'spent': run.log['spent'], 'hunt': run.log['hunt'], 'goal': attrs[goal[0]] if goal else 0,
                     'reached': not goal or attrs[goal[0]] >= goal[1],
                     'sum': sum(attrs.values()), 'score': run.score(), 'train': run.log['train'],
                     'fail': run.log['fail'], 'gain': mean(run.log['gain']), 'rank': sim.rank(attrs)})
    out = {k: round(mean(r[k] for r in rows), 2) for k in rows[0]}
    for score in (8000, 10000, 12000, 15000, 16000, 20000):
        out[f'{score // 1000}k'] = round(mean(r['score'] >= score for r in rows), 2)
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('sim', type=int)
    parser.add_argument('--end', type=int)
    parser.add_argument('--runs', type=int, default=200)
    parser.add_argument('--set', action='append', default=[], help='a weight of the policy, goal=2.0')
    parser.add_argument('--greedy', action='store_true')
    args = parser.parse_args()
    sim = d.SimData.load(args.sim)
    weights = Weights(**{k: float(v) for k, v in (x.split('=') for x in args.set)})
    for end in [args.end] if args.end else sim.ends:
        print(end, bench(sim, str(end), end, args.runs, weights, args.greedy))


if __name__ == '__main__':
    main()
