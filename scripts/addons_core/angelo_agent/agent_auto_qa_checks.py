# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Core geometry/UV/clipping/silhouette checks for Automatic Visual Self-QA (split from ``agent_auto_qa``)."""

import time

import numpy as np

from . import view_outline

# Thresholds tuned to avoid false positives on valid artist meshes while catching real defects.
MAX_QA_TRIS = 150_000
MAX_QA_TRIS_NATIVE = 2_000_000
SILHOUETTE_RES = 96
INVERTED_FACE_RATIO_LIMIT = 0.08
UV_STRETCH_P95_LIMIT = 3.5
UV_FLIPPED_RATIO_LIMIT = 0.05
UV_ZERO_AREA_RATIO_LIMIT = 0.05
FLOATING_GAP_MIN = 0.025      # 2.5 cm minimum gap above floor / nearest support to flag floating
SILHOUETTE_IOU_MIN = 0.72     # Minimum 3-view IoU when silhouette preservation is expected
CLIPPING_PENETRATION_MIN = 0.008  # 8 mm overlap depth threshold


def _triangle_normals_areas(verts, tris):
    v0 = verts[tris[:, 0]]
    v1 = verts[tris[:, 1]]
    v2 = verts[tris[:, 2]]
    cross = np.cross(v1 - v0, v2 - v0)
    dbl_area = np.linalg.norm(cross, axis=1)
    safe = np.maximum(dbl_area, 1e-12)
    nrms = cross / safe[:, None]
    return nrms, 0.5 * dbl_area, v0, v1, v2


def check_inverted_normals(name, verts, tris, *, face_normals=None):
    """Detect inverted mesh winding via signed volume & outward radial consistency."""
    if len(verts) < 3 or len(tris) < 1:
        return {"name": f"auto_qa:inverted_normals:{name}", "passed": True, "measured": {"tri_count": 0}, "target": "outward_normals"}

    nrms, areas, v0, v1, v2 = _triangle_normals_areas(verts, tris)
    valid = areas > 1e-12
    if not np.any(valid):
        return {"name": f"auto_qa:inverted_normals:{name}", "passed": True, "measured": {"degenerate": True}, "target": "outward_normals"}

    # 1. Exact signed volume: V = sum(dot(v0, cross(v1, v2))) / 6 (watertight closed meshes).
    ctr = verts.mean(axis=0, keepdims=True)
    p0, p1, p2 = v0 - ctr, v1 - ctr, v2 - ctr
    signed_vol = float(np.sum(np.einsum("ij,ij->i", p0, np.cross(p1, p2))) / 6.0)

    # Check whether mesh is mostly closed (boundary edge share < 5%).
    eu = np.concatenate((tris[:, 0], tris[:, 1], tris[:, 2]))
    ev = np.concatenate((tris[:, 1], tris[:, 2], tris[:, 0]))
    elo = np.minimum(eu, ev).astype(np.int64)
    ehi = np.maximum(eu, ev).astype(np.int64)
    keys = elo * (len(verts) + 1) + ehi
    _, counts = np.unique(keys, return_counts=True)
    boundary_ratio = float(np.mean(counts == 1)) if len(counts) else 0.0
    is_closed = boundary_ratio < 0.05 and len(tris) >= 4

    inward_ratio = 0.0
    if face_normals is not None and len(face_normals) == len(tris):
        dots = np.einsum("ij,ij->i", nrms[valid], face_normals[valid])
        inward_ratio = float(np.mean(dots < -0.1))

    inside_out = is_closed and signed_vol < -1e-7
    failed = inside_out or (inward_ratio > INVERTED_FACE_RATIO_LIMIT)
    measured = {
        "signed_volume": round(signed_vol, 6),
        "closed_shell": is_closed,
        "inward_face_ratio": round(inward_ratio, 4),
    }
    res = {
        "name": f"auto_qa:inverted_normals:{name}",
        "passed": not failed,
        "severity": "error" if inside_out else ("warn" if failed else "ok"),
        "measured": measured,
        "target": "outward_normals (signed_volume >= 0)",
        "tolerance": INVERTED_FACE_RATIO_LIMIT,
    }
    if failed:
        res["fix_hint"] = f"Recalculate normals outside on '{name}' (winding is inverted)."
    return res


