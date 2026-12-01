"""Build editor-safe mesh previews while keeping every source index in the sidecar."""
from collections import Counter, defaultdict
from math import floor, isfinite
from .common import require, BridgeError


def area(uv):
    return ((uv[2]-uv[0])*(uv[5]-uv[1])-(uv[4]-uv[0])*(uv[3]-uv[1]))


def boundary_loops(triangles):
    edges = Counter(tuple(sorted((tri[i], tri[(i+1)%3]))) for tri in triangles for i in range(3))
    require(all(n <= 2 for n in edges.values()), "Nonmanifold source mesh needs a separate adapter")
    adjacent = defaultdict(list)
    for (a, b), count in edges.items():
        if count == 1:
            adjacent[a].append(b)
            adjacent[b].append(a)
    require(adjacent and all(len(x) == 2 for x in adjacent.values()), "Invalid source mesh boundary")
    loops, remaining = [], set(adjacent)
    while remaining:
        start = min(remaining)
        loop, previous, current = [], None, start
        while current not in loop:
            require(current in remaining, "Intersecting mesh boundaries")
            loop.append(current)
            remaining.remove(current)
            nxt = next(x for x in adjacent[current] if x != previous)
            previous, current = current, nxt
        require(current == start and len(loop) >= 3, "Invalid mesh boundary loop")
        loops.append(loop)
    return loops, edges


def mesh_previews(ids, triangles, source_uv, wrap_modes=None):
    """Spine merges equal UVs and supports a single outline. Isolate such 3D faces.

    A degenerate UV face gets a preview-only displacement <=0.0001 (0.205 atlas
    pixels at 2048). Original Unity UVs/topology are never written from this view.
    Repeat-sampled islands contained in another UV tile are translated as a
    whole into the editor atlas; their source tile offset stays in the mapping.
    """
    require(all(isfinite(c) for i in ids for c in source_uv[i][:2]), "Nonfinite source UV")
    offset = [0, 0]
    for axis, mode in enumerate(wrap_modes or (None, None)):
        if mode != 0:  # Unity TextureWrapMode.Repeat, independently for U and V.
            continue
        lo, hi = min(source_uv[i][axis] for i in ids), max(source_uv[i][axis] for i in ids)
        if lo < 0 or hi > 1:
            tile = floor(lo)
            if 0 <= lo-tile <= hi-tile <= 1:
                # Shift the entire connected island, never modulo individual vertices:
                # per-vertex modulo would distort triangles across a texture seam.
                offset[axis] = tile
    uv = {i: [source_uv[i][0]-offset[0], 1-(source_uv[i][1]-offset[1])] for i in ids}
    try:
        loops, _ = boundary_loops(triangles)
    except BridgeError:
        # Closed volumes and nonmanifold outlines can still be previewed face by face.
        loops = []
    split = len(loops) != 1 or len({tuple(v) for v in uv.values()}) != len(ids)
    for n, face in enumerate(triangles if split else [None]):
        current = [face] if split else triangles
        vertices = list(face) if split else list(ids)
        coords = {i: uv[i][:] for i in vertices}
        adjusted = False
        if split and abs(area([c for i in face for c in coords[i]])) < 1e-12:
            candidates = []
            for sx in (-1, 1):
                for sy in (-1, 1):
                    trial = {i: coords[i][:] for i in face}
                    trial[face[1]][0] += sx*0.0001
                    trial[face[2]][1] += sy*0.0001
                    if all(0 <= c <= 1 for pair in trial.values() for c in pair):
                        candidates.append(trial)
            require(candidates, "No valid preview UV displacement")
            coords = max(candidates, key=lambda x: abs(area([c for i in face for c in x[i]])))
            require(abs(area([c for i in face for c in coords[i]])) >= 1e-12, "Degenerate preview UV triangle")
            adjusted = True
        boundary, edges = boundary_loops(current)
        require(len(boundary) == 1, "Spine preview must have one boundary")
        hull = boundary[0]
        signed = sum(coords[a][0]*coords[b][1]-coords[b][0]*coords[a][1]
                     for a, b in zip(hull, hull[1:]+hull[:1]))
        if signed > 0:
            hull.reverse()
        start = hull.index(min(hull))
        hull = hull[start:]+hull[:start]
        order = hull+[i for i in vertices if i not in set(hull)]
        local = {v: i for i, v in enumerate(order)}
        yield {"suffix": "__t%03d" % n if split else "", "vertexIDs": order,
               "hull": len(hull), "uvs": [c for i in order for c in coords[i]],
               "triangles": [local[v] for t in current for v in t],
               "edges": [local[v]*2 for edge in edges for v in edge],
               "previewSplit": split, "previewUvAdjusted": adjusted,
               "previewUvTileOffset": offset[:]}
