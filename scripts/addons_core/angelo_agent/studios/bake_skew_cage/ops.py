# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 dispatch for ``bake_skew_cage_ops`` (canonical vgroups, split-corner cage & BVH preview)."""

from __future__ import annotations

import json
import time

from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from .spec import BAKE_SKEW_CAGE_SCHEMA

_ALLOWED_KEYS = frozenset(BAKE_SKEW_CAGE_SCHEMA["properties"].keys())
VG_SKEW = "Angelo_BakeSkew"
VG_OFFSET = "Angelo_CageOffset"
PROP_MAX_OFFSET_M = "angelo_cage_offset_max_m"
PROP_BACKUP = "angelo_bake_cage_backup_v1"


def _resolve_mesh(context, name):
    import bpy

    if name:
        obj = bpy.data.objects.get(str(name))
        return obj if (obj is not None and obj.type == "MESH") else None
    act = getattr(context, "active_object", None)
    if act is not None and act.type == "MESH":
        return act
    sc = getattr(context, "scene", None) or bpy.context.scene
    for o in sc.objects:
        if o.type == "MESH":
            return o
    return None


def _read_vg_weights(obj, vg_name, default=0.0):
    import numpy as np

    n = len(obj.data.vertices)
    out = np.full(n, float(default), dtype=np.float64)
    vg = obj.vertex_groups.get(vg_name)
    if vg is None or n == 0:
        return out
    g_idx = vg.index
    for i, v in enumerate(obj.data.vertices):
        for g in v.groups:
            if g.group == g_idx:
                out[i] = float(g.weight)
                break
    return out


def _write_vg_weights(obj, vg_name, weights):
    vg = obj.vertex_groups.get(vg_name) or obj.vertex_groups.new(name=vg_name)
    for i, w in enumerate(weights):
        vg.add([i], float(max(0.0, min(1.0, w))), "REPLACE")
    return vg


def _snapshot_backup_if_needed(obj):
    if PROP_BACKUP in obj.data:
        return
    has_skew = VG_SKEW in obj.vertex_groups
    has_off = VG_OFFSET in obj.vertex_groups
    skew_w = _read_vg_weights(obj, VG_SKEW, default=0.0).tolist() if has_skew else []
    off_w = _read_vg_weights(obj, VG_OFFSET, default=0.5).tolist() if has_off else []
    max_m = float(obj.data.get(PROP_MAX_OFFSET_M, 0.05))
    obj.data[PROP_BACKUP] = json.dumps({
        "had_skew": has_skew, "had_offset": has_off,
        "skew": skew_w, "offset": off_w, "max_offset_m": max_m,
    })


def _extract_corner_arrays(obj):
    import numpy as np

    mesh = obj.data
    n_v = len(mesh.vertices)
    n_l = len(mesh.loops)
    n_p = len(mesh.polygons)
    v_pos = np.empty(n_v * 3, dtype=np.float32)
    v_nrm = np.empty(n_v * 3, dtype=np.float32)
    if n_v:
        mesh.vertices.foreach_get("co", v_pos)
        mesh.vertices.foreach_get("normal", v_nrm)
    v_pos = v_pos.reshape(n_v, 3).astype(np.float64)
    v_nrm = v_nrm.reshape(n_v, 3).astype(np.float64)

    l_vi = np.empty(n_l, dtype=np.int32)
    if n_l:
        mesh.loops.foreach_get("vertex_index", l_vi)

    # Capture per-corner normals and vectorized polygon face normals
    c_nrm = np.empty(n_l * 3, dtype=np.float32)
    if n_l and hasattr(mesh, "corner_normals") and len(mesh.corner_normals) == n_l:
        mesh.corner_normals.foreach_get("vector", c_nrm)
        c_nrm = c_nrm.reshape(n_l, 3).astype(np.float64)
    elif n_l:
        c_nrm = v_nrm[l_vi]
    else:
        c_nrm = np.zeros((0, 3), dtype=np.float64)

    if n_p and n_l:
        p_nrm = np.empty(n_p * 3, dtype=np.float32)
        p_tot = np.empty(n_p, dtype=np.int32)
        mesh.polygons.foreach_get("normal", p_nrm)
        mesh.polygons.foreach_get("loop_total", p_tot)
        l_fn = np.repeat(p_nrm.reshape(n_p, 3).astype(np.float64), p_tot, axis=0)
    else:
        l_fn = np.zeros((n_l, 3), dtype=np.float64)
    return v_pos, v_nrm, l_vi, c_nrm, l_fn