def _connected_components(n_verts, tris):
    """Fast iterative union-find returning per-vertex component root IDs."""
    parent = list(range(n_verts))
    for a, b in ((0, 1), (1, 2), (2, 0)):
        u = tris[:, a].tolist()
        v = tris[:, b].tolist()
        for uu, vv in zip(u, v):
            ru = uu
            while parent[ru] != ru:
                parent[ru] = parent[parent[ru]]
                ru = parent[ru]
            rv = vv
            while parent[rv] != rv:
                parent[rv] = parent[parent[rv]]
                rv = parent[rv]
            if ru != rv:
                if ru < rv:
                    parent[rv] = ru
                else:
                    parent[ru] = rv
    for i in range(n_verts):
        r = i
        while parent[r] != r:
            r = parent[r]
        parent[i] = r
    return np.asarray(parent, dtype=np.int32)


def check_floating_parts(name, verts, tris, *, sibling_aabbs=(), floor_z=0.0, deadline=None):
    """Detect disconnected mesh islands floating above both floor_z and all other parts."""
    if len(verts) < 3 or len(tris) < 1:
        return {"name": f"auto_qa:floating_parts:{name}", "passed": True, "measured": {"floating_count": 0}, "target": "supported"}
    floating = []
    if len(tris) <= 50_000:
        roots = _connected_components(len(verts), tris)
        tri_roots = roots[tris[:, 0]]
        uniq_roots, counts = np.unique(tri_roots, return_counts=True)
        order = np.argsort(roots, kind="mergesort")
        s_roots = roots[order]
        s_verts = verts[order]
        u_v, starts = np.unique(s_roots, return_index=True)
        ends = np.append(starts[1:], len(s_roots))
        bounds_map = {int(r): (s_verts[a:b].min(axis=0), s_verts[a:b].max(axis=0)) for r, a, b in zip(u_v.tolist(), starts.tolist(), ends.tolist())}
        comp_aabbs = [(int(r), int(c), *bounds_map[int(r)]) for r, c in zip(uniq_roots.tolist(), counts.tolist()) if int(r) in bounds_map]
    else:
        comp_aabbs = [(0, len(tris), verts.min(axis=0), verts.max(axis=0))]

    n_c = len(comp_aabbs)
    if n_c > 0:
        c_mins = np.array([c[2] for c in comp_aabbs], dtype=np.float32)
        c_maxs = np.array([c[3] for c in comp_aabbs], dtype=np.float32)
        s_mins = np.array([a[0] for a in sibling_aabbs], dtype=np.float32) if sibling_aabbs else None
        s_maxs = np.array([a[1] for a in sibling_aabbs], dtype=np.float32) if sibling_aabbs else None
        for idx, (_r, tri_c, bmin, bmax) in enumerate(comp_aabbs):
            if deadline is not None and (idx & 63) == 0 and time.perf_counter() > deadline:
                break
            min_z = float(bmin[2])
            if min_z <= floor_z + FLOATING_GAP_MIN:
                continue
            ov = np.all((bmin <= c_maxs + FLOATING_GAP_MIN) & (bmax >= c_mins - FLOATING_GAP_MIN), axis=1)
            ov[idx] = False
            supported = bool(np.any(ov))
            if not supported and s_mins is not None:
                supported = bool(np.any(np.all((bmin <= s_maxs + FLOATING_GAP_MIN) & (bmax >= s_mins - FLOATING_GAP_MIN), axis=1)))
            if not supported:
                floating.append({"component": int(idx), "triangles": tri_c, "min_z": round(min_z, 4), "gap_above_floor": round(min_z - floor_z, 4)})

    failed = len(floating) > 0
    res = {
        "name": f"auto_qa:floating_parts:{name}",
        "passed": not failed,
        "severity": "warn" if failed else "ok",
        "measured": {"floating_count": len(floating), "components": len(comp_aabbs)},
        "target": "0 floating parts",
        "tolerance": FLOATING_GAP_MIN,
    }
    if failed:
        res["floating"] = floating[:6]
        res["fix_hint"] = f"Ground or attach {len(floating)} floating part(s) on '{name}'."
    return res


