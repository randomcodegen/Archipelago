"""place the optional Boots crossing on a useful loop through actual check entrances"""

from collections import defaultdict, deque

from BaseClasses import CollectionState

from . import ProceduralTerrain as terrain
from .MapMarkers import indoor_name, markers_from_entries, surface_marker_roots
from .RoomLogic import ABILITIES, port_number


def walking_distances(start, solid, limit, shortcuts=None):
    distances, previous = {start: 0}, {start: None}
    queue = deque([(start, 0)])
    while queue:
        pos, distance = queue.popleft()
        if distance != distances[pos]:
            continue
        if shortcuts:
            for target in shortcuts.get(pos, ()):
                if not solid[target] and distance < distances.get(target, limit + 1):
                    distances[target] = distance
                    queue.appendleft((target, distance))
        if distance == limit:
            continue
        for target in terrain.neighbors(pos):
            if not solid[target] and distance + 1 < distances.get(target, limit + 1):
                distances[target] = distance + 1
                previous[target] = pos
                queue.append((target, distance + 1))
    return distances, previous


def path_to(previous, target):
    result = [target]
    while previous[result[-1]] is not None:
        result.append(previous[result[-1]])
    return result[::-1]


def indoor_routes(world, regions, roots, *, include_same=False):
    """best-case indoor travel: every room rule passes and rooms cost nothing"""
    packet = world.procedural_overworld
    inverse = {room: slot for slot, room in world.room_layout.items()}
    exits = {}
    for region in regions:
        name = indoor_name(region.name)
        if name and name.startswith("Room:") and name.endswith(":out"):
            _, room, port, _, _ = name.split(":")
            position = packet["returns"].get(
                "_" + inverse.get(room, room) + port_number(port)
            )
            # only count rooms that have an exit to the overworld in this layout
            if position and any(
                edge.connected_region
                and edge.connected_region.name.split("|")[-1].startswith("Overworld:")
                for edge in region.exits
            ):
                exits[region] = int(position, 16)
    links = defaultdict(set)
    for pos, _, target in sorted(roots):
        pending, visited = [regions[target]], {regions[target]}
        while pending:
            region = pending.pop()
            if region in exits and (include_same or exits[region] != pos):
                links[pos].add(exits[region])
            for edge in region.exits:
                other = edge.connected_region
                if (
                    other
                    and other not in visited
                    and indoor_name(other.name)
                    and getattr(edge.access_rule, "expression", None) is not False
                ):
                    visited.add(other)
                    pending.append(other)
    for pier in packet["piers"]:
        links[pier["a"]].add(pier["b"])
        links[pier["b"]].add(pier["a"])
    return links


def ford_sites(waterways, tile, solid, blocked, max_half_width):
    seen = set()
    for waterway in waterways:
        water = {p for p in waterway if tile[p] == terrain.WATER and solid[p] == 1}
        for center in sorted(water):
            for step, across in ((1, terrain.SIZE), (terrain.SIZE, 1)):
                for half in range(max_half_width + 1):
                    span = [center + offset * step for offset in range(-half, half + 1)]
                    banks = [span[0] - step, span[-1] + step]
                    if (
                        not 0 <= banks[0] < banks[1] < len(solid)
                        or (
                            step == 1
                            and banks[0] // terrain.SIZE != banks[1] // terrain.SIZE
                        )
                        or not set(span) <= water
                        or blocked.intersection(span + banks)
                        or any(
                            p + offset not in water
                            for p in span
                            for offset in (-across, across)
                        )
                        or any(solid[p] for p in banks)
                    ):
                        continue
                    key = center, step
                    if key not in seen:
                        seen.add(key)
                        channel = terrain.crossing_water(span, water - set(span))
                        if len(channel) >= 2 * len(span) + 2:
                            yield span, banks, channel
                    break


