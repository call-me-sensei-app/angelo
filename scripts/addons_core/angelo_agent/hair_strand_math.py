# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python shared hair strand topology analyzer & parallel-transport frame engine (NO_NUMPY_OK).

Operates on plain vertex/face/UV sequences so host tests and Blender operators execute the exact
same strand detection, ring marching, geodesic fallback, region classification, and frame transport.
Never assumes one connected component equals one strand: supports welded bangs, shared roots,
open strips, thickened strips, closed tubes, tapered triangle tips, and irregular imported meshes.
"""

from .hair_strand_geom import (  # noqa: F401
    _EPS,
    _classify_topology,
    _project_normal,
    _ring_width_thickness,
    _rodrigues,
    _verify_root_tip_direction,
    classify_strand_region,
    infer_head_frame,
    parallel_transport_frames,
    v_add,
    v_cross,
    v_dist,
    v_dot,
    v_len,
    v_mean,
    v_norm,
    v_scale,
    v_sub,
)
from .hair_strand_rings import (  # noqa: F401
    _component_maps,
    _edge_key,
    _find_best_seed_ring,
    _geodesic_bands_fallback,
    _march_quad_rings,
    _split_face_groups,
    _trace_boundary_loops,
)
from .hair_strand_spec import (
    MAX_ANALYZE_FACES,
    MAX_ANALYZE_VERTS,
    MAX_STRANDS_ANALYZED,  # noqa: F401
    Strand,
    StrandAnalysis,
)


def analyze_hair_mesh(
    verts,
    faces,
    *,
    face_uvs=None,
    head_center=None,
    head_radii=None,
    scalp_points=None,
    root_edges=None,
    region_hints=None,
):
    """Analyze any hair mesh into canonical ``Strand`` records.

    Parameters
    ----------
    verts: sequence of ``(x, y, z)`` floats in consistent world or object space.
    faces: sequence of vertex-index tuples (triangles, quads, or n-gons).
    face_uvs: optional sequence aligned with ``faces``, each a sequence of ``(u, v)`` per face corner.
    head_center, head_radii: optional explicit head frame; inferred from hair bounds when omitted.
    scalp_points: optional sampled scalp surface points for precise root detection.
    root_edges: optional set of canonical ``(min_v, max_v)`` authored root boundary edges.
    region_hints: optional dict ``{strand_index_or_id: region}``.
    """
    n_v, n_f = len(verts), len(faces)
    if n_v > MAX_ANALYZE_VERTS or n_f > MAX_ANALYZE_FACES:
        raise ValueError(
            f"Hair mesh exceeds analysis budget ({n_v} verts, {n_f} faces; limit {MAX_ANALYZE_VERTS})"
        )
    hc, hr = infer_head_frame(verts, head_center=head_center, head_radii=head_radii)
    if n_v == 0 or n_f == 0:
        return StrandAnalysis((), (), hc, hr, n_v, n_f, ("Empty hair mesh",))

    groups = _split_face_groups(faces, face_uvs=face_uvs)
    strands = []
    unresolved_faces = []
    warnings = []
    region_hints = region_hints or {}

    for gi, comp_faces in enumerate(groups):
        sid = f"strand_{gi:03d}"
        edge_faces, vert_edges, _vf, vlist = _component_maps(faces, comp_faces)
        seed_ring, is_closed = _find_best_seed_ring(
            verts, faces, comp_faces, edge_faces, vert_edges, hc, hr,
            scalp_points=scalp_points, root_edges=root_edges,
        )

        rings = ()
        used_faces = set()
        tip_kind = "UNRESOLVED"
        tip_vertex = -1
        coverage = 0.0
        confidence = 0.0

        if seed_ring is not None and len(seed_ring) >= 2:
            marched_rings, used_faces, tip_kind, tip_vertex = _march_quad_rings(
                verts, faces, comp_faces, seed_ring, is_closed, edge_faces,
            )
            coverage = len(used_faces) / max(1, len(comp_faces))
            if len(marched_rings) >= 2 and coverage >= 0.55:
                rings = tuple(marched_rings)
                confidence = min(1.0, 0.72 + 0.28 * coverage)
                if tip_kind == "APEX" and tip_vertex >= 0:
                    # Do not reverse if we already marched cleanly to a terminal apex
                    pass
                else:
                    rev_rings = _verify_root_tip_direction(
                        verts, rings, hc, hr, scalp_points=scalp_points,
                        face_indices=comp_faces, faces=faces, face_uvs=face_uvs,
                    )
                    if rev_rings != rings:
                        rings = rev_rings

        # Fallback: root-seeded geodesic distance banding for irregular / triangulated / branched strands
        used_geodesic = False
        if len(rings) < 2:
            used_geodesic = True
            rings, centerline, arc_lengths, tip_kind, tip_vertex, confidence = _geodesic_bands_fallback(
                verts, faces, comp_faces, hc, hr, scalp_points=scalp_points,
            )
            used_faces = set(comp_faces) if len(rings) >= 2 else set()
            coverage = 1.0 if used_faces else 0.0
        else:
            centerline = tuple(v_mean([verts[v] for v in r]) for r in rings)
            if tip_kind == "APEX" and tip_vertex >= 0:
                centerline = centerline + (verts[tip_vertex],)
            arc = [0.0]
            for i in range(1, len(centerline)):
                arc.append(arc[-1] + v_dist(centerline[i - 1], centerline[i]))
            arc_lengths = tuple(arc)

        if len(rings) < 2:
            unresolved_faces.extend(comp_faces)
            strands.append(Strand(
                strand_id=sid,
                topology="UNRESOLVED",
                rings=(),
                face_indices=tuple(comp_faces),
                corner_charts=tuple(tuple(faces[fi]) for fi in comp_faces),
                centerline=(v_mean([verts[v] for v in vlist]),),
                arc_lengths=(0.0,),
                root_frame=((0.0, 0.0, -1.0), (0.0, -1.0, 0.0), (1.0, 0.0, 0.0)),
                frames=(((0.0, 0.0, -1.0), (0.0, -1.0, 0.0), (1.0, 0.0, 0.0)),),
                tip_kind="UNRESOLVED",
                tip_vertex=-1,
                region="unknown",
                confidence=0.0,
                protected_rings=(),
                width_profile=(0.0,),
                thickness_profile=(0.0,),
                vertex_indices=tuple(vlist),
            ))
            continue

        # Compute parallel-transported local frames anchored to outward scalp normal at root
        root_outward = v_norm(v_sub(centerline[0], hc), (0.0, -1.0, 0.0))
        frames = parallel_transport_frames(centerline, root_outward)
        ring_frames = frames[:len(rings)]
        widths, thicknesses = [], []
        for r, c, fr in zip(rings, centerline[:len(rings)], ring_frames):
            w, th = _ring_width_thickness(verts, r, c, fr)
            widths.append(w)
            thicknesses.append(th)

        if used_geodesic:
            topo = "BRANCHED" if confidence >= 0.4 else "UNRESOLVED"
        else:
            topo = _classify_topology(rings, is_closed, tip_kind, thicknesses, widths, coverage)

        mid_pt = centerline[len(centerline) // 2]
        region = region_hints.get(sid) or region_hints.get(gi) or classify_strand_region(
            centerline[0], mid_pt, centerline[-1],
            arc_lengths[-1] if arc_lengths else 0.0,
            (sum(widths) / len(widths)) if widths else 0.0,
            hc, hr,
        )
        protected = tuple(sorted({0, len(rings) - 1}))
        strands.append(Strand(
            strand_id=sid,
            topology=topo,
            rings=rings,
            face_indices=tuple(comp_faces),
            corner_charts=tuple(tuple(faces[fi]) for fi in comp_faces),
            centerline=centerline,
            arc_lengths=arc_lengths,
            root_frame=frames[0],
            frames=frames,
            tip_kind=tip_kind,
            tip_vertex=tip_vertex,
            region=region,
            confidence=confidence,
            protected_rings=protected,
            width_profile=tuple(widths),
            thickness_profile=tuple(thicknesses),
            vertex_indices=tuple(vlist),
        ))

    if unresolved_faces:
        warnings.append(f"{len(unresolved_faces)} faces across unresolved strands fell back to raw geometry")

    return StrandAnalysis(
        strands=tuple(strands),
        unresolved_faces=tuple(unresolved_faces),
        head_center=hc,
        head_radii=hr,
        vert_count=n_v,
        face_count=n_f,
        warnings=tuple(warnings),
    )
