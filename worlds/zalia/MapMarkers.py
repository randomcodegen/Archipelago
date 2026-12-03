"""attach checks to every surface entrance leading to them through indoor routes"""

from collections import defaultdict, deque


def indoor_name(name):
    if name.startswith("RoomState:"):
        name = name.split("|", 1)[1]
    return name if name.startswith(("Room:", "RoomItem:", "RoomEvent:")) else None


def markers_from_entries(regions, entries, state=None):
    positions = sorted({p for values in entries.values() for p in values})
    bits = {p: 1 << i for i, p in enumerate(positions)}
    labels, graph = defaultdict(int), defaultdict(list)
    for region in regions:
        name = indoor_name(region.name)
        if name is None or (state is not None and not region.can_reach(state)):
            continue
        entry_name = region.name if state is not None else name
        for pos in entries.get(entry_name, ()):
            labels[region.name] |= bits[pos]
        for edge in region.exits:
            target = edge.connected_region
            if (
                target
                and indoor_name(target.name)
                and getattr(edge.access_rule, "expression", None) is not False
                and (state is None or edge.access_rule(state))
            ):
                graph[region.name].append(target.name)
    pending, queued = deque(labels), set(labels)
    while pending:
        source = pending.popleft()
        queued.remove(source)
        for target in graph[source]:
            value = labels[target] | labels[source]
            if value != labels[target]:
                labels[target] = value
                if target not in queued:
                    pending.append(target)
                    queued.add(target)
    result = set()
    for region in regions:
        for location in region.locations:
            if location.address is None or (
                state is not None and not location.can_reach(state)
            ):
                continue
            value = labels[region.name]
            while value:
                bit = value & -value
                result.add((location.address, positions[bit.bit_length() - 1]))
                value ^= bit
    return {"version": 1, "markers": sorted(result)}


def surface_marker_roots(world, regions):
    from .ProceduralOverworld import load_catalog, screen_links

    arrivals, _ = screen_links(world)
    packet = world.procedural_overworld
    region_ids = {r.name: i for i, r in enumerate(regions)}
    admitted = defaultdict(list)
    for region in regions:
        name = region.name.split("|", 1)[-1]
        if name.startswith("Overworld:"):
            for edge in region.exits:
                if (
                    edge.connected_region
                    and getattr(edge.access_rule, "expression", None) is not False
                ):
                    admitted[indoor_name(edge.connected_region.name)].append(
                        (
                            name,
                            region_ids[region.name],
                            region_ids[edge.connected_region.name],
                        )
                    )
    sites = load_catalog()["sites"]
    by_id = {f'{s["old_pos"]:04X}': s for s in sites}
    roots = set()
    for site in sites:
        identity = f'{site["old_pos"]:04X}'
        if identity not in packet["entrances"] or identity in packet["inactive"]:
            continue
        pos = int(packet["entrances"][identity], 16)
        zone = packet["zones"][pos]
        if zone < 0:
            source = next(k for k, v in packet["destinations"].items() if v == identity)
            old = by_id[source]
            zone = packet["zones"][pos + old["route_old_pos"] - old["old_pos"]]
        for port in {
            v
            for k, v in site["native_metadata"].items()
            if k.endswith("_Exit") and isinstance(v, str)
        }:
            if port not in arrivals:
                continue
            rid, number = port[1:-2], int(port[-2:], 16)
            physical = world.room_layout.get(rid, rid)
            pid = {0: "M", 1: "R", 2: "L", 4: "D", 8: "U"}[number >> 4] + str(
                number & 15
            )
            entry = f"Room:{physical}:{pid}:0:in"
            for surface, source, target in admitted[entry]:
                if surface == f"Overworld:{zone}":
                    roots.add((pos, source, target))
    return roots


def export_map_markers(world):
    if not hasattr(world, "procedural_overworld"):
        return None
    regions = list(world.multiworld.get_regions(world.player))
    roots = surface_marker_roots(world, regions)
    entries = defaultdict(set)
    for pos, _, target in roots:
        entries[indoor_name(regions[target].name)].add(pos)
    result = markers_from_entries(regions, entries)
    result.update(
        version=2,
        region_count=len(regions),
        entries=sorted(roots),
        blocked=[i for i, r in enumerate(regions) if indoor_name(r.name) is None],
    )
    return result