def select_loop(world, catalog):
    packet = world.procedural_overworld
    quality = packet["quality"]
    original = next(gate for gate in packet["gates"] if gate.get("shortcut"))
    cells, zones = packet["cells"], packet["zones"]
    tile = [int(cells[i : i + 4], 16) for i in range(0, len(cells), 10)]
    solid = [int(cells[i + 4 : i + 6], 16) for i in range(0, len(cells), 10)]
    for pos in original["span"]:
        tile[pos] = terrain.WATER
        solid[pos] = 1
    blocked = {
        int(p, 16) for key in ("entrances", "returns") for p in packet[key].values()
    }
    features = quality["landform_anchors"]
    blocked.update(features["crossing_approaches"])
    blocked.update(p for area in features["native"] for p in area)
    blocked.update(
        p
        for gate in packet["gates"]
        if gate is not original
        for key in ("span", "tiles", "water", "banks")
        for p in gate.get(key, ())
    )
    blocked.update(
        p for pier in packet["piers"] for p in range(pier["a"], pier["b"] + 1)
    )
    optimistic = solid[:]
    for gate in packet["gates"]:
        if gate["kind"] != "Boots":
            for pos in gate["tiles"]:
                optimistic[pos] = 0

    # find reachable checks with the real room rules and every item except Boots
    state = CollectionState(world.multiworld)
    player = world.player
    state.prog_items[player].pop(ABILITIES["Boots"], None)
    for item in world.multiworld.itempool:
        if item.player == player and item.name != ABILITIES["Boots"]:
            state.collect(item, prevent_sweep=True)
    state.sweep_for_advancements(
        locations=(
            loc
            for loc in world.multiworld.get_filled_locations(player)
            if loc.item.name != ABILITIES["Boots"]
        )
    )
    regions = list(world.multiworld.get_regions(player))
    roots = surface_marker_roots(world, regions)
    entries = defaultdict(set)
    for pos, source, target in roots:
        if not solid[pos] and any(
            edge.connected_region is regions[target] and edge.can_reach(state)
            for edge in regions[source].exits
        ):
            entries[regions[target].name].add(pos)
    check_names = {
        loc.address: loc.name
        for loc in world.multiworld.get_locations(player)
        if loc.address is not None
    }
    checks = defaultdict(set)
    for address, pos in markers_from_entries(regions, entries, state)["markers"]:
        checks[pos].add(check_names[address])
    if len(checks) < 2:
        return
    links = indoor_routes(world, regions, roots)
    best = None

    def candidates():
        for name, width in (("river", 2), ("lake", 4)):
            yield from (
                (name, span, banks, channel)
                for span, banks, channel in ford_sites(
                    features[name + "s"], tile, solid, blocked, width
                )
            )
            if best is not None:
                break

    # cap the search so map generation stays fast. TODO: raise if bigger maps need longer loops
    for waterway, span, (a, b), channel in candidates():
        if zones[a] != zones[b] or not state.can_reach_region(
            f"Overworld:{zones[a]}", player
        ):
            continue
        from_a, paths_a = walking_distances(a, solid, 88)
        direct = len(span) + 1
        if b not in from_a or from_a[b] < direct + 12:
            continue
        from_b, paths_b = walking_distances(b, solid, 88)
        # the two branches should lead to distinct checks on their own banks
        near_a = [
            p
            for p in checks
            if from_a.get(p, 89) <= 24 and from_a[p] + 5 <= from_b.get(p, 89)
        ]
        near_b = [
            p
            for p in checks
            if from_b.get(p, 89) <= 24 and from_b[p] + 5 <= from_a.get(p, 89)
        ]
        pairs = [
            (p, q)
            for p in near_a
            for q in near_b
            if checks[p] - checks[q] and checks[q] - checks[p]
        ]
        if not pairs:
            continue
        # give every indoor route and the other travel items an optimistic cost
        if (
            b in walking_distances(a, optimistic, direct + 11, links)[0]
            or a in walking_distances(b, optimistic, direct + 11, links)[0]
        ):
            continue
        p, q = min(pairs, key=lambda pair: (from_a[pair[0]] + from_b[pair[1]], *pair))
        score = (min(from_a[b] - direct, 44) * 2 - from_a[p] - from_b[q], from_a[b], -a)
        if best is None or score > best[0]:
            best = (
                score,
                waterway,
                span,
                channel,
                [a, b],
                from_a[b],
                [p, q],
                [path_to(paths_a, b), path_to(paths_a, p), path_to(paths_b, q)],
            )
    if best is None:
        return

    _, waterway, span, channel, banks, detour, stops, paths = best
    center = span[len(span) // 2]
    radius = max(2, len(span) // 2)
    replacement = dict(
        original,
        pos=center,
        continent=0 if zones[banks[0]] == zones[packet["piers"][0]["a"]] else 1,
        bounds=[
            center % terrain.SIZE - radius,
            center // terrain.SIZE - radius,
            2 * radius + 1,
            2 * radius + 1,
        ],
        layout=f"{waterway} shortcut",
        banks=banks,
        inside=banks[0],
        tiles=span,
        span=span,
        water=sorted(channel),
        zones=[zones[banks[0]]],
        saved_steps=detour - len(span) - 1,
    )
    updated = [cells[i : i + 10] for i in range(0, len(cells), 10)]
    for pos in original["span"]:
        updated[pos] = f"{terrain.WATER:04X}01" + updated[pos][6:]
    for pos in span:
        updated[pos] = "058411" + updated[pos][6:]
    packet["cells"] = "".join(updated)
    # copy the gate first, the draft map still uses it
    packet["gates"] = [
        replacement if gate is original else gate for gate in packet["gates"]
    ]
    quality["gate_routes"][original["id"]]["saved_walk_steps"] = replacement[
        "saved_steps"
    ]
    names = {
        int(packet["entrances"][f"{site['old_pos']:04X}"], 16): site["name"]
        for site in catalog["sites"]
    }
    quality["shortcut_loop"] = dict(
        gate=original["id"],
        zone=replacement["zones"][0],
        position=center,
        banks=banks,
        waterway=waterway,
        detour=detour,
        crossing=len(span) + 1,
        paths=paths,
        stops=[
            dict(
                entrance=pos,
                name=names[pos],
                checks=sorted(checks[pos] - checks[other]),
            )
            for pos, other in (stops, stops[::-1])
        ],
    )
