"""randomize local terrain/routes while retaining the vanilla progression boundaries"""

from collections import defaultdict, deque
from functools import lru_cache
import json
import logging
from time import perf_counter
import pkgutil
import random

logger = logging.getLogger(__name__)

# rules for these are about reaching the tile itself (Boots, Raft, Hammer, a fixed region), so they stay put
POSITIONAL_LOCATIONS = frozenset(
    (
        "PBag: Island N of Tantari Desert",
        "North Isl Container Piece location",
        "PBag: Sea Cave N end of Ruto Mtns",
        "Shoals above P4",
        "PBag: Sea cave N of Darunia",
        "Nabooru Bay Cave Container Piece location",
        "P5 Sea Container Piece location",
        "River Devil Lake Container Piece location",
        "VOD Container Piece location",
        "Kasuto-Lake shoals",
        "PBag: Island between Death Mtn and Royal Cemetery",
        "Death Mtn Shoals Container Piece location",
        "PBag: Secret desert tile S of P5",
        "PBag: Secret tile in VOD",
        "PBag: Dragmire shoals location",
        "PBag: Secret tile above North Castle",
        "PBag: Forest above Saria Lake",
    )
)


@lru_cache(maxsize=2)
def free_caves(quest):
    """dead-end entrances whose contents only need their AP region, so they can move between regions.

    Returns {native position: (region, rooms, locations)}.
    """
    from .ProceduralOverworld import load_catalog, connected_rooms
    from .Locations import LOCATION_NAME_ALIASES

    catalog = load_catalog()
    movable = json.loads(pkgutil.get_data(__package__, "data/overworld.json"))[
        "movable"
    ]
    rooms = json.loads(pkgutil.get_data(__package__, "data/room_logic.json"))["rooms"]
    data = json.loads(pkgutil.get_data(__package__, "data/zalia_data.json"))[
        "locations"
    ]
    sites = {s["old_pos"]: s for s in catalog["sites"]}
    components = list(connected_rooms(catalog, rooms, quest))
    result = {}
    for key, (_, anchors, quests, _, _) in movable.items():
        site = sites[int(key)]
        if f"{quest:02X}" not in quests[0] or len(anchors) != 1:
            continue
        network = next((c for c in components if c & set(site["rooms"])), None)
        if (
            network is None
            or sum(bool(network & set(s["rooms"])) for s in sites.values()) != 1
        ):
            continue
        names = tuple(
            LOCATION_NAME_ALIASES.get(e["description"], e["description"])
            for e in data
            if e["room_name"].lstrip("_") in network
        )
        if any(n in POSITIONAL_LOCATIONS or n.startswith("Kakusu") for n in names):
            continue
        result[int(key)] = (anchors[0], frozenset(network), names)
    return result


def cave_moves(packet, caves):
    """rooms and locations behind entrances that now open in another region"""
    rooms, locations = {}, {}
    for old, new in packet.get("entrances", {}).items():
        old, new = int(old, 16), int(new, 16)
        if old in caves and new in caves and caves[old][0] != caves[new][0]:
            rooms.update(dict.fromkeys(caves[old][1], caves[new][0]))
            locations.update(dict.fromkeys(caves[old][2], caves[new][0]))
    return rooms, locations


# same order as the game's area codes: West, Death Mountain, East, Maze Island
STYLE_OPTIONS = (
    "overworld_west_style",
    "overworld_death_mountain_style",
    "overworld_east_style",
    "overworld_maze_island_style",
)
LAND = (0x420, 0x424, 0x42C, 0x430, 0x438, 0x440)


def neighbors(pos):
    x, y = pos % 256, pos // 256
    return [
        y * 256 + x + dx + dy * 256
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))
        if 0 <= x + dx < 256 and 0 <= y + dy < 256
    ]


def components(solid):
    labels = [-1] * 65536
    label = 0
    for start in range(65536):
        if solid[start] or labels[start] >= 0:
            continue
        labels[start] = label
        queue = deque([start])
        while queue:
            for pos in neighbors(queue.popleft()):
                if not solid[pos] and labels[pos] < 0:
                    labels[pos] = label
                    queue.append(pos)
        label += 1
    return labels


