# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Orthographic camera framing for visual observations. Pure Python, no bpy.

Matrices are row-major 4x4 nested lists in world units. ``forward`` points from
the framed content toward the camera (the camera's +Z axis), so the camera
looks along -forward, exactly like a Blender camera object.
"""

import math

from .refusal_codes import coded

MARGIN = 1.15
MIN_HALF_WIDTH = 0.001
AXIS_DIRECTIONS = {
    "FRONT": (0.0, -1.0, 0.0), "BACK": (0.0, 1.0, 0.0),
    "LEFT": (-1.0, 0.0, 0.0), "RIGHT": (1.0, 0.0, 0.0),
    "FRONT_LEFT": (-1.0, -1.0, 0.0), "FRONT_RIGHT": (1.0, -1.0, 0.0),
    "BACK_LEFT": (-1.0, 1.0, 0.0), "BACK_RIGHT": (1.0, 1.0, 0.0),
    "TOP": (0.0, 0.0, 1.0), "BOTTOM": (0.0, 0.0, -1.0),
    "ISO": (1.0, -1.0, 0.7),
}
EYE_LEVEL_AXES = frozenset({"FRONT", "BACK", "LEFT", "RIGHT", "FRONT_LEFT", "FRONT_RIGHT", "BACK_LEFT", "BACK_RIGHT"})


def equalize_turnaround_cameras(plans):
    """Equalize ``ortho_scale`` across eye-level orthographic axis tiles so turnaround heights match 1:1."""
    eye = [p for p in plans if isinstance(p.get("item"), str) and p["item"] in EYE_LEVEL_AXES
           and isinstance(p.get("camera"), dict) and p["camera"].get("projection") == "ORTHOGRAPHIC"
           and not p["camera"].get("reused_from")]
    if len(eye) < 2:
        return
    max_half = max(float(p["camera"]["details"].get("ortho_scale", 0.0)) * 0.5 for p in eye)
    if max_half <= 0.0:
        return
    for p in eye:
        cam = p["camera"]
        det = cam["details"]
        depth = max(float(det.get("clip_end", max_half * 12.0)), max_half * 12.0)
        aspect = float(cam.get("aspect", 1.0))
        half_w, half_h = (max_half, max_half / aspect) if aspect >= 1.0 else (max_half * aspect, max_half)
        cam["projection_matrix"] = orthographic_projection(half_w, half_h, depth)
        det["ortho_scale"] = max_half * 2.0
        det["clip_end"] = depth


def _normalized(vector):
    length = math.sqrt(sum(value * value for value in vector))
    if not math.isfinite(length) or length < 1e-12:
        raise coded(ValueError("Cannot frame along a zero or invalid direction"), "VALIDATION")
    return tuple(value / length for value in vector)


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def axis_basis(direction):
    """(right, up, forward) matching Blender's numpad views for each axis.

    World +Z is up unless looking straight down/up; there the image keeps +X to
    the right with +Y up (TOP) or -Y up (BOTTOM), as Blender's own views do.
    """
    forward = _normalized(direction)
    if abs(forward[2]) > 0.999999:
        hint = (0.0, 1.0, 0.0) if forward[2] > 0 else (0.0, -1.0, 0.0)
    else:
        hint = (0.0, 0.0, 1.0)
    right = _normalized(_cross(hint, forward))
    return right, _cross(forward, right), forward


def basis_from_view_matrix(view_matrix):
    """Orthonormal (right, up, forward) from a world-to-view matrix's rows."""
    right = _normalized(view_matrix[0][:3])
    forward = _normalized(view_matrix[2][:3])
    # Remove skew before deriving up, so the result is a rigid camera.
    right = _normalized(tuple(r - _dot(right, forward) * f for r, f in zip(right, forward)))
    return right, _cross(forward, right), forward


def orthographic_fit(points, basis, margin=MARGIN):
    """Square orthographic frame of world points seen along ``basis``.

    Returns center, half_width, camera distance from center and clip depth.
    The near plane is at the camera, at least one half-width in front of the
    nearest point, so geometry nearer than that is cut away instead of hiding
    the framed content. The far plane keeps a generous background range for
    visible neighbors behind it.
    """
    import numpy as np
    right, up, forward = basis
    if isinstance(points, np.ndarray):
        arr = points if points.dtype == np.float64 else points.astype(np.float64, copy=False)
    else:
        seq = points if isinstance(points, (list, tuple)) else list(points)
        try:
            arr = np.asarray(seq, dtype=np.float64)
        except (TypeError, ValueError):
            raise coded(ValueError("Framing needs finite world-space points"), "INTERNAL_ERROR") from None
    if arr.ndim != 2 or arr.shape[0] == 0 or arr.shape[1] != 3 or not np.isfinite(arr).all():
        raise coded(ValueError("Framing needs finite world-space points"), "INTERNAL_ERROR")
    basis_mat = np.asarray((right, up, forward), dtype=np.float64)
    proj = arr @ basis_mat.T
    lo = proj.min(axis=0)
    hi = proj.max(axis=0)
    cx = float((lo[0] + hi[0]) * 0.5)
    cy = float((lo[1] + hi[1]) * 0.5)
    mid_z = float((lo[2] + hi[2]) * 0.5)
    center = tuple(cx * r + cy * u + mid_z * f for r, u, f in zip(right, up, forward))
    half_width = max(float(hi[0] - lo[0]) * 0.5, float(hi[1] - lo[1]) * 0.5) * margin
    half_width = max(half_width, MIN_HALF_WIDTH)
    near_extent, far_extent = float(hi[2]) - mid_z, mid_z - float(lo[2])
    distance = max(half_width * 4.0, near_extent + half_width)
    depth = max(half_width * 12.0, distance + far_extent + half_width)
    if not all(math.isfinite(v) for v in (*center, half_width, distance, depth)):
        raise coded(ValueError("Framing produced non-finite camera values"), "INTERNAL_ERROR")
    return center, half_width, distance, depth


def camera_matrix(center, basis, distance):
    """Camera-to-world matrix: columns are right, up, forward and position."""
    right, up, forward = basis
    position = tuple(c + f * distance for c, f in zip(center, forward))
    return [[right[i], up[i], forward[i], position[i]] for i in range(3)] + [[0.0, 0.0, 0.0, 1.0]]


def view_matrix(camera):
    """Inverse of a rigid camera-to-world matrix (world-to-view)."""
    rotation = [[camera[row][col] for col in range(3)] for row in range(3)]
    position = [camera[row][3] for row in range(3)]
    inverse = [[rotation[col][row] for col in range(3)] for row in range(3)]
    translation = [-_dot(inverse[row], position) for row in range(3)]
    return [inverse[row] + [translation[row]] for row in range(3)] + [[0.0, 0.0, 0.0, 1.0]]


def orthographic_projection(half_width, half_height, depth):
    """Near plane at the camera, far plane ``depth`` units in front of it."""
    return [[1.0 / half_width, 0.0, 0.0, 0.0], [0.0, 1.0 / half_height, 0.0, 0.0],
            [0.0, 0.0, -2.0 / depth, -1.0], [0.0, 0.0, 0.0, 1.0]]


def render_aspect(render):
    """The output shape of a scene's render settings, render pixel aspect included (SCENE_CAMERA, free cameras)."""
    return (render.resolution_x * render.pixel_aspect_x) / (render.resolution_y * render.pixel_aspect_y)


def output_size(resolution, aspect):
    """Pixel size whose longer side is ``resolution`` and whose ratio is ``aspect``."""
    if not math.isfinite(aspect) or aspect <= 0:
        raise coded(ValueError("Camera aspect must be positive and finite"), "VALIDATION")
    if aspect >= 1:
        return resolution, max(1, round(resolution / aspect))
    return max(1, round(resolution * aspect)), resolution


# A free camera (view_spec: a views item with location and look_at) is the camera Blender would make for those
# values: a 36 mm sensor fitted to the picture's longer side (DEFAULT_SENSOR_WIDTH, sensor fit AUTO), aimed by
# action_camera_light_spec.look_at_euler's convention, no shift. Distances are world units.
SENSOR_WIDTH_MM = 36.0
# Clip planes come from the visible scene's bounding boxes, never from look_at, which only aims (free_clip). A
# perspective depth buffer resolves depth z to about z * z / (clip_start * 2**24): precision is set by clip_start
# alone, so clip_end is generous (Workbench's shadows need it well past their casters) and clip_start is chosen
# between keeping near geometry and resolving far geometry:
# * no box reaches the camera's plane: half the nearest box's depth, nothing being nearer;
# * a box reaches it (a ground, a valley, a room, a sky dome) and its geometry may be anywhere in front: Blender's
#   0.1, less for a scene shallower than 100 units and for a box wholly in front that is nearer;
# * never nearer than the scene's depth / DEPTH_RESOLUTION (Blender's viewport ratio, 0.01 to 1000), so the
#   farthest geometry stays distinct; a box this cuts is stated.
DEFAULT_CLIP_START, DEFAULT_CLIP_END = 0.1, 1000.0
DEPTH_RESOLUTION = 1.0e5   # Most depth / clip_start: Blender's viewport default range, 0.01 to 1000.
SMALL_SCENE_RATIO = 1.0e3  # A scene shallower than 100 units starts at a thousandth of its depth.
FAR_RATIO = 1.0e4          # clip_end is at least clip_start x this (Blender's new camera, 0.1 to 1000).
FAR_MARGIN = 1.05
PARTIAL_FAR_MARGIN = 2.0   # A truncated scan saw only part of the scene: its farthest box is a lower bound.
FREE_FIELDS = ("location", "look_at", "lens", "ortho_scale")


def look_at_basis(location, look_at):
    """(right, up, forward) of a camera at ``location`` aimed at ``look_at``: forward is its +Z, away from it.

    The convention of ``action_camera_light_spec.look_at_euler`` (what camera_create's look_at makes): no
    roll, right horizontal and up toward world +Z; looking straight down or up, right is world +X, so the
    picture is oriented as the TOP or BOTTOM view.
    """
    forward = tuple(float(c) - float(t) for c, t in zip(location, look_at))
    length = math.sqrt(sum(value * value for value in forward))
    if not math.isfinite(length) or length < 1e-4:
        raise coded(ValueError("look_at must be a finite point at least 0.0001 from location"), "VALIDATION")
    forward = tuple(value / length for value in forward)
    horizontal = math.hypot(forward[0], forward[1])
    right = (-forward[1] / horizontal, forward[0] / horizontal, 0.0) if horizontal > 1e-9 else (1.0, 0.0, 0.0)
    return right, _cross(forward, right), forward


def _beside(points, location, side, depths):
    """Whether a box (eight corners, their depths) lies wholly outside one of the frame's four side planes.

    ``side`` is ``(right, up, half_width, half_height, perspective)``: half sizes at depth 1 for a perspective
    camera, in world units for an orthographic one.
    """
    right, up, half_width, half_height, perspective = side
    across = [sum((float(p) - float(c)) * r for p, c, r in zip(point, location, right)) for point in points]
    along = [sum((float(p) - float(c)) * u for p, c, u in zip(point, location, up)) for point in points]
    for offsets, half in ((across, half_width), (along, half_height)):
        limits = [half * depth for depth in depths] if perspective else [half] * len(depths)
        if all(o > limit for o, limit in zip(offsets, limits)) or all(o < -limit for o, limit in zip(offsets, limits)):
            return True
    return False


def box_depths(points, location, forward, side=None):
    """``(nearest_front, farthest, straddles)`` of bounding boxes given as eight corners each.

    Depth along the viewing direction is linear, so over a box its least and greatest values are at corners.
    ``nearest_front``: the least depth of the boxes wholly in front of the camera's plane (None without one);
    ``farthest``: the greatest depth of any corner (None for no points); ``straddles``: some box reaches the
    camera's plane, so its geometry may lie at any depth in front. With ``side`` (``_beside``), a box wholly
    outside the frame sets neither: nothing of it is drawn, so it must not pull the near plane in.
    """
    depths = [-sum((float(p) - float(c)) * f for p, c, f in zip(point, location, forward)) for point in points]
    nearest_front, straddles = None, False
    for start in range(0, len(depths), 8):
        box = depths[start:start + 8]
        if side is not None and _beside(points[start:start + 8], location, side, box):
            continue
        low, high = min(box), max(box)
        if low > 0:
            nearest_front = low if nearest_front is None else min(nearest_front, low)
        elif high > 0:
            straddles = True
    return nearest_front, (max(depths) if depths else None), straddles


def free_clip(nearest_front, farthest, straddles, orthographic, complete=True):
    """``(clip_start, clip_end)`` of a free camera from its scene's box depths (box_depths).

    With nothing visible in front, Blender's new camera's range. ``complete`` is False when the scan was
    truncated (its boxes are a part: the far reach doubles and an unseen box may straddle).
    """
    if farthest is None or farthest <= 0:
        return (0.0 if orthographic else DEFAULT_CLIP_START), DEFAULT_CLIP_END
    reach = farthest * (FAR_MARGIN if complete else PARTIAL_FAR_MARGIN)
    if orthographic:  # Its precision is spread evenly over the range: it starts at its own plane.
        return 0.0, max(2.0 * reach, DEFAULT_CLIP_END)
    if complete and not straddles and nearest_front is not None:
        start = nearest_front * 0.5
    else:
        start = min(DEFAULT_CLIP_START, reach / SMALL_SCENE_RATIO)
        if nearest_front is not None:
            start = min(start, nearest_front * 0.5)
    start = max(start, reach / DEPTH_RESOLUTION)
    return start, max(2.0 * reach, start * FAR_RATIO)


def perspective_projection(half_width, half_height, near, far):
    """Blender's ``perspective_m4`` for a centred frustum with this half size at the near plane (row-major)."""
    return [[near / half_width, 0.0, 0.0, 0.0], [0.0, near / half_height, 0.0, 0.0],
            [0.0, 0.0, -(far + near) / (far - near), -2.0 * far * near / (far - near)], [0.0, 0.0, -1.0, 0.0]]


def orthographic_clip_projection(half_width, half_height, near, far):
    """Blender's ``orthographic_m4`` for a centred box between the near and far planes (row-major)."""
    return [[1.0 / half_width, 0.0, 0.0, 0.0], [0.0, 1.0 / half_height, 0.0, 0.0],
            [0.0, 0.0, -2.0 / (far - near), -(far + near) / (far - near)], [0.0, 0.0, 0.0, 1.0]]


def free_camera(item, aspect, nearest_front=None, farthest=None, straddles=False, complete=True):
    """World, view and projection matrices and details of one free camera item at a picture ``aspect``.

    ``item`` is validated (view_spec): location, look_at and lens (mm) or ortho_scale. The sensor or the
    orthographic scale spans the picture's longer side, as Blender's sensor fit AUTO does.
    """
    location, look_at = item["location"], item["look_at"]
    basis = look_at_basis(location, look_at)
    orthographic = "ortho_scale" in item
    near, far = free_clip(nearest_front, farthest, straddles, orthographic, complete)
    major = item["ortho_scale"] / 2.0 if orthographic else SENSOR_WIDTH_MM / 2.0 * near / item["lens"]
    half_width, half_height = (major, major / aspect) if aspect >= 1 else (major * aspect, major)
    world = camera_matrix(tuple(float(v) for v in location), basis, 0.0)
    projection = (orthographic_clip_projection(half_width, half_height, near, far) if orthographic
                  else perspective_projection(half_width, half_height, near, far))
    details = {"location": [float(v) for v in location], "look_at": [float(v) for v in look_at],
               "clip_start": near, "clip_end": far}
    if orthographic:
        details["ortho_scale"] = float(item["ortho_scale"])
    else:
        details.update(lens_mm=float(item["lens"]), sensor_width_mm=SENSOR_WIDTH_MM, sensor_fit="AUTO")
    # ``free``: the item's own values, from which a later REUSE of this camera clips its current scene again.
    return {"projection": "ORTHOGRAPHIC" if orthographic else "PERSPECTIVE", "matrix_world": world,
            "view_matrix": view_matrix(world), "projection_matrix": projection, "aspect": aspect,
            "details": details, "free": {key: item[key] for key in FREE_FIELDS if key in item}}


# Adaptive resolution ladder (vision token diet): 384px for layout/silhouette shadings (-43.75% pixels vs 512px),
# 512px for materials/lighting/diagnostics/strips/references/regions; 1024px for finished animation job strips.
LAYOUT_RESOLUTION, LOOK_RESOLUTION, DETAIL_RESOLUTION, JOB_STRIP_RESOLUTION = 384, 512, 768, 1024
LAYOUT_SHADINGS = frozenset({"SOLID", "WIREFRAME", "MATCAP", "CURVATURE"})
ADAPTIVE_RESOLUTION_ENV = "ADAPTIVE_VIEW_RESOLUTION"


_BOX_EDGES = ((0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7))


def _mul_m4_v4(matrix, vec):
    return (
        matrix[0][0] * vec[0] + matrix[0][1] * vec[1] + matrix[0][2] * vec[2] + matrix[0][3] * vec[3],
        matrix[1][0] * vec[0] + matrix[1][1] * vec[1] + matrix[1][2] * vec[2] + matrix[1][3] * vec[3],
        matrix[2][0] * vec[0] + matrix[2][1] * vec[1] + matrix[2][2] * vec[2] + matrix[2][3] * vec[3],
        matrix[3][0] * vec[0] + matrix[3][1] * vec[1] + matrix[3][2] * vec[2] + matrix[3][3] * vec[3],
    )


def _clip_segment_z(a, b, z_limit, keep_below=True):
    """Clip a 3D view-space segment against ``z <= z_limit`` (near) or ``z >= z_limit`` (far)."""
    in_a = (a[2] <= z_limit) if keep_below else (a[2] >= z_limit)
    in_b = (b[2] <= z_limit) if keep_below else (b[2] >= z_limit)
    if in_a and in_b:
        return a, b
    if not in_a and not in_b:
        return None
    dz = b[2] - a[2]
    if abs(dz) < 1e-12:
        return None
    t = max(0.0, min(1.0, (z_limit - a[2]) / dz))
    hit = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, z_limit)
    return (a, hit) if in_a else (hit, b)


