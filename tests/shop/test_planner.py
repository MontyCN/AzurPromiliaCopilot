from module.config.config_file import ConfigFile
from tasks.codex.record import CodexRecord
from tasks.shop.keywords import Shop, ShopGoods
from tasks.shop.planner import (
    FILTER_DEFAULT, Offer, SHINY_FILTER_DEFAULT, filter_wanted, goods_class, parse_filter, plan_purchase
)

SHINY = (200022, 200023, 200024, 200025, 200026)


def offers(*shops, left=None):
    return [Offer(goods=g, left=g.limit if left is None else left) for s in shops for g in Shop.find(s).goods]


def names(plan):
    return [(g.cn, n) for g, n in plan]


def spent(plan, gacha=None):
    return sum(g.price * n for g, n in plan if gacha is None or (goods_class(g) == 'gacha') == gacha)


def record(collected):
    r = CodexRecord(ConfigFile('apc', 'codex', folder='/nonexistent'))
    r.update(collected, now=1)
    return r


class TestClasses:
    def test_classes(self):
        cls = {g.cn: goods_class(g) for g in ShopGoods.instances.values()}
        assert cls['纯粹忆痕'] == 'gacha'
        assert cls['高级星赐启辉礼盒'] == 'runes' and cls['追忆的丝绪'] == 'runes' and cls['耕种之时'] == 'runes'
        assert cls['织造图谱'] == 'gear' and cls['未竟的征途'] == 'gear'
        assert cls['潜能训练补给*100'] == 'training'
        assert cls['恒光之蛋·自选'] == 'kibo' and cls['小雪狼的回响'] == 'kibo'
        assert cls['萦光的灵粹'] == 'materials' and cls['纯澈的星脉结晶'] == 'exp'
        assert cls['小雪狼蛋'] == 'eggs' and cls['光滑的灼华之蛋'] == 'eggs'
        assert cls['惊雷锐冠'] == 'evolution' and cls['苗鸡玩偶'] == 'gifts' and cls['炽烈图腾'] == 'buildings'
        # 原初水滴 in 闪亮奇珍 (shop 200022, free home coins currency:103) is allowed as 'stamina'
        assert cls['原初水滴'] == 'stamina'
        # never: the permit, vehicles, the 幻彩 card, premium prices
        for never in ('家园扩建许可', '轻盈的初次邂逅', '幻彩的星结卡', '星空奇蛋·载具'):
            assert cls[never] == 'never', never
        assert all(goods_class(g) == 'never' for g in Shop.find(403).goods)

    def test_stamina_banned_outside_shiny_or_for_premium(self):
        from types import SimpleNamespace
        stamina = ShopGoods.find(2030102)
        assert goods_class(stamina) == 'stamina'

        def fake_good(**overrides):
            base = dict(
                id=9999001, cn=stamina.cn, shop=stamina.shop, item=stamina.item, cost=stamina.cost,
                price=stamina.price, limit=stamina.limit, period=stamina.period,
                player_level=stamina.player_level, rarity=stamina.rarity, order=stamina.order,
            )
            base.update(overrides)
            return SimpleNamespace(**base)

        # Never allowed if priced in 秘虹晶 (currency:1) or any non-200022 shop
        assert goods_class(fake_good(cost=('currency', 1, 50))) == 'never'
        assert goods_class(fake_good(shop=403, cost=('currency', 1, 50))) == 'never'
        assert goods_class(fake_good(shop=502, cost=('currency', 502, 50))) == 'never'
        assert goods_class(fake_good(shop=130100, cost=('currency', 103, 2000))) == 'never'
        # Even explicitly naming 原初水滴 never buys a premium-currency or non-shiny offer
        premium_offer = Offer(goods=fake_good(cost=('currency', 1, 50), price=50), left=1)
        other_shop_offer = Offer(goods=fake_good(shop=502, cost=('currency', 103, 2000)), left=1)
        assert plan_purchase([premium_offer, other_shop_offer], balance=999999, filter_text='stamina > 原初水滴') == []

    def test_filter(self):
        assert parse_filter('gacha > runes\n> eggs > nonsense') == ['gacha', 'runes', 'eggs']
        # the value of a filter-order arg
        assert parse_filter(('runes', 'eggs', 'nonsense')) == ['runes', 'eggs']
        # ALAS-style rich filter tokens: comments, unicode >, period, class-period, item names/IDs
        dsl = '# priority\ngacha ＞ permanent > permanent-eggs > 斗士之果 > 2030103 > nonsense'
        assert parse_filter(dsl) == ['gacha', 'permanent', 'eggs-permanent', '斗士之果', '2030103']


