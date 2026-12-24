from alasio.base.timer import Timer
from alasio.logger import logger

from assets.combat.team.asset import ACTIVE_1, ACTIVE_3, SLOT_1, SLOT_2, SLOT_3
from module.base.button import ClickButton, get_button
from tasks.base.ui import UI

# The world HUD shows the two members who are not on the field at the right, top to bottom
# in team order, each portrait with its slot number on a badge. A tap on a portrait puts that
# member on the field. The member on the field has its slot number at the right end of the HP bar.
SLOT_DIGITS = {1: SLOT_1, 2: SLOT_2, 3: SLOT_3}
ACTIVE_DIGITS = {1: ACTIVE_1, 3: ACTIVE_3}
SIDE_BADGES = [(1208, 178, 1247, 214), (1208, 248, 1247, 285)]
SIDE_PORTRAITS = [
    ClickButton((1160, 182, 1205, 226), name='TEAM_SIDE_TOP'),
    ClickButton((1160, 252, 1205, 296), name='TEAM_SIDE_BOTTOM'),
]
ACTIVE_BADGE = (752, 636, 794, 674)
# HP bars of the side members, left of their portraits on the world HUD: (x1, y1, x2, y2), a white fill from
# the left 2-3 px high. A member just swapped out shows a dark bar under a lock for a moment
SIDE_HP_BARS = [(1093, 217, 1172, 223), (1093, 287, 1172, 293)]
TEAM_SLOTS = (1, 2, 3)


class CombatTeam(UI):
    def _digit_read(self, digits, area, similarity=0.85):
        """
        Returns:
            int | None: The slot number on the badge in `area`, None if no digit is read
        """
        best, best_sim = None, similarity
        for slot, asset in digits.items():
            # matched at the threshold: a digit with a template of each server language is tried with all of them
            # (at similarity 0 the first one would answer alone)
            result = get_button(asset).match(self.device.image, similarity=similarity, search=area)
            if result.match and result.similarity >= best_sim:
                best, best_sim = slot, result.similarity
        return best

    def team_side_slots(self):
        """
        Pages:
            in: page_main

        Returns:
            list[int | None]: Slot numbers of the side portraits, top to bottom
        """
        return [self._digit_read(SLOT_DIGITS, area) for area in SIDE_BADGES]

    def team_side_hp(self):
        """
        Returns:
            list[float | None]: HP of the side members, top to bottom, 0 to 1. None when the bar has no fill
                (swapped out a moment ago, or downed)

        Pages:
            in: page_main
        """
        out = []
        for x1, y1, x2, y2 in SIDE_HP_BARS:
            crop = self.device.image[y1:y2 + 1, x1:x2 + 1]
            min_c = crop.min(axis=2)
            band = min_c > 200
            best_r = int(band.sum(axis=1).argmax())
            row = band[best_r]
            if not row[:4].any():
                out.append(None)
                continue
            end, miss = 0, 0
            for i, lit in enumerate(row):
                if lit:
                    end, miss = i + 1, 0
                else:
                    miss += 1
                    if miss > 3:
                        break
            # Real 2-4px white side HP fill sits inside a dark track border (top/bottom row < 175 with >= 55 contrast),
            # rejecting unframed 7px-tall bright lava/explosion background behind a KO'd portrait.
            border_min = min(float(min_c[0, :end].mean()), float(min_c[-1, :end].mean()))
            bar_mean = float(min_c[best_r, :end].mean())
            if border_min > 175.0 or (bar_mean - border_min) < 55.0:
                out.append(None)
                continue
            out.append(end / len(row))
        return out

    def team_active_slot(self, sides=None):
        """
        Pages:
            in: page_main

        Returns:
            int | None: Slot number of the member on the field, None if unknown
        """
        if sides is None:
            sides = self.team_side_slots()
        shown = [s for s in sides if s is not None]
        # A full team: the member on the field is the one not shown at the side
        if len(shown) == 2 and shown[0] != shown[1]:
            rest = [s for s in TEAM_SLOTS if s not in shown]
            return rest[0]
        return self._digit_read(ACTIVE_DIGITS, ACTIVE_BADGE)

    def team_active_set(self, slot, skip_first_screenshot=True):
        """
        Put the member of `slot` on the field, a commission starts with the character
        that is on the field in the world.

        Args:
            slot (int): 1 to 3

        Returns:
            bool: If the member of `slot` is on the field

        Pages:
            in: page_main
            out: page_main
        """
        logger.hr('Team active set', level=2)
        logger.info(f'Wanted on the field: slot {slot}')
        # Frames that showed the team without this slot, a smaller team
        missing = Timer(2.5, count=4)
        # Taps on a portrait that did not swap: refused while riding (当前状态不能切换角色) or in a fight
        taps = 0
        for _ in self.loop(skip_first=skip_first_screenshot, timeout=30):
            sides = self.team_side_slots()
            active = self.team_active_slot(sides)
            logger.attr('TeamSide', sides)
            logger.attr('TeamActive', active)
            # End
            if active == slot:
                logger.info(f'Slot {slot} is on the field')
                return True
            if active is not None and slot not in sides:
                if missing.start().reached():
                    logger.warning(f'Slot {slot} is not in the team, keep slot {active} on the field')
                    return False
                continue
            missing.clear()
            if slot in sides:
                portrait = SIDE_PORTRAITS[sides.index(slot)]
                # The swap is refused for a moment after the last one or while in a fight,
                # the badges tell on the next screenshot if it was taken
                timer = self.get_interval_timer(portrait, interval=2)
                if timer.reached():
                    if taps >= 5:
                        logger.warning(f'Slot {slot} does not come on the field, keep slot {active}')
                        break
                    self.device.click(portrait)
                    self.device.click_record_remove(portrait)
                    taps += 1
                    timer.reset()
                continue
        else:
            logger.warning(f'Failed to put slot {slot} on the field, the team may be smaller')
        return False
