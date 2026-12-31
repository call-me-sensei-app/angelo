# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cloth Physics Parameter Sweep (stiffness × fold_memory / fabrics) & 3D Comparison Grid.

Runs deterministic multi-variant cloth simulations (Exact IPC or Fast Deformable) from a clean
``Angelo_SimRest`` baseline, measures quantitative drape & signed-dihedral pleat-retention metrics
directly from final simulated coordinates (accurate under both ``APPLY_FRAME`` and ``SHAPE_KEYS``),
gates recommendations strictly on converged zero-crossing zero-penetration variants, optionally
spawns a render-hidden owned 3D side-by-side comparison gallery (materialized via journaled post-link
commit hook during staged execution), and reproduces the chosen winner cleanly onto the hero garment.

Pure-NumPy metric helpers can be imported and host-tested without Blender (lazy ``bpy`` imports).
"""

import hashlib
import json
import math
import time
import uuid

from .spec import (
    DEFAULT_SWEEP_FOLD_MEMORY,
    DEFAULT_SWEEP_STIFFNESS,
    MAX_SWEEP_VARIANTS,
    SWEEP_COLLECTION_PREFIX,
    SWEEP_META_PROP,
    SWEEP_OWNER_ID_PROP,
    SWEEP_PRESET_MATRICES,
    SWEEP_VARIANT_PROP,
    build_sweep_matrix_detailed,
)


def _compute_signed_dihedral_angles(verts, tris, mask_verts=None, pair_arr=None):
    """Compute signed dihedral fold angles in ``[-pi, +pi]`` across consistently oriented interior edges.

    For each interior edge ``(u, v)`` shared by triangles ``(t0, t1)`` where ``t0`` traverses ``u->v``
    and ``t1`` traverses ``v->u``, the signed fold angle is ``atan2(dot(cross(n0, n1), e_hat), dot(n0, n1))``.
    An inverted mountain<->valley fold flips sign cleanly and scores 0% retention instead of 100%.
    """
    import numpy as np

    if len(tris) < 2:
        return np.zeros(0, dtype=np.float64), np.zeros((0, 4), dtype=np.int32)

    p0 = verts[tris[:, 0]]
    p1 = verts[tris[:, 1]]
    p2 = verts[tris[:, 2]]
    fn = np.cross(p1 - p0, p2 - p0)
    fl = np.linalg.norm(fn, axis=1, keepdims=True)
    fn = fn / np.maximum(fl, 1e-12)

    if pair_arr is None:
        # Record directed half-edges so t0 always runs u -> v and t1 runs v -> u.
        edge_to_tris = {}
        for ti, tri in enumerate(tris):
            a, b, c = int(tri[0]), int(tri[1]), int(tri[2])
            for u, v in ((a, b), (b, c), (c, a)):
                ek = (u, v) if u < v else (v, u)
                lst = edge_to_tris.get(ek)
                entry = (ti, u, v)
                if lst is None:
                    edge_to_tris[ek] = [entry]
                elif len(lst) == 1:
                    lst.append(entry)

        pairs = []
        for (u_min, v_max), tlist in edge_to_tris.items():
            if len(tlist) != 2:
                continue
            if mask_verts is not None and not (mask_verts[u_min] and mask_verts[v_max]):
                continue
            (t0, u0, v0), (t1, _u1, _v1) = tlist[0], tlist[1]
            # Store directed edge (u0, v0) following t0's winding so sign is canonical.
            pairs.append((u0, v0, t0, t1))

        if not pairs:
            return np.zeros(0, dtype=np.float64), np.zeros((0, 4), dtype=np.int32)
        pair_arr = np.asarray(pairs, dtype=np.int32)

    if len(pair_arr) == 0:
        return np.zeros(0, dtype=np.float64), pair_arr

    n0 = fn[pair_arr[:, 2]]
    n1 = fn[pair_arr[:, 3]]
    e_vec = verts[pair_arr[:, 1]] - verts[pair_arr[:, 0]]
    e_len = np.linalg.norm(e_vec, axis=1, keepdims=True)
    e_hat = e_vec / np.maximum(e_len, 1e-12)
    sin_term = np.sum(np.cross(n0, n1) * e_hat, axis=1)
    cos_term = np.clip(np.sum(n0 * n1, axis=1), -1.0, 1.0)
    angles = np.arctan2(sin_term, cos_term)
    return angles, pair_arr


def _compute_interior_dihedral_angles(verts, tris, mask_verts=None):
    """Backwards-compatible signed dihedral helper returning ``(angles, pair_arr)``."""
    return _compute_signed_dihedral_angles(verts, tris, mask_verts=mask_verts)


def measure_cloth_drape_metrics(rest_verts, sim_verts, tris, *, hem_indices=(), pleat_indices=()):
    """Compute quantitative drape, flare, silhouette width & signed pleat-retention metrics (pure NumPy)."""
    import numpy as np

    rv = np.asarray(rest_verts, dtype=np.float64).reshape(-1, 3)
    sv = np.asarray(sim_verts, dtype=np.float64).reshape(-1, 3)
    tr = np.asarray(tris, dtype=np.int32).reshape(-1, 3)
    n_v = len(rv)
    if n_v == 0 or len(sv) != n_v or len(tr) == 0:
        return {
            "valid": False,
            "hem_flare_radius_mm": 0.0,
            "hem_flare_delta_mm": 0.0,
            "drape_drop_mm": 0.0,
            "silhouette_width_mm": 0.0,
            "pleat_retention_pct": None,
            "inverted_crease_edges": 0,
            "mean_displacement_mm": 0.0,
        }

    h_idx = [int(i) for i in hem_indices if 0 <= int(i) < n_v]
    if not h_idx:
        z_min, z_max = float(rv[:, 2].min()), float(rv[:, 2].max())
        z_cut = z_min + 0.15 * max(1e-4, z_max - z_min)
        h_idx = np.nonzero(rv[:, 2] <= z_cut)[0].tolist()
    h_arr = np.asarray(h_idx, dtype=np.int32)

    cx_r, cy_r = float(np.mean(rv[:, 0])), float(np.mean(rv[:, 1]))
    cx_s, cy_s = float(np.mean(sv[:, 0])), float(np.mean(sv[:, 1]))
    r_rest = np.hypot(rv[h_arr, 0] - cx_r, rv[h_arr, 1] - cy_r)
    r_sim = np.hypot(sv[h_arr, 0] - cx_s, sv[h_arr, 1] - cy_s)
    hem_flare_mm = float(np.mean(r_sim)) * 1000.0
    hem_delta_mm = float(np.mean(r_sim) - np.mean(r_rest)) * 1000.0
    drape_drop_mm = float(np.mean(rv[h_arr, 2] - sv[h_arr, 2])) * 1000.0
    sil_width_mm = float(max(np.ptp(sv[:, 0]), np.ptp(sv[:, 1]))) * 1000.0
    mean_disp_mm = float(np.mean(np.linalg.norm(sv - rv, axis=1))) * 1000.0

    # Signed dihedral crease retention along sharp/pleat edges.
    mask_v = None
    p_idx = [int(i) for i in pleat_indices if 0 <= int(i) < n_v]
    if len(p_idx) >= 2:
        mask_v = np.zeros(n_v, dtype=bool)
        mask_v[p_idx] = True
    ang_rest, pair_arr = _compute_signed_dihedral_angles(rv, tr, mask_verts=mask_v)
    if len(ang_rest) == 0 and mask_v is not None:
        ang_rest, pair_arr = _compute_signed_dihedral_angles(rv, tr, mask_verts=None)

    retention_pct = None
    inverted_edges = 0
    if len(ang_rest) > 0:
        sharp = np.abs(ang_rest) > math.radians(10.0)
        if np.any(sharp):
            sharp_pairs = pair_arr[sharp]
            ang_rest_s = ang_rest[sharp]
            ang_sim_s, _ = _compute_signed_dihedral_angles(sv, tr, pair_arr=sharp_pairs)
            # Signed angular error wraps cleanly within [-pi, pi] via shortest circular difference,
            # while sign flips across 0 (mountain <-> valley) incur full magnitude penalty.
            signed_diff = np.abs(ang_sim_s - ang_rest_s)
            inverted_edges = int(np.sum((ang_sim_s * ang_rest_s) < -1e-4))
            rest_mean = float(np.mean(np.abs(ang_rest_s)))
            err_mean = float(np.mean(signed_diff))
            angle_ret = max(0.0, min(1.0, 1.0 - err_mean / max(1e-4, rest_mean)))
            # Combine signed dihedral fidelity (75%) with crease-vertex local radial relief (25%).
            if len(p_idx) >= 4:
                p_arr = np.asarray(p_idx, dtype=np.int32)
                std_r_rest = float(np.std(np.hypot(rv[p_arr, 0] - cx_r, rv[p_arr, 1] - cy_r)))
                std_r_sim = float(np.std(np.hypot(sv[p_arr, 0] - cx_s, sv[p_arr, 1] - cy_s)))
            else:
                std_r_rest = float(np.std(np.hypot(rv[:, 0] - cx_r, rv[:, 1] - cy_r)))
                std_r_sim = float(np.std(np.hypot(sv[:, 0] - cx_s, sv[:, 1] - cy_s)))
            if std_r_rest > 0.002:
                relief_ret = max(0.0, min(1.0, std_r_sim / std_r_rest))
                retention_pct = round(100.0 * angle_ret * (0.75 + 0.25 * relief_ret), 1)
            else:
                retention_pct = round(100.0 * angle_ret, 1)

    return {
        "valid": True,
        "hem_flare_radius_mm": round(hem_flare_mm, 2),
        "hem_flare_delta_mm": round(hem_delta_mm, 2),
        "drape_drop_mm": round(drape_drop_mm, 2),
        "silhouette_width_mm": round(sil_width_mm, 2),
        "pleat_retention_pct": retention_pct,
        "inverted_crease_edges": inverted_edges,
        "mean_displacement_mm": round(mean_disp_mm, 2),
    }


def _is_variant_eligible(v):
    """True only when simulation converged cleanly with valid geometry, zero crossings & zero penetrations."""
    if not v.get("valid", True):
        return False
    if int(v.get("crossings") or 0) > 0:
        return False
    if int(v.get("unsolved_steps") or 0) > 0:
        return False
    if int(v.get("body_penetrations") or 0) > 0:
        return False
    return True


def rank_sweep_variants(variant_results):
    """Select ``crispest_pleats``, ``softest_drape``, and ``balanced_default`` deterministically.

    Strictly gates eligibility on valid, converged, zero-crossing, zero-penetration simulations
    (returning ``status="NO_VALID_VARIANT"`` instead of endorsing failed runs), and breaks ties
    solely on canonical measurements + parameters so ranking is 100% invariant to input list order.
    """
    if not variant_results:
        return {"status": "NO_VALID_VARIANT", "valid_count": 0, "crispest_pleats": None, "softest_drape": None, "balanced_default": None}

    eligible = [v for v in variant_results if _is_variant_eligible(v)]
    if not eligible:
        return {
            "status": "NO_VALID_VARIANT",
            "valid_count": 0,
            "crispest_pleats": None,
            "softest_drape": None,
            "balanced_default": None,
        }

    def _ret(v):
        val = v.get("pleat_retention_pct")
        return 50.0 if val is None else float(val)

    def _canon_tie(v):
        # Fully list-order-independent deterministic tie-break.
        return (
            round(-abs(float(v.get("stiffness_scale", 1.0)) - 1.0), 6),
            round(float(v.get("fold_memory", 0.0)), 6),
            round(-float(v.get("stiffness_scale", 1.0)), 6),
            str(v.get("label", "")),
        )

    crisp = max(
        eligible,
        key=lambda v: (
            round(_ret(v), 4),
            -int(v.get("inverted_crease_edges", 0)),
            round(float(v.get("fold_memory", 0.0)), 6),
            round(-abs(float(v.get("stiffness_scale", 1.0)) - 1.0), 6),
            str(v.get("label", "")),
        ),
    )
    soft = max(
        eligible,
        key=lambda v: (
            round(float(v.get("drape_drop_mm", 0.0)), 4),
            round(float(v.get("mean_displacement_mm", 0.0)), 4),
            round(-float(v.get("stiffness_scale", 1.0)), 6),
            round(-float(v.get("fold_memory", 0.0)), 6),
            str(v.get("label", "")),
        ),
    )
    bal = max(
        eligible,
        key=lambda v: (
            round(
                0.6 * _ret(v)
                - 18.0 * abs(math.log(max(0.05, float(v.get("stiffness_scale", 1.0)))))
                + 12.0 * float(v.get("fold_memory", 0.0)),
                4,
            ),
            *_canon_tie(v),
        ),
    )
    return {
        "status": "OK",
        "valid_count": len(eligible),
        "crispest_pleats": int(crisp["index"]),
        "softest_drape": int(soft["index"]),
        "balanced_default": int(bal["index"]),
    }


def _world_verts_and_tris(obj, *, use_rest_sk=False, bake_mode="APPLY_FRAME"):
    """Read world-space vertices & loop triangles from rest shape key, final sim shape key, or base mesh."""
    import numpy as np
    from ...deformable_solver_spec import DEFORMABLE_REST_SK

    mesh = obj.data
    mesh.calc_loop_triangles()
    n_v = len(mesh.vertices)
    n_t = len(mesh.loop_triangles)
    co = np.empty(n_v * 3, dtype=np.float64)

    sks = getattr(mesh, "shape_keys", None)
    read_from_sk = False
    if use_rest_sk and sks is not None and DEFORMABLE_REST_SK in sks.key_blocks:
        sks.key_blocks[DEFORMABLE_REST_SK].data.foreach_get("co", co)
        read_from_sk = True
    elif not use_rest_sk and str(bake_mode or "").upper() == "SHAPE_KEYS" and sks is not None:
        sim_keys = [kb for kb in sks.key_blocks if kb.name.startswith("AngeloSim_F")]
        if sim_keys:
            sim_keys[-1].data.foreach_get("co", co)
            read_from_sk = True
    if not read_from_sk:
        mesh.vertices.foreach_get("co", co)

    verts_l = co.reshape(n_v, 3)
    mw = np.asarray(obj.matrix_world, dtype=np.float64)
    verts_w = verts_l @ mw[:3, :3].T + mw[:3, 3]
    tv = np.empty(n_t * 3, dtype=np.int32)
    mesh.loop_triangles.foreach_get("vertices", tv)
    return verts_w, tv.reshape(n_t, 3)


def _restore_object_to_rest_baseline(obj):
    """Restore ``obj.data`` vertices & Basis cleanly to ``Angelo_SimRest`` so re-sweeps never double-simulate."""
    import numpy as np
    from ... import mesh_buffers
    from ...deformable_solver_helpers import ensure_rest_shape_key
    from ...deformable_solver_spec import DEFORMABLE_REST_SK

    ensure_rest_shape_key(obj)
    sks = obj.data.shape_keys
    if sks is None or DEFORMABLE_REST_SK not in sks.key_blocks:
        return
    n_v = len(obj.data.vertices)
    rest_co = np.empty(n_v * 3, dtype=np.float32)
    sks.key_blocks[DEFORMABLE_REST_SK].data.foreach_get("co", rest_co)
    for kb in [k for k in sks.key_blocks if k.name.startswith("AngeloSim_F")]:
        obj.shape_key_remove(kb)
    mesh_buffers.write_positions(obj.data, rest_co)
    if len(sks.key_blocks) > 0:
        sks.key_blocks[0].data.foreach_set("co", rest_co)
    obj.data.update()


def _rest_fingerprint(verts_w):
    """Stable short fingerprint of hero rest vertex count & bounding box for stale-history checks."""
    import numpy as np

    if len(verts_w) == 0:
        return "empty"
    mn = np.min(verts_w, axis=0)
    mx = np.max(verts_w, axis=0)
    payload = f"{len(verts_w)}:{mn[0]:.4f},{mn[1]:.4f},{mn[2]:.4f}:{mx[0]:.4f},{mx[1]:.4f},{mx[2]:.4f}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def _vgroup_indices(obj, name):
    vg = obj.vertex_groups.get(name) if obj is not None else None
    if vg is None or obj.data is None:
        return []
    gid = vg.index
    out = []
    for v in obj.data.vertices:
        for gr in v.groups:
            if gr.group == gid and float(gr.weight) > 0.1:
                out.append(v.index)
                break
    return out


def _ensure_sweep_owner_uid(hero_obj):
    existing = str(hero_obj.data.get(SWEEP_OWNER_ID_PROP) or "").strip() if getattr(hero_obj, "data", None) is not None else ""
    if existing:
        return existing
    fresh = uuid.uuid4().hex[:12]
    if getattr(hero_obj, "data", None) is not None:
        hero_obj.data[SWEEP_OWNER_ID_PROP] = fresh
    return fresh


def _sweep_collection_name(hero_name, owner_uid):
    return f"{SWEEP_COLLECTION_PREFIX}{str(hero_name)[:18]}_{str(owner_uid)[:6]}"


def _find_owned_sweep_collection(owner_uid, scene=None):
    import bpy

    if not owner_uid:
        return None
    if scene is not None:
        for col in scene.collection.children:
            if str(col.get(SWEEP_OWNER_ID_PROP) or "") == owner_uid:
                return col
    for col in bpy.data.collections:
        if col.library is None and str(col.get(SWEEP_OWNER_ID_PROP) or "") == owner_uid:
            return col
    return None


def clear_cloth_sweep_grid(hero_obj, scene, *, owner_uid=""):
    """Safely remove ONLY Angelo-owned sweep preview objects belonging to ``hero_obj`` in ``scene``.

    Never deletes artist-added objects inside the collection or objects shared with other scenes.
    """
    import bpy

    uid = str(owner_uid or (hero_obj.data.get(SWEEP_OWNER_ID_PROP) if (hero_obj is not None and getattr(hero_obj, "data", None) is not None) else "") or "").strip()
    col = _find_owned_sweep_collection(uid, scene=scene) if uid else None
    cname = col.name if col is not None else ""
    removed_objs = 0
    if col is not None:
        for o in list(col.objects):
            # Strict ownership gate: never touch artist-added or unowned objects!
            if str(o.get(SWEEP_OWNER_ID_PROP) or "") != uid or o.library is not None:
                continue
            data = o.data
            otype = o.type
            if o.users > 1 and scene is not None:
                # Shared across multiple scenes: unlink only from this collection.
                col.objects.unlink(o)
                removed_objs += 1
                continue
            bpy.data.objects.remove(o, do_unlink=True)
            removed_objs += 1
            if data is not None and data.library is None and data.users == 0:
                if otype == "MESH":
                    bpy.data.meshes.remove(data)
                elif otype == "FONT":
                    bpy.data.curves.remove(data)
        # Only unlink/remove collection if it has no remaining artist objects inside.
        if len(col.objects) == 0:
            if scene is not None and col.name in scene.collection.children:
                scene.collection.children.unlink(col)
            if col.library is None and col.users == 0:
                bpy.data.collections.remove(col)
    return {"hero_object": hero_obj.name if hero_obj else "", "collection": cname, "removed_objects": removed_objs}


def _ensure_sweep_label_material(owner_uid, track_id=None):
    import bpy

    mat_name = f"Angelo_ClothSweep_LabelMat_{owner_uid[:6]}"
    mat = bpy.data.materials.get(mat_name)
    if mat is None or mat.library is not None or str(mat.get(SWEEP_OWNER_ID_PROP) or "") != owner_uid:
        mat = bpy.data.materials.new(mat_name)
        mat[SWEEP_OWNER_ID_PROP] = owner_uid
        if track_id is not None:
            track_id(mat)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = (0.96, 0.96, 0.98, 1.0)
    em.inputs["Strength"].default_value = 1.15
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    return mat


def _spawn_variant_label(col, name, text_body, location, owner_uid, label_mat, *, size=0.052, track_id=None):
    import bpy

    font_data = bpy.data.curves.new(name=name + "_Font", type="FONT")
    font_data.body = str(text_body)
    font_data.size = float(size)
    font_data.align_x = "CENTER"
    font_data.align_y = "TOP"
    if label_mat is not None:
        font_data.materials.append(label_mat)
    if track_id is not None:
        track_id(font_data)
    txt_obj = bpy.data.objects.new(name, font_data)
    txt_obj[SWEEP_OWNER_ID_PROP] = owner_uid
    txt_obj.location = tuple(float(v) for v in location)
    txt_obj.rotation_euler = (math.radians(90.0), 0.0, 0.0)
    txt_obj.hide_render = True
    if track_id is not None:
        track_id(txt_obj)
    col.objects.link(txt_obj)
    return txt_obj


def _spawn_clean_grid_gallery(hero_obj, scene, owner_uid, hero_display_name, variant_snapshots, rest_verts, spacing, *, track_id=None):
    """Materialize render-hidden, detached world-space comparison clones + high-contrast labels."""
    import bpy
    import numpy as np

    cols_grid = 3 if len(variant_snapshots) >= 5 else 2
    cname = _sweep_collection_name(hero_display_name, owner_uid)
    sweep_col = bpy.data.collections.new(cname)
    sweep_col[SWEEP_OWNER_ID_PROP] = owner_uid
    if track_id is not None:
        track_id(sweep_col)
    if scene is not None:
        scene.collection.children.link(sweep_col)

    label_mat = _ensure_sweep_label_material(owner_uid, track_id=track_id)
    base_mesh = hero_obj.data
    polys_verts = [tuple(p.vertices) for p in base_mesh.polygons]
    base_mats = list(base_mesh.materials)
    z_min_rest = float(np.min(rest_verts[:, 2]))
    z_span = max(0.35, float(np.ptp(rest_verts[:, 2])))
    cx_rest = float(np.mean(rest_verts[:, 0]))
    cy_rest = float(np.mean(rest_verts[:, 1]))

    spawned_names = []
    for snap in variant_snapshots:
        entry = snap["entry"]
        sim_verts_w = snap["sim_verts_w"]
        idx = int(entry["index"])
        row_i = idx // cols_grid
        col_i = idx % cols_grid
        # Non-overlapping front-facing gallery: step right in +X and gently step rows upward/back in +Z/-Y.
        dx = (col_i + 1) * spacing
        dy = row_i * (spacing * 0.35)
        dz = -row_i * (z_span + 0.24)

        offset = np.array([dx, dy, dz], dtype=np.float64)
        shifted = sim_verts_w + offset

        disp_name = f"{str(hero_display_name)[:18]}_SweepV{idx}"
        disp_mesh = bpy.data.meshes.new(f"{disp_name}_Mesh")
        disp_mesh.from_pydata(shifted.tolist(), [], polys_verts)
        disp_mesh.update()
        for poly in disp_mesh.polygons:
            poly.use_smooth = True
        for m in base_mats:
            disp_mesh.materials.append(m)
        disp_mesh[SWEEP_OWNER_ID_PROP] = owner_uid

        disp_obj = bpy.data.objects.new(disp_name, disp_mesh)
        disp_obj[SWEEP_OWNER_ID_PROP] = owner_uid
        disp_obj[SWEEP_VARIANT_PROP] = json.dumps(entry)
        # Render-hidden detached preview object (never enters final render or auto-colliders!).
        disp_obj.hide_render = True
        if track_id is not None:
            track_id(disp_mesh)
            track_id(disp_obj)
        sweep_col.objects.link(disp_obj)

        ret_val = entry.get("pleat_retention_pct")
        ret_str = f"{ret_val:.0f}%" if ret_val is not None else "n/a"
        lbl_text = f"#{idx} {entry['label']}\nPleat {ret_str} | Flare {entry['hem_flare_radius_mm']:.0f}mm"
        _spawn_variant_label(
            sweep_col, f"{disp_obj.name}_Label", lbl_text,
            (cx_rest + dx, cy_rest + dy, z_min_rest + dz - 0.055),
            owner_uid, label_mat, track_id=track_id,
        )
        entry["object"] = disp_obj.name
        spawned_names.append(disp_obj.name)

    return sweep_col.name, spawned_names


def inspect_cloth_sweep(hero_obj, scene=None):
    """Read-only inspection of stored cloth sweep results, validity, recommendations & grid status."""
    if hero_obj is None or getattr(hero_obj, "type", "") != "MESH" or hero_obj.data is None:
        return {"has_sweep": False}
    raw = hero_obj.data.get(SWEEP_META_PROP)
    if not raw:
        return {"has_sweep": False, "hero_object": hero_obj.name}
    try:
        meta = json.loads(str(raw))
    except (ValueError, TypeError):
        return {"has_sweep": False, "hero_object": hero_obj.name, "error": "corrupt_sweep_meta"}
    uid = str(meta.get("owner_uid") or hero_obj.data.get(SWEEP_OWNER_ID_PROP) or "")
    col = _find_owned_sweep_collection(uid, scene=scene) if uid else None
    stale = bool(
        meta.get("rest_vert_count") is not None
        and int(meta["rest_vert_count"]) != len(hero_obj.data.vertices)
    )
    recs = meta.get("recommendations") or {}
    bal = recs.get("balanced_default")
    return {
        "has_sweep": True,
        "hero_object": hero_obj.name,
        "stale_topology": stale,
        "grid_present": col is not None and len(col.objects) > 0,
        "grid_collection": col.name if col is not None else "",
        "variant_count": int(meta.get("variant_count", len(meta.get("variants") or ()))),
        "recommendations": recs,
        "recommended_apply_example": (
            {"operation": "APPLY_SWEEP_VARIANT", "variant_index": bal} if bal is not None else None
        ),
        "variants": meta.get("variants") or [],
        "solver_mode": meta.get("solver_mode", ""),
        "frames": meta.get("frames", 0),
        "preserve_rest_shape": meta.get("preserve_rest_shape", True),
        "warnings": meta.get("warnings") or [],
    }


def run_cloth_param_sweep(
    hero_obj,
    scene,
    *,
    colliders=(),
    coupled_targets=(),
    pin_target=None,
    pin_group="",
    fabric_preset="AUTO",
    solver_mode="IPC_EXACT",
    frames=10,
    substeps=0,
    iterations=6,
    gravity_z=-9.81,
    air_damping=None,
    wind_strength=0.0,
    wind_dir=(0.0, 1.0, 0.0),
    preserve_rest_shape=True,
    body_thickness_mm=None,
    stiffness_values=(),
    fold_memory_values=(),
    fabric_presets=(),
    spawn_grid=False,
    grid_spacing_m=None,
    bake_mode="APPLY_FRAME",
    compute_backend="AUTO",
    track_id=None,
    view_layer=None,
    defer_grid_to_commit=False,
    public_hero_name="",
    stage_extras=None,
):
    """Run a 2..9 variant stiffness × fold_memory / fabric cloth sweep with real metrics & owned grid."""
    import bpy
    import numpy as np

    from ...deformable_solver_helpers import ensure_rest_shape_key
    from ...deformable_solver_ops import run_deformable_simulation

    if hero_obj is None or hero_obj.type != "MESH" or hero_obj.data is None or not hero_obj.data.vertices:
        raise ValueError("Cloth parameter sweep requires a valid MESH target")

    t0 = time.perf_counter()
    variants, matrix_warnings = build_sweep_matrix_detailed(
        stiffness_values=stiffness_values,
        fold_memory_values=fold_memory_values,
        fabric_presets=fabric_presets,
        max_variants=MAX_SWEEP_VARIANTS,
    )

    # Guarantee pristine Angelo_SimRest baseline so re-sweeps NEVER double-simulate on top of draped geometry!
    ensure_rest_shape_key(hero_obj)
    rest_verts, tris = _world_verts_and_tris(hero_obj, use_rest_sk=True)
    rest_fp = _rest_fingerprint(rest_verts)

    eff_pin = pin_group or ("angelo_pin" if hero_obj.vertex_groups.get("angelo_pin") else "")
    eff_frames = max(2, min(60, int(frames or 10)))
    eff_substeps = int(substeps or 0)
    eff_iters = max(2, min(32, int(iterations or 6)))
    hem_ids = _vgroup_indices(hero_obj, "angelo_hem")
    pleat_ids = _vgroup_indices(hero_obj, "angelo_pleat")
    owner_uid = _ensure_sweep_owner_uid(hero_obj)
    hero_pub = str(public_hero_name or hero_obj.name)

    bbox_span = np.ptp(rest_verts, axis=0)
    auto_spacing = max(0.45, float(max(bbox_span[0], bbox_span[1])) * 1.65)
    spacing = float(grid_spacing_m) if grid_spacing_m is not None else auto_spacing

    results = []
    variant_snapshots = []
    # Run ALL temporary solves before modifying or retiring any existing sweep grid (exception-safe!).
    for var in variants:
        idx = int(var["index"])
        tmp_mesh = hero_obj.data.copy()
        tmp_mesh.name = f"_AngeloSweepTmp_{owner_uid[:6]}_{idx}_Mesh"
        tmp_obj = hero_obj.copy()
        tmp_obj.name = f"_AngeloSweepTmp_{owner_uid[:6]}_{idx}"
        tmp_obj.data = tmp_mesh
        tmp_obj.matrix_world = hero_obj.matrix_world.copy()
        if scene is not None:
            scene.collection.objects.link(tmp_obj)
        try:
            _restore_object_to_rest_baseline(tmp_obj)
            eff_fab = var["fabric_preset"] or fabric_preset
            eff_fm = float(var["fold_memory"])
            eff_st = float(var["stiffness_scale"])
            eff_preserve = bool(preserve_rest_shape)
            sim_res = run_deformable_simulation(
                tmp_obj, scene,
                role="CLOTH",
                colliders=colliders,
                coupled_targets=coupled_targets,
                pin_target=pin_target,
                pin_group=eff_pin,
                fabric_preset=eff_fab,
                solver_mode=solver_mode,
                frames=eff_frames,
                substeps=(eff_substeps if eff_substeps > 0 else (4 if str(solver_mode).upper() == "FAST_DEFORMABLE" else 0)),
                iterations=eff_iters,
                gravity_z=gravity_z,
                air_damping=air_damping,
                wind_strength=wind_strength,
                wind_dir=wind_dir,
                preserve_rest_shape=eff_preserve,
                fold_memory=eff_fm,
                stiffness_scale=eff_st,
                body_thickness_mm=body_thickness_mm,
                bake_mode=bake_mode,
                compute_backend=compute_backend,
                track_id=None,
                view_layer=view_layer,
            )
            # Measure actual final simulated vertices (reads last AngeloSim_F* key under SHAPE_KEYS!).
            sim_verts, _ = _world_verts_and_tris(tmp_obj, use_rest_sk=False, bake_mode=bake_mode)
            metrics = measure_cloth_drape_metrics(
                rest_verts, sim_verts, tris, hem_indices=hem_ids, pleat_indices=pleat_ids,
            )
            entry = {
                "index": idx,
                "label": var["label"],
                "fabric_preset": eff_fab,
                "stiffness_scale": eff_st,
                "fold_memory": eff_fm,
                "solver_mode": sim_res.get("solver_mode", solver_mode),
                "crossings": int(sim_res.get("ipc_crossing_pairs_final") or sim_res.get("crossing_edges_final") or 0),
                "unsolved_steps": int(sim_res.get("ipc_unsolved_steps") or 0),
                "body_penetrations": int(sim_res.get("ipc_body_penetrations") or 0),
                "crease_triangles_locked": int(sim_res.get("crease_triangles_locked") or 0),
                "sim_ms": float(sim_res.get("total_ms") or 0.0),
                **metrics,
            }
            results.append(entry)
            if spawn_grid:
                variant_snapshots.append({"entry": entry, "sim_verts_w": sim_verts.copy()})
        finally:
            if tmp_obj is not None:
                bpy.data.objects.remove(tmp_obj, do_unlink=True)
            if tmp_mesh is not None and tmp_mesh.users == 0:
                bpy.data.meshes.remove(tmp_mesh)

    grid_col_name = ""
    spawned_names = []
    if spawn_grid:
        if defer_grid_to_commit and stage_extras is not None:
            # Never touch live bpy.data.collections during staging; commit post-link with full rollback!
            grid_col_name = _sweep_collection_name(hero_pub, owner_uid)
            spawned_names = [f"{hero_pub[:18]}_SweepV{int(s['entry']['index'])}" for s in variant_snapshots]
            for s, sname in zip(variant_snapshots, spawned_names):
                s["entry"]["object"] = sname
            pending = stage_extras.setdefault("v250_pending_cloth_sweeps", [])
            pending.append({
                "op": "SPAWN_GRID",
                "hero_name": hero_pub,
                "owner_uid": owner_uid,
                "spacing": spacing,
                "rest_verts": rest_verts.copy(),
                "snapshots": variant_snapshots,
            })
        else:
            # All solves succeeded -> safely retire old owned grid and spawn clean replacement gallery!
            clear_cloth_sweep_grid(hero_obj, scene, owner_uid=owner_uid)
            grid_col_name, spawned_names = _spawn_clean_grid_gallery(
                hero_obj, scene, owner_uid, hero_pub, variant_snapshots, rest_verts, spacing, track_id=track_id,
            )

    recs = rank_sweep_variants(results)
    bal_idx = recs.get("balanced_default")
    meta = {
        "hero_object": hero_pub,
        "owner_uid": owner_uid,
        "rest_vert_count": len(rest_verts),
        "rest_fingerprint": rest_fp,
        "solver_mode": str(solver_mode or "IPC_EXACT").upper(),
        "frames": eff_frames,
        "substeps": eff_substeps,
        "iterations": eff_iters,
        "fabric_preset": str(fabric_preset or "AUTO"),
        "pin_group": eff_pin,
        "collider_names": [c.name for c in (colliders or ()) if c is not None],
        "coupled_target_names": [c.name for c in (coupled_targets or ()) if c is not None],
        "pin_target_name": pin_target.name if pin_target is not None else "",
        "gravity_z": float(gravity_z),
        "air_damping": air_damping,
        "wind_strength": float(wind_strength),
        "wind_dir": [float(v) for v in wind_dir],
        "preserve_rest_shape": bool(preserve_rest_shape),
        "body_thickness_mm": body_thickness_mm,
        "bake_mode": str(bake_mode or "APPLY_FRAME").upper(),
        "spawned_grid": bool(spawn_grid),
        "grid_deferred": bool(spawn_grid and defer_grid_to_commit),
        "grid_collection": grid_col_name,
        "spawned_objects": spawned_names,
        "variant_count": len(results),
        "variants": results,
        "recommendations": recs,
        "recommended_apply_example": (
            {"operation": "APPLY_SWEEP_VARIANT", "variant_index": bal_idx} if bal_idx is not None else None
        ),
        "warnings": matrix_warnings,
        "total_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }
    hero_obj.data[SWEEP_META_PROP] = json.dumps(meta)
    return meta


def apply_cloth_sweep_variant(
    hero_obj,
    scene,
    *,
    variant_index=None,
    colliders=(),
    coupled_targets=(),
    pin_target=None,
    pin_group="",
    clear_grid=True,
    bake_mode="APPLY_FRAME",
    compute_backend="AUTO",
    track_id=None,
    view_layer=None,
    defer_grid_to_commit=False,
    public_hero_name="",
    stage_extras=None,
):
    """Reproduce the selected sweep variant from clean ``Angelo_SimRest`` onto ``hero_obj``."""
    from ...deformable_solver_ops import run_deformable_simulation

    if hero_obj is None or hero_obj.type != "MESH" or hero_obj.data is None:
        raise ValueError("APPLY_SWEEP_VARIANT requires a valid MESH target")
    if variant_index is None:
        raise ValueError(
            "APPLY_SWEEP_VARIANT requires an explicit variant_index (0..8); "
            "run INSPECT_SWEEP or PARAM_SWEEP and choose recommendations['balanced_default'] or another variant."
        )
    raw = hero_obj.data.get(SWEEP_META_PROP)
    if not raw:
        raise ValueError(f"No cloth sweep history stored on {hero_obj.name!r}; run PARAM_SWEEP first")
    meta = json.loads(str(raw))
    if meta.get("rest_vert_count") is not None and int(meta["rest_vert_count"]) != len(hero_obj.data.vertices):
        raise ValueError(
            f"Stored cloth sweep history on {hero_obj.name!r} is stale (topology changed from "
            f"{meta['rest_vert_count']} to {len(hero_obj.data.vertices)} verts); re-run PARAM_SWEEP."
        )
    variants = list(meta.get("variants") or ())
    idx = int(variant_index)
    if idx < 0 or idx >= len(variants):
        raise ValueError(f"variant_index {idx} out of range (sweep has {len(variants)} variants)")
    chosen = variants[idx]

    # Always restore Angelo_SimRest first so applying variant #2 after variant #4 NEVER double-simulates!
    _restore_object_to_rest_baseline(hero_obj)

    eff_pin = pin_group or meta.get("pin_group") or ("angelo_pin" if hero_obj.vertex_groups.get("angelo_pin") else "")
    eff_fm = float(chosen.get("fold_memory", 0.0))
    eff_st = float(chosen.get("stiffness_scale", 1.0))
    eff_preserve = bool(meta.get("preserve_rest_shape", True))
    eff_substeps = int(meta.get("substeps", 0))
    eff_iters = int(meta.get("iterations", 6))
    eff_solver = chosen.get("solver_mode") or meta.get("solver_mode") or "IPC_EXACT"

    sim_res = run_deformable_simulation(
        hero_obj, scene,
        role="CLOTH",
        colliders=colliders,
        coupled_targets=coupled_targets,
        pin_target=pin_target,
        pin_group=eff_pin,
        fabric_preset=chosen.get("fabric_preset") or meta.get("fabric_preset") or "AUTO",
        solver_mode=eff_solver,
        frames=int(meta.get("frames", 10)),
        substeps=(eff_substeps if eff_substeps > 0 else (4 if str(eff_solver).upper() == "FAST_DEFORMABLE" else 0)),
        iterations=eff_iters,
        gravity_z=float(meta.get("gravity_z", -9.81)),
        air_damping=meta.get("air_damping"),
        wind_strength=float(meta.get("wind_strength", 0.0)),
        wind_dir=tuple(meta.get("wind_dir") or (0.0, 1.0, 0.0)),
        preserve_rest_shape=eff_preserve,
        fold_memory=eff_fm,
        stiffness_scale=eff_st,
        body_thickness_mm=meta.get("body_thickness_mm"),
        bake_mode=bake_mode,
        compute_backend=compute_backend,
        track_id=track_id,
        view_layer=view_layer,
    )

    owner_uid = str(meta.get("owner_uid") or hero_obj.data.get(SWEEP_OWNER_ID_PROP) or "")
    removed_preview = 0
    if clear_grid:
        if defer_grid_to_commit and stage_extras is not None:
            stage_extras.setdefault("v250_pending_cloth_sweeps", []).append({
                "op": "CLEAR_GRID",
                "hero_name": str(public_hero_name or hero_obj.name),
                "owner_uid": owner_uid,
            })
        else:
            cleared = clear_cloth_sweep_grid(hero_obj, scene, owner_uid=owner_uid)
            removed_preview = int(cleared.get("removed_objects", 0))

    return {
        "applied_variant_index": idx,
        "applied_label": chosen.get("label", ""),
        "stiffness_scale": eff_st,
        "fold_memory": eff_fm,
        "preserve_rest_shape": eff_preserve,
        "fabric_preset": chosen.get("fabric_preset") or meta.get("fabric_preset") or "AUTO",
        "grid_cleared": bool(clear_grid),
        "removed_preview_objects": removed_preview,
        **sim_res,
    }


def commit_staged_cloth_sweeps(stage, live_scene, undo_journal=None):
    """Post-link commit hook: materialize or clear staged cloth sweep grids with full undo_journal safety."""
    intents = list((getattr(stage, "extras", None) or {}).get("v250_pending_cloth_sweeps") or ())
    if not intents or live_scene is None:
        return []
    done = []
    for item in intents:
        op = item.get("op")
        hero_name = str(item.get("hero_name") or "")
        owner_uid = str(item.get("owner_uid") or "")
        hero_obj = live_scene.objects.get(hero_name)
        if op == "CLEAR_GRID":
            if owner_uid:
                clear_cloth_sweep_grid(hero_obj, live_scene, owner_uid=owner_uid)
                done.append(f"clear:{hero_name}")
        elif op == "SPAWN_GRID" and hero_obj is not None and hero_obj.type == "MESH":
            # Retire previous owned grid first, then spawn replacement with rollback callback.
            clear_cloth_sweep_grid(hero_obj, live_scene, owner_uid=owner_uid)
            cname, _names = _spawn_clean_grid_gallery(
                hero_obj, live_scene, owner_uid, hero_name,
                item["snapshots"], item["rest_verts"], float(item["spacing"]),
            )
            done.append(cname)
            if undo_journal is not None:
                def _rollback(h=hero_obj, sc=live_scene, uid=owner_uid):
                    clear_cloth_sweep_grid(h, sc, owner_uid=uid)
                undo_journal.append(_rollback)
    return done


def dispatch_staged_sweep(op, obj, context, params, colliders, *, coupled_targets=(), pin_target=None):
    """Single-line entry point for ``deformable_solver_ops.apply_deformable_physics_sim`` sweep ops."""
    raw_bmode = str(params.get("bake_mode") or "APPLY_FRAME").upper()
    eff_solver = str(params.get("solver_mode") or "IPC_EXACT").upper()
    if eff_solver == "AUTO" and raw_bmode == "MODIFIER_CACHE":
        eff_solver = "IPC_EXACT"
    bmode = "SHAPE_KEYS" if raw_bmode in ("POINT_CACHE_PC2", "MODIFIER_CACHE") else raw_bmode
    pub_name = context.public_name(obj) if hasattr(context, "public_name") else obj.name
    extras = getattr(context, "extras", None)

    if op == "PARAM_SWEEP":
        return run_cloth_param_sweep(
            obj, context.scene,
            colliders=colliders, coupled_targets=coupled_targets, pin_target=pin_target,
            pin_group=params["pin_group"] or "",
            fabric_preset=params["fabric_preset"],
            solver_mode=eff_solver,
            frames=params["frames"],
            substeps=params.get("substeps", 0),
            iterations=params.get("iterations", 6),
            gravity_z=params["gravity_z"],
            air_damping=params["air_damping"],
            wind_strength=params["wind_strength"],
            wind_dir=params["wind_dir"],
            preserve_rest_shape=params["preserve_rest_shape"],
            body_thickness_mm=params["body_thickness_mm"],
            stiffness_values=params.get("sweep_stiffness") or (),
            fold_memory_values=params.get("sweep_fold_memory") or (),
            fabric_presets=params.get("sweep_fabrics") or (),
            spawn_grid=bool(params.get("spawn_grid", False)),
            grid_spacing_m=params.get("grid_spacing_m"),
            bake_mode=bmode,
            compute_backend=params["compute_backend"],
            track_id=context.track_id,
            view_layer=context.view_layer,
            defer_grid_to_commit=True,
            public_hero_name=pub_name,
            stage_extras=extras,
        )
    if op == "APPLY_SWEEP_VARIANT":
        return apply_cloth_sweep_variant(
            obj, context.scene,
            variant_index=params.get("variant_index"),
            colliders=colliders, coupled_targets=coupled_targets, pin_target=pin_target,
            pin_group=params["pin_group"] or "",
            clear_grid=bool(params.get("clear_grid_after_apply", True)),
            bake_mode=bmode,
            compute_backend=params["compute_backend"],
            track_id=context.track_id,
            view_layer=context.view_layer,
            defer_grid_to_commit=True,
            public_hero_name=pub_name,
            stage_extras=extras,
        )
    # CLEAR_SWEEP during staging: defer live grid removal to post-link commit hook!
    owner_uid = str(obj.data.get(SWEEP_OWNER_ID_PROP) or "") if getattr(obj, "data", None) is not None else ""
    if extras is not None:
        extras.setdefault("v250_pending_cloth_sweeps", []).append({
            "op": "CLEAR_GRID",
            "hero_name": pub_name,
            "owner_uid": owner_uid,
        })
        return {"hero_object": pub_name, "collection": _sweep_collection_name(pub_name, owner_uid) if owner_uid else "", "removed_objects": 0, "deferred": True}
    return clear_cloth_sweep_grid(obj, context.scene, owner_uid=owner_uid)


def _register_sweep_operators():
    import bpy
    from ... import card_scene
    from ...cloth_refit_ops import check_readable_meshes, check_writable_targets
    from ...deformable_solver_colliders import _resolve_sim_target_and_colliders
    from ...display_text import error_message
    from ...ui_text import rpt_

    class ANGELO_OT_garment_cloth_sweep(bpy.types.Operator):
        """Run a multi-variant stiffness × fold-memory cloth simulation sweep and arrange a 3D comparison grid"""

        bl_idname = "angelo.garment_cloth_sweep"
        bl_label = "Cloth Parameter Sweep Grid"
        bl_description = "Compare multiple fabric stiffness and fold-memory cloth drapes side-by-side"
        bl_options = {"REGISTER", "UNDO"}

        target_name: bpy.props.StringProperty(name="Garment", default="")
        body_name: bpy.props.StringProperty(name="Body", default="")
        matrix_preset: bpy.props.EnumProperty(
            name="Sweep Matrix",
            items=[(k, v["label"], "") for k, v in SWEEP_PRESET_MATRICES.items()],
            default="STIFFNESS_X_FOLD",
        )
        fabric_preset: bpy.props.StringProperty(name="Fabric Preset", default="AUTO")
        frames: bpy.props.IntProperty(name="Frames", default=10, min=2, max=60)
        spawn_grid: bpy.props.BoolProperty(name="Spawn 3D Comparison Grid", default=True)
        clear_only: bpy.props.BoolProperty(name="Clear Sweep Grid", default=False)
        apply_variant: bpy.props.IntProperty(name="Apply Variant Index (-1 = Run Sweep)", default=-1, min=-1, max=8)

        def execute(self, context):
            try:
                _scope, scene, layer, obj, colliders = _resolve_sim_target_and_colliders(
                    context, self.target_name, "", self.body_name,
                )
                check_writable_targets([obj])
                check_readable_meshes(colliders)
                if self.clear_only:
                    res = clear_cloth_sweep_grid(obj, scene)
                    if layer is not None:
                        layer.update()
                    self.report({"INFO"}, rpt_("Cleared {count} cloth sweep preview objects", count=res["removed_objects"]))
                    return {"FINISHED"}
                if self.apply_variant >= 0:
                    res = apply_cloth_sweep_variant(
                        obj, scene, variant_index=self.apply_variant, colliders=colliders, clear_grid=True, view_layer=layer,
                    )
                    if layer is not None:
                        layer.update()
                    self.report(
                        {"INFO"},
                        rpt_(
                            "Applied sweep variant #{idx} ({label}) to '{name}'",
                            idx=res["applied_variant_index"], label=res["applied_label"], name=obj.name,
                        ),
                    )
                    return {"FINISHED"}
                mp = SWEEP_PRESET_MATRICES.get(self.matrix_preset, SWEEP_PRESET_MATRICES["STIFFNESS_X_FOLD"])
                res = run_cloth_param_sweep(
                    obj, scene,
                    colliders=colliders,
                    fabric_preset=(self.fabric_preset or "AUTO"),
                    frames=self.frames,
                    stiffness_values=mp["stiffness_values"],
                    fold_memory_values=mp["fold_memory_values"],
                    spawn_grid=self.spawn_grid,
                    view_layer=layer,
                )
                if layer is not None:
                    layer.update()
            except (ValueError, RuntimeError, card_scene.Refused) as err:
                self.report({"ERROR"}, error_message(err))
                return {"CANCELLED"}
            recs = res.get("recommendations") or {}
            best = recs.get("balanced_default")
            if best is None:
                self.report(
                    {"WARNING"},
                    rpt_("Cloth sweep finished ({count} variants), but no variant passed zero-crossing validation", count=res["variant_count"]),
                )
            else:
                self.report(
                    {"INFO"},
                    rpt_(
                        "Cloth sweep complete: {count} variants · Recommended #{best}",
                        count=res["variant_count"], best=best,
                    ),
                )
            return {"FINISHED"}

    return (ANGELO_OT_garment_cloth_sweep,)


_SWEEP_CLASSES = None


def get_operator_classes():
    global _SWEEP_CLASSES
    if _SWEEP_CLASSES is None:
        _SWEEP_CLASSES = _register_sweep_operators()
    return _SWEEP_CLASSES
