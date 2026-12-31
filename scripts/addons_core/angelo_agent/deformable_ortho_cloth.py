# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Vectorized orthotropic UV rest metrics, per-panel KES buffers, puckering & NumPy kernels."""

import json
import math
import numpy as np

from .cloth_fabric_kes import (
    PANEL_FABRICS_PROP,
    read_panel_fabrics,
    resolve_directional_fabric,
    solver_bend_base_gain,
    solver_bend_ratios,
    solver_ortho_tuple,
)
from .garment_studio_spec import ATTR_PANEL_ID, PATTERN_META_PROP, UV_METRIC_NAME


def _resolve_grain_rad_array(nt, grain_angles_deg, tri_panel_ids):
    ang = np.zeros(nt, dtype=np.float64)
    if grain_angles_deg is None or tri_panel_ids is None or nt == 0:
        return ang
    pids = np.asarray(tri_panel_ids, dtype=np.int32).reshape(-1)
    if isinstance(grain_angles_deg, dict):
        for pid, deg in grain_angles_deg.items():
            if abs(float(deg)) > 1e-4:
                ang[pids == int(pid)] = -math.radians(float(deg))
    else:
        for pid, deg in enumerate(grain_angles_deg):
            if abs(float(deg)) > 1e-4:
                ang[pids == pid] = -math.radians(float(deg))
    return ang


def compute_uv_triangle_rest_data(rest_pos, tris, uv_coords=None, grain_angles_deg=None, tri_panel_ids=None):
    """Vectorized precomputation of ``(dm_inv[T,4], area[T])`` in 2D metric pattern ``(U=weft, V=warp)`` grain space."""
    p = np.asarray(rest_pos, dtype=np.float64)
    t = np.asarray(tris, dtype=np.int32).reshape(-1, 3) if len(tris) else np.zeros((0, 3), dtype=np.int32)
    nt = len(t)
    dm_inv = np.zeros((nt, 4), dtype=np.float32)
    areas = np.zeros(nt, dtype=np.float32)
    if nt == 0:
        return dm_inv, areas

    used_uv = np.zeros(nt, dtype=bool)
    if uv_coords is not None and len(uv_coords) >= len(p):
        uv = np.asarray(uv_coords, dtype=np.float64)
        u0, v0 = uv[t[:, 0], 0], uv[t[:, 0], 1]
        du1, dv1 = uv[t[:, 1], 0] - u0, uv[t[:, 1], 1] - v0
        du2, dv2 = uv[t[:, 2], 0] - u0, uv[t[:, 2], 1] - v0
        rad = _resolve_grain_rad_array(nt, grain_angles_deg, tri_panel_ids)
        if np.any(rad != 0.0):
            ca, sa = np.cos(rad), np.sin(rad)
            du1, dv1 = du1 * ca - dv1 * sa, du1 * sa + dv1 * ca
            du2, dv2 = du2 * ca - dv2 * sa, du2 * sa + dv2 * ca
        det = du1 * dv2 - du2 * dv1
        ok = np.abs(det) > 1e-10
        if np.any(ok):
            inv = 1.0 / det[ok]
            dm_inv[ok, 0] = (dv2[ok] * inv).astype(np.float32)
            dm_inv[ok, 1] = (-du2[ok] * inv).astype(np.float32)
            dm_inv[ok, 2] = (-dv1[ok] * inv).astype(np.float32)
            dm_inv[ok, 3] = (du1[ok] * inv).astype(np.float32)
            areas[ok] = (0.5 * np.abs(det[ok])).astype(np.float32)
            used_uv = ok

    fb = ~used_uv
    if np.any(fb):
        tf = t[fb]
        e1 = p[tf[:, 1]] - p[tf[:, 0]]
        e2 = p[tf[:, 2]] - p[tf[:, 0]]
        l1 = np.linalg.norm(e1, axis=1)
        ok1 = l1 > 1e-8
        ux = np.zeros_like(e1)
        ux[ok1] = e1[ok1] / l1[ok1, None]
        x2 = np.einsum("ij,ij->i", e2, ux)
        y2 = np.linalg.norm(e2 - x2[:, None] * ux, axis=1)
        ok2 = ok1 & (y2 > 1e-8)
        if np.any(ok2):
            idx = np.flatnonzero(fb)[ok2]
            det3 = l1[ok2] * y2[ok2]
            dm_inv[idx, 0] = (1.0 / l1[ok2]).astype(np.float32)
            dm_inv[idx, 1] = (-x2[ok2] / det3).astype(np.float32)
            dm_inv[idx, 2] = 0.0
            dm_inv[idx, 3] = (1.0 / y2[ok2]).astype(np.float32)
            areas[idx] = (0.5 * det3).astype(np.float32)
    return dm_inv, areas


