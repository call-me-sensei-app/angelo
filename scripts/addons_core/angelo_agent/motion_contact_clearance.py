# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pose Connector join compatibility, destination-body garment/prop clearance screening, and continuous sim joins."""

import math
import numpy as np


def _precompute_angle_weighted_pseudo_normals(v, t):
    """Compute Baerentzen-Aanaes angle-weighted face, edge, and vertex pseudo-normals for exact signed distance."""
    a, b, c = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
    ab, ac, bc = b - a, c - a, c - b
    fn = np.cross(ab, ac)
    fn_len = np.linalg.norm(fn, axis=1, keepdims=True)
    fn_unit = np.where(fn_len > 1e-12, fn / np.maximum(fn_len, 1e-12), 0.0)

    def _unit(vec):
        ln = np.linalg.norm(vec, axis=1, keepdims=True)
        return np.where(ln > 1e-12, vec / np.maximum(ln, 1e-12), 0.0)

    u_ab, u_ac, u_bc = _unit(ab), _unit(ac), _unit(bc)
    ang_a = np.arccos(np.clip(np.einsum("ij,ij->i", u_ab, u_ac), -1.0, 1.0))
    ang_b = np.arccos(np.clip(np.einsum("ij,ij->i", -u_ab, u_bc), -1.0, 1.0))
    ang_c = np.arccos(np.clip(np.einsum("ij,ij->i", -u_ac, -u_bc), -1.0, 1.0))
    vn = np.zeros_like(v)
    np.add.at(vn, t[:, 0], fn_unit * ang_a[:, None])
    np.add.at(vn, t[:, 1], fn_unit * ang_b[:, None])
    np.add.at(vn, t[:, 2], fn_unit * ang_c[:, None])
    vn_len = np.linalg.norm(vn, axis=1, keepdims=True)
    vn_unit = np.where(vn_len > 1e-12, vn / np.maximum(vn_len, 1e-12), 0.0)

    en = {}
    for ti in range(len(t)):
        i0, i1, i2 = int(t[ti, 0]), int(t[ti, 1]), int(t[ti, 2])
        n_ti = fn_unit[ti]
        for p, q in ((i0, i1), (i1, i2), (i2, i0)):
            key = (p, q) if p < q else (q, p)
            en[key] = en[key] + n_ti if key in en else n_ti.copy()
    for key, vec in en.items():
        ln = float(np.linalg.norm(vec))
        if ln > 1e-12:
            en[key] = vec / ln
    return fn_unit, vn_unit, en


