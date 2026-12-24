"""T02 finish: back to the world after the last pickup, the finish chests, and the same chests on a later visit.

PL12081, 2026-12-15 09:12:24: 13/14 at 42.7 s, then the HUD and clock went on the last pickup. An
exploration level-up banner and the achievement toast 「星旅·新芽山谷」 covered the world for a few
seconds while three chests stood 8-9 m away; the run was logged as failed and left them. PL10053,
09:07:59: the last pickup at 42.8 s opened the CHALLENGE CLEARED screen with 结算退出 / 重新挑战 instead. It comes
with three stars as well (10041, 12-24 17:17).
"""
import time

from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from assets.explore.race_result.asset import MG_RACE_CLEARED, MG_RACE_RESULT_EXIT
from tasks.map.route.record import RouteRecord
from tasks.map.world.world import DONE, FAILED


def wait_finish(ui, spec):
    """
    Wait for the world after the last pickup. Overlays without a button (level-up banner, achievement
    toast) are waited out; the CLEARED screen is left by its exit button once seen on two frames.

    Returns:
        bool: If back on the world HUD without the race HUD
    """
    from tasks.explore.minigames.race import _active

    cleared = 0
    world = Timer(1., count=1)
    clicked = Timer(3.)
    for _ in ui.loop(skip_first=False, timeout=Timer(20., count=10)):
        if ui.appear(POPUP_CONFIRM):
            return False
        if ui.is_in_main():
            cleared = 0
            if _active(ui):
                world.clear()
                continue
            if world.start().reached():
                return True
            continue
        world.clear()
        if ui.appear(MG_RACE_CLEARED) and ui.appear(MG_RACE_RESULT_EXIT):
            cleared += 1
            if cleared >= 2 and (not clicked.started() or clicked.reached()):
                logger.info(f'T02 pl={spec.id}: challenge cleared, leaving the result')
                ui.device.click(MG_RACE_RESULT_EXIT)
                clicked.reset()
            continue
        cleared = 0
    logger.warning(f'T02 pl={spec.id}: no world after the finish')
    return False


def _entry(ui, spec, create=False):
    record = getattr(ui, '_active_route_record', None)
    if not isinstance(record, RouteRecord):
        return None, None
    key = spec.to_route_target().key
    if create:
        return record, record.entries.setdefault(key, {'status': 'skipped', 'time': int(time.time()), 'until': 0})
    return record, record.entries.get(key)


def remember_finish(ui, spec, gold):
    """Every seed counted: the finish chests stand until opened, a later visit can claim them without a race."""
    mark_finish(ui, spec, 'gold' if gold else 'cleared')


def forget_finish(ui, spec):
    record, entry = _entry(ui, spec)
    if entry is None or 'race' not in entry.get('rewards', {}):
        return
    del entry['rewards']['race']
    record.save()


def pending_finish(ui, spec):
    """
    Returns:
        str | None: 'gold' or 'cleared' while a finished race still has its chests to claim
    """
    _, entry = _entry(ui, spec)
    if entry is None or entry.get('status') == DONE:
        return None
    state = entry.get('rewards', {}).get('race')
    return state if state in ('gold', 'cleared') else None


def claim_finish(ui, spec, gold):
    """
    Open the finish chests. Three stars only with the gold time or a verified gold drop.

    Returns:
        str: DONE, or FAILED below three stars or without a chest opened
    """
    before = ui.chest_count
    ui._mg_race_gold = None
    result = ui._mg_claim_all_rewards(spec, require_chest=True)
    verified_gold = ui._mg_race_gold == spec.id
    ui._mg_race_gold = None
    if ui.chest_count > before:
        # Opened chests do not come back. A lower tier can still be raced again for gold.
        forget_finish(ui, spec)
    return result if gold or verified_gold else FAILED


def resume_finish(ui, spec, pending):
    """
    A finished race whose chests were left: go to the gold chest and claim, no new race.

    Args:
        pending (str): 'gold' or 'cleared' from the route record

    Returns:
        str: DONE or FAILED
    """
    gold_chest = spec.objects_by_tag('chest_2')
    if len(gold_chest) != 1:
        forget_finish(ui, spec)
        return FAILED
    position = spec.object_world_pos(gold_chest[0])
    logger.info(f'T02 pl={spec.id}: race finished earlier ({pending}), claiming the finish chests at {position}')
    ui._mg_dismount()
    if not ui._mg_move_to(spec.plane, position, threshold=6., allow_fly=not spec.forbid_fly, timeout=60.):
        return FAILED
    before = ui.chest_count
    # Without a remembered time the chests decide: only the gold chest or all three count
    result = claim_finish(ui, spec, gold=pending != 'cleared')
    if ui.chest_count == before:
        logger.info(f'T02 pl={spec.id}: no finish chest left to open')
        forget_finish(ui, spec)
    return result


def mark_finish(ui, spec, state):
    record, entry = _entry(ui, spec, create=True)
    if entry is None or entry.get('status') == DONE:
        return
    entry.setdefault('rewards', {})['race'] = state
    record.save()