def compute_pattern_vertex_masses(num_verts, tris, tri_area, tri_gsm):
    """Accumulate physical vertex mass (kg) strictly from undeformed metric pattern area * GSM / 1000."""
    mass = np.zeros(num_verts, dtype=np.float64)
    if len(tris) > 0 and len(tri_area) == len(tris):
        t = np.asarray(tris, dtype=np.int32).reshape(-1, 3)
        tm = np.maximum(np.asarray(tri_area, dtype=np.float64), 1e-9) * (np.asarray(tri_gsm, dtype=np.float64) * 0.001)
        share = tm / 3.0
        for col in range(3):
            np.add.at(mass, t[:, col], share)
    pos_m = mass[mass > 1e-8]
    fallback = float(np.median(pos_m)) if len(pos_m) else 0.002
    return np.maximum(mass, max(1e-5, fallback * 0.25))


def build_per_panel_cloth_buffers(
    num_verts,
    tris,
    hinges,
    *,
    uv_coords=None,
    tri_panel_ids=None,
    panel_names=(),
    panel_fabrics=None,
    grain_angles_deg=None,
    tri_area=None,
    default_preset="COTTON_POPLIN",
    default_behavior="LINEAR",
):
    """Build per-triangle orthotropic KES tuples, per-panel grain-rotated directional hinge scales & vertex mass."""
    t = np.asarray(tris, dtype=np.int32).reshape(-1, 3) if len(tris) else np.zeros((0, 3), dtype=np.int32)
    h = np.asarray(hinges, dtype=np.int32).reshape(-1, 4) if len(hinges) else np.zeros((0, 4), dtype=np.int32)
    nt, nh = len(t), len(h)
    panel_fabrics = panel_fabrics or {}
    default_dir = resolve_directional_fabric(default_preset, behavior=default_behavior)
    default_ortho = solver_ortho_tuple(default_dir)
    default_br = solver_bend_ratios(default_dir)
    default_bg = solver_bend_base_gain(default_dir)

    pid_to_dir = {}
    for pid, pname in enumerate(panel_names):
        entry = panel_fabrics.get(pname) or panel_fabrics.get(str(pid))
        if entry is not None:
            pid_to_dir[pid] = entry
    # Cache per-panel tuples once instead of recomputing per triangle.
    pid_ortho = {pid: solver_ortho_tuple(dp) for pid, dp in pid_to_dir.items()}
    pid_br = {pid: solver_bend_ratios(dp) for pid, dp in pid_to_dir.items()}
    pid_bg = {pid: solver_bend_base_gain(dp) for pid, dp in pid_to_dir.items()}

    tri_ortho = np.zeros((nt, 4), dtype=np.float32)
    tri_gsm = np.full(nt, float(default_dir["gsm"]), dtype=np.float64)
    vert_gsm_acc = np.zeros(num_verts, dtype=np.float64)
    vert_bend_acc = np.zeros(num_verts, dtype=np.float64)
    vert_shrink_acc = np.zeros(num_verts, dtype=np.float64)
    vert_cnt = np.zeros(num_verts, dtype=np.int32)
    max_bend_nl = float(default_dir["bend_nonlinear"])
    min_strain_lim = float(default_dir.get("strain_limit", 1.12))
    panel_puck_verts = {}

    if nt > 0:
        pids = np.asarray(tri_panel_ids, dtype=np.int32) if (tri_panel_ids is not None and len(tri_panel_ids) == nt) else np.full(nt, -1, dtype=np.int32)
        for pid in np.unique(pids):
            pid_i = int(pid)
            mask = pids == pid_i
            dp = pid_to_dir.get(pid_i, default_dir)
            tri_ortho[mask] = pid_ortho.get(pid_i, default_ortho)
            tri_gsm[mask] = float(dp["gsm"])
            max_bend_nl = max(max_bend_nl, float(dp["bend_nonlinear"]))
            min_strain_lim = min(min_strain_lim, float(dp.get("strain_limit", 1.12)))
            t_sub = t[mask]
            bg = float(pid_bg.get(pid_i, default_bg))
            shr = float(dp.get("elastic_shrink", 1.0))
            gsm_v = float(dp["gsm"])
            for col in range(3):
                vi = t_sub[:, col]
                np.add.at(vert_gsm_acc, vi, gsm_v)
                np.add.at(vert_bend_acc, vi, bg)
                np.add.at(vert_shrink_acc, vi, shr)
                np.add.at(vert_cnt, vi, 1)
            pp = float(dp.get("puckering", 0.0))
            if pp > 1e-4:
                for vi in np.unique(t_sub):
                    panel_puck_verts[int(vi)] = max(panel_puck_verts.get(int(vi), 0.0), pp)

    ok_v = vert_cnt > 0
    vert_gsm = np.where(ok_v, vert_gsm_acc / np.maximum(vert_cnt, 1), float(default_dir["gsm"]))
    vert_bend = np.where(ok_v, vert_bend_acc / np.maximum(vert_cnt, 1), float(default_bg))
    vert_shrink = np.where(ok_v, vert_shrink_acc / np.maximum(vert_cnt, 1), 1.0)

    # Map each interior hinge edge (v2, v3) to its panel ID & panel-specific grain-rotated bending ratio.
    hinge_dir_mult = np.ones(nh, dtype=np.float32)
    if nh > 0 and uv_coords is not None and len(uv_coords) >= num_verts:
        edge_pid = {}
        if nt > 0 and tri_panel_ids is not None and len(tri_panel_ids) == nt:
            for ti in range(nt):
                pid_i = int(tri_panel_ids[ti])
                a, b, c = int(t[ti, 0]), int(t[ti, 1]), int(t[ti, 2])
                for u_i, v_i in ((a, b), (b, c), (c, a)):
                    k = (u_i, v_i) if u_i < v_i else (v_i, u_i)
                    if k not in edge_pid:
                        edge_pid[k] = pid_i
        uv = np.asarray(uv_coords, dtype=np.float64)
        for hi in range(nh):
            v2, v3 = int(h[hi, 2]), int(h[hi, 3])
            k = (v2, v3) if v2 < v3 else (v3, v2)
            pid_i = edge_pid.get(k, -1)
            du = float(uv[v3, 0] - uv[v2, 0])
            dv = float(uv[v3, 1] - uv[v2, 1])
            if grain_angles_deg is not None and pid_i >= 0:
                deg = float(grain_angles_deg.get(pid_i, 0.0)) if isinstance(grain_angles_deg, dict) else (
                    float(grain_angles_deg[pid_i]) if pid_i < len(grain_angles_deg) else 0.0
                )
                if abs(deg) > 1e-4:
                    rad = -math.radians(deg)
                    ca, sa = math.cos(rad), math.sin(rad)
                    du, dv = du * ca - dv * sa, du * sa + dv * ca
            n2 = du * du + dv * dv
            if n2 > 1e-12:
                # Bending across hinge edge (v2, v3) bends perpendicular to the hinge edge.
                c2_bend = (dv * dv) / n2  # perpendicular along U (weft)
                s2_bend = (du * du) / n2  # perpendicular along V (warp)
                bias = min(1.0, 4.0 * c2_bend * s2_bend)
                bw, bf, bb = pid_br.get(pid_i, default_br)
                hinge_dir_mult[hi] = float((1.0 - bias) * (bw * s2_bend + bf * c2_bend) + bias * bb)

    vert_mass_kg = None
    if tri_area is not None and len(tri_area) == nt and nt > 0:
        vert_mass_kg = compute_pattern_vertex_masses(num_verts, t, tri_area, tri_gsm)
    elif uv_coords is not None and len(uv_coords) >= num_verts and nt > 0:
        uv = np.asarray(uv_coords, dtype=np.float64)
        e1u = uv[t[:, 1]] - uv[t[:, 0]]
        e2u = uv[t[:, 2]] - uv[t[:, 0]]
        a_uv = 0.5 * np.abs(e1u[:, 0] * e2u[:, 1] - e1u[:, 1] * e2u[:, 0])
        vert_mass_kg = compute_pattern_vertex_masses(num_verts, t, a_uv, tri_gsm)

    return {
        "tri_ortho": tri_ortho,
        "hinge_dir_mult": hinge_dir_mult,
        "vert_gsm": vert_gsm,
        "vert_mass_kg": vert_mass_kg,
        "vert_bend_scale": vert_bend,
        "vert_elastic_shrink": vert_shrink,
        "bend_nonlinear": max_bend_nl,
        "strain_limit": min_strain_lim,
        "panel_puckering": panel_puck_verts,
        "default_ortho": default_ortho,
    }


