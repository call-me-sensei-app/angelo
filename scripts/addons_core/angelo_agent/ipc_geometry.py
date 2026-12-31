# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Evaluated surfaces, transforms, collider sampling and tearing geometry."""

import math
import numpy as np
from .deformable_solver_colliders import _extract_evaluated_colliders


def _safe_inv_xform(obj):
    """Return ``(rot_inv_T, trans_inv)`` for ``obj.matrix_world`` or raise a clear ``ValueError`` on singular scale."""
    mw = np.asarray(obj.matrix_world, dtype=np.float64)
    det = float(np.linalg.det(mw[:3, :3]))
    if not math.isfinite(det) or abs(det) < 1e-12:
        raise ValueError(
            f"Object {obj.name!r} has a singular (zero-scale) transform; apply a non-zero scale before simulating."
        )
    mw_inv = np.asarray(obj.matrix_world.inverted(), dtype=np.float64)
    return mw_inv[:3, :3].T, mw_inv[:3, 3]


def _make_floor_mesh(verts, floor_z=0.0):
    """Create a large outward-facing Z-up static floor collider quad (2 triangles) beneath the scene."""
    if len(verts) > 0:
        cx = float(0.5 * (verts[:, 0].min() + verts[:, 0].max()))
        cy = float(0.5 * (verts[:, 1].min() + verts[:, 1].max()))
        span = max(8.0, float(np.max(np.ptp(verts[:, :2], axis=0))) * 4.0)
    else:
        cx, cy, span = 0.0, 0.0, 8.0
    h = 0.5 * span
    fv = np.array([
        [cx - h, cy - h, float(floor_z)],
        [cx + h, cy - h, float(floor_z)],
        [cx + h, cy + h, float(floor_z)],
        [cx - h, cy + h, float(floor_z)],
    ], dtype=np.float64)
    ft = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int32)
    return fv, ft


def _merge_body_meshes(col_v, col_t, floor_mesh, col_fric=None, col_layer=None):
    parts_v, parts_t, parts_f, parts_l, off = [], [], [], [], 0
    has_attr = (col_fric is not None) or (col_layer is not None)
    if col_v is not None and col_t is not None and len(col_v) > 0 and len(col_t) > 0:
        v0 = np.asarray(col_v, dtype=np.float64).reshape(-1, 3)
        t0 = np.asarray(col_t, dtype=np.int32).reshape(-1, 3)
        parts_v.append(v0)
        parts_t.append(t0 + off)
        if has_attr:
            parts_f.append(np.asarray(col_fric, dtype=np.float64) if col_fric is not None else np.full(len(v0), 0.35))
            parts_l.append(np.asarray(col_layer, dtype=np.float64) if col_layer is not None else np.full(len(v0), 0.002))
        off += len(v0)
    if floor_mesh is not None:
        fv, ft = floor_mesh
        parts_v.append(fv)
        parts_t.append(ft + off)
        if has_attr:
            parts_f.append(np.full(len(fv), 0.45, dtype=np.float64))
            parts_l.append(np.full(len(fv), 0.002, dtype=np.float64))
        off += len(fv)
    if not parts_v:
        return None, None, None, None
    bf = np.concatenate(parts_f) if (has_attr and parts_f) else None
    bl = np.concatenate(parts_l) if (has_attr and parts_l) else None
    return np.vstack(parts_v), np.vstack(parts_t), bf, bl


def _extract_colliders_with_props(colliders, depsgraph=None, default_thickness=0.002):
    """Extract evaluated world-space collider geometry plus per-vertex Blender Collision friction/thickness."""
    if not colliders:
        return None, None, None, None
    all_v, all_t, all_f, all_l = [], [], [], []
    v_off = 0
    has_custom_props = False
    for c in colliders:
        if c is None or getattr(c, "type", "") != "MESH" or c.data is None:
            continue
        cv, ct = _extract_evaluated_colliders([c], depsgraph=depsgraph)
        if cv is None or ct is None or len(cv) == 0 or len(ct) == 0:
            continue
        col_s = getattr(c, "collision", None)
        fric = float(getattr(col_s, "cloth_friction", 5.0)) * 0.05 if col_s is not None else 0.35
        fric = max(0.02, min(1.5, fric))
        thick = float(getattr(col_s, "thickness_outer", default_thickness)) if col_s is not None else default_thickness
        thick = max(0.0005, min(0.05, thick))
        if col_s is not None:
            has_custom_props = True
        all_v.append(cv.astype(np.float64))
        all_t.append(ct.astype(np.int32) + v_off)
        all_f.append(np.full(len(cv), fric, dtype=np.float64))
        all_l.append(np.full(len(cv), thick, dtype=np.float64))
        v_off += len(cv)
    if not all_v:
        return None, None, None, None
    return (
        np.vstack(all_v),
        np.vstack(all_t),
        np.concatenate(all_f) if has_custom_props else None,
        np.concatenate(all_l) if has_custom_props else None,
    )


