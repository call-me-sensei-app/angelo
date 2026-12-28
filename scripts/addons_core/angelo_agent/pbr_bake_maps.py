# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""UV support-map baking (Curvature, AO, Thickness, Material-ID) and image helpers for 3D PBR Painting."""

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

from . import color_spaces
from .pbr_paint_spec import PBR_STACK_PROP, default_pbr_stack
import json


def load_pbr_stack(obj):
    raw = (obj.data.get(PBR_STACK_PROP) if obj.data is not None else None) or obj.get(PBR_STACK_PROP)
    if isinstance(raw, str) and raw.strip():
        try:
            data = json.loads(raw)
            if isinstance(data, dict) and isinstance(data.get("layers"), list):
                return data
        except ValueError:
            pass
    return default_pbr_stack()


def save_pbr_stack(obj, stack):
    raw = json.dumps(stack)
    obj[PBR_STACK_PROP] = raw
    if obj.data is not None:
        obj.data[PBR_STACK_PROP] = raw


def ensure_uv_map(obj):
    if obj.data.uv_layers:
        return obj.data.uv_layers.active
    uv = obj.data.uv_layers.new(name="UVMap")
    obj.data.uv_layers.active = uv
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    uv_lay = bm.loops.layers.uv.verify()
    pts = [v.co for v in bm.verts]
    if pts:
        mn = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
        mx = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
        span = Vector((max(1e-4, mx.x - mn.x), max(1e-4, mx.y - mn.y), max(1e-4, mx.z - mn.z)))
        for face in bm.faces:
            n = face.normal
            ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
            for loop in face.loops:
                p = loop.vert.co
                if az >= ax and az >= ay:
                    u, v = (p.x - mn.x) / span.x, (p.y - mn.y) / span.y
                elif ax >= ay:
                    u, v = (p.y - mn.y) / span.y, (p.z - mn.z) / span.z
                else:
                    u, v = (p.x - mn.x) / span.x, (p.z - mn.z) / span.z
                loop[uv_lay].uv = (0.05 + 0.90 * u, 0.05 + 0.90 * v)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return obj.data.uv_layers.active


def _track(context, block):
    if context is not None and hasattr(context, "track_id") and block is not None:
        context.track_id(block)
        if getattr(block, "node_tree", None) is not None:
            context.owned_ids.add(block.node_tree)
    return block


def save_image_data(name, rgba_hw4, non_color=False, context=None, *, pack=True):
    h, w, _ = rgba_hw4.shape
    img = bpy.data.images.get(name)
    owned = getattr(context, "owned_ids", ()) if context is not None else ()
    if context is not None and hasattr(context, "track_id"):
        if img is not None and img in owned and (img.size[0] != w or img.size[1] != h):
            if hasattr(context, "untrack_id"):
                context.untrack_id(img)
            elif hasattr(context, "owned_ids"):
                context.owned_ids.discard(img)
            bpy.data.images.remove(img)
            img = None
        if img is None or img not in owned:
            img = _track(context, bpy.data.images.new(name, width=w, height=h, alpha=True, float_buffer=False))
    elif img is None or img.size[0] != w or img.size[1] != h:
        if img is not None:
            bpy.data.images.remove(img)
        img = bpy.data.images.new(name, width=w, height=h, alpha=True, float_buffer=False)
    if non_color:
        color_spaces.mark_stored(img.colorspace_settings)
    else:
        color_spaces.mark_srgb(img.colorspace_settings)
    img.pixels.foreach_set(np.clip(rgba_hw4, 0.0, 1.0).astype(np.float32).ravel())
    if pack:
        img.pack()
    return img


def load_image_hw4(name, w, h, default_rgba=(0.0, 0.0, 0.0, 0.0)):
    img = bpy.data.images.get(name)
    if img is None or img.size[0] != w or img.size[1] != h:
        buf = np.empty((h, w, 4), dtype=np.float32)
        buf[..., :] = default_rgba
        return buf
    flat = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(flat)
    return flat.reshape((h, w, 4))