class TestShiny:
    def test_week(self):
        # a fresh week at 星识 25: coins 389000, reserve 20000, 50000 a week for all but the tickets
        plan = plan_purchase(offers(*SHINY), balance=389000, level=25, reserve=20000, budget=50000,
                             filter_text=SHINY_FILTER_DEFAULT)
        bought = dict(names(plan))
        # the three ticket tiers open at 星识 10 / 15 / 25, 72000 in all, outside the cap
        tickets = [(g.id, n) for g, n in plan if goods_class(g) == 'gacha']
        assert tickets == [(2030101, 2), (2030201, 2), (2030301, 2)]
        assert spent(plan, gacha=True) == 72000
        assert spent(plan, gacha=False) <= 50000
        # weekly 原初水滴 (2000 home coins) is bought right after gacha tickets
        assert plan[3] == (ShopGoods.find(2030102), 1)
        assert bought['原初水滴'] == 1
        for never in ('家园扩建许可', '惊雷锐冠', '苗鸡玩偶', '炽烈图腾', '幻彩的星结卡'):
            assert never not in bought
        # expensive weekly/monthly repeat tiers stay out
        ids = {g.id for g, _ in plan}
        assert not ids & {2030311, 2040305, 2040306, 2030407, 2040319, 2040408}
        # permanent limited items clear before recurring weekly/monthly growth mats (stamina runs right after gacha)
        non_priority_periods = [g.period for g, _ in plan if goods_class(g) not in ('gacha', 'stamina')]
        assert non_priority_periods and all(p == 'permanent' for p in non_priority_periods)
        # cheapest runes permanent tier right after gacha + stamina
        assert plan[4][0].id == 2030104

    def test_permanent_before_recurring_mats(self):
        # With large budget at lv 25, gacha -> stamina -> permanent items (runes, gear, 斗士之果, exp, 星彩蛋)
        # ALL clear before monthly 潜能训练补给 and weekly 灵粹
        plan = plan_purchase(offers(*SHINY), balance=600000, level=25, reserve=20000, budget=500000,
                             filter_text=SHINY_FILTER_DEFAULT)
        ordered_ids = [g.id for g, _ in plan]
        assert ordered_ids[:4] == [2030101, 2030201, 2030301, 2030102]
        for perm_id in (2030104, 2030203, 2030103, 2030112, 2040307, 2040201, 2040103, 2040202):
            assert perm_id in ordered_ids
        # Weekly materials and monthly kibo come AFTER all permanent items
        growth = [(g, n) for g, n in plan if goods_class(g) not in ('gacha', 'stamina')]
        first_periodic = next(i for i, (g, _) in enumerate(growth) if g.period in ('daily', 'weekly', 'monthly'))
        assert all(g.period in ('daily', 'weekly', 'monthly') for g, _ in growth[first_periodic:])
        assert ordered_ids.index(2040307) < ordered_ids.index(2030310)
        assert ordered_ids.index(2040103) < ordered_ids.index(2030310)
        assert ordered_ids.index(2040202) < ordered_ids.index(2030310)
        assert ordered_ids.index(2040201) < ordered_ids.index(2030310)
        # Weekly expensive repeat tiers stay excluded while cheaper permanent tiers remain in offers
        assert not set(ordered_ids) & {2030311, 2040304, 2040305, 2040306, 2040301, 2040319}

    def test_value_class_always_beats_period_without_permanent_token(self):
        # Even under legacy FILTER_DEFAULT (no 'permanent' token), value class beats period:
        # permanent runes/gear/kibo beat weekly materials/exp, and permanent kibo beat the monthly 潜能 supplies
        plan = plan_purchase(offers(*SHINY), balance=600000, level=25, reserve=20000, budget=500000,
                             filter_text=FILTER_DEFAULT.replace('kibo', 'kibo > training'))
        ordered_ids = [g.id for g, _ in plan]
        assert ordered_ids.index(2030104) < ordered_ids.index(2030310)
        assert ordered_ids.index(2030302) < ordered_ids.index(2030310)
        assert ordered_ids.index(2040307) < ordered_ids.index(2040203) < ordered_ids.index(2030310)

    def test_permanent_scoped_to_enabled_classes(self):
        # 'permanent' does not pull in disabled classes like 'buildings' (图腾) or 'cards'
        plan = plan_purchase(offers(*SHINY), balance=500000, level=25, filter_text='gacha > permanent > runes > kibo')
        classes = {goods_class(g) for g, _ in plan}
        assert classes == {'gacha', 'runes', 'kibo'}
        # Adding '炽烈图腾' explicitly buys only that building plus gacha
        plan2 = plan_purchase(offers(*SHINY), balance=500000, level=25, filter_text='炽烈图腾 > gacha')
        assert [g.id for g, _ in plan2 if goods_class(g) != 'gacha'] == [2080302]

    def test_alas_compound_and_safety_filters(self):
        # Compound class-period + item-name priority; gacha always stays first
        plan = plan_purchase(offers(*SHINY), balance=500000, level=25,
                             filter_text='斗士之果 > eggs-permanent > runes-permanent')
        non_gacha = [g.id for g, _ in plan if goods_class(g) != 'gacha']
        assert non_gacha[0] == 2040307
        assert non_gacha[1:4] == [2040103, 2040202, 2040303]
        assert non_gacha[4:] == [2030104, 2030203, 2030103]
        # Non-negotiable safety: even explicitly naming forbidden / unlimited items never buys them
        unsafe = '家园扩建许可 > 轻盈的初次邂逅 > 幻彩的星结卡 > 星空奇蛋·载具 > 40101 > 502014'
        plan_unsafe = plan_purchase(offers(*SHINY, 401, 403, 502, 504), balance=999999, filter_text=unsafe)
        assert [g for g, _ in plan_unsafe if goods_class(g) != 'gacha'] == []
        assert all(g.limit > 0 for g, _ in plan_unsafe)
        assert filter_wanted(Shop.find(504).goods, unsafe) == []
        assert filter_wanted(Shop.find(401).goods, unsafe) == []
        assert filter_wanted(Shop.find(403).goods, unsafe) == []
        assert filter_wanted(Shop.find(502).goods, unsafe) == []

    def test_tickets_outside_cap(self):
        plan = plan_purchase(offers(200022), balance=389000, level=25, reserve=20000, budget=0)
        assert [g.id for g, _ in plan] == [2030101, 2030201, 2030301]

    def test_reserve(self):
        # 10000 to spend above the reserve: two tickets at 3000 and one more
        plan = plan_purchase(offers(200022), balance=30000, level=25, reserve=20000, budget=0)
        assert [(g.id, n) for g, n in plan] == [(2030101, 2), (2030201, 1)]

    def test_bought_before(self):
        # the cheap tiers bought last week (none left): the 星识 25 tier only
        o = [Offer(goods=g, left=0 if g.id in (2030101, 2030201) else g.limit) for g in Shop.find(200022).goods]
        plan = plan_purchase(o, balance=389000, level=25, reserve=20000, budget=0)
        assert [(g.id, n) for g, n in plan] == [(2030301, 2)]


