"""room-shuffle pools and deterministic room placement.

The layout maps vanilla positions to physical rooms.
"""

from collections import defaultdict, Counter
import json
import hashlib
import math
import pkgutil
import random
import re
import heapq
import logging
from time import perf_counter

logger = logging.getLogger(__name__)


OPTION_NAMES = (
    "room_shuffle_type",
    "room_shuffle_layout_mode",
    "room_shuffle_connections",
    "room_shuffle_dungeons",
    "room_shuffle_towns",
    "room_shuffle_wilderness",
    "room_shuffle_mix_categories",
    "room_shuffle_death_mountain",
    "room_shuffle_maze_island",
    "room_shuffle_non_dungeon_type",
    "room_shuffle_great_palace",
    "room_shuffle_dragmire",
    "room_shuffle_keep_entrances",
    "room_shuffle_percent",
    "room_shuffle_excluded_regions",
    "room_shuffle_excluded_rooms",
    "disable_town_tunnels",
)
CRYSTAL_BOSS_ROOMS = (
    "PalcA_0D",
    "PalcB_14",
    "PalcC_0E",
    "PalcD_0D",
    "PalcE_06",
    "PalcF_16",
)
BOSS_ROOMS = frozenset((*CRYSTAL_BOSS_ROOMS, "PalcG_35", "PalcG_36"))
REGIONS = frozenset(
    (
        "WestA",
        "EastA",
        "DthMt",
        "MazIs",
        "TownA",
        "TownB",
        "PalcA",
        "PalcB",
        "PalcC",
        "PalcD",
        "PalcE",
        "PalcF",
        "PalcG",
        "PalcH",
    )
)
TOWN_TUNNEL_DOORS = dict(
    zip(
        (
            "TownA_01",
            "TownA_05",
            "TownA_08",
            "TownA_09",
            "TownA_0E",
            "TownA_11",
            "TownA_12",
            "TownA_17",
        ),
        ("M1", "M1", "M0", "M0", "M0", "M0", "M3", "M0"),
    )
)
TOWN_TUNNEL_ROOMS = frozenset(
    f"TownA_{n}" for n in ("B2", "B6", "BA", "BE", "C2", "C6")
)


def options_as_slot_data(options):
    values = {name: getattr(options, name).value for name in OPTION_NAMES}
    values["randomize_dungeon_boss"] = bool(
        getattr(getattr(options, "randomize_dungeon_boss", None), "value", False)
    )
    for name in ("room_shuffle_excluded_regions", "room_shuffle_excluded_rooms"):
        values[name] = sorted(values[name])
    values["room_boss_shuffle_active"] = bool(
        values["randomize_dungeon_boss"]
        and (
            (values["room_shuffle_type"] and values["room_shuffle_percent"])
            or getattr(getattr(options, "randomize_overworld", None), "value", 0) == 2
        )
    )
    return values


def load_catalog():
    raw = pkgutil.get_data(__package__, "data/room_logic.json")
    if raw is None:
        raise ValueError("Room shuffle requires the bundled authored room_logic.json.")
    return json.loads(raw)


def category(room):
    if room["area"].startswith("Palc"):
        return "dungeon"
    return "town" if room["area"].startswith("Town") else "wilderness"


def active_ports(room):
    return [
        e
        for e in room["exits"]
        if e.get("traversal") is not False
        and not e.get("blocked_wall")
        and e.get("role") not in {"scripted_ending", "continue_spawn", "arrival_point"}
    ]


def connection_shape(room):
    """require the same numbered ports and transition types at each position.

    falling and elevator links also match room width, since the player keeps their X position.
    closed doors and portals stay with their physical room.
    """
    ports = []
    vertical = False
    for exit in active_ports(room):
        match = re.search(r"data_exit\([^,]+,\s*(\w+)", exit.get("raw", ""))
        kind = match[1] if match else None
        if kind is None:
            raise ValueError(f"Unresolved exit type in {room['id']}:{exit['id']}")
        ports.append((exit["id"], kind))
        vertical |= exit["side"] in {"D", "U"}
    return (
        tuple(sorted(ports)),
        room["width"] if vertical else None,
        tuple(room.get("shuffle_routes", ())),
        tuple(room.get("shuffle_arrivals", ())),
        room.get("shuffle_key_cache"),
        room.get("shuffle_transport"),
    )


