"""deterministic two-continent terrain generator"""

from collections import deque
from itertools import combinations
from heapq import heapify, heappop, heappush
import math
import random

SIZE = 256
# the 480x270 game camera stops here, so the player can't step past these tiles
WALK_X, WALK_Y = (17, 238), (10, 245)
WATER, MOUNTAIN, BOULDER = 0x580, 0x410, 0x460
SWAMP = (0x438, 0x439, 0x43A, 0x43B)
ROAD = 0x4F0
WATER_SITES = (0x408, 0x40A, 0x580, 0x584)
ABILITIES = ("Hammer", "Raft", "Flute", "Boots")
GATE_TILES = {"Hammer": BOULDER, "Flute": 0x5F8, "Boots": 0x584}
PALETTES = {
    "classic": (0x420, 0x424, 0x42C, 0x430, 0x438, 0x440),
    "wetlands": (0x420, 0x430, 0x430, 0x438, 0x438),
    "scrubland": (0x420, 0x420, 0x424, 0x424, 0x42C),
    "chaos": (0x420, 0x424, 0x42C, 0x430, 0x438, 0x440),
}
DEATH_MOUNTAIN_LAYOUTS = ("vanilla", "scattered", "worldwide")
MAZE_ISLAND_LAYOUTS = ("vanilla", "scattered", "worldwide")
ENTRANCE_SHUFFLES = ("vanilla", "death_mountain", "caves", "all")
DEFAULT_SETTINGS = dict(
    death_mountain_layout="vanilla",
    maze_island_layout="vanilla",
    entrance_shuffle="vanilla",
)
COAST_STYLES = ("elongated", "continental", "broad", "hooked", "branching")


def _grid_neighbors(pos):
    x, y = pos % SIZE, pos // SIZE
    return tuple(
        ny * SIZE + nx
        for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1))
        if 0 <= nx < SIZE and 0 <= ny < SIZE
    )


_NEIGHBORS = tuple(_grid_neighbors(pos) for pos in range(SIZE * SIZE))


# coastal proposals can briefly contain out-of-grid positions
def walkable_area(pos):
    return WALK_X[0] <= pos % SIZE <= WALK_X[1] and WALK_Y[0] <= pos // SIZE <= WALK_Y[1]


def neighbors(pos):
    return _NEIGHBORS[pos] if 0 <= pos < SIZE * SIZE else _grid_neighbors(pos)


def has_south_east_approaches(pos, zones):
    # the southeast corner lets Link walk around the automatic entrance tile
    return (
        pos % SIZE < SIZE - 1
        and pos + SIZE < SIZE * SIZE
        and zones[pos] >= 0
        and zones[pos + 1] == zones[pos + SIZE] == zones[pos + SIZE + 1] == zones[pos]
    )


def entrance_direction_groups(site):
    groups = {}
    for direction in (1, 2, 4, 8):
        target = site["native_metadata"].get(f"{direction:02X}_Exit")
        if target:
            groups[target] = groups.get(target, 0) | direction
    return tuple(groups.values())


def approach_masks(pos, solid):
    """which sides of an entrance tile connect by walking around it"""
    x, y = pos % SIZE, pos // SIZE
    ring = {
        ny * SIZE + nx
        for ny in range(max(0, y - 1), min(SIZE, y + 2))
        for nx in range(max(0, x - 1), min(SIZE, x + 2))
        if ny * SIZE + nx != pos and not solid[ny * SIZE + nx]
    }
    directions = {
        n: d
        for n, d in ((pos - 1, 1), (pos + 1, 2), (pos - SIZE, 4), (pos + SIZE, 8))
        if n in neighbors(pos)
    }
    masks = []
    while ring:
        pending, mask = [ring.pop()], 0
        while pending:
            p = pending.pop()
            mask |= directions.get(p, 0)
            for n in neighbors(p):
                if n in ring:
                    ring.remove(n)
                    pending.append(n)
        if mask:
            masks.append(mask)
    return tuple(masks)


def splits_area(pos, solid, walls=frozenset()):
    """stepping on an entrance goes inside, so it and the other entrances (walls)
    must not be the only link between its sides"""
    sides = {n for n in neighbors(pos) if not solid[n] and n not in walls}
    if len(sides) < 2:
        return False
    start = sides.pop()
    seen, queue = {pos, start}, deque([start])
    while queue and sides:
        for n in neighbors(queue.popleft()):
            if n not in seen and not solid[n] and n not in walls:
                seen.add(n)
                sides.discard(n)
                queue.append(n)
    return bool(sides)


def entrance_approaches_fit(groups, masks, bridge=False):
    if bridge:
        # bridge ends remain approachable from their own banks
        combined = 0
        for mask in masks:
            combined |= mask
        masks = (combined,)
    return not groups or any(all(mask & group for group in groups) for mask in masks)


def components(solid):
    labels = [-1] * (SIZE * SIZE)
    groups = []
    for start, blocked in enumerate(solid):
        if blocked or labels[start] != -1:
            continue
        label = len(groups)
        labels[start] = label
        queue, members = deque([start]), []
        while queue:
            pos = queue.popleft()
            members.append(pos)
            for nxt in _NEIGHBORS[pos]:
                if not solid[nxt] and labels[nxt] == -1:
                    labels[nxt] = label
                    queue.append(nxt)
        groups.append(members)
    return labels, groups


def gate_zones(labels, gate):
    return sorted(
        {labels[n] for p in gate["tiles"] for n in neighbors(p) if labels[n] >= 0}
    )


def crossing_water(span, water):
    connected, pending = set(span), list(span)
    while pending:
        for n in neighbors(pending.pop()):
            if n in water and n not in connected:
                connected.add(n)
                pending.append(n)
    return water & connected


def rect(x, y, w, h):
    return {ny * SIZE + nx for ny in range(y, y + h) for nx in range(x, x + w)}


