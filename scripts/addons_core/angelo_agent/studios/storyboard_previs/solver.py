# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python exact rational FPS, SMPTE NDF/DF timecode & deterministic shot-list timing math (NO_NUMPY_OK)."""

from __future__ import annotations

from fractions import Fraction


def rational_fps(fps: int = 24, fps_base: float = 1.0) -> Fraction:
    """Compute exact rational framerate ``Fraction(fps) / Fraction(fps_base).limit_denominator(1001)``."""
    num = Fraction(max(1, int(fps)), 1)
    den = Fraction(max(float(fps_base), 1e-4)).limit_denominator(1001)
    return num / den


def is_drop_frame_fps(fps_frac: Fraction) -> bool:
    """Drop-frame SMPTE applies strictly to 29.97 (30000/1001) and 59.94 (60000/1001)."""
    return fps_frac in (Fraction(30000, 1001), Fraction(60000, 1001))


def format_smpte_timecode(frame_index: int, fps_frac: Fraction) -> str:
    """Format zero-based frame count into exact SMPTE HH:MM:SS:FF (NDF) or HH:MM:SS;FF (DF)."""
    f = max(0, int(frame_index))
    nom = int(round(float(fps_frac)))
    if nom < 1:
        nom = 24
    if is_drop_frame_fps(fps_frac):
        # Standard SMPTE 29.97 (drop 2 frames/min except every 10th) or 59.94 (drop 4 frames/min)
        drop = 2 if nom == 30 else 4
        frames_per_10min = nom * 600 - drop * 9
        frames_per_min = nom * 60 - drop
        d, m = divmod(f, frames_per_10min)
        if m >= nom * 60:
            adj = (m - nom * 60) // frames_per_min
            total_drops = drop * (9 * d + 1 + adj)
        else:
            total_drops = drop * (9 * d)
        fn = f + total_drops
        ff = fn % nom
        sec_tot = fn // nom
        ss = sec_tot % 60
        mm = (sec_tot // 60) % 60
        hh = sec_tot // 3600
        return f"{hh:02d}:{mm:02d}:{ss:02d};{ff:02d}"

    ff = f % nom
    sec_tot = f // nom
    ss = sec_tot % 60
    mm = (sec_tot // 60) % 60
    hh = sec_tot // 3600
    return f"{hh:02d}:{mm:02d}:{ss:02d}:{ff:02d}"


def compute_shot_timeline(shots, *, fps: int = 24, fps_base: float = 1.0, start_frame: int = 1):
    """Compute exact contiguous frame ranges & SMPTE start/end timecodes from canonical shot list."""
    rfps = rational_fps(fps, fps_base)
    cursor = int(start_frame)
    out = []
    for idx, sh in enumerate(shots or ()):
        dur = max(1, int(sh.get("duration_frames", 48)))
        f0 = cursor
        f1 = cursor + dur - 1
        out.append({
            "index": idx,
            "shot_id": str(sh["shot_id"]),
            "title": str(sh.get("title") or sh["shot_id"]),
            "camera_name": sh.get("camera_name"),
            "lens_mm": float(sh.get("lens_mm", 35.0)),
            "notes": str(sh.get("notes") or ""),
            "frame_start": f0,
            "frame_end": f1,
            "duration_frames": dur,
            "tc_start": format_smpte_timecode(f0 - start_frame, rfps),
            "tc_end": format_smpte_timecode(f1 - start_frame + 1, rfps),
        })
        cursor = f1 + 1
    total_frames = max(0, cursor - int(start_frame))
    return {
        "fps": f"{rfps.numerator}/{rfps.denominator}" if rfps.denominator != 1 else str(rfps.numerator),
        "drop_frame": is_drop_frame_fps(rfps),
        "total_frames": total_frames,
        "end_tc": format_smpte_timecode(total_frames, rfps),
        "shots": out,
    }


__all__ = (
    "compute_shot_timeline",
    "format_smpte_timecode",
    "is_drop_frame_fps",
    "rational_fps",
)
