"""
The notes of 家园循环模式: the readers of the home chores tell the state record what they read. Nothing here clicks, and
with the mode off nothing is written.

The first base of a home task: each method reads through the chore it wraps and passes its result on unchanged.
"""
import time
from datetime import timedelta

from alasio.logger import logger

from module.base.server_day import RESET_HOUR, server_day, server_now
from module.base.words import has_word
from module.config.config_file import ConfigFile
from tasks.home.base import home_arg, home_coin_guide, known_player_level
from tasks.home.keywords import HomeBuilding, HomeCooking, HomeFood, HomeLaborType
from tasks.home.loop.catalog import item_products, recipe_key
from tasks.home.loop.daily import HomeDaily, game_days
from tasks.home.loop.day import MINED, item_name, loop_day
from tasks.home.loop.gather import gathering_placed, labour_gaps, main_good, ranch_worth
from tasks.home.loop.plan import horizon_hours, loop_plan, station_recipes
from tasks.home.loop.state import HomeState, key_of
from tasks.home.order import ORDER_SUBMIT_DY

# The tasks whose Enable of the scheduler decides about a station: the player's switches stay in force
STATION_TASKS = {2014: 'HomeMill', 10001: 'HomeCook', 2027: 'HomeCook'}
MILL, COOKING_POT = 2014, 10001
HATCHERY = 3023
# currency id of the home coins
HOME_COIN = 103


def loop_mode(config):
    """
    Returns:
        str: HomeLoop.Mode, 'off', 'dry_run' or 'run'
    """
    return home_arg(config, 'HomeLoop', 'Mode', 'off')


def next_reset(now):
    """
    Args:
        now (float): Unix seconds

    Returns:
        int: Unix seconds of the next 04:00 of the server
    """
    now = server_now(float(now))
    reset = now.replace(hour=RESET_HOUR, minute=0, second=0, microsecond=0)
    return int((reset if now < reset else reset + timedelta(days=1)).timestamp())