def build_pools(catalog, settings, quest):
    rooms = catalog["rooms"]
    excluded_rooms = set(settings["room_shuffle_excluded_rooms"])
    excluded_regions = set(settings["room_shuffle_excluded_regions"])
    unknown = excluded_rooms - rooms.keys()
    if unknown:
        raise ValueError("Unknown excluded room IDs: " + ", ".join(sorted(unknown)))
    unknown = excluded_regions - REGIONS
    if unknown:
        raise ValueError("Unknown excluded region IDs: " + ", ".join(sorted(unknown)))
    scope = settings["room_shuffle_type"]
    if settings.get("room_shuffle_layout_mode", 0) not in (0, 1):
        raise ValueError("Unknown room shuffle layout mode.")
    if not scope:
        return {}
    if quest not in (1, 2):
        raise ValueError("Room shuffle supports Quest 1 or Quest 2.")
    if scope not in (1, 2, 3):
        raise ValueError("Unknown room shuffle scope.")
    pools = defaultdict(list)
    for rid, room in sorted(rooms.items()):
        if (
            rid in excluded_rooms
            or room["area"] in excluded_regions
            or rid in BOSS_ROOMS
            or rid == "WestA_00"
            or room.get("shuffle_eligible") is False
            or f"{quest:02X}" not in room.get("quests", "0102")
        ):
            continue
        kind = category(room)
        if not settings[
            (
                f"room_shuffle_{kind}s"
                if kind != "wilderness"
                else "room_shuffle_wilderness"
            )
        ]:
            continue
        if room["area"] == "PalcG" and not settings["room_shuffle_great_palace"]:
            continue
        if room["area"] == "PalcH" and not settings["room_shuffle_dragmire"]:
            continue
        if settings["room_shuffle_keep_entrances"] and any(
            e.get("outside") for e in room["exits"]
        ):
            continue
        # a fixed port is part of its scripted sequence, even if its room lacks a flag
        if any(
            e.get("shuffle_eligible") is False
            or e.get("role") in {"scripted_ending", "continue_spawn", "arrival_point"}
            for e in room["exits"]
        ):
            continue
        shape = connection_shape(room)
        if not shape[0]:
            continue
        area_option = {
            "DthMt": "room_shuffle_death_mountain",
            "MazIs": "room_shuffle_maze_island",
        }.get(room["area"])
        area_scope = settings.get(area_option, 2)
        if area_scope == 0:
            continue
        if area_option and area_scope == 1:
            boundary = room["area"]
        elif kind == "town" and settings["room_shuffle_towns"] == 1:
            boundary = "town"
        elif scope == 3:
            boundary = "global" if settings["room_shuffle_mix_categories"] else kind
        elif kind == "dungeon":
            boundary = room["area"] if scope == 1 else "dungeons"
        else:
            boundary = (
                room["area"] if not settings["room_shuffle_non_dungeon_type"] else kind
            )
        if settings.get("room_shuffle_layout_mode", 0):
            shape = None  # real ports are wired directly. rooms do not replace vanilla slots.
        pools[(boundary, shape)].append(rid)
    return dict(pools)


def boss_pool(settings):
    if not settings.get("randomize_dungeon_boss") or not settings.get(
        "room_boss_shuffle_active",
        settings["room_shuffle_type"]
        and settings["room_shuffle_percent"]
        and settings.get("randomize_dungeon_boss"),
    ):
        return []
    return [
        rid
        for rid in CRYSTAL_BOSS_ROOMS
        if rid not in settings["room_shuffle_excluded_rooms"]
        and rid.split("_")[0] not in settings["room_shuffle_excluded_regions"]
    ]