def _point_to_tris_signed_numpy(points, verts, tris, *, _cache=None):
    """Exact pure-NumPy closest-point & angle-weighted pseudo-normal signed distance fallback (no Blender/C++)."""
    pts = np.asarray(points, dtype=np.float64)
    v = np.asarray(verts, dtype=np.float64)
    t = np.asarray(tris, dtype=np.int32)
    n_pts = len(pts)
    if n_pts == 0 or len(t) == 0:
        return (
            np.zeros((n_pts, 3), dtype=np.float64),
            np.zeros((n_pts, 3), dtype=np.float64),
            np.full(n_pts, float("inf"), dtype=np.float64),
            np.full(n_pts, -1, dtype=np.int32),
        )
    a, b, c = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
    ab, ac = b - a, c - a
    if _cache is not None:
        fn_unit, vn_unit, en_map = _cache
    else:
        fn_unit, vn_unit, en_map = _precompute_angle_weighted_pseudo_normals(v, t)

    nearest = np.zeros((n_pts, 3), dtype=np.float64)
    normals = np.zeros((n_pts, 3), dtype=np.float64)
    signed = np.zeros(n_pts, dtype=np.float64)
    tri_idx = np.full(n_pts, -1, dtype=np.int32)

    for i, p in enumerate(pts):
        ap = p[None, :] - a
        d1 = np.einsum("ij,ij->i", ab, ap)
        d2 = np.einsum("ij,ij->i", ac, ap)
        bp = p[None, :] - b
        d3 = np.einsum("ij,ij->i", ab, bp)
        d4 = np.einsum("ij,ij->i", ac, bp)
        cp = p[None, :] - c
        d5 = np.einsum("ij,ij->i", ab, cp)
        d6 = np.einsum("ij,ij->i", ac, cp)

        vc = d1 * d4 - d3 * d2
        vb = d5 * d2 - d1 * d6
        va = d3 * d6 - d5 * d4

        cand = np.empty_like(a)
        # Region codes: 0=face, 1=vA, 2=vB, 3=vC, 4=eAB, 5=eAC, 6=eBC
        reg = np.zeros(len(t), dtype=np.int8)
        denom = np.maximum(va + vb + vc, 1e-15)
        cand[:] = a + ab * (vb / denom)[:, None] + ac * (vc / denom)[:, None]

        m_a = (d1 <= 0.0) & (d2 <= 0.0)
        cand[m_a], reg[m_a] = a[m_a], 1
        m_b = (d3 >= 0.0) & (d4 <= d3)
        cand[m_b], reg[m_b] = b[m_b], 2
        m_ab = (vc <= 0.0) & (d1 >= 0.0) & (d3 <= 0.0)
        t_ab = d1[m_ab] / np.maximum(d1[m_ab] - d3[m_ab], 1e-15)
        cand[m_ab], reg[m_ab] = a[m_ab] + ab[m_ab] * t_ab[:, None], 4
        m_c = (d6 >= 0.0) & (d5 <= d6)
        cand[m_c], reg[m_c] = c[m_c], 3
        m_ac = (vb <= 0.0) & (d2 >= 0.0) & (d6 <= 0.0)
        t_ac = d2[m_ac] / np.maximum(d2[m_ac] - d6[m_ac], 1e-15)
        cand[m_ac], reg[m_ac] = a[m_ac] + ac[m_ac] * t_ac[:, None], 5
        m_bc = (va <= 0.0) & ((d4 - d3) >= 0.0) & ((d5 - d6) >= 0.0)
        num = d4[m_bc] - d3[m_bc]
        den = np.maximum(num + (d5[m_bc] - d6[m_bc]), 1e-15)
        cand[m_bc], reg[m_bc] = b[m_bc] + (c[m_bc] - b[m_bc]) * (num / den)[:, None], 6

        diff = p[None, :] - cand
        d2_all = np.einsum("ij,ij->i", diff, diff)
        best = int(np.argmin(d2_all))
        dist_val = math.sqrt(float(d2_all[best]))
        i0, i1, i2 = int(t[best, 0]), int(t[best, 1]), int(t[best, 2])
        r = int(reg[best])
        if r == 1:
            n_vec = vn_unit[i0]
        elif r == 2:
            n_vec = vn_unit[i1]
        elif r == 3:
            n_vec = vn_unit[i2]
        elif r == 4:
            n_vec = en_map.get((i0, i1) if i0 < i1 else (i1, i0), fn_unit[best])
        elif r == 5:
            n_vec = en_map.get((i0, i2) if i0 < i2 else (i2, i0), fn_unit[best])
        elif r == 6:
            n_vec = en_map.get((i1, i2) if i1 < i2 else (i2, i1), fn_unit[best])
        else:
            n_vec = fn_unit[best]
        sgn = -dist_val if float(np.dot(diff[best], n_vec)) < 0.0 else dist_val
        nearest[i], normals[i], signed[i], tri_idx[i] = cand[best], n_vec, sgn, best
    return nearest, normals, signed, tri_idx


def _make_collider_querier(collider_verts, collider_tris):
    """Build a reusable SDF querier (C++ NativeBvh when available, else cached angle-weighted NumPy)."""
    v_col = np.asarray(collider_verts, dtype=np.float64)
    t_col = np.asarray(collider_tris, dtype=np.int32)
    bvh = None
    try:
        from .deformable_bvh_bridge import try_create_native_bvh
        bvh = try_create_native_bvh(v_col, t_col)
    except Exception:  # noqa: BLE001
        bvh = None
    if bvh is not None:
        def _query_native(points):
            return bvh.query(np.asarray(points, dtype=np.float32), need_tri_idx=True)
        return _query_native, bvh.close
    cache = _precompute_angle_weighted_pseudo_normals(v_col, t_col) if len(t_col) else None
    return (lambda pts: _point_to_tris_signed_numpy(pts, v_col, t_col, _cache=cache)), (lambda: None)


