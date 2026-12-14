# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bake a reference camera's viewing axis into a spline's cross-section roll."""

import math

from .hair_sculpt_math import v_dot
from .refusal_codes import RefusalError


def validate_lock(lock, mode, views):
    if 'face_view' not in lock:
        return
    cfg = lock['face_view']
    if (mode != 'spline_3d' or not isinstance(cfg, dict) or set(cfg) - {'view', 'strength'}
            or not isinstance(cfg.get('view'), str) or cfg['view'] not in views
            or type(cfg.get('strength', 1)) not in (int, float) or not 0 <= cfg.get('strength', 1) <= 1):
        raise RefusalError(
            f"Lock {lock.get('id')!r}.face_view requires spline_3d, a bound view and optional strength in [0,1]",
            code='VALIDATION',
        )


def check_cameras(layers, cameras):
    for layer in layers:
        for lock in layer.get('locks', ()):
            cfg = lock.get('face_view')
            if cfg and cfg.get('strength', 1):
                view = cfg['view']
                if view not in cameras or cameras[view].type != 'CAMERA':
                    raise RefusalError(f'face_view camera {view!r} missing from scene', code='VALIDATION')


def camera_axis(lock, cameras):
    cfg = lock.get('face_view')
    if not cfg or not cfg.get('strength', 1):
        return None
    # Use the view direction, independent of ortho camera distance and image-plane shift.
    camera = cameras[cfg['view']]
    return tuple(camera.matrix_world.to_3x3().col[2].normalized()), float(cfg.get('strength', 1))


def aimed_twists(sides, outs, twists, axis, strength):
    """Find the nearest broadside orientation modulo 180 degrees, then add the artist's roll.

    A tangent aimed down the camera has no unique solution. Carry the previous
    orientation there and limit the correction to 18 degrees per sampled row,
    starting with the authored root frame. Both faces project to the same width.
    """
    result = []
    roll = 0.0
    for i, (side, out, twist) in enumerate(zip(sides, outs, twists)):
        x, y = v_dot(axis, out), -v_dot(axis, side)
        if i and math.hypot(x, y) > 0.1:
            degrees = math.degrees(math.atan2(y, x))
            change = math.remainder(degrees - roll, 180.0)
            roll += max(-18.0, min(18.0, change))
        result.append(twist + strength * roll)
    return result
