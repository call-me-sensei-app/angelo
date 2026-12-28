# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python timeline sync, real-time FPS mapping, loop & ping-pong frame math (NO_NUMPY_OK)."""

import math


def map_scene_frame_to_clip_frame(
    scene_frame,
    *,
    scene_fps=24.0,
    scene_fps_base=1.0,
    clip_fps=24.0,
    clip_frame_count=1,
    in_frame=0,
    out_frame=None,
    sync_frame=1,
    speed=1.0,
    timing_mode="REAL_TIME",
    loop_mode="LOOP",
):
    """Map a Blender 3D timeline frame to a clip's 0-based source frame index.

    - ``REAL_TIME`` (default): preserves wall-clock speed so a 60 fps reference plays at 100% speed
      in a 24 fps Blender scene.
    - ``FRAME_FOR_FRAME``: advances 1 clip frame per scene frame (scaled by ``speed``).
    - ``LOOP``, ``PINGPONG`` (safe for ``n == 1``), and ``ONCE`` clamp cleanly to ``[in_f, out_f]``.
    """
    total = max(1, int(clip_frame_count or 1))
    in_f = max(0, min(total - 1, int(in_frame or 0)))
    raw_out = (total - 1) if out_frame is None else int(out_frame)
    out_f = max(in_f, min(total - 1, raw_out))
    n = out_f - in_f + 1
    if n <= 1:
        return in_f

    sf = float(scene_frame)
    sync_f = float(sync_frame)
    raw_spd = float(1.0 if speed is None else speed)
    spd = max(0.05, min(4.0, raw_spd if math.isfinite(raw_spd) else 1.0))
    tmode = str(timing_mode or "REAL_TIME").upper()
    lmode = str(loop_mode or "LOOP").upper()

    if tmode == "FRAME_FOR_FRAME":
        raw_offset = int(math.floor((sf - sync_f) * spd + 1e-6))
    else:
        eff_scene_fps = max(1e-3, float(scene_fps or 24.0) / max(float(scene_fps_base or 1.0), 1e-6))
        eff_clip_fps = max(1e-3, float(clip_fps or 24.0))
        sec = (sf - sync_f) / eff_scene_fps * spd
        raw_offset = int(math.floor(sec * eff_clip_fps + 1e-6))

    return wrap_clip_offset(in_f, out_f, raw_offset, loop_mode=lmode)


def map_elapsed_seconds_to_clip_frame(
    elapsed_sec,
    *,
    clip_fps=24.0,
    clip_frame_count=1,
    in_frame=0,
    out_frame=None,
    speed=1.0,
    loop_mode="LOOP",
):
    """Map independent wall-clock playback seconds to a clip's 0-based source frame index."""
    total = max(1, int(clip_frame_count or 1))
    in_f = max(0, min(total - 1, int(in_frame or 0)))
    raw_out = (total - 1) if out_frame is None else int(out_frame)
    out_f = max(in_f, min(total - 1, raw_out))
    if out_f <= in_f:
        return in_f
    raw_spd = float(1.0 if speed is None else speed)
    spd = max(0.05, min(4.0, raw_spd if math.isfinite(raw_spd) else 1.0))
    eff_clip_fps = max(1e-3, float(clip_fps or 24.0))
    el = float(elapsed_sec)
    if not math.isfinite(el):
        el = 0.0
    raw_offset = int(math.floor(el * spd * eff_clip_fps + 1e-6))
    return wrap_clip_offset(in_f, out_f, raw_offset, loop_mode=str(loop_mode or "LOOP").upper())


def wrap_clip_offset(in_f, out_f, raw_offset, *, loop_mode="LOOP"):
    """Wrap integer offset ``raw_offset`` from ``in_f`` into ``[in_f, out_f]``."""
    n = out_f - in_f + 1
    if n <= 1:
        return in_f
    mode = str(loop_mode or "LOOP").upper()
    if mode == "ONCE":
        return in_f + max(0, min(n - 1, int(raw_offset)))
    if mode == "PINGPONG":
        period = 2 * (n - 1)
        m = int(raw_offset) % period
        if m >= n:
            m = period - m
        return in_f + m
    return in_f + (int(raw_offset) % n)


def sample_sheet_frames(in_frame, out_frame, clip_frame_count, *, requested_frames=None, count=8):
    """Choose deterministic frame indices for ``CONTACT_SHEET`` / ``EXPORT_FRAMES``."""
    total = max(1, int(clip_frame_count or 1))
    in_f = max(0, min(total - 1, int(in_frame or 0)))
    raw_out = (total - 1) if out_frame is None else int(out_frame)
    out_f = max(in_f, min(total - 1, raw_out))
    if requested_frames:
        return [max(0, min(total - 1, int(f))) for f in requested_frames]
    k = max(1, min(36, int(count or 8)))
    if out_f == in_f or k == 1:
        return [in_f]
    if (out_f - in_f + 1) <= k:
        return list(range(in_f, out_f + 1))
    return [in_f + int(round(i * (out_f - in_f) / float(k - 1))) for i in range(k)]
