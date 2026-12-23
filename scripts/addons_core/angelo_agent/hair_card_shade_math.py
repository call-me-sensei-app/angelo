# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy Hair-Card Volume Normals, Optical-Depth AO, Scalp Fade Cap & Accessories (zero bpy)."""

import math

import numpy as np

from .hair_card_atlas_math import slot_uv_rect
from .hair_card_scalp_math import chart_to_world, hairline_elevation_deg, signed_hairline_distance


def hex_to_linear_rgb(hex_str):
    s = str(hex_str or "#F7D982").lstrip("#")
    if len(s) != 6:
        return np.array([0.85, 0.72, 0.45], dtype=np.float32)
    a = np.array([int(s[0:2], 16) / 255.0, int(s[2:4], 16) / 255.0, int(s[4:6], 16) / 255.0], dtype=np.float32)
    return np.where(a <= 0.04045, a / 12.92, np.power((a + 0.055) / 1.055, 2.4)).astype(np.float32)


def volume_normals_for_layer(pts_all, chart, layer_item):
    """Compute layer-local volume-proxy outward normals (cranial dome OR swept ponytail spine)."""
    n_s, n_p, _ = pts_all.shape
    origin, basis, rad = chart["origin"], chart["basis"], chart["ellipsoid_radii"]

    if layer_item.get("tie_info") is not None and n_s > 0:
        spine = np.mean(pts_all, axis=0)
        rel = pts_all - spine[None, :, :]
        rn = np.linalg.norm(rel, axis=2, keepdims=True)
        fb = pts_all - origin[None, None, :]
        fb_u = fb / np.maximum(np.linalg.norm(fb, axis=2, keepdims=True), 1e-8)
        return np.where(rn > 1e-4, rel / np.maximum(rn, 1e-8), fb_u)

    loc = (pts_all.reshape(-1, 3) - origin[None, :]) @ basis
    n_loc = loc / np.maximum(rad * rad, 1e-8)[None, :]
    n_loc /= np.maximum(np.linalg.norm(n_loc, axis=1, keepdims=True), 1e-8)
    return (n_loc @ basis.T).reshape(n_s, n_p, 3)


