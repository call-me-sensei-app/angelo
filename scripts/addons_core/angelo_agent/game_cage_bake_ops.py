# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cage-Based High-to-Low GPU/BVH PBR Baker (Tangent/World/Bent Normal, AO, Curvature, Thickness, Cavity, MatID)."""

import math
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

from .action_budget import _update_stage
from .action_context import _mesh, _readback
from .pbr_bake_maps import ensure_uv_map, save_image_data
from .v300_path_guard import require_write_path, safe_filename


def _resolve_obj(context, scene, ref):
    if not ref:
        return None
    return getattr(context, "objects", {}).get(ref) or getattr(context, "aliases", {}).get(ref) or scene.objects.get(ref)


def _hemisphere_dirs(n_samples):
    """Fibonacci hemisphere unit directions around +Z."""
    dirs = []
    cnt = max(4, int(n_samples))
    phi = math.pi * (3.0 - math.sqrt(5.0))
    for i in range(cnt):
        z = (i + 0.5) / float(cnt)
        r = math.sqrt(max(0.0, 1.0 - z * z))
        th = phi * i
        dirs.append(Vector((math.cos(th) * r, math.sin(th) * r, z)))
    return dirs


def _audit_hard_edge_uv_seams(obj):
    """Detect sharp/hard edges (>45 deg dihedral) that are NOT split across UV seams (cause normal seam acne)."""
    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        bm.normal_update()
        uv_lay = bm.loops.layers.uv.active
        hard_edges = 0
        unsplit_hard = 0
        for e in bm.edges:
            if len(e.link_faces) != 2:
                continue
            ang = e.calc_face_angle(0.0)
            is_hard = (not e.smooth) or (ang > math.radians(45.0))
            if not is_hard:
                continue
            hard_edges += 1
            if uv_lay is None:
                unsplit_hard += 1
                continue
            # Check whether UV coordinates differ across the two linked faces
            f0, f1 = e.link_faces[0], e.link_faces[1]
            u0 = {lp.vert.index: tuple(round(c, 4) for c in lp[uv_lay].uv) for lp in f0.loops if lp.vert in e.verts}
            u1 = {lp.vert.index: tuple(round(c, 4) for c in lp[uv_lay].uv) for lp in f1.loops if lp.vert in e.verts}
            if u0 == u1:
                unsplit_hard += 1
        return {"hard_edges": hard_edges, "unsplit_hard_edges": unsplit_hard, "seam_clean": unsplit_hard == 0}
    finally:
        bm.free()


