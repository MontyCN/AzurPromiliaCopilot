"""
How long one look at the game takes: picture, position and one line of text. A challenge flown or driven by hand needs
its looks, and on a busy machine it is lost before it starts.

12-24 01:07, 10041 on a machine at full load: 1.4 s a look instead of the 0.45 s of the rounds won on 12-18 and 12-21,
12 m flown blind each time, 6 and 7 of 16 seeds. In the simulator of tests/explore/test_race_pilot.py nearly every
round is won up to 0.9 s a look (six courses, 16 rounds each), most are lost at 1.1 s and nearly all at 1.4 s.
"""
import time
from statistics import median

from alasio.base.timer import Timer
from alasio.logger import logger

# Looks measured before a start, and seconds to wait for the machine to calm down
LOOKS = 10
WAIT = 60.
# Seconds a look may take before a race. The look in the race steers on top of what is measured here
RACE_LOOK = .8
# Seconds until an exit that is still on the screen is touched again: the page takes no touch while it comes in
EXIT_AGAIN = 2.
# Seconds from the picture to the answer in the rounds the releases were measured in (12-13 to 12-21)
PICTURE_AGE = .2


def older_by(device):
    """
    Returns:
        float: Seconds until the picture on the device is PICTURE_AGE old, below 0 when it is older. 0 for a device that
            does not know the time of its picture
    """
    taken = getattr(device, 'frame_time', None)
    if not isinstance(taken, float):
        return 0.
    return PICTURE_AGE - max(0., time.time() - taken)


def look_time(ui, read, looks=LOOKS):
    """
    Args:
        ui:
        read: Called with every image, the reading the challenge does on each look
        looks (int):

    Returns:
        float | None: Median seconds of a look, None if the loop ended before two were measured
    """
    clock = Timer(WAIT).start()
    last = None
    times = []
    for _ in ui.loop(skip_first=False, timeout=Timer(WAIT, count=2)):
        now = clock.current_time()
        if last is not None:
            times.append(now - last)
        last = now
        if len(times) >= looks:
            break
        ui.minimap.update(ui.device.image, rotation=False)
        read(ui.device.image)
    return median(times) if times else None


def quick_enough(ui, name, limit, read):
    """
    Measure before a challenge that needs its looks, and wait up to WAIT seconds for them to come down to the limit.

    Args:
        name (str): The challenge, for the log
        limit (float): Seconds a look may take
        read: See look_time()

    Returns:
        bool: False if the challenge is better left for later
    """
    ui.device.screenshot_interval_set(ui.GOTO_SCREENSHOT_INTERVAL)
    waited = Timer(WAIT).start()
    try:
        while 1:
            look = look_time(ui, read)
            ui.device.stuck_record_clear()
            if look is None:
                return True
            if look <= limit:
                logger.info(f'{name}: a look takes {look:.2f}s')
                return True
            if waited.reached():
                logger.warning(f'{name}: a look takes {look:.2f}s, over {limit:.2f}s this cannot be won. '
                               'The machine is too busy, it is tried again later')
                return False
            logger.info(f'{name}: a look takes {look:.2f}s, waiting for the machine to calm down')
    finally:
        ui.device.screenshot_interval_set()
