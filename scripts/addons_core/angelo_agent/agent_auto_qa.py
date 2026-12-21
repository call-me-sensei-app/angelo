# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fast Automatic Visual & Geometry Self-QA for the Angelo Agent Loop (v3.1.0 / v3.2.0).

Detects visual regressions automatically after geometry/UV/material/layout mutations:
1. Inverted normals (negative signed volume & inward face winding)
2. Floating detached parts (unsupported disconnected mesh islands above ground/siblings)
3. Clipping / interpenetration (broadphase AABB + native C++ NativeBvh4 crossings / penetration)
4. Stretched, flipped, or degenerate UVs (world-area vs UV-area ratio + UV winding)
5. Silhouette drift (3-view 0-VRAM orthographic silhouette IoU & contour drift via view_outline)
"""

import time

import numpy as np

from .agent_auto_qa_checks import (  # noqa: F401
    CLIPPING_PENETRATION_MIN,
    FLOATING_GAP_MIN,
    INVERTED_FACE_RATIO_LIMIT,
    MAX_QA_TRIS,
    MAX_QA_TRIS_NATIVE,
    SILHOUETTE_IOU_MIN,
    SILHOUETTE_RES,
    UV_FLIPPED_RATIO_LIMIT,
    UV_STRETCH_P95_LIMIT,
    UV_ZERO_AREA_RATIO_LIMIT,
    _connected_components,
    _triangle_normals_areas,
    check_clipping_pair,
    check_floating_parts,
    check_inverted_normals,
    check_silhouette_drift,
    check_stretched_uvs,
    rasterize_orthographic_views,
)
from .agent_auto_qa_frames import (  # noqa: F401
    _HIGHER_IS_WORSE,
    _SEVERITY_RANK,
    _issue_badness,
    _matches_allowlist,
    capture_qa_baseline,
    diff_qa_report,
    is_object_animated,
    load_qa_baseline,
    run_auto_qa_frames,
    save_qa_baseline,
)


def effective_max_qa_tris():
    """Return high-poly triangle ceiling when native C++ BVH4 is available."""
    try:
        from .deformable_bvh_bridge import bvh4_native_available
        if bvh4_native_available():
            return MAX_QA_TRIS_NATIVE
    except Exception:
        pass
    return MAX_QA_TRIS


def extract_mesh_arrays(obj, *, depsgraph=None, need_uvs=True):
    """Extract world-space (verts, tris, loop_uvs) from a Blender mesh object cleanly via foreach_get."""
    if getattr(obj, "type", "") != "MESH":
        return None
    obj_eval = None
    temp_mesh = False
    mesh = getattr(obj, "data", None)
    if depsgraph is not None:
        try:
            obj_eval = obj.evaluated_get(depsgraph)
            mesh = obj_eval.to_mesh()
            temp_mesh = mesh is not None
        except Exception:
            obj_eval = None
            temp_mesh = False
            mesh = getattr(obj, "data", None)
    if mesh is None:
        return None
    try:
        nv = len(mesh.vertices)
        if nv < 3 or len(mesh.polygons) == 0:
            return None
        mesh.calc_loop_triangles()
        nt = len(mesh.loop_triangles)
        if nt == 0 or nt > effective_max_qa_tris():
            return None
        v_co = np.empty(nv * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", v_co)
        src_obj = obj_eval if obj_eval is not None else obj
        mw = np.array(src_obj.matrix_world, dtype=np.float32)
        verts_w = v_co.reshape(nv, 3) @ mw[:3, :3].T + mw[:3, 3]
        tris = np.empty(nt * 3, dtype=np.int32)
        mesh.loop_triangles.foreach_get("vertices", tris)
        tris = tris.reshape(nt, 3)
        loop_uvs = None
        if need_uvs:
            uv_lay = mesh.uv_layers.active if getattr(mesh, "uv_layers", None) else None
            if uv_lay is not None and len(mesh.loops) > 0:
                tri_loops = np.empty(nt * 3, dtype=np.int32)
                mesh.loop_triangles.foreach_get("loops", tri_loops)
                all_uv = np.empty(len(mesh.loops) * 2, dtype=np.float32)
                uv_lay.data.foreach_get("uv", all_uv)
                loop_uvs = all_uv.reshape(len(mesh.loops), 2)[tri_loops]
        return verts_w, tris, loop_uvs
    finally:
        if temp_mesh and obj_eval is not None:
            try:
                obj_eval.to_mesh_clear()
            except Exception:
                pass


def run_auto_qa_arrays(mesh_records, *, baselines=None, sibling_records=(), preserve_silhouette=False,
                       floor_z=0.0, budget_ms=40.0, bvh_cache=None):
    """Run all 5 visual & geometry self-QA checks on extracted mesh arrays within ``budget_ms``."""
    t0 = time.perf_counter()
    deadline = t0 + max(5.0, float(budget_ms)) / 1000.0
    checks, checked_names = [], []
    ext_bvh_map = bvh_cache if isinstance(bvh_cache, dict) else {}
    local_bvhs = {}
    sib_entries = [
        (sn, sv, st, (sv.min(axis=0), sv.max(axis=0)) if len(sv) > 0 else None)
        for sn, sv, st in sibling_records
    ]
    rec_verts = [np.asarray(r["verts"], dtype=np.float32) for r in mesh_records]
    rec_aabbs = [(v.min(axis=0), v.max(axis=0)) if len(v) > 0 else None for v in rec_verts]
    seen_clip_pairs = set()

    def _get_bvh(obj_name, verts_arr, tris_arr):
        h = ext_bvh_map.get(obj_name)
        if h is not None:
            return h
        h = local_bvhs.get(obj_name)
        if h is not None:
            return h
        try:
            from .deformable_bvh_bridge import bvh4_native_available, try_create_native_bvh4
            if bvh4_native_available():
                h = try_create_native_bvh4(verts_arr, tris_arr)
                if h is not None:
                    local_bvhs[obj_name] = h
        except Exception:
            pass
        return h

    try:
        for idx, rec in enumerate(mesh_records):
            if time.perf_counter() > deadline:
                break
            name, verts = rec["name"], rec_verts[idx]
            tris, loop_uvs = np.asarray(rec["tris"], dtype=np.int32), rec.get("loop_uvs")
            checked_names.append(name)
            checks.append(check_inverted_normals(name, verts, tris, face_normals=rec.get("face_normals")))
            other_aabbs = [ab for sn, _sv, _st, ab in sib_entries if sn != name and ab is not None]
            other_aabbs.extend(ab for j, ab in enumerate(rec_aabbs) if j != idx and ab is not None)
            checks.append(check_floating_parts(name, verts, tris, sibling_aabbs=other_aabbs, floor_z=floor_z, deadline=deadline))
            if loop_uvs is not None:
                checks.append(check_stretched_uvs(name, verts, tris, np.asarray(loop_uvs, dtype=np.float32)))
            if preserve_silhouette and baselines and name in baselines:
                s_chk = check_silhouette_drift(name, baselines[name], verts, tris)
                if s_chk is not None:
                    checks.append(s_chk)
            a_box = rec_aabbs[idx]
            if a_box is None or len(tris) == 0:
                continue
            a_min, a_max = a_box
            checked_pairs = 0
            for sname, sv, st, s_box in sib_entries:
                if sname == name or s_box is None or len(st) == 0 or checked_pairs >= 8 or time.perf_counter() > deadline:
                    continue
                pair_key = (name, sname) if name < sname else (sname, name)
                if pair_key in seen_clip_pairs:
                    continue
                overlap = np.minimum(a_max, s_box[1]) - np.maximum(a_min, s_box[0])
                if np.any(overlap <= CLIPPING_PENETRATION_MIN):
                    continue
                seen_clip_pairs.add(pair_key)
                clip = check_clipping_pair(
                    name, verts, tris, sname, sv, st,
                    bvh_a=_get_bvh(name, verts, tris),
                    bvh_b=_get_bvh(sname, sv, st),
                )
                if clip is not None:
                    checks.append(clip)
                    checked_pairs += 1
    finally:
        for handle in local_bvhs.values():
            try:
                handle.close()
            except Exception:
                pass
    failed = [c for c in checks if c.get("passed") is False]
    return {
        "ok": len(failed) == 0, "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "checked_objects": checked_names, "issue_count": len(failed),
        "checks": checks, "issues": failed[:8],
    }
