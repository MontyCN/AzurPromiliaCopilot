"""
Name plates inside a running open-world challenge: attackers of its own enemy group, or a wild kibo to keep away from.

The plate guard of the camps (camps._protected, camps._close_plate) leaves at any card-icon plate. Inside a running
challenge that also takes the challenge's own enemies for wild kibo: PL20128 12-15 06:24:57, wave 0/3 of 清除凶兽波次
with Lv.61 凶兽 around the character, a 0.70 icon match at (1029, 146) ended the wave. The rule (coordinator,
2026-12-15, as for T23):

- Before the challenge objective is confirmed on two screenshots, a plain plate keeps the guard.
- After that, a plate whose tag names a species of the challenge's enemy groups (from the shipped tables) is one of
  its attackers. A tag that names something else pauses the challenge (no input). A plate without a readable tag,
  such as the icon left of the bare `Lv.N` of a monster's bar, does not block.
- A special kibo near (census, FieldWorldGuard.field_special_kibo) always stops.

T03 and T29 install a PlateGate while their objective HUD runs (camps.clear_camp, stronghold.clear_stronghold);
WorldMinigames.field_kibo_plates() and camps._close_plate() then hide the attackers' plates from every check, the
FieldCombat ones included. T12's catch path reads the same tags (camp_labels) before every throw.
"""
from contextlib import contextmanager

from alasio.logger import logger

from tasks.explore.minigames.camp_labels import NEAR_TAG, name_of, read_labels, species_names

CLEAR, PAUSE, STOP = 'clear', 'pause', 'stop'
# Consecutive screenshots of the objective HUD that start the challenge
CONFIRM_FRAMES = 2
# A tag belongs to a plate icon within these heights of the tag: kibo plates carry the icon right of `Lv.N`
# (PL10311: +2.9 heights), monster bars left of it
TAG_DX = (-3., 4.5)
TAG_DY = (-1., 1.5)

# Kibo species of the T29 enemy groups (world_enemy_group.enemyList -> enemy.petId of the CN 1.0.1 tables)
T29_GROUPS = {
    5359: (500156, 500157),
    5360: (500157,),
    5361: (500157, 500158),
    5362: (500064, 500353),
    5364: (500353, 500065),
    24000: (500001,),
    24001: (500001,),
}


def group_species(spec):
    """
    Returns:
        tuple[int, ...]: Kibo species of the challenge's enemy groups; () for groups of monsters (T03 凶兽), which
            carry no name on their bars
    """
    from tasks.explore.minigames.camp_roster import camp_roster

    if spec.type == 12:
        roster = camp_roster(spec)
        return tuple(roster.species) if roster is not None else ()
    species = []
    for obj in spec.objects_by_spawner(99010, 99016):
        species += T29_GROUPS.get(obj.expand_id, ()) if spec.type == 29 else ()
    return tuple(dict.fromkeys(species))