def _clip_view_points(view_pts, near_z, far_z=None):
    """Clip 8-corner bound-box chunks (or loose points) to ``-far_z <= z <= -near_z`` (camera looks down -Z)."""
    near_limit = -float(near_z)
    far_limit = -float(far_z) if far_z is not None and far_z > near_z else None
    out = []
    n = len(view_pts)
    if n >= 8 and n % 8 == 0:
        for base in range(0, n, 8):
            chunk = view_pts[base:base + 8]
            for i, j in _BOX_EDGES:
                seg = _clip_segment_z(chunk[i], chunk[j], near_limit, keep_below=True)
                if seg is not None and far_limit is not None:
                    seg = _clip_segment_z(seg[0], seg[1], far_limit, keep_below=False)
                if seg is not None:
                    out.append(seg[0])
                    out.append(seg[1])
            for pt in chunk:
                if pt[2] <= near_limit and (far_limit is None or pt[2] >= far_limit):
                    out.append(pt)
    else:
        for pt in view_pts:
            if pt[2] <= near_limit and (far_limit is None or pt[2] >= far_limit):
                out.append(pt)
    return out


def clamp_region_fractions(left, top, right, bottom, frame_size, *, margin=0.0,
                           min_region=1.0 / 64.0, min_pixels=8, target_resolution=None):
    """Pad, clamp to [0, 1] and round outward so ``check_region`` and the pixel floor always accept the box."""
    width, height = int(frame_size[0]), int(frame_size[1])
    if width < min_pixels or height < min_pixels:
        return None
    pad = max(0.0, float(margin))
    left, right = max(0.0, float(left) - pad), min(1.0, float(right) + pad)
    top, bottom = max(0.0, float(top) - pad), min(1.0, float(bottom) + pad)
    floor_x = min(1.0, max(float(min_region), float(min_pixels) / float(width)))
    floor_y = min(1.0, max(float(min_region), float(min_pixels) / float(height)))

    def _fit(lo, hi, floor):
        lo = math.floor(lo * 10000.0) / 10000.0
        hi = math.ceil(hi * 10000.0) / 10000.0
        need = math.ceil(floor * 10000.0) / 10000.0
        if hi - lo < need:
            mid = 0.5 * (lo + hi)
            lo = max(0.0, math.floor((mid - 0.5 * need) * 10000.0) / 10000.0)
            hi = min(1.0, round(lo + need, 4))
            if hi - lo < need:
                lo = max(0.0, round(hi - need, 4))
        return round(max(0.0, lo), 4), round(min(1.0, hi), 4)

    left, right = _fit(left, right, floor_x)
    top, bottom = _fit(top, bottom, floor_y)

    # Also ensure an extreme aspect sliver survives ``view_render._size`` at ``target_resolution``.
    if target_resolution is not None and target_resolution > 0:
        res = float(target_resolution)
        span_w, span_h = (right - left) * width, (bottom - top) * height
        scale = min(1.0, res / max(span_w, span_h, 1.0))
        fw, fh = max(4, round(width * scale)), max(4, round(height * scale))
        if round((right - left) * fw) < min_pixels:
            left, right = _fit(left, right, min(1.0, (min_pixels + 0.5) / max(1.0, fw)))
        if round((bottom - top) * fh) < min_pixels:
            top, bottom = _fit(top, bottom, min(1.0, (min_pixels + 0.5) / max(1.0, fh)))

    if not (0.0 <= left < right <= 1.0 and 0.0 <= top < bottom <= 1.0):
        return None
    if min(right - left, bottom - top) < min_region:
        return None
    if round((right - left) * width) < min_pixels or round((bottom - top) * height) < min_pixels:
        return None
    return [left, top, right, bottom]


