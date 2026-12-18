# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Playback-range cloth U/V extension scans and open-path / free-opening motion audits (sensei_check v0.4/v0.5).

Pure NumPy for geometry/math audits; lazy bpy inside Blender scene playback scanners.
"""

import math
import numpy as np


def audit_stitched_path_bend(verts_frames, ordered_vert_indices):
    """Track interior polyline bend angle (degrees) along an open stitched path across animation frames.

    ``verts_frames``: iterable of ``[N, 3]`` vertex positions (meters) per frame.
    ``ordered_vert_indices``: ordered sequence of >= 3 vertex indices along the seam/path.
    """
    idx = np.asarray(ordered_vert_indices, dtype=np.int32).ravel()
    if len(idx) < 3:
        raise ValueError("Stitched path bend audit requires at least 3 ordered vertices")
    max_bend = 0.0
    worst_frame = 0
    worst_vertex = int(idx[1])
    per_frame_max = []
    sum_mean = 0.0
    for f_i, vf in enumerate(verts_frames):
        pts = np.asarray(vf, dtype=np.float64)[idx]
        d0 = pts[1:-1] - pts[:-2]
        d1 = pts[2:] - pts[1:-1]
        l0 = np.linalg.norm(d0, axis=1)
        l1 = np.linalg.norm(d1, axis=1)
        denom = np.maximum(l0 * l1, 1e-12)
        cos_a = np.clip(np.einsum("ij,ij->i", d0, d1) / denom, -1.0, 1.0)
        angles_deg = np.degrees(np.arccos(cos_a))
        local_i = int(np.argmax(angles_deg))
        f_max = float(angles_deg[local_i])
        per_frame_max.append(round(f_max, 3))
        sum_mean += float(np.mean(angles_deg))
        if f_max > max_bend:
            max_bend = f_max
            worst_frame = int(f_i)
            worst_vertex = int(idx[local_i + 1])
    n_f = len(per_frame_max)
    return {
        "frames": n_f,
        "path_vertices": int(len(idx)),
        "max_bend_deg": round(max_bend, 3),
        "mean_bend_deg": round(sum_mean / max(1, n_f), 3),
        "worst_frame": worst_frame,
        "worst_vertex": worst_vertex,
        "per_frame_max_deg": per_frame_max,
    }


def audit_free_opening(verts_frames, loop_vert_indices, *, min_opening_mm=None):
    """Measure closed free-opening/cuff perimeter (mm), min/max cross-section area (cm^2), and opposing-lip gap (mm)."""
    idx = np.asarray(loop_vert_indices, dtype=np.int32).ravel()
    k = len(idx)
    if k < 4:
        raise ValueError("Free-opening audit requires a closed loop of at least 4 ordered vertices")
    half = k // 2
    perims_mm = []
    areas_cm2 = []
    opp_rms_mm = []
    opp_max_mm = []
    opp_min_mm = []

    for vf in verts_frames:
        pts = np.asarray(vf, dtype=np.float64)[idx]
        nxt = np.roll(pts, -1, axis=0)
        perim = float(np.sum(np.linalg.norm(nxt - pts, axis=1))) * 1000.0
        perims_mm.append(perim)
        ctr = np.mean(pts, axis=0)
        rel = pts - ctr
        # Project onto best-fit opening plane (smallest singular vector of centered loop).
        _, _, vt = np.linalg.svd(rel, full_matrices=False)
        u2 = rel @ vt[:2].T
        u2_next = np.roll(u2, -1, axis=0)
        area_m2 = 0.5 * abs(float(np.sum(u2[:, 0] * u2_next[:, 1] - u2[:, 1] * u2_next[:, 0])))
        areas_cm2.append(area_m2 * 1e4)
        # Opposing-lip gaps between vertices i and i + k//2 around the loop.
        opp_d = np.linalg.norm(pts[:half] - pts[half:half + half], axis=1) * 1000.0
        opp_rms_mm.append(float(np.sqrt(np.mean(opp_d * opp_d))))
        opp_max_mm.append(float(np.max(opp_d)))
        opp_min_mm.append(float(np.min(opp_d)))

    n_f = len(perims_mm)
    if n_f == 0:
        return {"ok": True, "frames": 0}
    min_gap = float(min(opp_min_mm))
    ok = True if min_opening_mm is None else (min_gap >= float(min_opening_mm))
    return {
        "ok": ok,
        "frames": n_f,
        "loop_vertices": k,
        "perimeter_mm_min": round(min(perims_mm), 3),
        "perimeter_mm_max": round(max(perims_mm), 3),
        "area_cm2_min": round(min(areas_cm2), 3),
        "area_cm2_max": round(max(areas_cm2), 3),
        "opposing_lip_rms_mm": round(sum(opp_rms_mm) / n_f, 3),
        "opposing_lip_max_mm": round(max(opp_max_mm), 3),
        "opposing_lip_min_mm": round(min_gap, 3),
        "worst_collapse_frame": int(np.argmin(areas_cm2)),
    }


def measure_before_after_hem_return(rest_verts, post_verts, hem_vert_indices, *, max_drift_mm=15.0):
    """Compare hem vertex positions before vs after a gesture to catch permanent snagging or unrecovered lift."""
    idx = np.asarray(hem_vert_indices, dtype=np.int32).ravel()
    if len(idx) == 0:
        return {"ok": True, "hem_verts": 0, "rms_drift_mm": 0.0, "max_drift_mm": 0.0, "max_z_lift_mm": 0.0}
    r = np.asarray(rest_verts, dtype=np.float64)[idx]
    p = np.asarray(post_verts, dtype=np.float64)[idx]
    diff = (p - r) * 1000.0
    dists = np.linalg.norm(diff, axis=1)
    rms = float(np.sqrt(np.mean(dists * dists)))
    worst_i = int(np.argmax(dists))
    max_d = float(dists[worst_i])
    max_z = float(np.max(diff[:, 2]))
    return {
        "ok": max_d <= float(max_drift_mm),
        "hem_verts": int(len(idx)),
        "rms_drift_mm": round(rms, 3),
        "max_drift_mm": round(max_d, 3),
        "max_z_lift_mm": round(max_z, 3),
        "worst_vertex": int(idx[worst_i]),
        "limit_mm": float(max_drift_mm),
    }


def summarize_extension_frames(axial_frames, face_areas_cm2, *, threshold=0.05, frame_numbers=None):
    """Aggregate per-frame ``[T, 2]`` U/V axial strains into peak/frame/face, excursion runs, area, & persistence."""
    frames = list(axial_frames)
    if not frames:
        return {"frames": 0, "ok": True, "peak_u_pct": 0.0, "peak_v_pct": 0.0, "excursion_runs": []}
    n_t = len(frames[0])
    areas = np.asarray(face_areas_cm2, dtype=np.float64).ravel()
    if len(areas) != n_t:
        areas = np.ones(n_t, dtype=np.float64)
    f_nums = list(frame_numbers) if frame_numbers is not None else list(range(len(frames)))
    thr = float(threshold)
    peak_u = peak_v = -1e9
    peak_u_info = peak_v_info = None
    persist_counts = np.zeros(n_t, dtype=np.int32)
    max_simul_area = 0.0
    max_simul_frame = f_nums[0]
    excursion_runs = []
    cur_run = None

    for fi, ax in enumerate(frames):
        fnum = int(f_nums[fi])
        a = np.asarray(ax, dtype=np.float64)
        u_i = int(np.argmax(a[:, 0]))
        v_i = int(np.argmax(a[:, 1]))
        if float(a[u_i, 0]) > peak_u:
            peak_u = float(a[u_i, 0])
            peak_u_info = {"frame": fnum, "triangle": u_i, "pct": round(peak_u * 100.0, 3)}
        if float(a[v_i, 1]) > peak_v:
            peak_v = float(a[v_i, 1])
            peak_v_info = {"frame": fnum, "triangle": v_i, "pct": round(peak_v * 100.0, 3)}
        exc = (a[:, 0] > thr) | (a[:, 1] > thr)
        n_exc = int(np.count_nonzero(exc))
        if n_exc > 0:
            persist_counts[exc] += 1
            area_now = float(np.sum(areas[exc]))
            if area_now > max_simul_area:
                max_simul_area, max_simul_frame = area_now, fnum
            if cur_run is None:
                cur_run = {"start_frame": fnum, "end_frame": fnum, "frames": 1, "peak_area_cm2": round(area_now, 3)}
            else:
                cur_run["end_frame"] = fnum
                cur_run["frames"] += 1
                cur_run["peak_area_cm2"] = round(max(cur_run["peak_area_cm2"], area_now), 3)
        elif cur_run is not None:
            excursion_runs.append(cur_run)
            cur_run = None
    if cur_run is not None:
        excursion_runs.append(cur_run)

    pers_i = int(np.argmax(persist_counts))
    pers_frames = int(persist_counts[pers_i])
    return {
        "ok": len(excursion_runs) == 0,
        "frames": len(frames),
        "threshold_pct": round(thr * 100.0, 3),
        "peak_u": peak_u_info,
        "peak_v": peak_v_info,
        "excursion_runs": excursion_runs,
        "max_simultaneous_area_cm2": round(max_simul_area, 3),
        "max_simultaneous_frame": int(max_simul_frame),
        "persistent_triangle": {"triangle": pers_i, "frames": pers_frames} if pers_frames > 0 else None,
    }


def audit_playback_extension_range(obj, *, frame_start=None, frame_end=None, paper_uv_name="Paper_mm",
                                   extension_threshold=0.05, scene=None):
    """Scan a Blender garment across ``[frame_start..frame_end]`` on ``Paper_mm`` restoring exact playhead state."""
    import bpy
    from .cloth_pattern_checks import read_draped_grain_stretch

    sc = scene or bpy.context.scene
    fs = int(sc.frame_start if frame_start is None else frame_start)
    fe = int(sc.frame_end if frame_end is None else frame_end)
    if fe < fs:
        raise ValueError("frame_end must be >= frame_start")
    cur_f, cur_sub = int(sc.frame_current), float(sc.frame_subframe)
    axial_frames = []
    f_nums = []
    areas_cm2 = None
    try:
        for f in range(fs, fe + 1):
            sc.frame_set(f, subframe=0.0)
            dg = bpy.context.evaluated_depsgraph_get()
            rep, axial, _shear = read_draped_grain_stretch(obj, paper_uv_name=paper_uv_name, scene=sc, depsgraph=dg)
            if areas_cm2 is None:
                # Approximate per-triangle rest paper area in cm^2 from evaluated mesh once.
                ev = obj.evaluated_get(dg)
                me = ev.to_mesh()
                try:
                    me.calc_loop_triangles()
                    uv_l = me.uv_layers.get(paper_uv_name)
                    nt = len(me.loop_triangles)
                    tl = np.empty(nt * 3, dtype=np.int32)
                    me.loop_triangles.foreach_get("loops", tl)
                    uv_all = np.empty(len(me.loops) * 2, dtype=np.float32)
                    uv_l.uv.foreach_get("vector", uv_all)
                    uv_t = uv_all.reshape(-1, 2)[tl.reshape(nt, 3)].astype(np.float64)
                    pe = uv_t[:, 1:] - uv_t[:, :1]
                    a_mm2 = 0.5 * np.abs(pe[:, 0, 0] * pe[:, 1, 1] - pe[:, 0, 1] * pe[:, 1, 0])
                    valid = a_mm2 > 0.5e-12
                    areas_cm2 = a_mm2[valid] * 0.01
                finally:
                    ev.to_mesh_clear()
            if areas_cm2 is not None and len(axial) == len(areas_cm2):
                axial_frames.append(axial)
                f_nums.append(f)
    finally:
        sc.frame_set(cur_f, subframe=cur_sub)
    summary = summarize_extension_frames(
        axial_frames, areas_cm2 if areas_cm2 is not None else (), threshold=extension_threshold, frame_numbers=f_nums,
    )
    summary.update({"object": obj.name, "field": paper_uv_name, "frame_start": fs, "frame_end": fe})
    return summary
