"""import screen rules into AP entrances, items and room events"""

import ast
import logging
from time import perf_counter
from functools import lru_cache
from types import SimpleNamespace
from collections import Counter
import json
import pkgutil
import re
from itertools import product, chain

from BaseClasses import Region, Entrance
from .Constants import *
from . import Locations
from .RoomShuffle import active_ports, room_connections

logger = logging.getLogger(__name__)


PALACES = dict(
    zip(
        (f"Palc{x}" for x in "ABCDEFGH"),
        (
            REGION_PARAPA_PALACE,
            REGION_MIDORO_PALACE,
            REGION_ISLAND_PALACE,
            REGION_MAZE_PALACE,
            REGION_PALACE_ON_THE_SEA,
            REGION_THREE_EYE_PALACE,
            REGION_GREAT_PALACE,
            REGION_DRAGMIRE_TOWER,
        ),
    )
)
KEYS = dict(
    zip(
        (f"Palc{x}" for x in "ABCDEF"),
        (KEY_PARAPA, KEY_MIDORO, KEY_ISLAND, KEY_MAZE, KEY_SEA, KEY_THREE_EYE),
    )
)
ABILITIES = {
    "Glove": ITEM_GLOVE,
    "Bracelet": ITEM_BRACELET,
    "Downstab": SKILL_STAB_DOWN,
    "Upstab": SKILL_STAB_UP,
    "Jump": SPELL_JUMP,
    "Fairy": SPELL_FAIRY,
    "Cucco": SPELL_FAIRY,
    "Hammer": ITEM_HAMMER,
    "Boots": ITEM_BOOTS,
    "Raft": ITEM_RAFT,
    "Flute": ITEM_FLUTE,
    "Cross": ITEM_CROSS,
    "MagicKey": ITEM_KEY,
    "Candle": ITEM_CANDLE,
    "Fire": SPELL_FIRE,
    "Reflect": SPELL_REFLECT,
    "Thunder": SPELL_THUNDER,
    "Spell": SPELL_ENIGMA,
    "Shield": ITEM_SHIELD,
    "Book": ITEM_BOOK,
    "RescueFairy": ITEM_RESCUE_FAIRY,
    "Trophy": ITEM_TROPHY,
    "Mirror": ITEM_MIRROR,
    "Flower": ITEM_FLOWER,
    "Child": ITEM_CHILD,
    "Mask": ITEM_MASK,
    "Note": ITEM_NOTE,
}


def conjunction(*values):
    values = tuple(v for v in values if v is not True)
    return (
        False
        if False in values
        else values[0] if len(values) == 1 else ("and", *values) if values else True
    )


def disjunction(*values):
    values = tuple(v for v in values if v is not False)
    return (
        True
        if True in values
        else values[0] if len(values) == 1 else ("or", *values) if values else False
    )


class RoomRule:
    def __init__(self, expression, player):
        self.expression, self.player = expression, player

    def __call__(self, state):
        def evaluate(expr):
            if isinstance(expr, bool):
                return expr
            op, *args = expr
            if op == "has":
                return state.has(args[0], self.player, args[1])
            if op == "region":
                return state.can_reach_region(args[0], self.player)
            if op == "count":
                return sum(state.has(i, self.player) for i in args[0]) >= args[1]
            if op == "regions":
                return (
                    sum(state.can_reach_region(i, self.player) for i in args[0])
                    >= args[1]
                )
            return (
                all(evaluate(a) for a in args)
                if op == "and"
                else any(evaluate(a) for a in args)
            )

        return evaluate(self.expression)

    def map_expression(self, state, compile_rule=None):
        from .MapLogic import Expression

        def convert(expr):
            if isinstance(expr, bool):
                return expr
            op, *args = expr
            if op == "has":
                return state.has(args[0], self.player, args[1])
            if op == "region":
                return state.can_reach_region(args[0], self.player)
            if op == "count":
                return sum(state.has(i, self.player) for i in args[0]) >= args[1]
            if op == "regions":
                return (
                    sum(state.can_reach_region(i, self.player) for i in args[0])
                    >= args[1]
                )
            result = True if op == "and" else False
            for a in args:
                result = Expression("&" if op == "and" else "|", result, convert(a))
            return result

        return convert(self.expression)


@lru_cache(maxsize=512)
def _rule_ast(value):
    text = value.replace("Rescue Fairy", "RescueFairy").replace("Magic Key", "MagicKey")
    text = re.sub(r"\bAND\b", "and", text)
    text = re.sub(r"\bOR\b", "or", text)
    return ast.parse(text, mode="eval").body


