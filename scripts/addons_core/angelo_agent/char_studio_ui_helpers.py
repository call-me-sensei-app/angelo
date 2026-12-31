# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Viewport framing, active-mesh lookup & undo helpers shared by ``char_studio_ui``."""

import bpy
from mathutils import Vector

from . import card_host, char_studio_card as card_mod, live_windows
from .cloth_refit_weights import find_body_armature


def undo_push(msg):
    from . import grant_guard
    if not grant_guard.script_running():
        try:
            bpy.ops.ed.undo_push(message=msg)
        except RuntimeError:
            pass


def is_local_mesh(obj):
    return obj is not None and obj.type == "MESH" and obj.library is None and getattr(obj, "override_library", None) is None


def active_mesh_and_body(layer):
    if layer is None:
        return None, None, None
    active = getattr(layer.objects, "active", None)
    sel_all = [o for o in layer.objects if o.type == "MESH" and o.select_get(view_layer=layer)]
    sel_local = [o for o in sel_all if is_local_mesh(o)]
    if is_local_mesh(active):
        obj = active
    elif sel_local:
        obj = sel_local[0]
    else:
        return None, None, None
    body = next((o for o in sel_all if o != obj), None)
    return obj, body, find_body_armature(obj)


def apply_cam_to_area(area, look, dist, rot_quat, lens):
    space = area.spaces.active
    r3d = getattr(space, "region_3d", None)
    if r3d is None:
        return False
    r3d.view_location = look
    r3d.view_distance = dist
    r3d.view_rotation = rot_quat
    r3d.view_perspective = "PERSP"
    if hasattr(space, "lens") and lens:
        space.lens = float(lens)
    area.tag_redraw()
    return True


def frame_viewport_to_camera(preset_cam, *, host=None, window=None):
    """Align the target window's 3D viewport to a canonical camera preset."""
    loc = Vector(preset_cam["location"])
    look = Vector(preset_cam["look_at"])
    direction = look - loc
    dist = max(0.05, direction.length)
    rot_quat = direction.to_track_quat("-Z", "Y")
    lens = preset_cam.get("lens")
    win = (host.window() if host is not None else None) or window
    if win is not None and getattr(win, "screen", None) is not None:
        for area in live_windows.areas(win):
            if area.type == "VIEW_3D" and apply_cam_to_area(area, look, dist, rot_quat, lens):
                return True
        return False
    for _win, area in live_windows.window_areas(bpy.context.window_manager):
        if area.type == "VIEW_3D" and apply_cam_to_area(area, look, dist, rot_quat, lens):
            return True
    return False


def active_char_studio_card():
    card = card_host.active_card() if hasattr(card_host, "active_card") else None
    return card if (card is not None and getattr(card, "kind", "") == card_mod.KIND) else None
