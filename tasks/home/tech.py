"""
家园心得, the technologies of the homestead: 99 nodes in three trees (工业, 农牧, 冒险), from 心得 of the main menu.

A node costs one 心得点; the points come with the 星识等级 (home_technology_level: one a level from 6, two from 56) and
have no other use, so a point left unspent is output lost. The game marks a node that can be learnt now with a red dot
(its level reached, the nodes before it learnt); a learnt node is drawn coloured with a check.

The plan, like a player: every learnable node is learnt while points last, the best first when they do not reach:
`plan_tech_tree` of tasks/home/advanced_planner.py ranks the nodes (recipes and buildings they open, then the yield of
the farm, the ranch and the production, then speed and satiety), learning one makes the nodes after it learnable,
the next pass takes them.

The tree page: the tabs 工业 / 农牧 / 冒险 on the left (a red dot while a node of the tree is learnable), the 心得点 on
the card below, the tree dragged sideways, columns by 星识等级 (5, 10, ... 60). A tap on a node opens its panel: name,
effect, conditions, the cost and 学习.
"""
import numpy as np
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.home.tech.asset import TECH_GOTO_TREE_1, TECH_GOTO_TREE_2, TECH_GOTO_TREE_3, TECH_LEARN, TECH_PANEL
from module.base.button import ClickButton, get_button
from module.base.words import has_word
from module.ocr.ocr import Digit, Ocr
from module.ui.draggable_list import DragList
from tasks.base.page import page_home_tech, page_home_tech_tree
from tasks.home.advanced_planner import plan_tech_tree
from tasks.home.base import HomeUI, known_player_level
from tasks.home.keywords import HomeTechnology

# The tree: everything right of the tabs and the card
TECH_AREA = (232, 60, 1230, 680)
TECH_DRAG = DragList('TECH_TREE', TECH_AREA, direction='right', drag_vector=(0.55, 0.65))
# 心得点 on the card at the bottom left
OCR_TECH_POINTS = Digit((150, 578, 212, 601), name='OCR_TECH_POINTS')
# Tabs of the tree page, the red dot at the top right of each
TECH_TABS = {1: ClickButton((140, 85, 215, 130), name='TECH_TAB_1'),
             2: ClickButton((140, 160, 215, 205), name='TECH_TAB_2'),
             3: ClickButton((140, 232, 215, 277), name='TECH_TAB_3')}
TECH_TAB_DOTS = {1: (178, 84, 212, 112), 2: (178, 155, 212, 183), 3: (178, 229, 212, 257)}
# Points above which every learnable node is learnt at once, without ranking them first (live 12-17: at most 11
# nodes were learnable at once over the three trees)
PLENTY = 12
TECH_PANEL_CLOSE = ClickButton((1240, 640, 1270, 680), name='TECH_PANEL_CLOSE')
ALL = 'all'
TECH_TAB_NAMES = {1: '工业', 2: '农牧', 3: '冒险'}
# The name of the tree over its picture, at its start
OCR_TECH_TREE_NAME = Ocr((545, 78, 665, 108), name='OCR_TECH_TREE_NAME')
# Cards of the 家园心得 page by tree
TECH_CARDS = {1: TECH_GOTO_TREE_1, 2: TECH_GOTO_TREE_2, 3: TECH_GOTO_TREE_3}


def red_dots(image, area):
    """
    Returns:
        list[tuple[int, int]]: Centres of the red badges in an area of the screenshot
    """
    import cv2
    x1, y1, x2, y2 = area
    crop = image[y1:y2, x1:x2].astype(np.int16)
    r, g, b = crop[:, :, 0], crop[:, :, 1], crop[:, :, 2]
    # the badge is (217, 110, 111) inside, lighter at its rim; the red apple of 野果鉴别 is darker (g < 80)
    mask = ((r > 170) & (r - g > 70) & (r - b > 70) & (g > 80) & (abs(g - b) < 25)).astype(np.uint8)
    count, _, stats, centroids = cv2.connectedComponentsWithStats(mask)
    out = []
    for i in range(1, count):
        # a round badge about 10 px wide, filled (the apple's reflection is as large but spread over 19 px)
        w, h = stats[i, cv2.CC_STAT_WIDTH], stats[i, cv2.CC_STAT_HEIGHT]
        if 20 <= stats[i, cv2.CC_STAT_AREA] <= 300 and w <= 14 and h <= 14:
            cx, cy = centroids[i]
            out.append((int(cx) + x1, int(cy) + y1))
    return out


def tech_rank(player_level, home_level):
    """
    Returns:
        dict[str, int]: Name of a node -> its place in the plan, the best first
    """
    plan = plan_tech_tree((), None, home_level, player_level=player_level, include_locked=True)
    return {item.node.name: index for index, item in enumerate(plan)}