def parse_rule(value, world):
    if value in (None, "", "Not declared"):
        return False
    if isinstance(value, bool):
        return value
    if value == "No stated requirement":
        return True
    if value == "Defeat all defeatable enemies":
        return True  # sword combat has no item requirement yet
    if value in ABILITIES:
        return ("has", ABILITIES[value], 1)
    if value == "KakusuCount >= KakusuRequiredCount":
        return (
            "regions",
            tuple(
                f"RoomItem:{r['id']}:{i['id']}"
                for r in world.room_catalog["rooms"].values()
                for i in r["items"]
                if re.fullmatch(r"Kakusu\d{3}", i["object"])
            ),
            world.options.kakusu_required_count.value,
        )
    special = {
        "CrystalCount >= RequiredCrystalCount": (
            "count",
            tuple(CRYSTAL_ITEMS),
            world.options.crystals_required_count.value,
        ),
        "QuestNewKasuto == 1 OR MagicContainers >= MaxMagicContainers - 1": True,
        "TaloState == 1": ("region", event_name("TownA_75:talo_ready")),
        "Mask AND ScroblinState >= 2": conjunction(
            ("has", ITEM_MASK, 1), ("region", "Room:TownB_42:npc")
        ),
    }
    if value in special:
        return special[value]
    node = _rule_ast(value)

    def visit(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, bool):
            return node.value
        if isinstance(node, ast.BoolOp):
            fn = conjunction if isinstance(node.op, ast.And) else disjunction
            return fn(*(visit(v) for v in node.values))
        if isinstance(node, ast.Name):
            if node.id == "HardLogic":
                return bool(world.options.hard_logic_tricks.value)
            if node.id in ("Quest1", "Quest2"):
                return world.options.starting_quest.value == int(node.id[-1])
            if node.id.startswith("SpellSequence"):
                seq = world.spell_sequences[node.id[-2:]]
                return conjunction(*(("has", spell, 1) for spell in seq))
            if node.id in ABILITIES:
                return ("has", ABILITIES[node.id], 1)
        raise ValueError(f"Unsupported room rule: {value!r}")

    return visit(node)


def entrance_name(rid, port, mask=0, departure=False):
    return f"Room:{rid}:{port}:{mask}:{'out' if departure else 'in'}"


def event_name(eid):
    return "RoomEvent:" + eid


def port_number(port):
    return f"{dict(M=0, R=1, L=2, D=4, U=8)[port[0]] * 16 + int(port[1:]):02X}"


def effective_paths(catalog, room):
    paths = {(p["origin"], p["target"], p.get("line")): dict(p) for p in room["paths"]}
    for edit in catalog["logic_edits"]:
        if edit["room"] != room["id"]:
            continue
        key = (edit["origin"], edit["target"], edit.get("line"))
        previous = paths.get(key, {})
        paths[key] = {
            **previous,
            **edit,
            "events": sorted(
                set(previous.get("events", [])) | set(edit.get("events", []))
            ),
        }
    return list(paths.values())


def rule_for_path(world, room, path):
    expr = parse_rule(path.get("rule"), world)
    lighting = path.get("lighting", "none")
    if lighting not in ("none", "unreviewed"):
        light = disjunction(("has", ITEM_CANDLE, 1), ("has", SPELL_FIRE, 1))
        threshold = {"light": 99, "moderate": 1, "hard": 2}[lighting]
        expr = conjunction(
            expr,
            disjunction(light, world.options.dark_room_difficulty.value >= threshold),
        )
    if lighting == "unreviewed":
        expr = False
    for eid in path.get("events", []):
        expr = conjunction(expr, ("region", event_name(eid)))
    ports = {p["id"]: p for p in room["exits"]}
    target = ports.get(path["target"], {})
    origin = ports.get(path["origin"], {})
    for gate in (
        target.get("access"),
        (
            origin.get("access")
            if origin.get("access", {}).get("both_directions")
            else None
        ),
    ):
        if gate:
            expr = conjunction(
                expr,
                parse_rule(gate.get("rule", True), world),
                *(("region", event_name(eid)) for eid in gate.get("events", [])),
            )
    if room["id"] == "TownA_54" and path["target"] == "M0":
        expr = False  # you arrive here, but can't leave through it
    if path.get("states"):
        expr = conjunction(expr, ("state", room["id"], tuple(path["states"])))
    if path.get("state_change"):
        expr = conjunction(expr, ("change", event_name(path["state_change"])))
    return expr


def state_node(phase, name):
    return f"RoomState:{phase}|{name}"


class StateRule:
    """a rule whose requirements must all be met in the same block-push state"""

    def __init__(self, rule, phase, aliases):
        self.rule, self.phase, self.aliases = rule, phase, aliases

    def remap(self, name):
        return state_node(self.phase, self.aliases.get(name, name))

    def view(self, state):
        return SimpleNamespace(
            has=state.has,
            count=state.count,
            can_reach_region=lambda name, player: state.can_reach_region(
                self.remap(name), player
            ),
        )

    def __call__(self, state):
        return self.rule(self.view(state))

    def map_expression(self, state, compile_rule):
        return compile_rule(self.rule)(self.view(state))