def _query_collider_sdf(points, collider_verts, collider_tris):
    """One-shot signed distance query using C++ NativeBvh when available, else NumPy."""
    q_fn, close_fn = _make_collider_querier(collider_verts, collider_tris)
    try:
        return q_fn(points)
    finally:
        close_fn()


def validate_slot_joins(items, *, transitions=None, pose_tol=1e-4):
    """Inspect Pose Connector slot transitions for support mismatches, missing props, and cloth/hair discontinuities."""
    from .motion_combo_timeline import _item_incoming_pose, _item_outgoing_pose, _poses_close
    ordered = sorted((dict(it) for it in (items or ())), key=lambda it: (int(it["start"]), int(it["end"])))
    trans_map = transitions if isinstance(transitions, dict) else {}
    issues = []
    warnings = []
    anchors = []
    for idx, item in enumerate(ordered):
        sup = item.get("support") or {}
        if sup.get("anchors"):
            anchors.append({"slot_id": item.get("id"), "frame": int(item["start"]), "anchors": list(sup["anchors"])})
        for sock, pinfo in (item.get("prop_occupancy") or {}).items():
            if pinfo.get("required") and (not pinfo.get("occupied") or not pinfo.get("prop_id")):
                issues.append({
                    "code": "MISSING_REQUIRED_PROP",
                    "slot_index": idx,
                    "slot_id": item.get("id"),
                    "socket": sock,
                    "detail": f"Required prop on {sock!r} is missing or unoccupied",
                    "fix": f"Attach the required prop to socket {sock!r} before running this clip",
                })
        if idx == 0:
            continue
        prev = ordered[idx - 1]
        has_transition = (idx - 1) in trans_map or str(idx - 1) in trans_map
        prev_fps, cur_fps = prev.get("fps"), item.get("fps")
        if prev_fps is not None and cur_fps is not None and abs(float(prev_fps) - float(cur_fps)) > 1e-6:
            issues.append({
                "code": "FPS_MISMATCH",
                "join_index": idx - 1,
                "left_id": prev.get("id"),
                "right_id": item.get("id"),
                "detail": f"Sample rate mismatch ({prev_fps} vs {cur_fps} fps)",
                "fix": "Resample clips to a common scene FPS before joining",
            })
        prev_sup = prev.get("support")
        cur_sup = item.get("support")
        if prev_sup and cur_sup:
            if prev_sup.get("mode") != cur_sup.get("mode") and not has_transition:
                issues.append({
                    "code": "SUPPORT_MISMATCH",
                    "join_index": idx - 1,
                    "left_id": prev.get("id"),
                    "right_id": item.get("id"),
                    "from_support": prev_sup.get("mode"),
                    "to_support": cur_sup.get("mode"),
                    "detail": f"Support change {prev_sup.get('mode')} -> {cur_sup.get('mode')} needs an explicit transition",
                    "fix": "Insert a transition gap or sit/stand bridge between differing support states",
                })
            elif (prev_sup.get("plane_z") is not None and cur_sup.get("plane_z") is not None and
                  abs(float(prev_sup["plane_z"]) - float(cur_sup["plane_z"])) > 1e-3 and not has_transition):
                issues.append({
                    "code": "SUPPORT_PLANE_MISMATCH",
                    "join_index": idx - 1,
                    "left_id": prev.get("id"),
                    "right_id": item.get("id"),
                    "detail": f"Support height differs ({prev_sup['plane_z']} vs {cur_sup['plane_z']})",
                    "fix": "Align support plane heights or insert a step-up/step-down transition",
                })
        # Detect shared-body-pose false confidence when cloth/hair states diverge across clips.
        prev_ch = prev.get("cloth_hair_state") or {}
        cur_ch = item.get("cloth_hair_state") or {}
        if prev_ch and cur_ch:
            if (prev_ch.get("checkpoint_hash") and cur_ch.get("checkpoint_hash") and
                    prev_ch["checkpoint_hash"] != cur_ch["checkpoint_hash"]):
                mode = item.get("transition_mode", "AUDITION_CUT")
                target_list = issues if mode == "CONTINUOUS_PERFORMANCE" else warnings
                target_list.append({
                    "code": "CLOTH_HAIR_STATE_DISCONTINUITY",
                    "join_index": idx - 1,
                    "left_id": prev.get("id"),
                    "right_id": item.get("id"),
                    "transition_mode": mode,
                    "detail": "Shared skeletal stance does not imply matching cloth/hair state; re-simulate through join",
                    "fix": "Carry cloth/hair positions & velocities through the join in CONTINUOUS_PERFORMANCE mode",
                })
        shared_boundary = (
            int(item["start"]) == int(prev["end"])
            or (bool(prev.get("shared_terminal")) and int(item["start"]) == int(prev["end"]) + 1)
        )
        if shared_boundary:
            if not _poses_close(_item_outgoing_pose(prev), _item_incoming_pose(item), tol=pose_tol):
                issues.append({
                    "code": "SHARED_BOUNDARY_POSE_MISMATCH",
                    "join_index": idx - 1,
                    "left_id": prev.get("id"),
                    "right_id": item.get("id"),
                    "detail": "Shared boundary frame has differing outgoing and incoming poses",
                    "fix": "Match boundary pose channels or insert a transition gap between clips",
                })
    return {
        "ok": not issues,
        "issue_count": len(issues),
        "issues": issues,
        "warnings": warnings,
        "anchors": anchors,
        "slot_count": len(ordered),
    }