class PlateGate:
    def __init__(self, spec, species=None, label=None):
        """
        Args:
            spec (MinigameSpec | None): The challenge, its enemy groups give the species
            species (iterable[int]): The species instead, for a fight outside a challenge (a ParticleFarm camp)
            label (str): Name of the fight in the log, the challenge's by default
        """
        every = species_names()
        self.spec = spec
        self.every = every
        wanted = set(group_species(spec) if species is None else species)
        self.names = {name: kibo for name, kibo in every.items() if kibo in wanted}
        self.label = label or f'T{spec.type:02d} pl={spec.id}'
        self.frames = 0
        self.confirmed = False
        # callable(plate) -> bool, where a plate without a readable tag may stand (camp_defeat.in_corridor); None
        # lets such plates through, as inside T03 / T29
        self.corridor = None
        # If the last filter() saw plates and read the whole name of one of its own on every one of them
        self.own = False
        # (screenshot, named tags on it) of the last reading
        self._last = (None, [])

    def hud(self, seen):
        """
        Args:
            seen (bool): The challenge objective HUD on this screenshot. Once confirmed it stays for the challenge
        """
        if self.confirmed:
            return
        self.frames = self.frames + 1 if seen else 0
        if self.frames >= CONFIRM_FRAMES:
            self.confirmed = True
            logger.info(f'{self.label}: objective confirmed, plates of its own enemies are attackers')

    def resolves(self, name):
        """
        If a name read under a tag is one of the group's species: whole, with one character misread (name_of), or cut
        short. PL11020 12-15 16:37:22: the group's own 火花雀 under a 17 px Lv.12 read as 火花, three pauses and the
        visit was left. A part of at least two characters counts only when it is part of no other species' name.
        """
        if name_of(name, self.names, self.every) is not None:
            return True
        if len(name) < 2:
            return False
        return (any(name in group for group in self.names)
                and not any(name in other for other in self.every if other not in self.names))

    def _labels(self, image):
        # OCR runs once per screenshot, field_kibo_plates() is asked several times on one
        if self._last[0] is not image:
            # A name under a small tag is no reading of it: PL11020 12-15 14:01:04, the group's own 火花雀 under a
            # 10 px Lv.12 read as another name and paused the challenge. As in camp_labels, only a name under a tag of
            # NEAR_TAG px or more, or one that resolves to the group, counts as a name
            self._last = (image, [label for label in read_labels(image) if label.name and (
                label.h >= NEAR_TAG or self.resolves(label.name))])
        return self._last[1]

    def only_group(self, ui):
        """
        Before the objective shows: if every plate in view carries a tag naming the challenge's own species.

        PL11020 12-15 23:51:07: on arrival, 14.9 m from the nest and before its objective appeared, a 焰火雀 and two
        火花雀 hovered in view with their plates and the visit was left at once. The group's own members do not keep
        the guard from approaching; nothing is attacked before the objective is confirmed.
        """
        from tasks.explore.minigames.camps import _close_ring

        image = ui.device.image
        plates = ui.field_kibo_plates()
        if ui.field_special_kibo() is not None or not plates or _close_ring(image):
            return False
        named = self._labels(image)
        for plate in plates:
            tags = [label for label in named
                    if TAG_DX[0] * label.h <= plate.icon[0] - label.x <= TAG_DX[1] * label.h
                    and TAG_DY[0] * label.h <= plate.icon[1] - label.y <= TAG_DY[1] * label.h]
            if not tags or not all(self.resolves(label.name) for label in tags):
                return False
        return True

    def _read(self, image, plates, close):
        named = self._labels(image)
        others = []
        self.own = bool(plates)
        for plate in plates:
            tags = [label for label in named
                    if TAG_DX[0] * label.h <= plate.icon[0] - label.x <= TAG_DX[1] * label.h
                    and TAG_DY[0] * label.h <= plate.icon[1] - label.y <= TAG_DY[1] * label.h]
            if any(not self.resolves(label.name) for label in tags):
                others.append(plate)
            elif not tags and self.corridor is not None and not self.corridor(plate):
                # T12 bouts: a plate without a readable tag must lie in the camp's spawn corridor
                others.append(plate)
            if not tags or any(name_of(label.name, self.names, self.every) is None for label in tags):
                # Not surely one of its own, whatever lets it through above
                self.own = False
        # A close plate has no position: any readable name that is not of the group keeps it
        mismatch = bool(others) or (close and any(not self.resolves(label.name)
                                                  for label in named))
        verdict = PAUSE if mismatch else CLEAR
        logger.info(f'{self.label}: plates {plates} close={close}, {len(named)} named tags, {verdict}')
        return verdict, others

    def verdict(self, ui, plates=None, close=None):
        """
        Returns:
            str: STOP, PAUSE or CLEAR for the current screenshot
        """
        if ui.field_special_kibo() is not None:
            return STOP
        image = ui.device.image
        from tasks.explore.minigames.camps import _close_plate

        # WorldMinigames.field_kibo_plates() and camps._close_plate(): every plate before the objective is
        # confirmed, then the plates of other kibo only
        if plates is None:
            plates = ui.field_kibo_plates()
        if close is None:
            close = _close_plate(image)
        if not plates and not close:
            return CLEAR
        if not self.confirmed:
            # The objective on this screenshot but not yet on two: wait for the next one, no input
            return PAUSE if self.frames else STOP
        return PAUSE

    def filter(self, ui, plates):
        """The plates of other kibo among `plates`, all of them before the objective is confirmed."""
        self.own = False
        if not plates or not self.confirmed:
            return plates
        return self._read(ui.device.image, plates, False)[1]

    def close(self, image):
        """If a close plate on `image` may be another kibo's."""
        if not self.confirmed:
            return True
        return self._read(image, [], True)[0] != CLEAR


# The gate of the running challenge. One challenge runs at a time; camps._close_plate() is called with a frame alone
_ACTIVE = None


def active_gate():
    """The PlateGate of the running challenge, None outside of one."""
    return _ACTIVE


@contextmanager
def challenge_gate(ui, spec):
    """
    Install a PlateGate for a T03 / T29 challenge while it runs.

    Yields:
        PlateGate:
    """
    global _ACTIVE
    previous = _ACTIVE, getattr(ui, '_mg_plate_gate', None)
    gate = PlateGate(spec)
    _ACTIVE = ui._mg_plate_gate = gate
    try:
        yield gate
    finally:
        _ACTIVE, ui._mg_plate_gate = previous
