# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Agent-native visual diagnostic overlays & smart crop for ``angelo_view``.

Renders crisp machine-readable HUD overlays directly onto returned viewport PNGs so multimodal
coding agents see object handles (``o1``/name), world XYZ orientation triad, metric bounding-box
dimensions, 4x4 labeled coordinate grid (``A1``-``D4``), and highlighted non-manifold /
intersecting edges in one single image call. Pure Python + NumPy (zero Pillow requirement!).
"""

import math
import re

SUPPORTED_ANNOTATIONS = frozenset({
    "handles",
    "axes",
    "dimensions",
    "non_manifold",
    "intersections",
    "grid",
})
_GRID_CELL_RE = re.compile(r"^([A-D])([1-4])$", re.IGNORECASE)
_HOTSPOT_RE = re.compile(r"^HOTSPOT(?::([1-3]))?$", re.IGNORECASE)

# Minimal crisp 5x7 uppercase/digit/symbol bitmap font (each row is a 5-bit mask).
_FONT_5X7 = {
    "0": (14, 17, 19, 21, 25, 17, 14), "1": (4, 12, 4, 4, 4, 4, 14),
    "2": (14, 17, 1, 6, 8, 16, 31),    "3": (30, 1, 1, 14, 1, 1, 30),
    "4": (2, 6, 10, 18, 31, 2, 2),     "5": (31, 16, 30, 1, 1, 17, 14),
    "6": (14, 16, 30, 17, 17, 17, 14), "7": (31, 1, 2, 4, 8, 8, 8),
    "8": (14, 17, 17, 14, 17, 17, 14), "9": (14, 17, 17, 15, 1, 1, 14),
    "A": (14, 17, 17, 31, 17, 17, 17), "B": (30, 17, 17, 30, 17, 17, 30),
    "C": (14, 17, 16, 16, 16, 17, 14), "D": (30, 17, 17, 17, 17, 17, 30),
    "E": (31, 16, 16, 30, 16, 16, 31), "F": (31, 16, 16, 30, 16, 16, 16),
    "G": (14, 17, 16, 23, 17, 17, 14), "H": (17, 17, 17, 31, 17, 17, 17),
    "I": (14, 4, 4, 4, 4, 4, 14),      "J": (7, 2, 2, 2, 18, 18, 12),
    "K": (17, 18, 20, 24, 20, 18, 17), "L": (16, 16, 16, 16, 16, 16, 31),
    "M": (17, 27, 21, 21, 17, 17, 17), "N": (17, 25, 21, 19, 17, 17, 17),
    "O": (14, 17, 17, 17, 17, 17, 14), "P": (30, 17, 17, 30, 16, 16, 16),
    "Q": (14, 17, 17, 17, 21, 18, 13), "R": (30, 17, 17, 30, 20, 18, 17),
    "S": (15, 16, 16, 14, 1, 1, 30),   "T": (31, 4, 4, 4, 4, 4, 4),
    "U": (17, 17, 17, 17, 17, 17, 14), "V": (17, 17, 17, 17, 17, 10, 4),
    "W": (17, 17, 17, 21, 21, 27, 17), "X": (17, 17, 10, 4, 10, 17, 17),
    "Y": (17, 17, 10, 4, 4, 4, 4),     "Z": (31, 1, 2, 4, 8, 16, 31),
    ".": (0, 0, 0, 0, 0, 12, 12),      "-": (0, 0, 0, 31, 0, 0, 0),
    "_": (0, 0, 0, 0, 0, 0, 31),       ":": (0, 4, 0, 0, 0, 4, 0),
    "#": (10, 31, 10, 10, 31, 10, 0),  "%": (25, 26, 4, 4, 11, 19, 0),
    "/": (1, 2, 4, 4, 8, 16, 0),       "$": (4, 15, 20, 14, 5, 30, 4),
    " ": (0, 0, 0, 0, 0, 0, 0),
}


def validate_annotate(raw):
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > 6:
        raise ValueError("annotate must be a list of 1-6 overlay kinds")
    out = []
    for item in raw:
        key = str(item or "").strip().lower()
        if key not in SUPPORTED_ANNOTATIONS:
            raise ValueError(f"annotate item {item!r} must be one of {sorted(SUPPORTED_ANNOTATIONS)}")
        if key not in out:
            out.append(key)
    return out


def validate_crop(raw):
    if raw is None:
        return None
    if isinstance(raw, str):
        text = raw.strip()
        m = _GRID_CELL_RE.fullmatch(text)
        if m:
            return {"grid": text.upper()}
        mh = _HOTSPOT_RE.fullmatch(text)
        if mh:
            return {"hotspot": int(mh.group(1) or 1)}
        raise ValueError("crop string must be a 4x4 grid cell ('A1'-'D4') or 'HOTSPOT' ('HOTSPOT:1'-'HOTSPOT:3')")
    if not isinstance(raw, dict):
        raise ValueError("crop must be a grid cell ('B2'), 'HOTSPOT', or object {target?, grid?, hotspot?, pad?}")
    extra = sorted(set(raw) - {"grid", "target", "hotspot", "pad"})
    if extra:
        raise ValueError(f"crop contains unsupported field(s): {extra}")
    out = {}
    if "grid" in raw and raw["grid"] is not None:
        m = _GRID_CELL_RE.fullmatch(str(raw["grid"]).strip())
        if not m:
            raise ValueError("crop.grid must be a 4x4 cell from A1 to D4")
        out["grid"] = str(raw["grid"]).strip().upper()
    if "target" in raw and raw["target"] is not None:
        out["target"] = str(raw["target"]).strip()
    if "hotspot" in raw and raw["hotspot"] is not None:
        rank = raw["hotspot"]
        if type(rank) is not int or not (1 <= rank <= 3):
            raise ValueError("crop.hotspot must be an integer from 1 to 3")
        out["hotspot"] = rank
    if "hotspot" in out and ("grid" in out or "target" in out):
        raise ValueError("crop.hotspot cannot be combined with crop.grid or crop.target")
    if "pad" in raw and raw["pad"] is not None:
        raw_pad = raw["pad"]
        if type(raw_pad) not in (int, float) or not (0.0 <= raw_pad <= 0.45) or (type(raw_pad) is float and not math.isfinite(raw_pad)):
            raise ValueError("crop.pad must be a finite number between 0.0 and 0.45")
        out["pad"] = float(raw_pad)
    if not out or not any(k in out for k in ("grid", "target", "hotspot")):
        raise ValueError("crop requires 'grid' ('A1'-'D4'), 'target', or 'hotspot' (1-3)")
    return out


def grid_cell_to_region(cell):
    """Map 'A1'..'D4' (col A-D left->right, row 1-4 top->bottom) to [left, top, right, bottom]."""
    m = _GRID_CELL_RE.fullmatch(str(cell or "").strip())
    if not m:
        raise ValueError(f"Invalid grid cell: {cell!r}")
    col = ord(m.group(1).upper()) - ord("A")
    row = int(m.group(2)) - 1
    return [col * 0.25, row * 0.25, (col + 1) * 0.25, (row + 1) * 0.25]


def _project_point(pt3, view_mat, proj_mat, width, height):
    """Project world [x, y, z] -> (px, py, ndc_z) in top-left image pixel coordinates, or None."""
    vx = view_mat[0][0] * pt3[0] + view_mat[0][1] * pt3[1] + view_mat[0][2] * pt3[2] + view_mat[0][3]
    vy = view_mat[1][0] * pt3[0] + view_mat[1][1] * pt3[1] + view_mat[1][2] * pt3[2] + view_mat[1][3]
    vz = view_mat[2][0] * pt3[0] + view_mat[2][1] * pt3[1] + view_mat[2][2] * pt3[2] + view_mat[2][3]
    vw = view_mat[3][0] * pt3[0] + view_mat[3][1] * pt3[1] + view_mat[3][2] * pt3[2] + view_mat[3][3]
    cx = proj_mat[0][0] * vx + proj_mat[0][1] * vy + proj_mat[0][2] * vz + proj_mat[0][3] * vw
    cy = proj_mat[1][0] * vx + proj_mat[1][1] * vy + proj_mat[1][2] * vz + proj_mat[1][3] * vw
    cz = proj_mat[2][0] * vx + proj_mat[2][1] * vy + proj_mat[2][2] * vz + proj_mat[2][3] * vw
    cw = proj_mat[3][0] * vx + proj_mat[3][1] * vy + proj_mat[3][2] * vz + proj_mat[3][3] * vw
    if abs(cw) < 1e-8 or cw < 0.0:
        return None
    nx, ny, nz = cx / cw, cy / cw, cz / cw
    if nz < -1.05 or nz > 1.05:
        return None
    px = (nx * 0.5 + 0.5) * width
    py = (0.5 - ny * 0.5) * height
    return px, py, nz


def _draw_line(img, x0, y0, x1, y1, color, thickness=1):
    h, w, _ = img.shape
    dx, dy = x1 - x0, y1 - y0
    steps = max(1, int(max(abs(dx), abs(dy))))
    for i in range(steps + 1):
        t = i / steps
        x = int(round(x0 + dx * t))
        y = int(round(y0 + dy * t))
        for oy in range(-thickness // 2, thickness // 2 + 1):
            for ox in range(-thickness // 2, thickness // 2 + 1):
                xx, yy = x + ox, y + oy
                if 0 <= xx < w and 0 <= yy < h:
                    img[yy, xx, :3] = color[:3]
                    if len(color) > 3 and img.shape[2] == 4:
                        img[yy, xx, 3] = 255


def _draw_text_pill(img, x, y, text, fg=(255, 255, 255), bg=(20, 24, 34)):
    h, w, _ = img.shape
    clean = str(text or "").upper()[:18]
    if not clean:
        return
    tw = len(clean) * 6 + 4
    th = 11
    x0 = max(2, min(w - tw - 2, int(x)))
    y0 = max(2, min(h - th - 2, int(y)))
    x1, y1 = min(w, x0 + tw), min(h, y0 + th)
    # Dark translucent pill background for legibility on any render
    img[y0:y1, x0:x1, :3] = ((img[y0:y1, x0:x1, :3].astype("uint16") * 3 + bg) // 4).astype("uint8")
    cx = x0 + 2
    for ch in clean:
        rows = _FONT_5X7.get(ch, _FONT_5X7[" "])
        for ry, bits in enumerate(rows):
            py = y0 + 2 + ry
            if not (0 <= py < h):
                continue
            for rx in range(5):
                if bits & (1 << (4 - rx)):
                    px = cx + rx
                    if 0 <= px < w:
                        img[py, px, :3] = fg
        cx += 6


def _collect_overlay_data(window, objects, annotations):
    """Collect 3D points/edges from live Blender scene for requested diagnostic overlays."""
    import bpy
    import bmesh
    import mathutils
    from mathutils.bvhtree import BVHTree
    from . import scene_queries

    depsgraph = window.view_layer.depsgraph
    objs = list(objects) if objects else [
        o for o in window.scene.objects if o.type == "MESH" and o.visible_get(view_layer=window.view_layer)
    ]
    data = {"labels": [], "dim_box": None, "bad_edges": [], "hit_edges": []}

    if "handles" in annotations:
        for obj in objs[:24]:
            ev = obj.evaluated_get(depsgraph)
            mw = ev.matrix_world
            corners = [mw @ mathutils.Vector(c) for c in ev.bound_box]
            ctr = sum(corners, mathutils.Vector((0, 0, 0))) / 8.0
            h_short = obj.name[:14]
            try:
                handle = scene_queries.object_handle(obj)
                if isinstance(handle, str):
                    h_short = f"{obj.name[:12]}"
            except Exception:  # noqa: BLE001
                pass
            data["labels"].append((tuple(ctr), h_short))

    if "dimensions" in annotations and objs:
        lo = [math.inf, math.inf, math.inf]
        hi = [-math.inf, -math.inf, -math.inf]
        for obj in objs:
            ev = obj.evaluated_get(depsgraph)
            mw = ev.matrix_world
            for c in ev.bound_box:
                wpt = mw @ mathutils.Vector(c)
                for i in range(3):
                    lo[i] = min(lo[i], float(wpt[i]))
                    hi[i] = max(hi[i], float(wpt[i]))
        if math.isfinite(lo[0]):
            data["dim_box"] = (lo, hi)

    if "non_manifold" in annotations:
        for obj in objs[:12]:
            if obj.type != "MESH":
                continue
            ev = obj.evaluated_get(depsgraph)
            me = ev.to_mesh()
            bm = bmesh.new()
            try:
                bm.from_mesh(me)
                bm.transform(ev.matrix_world)
                for e in bm.edges:
                    if not e.is_manifold:
                        data["bad_edges"].append((tuple(e.verts[0].co), tuple(e.verts[1].co)))
                        if len(data["bad_edges"]) >= 600:
                            break
            finally:
                bm.free()
                ev.to_mesh_clear()

    if "intersections" in annotations and len(objs) >= 2:
        meshes = [o for o in objs if o.type == "MESH"][:8]
        bvhs = []
        bms = []
        try:
            for obj in meshes:
                ev = obj.evaluated_get(depsgraph)
                me = ev.to_mesh()
                bm = bmesh.new()
                bm.from_mesh(me)
                bm.transform(ev.matrix_world)
                bm.faces.ensure_lookup_table()
                ev.to_mesh_clear()
                bms.append(bm)
                bvhs.append(BVHTree.FromBMesh(bm))
            for i in range(len(bvhs)):
                for j in range(i + 1, len(bvhs)):
                    pairs = bvhs[i].overlap(bvhs[j])
                    for fa, _fb in pairs[:120]:
                        face = bms[i].faces[fa]
                        verts = list(face.verts)
                        for k in range(len(verts)):
                            data["hit_edges"].append((tuple(verts[k].co), tuple(verts[(k + 1) % len(verts)].co)))
                            if len(data["hit_edges"]) >= 400:
                                break
        finally:
            for bm in bms:
                bm.free()
    return data


def apply_annotations_to_png(png_bytes, camera, annotations, *, window=None, objects=None, crop=None):
    """Apply diagnostic overlays and optional smart crop to encoded PNG bytes; returns new PNG bytes."""
    import numpy as np
    from .post_review_guide import _decode_png_bytes_rgba
    from .view_png import encode_png

    if not annotations and not crop:
        return png_bytes

    img = _decode_png_bytes_rgba(png_bytes).copy()
    height, width = int(img.shape[0]), int(img.shape[1])
    view_mat = camera.get("view_matrix")
    proj_mat = camera.get("projection_matrix")

    if annotations:
        overlay = _collect_overlay_data(window, objects, annotations) if window is not None else {}

        if "grid" in annotations:
            grid_col = (210, 225, 255)
            for idx in range(1, 4):
                gx = int(width * idx / 4)
                gy = int(height * idx / 4)
                _draw_line(img, gx, 0, gx, height - 1, grid_col, 1)
                _draw_line(img, 0, gy, width - 1, gy, grid_col, 1)
            for r in range(4):
                for c in range(4):
                    lbl = f"{chr(ord('A') + c)}{r + 1}"
                    _draw_text_pill(img, int(width * c / 4) + 4, int(height * r / 4) + 4, lbl, fg=(220, 235, 255))

        if "non_manifold" in annotations and view_mat and proj_mat:
            for p0, p1 in overlay.get("bad_edges") or ():
                a = _project_point(p0, view_mat, proj_mat, width, height)
                b = _project_point(p1, view_mat, proj_mat, width, height)
                if a and b:
                    _draw_line(img, a[0], a[1], b[0], b[1], (255, 30, 120), 2)

        if "intersections" in annotations and view_mat and proj_mat:
            for p0, p1 in overlay.get("hit_edges") or ():
                a = _project_point(p0, view_mat, proj_mat, width, height)
                b = _project_point(p1, view_mat, proj_mat, width, height)
                if a and b:
                    _draw_line(img, a[0], a[1], b[0], b[1], (255, 50, 30), 2)

        if "dimensions" in annotations and overlay.get("dim_box"):
            lo, hi = overlay["dim_box"]
            dx, dy, dz = hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]
            _draw_text_pill(img, 8, height - 20, f"{dx:.2f}X{dy:.2f}X{dz:.2f}M", fg=(120, 255, 180))

        if "handles" in annotations and view_mat and proj_mat:
            for pt3, label in overlay.get("labels") or ():
                proj = _project_point(pt3, view_mat, proj_mat, width, height)
                if proj and 0 <= proj[0] < width and 0 <= proj[1] < height:
                    _draw_text_pill(img, proj[0] - 18, proj[1] - 6, label, fg=(255, 240, 110))

        if "axes" in annotations and view_mat:
            # Project unit X/Y/Z basis directions through upper-left 3x3 of view_mat
            cx, cy, r_px = width - 38, height - 38, 24.0
            for vec, col, lbl in (((1, 0, 0), (255, 70, 70), "X"),
                                  ((0, 1, 0), (80, 240, 90), "Y"),
                                  ((0, 0, 1), (80, 160, 255), "Z")):
                ex = view_mat[0][0] * vec[0] + view_mat[0][1] * vec[1] + view_mat[0][2] * vec[2]
                ey = view_mat[1][0] * vec[0] + view_mat[1][1] * vec[1] + view_mat[1][2] * vec[2]
                tx, ty = cx + ex * r_px, cy - ey * r_px
                _draw_line(img, cx, cy, tx, ty, col, 2)
                _draw_text_pill(img, tx - 3, ty - 5, lbl, fg=col)

    if crop:
        region = None
        if crop.get("grid"):
            region = grid_cell_to_region(crop["grid"])
        elif crop.get("target") and window is not None and view_mat and proj_mat:
            import mathutils
            from . import scene_queries
            obj = None
            try:
                obj = scene_queries.resolve_object(window, crop["target"])
            except Exception:  # noqa: BLE001
                import bpy
                obj = bpy.data.objects.get(crop["target"])
            if obj is not None:
                ev = obj.evaluated_get(window.view_layer.depsgraph)
                mw = ev.matrix_world
                pts = [_project_point(tuple(mw @ mathutils.Vector(c)), view_mat, proj_mat, width, height) for c in ev.bound_box]
                pts = [p for p in pts if p is not None]
                if pts:
                    pad = float(crop.get("pad", 0.15))
                    xs = [p[0] / width for p in pts]
                    ys = [p[1] / height for p in pts]
                    region = [max(0.0, min(xs) - pad), max(0.0, min(ys) - pad),
                              min(1.0, max(xs) + pad), min(1.0, max(ys) + pad)]
        if region is not None:
            x0 = max(0, min(width - 16, int(round(region[0] * width))))
            y0 = max(0, min(height - 16, int(round(region[1] * height))))
            x1 = max(x0 + 16, min(width, int(round(region[2] * width))))
            y1 = max(y0 + 16, min(height, int(round(region[3] * height))))
            img = np.ascontiguousarray(img[y0:y1, x0:x1, :])
            height, width = img.shape[0], img.shape[1]

    rgba = np.ascontiguousarray(img)
    return encode_png(rgba.tobytes(), width, height, bottom_up=False)
