# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy multi-camera Z-buffer rasterizer & skin-visibility audit for full-ROM clothing checks.

Imports NO ``bpy`` and NO external imaging libraries so macOS, Windows, and Linux produce identical
headless CPU results. Re-exports anatomical region & camera specs from ``cloth_refit_pose_spec``
and region classification from ``cloth_refit_poses``.
"""

import os
import struct
import zlib

from .cloth_refit_pose_spec import (  # noqa: F401
    ALL_10_CAMERAS,
    BODY_REGIONS,
    CAMERA_DIRECTIONS,
    CANONICAL_8_CAMERAS,
    DEFAULT_EXEMPT_REGIONS,
    REGION_TO_ID,
    resolve_camera_names,
    summarize_findings,
)
from .cloth_refit_poses import classify_body_vertex_regions, regions_for_hit_tris  # noqa: F401
from .v300_path_guard import require_write_path, safe_filename


def _merge_garment_meshes(garment_meshes):
    import numpy as np

    v_list, t_list, off = [], [], 0
    for gv, gt in garment_meshes or ():
        v, t = np.asarray(gv, dtype=np.float64), np.asarray(gt, dtype=np.int32)
        if len(v) == 0 or len(t) == 0:
            continue
        v_list.append(v)
        t_list.append(t + off)
        off += len(v)
    if not v_list:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.int32)
    return np.vstack(v_list), np.vstack(t_list)


def mesh_winding_sign(verts, tris):
    """Return +1.0 for standard outward-wound meshes, -1.0 if globally inverted."""
    import numpy as np

    if len(verts) < 4 or len(tris) == 0:
        return 1.0
    c = verts - np.mean(verts, axis=0, keepdims=True)
    vol = float(np.sum(np.einsum("ij,ij->i", c[tris[:, 0]], np.cross(c[tris[:, 1]], c[tris[:, 2]]))))
    return -1.0 if vol < -1e-9 else 1.0


def build_audit_cameras(body_verts, garment_meshes=(), *, orient=None, cameras=8, resolution=256):
    """Build yaw-invariant orthographic cameras tightly framing the posed body + garments."""
    import numpy as np

    cam_names = resolve_camera_names(cameras)
    pts_parts = [np.asarray(body_verts, dtype=np.float64)]
    for gv, _gt in garment_meshes or ():
        arr = np.asarray(gv, dtype=np.float64)
        if len(arr) > 0:
            pts_parts.append(arr)
    all_pts = np.vstack(pts_parts)
    target = 0.5 * (np.min(all_pts, axis=0) + np.max(all_pts, axis=0))
    rel = all_pts - target[None, :]
    res = max(32, int(resolution))
    world_up = np.array([0.0, 0.0, 1.0], dtype=np.float64)

    out = []
    for name in cam_names:
        cdir = np.array(CAMERA_DIRECTIONS[name], dtype=np.float64)
        if orient is not None and not orient.is_canonical:
            cdir = orient.from_canonical_vecs(cdir[None, :])[0]
        cdir = cdir / max(float(np.linalg.norm(cdir)), 1e-8)
        fwd = -cdir
        right = np.cross(fwd, world_up)
        rn = float(np.linalg.norm(right))
        right = right / rn if rn > 1e-6 else np.array([1.0, 0.0, 0.0], dtype=np.float64)
        up = np.cross(right, fwd)
        up /= max(float(np.linalg.norm(up)), 1e-8)

        u, v = rel @ right, rel @ up
        u_min, u_max = float(np.min(u)), float(np.max(u))
        v_min, v_max = float(np.min(v)), float(np.max(v))
        span = max(u_max - u_min, v_max - v_min, 1e-4) * 1.12
        out.append({
            "name": name, "target": target, "fwd": fwd, "right": right, "up": up,
            "u_mid": 0.5 * (u_min + u_max), "v_mid": 0.5 * (v_min + v_max),
            "pixel_size_m": span / float(res), "res": res,
        })
    return out


def _float32_to_order_u32(arr_f32):
    import numpy as np

    bits = np.ascontiguousarray(arr_f32, dtype=np.float32).view(np.uint32)
    mask = np.uint32(0x80000000)
    return np.where((bits & mask) != 0, ~bits, bits ^ mask)


def _order_u32_to_float32(order_u32):
    import numpy as np

    mask = np.uint32(0x80000000)
    bits = np.where((order_u32 & mask) != 0, order_u32 ^ mask, ~order_u32)
    return np.ascontiguousarray(bits, dtype=np.uint32).view(np.float32)


def _rasterize_subset(px_v, py_v, z_v, tris, tri_ids, res):
    import numpy as np

    empty = np.uint64(0xFFFFFFFFFFFFFFFF)
    packed = np.full(res * res, empty, dtype=np.uint64)
    if len(tri_ids) == 0:
        return np.full((res, res), np.inf, dtype=np.float32), np.full((res, res), -1, dtype=np.int32)

    st = tris[tri_ids]
    x0, x1, x2 = px_v[st[:, 0]], px_v[st[:, 1]], px_v[st[:, 2]]
    y0, y1, y2 = py_v[st[:, 0]], py_v[st[:, 1]], py_v[st[:, 2]]
    z0, z1, z2 = z_v[st[:, 0]], z_v[st[:, 1]], z_v[st[:, 2]]

    area = (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)
    min_x = np.maximum(0, np.ceil(np.minimum(np.minimum(x0, x1), x2) - 0.5).astype(np.int32))
    max_x = np.minimum(res - 1, np.floor(np.maximum(np.maximum(x0, x1), x2) - 0.5).astype(np.int32))
    min_y = np.maximum(0, np.ceil(np.minimum(np.minimum(y0, y1), y2) - 0.5).astype(np.int32))
    max_y = np.minimum(res - 1, np.floor(np.maximum(np.maximum(y0, y1), y2) - 0.5).astype(np.int32))

    keep = (np.abs(area) > 1e-6) & (max_x >= min_x) & (max_y >= min_y)
    if not np.any(keep):
        return np.full((res, res), np.inf, dtype=np.float32), np.full((res, res), -1, dtype=np.int32)

    tri_ids = tri_ids[keep]
    x0, x1, x2 = x0[keep], x1[keep], x2[keep]
    y0, y1, y2 = y0[keep], y1[keep], y2[keep]
    z0, z1, z2 = z0[keep], z1[keep], z2[keep]
    inv_area = 1.0 / area[keep]
    min_x, max_x, min_y, max_y = min_x[keep], max_x[keep], min_y[keep], max_y[keep]
    bw, cnt = (max_x - min_x + 1), (max_x - min_x + 1) * (max_y - min_y + 1)

    chunk_limit, n_k, i = 250_000, len(tri_ids), 0
    while i < n_k:
        j, acc = i, 0
        while j < n_k and (j == i or acc + int(cnt[j]) <= chunk_limit):
            acc += int(cnt[j])
            j += 1
        c_cnt = cnt[i:j]
        total = int(np.sum(c_cnt))
        idx_rep = np.repeat(np.arange(i, j, dtype=np.int32), c_cnt)
        starts = np.cumsum(c_cnt, dtype=np.int64) - c_cnt
        local = np.arange(total, dtype=np.int64) - np.repeat(starts, c_cnt)
        w_rep = bw[idx_rep]
        ly = (local // w_rep).astype(np.int32)
        lx = (local - ly.astype(np.int64) * w_rep).astype(np.int32)
        px, py = min_x[idx_rep] + lx, min_y[idx_rep] + ly
        px_c, py_c = px.astype(np.float64) + 0.5, py.astype(np.float64) + 0.5

        w0 = ((x1[idx_rep] - px_c) * (y2[idx_rep] - py_c) - (y1[idx_rep] - py_c) * (x2[idx_rep] - px_c)) * inv_area[idx_rep]
        w1 = ((x2[idx_rep] - px_c) * (y0[idx_rep] - py_c) - (y2[idx_rep] - py_c) * (x0[idx_rep] - px_c)) * inv_area[idx_rep]
        w2 = 1.0 - w0 - w1
        inside = (w0 >= -1e-6) & (w1 >= -1e-6) & (w2 >= -1e-6)
        if np.any(inside):
            ii = idx_rep[inside]
            z_hit = (w0[inside] * z0[ii] + w1[inside] * z1[ii] + w2[inside] * z2[ii]).astype(np.float32)
            flat = py[inside] * res + px[inside]
            key64 = (_float32_to_order_u32(z_hit).astype(np.uint64) << np.uint64(32)) | tri_ids[ii].astype(np.uint64)
            np.minimum.at(packed, flat, key64)
        i = j

    valid = packed != empty
    tri_out = np.where(valid, (packed & np.uint64(0xFFFFFFFF)).astype(np.int32), -1).reshape(res, res)
    z_out = np.where(valid, _order_u32_to_float32((packed >> np.uint64(32)).astype(np.uint32)), np.float32(np.inf)).reshape(res, res)
    return z_out, tri_out


def rasterize_mesh_ortho(verts, tris, cam, *, split_facing=False, facing_sign=1.0):
    """Vectorized pure-NumPy orthographic Z-buffer rasterizer."""
    import numpy as np

    res = cam["res"]
    if len(verts) == 0 or len(tris) == 0:
        inf = np.full((res, res), np.inf, dtype=np.float32)
        neg = np.full((res, res), -1, dtype=np.int32)
        return (inf, neg, inf) if split_facing else (inf, neg)

    rel = verts - cam["target"][None, :]
    inv_px = 1.0 / cam["pixel_size_m"]
    px_v = ((rel @ cam["right"]) - cam["u_mid"]) * inv_px + 0.5 * res
    py_v = 0.5 * res - ((rel @ cam["up"]) - cam["v_mid"]) * inv_px
    z_v = rel @ cam["fwd"]
    if not split_facing:
        return _rasterize_subset(px_v, py_v, z_v, tris, np.arange(len(tris), dtype=np.int32), res)

    normals = np.cross(verts[tris[:, 1]] - verts[tris[:, 0]], verts[tris[:, 2]] - verts[tris[:, 0]])
    dots = (normals @ cam["fwd"]) * float(facing_sign)
    z_f, tri_f = _rasterize_subset(px_v, py_v, z_v, tris, np.flatnonzero(dots < -1e-12).astype(np.int32), res)
    z_b, _tri_b = _rasterize_subset(px_v, py_v, z_v, tris, np.flatnonzero(dots > 1e-12).astype(np.int32), res)
    return z_f, tri_f, z_b


def _triangle_regions(body_tris, v_regs):
    """Winding-invariant, L/R-symmetric triangle region via majority vote with core-first tie-break."""
    import numpy as np

    r0 = v_regs[body_tris[:, 0]]
    r1 = v_regs[body_tris[:, 1]]
    r2 = v_regs[body_tris[:, 2]]
    tie = np.minimum(np.minimum(r0, r1), r2)
    return np.where((r0 == r1) | (r0 == r2), r0, np.where(r1 == r2, r1, tie))


def infer_covered_vertex_mask(
    body_verts, body_tris, garment_meshes, body_vert_regions, *,
    orient=None, cameras=8, exempt_regions=DEFAULT_EXEMPT_REGIONS, resolution=128,
):
    """Auto-infer body vertices expected to be covered from rest-pose garment occlusion across cameras."""
    import numpy as np

    n_v = len(body_verts)
    if n_v == 0 or len(body_tris) == 0:
        return np.zeros(n_v, dtype=bool)
    exempt_ids = {REGION_TO_ID[r] for r in (exempt_regions or ()) if r in REGION_TO_ID}
    g_verts, g_tris = _merge_garment_meshes(garment_meshes)
    if len(g_tris) == 0:
        return np.zeros(n_v, dtype=bool)

    cams = build_audit_cameras(body_verts, [(g_verts, g_tris)], orient=orient, cameras=cameras, resolution=resolution)
    w_sign = mesh_winding_sign(body_verts, body_tris)
    tri_reg = _triangle_regions(body_tris, body_vert_regions)
    n_reg = len(BODY_REGIONS)
    tot_px, occ_px = np.zeros(n_reg, dtype=np.int64), np.zeros(n_reg, dtype=np.int64)
    n_t = len(body_tris)
    tri_tot, tri_occ = np.zeros(n_t, dtype=np.int64), np.zeros(n_t, dtype=np.int64)
    for cam in cams:
        bz, btri, _bb = rasterize_mesh_ortho(body_verts, body_tris, cam, split_facing=True, facing_sign=w_sign)
        gz, _gtri = rasterize_mesh_ortho(g_verts, g_tris, cam, split_facing=False)
        vis = btri >= 0
        if not np.any(vis):
            continue
        vis_tris = btri[vis]
        regs = tri_reg[vis_tris]
        occ = gz[vis] <= bz[vis] + 0.0005
        np.add.at(tot_px, regs, 1)
        np.add.at(occ_px, regs[occ], 1)
        np.add.at(tri_tot, vis_tris, 1)
        if np.any(occ):
            np.add.at(tri_occ, vis_tris[occ], 1)

    occ_tris = (tri_tot > 0) & (tri_occ * 4 >= tri_tot * 3)
    mask = np.zeros(n_v, dtype=bool)
    if np.any(occ_tris):
        mask[body_tris[occ_tris].ravel()] = True

    reg_frac = {
        r_id: (float(occ_px[r_id]) / float(tot_px[r_id])) if tot_px[r_id] > 0 else 0.0
        for r_id in range(n_reg)
    }
    # Expand sleeve/underarm regions when covered on most sides (catches open kimono cuffs & armholes
    # without falsely flagging intentional necklines or shirt hems on torso/pelvis).
    sleeve_regs = set()
    for name in ("upper_arm_l", "upper_arm_r", "forearm_l", "forearm_r"):
        r_id = REGION_TO_ID[name]
        if r_id not in exempt_ids and reg_frac[r_id] >= 0.50:
            sleeve_regs.add(r_id)
    for side in ("l", "r"):
        ua_id = REGION_TO_ID["underarm_" + side]
        if ua_id not in exempt_ids and reg_frac[REGION_TO_ID["chest"]] >= 0.40:
            if reg_frac[REGION_TO_ID["shoulder_" + side]] >= 0.35 or reg_frac[REGION_TO_ID["upper_arm_" + side]] >= 0.35:
                sleeve_regs.add(ua_id)
    if sleeve_regs:
        mask |= np.isin(body_vert_regions, list(sleeve_regs))
    if exempt_ids:
        mask &= ~np.isin(body_vert_regions, list(exempt_ids))
    return mask


def _cluster_findings(mask, kind, pose, cam, reg_img, z_img, depth_img, *, min_pixels=4, min_area_cm2=0.15):
    import numpy as np

    if not np.any(mask):
        return []
    res, px_m = cam["res"], cam["pixel_size_m"]
    px_cm2 = (px_m * 100.0) ** 2
    findings = []
    for r_id in np.unique(reg_img[mask]):
        ys, xs = np.nonzero(mask & (reg_img == r_id))
        if len(xs) < min_pixels:
            continue
        pts_set = set(zip(ys.tolist(), xs.tolist()))
        while pts_set:
            seed = pts_set.pop()
            comp, stack = [seed], [seed]
            while stack:
                cy, cx = stack.pop()
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        nb = (cy + dy, cx + dx)
                        if nb in pts_set:
                            pts_set.remove(nb)
                            comp.append(nb)
                            stack.append(nb)
            cnt = len(comp)
            area_cm2 = cnt * px_cm2
            if cnt < min_pixels or area_cm2 < min_area_cm2:
                continue
            cy_a = np.fromiter((p[0] for p in comp), dtype=np.int32, count=cnt)
            cx_a = np.fromiter((p[1] for p in comp), dtype=np.int32, count=cnt)
            mx, my = float(np.mean(cx_a)) + 0.5, float(np.mean(cy_a)) + 0.5
            mz = float(np.mean(z_img[cy_a, cx_a]))
            u_w = (mx - 0.5 * res) * px_m + cam["u_mid"]
            v_w = (0.5 * res - my) * px_m + cam["v_mid"]
            wc = cam["target"] + u_w * cam["right"] + v_w * cam["up"] + mz * cam["fwd"]
            max_mm = round(float(np.max(depth_img[cy_a, cx_a])) * 1000.0, 2) if kind == "poke_through" else 0.0
            findings.append({
                "pose": str(pose), "region": BODY_REGIONS[int(r_id)], "camera": cam["name"],
                "kind": kind, "area_cm2": round(float(area_cm2), 2), "pixel_count": int(cnt),
                "max_depth_mm": float(max_mm),
                "bbox_px": [int(cx_a.min()), int(cy_a.min()), int(cx_a.max()), int(cy_a.max())],
                "world_centroid": [round(float(wc[0]), 4), round(float(wc[1]), 4), round(float(wc[2]), 4)],
                "image_path": None,
            })
    return findings


def write_png_rgb(path, rgb):
    """Write an (H, W, 3) uint8 RGB array to a standard PNG file using stdlib zlib + struct only."""
    import numpy as np

    target = require_write_path(path, forbid_symlinks=True)
    arr = np.ascontiguousarray(rgb, dtype=np.uint8)
    h, w, _ = arr.shape
    raw = b"".join(b"\x00" + arr[row].tobytes() for row in range(h))

    def _chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw, 6)) + _chunk(b"IEND", b"")
    if target.parent and not target.parent.exists():
        require_write_path(target.parent, forbid_symlinks=True)
        os.makedirs(target.parent, exist_ok=True)
    target = require_write_path(target, forbid_symlinks=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(target), flags, 0o666)
    try:
        fh = os.fdopen(fd, "wb")
    except Exception:
        os.close(fd)
        raise
    with fh:
        fh.write(png)
    return str(target)


def _render_diagnostic_png(path, cam, bz, btri, gz, gtri, b_norms, g_norms, poke_mask, gap_mask, findings):
    import numpy as np

    res = cam["res"]
    rgb = np.full((res, res, 3), (24, 28, 36), dtype=np.uint8)
    light = -cam["fwd"] * 0.8 + cam["up"] * 0.45 + cam["right"] * 0.35
    light /= max(float(np.linalg.norm(light)), 1e-8)

    b_vis = (btri >= 0) & (bz <= gz + 0.00025)
    if np.any(b_vis):
        sh = 0.35 + 0.65 * np.abs(b_norms[btri[b_vis]] @ light)
        rgb[b_vis] = np.clip(np.stack([sh * 155, sh * 140, sh * 128], axis=-1), 0, 255).astype(np.uint8)
    g_vis = (gtri >= 0) & (~b_vis)
    if np.any(g_vis):
        sh = 0.35 + 0.65 * np.abs(g_norms[gtri[g_vis]] @ light)
        rgb[g_vis] = np.clip(np.stack([sh * 105, sh * 128, sh * 158], axis=-1), 0, 255).astype(np.uint8)
    if np.any(gap_mask):
        rgb[gap_mask] = (255, 165, 25)
    if np.any(poke_mask):
        rgb[poke_mask] = (245, 45, 45)
    for f in findings:
        x0, y0, x1, y1 = f["bbox_px"]
        x0, y0, x1, y1 = max(0, x0 - 1), max(0, y0 - 1), min(res - 1, x1 + 1), min(res - 1, y1 + 1)
        col = (255, 80, 80) if f["kind"] == "poke_through" else (255, 210, 70)
        rgb[y0, x0:x1 + 1] = col
        rgb[y1, x0:x1 + 1] = col
        rgb[y0:y1 + 1, x0] = col
        rgb[y0:y1 + 1, x1] = col
    return write_png_rgb(path, rgb)


def _tri_unit_normals(verts, tris):
    import numpy as np

    if len(verts) == 0 or len(tris) == 0:
        return np.zeros((0, 3), dtype=np.float64)
    n = np.cross(verts[tris[:, 1]] - verts[tris[:, 0]], verts[tris[:, 2]] - verts[tris[:, 0]])
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)


def audit_pose_visibility(
    body_verts, body_tris, garment_meshes, *, pose="rest", cameras=8, orient=None,
    body_frame=None, bones=None, body_vert_regions=None, covered_region_mask=None,
    exempt_regions=DEFAULT_EXEMPT_REGIONS, body_tri_pen_m=None, hidden_body_tris=None,
    resolution=256, min_pixels=4, min_area_cm2=0.15, output_dir=None, render_all_views=False,
):
    """Multi-camera Z-buffer visibility audit distinguishing ``poke_through`` vs ``open_gap``."""
    import numpy as np

    safe_out_dir = None
    if output_dir is not None and str(output_dir).strip():
        safe_out_dir = require_write_path(output_dir, forbid_symlinks=True)

    bv, bt = np.asarray(body_verts, dtype=np.float64), np.asarray(body_tris, dtype=np.int32)
    if len(bv) == 0 or len(bt) == 0:
        return []
    v_regs = (
        np.asarray(body_vert_regions, dtype=np.int16)
        if body_vert_regions is not None else classify_body_vertex_regions(bv, body_frame, bones=bones)
    )
    gv, gt = _merge_garment_meshes(garment_meshes)
    if covered_region_mask is None:
        cov_v = infer_covered_vertex_mask(
            bv, bt, [(gv, gt)], v_regs, orient=orient, cameras=cameras, exempt_regions=exempt_regions,
        )
    else:
        cov_v = np.asarray(covered_region_mask, dtype=bool)
        if len(cov_v) != len(bv):
            raise ValueError("covered_region_mask length must match body_verts")

    exempt_ids = {REGION_TO_ID[r] for r in (exempt_regions or ()) if r in REGION_TO_ID}
    tri_reg = _triangle_regions(bt, v_regs)
    visible_tri = np.ones(len(bt), dtype=bool)
    if hidden_body_tris:
        for ti in hidden_body_tris:
            if 0 <= int(ti) < len(visible_tri):
                visible_tri[int(ti)] = False
    non_exempt_tri = ~np.isin(tri_reg, list(exempt_ids)) if exempt_ids else np.ones(len(bt), dtype=bool)
    covered_tri = cov_v[bt[:, 0]] & cov_v[bt[:, 1]] & cov_v[bt[:, 2]] & visible_tri & non_exempt_tri
    tri_pen = (
        np.asarray(body_tri_pen_m, dtype=np.float64)
        if (body_tri_pen_m is not None and len(body_tri_pen_m) == len(bt))
        else np.zeros(len(bt), dtype=np.float64)
    )

    cams = build_audit_cameras(bv, [(gv, gt)], orient=orient, cameras=cameras, resolution=resolution)
    w_sign = mesh_winding_sign(bv, bt)
    b_norms = _tri_unit_normals(bv, bt) * w_sign
    g_norms = _tri_unit_normals(gv, gt) if len(gt) > 0 else np.zeros((0, 3), dtype=np.float64)
    eps, all_findings = 0.00025, []

    for cam in cams:
        bz, btri, bback = rasterize_mesh_ortho(bv, bt, cam, split_facing=True, facing_sign=w_sign)
        gz, gtri = rasterize_mesh_ortho(gv, gt, cam, split_facing=False)
        hit = btri >= 0
        if not np.any(hit):
            continue
        safe_ti = np.where(hit, btri, 0)
        body_wins = hit & (bz < gz - eps) & visible_tri[safe_ti]
        poke_ray = body_wins & np.isfinite(gz) & np.isfinite(bback) & (gz > bz + eps) & (gz < bback - eps)
        poke_3d = body_wins & (tri_pen[safe_ti] > 0.0003)
        poke_mask = poke_ray | poke_3d
        gap_mask = body_wins & (~poke_mask) & covered_tri[safe_ti]

        ndot = np.abs(b_norms[safe_ti] @ cam["fwd"])
        ray_dz = np.where(poke_ray, gz, 0.0) - np.where(poke_ray, bz, 0.0)
        depth_img = np.maximum(
            np.where(poke_ray, ray_dz * np.maximum(0.25, ndot), 0.0),
            np.where(body_wins, tri_pen[safe_ti], 0.0),
        )
        reg_img = np.where(hit, tri_reg[safe_ti], -1)
        cam_findings = _cluster_findings(
            poke_mask, "poke_through", pose, cam, reg_img, bz, depth_img, min_pixels=min_pixels, min_area_cm2=min_area_cm2,
        ) + _cluster_findings(
            gap_mask, "open_gap", pose, cam, reg_img, bz, depth_img, min_pixels=min_pixels, min_area_cm2=min_area_cm2,
        )
        if safe_out_dir is not None and (cam_findings or render_all_views):
            fname = "%s_%s.png" % (safe_filename(pose, fallback="pose"), safe_filename(cam["name"], fallback="view"))
            out_path = str(require_write_path(safe_out_dir / fname, forbid_symlinks=True))
            out_path = _render_diagnostic_png(out_path, cam, bz, btri, gz, gtri, b_norms, g_norms, poke_mask, gap_mask, cam_findings)
            for f in cam_findings:
                f["image_path"] = out_path
        all_findings.extend(cam_findings)

    all_findings.sort(key=lambda f: (0 if f["kind"] == "poke_through" else 1, -f["max_depth_mm"], -f["area_cm2"], f["pose"], f["camera"], f["region"]))
    return all_findings
