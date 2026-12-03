"""opening routes and progression reporting for procedural seeds"""

from collections import Counter, defaultdict, deque
from itertools import combinations

from . import ProceduralTerrain as terrain
from .MapMarkers import export_map_markers, markers_from_entries, surface_marker_roots
from .ProceduralOverworld import load_catalog, screen_links, surface_returns


def opening_routes(world, state, checks):
    packet = world.procedural_overworld
    start = packet["start"]
    cells = packet["cells"]
    zone = packet["zones"][start]
    if not state.can_reach_region(f"Overworld:{zone}", world.player):
        return []
    catalog = load_catalog()
    sites = {
        int(packet["entrances"][key], 16): site
        for site in catalog["sites"]
        if (key := f"{site['old_pos']:04X}") not in packet["inactive"]
    }
    regions = list(world.multiworld.get_regions(world.player))
    entries = defaultdict(set)
    for pos, source, target in surface_marker_roots(world, regions):
        if pos == start or packet["zones"][pos] != zone:
            continue
        source_region, target_region = regions[source], regions[target]
        if any(
            edge.connected_region is target_region and edge.can_reach(state)
            for edge in source_region.exits
        ):
            entries[target_region.name].add(pos)
    local_checks = defaultdict(set)
    check_names = {loc.address: loc.name for loc in checks}
    for address, pos in markers_from_entries(regions, entries, state)["markers"]:
        if address in check_names:
            local_checks[pos].add(check_names[address])

    candidates = {}
    for pos in sorted(local_checks):
        site = sites[pos]
        name = site["native_metadata"]["_RmName"]
        kind = (
            "town"
            if name.startswith("_Town")
            else "cave" if site["tile"] == 0x4C0 else "landmark"
        )
        candidates[pos] = dict(
            name=site["name"],
            kind=kind,
            entrance=f"{pos:04X}",
            checks=sorted(local_checks[pos]),
        )
    distinct = [
        (a, b)
        for a, b in combinations(candidates, 2)
        if local_checks[a] - local_checks[b]
        and local_checks[b] - local_checks[a]
        and 8 <= walk_distance(a, b) <= 96
    ]
    solid = [int(cells[i + 4 : i + 6], 16) for i in range(0, len(cells), 10)]
    routes = trace_opening(start, solid, cells, candidates, distinct)
    if len(routes) == 2 or not distinct:
        return routes

    # use the room graph's actual starting checks to position the castle at a fork
    occupied = {
        int(pos, 16) for pos in (*packet["sites"].values(), *packet["returns"].values())
    }
    occupied.update(pier[end] for pier in packet["piers"] for end in ("a", "b"))
    occupied.update(
        p for gate in packet["gates"] for p in gate.get("span", gate["tiles"])
    )
    ground = {tile for palette in terrain.PALETTES.values() for tile in palette} | {
        terrain.ROAD
    }
    start_suffix = cells[start * 10 + 4 : start * 10 + 10]
    positions = {}
    for a, b in distinct:
        x = (a % 256 + b % 256) // 2
        y = (a // 256 + b // 256) // 2
        for dy in range(-8, 9, 2):
            for dx in range(-8, 9, 2):
                px, py = x + dx, y + dy
                if not (1 <= px < 255 and 1 <= py <= 120):
                    continue
                pos = py * 256 + px
                if (
                    pos in occupied
                    or packet["zones"][pos] != zone
                    or cells[pos * 10 + 4 : pos * 10 + 10] != start_suffix
                    or int(cells[pos * 10 : pos * 10 + 4], 16) not in ground
                    or any(solid[n] or n in occupied for n in terrain.neighbors(pos))
                ):
                    continue
                da, db = walk_distance(a, pos), walk_distance(b, pos)
                if min(da, db) < 4 or max(da, db) > 40:
                    continue
                kinds = {candidates[a]["kind"], candidates[b]["kind"]}
                rank = (
                    len(kinds),
                    kinds == {"town", "cave"},
                    -max(da, db),
                    -da - db,
                    -walk_distance(start, pos),
                )
                if pos not in positions or rank > positions[pos]:
                    positions[pos] = rank
    old_links = screen_links(world)
    for pos in sorted(positions, key=positions.get, reverse=True)[:24]:
        moved = trace_opening(pos, solid, cells, candidates, distinct)
        if len(moved) != 2:
            continue
        new_start = relocate_castle(catalog, packet, pos, solid)
        world.procedural_overworld = new_start
        if screen_links(world) == old_links:
            return moved
        world.procedural_overworld = packet
    return routes


def walk_distance(a, b):
    return abs(a % 256 - b % 256) + abs(a // 256 - b // 256)


def trace_opening(start, solid, cells, candidates, distinct):
    previous = {start: None}
    distance = {start: 0}
    pending = deque([start])
    while pending:
        pos = pending.popleft()
        if distance[pos] == 48:
            continue
        for target in terrain.neighbors(pos):
            if target not in previous and not solid[target]:
                previous[target] = pos
                distance[target] = distance[pos] + 1
                pending.append(target)

    routes = {}
    for pos, site in candidates.items():
        if pos not in distance:
            continue
        path = [pos]
        while path[-1] != start:
            path.append(previous[path[-1]])
        path.reverse()
        tiles = [int(cells[p * 10 : p * 10 + 4], 16) for p in path[1:-1]]
        routes[pos] = dict(
            site,
            path=path,
            steps=distance[pos],
            road_tiles=tiles.count(terrain.ROAD),
            swamp_tiles=sum(tile in terrain.SWAMP for tile in tiles),
            forest_tiles=sum(tile & ~3 == 0x430 for tile in tiles),
        )

    def pair_rank(pair):
        a, b = pair
        return (
            a["kind"] != b["kind"],
            {a["kind"], b["kind"]} == {"town", "cave"},
            min(len(a["checks"]), 3) + min(len(b["checks"]), 3),
            -max(a["steps"], b["steps"]),
            -a["steps"] - b["steps"],
        )

    pairs = (
        (routes[a], routes[b])
        for a, b in distinct
        if a in routes
        and b in routes
        and len(set(routes[a]["path"]) & set(routes[b]["path"])) <= 6
    )
    best = max(pairs, key=pair_rank, default=None)
    if best:
        return list(best)
    return sorted(routes.values(), key=lambda route: route["steps"])[:1]


def relocate_castle(catalog, packet, pos, solid):
    previous = f"{packet['start']:04X}"
    current = f"{pos:04X}"
    cells = packet["cells"]
    # the entire neighborhood is already in the same walking region
    sprites = [cells[i : i + 4] for i in range(0, len(cells), 10)]
    sprites[packet["start"]], sprites[pos] = sprites[pos], sprites[packet["start"]]
    changed = dict(
        packet,
        start=pos,
        cells="".join(
            tile + cells[i * 10 + 4 : i * 10 + 10] for i, tile in enumerate(sprites)
        ),
    )
    changed.pop("checksum", None)
    for key in ("sites", "entrances", "anchors"):
        changed[key] = {
            identity: current if tile == previous else tile
            for identity, tile in packet[key].items()
        }
    changed["returns"] = surface_returns(catalog, changed["entrances"], solid)
    return changed


def progression_report(world, spheres):
    packet = world.procedural_overworld
    marker_positions = defaultdict(list)
    for address, pos in export_map_markers(world)["markers"]:
        marker_positions[address].append(pos)
    # shared checks link multiple entrances into one indoor area
    parents = {pos: pos for positions in marker_positions.values() for pos in positions}

    def area(pos):
        while parents[pos] != pos:
            pos = parents[pos]
        return pos

    for positions in marker_positions.values():
        for pos in positions[1:]:
            a, b = area(positions[0]), area(pos)
            parents[max(a, b)] = min(a, b)

    areas_by_check = {
        address: area(positions[0]) for address, positions in marker_positions.items()
    }
    names = {
        int(packet["entrances"][f"{site['old_pos']:04X}"], 16): site["name"]
        for site in load_catalog()["sites"]
    }
    steps, visited = [], set()
    for number, sphere in enumerate(spheres, 1):
        local = [loc for loc in sphere if loc.player == world.player]
        received = sorted(
            f"{loc.item.name} from {world.multiworld.player_name[loc.player]}"
            for loc in sphere
            if loc.item.player == world.player and loc.item.advancement
        )
        if not local and not received:
            continue
        counts = Counter(areas_by_check.get(loc.address) for loc in local)
        unmapped = counts.pop(None, 0)
        steps.append(
            dict(
                sphere=number,
                checks=len(local),
                areas=[
                    dict(
                        name=names[pos],
                        entrance=f"{pos:04X}",
                        checks=count,
                        revisit=pos in visited,
                    )
                    for pos, count in sorted(counts.items())
                ],
                unmapped=unmapped,
                received=received,
            )
        )
        visited.update(counts)
    return steps


def write_shortcut_loop(world, spoiler, spheres, loop):
    from BaseClasses import CollectionState
    from .RoomLogic import ABILITIES

    multiworld = world.multiworld
    state = CollectionState(multiworld)
    events = [
        loc
        for loc in multiworld.get_filled_locations()
        if type(loc.address) is not int or type(loc.item.code) is not int
    ]
    region = f'Overworld:{loop["zone"]}'
    for number, sphere in enumerate([*spheres, ()], 1):
        state.sweep_for_advancements(locations=events)
        if state.has(ABILITIES["Boots"], world.player) and state.can_reach_region(
            region, world.player
        ):
            timing = (
                "available from the start"
                if number == 1
                else f"available after sphere {number - 1}"
            )
            break
        for loc in sphere:
            state.collect(loc.item, True, loc)
    else:
        timing = "outside the recorded progression spheres"
    spoiler.write(
        f'  Boots loop at {loop["position"]:04X}: {loop["detour"]} steps around the {loop["waterway"]}, '
        f'{loop["crossing"]} across the ford ({timing})\n'
    )
    for stop in loop["stops"]:
        spoiler.write(
            f'    {stop["name"]} ({stop["entrance"]:04X}): {", ".join(stop["checks"])}\n'
        )


def write_progression_spoilers(multiworld, spoiler):
    worlds = [
        w
        for w in multiworld.worlds.values()
        if w.game == "ZALiA" and hasattr(w, "procedural_overworld")
    ]
    if not worlds:
        return
    # AP yields an empty sphere before listing any unreachable leftovers
    spheres = []
    for sphere in multiworld.get_sendable_spheres():
        if not sphere:
            break
        spheres.append(sphere)
    for world in worlds:
        spoiler.write(
            f"\nZALiA overworld progression for {multiworld.player_name[world.player]}\n"
        )
        quality = world.procedural_overworld.get("quality", {})
        packet = world.procedural_overworld
        opening = quality.get("opening")
        if opening:
            spoiler.write(
                f"  Opening size {opening['target']}: {len(quality.get('early_checks', ()))} starting checks"
                f"{'' if opening['met'] else ' (closest candidate; target not met)'}\n"
            )
        for route in quality.get("opening_routes", []):
            spoiler.write(
                f"  Opening {route['kind']}: {route['name']} ({route['entrance']}), {route['steps']} steps, "
                f"{route['road_tiles']} road / {route['forest_tiles']} forest / {route['swamp_tiles']} swamp\n"
            )
            spoiler.write(f"    Available checks: {', '.join(route['checks'])}\n")
        if "shortcut_loop" in quality:
            write_shortcut_loop(world, spoiler, spheres, quality["shortcut_loop"])
        for pair in quality.get("cave_pairs", ()):
            a, b = pair["mouths"]
            spoiler.write(
                f"  {pair['kind']} at {a:04X} and {b:04X}, at least {pair['walk_steps']} surface steps with gates closed\n"
            )
        for pier in packet["piers"][1:]:
            a, b = pier["a"], pier["b"]
            checks = (
                quality.get("gate_routes", {}).get(pier["id"], {}).get("checks", ())
            )
            spoiler.write(
                f'  Raft island at {pier["island_dock"]:04X}, round trip from {a+b-pier["island_dock"]:04X}\n'
            )
            if checks:
                spoiler.write(f"    Island checks: {', '.join(checks)}\n")
        shoals = [
            f'{gate["inside"]:04X}'
            for gate in packet["gates"]
            if gate.get("expedition") == "boots"
        ]
        if shoals:
            spoiler.write(f"  Boots archipelago: {', '.join(shoals)}\n")
        fork = quality.get("trail_fork")
        if fork:
            road, trail = fork["paths"]
            spoiler.write(
                f'  Travel fork at {fork["encounter"]:04X}: {len(road)-1} steps by road with a {fork["name"]} encounter, '
                f'{len(trail)-1} steps by the woodland trail past {fork["stop"]:04X}\n'
            )
            spoiler.write(f"    Trail checks: {', '.join(fork['checks'])}\n")
        for entry in quality.get("return_passes", ()):
            spoiler.write(
                f"  Hammer return pass at {entry['position']:04X}: {entry['length']} tiles, "
                f"{entry['entrances']} entrances up to {entry['saved_steps']} steps closer to North Palace or a town\n"
            )
        if "hard_encounter_tiles" in quality:
            spoiler.write(
                f"  Encounter scaling: {quality['hard_encounter_tiles']} gated West tiles use East encounters\n"
            )
        for step in progression_report(world, spheres):
            spoiler.write(
                f"  Sphere {step['sphere']}: {step['checks']} new checks in {len(step['areas'])} areas"
                f" ({step['unmapped']} without a surface entrance)\n"
            )
            for site in step["areas"]:
                status = "revisit" if site["revisit"] else "first checks here"
                spoiler.write(
                    f"    {site['name']} ({site['entrance']}): {site['checks']} checks, {status}\n"
                )
            if step["received"]:
                spoiler.write(
                    f"    Progression received: {', '.join(step['received'])}\n"
                )