def expand_states(world, graph, known=frozenset()):
    """copy the graph once per combination of block-push states. stateless nodes only serve checks and hints."""
    rooms = world.room_catalog["rooms"]
    quest = getattr(
        getattr(getattr(world, "options", None), "starting_quest", None), "value", None
    )
    events = {
        event_name(e["id"]): (rid, e)
        for rid, r in rooms.items()
        for e in r.get("events", [])
        if e.get("from_state")
        and (quest is None or f"{quest:02X}" in r.get("quests", "0102"))
    }
    families = {}
    for rid, e in events.values():
        families.setdefault(rid, set()).update((e["from_state"], e["to_state"]))
    if not families:
        return graph
    dimensions = sorted(families)
    initial = []
    for rid in dimensions:
        targets = {e["to_state"] for r, e in events.values() if r == rid}
        roots = families[rid] - targets
        if len(roots) != 1:
            raise ValueError(f"Room states need one initial state: {rid}")
        initial.append(roots.pop())
    phases = list(product(*(sorted(families[r]) for r in dimensions)))
    indices = {phase: i for i, phase in enumerate(phases)}
    world.room_state_phases = [dict(zip(dimensions, phase)) for phase in phases]
    aliases = {}
    native = getattr(world, "room_native_graph", None)
    if native is None:
        native = [
            (r.name, e.connected_region.name, e.access_rule)
            for r in world.multiworld.get_regions(world.player)
            for e in r.exits
            if e.connected_region
        ]
        world.room_native_graph = native
    for source, _, _ in graph:
        if not source.startswith(("Room:", "RoomItem:", "RoomEvent:", "Overworld:")):
            aliases[source] = world.multiworld.get_region(source, world.player).name
    canonical = lambda name: aliases.get(name, name)
    origin = world.multiworld.get_region(world.origin_region_name, world.player).name
    result = [(origin, state_node(indices[tuple(initial)], origin), True)]
    persistent = {
        n
        for edge in graph
        for n in edge[:2]
        if n.startswith(("RoomEvent:", "RoomItem:")) or n == "Room:TownB_42:npc"
    }

    # pushes are tracked in the state, so a push done on another branch doesn't count here
    def occurred(rid, event, current):
        visited, pending = set(), [event["to_state"]]
        while pending:
            position = pending.pop()
            if position == current:
                return True
            if position in visited:
                continue
            visited.add(position)
            pending.extend(
                e["to_state"]
                for r, e in events.values()
                if r == rid and e["from_state"] == position
            )
        return False

    def expression(expr, positions, phase):
        if isinstance(expr, bool):
            return expr
        op, *args = expr
        if op == "state":
            return positions[args[0]] in args[1]
        if op == "change":
            return True  # the travel edge below carries this state change
        if op == "region":
            if args[0] in events:
                rid, event = events[args[0]]
                return occurred(rid, event, positions[rid])
            return (op, state_node(phase, canonical(args[0])))
        if op == "regions":
            return (
                op,
                tuple(state_node(phase, canonical(n)) for n in args[0]),
                args[1],
            )
        if op in ("and", "or"):
            fn = conjunction if op == "and" else disjunction
            return fn(*(expression(a, positions, phase) for a in args))
        return expr

    def change_in(expr):
        if isinstance(expr, bool) or callable(expr):
            return None
        if expr[0] == "change":
            return expr[1]
        if expr[0] in ("and", "or"):
            return next((c for a in expr[1:] if (c := change_in(a))), None)
        return None

    for phase, positions in enumerate(world.room_state_phases):
        for source, target, expr in [*native, *graph]:
            source, target = canonical(source), canonical(target)
            rule = (
                StateRule(expr, phase, aliases)
                if callable(expr)
                else expression(expr, positions, phase)
            )
            if rule is False:
                continue
            change = change_in(expr)
            trigger = events.get(target) or events.get(change)
            if trigger and (
                target in events or positions[trigger[0]] == trigger[1]["from_state"]
            ):
                rid, event = trigger
                if positions[rid] != event["from_state"]:
                    continue
                after = dict(positions, **{rid: event["to_state"]})
                next_phase = indices[tuple(after[r] for r in dimensions)]
                transition = state_node(
                    next_phase, event_name(event["id"]) + ":via:" + source
                )
                result.append((state_node(phase, source), transition, rule))
                result.append(
                    (
                        transition,
                        state_node(next_phase, source if target in events else target),
                        True,
                    )
                )
                result.append(
                    (transition, state_node(next_phase, event_name(event["id"])), True)
                )
                for name in sorted(persistent):
                    result.append(
                        (
                            state_node(phase, name),
                            state_node(next_phase, name),
                            ("region", transition),
                        )
                    )
            else:
                result.append(
                    (state_node(phase, source), state_node(phase, target), rule)
                )
    projected = {
        (n, n.split("|", 1)[1])
        for edge in result
        for n in edge[:2]
        if n not in known
        and n.startswith("RoomState:")
        and n.split("|", 1)[1] != origin
    }
    result.extend((source, target, True) for source, target in sorted(projected))
    return result


def exit_edge(world, rooms, context, connections, rid, pid, mask):
    """the travel edge from a departure port to wherever its exit now leads (or None)"""
    destination = connections.get("_" + rid + port_number(pid))
    if not destination:
        return None
    target_room = destination[1:-2]
    target_meta = next(
        p
        for p in active_ports(rooms[target_room])
        if port_number(p["id"]) == destination[-2:]
    )
    target_mask = mask if context[target_room] == context[rid] else 0
    return (
        entrance_name(rid, pid, mask, True),
        entrance_name(target_room, target_meta["id"], target_mask),
        parse_rule(target_meta.get("entry_requires", True), world),
    )


def quest_rooms(world):
    catalog, quest = world.room_catalog, world.options.starting_quest.value
    rooms = {
        rid: r
        for rid, r in catalog["rooms"].items()
        if f"{quest:02X}" in r.get("quests", "0102")
    }
    inverse = {content: position for position, content in world.room_layout.items()}
    return rooms, {rid: inverse.get(rid, rid).split("_")[0] for rid in rooms}


class SplicedGraph:
    """exit-free planning graph plus the current exit edges"""

    def __init__(self, base, extra):
        self.base, self.extra, self.more = base, extra, None


def exit_free_base(world):
    """planning graph without exit edges"""
    graph, checks = apply_room_logic(world, planning=True, exit_edges=False)
    return SimpleNamespace(graph=graph, checks=checks, built=None, nodes=None)