def _has_active_nla(ad):
    if ad is None:
        return False
    for tr in getattr(ad, "nla_tracks", ()) or ():
        if getattr(tr, "mute", False):
            continue
        if any(not getattr(st, "mute", False) for st in getattr(tr, "strips", ()) or ()):
            return True
    return False


def _is_object_animated(obj):
    if obj is None:
        return False
    ad_o = getattr(obj, "animation_data", None)
    if ad_o and (ad_o.action or ad_o.drivers or _has_active_nla(ad_o)):
        return True
    if getattr(obj, "parent", None) is not None:
        return True
    if any(not getattr(c, "mute", False) for c in (getattr(obj, "constraints", None) or ())):
        return True
    if any(m.type in ("ARMATURE", "HOOK", "CLOTH", "SOFT_BODY", "MESH_CACHE", "MESH_SEQUENCE_CACHE", "SIMPLE_DEFORM", "WAVE", "LATTICE", "NODES") for m in getattr(obj, "modifiers", ())):
        return True
    if getattr(obj, "data", None) is not None and getattr(obj.data, "shape_keys", None) is not None:
        ad = obj.data.shape_keys.animation_data
        if ad and (ad.action or ad.drivers or _has_active_nla(ad)):
            return True
    return False


def _extract_uv_grain(obj, tris_local, n_verts):
    """Derive per-triangle world-space warp (U-axis) grain directions from the active UV layer."""
    mesh = getattr(obj, "data", None)
    if mesh is None or not getattr(mesh, "uv_layers", None) or mesh.uv_layers.active is None:
        return None
    uv_data = mesh.uv_layers.active.data
    if not uv_data or len(tris_local) == 0:
        return None
    mw = np.asarray(obj.matrix_world, dtype=np.float64)
    rot_t, trans = mw[:3, :3].T, mw[:3, 3]
    v_co = np.empty(len(mesh.vertices) * 3, dtype=np.float64)
    mesh.vertices.foreach_get("co", v_co)
    v_w = v_co.reshape(-1, 3) @ rot_t + trans

    if hasattr(mesh, "calc_loop_triangles"):
        mesh.calc_loop_triangles()
        lts = mesh.loop_triangles
        if len(lts) == len(tris_local):
            grain = np.zeros((len(lts), 3), dtype=np.float64)
            valid_any = False
            for ti, lt in enumerate(lts):
                l0, l1, l2 = int(lt.loops[0]), int(lt.loops[1]), int(lt.loops[2])
                i0, i1, i2 = int(lt.vertices[0]), int(lt.vertices[1]), int(lt.vertices[2])
                uv0 = uv_data[l0].uv
                uv1 = uv_data[l1].uv
                uv2 = uv_data[l2].uv
                du1, dv1 = float(uv1.x - uv0.x), float(uv1.y - uv0.y)
                du2, dv2 = float(uv2.x - uv0.x), float(uv2.y - uv0.y)
                det = du1 * dv2 - du2 * dv1
                if abs(det) > 1e-10:
                    e1 = v_w[i1] - v_w[i0]
                    e2 = v_w[i2] - v_w[i0]
                    g = (dv2 * e1 - dv1 * e2) / det
                    gn = float(np.linalg.norm(g))
                    if gn > 1e-10:
                        grain[ti] = g / gn
                        valid_any = True
            return grain if valid_any else None
    return None