def generate_layout(catalog, settings, quest, seed):
    """give each position one room, using its own RNG. doesn't check logic."""
    percent = settings["room_shuffle_percent"]
    if not 0 <= percent <= 100:
        raise ValueError("Room shuffle percentage must be between 0 and 100.")
    rng = random.Random(seed)
    assignment = {rid: rid for rid in catalog["rooms"]}
    pools = build_pools(catalog, settings, quest)
    for members in pools.values():
        if settings.get("room_shuffle_layout_mode", 0):
            continue
        count = math.floor(len(members) * percent / 100)
        if count < 2:
            continue
        positions = rng.sample(members, count)
        # a cycle moves every selected room, including a two-room pool
        assignment.update(zip(positions, positions[1:] + positions[:1]))
    # boss shuffle is independent of ordinary room pools and their percentage
    bosses = boss_pool(settings)
    random.Random(f"{seed}:boss").shuffle(bosses)
    if len(bosses) > 1:
        assignment.update(zip(bosses, bosses[1:] + bosses[:1]))
    if len(set(assignment.values())) != len(assignment):
        raise AssertionError("Room shuffle layout is not a bijection.")
    return {
        position: content
        for position, content in assignment.items()
        if position != content
    }


def validate_layout(catalog, settings, quest, layout):
    pools = build_pools(catalog, settings, quest)
    membership = {rid: key for key, members in pools.items() for rid in members}
    membership.update((rid, "crystal_boss") for rid in boss_pool(settings))
    if not isinstance(layout, dict) or set(layout) != set(layout.values()):
        raise ValueError("Room shuffle layout is not a bijection.")
    if settings.get("room_shuffle_layout_mode", 0) and any(
        r not in boss_pool(settings) for r in layout
    ):
        raise ValueError(
            "Unrestricted room shuffle uses direct connections, not room-slot replacements."
        )
    for position, content in layout.items():
        if (
            position not in membership
            or content not in membership
            or membership[position] != membership[content]
        ):
            raise ValueError(
                f"Incompatible or excluded room assignment: {position} -> {content}"
            )


def prepare_world(world):
    settings = options_as_slot_data(world.options)
    catalog = load_catalog()
    if settings["disable_town_tunnels"]:
        for rid in TOWN_TUNNEL_DOORS.keys() | TOWN_TUNNEL_ROOMS:
            room = catalog["rooms"][rid]
            room["shuffle_eligible"] = False
            for port in room["exits"]:
                if rid in TOWN_TUNNEL_ROOMS or port["id"] == TOWN_TUNNEL_DOORS[rid]:
                    port["traversal"] = False
    quest = world.options.starting_quest.value
    layout = generate_layout(catalog, settings, quest, world._ut_seed)
    world.room_logic_checksum = hashlib.sha256(
        b"stateful-room-logic-v3\0"
        + pkgutil.get_data(__package__, "data/room_logic.json")
    ).hexdigest()
    recorded = getattr(world.multiworld, "re_gen_passthrough", {}).get("ZALiA")
    if isinstance(recorded, dict) and "room_shuffle_layout" in recorded:
        if (
            settings["room_shuffle_type"]
            or world.options.randomize_overworld.value == 2
        ) and recorded.get(
            "room_logic_checksum", world.room_logic_checksum
        ) != world.room_logic_checksum:
            raise ValueError(
                "This seed uses a different saved room-logic snapshot. Install the apworld used to generate it before tracker regeneration."
            )
        value = recorded["room_shuffle_layout"]
        value = json.loads(value) if isinstance(value, str) else value
        layout = {k.lstrip("_"): v.lstrip("_") for k, v in value.items()}
    validate_layout(catalog, settings, quest, layout)
    world.room_shuffle_settings = settings
    world.room_catalog = catalog
    world.room_layout = layout
    world.room_exits = None