def check_stretched_uvs(name, verts, tris, loop_uvs):
    """Vectorized / native C++ UV stretch, flipped UV winding, zero-area UV, and canonical hash."""
    if loop_uvs is None or len(tris) == 0 or len(loop_uvs) != len(tris) * 3:
        return {
            "name": f"auto_qa:uv_quality:{name}",
            "passed": True,
            "measured": {"has_uvs": False},
            "target": "low_stretch_unflipped_uvs",
        }
    native_uv = False
    canonical_hash = None
    try:
        from .deformable_bvh_bridge import try_uv_quality_batch
        uv_c = try_uv_quality_batch(verts, tris, loop_uvs)
    except Exception:
        uv_c = None

    if uv_c is not None:
        if uv_c["valid_tris"] == 0:
            return {"name": f"auto_qa:uv_quality:{name}", "passed": True, "measured": {"has_uvs": True, "native_uv": True}, "target": "low_stretch"}
        p95_stretch = float(uv_c["p95_stretch"])
        mixed_flip_ratio = float(uv_c["flipped_ratio"])
        zero_uv_ratio = float(uv_c["zero_area_ratio"])
        canonical_hash = uv_c["canonical_hash"]
        native_uv = True
    else:
        uv_t = loop_uvs.reshape(len(tris), 3, 2)
        _, area_3d, _, _, _ = _triangle_normals_areas(verts, tris)
        du1 = uv_t[:, 1, :] - uv_t[:, 0, :]
        du2 = uv_t[:, 2, :] - uv_t[:, 0, :]
        signed_uv_area = 0.5 * (du1[:, 0] * du2[:, 1] - du1[:, 1] * du2[:, 0])
        abs_uv_area = np.abs(signed_uv_area)

        valid_3d = area_3d > 1e-10
        if not np.any(valid_3d):
            return {"name": f"auto_qa:uv_quality:{name}", "passed": True, "measured": {"has_uvs": True}, "target": "low_stretch"}

        zero_uv_ratio = float(np.mean(abs_uv_area[valid_3d] < 1e-10))
        flipped_ratio = float(np.mean(signed_uv_area[valid_3d] < -1e-10))
        mixed_flip_ratio = min(flipped_ratio, 1.0 - flipped_ratio) if flipped_ratio > 0.5 else flipped_ratio

        good = valid_3d & (abs_uv_area > 1e-10)
        if np.any(good):
            density = np.sqrt(area_3d[good] / abs_uv_area[good])
            med = float(np.median(density))
            if med > 1e-12:
                norm_d = np.maximum(density / med, med / np.maximum(density, 1e-12))
                p95_stretch = float(np.percentile(norm_d, 95))
            else:
                p95_stretch = 1.0
        else:
            p95_stretch = 999.0

    failed = (
        p95_stretch > UV_STRETCH_P95_LIMIT
        or mixed_flip_ratio > UV_FLIPPED_RATIO_LIMIT
        or zero_uv_ratio > UV_ZERO_AREA_RATIO_LIMIT
    )
    measured = {
        "p95_stretch": round(p95_stretch, 3),
        "flipped_uv_ratio": round(mixed_flip_ratio, 4),
        "zero_area_uv_ratio": round(zero_uv_ratio, 4),
        "native_uv": native_uv,
    }
    if canonical_hash is not None:
        measured["canonical_hash"] = canonical_hash
    res = {
        "name": f"auto_qa:uv_quality:{name}",
        "passed": not failed,
        "severity": "warn" if failed else "ok",
        "measured": measured,
        "target": f"p95_stretch<={UV_STRETCH_P95_LIMIT}, flipped<={UV_FLIPPED_RATIO_LIMIT}",
        "tolerance": UV_STRETCH_P95_LIMIT,
    }
    if failed:
        res["fix_hint"] = f"Re-unwrap or relax stretched/flipped UVs on '{name}'."
    return res