def project_points_to_region(points, camera, frame_size, *, margin=0.06,
                             min_region=1.0 / 64.0, min_pixels=8, target_resolution=512):
    """Project world-space points/boxes through ``camera`` into a ready-to-use ``[left, top, right, bottom]`` region.

    Clips against both perspective and orthographic near/far clip planes so objects strictly behind
    the camera return ``None``. Returns ``None`` when the targets lie outside the frame or cannot
    satisfy the minimum region/pixel floors.
    """
    if points is None or camera is None:
        return None
    vm = camera.get("view_matrix")
    pm = camera.get("projection_matrix")
    if vm is None or pm is None:
        return None
    pts = [tuple(float(c) for c in p) for p in points]
    if not pts:
        return None
    view_pts = [_mul_m4_v4(vm, (x, y, z, 1.0))[:3] for x, y, z in pts]
    ortho = camera.get("projection") == "ORTHOGRAPHIC"
    details = camera.get("details") or {}
    clip_start = float(details.get("clip_start", 0.0 if ortho else 0.01))
    clip_end = details.get("clip_end")
    near_z = max(0.0, clip_start) if ortho else max(1e-4, clip_start)
    far_z = float(clip_end) if clip_end is not None and float(clip_end) > near_z else None
    usable = _clip_view_points(view_pts, near_z, far_z)
    if not usable:
        return None
    xs, ys = [], []
    for vx, vy, vz in usable:
        cx, cy, _cz, cw = _mul_m4_v4(pm, (vx, vy, vz, 1.0))
        if abs(cw) < 1e-12:
            continue
        ndc_x, ndc_y = cx / cw, cy / cw
        if not (math.isfinite(ndc_x) and math.isfinite(ndc_y)):
            continue
        xs.append(0.5 * (ndc_x + 1.0))
        ys.append(0.5 * (ndc_y + 1.0))
    if not xs or not ys:
        return None
    raw_min_x, raw_max_x = min(xs), max(xs)
    raw_min_y, raw_max_y = min(ys), max(ys)
    if raw_max_x <= 0.0 or raw_min_x >= 1.0 or raw_max_y <= 0.0 or raw_min_y >= 1.0:
        return None
    # Convert bottom-left [0, 1] to angelo_view's top-left [left, top, right, bottom].
    left = max(0.0, raw_min_x)
    right = min(1.0, raw_max_x)
    top = max(0.0, 1.0 - min(1.0, raw_max_y))
    bottom = min(1.0, 1.0 - max(0.0, raw_min_y))
    return clamp_region_fractions(left, top, right, bottom, frame_size, margin=margin,
                                  min_region=min_region, min_pixels=min_pixels,
                                  target_resolution=target_resolution)