def apply_seam_puckering(
    hinges,
    hinge_rest,
    seam_vert_puckering,
    *,
    uv_coords=None,
    wavelength_mm=22.0,
    fold_edge_angles=None,
    max_angle_rad=0.28,
):
    """Apply spatial sinusoidal seam-puckering waves and explicit FOLD crease rest angles to hinges."""
    out = np.asarray(hinge_rest, dtype=np.float32).copy()
    if len(hinges) == 0:
        return out
    wl_m = max(0.006, float(wavelength_mm) * 0.001)
    has_uv = uv_coords is not None and len(uv_coords) > 0
    uv = np.asarray(uv_coords, dtype=np.float64) if has_uv else None
    fold_map = fold_edge_angles or {}
    puck_map = seam_vert_puckering or {}
    for hi in range(len(hinges)):
        v2, v3 = int(hinges[hi, 2]), int(hinges[hi, 3])
        ek = (v2, v3) if v2 < v3 else (v3, v2)
        if ek in fold_map:
            out[hi] = float(fold_map[ek])
            continue
        strength = max(float(puck_map.get(v2, 0.0)), float(puck_map.get(v3, 0.0)))
        if strength > 1e-4:
            if has_uv and v2 < len(uv) and v3 < len(uv):
                mid = 0.5 * (uv[v2] + uv[v3])
                phase = (mid[0] + mid[1]) * (math.tau / wl_m)
                wave = math.sin(phase)
            else:
                wave = 1.0 if ((v2 + v3 + hi) & 1) == 0 else -1.0
            out[hi] += float(wave * min(1.0, strength) * max_angle_rad)
    return out


