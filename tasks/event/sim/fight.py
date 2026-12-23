"""
The trial at the end of a phase of a training sim: a dungeon with a team the game lends, fought by hand.

Seen on JP 2026-12-22 (刃鸣！狩猎盛典！, trial 1): the story of the trial, a walk ahead to the place of the enemies,
then two minutes for as much score as can be had, a wave after the other. CHALLENGE FAILED below 3,000 points with
再挑战 for free, BATTLE RESULTS above.
"""
from collections import deque

import numpy as np
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from assets.combat.state.asset import COMBAT_EXIT
from assets.event.sim.asset import SIM_ENDLESS_RESULT, SIM_RESULT_CHECK, SIM_RUN_CHECK
from module.base.frames import save_frame
from module.base.words import has_word
from module.ocr.ocr import Ocr
from tasks.combat.combat import Combat
from tasks.combat.enemy import enemy_bars

# The only question of a trial: 该剧情已经看过, 是否跳过
OCR_SIM_FIGHT_QUESTION = Ocr((250, 328, 1030, 358), name='OCR_SIM_FIGHT_QUESTION')
# The yellow pillar of light where the fight begins, thin and upright above the grass
SIM_PILLAR_AREA = (300, 180, 1000, 340)
# Frames that are kept of a trial that vanished, one for each second
SIM_GONE_FRAMES = 20
# Pixels of the pillar in one column of it
SIM_PILLAR_HEIGHT = 25
# Steps without a pillar in sight, 1 ahead, -1 back: it was passed, or it is hidden by the character
SIM_PILLAR_STEPS = (1, 1, 1, -1, -1, -1, -1, 1, 1)


def find_pillar(image):
    """
    Args:
        image (np.ndarray): Screenshot

    Returns:
        int | None: x of the pillar of light
    """
    left, up, right, low = SIM_PILLAR_AREA
    crop = image[up:low, left:right].astype(np.int16)
    red, green, blue = crop[..., 0], crop[..., 1], crop[..., 2]
    count = ((red > 190) & (green > 130) & (green < 225) & (red - blue > 90) & (red - green > 15)).sum(axis=0)
    return left + int(count.argmax()) if count.max() >= SIM_PILLAR_HEIGHT else None


class SimFight(Combat):
    combat_auto_exists = False
    combat_manual_reason = 'A trial of a training sim has no auto battle, fight by hand'
    # The first enemies were met, the walk ahead is over
    sim_fight_met = False
    sim_fight_steps = 0

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.sim_fight_left = Timer(8, count=8).start()
        self.sim_fight_world = Timer(5, count=5).start()
        # The device keeps one screenshot unless the player asks for more
        self.sim_fight_seen = deque(maxlen=SIM_GONE_FRAMES)
        self.sim_fight_gap = Timer(1)

    def is_combat_executing(self):
        # The goals stand lower than in a dungeon, over whatever is behind them
        return self.appear(COMBAT_EXIT)

    def combat_manual_reset(self):
        super().combat_manual_reset()
        self.sim_fight_met = False
        self.sim_fight_steps = 0

    def combat_manual_step(self):
        if not self.sim_fight_met and (enemy_bars(self.device.image) or self.is_combo()):
            self.sim_fight_met = True
        if not self.sim_fight_met:
            self.sim_walk_pillar()
            return
        super().combat_manual_step()

    def sim_walk_pillar(self):
        """
        One step to the pillar of light
        """
        self.control_release()
        x = find_pillar(self.device.image)
        if x is not None:
            self.joystick_hold(dx=x - 640, dy=-400, duration=0.8)
            self.sim_fight_steps = 0
            return
        way = SIM_PILLAR_STEPS[self.sim_fight_steps % len(SIM_PILLAR_STEPS)]
        self.sim_fight_steps += 1
        self.joystick_hold(dx=0, dy=-100 * way, duration=1.0)

    def combat_progress_update(self, hud=True, read=True):
        # The clock of the trial ends it
        return 0.

    def handle_combat_popup(self):
        if not self.appear(POPUP_CONFIRM, interval=2):
            return False
        text = OCR_SIM_FIGHT_QUESTION.ocr_single_line(self.device.image)
        if has_word(text, '跳过'):
            logger.info('Skip the story of the trial')
            self.device.click(POPUP_CONFIRM)
            return True
        return False

    def combat_execute_end(self):
        if self.sim_fight_gap.reached():
            self.sim_fight_gap.reset()
            self.sim_fight_seen.append(self.device.image)
        if self.appear(SIM_RESULT_CHECK) or self.appear(SIM_ENDLESS_RESULT):
            return True
        # The way in goes over the run page for a moment too
        if not self.appear(SIM_RUN_CHECK):
            self.sim_fight_left.reset()
        elif self.sim_fight_left.reached():
            return True
        # 12-23 on JP a trial was gone in its opening talk, the character stood in the open world: the run still waits
        # on the day of the trial
        if not self.is_in_main():
            self.sim_fight_world.reset()
        elif self.sim_fight_world.reached():
            logger.warning('The trial is gone, the character stands in the open world')
            self.sim_keep_gone()
            return True
        return super().combat_execute_end()

    def sim_keep_gone(self):
        """
        The last frames before a trial vanished, masked, in log/combat: nobody saw yet what comes before it
        """
        from module.main import privacy_mask
        for index, frame in enumerate(self.sim_fight_seen):
            save_frame(privacy_mask(frame), 'combat', f'sim_gone_{index:02d}')
        self.sim_fight_seen.clear()