def planning_graph(world):
    """apply_room_logic(world, planning=True), rebuilding only the exit edges when room_exits change"""
    base = getattr(world, "_exit_free", None)
    if base is None:
        return apply_room_logic(world, planning=True)
    rooms, context = quest_rooms(world)
    connections, _ = room_connections(world)
    edges = [
        edge
        for rid, room in rooms.items()
        for pid in (p["id"] for p in active_ports(room))
        if (edge := exit_edge(world, rooms, context, connections, rid, pid, 0))
        and edge[2] is not False
    ]
    # exit edges can be expanded separately, they touch no events or items
    if base.nodes is None:
        base.nodes = {n for edge in base.graph for n in edge[:2]}
    native, world.room_native_graph = getattr(world, "room_native_graph", None), []
    try:
        extra = expand_states(world, edges, base.nodes)
    finally:
        world.room_native_graph = native
    return SplicedGraph(base, extra), base.checks


def apply_room_logic(world, planning=False, exit_edges=True):
    """use the room viewer's rules for check access.

    arrival and departure are separate nodes, so a switch can't open itself from the wrong side.
    exit_edges=False leaves out exit edges, for planning_graph to add.
    """
    catalog = world.room_catalog
    quest = world.options.starting_quest.value
    rooms = {
        rid: r
        for rid, r in catalog["rooms"].items()
        if f"{quest:02X}" in r.get("quests", "0102")
    }
    assignment = world.room_layout
    inverse = {content: position for position, content in assignment.items()}
    context = {rid: inverse.get(rid, rid).split("_")[0] for rid in rooms}
    doors = {}
    for rid, room in rooms.items():
        for door in room.get("doors", []):
            if door["kind"] == "key" and context[rid] in KEYS:
                doors.setdefault(context[rid], []).append(door["id"])
    if any(len(ids) > 8 for ids in doors.values()):
        raise ValueError(
            "Room shuffle puts more than eight key doors in one palace; reroll this layout."
        )
    bits = {ctx: {d: 1 << i for i, d in enumerate(ids)} for ctx, ids in doors.items()}
    world.room_key_counts = {KEYS[ctx]: len(ids) for ctx, ids in doors.items()}
    remove_magical_key = bool(world.options.remove_magical_key.value)
    nodes = {}
    graph = []
    checks = []
    if hasattr(world, "procedural_overworld"):
        from .ProceduralOverworld import load_catalog

        for source, (target, target_port) in load_catalog()[
            "dynamic_connections"
        ].items():
            rid, pid = source.split(":")
            port = next(p for p in catalog["rooms"][rid]["exits"] if p["id"] == pid)
            port.update(room=target, exit=port_number(target_port), outside=False)
    connections, disabled = room_connections(world)
    procedural = hasattr(world, "procedural_overworld")
    surface_arrivals, surface_departures = {}, {}
    if procedural:
        from .ProceduralOverworld import surface_graph, screen_links

        graph.extend(surface_graph(world))
        surface_arrivals, surface_departures = screen_links(world)
        world.room_native_graph = []

    def node(name):
        if name not in nodes:
            nodes[name] = SimpleNamespace(name=name, exits=[])
        return nodes[name]

    def connect(source, target, expression=True):
        if expression is False:
            return
        graph.append((source, target, expression))
        node(source)
        node(target)

    def masks(rid):
        return range(1 if planning is True else 1 << len(bits.get(context[rid], {})))

    def door_rule(rid, path, mask):
        key_doors = [d for d in rooms[rid].get("doors", []) if d["kind"] == "key"]
        crossing = path.get("doors", [] if not key_doors else None)
        if crossing is None:
            return mask, False
        if planning is True:
            return 0, True
        ctx = context[rid]
        if crossing and ctx not in KEYS:
            return mask, True if remove_magical_key else ("has", ITEM_KEY, 1)
        for d in crossing:
            if d not in bits.get(ctx, {}):
                raise ValueError(f"Unknown key door in {rid}: {d}")
            mask |= bits[ctx][d]
        return mask, (
            disjunction(("has", ITEM_KEY, 1), ("has", KEYS[ctx], mask.bit_count()))
            if crossing
            else True
        )

    for rid, room in rooms.items():
        paths = effective_paths(catalog, room)
        ports = {p["id"]: p for p in active_ports(room)}
        constraints = room.get("shuffle_constraints", {})
        permitted_arrivals = constraints.get("entrances", list(ports))
        for event in room.get("events", []):
            node(event_name(event["id"]))
        if rid == "TownB_42":
            node("Room:TownB_42:npc")
        for mask in masks(rid):
            for pid, port in ports.items():
                arrival = entrance_name(rid, pid, mask)
                departure = entrance_name(rid, pid, mask, True)
                node(arrival)
                node(departure)
                turn_back = rule_for_path(
                    world, room, {"origin": pid, "target": pid, "rule": True}
                )
                if room.get("shuffle_constraints", {}).get("exit_only") and pid == "L0":
                    turn_back = conjunction(
                        turn_back, ("region", event_name(rid + ":boss_defeated"))
                    )
                connect(arrival, departure, turn_back)
                if rid == "TownB_42":
                    connect(arrival, "Room:TownB_42:npc", ("has", ITEM_MASK, 1))
                # connections come from the vanilla position occupied by this room
                position = inverse.get(rid, rid)
                stock = next(
                    (p for p in rooms[position]["exits"] if p["id"] == pid), None
                )
                source_exit = "_" + rid + port_number(pid)
                edge = (
                    exit_edge(world, rooms, context, connections, rid, pid, mask)
                    if exit_edges
                    else None
                )
                if edge:
                    connect(*edge)
                if procedural:
                    native_port = "_" + position + port_number(pid)
                    if pid in permitted_arrivals and mask == 0:
                        for surface, requirement in surface_arrivals.get(
                            native_port, []
                        ):
                            connect(
                                surface,
                                arrival,
                                conjunction(
                                    requirement,
                                    parse_rule(port.get("entry_requires", True), world),
                                ),
                            )
                    if stock and stock.get("outside") and source_exit not in disabled:
                        for surface in surface_departures.get(native_port, []):
                            connect(departure, surface)
                    # vanilla region names stay as read-only copies for quest rules
                    if mask == 0:
                        anchor = anchor_region(world, rooms[position])
                        if anchor:
                            connect(arrival, anchor)
                else:
                    if (
                        stock
                        and stock.get("outside")
                        and pid in permitted_arrivals
                        and mask == 0
                    ):
                        anchor = anchor_region(world, rooms[position])
                        graph.append(
                            (
                                anchor,
                                arrival,
                                parse_rule(port.get("entry_requires", True), world),
                            )
                        )
                    if stock and stock.get("outside") and source_exit not in disabled:
                        connect(departure, anchor_region(world, rooms[position]))
            for path in paths:
                if path["origin"] not in ports:
                    continue
                target = path["target"]
                is_event = target in {e["id"] for e in room.get("events", [])}
                if is_event:
                    event = next(e for e in room["events"] if e["id"] == target)
                    if path["origin"] not in event["origins"]:
                        continue
                next_mask, key_rule = door_rule(rid, path, mask)
                expression = conjunction(rule_for_path(world, room, path), key_rule)
                destination = (
                    entrance_name(rid, target, next_mask, True)
                    if target in ports
                    else event_name(target) if is_event else f"RoomItem:{rid}:{target}"
                )
                connect(
                    entrance_name(rid, path["origin"], mask), destination, expression
                )
    bind_locations(world, rooms, node, connect, masks, checks, True)
    graph = expand_states(world, graph)
    if not planning:
        # door masks that no route can produce don't need an AP region
        reachable = full_ability_reachability(world, graph)

        def impossible_mask(name):
            port = re.fullmatch(
                r"Room:[^:]+:[MLRDU]\d+:(\d+):(in|out)", name.split("|", 1)[-1]
            )
            return port and int(port[1]) != 0 and name not in reachable

        graph = [
            edge for edge in graph if not any(impossible_mask(n) for n in edge[:2])
        ]
        # gameplay uses per-state ports. drop links to stateless ports, except real check parents
        check_parents = {target for _, target in checks}
        graph = [
            edge
            for edge in graph
            if not (
                edge[0].startswith("RoomState:")
                and edge[1].startswith("Room:")
                and edge[1] not in check_parents
                and edge[1] != "Room:TownB_42:npc"
            )
        ]
        originals = list(world.multiworld.get_regions(world.player))
        dropped = []
        if procedural or hasattr(world, "room_state_phases"):
            for region in originals:
                for edge in region.exits:
                    if edge.connected_region:
                        edge.connected_region.entrances.remove(edge)
                region.exits.clear()
            # drop regions an earlier apply added, so a rebuild orders regions (and map markers) like a fresh one
            cache = world.multiworld.regions.region_cache[world.player]
            dropped = [
                cache.pop(name)
                for name in getattr(world, "room_added_regions", ())
                if name in cache
            ]
            originals = [r for r in originals if r.name in cache]
        nodes = {r.name: r for r in originals}
        world.room_added_regions = []

        def real_node(name):
            if name not in nodes:
                nodes[name] = Region(name, world.player, world.multiworld)
                world.multiworld.regions.append(nodes[name])
                world.room_added_regions.append(name)
            return nodes[name]

        for source, target, expr in graph:
            parent = real_node(source)
            edge = Entrance(
                world.player, f"{source} -> {target} #{len(parent.exits)}", parent
            )
            parent.exits.append(edge)
            edge.connect(real_node(target))
            edge.access_rule = expr if callable(expr) else RoomRule(expr, world.player)
        world.room_nodes = nodes
        bind_locations(
            world, rooms, real_node, connect, masks, [], False, add_paths=False
        )
        stranded = [loc.name for region in dropped for loc in region.locations]
        if stranded:
            raise ValueError(
                "Room logic rebuild left locations in dropped regions: "
                + ", ".join(stranded[:8])
            )
    return graph, checks