def rasterize_vertex_scalar_to_uv(obj, vert_vals, res, face_colors=None):
    w = h = int(res)
    out = np.zeros((h, w, 4), dtype=np.float32)
    cov = np.zeros((h, w), dtype=bool)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    bmesh.ops.triangulate(bm, faces=list(bm.faces))
    uv_lay = bm.loops.layers.uv.active
    if uv_lay is not None:
        for f in bm.faces:
            loops = f.loops
            uvs = [(float(l[uv_lay].uv.x) * (w - 1), float(l[uv_lay].uv.y) * (h - 1)) for l in loops]
            xs, ys = [p[0] for p in uvs], [p[1] for p in uvs]
            x0, x1 = max(0, int(np.floor(min(xs)))), min(w - 1, int(np.ceil(max(xs))))
            y0, y1 = max(0, int(np.floor(min(ys)))), min(h - 1, int(np.ceil(max(ys))))
            if x1 < x0 or y1 < y0:
                continue
            (ax, ay), (bx, by), (cx, cy) = uvs[0], uvs[1], uvs[2]
            denom = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
            if abs(denom) < 1e-8:
                continue
            inv_d = 1.0 / denom
            gx, gy = np.meshgrid(np.arange(x0, x1 + 1, dtype=np.float32), np.arange(y0, y1 + 1, dtype=np.float32))
            w0 = ((by - cy) * (gx - cx) + (cx - bx) * (gy - cy)) * inv_d
            w1 = ((cy - ay) * (gx - cx) + (ax - cx) * (gy - cy)) * inv_d
            w2 = 1.0 - w0 - w1
            inside = (w0 >= -0.02) & (w1 >= -0.02) & (w2 >= -0.02)
            if not np.any(inside):
                continue
            sub_cov = cov[y0:y1 + 1, x0:x1 + 1]
            mask = inside & (~sub_cov)
            if face_colors is not None:
                c = face_colors[f.material_index % len(face_colors)]
                out[y0:y1 + 1, x0:x1 + 1, :3][mask] = c[:3]
                out[y0:y1 + 1, x0:x1 + 1, 3][mask] = 1.0
            else:
                v0, v1, v2 = (float(vert_vals[l.vert.index]) for l in loops)
                vals = np.clip(w0 * v0 + w1 * v1 + w2 * v2, 0.0, 1.0)
                for ch in range(3):
                    out[y0:y1 + 1, x0:x1 + 1, ch][mask] = vals[mask]
                out[y0:y1 + 1, x0:x1 + 1, 3][mask] = 1.0
            sub_cov |= inside
    bm.free()
    for _ in range(2):
        if not np.any(~cov):
            break
        pc = np.pad(cov, 1, mode="constant", constant_values=False)
        po = np.pad(out, ((1, 1), (1, 1), (0, 0)), mode="edge")
        h, w = cov.shape
        for sy, sx in ((0, 1), (2, 1), (1, 0), (1, 2)):
            sc = pc[sy:sy + h, sx:sx + w]
            so = po[sy:sy + h, sx:sx + w]
            take = (~cov) & sc
            if np.any(take):
                out[take] = so[take]
                cov |= take
    out[~cov, 3] = 1.0
    return out


def rasterize_vertex_vec3_to_uv(obj, vert_vec3, res):
    """Rasterize per-vertex float32 (N, 3) vectors (e.g. world position or normal) into UV space (H, W, 3)."""
    w = h = int(res)
    out = np.zeros((h, w, 3), dtype=np.float32)
    cov = np.zeros((h, w), dtype=bool)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.verts.ensure_lookup_table()
    bm.verts.index_update()
    bm.faces.ensure_lookup_table()
    bmesh.ops.triangulate(bm, faces=list(bm.faces))
    uv_lay = bm.loops.layers.uv.active
    if uv_lay is not None:
        for f in bm.faces:
            loops = f.loops
            uvs = [(float(l[uv_lay].uv.x) * (w - 1), float(l[uv_lay].uv.y) * (h - 1)) for l in loops]
            xs, ys = [p[0] for p in uvs], [p[1] for p in uvs]
            x0, x1 = max(0, int(np.floor(min(xs)))), min(w - 1, int(np.ceil(max(xs))))
            y0, y1 = max(0, int(np.floor(min(ys)))), min(h - 1, int(np.ceil(max(ys))))
            if x1 < x0 or y1 < y0:
                continue
            (ax, ay), (bx, by), (cx, cy) = uvs[0], uvs[1], uvs[2]
            denom = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
            if abs(denom) < 1e-8:
                continue
            inv_d = 1.0 / denom
            gx, gy = np.meshgrid(np.arange(x0, x1 + 1, dtype=np.float32), np.arange(y0, y1 + 1, dtype=np.float32))
            w0 = ((by - cy) * (gx - cx) + (cx - bx) * (gy - cy)) * inv_d
            w1 = ((cy - ay) * (gx - cx) + (ax - cx) * (gy - cy)) * inv_d
            w2 = 1.0 - w0 - w1
            inside = (w0 >= -0.02) & (w1 >= -0.02) & (w2 >= -0.02)
            if not np.any(inside):
                continue
            sub_cov = cov[y0:y1 + 1, x0:x1 + 1]
            mask = inside & (~sub_cov)
            p0, p1, p2 = (vert_vec3[l.vert.index] for l in loops)
            for ch in range(3):
                vals = w0 * float(p0[ch]) + w1 * float(p1[ch]) + w2 * float(p2[ch])
                out[y0:y1 + 1, x0:x1 + 1, ch][mask] = vals[mask]
            sub_cov |= inside
    bm.free()
    return out


