"""build outlying islands using the vanilla horizontal boats and shallow water"""

import random

from . import ProceduralTerrain as terrain

SIZE = terrain.SIZE
STEPS = (1, -1, SIZE, -SIZE)


def islands_off(shore, step, gap, depth, width):
    center = shore + (gap + depth + 1) * step
    cross = SIZE if abs(step) == 1 else 1
    island = {
        center + d * step + s * cross
        for d in range(-depth, depth + 1)
        for s in range(-width, width + 1)
        if (d / depth) ** 2 + (s / width) ** 2 <= 1
    }
    span = [shore + n * step for n in range(1, gap + 1)]
    return center, island, span


def margins(positions):
    return positions | {n for p in positions for n in terrain.neighbors(p)}


def inside_map(shore, positions):
    x, y = shore % SIZE, shore // SIZE
    return all(
        SIZE < p < SIZE * (SIZE - 1)
        and 0 < p % SIZE < SIZE - 1
        and abs(p % SIZE - x) <= 26
        and abs(p // SIZE - y) <= 26
        for p in positions
    )


def build_islands(seed, tile, solid, continents, gates, piers, reserved, occupied):
    rng = random.Random(f"{seed}:island-expeditions")
    lanes = {p for pier in piers for p in range(pier["a"], pier["b"] + 1)}
    protected = (
        reserved
        | lanes
        | {p for g in gates for key in ("tiles", "water") for p in g.get(key, ())}
    )
    ocean_labels, bodies = terrain.components([code != terrain.WATER for code in tile])
    ocean = set(bodies[ocean_labels[0]])

    def build_land(parcel, continent, rocks=()):
        for p in sorted(parcel):
            tile[p] = (
                terrain.MOUNTAIN
                if p in rocks
                else (
                    0x424
                    if any(n not in parcel for n in terrain.neighbors(p))
                    else 0x420
                )
            )
            solid[p] = int(p in rocks)
            continents[p] = continent

    # keep all three islands in one shoal, with two separate shallow links
    parents = [g for g in gates if g.get("island") and g["layout"] != "lake island"]
    rng.shuffle(parents)
    for parent in parents:
        parcel = set(parent["island"])
        proposals = []
        for shore in sorted(parcel):
            for step in STEPS:
                center, island, span = islands_off(shore, step, 3, 4, 4)
                changed = island | set(span)
                cross = SIZE if abs(step) == 1 else 1
                water = {p + side for p in span for side in (cross, -cross)}
                footprint = margins(changed | water)
                if (
                    not inside_map(shore, footprint)
                    or footprint & protected
                    or not (changed | water) <= ocean
                    or any(not solid[p] for p in footprint - parcel)
                    or footprint & (occupied - margins(margins(parcel)))
                ):
                    continue
                water = terrain.crossing_water(
                    span, {p for p in footprint - changed if p in ocean}
                )
                if len(water) >= 10:
                    proposals.append((center, island, span, water, footprint))
        rng.shuffle(proposals)
        found = next(
            (
                (first, second)
                for i, first in enumerate(proposals)
                for second in proposals[i + 1 :]
                if not first[4] & second[4]
            ),
            None,
        )
        if not found:
            continue
        parent["expedition"] = "boots"
        for index, (center, island, span, water, footprint) in enumerate(found):
            # the outer island has space for a real cave mouth as well as beach
            rocks = set(terrain.cave_backing(center)) if index == 1 else set()
            rocks &= island
            build_land(island, parent["continent"], rocks)
            for p in span:
                tile[p], continents[p] = (
                    terrain.GATE_TILES["Boots"],
                    parent["continent"],
                )
            bounds = [p % SIZE for p in footprint], [p // SIZE for p in footprint]
            gates.append(
                dict(
                    id=f"boots_{len(gates)+1}",
                    kind="Boots",
                    pos=span[1],
                    continent=parent["continent"],
                    bounds=[min(axis) for axis in bounds]
                    + [max(axis) - min(axis) + 1 for axis in bounds],
                    layout="archipelago",
                    expedition="boots",
                    inside=center,
                    under_tile=0x584,
                    tiles=span,
                    span=span,
                    water=sorted(water),
                    island=sorted(island - rocks),
                )
            )
            occupied.update(footprint)
            ocean.difference_update(footprint)
        break

    # use a second pier pair to an island with exactly one access lane
    labels, groups = terrain.components(solid)
    mainland = [labels[piers[0][end]] for end in ("a", "b")]
    shores = [
        (p, step)
        for zone in mainland
        for p in groups[zone]
        for step in (1, -1)
        if p + step in ocean
        and p - step in terrain.neighbors(p)
        and labels[p - step] == zone
    ]
    rng.shuffle(shores)
    protected = occupied | protected
    for shore, step in shores:
        if shore in protected:
            continue
        center, island, span = islands_off(shore, step, rng.randint(5, 9), 5, 4)
        landing = span[-1] + step
        footprint = margins(island | set(span))
        if (
            not inside_map(shore, footprint)
            or footprint & protected
            or not (footprint - {shore}) <= ocean
            or landing + step not in island
        ):
            continue
        continent = continents[shore]
        build_land(island, continent, set(terrain.cave_backing(center)) & island)
        a, b = sorted((shore, landing))
        tile[a], tile[b] = 0x4AE, 0x4B0
        piers.append(
            dict(
                id="raft_island",
                a=a,
                b=b,
                requires="Raft",
                expedition="raft",
                island_dock=landing,
            )
        )
        occupied.update(footprint)
        occupied.update((shore, shore - step, landing + step))
        break