def numpy_ortho_cloth_grad(x, tris, dm_inv, tri_area, stiff_scale, tri_ortho, torn_faces, grad, diag_h):
    """Fully vectorized NumPy implementation matching C++/Metal/CUDA orthotropic + KES membrane."""
    nt = len(tris)
    if nt == 0:
        return
    area = np.asarray(tri_area, dtype=np.float64)
    live = area > 1e-10
    if len(torn_faces) == nt:
        live &= ~np.asarray(torn_faces, dtype=bool)
    if not np.any(live):
        return
    t = tris[live]
    dm = np.asarray(dm_inv[live], dtype=np.float64)
    ar = area[live]
    to = np.asarray(tri_ortho[live], dtype=np.float64)
    i0, i1, i2 = t[:, 0], t[:, 1], t[:, 2]
    a, b = x[i1] - x[i0], x[i2] - x[i0]
    s_sc = (stiff_scale[i0] + stiff_scale[i1] + stiff_scale[i2]) / 3.0
    ku = np.maximum(0.0, to[:, 0]) * s_sc
    kv = np.maximum(0.0, to[:, 1]) * s_sc
    ks = np.maximum(0.0, to[:, 2]) * s_sc
    nl = np.maximum(0.0, to[:, 3])
    c_comp = 1.0 / (1.0 + 0.6 * nl)

    dm00, dm01, dm10, dm11 = dm[:, 0], dm[:, 1], dm[:, 2], dm[:, 3]
    f0 = a * dm00[:, None] + b * dm10[:, None]
    f1 = a * dm01[:, None] + b * dm11[:, None]

    lu = np.maximum(np.linalg.norm(f0, axis=1), 1e-6)
    su = lu - 1.0
    su_c = np.minimum(np.maximum(su, 0.0), 0.5)
    du = np.where(su >= 0.0, ku * su * (1.0 + nl * su_c), ku * c_comp * su)
    hu = np.where(su >= 0.0, ku * (1.0 + 2.0 * nl * su_c), ku * c_comp)

    lv = np.maximum(np.linalg.norm(f1, axis=1), 1e-6)
    sv = lv - 1.0
    sv_c = np.minimum(np.maximum(sv, 0.0), 0.5)
    dv = np.where(sv >= 0.0, kv * sv * (1.0 + nl * sv_c), kv * c_comp * sv)
    hv = np.where(sv >= 0.0, kv * (1.0 + 2.0 * nl * sv_c), kv * c_comp)

    sh = np.einsum("ij,ij->i", f0, f1)
    sh_c = np.minimum(np.abs(sh), 0.75)
    ds_val = ks * sh * (1.0 + 0.5 * nl * sh_c * sh_c)
    hs = ks * (1.0 + 1.5 * nl * sh_c * sh_c)

    P0 = (f0 * (du / lu)[:, None] + f1 * ds_val[:, None]) * ar[:, None]
    P1 = (f1 * (dv / lv)[:, None] + f0 * ds_val[:, None]) * ar[:, None]
    k_diag = hu + hv + hs

    cr = np.cross(f0, f1)
    ratio = np.sqrt(np.maximum(np.einsum("ij,ij->i", cr, cr), 1e-20))
    collapsed = ratio < 0.25
    if np.any(collapsed):
        ka_g = 0.25 * (ku[collapsed] + kv[collapsed])
        gd = ka_g * (ratio[collapsed] - 0.25) / np.maximum(ratio[collapsed], 1e-6)
        P0[collapsed] += np.cross(f1[collapsed], cr[collapsed]) * (gd * ar[collapsed])[:, None]
        P1[collapsed] += np.cross(cr[collapsed], f0[collapsed]) * (gd * ar[collapsed])[:, None]
        k_diag[collapsed] += ka_g

    g1 = P0 * dm00[:, None] + P1 * dm01[:, None]
    g2 = P0 * dm10[:, None] + P1 * dm11[:, None]
    g0 = -(g1 + g2)
    np.add.at(grad, i0, g0)
    np.add.at(grad, i1, g1)
    np.add.at(grad, i2, g2)
    kh = k_diag * ar * (dm00 * dm00 + dm01 * dm01 + dm10 * dm10 + dm11 * dm11)
    np.add.at(diag_h, i0, kh)
    np.add.at(diag_h, i1, kh)
    np.add.at(diag_h, i2, kh)


