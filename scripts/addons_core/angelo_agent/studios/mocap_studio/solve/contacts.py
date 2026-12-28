# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Multi-surface foot & hand contact detection, barycentric anchors, heel-to-toe pivot & pinning.

Pipeline order invariant (strict):
    repair -> filter -> retarget -> balance -> contacts & props

Filtering AFTER pinning re-introduces foot sliding!
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Callable

import numpy as np

from .ik import solve_two_bone_ik
from .quat import q_to_matrix

# Surface callback: surface(point_3, up_3, max_ray_up) -> (hit_pos_3, hit_normal_3, anchor_meta) | None
SurfaceCallback = Callable[[np.ndarray, np.ndarray, float], tuple[np.ndarray, np.ndarray, dict] | None]


@dataclass
class ContactAnchor:
    """Surface contact anchor; supports moving platforms/props via ``(object, triangle, barycentric)``."""

    world_pos: np.ndarray
    normal: np.ndarray
    object_name: str = ""
    tri_index: int = -1
    barycentric: tuple[float, float, float] = (1.0, 0.0, 0.0)


@dataclass
class ContactSegment:
    """One contiguous contact run on a foot or hand role."""

    role: str
    start_frame: int
    end_frame: int
    phase: str  # "FULL" | "HEEL" | "TOE" | "HAND"
    anchor: ContactAnchor
    max_slide_before_mm: float = 0.0
    max_slide_after_mm: float = 0.0


def flat_floor_surface(floor_z: float = 0.0) -> SurfaceCallback:
    """Default flat horizontal floor surface callback at ``z = floor_z``."""
    z0 = float(floor_z)

    def _query(point: np.ndarray, _up: np.ndarray, _max_up: float):
        hit = np.array((float(point[0]), float(point[1]), z0), dtype=np.float64)
        nrm = np.array((0.0, 0.0, 1.0), dtype=np.float64)
        return hit, nrm, {"object": "", "tri": -1, "bary": (1.0, 0.0, 0.0)}

    return _query


def _smoothstep(t: float) -> float:
    u = 0.0 if t <= 0.0 else (1.0 if t >= 1.0 else float(t))
    return u * u * (3.0 - 2.0 * u)


def detect_surface_contacts(
    positions: np.ndarray,
    *,
    role: str,
    fps: float = 30.0,
    surface: SurfaceCallback | None = None,
    leg_length: float = 0.9,
    enter_height_m: float = 0.04,
    exit_height_m: float = 0.07,
    enter_speed_mps: float = 0.25,
    exit_speed_mps: float = 0.45,
    min_run_frames: int = 2,
    rest_clearance_m: float = 0.0,
) -> list[ContactSegment]:
    """Detect contiguous contact runs using separate enter/exit hysteresis & capped upward rays.

    Rays start at most ``0.35 * leg_length`` above the foot so overhead steps/ceilings are never hit.
    """
    pts = np.asarray(positions, dtype=np.float64)
    n = len(pts)
    if n < 2:
        return []
    surf = flat_floor_surface(0.0) if surface is None else surface
    max_ray_up = max(0.05, 0.35 * float(leg_length))
    up = np.array((0.0, 0.0, 1.0), dtype=np.float64)
    dt = 1.0 / max(1.0, float(fps))

    speeds = np.zeros(n, dtype=np.float64)
    speeds[1:] = np.linalg.norm(pts[1:, :2] - pts[:-1, :2], axis=-1) / dt
    if n > 1:
        speeds[0] = speeds[1]

    hits: list[tuple[np.ndarray, np.ndarray, dict] | None] = []
    heights = np.full(n, np.inf, dtype=np.float64)
    for f in range(n):
        res = surf(pts[f], up, max_ray_up)
        hits.append(res)
        if res is not None:
            hit_pos, hit_nrm, _meta = res
            heights[f] = float(np.dot(pts[f] - hit_pos, hit_nrm)) - float(rest_clearance_m)

    # Hysteresis state machine
    active = np.zeros(n, dtype=bool)
    in_contact = False
    for f in range(n):
        h = heights[f]
        v = speeds[f]
        if not in_contact:
            if h <= float(enter_height_m) and v <= float(enter_speed_mps) and hits[f] is not None:
                in_contact = True
        else:
            if h > float(exit_height_m) or v > float(exit_speed_mps) or hits[f] is None:
                in_contact = False
        active[f] = in_contact

    segments: list[ContactSegment] = []
    f = 0
    while f < n:
        if not active[f]:
            f += 1
            continue
        s = f
        while f < n and active[f]:
            f += 1
        e = f - 1
        if (e - s + 1) < int(min_run_frames):
            continue
        # Anchor at touchdown frame (first planted frame)
        touch_hit, touch_nrm, meta = hits[s]
        anchor = ContactAnchor(
            world_pos=np.asarray(touch_hit, dtype=np.float64) + np.asarray(touch_nrm, dtype=np.float64) * float(rest_clearance_m),
            normal=np.asarray(touch_nrm, dtype=np.float64),
            object_name=str(meta.get("object", "")),
            tri_index=int(meta.get("tri", -1)),
            barycentric=tuple(float(c) for c in meta.get("bary", (1.0, 0.0, 0.0))),
        )
        # Measure horizontal slide during the run before pinning
        run_pts = pts[s:e + 1]
        diffs = run_pts - anchor.world_pos[None, :]
        # Tangent-plane slide
        perp = np.sum(diffs * anchor.normal[None, :], axis=-1, keepdims=True) * anchor.normal[None, :]
        tangent_slide = np.linalg.norm(diffs - perp, axis=-1)
        slide_mm = float(np.max(tangent_slide) * 1000.0) if len(tangent_slide) else 0.0
        phase = "HAND" if "hand" in role.lower() else "FULL"
        segments.append(ContactSegment(
            role=role,
            start_frame=s,
            end_frame=e,
            phase=phase,
            anchor=anchor,
            max_slide_before_mm=round(slide_mm, 3),
        ))
    return segments