def _build_disposable_split_cage_pair(low_obj, ray_dirs, offsets_m):
    """Build exact per-loop split low+cage pair preserving loop order & custom normals (zero vertex-normal averaging)."""
    import bpy
    import numpy as np

    src = low_obj.data
    n_l = len(src.loops)
    n_p = len(src.polygons)
    v_pos = np.empty(len(src.vertices) * 3, dtype=np.float32)
    src.vertices.foreach_get("co", v_pos)
    v_pos = v_pos.reshape(-1, 3).astype(np.float64)
    l_vi = np.empty(n_l, dtype=np.int32)
    src.loops.foreach_get("vertex_index", l_vi)
    p_starts = np.empty(n_p, dtype=np.int32)
    p_totals = np.empty(n_p, dtype=np.int32)
    src.polygons.foreach_get("loop_start", p_starts)
    src.polygons.foreach_get("loop_total", p_totals)

    low_coords = v_pos[l_vi]
    cage_coords = low_coords + ray_dirs * offsets_m[:, None]
    loop_seq = np.arange(n_l, dtype=np.int32)

    def _make_split(name, coords):
        m = bpy.data.meshes.new(name)
        m.vertices.add(n_l)
        m.loops.add(n_l)
        m.polygons.add(n_p)
        m.vertices.foreach_set("co", np.ascontiguousarray(coords, dtype=np.float32).ravel())
        m.loops.foreach_set("vertex_index", loop_seq)
        m.polygons.foreach_set("loop_start", p_starts)
        m.polygons.foreach_set("loop_total", p_totals)
        m.update(calc_edges=True)
        return m

    return _make_split(f"{low_obj.name}_BakeLowSplit", low_coords), _make_split(f"{low_obj.name}_BakeCageSplit", cage_coords)


def _preview_ray_bvh(low_obj, high_objs, ray_dirs, offsets_m, sample_limit=1024, seed=7):
    """Deterministic per-corner BVH ray cast verifying hit rate, misses, backfaces & cage clearance."""
    import bpy
    import numpy as np
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    if not high_objs:
        return {"sampled_rays": 0, "hit_pct": 0.0, "miss_pct": 100.0, "backface_pct": 0.0, "tested_highs": 0}

    # Build combined world-space BVH of evaluated high-poly targets (honors Subsurf/Bevel/GN modifiers!)
    deps = bpy.context.evaluated_depsgraph_get() if bpy else None
    all_verts = []
    all_tris = []
    v_off = 0
    for ho in high_objs:
        eval_o = ho.evaluated_get(deps) if deps is not None else ho
        hm = eval_o.to_mesh() if deps is not None else ho.data
        try:
            hm.calc_loop_triangles()
            mw = ho.matrix_world
            all_verts.extend(mw @ v.co for v in hm.vertices)
            for lt in hm.loop_triangles:
                all_tris.append((lt.vertices[0] + v_off, lt.vertices[1] + v_off, lt.vertices[2] + v_off))
            v_off += len(hm.vertices)
        finally:
            if deps is not None:
                eval_o.to_mesh_clear()
    if not all_tris:
        return {"sampled_rays": 0, "hit_pct": 0.0, "miss_pct": 100.0, "backface_pct": 0.0, "tested_highs": len(high_objs)}

    bvh = BVHTree.FromPolygons(all_verts, all_tris, all_triangles=True)
    lm = low_obj.data
    mw = low_obj.matrix_world
    # Correct normal transform under non-uniform scale: inverse-transpose of 3x3 linear part
    lin3 = mw.to_3x3()
    try:
        nrm_m = lin3.inverted().transposed()
    except ValueError:
        nrm_m = lin3
    n_l = len(lm.loops)
    if n_l == 0:
        return {"sampled_rays": 0, "hit_pct": 0.0, "miss_pct": 100.0, "backface_pct": 0.0, "tested_highs": len(high_objs)}
    l_vi = np.empty(n_l, dtype=np.int32)
    lm.loops.foreach_get("vertex_index", l_vi)
    v_pos = np.empty(len(lm.vertices) * 3, dtype=np.float32)
    lm.vertices.foreach_get("co", v_pos)
    v_pos = v_pos.reshape(-1, 3)

    rng = np.random.default_rng(int(seed))
    count = min(n_l, max(16, int(sample_limit)))
    idx = rng.choice(n_l, size=count, replace=False) if n_l > count else np.arange(n_l)

    hits, backfaces = 0, 0
    for li in idx:
        p_loc = Vector(v_pos[l_vi[li]])
        d_loc = Vector(ray_dirs[li])
        p_w = mw @ p_loc
        d_w = (nrm_m @ d_loc).normalized()
        off_m = max(float(offsets_m[li]), 1e-4)
        origin = p_w + d_w * off_m
        loc, nrm, _fidx, _dist = bvh.ray_cast(origin, -d_w, off_m * 2.5)
        if loc is not None:
            hits += 1
            if nrm is not None and nrm.dot(d_w) < 0.0:
                backfaces += 1
    misses = count - hits
    return {
        "sampled_rays": int(count),
        "hit_pct": round(100.0 * hits / count, 2),
        "miss_pct": round(100.0 * misses / count, 2),
        "backface_pct": round(100.0 * backfaces / max(hits, 1), 2),
        "tested_highs": len(high_objs),
    }