def anchor_region(world, room):
    if room["area"] in PALACES:
        if room["id"] == "PalcG_3C":
            return world.dungeon_to_parent[REGION_GREAT_PALACE]
        return PALACES[room["area"]]
    anchor = getattr(world, "cave_anchors", {}).get(room["id"], room["ap_anchor"])
    if anchor in TOWN_TO_REGION.values():
        content = next(t for t, r in TOWN_TO_REGION.items() if r == anchor)
        return TOWN_TO_REGION[world.town_position.get(content, content)]
    return anchor


def bind_locations(
    world, rooms, node, connect, masks, checks, planning, add_paths=True
):
    data = json.loads(pkgutil.get_data(__package__, "data/zalia_data.json"))
    for entry in data["locations"]:
        name = Locations.LOCATION_NAME_ALIASES.get(
            entry["description"], entry["description"]
        )
        try:
            loc = world.multiworld.get_location(name, world.player)
        except KeyError:
            continue
        rid = entry["room_name"].lstrip("_")
        if rid not in rooms:
            continue
        target = rooms[rid]["ap_locations"].get(str(entry["location_num"]))
        if target is None:
            raise ValueError(f"No authored room target for AP location {name} in {rid}")
        destination = node(f"RoomItem:{rid}:{target}")
        if add_paths and target in ("skill_reward", "wise_man_reward"):
            for mask in masks(rid):
                for port in active_ports(rooms[rid]):
                    connect(entrance_name(rid, port["id"], mask), destination.name)
        checks.append((loc.name, destination.name))
        if planning:
            continue
        loc.parent_region.locations.remove(loc)
        loc.parent_region = destination
        destination.locations.append(loc)
        # the room graph now handles access. RoomRule keeps the item-placement limits
        loc.access_rule = RoomRule(True, world.player)
    for index, (area, palace) in enumerate(PALACES.items()):
        if index >= 7:
            continue
        boss_room = (
            "PalcA_0D",
            "PalcB_14",
            "PalcC_0E",
            "PalcD_0D",
            "PalcE_06",
            "PalcF_16",
            "PalcG_35",
        )[index]
        boss_room = world.room_layout.get(boss_room, boss_room)
        event = node(event_name(boss_room + ":boss_defeated"))
        names = ([PALACE_CRYSTAL[palace][1]] if palace in PALACE_CRYSTAL else []) + [
            PALACE_BOSS_ITEM[palace]
        ]
        for name in names:
            try:
                loc = world.multiworld.get_location(name, world.player)
            except KeyError:
                continue
            checks.append((loc.name, event.name))
            if planning:
                continue
            loc.parent_region.locations.remove(loc)
            loc.parent_region = event
            event.locations.append(loc)
            loc.access_rule = RoomRule(
                True, world.player
            )  # combat is based on the boss-defeated event
    victory = world.multiworld.get_location("Victory", world.player)
    if world.options.starting_quest.value == 1:
        region = node(event_name("PalcG_36:boss_defeated"))
    else:
        region = node(entrance_name("PalcH_22", "L0"))
    checks.append((victory.name, region.name))
    if planning:
        return
    victory.parent_region.locations.remove(victory)
    victory.parent_region = region
    region.locations.append(victory)
    victory.access_rule = RoomRule(
        (
            True
            if world.options.starting_quest.value == 1
            else conjunction(
                ("has", ITEM_BOTTLE, 1),
                ("has", SPELL_SUMMON, 1),
                (
                    "count",
                    tuple(CRYSTAL_ITEMS),
                    world.options.crystals_required_count.value,
                ),
            )
        ),
        world.player,
    )