def heel_to_toe_pivot_ankle(
    foot_quats: np.ndarray,
    anchor_pos: np.ndarray,
    local_heel: np.ndarray,
    local_toe: np.ndarray,
    switch_frame: int,
    start_frame: int,
    end_frame: int,
) -> np.ndarray:
    """Compute continuous ankle positions across a heel-to-toe pivot hand-off with zero jump.

    At ``switch_frame``:
        ankle = P_heel - R @ p_heel
        P_toe = ankle + R @ p_toe
    guaranteeing exact C0 continuity across the pivot transition.
    """
    n_seg = end_frame - start_frame + 1
    out = np.zeros((n_seg, 3), dtype=np.float64)
    p_heel_local = np.asarray(local_heel, dtype=np.float64)
    p_toe_local = np.asarray(local_toe, dtype=np.float64)
    p_heel_world = np.asarray(anchor_pos, dtype=np.float64).copy()

    # Determine P_toe_world at switch_frame from exact ankle continuity
    sw = max(start_frame, min(end_frame, int(switch_frame)))
    r_sw = q_to_matrix(foot_quats[sw])
    ankle_sw = p_heel_world - (r_sw @ p_heel_local)
    p_toe_world = ankle_sw + (r_sw @ p_toe_local)

    for i, f in enumerate(range(start_frame, end_frame + 1)):
        r_f = q_to_matrix(foot_quats[f])
        if f <= sw:
            out[i] = p_heel_world - (r_f @ p_heel_local)
        else:
            out[i] = p_toe_world - (r_f @ p_toe_local)
    return out