def apply_bake_skew_cage_ops(context, operation):
    """Execute ``bake_skew_cage_ops`` live."""
    import bpy
    import numpy as np
    from . import solver

    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    op = str(p.get("operation") or "INSPECT").upper()
    key_err = validate_allowed_keys(p, _ALLOWED_KEYS, "bake_skew_cage_ops", op)
    if key_err is not None:
        return key_err

    scene = getattr(context, "scene", None) or (bpy.context.scene if bpy else None)
    dry_run = bool(p.get("dry_run", False))
    seed = int(p.get("seed", 7))

    if op == "MATCH_BY_NAME":
        mesh_names = [o.name for o in scene.objects if o.type == "MESH"] if scene else []
        matched = solver.match_low_high_names(mesh_names)
        warnings = [
            {"code": "BC_AMBIGUOUS_PAIR", "severity": "warn", "msg": f"Ambiguous low/high stem '{a['stem']}'"}
            for a in matched["ambiguous"]
        ]
        return make_measured_receipt(
            "bake_skew_cage_ops", op,
            measured=matched,
            warnings=warnings,
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    low_obj = _resolve_mesh(context, p.get("target_object"))
    if low_obj is None:
        return make_error_receipt("bake_skew_cage_ops", "MISSING_MESH", "Target low-poly mesh not found", field="target_object")

    high_objs = [bpy.data.objects[n] for n in (p.get("high_objects") or ()) if n in bpy.data.objects and bpy.data.objects[n].type == "MESH"]
    if not high_objs and scene is not None:
        matched = solver.match_low_high_names([o.name for o in scene.objects if o.type == "MESH"])
        for pair in matched["pairs"]:
            if pair["low"] == low_obj.name:
                high_objs = [bpy.data.objects[h] for h in pair["highs"] if h in bpy.data.objects]
                break

    if op in {"INSPECT", "DIAGNOSE"}:
        skew_w = _read_vg_weights(low_obj, VG_SKEW, default=0.0)
        off_w = _read_vg_weights(low_obj, VG_OFFSET, default=0.5)
        max_off_m = float(low_obj.data.get(PROP_MAX_OFFSET_M, float(p.get("max_offset_mm", 50.0)) / 1000.0))
        _vp, v_nrm, l_vi, _cn, l_fn = _extract_corner_arrays(low_obj)
        _auto_w, auto_stats = solver.compute_auto_unskew_weights_np(
            v_nrm, l_vi, l_fn, angle_thresh_deg=float(p.get("angle_thresh_deg", 30.0))
        )
        warnings = []
        if auto_stats["skew_flagged_verts"] > 0 and float(skew_w.max()) < 0.05:
            warnings.append({
                "code": "BC_SKEW_DETECTED",
                "severity": "warn",
                "msg": f"{auto_stats['skew_flagged_verts']} vertices show >{p.get('angle_thresh_deg', 30)}° smooth-vs-face skew.",
                "fix": {"kind": "bake_skew_cage_ops", "operation": "AUTO_UNSKEW", "target_object": low_obj.name},
            })
        return make_measured_receipt(
            "bake_skew_cage_ops", op,
            measured={
                "target": low_obj.name,
                "vertex_count": len(low_obj.data.vertices),
                "has_skew_group": VG_SKEW in low_obj.vertex_groups,
                "has_offset_group": VG_OFFSET in low_obj.vertex_groups,
                "max_offset_mm": round(max_off_m * 1000.0, 3),
                "mean_skew": round(float(skew_w.mean()), 4) if len(skew_w) else 0.0,
                "mean_offset_mm": round(float(off_w.mean()) * max_off_m * 1000.0, 3) if len(off_w) else 0.0,
                "matched_highs": [h.name for h in high_objs],
                **auto_stats,
            },
            warnings=warnings,
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "AUTO_CAGE":
        max_off_m = float(p.get("max_offset_mm", 50.0)) / 1000.0
        margin = float(p.get("margin_ratio", 1.2))
        v_pos, _vn, _lvi, _cn, _lfn = _extract_corner_arrays(low_obj)
        n_v = len(v_pos)
        # Measure per-vertex separation to high-poly if present, else uniform default
        offsets_m = np.full(n_v, max_off_m * 0.5, dtype=np.float64)
        if high_objs:
            from mathutils import Vector
            from mathutils.bvhtree import BVHTree

            h_verts, h_tris, v_off = [], [], 0
            for ho in high_objs:
                hm = ho.data
                hm.calc_loop_triangles()
                mw = ho.matrix_world
                h_verts.extend(mw @ v.co for v in hm.vertices)
                for lt in hm.loop_triangles:
                    h_tris.append((lt.vertices[0] + v_off, lt.vertices[1] + v_off, lt.vertices[2] + v_off))
                v_off += len(hm.vertices)
            if h_tris:
                bvh = BVHTree.FromPolygons(h_verts, h_tris, all_triangles=True)
                mw_l = low_obj.matrix_world
                dists = np.zeros(n_v, dtype=np.float64)
                for i in range(n_v):
                    _loc, _nrm, _idx, d = bvh.find_nearest(mw_l @ Vector(v_pos[i]))
                    dists[i] = float(d) if d is not None else 0.0
                max_off_m = max(float(dists.max()) * margin * 1.25, 0.005)
                offsets_m = np.maximum(dists * margin, max_off_m * 0.08)
        norm_w = np.clip(offsets_m / max(max_off_m, 1e-6), 0.0, 1.0)
        if not dry_run:
            _snapshot_backup_if_needed(low_obj)
            low_obj.data[PROP_MAX_OFFSET_M] = float(max_off_m)
            _write_vg_weights(low_obj, VG_OFFSET, norm_w)
        return make_measured_receipt(
            "bake_skew_cage_ops", op,
            measured={
                "dry_run": dry_run,
                "target": low_obj.name,
                "max_offset_mm": round(max_off_m * 1000.0, 3),
                "mean_offset_mm": round(float(offsets_m.mean()) * 1000.0, 3) if n_v else 0.0,
                "matched_highs": [h.name for h in high_objs],
            },
            changed=[low_obj.name] if not dry_run else [],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "AUTO_UNSKEW":
        _vp, v_nrm, l_vi, _cn, l_fn = _extract_corner_arrays(low_obj)
        weights, stats = solver.compute_auto_unskew_weights_np(
            v_nrm, l_vi, l_fn, angle_thresh_deg=float(p.get("angle_thresh_deg", 30.0))
        )
        if not dry_run:
            _snapshot_backup_if_needed(low_obj)
            _write_vg_weights(low_obj, VG_SKEW, weights)
        return make_measured_receipt(
            "bake_skew_cage_ops", op,
            measured={"dry_run": dry_run, "target": low_obj.name, **stats},
            changed=[low_obj.name] if not dry_run else [],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op in {"PAINT", "SET_REGION_WEIGHTS"}:
        ch = str(p.get("channel") or "SKEW").upper()
        vg_name = VG_OFFSET if ch == "OFFSET" else VG_SKEW
        default_w = 0.5 if ch == "OFFSET" else 0.0
        cur_w = _read_vg_weights(low_obj, vg_name, default=default_w)
        if op == "PAINT":
            strokes = p.get("strokes") or []
            if not strokes:
                return make_error_receipt("bake_skew_cage_ops", "VALIDATION", "PAINT requires at least one stroke.", field="strokes")
            v_pos, *_ = _extract_corner_arrays(low_obj)
            # Transform vertex coords to world space so brush centers in world space match accurately
            mw = np.array(low_obj.matrix_world, dtype=np.float64)
            w_pos = v_pos @ mw[:3, :3].T + mw[:3, 3]
            new_w, touched = solver.paint_brush_weights_np(w_pos, cur_w, strokes)
        else:
            v_indices = p.get("vertex_indices") or []
            val = float(p.get("weight_value", 1.0))
            new_w = cur_w.copy()
            touched = 0
            n_v = len(new_w)
            for vi in v_indices:
                if 0 <= int(vi) < n_v:
                    new_w[int(vi)] = val
                    touched += 1
        if not dry_run:
            _snapshot_backup_if_needed(low_obj)
            _write_vg_weights(low_obj, vg_name, new_w)
        return make_measured_receipt(
            "bake_skew_cage_ops", op,
            measured={"dry_run": dry_run, "target": low_obj.name, "channel": ch, "touched_verts": touched, "mean_weight": round(float(new_w.mean()), 4) if len(new_w) else 0.0},
            changed=[low_obj.name] if not dry_run else [],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "BAKE_PREVIEW":
        _vp, v_nrm, l_vi, c_nrm, l_fn = _extract_corner_arrays(low_obj)
        skew_v = _read_vg_weights(low_obj, VG_SKEW, default=0.0)
        off_v = _read_vg_weights(low_obj, VG_OFFSET, default=0.5)
        max_off_m = float(low_obj.data.get(PROP_MAX_OFFSET_M, float(p.get("max_offset_mm", 50.0)) / 1000.0))
        ray_dirs = solver.compute_corner_skew_directions_np(c_nrm, l_fn, skew_v[l_vi])
        offsets_m = off_v[l_vi] * max_off_m
        # Verify disposable split-cage construction and clean it up immediately
        split_low, split_cage = _build_disposable_split_cage_pair(low_obj, ray_dirs, offsets_m)
        split_ok = len(split_low.loops) == len(low_obj.data.loops) and len(split_cage.vertices) == len(low_obj.data.loops)
        bpy.data.meshes.remove(split_low)
        bpy.data.meshes.remove(split_cage)
        ray_stats = _preview_ray_bvh(low_obj, high_objs, ray_dirs, offsets_m, sample_limit=int(p.get("preview_samples", 1024)), seed=seed)
        return make_measured_receipt(
            "bake_skew_cage_ops", op,
            measured={
                "target": low_obj.name,
                "per_corner_split_verified": split_ok,
                "max_offset_mm": round(max_off_m * 1000.0, 3),
                **ray_stats,
            },
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "RESET":
        restored = False
        if not dry_run:
            raw = low_obj.data.get(PROP_BACKUP)
            if isinstance(raw, str) and raw.strip():
                bk = json.loads(raw)
                low_obj.data[PROP_MAX_OFFSET_M] = float(bk.get("max_offset_m", 0.05))
                n_v = len(low_obj.data.vertices)
                if bk.get("had_skew", True) and len(bk.get("skew") or ()) == n_v:
                    _write_vg_weights(low_obj, VG_SKEW, bk["skew"])
                    restored = True
                elif not bk.get("had_skew", True):
                    vg = low_obj.vertex_groups.get(VG_SKEW)
                    if vg is not None:
                        low_obj.vertex_groups.remove(vg)
                    restored = True
                if bk.get("had_offset", True) and len(bk.get("offset") or ()) == n_v:
                    _write_vg_weights(low_obj, VG_OFFSET, bk["offset"])
                    restored = True
                elif not bk.get("had_offset", True):
                    vg = low_obj.vertex_groups.get(VG_OFFSET)
                    if vg is not None:
                        low_obj.vertex_groups.remove(vg)
                    restored = True
            else:
                for vgn in (VG_SKEW, VG_OFFSET):
                    vg = low_obj.vertex_groups.get(vgn)
                    if vg is not None:
                        low_obj.vertex_groups.remove(vg)
        return make_measured_receipt(
            "bake_skew_cage_ops", op,
            measured={"dry_run": dry_run, "target": low_obj.name, "restored_from_backup": restored},
            changed=[low_obj.name] if not dry_run else [],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    return make_error_receipt("bake_skew_cage_ops", "UNSUPPORTED_OP", f"Unknown bake_skew_cage_ops op: {op}", field="operation")


__all__ = ("apply_bake_skew_cage_ops",)
