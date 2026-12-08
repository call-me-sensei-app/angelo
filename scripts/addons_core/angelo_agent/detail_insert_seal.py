# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Identify base openings before conformance and close only their surface components."""

from collections import Counter


def base_rims(part):
    """One rim set per open component. An upper or branched opening makes the part ineligible."""
    pending = {edge for edge in part.edges if edge.is_boundary}
    groups = []
    while pending:
        faces = set()
        stack = list(next(iter(pending)).link_faces)
        rims = set()
        while stack:
            face = stack.pop()
            if face in faces:
                continue
            faces.add(face)
            for edge in face.edges:
                if edge.is_boundary:
                    rims.add(edge)
                elif not edge.is_manifold or not edge.is_contiguous:
                    return None
                else:
                    stack.extend(other for other in edge.link_faces if other not in faces)
        degrees = Counter(vert for edge in rims for vert in edge.verts)
        bottom = min(vert.co.z for face in faces for vert in face.verts)
        # Authored flat bases can be compared exactly in their own mesh coordinates. Assess this before any
        # baking or conformance so a warped result cannot turn a kit's upper opening into a base rim.
        if any(degree != 2 or vert.co.z != bottom for vert, degree in degrees.items()):
            return None
        pending.difference_update(rims)
        groups.append(rims)
    return groups


def _loop_count(rims):
    remaining, count = set(rims), 0
    while remaining:
        count += 1
        stack = [remaining.pop()]
        while stack:
            for vert in stack.pop().verts:
                for edge in vert.link_edges:
                    if edge in remaining:
                        remaining.remove(edge)
                        stack.append(edge)
    return count


def seal(bm, groups, up, depth):
    """One fill per connected component keeps concentric rims together and closed shells untouched."""
    import bmesh

    count = 0
    for rims in groups:
        count += _loop_count(rims)
        extruded = bmesh.ops.extrude_edge_only(bm, edges=list(rims))["geom"]
        points = [elem for elem in extruded if isinstance(elem, bmesh.types.BMVert)]
        bmesh.ops.translate(bm, vec=-up * depth, verts=points)
        bottom = [elem for elem in extruded if isinstance(elem, bmesh.types.BMEdge) and elem.is_boundary]
        if len(bottom) != len(rims):
            return None
        filled = bmesh.ops.triangle_fill(bm, edges=bottom, use_beauty=True, use_dissolve=False, normal=-up)
        caps = [face for face in filled["geom"] if isinstance(face, bmesh.types.BMFace)]
        if any(edge.is_manifold and not edge.is_contiguous for edge in bottom):
            bmesh.ops.reverse_faces(bm, faces=caps, flip_multires=False)
        new_faces = [face for face in extruded if isinstance(face, bmesh.types.BMFace)] + caps
        if not new_faces or any(not edge.is_contiguous for face in new_faces for edge in face.edges):
            return None
        if any(not edge.is_manifold for edge in (*rims, *bottom)):
            return None
    return count