def _extract_sharp_tear_seams(obj, base_verts, base_tris, tear_strength_nm):
    """If sharp tear edges exist on ``obj``, split them cleanly and weld via breakable IPC seams.

    Fixes BMesh index rebuild (`index_update()` after `split_edges`) and negative-scale winding flip,
    and returns ``(verts, tris, seams, seam_break, orig_vert_map, tear_edge_keys)`` so torn rims can
    be materialized directly onto ``obj.data`` with preserved UVs, materials, and vertex groups.
    """
    import bmesh

    mesh = obj.data
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bm.verts.index_update()
    bm.edges.index_update()
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    tear_edges = [e for e in bm.edges if (not e.smooth) and len(e.link_faces) == 2]
    if not tear_edges:
        bm.free()
        return base_verts, base_tris, np.zeros((0, 2), dtype=np.int32), np.zeros(0, dtype=np.float64), None, []

    tear_edge_keys = [(min(e.verts[0].index, e.verts[1].index), max(e.verts[0].index, e.verts[1].index)) for e in tear_edges]
    orig_layer = bm.verts.layers.int.new("_ipc_orig_v")
    for v in bm.verts:
        v[orig_layer] = v.index
    bmesh.ops.split_edges(bm, edges=tear_edges)
    bm.verts.index_update()
    bm.faces.index_update()
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    mw = obj.matrix_world
    mw_np = np.asarray(mw, dtype=np.float64)
    flip_winding = bool(np.linalg.det(mw_np[:3, :3]) < 0.0)
    new_verts = np.array([tuple(mw @ v.co) for v in bm.verts], dtype=np.float64)
    orig_map = np.array([v[orig_layer] for v in bm.verts], dtype=np.int32)
    new_tris = []
    for f in bm.faces:
        vs = [v.index for v in f.verts]
        for k in range(1, len(vs) - 1):
            new_tris.append((vs[0], vs[k + 1], vs[k]) if flip_winding else (vs[0], vs[k], vs[k + 1]))
    bm.free()

    by_orig = {}
    for ni, oi in enumerate(orig_map):
        by_orig.setdefault(int(oi), []).append(int(ni))
    seams = []
    for grp in by_orig.values():
        for k in range(1, len(grp)):
            seams.append((grp[0], grp[k]))
    seams_a = np.asarray(seams, dtype=np.int32).reshape(-1, 2) if seams else np.zeros((0, 2), dtype=np.int32)
    breaks_a = np.full(len(seams_a), max(1e-3, float(tear_strength_nm)), dtype=np.float64)
    return new_verts, np.asarray(new_tris, dtype=np.int32).reshape(-1, 3), seams_a, breaks_a, orig_map, tear_edge_keys


def _commit_split_tear_topology(obj, tear_edge_keys):
    """Split the exact sharp tear edges on ``obj.data`` in place, preserving UVs, materials, and vertex groups."""
    import bmesh

    mesh = obj.data
    key_set = set(tear_edge_keys)
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bm.verts.index_update()
    bm.edges.index_update()
    bm.edges.ensure_lookup_table()
    to_split = [
        e for e in bm.edges
        if (min(e.verts[0].index, e.verts[1].index), max(e.verts[0].index, e.verts[1].index)) in key_set
    ]
    if to_split:
        bmesh.ops.split_edges(bm, edges=to_split)
    bm.verts.index_update()
    bm.faces.index_update()
    # Clear stale shape keys before changing vertex count so Blender keeps topology consistent.
    if mesh.shape_keys is not None:
        for kb in list(reversed(mesh.shape_keys.key_blocks)):
            obj.shape_key_remove(kb)
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()
    return len(mesh.vertices)


def _eval_obj_world_verts(obj, depsgraph=None, *, mute_physics=True):
    """Evaluate deformed world-space vertex positions of ``obj`` (following armatures/hooks/parent).

    When ``mute_physics`` is True, temporarily mutes ``CLOTH`` and ``SOFT_BODY`` modifiers on ``obj``
    so unbaked Blender physics never feeds back into IPC pin targets.
    """
    muted = []
    if mute_physics:
        for m in getattr(obj, "modifiers", ()):
            if m.type in ("CLOTH", "SOFT_BODY") and getattr(m, "show_viewport", True):
                m.show_viewport = False
                muted.append(m)
    try:
        if muted and depsgraph is not None and hasattr(depsgraph, "update"):
            depsgraph.update()
        eo = obj.evaluated_get(depsgraph) if depsgraph is not None else obj
        mesh = eo.to_mesh() if hasattr(eo, "to_mesh") else eo.data
        try:
            n = len(mesh.vertices)
            coords = np.empty(n * 3, dtype=np.float64)
            mesh.vertices.foreach_get("co", coords)
            coords = coords.reshape(n, 3)
            mw = np.asarray(eo.matrix_world, dtype=np.float64)
            return coords @ mw[:3, :3].T + mw[:3, 3]
        finally:
            if hasattr(eo, "to_mesh_clear") and mesh is not eo.data:
                eo.to_mesh_clear()
    finally:
        for m in muted:
            m.show_viewport = True
        if muted and depsgraph is not None and hasattr(depsgraph, "update"):
            depsgraph.update()