def stock_connections(world):
    rooms = {
        rid: r
        for rid, r in world.room_catalog["rooms"].items()
        if f"{world.options.starting_quest.value:02X}" in r.get("quests", "0102")
    }
    inverse = {v: k for k, v in world.room_layout.items()}
    connections, disabled = {}, {}
    for rid, room in rooms.items():
        position = inverse.get(rid, rid)
        stocks = {e["id"]: e for e in rooms[position]["exits"]}
        for port in room["exits"]:
            source = "_" + rid + port_number(port["id"])
            if port.get("role") == "scripted_ending":
                continue
            if port not in active_ports(room):
                disabled[source] = 1
                continue
            stock = stocks[port["id"]]
            if stock.get("room") not in rooms:
                continue
            target = world.room_layout.get(stock["room"], stock["room"])
            target_port = next(
                (
                    e
                    for e in active_ports(rooms[target])
                    if port_number(e["id"]) == stock["exit"]
                ),
                None,
            )
            allowed = rooms[target].get("shuffle_constraints", {}).get("entrances")
            if target_port and (allowed is None or target_port["id"] in allowed):
                connections[source] = "_" + target + stock["exit"]
            else:
                disabled[source] = 1
    return connections, disabled


def room_connections(world):
    connections, disabled = stock_connections(world)
    return (
        world.room_exits
        if getattr(world, "room_exits", None) is not None
        else connections
    ), disabled


def connection_candidates(world, seed):
    groups = defaultdict(set)
    for (boundary, _), members in build_pools(
        world.room_catalog,
        world.room_shuffle_settings,
        world.options.starting_quest.value,
    ).items():
        groups[boundary].update(members)
    rng = random.Random(f"{seed}:connectors")
    selected = {}
    for boundary, members in groups.items():
        members = sorted(members)
        count = math.floor(
            len(members) * world.room_shuffle_settings["room_shuffle_percent"] / 100
        )
        selected.update(
            (world.room_layout.get(rid, rid), boundary)
            for rid in rng.sample(members, count)
        )
    if world.room_shuffle_settings.get("room_shuffle_layout_mode", 0):
        # the castle stays the start. its side exits may lead to new rooms.
        settings = world.room_shuffle_settings
        if (
            "WestA_00" not in settings["room_shuffle_excluded_rooms"]
            and "WestA" not in settings["room_shuffle_excluded_regions"]
        ):
            for rid in ("WestA_18", "WestA_03"):
                if rid in selected:
                    selected["WestA_00"] = selected[rid]
                    break
    return selected


def compatible_connection(world, a, b):
    if world.room_shuffle_settings["room_shuffle_connections"]:
        return True
    side = lambda e: int(e[-2:], 16) >> 4
    if side(a) != {0: 0, 1: 2, 2: 1, 4: 8, 8: 4}[side(b)]:
        return False
    rooms = world.room_catalog["rooms"]

    def kind(e):
        port = next(
            p for p in active_ports(rooms[e[1:-2]]) if port_number(p["id"]) == e[-2:]
        )
        return re.search(r"data_exit\([^,]+,\s*(\w+)", port["raw"])[1]

    return kind(a) == kind(b) and (
        side(a) not in (4, 8) or rooms[a[1:-2]]["width"] == rooms[b[1:-2]]["width"]
    )


