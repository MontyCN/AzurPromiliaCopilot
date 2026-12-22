"""Verify the build action at pedestals where the player arrived facing away."""
import math
from dataclasses import replace


from module.base.lang import game_lang
from tasks.explore.minigames.cage_route import _samples
from tasks.explore.minigames.data import minigame_spec
from tasks.map.route.navmesh import WATER_TAG


def _upper_floor(mesh, point, height):
    """PL10222 has both a valley and a platform under the same map pin."""
    layers = [t for t in mesh.candidates(point) if mesh.contains(t, point)]
    if not layers:
        return None
    top = max(layers, key=lambda t: mesh.height(t, point))
    y = float(mesh.height(top, point))
    return y if mesh.tags[top] != WATER_TAG and abs(y - height) < .9 else None


def totem_route_target(ui, target):
    """Aim inside the PL10222 ledge. Keep the original base for interaction and rewards."""
    if (target.ref != 10222 or target.plane != 100000 or game_lang() != 'cn'
            or ui.nav_fly_has_stamina is not False or not ui.collectible_flight_enabled(target.plane)):
        return target
    spec = minigame_spec(target.ref)
    if (not spec or spec.type != 16 or spec.forbid_fly or spec.forbid_mount
            or target != spec.to_route_target()):
        return target
    bases = spec.objects_by_tag('base')
    if len(bases) != 1 or bases[0].spawner != 6040970:
        return target
    base = spec.object_world_pos(bases[0])
    if base[:2] != target.position or abs(base[2] - target.height) > .2:
        return target
    # 00:10 and 00:11: landing .75 m east and 2.21–2.43 m south
    # put the player on the 213.4 m floor below the 255.8 m deck.
    pad = base[0], base[1] + 2.
    walk = ui.nav_walk(spec.plane)
    mesh = getattr(walk, 'mesh', None)
    if mesh is None or mesh.tags is None or mesh.vertex_y is None:
        return target
    height = _upper_floor(mesh, pad, base[2])
    if (height is None or ui.nav_gate_at(spec.plane, pad) or ui.nav_gate_at(spec.plane, target.position)
            or ui._nav_target_has_roof(spec.plane, pad, height=height)):
        return target

    def clear(point):
        line = walk.line(pad, point)
        if line.water or line.steep or line.is_blocked or not ui.nav_flight_clear_of_gates(spec.plane, pad, point):
            return False
        return all(_upper_floor(mesh, p, base[2]) is not None for p in _samples(pad, point, .25))

    for i in range(16):
        angle = math.tau * i / 16
        if not clear((pad[0] + 1.25 * math.sin(angle), pad[1] + 1.25 * math.cos(angle))):
            return target
    # Check the measured glide corridor as well as a circle around the new aim.
    for south in (2.21, 2.43):
        if not clear((pad[0] + .75, pad[1] - south)):
            return target
    route = mesh.route(pad, target.position, heights=(height, base[2]), radius=.2)
    if route.status != 'mesh' or route.points != [target.position] or not clear(target.position):
        return target
    return replace(target, position=pad, height=height)


def _pedestal_floor(ui, spec, here, base):
    """PL10222 also has a floor 43m below the platform at the same map position."""
    tracked = ui.nav_height_here(here)
    if tracked is None or abs(tracked - base[2]) > 1. or not ui.nav_flight_clear_of_gates(spec.plane, here, base[:2]):
        return False
    walk = ui.nav_walk(spec.plane)
    mesh = getattr(walk, 'mesh', None)
    if mesh is None or mesh.tags is None or mesh.vertex_y is None:
        return False
    line = walk.line(here, base[:2])
    if line.water or line.steep or line.is_blocked:
        return False
    for point in (here, *_samples(here, base[:2], .15)):
        if not any(mesh.contains(t, point) and mesh.tags[t] != WATER_TAG
                   and abs(mesh.height(t, point) - base[2]) <= 1. for t in mesh.candidates(point)):
            return False
    route = mesh.route(here, base[:2], heights=(tracked, base[2]), radius=.2)
    return route.status == 'mesh' and route.points == [base[:2]]