def screen_body_garment_clearance(body_frames, collider_verts, collider_tris, *,
                                  clearance_mm=4.0, side_labels=None, region_labels=None,
                                  collider_frames=None):
    """Screen animated body points against a garment/prop mesh (static or per-frame) before a cloth bake.

    ``body_frames``: iterable or sequence of ``[N, 3]`` world positions (meters), one per frame.
    ``collider_frames``: optional iterable of ``(verts, tris)`` per frame when the collider itself moves.
    Returns clearance stats, worst frame/vertex/side/region, and 3D warning segments for viewport overlay.
    """
    clearance_m = float(clearance_mm) * 0.001
    worst_signed = float("inf")
    worst_info = None
    failing_frames = []
    warning_segments = []
    side_worst = {"L": float("inf"), "R": float("inf")}
    side_masks = None
    if side_labels is not None:
        side_masks = {s: np.asarray([lbl == s for lbl in side_labels], dtype=bool) for s in ("L", "R")}

    static_q, static_close = (None, lambda: None)
    if collider_frames is None:
        static_q, static_close = _make_collider_querier(collider_verts, collider_tris)

    frames_checked = 0
    col_iter = iter(collider_frames) if collider_frames is not None else None
    try:
        for f_idx, pts_raw in enumerate(body_frames):
            frames_checked += 1
            pts = np.asarray(pts_raw, dtype=np.float64)
            col_pair = next(col_iter) if col_iter is not None else None
            if pts.ndim != 2 or pts.shape[1] != 3 or not len(pts):
                continue
            if col_pair is not None:
                nearest, normals, signed, _tri = _query_collider_sdf(pts, col_pair[0], col_pair[1])
            else:
                nearest, normals, signed, _tri = static_q(pts)
            idx_min = int(np.argmin(signed))
            min_s = float(signed[idx_min])
            if side_masks is not None:
                for side, mask in side_masks.items():
                    if len(mask) == len(signed) and np.any(mask):
                        side_worst[side] = min(side_worst[side], float(np.min(signed[mask])))
            if min_s < worst_signed:
                worst_signed = min_s
                worst_info = {
                    "frame": int(f_idx),
                    "vertex_index": idx_min,
                    "signed_mm": round(min_s * 1000.0, 3),
                    "deficit_mm": round(max(0.0, clearance_m - min_s) * 1000.0, 3),
                    "side": side_labels[idx_min] if side_labels is not None and idx_min < len(side_labels) else None,
                    "region": region_labels[idx_min] if region_labels is not None and idx_min < len(region_labels) else None,
                    "body_point": tuple(float(c) for c in pts[idx_min]),
                    "collider_point": tuple(float(c) for c in nearest[idx_min]),
                    "normal": tuple(float(c) for c in normals[idx_min]),
                }
            viol = np.flatnonzero(signed < clearance_m)
            if len(viol):
                failing_frames.append(int(f_idx))
                k = int(viol[int(np.argmin(signed[viol]))])
                warning_segments.append((
                    tuple(float(c) for c in pts[k]),
                    tuple(float(c) for c in nearest[k]),
                ))
    finally:
        static_close()
    return {
        "ok": len(failing_frames) == 0,
        "issue_count": len(failing_frames),
        "clearance_mm": float(clearance_mm),
        "frames_checked": frames_checked,
        "failing_frames": failing_frames,
        "worst": worst_info,
        "side_min_signed_mm": {
            k: None if not math.isfinite(v) else round(v * 1000.0, 3) for k, v in side_worst.items()
        },
        "warning_segments": warning_segments,
        "fix": (
            f"Increase clearance or apply bilateral shoulder abduction on {len(failing_frames)} failing frame(s)"
            if failing_frames else None
        ),
    }