def cave_backing(pos):
    if not (1 <= pos % SIZE < SIZE - 1 and 1 <= pos // SIZE < SIZE - 1):
        return []
    return [pos - SIZE - 1, pos - SIZE, pos - SIZE + 1, pos - 1, pos + 1]


def cave_fits(pos, terrain, solid):
    wall = cave_backing(pos)
    return (
        bool(wall)
        and all(terrain[n] == MOUNTAIN for n in wall[:3])
        and any(terrain[n] == MOUNTAIN for n in wall[3:])
        and not solid[pos + SIZE]
    )


def terrain_noise(rng, positions, scales=((18, 0.6), (9, 0.28), (4, 0.12))):
    """blend smooth random grids into broad fields with smaller irregular edges"""
    values = dict.fromkeys(positions, 0.0)
    for scale, weight in scales:
        side = SIZE // scale + 2
        grid = [[rng.random() for _ in range(side)] for _ in range(side)]
        for p in positions:
            x, fx = divmod(p % SIZE, scale)
            y, fy = divmod(p // SIZE, scale)
            fx, fy = fx / scale, fy / scale
            fx, fy = fx * fx * (3 - 2 * fx), fy * fy * (3 - 2 * fy)
            top = grid[y][x] * (1 - fx) + grid[y][x + 1] * fx
            bottom = grid[y + 1][x] * (1 - fx) + grid[y + 1][x + 1] * fx
            values[p] += weight * (top * (1 - fy) + bottom * fy)
    return values


def banks_joined(solid, tiles, banks):
    """a one-way bridge needs a walk around it, since one side can't cross"""
    blocked = solid[:]
    for p in tiles:
        blocked[p] = 1
    labels, _ = components(blocked)
    return labels[banks[0]] == labels[banks[1]] >= 0


def river_channel(rng, center, step, half_width, allowed):
    """grow uneven river arms. return an empty set if the space only fits a rectangle."""
    across = SIZE if step == 1 else 1
    channel = {center + side * step for side in range(-half_width, half_width + 1)}
    for sign in (-1, 1):
        length = rng.randint(7, 19)
        drift, width = 0, half_width
        previous = channel.copy()
        tip = center
        for distance in range(1, length + 1):
            old_drift = drift
            if distance > 2 and distance % 2:
                drift = max(-4, min(4, drift + rng.choice((-1, 0, 1))))
                width = max(0, min(half_width + 1, width + rng.choice((-1, 0, 1))))
            width = min(width, length - distance)
            row = set()
            for offset in dict.fromkeys((drift, old_drift)):
                tip = center + sign * distance * across + offset * step
                for radius in range(width, -1, -1):
                    cells = {tip + side * step for side in range(-radius, radius + 1)}
                    if (
                        cells <= allowed
                        and all(
                            abs(p % SIZE - center % SIZE) < 32
                            and abs(p // SIZE - center // SIZE) < 32
                            for p in cells
                        )
                        and any(n in previous for p in cells for n in neighbors(p))
                    ):
                        row = cells
                        drift = offset
                        break
                if row:
                    break
            if not row:
                break
            channel.update(row)
            previous = row
        # some streams widen into a small headwater pool instead of ending flat
        if rng.random() < 0.65:
            radius = rng.randint(1, 3)
            pool = {
                ny * SIZE + nx
                for ny in range(tip // SIZE - radius, tip // SIZE + radius + 1)
                for nx in range(tip % SIZE - radius, tip % SIZE + radius + 1)
                if 0 <= nx < SIZE
                and 0 <= ny < SIZE
                and (nx - tip % SIZE) ** 2 + (ny - tip // SIZE) ** 2 <= radius**2
            }
            if pool <= allowed and pool & channel:
                channel.update(pool)
    xs, ys = [p % SIZE for p in channel], [p // SIZE for p in channel]
    if len(channel) == (max(xs) - min(xs) + 1) * (max(ys) - min(ys) + 1):
        return set()
    return channel


def mountain_routes(
    rng, terrain, solid, continents, gates, piers, crossings, climate="classic"
):
    """keep a connected network of valleys and passes through filled mountain terrain"""
    labels, groups = components(solid)
    pockets = {labels[g["inside"]] for g in gates}
    original = terrain[:]
    for continent in (0, 1):
        main = next(
            ps
            for z, ps in enumerate(groups)
            if z not in pockets and continents[ps[0]] == continent
        )
        allowed = set(main)
        field = terrain_noise(rng, main)
        coverage = {"wetlands": 0.34, "scrubland": 0.42}.get(climate, 0.4)
        threshold = sorted(field.values())[int(len(main) * coverage)]
        for p in main:
            solid[p] = int(field[p] < threshold)
            terrain[p] = MOUNTAIN if solid[p] else original[p]
        hubs = set()
        for ps in components(solid)[1]:
            if ps[0] not in allowed:
                continue
            if len(ps) < 12:
                for p in ps:
                    terrain[p], solid[p] = MOUNTAIN, 1
                continue
            cx, cy = sum(p % SIZE for p in ps) / len(ps), sum(
                p // SIZE for p in ps
            ) / len(ps)
            hubs.add(
                min(ps, key=lambda p: (p % SIZE - cx) ** 2 + (p // SIZE - cy) ** 2)
            )
        hubs.update(
            n
            for g in gates
            if g["continent"] == continent
            for p in g["tiles"]
            for n in neighbors(p)
            if n in allowed
        )
        hubs.update(p for pier in piers for p in (pier["a"], pier["b"]) if p in allowed)
        hubs.update(
            p for c in crossings for p in c["tiles"] + c["banks"] if p in allowed
        )

        def clear(center, radius):
            x, y = center % SIZE, center // SIZE
            local = set()
            for ny in range(y - radius, y + radius + 1):
                for nx in range(x - radius, x + radius + 1):
                    p = ny * SIZE + nx
                    if (nx - x) ** 2 + (ny - y) ** 2 <= radius**2 and p in allowed:
                        local.add(p)
            seen, pending = {center}, [center]
            while pending:
                p = pending.pop()
                terrain[p], solid[p] = original[p], 0
                for n in neighbors(p):
                    if n in local and n not in seen:
                        seen.add(n)
                        pending.append(n)

        for hub in sorted(hubs):
            clear(hub, 1)

        # join the nearest clearings, then add a few alternate passes
        def join(start, end):
            distance = lambda p: abs(p % SIZE - end % SIZE) + abs(
                p // SIZE - end // SIZE
            )
            queue, costs, previous = (
                [(distance(start), 0, start)],
                {start: 0},
                {start: None},
            )
            while queue:
                _, cost, p = heappop(queue)
                if p == end:
                    break
                if cost != costs[p]:
                    continue
                for n in neighbors(p):
                    if n not in allowed:
                        continue
                    # random tile costs make passes wind without changing what they connect
                    cell = n % SIZE // 4 + (n // SIZE // 4) * 97
                    step = 1 + (((cell * 1103515245 + seed_salt) >> 16) & 255) / 255
                    next_cost = cost + step
                    if next_cost < costs.get(n, float("inf")):
                        costs[n], previous[n] = next_cost, p
                        heappush(queue, (next_cost + distance(n), next_cost, n))
            if end not in previous:
                raise ValueError(
                    "Mountain passes could not connect a mainland clearing"
                )
            radius = rng.choice((1, 1, 2))
            p = end
            while p is not None:
                clear(p, radius)
                p = previous[p]

        seed_salt = rng.randrange(2**31)
        connected, pending = {min(hubs)}, hubs - {min(hubs)}
        edges = set()
        while pending:
            a, b = min(
                ((a, b) for a in sorted(connected) for b in sorted(pending)),
                key=lambda pair: abs(pair[0] % SIZE - pair[1] % SIZE)
                + abs(pair[0] // SIZE - pair[1] // SIZE),
            )
            join(a, b)
            edges.add(tuple(sorted((a, b))))
            connected.add(b)
            pending.remove(b)
        alternatives = [
            (a, b)
            for a in sorted(hubs)
            for b in sorted(hubs)
            if a < b
            and abs(a % SIZE - b % SIZE) + abs(a // SIZE - b // SIZE) < 30
            and (a, b) not in edges
        ]
        for a, b in rng.sample(
            alternatives, min(len(alternatives), rng.randint(5, 12))
        ):
            join(a, b)
    for pier in piers:
        terrain[pier["a"]], terrain[pier["b"]] = 0x4AE, 0x4B0


def mix_biomes(seed, terrain, solid, protected, climate):
    """break broad fields into coherent smaller patches without moving landmarks"""
    if climate == "chaos":
        return
    palette = set(PALETTES[climate])
    mixes = {
        0x420: (0x430, 0x424),
        0x424: (0x420,),
        0x42C: (0x420, 0x430),
        0x430: (0x420,),
        0x438: (0x430, 0x420),
        0x440: (0x420, 0x424),
    }
    original = terrain[:]
    positions = [
        p
        for p, t in enumerate(original)
        if t in palette
        and not solid[p]
        and p not in protected
        and not (
            t in (0x424, 0x440) and any(original[n] == WATER for n in neighbors(p))
        )
    ]
    rng = random.Random(f"{seed}:biome-patches")
    field = terrain_noise(rng, positions, ((8, 0.7), (3, 0.3)))
    selector = terrain_noise(rng, positions, ((12, 1),))
    unseen = set(positions)
    for start in positions:
        if start not in unseen:
            continue
        tile = original[start]
        choices = [t for t in mixes[tile] if t in palette]
        patch, pending = [], [start]
        unseen.remove(start)
        while pending:
            p = pending.pop()
            patch.append(p)
            for n in neighbors(p):
                if n in unseen and original[n] == tile:
                    unseen.remove(n)
                    pending.append(n)
        if len(patch) < 48 or not choices:
            continue
        fraction = 0.6 if tile == 0x42C else 0.25
        threshold = sorted(field[p] for p in patch)[int((len(patch) - 1) * fraction)]
        for p in patch:
            if field[p] <= threshold:
                terrain[p] = choices[
                    min(len(choices) - 1, int(selector[p] * len(choices)))
                ]


def biome_paths(rng, terrain, solid, protected, sites, biome_tiles):
    """connect entrances with roads without changing what is walkable"""
    unseen = {
        p
        for p, tile in enumerate(terrain)
        if tile in biome_tiles and not solid[p] and p not in protected
    }
    roads = set()
    destinations = {s["route_pos"] for s in sites}
    salt = rng.randrange(2**31)
    distance = lambda a, b: abs(a % SIZE - b % SIZE) + abs(a // SIZE - b // SIZE)
    for start in sorted(unseen):
        if start not in unseen:
            continue
        patch, pending = {start}, [start]
        unseen.remove(start)
        while pending:
            for n in neighbors(pending.pop()):
                if n in unseen:
                    unseen.remove(n)
                    patch.add(n)
                    pending.append(n)
        if len(patch) < 16:
            continue
        banks = sorted(
            p
            for p in patch
            if any(n not in patch and not solid[n] for n in neighbors(p))
        )
        if len(banks) < 2:
            continue
        a = max(banks, key=lambda p: distance(p, banks[0]))
        b = max(banks, key=lambda p: distance(p, a))
        if distance(a, b) < 4:
            continue
        endpoints = {a, b}
        # broad regions get side approaches without paving their whole perimeter
        for _ in range(min(2, len(patch) // 200)):
            extra = max(banks, key=lambda p: min(distance(p, end) for end in endpoints))
            if min(distance(extra, end) for end in endpoints) >= 8:
                endpoints.add(extra)
        endpoints.update(
            p
            for p in patch
            if p in destinations or any(n in destinations for n in neighbors(p))
        )
        network = {a}
        for end in sorted(endpoints - {a}):
            queue, costs, previous = [(0, end)], {end: 0}, {end: None}
            while queue:
                cost, p = heappop(queue)
                if cost != costs[p]:
                    continue
                if p in network:
                    break
                for n in neighbors(p):
                    if n not in patch:
                        continue
                    cell = n % SIZE // 3 + (n // SIZE // 3) * 97
                    step = 1 + (((cell * 1103515245 + salt) >> 16) & 255) / 255
                    new_cost = cost + step
                    if new_cost < costs.get(n, float("inf")):
                        costs[n], previous[n] = new_cost, p
                        heappush(queue, (new_cost, n))
            while p is not None:
                network.add(p)
                p = previous[p]
        # wear roads away in short runs, not single missing tiles
        interior = sorted(network - endpoints)
        if interior:
            wear = terrain_noise(rng, interior, ((3, 0.65), (2, 0.35)))
            threshold = sorted(wear.values())[int((len(interior) - 1) * 0.3)]
            network.difference_update(p for p in interior if wear[p] <= threshold)
        for p in network:
            terrain[p] = ROAD
        roads.update(network)
    return sorted(roads)


def nested_gate(rng, terrain, solid, gates):
    labels, groups = components(solid)
    parents = [g for g in gates if g["kind"] != "Hammer"]
    rng.shuffle(parents)
    for parent in parents:
        zone = labels[parent["inside"]]
        cells = set(groups[zone])
        entry = next(n for p in parent["tiles"] for n in neighbors(p) if n in cells)
        candidates = [
            (step, coordinate)
            for step in (1, SIZE)
            for coordinate in sorted(
                {p % SIZE if step == 1 else p // SIZE for p in cells}
            )
        ]
        rng.shuffle(candidates)
        for step, coordinate in candidates:
            wall = {
                p for p in cells if (p % SIZE if step == 1 else p // SIZE) == coordinate
            }
            if entry in wall or any(
                n in parent["tiles"] for p in wall for n in neighbors(p)
            ):
                continue
            crossings = [
                p for p in sorted(wall) if p - step in cells and p + step in cells
            ]
            rng.shuffle(crossings)
            for gate in crossings:
                previous = {p: terrain[p] for p in wall}
                for p in wall:
                    terrain[p], solid[p] = MOUNTAIN, 1
                terrain[gate] = BOULDER
                closed, parts = components(solid)
                sides = gate_zones(closed, {"tiles": [gate]})
                if (
                    len(parts) == len(groups) + 1
                    and len(sides) == 2
                    and closed[entry] in sides
                    and all(
                        len(parts[z]) >= 16
                        and any(
                            all(closed[n] == z for n in neighbors(p)) for p in parts[z]
                        )
                        for z in sides
                    )
                ):
                    inside = next(z for z in sides if z != closed[entry])
                    parent["inside"] = entry
                    gates.append(
                        dict(
                            id=f"hammer_{len(gates)+1}",
                            kind="Hammer",
                            pos=gate,
                            continent=parent["continent"],
                            bounds=parent["bounds"],
                            layout="inner pass",
                            parent=parent["id"],
                            inside=parts[inside][len(parts[inside]) // 2],
                            under_tile=0x420,
                            tiles=[gate],
                            span=[gate],
                            water=[],
                        )
                    )
                    return
                for p, tile in previous.items():
                    terrain[p], solid[p] = tile, 0
    raise ValueError("Could not fit a second gate inside a gated valley")


def shallow_islands(
    rng,
    terrain,
    solid,
    continents,
    gates,
    reserved,
    occupied,
    piers,
    lakes,
    *,
    coastal_first=False,
):
    lake_cells = {p for lake in lakes for p in lake}
    boat_lane = {p for pier in piers for p in range(pier["a"], pier["b"] + 1)}
    plan = [
        c for c in (0, 1) for _ in range(rng.choices((1, 2, 3), weights=(5, 3, 1))[0])
    ]
    for continent in plan:
        labels, groups = components(solid)
        pockets = {labels[g["inside"]] for g in gates}
        main = max(
            (
                ps
                for z, ps in enumerate(groups)
                if z not in pockets and continents[ps[0]] == continent
            ),
            key=len,
        )
        shores = [
            (p, step)
            for p in main
            for step in (1, -1, SIZE, -SIZE)
            if p + step in neighbors(p) and terrain[p + step] == WATER
        ]
        rng.shuffle(shores)
        prefer_lake = rng.choice((True, False))
        if coastal_first and not any(
            g.get("island") and g["layout"] != "lake island" for g in gates
        ):
            water_zones, _ = components([tile != WATER for tile in terrain])
            shores.sort(
                key=lambda pair: water_zones[pair[0] + pair[1]] != water_zones[0]
            )
        else:
            shores.sort(
                key=lambda pair: (pair[0] + pair[1] in lake_cells) != prefer_lake
            )
        for shore, step in shores:
            across = SIZE if abs(step) == 1 else 1
            length = rng.choice((3, 3, 5))
            span = [shore + d * step for d in range(1, length + 1)]
            radius, width = rng.randint(2, 5), rng.randint(2, 4)
            center = shore + (length + radius + 1) * step
            bend, phase = rng.uniform(-1, 1), rng.uniform(0, math.tau)
            island = {
                center + d * step + s * across
                for d in range(-radius, radius + 1)
                for s in range(-width - 1, width + 2)
                if (d / radius) ** 2 + ((s - bend * math.sin(d + phase)) / width) ** 2
                <= 1
            }
            # the near island shore starts immediately after the shallow crossing
            island = {p for p in island if p not in span}
            island.add(shore + (length + 1) * step)
            water = {p + offset for p in span for offset in (-across, across)}
            changed = island | set(span)
            footprint = changed | water
            footprint.update(n for p in list(footprint) for n in neighbors(p))
            if (
                not island
                or footprint & (reserved | occupied | boat_lane)
                or any(
                    not 1 <= p % SIZE < SIZE - 1
                    or not 1 <= p // SIZE < SIZE - 1
                    or abs(p % SIZE - shore % SIZE) > 24
                    or abs(p // SIZE - shore // SIZE) > 24
                    for p in footprint
                )
                or not all(walkable_area(p) for p in changed)
                or any(terrain[p] != WATER for p in changed | water)
                or any(continents[p] not in (-1, continent) for p in footprint)
            ):
                continue
            layout = (
                "lake island"
                if any(p in lake_cells for p in changed)
                else rng.choice(("coastal islet", "sandbar"))
            )
            previous = {p: (terrain[p], solid[p], continents[p]) for p in changed}
            for p in island:
                tile = (
                    0x424
                    if layout == "sandbar" or any(n not in island for n in neighbors(p))
                    else 0x420
                )
                terrain[p], solid[p], continents[p] = tile, 0, continent
            for p in span:
                terrain[p], solid[p], continents[p] = GATE_TILES["Boots"], 1, continent
            closed, parts = components(solid)
            zones = gate_zones(closed, {"tiles": span})
            if (
                len(parts) != len(groups) + 1
                or len(zones) != 2
                or closed[center] < 0
                or {closed[p] for p in island} != {closed[center]}
                or closed[center] == closed[shore]
            ):
                for p, values in previous.items():
                    terrain[p], solid[p], continents[p] = values
                continue
            water = crossing_water(
                span, {p for p in footprint - changed if terrain[p] == WATER}
            )
            xs, ys = [p % SIZE for p in footprint], [p // SIZE for p in footprint]
            gates.append(
                dict(
                    id=f"boots_{len(gates)+1}",
                    kind="Boots",
                    pos=span[len(span) // 2],
                    continent=continent,
                    bounds=[
                        min(xs),
                        min(ys),
                        max(xs) - min(xs) + 1,
                        max(ys) - min(ys) + 1,
                    ],
                    layout=layout,
                    inside=center,
                    under_tile=0x584,
                    tiles=span,
                    span=span,
                    water=sorted(water),
                    island=sorted(island),
                )
            )
            occupied.update(footprint)
            break
        else:
            if not any(g.get("island") and g["continent"] == continent for g in gates):
                raise ValueError(
                    f"Could not place a shallow-water island on continent {continent+1}"
                )


def boots_shortcuts(rng, terrain, solid, continents, gates, crossings):
    labels, _ = components(solid)
    candidates = crossings[:]
    rng.shuffle(candidates)
    for crossing in candidates:
        step = 1 if crossing["tile"] == 0x4B2 else SIZE
        across = SIZE if step == 1 else 1
        centers = list(crossing["water"])
        rng.shuffle(centers)
        for center in centers:
            span = [center - step, center, center + step]
            banks = [center - 2 * step, center + 2 * step]
            water = set(crossing["water"]) - set(span)
            if (
                any(p not in crossing["water"] for p in span)
                or any(
                    p + offset not in water
                    for p in span
                    for offset in (-across, across)
                )
                or any(solid[p] for p in banks)
                or labels[banks[0]] != labels[banks[1]]
            ):
                continue
            draft = dict(solid=solid, gates=[], piers=[], start=banks[0])
            detour = path(draft, banks[1], set())
            if len(detour) - 1 < 10:
                continue
            water = crossing_water(span, water)
            if len(water) < len(span) * 2 + 4:
                continue
            for p in span:
                terrain[p], solid[p] = GATE_TILES["Boots"], 1
            gates.append(
                dict(
                    id=f"boots_shortcut_{len(gates)+1}",
                    kind="Boots",
                    pos=center,
                    continent=continents[banks[0]],
                    bounds=[center % SIZE - 2, center // SIZE - 2, 5, 5],
                    layout="river shortcut",
                    shortcut=True,
                    banks=banks,
                    saved_steps=len(detour) - 5,
                    inside=banks[0],
                    under_tile=0x584,
                    tiles=span,
                    span=span,
                    water=sorted(water),
                )
            )
            return
    raise ValueError(
        "Could not place a Boots shortcut with an accessible walking detour"
    )


def connect_waterways(
    rng, terrain, solid, continents, gates, crossings, reserved, occupied, piers, lakes
):
    natural = {p for p, t in enumerate(terrain) if t == WATER and continents[p] == -1}
    lake_cells = {p for lake in lakes for p in lake if terrain[p] == WATER}
    natural.update(lake_cells)
    protected = (
        reserved
        | {p for g in gates for p in g["span"]}
        | {p for c in crossings for p in c["tiles"] + c["banks"]}
    )
    protected.update(n for p in list(protected) for n in neighbors(p))
    protected.update(
        p
        for pier in piers
        for p in (pier["a"], pier["b"], pier["a"] - 1, pier["b"] + 1)
    )
    labels, groups = components(solid)
    pockets = {labels[g["inside"]] for g in gates if not g.get("shortcut")}
    mains = {
        max(
            (
                z
                for z, ps in enumerate(groups)
                if z not in pockets and continents[ps[0]] == c
            ),
            key=lambda z: len(groups[z]),
        )
        for c in (0, 1)
    }
    result = []
    for crossing in crossings:
        seeds = {p for p in crossing["water"] if terrain[p] == WATER}
        if not seeds:
            continue
        water_labels, _ = components([int(t != WATER) for t in terrain])
        connected = {water_labels[p] for p in natural}
        isolated = {p for p in seeds if water_labels[p] not in connected}
        if isolated:
            seeds = isolated
        for attempt in range(3):
            queue, costs, previous = (
                [(0, p) for p in sorted(seeds)],
                dict.fromkeys(seeds, 0),
                dict.fromkeys(seeds, None),
            )
            heapify(queue)
            outlet = None
            salt = rng.randrange(2**31)
            while queue:
                cost, p = heappop(queue)
                if cost != costs[p]:
                    continue
                if p in natural:
                    outlet = p
                    break
                if cost > 100:
                    continue
                for n in neighbors(p):
                    if n in protected or (
                        terrain[n] != WATER
                        and (
                            (
                                n in occupied
                                and n not in crossing["footprint"]
                                and terrain[n] != MOUNTAIN
                            )
                            or (solid[n] == 0 and labels[n] not in mains)
                        )
                    ):
                        continue
                    cell = n % SIZE // 3 + (n // SIZE // 3) * 97
                    step = 0.25 if terrain[n] == WATER else 2 if not solid[n] else 3
                    step += (((cell * 1103515245 + salt) >> 16) & 255) / 510
                    new_cost = cost + step
                    if new_cost < costs.get(n, float("inf")):
                        costs[n], previous[n] = new_cost, p
                        heappush(queue, (new_cost, n))
            if outlet is None:
                continue
            channel, p = [], outlet
            while p is not None:
                channel.append(p)
                p = previous[p]
            channel.reverse()
            changed = {
                p: (terrain[p], solid[p]) for p in channel if terrain[p] != WATER
            }
            if not changed:
                result.append(
                    dict(
                        source=crossing["old_pos"],
                        tiles=channel,
                        new_tiles=[],
                        outlet=outlet,
                        outlet_kind="lake" if outlet in lake_cells else "sea",
                    )
                )
                break
            for p in changed:
                terrain[p], solid[p] = WATER, 1
            if len(components(solid)[1]) != len(groups):
                for p, (tile, blocked) in changed.items():
                    terrain[p], solid[p] = tile, blocked
                continue
            result.append(
                dict(
                    source=crossing["old_pos"],
                    tiles=channel,
                    new_tiles=sorted(changed),
                    outlet=outlet,
                    outlet_kind="lake" if outlet in lake_cells else "sea",
                )
            )
            break
    if not result:
        raise ValueError("No river could be joined to a natural lake or the sea")
    return result


def cave_templates(sites, native_areas):
    connections = {
        c["room"]: dict(c) for region in native_areas for c in region["connections"]
    }
    rooms = {r for s in sites if s["tile"] == 0x4C0 for r in s["rooms"]}
    for room in sorted(rooms):
        mouths = [s for s in sites if room in s["rooms"]]
        if len(mouths) == 2 and all(s["tile"] == 0x4C0 for s in mouths):
            connections[room] = dict(
                room=room, a=mouths[0]["old_pos"], b=mouths[1]["old_pos"]
            )
    return sorted(connections.values(), key=lambda c: c["room"])


def entrance_pools(sites, templates, dm_sites, mode):
    if mode == "vanilla":
        return []
    paired = {p for c in templates for p in (c["a"], c["b"])}
    caves = {s["old_pos"] for s in sites if s["tile"] == 0x4C0} | paired
    eligible = caves & set(dm_sites) if mode == "death_mountain" else caves
    singles = eligible - paired
    if mode == "all":
        singles.update(
            s["old_pos"]
            for s in sites
            if s["old_pos"] not in paired
            and any(r.startswith(("Town", "Palc")) for r in s["rooms"])
            and str(s["native_metadata"].get("_CutScene", "0")) in ("0", "0.0")
        )
    inactive = {
        s["old_pos"]
        for s in sites
        if s.get("entrance_shuffle_eligible") is False or s.get("expedition_island")
    }
    eligible -= inactive
    singles -= inactive
    return [sorted(eligible & paired), sorted(singles)]


def entrance_components(sites, templates, mapping):
    # all generated surface areas connect with full map items. native clearings remain separate.
    nodes = {s["old_pos"]: s["zone"] if s["native_area"] else -1 for s in sites}
    inverse = {destination: source for source, destination in mapping.items()}
    groups = {n: {n} for n in nodes.values()}
    for cave in templates:
        a, b = (nodes[inverse[cave[p]]] for p in ("a", "b"))
        combined = groups[a] | groups[b]
        for n in combined:
            groups[n] = combined
    return groups


def shuffled_entrances(
    seed, sites, templates, dm_sites, mode, extra_pools=(), *, preserve_gates=False
):
    identity = {s["old_pos"]: s["old_pos"] for s in sites}
    baseline = entrance_components(sites, templates, identity)
    pools = entrance_pools(sites, templates, dm_sites, mode) + list(extra_pools)
    by_id = {s["old_pos"]: s for s in sites}
    if preserve_gates:
        local_pools = []
        for pool in pools:
            by_zone = {}
            for pos in pool:
                by_zone.setdefault(by_id[pos]["zone"], []).append(pos)
            local_pools.extend(group for group in by_zone.values() if len(group) > 1)
        pools = local_pools
    directions = {p: entrance_direction_groups(s) for p, s in by_id.items()}

    def compatible(source, destination):
        slot, target = by_id[source], by_id[destination]
        if (
            target["native_metadata"].get("_RmName") == "_PalcF_00"
            and not slot["north_two_clear"]
        ):
            return False
        if "PalcG_00" in target["rooms"] and not slot["south_east_clear"]:
            return False
        return (
            source == destination and slot["native_area"]
        ) or entrance_approaches_fit(
            directions[destination],
            slot["approach_masks"],
            target["tile"] in (0x4B2, 0x4B3),
        )

    candidates = {
        d: [s for s in pool if compatible(s, d)] for pool in pools for d in pool
    }
    rng = random.Random(f"{seed}:entrances")
    for _ in range(512):
        mapping = identity.copy()
        for pool in pools:
            destinations = pool[:]
            rng.shuffle(destinations)
            destinations.sort(key=lambda d: len(candidates[d]))
            choices = {
                d: rng.sample(candidates[d], len(candidates[d])) for d in destinations
            }
            assigned = {}

            def assign(destination, seen):
                for source in choices[destination]:
                    if source in seen:
                        continue
                    seen.add(source)
                    if source not in assigned or assign(assigned[source], seen):
                        assigned[source] = destination
                        return True
                return False

            if not all(assign(d, set()) for d in destinations):
                raise ValueError("Not enough direction-compatible entrance positions")
            mapping.update(assigned)
        groups = entrance_components(sites, templates, mapping)
        if all(component <= groups[n] for n, component in baseline.items()):
            if not pools or any(
                mapping[p] != p for pool in pools for p in pool if len(pool) > 1
            ):
                return mapping
    if preserve_gates:
        return identity  # some isolated areas have no compatible swaps
    raise ValueError(
        "Could not shuffle compatible entrances without stranding native clearings"
    )


def alternate_pass(rng, tiles, solid, gates, protected):
    """a second mountain pass offers Hammer OR the valley's original item"""
    labels, groups = components(solid)
    nested_parents = {g["parent"] for g in gates if g.get("parent")}
    parents = [
        g
        for g in gates
        if g["kind"] != "Hammer"
        and not g.get("shortcut")
        and not g.get("island")
        and g["id"] not in nested_parents
    ]
    rng.shuffle(parents)
    for parent in parents:
        inside = labels[parent["inside"]]
        outside = set(gate_zones(labels, parent)) - {inside}
        candidates = [
            (p, step)
            for p in groups[inside]
            for step in (1, -1, SIZE, -SIZE)
            if p + step in neighbors(p) and tiles[p + step] == MOUNTAIN
        ]
        rng.shuffle(candidates)
        for start, step in candidates:
            span, p = [], start + step
            while (
                0 <= p < 65536
                and p not in protected
                and tiles[p] == MOUNTAIN
                and len(span) < 9
            ):
                if p not in neighbors(p - step):
                    break
                span.append(p)
                p += step
            if (
                not 3 <= len(span) <= 8
                or p not in neighbors(span[-1])
                or labels[p] not in outside
            ):
                continue
            if any(
                n in protected
                or (labels[n] >= 0 and labels[n] not in {inside, *outside})
                for cell in span
                for n in neighbors(cell)
            ):
                continue
            middle = span[len(span) // 2]
            previous = {p: (tiles[p], solid[p]) for p in span}
            for p in span:
                tiles[p], solid[p] = ROAD, 0
            tiles[middle], solid[middle] = BOULDER, 1
            new_labels, parts = components(solid)
            if (
                len(parts) != len(groups)
                or len(gate_zones(new_labels, {"tiles": [middle]})) != 2
            ):
                for p, values in previous.items():
                    tiles[p], solid[p] = values
                continue
            gates.append(
                dict(
                    id="hammer_alternate",
                    kind="Hammer",
                    pos=middle,
                    tiles=[middle],
                    span=[middle],
                    water=[],
                    inside=parent["inside"],
                    continent=parent["continent"],
                    bounds=parent["bounds"],
                    under_tile=0x420,
                    layout="alternate mountain pass",
                    alternative_to=parent["id"],
                )
            )
            return


def coast_signature(mask):
    xs, ys = [p % SIZE for p in mask], [p // SIZE for p in mask]
    x0, y0, w, h = min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1
    return {
        (min(31, (p % SIZE - x0) * 32 // w), min(31, (p // SIZE - y0) * 32 // h))
        for p in mask
    }


def coast_similarity(a, b):
    a, b = coast_signature(a), coast_signature(b)
    variants = [
        {(31 - x if fx else x, 31 - y if fy else y) for x, y in source}
        for source in (b, {(y, x) for x, y in b})
        for fx in (False, True)
        for fy in (False, True)
    ]
    return max(len(a & v) / len(a | v) for v in variants)


def fit_coast_profile(lobes, scale, bounds=None):
    """fit the entire generated profile, including its noise fringe, inside the map"""
    boxes = [] if bounds is None else [bounds]
    for x, y, rx, ry, power, a in lobes:
        q = power / (power - 1)
        ex = ((abs(math.cos(a)) * rx) ** q + (abs(math.sin(a)) * ry) ** q) ** (1 / q)
        ey = ((abs(math.sin(a)) * rx) ** q + (abs(math.cos(a)) * ry) ** q) ** (1 / q)
        boxes.append((x - ex, x + ex, y - ey, y + ey))
    x0, x1, y0, y1 = (
        min(b[0] for b in boxes),
        max(b[1] for b in boxes),
        min(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )
    ox, oy, w, h = (x0 + x1) / 2, (y0 + y1) / 2, x1 - x0, y1 - y0
    scale = min(scale, 226 / (w * 1.14), 226 / (h * 1.14))
    ex, ey = w * scale * 1.14 / 2, h * scale * 1.14 / 2
    cx, cy = min(max(ox, 14 + ex), 241 - ex), min(max(oy, 14 + ey), 241 - ey)
    return [
        (cx + (x - ox) * scale, cy + (y - oy) * scale, rx * scale, ry * scale, power, a)
        for x, y, rx, ry, power, a in lobes
    ], (ox, oy, cx, cy, scale)


def carve_coast_bays(seed, mask, domain, protected):
    """carve sea-connected, tapered inlets without splitting land or native clearings"""
    rng = random.Random(f"{seed}:bays")
    bays = []
    wanted = rng.choices((0, 1, 2, 3), weights=(1, 4, 3, 1))[0]
    for _ in range(wanted):
        sea, _ = components([int(p in mask) for p in range(65536)])
        land, groups = components([int(p not in mask) for p in range(65536)])
        mainland = max(range(len(groups)), key=lambda i: len(groups[i]))
        coast = [
            p
            for p in sorted(mask)
            if p not in protected
            and land[p] == mainland
            and any(sea[n] == sea[0] for n in neighbors(p))
        ]
        rng.shuffle(coast)
        if not bays:
            coast.sort(key=lambda p: not any(n not in domain for n in neighbors(p)))
        for start in coast[:24]:
            if any(
                abs(start % SIZE - b["pos"] % SIZE)
                + abs(start // SIZE - b["pos"] // SIZE)
                < 18
                for b in bays
            ):
                continue
            outside = [n for n in neighbors(start) if sea[n] == sea[0]]
            dx = start % SIZE - sum(p % SIZE for p in outside) / len(outside)
            dy = start // SIZE - sum(p // SIZE for p in outside) / len(outside)
            length = math.hypot(dx, dy)
            if not length:
                continue
            dx, dy = dx / length, dy / length
            depth = rng.randint(9, max(10, min(24, int(math.sqrt(len(mask)) * 0.2))))
            mouth, bend = rng.uniform(3, 6), rng.uniform(-3, 3)
            end = (round(start // SIZE + dy * (depth - 3))) * SIZE + round(
                start % SIZE + dx * (depth - 3)
            )
            if end not in mask or end in protected:
                continue
            cut = set()
            for step in range(-3, depth + 1):
                curve = math.sin(max(0, step) / depth * math.pi) * bend
                x, y = (
                    start % SIZE + dx * step - dy * curve,
                    start // SIZE + dy * step + dx * curve,
                )
                radius = mouth * max(0, 1 - max(0, step) / depth) ** 0.6 + 0.7
                for ny in range(
                    max(0, math.floor(y - radius)), min(SIZE, math.ceil(y + radius) + 1)
                ):
                    for nx in range(
                        max(0, math.floor(x - radius)),
                        min(SIZE, math.ceil(x + radius) + 1),
                    ):
                        p = ny * SIZE + nx
                        if (
                            p in mask
                            and (nx - x) ** 2 + (ny - y) ** 2 <= radius * radius
                        ):
                            cut.add(p)
            if len(cut) < 40 or len(cut) > len(mask) * 0.12 or cut & protected:
                continue
            remaining = mask - cut
            if len(
                components([int(p not in remaining) for p in range(65536)])[1]
            ) != len(groups):
                continue
            water, _ = components([int(p in remaining) for p in range(65536)])
            if any(water[p] != water[0] for p in cut):
                continue
            mask = remaining
            bays.append(dict(pos=start, depth=depth, tiles=len(cut)))
            break
    return mask, bays


def coast_lobes(rng, style, cx, cy, seaward):
    lobes = []
    if style == "broad":
        lobes.append(
            (
                cx,
                cy,
                rng.randint(65, 83),
                rng.randint(48, 68),
                rng.choice((2, 4)),
                rng.uniform(-1, 1),
            )
        )
    elif style == "hooked":
        radius, sweep = rng.uniform(40, 53), rng.uniform(3.5, 4.3)
        for i in range(10):
            a = seaward + (math.tau - sweep) / 2 + sweep * i / 9
            lobes.append(
                (
                    cx + radius * math.cos(a),
                    cy + radius * math.sin(a),
                    rng.uniform(29, 37),
                    rng.uniform(23, 30),
                    2,
                    a + math.pi / 2,
                )
            )
    elif style == "branching":
        lobes.append((cx, cy, 42, 48, 2, seaward))
        for direction in (seaward - 1.4, seaward + 1.4, seaward + math.pi):
            direction += rng.uniform(-0.3, 0.3)
            length = rng.uniform(53, 79)
            for i in range(1, 4):
                distance = length * i / 3
                lobes.append(
                    (
                        cx + distance * math.cos(direction),
                        cy + distance * math.sin(direction),
                        31 - i * 2,
                        30 - i * 3,
                        2,
                        direction,
                    )
                )
    return lobes


def continent_masks(seed, native_areas):
    """draw each continent's coast, with a winding sea around the fixed vanilla areas"""
    rng = random.Random(f"{seed}:coasts")
    styles = rng.choices(COAST_STYLES, k=2)
    size_rng = random.Random(f"{seed}:continent-sizes")
    if size_rng.random() < 0.65:
        scales = [size_rng.uniform(1.05, 1.24), size_rng.uniform(0.8, 0.96)]
        if size_rng.random() < 0.5:
            scales.reverse()
    else:
        scales = [size_rng.uniform(0.92, 1.08) for _ in range(2)]
    anchors = []
    for c in (0, 1):
        cells = [
            p for r in native_areas if r["continent"] == c for p, _, _ in r["cells"]
        ]
        xs, ys = [p % SIZE for p in cells], [p // SIZE for p in cells]
        anchors.append(
            (min(xs), max(xs), min(ys), max(ys))
            if cells
            else (30, 75, 145, 195) if c == 0 else (180, 225, 60, 110)
        )
    sea_rng = random.Random(f"{seed}:sea")
    sea_style = sea_rng.choice(("close", "open", "winding"))
    gap = (
        sea_rng.randint(7, 10)
        if sea_style == "close"
        else sea_rng.randint(14, 19) if sea_style == "open" else sea_rng.randint(9, 14)
    )
    for _ in range(32):
        if "elongated" in styles:
            angle = math.radians(rng.uniform(-8, 8))
        elif "continental" in styles:
            angle = math.radians(rng.uniform(-43, -25))
        else:
            angle = math.radians(rng.uniform(-61, 12))
        nx, ny = math.cos(angle), math.sin(angle)
        projected = [
            [nx * x + ny * y for x in (x0 - 10, x1 + 10) for y in (y0 - 10, y1 + 10)]
            for x0, x1, y0, y1 in anchors
        ]
        low, high = max(projected[0]) + gap + 3, min(projected[1]) - gap - 3
        if high - low > 10:
            break
    else:
        raise ValueError("Could not separate the protected continent areas")
    limit = min(17, (high - low) / 2)
    sway = sea_rng.uniform(min(4 if sea_style == "close" else 8, limit), limit)
    split, phase = sea_rng.uniform(low + sway, high - sway), sea_rng.uniform(
        0, math.tau
    )
    domains, shore_distance = [set(), set()], [{}, {}]
    for y in range(WALK_Y[0], WALK_Y[1] + 1):
        for x in range(WALK_X[0], WALK_X[1] + 1):
            along = -ny * x + nx * y
            d = (
                nx * x
                + ny * y
                - split
                - sway
                * (
                    0.75 * math.sin(along / 45 + phase)
                    + 0.25 * math.sin(along / 19 - phase)
                )
            )
            for c in (0, 1):
                width = gap * (0.85 + 0.15 * math.sin(along / 23 + phase + c * 2))
                edge = width + (d if c == 0 else -d)
                if edge < 0:
                    domains[c].add(y * SIZE + x)
                    shore_distance[c][y * SIZE + x] = edge
    masks, shapes = [], []
    for c, style in enumerate(styles):
        positions = sorted(domains[c])
        x0, x1, y0, y1 = anchors[c]
        ax, ay = (x0 + x1) / 2, (y0 + y1) / 2
        dx, dy = sum(p % SIZE for p in positions) / len(positions), sum(
            p // SIZE for p in positions
        ) / len(positions)
        cx, cy = 0.65 * dx + 0.35 * ax + rng.uniform(
            -10, 10
        ), 0.65 * dy + 0.35 * ay + rng.uniform(-10, 10)
        seaward = angle + (math.pi if c else 0)
        lobes, legacy_rows = [], {}
        if style == "elongated":
            width_scale = rng.uniform(0.8, 1.35)
            controls = [
                (rng.uniform(-20, 20), rng.uniform(22, 41) * width_scale)
                for _ in range(12)
            ]
            north, south = rng.randint(18, 52), rng.randint(200, 238)
            latitude, span = (north + south) / 2, (south - north) / 2
            for y in range(north + 1, south):
                index, fraction = divmod(y - 16, 22)
                fraction /= 22
                offset = (
                    controls[index][0] * (1 - fraction)
                    + controls[index + 1][0] * fraction
                )
                width = (
                    controls[index][1] * (1 - fraction)
                    + controls[index + 1][1] * fraction
                )
                width *= math.sqrt(max(0, 1 - ((y - latitude) / span) ** 2))
                center = (62 if c == 0 else 190) + offset
                legacy_rows[y] = (center, width)
        elif style == "continental":
            # keep the older diagonal landmass style as one of the choices
            x, y = (
                (rng.randint(98, 120), rng.randint(142, 165))
                if c == 0
                else (rng.randint(137, 158), rng.randint(88, 111))
            )
            lobes.append((x, y, rng.randint(75, 91), rng.randint(61, 78), 2, 0))
            variant = rng.choice(("broad", "hooked", "branching"))
            if variant != "broad":
                x, y = (
                    (rng.randint(40, 65), rng.randint(72, 100))
                    if c == 0
                    else (rng.randint(193, 216), rng.randint(158, 183))
                )
                lobes.append((x, y, rng.randint(32, 48), rng.randint(43, 59), 2, 0))
            if variant == "branching":
                x, y = (
                    (rng.randint(137, 160), rng.randint(194, 211))
                    if c == 0
                    else (rng.randint(94, 119), rng.randint(40, 59))
                )
                lobes.append((x, y, rng.randint(35, 49), rng.randint(26, 38), 2, 0))
        else:
            lobes = coast_lobes(rng, style, cx, cy, seaward)
        detail_rng = random.Random(f"{seed}:{c}:hybrid")
        hybrid = None
        if detail_rng.random() < 0.4:
            hybrid = detail_rng.choice(
                [s for s in ("broad", "hooked", "branching") if s != style]
            )
            direction = seaward + detail_rng.choice((-1, 1)) * detail_rng.uniform(
                1.2, 2.5
            )
            if legacy_rows:
                y = detail_rng.choice(
                    sorted(legacy_rows)[
                        len(legacy_rows) // 4 : 3 * len(legacy_rows) // 4
                    ]
                )
                x, width = legacy_rows[y]
                x += math.cos(direction) * width * 0.7
            else:
                x, y, rx, ry, _, _ = max(
                    lobes,
                    key=lambda b: b[0] * math.cos(direction)
                    + b[1] * math.sin(direction),
                )
                x, y = (
                    x + math.cos(direction) * min(rx, ry) * 0.6,
                    y + math.sin(direction) * min(rx, ry) * 0.6,
                )
            factor = detail_rng.uniform(0.55, 0.8)
            lobes.append((x, y, 23, 23, 2, 0))
            lobes.extend(
                (x + dx * factor, y + dy * factor, rx * factor, ry * factor, power, a)
                for dx, dy, rx, ry, power, a in coast_lobes(
                    detail_rng, hybrid, 0, 0, direction
                )
            )
        bounds = None
        if legacy_rows:
            bounds = (
                min(x - w for x, w in legacy_rows.values()),
                max(x + w for x, w in legacy_rows.values()),
                min(legacy_rows),
                max(legacy_rows),
            )
        lobes, transform = fit_coast_profile(lobes, scales[c], bounds)
        generated = len(lobes)
        protected = set()
        for region in native_areas:
            if region["continent"] != c:
                continue
            xs, ys = [p % SIZE for p, _, _ in region["cells"]], [
                p // SIZE for p, _, _ in region["cells"]
            ]
            protected.update(
                rect(
                    max(0, min(xs) - 8),
                    max(0, min(ys) - 8),
                    min(SIZE, max(xs) + 9) - max(0, min(xs) - 8),
                    min(SIZE, max(ys) + 9) - max(0, min(ys) - 8),
                )
            )
            lobes.append(
                (
                    (min(xs) + max(xs)) / 2,
                    (min(ys) + max(ys)) / 2,
                    (max(xs) - min(xs)) / 2 + 12,
                    (max(ys) - min(ys)) / 2 + 12,
                    3,
                    0,
                )
            )
        rotated = [
            (x, y, rx, ry, power, math.cos(a), math.sin(a))
            for x, y, rx, ry, power, a in lobes
        ]
        noise = terrain_noise(rng, positions, ((27, 0.55), (11, 0.3), (4, 0.15)))
        shore_noise = terrain_noise(
            random.Random(f"{seed}:{c}:shore"), positions, ((21, 0.55), (8, 0.45))
        )
        mask = set()
        ox, oy, tx, ty, scale = transform
        for p in positions:
            score = math.inf
            if legacy_rows:
                sy = (p // SIZE - ty) / scale + oy
                low, high = math.floor(sy), math.ceil(sy)
                if low in legacy_rows and high in legacy_rows:
                    fraction = sy - low
                    x = (
                        legacy_rows[low][0] * (1 - fraction)
                        + legacy_rows[high][0] * fraction
                    )
                    width = (
                        legacy_rows[low][1] * (1 - fraction)
                        + legacy_rows[high][1] * fraction
                    )
                    if width:
                        score = (
                            (p % SIZE - (tx + (x - ox) * scale)) / (width * scale)
                        ) ** 2
            for i, (x, y, rx, ry, power, ca, sa) in enumerate(rotated):
                value = (
                    abs(((p % SIZE - x) * ca + (p // SIZE - y) * sa) / rx) ** power
                    + abs((-(p % SIZE - x) * sa + (p // SIZE - y) * ca) / ry) ** power
                )
                value -= (noise[p] - 0.5) * (0.5 if i < generated else 0.15)
                score = min(score, value)
            # round intersections with the sea boundary instead of slicing the profile flat
            x, y = p % SIZE, p // SIZE
            border = min(x - WALK_X[0], WALK_X[1] - x, y - WALK_Y[0], WALK_Y[1] - y)
            profile, edge = (
                30 * (math.sqrt(max(0, score)) - 1),
                max(
                    shore_distance[c][p] + shore_noise[p] * 12,
                    shore_noise[p] * 6 - border,
                ),
            )
            rounded = max(profile, edge) + max(0, 10 - abs(profile - edge)) ** 2 / 40
            if score < 1 if p in protected else rounded < 0:
                mask.add(p)
        mask, bays = carve_coast_bays(f"{seed}:{c}", mask, domains[c], protected)
        masks.append(mask)
        shapes.append(
            dict(
                continent=c,
                style=style,
                hybrid=hybrid,
                scale=round(scale, 3),
                bays=bays,
                sea=dict(style=sea_style, gap=gap, sway=round(sway, 3)),
                land_tiles=len(mask),
            )
        )
    if coast_similarity(*masks) > 0.98:
        raise ValueError("Continent outlines are too similar")
    return masks, domains, shapes


def generate(
    seed,
    source_sites,
    native_areas,
    climate="classic",
    *,
    death_mountain_layout="vanilla",
    maze_island_layout="vanilla",
    entrance_shuffle="vanilla",
    travel_groups=(),
    cave_pairs=(),
    island_exclusions=None,
    bridge_pairs=(),
    one_way_bridges=(),
):
    if death_mountain_layout == "regional":
        death_mountain_layout = "scattered"
    if maze_island_layout == "regional":
        maze_island_layout = "scattered"
    if climate not in PALETTES:
        raise ValueError("Unknown procedural overworld climate")
    if (
        death_mountain_layout not in DEATH_MOUNTAIN_LAYOUTS
        or maze_island_layout not in MAZE_ISLAND_LAYOUTS
        or entrance_shuffle not in ENTRANCE_SHUFFLES
    ):
        raise ValueError("Unknown Death Mountain layout or entrance shuffle setting")
    layouts = {
        "Death Mountain": death_mountain_layout,
        "Maze Island": maze_island_layout,
    }
    dm = next(region for region in native_areas if region["name"] == "Death Mountain")
    dm_sites = dm["site_ids"]
    if death_mountain_layout != "vanilla" and not any(
        r["name"] == "Boulder Circle" for r in native_areas
    ):
        # the eight-rock puzzle uses fixed coordinates, including its surrounding mountain
        original = {p: (t, b) for p, t, b in dm["cells"]}
        cells = [
            [
                y * SIZE + x,
                *(
                    (MOUNTAIN, 1)
                    if x in (56, 68) or y in (187, 199)
                    else original[y * SIZE + x]
                ),
            ]
            for y in range(187, 200)
            for x in range(56, 69)
        ]
        native_areas = native_areas + [
            dict(
                name="Boulder Circle",
                continent=0,
                cells=cells,
                connections=[],
                room_exits={},
                site_ids=[0xC13E],
            )
        ]
    templates = cave_templates(source_sites, native_areas)
    regions = native_areas
    native_areas = [
        region
        for region in regions
        if layouts.get(region["name"], "vanilla") == "vanilla"
    ]
    fixed = {p for region in native_areas for p in region["site_ids"]}
    assignments = {}
    for region in regions:
        if layouts.get(region["name"]) != "worldwide":
            continue
        pool = sorted(set(region["site_ids"]) - fixed)
        placement_rng = random.Random(f'{seed}:{region["name"]}:continents')
        placement_rng.shuffle(pool)
        first = placement_rng.randrange(2)
        # both ends of a bridge pair share a continent, singles placed after keep the split even
        pairs = [(a, b) for a, b in bridge_pairs if a in pool and b in pool]
        paired = {p for pair in pairs for p in pair}
        counts = [0, 0]
        for unit in pairs + [(p,) for p in pool if p not in paired]:
            side = first if counts[0] == counts[1] else counts.index(min(counts))
            counts[side] += len(unit)
            assignments.update(dict.fromkeys(unit, side))
    travel_sites = {p for group in travel_groups for p in group}
    for group in travel_groups:
        # a cave with several entrances only moves if all of them can
        if all(p in assignments for p in group):
            continent = assignments[group[0]]
            assignments.update(dict.fromkeys(group, continent))
        else:
            for p in group:
                assignments.pop(p, None)
    for a, b in bridge_pairs:  # both ends share one bridge
        if (a in assignments) != (b in assignments) or assignments.get(a) != assignments.get(b):
            assignments.pop(a, None)
            assignments.pop(b, None)
    source_sites = [
        dict(s, continent=assignments.get(s["old_pos"], s["continent"]))
        for s in source_sites
    ]
    rng = random.Random(seed)
    terrain, solid = [WATER] * 65536, [1] * 65536
    continents = [-1] * 65536
    palette = PALETTES[climate]
    masks, domains, coast_shapes = continent_masks(seed, native_areas)
    for continent, mask in enumerate(masks):
        positions = sorted(mask)
        biomes = [(rng.choice(positions), rng.choice(palette)) for _ in range(24)]
        for pos in positions:
            x, y = pos % SIZE, pos // SIZE
            bx, by = x + 4 * math.sin(y / 11) + 3 * math.sin(y / 23), y + 4 * math.sin(
                x / 13
            )
            texture = min(
                biomes, key=lambda b: (b[0] % SIZE - bx) ** 2 + (b[0] // SIZE - by) ** 2
            )[1]
            if climate == "chaos":
                texture = rng.choice(palette)
            terrain[pos], solid[pos], continents[pos] = texture, 0, continent

    reserved = {cell[0] for region in native_areas for cell in region["cells"]}
    fixed_sites = {
        p: region["name"] for region in native_areas for p in region["site_ids"]
    }
    for region in native_areas:
        for p, _, _ in region["cells"]:
            terrain[p], solid[p], continents[p] = MOUNTAIN, 1, region["continent"]
    # keep mainland pieces joined around protected native footprints
    _, groups = components(solid)
    for continent in (0, 1):
        main = max((ps for ps in groups if continents[ps[0]] == continent), key=len)
        for ps in groups:
            if continents[ps[0]] == continent and ps is not main:
                start, end = ps[len(ps) // 2], main[len(main) // 2]
                distance = lambda p: abs(p % SIZE - end % SIZE) + abs(
                    p // SIZE - end // SIZE
                )
                queue, costs, previous = (
                    [(distance(start), 0, start)],
                    {start: 0},
                    {start: None},
                )
                while queue:
                    _, cost, p = heappop(queue)
                    if p == end:
                        break
                    if cost != costs[p]:
                        continue
                    for n in neighbors(p):
                        if n in reserved or n not in domains[continent]:
                            continue
                        new_cost = cost + (6 if solid[n] else 1)
                        if new_cost < costs.get(n, float("inf")):
                            costs[n], previous[n] = new_cost, p
                            heappush(queue, (new_cost + distance(n), new_cost, n))
                if end not in previous:
                    raise ValueError("Could not connect mainland around a native area")
                p = end
                while p is not None:
                    for n in [p, *neighbors(p)]:
                        if n not in reserved and n in domains[continent]:
                            if solid[n]:
                                terrain[n] = palette[0]
                            solid[n], continents[n] = 0, continent
                    p = previous[p]

    # small inland lakes are accepted only when the two landmasses stay connected
    lakes = []
    for continent in (0, 1):
        lake_centers = [p for p in sorted(masks[continent]) if not solid[p]]
        for _ in range({"wetlands": 4, "scrubland": 2}.get(climate, 3)):
            for attempt in range(100):
                center = rng.choice(lake_centers)
                x, y = center % SIZE, center // SIZE
                rx, ry = rng.randint(4, 7), rng.randint(6, 11)
                if not (rx + 2 <= x < SIZE - rx - 2 and ry + 2 <= y < SIZE - ry - 2):
                    continue
                margin = rect(x - rx - 2, y - ry - 2, rx * 2 + 5, ry * 2 + 5)
                if any(solid[p] or continents[p] != continent for p in margin):
                    continue
                basins = [(x, y, rx * 0.7, ry * 0.7)] + [
                    (
                        x + rng.uniform(-0.4, 0.4) * rx,
                        y + rng.uniform(-0.4, 0.4) * ry,
                        rx * rng.uniform(0.5, 0.85),
                        ry * rng.uniform(0.5, 0.85),
                    )
                    for _ in range(rng.randint(2, 4))
                ]
                lake = {
                    p
                    for p in margin
                    if any(
                        ((p % SIZE - bx) / bw) ** 2 + ((p // SIZE - by) / bh) ** 2 <= 1
                        for bx, by, bw, bh in basins
                    )
                }
                for p in lake:
                    solid[p] = 1
                if len(components(solid)[1]) != 2:
                    for p in lake:
                        solid[p] = 0
                    continue
                for p in lake:
                    terrain[p] = WATER
                lakes.append(sorted(lake))
                break
            else:
                raise ValueError("Could not place an inland lake")

    # carve branching valleys into irregular mountain ranges, with one gated pass
    gates, occupied = [], reserved.copy()
    gate_plan = ["Hammer", "Hammer", "Boots", "Flute"]
    rng.shuffle(gate_plan)
    for continent in (0, 1):
        gate_centers = [
            p for p in sorted(masks[continent]) if not solid[p] and p not in reserved
        ]
        for pocket in range(rng.randint(2, 3)):
            kind = (
                gate_plan[continent * 2 + pocket]
                if pocket < 2
                else rng.choice(("Hammer", "Boots", "Flute"))
            )
            for attempt in range(1000):
                w, h = rng.randint(18, 28), rng.randint(24, 36)
                center = rng.choice(gate_centers)
                x, y = center % SIZE - w // 2, center // SIZE - h // 2
                if not (2 <= x <= SIZE - w - 2 and 2 <= y <= SIZE - h - 2):
                    continue
                box, margin = rect(x, y, w, h), rect(x - 2, y - 2, w + 4, h + 4)
                cx, cy = x + w // 2, y + h // 2
                if occupied & margin or any(
                    solid[p] or continents[p] != continent
                    for p in rect(cx - 5, cy - 5, 11, 11)
                ):
                    continue
                phase = rng.uniform(0, math.tau)
                outer = set()
                for p in box:
                    dx, dy = (p % SIZE - cx) / (w / 2 - 2), (p // SIZE - cy) / (
                        h / 2 - 2
                    )
                    angle = math.atan2(dy, dx)
                    edge = (
                        1
                        + 0.12 * math.sin(angle * 3 + phase)
                        + 0.08 * math.sin(angle * 5 - phase)
                    )
                    if (
                        dx * dx + dy * dy <= edge * edge
                        and not solid[p]
                        and continents[p] == continent
                    ):
                        outer.add(p)
                center = cy * SIZE + cx
                valley_radius = rng.randint(4, 5)
                core = {p for p in outer if all(n in outer for n in neighbors(p))}
                core = {p for p in core if all(n in core for n in neighbors(p))}
                inner = {
                    p
                    for p in core
                    if (p % SIZE - cx) ** 2 + (p // SIZE - cy) ** 2 <= valley_radius**2
                }
                for branch in range(3):
                    p = center
                    direction = rng.choice((1, -1, 256, -256))
                    for step in range(rng.randint(6, 10)):
                        possible = [n for n in neighbors(p) if n in core]
                        if not possible:
                            break
                        p = (
                            p + direction
                            if p + direction in possible
                            else rng.choice(possible)
                        )
                        inner.update({p, *[n for n in neighbors(p) if n in core]})
                direction = rng.choice((1, -1, 256, -256))
                tunnel, p = [center], center
                while p in outer:
                    p += direction
                    tunnel.append(p)
                if solid[p] or continents[p] != continent:
                    continue
                possible = [
                    p
                    for p in tunnel[1:-1]
                    if p not in inner
                    and all(
                        n in outer and n not in inner
                        for n in neighbors(p)
                        if n not in tunnel
                    )
                ]
                half_width = rng.choice((1, 1, 2)) if kind != "Hammer" else 0
                if half_width:
                    candidates = set(possible)
                    possible = [
                        p
                        for p in possible
                        if all(
                            p + d * direction in candidates
                            for d in range(-half_width, half_width + 1)
                        )
                    ]
                if not possible:
                    continue
                gate = rng.choice(possible)
                span = [
                    gate + d * direction for d in range(-half_width, half_width + 1)
                ]
                blocked_tiles = span if kind == "Boots" else [gate]
                water = []
                if half_width:
                    channel = river_channel(
                        rng,
                        gate,
                        abs(direction),
                        half_width,
                        (outer - inner - set(tunnel)) | set(span),
                    )
                    water = sorted(channel - set(span))
                    across = SIZE if abs(direction) == 1 else 1
                    if len(water) < len(span) * 2 + 4 or any(
                        p + offset not in water
                        for p in span
                        for offset in (-across, across)
                    ):
                        continue
                under_tile = (
                    (0x4B2 if abs(direction) == 1 else 0x4B3)
                    if kind == "Flute"
                    else (0x584 if kind == "Boots" else 0x420)
                )
                inner.update(tunnel)
                previous = {p: terrain[p] for p in outer | inner}
                for p in outer:
                    terrain[p], solid[p] = MOUNTAIN, 1
                for p in inner:
                    terrain[p], solid[p] = previous[p], 0
                for p in water:
                    terrain[p], solid[p] = WATER, 1
                for p in span:
                    terrain[p] = under_tile
                for p in blocked_tiles:
                    terrain[p], solid[p] = GATE_TILES[kind], 1
                labels, groups = components(solid)
                pocket_zone = labels[center]
                adjacent = {
                    labels[n]
                    for p in blocked_tiles
                    for n in neighbors(p)
                    if labels[n] >= 0
                }
                # the closed gate must isolate this valley without splitting the mainland
                if (
                    len(groups) != 3 + len(gates)
                    or pocket_zone < 0
                    or len(adjacent) != 2
                    or pocket_zone not in adjacent
                    or any(p not in inner for p in groups[pocket_zone])
                    or pocket_zone in {labels[g["inside"]] for g in gates}
                ):
                    for p in previous:
                        terrain[p], solid[p] = previous[p], 0
                    continue
                occupied.update(margin)
                gates.append(
                    dict(
                        id=f"{kind.lower()}_{len(gates)+1}",
                        kind=kind,
                        pos=gate,
                        continent=continent,
                        bounds=[x, y, w, h],
                        layout=(
                            "marsh channel"
                            if kind == "Boots"
                            and sum(previous[p] in SWAMP for p in inner)
                            > len(inner) / 4
                            else "valley"
                        ),
                        inside=center,
                        under_tile=under_tile,
                        tiles=blocked_tiles,
                        span=span,
                        water=water,
                    )
                )
                break
            else:
                if pocket >= 2:
                    break  # a third large range is optional on shorter continents
                raise ValueError(
                    f"Could not place {kind}-gated area {pocket+1} on continent {continent+1}"
                )

    # both ends of a bridge route share one long bridge, so each side crosses to the other
    partner = {}
    for a, b in bridge_pairs:
        if a not in fixed_sites and b not in fixed_sites:
            partner[a], partner[b] = b, a
    first_ends = {a for a, _ in bridge_pairs if a in partner}
    crossings = []
    for source in sorted(source_sites, key=lambda s: s["old_pos"]):
        if source["tile"] not in (0x4B2, 0x4B3) or source["old_pos"] in fixed_sites:
            continue
        if source["old_pos"] in partner and source["old_pos"] not in first_ends:
            continue
        pair = partner.get(source["old_pos"])
        continent = source["continent"]
        labels, groups = components(solid)
        pocket_zones = {labels[g["inside"]] for g in gates if not g.get("shortcut")}
        main = next(
            ps
            for z, ps in enumerate(groups)
            if z not in pocket_zones and continents[ps[0]] == continent
        )
        step = 1 if source["tile"] == 0x4B2 else SIZE
        across = SIZE if step == 1 else 1
        allowed = set(main) - occupied
        for attempt in range(2000):
            center = rng.choice(main)
            half_width = rng.choice((2, 3) if pair else (0, 1, 1, 2))
            tiles = [
                center + side * step for side in range(-half_width, half_width + 1)
            ]
            banks = [center - (half_width + 1) * step, center + (half_width + 1) * step]
            if any(p not in allowed for p in tiles + banks):
                continue
            water = river_channel(rng, center, step, half_width, allowed) - set(tiles)
            footprint = water | set(tiles + banks)
            for _ in range(2):
                footprint.update(n for p in list(footprint) for n in neighbors(p))
            if (
                len(water) < max(18, len(tiles) * 4)
                or water & set(banks)
                or footprint & occupied
                or any(
                    p + offset not in water
                    for p in tiles
                    for offset in (-across, across)
                )
            ):
                continue
            previous = {p: terrain[p] for p in water | set(tiles)}
            for p in water:
                terrain[p], solid[p] = WATER, 1
            for p in tiles:
                terrain[p] = source["tile"]
            if len(components(solid)[1]) != len(groups) or (
                source["old_pos"] in one_way_bridges
                and not banks_joined(solid, tiles, banks)
            ):
                for p, tile in previous.items():
                    terrain[p], solid[p] = tile, 0
                continue
            ends = (
                {source["old_pos"]: tiles[0], pair: tiles[-1]}
                if pair
                else {source["old_pos"]: center}
            )
            for old_pos, pos in ends.items():
                crossings.append(
                    dict(
                        old_pos=old_pos,
                        pos=pos,
                        tile=source["tile"],
                        tiles=tiles,
                        banks=banks,
                        water=sorted(water),
                        footprint=sorted(footprint),
                        **({"pair": partner[old_pos]} if pair else {}),
                    )
                )
            occupied.update(footprint)
            break
        else:
            raise ValueError(f"Could not place river crossing for {source['name']}")

    # piers face each other across a straight sea route
    for attempt in range(100):
        y = rng.randint(100, 150)
        west = [
            p
            for p in range(y * SIZE, (y + 1) * SIZE)
            if continents[p] == 0 and not solid[p]
        ]
        east = [
            p
            for p in range(y * SIZE, (y + 1) * SIZE)
            if continents[p] == 1 and not solid[p]
        ]
        if not west or not east:
            continue
        a, b = max(west), min(east)
        if a in occupied or b in occupied or solid[a - 1] or solid[b + 1]:
            continue
        if any(terrain[p] != WATER for p in range(a + 1, b)):
            continue
        terrain[a], terrain[b] = 0x4AE, 0x4B0
        piers = [dict(id="raft_1", a=a, b=b, requires="Raft")]
        break
    else:
        raise ValueError("Could not place opposite boat piers")

    mountain_routes(rng, terrain, solid, continents, gates, piers, crossings, climate)
    for region in native_areas:
        for p, tile, blocked in region["cells"]:
            terrain[p], solid[p] = tile, blocked
    nested_gate(rng, terrain, solid, gates)
    shallow_islands(
        rng,
        terrain,
        solid,
        continents,
        gates,
        reserved,
        occupied,
        piers,
        lakes,
        coastal_first=island_exclusions is not None,
    )
    if island_exclusions is not None:
        from .OverworldIslands import build_islands

        build_islands(
            seed, terrain, solid, continents, gates, piers, reserved, occupied
        )
    boots_shortcuts(rng, terrain, solid, continents, gates, crossings)
    waterways = connect_waterways(
        rng,
        terrain,
        solid,
        continents,
        gates,
        crossings,
        reserved,
        occupied,
        piers,
        lakes,
    )
    alternate_pass(
        rng,
        terrain,
        solid,
        gates,
        reserved
        | {p for c in crossings for p in c["footprint"]}
        | {p for g in gates for p in [*g["span"], *g["water"]]},
    )
    # recess cave mouths into thick rock, so they don't stick out
    faces = [
        p
        for p, t in enumerate(terrain)
        if t == MOUNTAIN
        and p not in reserved
        and cave_backing(p)
        and p + SIZE not in reserved
        and not solid[p + SIZE]
        and all(terrain[n] == MOUNTAIN for n in cave_backing(p))
    ]
    rng.shuffle(faces)
    backing = set()
    for p in faces:
        if p not in backing and all(terrain[n] == MOUNTAIN for n in cave_backing(p)):
            terrain[p], solid[p] = 0x420, 0
            backing.update(cave_backing(p))
    # extend broad cliff edges by one tile when natural recesses are too scarce
    cliff_protected = reserved | {p for c in crossings for p in c["footprint"]}
    cliff_protected.update(
        p for g in gates for p in [g["inside"], *g["span"], *g["water"]]
    )
    cliff_protected.update(n for g in gates for p in g["tiles"] for n in neighbors(p))
    cliff_protected.update(p for pier in piers for p in (pier["a"], pier["b"]))
    cliff_protected.update(
        p for pier in piers[1:] for p in (pier["a"] - 1, pier["b"] + 1)
    )
    for continent in (0, 1):
        needed = 6 + sum(
            s["tile"] == 0x4C0
            and s["continent"] == continent
            and s["old_pos"] not in fixed_sites
            for s in source_sites
        )
        sockets = {
            p
            for p in range(65536)
            if not solid[p]
            and continents[p] == continent
            and p not in reserved
            and cave_backing(p)
            and all(terrain[n] == MOUNTAIN for n in cave_backing(p))
        }
        original_groups = len(components(solid)[1])
        edges = [
            p
            for p in range(SIZE + 2, 65536 - 3 * SIZE - 2)
            if 2 <= p % SIZE < SIZE - 2
            and continents[p] == continent
            and not solid[p]
            and terrain[p - SIZE] == MOUNTAIN
        ]
        rng.shuffle(edges)
        for p in edges:
            if len(sockets) >= needed:
                break
            apron = rect(p % SIZE - 2, p // SIZE, 5, 3)
            wall = set(cave_backing(p))
            if (
                (apron | wall) & cliff_protected
                or wall & sockets
                or solid[p]
                or solid[p + SIZE]
            ):
                continue
            previous = {n: (terrain[n], solid[n]) for n in wall}
            for n in wall:
                terrain[n], solid[n] = MOUNTAIN, 1
            if len(components(solid)[1]) != original_groups:
                for n, (tile, blocked) in previous.items():
                    terrain[n], solid[n] = tile, blocked
                continue
            sockets.add(p)
    labels, groups = components(solid)
    native_zones = {labels[p] for p in reserved if labels[p] >= 0}
    pocket_zones = {labels[g["inside"]] for g in gates if not g.get("shortcut")}
    mains = {
        i: next(
            z
            for z, ps in enumerate(groups)
            if continents[ps[0]] == i and z not in pocket_zones | native_zones
        )
        for i in (0, 1)
    }
    if len(piers) > 1:
        mains = {i: labels[piers[0][end]] for i, end in enumerate(("a", "b"))}
    expedition_zones = {labels[g["inside"]] for g in gates if g.get("expedition")}
    expedition_zones.update(
        labels[pier["island_dock"]] for pier in piers if "island_dock" in pier
    )

    bridge_sites = {c["old_pos"]: c for c in crossings}
    sites, used = [], reserved | {p for c in crossings for p in c["footprint"]} | {
        p for g in gates for p in g["span"] + g["water"]
    } | {n for g in gates for p in g["tiles"] for n in neighbors(p)} | {
        p for r in piers for p in (r["a"], r["b"])
    }
    used.update(p for pier in piers[1:] for p in (pier["a"] - 1, pier["b"] + 1))
    # keep native Death Mountain positions. relocate other sites with their source metadata.
    candidates = {
        zone: [p for p in ps if p not in used] for zone, ps in enumerate(groups)
    }
    for ps in candidates.values():
        rng.shuffle(ps)
    ordered = sorted(
        source_sites,
        key=lambda s: (
            s["tile"] != 0x4C0,
            s["name"] != "North Palace",
            not s.get("reward_weight", s.get("entrance_shuffle_eligible") is not False),
            s["old_pos"],
        ),
    )
    # placed sites reserve their neighbors.
    # cave cleanup invalidates the geometry cache.
    compatible = {}
    cleaned = False
    for source in ordered:
        if source["tile"] != 0x4C0 and not cleaned:
            # clear unused cave spots before placing encounters next to them
            placed = {s["pos"] for s in sites} | {s["route_pos"] for s in sites}
            land_tiles = {t for palette in PALETTES.values() for t in palette}
            for p, tile in enumerate(terrain):
                if (
                    p not in reserved
                    and p not in placed
                    and tile in land_tiles
                    and not solid[p]
                    and cave_backing(p)
                    and all(terrain[n] == MOUNTAIN for n in cave_backing(p))
                ):
                    terrain[p], solid[p] = MOUNTAIN, 1
            old_labels = labels
            labels, new_groups = components(solid)
            if len(new_groups) != len(groups):
                raise ValueError("Unused cave cleanup changed the walking areas")
            renamed = {old_labels[p]: labels[p] for p in range(65536) if labels[p] >= 0}
            groups = new_groups
            native_zones = {renamed[z] for z in native_zones}
            mains = {c: renamed[z] for c, z in mains.items()}
            expedition_zones = {renamed[z] for z in expedition_zones}
            candidates = {
                renamed[z]: [p for p in ps if not solid[p]]
                for z, ps in candidates.items()
            }
            for site in sites:
                site["zone"] = labels[site["route_pos"]]
            compatible.clear()
            cleaned = True
        if source["old_pos"] in fixed_sites:
            pos, approach = source["old_pos"], source["route_old_pos"]
            sites.append(
                dict(
                    source,
                    pos=pos,
                    route_pos=approach,
                    zone=labels[approach],
                    native_area=fixed_sites[source["old_pos"]],
                )
            )
            continue
        if source["old_pos"] in bridge_sites:
            pos = bridge_sites[source["old_pos"]]["pos"]
            sites.append(
                dict(source, pos=pos, route_pos=pos, zone=labels[pos], native_area=None)
            )
            continue
        walls = {s["pos"] for s in sites if s["tile"] not in (0x4B2, 0x4B3)}
        continent = source["continent"]
        zones = [
            z
            for z, ps in enumerate(groups)
            if continents[ps[0]] == continent and z not in native_zones
        ]
        if source["old_pos"] in travel_sites:
            zones = [mains[continent]]
        if expedition_zones and (
            source["old_pos"] in island_exclusions
            or source.get("entrance_shuffle_eligible") is False
            or not source["native_metadata"].get("_Open")
            or str(source["native_metadata"].get("_CutScene", "0")) not in ("0", "0.0")
            or not (source["tile"] == 0x4C0 or 0x420 <= source["tile"] <= 0x443)
        ):
            zones = [z for z in zones if z not in expedition_zones]
        kind = (
            "cave"
            if source["tile"] == 0x4C0
            else "water" if source["tile"] in WATER_SITES else "field"
        )
        positions = {}
        for z in zones:
            key = (kind, z)
            if key not in compatible:
                if kind == "cave":
                    compatible[key] = [
                        p for p in candidates[z] if cave_fits(p, terrain, solid)
                    ]
                elif kind == "water":
                    compatible[key] = [
                        p
                        for p in candidates[z]
                        if any(terrain[n] == WATER for n in neighbors(p))
                    ]
                else:
                    compatible[key] = [
                        p
                        for p in candidates[z]
                        if not any(solid[n] for n in neighbors(p))
                    ]
            positions[z] = compatible[key]

        def in_native_area(pos):
            # the Flute reveals Three Eye Rock Palace from exactly two tiles north
            if source["old_pos"] == 0xABAC and (
                pos < 512 or solid[pos - 256] or solid[pos - 512]
            ):
                return False
            if source["name"] == "North Palace":
                return pos // SIZE <= 120
            if source.get("area") == "Maze Island" and maze_island_layout == "vanilla":
                return pos // SIZE <= 105
            return True

        zones = [
            z
            for z in zones
            if any(
                p not in used and in_native_area(p) and not splits_area(p, solid, walls)
                for p in positions[z]
            )
        ]
        if not zones:
            raise ValueError(
                f"No terrain-compatible positions for {source['name']} ({source['tile']:04X})"
            )
        empty = [
            z
            for z in zones
            if not any(
                s["zone"] == z
                and s.get(
                    "reward_weight", s.get("entrance_shuffle_eligible") is not False
                )
                for s in sites
            )
        ]
        zone = (
            mains[0]
            if source["name"] == "North Palace"
            else (
                rng.choice(empty)
                if empty
                else rng.choices(
                    zones, weights=[5 if z == mains[continent] else 1 for z in zones]
                )[0]
            )
        )
        choices = [
            p
            for p in positions[zone]
            if p not in used and in_native_area(p) and not splits_area(p, solid, walls)
        ]
        if source["tile"] == 0x4C0:
            recessed = [
                p
                for p in choices
                if all(terrain[n] == MOUNTAIN for n in cave_backing(p))
            ]
            if recessed:
                choices = recessed
        while choices and choices[-1] in used:
            choices.pop()
        if not choices:
            raise ValueError("Not enough spaced site positions")
        # sample compatible positions, then prefer sensible landmark surroundings
        sample = choices[-48:]
        start_site = next((s for s in sites if s["name"] == "North Palace"), None)
        town = (
            source.get("native_metadata", {}).get("_RmName", "").startswith("_TownA_")
        )
        first_town = (
            town
            and continent == 0
            and not any(
                s.get("native_metadata", {}).get("_RmName", "").startswith("_TownA_")
                and s["continent"] == 0
                for s in sites
            )
        )
        if first_town and mains[0] in zones:
            zone = mains[0]
            choices = [
                p
                for p in positions[zone]
                if p not in used and in_native_area(p) and not splits_area(p, solid, walls)
            ]
            sample = choices
        entry_groups = entrance_direction_groups(source)
        if len(entry_groups) > 1:

            def fits_approaches(p):
                return entrance_approaches_fit(
                    entry_groups,
                    approach_masks(p, solid),
                    source["tile"] in (0x4B2, 0x4B3),
                ) and (
                    "PalcG_00" not in source["rooms"]
                    or has_south_east_approaches(p, labels)
                )

            sample = [p for p in sample if fits_approaches(p)]
            if not sample:
                sample = [p for p in choices if fits_approaches(p)]
            if not sample:
                raise ValueError(f"No connected approaches for {source['name']}")

        def placement_score(p):
            spacing = min(
                (
                    abs(p % SIZE - s["pos"] % SIZE) + abs(p // SIZE - s["pos"] // SIZE)
                    for s in sites
                    if s["zone"] == zone
                ),
                default=12,
            )
            score = min(spacing, 10) * 2
            if town:
                score += (
                    sum(not solid[n] and terrain[n] not in SWAMP for n in neighbors(p))
                    * 2
                )
            if 0x420 <= source["tile"] <= 0x443:
                score += (
                    sum(terrain[n] & ~3 == source["tile"] & ~3 for n in neighbors(p))
                    * 4
                )
            if source.get("native_metadata", {}).get("_RmName", "").startswith("_Palc"):
                score += (
                    sum(
                        0 <= n < 65536
                        and abs(n % SIZE - p % SIZE) <= 2
                        and terrain[n] == MOUNTAIN
                        for n in (p - 2, p + 2, p - 2 * SIZE, p + 2 * SIZE)
                    )
                    * 2
                )
            if first_town and start_site:
                score -= abs(p % SIZE - start_site["pos"] % SIZE) + abs(
                    p // SIZE - start_site["pos"] // SIZE
                )
            return score

        pos = max(sample, key=placement_score)
        candidates[zone].remove(pos)
        used.update({pos, *neighbors(pos)})
        terrain[pos] = source["tile"]
        sites.append(dict(source, pos=pos, route_pos=pos, zone=zone, native_area=None))
        if zone in expedition_zones:
            sites[-1]["expedition_island"] = True
    featured_caves = []
    if cave_pairs:
        from .ProceduralCaves import place_cave_pairs

        featured_caves = place_cave_pairs(
            cave_pairs, sites, terrain, solid, maze_island_layout
        )
    mix_protected = reserved | {
        p for s in sites for p in (s["pos"], s["route_pos"], *neighbors(s["pos"]))
    }
    mix_protected.update(p for g in gates for p in g["span"] + g.get("island", []))
    mix_biomes(seed, terrain, solid, mix_protected, climate)
    roads = biome_paths(
        rng,
        terrain,
        solid,
        reserved | {s["pos"] for s in sites},
        [s for s in sites if s.get("entrance_shuffle_eligible") is not False],
        {tile for palette in PALETTES.values() for tile in palette} | {ROAD},
    )
    walls = {s["pos"] for s in sites if s["tile"] not in (0x4B2, 0x4B3)}
    if any(
        not s["native_area"]
        and s["tile"] not in (0x4B2, 0x4B3)
        and splits_area(s["pos"], solid, walls)
        for s in sites
    ):
        raise ValueError("An entrance is the only link between two walking areas")
    graph = []
    for gate in gates:
        adjacent = gate_zones(labels, gate)
        if len(adjacent) != (1 if gate.get("shortcut") else 2):
            raise ValueError(
                "Item gate or optional shortcut has the wrong walking areas"
            )
        gate["zones"] = adjacent
        if gate.get("shortcut"):
            draft = dict(solid=solid, gates=[], piers=[], start=gate["banks"][0])
            gate["saved_steps"] = (
                len(path(draft, gate["banks"][1], set())) - len(gate["span"]) - 2
            )
        if not gate.get("shortcut"):
            graph.append(
                dict(
                    a=adjacent[0], b=adjacent[1], requires=gate["kind"], via=gate["id"]
                )
            )
    for pier in piers:
        graph.append(
            dict(
                a=labels[pier["a"]],
                b=labels[pier["b"]],
                requires="Raft",
                via=pier["id"],
            )
        )
    start = next(s["pos"] for s in sites if s["name"] == "North Palace")
    areas = []
    for name, continent, north in (
        ("Death Mountain", 0, False),
        ("Maze Island", 1, True),
    ):
        if (name == "Death Mountain" and death_mountain_layout != "vanilla") or (
            name == "Maze Island" and maze_island_layout != "vanilla"
        ):
            continue
        positions = [
            p
            for p in range(65536)
            if continents[p] == continent
            and (p // SIZE <= 105 if north else p // SIZE >= 146)
        ]
        xs, ys = [p % SIZE for p in positions], [p // SIZE for p in positions]
        areas.append(
            dict(
                name=name,
                continent=continent,
                bounds=[min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1],
            )
        )
    mapped = {s["old_pos"]: s["pos"] for s in sites}
    packet = dict(
        format="zalia-procedural-map-prototype",
        version=1,
        seed=seed,
        climate=climate,
        width=SIZE,
        height=SIZE,
        terrain=terrain,
        solid=solid,
        continents=continents,
        gates=gates,
        piers=piers,
        crossings=crossings,
        roads=roads,
        waterways=waterways,
        lakes=lakes,
        zones=labels,
        graph=graph,
        sites=sites,
        start=start,
        coast_shapes=coast_shapes,
        areas=areas,
        native_areas=[
            dict(
                name=r["name"],
                cells=r["cells"],
                zones=sorted({labels[p] for p, _, _ in r["cells"] if labels[p] >= 0}),
                room_exits=r["room_exits"],
            )
            for r in native_areas
        ],
        native_caves=[
            dict(c, a=mapped[c["a"]], b=mapped[c["b"]])
            for r in native_areas
            for c in r["connections"]
        ],
    )
    for site in sites:
        site["overworld_requires"] = requirements(packet, site["zone"])
    for site in sites:
        p = site["pos"]
        site["north_two_clear"] = (
            p >= 512 and labels[p - 256] == labels[p - 512] == site["zone"]
        )
        site["south_east_clear"] = has_south_east_approaches(p, labels)
        site["approach_masks"] = approach_masks(p, solid)
    mapping = shuffled_entrances(seed, sites, templates, dm_sites, entrance_shuffle)
    inverse = {destination: source for source, destination in mapping.items()}
    by_id = {s["old_pos"]: s for s in sites}
    for site in sites:
        site["destination_old_pos"] = mapping[site["old_pos"]]
    packet["settings"] = dict(
        death_mountain_layout=death_mountain_layout,
        maze_island_layout=maze_island_layout,
        entrance_shuffle=entrance_shuffle,
    )
    packet["death_mountain_sites"] = sorted(dm_sites)
    if featured_caves:
        packet["featured_caves"] = featured_caves
    packet["cave_templates"] = templates
    packet["native_caves"] = [
        dict(c, a=by_id[inverse[c["a"]]]["pos"], b=by_id[inverse[c["b"]]]["pos"])
        for c in templates
    ]
    validate(packet)
    return packet


def reached_zones(packet, abilities):
    reached, pending = {packet["zones"][packet["start"]]}, deque(
        [packet["zones"][packet["start"]]]
    )
    while pending:
        current = pending.popleft()
        for edge in packet["graph"]:
            if edge["requires"] not in abilities:
                continue
            target = (
                edge["b"]
                if current == edge["a"]
                else edge["a"] if current == edge["b"] else None
            )
            if target is not None and target not in reached:
                reached.add(target)
                pending.append(target)
    return reached


def requirements(packet, zone):
    results = []
    for count in range(len(ABILITIES) + 1):
        for abilities in combinations(ABILITIES, count):
            if any(set(previous) <= set(abilities) for previous in results):
                continue
            if zone in reached_zones(packet, abilities):
                results.append(list(abilities))
    return results


def path(packet, target, abilities):
    """return a physical shortest path, including raft travel between piers"""
    abilities = set(abilities)
    open_gates = {
        p for g in packet["gates"] if g["kind"] in abilities for p in g["tiles"]
    }
    boats = {
        a: b
        for pier in packet["piers"]
        for a, b in ((pier["a"], pier["b"]), (pier["b"], pier["a"]))
        if "Raft" in abilities
    }
    start = packet["start"]
    previous, pending = {start: None}, deque([start])
    while pending and target not in previous:
        pos = pending.popleft()
        adjacent = neighbors(pos)
        if pos in boats:
            adjacent = (*adjacent, boats[pos])
        for nxt in adjacent:
            if (not packet["solid"][nxt] or nxt in open_gates) and nxt not in previous:
                previous[nxt] = pos
                pending.append(nxt)
    if target not in previous:
        return []
    route = [target]
    while route[-1] != start:
        route.append(previous[route[-1]])
    return route[::-1]


def validate(packet):
    if (
        packet.get("format") != "zalia-procedural-map-prototype"
        or packet.get("version") != 1
    ):
        raise ValueError("Unknown procedural map prototype format")
    if any(
        len(packet[k]) != 65536 for k in ("terrain", "solid", "continents", "zones")
    ):
        raise ValueError("Invalid procedural map grid dimensions")
    if any(v not in (0, 1) for v in packet["solid"]):
        raise ValueError("Invalid procedural collision value")
    if packet.get("climate") not in PALETTES or any(
        v not in (-1, 0, 1) for v in packet["continents"]
    ):
        raise ValueError("Invalid procedural climate or continent")
    gate_tiles = {t for g in packet["gates"] for t in g["tiles"]}
    if any(
        (not s or p in gate_tiles) and not walkable_area(p)
        for p, s in enumerate(packet["solid"])
    ):
        raise ValueError("Walkable land lies where the camera can't follow")
    land = sum(c >= 0 for c in packet["continents"])
    if not land or not 0.45 <= sum(not s for s in packet["solid"]) / land <= 0.8:
        raise ValueError("Procedural mainlands are too open or cramped")
    settings = packet["settings"]
    if (
        set(settings) != set(DEFAULT_SETTINGS)
        or settings["death_mountain_layout"] not in DEATH_MOUNTAIN_LAYOUTS
        or settings["maze_island_layout"] not in MAZE_ISLAND_LAYOUTS
        or settings["entrance_shuffle"] not in ENTRANCE_SHUFFLES
    ):
        raise ValueError("Invalid geography or entrance shuffle settings")
    for name, setting in (
        ("Death Mountain", "death_mountain_layout"),
        ("Maze Island", "maze_island_layout"),
    ):
        protected = any(r["name"] == name for r in packet["native_areas"])
        if protected != (settings[setting] == "vanilla"):
            raise ValueError(f"{name} protection disagrees with its layout setting")
    ids = [g["id"] for g in packet["gates"]] + [p["id"] for p in packet["piers"]]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate procedural gate or pier")
    labels, groups = components(packet["solid"])
    native_zones = {z for r in packet["native_areas"] for z in r["zones"]}
    actual_native_zones = {
        labels[p]
        for p, _, _ in [cell for r in packet["native_areas"] for cell in r["cells"]]
        if labels[p] >= 0
    }
    if actual_native_zones != native_zones or any(
        packet["terrain"][p] != t or packet["solid"][p] != s
        for p, t, s in [cell for r in packet["native_areas"] for cell in r["cells"]]
    ):
        raise ValueError("Protected native terrain changed")
    raft_islands = [
        pier for pier in packet["piers"] if pier.get("expedition") == "raft"
    ]
    if labels != packet["zones"] or len(groups) != 2 + len(raft_islands) + sum(
        not g.get("shortcut") and not g.get("alternative_to") for g in packet["gates"]
    ) + len(native_zones):
        raise ValueError("Walking areas disagree with the route graph")
    opened = packet["solid"][:]
    for gate in packet["gates"]:
        p = gate["pos"]
        if (
            gate["kind"] not in GATE_TILES
            or not gate["tiles"]
            or p not in gate["tiles"]
            or any(
                not 0 <= t < 65536
                or packet["terrain"][t] != GATE_TILES[gate["kind"]]
                or not opened[t]
                for t in gate["tiles"]
            )
        ):
            raise ValueError("Invalid physical item gate")
        if gate["kind"] == "Hammer":
            if gate["tiles"] != [p] or gate["under_tile"] != 0x420:
                raise ValueError("Invalid Hammer boulder")
        else:
            span = gate["span"]
            direction = span[1] - span[0] if len(span) >= 2 else 0
            half_width = len(span) // 2
            if (
                len(span) not in (3, 5)
                or abs(direction) not in (1, SIZE)
                or span
                != [p + d * direction for d in range(-half_width, half_width + 1)]
            ):
                raise ValueError(
                    "Item crossing must span a straight, contiguous ford or bridge"
                )
            across = SIZE if abs(direction) == 1 else 1
            water = set(gate["water"])
            if (
                len(water) < len(span) * 2 + 4
                or water & set(span)
                or any(
                    t + offset not in water
                    for t in span
                    for offset in (-across, across)
                )
                or any(packet["terrain"][t] != WATER or not opened[t] for t in water)
            ):
                raise ValueError("Item crossing is missing its river water")
            under = (
                (0x4B2 if across == SIZE else 0x4B3)
                if gate["kind"] == "Flute"
                else 0x584
            )
            if gate["under_tile"] != under or gate["tiles"] != (
                span if gate["kind"] == "Boots" else [p]
            ):
                raise ValueError(
                    "River Devil or shallow-water requirement disagrees with its terrain"
                )
            if any(
                packet["terrain"][t] != under or opened[t]
                for t in span
                if t not in gate["tiles"]
            ):
                raise ValueError("River Devil needs an intact bridge")
        actual = gate_zones(labels, gate)
        if actual != gate["zones"] or len(actual) != (1 if gate.get("shortcut") else 2):
            raise ValueError("Item gate does not match its walking areas")
        if gate.get("shortcut"):
            draft = dict(
                solid=packet["solid"], gates=[], piers=[], start=gate["banks"][0]
            )
            detour = path(draft, gate["banks"][1], set())
            draft["gates"] = [gate]
            direct = path(draft, gate["banks"][1], {"Boots"})
            if (
                not detour
                or not direct
                or len(detour) - len(direct) != gate["saved_steps"]
                or gate["saved_steps"] < 6
            ):
                raise ValueError(
                    "Optional Boots crossing must shorten an already accessible walking route"
                )
        if gate.get("parent"):
            parent = next(
                (g for g in packet["gates"] if g["id"] == gate["parent"]), None
            )
            if (
                not parent
                or parent["kind"] == gate["kind"]
                or len(set(parent["zones"]) & set(gate["zones"])) != 1
            ):
                raise ValueError(
                    "Nested gate must add a different requirement inside its parent area"
                )
        if gate.get("alternative_to"):
            parent = next(
                (g for g in packet["gates"] if g["id"] == gate["alternative_to"]), None
            )
            if (
                not parent
                or parent["kind"] == gate["kind"]
                or parent["zones"] != gate["zones"]
            ):
                raise ValueError(
                    "Alternate pass must reach the same valley with a different item"
                )
        if gate.get("island") and any(
            packet["solid"][t] or packet["continents"][t] != gate["continent"]
            for t in gate["island"]
        ):
            raise ValueError(
                "Shallow-water island has blocked land or the wrong continent"
            )
        for t in gate["tiles"]:
            opened[t] = 0
    opened_labels, opened_groups = components(opened)
    if len(opened_groups) != 2 + len(raft_islands) + len(native_zones):
        raise ValueError(
            "Item gates must connect the pockets without bypassing native areas"
        )
    for ps in opened_groups:
        if len({packet["continents"][p] for p in ps}) != 1:
            raise ValueError("Continents have an unintended land connection")
    mainland_boats = {opened_labels[packet["piers"][0][end]] for end in ("a", "b")}
    for pier in packet["piers"]:
        a, b = pier["a"], pier["b"]
        if (
            pier["requires"] != "Raft"
            or not (0 <= a < b < 65536)
            or a // SIZE != b // SIZE
            or opened[a]
            or opened[b]
        ):
            raise ValueError("Boat piers must be walkable and aligned")
        if opened_labels[a] == opened_labels[b] or any(
            packet["terrain"][p] != WATER for p in range(a + 1, b)
        ):
            raise ValueError(
                "Boat crossing must pass through the sea between continents"
            )
        if (
            opened[a - 1]
            or opened[b + 1]
            or packet["terrain"][a] != 0x4AE
            or packet["terrain"][b] != 0x4B0
        ):
            raise ValueError(
                "Boat piers need their coast-facing artwork and landward approaches"
            )
        if pier in raft_islands:
            dock = pier["island_dock"]
            if (
                dock not in (a, b)
                or opened_labels[dock] in mainland_boats
                or opened_labels[a + b - dock] not in mainland_boats
            ):
                raise ValueError(
                    "Raft island needs a standalone landing and a mainland departure"
                )
    expected_graph = [
        dict(a=g["zones"][0], b=g["zones"][1], requires=g["kind"], via=g["id"])
        for g in packet["gates"]
        if not g.get("shortcut")
    ]
    expected_graph += [
        dict(a=labels[p["a"]], b=labels[p["b"]], requires="Raft", via=p["id"])
        for p in packet["piers"]
    ]
    if packet["graph"] != expected_graph:
        raise ValueError("Route requirements disagree with the physical gates or piers")
    sources = {c["old_pos"]: c for c in packet["crossings"]}
    lakes = {p for lake in packet["lakes"] for p in lake}
    for river in packet["waterways"]:
        route = river["tiles"]
        source = sources.get(river["source"])
        if (
            not source
            or not route
            or route[0] not in source["water"]
            or route[-1] != river["outlet"]
            or river["outlet_kind"] not in ("sea", "lake")
            or any(
                not 0 <= p < 65536
                or packet["terrain"][p] != WATER
                or not packet["solid"][p]
                for p in route
            )
            or any(b not in neighbors(a) for a, b in zip(route, route[1:]))
            or not set(river["new_tiles"]) <= set(route)
        ):
            raise ValueError(
                "River connection must follow continuous water from its stream to a natural outlet"
            )
        if (river["outlet_kind"] == "lake" and river["outlet"] not in lakes) or (
            river["outlet_kind"] == "sea"
            and packet["continents"][river["outlet"]] != -1
        ):
            raise ValueError("River outlet does not reach its declared lake or sea")
    positions = [s["pos"] for s in packet["sites"]]
    if len(positions) != len(set(positions)) or any(
        not 0 <= p < 65536 for p in positions
    ):
        raise ValueError("Overlapping or blocked site placement")
    protected = set(positions) | {
        p for r in packet["native_areas"] for p, _, _ in r["cells"]
    }
    if len(packet["roads"]) != len(set(packet["roads"])) or any(
        not 0 <= p < 65536
        or packet["terrain"][p] != ROAD
        or packet["solid"][p]
        or p in protected
        for p in packet["roads"]
    ):
        raise ValueError(
            "Roads must use walkable path tiles and preserve entrances and native areas"
        )
    starts = [s for s in packet["sites"] if s["name"] == "North Palace"]
    if (
        len(starts) != 1
        or starts[0]["pos"] != packet["start"]
        or starts[0]["continent"] != 0
    ):
        raise ValueError("North Palace must be the start on the West continent")
    for site in packet["sites"]:
        p, approach = site["pos"], site["route_pos"]
        if (
            not 0 <= approach < 65536
            or labels[approach] != site["zone"]
            or packet["continents"][p] != site["continent"]
        ):
            raise ValueError(f"A site was placed outside its assigned area")
        if site["native_area"]:
            if (
                p != site["old_pos"]
                or approach != site["route_old_pos"]
                or site["zone"] not in native_zones
            ):
                raise ValueError(
                    "Native entrance moved outside its original walking area"
                )
        elif packet["solid"][p] or site["zone"] in native_zones:
            raise ValueError(
                "A generated site is blocked or inside a protected native area"
            )
        elif site["tile"] == 0x4C0 and not cave_fits(
            p, packet["terrain"], packet["solid"]
        ):
            raise ValueError(
                "Cave entrance needs four mountain backing tiles and an open southern approach"
            )
        elif site["tile"] in WATER_SITES and not any(
            packet["terrain"][n] == WATER for n in neighbors(p)
        ):
            raise ValueError("Water site must border a lake, stream or coast")
        if site["overworld_requires"] != requirements(packet, site["zone"]):
            raise ValueError("Site requirements disagree with generated routes")
    dm = [s for s in packet["sites"] if s["native_area"]]
    for a in dm:
        for b in dm:
            if (a["native_zone"] == b["native_zone"]) != (a["zone"] == b["zone"]):
                raise ValueError("Native walking areas were split or merged")
    by_id = {s["old_pos"]: s for s in packet["sites"]}
    mapping = {s["old_pos"]: s["destination_old_pos"] for s in packet["sites"]}
    if set(mapping) != set(mapping.values()):
        raise ValueError(
            "Entrance destinations must form a bijection for paired return trips"
        )
    for site in packet["sites"]:
        if (
            by_id[mapping[site["old_pos"]]]["native_metadata"].get("_RmName")
            == "_PalcF_00"
        ):
            p = site["pos"]
            if p < 512 or not (
                labels[p] >= 0 and labels[p - 256] == labels[p - 512] == labels[p]
            ):
                raise ValueError(
                    "Three Eye Rock Palace needs two open northern tiles for its Flute reveal"
                )
        if "PalcG_00" in by_id[mapping[site["old_pos"]]][
            "rooms"
        ] and not has_south_east_approaches(site["pos"], labels):
            raise ValueError(
                "Great Palace needs open southern and eastern approaches in the same walking area"
            )
        if (
            not site["native_area"] or mapping[site["old_pos"]] != site["old_pos"]
        ) and not entrance_approaches_fit(
            entrance_direction_groups(by_id[mapping[site["old_pos"]]]),
            approach_masks(site["pos"], packet["solid"]),
            by_id[mapping[site["old_pos"]]]["tile"] in (0x4B2, 0x4B3),
        ):
            raise ValueError(
                f"Entrance {by_id[mapping[site['old_pos']]]['name']} at {site['pos']:04X} approach directions are blocked or disconnected around the entrance tile"
            )
    pools = entrance_pools(
        packet["sites"],
        packet["cave_templates"],
        packet["death_mountain_sites"],
        settings["entrance_shuffle"],
    )
    eligible = {p for pool in pools for p in pool}
    if any({mapping[p] for p in pool} != set(pool) for pool in pools) or any(
        mapping[p] != p for p in mapping if p not in eligible
    ):
        raise ValueError(
            "Entrance shuffle changed a destination outside its compatible pool"
        )
    baseline = entrance_components(
        packet["sites"], packet["cave_templates"], dict(zip(mapping, mapping))
    )
    shuffled = entrance_components(packet["sites"], packet["cave_templates"], mapping)
    if any(not component <= shuffled[n] for n, component in baseline.items()):
        raise ValueError("Shuffled cave connections strand native clearings")
    inverse = {destination: source for source, destination in mapping.items()}
    expected = [
        dict(c, a=by_id[inverse[c["a"]]]["pos"], b=by_id[inverse[c["b"]]]["pos"])
        for c in packet["cave_templates"]
    ]
    if packet["native_caves"] != expected:
        raise ValueError(
            "Cave connections disagree with shuffled entrance destinations"
        )
    for cave in packet["cave_templates"]:
        if any(
            p not in by_id or cave["room"] not in by_id[p]["rooms"]
            for p in (cave["a"], cave["b"])
        ):
            raise ValueError("Cave template points to the wrong native entrance")
    bridges = {c["old_pos"]: c for c in packet["crossings"]}
    for s in packet["sites"]:
        if s["tile"] not in (0x4B2, 0x4B3) or s["native_area"]:
            continue
        c = bridges.get(s["old_pos"])
        step = 1 if s["tile"] == 0x4B2 else SIZE
        across = SIZE if step == 1 else 1
        half_width = len(c["tiles"]) // 2 if c else 0
        center = c["tiles"][half_width] if c and c["tiles"] else s["pos"]
        if c and c.get("pair") is not None:
            # a bridge route's two ends sit on the first and last plank of one bridge
            positions = {t["old_pos"]: t["pos"] for t in packet["sites"]}
            ends = sorted((s["pos"], positions.get(c["pair"])), key=lambda p: (p is None, p))
            if len(c["tiles"]) not in (5, 7) or ends != [c["tiles"][0], c["tiles"][-1]]:
                raise ValueError("Bridge route ends must share one bridge")
        elif c and c["pos"] != center:
            c = None
        if (
            not c
            or len(c["tiles"]) not in (1, 3, 5, 7)
            or c["tiles"]
            != [center + d * step for d in range(-half_width, half_width + 1)]
            or c["banks"]
            != [center - (half_width + 1) * step, center + (half_width + 1) * step]
        ):
            raise ValueError("Bridge geometry disagrees with its orientation")
        if (
            not c
            or c["pos"] != s["pos"]
            or any(
                packet["terrain"][p] != s["tile"] or packet["solid"][p]
                for p in c["tiles"]
            )
        ):
            raise ValueError("Bridge site is missing its physical crossing")
        if len(c["water"]) < max(18, len(c["tiles"]) * 4) or any(
            p + offset not in c["water"]
            for p in c["tiles"]
            for offset in (-across, across)
        ):
            raise ValueError("Bridge must span a stream with water on both sides")
        shallow = {
            p for g in packet["gates"] if g["kind"] == "Boots" for p in g["tiles"]
        }
        if any(
            (packet["terrain"][p] != WATER and p not in shallow)
            or not packet["solid"][p]
            for p in c["water"]
        ) or any(packet["solid"][p] for p in c["banks"]):
            raise ValueError("Bridge needs water underneath and walkable banks")
    if reached_zones(packet, set(ABILITIES)) != set(range(len(groups))) - native_zones:
        raise ValueError("An area is unreachable with all generated-map abilities")