def generate_connections(world, seed, check=None, batch=32, max_checks=64):
    """swap compatible exits, castle first, until max_checks quick checks are used up.

    check(False) is the quick check after each batch of swaps, check(True) the full one on the result.
    a failing batch keeps its swaps up to the first bad one.
    a failing full check undoes only the first bad swap and replays the rest.
    """
    from .RoomLogic import effective_paths

    started = perf_counter()
    connections, _ = stock_connections(world)
    stock = dict(connections)
    selected = connection_candidates(world, seed)
    groups, directed = defaultdict(list), defaultdict(list)
    for a, b in sorted(connections.items()):
        if (
            a[1:-2] in selected
            and b[1:-2] in selected
            and selected[a[1:-2]] == selected[b[1:-2]]
        ):
            if connections.get(b) == a:
                if a < b:
                    groups[selected[a[1:-2]]].append((a, b))
            elif world.room_shuffle_settings.get("room_shuffle_layout_mode", 0):
                directed[selected[a[1:-2]]].append((a, b))
    # quick pre-check: same reachable doors and key cost, before the full logic check
    inverse = {v: k for k, v in world.room_layout.items()}
    anchors, travel = set(), defaultdict(dict)
    for rid, room in world.room_catalog["rooms"].items():
        ports = {p["id"] for p in active_ports(room)}
        allowed = room.get("shuffle_constraints", {}).get("entrances", ports)
        for port in active_ports(world.room_catalog["rooms"][inverse.get(rid, rid)]):
            if port.get("outside") and port["id"] in allowed:
                anchors.add("_" + rid + port_number(port["id"]) + ":in")
        for p in ports:
            travel["_" + rid + port_number(p) + ":in"][
                "_" + rid + port_number(p) + ":out"
            ] = 0
        for path in effective_paths(world.room_catalog, room):
            if (
                path["origin"] in ports
                and path["target"] in ports
                and path.get("rule") not in (None, False, "", "Not declared")
            ):
                source = "_" + rid + port_number(path["origin"]) + ":in"
                target = "_" + rid + port_number(path["target"]) + ":out"
                cost = len(path.get("doors", []))
                travel[source][target] = min(travel[source].get(target, cost), cost)

    def reachable():
        graph = {n: dict(v) for n, v in travel.items()}
        for a, b in connections.items():
            graph.setdefault(a + ":out", {})[b + ":in"] = 0
        distance, pending = {n: 0 for n in anchors}, [(0, n) for n in anchors]
        heapq.heapify(pending)
        while pending:
            cost, node = heapq.heappop(pending)
            if cost != distance[node]:
                continue
            for target, weight in graph.get(node, {}).items():
                if cost + weight < distance.get(target, math.inf):
                    distance[target] = cost + weight
                    heapq.heappush(pending, (cost + weight, target))
        return distance

    required = reachable()
    rng = random.Random(f"{seed}:edges")
    world.room_connection_swaps = []
    # each record: (pairs, i, j, pairs_before, pairs_after, exits_before, exits_after)
    stack, applied, checked = [], 0, 0
    stats = {"checks": 0, "full": 0, "rejected": 0}
    if check is not None:
        world.room_exits = connections  # the check reads the live table

    def exact(full):
        stats["full" if full else "checks"] += 1
        return check(full)

    def move(count):
        nonlocal applied
        while applied > count:
            applied -= 1
            pairs, i, j, old, _, before, _ = stack[applied]
            connections.update(before)
            pairs[i], pairs[j] = old
        while applied < count:
            pairs, i, j, _, new, _, after = stack[applied]
            connections.update(after)
            pairs[i], pairs[j] = new
            applied += 1

    def settle(full=False, good=None, replay=False):
        # good: a stack size known to pass. on failure, bisect to the first bad swap and cut there
        nonlocal checked, applied
        good, bad = checked if good is None else good, len(stack)
        if good == bad or exact(full):
            checked = bad
            return True
        while bad - good > 1:
            mid = (good + bad) // 2
            move(mid)
            if exact(full):
                good = mid
            else:
                bad = mid
        move(good)
        stats["rejected"] += 1
        tail = stack[good + 1 :] if replay else []
        del stack[good:]
        checked = good
        # reapply later swaps that the dropped one did not touch, for the next round to check
        for record in tail:
            pairs, i, j, old, new, before, after = record
            if (pairs[i], pairs[j]) == old and all(
                connections[k] == v for k, v in before.items()
            ):
                connections.update(after)
                pairs[i], pairs[j] = new
                stack.append(record)
                applied += 1
        return len(stack) == good

    if check is not None and not exact(True):
        logger.info(
            "Z2: World Gen: Room connection base failed its exact check, skipping exit swaps."
        )
        return connections

    def propose(paired, pairs, i, j):
        nonlocal applied
        a, b = pairs[i]
        c, d = pairs[j]
        if paired and rng.randrange(2):
            c, d = d, c
        if len({a[1:-2], b[1:-2], c[1:-2], d[1:-2]}) != 4:
            return False
        if not compatible_connection(world, a, d) or not compatible_connection(
            world, c, b
        ):
            return False
        before, after = {a: b, c: d}, {a: d, c: b}
        if paired:
            before.update({b: a, d: c})
            after.update({d: a, b: c})
        connections.update(after)
        distance = reachable()
        if not all(
            distance.get(node, math.inf) <= cost for node, cost in required.items()
        ):
            connections.update(before)
            return False
        stack.append(
            (pairs, i, j, (pairs[i], pairs[j]), ((a, d), (c, b)), before, after)
        )
        pairs[i], pairs[j] = (a, d), (c, b)
        applied += 1
        if check is not None and len(stack) - checked >= batch:
            settle()
        return True

    capped = lambda: check is not None and stats["checks"] >= max_checks
    pools = [(True, p) for p in groups.values()] + [
        (False, p) for p in directed.values()
    ]
    # the castle and its neighbours are seen first, so they get swap attempts before the budget runs out
    focus = {"WestA_00"} | {stock[a][1:-2] for a in stock if a.startswith("_WestA_00")}
    for paired, pairs in pools:
        for i in [k for k, pair in enumerate(pairs) if {e[1:-2] for e in pair} & focus]:
            for _ in range(8):
                if capped() or propose(paired, pairs, i, rng.randrange(len(pairs))):
                    break
    for paired, pairs in pools:
        if len(pairs) < 2:
            continue
        for _ in range(len(pairs) * 3):
            if capped():
                break
            propose(paired, pairs, *rng.sample(range(len(pairs)), 2))
    if check is not None:
        settle()
        # full check (keys and every gate). the last round trims the stack, so the result always passes.
        for left in reversed(range(3)):
            if settle(full=True, good=checked if left < 2 else 0, replay=left > 0):
                break
    world.room_connection_swaps = [record[5] for record in stack]
    logger.info(
        "Z2: World Gen: Room connections kept %d swaps (%d rejected, %d fast + %d full checks), "
        "%d changed departures in %.2fs.",
        len(stack),
        stats["rejected"],
        stats["checks"],
        stats["full"],
        sum(connections[a] != b for a, b in stock.items()),
        perf_counter() - started,
    )
    return connections