def generate(catalog, seed, styles=None, climate=0, caves=()):
    """caves: free_caves() entrances, permuted across regions instead of within their area"""
    rng = random.Random(seed)
    styles = dict(styles or {i: 2 for i in range(1, 5)})
    if (
        set(styles) != {1, 2, 3, 4}
        or any(v not in range(3) for v in styles.values())
        or climate not in range(4)
    ):
        raise ValueError("Invalid overworld style or climate.")
    terrain, solid = catalog["terrain"][:], catalog["solid"][:]
    labels = components(solid)
    protected = set(catalog["protected"])
    candidates = [p for p in range(65536) if p not in protected]
    textures = {}
    palettes = (
        LAND,
        LAND,
        (0x438, 0x438, 0x438, 0x430, 0x430, 0x420),
        (0x424, 0x424, 0x424, 0x420, 0x420, 0x42C),
    )
    rng.shuffle(candidates)
    for pos in candidates:
        region = (catalog["area"][pos] & 255) + 1
        style = styles.get(region, 0)
        if style < 2:
            continue
        x, y = pos % 256, pos // 256
        cell = (region, x // 5, y // 5)
        if cell not in textures:
            textures[cell] = rng.choice(palettes[climate])
        land = textures[cell]
        adjacent = [n for n in neighbors(pos) if not solid[n]]
        if not adjacent or len({labels[n] for n in adjacent}) != 1:
            continue
        if solid[pos]:
            # grow only into a mountain bordered by one existing access area
            if rng.random() < 0.35 and all(
                catalog["area"][n] == catalog["area"][pos] for n in adjacent
            ):
                solid[pos], labels[pos] = 0, labels[adjacent[0]]
        elif rng.random() < 0.25:
            # only close this tile if a detour around it exists, so the area stays connected
            x, y = pos % 256, pos // 256
            local = {
                ny * 256 + nx
                for ny in range(max(0, y - 1), min(256, y + 2))
                for nx in range(max(0, x - 1), min(256, x + 2))
                if ny * 256 + nx != pos and not solid[ny * 256 + nx]
            }
            seen, queue = {adjacent[0]}, deque([adjacent[0]])
            while queue:
                for n in neighbors(queue.popleft()):
                    if n in local and n not in seen:
                        seen.add(n)
                        queue.append(n)
            if all(n in seen for n in adjacent):
                solid[pos] = 1
        if climate == 1:
            land = rng.choice(palettes[climate])
        terrain[pos] = 0x410 if solid[pos] else land
    groups = defaultdict(list)
    for value, signature in catalog["movable"].items():
        pos = int(value)
        approach = tuple(not solid[n] for n in neighbors(pos))
        if pos in caves:
            groups[("caves", json.dumps(signature[3:]), approach)].append(pos)
            continue
        if styles.get((catalog["area"][pos] & 255) + 1, 0) == 0:
            continue
        groups[(labels[pos], json.dumps(signature), approach)].append(pos)
    entrances = {}
    for positions in groups.values():
        if len(positions) < 2:
            continue
        rng.shuffle(positions)
        for old, new in zip(positions, positions[1:] + positions[:1]):
            entrances[f"{old:04X}"] = f"{new:04X}"
    original = catalog["terrain"]
    for old, new in entrances.items():
        terrain[int(new, 16)] = original[int(old, 16)]
    tiles = {
        f"{p:04X}": f"{terrain[p]:04X}{solid[p]}"
        for p in range(65536)
        if terrain[p] != original[p] or solid[p] != catalog["solid"][p]
    }
    packet = dict(
        version=1,
        catalog=catalog["source_hash"],
        tiles=tiles,
        entrances=entrances,
        styles={str(k): v for k, v in styles.items()},
        climate=climate,
    )
    validate(catalog, packet, caves)
    return packet


def validate(catalog, packet, caves=()):
    if packet.get("version") != 1 or packet.get("catalog") != catalog["source_hash"]:
        raise ValueError(
            "Random overworld uses a different map catalog or protocol version."
        )
    solid = catalog["solid"][:]
    entrances = packet["entrances"]
    protected = set(catalog["protected"])
    if set(entrances) != set(entrances.values()):
        raise ValueError("Random overworld entrance mapping must be a permutation.")
    for key, value in packet["tiles"].items():
        if len(key) != 4 or len(value) != 5 or value[-1] not in "01":
            raise ValueError("Invalid overworld tile encoding.")
        pos, tile = int(key, 16), int(value[:4], 16)
        if not 0 <= pos < 65536 or not 0 <= tile < 65536:
            raise ValueError("Invalid overworld tile coordinate or sprite.")
        if pos in protected and key not in entrances:
            raise ValueError("Random overworld changes a protected tile.")
        if pos in protected and int(value[-1]) != solid[pos]:
            raise ValueError("Random overworld changes a protected collision tile.")
        if key in entrances:
            source = next(k for k, v in entrances.items() if v == key)
            if tile != catalog["terrain"][int(source, 16)]:
                raise ValueError("Random overworld changes an entrance icon.")
        elif tile not in (0x410, *LAND):
            raise ValueError("Random overworld contains an unsupported terrain tile.")
        solid[pos] = int(value[-1])
    old, new = components(catalog["solid"]), components(solid)
    forward, reverse = {}, {}
    for pos, label in enumerate(old):
        if label < 0 or solid[pos]:
            continue
        if (
            forward.setdefault(label, new[pos]) != new[pos]
            or reverse.setdefault(new[pos], label) != label
        ):
            raise ValueError("Random overworld splits or merges native access areas.")
    for source, target in entrances.items():
        a, b = int(source, 16), int(target, 16)
        if str(a) not in catalog["movable"] or str(b) not in catalog["movable"]:
            raise ValueError("Random overworld moves a scripted entrance.")
        signatures = catalog["movable"][str(a)], catalog["movable"][str(b)]
        if a in caves and b in caves:  # free caves may change region, see free_caves
            signatures = signatures[0][3:], signatures[1][3:]
        elif old[a] != old[b]:
            signatures = None, ()
        if signatures[0] != signatures[1]:
            raise ValueError(
                "Random overworld moves an entrance across its access requirements."
            )
        if [solid[p] for p in neighbors(a)] != [solid[p] for p in neighbors(b)]:
            raise ValueError("Random overworld changes an entrance approach direction.")


def prepare_world(world):
    world.overworld_json = "{}"
    world.cave_anchors, world.cave_regions = {}, {}
    native = world.options.randomize_overworld.value
    # only caves and all apply here. death_mountain would need passage cave logic.
    caves = (
        free_caves(world.options.starting_quest.value)
        if native != 2 and world.options.entrance_shuffle.value in (2, 3)
        else {}
    )
    if not native and not caves:
        return
    world._worldgen_started = perf_counter()
    if world.options.randomize_overworld.value == 2:
        from . import ProceduralOverworld as procedural

        catalog = procedural.load_catalog()
        passthrough = getattr(world.multiworld, "re_gen_passthrough", {}).get(
            world.game, {}
        )
        restored = (
            passthrough.get("overworld_layout")
            if isinstance(passthrough, dict)
            else None
        )
        if restored:
            logger.info(
                "Z2: World Gen [P%s] Restoring recorded overworld from slot data...",
                world.player,
            )
            packet = procedural.deserialize(catalog, json.loads(restored))
        else:
            failure = None
            for attempt in range(24):
                try:
                    logger.info(
                        "Z2: World Gen [P%s] Generating preliminary terrain (attempt %d/24)...",
                        world.player,
                        attempt + 1,
                    )
                    packet = procedural.generate(
                        catalog, world._ut_seed + attempt, world.options
                    )
                    break
                except ValueError as error:
                    failure = error
                    logger.info(
                        "Z2: World Gen [P%s] Preliminary terrain rejected; trying another seed.",
                        world.player,
                    )
                    logger.debug(
                        "Z2: World Gen [P%s] Rejection reason: %s", world.player, error
                    )
            else:
                raise ValueError(
                    f"No valid procedural terrain after 24 attempts: {failure}"
                ) from failure
        if restored and not isinstance(packet.get("checksum"), str):
            raise ValueError("Procedural overworld is missing its saved checksum.")
        procedural.validate(catalog, packet)
        world.procedural_overworld = packet
        world.overworld_json = procedural.serialize(packet)
        logger.info(
            "Z2: World Gen [P%s] %s terrain ready in %.2fs.",
            world.player,
            "Recorded" if restored else "Preliminary",
            perf_counter() - world._worldgen_started,
        )
        return
    catalog = json.loads(pkgutil.get_data(__package__, "data/overworld.json"))
    passthrough = getattr(world.multiworld, "re_gen_passthrough", {}).get(
        world.game, {}
    )
    restored = (
        passthrough.get("overworld_layout") if isinstance(passthrough, dict) else None
    )
    styles = {
        i: getattr(world.options, name).value if native else 0
        for i, name in enumerate(STYLE_OPTIONS, 1)
    }
    logger.info(
        "Z2: World Gen [P%s] %s native-layout terrain...",
        world.player,
        "Restoring" if restored else "Generating",
    )
    packet = (
        json.loads(restored)
        if restored
        else generate(
            catalog,
            world._ut_seed,
            styles,
            world.options.overworld_climate.value if native else 0,
            caves,
        )
    )
    validate(catalog, packet, caves)
    world.cave_anchors, world.cave_regions = cave_moves(packet, caves)
    world.overworld_json = json.dumps(packet, separators=(",", ":"), sort_keys=True)
    logger.info(
        "Z2: World Gen [P%s] Native-layout terrain ready in %.2fs.",
        world.player,
        perf_counter() - world._worldgen_started,
    )


def apply_procedural_rules(world):
    worldgen_started = getattr(world, "_worldgen_started", perf_counter())
    from .RoomLogic import validate_and_apply
    from .OverworldProgression import opening_routes
    from . import ProceduralOverworld as procedural

    recorded = getattr(world.multiworld, "re_gen_passthrough", {}).get(world.game, {})
    attempts = (
        1 if isinstance(recorded, dict) and recorded.get("overworld_layout") else 24
    )
    initial_layout = world.room_layout.copy()
    initial_seed = world.procedural_overworld["seed"]
    catalog = procedural.load_catalog()
    from collections import Counter
    from . import Locations
    from BaseClasses import CollectionState

    native = json.loads(pkgutil.get_data(__package__, "data/zalia_data.json"))
    present = {
        loc.name
        for loc in world.multiworld.get_locations(world.player)
        if loc.address is not None
    }
    check_rooms = Counter(
        entry["room_name"].lstrip("_")
        for entry in native["locations"]
        if Locations.LOCATION_NAME_ALIASES.get(
            entry["description"], entry["description"]
        )
        in present
    )
    opening = world.options.overworld_opening.value
    batch = 3 if opening == 1 else 5  # score more maps when aiming for a tight or wide opening

    def opening_fits(count):
        return count <= 8 if opening == 0 else count >= 12 if opening == 2 else True

    # score a few maps. the full room and key check still decides if one is playable.
    candidates = []
    if attempts > 1:
        for offset in range(batch):
            started = perf_counter()
            logger.info(
                "Z2: World Gen [P%s] Generating and scoring terrain candidate %d/%d...",
                world.player,
                offset + 1,
                batch,
            )
            try:
                candidates.append(
                    procedural.generate(
                        catalog, initial_seed + offset, world.options, check_rooms
                    )
                )
                logger.info(
                    "Z2: World Gen [P%s] Candidate %d/%d scored %.3f in %.2fs.",
                    world.player,
                    offset + 1,
                    batch,
                    candidates[-1]["quality"]["score"],
                    perf_counter() - started,
                )
            except ValueError as error:
                logger.info(
                    "Z2: World Gen [P%s] Terrain candidate %d/%d rejected after %.2fs.",
                    world.player,
                    offset + 1,
                    batch,
                    perf_counter() - started,
                )
                logger.debug(
                    "Z2: World Gen [P%s] Rejection reason: %s", world.player, error
                )
        candidates.sort(key=lambda p: (-p["quality"]["score"], p["seed"]))
    failure = None
    fallback = None
    fallback_rank = None
    for attempt in range(attempts):
        try:
            if attempts > 1:
                logger.info(
                    "Z2: World Gen [P%s] Selecting terrain for validation (attempt %d/%d)...",
                    world.player,
                    attempt + 1,
                    attempts,
                )
                if attempt < len(candidates):
                    world.procedural_overworld = candidates[attempt]
                elif fallback is not None:
                    world.procedural_overworld, fallback = fallback, None
                else:
                    world.procedural_overworld = procedural.generate(
                        catalog,
                        initial_seed + 3 + attempt - len(candidates),
                        world.options,
                        check_rooms,
                    )
                world.overworld_json = procedural.serialize(world.procedural_overworld)
                world.room_layout = initial_layout.copy()
                world.room_exits = None
            logger.info(
                "Z2: World Gen [P%s] Validating %s terrain and room traversal...",
                world.player,
                "recorded" if attempts == 1 else "selected",
            )
            # rank maps with vanilla room exits first, so the slow exit shuffle only runs on the winner
            settings = world.room_shuffle_settings
            later = attempts > 1 and bool(
                settings["room_shuffle_type"] and settings["room_shuffle_percent"]
            )
            validate_and_apply(world, connections=not later)
            if attempts > 1:

                def opening_checks():
                    logger.info(
                        "Z2: World Gen [P%s] Checking starting locations...",
                        world.player,
                    )
                    state = CollectionState(world.multiworld)
                    # sweep every filled check, including ones holding a locked item
                    state.sweep_for_advancements(
                        locations=(
                            loc
                            for loc in world.multiworld.get_filled_locations(
                                world.player
                            )
                            if loc.address is None or loc.item.code is None
                        )
                    )
                    checks = [
                        loc
                        for loc in world.multiworld.get_locations(world.player)
                        if loc.address is not None and loc.can_reach(state)
                    ]
                    early = sorted(loc.name for loc in checks if not loc.locked)
                    if len(early) < 2:
                        raise ValueError(
                            "Procedural start has fewer than two immediately available checks"
                        )
                    return early, opening_routes(world, state, checks)

                early, routes = opening_checks()
                packet = world.procedural_overworld
                rank = (opening_fits(len(early)), len(routes) >= 2)
                if rank != (True, True) and attempt + 1 < len(candidates):
                    if fallback is None or rank > fallback_rank:
                        fallback, fallback_rank = packet, rank
                    logger.info(
                        "Z2: World Gen [P%s] Trying another candidate for the opening size or a distinct second route.",
                        world.player,
                    )
                    continue
                if (
                    attempt + 1 == len(candidates)
                    and fallback is not None
                    and rank < fallback_rank
                ):
                    logger.info(
                        "Z2: World Gen [P%s] Returning to the best earlier candidate.",
                        world.player,
                    )
                    continue
                if later:
                    validate_and_apply(world)
                    early, routes = opening_checks()
                scored = [
                    dict(seed=p["seed"], score=p["quality"]["score"])
                    for p in candidates
                ]
                if not any(p["seed"] == packet["seed"] for p in scored):
                    scored.append(
                        dict(seed=packet["seed"], score=packet["quality"]["score"])
                    )
                packet["quality"].update(
                    early_checks=early,
                    opening_routes=routes,
                    gate_routes=world.procedural_gate_audit,
                    candidates=scored,
                    opening=dict(
                        target=("tight", "normal", "wide")[opening],
                        met=opening_fits(len(early)),
                    ),
                )
                from .OverworldLandforms import refine
                from .OverworldLoop import select_loop
                from .OverworldTrails import select_trail
                from .OverworldReturns import add_return_passes

                select_loop(world, catalog)
                refine(packet, routes)
                select_trail(world, catalog)
                add_return_passes(packet, catalog)
                if world.options.overworld_encounter_scaling.value:
                    from .OverworldReturns import scale_encounters

                    scale_encounters(packet)
                packet.pop("checksum", None)
                procedural.validate(catalog, packet)
                world.overworld_json = procedural.serialize(packet)
            logger.info(
                "Z2: World Gen [P%s] Layout ready: %d entrances, %d gates (%.2fs total).",
                world.player,
                len(world.procedural_overworld["entrances"]),
                len(world.procedural_overworld["gates"]),
                perf_counter() - worldgen_started,
            )
            return
        except ValueError as error:
            failure = error
            logger.info(
                "Z2: World Gen [P%s] Traversal validation rejected attempt %d/%d.",
                world.player,
                attempt + 1,
                attempts,
            )
            logger.debug(
                "Z2: World Gen [P%s] Rejection reason: %s", world.player, error
            )
    raise ValueError(
        f"No playable procedural overworld after {attempts} attempts: {failure}"
    ) from failure
