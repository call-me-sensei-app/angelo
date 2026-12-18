# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure 2D lasso geometry, ear-clipping triangulation and 3D spatial grounding summaries.

Used by picture markup (``markup_doc``, ``markup_geometry``, ``markup_draw``, ``markup_message``) and the 3D viewport
lasso target selector (``lasso_target_select``). No Blender (``bpy``) required here.
"""

import math

MAX_POINTS, MAX_MESSAGE_VERTICES, MAX_TRIANGULATE_VERTICES = 2000, 32, 256
MAX_SPATIAL_OBJECTS, MAX_SAMPLE_FACES = 16, 32
MAX_NAME_LEN, MAX_TYPE_LEN = 128, 32
_CHUNK, _EPS = 256, 1e-9

_SPATIAL_KEYS = frozenset({"world_bbox_min", "world_bbox_max", "world_center", "objects", "camera", "region_px"})
_OBJECT_KEYS = frozenset({"name", "type", "enclosed_vertices", "enclosed_faces", "sample_face_indices",
                          "world_bbox_min", "world_bbox_max", "world_center", "sampled"})
_CAMERA_KEYS = frozenset({"perspective", "location", "view_direction", "lens_mm", "camera_object"})


def polygon_aabb(points):
    """Axis-aligned min/max tuple ``(min_x, min_y, max_x, max_y)``, or ``None`` when empty."""
    if not points:
        return None
    xs, ys = [float(p[0]) for p in points], [float(p[1]) for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def polygon_bounds(points):
    """Axis-aligned bounding box ``[x, y, w, h]`` of ``points``, or ``[0.0, 0.0, 0.0, 0.0]`` when empty."""
    box = polygon_aabb(points)
    return [0.0, 0.0, 0.0, 0.0] if box is None else [box[0], box[1], box[2] - box[0], box[3] - box[1]]


def signed_area(points):
    """Signed shoelace area of a closed 2D polygon (> 0 for counter-clockwise in standard math coordinates)."""
    if len(points) < 3:
        return 0.0
    total = 0.0
    x1, y1 = float(points[-1][0]), float(points[-1][1])
    for pt in points:
        x2, y2 = float(pt[0]), float(pt[1])
        total += x1 * y2 - x2 * y1
        x1, y1 = x2, y2
    return 0.5 * total


def polygon_area(points):
    """Unsigned area of a closed 2D polygon."""
    return abs(signed_area(points))


def point_in_polygon(px, py, polygon, bbox=None):
    """Fast 2D ray-casting point-in-polygon test with AABB pre-filter."""
    if len(polygon) < 3:
        return False
    bbox = polygon_aabb(polygon) if bbox is None else bbox
    if px < bbox[0] or px > bbox[2] or py < bbox[1] or py > bbox[3]:
        return False
    inside = False
    x1, y1 = polygon[-1][0], polygon[-1][1]
    for pt in polygon:
        x2, y2 = pt[0], pt[1]
        if (y1 > py) != (y2 > py) and px < (x2 - x1) * (py - y1) / (y2 - y1) + x1:
            inside = not inside
        x1, y1 = x2, y2
    return inside


def _dedupe_closed(points, eps=1e-6):
    cleaned = []
    for pt in points:
        x, y = float(pt[0]), float(pt[1])
        if not cleaned or math.hypot(x - cleaned[-1][0], y - cleaned[-1][1]) > eps:
            cleaned.append([x, y])
    while len(cleaned) > 1 and math.hypot(cleaned[-1][0] - cleaned[0][0], cleaned[-1][1] - cleaned[0][1]) <= eps:
        cleaned.pop()
    return cleaned


def _rdp(points, tolerance):
    """Iterative Ramer-Douglas-Peucker simplification."""
    if len(points) < 3:
        return list(points)
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        first, last = stack.pop()
        (ax, ay), (bx, by) = points[first], points[last]
        dx, dy = bx - ax, by - ay
        length = math.hypot(dx, dy)
        far, index = -1.0, None
        for i in range(first + 1, last):
            px, py = points[i]
            gap = (abs(dy * px - dx * py + bx * ay - by * ax) / length) if length else math.hypot(px - ax, py - ay)
            if gap > far:
                far, index = gap, i
        if index is not None and far > tolerance:
            keep[index] = True
            stack.extend(((first, index), (index, last)))
    return [pt for pt, kept in zip(points, keep) if kept]


def _simplify_open(points, tolerance):
    if len(points) <= _CHUNK:
        return _rdp(points, tolerance)
    pieces = []
    for start in range(0, len(points) - 1, _CHUNK - 1):
        piece = _rdp(points[start:start + _CHUNK], tolerance)
        pieces.extend(piece if not pieces else piece[1:])
    return _rdp(pieces, tolerance) if len(pieces) <= _CHUNK else pieces


def _cap(points, limit):
    if len(points) <= limit:
        return points
    step = len(points) / float(limit)
    return [points[int(i * step)] for i in range(limit)]


def simplify_closed_polygon(points, tolerance=0.75, limit=MAX_POINTS):
    """Simplify a closed 2D loop in bounded time, preserving closure and capping vertex count to ``limit``."""
    cleaned = _dedupe_closed(points)
    if len(cleaned) < 3:
        return cleaned
    x0, y0 = cleaned[0]
    far_idx = max(range(1, len(cleaned)), key=lambda i: (cleaned[i][0] - x0) ** 2 + (cleaned[i][1] - y0) ** 2)
    chain_a = _simplify_open(cleaned[:far_idx + 1], tolerance)
    chain_b = _simplify_open(cleaned[far_idx:] + [cleaned[0]], tolerance)
    merged = _dedupe_closed(chain_a[:-1] + chain_b[:-1])
    if len(merged) < 3 and polygon_area(cleaned) > _EPS:
        merged = _cap(cleaned, min(limit, max(3, len(cleaned))))
    return _cap(merged, limit)


def resample_polygon(points, max_vertices=MAX_MESSAGE_VERTICES, as_int=True):
    """Subsample a closed polygon to at most ``max_vertices`` points along its perimeter for token-lean JSON."""
    cleaned = _dedupe_closed(points)
    if not cleaned:
        return []
    n = len(cleaned)
    if n <= max_vertices:
        sampled = cleaned
    else:
        cumulative, total = [0.0], 0.0
        for i in range(n):
            ax, ay = cleaned[i]
            bx, by = cleaned[(i + 1) % n]
            total += math.hypot(bx - ax, by - ay)
            cumulative.append(total)
        if total <= _EPS:
            sampled = _cap(cleaned, max_vertices)
        else:
            sampled, seg = [], 0
            for k in range(max_vertices):
                target = total * (k / float(max_vertices))
                while seg < n - 1 and cumulative[seg + 1] < target:
                    seg += 1
                seg_len = cumulative[seg + 1] - cumulative[seg]
                t = 0.0 if seg_len <= _EPS else (target - cumulative[seg]) / seg_len
                ax, ay = cleaned[seg]
                bx, by = cleaned[(seg + 1) % n]
                sampled.append([ax + (bx - ax) * t, ay + (by - ay) * t])
    if not as_int:
        return [[round(p[0], 1), round(p[1], 1)] for p in sampled]
    rounded = [[int(round(p[0])), int(round(p[1]))] for p in sampled]
    out = []
    for pt in rounded:
        if not out or pt != out[-1]:
            out.append(pt)
    if len(out) > 1 and out[-1] == out[0]:
        out.pop()
    return out if len(out) >= 3 or len(rounded) < 3 else rounded[:max_vertices]


def _cross(ax, ay, bx, by, cx, cy):
    return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)


def _point_in_triangle(px, py, ax, ay, bx, by, cx, cy):
    return (_cross(ax, ay, bx, by, px, py) >= -_EPS and _cross(bx, by, cx, cy, px, py) >= -_EPS
            and _cross(cx, cy, ax, ay, px, py) >= -_EPS)


def triangulate_polygon(points, max_vertices=MAX_TRIANGULATE_VERTICES):
    """Ear-clipping 2D triangulation handling concave and noisy freehand lassos without crashing or looping.

    Returns a flat list of ``(x, y)`` tuples of length ``3 * num_triangles`` ready for a GPU ``TRIS`` batch.
    """
    cleaned = _dedupe_closed(points)
    if len(cleaned) < 3 or polygon_area(cleaned) <= _EPS:
        return []
    if len(cleaned) > max_vertices:
        cleaned = _cap(cleaned, max_vertices)
    if signed_area(cleaned) < 0.0:
        cleaned.reverse()
    verts = [(p[0], p[1]) for p in cleaned]
    indices, tris = list(range(len(verts))), []
    guard, steps = len(indices) * 3 + 16, 0
    while len(indices) > 3 and steps < guard:
        steps += 1
        m, clipped = len(indices), False
        for i in range(m):
            i_prev, i_curr, i_next = indices[(i - 1) % m], indices[i], indices[(i + 1) % m]
            (ax, ay), (bx, by), (cx, cy) = verts[i_prev], verts[i_curr], verts[i_next]
            if _cross(ax, ay, bx, by, cx, cy) <= _EPS:
                continue
            min_x, max_x = min(ax, bx, cx), max(ax, bx, cx)
            min_y, max_y = min(ay, by, cy), max(ay, by, cy)
            has_inside = any(
                j not in (i_prev, i_curr, i_next)
                and min_x <= verts[j][0] <= max_x and min_y <= verts[j][1] <= max_y
                and _point_in_triangle(verts[j][0], verts[j][1], ax, ay, bx, by, cx, cy)
                for j in indices
            )
            if not has_inside:
                tris.extend(((ax, ay), (bx, by), (cx, cy)))
                indices.pop(i)
                clipped = True
                break
        if not clipped:
            # Self-intersecting or collinear freehand spike: remove the most degenerate vertex to keep going.
            drop = min(range(m), key=lambda k: abs(_cross(*verts[indices[(k - 1) % m]], *verts[indices[k]],
                                                          *verts[indices[(k + 1) % m]])))
            a, b, c = verts[indices[(drop - 1) % m]], verts[indices[drop]], verts[indices[(drop + 1) % m]]
            if _cross(*a, *b, *c) > _EPS:
                tris.extend((a, b, c))
            indices.pop(drop)
    if len(indices) == 3:
        a, b, c = verts[indices[0]], verts[indices[1]], verts[indices[2]]
        if abs(_cross(*a, *b, *c)) > _EPS:
            tris.extend((a, b, c))
    return tris


def region_to_picture_points(points, region_size, picture_size):
    """Map Blender region pixels (bottom-left origin, y up) to picture pixels (top-left origin, y down)."""
    rw, rh = float(region_size[0]), float(region_size[1])
    pw, ph = float(picture_size[0]), float(picture_size[1])
    if rw <= 0.0 or rh <= 0.0 or pw <= 0.0 or ph <= 0.0:
        raise ValueError("Region and picture dimensions must be positive")
    sx, sy = pw / rw, ph / rh
    return [[round(min(max(float(pt[0]) * sx, 0.0), pw), 1),
             round(min(max((rh - float(pt[1])) * sy, 0.0), ph), 1)] for pt in points]


def _finite(value, digits=4):
    if isinstance(value, bool):
        raise ValueError("Expected a finite number")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError("Expected a finite number")
    return round(num, digits)


def _vec3(value):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError("Expected a 3-element vector")
    return [_finite(v, 4) for v in value]


def _nonneg_int(value):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("Expected a non-negative integer")
    return value


def _sample_indices(indices, limit=MAX_SAMPLE_FACES):
    unique = sorted({_nonneg_int(int(i)) for i in indices})
    if len(unique) <= limit:
        return unique
    step = (len(unique) - 1) / float(limit - 1)
    return [unique[round(k * step)] for k in range(limit)]


def summarize_spatial_hits(object_hits, *, camera=None, region_px=None,
                           max_objects=MAX_SPATIAL_OBJECTS, max_sample_faces=MAX_SAMPLE_FACES):
    """Build a bounded, token-lean 3D spatial grounding dict from per-object viewport lasso hit records."""
    normalized = []
    global_min, global_max = [math.inf] * 3, [-math.inf] * 3
    for raw in object_hits or ():
        name, obj_type = str(raw.get("name") or "")[:MAX_NAME_LEN], str(raw.get("type") or "")[:MAX_TYPE_LEN]
        if not name or not obj_type:
            continue
        entry = {"name": name, "type": obj_type,
                 "enclosed_vertices": _nonneg_int(int(raw.get("enclosed_vertices", 0))),
                 "enclosed_faces": _nonneg_int(int(raw.get("enclosed_faces", 0)))}
        sample_faces = _sample_indices(raw.get("sample_face_indices") or (), max_sample_faces)
        if sample_faces:
            entry["sample_face_indices"] = sample_faces
        bmin = _vec3(raw["world_bbox_min"]) if raw.get("world_bbox_min") is not None else None
        bmax = _vec3(raw["world_bbox_max"]) if raw.get("world_bbox_max") is not None else None
        if bmin is not None and bmax is not None:
            lo = [min(bmin[i], bmax[i]) for i in range(3)]
            hi = [max(bmin[i], bmax[i]) for i in range(3)]
            entry.update(world_bbox_min=lo, world_bbox_max=hi,
                         world_center=[round(0.5 * (lo[i] + hi[i]), 4) for i in range(3)])
            for i in range(3):
                global_min[i], global_max[i] = min(global_min[i], lo[i]), max(global_max[i], hi[i])
        if raw.get("sampled"):
            entry["sampled"] = True
        normalized.append(entry)
    normalized.sort(key=lambda item: (-(item["enclosed_faces"] + item["enclosed_vertices"]), item["name"]))
    result = {"objects": normalized[:max_objects]}
    if all(math.isfinite(v) for v in global_min) and all(math.isfinite(v) for v in global_max):
        result["world_bbox_min"] = [round(v, 4) for v in global_min]
        result["world_bbox_max"] = [round(v, 4) for v in global_max]
        result["world_center"] = [round(0.5 * (global_min[i] + global_max[i]), 4) for i in range(3)]
    if camera is not None:
        result["camera"] = _validate_camera(camera)
    if region_px is not None:
        result["region_px"] = _validate_region_px(region_px)
    return validate_spatial(result)


def _validate_camera(camera):
    if not isinstance(camera, dict) or not set(camera).issubset(_CAMERA_KEYS):
        raise ValueError("Invalid spatial camera metadata")
    out = {}
    if "perspective" in camera:
        out["perspective"] = str(camera["perspective"])[:16]
    for key in ("location", "view_direction"):
        if key in camera:
            out[key] = _vec3(camera[key])
    if camera.get("lens_mm") is not None:
        out["lens_mm"] = _finite(camera["lens_mm"], 2)
    if camera.get("camera_object"):
        out["camera_object"] = str(camera["camera_object"])[:MAX_NAME_LEN]
    return out


def _validate_region_px(region_px):
    if not isinstance(region_px, (list, tuple)) or len(region_px) != 4:
        raise ValueError("Invalid spatial region_px")
    x, y, w, h = (_finite(v, 1) for v in region_px)
    if w < 0.0 or h < 0.0:
        raise ValueError("Invalid spatial region_px dimensions")
    return [int(round(x)), int(round(y)), int(round(w)), int(round(h))]


def _validate_object(item):
    if not isinstance(item, dict) or not set(item).issubset(_OBJECT_KEYS):
        raise ValueError("Invalid spatial object entry")
    name, obj_type = item.get("name"), item.get("type")
    if not isinstance(name, str) or not name or len(name) > MAX_NAME_LEN:
        raise ValueError("Invalid spatial object name")
    if not isinstance(obj_type, str) or not obj_type or len(obj_type) > MAX_TYPE_LEN:
        raise ValueError("Invalid spatial object type")
    out = {"name": name, "type": obj_type,
           "enclosed_vertices": _nonneg_int(item.get("enclosed_vertices", 0)),
           "enclosed_faces": _nonneg_int(item.get("enclosed_faces", 0))}
    if "sample_face_indices" in item:
        raw_faces = item["sample_face_indices"]
        if not isinstance(raw_faces, list) or len(raw_faces) > MAX_SAMPLE_FACES:
            raise ValueError("Invalid sample_face_indices")
        out["sample_face_indices"] = [_nonneg_int(idx) for idx in raw_faces]
    for key in ("world_bbox_min", "world_bbox_max", "world_center"):
        if key in item:
            out[key] = _vec3(item[key])
    if "sampled" in item:
        if not isinstance(item["sampled"], bool):
            raise ValueError("Invalid sampled flag")
        if item["sampled"]:
            out["sampled"] = True
    return out


def validate_spatial(data):
    """Validate optional 3D spatial grounding metadata on a ``MarkupDoc``; returns cleaned dict or ``None``."""
    if data is None:
        return None
    if not isinstance(data, dict) or not set(data).issubset(_SPATIAL_KEYS):
        raise ValueError("Invalid markup spatial metadata")
    out = {}
    for key in ("world_bbox_min", "world_bbox_max", "world_center"):
        if data.get(key) is not None:
            out[key] = _vec3(data[key])
    if "objects" in data:
        raw_objs = data["objects"]
        if not isinstance(raw_objs, list) or len(raw_objs) > MAX_SPATIAL_OBJECTS:
            raise ValueError("Invalid spatial objects list")
        out["objects"] = [_validate_object(item) for item in raw_objs]
    if data.get("camera") is not None:
        out["camera"] = _validate_camera(data["camera"])
    if data.get("region_px") is not None:
        out["region_px"] = _validate_region_px(data["region_px"])
    return out
