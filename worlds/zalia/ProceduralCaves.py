"""place authored two-mouth cave routes on recognisable terrain"""

from collections import defaultdict, deque
from itertools import combinations

from .ProceduralTerrain import (
    MOUNTAIN,
    SIZE,
    WATER,
    approach_masks,
    components,
    neighbors,
)


def walking_distances(start, solid, limit):
    distances = {start: 0}
    queue = deque([start])
    while queue:
        pos = queue.popleft()
        steps = distances[pos] + 1
        if steps <= limit:
            for target in neighbors(pos):
                if not solid[target] and target not in distances:
                    distances[target] = steps
                    queue.append(target)
    return distances


def place_cave_pairs(pairs, sites, tiles, solid, maze_island_layout):
    eligible = {
        s["old_pos"]: s
        for s in sites
        if s["tile"] == 0x4C0
        and not s["native_area"]
        and s.get("entrance_shuffle_eligible") is not False
        and s["native_metadata"].get("_Open", 1)
        and not (s["area"] == "Maze Island" and maze_island_layout == "vanilla")
    }
    pairs = [
        (a, b)
        for a, b in pairs
        if a in eligible
        and b in eligible
        and eligible[a]["zone"] == eligible[b]["zone"]
    ]
    if not pairs:
        return []

    rocky, _ = components([tile != MOUNTAIN for tile in tiles])
    water, bodies = components([tile != WATER for tile in tiles])
    sea = set(bodies[water[0]])
    shoreline = {n for pos in sea for n in neighbors(pos) if n not in sea}
    coastal = shoreline.copy()
    for _ in range(6):
        shoreline = {
            n
            for pos in shoreline
            for n in neighbors(pos)
            if n not in coastal and n not in sea
        }
        coastal.update(shoreline)
    placed = {identity: s["pos"] for identity, s in eligible.items()}
    owners = {pos: identity for identity, pos in placed.items()}
    shape = {
        p: (eligible[i]["zone"], tuple(sorted(approach_masks(p, solid))))
        for p, i in owners.items()
    }
    groups = defaultdict(list)
    for p in owners:
        groups[shape[p][0]].append(p)
    options = defaultdict(list)
    for zone, positions in groups.items():
        for a, b in combinations(sorted(positions), 2):
            ax, ay, bx, by = a % SIZE, a // SIZE, b % SIZE, b // SIZE
            direct = abs(ax - bx) + abs(ay - by)
            if not 6 <= direct <= 34:
                continue
            length = max(abs(ax - bx), abs(ay - by))
            line = [
                round(ay + (by - ay) * i / length) * SIZE
                + round(ax + (bx - ax) * i / length)
                for i in range(1, length)
            ]
            water_tiles = sum(p in sea for p in line)
            rock_tiles = sum(tiles[p] == MOUNTAIN for p in line)
            if a in coastal and b in coastal and water_tiles >= 3:
                kind, obstacle = "Coastal tunnel", water_tiles
            elif rocky[a - SIZE] == rocky[b - SIZE] >= 0 and rock_tiles >= 4:
                kind, obstacle = "Ridge crossing", rock_tiles
            else:
                continue
            options[zone].append((kind, a, b, direct, obstacle, line))

    distances, featured, used = {}, [], set()
    pair_ids = {identity for pair in pairs for identity in pair}
    for left, right in pairs:
        original_left, original_right = placed[left], placed[right]
        zone = shape[original_left][0]
        other_mouths = pair_ids - {left, right}
        best = None
        for kind, a, b, direct, obstacle, line in options[zone]:
            if (
                a in used
                or b in used
                or owners[a] in other_mouths
                or owners[b] in other_mouths
            ):
                continue
            if shape[a] != shape[original_left] or shape[b] != shape[original_right]:
                a, b = b, a
                if (
                    shape[a] != shape[original_left]
                    or shape[b] != shape[original_right]
                ):
                    continue
            if a not in distances:
                distances[a] = walking_distances(a, solid, 104)
            detour = distances[a].get(b)
            if detour is None or detour < direct + 6:
                continue
            rank = (
                not any(pair["kind"] == kind for pair in featured),
                min(detour - direct, 45),
                obstacle,
                -direct,
                -a,
                -b,
            )
            if best is None or rank > best[0]:
                best = rank, kind, a, b, detour, line
        if best is None:
            continue
        _, kind, a, b, detour, line = best
        for identity, target in ((left, a), (right, b)):
            origin, other = placed[identity], owners[target]
            placed[identity], placed[other] = target, origin
            owners[target], owners[origin] = identity, other
        used.update((a, b))
        featured.append(
            dict(
                kind=kind,
                identities=[left, right],
                mouths=[a, b],
                walk_steps=detour,
                terrain_line=line,
            )
        )

    for identity, pos in placed.items():
        eligible[identity].update(pos=pos, route_pos=pos)
    return featured
