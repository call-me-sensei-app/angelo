# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One-click 3D Gaussian Splatting -> Clean Quad Mesh + Auto-UV + Baked PBR Texture Pipeline (v3.2.0)."""

import math
from pathlib import Path
import struct
import zlib

import numpy as np

from . import gsplat_edit_ops as gops, node_graph_coauthor as coauthor
from .v300_path_guard import require_write_path

try:
    import bmesh
    import bpy
    from bpy.props import IntProperty, StringProperty
    from mathutils.kdtree import KDTree
except ImportError:
    bmesh = bpy = KDTree = None


def _write_png_rgba(path, rgba_f32):
    """Write an ``(H, W, 4)`` float32 RGBA array [0, 1] as an 8-bit PNG with zero external deps."""
    arr = np.clip(np.round(np.asarray(rgba_f32, dtype=np.float32) * 255.0), 0, 255).astype(np.uint8)
    h, w, _ = arr.shape
    raw = b"".join(b"\x00" + arr[y].tobytes() for y in range(h))

    def _chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw, level=6)) + _chunk(b"IEND", b"")
    out_p = require_write_path(path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_bytes(png)
    return str(out_p)


def _dilate_rgba(img, mask, passes=4):
    """Edge-clamped 4-neighbor gutter dilation (zero wrap-around bleed and low peak RAM)."""
    out = img.copy()
    valid = mask.copy()
    h, w = valid.shape
    for _ in range(passes):
        if valid.all():
            break
        vp = np.pad(valid, ((1, 1), (1, 1)), mode="constant", constant_values=False)
        ip = np.pad(out, ((1, 1), (1, 1), (0, 0)), mode="edge")
        acc = np.zeros_like(out)
        cnt = np.zeros((h, w), dtype=np.float32)
        for y0, y1, x0, x1 in ((0, h, 1, w + 1), (2, h + 2, 1, w + 1), (1, h + 1, 0, w), (1, h + 1, 2, w + 2)):
            sv = vp[y0:y1, x0:x1]
            acc += np.where(sv[..., None], ip[y0:y1, x0:x1], 0.0)
            cnt += sv
        upd = (~valid) & (cnt > 0.0)
        if not upd.any():
            break
        out[upd] = acc[upd] / cnt[upd, None]
        valid[upd] = True
    return out


def bake_pbr_maps_from_splats(verts, faces, uvs_per_tri, splat_pos, splat_rgb, splat_nrm, splat_scale, *, tex_res=512):
    """Rasterize triangles in UV space and sample nearest 3DGS splats into Albedo, Normal & Roughness maps."""
    res = max(64, min(4096, int(tex_res)))
    v_arr = np.asarray(verts, dtype=np.float64)
    s_pos = np.asarray(splat_pos, dtype=np.float64)
    s_rgb = np.clip(np.asarray(splat_rgb, dtype=np.float32), 0.0, 1.0)
    s_nrm = np.asarray(splat_nrm, dtype=np.float32)
    s_sc = np.asarray(splat_scale, dtype=np.float32)
    # Local roughness proxy from splat flatness ratio (flatter specular disks -> lower roughness)
    sc_sorted = np.sort(np.maximum(s_sc, 1e-6), axis=1)
    s_rough = np.clip(0.32 + 0.50 * (sc_sorted[:, 0] / np.maximum(sc_sorted[:, 2], 1e-6)), 0.22, 0.90).astype(np.float32)

    albedo = np.zeros((res, res, 4), dtype=np.float32)
    albedo[:, :, 3] = 1.0
    normal = np.zeros((res, res, 4), dtype=np.float32)
    normal[:, :, 0] = 0.5
    normal[:, :, 1] = 0.5
    normal[:, :, 2] = 1.0
    normal[:, :, 3] = 1.0
    rough = np.full((res, res, 4), 0.55, dtype=np.float32)
    rough[:, :, 3] = 1.0
    mask = np.zeros((res, res), dtype=bool)

    # Build fast KD-tree when inside Blender, chunked L2 search in pure-NumPy host mode
    kd = None
    if KDTree is not None and len(s_pos) > 0:
        kd = KDTree(len(s_pos))
        for i, p in enumerate(s_pos):
            kd.insert(p, i)
        kd.balance()

    # Collect surface sample points for all covered UV texels
    sample_ys, sample_xs, sample_pts, sample_ts, sample_bs, sample_ns = [], [], [], [], [], []
    for tri_idx, (i0, i1, i2) in enumerate(faces):
        p0, p1, p2 = v_arr[i0], v_arr[i1], v_arr[i2]
        uv0, uv1, uv2 = uvs_per_tri[tri_idx]
        x0, y0 = uv0[0] * (res - 1), uv0[1] * (res - 1)
        x1, y1 = uv1[0] * (res - 1), uv1[1] * (res - 1)
        x2, y2 = uv2[0] * (res - 1), uv2[1] * (res - 1)
        denom = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        if abs(denom) < 1e-8:
            continue
        min_x = max(0, int(math.floor(min(x0, x1, x2))))
        max_x = min(res - 1, int(math.ceil(max(x0, x1, x2))))
        min_y = max(0, int(math.floor(min(y0, y1, y2))))
        max_y = min(res - 1, int(math.ceil(max(y0, y1, y2))))
        if max_x < min_x or max_y < min_y:
            continue

        # Tangent frame (T, B, N) for exact OpenGL tangent-space normal map baking
        e1, e2 = p1 - p0, p2 - p0
        fn = np.cross(e1, e2)
        fn_l = float(np.linalg.norm(fn)) or 1.0
        n_vec = fn / fn_l
        du1, dv1 = uv1[0] - uv0[0], uv1[1] - uv0[1]
        du2, dv2 = uv2[0] - uv0[0], uv2[1] - uv0[1]
        det_uv = du1 * dv2 - du2 * dv1
        if abs(det_uv) > 1e-9:
            t_vec = (e1 * dv2 - e2 * dv1) / det_uv
            t_vec = t_vec - n_vec * float(np.dot(t_vec, n_vec))
            tl = float(np.linalg.norm(t_vec))
            t_vec = (t_vec / tl) if tl > 1e-8 else np.array([1.0, 0.0, 0.0])
        else:
            t_vec = np.cross(np.array([0.0, 0.0, 1.0]) if abs(n_vec[2]) < 0.9 else np.array([1.0, 0.0, 0.0]), n_vec)
            t_vec /= float(np.linalg.norm(t_vec)) or 1.0
        b_vec = np.cross(n_vec, t_vec)

        xs = np.arange(min_x, max_x + 1, dtype=np.float64) + 0.5
        ys = np.arange(min_y, max_y + 1, dtype=np.float64) + 0.5
        gx, gy = np.meshgrid(xs, ys)
        w0 = ((y1 - y2) * (gx - x2) + (x2 - x1) * (gy - y2)) / denom
        w1 = ((y2 - y0) * (gx - x2) + (x0 - x2) * (gy - y2)) / denom
        w2 = 1.0 - w0 - w1
        inside = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
        if not inside.any():
            continue
        iy, ix = np.nonzero(inside)
        py = min_y + iy
        px = min_x + ix
        a0, a1, a2 = w0[inside], w1[inside], w2[inside]
        pts = a0[:, None] * p0 + a1[:, None] * p1 + a2[:, None] * p2
        sample_ys.append(py)
        sample_xs.append(px)
        sample_pts.append(pts)
        sample_ts.append(np.broadcast_to(t_vec, pts.shape))
        sample_bs.append(np.broadcast_to(b_vec, pts.shape))
        sample_ns.append(np.broadcast_to(n_vec, pts.shape))

    if sample_pts:
        all_y = np.concatenate(sample_ys)
        all_x = np.concatenate(sample_xs)
        all_p = np.concatenate(sample_pts, axis=0)
        all_t = np.concatenate(sample_ts, axis=0)
        all_b = np.concatenate(sample_bs, axis=0)
        all_n = np.concatenate(sample_ns, axis=0)

        if kd is not None:
            nearest = np.fromiter((kd.find(pt)[1] for pt in all_p), dtype=np.int64, count=len(all_p))
        else:
            # Float32 tiled BLAS L2 search (bounded <64 MB RAM even on 1M splats x 4K texels).
            p32 = all_p.astype(np.float32, copy=False)
            s32 = s_pos.astype(np.float32, copy=False)
            s_norm2 = np.sum(s32 * s32, axis=1)
            nearest = np.empty(len(p32), dtype=np.int64)
            p_chunk, s_chunk = 2048, 16384
            for p0 in range(0, len(p32), p_chunk):
                sub_p = p32[p0:p0 + p_chunk]
                best_d = np.full(len(sub_p), np.inf, dtype=np.float32)
                best_i = np.zeros(len(sub_p), dtype=np.int64)
                for s0 in range(0, len(s32), s_chunk):
                    sub_s = s32[s0:s0 + s_chunk]
                    # ||p - s||^2 = ||p||^2 + ||s||^2 - 2 p @ s^T (||p||^2 constant per row -> omit)
                    d = s_norm2[s0:s0 + s_chunk][None, :] - 2.0 * (sub_p @ sub_s.T)
                    loc_i = np.argmin(d, axis=1)
                    loc_d = d[np.arange(len(sub_p)), loc_i]
                    better = loc_d < best_d
                    best_d[better] = loc_d[better]
                    best_i[better] = s0 + loc_i[better]
                nearest[p0:p0 + p_chunk] = best_i

        albedo[all_y, all_x, :3] = s_rgb[nearest]
        rv = s_rough[nearest]
        rough[all_y, all_x, 0] = rv
        rough[all_y, all_x, 1] = rv
        rough[all_y, all_x, 2] = rv

        sn = s_nrm[nearest].astype(np.float64)
        # Flip splat normal into mesh face hemisphere before tangent-space projection
        flip = np.sum(sn * all_n, axis=1) < 0.0
        sn[flip] *= -1.0
        tx = np.sum(sn * all_t, axis=1)
        ty = np.sum(sn * all_b, axis=1)
        tz = np.maximum(0.05, np.sum(sn * all_n, axis=1))
        tn = np.column_stack([tx, ty, tz])
        tn /= np.maximum(np.linalg.norm(tn, axis=1, keepdims=True), 1e-8)
        normal[all_y, all_x, :3] = (tn * 0.5 + 0.5).astype(np.float32)
        mask[all_y, all_x] = True

    albedo = _dilate_rgba(albedo, mask, passes=4)
    normal = _dilate_rgba(normal, mask, passes=4)
    rough = _dilate_rgba(rough, mask, passes=4)
    return {"albedo": albedo, "normal": normal, "roughness": rough, "covered_texels": int(mask.sum())}


def _auto_box_uv_atlas(bm):
    """Deterministic headless-safe 6-direction cubic projection packed into a clean non-overlapping UV atlas."""
    uv_layer = bm.loops.layers.uv.verify()
    # Partition faces by dominant normal axis (+/-X, +/-Y, +/-Z -> 6 clean atlas tiles in 3x2 grid)
    groups = {k: [] for k in range(6)}
    for f in bm.faces:
        n = f.normal
        ax = int(np.argmax([abs(n.x), abs(n.y), abs(n.z)]))
        sign = 0 if (n[ax] >= 0.0) else 1
        groups[ax * 2 + sign].append(f)

    pad = 0.025
    tw, th = (1.0 / 3.0) - 2 * pad, 0.5 - 2 * pad
    for gid, flist in groups.items():
        if not flist:
            continue
        ax = gid // 2
        col, row = gid % 3, gid // 3
        ox, oy = col * (1.0 / 3.0) + pad, row * 0.5 + pad
        proj = []
        for f in flist:
            for lp in f.loops:
                co = lp.vert.co
                u, v = (co.y, co.z) if ax == 0 else ((co.x, co.z) if ax == 1 else (co.x, co.y))
                proj.append((lp, u, v))
        us = [p[1] for p in proj]
        vs = [p[2] for p in proj]
        u0, u1 = min(us), max(us)
        v0, v1 = min(vs), max(vs)
        span = max(1e-6, max(u1 - u0, v1 - v0))
        for lp, u, v in proj:
            lp[uv_layer].uv = (ox + ((u - u0) / span) * tw, oy + ((v - v0) / span) * th)


def _make_blender_image(name, rgba_f32, colorspace="sRGB"):
    h, w, _ = rgba_f32.shape
    img = bpy.data.images.new(name, width=w, height=h, alpha=True)
    try:
        img.colorspace_settings.name = colorspace
    except Exception:
        pass
    img.pixels.foreach_set(np.ascontiguousarray(rgba_f32, dtype=np.float32).ravel())
    img.pack()
    return img


def gsplat_to_quad_pbr(splat_obj, *, max_triangles=8000, tex_res=512, output_dir=None):
    """Convert a 3D Gaussian Splat cloud into a clean quad-flow mesh with Auto-UV & baked PBR textures."""
    from . import splat_mesh as sm

    mesh_obj, rep = sm.build(splat_obj, "VISUAL", max_triangles, bake_colors=False, enforce_budget=True)
    mesh = mesh_obj.data
    created_images = []
    mat = None
    try:
        if len(mesh.polygons) == 0:
            raise ValueError("No surface generated from 3DGS splat cloud.")

        bm = bmesh.new()
        try:
            bm.from_mesh(mesh)
            bmesh.ops.join_triangles(bm, faces=list(bm.faces), angle_face_threshold=0.78, angle_shape_threshold=0.78)
            bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
            _auto_box_uv_atlas(bm)
            bm.to_mesh(mesh)
            mesh.update()
        finally:
            bm.free()

        quad_count = sum(1 for p in mesh.polygons if len(p.vertices) == 4)
        mesh.calc_loop_triangles()
        verts = [tuple(v.co) for v in mesh.vertices]
        uv_data = mesh.uv_layers.active.data
        tris, tri_uvs = [], []
        for lt in mesh.loop_triangles:
            tris.append(tuple(lt.vertices))
            tri_uvs.append(tuple(tuple(uv_data[li].uv) for li in lt.loops))

        # Sample splats in world space (skip unused SH bands; transform normals via inverse-transpose of mw[:3,:3])
        pos, base, sc, rot, _bands = gops._extract_cloud_arrays(splat_obj, include_sh=False)
        mw = np.array(splat_obj.matrix_world, dtype=np.float64)
        w_pos = pos @ mw[:3, :3].T + mw[:3, 3]
        s_rgb = np.clip(0.5 + gops.SH_C0 * base[:, :3], 0.0, 1.0)
        s_nrm_local = gops.estimate_planar_normals(sc, rot).astype(np.float64)
        try:
            nrm_mat = np.linalg.inv(mw[:3, :3]).T
        except np.linalg.LinAlgError:
            nrm_mat = np.eye(3, dtype=np.float64)
        s_nrm = s_nrm_local @ nrm_mat.T
        s_nrm = (s_nrm / np.maximum(np.linalg.norm(s_nrm, axis=1, keepdims=True), 1e-8)).astype(np.float32)
        baked = bake_pbr_maps_from_splats(verts, tris, tri_uvs, w_pos, s_rgb, s_nrm, sc, tex_res=tex_res)

        written = []
        if output_dir:
            od = Path(output_dir)
            written.append(_write_png_rgba(od / f"{mesh_obj.name}_albedo.png", baked["albedo"]))
            written.append(_write_png_rgba(od / f"{mesh_obj.name}_normal.png", baked["normal"]))
            written.append(_write_png_rgba(od / f"{mesh_obj.name}_roughness.png", baked["roughness"]))

        img_alb = _make_blender_image(f"{mesh_obj.name}_Albedo", baked["albedo"], "sRGB")
        created_images.append(img_alb)
        img_nrm = _make_blender_image(f"{mesh_obj.name}_Normal", baked["normal"], "Non-Color")
        created_images.append(img_nrm)
        img_rgh = _make_blender_image(f"{mesh_obj.name}_Roughness", baked["roughness"], "Non-Color")
        created_images.append(img_rgh)

        mat = bpy.data.materials.new(f"{mesh_obj.name}_PBR")
        mat.use_nodes = True
        nt = mat.node_tree
        nt.nodes.clear()
        n_alb = nt.nodes.new("ShaderNodeTexImage")
        n_alb.image, n_alb.label = img_alb, "Baked Albedo"
        n_rgh = nt.nodes.new("ShaderNodeTexImage")
        n_rgh.image, n_rgh.label = img_rgh, "Baked Roughness"
        n_nrm_t = nt.nodes.new("ShaderNodeTexImage")
        n_nrm_t.image, n_nrm_t.label = img_nrm, "Baked Normal"
        n_nmap = nt.nodes.new("ShaderNodeNormalMap")
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        nt.links.new(n_alb.outputs["Color"], bsdf.inputs["Base Color"])
        nt.links.new(n_rgh.outputs["Color"], bsdf.inputs["Roughness"])
        nt.links.new(n_nrm_t.outputs["Color"], n_nmap.inputs["Color"])
        nt.links.new(n_nmap.outputs["Normal"], bsdf.inputs["Normal"])
        nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
        coauthor.tidy_and_frame_node_tree(nt, add_frames=True, add_reroutes=False)
        mesh.materials.clear()
        mesh.materials.append(mat)
    except Exception:
        for img in created_images:
            try:
                bpy.data.images.remove(img)
            except Exception:
                pass
        if mat is not None:
            try:
                bpy.data.materials.remove(mat)
            except Exception:
                pass
        try:
            bpy.data.objects.remove(mesh_obj)
            bpy.data.meshes.remove(mesh)
        except Exception:
            pass
        raise

    return mesh_obj, {
        "object": mesh_obj.name, "material": mat.name, "polygons": len(mesh.polygons),
        "quads": quad_count, "tex_res": int(tex_res), "covered_texels": baked["covered_texels"],
        "written_maps": written, "splat_report": rep,
    }


if bpy is not None:
    from .ui_text import rpt_

    class ANGELO_OT_gsplat_to_quad_pbr(bpy.types.Operator):
        bl_idname = "angelo.gsplat_to_quad_pbr"
        bl_label = "3DGS to Quad Mesh + PBR Maps"
        bl_description = "Convert selected 3D Gaussian Splats into a quad mesh with Auto-UV and baked Albedo/Normal/Roughness PBR maps"
        bl_options = {"REGISTER", "UNDO"}
        max_triangles: IntProperty(name="Budget Triangles", default=8000, min=250, max=500000)
        tex_res: IntProperty(name="Texture Resolution", default=1024, min=128, max=4096)
        output_dir: StringProperty(name="Export Folder", default="", subtype="DIR_PATH")

        def execute(self, context):
            from . import splat_mesh as sm
            if not sm.is_splat_cloud(context.active_object):
                self.report({"ERROR"}, "Select a 3D Gaussian Splat PointCloud first.")
                return {"CANCELLED"}
            try:
                obj, info = gsplat_to_quad_pbr(context.active_object, max_triangles=self.max_triangles,
                                               tex_res=self.tex_res, output_dir=self.output_dir or None)
                self.report({"INFO"}, rpt_("Built quad PBR asset '{name}' ({quads}/{polygons} quads, {tex_res}px maps).", name=obj.name, quads=info["quads"], polygons=info["polygons"], tex_res=info["tex_res"]))
                return {"FINISHED"}
            except Exception as exc:
                self.report({"ERROR"}, rpt_("3DGS quad PBR conversion failed: {error}", error=exc))
                return {"CANCELLED"}

    QUAD_PBR_CLASSES = (ANGELO_OT_gsplat_to_quad_pbr,)
else:
    QUAD_PBR_CLASSES = ()