def check_clipping_pair(name_a, verts_a, tris_a, name_b, verts_b, tris_b, *, bvh_a=None, bvh_b=None):
    """Detect deep interpenetration/clipping between two meshes using NativeBvh4, NativeBvh, or NumPy."""
    if len(verts_a) < 3 or len(verts_b) < 3 or len(tris_a) == 0 or len(tris_b) == 0:
        return None
    a_min, a_max = verts_a.min(axis=0), verts_a.max(axis=0)
    b_min, b_max = verts_b.min(axis=0), verts_b.max(axis=0)
    overlap = np.minimum(a_max, b_max) - np.maximum(a_min, b_min)
    if np.any(overlap <= CLIPPING_PENETRATION_MIN):
        return None

    try:
        from .deformable_bvh_bridge import bvh4_native_available, try_create_native_bvh4
        if bvh4_native_available():
            own_a = bvh_a is None
            own_b = bvh_b is None
            ha = bvh_a if not own_a else try_create_native_bvh4(verts_a, tris_a)
            hb = bvh_b if not own_b else try_create_native_bvh4(verts_b, tris_b)
            if ha is not None and hb is not None:
                try:
                    clr = ha.clearance(hb)
                finally:
                    if own_a:
                        ha.close()
                    if own_b:
                        hb.close()
                if not clr.get("intersecting"):
                    return None
                depth_m = float(clr.get("penetration_m") or 0.0)
                crossings = int(clr.get("crossing_pairs") or 0)
                contained = clr.get("contained")
                if depth_m <= CLIPPING_PENETRATION_MIN and contained is None:
                    if depth_m > 0.0 or crossings == 0:
                        return None
                return {
                    "name": f"auto_qa:clipping:{name_a}:{name_b}",
                    "passed": False,
                    "severity": "warn",
                    "measured": {
                        "state": clr.get("state", "INTERSECTING"),
                        "crossing_pairs": crossings,
                        "contained": contained,
                        "max_depth_m": round(depth_m, 4),
                        "native_bvh": True,
                        "native_bvh4": True,
                    },
                    "target": f"penetration<={CLIPPING_PENETRATION_MIN}m",
                    "tolerance": CLIPPING_PENETRATION_MIN,
                    "fix_hint": f"Resolve {round(depth_m * 100.0, 1)} cm clipping between '{name_a}' and '{name_b}'.",
                }
            if own_a and ha is not None:
                ha.close()
            if own_b and hb is not None:
                hb.close()
    except Exception:
        pass

    pen_count = 0
    max_depth = 0.0
    used_native = False
    try:
        from .deformable_bvh_bridge import try_create_native_bvh
        bvh_b_old = try_create_native_bvh(verts_b, tris_b)
        if bvh_b_old is not None:
            try:
                in_b = np.all((verts_a >= b_min) & (verts_a <= b_max), axis=1)
                pts = verts_a[in_b]
                if len(pts) > 2048:
                    pts = pts[::max(1, len(pts) // 2048)][:2048]
                if len(pts) > 0:
                    q = bvh_b_old.query(pts, max_radius=0.0)
                    if q is not None:
                        sdist = q[2]
                        deep = sdist < -CLIPPING_PENETRATION_MIN
                        pen_count = int(np.sum(deep))
                        max_depth = float(-np.min(sdist[deep])) if pen_count > 0 else 0.0
                        used_native = True
            finally:
                bvh_b_old.close()
    except Exception:
        used_native = False

    if not used_native:
        ctrs_a = (verts_a[tris_a[:, 0]] + verts_a[tris_a[:, 1]] + verts_a[tris_a[:, 2]]) / 3.0
        cand_a = np.vstack([verts_a, ctrs_a])
        in_b = np.all((cand_a >= b_min - 1e-4) & (cand_a <= b_max + 1e-4), axis=1)
        pts = cand_a[in_b]
        if len(pts) > 512:
            pts = pts[::max(1, len(pts) // 512)][:512]
        if len(pts) > 0:
            nrms_b, _, vb0, vb1, vb2 = _triangle_normals_areas(verts_b, tris_b)
            ctrs_b = (vb0 + vb1 + vb2) / 3.0
            if len(ctrs_b) > 1024:
                sel = np.linspace(0, len(ctrs_b) - 1, 1024, dtype=np.int32)
                ctrs_b, nrms_b = ctrs_b[sel], nrms_b[sel]
            diff = pts[:, None, :] - ctrs_b[None, :, :]
            d2 = np.sum(diff * diff, axis=-1)
            nearest = np.argmin(d2, axis=1)
            sel_diff = diff[np.arange(len(pts)), nearest]
            signed = np.einsum("ij,ij->i", sel_diff, nrms_b[nearest])
            deep = signed < -CLIPPING_PENETRATION_MIN
            pen_count = int(np.sum(deep))
            max_depth = float(-np.min(signed[deep])) if pen_count > 0 else 0.0

    if pen_count == 0:
        return None
    return {
        "name": f"auto_qa:clipping:{name_a}:{name_b}",
        "passed": False,
        "severity": "warn",
        "measured": {"penetrating_verts": pen_count, "max_depth_m": round(max_depth, 4), "native_bvh": used_native},
        "target": f"penetration<={CLIPPING_PENETRATION_MIN}m",
        "tolerance": CLIPPING_PENETRATION_MIN,
        "fix_hint": f"Resolve {round(max_depth * 100.0, 1)} cm clipping between '{name_a}' and '{name_b}'.",
    }


def rasterize_orthographic_views(verts, tris, *, resolution=SILHOUETTE_RES, bounds=None):
    """Zero-VRAM 3-view (front, right, top) orthographic silhouette rasterizer (C++ or NumPy)."""
    if len(verts) == 0 or len(tris) == 0:
        return {}
    bmin, bmax = (verts.min(axis=0), verts.max(axis=0)) if bounds is None else bounds
    ctr = 0.5 * (bmin + bmax)
    span = float(max(1e-5, np.max(bmax - bmin))) * 1.15
    half = 0.5 * span
    res = int(resolution)

    try:
        import _bpy
        red = getattr(_bpy, "_angelo_reduce", None)
        if red is not None and hasattr(red, "rasterize"):
            views_spec = [
                ((0.0, -1.0, 0.0), (0.0, 0.0, 1.0)),
                ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
                ((0.0, 0.0, 1.0), (0.0, 1.0, 0.0)),
            ]
            norm_v = np.ascontiguousarray((verts - ctr) / half, dtype=np.float32)
            raw_masks = red.rasterize(norm_v, np.ascontiguousarray(tris, dtype=np.int32), views_spec, res)
            if isinstance(raw_masks, (list, tuple)) and len(raw_masks) == 3:
                return {
                    "front": np.asarray(raw_masks[0], dtype=bool),
                    "right": np.asarray(raw_masks[1], dtype=bool),
                    "top": np.asarray(raw_masks[2], dtype=bool),
                    "bounds": (bmin.copy(), bmax.copy()),
                }
    except Exception:
        pass

    norm_v = (verts - ctr) / half
    v0, v1, v2 = norm_v[tris[:, 0]], norm_v[tris[:, 1]], norm_v[tris[:, 2]]
    pts = np.vstack([norm_v, (v0 + v1 + v2) / 3.0, 0.5 * (v0 + v1), 0.5 * (v1 + v2), 0.5 * (v2 + v0)])

    def _proj(ax_u, ax_v):
        u = np.clip(((pts[:, ax_u] + 1.0) * 0.5 * (res - 1)).astype(np.int32), 0, res - 1)
        v = np.clip(((pts[:, ax_v] + 1.0) * 0.5 * (res - 1)).astype(np.int32), 0, res - 1)
        m = np.zeros((res, res), dtype=bool)
        m[v, u] = True
        return m

    return {"front": _proj(0, 2), "right": _proj(1, 2), "top": _proj(0, 1), "bounds": (bmin.copy(), bmax.copy())}


def check_silhouette_drift(name, before_views, verts, tris):
    """Compare pre/post 3-view silhouettes using view_outline.compare (IoU & contour drift)."""
    if not before_views or "bounds" not in before_views:
        return None
    after_views = rasterize_orthographic_views(verts, tris, bounds=before_views["bounds"])
    if not after_views:
        return None
    ious = {}
    for vk in ("front", "right", "top"):
        mb = before_views.get(vk)
        ma = after_views.get(vk)
        if mb is None or ma is None:
            continue
        inter = int(np.sum(mb & ma))
        union = int(np.sum(mb | ma))
        iou = float(inter / union) if union > 0 else 1.0
        try:
            cmp_res = view_outline.compare(ma, mb)
            if isinstance(cmp_res, dict) and isinstance(cmp_res.get("iou"), (int, float)):
                iou = float(cmp_res["iou"])
        except Exception:
            pass
        ious[vk] = round(iou, 4)

    if not ious:
        return None
    min_iou = min(ious.values())
    failed = min_iou < SILHOUETTE_IOU_MIN
    res = {
        "name": f"auto_qa:silhouette_drift:{name}", "passed": not failed,
        "severity": "warn" if failed else "ok",
        "measured": {"min_iou": round(min_iou, 4), "views_iou": ious},
        "target": f"iou>={SILHOUETTE_IOU_MIN}", "tolerance": round(1.0 - SILHOUETTE_IOU_MIN, 3),
    }
    if failed:
        res["fix_hint"] = f"Silhouette drifted on '{name}' (min IoU={min_iou:.2f}); preserve form or adjust operation."
    return res