def build_scalp_cap_mesh(chart, lay, atlas_res):
    """Build scalp-conforming fade/underlay cap mapped directly onto the STUBBLE density-ramp tile!"""
    reg = dict(lay.get("region") or {})
    hl_cfg = chart["hairline_cfg"]
    drop = float(reg.get("drop_behind_ear", 0.0))
    f_start = float(reg.get("fade_start", 0.0))
    f_end = max(f_start + 0.02, float(reg.get("fade_end", 0.06)))
    u0, v0, u1, v1 = slot_uv_rect("STUBBLE", atlas_res)

    n_az, n_el = 44, 16
    az_vals = np.linspace(0.0, 360.0, n_az, endpoint=False)
    el_mins = hairline_elevation_deg(az_vals, hl_cfg, drop_behind_ear=drop)
    verts, v_nrms, quads, uvs, roots_t = [], [], [], [], []

    for ie in range(n_el):
        fe = ie / float(n_el - 1)
        els = el_mins - 1.5 + fe * (85.0 - (el_mins - 1.5))
        pts, nrms = chart_to_world(chart, az_vals, els, offset_hu=0.015)
        h_vals = signed_hairline_distance(az_vals, els, hl_cfg, drop_behind_ear=drop)
        for ia in range(n_az):
            verts.append(pts[ia])
            v_nrms.append(nrms[ia])
            roots_t.append(float(np.clip((h_vals[ia] - f_start) / max(1e-4, f_end - f_start), 0.0, 1.0)))

    apex_p, apex_n = chart_to_world(chart, 0.0, 89.5, offset_hu=0.015)
    apex_idx = len(verts)
    verts.append(apex_p)
    v_nrms.append(apex_n)
    roots_t.append(1.0)

    def _cap_uv(ia, f_dens):
        cy = (ia / float(n_az)) * 8.0
        frac = cy % 2.0
        u_rel = frac if frac <= 1.0 else (2.0 - frac)
        return (u0 + u_rel * (u1 - u0), v0 + float(np.clip(f_dens, 0.0, 1.0)) * (v1 - v0))

    loop_nrms, loop_ao = [], []
    for ie in range(n_el - 1):
        for ia in range(n_az):
            ian = (ia + 1) % n_az
            a, b = ie * n_az + ia, ie * n_az + ian
            c, d = (ie + 1) * n_az + ian, (ie + 1) * n_az + ia
            fn = np.cross(verts[b] - verts[a], verts[c] - verts[a])
            if float(np.dot(fn, v_nrms[a])) < 0.0:
                quad, ia_list, vi_list = (a, d, c, b), (ia, ia, ian, ian), (a, d, c, b)
            else:
                quad, ia_list, vi_list = (a, b, c, d), (ia, ian, ian, ia), (a, b, c, d)
            quads.append(quad)
            for idx_u, vi in zip(ia_list, vi_list):
                uvs.append(_cap_uv(idx_u, roots_t[vi]))
                loop_nrms.append(v_nrms[vi])
                ao = 0.42 + 0.16 * (1.0 - roots_t[vi])
                loop_ao.append((ao, ao, ao))

    tris_cap = []
    last_row = (n_el - 1) * n_az
    for ia in range(n_az):
        ian = (ia + 1) % n_az
        a, b, c = last_row + ia, last_row + ian, apex_idx
        fn = np.cross(verts[b] - verts[a], verts[c] - verts[a])
        if float(np.dot(fn, v_nrms[apex_idx])) < 0.0:
            face = (a, c, b)
            uv_f = (_cap_uv(ia, 1.0), _cap_uv(ia, 1.0), _cap_uv(ian, 1.0))
            n_f = (v_nrms[a], v_nrms[c], v_nrms[b])
        else:
            face = (a, b, c)
            uv_f = (_cap_uv(ia, 1.0), _cap_uv(ian, 1.0), _cap_uv(ia, 1.0))
            n_f = (v_nrms[a], v_nrms[b], v_nrms[c])
        tris_cap.append((face, uv_f, n_f, (0.42, 0.42, 0.42)))

    return {
        "verts": np.asarray(verts, dtype=np.float64),
        "faces": [tuple(q) for q in quads] + [t[0] for t in tris_cap],
        "uvs": list(uvs) + [uv for t in tris_cap for uv in t[1]],
        "loop_normals": [tuple(n) for n in loop_nrms] + [tuple(n) for t in tris_cap for n in t[2]],
        "loop_colors": list(loop_ao) + [t[3] for t in tris_cap for _ in range(3)],
        "card_count": 1,
        "tri_count": len(quads) * 2 + len(tris_cap),
    }


def compute_optical_depth_ao(verts_arr, layer_shells, chart):
    """Coverage-weighted 24^3 optical-depth AO (density-normalized so hero LOD preserves brightness!)."""
    n_v = len(verts_arr)
    if n_v == 0:
        return np.ones(0, dtype=np.float32)
    vmin = verts_arr.min(axis=0) - 1e-4
    vmax = verts_arr.max(axis=0) + 1e-4
    span = np.maximum(vmax - vmin, 1e-4)
    g_res = 24
    coords = np.clip(((verts_arr - vmin[None, :]) / span[None, :] * (g_res - 1)).astype(np.int32), 0, g_res - 1)
    grid = np.zeros((g_res, g_res, g_res), dtype=np.float32)
    np.add.at(grid, (coords[:, 0], coords[:, 1], coords[:, 2]), 1.0)
    occ = grid[grid > 0.5]
    norm_scale = float(np.percentile(occ, 75)) if len(occ) > 0 else 1.0
    dens = np.clip(grid / max(norm_scale, 1.0), 0.0, 2.5)

    dirs = verts_arr - chart["origin"][None, :]
    dirs = dirs / np.maximum(np.linalg.norm(dirs, axis=1, keepdims=True), 1e-8)
    step_m = 0.032 * chart["hu"]
    tau = np.zeros(n_v, dtype=np.float32)
    for k in range(1, 5):
        probe = verts_arr + dirs * (step_m * k)
        pc = np.clip(((probe - vmin[None, :]) / span[None, :] * (g_res - 1)).astype(np.int32), 0, g_res - 1)
        tau += dens[pc[:, 0], pc[:, 1], pc[:, 2]] * (0.28 / float(k))

    max_sh = max(1.0, float(np.max(layer_shells)) if len(layer_shells) else 1.0)
    shell_ao = 0.72 + 0.28 * np.clip(layer_shells / max_sh, 0.0, 1.0)
    return np.clip(np.exp(-0.55 * tau) * shell_ao, 0.30, 1.0).astype(np.float32)