@lru_cache(maxsize=1)
def native_locations():
    return json.loads(pkgutil.get_data(__package__, "data/zalia_data.json"))[
        "locations"
    ]


def full_ability_reachability(
    world,
    graph,
    check_keys=False,
    cut=None,
    empty=False,
    cuts=(),
    frontier=None,
    resume=None,
):
    """reachability with all pool items, but locked items only at their real spot.

    the real overworld entrances are included, so a fixed spell can't open its own relocated room.
    cut=(rule, zones) ignores edges with that rule inside zones, cuts lists several.
    empty=True: starting inventory only.
    frontier: dict that records where a search stopped. resume: continue from a frontier made
    with more cuts (exact, since rules only open as reach grows).
    """
    from collections import defaultdict, deque

    more = {}
    if isinstance(graph, SplicedGraph):
        if graph.base.built is None:
            graph.base.built = build_adjacency(world, graph.base.graph)
        aliases, adjacency, rules = graph.base.built
        if graph.more is None:
            graph.more = build_adjacency(world, graph.extra, rules, native=False)[1]
        more = graph.more
    elif (cached := getattr(world, "_reach_adjacency", None)) is not None and cached[
        0
    ] is graph:
        _, aliases, adjacency, rules = cached
    else:
        aliases, adjacency, rules = build_adjacency(world, graph)
        # reused while the same graph object comes back. graphs are never changed in place
        world._reach_adjacency = (graph, aliases, adjacency, rules)
    skips = defaultdict(list)  # compiled rule -> zone sets where its edges are cut
    for expression, zones in ([cut] if cut else []) + list(cuts):
        if expression in rules:
            skips[rules[expression]].append(zones)
    canonical = lambda name: aliases.get(name, name)
    if resume:
        reachable = set(resume["reachable"])
        pending = deque(resume["skipped"] | resume["blocked"])
    else:
        reachable = {
            world.multiworld.get_region(world.origin_region_name, world.player).name
        }
        pending = deque(reachable)
    sources = {}
    for entry in native_locations():
        name = Locations.LOCATION_NAME_ALIASES.get(
            entry["description"], entry["description"]
        )
        try:
            loc = world.multiworld.get_location(name, world.player)
        except KeyError:
            continue
        if loc.item is None:
            continue
        rid = entry["room_name"].lstrip("_")
        target = world.room_catalog["rooms"][rid]["ap_locations"][
            str(entry["location_num"])
        ]
        guard = lambda state: True
        sources.setdefault(loc.item.name, []).append(
            (f"RoomItem:{rid}:{target}", guard)
        )
    for item, rid in zip(
        CRYSTAL_ITEMS,
        ("PalcA_0D", "PalcB_14", "PalcC_0E", "PalcD_0D", "PalcE_06", "PalcF_16"),
    ):
        rid = world.room_layout.get(rid, rid)
        sources[item] = [(event_name(rid + ":boss_defeated"), lambda state: True)]
    supply = Counter(
        i.name for i in world.multiworld.itempool if i.player == world.player
    )
    supply.update(i.name for i in world.multiworld.precollected_items[world.player])
    start = Counter(i.name for i in world.multiworld.precollected_items[world.player])

    class AllAbilities:
        def count(self, item, player):
            if empty:
                return start[item]
            if not check_keys:
                return 999
            return supply[item] + sum(
                node in reachable and guard(self)
                for node, guard in sources.get(item, [])
            )

        def has(self, item, player, count=1):
            return self.count(item, player) >= count

        def can_reach_region(self, name, player):
            return canonical(name) in reachable

    state = AllAbilities()
    blocked, skipped, grew = set(), set(), False
    while pending:
        current = pending.popleft()
        for target, rule in chain(adjacency[current], more.get(current, ())):
            if target in reachable:
                continue
            if skips and rule in skips:
                ends = current.split("|")[-1], target.split("|")[-1]
                if any(ends[0] in zones and ends[1] in zones for zones in skips[rule]):
                    skipped.add(current)
                    continue
            if rule(state):
                reachable.add(target)
                pending.append(target)
                grew = True
            else:
                blocked.add(current)
        # rules only open as reachability grows, so retry blocked nodes once per round, not per new node
        if not pending and grew:
            pending.extend(blocked)
            blocked.clear()
            grew = False
    if frontier is not None:
        frontier.update(reachable=reachable, skipped=skipped, blocked=blocked)
    return reachable