class HomeLoopNotes:
    # HomeState of this visit, None with the mode off
    loop_state = None
    # HomeBuilding id of the panel that is open
    loop_station = 0
    loop_began = 0.
    # Home coins of the sales and orders of this visit
    loop_income = 0
    # The week's sales counter: as the last visit left it, None if never read, and now
    loop_week = None
    # Hours of the game day the table was at 0
    loop_empty = 0.
    # An egg hatches in one of the hatcheries of this visit
    loop_hatching = False
    # Satiety on the table when this visit came, None if not read
    loop_came = None
    # key -> amount the orders, the forge, the buildings and the cards still take
    loop_keep = {}
    # [(recipe key, amount)] started on this visit
    loop_begun = ()

    """
    The visit
    """

    def loop_begin(self):
        """At the start of a home task: load the record if the mode is on"""
        self.loop_state = None
        self.loop_station = 0
        self.loop_income = 0
        self.loop_week = None
        self.loop_came = None
        self.loop_begun = []
        self.loop_keep = {}
        self.loop_hatching = False
        if getattr(self.config, 'is_template_config', False) or loop_mode(self.config) == 'off':
            return
        self.loop_began = time.monotonic()
        self.loop_state = HomeState(self.config)

    def loop_end(self, task):
        """
        At the end of a home task: count the hours the stations stood still, plan, log. A dry run: nothing is clicked
        and no task is delayed by it.

        Args:
            task (str): Its name

        Returns:
            LoopPlan | None: None with the mode off
        """
        if self.loop_state is None:
            return None
        try:
            return self.loop_plan_visit(task)
        except Exception as e:
            # the chores are done, a fault of the dry run must not stop the scheduler
            logger.exception(e)
            logger.error('Bug: the plan of the home loop failed')
            return None
        finally:
            self.loop_state = None

    def loop_plan_visit(self, task):
        """
        Returns:
            LoopPlan: Of this visit, noted and logged
        """
        state = self.loop_state
        now = int(time.time())
        seconds = time.monotonic() - self.loop_began
        state.note_cost(f'task:{task}', seconds)
        state.note_visit(now)
        self.loop_mines()
        plots = self.loop_plots()
        plan = loop_plan(
            state, now, buildings=self.loop_buildings(), plots=plots,
            player_level=known_player_level(self.config, default=0),
            reset=next_reset(now),
        )
        day = self.loop_today(now)
        self.loop_count(state, plan, now, day.plan.coins)
        state.save()
        self.loop_log(plan, task, seconds)
        day.log()
        self.loop_log_places(day.plan)
        return plan

    def loop_mines(self):
        """
        The gathering buildings without a kibo, from the daily look of the Home task (HomeLabour). A look of another
        day says nothing new, what was known stays.
        """
        record = ConfigFile(self.config, 'labour').load()
        if record.get('watched') != server_day():
            return
        empty = record.get('unstaffed') or []
        for building in gathering_placed(self.loop_slots()):
            if HomeBuilding.find(building).cn in empty:
                self.loop_state.note_empty(building, 'worker', main_good(building))
            else:
                self.loop_state.note_empty(building)

    def loop_slots(self):
        """
        Returns:
            list[int]: HomeBuilding id of every building of the last scan, one for each copy
        """
        from tasks.home.building import BuildingLayoutRecord
        return list(BuildingLayoutRecord.for_config(self.config).slots.values())

    def loop_log_places(self, plan):
        """The places without a queue: work types short of kibo, and the ranch"""
        types = ConfigFile(self.config, 'labour').load().get('types') or {}
        short, spare = labour_gaps([HomeBuilding.find(b) for b in self.loop_slots()],
                                   {int(k): int(v.get('pool', 0)) for k, v in types.items()})
        for name, rows in (('LoopShort', short), ('LoopSpare', spare)):
            logger.attr(name, {HomeLaborType.find(k).cn: f'{have} for {places}' for k, (have, places) in rows.items()})
        level = self.home_level()
        # only the tasks that pass the hub read its chips
        free = getattr(self, 'hub_chips', {}).get('pasture')
        if level is not None and free is not None:
            logger.attr('LoopRanch', f'{level.pasture_worker_max - free}/{level.pasture_worker_max}')
        logger.attr('LoopRanchWorth', {'+'.join(map(item_name, goods)): round(coins)
                                       for goods, coins in ranch_worth(plan)[:4]})

    def loop_plots(self):
        """
        Returns:
            int: Plots in use, 0 with the farm off
        """
        if not self.loop_group_on('Home', 'HomeFarm'):
            return 0
        if hasattr(self, 'farm_plots'):
            return self.farm_plots()
        return int(self.config.cross_get('Dashboard', 'HomePlots', 'Value', default=0) or 0)

    def loop_foods(self):
        """
        Returns:
            list[int]: HomeFood ids the player allows on the table, none with the feeding off
        """
        if not self.loop_group_on('Home', 'HomeFeed'):
            return []
        names = self.config.cross_get('Home', 'HomeFeed', 'Foods', default=()) or ()
        if isinstance(names, str):
            names = [name.strip() for name in names.split('>')]
        return [food.id for name in names if (food := HomeFood.find_or_none(name)) is not None]

    def loop_today(self, now=None):
        """
        Returns:
            LoopDay: What the record says to do right now
        """
        state = self.loop_state
        now = int(time.time()) if now is None else now
        return loop_day(state, now, placed=self.loop_placed(), plots=self.loop_plots(),
                        player_level=known_player_level(self.config, default=0),
                        hours=horizon_hours(state.gaps()), began=self.loop_begun, keep=self.loop_keep,
                        foods=self.loop_foods())

    def loop_group_on(self, task, group):
        """If the task and the group of a chore are on"""
        return bool(self.config.cross_get(task, 'Scheduler', 'Enable', default=False)
                    and self.config.cross_get(task, group, 'Enable', default=True))

    def loop_placed(self):
        """
        Returns:
            dict[int, int]: Stations with a queue whose task is on -> how many work. One of each kind: the chores
                open the first 工作台 or 熔炉 of the list only
        """
        from tasks.home.building import BuildingLayoutRecord
        placed = set(BuildingLayoutRecord.for_config(self.config).slots.values())
        return {b: 1 for b in station_recipes() if b in placed and self.config.cross_get(
            STATION_TASKS.get(b, 'HomeProduce'), 'Scheduler', 'Enable', default=False)}

    def loop_buildings(self):
        """
        Returns:
            list[int]: Stations with a queue that are placed and whose task is on
        """
        return list(self.loop_placed())

    def loop_count(self, state, plan, now, planned=0):
        """The hours since the last visit, by what that visit left; planned: coins of the day plan"""
        daily = HomeDaily(self.config)
        before = {}
        for outlook in plan.outlooks:
            last = daily.now.get(str(outlook.building))
            if last is not None:
                before[outlook.building] = (outlook.name, int(last['until']), last.get('cause', 'not_visited'),
                                            last.get('stops_by', ''))
        daily.count(now, before, table_empty=daily.satiety == 0 and self.loop_came == 0, income=self.loop_income,
                    planned=planned)
        daily.satiety = state.count('satiety')
        daily.save(plan)
        self.loop_empty = daily.day(game_days(now, now + 1)[0][0])['table_empty_h']

    def loop_log(self, plan, task, seconds):
        logger.hr('Home loop plan', level=2)
        if loop_mode(self.config) == 'run':
            lead = 'The loop leads' + (', not the guide mode' if home_coin_guide(self.config) else '')
        else:
            lead = 'guide mode' if home_coin_guide(self.config) else 'usual home tasks'
            lead = f'Dry run beside the {lead}: nothing is clicked'
        logger.info(f'{lead}. {task} took {seconds:.0f}s')
        for o in plan.outlooks:
            until = 'never read' if o.until is None else time.strftime('%m-%d %H:%M', time.localtime(o.until))
            state = 'stands still since' if o.stopped(plan.now) else 'until'
            logger.info(f'[Loop] {o.name} {state} {until}, {o.cause} {o.stops_by}'.rstrip())
        logger.attr('LoopFood', f'{plan.food_have} on the table, {plan.food_need} used in {plan.horizon:.1f} h')
        logger.attr('LoopTable', f'at 0 for {self.loop_empty:.1f} h of the game day')
        # what the mines brought since the counts before, an ore no card showed on this visit is not in it
        logger.attr('LoopMines', {item_name(k): f'+{n} in {hours:.1f} h' for k, (n, hours) in
                                  self.loop_state.came.items() if k in MINED})
        week = 'the week not read' if self.loop_week is None else f'week {self.loop_week[0]} -> {self.loop_week[1]}'
        logger.attr('LoopCoins', f'+{self.loop_income}, {week}')
        logger.attr('LoopUnread', {k: f'{"never" if age is None else f"{age} h"}'
                                      f'{"" if cost is None else f", {cost:.0f}s to read"}'
                                   for k, (age, cost) in plan.unread.items()})
        logger.attr('LoopNext', time.strftime('%m-%d %H:%M', time.localtime(plan.next_visit)))

    def loop_timed(self, reading, call):
        """
        Returns:
            What call() returns, the seconds it took noted as the cost of the reading
        """
        if self.loop_state is None:
            return call()
        start = time.monotonic()
        try:
            return call()
        finally:
            self.loop_state.note_cost(reading, time.monotonic() - start)

    """
    The readers of the chores
    """

    def get_hub_satiety(self):
        current, total = super().get_hub_satiety()
        self.loop_satiety(current, total)
        return current, total

    def get_food_satiety(self):
        current, total = super().get_food_satiety()
        self.loop_satiety(current, total)
        return current, total

    def loop_satiety(self, current, total):
        if self.loop_state is None or total <= 0 or current > total:
            return
        level = self.home_level()
        if level is not None and total < level.table_food_max:
            # a digit of the capacity lost (29122/3070 on 12-21), technologies only raise it: the amount beside it is
            # not trusted either
            return
        # food is put on it by hand and by us: any amount within the capacity fits
        if self.loop_came is None:
            self.loop_came = current
        self.loop_state.table_max = total
        self.loop_state.counts.pop('satiety', None)
        self.loop_state.note_count('satiety', current)

    def get_order_coin(self, *args, **kwargs):
        coin = super().get_order_coin(*args, **kwargs)
        if self.loop_state is not None and coin is not None:
            self.loop_state.note_count('coin', coin, due=600000)
        return coin

    def order_submit_one(self, button):
        # the income is summed from what the pages say of each order and sale: from a million on the balance shows 1m,
        # so it tells no rise
        coins = 0 if self.loop_state is None else self.loop_order_coins(button)
        done = super().order_submit_one(button)
        if done:
            self.loop_income += coins
        return done

    def loop_order_coins(self, button):
        """
        Returns:
            int: Home coins the order of a 提交订单 button pays, 0 if its card is not read
        """
        for x, y, order, _, _ in self.order_cards():
            if abs(button.area[0] - x) <= 12 and abs(button.area[1] - y - ORDER_SUBMIT_DY) <= 12:
                return sum(amount for _, item, amount in order.reward if item == HOME_COIN)
        logger.warning('The order handed in is not read, its coins are missing in the income')
        return 0

    def sale_one(self, offer, used):
        sold = super().sale_one(offer, used)
        if sold and self.loop_state is not None:
            self.loop_income += offer.proceeds
        return sold

    def order_demands(self):
        board = self.loop_timed('board', super().order_demands)
        if self.loop_state is not None:
            self.loop_state.note_board([(o.id, _list(have), _list(need)) for o, have, need in board])
        return board

    def seed_queue(self):
        filled, free = super().seed_queue()
        if self.loop_state is not None:
            self.loop_state.note_seeds([(s.id if s else 0, n) for s, n in filled], free)
        return filled, free

    def seed_stocks(self):
        stock = super().seed_stocks()
        if self.loop_state is not None:
            for seed, amount in stock.items():
                self.loop_state.note_count(f'seed:{seed.id}', amount)
        return stock

    def farm_plant(self):
        return self.loop_timed('seeds', super().farm_plant)

    def panel_finish_times(self):
        finish = super().panel_finish_times()
        if self.loop_state is not None and self.loop_station:
            self.loop_state.note_rows(self.loop_station, finish, HomeBuilding.find(self.loop_station).queues)
        return finish

    def produce_building(self, building, *args, **kwargs):
        self.loop_station = building.id
        try:
            return self.loop_timed(f'station:{building.id}',
                                   lambda: super(HomeLoopNotes, self).produce_building(building, *args, **kwargs))
        finally:
            self.loop_station = 0

    def produce_recipe(self, building, recipe, *args, **kwargs):
        made, stock, materials = super().produce_recipe(building, recipe, *args, **kwargs)
        if self.loop_state is not None:
            self.loop_card(building, recipe, made or 0, stock, materials)
        return made, stock, materials

    def loop_card(self, building, recipe, made, stock, materials):
        """The counts of a card, and the batch started from it"""
        from tasks.home.produce import item_recipe, material_keys
        state = self.loop_state
        if stock is not None:
            state.note_count(key_of(recipe.output), stock)
        for key, (owned, need) in zip(material_keys(recipe, materials), materials):
            if key is None:
                continue
            # a material made here may come from a batch of the player too
            state.note_count(key_of(key), owned, comes=True, due=0 if item_recipe(key) is None else owned)
            state.note_used(key_of(key), made * need)
        if made:
            self.loop_batch(building.id, recipe.id, made, recipe.time)

    def loop_batch(self, building, product, amount, seconds):
        """A batch started in a building"""
        if self.loop_state is None or not amount or not building or not product:
            return
        self.loop_state.note_started(building, product, amount, seconds)
        key = recipe_key(product)
        self.loop_state.credit[key] = self.loop_state.credit.get(key, 0) - amount
        self.loop_begun.append((key, amount))

    def cook_guide_batch(self, recipe, *args, **kwargs):
        batch = super().cook_guide_batch(recipe, *args, **kwargs)
        self.loop_batch(self.loop_station, recipe.variants[0][1], batch or 0, recipe.time)
        return batch

    def cook(self):
        started = super().cook()
        recipe = HomeCooking.find(self.config.HomeCook.Recipe)
        self.loop_batch(self.loop_station or COOKING_POT, recipe.variants[0][1], started, recipe.time)
        return started

    def mill(self):
        finish = super().mill()
        for card, amount in getattr(self, 'mill_started', None) or ():
            self.loop_batch(MILL, item_products().get(card.flour), amount, card.recipe.time)
        return finish

    def sale_used(self, *args, **kwargs):
        used = super().sale_used(*args, **kwargs)
        if self.loop_state is not None and used is not None:
            if self.loop_week is None:
                self.loop_week = self.loop_state.count('sold'), used
            self.loop_week = self.loop_week[0], used
            self.loop_state.counts.pop('sold', None)
            self.loop_state.note_count('sold', used)
        return used

    def hatch_tiles(self):
        tiles = super().hatch_tiles()
        if self.loop_state is not None:
            self.loop_hatching |= any(has_word(state, '工作') for _, state in tiles)
        return tiles

    def hatchery_visit(self, tile):
        taken, eggs, busy, queue = super().hatchery_visit(tile)
        if self.loop_state is not None:
            self.loop_hatching |= busy > 0
        return taken, eggs, busy, queue

    def hatch(self):
        taken = super().hatch()
        if self.loop_state is not None:
            # with new eggs switched off an idle hatchery is the player's choice
            cause = '' if not self.config.HomeHatch.Incubate or self.loop_hatching else (
                'egg' if self.hatch_eggs_out else 'card' if self.hatch_cards_out else '')
            self.loop_state.note_empty(HATCHERY, cause)
        return taken

    def cook_open(self, building_id=None):
        opened = super().cook_open(building_id)
        # without an id the first pot of the list is open, which one is not told
        self.loop_station = building_id if opened and building_id else 0
        return opened

    def mill_card(self, *args, **kwargs):
        card = super().mill_card(*args, **kwargs)
        if self.loop_state is not None and card is not None:
            self.loop_state.note_count(f'common_item:{card.crop}', card.owned, comes=True)
            self.loop_state.note_count(f'common_item:{card.flour}', card.stock, due=card.stock)
        return card

    def mill_open(self):
        opened = super().mill_open()
        self.loop_station = MILL if opened else 0
        return opened


def _list(counter):
    return list(counter) if isinstance(counter, (tuple, list)) else [counter]