def adaptive_resolution_enabled():
    """Whether ``angelo_view`` uses the 384px layout resolution ladder (default ON; ``=0`` disables)."""
    from . import product_env
    return product_env.current(ADAPTIVE_RESOLUTION_ENV) != "0"


def adaptive_resolution(shading, *, has_reference=False, has_image=False, has_region=False, has_frames=False):
    """384px for silhouette/layout shadings; 512px for look/materials/diagnostics/strips/references/regions."""
    if shading in LAYOUT_SHADINGS and not has_reference and not has_image and not has_region and not has_frames:
        return LAYOUT_RESOLUTION
    return LOOK_RESOLUTION


def default_resolution(args, views, shading, adaptive=None):
    """Resolve omitted ``angelo_view`` resolution via the adaptive ladder when active, else 512 (1024 for job strips)."""
    if "resolution" in args:
        return args["resolution"]
    if "image" in args and "frames" in args:
        return JOB_STRIP_RESOLUTION
    if args.get("sheet"):
        return JOB_STRIP_RESOLUTION if len(views) > 6 else DETAIL_RESOLUTION
    if adaptive if adaptive is not None else adaptive_resolution_enabled():
        has_ref = any(type(view) is dict and "reference" in view for view in views)
        return adaptive_resolution(shading, has_reference=has_ref, has_image="image" in args,
                                   has_region="region" in args, has_frames="frames" in args)
    return LOOK_RESOLUTION
