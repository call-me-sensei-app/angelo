# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Zero-GPU pure-NumPy Z-buffered orthographic software rasterizer for Hair Guide Cage 4-view sheets.

Guarantees identical head-local Front / Right Side / Back / Top-Down 4-view sheet generation across
macOS, Windows, and headless CPU-only Linux servers where Blender's GPU context is unavailable.
"""

import math

import bpy
from mathutils import Vector
import numpy as np

from . import guide_cage_scene as gcsn
from .guide_cage_spec import HAIR_GUIDE_ROLE_PROP


def _mat_rgb(obj, fallback=(0.82, 0.83, 0.86)):
    mats = getattr(obj.data, "materials", None)
    if mats and mats[0] is not None:
        m = mats[0]
        nt = getattr(m, "node_tree", None)
        if nt is not None:
            bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if bsdf is not None:
                c = bsdf.inputs["Base Color"].default_value
                return np.array([float(c[0]), float(c[1]), float(c[2])], dtype=np.float32)
        dc = getattr(m, "diffuse_color", None)
        if dc is not None:
            return np.array([float(dc[0]), float(dc[1]), float(dc[2])], dtype=np.float32)
    return np.array(fallback, dtype=np.float32)


def _extract_scene_renderables(root_obj, head_obj=None, show_head=True, owner_label=None, scene=None):
    """Collect evaluated world-space triangle meshes & guide curve polylines (POLY & BEZIER)."""
    objs = gcsn.owned_children_in_scene(root_obj, scene, owner_label)
    if show_head and head_obj is not None and head_obj.type == "MESH":
        objs.insert(0, head_obj)

    meshes = []
    curves = []
    deps = bpy.context.evaluated_depsgraph_get() if getattr(bpy, "context", None) else None

    for o in objs:
        if o is None or o.hide_viewport:
            continue
        role = str(o.get(HAIR_GUIDE_ROLE_PROP) or "")
        # Inspection renders include guide/roots/ghost helpers even though they are hide_render=True for F12
        if o.hide_render and role not in ("guide", "roots", "baseline_ghost"):
            continue
        rgb = _mat_rgb(o)

        if o.type == "MESH" and o.data is not None and len(o.data.polygons) > 0:
            ev = o.evaluated_get(deps) if deps is not None else o
            mw = ev.matrix_world
            me = ev.to_mesh() if deps is not None else o.data
            try:
                me.calc_loop_triangles()
                if not me.loop_triangles:
                    continue
                verts = np.array([tuple(mw @ v.co) for v in me.vertices], dtype=np.float64)
                tris = np.array([tuple(t.vertices) for t in me.loop_triangles], dtype=np.int32)
                vcol = None
                ca = me.color_attributes.get("angelo_salon_dye")
                if ca is not None and ca.domain == "POINT" and len(ca.data) == len(me.vertices):
                    raw = np.empty(len(me.vertices) * 4, dtype=np.float32)
                    ca.data.foreach_get("color", raw)
                    vcol = raw.reshape(-1, 4)[:, :3]
                meshes.append({
                    "verts": verts, "tris": tris, "rgb": rgb,
                    "vcol": vcol, "is_roots": (role == "roots"),
                })
            finally:
                if deps is not None:
                    ev.to_mesh_clear()
        elif o.type == "CURVE" and o.data is not None:
            mw = o.matrix_world
            is_ghost = (role == "baseline_ghost")
            for sp in o.data.splines:
                if sp.type == "BEZIER":
                    pts = [tuple(mw @ p.co) for p in sp.bezier_points]
                else:
                    pts = [tuple(mw @ Vector(p.co[:3])) for p in sp.points]
                if len(pts) >= 2:
                    curves.append({
                        "pts": np.asarray(pts, dtype=np.float64),
                        "rgb": rgb,
                        "is_ghost": is_ghost,
                    })
    return meshes, curves


def view_basis(name, *, head_frame=None):
    """Return head-local orthonormal (right, up, view_toward_camera) vectors for each quadrant."""
    if head_frame is not None:
        r_h = np.asarray(head_frame.right, dtype=np.float64)
        f_h = np.asarray(head_frame.forward, dtype=np.float64)
        u_h = np.asarray(head_frame.up, dtype=np.float64)
    else:
        r_h = np.array([1.0, 0.0, 0.0], dtype=np.float64)
        f_h = np.array([0.0, -1.0, 0.0], dtype=np.float64)
        u_h = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    if name == "FRONT":
        return r_h, u_h, f_h
    if name == "RIGHT":
        return -f_h, u_h, r_h
    if name == "BACK":
        return -r_h, u_h, -f_h
    # TOP: character front (+forward) faces bottom of tile, back (-forward) faces top, +right to right
    return r_h, -f_h, u_h


def _raster_triangles(img, zbuf, verts, tris, rgb, vcol, center, r_ax, u_ax, f_ax, ortho_scale, tile, is_roots):
    rel = verts - center[None, :]
    px = ((rel @ r_ax) / ortho_scale + 0.5) * tile
    py = ((rel @ u_ax) / ortho_scale + 0.5) * tile
    pz = rel @ f_ax

    v0 = verts[tris[:, 0]]
    v1 = verts[tris[:, 1]]
    v2 = verts[tris[:, 2]]
    fn = np.cross(v1 - v0, v2 - v0)
    fn_len = np.linalg.norm(fn, axis=1, keepdims=True)
    ok_n = fn_len[:, 0] > 1e-10
    if not np.any(ok_n):
        return
    tris = tris[ok_n]
    fn = fn[ok_n] / fn_len[ok_n]

    key_dir = r_ax * 0.35 + u_ax * 0.55 + f_ax * 0.76
    key_dir /= max(float(np.linalg.norm(key_dir)), 1e-8)
    ndotl = np.abs(fn @ key_dir)
    shade = (0.42 + 0.58 * ndotl).astype(np.float32)

    if vcol is not None:
        tri_col = ((vcol[tris[:, 0]] + vcol[tris[:, 1]] + vcol[tris[:, 2]]) / 3.0) * shade[:, None]
    else:
        tri_col = rgb[None, :] * shade[:, None]
    tri_col = np.clip(tri_col, 0.0, 1.0)

    x0, y0, z0 = px[tris[:, 0]], py[tris[:, 0]], pz[tris[:, 0]]
    x1, y1, z1 = px[tris[:, 1]], py[tris[:, 1]], pz[tris[:, 1]]
    x2, y2, z2 = px[tris[:, 2]], py[tris[:, 2]], pz[tris[:, 2]]

    area = (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)
    idxs = np.where(np.abs(area) > 1e-4)[0]
    z_bias = 0.008 if is_roots else 0.0

    for i in idxs:
        ax, ay, az = float(x0[i]), float(y0[i]), float(z0[i])
        bx, by, bz = float(x1[i]), float(y1[i]), float(z1[i])
        cx, cy, cz = float(x2[i]), float(y2[i]), float(z2[i])
        min_x = max(0, int(math.floor(min(ax, bx, cx))))
        max_x = min(tile - 1, int(math.ceil(max(ax, bx, cx))))
        min_y = max(0, int(math.floor(min(ay, by, cy))))
        max_y = min(tile - 1, int(math.ceil(max(ay, by, cy))))
        if min_x > max_x or min_y > max_y:
            continue
        inv_a = 1.0 / float(area[i])
        gx = np.arange(min_x, max_x + 1, dtype=np.float64)[None, :] + 0.5
        gy = np.arange(min_y, max_y + 1, dtype=np.float64)[:, None] + 0.5
        w0 = ((bx - gx) * (cy - gy) - (by - gy) * (cx - gx)) * inv_a
        w1 = ((cx - gx) * (ay - gy) - (cy - gy) * (ax - gx)) * inv_a
        w2 = 1.0 - w0 - w1
        inside = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
        if not np.any(inside):
            continue
        z_interp = w0 * az + w1 * bz + w2 * cz + z_bias
        sub_z = zbuf[min_y:max_y + 1, min_x:max_x + 1]
        hit = inside & (z_interp > sub_z)
        if np.any(hit):
            sub_z[hit] = z_interp[hit]
            img[min_y:max_y + 1, min_x:max_x + 1][hit] = tri_col[i]


def _raster_curves(img, zbuf, curves, center, r_ax, u_ax, f_ax, ortho_scale, tile):
    rad_main = max(1, int(round(tile / 210.0)))
    rad_ghost = max(1, int(round(tile / 340.0)))
    for c in curves:
        pts = c["pts"]
        rel = pts - center[None, :]
        px = ((rel @ r_ax) / ortho_scale + 0.5) * tile
        py = ((rel @ u_ax) / ortho_scale + 0.5) * tile
        pz = rel @ f_ax
        is_ghost = bool(c["is_ghost"])
        col = c["rgb"]
        rad = rad_ghost if is_ghost else rad_main
        alpha = 0.42 if is_ghost else 1.0
        z_bias = 0.002 if is_ghost else 0.005

        for k in range(len(pts) - 1):
            x0, y0, z0 = float(px[k]), float(py[k]), float(pz[k])
            x1, y1, z1 = float(px[k + 1]), float(py[k + 1]), float(pz[k + 1])
            steps = max(2, int(math.ceil(math.hypot(x1 - x0, y1 - y0) * 1.4)))
            ts = np.linspace(0.0, 1.0, steps)
            xs = np.round(x0 + (x1 - x0) * ts).astype(np.int32)
            ys = np.round(y0 + (y1 - y0) * ts).astype(np.int32)
            zs = z0 + (z1 - z0) * ts + z_bias
            for dx in range(-rad, rad + 1):
                for dy in range(-rad, rad + 1):
                    if dx * dx + dy * dy > rad * rad + 1:
                        continue
                    xx = xs + dx
                    yy = ys + dy
                    ok = (xx >= 0) & (xx < tile) & (yy >= 0) & (yy < tile)
                    if not np.any(ok):
                        continue
                    xx, yy, zz = xx[ok], yy[ok], zs[ok]
                    vis = zz >= zbuf[yy, xx]
                    if not np.any(vis):
                        continue
                    xx, yy, zz = xx[vis], yy[vis], zz[vis]
                    if alpha >= 0.99:
                        zbuf[yy, xx] = zz
                        img[yy, xx] = col
                    else:
                        img[yy, xx] = img[yy, xx] * (1.0 - alpha) + col * alpha


def render_4view_software(root_obj, head_obj, *, center_vec, ortho_scale, tile, show_head=True, head_frame=None, owner_label=None, scene=None):
    """Render all 4 orthographic views (FRONT, RIGHT, BACK, TOP) on CPU using pure NumPy."""
    meshes, curves = _extract_scene_renderables(root_obj, head_obj, show_head=show_head, owner_label=owner_label, scene=scene)
    center = np.array([float(center_vec.x), float(center_vec.y), float(center_vec.z)], dtype=np.float64)
    bg = np.array([0.94, 0.95, 0.97], dtype=np.float32)
    tiles = {}
    for name in ("FRONT", "RIGHT", "BACK", "TOP"):
        r_ax, u_ax, f_ax = view_basis(name, head_frame=head_frame)
        img = np.broadcast_to(bg, (tile, tile, 3)).copy()
        zbuf = np.full((tile, tile), -1e9, dtype=np.float64)
        for m in meshes:
            _raster_triangles(
                img, zbuf, m["verts"], m["tris"], m["rgb"], m["vcol"],
                center, r_ax, u_ax, f_ax, float(ortho_scale), tile, m["is_roots"],
            )
        _raster_curves(img, zbuf, curves, center, r_ax, u_ax, f_ax, float(ortho_scale), tile)
        rgba = np.ones((tile, tile, 4), dtype=np.float32)
        rgba[:, :, :3] = img
        tiles[name] = rgba
    return tiles