class HomeTech(HomeUI):
    def tech_points(self):
        """
        Returns:
            int: 心得点 left

        Pages:
            in: page_home_tech_tree
        """
        return OCR_TECH_POINTS.ocr_single_line(self.device.image)

    def tech_tab_dot(self, tab):
        return bool(red_dots(self.device.image, TECH_TAB_DOTS[tab]))

    def tech_tab(self, tab):
        """
        Show a tree at its start.

        Pages:
            in: page_home_tech or page_home_tech_tree
            out: page_home_tech_tree, the tree of `tab`
        """
        if self.ui_page_appear(page_home_tech):
            for _ in self.loop(timeout=10):
                if self.ui_page_appear(page_home_tech_tree):
                    break
                self.appear_then_click(TECH_CARDS[tab], interval=3)
        name = TECH_TAB_NAMES[tab]
        for _ in range(3):
            TECH_DRAG.drag_to_start(self)
            # at its start a tree shows its name over its picture
            if has_word(OCR_TECH_TREE_NAME.ocr_single_line(self.device.image), name):
                return
            self.device.click(TECH_TABS[tab])
            self.interval_reset(TECH_TABS[tab])
        logger.warning(f'The tree of {name} did not show')

    def tech_dots(self):
        """
        Returns:
            list[ClickButton]: The nodes in view with a red dot (learnable), a tap inside each: the badge sits at the
                right end of a small node (the pill of 采矿减耗I) and at the top right of a big one (作坊丰产I)
        """
        out = []
        for x, y in red_dots(self.device.image, TECH_AREA):
            out.append(ClickButton((x - 65, y + 9, x - 55, y + 19), name=f'TECH_NODE_{x}_{y}'))
        return out

    def tech_open(self, button):
        """
        Open the panel of a node.

        Returns:
            HomeTechnology | None: The node of the panel, None if no 学习 shows (learnt, or not a node)

        Pages:
            in: page_home_tech_tree
            out: page_home_tech_tree, the panel open if it shows 学习
        """
        for _ in self.loop(timeout=5):
            if self.appear(TECH_LEARN):
                break
            self.click_interval(button, interval=2)
        else:
            self.tech_panel_close()
            return None
        # the name stands at the top left of the panel, 150 px left of 学习 and 325 px above it
        x, y = get_button(TECH_LEARN).area[:2]
        ocr = Ocr((x - 165, y - 342, x + 50, y - 310), name='OCR_TECH_PANEL')
        results = ocr.matched_ocr(self.device.image, HomeTechnology)
        return results[0].matched_keyword if results else None

    def tech_learn_node(self, tech):
        """
        Learn the node whose panel is open.

        Returns:
            bool: If learnt

        Pages:
            in: page_home_tech_tree, the panel of `tech` open
            out: page_home_tech_tree, the panel closed
        """
        points = self.tech_points()
        logger.info(f'Learn {tech.cn} ({points} 心得点)')
        learnt = False
        timer = Timer(3, count=6).start()
        for _ in self.loop():
            if self.appear_then_click(TECH_LEARN, interval=2):
                timer.reset()
                continue
            if self.handle_reward():
                continue
            # the panel shows the node learnt, the button gone; the points went down
            if self.tech_points() < points:
                learnt = True
                break
            if timer.reached():
                break
        self.tech_panel_close()
        return learnt

    def tech_panel_close(self):
        """
        Pages:
            in: page_home_tech_tree, a panel open
            out: page_home_tech_tree, no panel
        """
        for _ in self.loop(timeout=6):
            if not self.appear(TECH_LEARN) and not self.tech_panel_open():
                break
            self.click_interval(TECH_PANEL_CLOSE, interval=2)

    def tech_panel_open(self):
        # 能力 over the name of the panel, on either side of the node
        return self.appear(TECH_PANEL)

    def tech_node_done(self, button):
        """
        Nodes opened and closed one after the other are no clicks repeated on a stuck screen: two nodes seen, then
        learnt, and the next click of the task raised GameTooManyClickError (12-23 04:39, Home broke off before the
        farm).
        """
        self.device.click_record_remove(button)
        self.device.click_record_remove(TECH_PANEL_CLOSE)

    def tech_walk(self, learn=()):
        """
        Walk the trees with a red dot from their start to their end.

        Args:
            learn (Iterable[str] | str): Names of the nodes to learn on the way, ALL for every one

        Returns:
            tuple[list[HomeTechnology], int]: Nodes seen learnable, nodes learnt
        """
        learn = learn if learn is ALL else set(learn)
        seen = []
        learnt = 0
        for tab in (1, 2, 3):
            self.tech_tab(tab)
            if not self.tech_tab_dot(tab):
                continue
            for _ in range(10):
                for button in self.tech_dots():
                    tech = self.tech_open(button)
                    if tech is None:
                        continue
                    if tech not in seen:
                        seen.append(tech)
                    if (learn is ALL or tech.cn in learn) and self.tech_learn_node(tech):
                        learnt += 1
                    else:
                        self.tech_panel_close()
                    self.tech_node_done(button)
                if not TECH_DRAG.drag(self):
                    break
        return seen, learnt

    def tech(self):
        """
        Learn the nodes of 家园心得 while 心得点 last, see the module docstring.

        Returns:
            int: Nodes learnt

        Pages:
            in: Any
            out: page_home_tech_tree
        """
        logger.hr('Home tech', level=1)
        self.ui_ensure(page_home_tech_tree)
        rank = tech_rank(known_player_level(self.config), self.config.HomeLevel.Value)
        total = 0
        for _ in range(6):
            # read once the tree stands still, not while the page slides in
            self.tech_tab(1)
            points = self.tech_points()
            logger.attr('TechPoints', points)
            if points <= 0:
                break
            if points > PLENTY:
                # more points than a tree has learnable nodes at once: the order does not matter, learn on the way
                seen, learnt = self.tech_walk(learn=ALL)
            else:
                seen, _ = self.tech_walk()
                if not seen:
                    break
                chosen = sorted(seen, key=lambda t: rank.get(t.cn, 999))[:points]
                logger.attr('TechChosen', [t.cn for t in chosen])
                _, learnt = self.tech_walk(learn=[t.cn for t in chosen])
            logger.attr('TechLearnable', [t.cn for t in seen])
            total += learnt
            if not learnt:
                break
        logger.attr('TechLearnt', total)
        return total