def build_accessories_geometry(chart, recipe):
    """Build anchored 3D ponytail tie bands & flower pins (separate from hair card material!)."""
    accs = recipe.get("accessories") or ()
    anchors = recipe.get("anchors") or {}
    out = []
    hu = chart["hu"]
    for idx, acc in enumerate(accs):
        kind = str(acc.get("kind") or "").lower()
        anc_cfg = anchors.get(acc.get("anchor", "tie")) or {"az": 180.0, "el": 44.0, "offset_hu": 0.055, "radius_hu": 0.068}
        if kind == "tie_band":
            az, el, off = float(anc_cfg.get("az", 180.0)), float(anc_cfg.get("el", 44.0)), float(anc_cfg.get("offset_hu", 0.055))
            pos, nrm = chart_to_world(chart, az, el, offset_hu=off)
            nrm /= max(float(np.linalg.norm(nrm)), 1e-8)
            tr = np.cross(chart["up"], nrm)
            tr = tr / max(float(np.linalg.norm(tr)), 1e-8) if float(np.linalg.norm(tr)) > 1e-5 else chart["right"]
            tu = np.cross(nrm, tr)
            R = float(acc.get("radius_hu", 0.072)) * hu
            r_tube = 0.014 * hu
            nu, nv = 16, 8
            verts, faces = [], []
            for i in range(nu):
                a = 2.0 * math.pi * i / nu
                ring_d = math.cos(a) * tr + math.sin(a) * tu
                c_pt = pos + ring_d * R
                for j in range(nv):
                    b = 2.0 * math.pi * j / nv
                    verts.append(c_pt + (math.cos(b) * ring_d + math.sin(b) * nrm) * r_tube)
            for i in range(nu):
                inext = (i + 1) % nu
                for j in range(nv):
                    jnext = (j + 1) % nv
                    faces.append((i * nv + j, inext * nv + j, inext * nv + jnext, i * nv + jnext))
            out.append({"name": f"TieBand_{idx}", "verts": np.asarray(verts, dtype=np.float64), "faces": faces, "color_hex": acc.get("color_hex", "#2A1F1A")})
        elif kind == "flower_pin":
            az = float(anc_cfg.get("az", 180.0)) + float(acc.get("az_offset", -35.0))
            el = float(anc_cfg.get("el", 44.0)) + float(acc.get("el_offset", 6.0))
            pos, nrm = chart_to_world(chart, az, el, offset_hu=0.072)
            nrm /= max(float(np.linalg.norm(nrm)), 1e-8)
            tr = np.cross(chart["up"], nrm)
            tr = tr / max(float(np.linalg.norm(tr)), 1e-8) if float(np.linalg.norm(tr)) > 1e-5 else chart["right"]
            tu = np.cross(nrm, tr)
            sc = float(acc.get("scale_hu", 0.045)) * hu
            verts = [pos + nrm * (0.18 * sc)]
            faces = []
            for p_i in range(5):
                ang = 2.0 * math.pi * p_i / 5.0
                d_p = math.cos(ang) * tr + math.sin(ang) * tu
                side_p = -math.sin(ang) * tr + math.cos(ang) * tu
                b0 = len(verts)
                verts.append(pos + d_p * (0.28 * sc) - side_p * (0.26 * sc) + nrm * (0.08 * sc))
                verts.append(pos + d_p * (0.95 * sc) + nrm * (0.14 * sc))
                verts.append(pos + d_p * (0.28 * sc) + side_p * (0.26 * sc) + nrm * (0.08 * sc))
                faces.append((0, b0, b0 + 1, b0 + 2))
            out.append({"name": f"FlowerPin_{idx}", "verts": np.asarray(verts, dtype=np.float64), "faces": faces, "color_hex": acc.get("color_hex", "#E6C775")})
    return out
