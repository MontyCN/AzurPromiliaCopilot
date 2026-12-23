"""
PL11017: three of its four groups are group 24001, enemy 300032 (kibo species 500001), world_obj_property 2020:
passive, they never engage, and the last one is never fought (12-20). The coordinator's order for it: one live check of
a star-link first, reading the objective right after; catching is the path if a catch counts towards the defeats.
"""
from types import SimpleNamespace

from alasio.logger import logger

from tasks.map.world.world import SKIP

# Challenge id -> kibo species of its passive groups, that a star-link may take
PASSIVE_SPECIES = {11017: (500001,)}


def catch_passive_member(ui, spec, guard, groups):
    """
    Star-link one member of a passive group at its spawn, after the tags confirm its species twice and the
    special-kibo scan (census and big map within 40 m) is clear. The cheapest card above the KiboCatch reserve.

    Returns:
        tuple | str | None: (catch result, objective before, objective after), SKIP for a special kibo near,
            None if no member of the species is confirmed in view
    """
    from tasks.explore.minigames import stronghold
    from tasks.explore.minigames.camp_catch import THROWS, read_guards, special_near
    from tasks.explore.minigames.camp_labels import CONFIRMED, CampLabels

    species = PASSIVE_SPECIES.get(spec.id)
    if not species:
        return None
    reader = CampLabels(SimpleNamespace(catchable=True, species=species))
    if not reader.names:
        return None
    reading = read_guards(ui, reader)
    if reading.status != CONFIRMED:
        logger.info(f'T29 pl={spec.id}: no passive member confirmed at {guard[:2]} ({reading.status})')
        return None
    reason = special_near(ui, spec, guard)
    if reason:
        logger.warning(f'T29 pl={spec.id}: no star-link, {reason}')
        return SKIP
    reading = read_guards(ui, reader)
    if reading.status != CONFIRMED:
        logger.info(f'T29 pl={spec.id}: passive member not confirmed again after the big map ({reading.status})')
        return None
    before = stronghold._objectives(ui, spec, groups)
    reserve = int(ui.config.cross_get('KiboCatch', 'KiboCatch', 'CardReserve', default=5))
    result = ui.catch(card='cheapest', reserve=reserve, throws=THROWS, step_up=False)
    ui._mg_settle(1.)
    after = stronghold._objectives(ui, spec, groups)
    logger.info(f'T29 pl={spec.id}: star-link on the passive group: {result}, objective {before} -> {after}')
    return result, before, after