def numpy_stitch_grad(x, stitches, stitch_k, stitch_rest, stitch_scale, grad, diag_h):
    """Vectorized NumPy implementation matching C++/Metal/CUDA per-stitch rest/scale springs."""
    ns = len(stitches)
    if ns == 0:
        return
    sc = np.asarray(stitch_scale[:ns], dtype=np.float64) if (stitch_scale is not None and len(stitch_scale) >= ns) else np.ones(ns, dtype=np.float64)
    active = sc > 0.0
    if not np.any(active):
        return
    a, b = stitches[active, 0], stitches[active, 1]
    d = x[b] - x[a]
    keff = float(stitch_k) * sc[active]
    rest = np.asarray(stitch_rest[:ns], dtype=np.float64)[active] if (stitch_rest is not None and len(stitch_rest) >= ns) else np.zeros(len(a), dtype=np.float64)
    dist = np.linalg.norm(d, axis=1)
    zero_r = rest <= 1e-6
    engaged = zero_r | ((dist > rest) & (dist > 1e-6))
    factor = np.where(zero_r, keff, np.where(engaged, keff * (dist - rest) / np.maximum(dist, 1e-6), 0.0))
    keff_h = np.where(engaged, keff, 0.0)
    gs = d * factor[:, None]
    np.add.at(grad, a, -gs)
    np.add.at(grad, b, gs)
    np.add.at(diag_h, a, 2.0 * keff_h)
    np.add.at(diag_h, b, 2.0 * keff_h)