def build_adjacency(world, graph, rules=None, native=True):
    from collections import defaultdict

    aliases = {}
    for source, _, _ in graph:
        if not source.startswith(
            ("Room:", "RoomItem:", "RoomEvent:", "RoomState:", "Overworld:")
        ):
            aliases[source] = world.multiworld.get_region(source, world.player).name
    adjacency = defaultdict(list)
    if (
        native
        and not hasattr(world, "procedural_overworld")
        and not hasattr(world, "room_state_phases")
    ):
        for region in world.multiworld.get_regions(world.player):
            for entrance in region.exits:
                if entrance.connected_region:
                    adjacency[region.name].append(
                        (entrance.connected_region.name, entrance.access_rule)
                    )
    rules = {} if rules is None else rules  # one compiled rule per distinct expression
    for source, target, expression in graph:
        if not callable(expression):
            rule = rules.get(expression)
            if rule is None:
                rule = rules[expression] = RoomRule(expression, world.player)
            expression = rule
        adjacency[aliases.get(source, source)].append(
            (aliases.get(target, target), expression)
        )
    return aliases, adjacency, rules


def opening_checks(world, graph, checks):
    """Unlocked checks reachable with only the starting inventory."""
    reachable = full_ability_reachability(world, graph, empty=True)
    found = []
    for name, target in checks:
        loc = world.multiworld.get_location(name, world.player)
        if target in reachable and loc.address is not None and not loc.locked:
            found.append(name)
    return found


def connection_failure(world, full=True, gates=False, opening=False):
    """check the current exits.

    full=False (each swap batch): all abilities and expedition gates.
    full=True: also every gate (with gates=True), key budgets and fixed rewards.
    opening=True: also require two starting checks for procedural maps
    (rough count on every check, exact keyed count on full checks).
    """
    try:
        graph, checks = planning_graph(world)
    except ValueError as exc:
        return [str(exc)], None, None
    reachable = full_ability_reachability(world, graph)
    failure = [name for name, target in checks if target not in reachable]
    if failure:
        return failure, None, None
    if (
        opening
        and hasattr(world, "procedural_overworld")
        and len(opening_checks(world, graph, checks)) < 2
    ):
        return (
            ["Procedural start has fewer than two immediately available checks"],
            None,
            None,
        )
    if hasattr(world, "procedural_overworld") and (gates or not full):
        # unkeyed gate audit, so rewiring can't make a surface gate pointless
        from .ProceduralOverworld import audit_gates

        try:
            audit_gates(
                world,
                graph,
                checks,
                check_keys=False,
                reachable=reachable,
                expeditions_only=not full,
            )
        except ValueError as exc:
            return [str(exc)], None, None
    if not full:
        return [], None, None
    keyed, checks = apply_room_logic(world, planning="keys")
    attainable = full_ability_reachability(world, keyed, check_keys=True)
    failure = [name for name, target in checks if target not in attainable]
    # exact opening count. the unkeyed count above can only overestimate
    if (
        not failure
        and opening
        and hasattr(world, "procedural_overworld")
        and len(opening_checks(world, keyed, checks)) < 2
    ):
        failure = ["Procedural start has fewer than two immediately available checks"]
    return failure, keyed, checks


