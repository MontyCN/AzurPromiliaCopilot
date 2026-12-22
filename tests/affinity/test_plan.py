
from tasks.affinity.keywords import AFFINITY_STEPS, AffinityGift, AffinityHero
from tasks.affinity.plan import (
    LEVEL_START, MAX_AFFINITY, HeroState, badge_exp, gift_goods, level_of, plan_buy, plan_gifts)

CHIYO, LAN, YUYU, TELALA = 104001, 101014, 101003, 108001
DOLL, BASKET, FLOWERS, HANKY, TEA, CANDLE = 110001, 110002, 110003, 110004, 110007, 110008


def named(plan):
    return {AffinityHero.instances[h].cn: [(g.cn, n) for g, n in rows] for h, rows in plan.items()}


class TestData:
    def test_levels(self):
        assert AFFINITY_STEPS[0] == 1000
        assert MAX_AFFINITY == 72000
        assert len(AffinityHero.instances) == 22

    def test_every_character_likes_one_gift_of_each_price(self):
        for hero in AffinityHero.instances.values():
            assert sorted(g.favour for g in hero.liked) == [120, 240, 360], hero.cn

    def test_rewards(self):
        # 10 levels x 22 characters: 尤尼 1760000, 纯澈 110, 纯粹 110 (the gap note G11)
        total = {}
        for hero in AffinityHero.instances.values():
            for _, items in hero.rewards:
                for table, ident, amount in items:
                    total[(table, ident)] = total.get((table, ident), 0) + amount
        assert total[('currency', 2)] == 1760000
        assert total[('common_item', 400002)] == 110
        assert total[('common_item', 400003)] == 110

    def test_goods(self):
        assert gift_goods(AffinityGift.instances[DOLL]).price == 1000
        assert gift_goods(AffinityGift.instances[TEA]).price == 8000
        assert gift_goods(AffinityGift.instances[110010]).price == 24000


class TestBadge:
    def test_level(self):
        assert level_of(0) == 0
        assert level_of(999) == 0
        assert level_of(1000) == 1
        assert level_of(14062) == 4
        assert level_of(72000) == 10

    def test_badge(self):
        assert badge_exp(12862, 16500) == 12862
        assert badge_exp(1050, 3000) == 1050
        # misreads: not a level start, or not within the level
        assert badge_exp(12862, 16000) == -1
        assert badge_exp(1170, 16500) == -1
        assert badge_exp(72000, 72000) == 72000
        assert LEVEL_START[4] == 10500


class TestPlanGifts:
    def test_team_first_liked_only(self):
        heroes = [HeroState(TELALA, exp=500), HeroState(CHIYO, exp=1170, team=1), HeroState(LAN, exp=14062, team=2),
                  HeroState(YUYU, exp=0)]
        plan = plan_gifts({DOLL: 15, FLOWERS: 30, HANKY: 3, BASKET: 4}, heroes, day_left=40)
        assert named(plan) == {
            '源千代': [('手捧花束', 10)],
            '兰香子': [('苗鸡玩偶', 10)],
            '寒悠悠': [('红宝虫手帕', 3)],
            '忒拉拉': [('满盛果篮', 4)],
        }

    def test_most_affinity_first_and_slots(self):
        heroes = [HeroState(CHIYO, exp=0, team=1, slots=7)]
        plan = plan_gifts({FLOWERS: 20, TEA: 3, 110010: 2}, heroes)
        assert named(plan) == {'源千代': [('桌上游戏组合', 2), ('特制花草茶', 3), ('手捧花束', 2)]}

    def test_lowest_affinity_first(self):
        # 寒悠悠 and 红宝石 both like 红宝虫手帕: the lower one gets it
        heroes = [HeroState(YUYU, exp=5000), HeroState(103002, exp=200)]
        plan = plan_gifts({HANKY: 12}, heroes)
        assert named(plan) == {'红宝石': [('红宝虫手帕', 10)], '寒悠悠': [('红宝虫手帕', 2)]}

    def test_day_cap(self):
        heroes = [HeroState(CHIYO, team=1, exp=0), HeroState(LAN, team=2, exp=0)]
        plan = plan_gifts({FLOWERS: 20, DOLL: 20}, heroes, day_left=13)
        assert named(plan) == {'源千代': [('手捧花束', 10)], '兰香子': [('苗鸡玩偶', 3)]}

    def test_top_level(self):
        # level 10 takes nothing, 240 short takes 2 of 120
        heroes = [HeroState(CHIYO, team=1, exp=MAX_AFFINITY), HeroState(LAN, team=2, exp=MAX_AFFINITY - 240)]
        plan = plan_gifts({FLOWERS: 20, DOLL: 20}, heroes)
        assert named(plan) == {'兰香子': [('苗鸡玩偶', 2)]}


class TestPlanBuy:
    def test_cheapest_point_first_team_first(self):
        heroes = [HeroState(CHIYO, exp=1170, team=1), HeroState(LAN, exp=14062, team=2), HeroState(YUYU, exp=0)]
        goods, caps = plan_buy(heroes, {DOLL: 5})
        names = [g.cn for g in goods]
        # 1000 coins: the team's first (源千代 slot 1, 兰香子 slot 2), then 寒悠悠's; 8000 next, 24000 last
        assert names[:3] == ['手捧花束', '苗鸡玩偶', '红宝虫手帕']
        assert names[3:5] == ['特制花草茶', '冷香蜡烛']
        assert set(names[-2:]) == {'桌上游戏组合', '水晶饰品套装'}
        # nobody of the account likes 满盛果篮
        assert '满盛果篮' not in names
        # what 兰香子 needs to level 10 in 苗鸡玩偶, less the 5 of the bag
        assert caps[('common_item', DOLL)] == -(-(72000 - 14062) // 120) - 5

    def test_nothing_at_top_level(self):
        goods, caps = plan_buy([HeroState(CHIYO, exp=MAX_AFFINITY, team=1)], {})
        assert goods == [] and caps == {}

    def test_sold_out_this_week(self):
        heroes = [HeroState(CHIYO, exp=1170, team=1)]
        goods, _ = plan_buy(heroes, {}, bought={2060203: 20, 2060303: 3})
        # 手捧花束 at its weekly 20, 特制花草茶 still has 12 of 15
        assert [g.cn for g in goods] == ['特制花草茶', '桌上游戏组合']