def pin_limb_contacts(
    upper_pos: np.ndarray,
    mid_pos: np.ndarray,
    end_pos: np.ndarray,
    segments: list[ContactSegment],
    *,
    fps: float = 30.0,
    ramp_s: float = 0.12,
    soft_reach_ratio: float = 0.03,
    anchor_resolver: Callable[[ContactAnchor, int], np.ndarray] | None = None,
    foot_quats: np.ndarray | None = None,
    local_heel: np.ndarray | None = None,
    local_toe: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, dict]:
    """Pin limb endpoints onto contact anchors and re-solve 2-bone IK with soft reach clamping.

    Returns ``(new_mid_pos, new_end_pos, metrics_dict)``.
    """
    u_arr = np.asarray(upper_pos, dtype=np.float64)
    m_arr = np.asarray(mid_pos, dtype=np.float64).copy()
    e_arr = np.asarray(end_pos, dtype=np.float64).copy()
    n = len(e_arr)
    if n == 0 or not segments:
        return m_arr, e_arr, {"slide_before_mm": 0.0, "slide_after_mm": 0.0, "reach_clamped_frames": []}

    ramp_frames = max(1, int(round(float(ramp_s) * max(1.0, float(fps)))))
    desired_end = e_arr.copy()
    pin_weight = np.zeros(n, dtype=np.float64)

    for seg in segments:
        s, e = max(0, seg.start_frame), min(n - 1, seg.end_frame)
        if s > e:
            continue
        # Optional heel-to-toe pivot trajectory for feet
        use_pivot = (
            foot_quats is not None
            and local_heel is not None
            and local_toe is not None
            and seg.phase in ("FULL", "HEEL", "TOE")
            and (e - s) >= 3
        )
        if use_pivot:
            switch_f = s + (e - s) // 2
            pivoted = heel_to_toe_pivot_ankle(
                foot_quats, seg.anchor.world_pos, local_heel, local_toe, switch_f, s, e,
            )
            for idx, f in enumerate(range(s, e + 1)):
                desired_end[f] = pivoted[idx]
                pin_weight[f] = 1.0
        else:
            for f in range(s, e + 1):
                tgt = anchor_resolver(seg.anchor, f) if anchor_resolver is not None else seg.anchor.world_pos
                desired_end[f] = tgt
                pin_weight[f] = 1.0

        # Smoothstep lead-in / lead-out offsets on neighboring unplanted frames
        delta_s = desired_end[s] - e_arr[s]
        for k in range(1, ramp_frames + 1):
            fi = s - k
            if fi < 0 or pin_weight[fi] >= 1.0:
                break
            w = _smoothstep(1.0 - float(k) / float(ramp_frames + 1))
            desired_end[fi] = e_arr[fi] + delta_s * w
            pin_weight[fi] = max(pin_weight[fi], w)

        delta_e = desired_end[e] - e_arr[e]
        for k in range(1, ramp_frames + 1):
            fi = e + k
            if fi >= n or pin_weight[fi] >= 1.0:
                break
            w = _smoothstep(1.0 - float(k) / float(ramp_frames + 1))
            desired_end[fi] = e_arr[fi] + delta_e * w
            pin_weight[fi] = max(pin_weight[fi], w)

    clamped_frames: list[int] = []
    for f in range(n):
        if pin_weight[f] <= 1e-6:
            continue
        new_m, new_e, was_clamped = solve_two_bone_ik(
            u_arr[f], m_arr[f], e_arr[f], desired_end[f], soft_ratio=soft_reach_ratio,
        )
        m_arr[f] = new_m
        e_arr[f] = new_e
        if was_clamped:
            clamped_frames.append(int(f))

    # Measure max residual slide & penetration across all contact runs
    max_before = max((seg.max_slide_before_mm for seg in segments), default=0.0)
    max_after = 0.0
    max_pen_mm = 0.0
    for seg in segments:
        s, e = max(0, seg.start_frame), min(n - 1, seg.end_frame)
        run_after = e_arr[s:e + 1]
        ref = run_after[0]
        diffs = run_after - ref[None, :]
        nrm = seg.anchor.normal
        perp = np.sum(diffs * nrm[None, :], axis=-1, keepdims=True) * nrm[None, :]
        slide_mm = float(np.max(np.linalg.norm(diffs - perp, axis=-1)) * 1000.0) if len(run_after) else 0.0
        seg.max_slide_after_mm = round(slide_mm, 3)
        max_after = max(max_after, slide_mm)
        signed_h = np.sum((run_after - seg.anchor.world_pos[None, :]) * nrm[None, :], axis=-1)
        pen = float(max(0.0, -np.min(signed_h)) * 1000.0) if len(signed_h) else 0.0
        max_pen_mm = max(max_pen_mm, pen)

    return m_arr, e_arr, {
        "slide_before_mm": round(max_before, 3),
        "slide_after_mm": round(max_after, 3),
        "penetration_after_mm": round(max_pen_mm, 3),
        "reach_clamped_frames": clamped_frames,
    }
