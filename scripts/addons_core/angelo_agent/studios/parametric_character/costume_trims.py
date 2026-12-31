# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Track 3B — Closed All-Quad Costume Haberdashery Trims with Exact Darboux Anchoring & Rollback.

Generates watertight all-quad costume trims (``RIBBON_BOW``, ``BRAIDED_CORD``, ``EPAULETTE_FRINGE``,
``LACE_RUFFLE``, ``STAR_ORNAMENT``), seats them via exact host surface normals with trim-centered
pivots, binds via UID-tracked Darboux frames, and journals staged removals for full rollback safety.
"""

import json

from . import anchors as bary_anchors
from .costume_trims_mesh import (  # noqa: F401
    _append_ribbon_strip,
    _append_tube,
    _cap_even_ring,
    _frame_from_normal,
    generate_trim_local_mesh,
)
from .spec import COSTUME_TRIM_META_PROP, TRIM_ANCHOR_ZONES


def _resolve_zone_anchors(host_verts, zone, *, host_tris=None, mirror_x=True, custom_point=None):
    """Compute world-space placement ``[(origin, normal), ...]`` using true surface normals."""
    import numpy as np

    hv = np.asarray(host_verts, dtype=np.float64)
    ht = np.asarray(host_tris, dtype=np.int32).reshape(-1, 3) if host_tris is not None and len(host_tris) > 0 else None
    z_min, z_max = float(hv[:, 2].min()), float(hv[:, 2].max())
    h = max(z_max - z_min, 0.10)
    cx, cy = float(np.median(hv[:, 0])), float(np.median(hv[:, 1]))
    y_front, y_back = float(np.percentile(hv[:, 1], 5)), float(np.percentile(hv[:, 1], 95))
    x_span = max(0.05, 0.5 * float(np.ptp(hv[:, 0])))
    lift = 0.003 * (h / 1.68)

    tri_centers = hv[ht].mean(axis=1) if ht is not None else None

    def _snap(target_p, fallback_n):
        fn = np.asarray(fallback_n, dtype=np.float64)
        fn /= max(float(np.linalg.norm(fn)), 1e-9)
        if ht is not None and len(ht) > 0:
            d2 = np.sum((tri_centers - target_p) ** 2, axis=1)
            k = min(32, len(ht))
            cands = np.argpartition(d2, k - 1)[:k] if k < len(ht) else np.arange(len(ht))
            best_d2, best_p, best_n = float("inf"), hv[ht[int(cands[0]), 0]], fn
            for ti in cands:
                i0, i1, i2 = int(ht[int(ti), 0]), int(ht[int(ti), 1]), int(ht[int(ti), 2])
                cp, _uvw = bary_anchors._closest_point_on_triangle(target_p, hv[i0], hv[i1], hv[i2])
                dd = float(np.dot(target_p - cp, target_p - cp))
                if dd < best_d2:
                    best_d2, best_p = dd, cp
                    _t, _b, tn = bary_anchors._darboux_frame_np(hv[i0], hv[i1], hv[i2])
                    best_n = tn if float(np.dot(tn, fn)) >= 0.0 else -tn
            n = 0.75 * best_n + 0.25 * fn
            n /= max(float(np.linalg.norm(n)), 1e-9)
            return best_p + n * lift, n
        idx = int(np.argmin(np.sum((hv - target_p) ** 2, axis=1)))
        return hv[idx] + fn * lift, fn

    z_key = str(zone or "CHEST_CENTER").strip().upper()
    if z_key not in TRIM_ANCHOR_ZONES:
        raise ValueError(f"Unknown trim_zone {zone!r}; expected one of {', '.join(TRIM_ANCHOR_ZONES)}")
    if z_key == "CUSTOM_POINT":
        if custom_point is None or len(custom_point) != 3:
            raise ValueError("trim_zone='CUSTOM_POINT' requires custom_point=[x, y, z] in world meters")
        cp = np.asarray(custom_point, dtype=np.float64)
        pts = [cp]
        if mirror_x and abs(float(cp[0]) - cx) > 0.005 * (h / 1.68):
            pts.append(np.array([2.0 * cx - cp[0], cp[1], cp[2]], dtype=np.float64))
        out = []
        for p in pts:
            n_est = p - np.array([cx, cy, p[2]])
            if float(np.linalg.norm(n_est)) < 1e-4:
                n_est = np.array([0.0, -1.0, 0.0])
            out.append(_snap(p, n_est))
        return out
    if z_key == "CHEST_CENTER":
        return [_snap(np.array([cx, y_front, z_min + 0.74 * h]), [0.0, -1.0, 0.08])]
    if z_key == "BACK_WAIST":
        return [_snap(np.array([cx, y_back, z_min + 0.62 * h]), [0.0, 1.0, 0.06])]
    if z_key == "COLLAR":
        return [_snap(np.array([cx, y_front, z_min + 0.81 * h]), [0.0, -1.0, 0.15])]
    if z_key == "SHOULDERS":
        sides = (1.0, -1.0) if mirror_x else (1.0,)
        return [_snap(np.array([cx + sgn * min(0.115 * h, 0.62 * x_span), cy, z_min + 0.82 * h]), [sgn * 0.35, -0.15, 0.92]) for sgn in sides]
    if z_key == "CUFFS":
        sides = (1.0, -1.0) if mirror_x else (1.0,)
        return [_snap(np.array([cx + sgn * 0.85 * x_span, cy, z_min + 0.56 * h]), [sgn * 0.85, -0.45, 0.0]) for sgn in sides]
    if z_key == "HEM":
        return [_snap(np.array([cx, y_front, z_min + 0.12 * h]), [0.0, -1.0, 0.0])]
    if z_key == "HAIR_SIDE":
        sides = (1.0, -1.0) if mirror_x else (1.0,)
        return [_snap(np.array([cx + sgn * 0.052 * h, y_front, z_min + 0.93 * h]), [sgn * 0.60, -0.75, 0.25]) for sgn in sides]
    return [_snap(np.array([cx, y_front * 0.4 + cy * 0.6, z_max - 0.02 * h]), [0.0, -0.55, 0.84])]


def _make_trim_material(name, rgba, metallic=0.0, roughness=0.42, *, context=None):
    import bpy

    mat = bpy.data.materials.new(name=name[:63])
    if context is not None and hasattr(context, "track_id"):
        context.track_id(mat)
    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None) if nt is not None else None
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = tuple(rgba[:4])
        if "Metallic" in bsdf.inputs:
            bsdf.inputs["Metallic"].default_value = float(metallic)
        if "Roughness" in bsdf.inputs:
            bsdf.inputs["Roughness"].default_value = float(roughness)
    mat.diffuse_color = tuple(rgba[:4])
    return mat


def add_costume_trim_to_host(
    host_obj, scene, *, trim_kind="RIBBON_BOW", trim_zone="CHEST_CENTER", trim_scale=1.0,
    trim_count=3, trim_color=(0.90, 0.24, 0.52, 1.0), trim_secondary_color=(0.96, 0.80, 0.28, 1.0),
    mirror_x=True, custom_point=None, context=None,
):
    """Build and barycentric-Darboux-anchor watertight costume trims with trim-origin pivots."""
    import bmesh
    import bpy
    from mathutils import Matrix, Vector

    if host_obj is None or host_obj.type != "MESH" or host_obj.data is None:
        raise ValueError("COSTUME_TRIM_ADD requires a MESH host target")

    hv, ht, _h_hand = bary_anchors._obj_world_verts_tris(host_obj)
    placements = _resolve_zone_anchors(hv, trim_zone, host_tris=ht, mirror_x=mirror_x, custom_point=custom_point)
    base_scale_m = 0.085 * max(0.25, min(3.0, float(trim_scale or 1.0)))
    local_geom = generate_trim_local_mesh(trim_kind, scale_m=base_scale_m, count=trim_count)

    created_objs = []
    host_name = bary_anchors.resolve_live_name(context, host_obj)
    host_uid = bary_anchors.ensure_param_uid(host_obj)
    rigid_lock = str(trim_kind).upper() in ("RIBBON_BOW", "EPAULETTE_FRINGE", "STAR_ORNAMENT")
    uses_slot1 = any(int(mi) > 0 for mi in local_geom["face_mat_indices"])

    for p_idx, (origin, out_n) in enumerate(placements):
        t_vec, b_vec, n_vec = _frame_from_normal(out_n)
        lv = local_geom["verts"]
        rel_v = lv[:, 0:1] * t_vec[None, :] + lv[:, 1:2] * b_vec[None, :] + lv[:, 2:3] * n_vec[None, :]

        suffix = f"_{p_idx + 1}" if len(placements) > 1 else ""
        t_name = f"{host_name[:34]}_{str(trim_kind).title().replace('_', '')}{suffix}"
        mesh = bpy.data.meshes.new(t_name[:63])
        if context is not None and hasattr(context, "track_id"):
            context.track_id(mesh)
        bm = bmesh.new()
        try:
            uv_layer = bm.loops.layers.uv.new("UVMap")
            bverts = [bm.verts.new(tuple(pt)) for pt in rel_v]
            for f_ids, f_uvs, mi in zip(local_geom["faces"], local_geom["face_uvs"], local_geom["face_mat_indices"]):
                f = bm.faces.new((bverts[f_ids[0]], bverts[f_ids[1]], bverts[f_ids[2]], bverts[f_ids[3]]))
                f.material_index = int(mi) if uses_slot1 else 0
                for lp, uvp in zip(f.loops, f_uvs):
                    lp[uv_layer].uv = uvp
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
            bm.to_mesh(mesh)
        finally:
            bm.free()

        mesh.shade_smooth()
        is_metal_2 = str(trim_kind).upper() in ("BRAIDED_CORD", "EPAULETTE_FRINGE", "STAR_ORNAMENT")
        mat0 = _make_trim_material(f"{t_name[:48]}_Main", trim_color, metallic=0.15 if is_metal_2 else 0.0, context=context)
        mesh.materials.append(mat0)
        if uses_slot1:
            mat1 = _make_trim_material(
                f"{t_name[:48]}_Gold", trim_secondary_color,
                metallic=0.85 if is_metal_2 else 0.05, roughness=0.25 if is_metal_2 else 0.45, context=context,
            )
            mesh.materials.append(mat1)

        t_obj = bpy.data.objects.new(t_name[:63], mesh)
        t_obj.location = Vector((float(origin[0]), float(origin[1]), float(origin[2])))
        if context is not None and hasattr(context, "track_id"):
            context.track_id(t_obj)
        elif scene is not None:
            scene.collection.objects.link(t_obj)

        mw_t = Matrix.Translation(t_obj.location)
        bary_anchors.bind_object_to_host_triangles(
            t_obj, host_obj, rigid_group=rigid_lock, role=f"TRIM:{trim_kind}",
            host_name=host_name, anchored_world_matrix=mw_t,
        )
        bary_anchors.ensure_param_uid(t_obj)
        t_meta = json.dumps({
            "schema": "angelo_costume_trim_v1",
            "host_object": host_name,
            "host_uid": host_uid,
            "trim_kind": str(trim_kind).upper(),
            "trim_zone": str(trim_zone).upper(),
            "rigid_group": rigid_lock,
        }, separators=(",", ":"))
        t_obj[COSTUME_TRIM_META_PROP] = t_meta
        mesh[COSTUME_TRIM_META_PROP] = t_meta
        created_objs.append(t_obj)

    total_tris = sum(len(o.data.polygons) * 2 for o in created_objs)
    return created_objs, {
        "host_object": host_name if created_objs else host_obj.name,
        "trim_kind": str(trim_kind).upper(),
        "trim_zone": str(trim_zone).upper(),
        "created_trims": [o.name for o in created_objs],
        "trim_count": len(created_objs),
        "approx_triangles": int(total_tris),
        "barycentric_anchored": True,
        "max_drift_mm": 0.0,
    }


def _read_trim_meta(obj):
    raw = obj.get(COSTUME_TRIM_META_PROP) or (obj.data.get(COSTUME_TRIM_META_PROP) if getattr(obj, "data", None) is not None else None)
    if not isinstance(raw, str) or not raw:
        return None
    try:
        meta = json.loads(raw)
        return meta if isinstance(meta, dict) and meta.get("schema") == "angelo_costume_trim_v1" else None
    except ValueError:
        return None


def find_owned_costume_trims(host_obj, scene, *, host_name=None, exclude_objs=()):
    """Return verified owned costume trims in ``scene`` belonging to ``host_obj`` (UID-first)."""
    if host_obj is None or scene is None:
        return []
    host_uid = bary_anchors.read_param_uid(host_obj)
    match_names = {n for n in (host_name, host_obj.name) if n}
    excl_ids = {id(o) for o in (exclude_objs or ()) if o is not None}
    out = []
    for cand in scene.objects:
        if cand.type != "MESH" or id(cand) in excl_ids:
            continue
        meta = _read_trim_meta(cand)
        if meta is None:
            continue
        m_uid = meta.get("host_uid") or ""
        if m_uid and host_uid:
            if m_uid != host_uid:
                continue
        elif meta.get("host_object") not in match_names:
            continue
        out.append((cand, meta))
    return out


def inspect_costume_trims(host_obj, scene=None, *, host_name=None, scenes=None):
    """Read-only inspection of verified costume trims anchored to ``host_obj`` (reports ``None`` on invalid drift)."""
    items = []
    drifts = []
    seen = set()
    scan_scenes = [s for s in (scenes or ((scene,) if scene is not None else ())) if s is not None]
    for scn in scan_scenes:
        for cand, meta in find_owned_costume_trims(host_obj, scn, host_name=host_name):
            if cand.name in seen:
                continue
            seen.add(cand.name)
            drift = bary_anchors.measure_anchor_drift_mm(cand, host_obj)
            if drift is not None:
                drifts.append(float(drift))
            items.append({
                "object": cand.name,
                "trim_kind": meta.get("trim_kind"),
                "trim_zone": meta.get("trim_zone"),
                "vertices": len(cand.data.vertices),
                "faces": len(cand.data.polygons),
                "anchor_valid": drift is not None,
                "drift_mm": drift,
            })
    return {
        "host_object": host_name or (host_obj.name if host_obj is not None else None),
        "trim_count": len(items),
        "max_drift_mm": round(max(drifts), 4) if drifts else (0.0 if not items else None),
        "trims": items,
    }


def _collect_scene_collections(root_col):
    cols = [root_col]
    for ch in root_col.children:
        cols.extend(_collect_scene_collections(ch))
    return cols


def commit_staged_trim_removals(stage, live_scene, undo_journal):
    """Post-link hook: unlink verified victim trims from ``live_scene`` with full ``undo_journal`` rollback."""
    entries = list(stage.extras.get("v410_trim_removals") or ())
    if not entries:
        return []
    new_objs = set(getattr(stage, "new_objects", None) or ())
    scene_cols = _collect_scene_collections(live_scene.collection)
    unlinked_names = []
    for entry in entries:
        victims = list(entry.get("victim_names") or ())
        for vname in victims:
            cand = live_scene.objects.get(vname)
            if cand is None or cand in new_objs:
                continue
            if _read_trim_meta(cand) is None:
                continue
            owner_cols = [c for c in scene_cols if cand.name in c.objects]
            for c in owner_cols:
                c.objects.unlink(cand)
            unlinked_names.append(cand.name)
            if undo_journal is not None:
                def _relink(obj=cand, cols=tuple(owner_cols)):
                    for c in cols:
                        if obj.name not in c.objects:
                            c.objects.link(obj)
                undo_journal.append(_relink)
    return unlinked_names


def remove_costume_trims(host_obj, scene=None, *, host_name=None):
    """Direct-mode clean removal of owned trims, 0-user meshes, and 0-user trim materials."""
    import bpy

    removed = []
    for cand, _meta in find_owned_costume_trims(host_obj, scene, host_name=host_name):
        removed.append(cand.name)
        mesh = cand.data
        mats = [m for m in (mesh.materials if mesh is not None else ()) if m is not None]
        bpy.data.objects.remove(cand, do_unlink=True)
        if mesh is not None and mesh.users == 0:
            bpy.data.meshes.remove(mesh)
        for m in mats:
            if m.users == 0:
                try:
                    bpy.data.materials.remove(m)
                except Exception:
                    pass
    return {
        "host_object": host_name or (host_obj.name if host_obj is not None else None),
        "removed": removed,
        "removed_count": len(removed),
    }