_TRIPLANAR_CACHE = {}  # (uid, name, nv, np, mw_key, res) -> (world_pos, world_nrm)


def bake_triplanar_world_maps(obj, res):
    """Lazily rasterize (and LRU-cache) world-space position & normal UV maps for seam-free Triplanar layers."""
    ensure_uv_map(obj)
    n_v = len(obj.data.vertices)
    if n_v == 0:
        return None, None
    n_p = len(obj.data.polygons)
    mw = np.array(obj.matrix_world, dtype=np.float32)
    mw_key = tuple(round(float(v), 5) for v in mw.ravel())
    cache_key = (getattr(obj, "session_uid", id(obj)), obj.name, n_v, n_p, mw_key, int(res))
    cached = _TRIPLANAR_CACHE.get(cache_key)
    if cached is not None:
        return cached
    co = np.empty((n_v, 3), dtype=np.float32)
    no = np.empty((n_v, 3), dtype=np.float32)
    obj.data.vertices.foreach_get("co", co.ravel())
    obj.data.vertices.foreach_get("normal", no.ravel())
    wpos = co @ mw[:3, :3].T + mw[:3, 3]
    # Inverse-transpose normal matrix preserves exact surface normals under non-uniform object scaling.
    m3 = mw[:3, :3].astype(np.float64)
    try:
        nrm_mat = np.linalg.inv(m3).T.astype(np.float32)
    except np.linalg.LinAlgError:
        nrm_mat = np.linalg.pinv(m3).T.astype(np.float32)
    wnrm = no @ nrm_mat.T
    wnrm_len = np.maximum(1e-6, np.linalg.norm(wnrm, axis=1, keepdims=True))
    wnrm = wnrm / wnrm_len
    maps = (rasterize_vertex_vec3_to_uv(obj, wpos, res), rasterize_vertex_vec3_to_uv(obj, wnrm, res))
    if len(_TRIPLANAR_CACHE) >= 4:
        _TRIPLANAR_CACHE.pop(next(iter(_TRIPLANAR_CACHE)))
    _TRIPLANAR_CACHE[cache_key] = maps
    return maps