def solve_bilateral_shoulder_clearance(left_signed_mm, right_signed_mm, *, target_clearance_mm=4.0,
                                       max_abduction_deg=25.0, mm_per_deg=3.5):
    """Compute minimal independent L/R shoulder abduction correction leaving clear sides untouched."""
    out = {}
    for side, s_mm in (("L", left_signed_mm), ("R", right_signed_mm)):
        if s_mm is None or float(s_mm) >= float(target_clearance_mm):
            out[side] = {"needed": False, "deficit_mm": 0.0, "abduction_delta_deg": 0.0}
        else:
            deficit = float(target_clearance_mm) - float(s_mm)
            deg = min(float(max_abduction_deg), deficit / max(float(mm_per_deg), 1e-6))
            out[side] = {
                "needed": True,
                "deficit_mm": round(deficit, 3),
                "abduction_delta_deg": round(deg, 3),
                "clamped": (deficit / max(float(mm_per_deg), 1e-6)) > float(max_abduction_deg),
            }
    return out


def run_continuous_join_sim(step_fn, frames, *, init_pos, init_vel=None, mode="CONTINUOUS_PERFORMANCE",
                            join_frames=(), keep_history=True, on_frame=None):
    """Execute a secondary-motion solver across clip joins, distinguishing AUDITION_CUT vs CONTINUOUS_PERFORMANCE.

    ``step_fn(frame_index, pos, vel, body_state) -> (next_pos, next_vel, meta)`` advances one frame.
    In ``CONTINUOUS_PERFORMANCE`` mode, ``pos`` and ``vel`` carry seamlessly through every join frame (no reset,
    no fold interpolation). In ``AUDITION_CUT`` mode, velocity is zeroed and ``pos`` resets to ``init_pos`` at
    each join boundary so clips audition independently. Set ``keep_history=False`` + ``on_frame`` to stream
    long takes without retaining every frame in RAM.
    """
    if mode not in ("AUDITION_CUT", "CONTINUOUS_PERFORMANCE"):
        raise ValueError(f"Unknown transition mode: {mode!r}")
    rest_pos = np.asarray(init_pos, dtype=np.float32)
    pos = rest_pos.copy()
    vel = np.zeros_like(pos) if init_vel is None else np.asarray(init_vel, dtype=np.float32).copy()
    joins = set(int(j) for j in join_frames)
    history = []
    join_metrics = []
    frames_run = 0
    for idx, body_state in enumerate(frames):
        frames_run += 1
        if idx in joins:
            if mode == "AUDITION_CUT":
                pos = rest_pos.copy()
                vel = np.zeros_like(pos)
            join_metrics.append({
                "frame": idx,
                "mode": mode,
                "carried_velocity_rms": float(np.sqrt(np.mean(np.sum(vel * vel, axis=-1)))),
                "max_displacement_from_rest_mm": float(
                    np.max(np.linalg.norm(pos - rest_pos, axis=-1)) * 1000.0
                ),
            })
        pos, vel, meta = step_fn(idx, pos, vel, body_state)
        pos = np.asarray(pos, dtype=np.float32)
        vel = np.asarray(vel, dtype=np.float32)
        if on_frame is not None:
            on_frame(idx, pos, vel, meta or {})
        if keep_history:
            history.append({"frame": idx, "pos": pos.copy(), "vel": vel.copy(), "meta": meta or {}})
    return {
        "mode": mode,
        "frames": frames_run,
        "join_metrics": join_metrics,
        "final_pos": pos,
        "final_vel": vel,
        "history": history,
    }
