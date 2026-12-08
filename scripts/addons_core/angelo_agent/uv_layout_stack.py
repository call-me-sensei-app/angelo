# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""UV Layout's stacking (doc/angelo/uv_layout.rst): parts of the meshes that are congruent (or mirrored, when asked)
share one island's UVs, so they share texels, and the copies are left out of packing. ``stack`` copies the UVs face
corner by face corner and says which face copied which; ``copies`` turns that into copy island -> master island;
``faces_key`` is an island's identity across re-reads, which the layout keys its tiles and copies by. Split from
``uv_layout`` (which drives the steps) as the one self-contained part of it.
"""

from . import uv_layout_math as uvm

STACK_TOLERANCE = 1e-4   # Metres: congruent islands' vertices may differ by this much.


def world(obj, verts):
    """World positions and unit normals of ``verts`` as (x, y, z) tuples; normals through the inverse transpose, so
    a scaled or mirrored object's surface still faces the way it shows."""
    turn = obj.matrix_world.to_3x3().inverted_safe().transposed()
    return ([tuple(obj.matrix_world @ v.co) for v in verts],
            [tuple((turn @ v.normal).normalized()) for v in verts])


def parts(bm):
    """The mesh's connected pieces, as face lists."""
    seen, parts = set(), []
    for face in bm.faces:
        if face in seen:
            continue
        seen.add(face)
        part, todo = [], [face]
        while todo:
            current = todo.pop()
            part.append(current)
            for edge in current.edges:
                for other in edge.link_faces:
                    if other not in seen:
                        seen.add(other)
                        todo.append(other)
        parts.append(part)
    return parts


def stack(objects, meshes, mirrored):
    """Give every part congruent to an earlier part that part's UVs, face corner by face corner (seams included),
    whatever its own unwrap made. Returns {(object name, face index): (object name, face index)} from each copied
    face to the face it copied."""
    kinds = {}
    for obj in objects:
        bm = meshes[obj][0]
        bm.verts.index_update()
        bm.faces.index_update()
        for faces in parts(bm):
            verts = sorted({v for f in faces for v in f.verts}, key=lambda v: v.index)
            if 3 <= len(verts) <= uvm.MAX_MATCH:
                points, normals = world(obj, verts)
                key = uvm.signature(points, len(faces), STACK_TOLERANCE * 10)
                kinds.setdefault(key, []).append((obj, faces, verts, points, normals))
    copied = {}
    for members in kinds.values():
        masters = []   # Different parts can share a signature: each part copies the first master it matches.
        for obj, faces, verts, points, normals in members:
            for m_obj, m_faces, m_verts, m_points, m_normals in masters:
                mapping = uvm.match(m_points, m_normals, points, normals, STACK_TOLERANCE, mirrored)
                sources = None if mapping is None else uvm.corner_sources(
                    [tuple(v.index for v in f.verts) for f in m_faces], [tuple(v.index for v in f.verts) for f in faces],
                    {verts[mapping[i]].index: m_verts[i].index for i in range(len(m_verts))})
                if sources is None:
                    continue
                layer_a, layer_b = meshes[m_obj][1], meshes[obj][1]
                for face, (index, corners) in zip(faces, sources):
                    source = m_faces[index]
                    for loop, corner in zip(face.loops, corners):
                        loop[layer_b].uv = source.loops[corner][layer_a].uv
                    copied[(obj.name, face.index)] = (m_obj.name, source.index)
                break
            else:
                masters.append((obj, faces, verts, points, normals))
    return copied


def copies(islands, copied):
    """{copy island's key: master island's key} for the islands made entirely of copied faces."""
    if not copied:   # Nothing stacked: no island is a copy (every island has a face), so skip indexing every face.
        return {}
    island_of = {(i.obj.name, f.index): faces_key(i) for i in islands for f in i.faces}
    out = {}
    for island in islands:
        sources = [copied.get((island.obj.name, f.index)) for f in island.faces]
        if all(sources):
            out[faces_key(island)] = island_of[sources[0]]
            island.stacked_on, island.uv_area = True, 0.0
    return out


def faces_key(island):
    """An island's identity across re-reads: its object and lowest face index (packing never changes topology). Kept
    on the island once read: a layout asks it of every island many times (about 100,000 calls for 13,000 islands)."""
    if island.key is None:
        island.key = (island.obj.name, min(f.index for f in island.faces))
    return island.key