def validate_connections(world, connections, seed):
    stock, _ = stock_connections(world)
    if (
        not isinstance(connections, dict)
        or connections.keys() != stock.keys()
        or any(not isinstance(b, str) for b in connections.values())
    ):
        raise ValueError("Room connection data changes the available departures.")
    if Counter(connections.values()) != Counter(stock.values()):
        raise ValueError("Room connection data changes the available arrivals.")
    selected = connection_candidates(world, seed)
    directed_targets = {b for a, b in stock.items() if stock.get(b) != a}
    for a, b in connections.items():
        if b == stock[a]:
            continue
        if (
            not isinstance(b, str)
            or a[1:-2] not in selected
            or b[1:-2] not in selected
            or selected[a[1:-2]] != selected[b[1:-2]]
            or not compatible_connection(world, a, b)
        ):
            raise ValueError(
                f"Invalid, excluded or incompatible room connection: {a} -> {b}"
            )
        if stock.get(stock[a]) == a:
            if stock.get(stock.get(b)) != b or connections.get(b) != a:
                raise ValueError(
                    f"Paired room connection lost its return path: {a} -> {b}"
                )
        elif (
            not world.room_shuffle_settings.get("room_shuffle_layout_mode", 0)
            or b not in directed_targets
        ):
            raise ValueError(f"Invalid directed room connection: {a} -> {b}")


def layout_slot_data(world):
    connections, disabled = room_connections(world)
    return {
        "room_shuffle_version": 2,
        "room_shuffle_attempt": getattr(world, "room_shuffle_attempt", 0),
        "room_logic_checksum": world.room_logic_checksum,
        "room_shuffle_layout": json.dumps(
            {"_" + k: "_" + v for k, v in world.room_layout.items()},
            separators=(",", ":"),
        ),
        "room_shuffle_exits": json.dumps(connections, separators=(",", ":")),
        "room_shuffle_disabled_exits": json.dumps(disabled, separators=(",", ":")),
    }


def port_number(port):
    return f"{dict(M=0, R=1, L=2, D=4, U=8)[port[0]] * 16 + int(port[1:]):02X}"