def bake_cage_pbr_maps(low_obj, high_obj, res=256, cage_offset=0.05, maps=("TANGENT_NORMAL", "AO", "CURVATURE"),
                       ray_samples=12, out_dir=None, context=None):
    """Bake high-to-low PBR maps by raycasting inward from an inflated low-poly cage onto the high-poly BVH."""
    ensure_uv_map(low_obj)
    src_obj = high_obj if (high_obj is not None and high_obj.type == "MESH") else low_obj

    # Build world-space BVH of high-poly target
    bm_hi = bmesh.new()
    bm_hi.from_mesh(src_obj.data)
    bmesh.ops.transform(bm_hi, matrix=src_obj.matrix_world, verts=bm_hi.verts)
    bmesh.ops.triangulate(bm_hi, faces=list(bm_hi.faces))
    bm_hi.normal_update()
    bm_hi.faces.ensure_lookup_table()
    bvh_hi = BVHTree.FromBMesh(bm_hi)
    hi_mat_ids = [f.material_index for f in bm_hi.faces]

    # Build world-space triangulated low-poly mesh with UV tangent frame
    bm_lo = bmesh.new()
    bm_lo.from_mesh(low_obj.data)
    bmesh.ops.transform(bm_lo, matrix=low_obj.matrix_world, verts=bm_lo.verts)
    bmesh.ops.triangulate(bm_lo, faces=list(bm_lo.faces))
    bm_lo.normal_update()
    uv_lay = bm_lo.loops.layers.uv.verify()

    want = {str(m).upper() for m in maps}
    tan_nrm = np.full((res, res, 4), (0.5, 0.5, 1.0, 1.0), dtype=np.float32)
    wld_nrm = np.full((res, res, 4), (0.5, 0.5, 1.0, 1.0), dtype=np.float32)
    bent_nrm = np.full((res, res, 4), (0.5, 0.5, 1.0, 1.0), dtype=np.float32)
    ao_buf = np.ones((res, res, 4), dtype=np.float32)
    curv_buf = np.full((res, res, 4), (0.5, 0.5, 0.5, 1.0), dtype=np.float32)
    thick_buf = np.ones((res, res, 4), dtype=np.float32)
    cav_buf = np.full((res, res, 4), (0.5, 0.5, 0.5, 1.0), dtype=np.float32)
    matid_buf = np.ones((res, res, 4), dtype=np.float32)

    hemi = _hemisphere_dirs(ray_samples)
    cage_d = max(1e-3, float(cage_offset))
    max_ray = cage_d * 3.0
    baked_px = 0
    hits_hi = 0

    for f in bm_lo.faces:
        if len(f.loops) != 3:
            continue
        l0, l1, l2 = f.loops[0], f.loops[1], f.loops[2]
        p0, p1, p2 = l0.vert.co, l1.vert.co, l2.vert.co
        n0, n1, n2 = l0.vert.normal, l1.vert.normal, l2.vert.normal
        u0, u1, u2 = l0[uv_lay].uv, l1[uv_lay].uv, l2[uv_lay].uv

        # Triangle tangent basis (T, B, N) preserving mirrored UV handedness
        dp1, dp2 = p1 - p0, p2 - p0
        du1, du2 = u1.x - u0.x, u2.x - u0.x
        dv1, dv2 = u1.y - u0.y, u2.y - u0.y
        det = du1 * dv2 - du2 * dv1
        handed = -1.0 if det < 0.0 else 1.0
        if abs(det) > 1e-10:
            t_vec = ((dp1 * dv2 - dp2 * dv1) / det)
            t_vec = t_vec.normalized() if t_vec.length > 1e-8 else f.normal.orthogonal().normalized()
        else:
            t_vec = f.normal.orthogonal().normalized()

        # Rasterize triangle UV bounding box
        x0 = max(0, int(math.floor(min(u0.x, u1.x, u2.x) * (res - 1))))
        x1 = min(res - 1, int(math.ceil(max(u0.x, u1.x, u2.x) * (res - 1))))
        y0 = max(0, int(math.floor(min(u0.y, u1.y, u2.y) * (res - 1))))
        y1 = min(res - 1, int(math.ceil(max(u0.y, u1.y, u2.y) * (res - 1))))
        area2 = (u1.x - u0.x) * (u2.y - u0.y) - (u2.x - u0.x) * (u1.y - u0.y)
        if abs(area2) < 1e-12:
            continue
        inv_a = 1.0 / area2

        for py in range(y0, y1 + 1):
            pv = (py + 0.5) / float(res)
            for px in range(x0, x1 + 1):
                pu = (px + 0.5) / float(res)
                w0 = ((u1.x - pu) * (u2.y - pv) - (u2.x - pu) * (u1.y - pv)) * inv_a
                w1 = ((u2.x - pu) * (u0.y - pv) - (u0.x - pu) * (u2.y - pv)) * inv_a
                w2 = 1.0 - w0 - w1
                if w0 < -1e-3 or w1 < -1e-3 or w2 < -1e-3:
                    continue
                pos = p0 * w0 + p1 * w1 + p2 * w2
                n_lo = (n0 * w0 + n1 * w1 + n2 * w2)
                n_lo = n_lo.normalized() if n_lo.length > 1e-8 else f.normal.normalized()
                t_ortho = (t_vec - n_lo * t_vec.dot(n_lo))
                t_ortho = t_ortho.normalized() if t_ortho.length > 1e-8 else n_lo.orthogonal().normalized()
                b_ortho = n_lo.cross(t_ortho).normalized() * handed

                # Cast inward from inflated cage onto high-poly surface
                cage_orig = pos + n_lo * cage_d
                loc, hn, hidx, _dist = bvh_hi.ray_cast(cage_orig, -n_lo, max_ray)
                if loc is None:
                    loc, hn, hidx, _dist = bvh_hi.find_nearest(pos)
                if loc is not None and hn is not None:
                    hits_hi += 1
                    nh = hn.normalized() if hn.length > 1e-8 else n_lo
                    surf_p = loc
                else:
                    nh = n_lo
                    surf_p = pos
                    hidx = 0
                baked_px += 1

                if "TANGENT_NORMAL" in want or "CURVATURE" in want or "CAVITY" in want:
                    tx, ty, tz = nh.dot(t_ortho), nh.dot(b_ortho), nh.dot(n_lo)
                    tan_nrm[py, px, :3] = (0.5 * tx + 0.5, 0.5 * ty + 0.5, 0.5 * tz + 0.5)
                if "WORLD_NORMAL" in want:
                    wld_nrm[py, px, :3] = (0.5 * nh.x + 0.5, 0.5 * nh.y + 0.5, 0.5 * nh.z + 0.5)
                if "MATERIAL_ID" in want:
                    mid = hi_mat_ids[hidx] if (0 <= hidx < len(hi_mat_ids)) else 0
                    matid_buf[py, px, :3] = (((mid * 0.37 + 0.25) % 1.0), ((mid * 0.61 + 0.4) % 1.0), ((mid * 0.83 + 0.15) % 1.0))
                if "AO" in want or "BENT_NORMAL" in want or "CAVITY" in want:
                    unocc = 0
                    bent_acc = Vector((0.0, 0.0, 0.0))
                    ray_orig = surf_p + nh * 1e-3
                    ht = t_ortho - nh * t_ortho.dot(nh)
                    ht = ht.normalized() if ht.length > 1e-8 else nh.orthogonal().normalized()
                    hb = nh.cross(ht).normalized()
                    for hd in hemi:
                        wdir = (ht * hd.x + hb * hd.y + nh * hd.z).normalized()
                        hloc, _hn2, _hi2, _hd2 = bvh_hi.ray_cast(ray_orig, wdir, cage_d * 8.0)
                        if hloc is None:
                            unocc += 1
                            bent_acc += wdir
                    ao_v = unocc / float(len(hemi))
                    ao_buf[py, px, :3] = ao_v
                    if "BENT_NORMAL" in want:
                        bn = bent_acc.normalized() if bent_acc.length > 1e-6 else nh
                        bent_nrm[py, px, :3] = (0.5 * bn.x + 0.5, 0.5 * bn.y + 0.5, 0.5 * bn.z + 0.5)
                if "THICKNESS" in want:
                    tloc, _tn, _ti, tdist = bvh_hi.ray_cast(surf_p - nh * 1e-3, -nh, cage_d * 16.0)
                    tv = min(1.0, (tdist / max(1e-4, cage_d * 8.0))) if tloc is not None else 1.0
                    thick_buf[py, px, :3] = tv

    bm_lo.free()
    bm_hi.free()

    if "CURVATURE" in want or "CAVITY" in want:
        # Derive curvature & cavity cleanly from tangent-space normal divergence (dNx/du + dNy/dv)
        nx = tan_nrm[..., 0] * 2.0 - 1.0
        ny = tan_nrm[..., 1] * 2.0 - 1.0
        div = (np.roll(nx, -1, axis=1) - np.roll(nx, 1, axis=1)) + (np.roll(ny, -1, axis=0) - np.roll(ny, 1, axis=0))
        curv = np.clip(0.5 + div * 1.5, 0.0, 1.0)
        curv_buf[..., :3] = curv[..., None]
        cav = np.clip(0.5 + div * 2.2 - (1.0 - ao_buf[..., 0]) * 0.35, 0.0, 1.0)
        cav_buf[..., :3] = cav[..., None]

    buf_map = {
        "TANGENT_NORMAL": (tan_nrm, True),
        "WORLD_NORMAL": (wld_nrm, True),
        "BENT_NORMAL": (bent_nrm, True),
        "AO": (ao_buf, True),
        "CURVATURE": (curv_buf, True),
        "THICKNESS": (thick_buf, True),
        "CAVITY": (cav_buf, True),
        "MATERIAL_ID": (matid_buf, False),
    }
    from .scene_checkpoint_ops import _canonical_obj_name
    raw_nm = _canonical_obj_name(low_obj.name)
    base = safe_filename(raw_nm, fallback="asset", max_len=24)
    baked_imgs = {}
    saved_files = []
    out_p = require_write_path(out_dir) if out_dir else None
    staged = context is not None and hasattr(context, "track_id") and hasattr(context, "extras")
    if out_p is not None and not staged:
        out_p.mkdir(parents=True, exist_ok=True)
    for k in sorted(want):
        if k not in buf_map:
            continue
        arr, nc = buf_map[k]
        img = save_image_data(f"{base}_Bake_{k}", arr, non_color=nc, context=context)
        baked_imgs[k] = img.name
        if out_p is not None:
            fp = require_write_path(out_p / f"{base}_{k.lower()}.png")
            if staged:
                context.extras.setdefault("v300_image_saves", []).append((img.name, str(fp), arr.copy()))
            else:
                img.filepath_raw = str(fp)
                img.file_format = "PNG"
                img.save()
            saved_files.append(str(fp))

    return {
        "resolution": res, "baked_pixels": baked_px, "high_poly_hits": hits_hi,
        "maps": baked_imgs, "saved_files": saved_files,
    }


def apply_game_cage_bake(context, obj, operation):
    """Execute Cage-Based High-to-Low PBR Baker + Hard-Edge UV-Seam audit on ``obj``."""
    _mesh(context, obj)
    p = operation["parameters"]
    hi = _resolve_obj(context, context.scene, p.get("high_poly_object"))
    seam_audit = _audit_hard_edge_uv_seams(obj) if p.get("check_hard_edge_seams", True) else None
    res = bake_cage_pbr_maps(
        obj, hi, res=int(p["resolution"]), cage_offset=float(p["cage_offset_m"]),
        maps=p["maps"], ray_samples=int(p["ray_samples"]),
        out_dir=p.get("output_dir"), context=context,
    )
    res["hard_edge_seam_audit"] = seam_audit
    _update_stage(context)
    return _readback(obj, operation, game_cage_bake=res)