class TestSpecialExchange:
    def test_finite_shells(self):
        # 73 精致的贝壳, a finite currency: the value class alone decides, the best box first
        plan = plan_purchase(offers(130100), balance=73, steady=False, level=25)
        assert names(plan) == [('高级星赐启辉礼盒', 2), ('中级星赐启辉礼盒', 1), ('初级星赐启辉礼盒', 2)]
        assert spent(plan) <= 73

    def test_full_value_order(self):
        # runes > gear > kibo (weekly 回响) > materials > exp > eggs (weekly); never books/currency/unlimited
        plan = plan_purchase(offers(130100), balance=99999, steady=False, level=25)
        classes = [goods_class(g) for g, _ in plan]
        assert [c for i, c in enumerate(classes) if i == 0 or classes[i - 1] != c] == [
            'runes', 'gear', 'kibo', 'materials', 'exp', 'eggs']
        assert all(g.limit > 0 for g, _ in plan)

    def test_eggs_by_codex(self):
        # eggs only: one egg of each missing species first, the codex has 小芽狐 and 小雪狼; the rest of the 400
        # buys a labour egg, 小芽狐 (耕作) before 小雪狼 (伐木)
        plan = plan_purchase(offers(130100), balance=400, steady=False, filter_text='eggs',
                             record=record([500258, 500020]))
        assert names(plan) == [('河狸仔蛋', 2), ('焰哞哞蛋', 2), ('小芽狐蛋', 1)]
        # one 河狸仔蛋 bought this week covers its species until it hatches
        o = [Offer(goods=g, left=1 if g.cn == '河狸仔蛋' else g.limit) for g in Shop.find(130100).goods]
        plan = plan_purchase(o, balance=148, steady=False, filter_text='eggs', record=record([500258]))
        assert names(plan) == [('焰哞哞蛋', 1)]