def validate_and_apply(world, connections=True):
    """connections=False keeps stock exits, so terrain can be ranked before the costly swap pass."""
    started = perf_counter()
    logger.info(
        "Z2: World Gen [P%s] Building authored room traversal baseline...", world.player
    )
    from .RoomShuffle import (
        generate_layout,
        validate_layout,
        generate_connections,
        validate_connections,
        stock_connections,
    )

    recorded = getattr(world.multiworld, "re_gen_passthrough", {}).get("ZALiA")
    saved = world.room_layout
    world.room_layout, world.room_exits = (
        {},
        None,
    )  # exits from an earlier call belong to its layout
    vanilla, checks = apply_room_logic(world, planning=True)
    reachable = full_ability_reachability(world, vanilla)
    missing = [name for name, target in checks if target not in reachable]
    if missing:
        raise ValueError(
            "Saved room logic has unreachable vanilla targets: " + ", ".join(missing)
        )
    # keep vanilla one-way links and reachable sides. item, light, key and event rules move with the rooms
    for rid, room in world.room_catalog["rooms"].items():
        ports = {e["id"] for e in active_ports(room)}
        room["shuffle_routes"] = sorted(
            {
                (p["origin"], p["target"], len(p.get("doors", [])))
                for p in effective_paths(world.room_catalog, room)
                if p["origin"] in ports
                and p["target"] in ports
                and p.get("rule") not in (None, False, "", "Not declared")
            }
        )
        room["shuffle_arrivals"] = sorted(
            p for p in ports if entrance_name(rid, p) in reachable
        )
    from collections import defaultdict

    adjacency = defaultdict(set)
    nondungeon = {
        rid
        for rid, r in world.room_catalog["rooms"].items()
        if not r["area"].startswith("Palc")
    }
    for rid in nondungeon:
        for p in world.room_catalog["rooms"][rid]["exits"]:
            if p.get("room") in nondungeon:
                adjacency[rid].add(p["room"])
                adjacency[p["room"]].add(rid)
    remaining = set(nondungeon)
    while remaining:
        component, pending = set(), [remaining.pop()]
        while pending:
            rid = pending.pop()
            if rid in component:
                continue
            component.add(rid)
            pending.extend(adjacency[rid] - component)
        remaining -= component
        anchors = {
            anchor_region(world, world.room_catalog["rooms"][rid]) for rid in component
        }
        if len(anchors) > 1:
            for rid in component:
                room = world.room_catalog["rooms"][rid]
                ports = {p["id"] for p in active_ports(room)}
                room["shuffle_transport"] = tuple(
                    sorted(
                        (p["origin"], p["target"], repr(rule_for_path(world, room, p)))
                        for p in effective_paths(world.room_catalog, room)
                        if p["origin"] in ports and p["target"] in ports
                    )
                )
    if "small_keys" not in world.options.shuffled_items.value:
        native = json.loads(pkgutil.get_data(__package__, "data/zalia_data.json"))
        for entry in native["locations"]:
            name = Locations.LOCATION_NAME_ALIASES.get(
                entry["description"], entry["description"]
            )
            if re.match(r"P[1-6] Key", name):
                world.room_catalog["rooms"][entry["room_name"].lstrip("_")][
                    "shuffle_key_cache"
                ] = name[:2]
    restored = isinstance(recorded, dict) and "room_shuffle_layout" in recorded
    attempts = 1 if restored else 200
    failure = []
    logger.info(
        "Z2: World Gen [P%s] Checking room connections, keys and persistent events...",
        world.player,
    )
    for attempt in range(attempts):
        if attempt == 0 or attempt % 10 == 0:
            logger.info(
                "Z2: World Gen [P%s] Checking room layout %d/%d...",
                world.player,
                attempt + 1,
                attempts,
            )
        world.room_layout = (
            saved
            if restored
            else generate_layout(
                world.room_catalog,
                world.room_shuffle_settings,
                world.options.starting_quest.value,
                world._ut_seed + attempt,
            )
        )
        validate_layout(
            world.room_catalog,
            world.room_shuffle_settings,
            world.options.starting_quest.value,
            world.room_layout,
        )
        connection_seed = world._ut_seed + (
            recorded.get("room_shuffle_attempt", 0) if restored else attempt
        )
        if restored:
            value = recorded.get("room_shuffle_exits")
            world.room_exits = json.loads(value) if isinstance(value, str) else value
        elif not connections:
            world.room_exits, _ = stock_connections(world)
            world.room_connection_swaps = []
        else:
            world.room_exits = None
            try:
                # the swap pass only changes exits, so the rest of the planning graph is built once
                world._exit_free = exit_free_base(world)
            except ValueError:
                pass  # the full check below reports this error
            try:
                # Quest 1 checks cost about a fifth of Quest 2's, so it gets a larger budget
                world.room_exits = generate_connections(
                    world,
                    connection_seed,
                    lambda full: not connection_failure(world, full, full, True)[0],
                    max_checks=128 if world.options.starting_quest.value == 1 else 64,
                )
            finally:
                world._exit_free = None
        if world.room_exits is not None:
            validate_connections(world, world.room_exits, connection_seed)
        while True:
            failure, keyed, checks = connection_failure(world)
            swaps = getattr(world, "room_connection_swaps", []) if not restored else []
            if not failure or not swaps:
                break
            # safety net: batch checks already passed, so this only runs if the final state disagrees
            logger.warning(
                "Z2: World Gen [P%s] Repairing %d room-connection swaps.",
                world.player,
                (len(swaps) + 1) // 2,
            )
            for _ in range((len(swaps) + 1) // 2):
                world.room_exits.update(swaps.pop())
        if not failure:
            world.room_shuffle_attempt = attempt
            if hasattr(world, "procedural_overworld"):
                from .ProceduralOverworld import audit_gates

                logger.info(
                    "Z2: World Gen [P%s] Auditing item-gated routes...", world.player
                )
                world.procedural_gate_audit = audit_gates(world, keyed, checks)
            apply_room_logic(world)
            logger.info(
                "Z2: World Gen [P%s] Room traversal validated in %.2fs (layout attempt %d).",
                world.player,
                perf_counter() - started,
                attempt + 1,
            )
            return
        logger.debug(
            "Z2: World Gen [P%s] Room layout %d rejected: %s",
            world.player,
            attempt + 1,
            ", ".join(failure[:12]),
        )
    raise ValueError(
        "No traversable room shuffle layout after "
        + str(attempts)
        + " attempts. Blocked authored targets: "
        + ", ".join(failure[:12])
    )