def configure_session_aniso(
    sess, *, tri_ortho=None, stitch_rest=None, stitch_scale=None, bend_nonlinear=None, clear_ortho=False,
):
    """Apply orthotropic KES cloth buffers & per-stitch rest/scale onto a ``DeformableSimSession``."""
    if clear_ortho:
        sess.tri_ortho = None
    elif tri_ortho is not None:
        sess.tri_ortho = np.ascontiguousarray(tri_ortho, dtype=np.float32).reshape(-1, 4)
    if stitch_rest is not None:
        sess.stitch_rest = np.ascontiguousarray(stitch_rest, dtype=np.float32).reshape(-1)
    if stitch_scale is not None:
        sess.stitch_scale = np.ascontiguousarray(stitch_scale, dtype=np.float32).reshape(-1)
    if bend_nonlinear is not None:
        sess.bend_nonlinear = max(0.0, float(bend_nonlinear))
    if sess.tri_ortho is not None and sess._tri_dm_inv is None and len(sess.tris):
        sess._tri_dm_inv, sess._tri_area = compute_uv_triangle_rest_data(
            sess.rest_pos, sess.tris, sess.uv_coords, sess.grain_angles_deg, sess.tri_panel_ids,
        )
    if sess.native is not None:
        sess.native.set_cloth_aniso(
            tri_ortho=None if clear_ortho else sess.tri_ortho,
            stitch_rest=sess.stitch_rest,
            stitch_scale=sess.stitch_scale,
            bend_nonlinear=-1.0 if clear_ortho else sess.bend_nonlinear,
        )


def read_mesh_seam_data(mesh, num_verts):
    """Return ``(pairs, stitch_rest, stitch_scale)`` from ``angelo_garment_pattern`` (incl. GATHER seams)."""
    if mesh is None or PATTERN_META_PROP not in mesh:
        return [], [], []
    try:
        meta = json.loads(str(mesh[PATTERN_META_PROP]))
    except (TypeError, ValueError):
        return [], [], []
    raw_pairs = meta.get("sim_stitches") or meta.get("seam_pairs") or ()
    raw_rest = meta.get("stitch_rest") or ()
    raw_scale = meta.get("stitch_scale") or ()
    has_r = len(raw_rest) >= len(raw_pairs)
    has_s = len(raw_scale) >= len(raw_pairs)
    pairs, rests, scales = [], [], []
    for idx, item in enumerate(raw_pairs):
        if isinstance(item, dict):
            a, b = (int(item["a"]), int(item["b"])) if ("a" in item and "b" in item) else ((int(item["button_vert"]), int(item["hole_vert"])) if ("button_vert" in item and "hole_vert" in item) else (-1, -1))
        elif isinstance(item, (list, tuple)) and len(item) >= 2: a, b = int(item[0]), int(item[1])
        else: continue
        if 0 <= a < num_verts and 0 <= b < num_verts and a != b:
            pairs.append((a, b)); rests.append(float(raw_rest[idx]) if has_r else 0.0); scales.append(float(raw_scale[idx]) if has_s else 1.0)
    return pairs, rests, scales


def read_mesh_seam_pairs(mesh, num_verts):
    """Return validated ``(va, vb)`` seam pairs stored in ``angelo_garment_pattern`` metadata, if any."""
    return read_mesh_seam_data(mesh, num_verts)[0]


def extract_metric_uv_verts(mesh):
    """Read metric UV coordinates strictly from ``UV_METRIC_NAME`` (never from packed UVs)."""
    uv_layer = mesh.uv_layers.get(UV_METRIC_NAME)
    if uv_layer is None:
        return None
    n = len(mesh.vertices)
    acc = np.zeros((n, 2), dtype=np.float64)
    cnt = np.zeros(n, dtype=np.int32)
    for poly in mesh.polygons:
        for li in poly.loop_indices:
            vi = mesh.loops[li].vertex_index
            u, v = uv_layer.data[li].uv
            acc[vi, 0] += float(u)
            acc[vi, 1] += float(v)
            cnt[vi] += 1
    ok = cnt > 0
    acc[ok] /= cnt[ok, None]
    return acc