def bake_support_maps(obj, resolution=256, context=None):
    """Bake Curvature, AO, Thickness, and Material-ID maps cleanly onto UV texture images."""
    ensure_uv_map(obj)
    res = int(resolution)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.verts.ensure_lookup_table()
    bm.verts.index_update()
    bm.normal_update()

    n_v = len(bm.verts)
    curv = np.full(n_v, 0.5, dtype=np.float32)
    ao = np.full(n_v, 1.0, dtype=np.float32)
    thick = np.full(n_v, 1.0, dtype=np.float32)
    world_up = np.full(n_v, 0.5, dtype=np.float32)
    mw_rot = obj.matrix_world.to_3x3().inverted_safe().transposed()

    for v in bm.verts:
        wn = (mw_rot @ v.normal)
        if wn.length > 1e-6:
            wn.normalize()
        world_up[v.index] = float(np.clip(wn.z * 0.5 + 0.5, 0.0, 1.0))
        if v.link_edges:
            concavity = 0.0
            for e in v.link_edges:
                ov = e.other_vert(v)
                dv = ov.co - v.co
                el = dv.length
                if el > 1e-6:
                    concavity -= dv.dot(v.normal) / el
            curv[v.index] = float(np.clip(0.5 + concavity * 0.45 / max(1, len(v.link_edges)), 0.0, 1.0))

    # v3.1.0: Single shared NativeBvh for both AO + Thickness (avoids duplicate BVH build/teardown).
    native_ok = False
    try:
        from .bake_maps_dirty import bake_vertex_ao_native
        from .deformable_bvh_bridge import try_create_native_bvh

        mesh = obj.data
        mesh.calc_loop_triangles()
        nt = len(mesh.loop_triangles)
        if nt > 0:
            v_co = np.empty(n_v * 3, dtype=np.float32)
            mesh.vertices.foreach_get("co", v_co)
            v_co = v_co.reshape(n_v, 3)
            v_no = np.empty(n_v * 3, dtype=np.float32)
            mesh.vertices.foreach_get("normal", v_no)
            v_no = v_no.reshape(n_v, 3)
            tris = np.empty(nt * 3, dtype=np.int32)
            mesh.loop_triangles.foreach_get("vertices", tris)
            nbvh = try_create_native_bvh(v_co, tris.reshape(nt, 3))
            if nbvh is not None:
                try:
                    ao_nat = bake_vertex_ao_native(obj, samples=8, ao_distance=0.65, bvh=nbvh)
                    if ao_nat is not None and len(ao_nat) == n_v:
                        ao = np.clip(ao_nat, 0.05, 1.0)
                        tres = nbvh.raycast_batch(v_co - v_no * 1e-3, -v_no, max_dist=2.0)
                        if tres is not None:
                            t_dist, t_tri = tres[2], tres[3]
                            thick = np.where(t_tri >= 0, np.clip(t_dist / 0.5, 0.0, 1.0), 1.0).astype(np.float32)
                            native_ok = True
                finally:
                    nbvh.close()
    except Exception:
        native_ok = False

    if not native_ok:
        bvh = BVHTree.FromBMesh(bm)
        for v in bm.verts:
            n = v.normal.normalized() if v.normal.length > 1e-6 else Vector((0, 0, 1))
            t1 = n.orthogonal().normalized()
            t2 = n.cross(t1).normalized()
            rays = (n, (n + t1 * 0.6).normalized(), (n - t1 * 0.6).normalized(),
                    (n + t2 * 0.6).normalized(), (n - t2 * 0.6).normalized())
            occ = 0.0
            for rd in rays:
                loc, _hn, _hi, dist = bvh.ray_cast(v.co + n * 1e-3, rd, 0.65)
                if loc is not None and dist < 0.65:
                    occ += (1.0 - dist / 0.65)
            ao[v.index] = float(np.clip(1.0 - occ / len(rays), 0.05, 1.0))
            _l, _n, _i, tdist = bvh.ray_cast(v.co - n * 1e-3, -n, 2.0)
            thick[v.index] = float(np.clip((tdist / 0.5) if tdist is not None else 1.0, 0.0, 1.0))
    bm.free()

    mat_palette = [
        (0.88, 0.28, 0.24), (0.24, 0.72, 0.86), (0.36, 0.82, 0.34),
        (0.92, 0.74, 0.22), (0.68, 0.42, 0.88), (0.94, 0.48, 0.22),
    ]
    base = obj.name[:24]
    names = {
        "CURVATURE": save_image_data(f"{base}_AngeloCurvature", rasterize_vertex_scalar_to_uv(obj, curv, res), non_color=True, context=context).name,
        "AO": save_image_data(f"{base}_AngeloAO", rasterize_vertex_scalar_to_uv(obj, ao, res), non_color=True, context=context).name,
        "THICKNESS": save_image_data(f"{base}_AngeloThickness", rasterize_vertex_scalar_to_uv(obj, thick, res), non_color=True, context=context).name,
        "WORLD_UP": save_image_data(f"{base}_AngeloWorldUp", rasterize_vertex_scalar_to_uv(obj, world_up, res), non_color=True, context=context).name,
        "MATERIAL_ID": save_image_data(f"{base}_AngeloMatID", rasterize_vertex_scalar_to_uv(obj, curv, res, face_colors=mat_palette), non_color=False, context=context).name,
    }

    stack = load_pbr_stack(obj)
    stack["resolution"] = res
    stack["support_maps"] = names
    save_pbr_stack(obj, stack)
    return names
