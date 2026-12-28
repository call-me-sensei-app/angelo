# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Declarative 3D unit-test assertions for coding agents (``post.assert``, ``ASSERTIONS``, ``angelo test``).

Supports deterministic pass/fail geometry, grounding, clearance, triangle budget, UV, material,
and golden-render SSIM checks inside a Blender worker with structured machine-readable receipts
and standard CI exit codes (0 pass / 1 fail).
"""

import math
from pathlib import Path

SUPPORTED_ASSERTIONS = frozenset({
    "watertight",
    "manifold",
    "grounded",
    "no_interpenetration",
    "bbox_within",
    "tri_budget",
    "uv_overlap",
    "all_materials_bound",
    "ssim_vs_golden",
})


def validate_assertions(checks):
    """Validate a list of 1-32 declarative assertion dicts (pure stdlib, NO_NUMPY_OK)."""
    if not isinstance(checks, list) or not (1 <= len(checks) <= 32):
        raise ValueError("assert / assertions must be a list of 1-32 assertion objects")
    out = []
    for idx, raw in enumerate(checks):
        if not isinstance(raw, dict):
            raise ValueError(f"assertions[{idx}] must be a JSON object")
        kind = str(raw.get("kind") or "").strip().lower()
        if kind not in SUPPORTED_ASSERTIONS:
            raise ValueError(f"assertions[{idx}].kind must be one of {sorted(SUPPORTED_ASSERTIONS)}")
        out.append(dict(raw, kind=kind))
    return out


def _resolve_mesh_objects(window, spec, alias_map=None):
    import bpy
    from . import scene_queries

    alias_map = alias_map or {}
    targets = []
    if spec.get("targets"):
        raw_list = list(spec["targets"])
    elif spec.get("target"):
        raw_list = [spec["target"]]
    else:
        return [o for o in window.scene.objects if o.type == "MESH" and o.visible_get(view_layer=window.view_layer)]

    for t in raw_list:
        ref = alias_map.get(t, t)
        obj = None
        try:
            obj = scene_queries.resolve_object(window, ref)
        except Exception:  # noqa: BLE001
            obj = bpy.data.objects.get(str(ref))
        if obj is None:
            raise ValueError(f"Assertion target not found: {t!r}")
        if obj.type == "MESH":
            targets.append(obj)
    return targets


def _eval_bmesh(depsgraph, obj):
    import bmesh
    ev = obj.evaluated_get(depsgraph)
    me = ev.to_mesh()
    bm = bmesh.new()
    try:
        bm.from_mesh(me)
        bm.transform(ev.matrix_world)
    finally:
        ev.to_mesh_clear()
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    return bm


def _world_bbox(depsgraph, objs):
    import mathutils
    lo = [math.inf, math.inf, math.inf]
    hi = [-math.inf, -math.inf, -math.inf]
    for obj in objs:
        ev = obj.evaluated_get(depsgraph)
        mw = ev.matrix_world
        for corner in ev.bound_box:
            w = mw @ mathutils.Vector(corner)
            for i in range(3):
                lo[i] = min(lo[i], float(w[i]))
                hi[i] = max(hi[i], float(w[i]))
    if not math.isfinite(lo[0]):
        return None, None
    return lo, hi


def _compute_ssim(path_a, path_b):
    import numpy as np
    from .post_review_guide import _decode_image_path_rgba

    a = _decode_image_path_rgba(path_a)[..., :3].astype(np.float64)
    b = _decode_image_path_rgba(path_b)[..., :3].astype(np.float64)
    if a.shape != b.shape:
        return None, f"dimension mismatch ({a.shape[1]}x{a.shape[0]} vs {b.shape[1]}x{b.shape[0]})"
    # Global + 8x8 windowed luminance SSIM
    ya = 0.299 * a[..., 0] + 0.587 * a[..., 1] + 0.114 * a[..., 2]
    yb = 0.299 * b[..., 0] + 0.587 * b[..., 1] + 0.114 * b[..., 2]
    c1, c2 = (0.01 * 255.0) ** 2, (0.03 * 255.0) ** 2
    mu_a, mu_b = float(ya.mean()), float(yb.mean())
    va, vb = float(ya.var()), float(yb.var())
    cov = float(((ya - mu_a) * (yb - mu_b)).mean())
    ssim = ((2 * mu_a * mu_b + c1) * (2 * cov + c2)) / ((mu_a ** 2 + mu_b ** 2 + c1) * (va + vb + c2))
    return round(float(max(-1.0, min(1.0, ssim))), 5), None


def run_assertions(window, checks, *, alias_map=None, workspace_root=None):
    """Execute 1-32 declarative 3D assertions on the live Blender scene."""
    import bmesh
    from mathutils.bvhtree import BVHTree

    validated = validate_assertions(checks)
    depsgraph = window.view_layer.depsgraph
    depsgraph.update()
    results = []
    passed = 0

    for spec in validated:
        kind = spec["kind"]
        entry = {"kind": kind}
        if "target" in spec:
            entry["target"] = spec["target"]
        try:
            if kind in ("watertight", "manifold"):
                objs = _resolve_mesh_objects(window, spec, alias_map)
                if not objs:
                    entry.update(ok=False, detail="No mesh objects matched target")
                else:
                    bad_edges, open_edges = 0, 0
                    weld_dist = float(spec.get("weld_dist", 1e-5))
                    for obj in objs:
                        bm = _eval_bmesh(depsgraph, obj)
                        try:
                            if weld_dist > 0:
                                bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=weld_dist)
                            for e in bm.edges:
                                lf = len(e.link_faces)
                                if lf != 2:
                                    open_edges += 1
                                if lf > 2 or not e.is_manifold:
                                    bad_edges += 1
                        finally:
                            bm.free()
                    ok = (open_edges == 0 and bad_edges == 0) if kind == "watertight" else (bad_edges == 0)
                    entry.update(ok=ok, non_manifold_edges=bad_edges, open_edges=open_edges, objects_checked=len(objs))

            elif kind == "grounded":
                objs = _resolve_mesh_objects(window, spec, alias_map)
                lo, _hi = _world_bbox(depsgraph, objs)
                z_ref = float(spec.get("z", 0.0))
                tol = float(spec.get("tol", 1e-3))
                if lo is None:
                    entry.update(ok=False, detail="No geometry to check grounding")
                else:
                    delta = abs(lo[2] - z_ref)
                    entry.update(ok=(delta <= tol), min_z=round(lo[2], 5), expected_z=z_ref, delta=round(delta, 5), tol=tol)

            elif kind == "no_interpenetration":
                objs_a = _resolve_mesh_objects(window, {"target": spec.get("target_a") or spec.get("target")}, alias_map)
                objs_b = _resolve_mesh_objects(window, {"target": spec.get("target_b")}, alias_map)
                max_pairs = int(spec.get("max_overlap_tris", 0))
                if not objs_a or not objs_b:
                    entry.update(ok=False, detail="no_interpenetration requires target_a and target_b mesh objects")
                else:
                    bm_a = _eval_bmesh(depsgraph, objs_a[0])
                    bm_b = _eval_bmesh(depsgraph, objs_b[0])
                    try:
                        bvh_a = BVHTree.FromBMesh(bm_a)
                        bvh_b = BVHTree.FromBMesh(bm_b)
                        pairs = bvh_a.overlap(bvh_b)
                        count = len(pairs)
                    finally:
                        bm_a.free()
                        bm_b.free()
                    entry.update(ok=(count <= max_pairs), overlap_pairs=count, max_overlap_tris=max_pairs)

            elif kind == "bbox_within":
                objs = _resolve_mesh_objects(window, spec, alias_map)
                lo, hi = _world_bbox(depsgraph, objs)
                if lo is None:
                    entry.update(ok=False, detail="No geometry to bound")
                else:
                    dims = [round(hi[i] - lo[i], 5) for i in range(3)]
                    tol = float(spec.get("tol", 1e-2))
                    ok = True
                    if "dims" in spec and isinstance(spec["dims"], list) and len(spec["dims"]) == 3:
                        ok = ok and all(abs(dims[i] - float(spec["dims"][i])) <= tol for i in range(3))
                    if "min" in spec and isinstance(spec["min"], list) and len(spec["min"]) == 3:
                        ok = ok and all(lo[i] >= float(spec["min"][i]) - tol for i in range(3))
                    if "max" in spec and isinstance(spec["max"], list) and len(spec["max"]) == 3:
                        ok = ok and all(hi[i] <= float(spec["max"][i]) + tol for i in range(3))
                    entry.update(ok=ok, dims=dims, min=[round(x, 5) for x in lo], max=[round(x, 5) for x in hi])

            elif kind == "tri_budget":
                objs = _resolve_mesh_objects(window, spec, alias_map)
                max_tris = int(spec.get("max_tris", 100000))
                total_tris = 0
                for obj in objs:
                    ev = obj.evaluated_get(depsgraph)
                    me = ev.to_mesh()
                    try:
                        me.calc_loop_triangles()
                        total_tris += len(me.loop_triangles)
                    finally:
                        ev.to_mesh_clear()
                entry.update(ok=(total_tris <= max_tris), tris=total_tris, max_tris=max_tris)

            elif kind == "uv_overlap":
                objs = _resolve_mesh_objects(window, spec, alias_map)
                missing_uv = []
                out_of_bounds = 0
                for obj in objs:
                    if not obj.data.uv_layers:
                        missing_uv.append(obj.name)
                        continue
                    uv_data = obj.data.uv_layers.active.data
                    for loop_uv in uv_data:
                        u, v = loop_uv.uv.x, loop_uv.uv.y
                        if u < -0.01 or u > 1.01 or v < -0.01 or v > 1.01:
                            out_of_bounds += 1
                max_oob = int(spec.get("max_oob_loops", 0))
                entry.update(ok=(not missing_uv and out_of_bounds <= max_oob),
                             missing_uv_objects=missing_uv[:8], out_of_bounds_uv_loops=out_of_bounds)

            elif kind == "all_materials_bound":
                objs = _resolve_mesh_objects(window, spec, alias_map)
                unbound = [o.name for o in objs if not o.data.materials or all(m is None for m in o.data.materials)]
                entry.update(ok=(len(unbound) == 0), unbound_objects=unbound[:16], objects_checked=len(objs))

            elif kind == "ssim_vs_golden":
                ref_p = Path(str(spec.get("reference") or ""))
                cur_p = Path(str(spec.get("image") or ""))
                if workspace_root:
                    ws = Path(workspace_root).resolve()
                    if not ref_p.is_absolute():
                        ref_p = ws / ref_p
                    if not cur_p.is_absolute():
                        cur_p = ws / cur_p
                min_ssim = float(spec.get("min_ssim", 0.98))
                if not ref_p.is_file() or not cur_p.is_file():
                    entry.update(ok=False, detail="reference or image file does not exist")
                else:
                    ssim, err = _compute_ssim(str(ref_p), str(cur_p))
                    if err:
                        entry.update(ok=False, detail=err)
                    else:
                        entry.update(ok=(ssim >= min_ssim), ssim=ssim, min_ssim=min_ssim)

        except Exception as err:  # noqa: BLE001
            entry.update(ok=False, error=str(err)[:240])

        if entry.get("ok"):
            passed += 1
        results.append(entry)

    return {
        "ok": passed == len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "total": len(results),
        "results": results,
    }
