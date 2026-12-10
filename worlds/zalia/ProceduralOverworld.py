"""builds the procedural overworld and its entrance connections"""

import hashlib
import json
import pkgutil
import re
import copy
from collections import Counter, deque
from heapq import heappush, heappop

from . import ProceduralTerrain as terrain


def serialize(packet):
    """slot data packet: exact terrain, minus debug info and region labels that can be recomputed"""
    wire = {
        k: v
        for k, v in packet.items()
        if k not in ("cells", "zones", "quality", "checksum", "coast_shapes")
    }
    wire["version"] = 3
    palette, indices, runs = [], {}, []
    previous, count = None, 0
    cells = packet["cells"]
    for offset in range(0, len(cells), 10):
        cell = cells[offset : offset + 10]
        if cell not in indices:
            indices[cell] = len(palette)
            palette.append(cell)
        index = indices[cell]
        if index != previous or count == 65535:
            if count:
                runs.append(f"{count:04X}{previous:02X}")
            previous, count = index, 0
        count += 1
    if count:
        runs.append(f"{count:04X}{previous:02X}")
    if len(palette) > 256:
        raise ValueError("Procedural terrain palette exceeds protocol capacity.")
    wire.update(cell_palette=palette, cell_runs="".join(runs))
    wire["checksum"] = hashlib.sha256(
        json.dumps(wire, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return json.dumps(wire, sort_keys=True, separators=(",", ":"))


def deserialize(catalog, wire):
    if not isinstance(wire, dict):
        raise ValueError("Procedural overworld must be a map.")
    if not isinstance(wire.get("checksum"), str):
        raise ValueError("Procedural overworld is missing its saved checksum.")
    if wire.get("version") != 3:
        validate(catalog, wire)
        return wire
    checksum = hashlib.sha256(
        json.dumps(
            {k: v for k, v in wire.items() if k != "checksum"},
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    if wire.get("checksum") != checksum:
        raise ValueError("Procedural transport checksum differs.")
    palette, runs = wire.get("cell_palette"), wire.get("cell_runs")
    if (
        not isinstance(palette, list)
        or not 1 <= len(palette) <= 256
        or any(
            not isinstance(v, str) or re.fullmatch("[0-9A-F]{10}", v) is None
            for v in palette
        )
        or not isinstance(runs, str)
        or not runs
        or len(runs) % 6
        or len(runs) > 65536 * 6
        or re.fullmatch("[0-9A-F]+", runs) is None
        or any(k in wire for k in ("cells", "zones", "quality"))
    ):
        raise ValueError("Invalid compact procedural terrain.")
    cells, total = [], 0
    for offset in range(0, len(runs), 6):
        count, index = int(runs[offset : offset + 4], 16), int(
            runs[offset + 4 : offset + 6], 16
        )
        if not count or total + count > 65536 or index >= len(palette):
            raise ValueError("Invalid procedural terrain run.")
        total += count
        cells.append(palette[index] * count)
    if total != 65536:
        raise ValueError("Procedural terrain runs do not fill the map.")
    packet = {
        k: v
        for k, v in wire.items()
        if k not in ("cell_palette", "cell_runs", "checksum")
    }
    packet.update(version=2, cells="".join(cells))
    packet["zones"] = terrain.components(
        [int(packet["cells"][i + 4 : i + 6], 16) for i in range(0, 655360, 10)]
    )[0]
    validate(catalog, packet)
    return packet


def load_catalog():
    return json.loads(pkgutil.get_data(__package__, "data/procedural_overworld.json"))


def placement_pools(sites, settings, inactive):
    """the ordinary placement toggles never mix towns with caves or palaces"""
    if settings["entrance_shuffle"] == "all":
        return []
    active = [s for s in sites if f'{s["old_pos"]:04X}' not in inactive]
    pools = []
    if settings.get("randomize_town_locations", False):
        # Bulblin remains fixed, matching the existing town-placement option
        pools.append(
            sorted(
                s["old_pos"]
                for s in active
                if s["native_metadata"]["_RmName"].startswith("_TownA_")
            )
        )
    if settings.get("randomize_dungeon_locations", False):
        # Dragmire Tower remains fixed, the option covers the seven main palaces.
        pools.append(
            sorted(
                s["old_pos"]
                for s in active
                if s["native_metadata"]["_RmName"][1:6]
                in ("PalcA", "PalcB", "PalcC", "PalcD", "PalcE", "PalcF", "PalcG")
            )
        )
    return pools


def connected_rooms(catalog, rooms, quest):
    """group rooms that connect indoors, so their entrances get placed together"""
    adjacency = {
        rid: set()
        for rid, r in rooms.items()
        if f"{quest:02X}" in r.get("quests", "0102")
    }
    for rid in adjacency:
        for port in rooms[rid]["exits"]:
            target = port.get("room")
            if not port.get("outside") and target in adjacency:
                adjacency[rid].add(target)
                adjacency[target].add(rid)
    for port, (target, _) in catalog["dynamic_connections"].items():
        rid = port.split(":")[0]
        if rid in adjacency and target in adjacency:
            adjacency[rid].add(target)
            adjacency[target].add(rid)
    pending_rooms = set(adjacency)
    while pending_rooms:
        seen, pending = set(), [min(pending_rooms)]
        while pending:
            rid = pending.pop()
            if rid not in seen:
                seen.add(rid)
                pending.extend(sorted(adjacency[rid] - seen))
        pending_rooms -= seen
        yield seen


def bridge_kinds(sources, rooms, components):
    """A lone bridge only works both ways if each side spawns at the room end that
    exits to the far bank. Two bridge ends of one indoor route form one long bridge.
    Returns (pairs ordered west/north end first, one-way lone bridges)."""
    bridges = [s for s in sources if s["tile"] in (0x4B2, 0x4B3)]
    pairs = []
    for connected in components:
        ends = [s for s in bridges if connected.intersection(s["rooms"])]
        if len(ends) == 2 and ends[0]["tile"] == ends[1]["tile"]:
            horizontal = ends[0]["tile"] == 0x4B2
            ends.sort(key=lambda s: s["old_pos"] % 256 if horizontal else s["old_pos"] // 256)
            pairs.append(tuple(s["old_pos"] for s in ends))
    paired = {p for pair in pairs for p in pair}

    def exits_outside(target):
        rid, code = target[1:-2], target[-2:]
        port = "MRL?D???U"[int(code[0], 16)] + str(int(code[1], 16))
        return any(e["id"] == port and e.get("outside") for e in rooms.get(rid, {}).get("exits", ()))

    one_way = set()
    for s in bridges:
        if s["old_pos"] in paired:
            continue
        forward, back = (1, 2) if s["tile"] == 0x4B2 else (4, 8)
        ends = [s["native_metadata"].get(f"{d:02X}_Exit") for d in (forward, back)]
        if not all(ends) or ends[0] == ends[1] or not all(map(exits_outside, ends)):
            one_way.add(s["old_pos"])
    return pairs, one_way


def reward_weights(catalog, components, check_rooms):
    """rough placement score. the room rules still check the final map."""
    weights = {}
    for rooms in components:
        count = sum(check_rooms.get(rid, 0) for rid in rooms)
        weights.update(dict.fromkeys(rooms, count))
    return {
        s["old_pos"]: max((weights.get(rid, 0) for rid in s["rooms"]), default=0)
        for s in catalog["sites"]
    }


def quality_metrics(model, opening=1):
    """score a map by its checks, walking distances and empty space"""
    solid = model["solid"]

    def distances(abilities):
        opened = {
            p for g in model["gates"] if g["kind"] in abilities for p in g["tiles"]
        }
        boats = {
            a: b
            for pier in model["piers"]
            for a, b in ((pier["a"], pier["b"]), (pier["b"], pier["a"]))
            if "Raft" in abilities
        }
        result, pending = {model["start"]: 0}, deque([model["start"]])
        while pending:
            p = pending.popleft()
            adjacent = terrain.neighbors(p) + ((boats[p],) if p in boats else ())
            for n in adjacent:
                if n not in result and (
                    not solid[n]
                    or n in opened
                    or ("Boots" in abilities and solid[n] in (0x11, 0x12))
                ):
                    result[n] = result[p] + 1
                    pending.append(n)
        return result

    full, early = distances(set(terrain.ABILITIES)), distances(set())
    by_id = {s["old_pos"]: s for s in model["sites"]}
    useful = [
        s
        for s in model["sites"]
        if by_id[s["destination_old_pos"]].get("reward_weight", 0)
    ]
    if not useful:
        raise ValueError("Procedural map has no active check entrances")
    travel = [full[s["route_pos"]] for s in useful if s["route_pos"] in full]
    nearby = sum(
        s["route_pos"] in early and early[s["route_pos"]] <= 40 for s in useful
    )
    spacing = [
        min(
            (
                abs(s["pos"] % 256 - t["pos"] % 256)
                + abs(s["pos"] // 256 - t["pos"] // 256)
                for t in useful
                if t is not s and t["zone"] == s["zone"]
            ),
            default=12,
        )
        for s in useful
    ]
    dead_ends = [
        p
        for p in full
        if not solid[p] and sum(not solid[n] for n in terrain.neighbors(p)) == 1
    ]
    empty_ends = sum(
        not any(
            abs(p % 256 - s["pos"] % 256) + abs(p // 256 - s["pos"] // 256) <= 8
            for s in useful
        )
        for p in dead_ends
    )
    gate_rewards = {}
    for gate in model["gates"]:
        if gate.get("shortcut") or gate.get("entrance"):
            continue
        zone = model["zones"][gate["inside"]]
        count = sum(s["zone"] == zone for s in useful)
        gate_rewards[gate["id"]] = count
        if not count:
            raise ValueError(
                f"Generated gate {gate['id']} encloses no active checks or check-bearing connections"
            )
    for pier in model["piers"][1:]:
        zone = model["zones"][pier["island_dock"]]
        if not any(s["zone"] == zone for s in useful):
            raise ValueError("Generated Raft island has no active check")
    mean = sum(travel) / max(1, len(travel))
    crowding = sum(max(0, 6 - d) for d in spacing)
    # opening size: tight rewards two nearby entrances and penalizes extras. wide rewards up to ten.
    reward = (
        min(nearby, 2) * 15 - max(0, nearby - 3) * 12
        if opening == 0
        else min(nearby, 10) * 15 if opening == 2 else min(nearby, 6) * 15
    )
    score = round(reward - mean * 0.12 - crowding * 0.5 - empty_ends * 0.25, 3)
    return dict(
        score=score,
        nearby_check_entrances=nearby,
        mean_walk_steps=round(mean, 2),
        crowded_entrances=crowding,
        empty_dead_ends=empty_ends,
        gate_check_entrances=gate_rewards,
    )


def generate(catalog, seed, options, check_rooms=None):
    climate = ("classic", "chaos", "wetlands", "scrubland")[
        options.overworld_climate.value
    ]
    native = catalog["native_areas"][:]
    quest = options.starting_quest.value
    rooms = json.loads(pkgutil.get_data(__package__, "data/room_logic.json"))["rooms"]
    sources = copy.deepcopy(catalog["sites"])
    inactive = []
    for site in sources:
        targets = [
            value[1:-2]
            for key, value in site["native_metadata"].items()
            if key.endswith("_Exit") and isinstance(value, str)
        ]
        if targets and not any(
            rid in rooms and f"{quest:02X}" in rooms[rid].get("quests", "0102")
            for rid in targets
        ):
            site["entrance_shuffle_eligible"] = False
            inactive.append(f'{site["old_pos"]:04X}')
    mode = terrain.ENTRANCE_SHUFFLES[options.entrance_shuffle.value]
    preserve_gates = bool(options.entrance_shuffle_preserve_gates.value)
    shuffle_caves = (
        options.room_shuffle_type.value
        and options.room_shuffle_percent.value
        and options.room_shuffle_areas.value & {"caves", "death_mountain", "maze_island"}
    )
    pair_caves = mode == "vanilla" and not shuffle_caves
    island_exclusions = set()
    components = list(connected_rooms(catalog, rooms, quest))
    if check_rooms is not None:
        weights = reward_weights(catalog, components, check_rooms)
        for site in sources:
            site["reward_weight"] = (
                weights[site["old_pos"]]
                if f'{site["old_pos"]:04X}' not in inactive
                else 0
            )
    travel_groups = []
    cave_pairs = []
    for connected in components:
        mouths = [s for s in sources if connected.intersection(s["rooms"])]
        if preserve_gates and len(mouths) > 1:
            travel_groups.append([s["old_pos"] for s in mouths])
        if len(mouths) > 1:
            island_exclusions.update(s["old_pos"] for s in mouths)
        if pair_caves and len(mouths) == 2 and all(s["tile"] == 0x4C0 for s in mouths):
            cave_pairs.append(tuple(sorted(s["old_pos"] for s in mouths)))
    counts = Counter(identity for pair in cave_pairs for identity in pair)
    cave_pairs = sorted(
        pair for pair in cave_pairs if all(counts[identity] == 1 for identity in pair)
    )
    bridge_pairs, one_way_bridges = bridge_kinds(sources, rooms, components)
    model = terrain.generate(
        seed,
        sources,
        native,
        climate,
        death_mountain_layout=terrain.DEATH_MOUNTAIN_LAYOUTS[
            options.death_mountain_layout.value
        ],
        maze_island_layout=terrain.MAZE_ISLAND_LAYOUTS[
            options.maze_island_layout.value
        ],
        entrance_shuffle="vanilla" if preserve_gates else mode,
        travel_groups=travel_groups,
        cave_pairs=cave_pairs,
        island_exclusions=island_exclusions,
        bridge_pairs=bridge_pairs,
        one_way_bridges=one_way_bridges,
    )
    settings = dict(
        model["settings"],
        entrance_shuffle=mode,
        randomize_town_locations=bool(options.randomize_town_locations.value),
        randomize_dungeon_locations=bool(options.randomize_dungeon_locations.value),
    )
    extra = placement_pools(sources, settings, inactive)
    if extra and not preserve_gates:
        mapping = terrain.shuffled_entrances(
            seed,
            model["sites"],
            model["cave_templates"],
            model["death_mountain_sites"],
            settings["entrance_shuffle"],
            extra,
        )
        for site in model["sites"]:
            site["destination_old_pos"] = mapping[site["old_pos"]]
    native_tags = ({3} if options.maze_island_layout.value == 0 else set()) | (
        {1} if options.death_mountain_layout.value == 0 else set()
    )
    native_boots = {
        p for p, _, _ in catalog["boots"] if catalog["area"][p] & 255 in native_tags
    }
    for p in native_boots:
        model["solid"][p], model["terrain"][p] = 0x11, 0x584
    for site in model["sites"]:
        if 0x460 <= site["tile"] <= 0x467:
            p = site["pos"]
            model["solid"][p] = 1
            site["route_pos"] = next(
                n for n in terrain.neighbors(p) if not model["solid"][n]
            )
            model["gates"].append(
                dict(
                    id=f"entrance_boulder_{p}",
                    kind="Hammer",
                    pos=p,
                    tiles=[p],
                    entrance=True,
                    under_tile=site["native_metadata"].get(
                        "_TSRC_Under_Boulder", terrain.ROAD
                    ),
                )
            )
    attach_native_approaches(model, catalog, native_boots)
    if preserve_gates:
        settings["entrance_shuffle_preserve_gates"] = True
        solid, labels = model["solid"], model["zones"]
        for site in model["sites"]:
            p, zone = site["pos"], site["zone"]
            site["approach_masks"] = terrain.approach_masks(p, solid)
            site["north_two_clear"] = (
                p >= 512 and labels[p - 256] == labels[p - 512] == zone
            )
            site["south_east_clear"] = terrain.has_south_east_approaches(p, labels)
        mapping = terrain.shuffled_entrances(
            seed,
            model["sites"],
            model["cave_templates"],
            model["death_mountain_sites"],
            mode,
            extra,
            preserve_gates=True,
        )
        for site in model["sites"]:
            site["destination_old_pos"] = mapping[site["old_pos"]]
    sites = {s["old_pos"]: s for s in model["sites"]}
    # destination -> where its entrance now sits on the map
    placements = {s["destination_old_pos"]: s["pos"] for s in sites.values()}
    for identity, pos in placements.items():
        model["terrain"][pos] = sites[identity]["tile"]
    # entrances unused in this quest stay in the mapping but get no icon
    land = {tile for palette in terrain.PALETTES.values() for tile in palette} | {
        terrain.ROAD
    }
    for identity in inactive:
        p = placements[int(identity, 16)]
        nearby = [
            model["terrain"][n]
            for n in terrain.neighbors(p)
            if model["terrain"][n] in land
        ]
        model["terrain"][p] = (
            Counter(nearby).most_common(1)[0][0]
            if nearby
            else (terrain.MOUNTAIN if model["solid"][p] else 0x420)
        )
    area = [0x100 if c == 0 else 0x102 for c in model["continents"]]
    for region in model["native_areas"]:
        for p, _, _ in region["cells"]:
            area[p] = catalog["area"][p]
    collision = model["solid"][:]
    for gate in model["gates"]:
        if gate["kind"] == "Boots":
            for p in gate["tiles"]:
                collision[p] = 0x11
    returns = surface_returns(
        catalog,
        {f"{old:04X}": f"{pos:04X}" for old, pos in placements.items()},
        collision,
    )
    anchors = {}
    for room, pos in catalog["anchors"].items():
        nearest = min(
            sites.values(),
            key=lambda s: abs(pos % 256 - s["old_pos"] % 256)
            + abs(pos // 256 - s["old_pos"] // 256),
        )
        anchors[room] = f'{placements[nearest["old_pos"]]:04X}'
    packet = dict(
        version=2,
        catalog=catalog["source_hash"],
        seed=seed,
        quest=quest,
        inactive=sorted(inactive),
        coast_shapes=model["coast_shapes"],
        settings=settings,
        climate=climate,
        cells="".join(
            f"{tile:04X}{solid:02X}{region:04X}"
            for tile, solid, region in zip(model["terrain"], collision, area)
        ),
        entrances={f"{old:04X}": f"{pos:04X}" for old, pos in placements.items()},
        sites={f'{s["old_pos"]:04X}': f'{s["pos"]:04X}' for s in sites.values()},
        destinations={
            f'{s["old_pos"]:04X}': f'{s["destination_old_pos"]:04X}'
            for s in sites.values()
        },
        returns=returns,
        return_sides=1,
        anchors=anchors,
        zones=model["zones"],
        graph=model["graph"],
        start=model["start"],
        gates=model["gates"],
        piers=model["piers"],
    )
    if check_rooms is not None:
        opening = getattr(options, "overworld_opening", None)
        packet["quality"] = quality_metrics(
            model, 1 if opening is None else opening.value
        )
        if model.get("featured_caves"):
            packet["quality"]["cave_pairs"] = model["featured_caves"]
        connections = {river["source"]: river["tiles"] for river in model["waterways"]}
        packet["quality"]["landform_anchors"] = dict(
            lakes=model["lakes"],
            rivers=[
                sorted(
                    set(crossing["water"])
                    | set(connections.get(crossing["old_pos"], ()))
                )
                for crossing in model["crossings"]
            ],
            crossing_approaches=[
                p
                for crossing in model["crossings"]
                for key in ("banks", "tiles")
                for p in crossing[key]
            ],
            native=[[p for p, _, _ in area["cells"]] for area in model["native_areas"]],
        )
    validate(catalog, packet, fresh=True)
    return packet


def surface_returns(catalog, entrances, solid):
    """drop the player next to the entrance, not on it (which would re-enter it)"""
    result = {}
    for port, pos in catalog["returns"].items():
        candidates = [
            s for s in catalog["sites"] if port[1:-2] in s["rooms"]
        ] or catalog["sites"]
        nearest = min(
            candidates,
            key=lambda s: abs(pos % 256 - s["old_pos"] % 256)
            + abs(pos // 256 - s["old_pos"] // 256),
        )
        dx, dy = (
            pos % 256 - nearest["old_pos"] % 256,
            pos // 256 - nearest["old_pos"] // 256,
        )
        if abs(dx) + abs(dy) > 3:
            continue
        target = int(entrances[f'{nearest["old_pos"]:04X}'], 16)
        x, y = target % 256 + dx, target // 256 + dy
        if (
            abs(dx) + abs(dy) == 1
            and 0 <= x < 256
            and 0 <= y < 256
            and solid[y * 256 + x] == 0
        ):
            target = y * 256 + x
        result[port] = f"{target:04X}"
    return result


def validate(catalog, packet, fresh=False):
    """fresh: also run checks added after release, which recorded seeds may fail"""
    if packet.get("version") != 2 or packet.get("catalog") != catalog["source_hash"]:
        raise ValueError(
            "Procedural overworld catalog or protocol differs from this APWorld."
        )
    settings = packet.get("settings", {})
    if (
        settings.get("death_mountain_layout") not in terrain.DEATH_MOUNTAIN_LAYOUTS
        or settings.get("maze_island_layout", "vanilla")
        not in terrain.MAZE_ISLAND_LAYOUTS
        or settings.get("entrance_shuffle") not in terrain.ENTRANCE_SHUFFLES
    ):
        raise ValueError("Invalid procedural settings.")
    if any(
        type(settings.get(name, False)) is not bool
        for name in (
            "randomize_town_locations",
            "randomize_dungeon_locations",
            "entrance_shuffle_preserve_gates",
        )
    ):
        raise ValueError("Invalid procedural placement toggles.")
    if (
        packet.get("climate") not in terrain.PALETTES
        or type(packet.get("seed")) is not int
    ):
        raise ValueError("Invalid procedural seed or climate.")
    if packet.get("quest") not in (1, 2) or not isinstance(
        packet.get("inactive"), list
    ):
        raise ValueError("Invalid procedural quest filter.")
    cells = packet.get("cells")
    if (
        not isinstance(cells, str)
        or len(cells) != 65536 * 10
        or re.fullmatch("[0-9A-F]+", cells) is None
    ):
        raise ValueError("Invalid procedural terrain encoding.")
    expected = {f'{s["old_pos"]:04X}' for s in catalog["sites"]}
    for key in ("entrances", "sites", "destinations"):
        mapping = packet.get(key)
        if (
            not isinstance(mapping, dict)
            or set(mapping) != expected
            or len(set(mapping.values())) != len(mapping)
        ):
            raise ValueError(f"Invalid procedural {key} mapping.")
        if any(
            not isinstance(v, str) or re.fullmatch("[0-9A-F]{4}", v) is None
            for v in mapping.values()
        ):
            raise ValueError("Invalid procedural coordinate.")
    if set(packet["destinations"].values()) != expected:
        raise ValueError("Procedural destinations must form a permutation.")
    for source, destination in packet["destinations"].items():
        if packet["entrances"][destination] != packet["sites"][source]:
            raise ValueError("Procedural destination and return mappings disagree.")
    if len(set(packet["inactive"])) != len(packet["inactive"]) or any(
        p not in expected or packet["destinations"][p] != p for p in packet["inactive"]
    ):
        raise ValueError("Inactive quest entrances cannot be shuffled.")
    if settings["entrance_shuffle"] != "all":
        ordinary = copy.deepcopy(catalog["sites"])
        for site in ordinary:
            site["entrance_shuffle_eligible"] = (
                f'{site["old_pos"]:04X}' not in packet["inactive"]
            )
        templates = terrain.cave_templates(ordinary, catalog["native_areas"])
        dm_sites = next(
            r["site_ids"]
            for r in catalog["native_areas"]
            if r["name"] == "Death Mountain"
        )
        pools = terrain.entrance_pools(
            ordinary, templates, dm_sites, settings["entrance_shuffle"]
        )
        pools += placement_pools(ordinary, settings, packet["inactive"])
        membership = {f"{p:04X}": i for i, pool in enumerate(pools) for p in pool}
        for source, destination in packet["destinations"].items():
            if source != destination and (
                source not in membership
                or membership[source] != membership.get(destination)
            ):
                raise ValueError(
                    "Procedural entrance mapping crosses separate placement pools."
                )
    if type(packet.get("return_sides", 0)) is not int or packet.get(
        "return_sides", 0
    ) not in (0, 1):
        raise ValueError("Invalid procedural return-side version.")
    if not isinstance(packet.get("returns"), dict) or any(
        port not in catalog["returns"]
        or not isinstance(value, str)
        or re.fullmatch("[0-9A-F]{4}", value) is None
        or (
            not packet.get("return_sides") and value not in packet["entrances"].values()
        )
        for port, value in packet["returns"].items()
    ):
        raise ValueError("Invalid procedural screen return.")
    if set(packet.get("anchors", {})) != set(catalog["anchors"]) or any(
        v not in packet["entrances"].values() for v in packet["anchors"].values()
    ):
        raise ValueError("Invalid procedural room anchor.")
    if (
        len(packet.get("zones", [])) != 65536
        or not 0 <= packet.get("start", -1) < 65536
    ):
        raise ValueError("Invalid procedural walking regions.")
    if any(
        int(cells[i + 4 : i + 6], 16) not in (0, 1, 2, 0x11, 0x12)
        for i in range(0, len(cells), 10)
    ):
        raise ValueError("Invalid procedural collision value.")
    solid = [int(cells[i + 4 : i + 6], 16) for i in range(0, len(cells), 10)]
    if packet.get("return_sides") and packet["returns"] != surface_returns(
        catalog, packet["entrances"], solid
    ):
        raise ValueError("Procedural screen return disagrees with its entrance side.")
    labels, groups = terrain.components(solid)
    if labels != packet["zones"] or solid[packet["start"]] != 0:
        raise ValueError("Procedural walking regions disagree with collision.")
    validate_piers(packet, solid)
    for site in catalog["sites"]:
        if site["native_metadata"].get("_RmName") == "_PalcF_00":
            pos = int(packet["entrances"][f'{site["old_pos"]:04X}'], 16)
            if pos < 512 or not (
                labels[pos] >= 0
                and labels[pos - 256] == labels[pos - 512] == labels[pos]
            ):
                raise ValueError(
                    "Three Eye Rock Palace needs two open northern tiles for its Flute reveal"
                )
        if "PalcG_00" in site["rooms"]:
            pos = int(packet["entrances"][f'{site["old_pos"]:04X}'], 16)
            if not terrain.has_south_east_approaches(pos, labels):
                raise ValueError(
                    "Great Palace needs open southern and eastern approaches in the same walking area"
                )
    fixed = {
        f"{p:04X}"
        for region in catalog["native_areas"]
        if settings[
            (
                "death_mountain_layout"
                if region["name"] == "Death Mountain"
                else "maze_island_layout"
            )
        ]
        == "vanilla"
        for p in region["site_ids"]
    }
    by_id = {f'{s["old_pos"]:04X}': s for s in catalog["sites"]}
    if fresh:
        validate_bridges(catalog, packet, cells, solid, fixed, by_id)
    if settings.get("entrance_shuffle_preserve_gates"):
        zones = {
            source: approach_zone(labels, int(pos, 16), by_id[source])
            for source, pos in packet["sites"].items()
        }
        if any(
            zones[source] < 0 or zones[source] != zones[destination]
            for source, destination in packet["destinations"].items()
            if source != destination
        ):
            raise ValueError(
                "Procedural entrance shuffle crosses a walking area boundary."
            )
        # caves with several entrances only open on the mainland or at their original spots
        mainland = {labels[packet["piers"][0][end]] for end in ("a", "b")}
        rooms = json.loads(pkgutil.get_data(__package__, "data/room_logic.json"))[
            "rooms"
        ]
        for connected in connected_rooms(catalog, rooms, packet["quest"]):
            linked = [
                identity
                for identity, site in by_id.items()
                if connected.intersection(site["rooms"])
            ]
            if len(linked) > 1 and any(
                zones[identity] not in mainland
                for identity in linked
                if identity not in fixed and identity != "C13E"
            ):
                raise ValueError(
                    "A relocated indoor route enters a gated walking area."
                )
    for source, destination in packet["destinations"].items():
        if source == destination and source in fixed:
            continue  # preserve unchanged native bridges and clearings exactly
        pos = int(packet["sites"][source], 16)
        if not terrain.entrance_approaches_fit(
            terrain.entrance_direction_groups(by_id[destination]),
            terrain.approach_masks(pos, solid),
            by_id[destination]["tile"] in (0x4B2, 0x4B3),
        ):
            raise ValueError(
                f'Entrance {by_id[destination]["name"]} approach directions are blocked or disconnected'
            )
    for kind in ("Hammer", "Flute", "Boots"):
        opened = solid[:]
        if kind == "Boots":
            opened = [0 if s in (0x11, 0x12) else s for s in solid]
        for gate in packet["gates"]:
            if gate["kind"] == kind:
                for p in gate["tiles"]:
                    if type(p) is not int or not 0 <= p < 65536:
                        raise ValueError("Invalid gate coordinate.")
                    opened[p] = 0
        physical, _ = terrain.components(opened)
        actual = {
            frozenset(labels[ps[0]] for ps in groups if physical[ps[0]] == label)
            for label in {physical[ps[0]] for ps in groups}
        }
        adjacency = {z: {z} for z in range(len(groups))}
        for edge in packet["graph"]:
            if edge["requires"] == kind:
                a, b = edge["a"], edge["b"]
                if a not in adjacency or b not in adjacency:
                    raise ValueError("Invalid procedural graph region.")
                adjacency[a].add(b)
                adjacency[b].add(a)
        logical = set()
        remaining = set(adjacency)
        while remaining:
            seen, pending = set(), [remaining.pop()]
            while pending:
                z = pending.pop()
                if z not in seen:
                    seen.add(z)
                    pending.extend(adjacency[z] - seen)
            remaining -= seen
            logical.add(frozenset(seen))
        if actual != logical:
            raise ValueError(f"Procedural {kind} logic disagrees with physical routes.")
    # lets the tracker and save loading detect a changed layout
    checksum = hashlib.sha256(
        json.dumps(
            {k: v for k, v in packet.items() if k != "checksum"},
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    if "checksum" in packet and packet["checksum"] != checksum:
        raise ValueError("Procedural overworld checksum differs.")
    packet["checksum"] = checksum


def validate_bridges(catalog, packet, cells, solid, fixed, by_id):
    """every moved bridge must be crossable from the bank the player stands on"""
    tiles = [int(cells[i : i + 4], 16) for i in range(0, len(cells), 10)]
    rooms = json.loads(pkgutil.get_data(__package__, "data/room_logic.json"))["rooms"]
    pairs, one_way = bridge_kinds(
        catalog["sites"], rooms, connected_rooms(catalog, rooms, packet["quest"])
    )
    # entrance shuffle may move bridge rooms off their bridge, then there's nothing to check
    pos_of = {
        int(k, 16): int(v, 16)
        for k, v in packet["entrances"].items()
        if k not in packet["inactive"]
        and k not in fixed
        and packet["destinations"].get(k, k) == k
    }
    for a, b in pairs:
        if a not in pos_of or b not in pos_of:
            continue
        tile = by_id[f"{a:04X}"]["tile"]
        step = 1 if tile == 0x4B2 else 256
        start, end = pos_of[a], pos_of[b]
        if (
            end - start < 2 * step
            or (end - start) % step
            or (step == 1 and start // 256 != end // 256)
            or any(tiles[p] != tile or solid[p] for p in range(start, end + step, step))
        ):
            raise ValueError("Bridge route ends must face each other across one bridge")
    for p in one_way:
        if p not in pos_of:
            continue
        tile = by_id[f"{p:04X}"]["tile"]
        step = 1 if tile == 0x4B2 else 256
        span = [pos_of[p]]
        for sign in (-1, 1):
            q = pos_of[p] + sign * step
            while tiles[q] == tile and not solid[q]:
                span.append(q)
                q += sign * step
        banks = (min(span) - step, max(span) + step)
        blocked = solid[:]
        for q in span:
            blocked[q] = 1
        labels, _ = terrain.components(blocked)
        if not labels[banks[0]] == labels[banks[1]] >= 0:
            raise ValueError("A one-way bridge needs a walk around it")


def validate_piers(packet, solid):
    cells, labels = packet["cells"], packet["zones"]
    used, routes = set(), []
    piers = packet.get("piers")
    if not isinstance(piers, list) or not 1 <= len(piers) <= 64:
        raise ValueError("Invalid procedural pier list.")
    for pier in piers:
        if not isinstance(pier, dict) or not isinstance(pier.get("id"), str):
            raise ValueError("Invalid procedural pier entry.")
        a, b = pier.get("a"), pier.get("b")
        if (
            type(a) is not int
            or type(b) is not int
            or not 0 < a < b < 65535
            or a // 256 != b // 256
            or a % 256 == 0
            or b % 256 == 255
            or {a, b} & used
            or solid[a]
            or solid[b]
            or solid[a - 1]
            or solid[b + 1]
            or labels[a] == labels[b]
            or pier.get("requires") != "Raft"
            or cells[a * 10 : a * 10 + 4] != "04AE"
            or cells[b * 10 : b * 10 + 4] != "04B0"
            or any(
                solid[p] != 1 or cells[p * 10 : p * 10 + 4] != "0580"
                for p in range(a + 1, b)
            )
        ):
            raise ValueError("Invalid procedural Raft crossing or landward approach.")
        used.update((a, b))
        routes.append(dict(a=labels[a], b=labels[b], requires="Raft", via=pier["id"]))
        if pier.get("expedition"):
            dock = pier.get("island_dock")
            if dock not in (a, b) or any(
                labels[dock] in (edge["a"], edge["b"])
                for edge in packet["graph"]
                if edge["via"] != pier["id"]
            ):
                raise ValueError("Raft island has an extra surface route.")
    if routes != [edge for edge in packet["graph"] if edge["requires"] == "Raft"]:
        raise ValueError("Raft routes disagree with the procedural piers.")


def surface_graph(world):
    from .RoomLogic import ABILITIES

    packet = world.procedural_overworld
    zone = lambda z: f"Overworld:{z}"
    # a new game starts inside North Palace, at its native M0 spawn
    edges = [(world.origin_region_name, "Room:WestA_00:M0:0:in", True)]
    for edge in packet["graph"]:
        requirement = ("has", ABILITIES[edge["requires"]], 1)
        a, b = zone(edge["a"]), zone(edge["b"])
        edges.extend(((a, b, requirement), (b, a, requirement)))
    return edges


def audit_gates(
    world, graph, checks, check_keys=True, reachable=None, expeditions_only=False
):
    """for each surface link, list the checks lost without it"""
    from .RoomLogic import full_ability_reachability, ABILITIES, state_node

    present = {
        loc.name
        for loc in world.multiworld.get_locations(world.player)
        if loc.address is not None
    }
    if reachable is None:
        reachable = full_ability_reachability(world, graph, check_keys=check_keys)
    result, cache = {}, {}
    packet = world.procedural_overworld
    connections = packet["gates"] + [
        dict(
            id=p["id"],
            kind="Raft",
            expedition=p.get("expedition"),
            zones=[packet["zones"][p["a"]], packet["zones"][p["b"]]],
        )
        for p in packet["piers"]
    ]
    audited = [
        g
        for g in connections
        if not (expeditions_only and not g.get("expedition"))
        and not g.get("shortcut")
        and len(set(g["zones"])) == 2
    ]
    # search once with all gates closed, then each gate's search continues from there
    frontier = {}
    if audited:
        full_ability_reachability(
            world,
            graph,
            check_keys=check_keys,
            frontier=frontier,
            cuts={
                (
                    ("has", ABILITIES[g["kind"]], 1),
                    frozenset(f"Overworld:{z}" for z in g["zones"]),
                )
                for g in audited
            },
        )
    phases = range(len(getattr(world, "room_state_phases", None) or ()))
    for gate in connections:
        if expeditions_only and not gate.get("expedition"):
            continue
        if gate.get("shortcut"):
            result[gate["id"]] = dict(
                kind=gate["kind"], saved_walk_steps=gate["saved_steps"]
            )
            continue
        zones = {f"Overworld:{z}" for z in gate["zones"]}
        if len(zones) != 2:
            continue
        rule = ("has", ABILITIES[gate["kind"]], 1)
        signature = (tuple(sorted(zones)), gate["kind"])
        if signature not in cache:
            without = full_ability_reachability(
                world, graph, check_keys=check_keys, cut=(rule, zones), resume=frontier
            )
            lost = sorted(
                {
                    name
                    for name, target in checks
                    if name in present and target in reachable and target not in without
                }
            )
            # a zone counts as reached if any push state reaches it
            bypass = all(
                z in without or any(state_node(p, z) in without for p in phases)
                for z in zones
            )
            if not lost and not bypass:
                raise ValueError(
                    f"Generated gate {gate['id']} leads to no active checks or usable alternate connection"
                )
            cache[signature] = dict(
                kind=gate["kind"],
                checks=lost,
                alternative_route=bypass,
                zones=sorted(int(z.split(":")[1]) for z in zones),
            )
        result[gate["id"]] = cache[signature]
        if gate.get("expedition") and result[gate["id"]]["alternative_route"]:
            raise ValueError(f"Indoor routing bypasses the item gate at {gate['id']}")
    return result


def attach_native_approaches(model, catalog, native_boots):
    """connect vanilla areas to the generated land around them, keeping their inner walls"""
    solid, tiles = model["solid"], model["terrain"]
    labels, groups = terrain.components(solid)
    protected = {p for r in model["native_areas"] for p, _, _ in r["cells"]}
    roots = {
        c: max(
            (
                ps
                for ps in groups
                if model["continents"][ps[0]] == c and ps[0] not in protected
            ),
            key=len,
        )
        for c in (0, 1)
    }
    for region in model["native_areas"]:
        external = [
            s
            for s in model["sites"]
            if s["native_area"] == region["name"] and s["area"] != region["name"]
        ]
        for site in external:
            start = site["route_pos"]
            own = labels[start]
            target = set(roots[site["continent"]])
            queue, costs, previous = [(0, start)], {start: 0}, {}
            found = None
            while queue:
                cost, p = heappop(queue)
                if cost != costs[p]:
                    continue
                if p in target:
                    found = p
                    break
                for n in terrain.neighbors(p):
                    if n in protected and labels[n] != own:
                        # only the exterior padding may open
                        original = next(
                            (cell for cell in region["cells"] if cell[0] == n), None
                        )
                        if original is None or (
                            catalog["area"][n] & 255 in (1, 3)
                            and region["name"] != "Boulder Circle"
                        ):
                            continue
                    if not solid[n] and labels[n] != own and n not in target:
                        continue
                    if region["name"] == "Boulder Circle" and (
                        n == 0xC13E or 0x460 <= tiles[n] <= 0x467
                    ):
                        continue
                    if (
                        model["continents"][n] != site["continent"]
                        or tiles[n] == terrain.WATER
                    ):
                        continue
                    next_cost = cost + (1 if not solid[n] else 6)
                    if next_cost < costs.get(n, 10**9):
                        costs[n], previous[n] = next_cost, p
                        heappush(queue, (next_cost, n))
            if found is None:
                raise ValueError(f'Cannot connect exterior approach for {site["name"]}')
            while found != start:
                if solid[found]:
                    tiles[found], solid[found] = terrain.ROAD, 0
                found = previous[found]
    labels, _ = terrain.components(solid)
    model["zones"] = labels
    for site in model["sites"]:
        site["zone"] = labels[site["route_pos"]]
    graph = []
    for gate in model["gates"]:
        adjacent = terrain.gate_zones(labels, gate)
        gate["zones"] = adjacent
        if gate.get("entrance"):
            for a, b in zip(adjacent, adjacent[1:]):
                graph.append(dict(a=a, b=b, requires=gate["kind"], via=gate["id"]))
        elif not gate.get("shortcut"):
            if len(adjacent) != 2:
                raise ValueError("Exterior approach crossed a generated gate")
            graph.append(
                dict(
                    a=adjacent[0], b=adjacent[1], requires=gate["kind"], via=gate["id"]
                )
            )
    for pier in model["piers"]:
        graph.append(
            dict(
                a=labels[pier["a"]],
                b=labels[pier["b"]],
                requires="Raft",
                via=pier["id"],
            )
        )
    # native shallow-water components need Boots even inside protected regions
    water = set(native_boots)
    while water:
        component, pending = set(), [water.pop()]
        while pending:
            p = pending.pop()
            component.add(p)
            for n in terrain.neighbors(p):
                if n in water:
                    water.remove(n)
                    pending.append(n)
        adjacent = sorted(
            {
                labels[n]
                for p in component
                for n in terrain.neighbors(p)
                if labels[n] >= 0
            }
        )
        for a, b in zip(adjacent, adjacent[1:]):
            graph.append(
                dict(a=a, b=b, requires="Boots", via=f"native_boots_{min(component)}")
            )
    model["graph"] = graph


def approach_zone(zones, pos, site):
    # native mouths can be drawn on a solid tile above the walkable approach
    if zones[pos] < 0:
        pos += site["route_old_pos"] - site["old_pos"]
    return zones[pos] if 0 <= pos < 65536 else -1


def screen_links(world):
    """link each room's exits to the exact map area outside, not the whole vanilla region"""
    from .RoomLogic import ABILITIES
    from .RoomShuffle import port_number

    packet = world.procedural_overworld
    catalog = load_catalog()
    by_id = {f'{s["old_pos"]:04X}': s for s in catalog["sites"]}
    arrivals, departures = {}, {}
    for identity, position in packet["entrances"].items():
        if identity in packet["inactive"]:
            continue
        native = by_id[identity]["native_metadata"]
        p = int(position, 16)
        z = packet["zones"][p]
        if z < 0:
            source = next(k for k, v in packet["destinations"].items() if v == identity)
            z = approach_zone(packet["zones"], p, by_id[source])
        if z < 0:
            raise ValueError(f"Entrance {identity} has no walkable approach.")
        rule = True
        if (
            not native.get("_Open", 1)
            and not native.get("_Special_Encounter")
            and native.get("_RmName") not in ("_PalcF_00", "_TownA_12", "_EastA_70")
        ):
            continue  # one-way exits are not a way in from the map
        if native.get("_RmName") == "_PalcF_00":
            rule = ("has", ABILITIES["Flute"], 1)
        elif native.get("_RmName") == "_TownA_12" or by_id[identity]["name"].startswith(
            "Forest Hammer"
        ):
            rule = ("has", ABILITIES["Hammer"], 1)
        elif 0x460 <= by_id[identity]["tile"] <= 0x467:
            rule = ("has", ABILITIES["Hammer"], 1)
        elif native.get("_RmName") == "_DthMt_31":
            from .RoomLogic import conjunction

            locations = json.loads(
                pkgutil.get_data(__package__, "data/zalia_data.json")
            )["locations"]
            wise = []
            for entry in locations:
                if entry["description"].startswith("_Spell_Location_") and not entry[
                    "description"
                ].endswith("Bulblin"):
                    rid = entry["room_name"].lstrip("_")
                    target = world.room_catalog["rooms"][rid]["ap_locations"][
                        str(entry["location_num"])
                    ]
                    wise.append(f"RoomItem:{rid}:{target}")
            rule = conjunction(
                ("has", ABILITIES["Hammer"], 1), ("regions", tuple(wise), 7)
            )
        for value in {
            v for k, v in native.items() if k.endswith("_Exit") and isinstance(v, str)
        }:
            arrivals.setdefault(value, []).append((f"Overworld:{z}", rule))
    for port, position in packet["returns"].items():
        z = packet["zones"][int(position, 16)]
        if z >= 0:
            departures.setdefault(port, []).append(f"Overworld:{z}")
    return arrivals, departures
