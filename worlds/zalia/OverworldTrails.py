"""find a road with a fixed encounter and a wooded detour past a check"""

from collections import defaultdict
from itertools import combinations

from . import ProceduralTerrain as terrain
from .MapMarkers import indoor_name, markers_from_entries, surface_marker_roots
from .OverworldLandforms import FOREST, GROUND
from .OverworldLoop import indoor_routes, path_to, walking_distances


def field_encounter(site):
    native = site["native_metadata"]
    exits = {native.get(f"{side:02X}_Exit") for side in (1, 2, 4, 8)}
    return (
        0x420 <= site["tile"] <= 0x443
        and native.get("_Open")
        and str(native.get("_CutScene", "0")) in ("0", "0.0")
        and len(exits) == 1
        and None not in exits
    )


def select_trail(world, catalog):
    packet = world.procedural_overworld
    cells, quality = packet["cells"], packet["quality"]
    tiles = [int(cells[i : i + 4], 16) for i in range(0, len(cells), 10)]
    solid = [int(cells[i + 4 : i + 6], 16) for i in range(0, len(cells), 10)]
    entrances = {
        int(packet["entrances"][key], 16): site
        for site in catalog["sites"]
        if (key := f"{site['old_pos']:04X}") not in packet["inactive"]
    }
    blocked = solid[:]
    for p in entrances:
        blocked[p] = 1
    reserved = set(entrances) | {
        p for path in quality.get("opening_routes", ()) for p in path["path"]
    }
    reserved.update(
        p for route in quality.get("shortcut_loop", {}).get("paths", ()) for p in route
    )
    reserved.update(
        p for pair in quality.get("cave_pairs", ()) for p in pair["terrain_line"]
    )

    regions = list(world.multiworld.get_regions(world.player))
    roots = surface_marker_roots(world, regions)
    connections = indoor_routes(world, regions, roots, include_same=True)
    entries = defaultdict(set)
    for pos, _, target in roots:
        entries[indoor_name(regions[target].name)].add(pos)
    names = {
        loc.address: loc.name
        for loc in world.multiworld.get_locations(world.player)
        if loc.address is not None
    }
    checks = defaultdict(set)
    for address, pos in markers_from_entries(regions, entries)["markers"]:
        if not solid[pos]:
            checks[pos].add(names[address])

    best = None

    def paintable(p):
        return (
            p not in reserved
            and (tiles[p] in GROUND or tiles[p] == terrain.ROAD)
            and cells[p * 10 + 8 : p * 10 + 10] in ("00", "02")
        )

    for pos, site in entrances.items():
        if (
            solid[pos]
            or not field_encounter(site)
            or cells[pos * 10 + 8 : pos * 10 + 10] not in ("00", "02")
        ):
            continue
        exits = connections.get(pos, ())
        zone = packet["zones"][pos]
        approaches = [
            p
            for p in terrain.neighbors(pos)
            if not blocked[p] and (pos in exits or p in exits)
        ]
        for a, b in combinations(approaches, 2):
            steps_a, previous_a = walking_distances(a, blocked, 24)
            steps_b, previous_b = walking_distances(b, blocked, 24)
            for stop in checks:
                if stop == pos or packet["zones"][stop] != zone:
                    continue
                for via in terrain.neighbors(stop):
                    if via not in steps_a or via not in steps_b or via in (a, b):
                        continue
                    length = steps_a[via] + steps_b[via]
                    if not 6 <= length <= 30:
                        continue
                    first, second = path_to(previous_a, via), path_to(previous_b, via)
                    if set(first[:-1]) & set(second[:-1]):
                        continue
                    trail = first + second[-2::-1]
                    road = [a, pos, b]
                    woods = {p for p in trail[1:-1] if paintable(p)}
                    # Carry both branches out to the next visible junctions.
                    for endpoint, side in ((a, 0), (b, -1)):
                        direction = endpoint - pos
                        end = endpoint
                        for _ in range(3):
                            target = end + direction
                            if (
                                target not in terrain.neighbors(end)
                                or blocked[target]
                                or target in trail
                                or not paintable(target)
                            ):
                                break
                            road.insert(0 if side == 0 else len(road), target)
                            trail.insert(0 if side == 0 else len(trail), target)
                            end = target
                    paving = {p for p in road if paintable(p)}
                    if len(woods) < 3 or not paving:
                        continue
                    rank = (
                        zone == packet["zones"][packet["start"]],
                        min(length, 22),
                        len(paving) + len(woods),
                        -pos,
                        -stop,
                    )
                    if best is None or rank > best[0]:
                        best = rank, pos, stop, road, trail, paving, woods
    if best is None:
        return
    _, pos, stop, road, trail, paving, woods = best
    updates = dict.fromkeys(paving, terrain.ROAD) | dict.fromkeys(woods, FOREST)
    packet["cells"] = "".join(
        f"{updates.get(p, code):04X}" + cells[p * 10 + 4 : p * 10 + 10]
        for p, code in enumerate(tiles)
    )
    quality["trail_fork"] = dict(
        encounter=pos,
        name=entrances[pos]["name"],
        stop=stop,
        checks=sorted(checks[stop]),
        paths=[road, trail],
    )
