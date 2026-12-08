# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Screen rects a card keeps clear of that are not whole objects (``card_keep_clear.view_screen`` measures objects'
bounding boxes): the active camera's frame (the Sky card) and a light with the point it was aimed at, its pool (the
Lights card). Region pixels, y up, read while the card draws (``card.version``), when ``bpy.context.region`` is the
card's. They go to ``card_keep_clear.place_corner`` as its target (2.2.0 UI/UX audit, CK-1).
"""

def screen_rect(points, pad=0.0):
    """The region rect around projected ``points`` (None where a point is behind the view), padded; None for none."""
    points = [p for p in points if p is not None]
    if not points:
        return None
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return (min(xs) - pad, min(ys) - pad, max(xs) - min(xs) + 2 * pad, max(ys) - min(ys) + 2 * pad)


def _view():
    import bpy
    region, rv3d = bpy.context.region, getattr(bpy.context, "region_data", None)
    return (region, rv3d) if region is not None and rv3d is not None and region.type == "WINDOW" else (None, None)


def camera_frame():
    """The active camera's frame in the card's region while the view looks through it, else None."""
    import bpy
    from bpy_extras.view3d_utils import location_3d_to_region_2d
    region, rv3d = _view()
    scene = bpy.context.scene
    camera = scene.camera if scene is not None else None
    if region is None or rv3d.view_perspective != "CAMERA" or camera is None or camera.type != "CAMERA":
        return None
    corners = [camera.matrix_world @ corner for corner in camera.data.view_frame(scene=scene)]
    return screen_rect([location_3d_to_region_2d(region, rv3d, corner) for corner in corners])


def object_rect(obj, pad=60):
    """``obj``'s origin and bounds in the card's region, padded by ``pad`` (unscaled pixels), else None."""
    import bpy
    from bpy_extras.view3d_utils import location_3d_to_region_2d
    from mathutils import Vector
    region, rv3d = _view()
    if region is None or obj is None:
        return None
    points = [obj.matrix_world @ Vector(corner) for corner in obj.bound_box] + [obj.matrix_world.translation]
    scale = bpy.context.preferences.system.ui_scale
    return screen_rect([location_3d_to_region_2d(region, rv3d, p) for p in points], pad * scale)


def point_rect(point, pad=120):
    """A world point (where a light was aimed: its pool) in the card's region, padded by ``pad`` (unscaled pixels)."""
    import bpy
    from bpy_extras.view3d_utils import location_3d_to_region_2d
    from mathutils import Vector
    region, rv3d = _view()
    if region is None:
        return None
    scale = bpy.context.preferences.system.ui_scale
    return screen_rect([location_3d_to_region_2d(region, rv3d, Vector(point))], pad * scale)