def _detect_scene_wind(scene):
    """Sum active Blender WIND force field vectors in the scene (m/s)."""
    wind = np.zeros(3, dtype=np.float64)
    if scene is None:
        return wind
    for o in scene.objects:
        fld = getattr(o, "field", None)
        if fld is None or getattr(fld, "type", "") != "WIND":
            continue
        strength = float(getattr(fld, "strength", 0.0))
        if abs(strength) < 1e-6:
            continue
        rot = np.asarray(o.matrix_world.to_3x3(), dtype=np.float64)
        axis = rot @ np.array([0.0, 0.0, 1.0], dtype=np.float64)
        nrm = float(np.linalg.norm(axis))
        if nrm > 1e-8:
            wind += (axis / nrm) * strength
    return wind


def _discover_modifier_colliders(obj, scene, collision_collection=None):
    """Collect active Blender COLLISION mesh objects visible to ``obj`` (including nested sub-collections)."""
    if scene is None:
        return []
    if collision_collection is not None:
        pool = list(getattr(collision_collection, "all_objects", collision_collection.objects))
    else:
        pool = list(scene.objects)
    out = []
    seen = set()
    for o in pool:
        if o == obj or id(o) in seen or o.type != "MESH" or o.data is None or not o.data.vertices:
            continue
        if getattr(o, "hide_viewport", False):
            continue
        if "angelo_cloth_sweep_owner_id" in o or "angelo_yarn_owner_id" in o:
            continue
        if any(m.type == "COLLISION" and getattr(m, "show_viewport", True) and getattr(o.collision, "use", True) for m in o.modifiers):
            seen.add(id(o))
            out.append(o)
    return out


def _measure_stretch_ratios(rest_verts, cur_verts, edge_arr, rest_lens):
    """Compute true max and 95th-percentile edge stretch ratios relative to rest edge lengths."""
    if len(edge_arr) == 0 or len(rest_lens) == 0:
        return 1.0, 1.0
    cur_lens = np.linalg.norm(cur_verts[edge_arr[:, 0]] - cur_verts[edge_arr[:, 1]], axis=1)
    ratios = cur_lens / np.maximum(rest_lens, 1e-9)
    return float(np.max(ratios)), float(np.percentile(ratios, 95.0))


def _measure_seam_gaps_mm(cur_verts, seam_edges):
    if seam_edges is None or len(seam_edges) == 0:
        return 0.0, 0.0
    gaps_mm = np.linalg.norm(cur_verts[seam_edges[:, 0]] - cur_verts[seam_edges[:, 1]], axis=1) * 1000.0
    return float(np.max(gaps_mm)), float(np.mean(gaps_mm))


def _mesh_topology_diagnostics(obj):
    """Return watertightness, boundary/nonmanifold edge counts, and transform diagnostics for ``obj``."""
    mw = np.asarray(obj.matrix_world, dtype=np.float64)
    det = float(np.linalg.det(mw[:3, :3]))
    mesh = obj.data
    edge_face_counts = {}
    for poly in mesh.polygons:
        for a, b in poly.edge_keys:
            k = (a, b) if a < b else (b, a)
            edge_face_counts[k] = edge_face_counts.get(k, 0) + 1
    boundary_edges = sum(1 for c in edge_face_counts.values() if c == 1)
    nonmanifold_edges = sum(1 for c in edge_face_counts.values() if c > 2)
    return {
        "boundary_edges": int(boundary_edges),
        "nonmanifold_edges": int(nonmanifold_edges),
        "is_watertight": bool(len(edge_face_counts) > 0 and boundary_edges == 0 and nonmanifold_edges == 0),
        "negative_scale": bool(det < 0.0),
        "singular_scale": bool((not math.isfinite(det)) or abs(det) < 1e-12),
    }
