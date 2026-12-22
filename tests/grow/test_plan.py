from tasks.grow.keywords import ExpItem, GrowLine
from tasks.grow.plan import Member, exp_plan, plan_exp, spendable, team_target

CRYSTAL = {i.exp: i for i in ExpItem.of('hero_soul')}


def stock(n100=0, n500=0, n2000=0, n5000=0):
    return {CRYSTAL[100]: n100, CRYSTAL[500]: n500, CRYSTAL[2000]: n2000, CRYSTAL[5000]: n5000}


class TestLine:
    def test_hero_curve(self):
        hero = GrowLine.hero()
        # The avatar on 2026-12-03: Lv31 348/2200, cap 50 at 星识等级 22
        assert hero.exp_to(31, 348, 32) == 1852
        assert hero.exp_to(31, 348, 50) == 58552
        assert hero.level_limit(22) == 50
        assert hero.level_limit(30) == 60
        # No breakthrough: the 星识等级 alone caps a character's level, no 世界难度 / 世界等级 involved
        assert hero.ranks == ()
        assert hero.level_limit(31, rank=0) == 60
        assert hero.level_limit(40) == 70

    def test_level_after(self):
        hero = GrowLine.hero()
        assert hero.level_after(1, 0, 100, 50) == (6, 0, 0)
        # The exp over the cap is lost
        assert hero.level_after(48, 0, 9000, 50) == (50, 0, 1100)

    def test_kibo_and_soul(self):
        assert GrowLine.kibo().level_limit(22) == 50
        soul = GrowLine.soul(3)
        assert soul.ranks[0].level_cap == 30 and soul.ranks[0].player_level == 20
        assert soul.level_limit(22, rank=2) == 50

    def test_items(self):
        assert [i.exp for i in ExpItem.of('hero_soul')] == [100, 500, 2000, 5000]
        assert [i.cn for i in ExpItem.of('kibo')] == ['淡味星语果', '微甜星语果', '清甜星语果', '甘甜星语果']


class TestPlan:
    def test_exact(self):
        plan = exp_plan(58552, stock(50, 40, 20, 8))
        assert plan_exp(plan) == 58600
        assert plan == {CRYSTAL[5000]: 8, CRYSTAL[2000]: 9, CRYSTAL[500]: 1, CRYSTAL[100]: 1}

    def test_small(self):
        assert exp_plan(10, stock(50, 40, 20, 8)) == {CRYSTAL[100]: 1}
        assert plan_exp(exp_plan(1852, stock(50, 40, 20, 8))) == 1900

    def test_least_overflow_with_big_items_only(self):
        assert exp_plan(1852, stock(0, 0, 3, 1)) == {CRYSTAL[2000]: 1}

    def test_not_enough(self):
        assert exp_plan(200000, stock(1, 2, 3, 4)) == stock(1, 2, 3, 4)

    def test_nothing(self):
        assert exp_plan(1000, stock()) == {}
        assert exp_plan(0, stock(5, 5, 5, 5)) == {}

    def test_reserve(self):
        assert spendable(stock(1, 5, 2, 0), 2) == stock(0, 3, 0, 0)

    def test_team_target(self):
        assert team_target([31, 48, 50], recommended=30) == 50
        assert team_target([40, 40, 40], recommended=45) == 45
        assert team_target([31, 48, 50], recommended=30, target=40) == 40


class TestLevelTargets:
    def test_cheapest_levels_first(self):
        from tasks.grow.plan import level_targets
        soul2, soul3 = GrowLine.soul(2), GrowLine.soul(3)
        # The team on 12-03: avatar 远古秘钥 (rarity 2) Lv6, 末音 耕种之时 (rarity 3) Lv1, 涂山小玉 今日风平浪静 Lv31
        members = [Member(soul2, 6, 0, 50, 0), Member(soul3, 1, 0, 50, 1), Member(soul3, 31, 50, 50, 2)]
        targets = level_targets(members, 29400)
        # The low ones go up first, the Lv31 one waits for its expensive levels
        assert targets[0] > 20 and targets[1] > 20 and targets[2] == 31
        spent = sum(m.line.exp_to(m.level, m.exp, targets[m.index]) for m in members)
        assert spent <= 29400

    def test_caps_and_nothing(self):
        from tasks.grow.plan import level_targets
        soul3 = GrowLine.soul(3)
        assert level_targets([Member(soul3, 50, 0, 50, 0)], 10 ** 6) == {0: 50}
        assert level_targets([Member(soul3, 1, 0, 50, 0)], 5) == {0: 1}
        assert level_targets([Member(soul3, 1, 0, 3, 0)], 10 ** 6) == {0: 3}


class TestLevelTargetsPriority:
    def test_weakest_first(self):
        from tasks.grow.plan import level_targets
        soul2, soul3 = GrowLine.soul(2), GrowLine.soul(3)
        # 12-04: 涂山小玉 (row 0, HP 3670) 灵子 Lv31, 末音 (row 1, 4097) Lv30, avatar (row 2, 4966) Lv40
        members = [Member(soul3, 31, 50, 50, 0), Member(soul3, 30, 0, 50, 1), Member(soul2, 40, 0, 50, 2)]
        targets = level_targets(members, 20000, priority=[0, 1, 2])
        # Everything goes to 小玉's until her cap or the budget
        assert targets[0] > 35 and targets[1] == 30 and targets[2] == 40
        # Her cap first, then the next
        targets = level_targets(members, 10 ** 6, priority=[0, 1, 2])
        assert targets == {0: 50, 1: 50, 2: 50}

    def test_rows_not_in_priority_last(self):
        from tasks.grow.plan import level_targets
        soul3 = GrowLine.soul(3)
        members = [Member(soul3, 1, 0, 50, 0), Member(soul3, 1, 0, 50, 1)]
        targets = level_targets(members, 300, priority=[1])
        # Row 1 takes Lv1 -> 10 (270 exp), row 0 the rest after it (Lv1 -> 3, 25 exp)
        assert targets == {1: 10, 0: 3}
