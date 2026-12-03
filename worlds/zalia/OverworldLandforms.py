"""add recognisable geography after the overworld routes have been validated"""

from collections import Counter
import math
import random

from . import ProceduralTerrain as terrain

SIZE = terrain.SIZE
GRASS, SAND, FOREST, MARSH = 0x420, 0x424, 0x430, 0x438
GROUND = {tile for palette in terrain.PALETTES.values() for tile in palette}


def nearby(positions, radius):
    reached = set(positions)
    edge = reached.copy()
    for _ in range(radius):
        edge = {n for p in edge for n in terrain.neighbors(p)} - reached
        reached.update(edge)
    return reached


def bounds(positions):
    xs, ys = [p % SIZE for p in positions], [p // SIZE for p in positions]
    return [min(xs), min(ys), max(xs) + 1, max(ys) + 1]


def river_valley(rivers, ground, rng, climate):
    for river in rivers:
        if len(river) < 16:
            continue
        banks = nearby(river, 1) & ground
        if len(banks) < 16:
            continue
        field = terrain.terrain_noise(rng, sorted(banks), ((9, 0.7), (4, 0.3)))
        # widen rivers at bends so the stretches between look narrower
        pools = {p: terrain.WATER for p in sorted(banks) if field[p] > 0.53}
        if len(pools) < 8:
            continue
        valley = nearby(river, 6) & ground
        woods = nearby(river, 3) & ground
        field = terrain.terrain_noise(rng, sorted(valley), ((7, 0.7), (3, 0.3)))
        paint = {p: FOREST for p in woods if field[p] < 0.58}
        paint.update((p, GRASS) for p in valley - woods if field[p] > 0.58)
        if climate == "wetlands":
            paint.update((p, MARSH) for p in banks if field[p] > 0.44)
        yield pools, paint, set(river)


def mountain_basin(lakes, ground, rng):
    for lake in lakes:
        left, top, right, bottom = bounds(lake)
        cx, cy = (left + right) / 2, (top + bottom) / 2
        rx, ry = (right - left) / 2 + 5, (bottom - top) / 2 + 5
        phase = rng.uniform(0, math.tau)
        ridge, foothills = {}, {}
        for y in range(max(1, int(cy - ry - 7)), min(SIZE - 1, int(cy + ry + 8))):
            for x in range(max(1, int(cx - rx - 7)), min(SIZE - 1, int(cx + rx + 8))):
                p = y * SIZE + x
                if p not in ground:
                    continue
                dx, dy = (x - cx) / rx, (y - cy) / ry
                angle = math.atan2(dy, dx)
                distance = math.hypot(dx, dy)
                crest = 1 + 0.13 * math.sin(angle * 3 + phase)
                gap = (angle - phase + math.pi) % math.tau - math.pi
                if abs(distance - crest) < 0.19 and abs(gap) > 0.75:
                    ridge[p] = terrain.MOUNTAIN
                elif distance < crest + 0.42:
                    foothills[p] = FOREST if distance > 0.8 else GRASS
        if len(ridge) >= 30:
            yield ridge, foothills, set(lake)


def island_coast(shore, sea, ground, rng):
    shore = sorted(shore)
    rng.shuffle(shore)
    for p in shore[:280]:
        x, y = p % SIZE, p // SIZE
        directions = [
            (n % SIZE - x, n // SIZE - y) for n in terrain.neighbors(p) if n in sea
        ]
        for dx, dy in directions:
            rocks = set()
            islands = 0
            for offset, distance, radius in (
                (-10, 12, 2.5),
                (0, 8, 4),
                (10, 16, 2.2),
                (6, 23, 1.5),
            ):
                offset += rng.randint(-3, 3)
                distance += rng.randint(-2, 2)
                cx, cy = (
                    x + dx * distance - dy * offset,
                    y + dy * distance + dx * offset,
                )
                if not (5 <= cx <= SIZE - 6 and 5 <= cy <= SIZE - 6):
                    continue
                rx, ry = radius * rng.uniform(0.8, 1.1), radius * rng.uniform(
                    0.65, 0.95
                )
                island = {
                    q
                    for q in terrain.rect(cx - 4, cy - 4, 9, 9)
                    if ((q % SIZE - cx) / rx) ** 2 + ((q // SIZE - cy) / ry) ** 2 <= 1
                }
                margin = nearby(island, 2)
                if margin <= sea and not rocks & margin:
                    rocks.update(island)
                    islands += 1
            if islands >= 2 and len(rocks) >= 42:
                beach = nearby({p}, 13) & ground
                yield (
                    dict.fromkeys(rocks, terrain.MOUNTAIN),
                    {
                        q: SAND
                        for q in beach
                        if any(n in sea for n in terrain.neighbors(q))
                    },
                    {p},
                )


def refine(packet, opening_routes):
    features = packet["quality"].pop("landform_anchors")
    cells = packet["cells"]
    tile = [int(cells[i : i + 4], 16) for i in range(0, len(cells), 10)]
    solid = [int(cells[i + 4 : i + 6], 16) for i in range(0, len(cells), 10)]
    zones = packet["zones"]
    rng = random.Random(f"{packet['seed']}:signature-landforms")

    native = {p for area in features["native"] for p in area}
    entrances = {
        int(p, 16) for key in ("entrances", "returns") for p in packet[key].values()
    }
    gates = {
        p
        for gate in packet["gates"]
        for key in ("tiles", "span", "banks", "water", "island")
        for p in gate.get(key, ())
    }
    gates.update(gate["inside"] for gate in packet["gates"] if "inside" in gate)
    boats = {p for pier in packet["piers"] for p in range(pier["a"], pier["b"] + 1)}
    routes = {p for route in opening_routes for p in route["path"]}
    loop = packet["quality"].get("shortcut_loop", {})
    routes.update(p for path in loop.get("paths", ()) for p in path)
    routes.update(
        p
        for pair in packet["quality"].get("cave_pairs", ())
        for p in pair["terrain_line"]
    )
    for gate in packet["gates"]:
        if gate.get("shortcut"):
            start, finish = gate["banks"]
            routes.update(
                terrain.path(
                    dict(solid=solid, gates=[], piers=[], start=start), finish, ()
                )
            )
    crossings = set(features["crossing_approaches"])
    protected = nearby(native | entrances | gates | boats | crossings, 2) | routes
    ground = {
        p
        for p, code in enumerate(tile)
        if code in GROUND and not solid[p] and p not in protected
    }
    water_zones, water_bodies = terrain.components(
        [code != terrain.WATER for code in tile]
    )
    ocean = set(water_bodies[water_zones[0]])
    safe_sea = ocean - protected

    landforms, painted = [], set()
    order = ["River valley", "Mountain basin", "Island coast"]
    rng.shuffle(order)
    for continent, pier_end in enumerate(("a", "b")):
        mainland = zones[packet["piers"][0][pier_end]]
        local = {p for p in ground if zones[p] == mainland}
        shore = {p for p in local if any(n in ocean for n in terrain.neighbors(p))}
        lakes = [lake for lake in features["lakes"] if nearby(lake, 2) & local]
        rivers = [
            river for river in features["rivers"] if len(nearby(river, 2) & local) >= 16
        ]
        proposals = {
            "River valley": river_valley(rivers, local, rng, packet["climate"]),
            "Mountain basin": mountain_basin(lakes, local, rng),
            "Island coast": island_coast(shore, safe_sea, local, rng),
        }
        for kind in order:
            if any(form["kind"] == kind for form in landforms):
                continue
            for shape, paint, center in proposals[kind]:
                collision = solid[:]
                for p in shape:
                    collision[p] = 1
                labels, _ = terrain.components(collision)
                if any(
                    new != (-1 if p in shape else zones[p])
                    for p, new in enumerate(labels)
                ):
                    continue
                solid, zones = collision, labels
                for p, code in (paint | shape).items():
                    tile[p] = code
                painted.update(paint)
                painted.update(shape)
                safe_sea.difference_update(nearby(shape, 3))
                landforms.append(
                    dict(
                        continent=continent,
                        kind=kind,
                        bounds=bounds(set(shape) | center),
                        reshaped_tiles=len(shape),
                    )
                )
                break
            else:
                continue
            break

    # paint continuous shoreline and foothill bands without adding traversal tiles
    original = tile[:]
    palette = set(terrain.PALETTES[packet["climate"]])
    for p in ground - painted:
        adjacent = [original[n] for n in terrain.neighbors(p)]
        water = adjacent.count(terrain.WATER)
        if water and any(n in ocean for n in terrain.neighbors(p)) and SAND in palette:
            tile[p] = SAND
        elif (
            water
            and MARSH in palette
            and (packet["climate"] == "wetlands" or MARSH in adjacent)
        ):
            tile[p] = MARSH
        elif (
            adjacent.count(terrain.MOUNTAIN) >= 2
            and FOREST in palette
            and original[p] in (GRASS, FOREST)
        ):
            tile[p] = FOREST
        elif packet["climate"] != "chaos":
            code, count = Counter(adjacent).most_common(1)[0]
            if count >= 3 and code in palette:
                tile[p] = code

    packet.update(
        cells="".join(
            f"{code:04X}{blocked:02X}" + cells[p * 10 + 6 : p * 10 + 10]
            for p, (code, blocked) in enumerate(zip(tile, solid))
        ),
        zones=zones,
    )
    packet["quality"]["landforms"] = landforms
