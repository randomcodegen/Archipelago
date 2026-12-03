"""post-validation travel tweaks: Hammer return passes and gated encounter scaling"""

from collections import deque

from . import ProceduralTerrain as terrain
from .OverworldLandforms import nearby

SIZE = terrain.SIZE
MIN_SAVED_STEPS = 16
MAX_RETURN_PASSES = 3
# area-code high-byte flag: GML uses East encounters on these tiles
HARD_ENCOUNTERS = 0x8000


def _grid(packet):
    cells = packet["cells"]
    tiles = [int(cells[i : i + 4], 16) for i in range(0, len(cells), 10)]
    solid = [int(cells[i + 4 : i + 6], 16) for i in range(0, len(cells), 10)]
    return tiles, solid


def _distances(sources, walkable, limit=None):
    result = dict.fromkeys(sources, 0)
    pending = deque(sources)
    while pending:
        p = pending.popleft()
        for n in terrain.neighbors(p):
            if n not in result and walkable(n):
                result[n] = result[p] + 1
                if limit is None or result[n] < limit:
                    pending.append(n)
    return result


def _stop(zones, pos):
    """walkable approach of an entrance. cave mouths sit on a solid mountain tile."""
    if zones[pos] >= 0:
        return pos
    return next((n for n in terrain.neighbors(pos) if zones[n] >= 0), None)


def add_return_passes(packet, catalog):
    """open a second Hammer boulder from a Hammer valley toward North Palace or a town.

    both passes join the same two walking areas with the same item, so logic is unchanged.
    """
    quality = packet.setdefault("quality", {})
    tiles, solid = _grid(packet)
    zones = packet["zones"]
    identities = {f"{s['old_pos']:04X}": s for s in catalog["sites"]}
    mouths = [
        int(pos, 16)
        for identity, pos in packet["entrances"].items()
        if identity not in packet["inactive"]
    ]
    homes = [packet["start"]] + [
        int(packet["entrances"][identity], 16)
        for identity, site in identities.items()
        if identity not in packet["inactive"]
        and site["native_metadata"]["_RmName"].startswith("_Town")
    ]
    homes = [s for s in (_stop(zones, p) for p in homes) if s is not None]

    reserved = {
        int(p, 16) for key in ("entrances", "returns") for p in packet[key].values()
    } | {packet["start"]}
    reserved.update(
        p
        for gate in packet["gates"]
        for key in ("tiles", "span", "banks", "water", "island")
        for p in gate.get(key, ())
    )
    reserved.update(gate["inside"] for gate in packet["gates"] if "inside" in gate)
    reserved.update(
        p for pier in packet["piers"] for p in range(pier["a"] - 1, pier["b"] + 2)
    )
    protected = nearby(reserved, 2)
    protected.update(
        p for region in catalog["native_areas"] for p, _, _ in region["cells"]
    )
    protected.update(
        p for route in quality.get("opening_routes", ()) for p in route["path"]
    )
    protected.update(
        p for route in quality.get("shortcut_loop", {}).get("paths", ()) for p in route
    )
    protected.update(
        p for pair in quality.get("cave_pairs", ()) for p in pair["terrain_line"]
    )
    protected.update(
        p for route in quality.get("trail_fork", {}).get("paths", ()) for p in route
    )

    # a pass may join an area to itself or to an area it already reaches with Hammer alone
    hammer_edges = {
        frozenset((e["a"], e["b"]))
        for e in packet["graph"]
        if e["requires"] == "Hammer"
    }
    added = []
    while len(added) < MAX_RETURN_PASSES:
        hammer = {
            p for g in packet["gates"] if g["kind"] == "Hammer" for p in g["tiles"]
        }
        home = _distances(homes, lambda n: not solid[n] or n in hammer)
        stops = sorted(
            {
                s
                for s in (_stop(zones, p) for p in mouths)
                if s is not None and s in home
            }
        )
        shortlist = []
        for a in home:
            if solid[a]:
                continue
            for step in (1, -1, SIZE, -SIZE):
                span, p = [], a + step
                while (
                    len(span) < 14
                    and p in terrain.neighbors(p - step)
                    and p not in protected
                    and tiles[p] == terrain.MOUNTAIN
                    and solid[p] == 1
                ):
                    span.append(p)
                    p += step
                if (
                    not 3 <= len(span) <= 13
                    or p not in terrain.neighbors(span[-1])
                    or p not in home
                    or solid[p]
                    or (
                        zones[a] != zones[p]
                        and frozenset((zones[a], zones[p])) not in hammer_edges
                    )
                ):
                    continue
                gain = home[a] - home[p] - len(span) - 1
                if gain >= MIN_SAVED_STEPS:
                    shortlist.append((gain, -len(span), -a, span, a, p))
        best = None
        # only the 16 biggest shortcuts. TODO: try more if passes look badly placed
        for _, _, _, span, a, b in sorted(shortlist, reverse=True)[:16]:
            middle = span[len(span) // 2]
            trial = solid[:]
            for p in span:
                trial[p] = 0
            trial[middle] = 1
            labels, _ = terrain.components(trial)
            joined = {zones[a], zones[b]}
            # the pass may only change the two areas it joins
            if (
                any(labels[p] != zones[p] for p in range(len(zones)) if zones[p] >= 0)
                or {labels[p] for p in span if p != middle} != joined
                or terrain.gate_zones(labels, {"tiles": [middle]}) != sorted(joined)
            ):
                continue
            opened = hammer | {middle}
            after = _distances(homes, lambda n: not trial[n] or n in opened)
            savings = [
                home[s] - after[s]
                for s in stops
                if home[s] - after[s] >= MIN_SAVED_STEPS
            ]
            if len(savings) >= 2 and (best is None or sum(savings) > best[0]):
                best = sum(savings), span, middle, labels, savings, joined
        if best is None:
            break
        _, span, middle, labels, savings, joined = best
        for p in span:
            tiles[p], solid[p] = terrain.ROAD, 0
        tiles[middle], solid[middle] = terrain.BOULDER, 1
        zones = labels
        protected.update(nearby(span, 3))
        new = dict(
            id=f"hammer_return_{len(added) + 1}",
            kind="Hammer",
            pos=middle,
            tiles=[middle],
            span=[middle],
            water=[],
            under_tile=terrain.ROAD,
            layout="return pass",
            zones=sorted(joined),
        )
        packet["gates"].append(new)
        added.append(
            dict(
                gate=new["id"],
                position=middle,
                length=len(span),
                entrances=len(savings),
                saved_steps=max(savings),
            )
        )
    if added:
        cells = packet["cells"]
        packet["cells"] = "".join(
            f"{tiles[p]:04X}{solid[p]:02X}" + cells[p * 10 + 6 : p * 10 + 10]
            for p in range(len(tiles))
        )
        packet["zones"] = zones
    quality["return_passes"] = added
    return added


def scale_encounters(packet):
    """flag generated West tiles that need an item to reach. they get East encounter scenes."""
    free = terrain.reached_zones(packet, set())
    zones, cells = packet["zones"], packet["cells"]
    flagged = 0
    parts = []
    for p in range(len(zones)):
        cell = cells[p * 10 : p * 10 + 10]
        if cell[6:] == "0100" and zones[p] >= 0 and zones[p] not in free:
            cell = cell[:6] + f"{0x100 | HARD_ENCOUNTERS:04X}"
            flagged += 1
        parts.append(cell)
    packet["cells"] = "".join(parts)
    packet.setdefault("quality", {})["hard_encounter_tiles"] = flagged
    return flagged