def merge_coupled_panel_buffers(
    sess, *, dm_inv, areas, vert_mass, uv_shrunk, tri_ortho, meta,
    vert_offset, end_v, tri_offset, end_t, stitch_offset, strain_limit,
):
    """Slice-safely merge one target's KES buffers into a single or coupled ``DeformableSimSession``."""
    is_partial = (vert_offset > 0 or end_v < len(sess.pos) or tri_offset > 0 or end_t < len(sess.tris))
    if is_partial and sess._tri_dm_inv is not None and len(sess._tri_dm_inv) == len(dm_inv):
        dm_k, ar_k = sess._tri_dm_inv.copy(), sess._tri_area.copy()
        dm_k[tri_offset:end_t], ar_k[tri_offset:end_t] = dm_inv[tri_offset:end_t], areas[tri_offset:end_t]
        dm_inv, areas = dm_k, ar_k
    sess._tri_dm_inv, sess._tri_area = dm_inv, areas
    sess._base_tri_dm_inv, sess._base_tri_area = dm_inv.copy(), areas.copy()
    if vert_mass is not None:
        vm = vert_mass.copy()
        if is_partial and hasattr(sess, "mass") and len(sess.mass) == len(vm):
            mk = np.asarray(sess.mass, dtype=np.float32).copy()
            mk[vert_offset:end_v] = vm[vert_offset:end_v]
            vm = mk
        sess.set_vertex_mass(vm)
    if uv_shrunk is not None and len(sess.edges):
        e0, e1 = sess.edges[:, 0], sess.edges[:, 1]
        in_o = (e0 >= vert_offset) & (e0 < end_v) & (e1 >= vert_offset) & (e1 < end_v)
        uv_d = np.linalg.norm(uv_shrunk[e1] - uv_shrunk[e0], axis=1)
        ok_e = in_o & (uv_d > 1e-5)
        if np.any(ok_e):
            sess.rest_lens = np.where(ok_e, uv_d, sess.rest_lens)
            sess._base_rest_lens = sess.rest_lens.copy()
    ns = len(sess.stitches)
    sr_raw = np.asarray(meta["stitch_rest"], dtype=np.float32) if meta.get("stitch_rest") else None
    sc_raw = np.asarray(meta["stitch_scale"], dtype=np.float32) if meta.get("stitch_scale") else None
    s_rest = sess.stitch_rest.copy() if (sess.stitch_rest is not None and len(sess.stitch_rest) == ns) else None
    s_scale = sess.stitch_scale.copy() if (sess.stitch_scale is not None and len(sess.stitch_scale) == ns) else None
    if sr_raw is not None and ns > 0 and stitch_offset + len(sr_raw) <= ns:
        s_rest = np.zeros(ns, dtype=np.float32) if s_rest is None else s_rest
        s_rest[stitch_offset:stitch_offset + len(sr_raw)] = sr_raw
    if sc_raw is not None and ns > 0 and stitch_offset + len(sc_raw) <= ns:
        s_scale = np.ones(ns, dtype=np.float32) if s_scale is None else s_scale
        s_scale[stitch_offset:stitch_offset + len(sc_raw)] = sc_raw
    if not is_partial and sess.strain_limit <= 0.0:
        sess.strain_limit = float(strain_limit)
    if is_partial and sess.tri_ortho is not None and len(sess.tri_ortho) == len(tri_ortho):
        to_k = sess.tri_ortho.copy()
        to_k[tri_offset:end_t] = tri_ortho[tri_offset:end_t]
        tri_ortho = to_k
    return dm_inv, areas, tri_ortho, s_rest, s_scale


def apply_mesh_panel_fabrics_to_session(sess, obj, *, fallback_preset="COTTON_POPLIN", vert_offset=0, tri_offset=0, stitch_offset=0):
    """Apply per-panel KES fabrics, metric UVs, GSM mass, directional hinges & puckering from ``obj`` to ``sess``."""
    from .garment_pattern_sim import apply_mesh_panel_fabrics_to_session as _apply
    return _apply(sess, obj, fallback_preset=fallback_preset, vert_offset=vert_offset, tri_offset=tri_offset, stitch_offset=stitch_offset)