class TestAllShops:
    def test_crisis_month(self):
        # 500 钥晶片: the 灵粹 first, eggs last, no 潜能训练补给 (APC never trains)
        plan = plan_purchase(offers(502), balance=500, level=25)
        assert [(g.id, n) for g, n in plan] == [(502009, 4), (502012, 2)]
        assert all(goods_class(g) != 'eggs' for g, _ in plan)
        assert spent(plan) <= 500
        # locked above 星识 25: 无瑕的星结卡 (45), 冰鳞之蛋 (30), the second 潜能 good (40)
        ids = {g.id for g, _ in plan}
        assert not ids & {502008, 502017, 502016}

    def test_dusk(self):
        # 504 日渡尘影: runes (504002) > kibo (504003) > exp (504001); never vehicle (504005) or 尤尼 (504004)
        plan = plan_purchase(offers(504), balance=9999, level=30)
        assert [g.id for g, _ in plan] == [504002, 504003, 504001]

    def test_star_track_401(self):
        # 401 星辉重聚: runes > gear; never unlimited gacha tickets (40101..40103)
        plan = plan_purchase(offers(401), balance=99999, level=25)
        assert not {40101, 40102, 40103} & {g.id for g, _ in plan}
        assert plan[0][0].id == 40114
        assert plan[-1][0].id == 40115

    def test_star_track_402(self):
        # 402 星轨回归: gacha tickets first > runes > materials > exp; never 尤尼 (40209, 40210)
        plan = plan_purchase(offers(402), balance=99999, level=25)
        assert [g.id for g, _ in plan[:3]] == [40201, 40202, 40203]
        assert [g.id for g, _ in plan[3:]] == [40204, 40205, 40206, 40207, 40208]


class TestKiboPlannerShopHooks:
    def test_kibo_wants_enables_needed_evo_item_and_preserves_gacha_first(self):
        from tasks.shop.planner import SHINY_FILTER_DEFAULT, filter_wanted

        # Shop 200024: 499002 蝶变映镜 is 'evolution' (excluded by SHINY_FILTER_DEFAULT unless wanted)
        cand = Shop.find(200024).goods
        assert not any(g.item and g.item[1] == 499002 for g in filter_wanted(cand, SHINY_FILTER_DEFAULT))
        wanted = filter_wanted(cand, SHINY_FILTER_DEFAULT, kibo_wants={499002: 1, 1000091: 99})
        assert any(g.item and g.item[1] == 499002 for g in wanted)
        # 幻彩的星结卡 (1000091) stays strictly blocked even if passed in kibo_wants
        assert not any(g.item and g.item[1] == 1000091 for g in wanted)

        # In 402 (has both gacha 40201..40203 and growth items 40208), gacha ALWAYS stays first
        plan = plan_purchase(offers(402), balance=99999, level=25, kibo_wants={ShopGoods.instances[40208].item[1]: 500})
        assert [g.id for g, _ in plan[:3]] == [40201, 40202, 40203]

        # In 502 with tight balance (500): kibo_wants={1760000: 1000} buys 1760000 cleanly without breaking bans
        plan502 = plan_purchase(offers(502), balance=500, level=25, kibo_wants={1760000: 1000})
        assert plan502[0][0].item[1] == 1760000
        # APC never trains: without a wish or the class in the filter the supplies are not bought
        assert not any(g.item[1] == 1760000 for g, _ in plan_purchase(offers(502), balance=99999, level=25))
        by_class = plan_purchase(offers(502), balance=99999, level=25, filter_text='kibo > training')
        assert any(g.item[1] == 1760000 for g, _ in by_class)

        # In 200024 once permanent goods are cleared, tight balance=16000 with kibo_wants buys 蝶变映镜 first
        periodic_200024 = [o for o in offers(200024) if o.goods.period != 'permanent']
        plan200024 = plan_purchase(periodic_200024, balance=16000, level=50,
                                   filter_text=SHINY_FILTER_DEFAULT, kibo_wants={499002: 1})
        assert plan200024[0][0].item[1] == 499002

        # In ShopShiny (*SHINY), periodic kibo_wants (e.g. weekly 1600034) must NEVER jump ahead of permanent goods
        plan_shiny = plan_purchase(offers(*SHINY), balance=99999999, level=50,
                                   filter_text=SHINY_FILTER_DEFAULT, kibo_wants={1600034: 100})
        periods = [g.period for g, _ in plan_shiny if goods_class(g) not in ('gacha', 'stamina')]
        last_perm = max(i for i, p in enumerate(periods) if p == 'permanent')
        first_non_perm = min(i for i, p in enumerate(periods) if p != 'permanent')
        assert last_perm < first_non_perm

    def test_shop_clerk_loads_kibo_planner_hints(self, tmp_path, monkeypatch):
        from alasio.ext.path import PathStr
        from module.config.config import Config
        from tasks.kibo_planner.model import KiboPlan, kibo_plan_save
        from tasks.shop.clerk import ShopClerk

        monkeypatch.setattr('module.config.config_file.env.PROJECT_ROOT', PathStr(str(tmp_path)))
        (tmp_path / 'config').mkdir()
        cfg = Config('template', task='Shop')
        cfg.config_name = 'shop_kp'
        cfg.is_template_config = False
        cfg.auto_save = False
        kibo_plan_save(cfg, KiboPlan(shop_wants={499002: 2}, egg_priority={30004001: 9.0}))
        clerk = ShopClerk(config=cfg, device=object(), task='Shop')
        wants, eggs = clerk._kibo_planner_shop_hints()
        assert wants == {499002: 2}
        assert eggs == {30004001: 9.0}
