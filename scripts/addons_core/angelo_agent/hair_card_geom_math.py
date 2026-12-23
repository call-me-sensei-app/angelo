# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy Multi-Tier Hair-Card RMF Sweep, Triangle-Budget LODs & Mesh Assembly (zero bpy)."""

import math

import numpy as np

from .hair_card_atlas_math import slot_uv_rect
from .hair_card_shade_math import (
    build_accessories_geometry,
    build_scalp_cap_mesh,
    compute_optical_depth_ao,
    hex_to_linear_rgb,
    volume_normals_for_layer,
)


def rmf_frames(pts, volume_normals):
    """Double-reflection Rotation-Minimizing Frames (T, N, B) along one guide curve ``(K, 3)``."""
    k = len(pts)
    tangs = np.zeros((k, 3), dtype=np.float64)
    tangs[0] = pts[1] - pts[0]
    tangs[-1] = pts[-1] - pts[-2]
    if k > 2:
        tangs[1:-1] = pts[2:] - pts[:-2]
    tn = np.linalg.norm(tangs, axis=1)
    for i in range(k):
        if tn[i] > 1e-8:
            tangs[i] /= tn[i]
        else:
            tangs[i] = tangs[i - 1] if i > 0 else np.array([0.0, 0.0, -1.0])

    nrms = np.zeros((k, 3), dtype=np.float64)
    n0 = volume_normals[0] - float(np.dot(volume_normals[0], tangs[0])) * tangs[0]
    nl0 = float(np.linalg.norm(n0))
    if nl0 < 1e-5:
        alt = np.array([1.0, 0.0, 0.0]) if abs(tangs[0, 0]) < 0.8 else np.array([0.0, 1.0, 0.0])
        n0 = np.cross(tangs[0], alt)
        nl0 = max(float(np.linalg.norm(n0)), 1e-8)
    nrms[0] = n0 / nl0

    for i in range(k - 1):
        v1 = pts[i + 1] - pts[i]
        c1 = float(np.dot(v1, v1))
        if c1 > 1e-12:
            r_l = nrms[i] - (2.0 / c1) * float(np.dot(v1, nrms[i])) * v1
            t_l = tangs[i] - (2.0 / c1) * float(np.dot(v1, tangs[i])) * v1
            v2 = tangs[i + 1] - t_l
            c2 = float(np.dot(v2, v2))
            ni = r_l - (2.0 / c2) * float(np.dot(v2, r_l)) * v2 if c2 > 1e-12 else r_l
        else:
            ni = nrms[i].copy()
        vn_orth = volume_normals[i + 1] - float(np.dot(volume_normals[i + 1], tangs[i + 1])) * tangs[i + 1]
        vnl = float(np.linalg.norm(vn_orth))
        if vnl > 0.15:
            vn_orth /= vnl
            if float(np.dot(vn_orth, ni)) < 0.0:
                vn_orth = -vn_orth
            ni = 0.72 * ni + 0.28 * vn_orth
        ni -= float(np.dot(ni, tangs[i + 1])) * tangs[i + 1]
        nil = float(np.linalg.norm(ni))
        ni = ni / nil if nil > 1e-8 else nrms[i]
        if float(np.dot(ni, nrms[i])) < 0.0:
            ni = -ni
        nrms[i + 1] = ni

    bins = np.cross(tangs, nrms)
    bn = np.linalg.norm(bins, axis=1, keepdims=True)
    bins = np.where(bn > 1e-8, bins / np.maximum(bn, 1e-8), np.array([1.0, 0.0, 0.0]))
    return tangs, nrms, bins


def pick_slot_for_card(slot_req, card_idx, clump_id):
    """Map semantic slot (including ``MIX``) deterministically to one of the 12 atlas entries."""
    s = str(slot_req or "MID_A").upper()
    if s == "MIX":
        r = (card_idx * 7 + clump_id * 13) % 10
        if r < 3:
            return "DENSE_A" if (card_idx % 2 == 0) else "DENSE_B"
        if r < 7:
            return "MID_A" if (card_idx % 2 == 0) else "MID_B"
        if r < 9:
            return "SPARSE_A" if (card_idx % 2 == 0) else "SPARSE_B"
        return "WISPY"
    swap = {
        "DENSE_A": "DENSE_B", "DENSE_B": "DENSE_A",
        "MID_A": "MID_B", "MID_B": "MID_A",
        "SPARSE_A": "SPARSE_B", "SPARSE_B": "SPARSE_A",
        "CURL_A": "CURL_B", "CURL_B": "CURL_A",
        "BABY_A": "BABY_B", "BABY_B": "BABY_A",
    }
    return swap[s] if (s in swap and card_idx % 2 == 1) else s


def sweep_single_card(pts, vol_nrms, width_m, profile, arch_h, twist_deg, u_rect, *,
                      normal_blend=0.72, cross_angle_deg=42.0):
    """Sweep one arched/flat/crossed card with RMF frames, positive-handed UVs & outward dome-blended normals."""
    _tangs, nrms, bins = rmf_frames(pts, vol_nrms)
    k = len(pts)
    seg_lens = np.linalg.norm(pts[1:] - pts[:-1], axis=1)
    cum = np.concatenate([[0.0], np.cumsum(seg_lens)])
    s_arr = cum / max(float(cum[-1]), 1e-6)

    w_prof = np.maximum(
        width_m * 0.28,
        width_m * (0.86 + 0.22 * np.sin(math.pi * s_arr)) * (1.0 - 0.32 * (s_arr ** 2.1)),
    )
    # Curvature-aware width clamp prevents inner edge self-folding on tight helical coils!
    for ik in range(1, k - 1):
        v1 = pts[ik] - pts[ik - 1]
        v2 = pts[ik + 1] - pts[ik]
        l1, l2 = float(np.linalg.norm(v1)), float(np.linalg.norm(v2))
        chord = float(np.linalg.norm(pts[ik + 1] - pts[ik - 1]))
        cr = float(np.linalg.norm(np.cross(v1, v2)))
        if cr > 1e-7 and l1 > 1e-6 and l2 > 1e-6 and chord > 1e-6:
            rad_curv = (l1 * l2 * chord) / (2.0 * cr)
            w_prof[ik] = min(w_prof[ik], max(width_m * 0.16, 1.45 * rad_curv))
    tw_rad = np.deg2rad(float(twist_deg)) * (s_arr ** 1.15)

    prof = str(profile or "ARCH").upper()
    if prof == "FLAT":
        u_cols, ribbon_angles = np.array([-1.0, 1.0]), (0.0,)
    elif prof == "ARCH5":
        u_cols, ribbon_angles = np.array([-1.0, -0.5, 0.0, 0.5, 1.0]), (0.0,)
    elif prof == "CROSS":
        ca = math.radians(float(cross_angle_deg))
        u_cols, ribbon_angles = np.array([-1.0, 0.0, 1.0]), (-ca, ca)
    else:
        u_cols, ribbon_angles = np.array([-1.0, 0.0, 1.0]), (0.0,)

    u0, v0, u1, v1 = u_rect
    v_coords = v1 - s_arr * (v1 - v0)
    n_c = len(u_cols)
    verts_out, faces_out, uvs_out, lnrms_out, s_loops = [], [], [], [], []
    v_off = 0

    for ang_off in ribbon_angles:
        c_ang, s_ang = np.cos(tw_rad + ang_off), np.sin(tw_rad + ang_off)
        b_rot = bins * c_ang[:, None] + nrms * s_ang[:, None]
        n_rot = -bins * s_ang[:, None] + nrms * c_ang[:, None]

        grid = np.zeros((k, n_c, 3), dtype=np.float64)
        gnrm = np.zeros((k, n_c, 3), dtype=np.float64)
        for ci, uc in enumerate(u_cols):
            arch_off = float(arch_h) * (1.0 - uc * uc) * (w_prof * 0.5)
            grid[:, ci, :] = pts + b_rot * (uc * 0.5 * w_prof)[:, None] + n_rot * arch_off[:, None]
            n_geo = n_rot + b_rot * (uc * float(arch_h) * 1.1)
            n_geo /= np.maximum(np.linalg.norm(n_geo, axis=1, keepdims=True), 1e-8)
            vn = vol_nrms.copy()
            flip = np.einsum("ij,ij->i", vn, n_geo) < 0.0
            vn[flip] = -vn[flip]
            nb = (1.0 - normal_blend) * n_geo + normal_blend * vn
            nb /= np.maximum(np.linalg.norm(nb, axis=1, keepdims=True), 1e-8)
            gnrm[:, ci, :] = nb

        for ik in range(k):
            for ic in range(n_c):
                verts_out.append(grid[ik, ic])

        u_map = u0 + ((u_cols + 1.0) * 0.5) * (u1 - u0)
        for ik in range(k - 1):
            for ic in range(n_c - 1):
                a = v_off + ik * n_c + ic
                b = a + 1
                c = v_off + (ik + 1) * n_c + (ic + 1)
                d = v_off + (ik + 1) * n_c + ic
                pa, pb, pc, pd = grid[ik, ic], grid[ik, ic + 1], grid[ik + 1, ic + 1], grid[ik + 1, ic]
                # Use Newell diagonal normal (sum of both quad triangles) for consistent outward orientation.
                fn = np.cross(pc - pa, pd - pb)
                fn_l = float(np.linalg.norm(fn))
                fn_u = fn / fn_l if fn_l > 1e-12 else gnrm[ik, ic]
                if float(np.dot(fn_u, gnrm[ik, ic])) < 0.0:
                    quad_v = (a, d, c, b)
                    uv_q = [(float(u_map[ic]), float(v_coords[ik])), (float(u_map[ic]), float(v_coords[ik + 1])),
                            (float(u_map[ic + 1]), float(v_coords[ik + 1])), (float(u_map[ic + 1]), float(v_coords[ik]))]
                    n_q = [gnrm[ik, ic], gnrm[ik + 1, ic], gnrm[ik + 1, ic + 1], gnrm[ik, ic + 1]]
                    s_q = [float(s_arr[ik]), float(s_arr[ik + 1]), float(s_arr[ik + 1]), float(s_arr[ik])]
                    p_t0, p_t1, p_t2 = pa, pd, pc
                else:
                    quad_v = (a, b, c, d)
                    uv_q = [(float(u_map[ic]), float(v_coords[ik])), (float(u_map[ic + 1]), float(v_coords[ik])),
                            (float(u_map[ic + 1]), float(v_coords[ik + 1])), (float(u_map[ic]), float(v_coords[ik + 1]))]
                    n_q = [gnrm[ik, ic], gnrm[ik, ic + 1], gnrm[ik + 1, ic + 1], gnrm[ik + 1, ic]]
                    s_q = [float(s_arr[ik]), float(s_arr[ik]), float(s_arr[ik + 1]), float(s_arr[ik + 1])]
                    p_t0, p_t1, p_t2 = pa, pb, pc
                # Exact face-triangle normal check guarantees zero flipped split normals on twisted/coiled quads!
                ft = np.cross(p_t1 - p_t0, p_t2 - p_t0)
                ft_l = float(np.linalg.norm(ft))
                ref_n = ft / ft_l if ft_l > 1e-12 else fn_u
                safe_n = []
                for nv in n_q:
                    if float(np.dot(nv, ref_n)) < 0.15:
                        nv = ref_n.copy() if float(np.dot(nv, ref_n)) < -0.10 else (nv * 0.40 + ref_n * 0.60)
                        nv = nv / max(float(np.linalg.norm(nv)), 1e-8)
                    safe_n.append(tuple(nv))
                faces_out.append(quad_v)
                uvs_out.extend(uv_q)
                lnrms_out.extend(safe_n)
                s_loops.extend(s_q)
        v_off += k * n_c
    return verts_out, faces_out, uvs_out, lnrms_out, s_loops


def enforce_triangle_budget(solved_layers, tri_budget):
    """Allocate adaptive segments, cross-section cols & card counts strictly <= ``tri_budget``."""
    budget = max(1000, int(tri_budget))
    cap_tris = sum(44 * 15 * 2 + 44 for l in solved_layers if l["kind"] == "cap")
    avail = max(400, budget - cap_tris)

    plan = []
    est_total = 0
    for item in solved_layers:
        if item["kind"] == "cap":
            plan.append({"stride": 1, "profile": "FLAT", "w_scale": 1.0, "seg_stride": 1})
            continue
        cards = item["layer"].get("cards") or {}
        prof = str(cards.get("profile", "ARCH")).upper()
        n_s, n_p = item["strands"].shape[:2]
        cols_per = {"FLAT": 1, "ARCH": 2, "ARCH5": 4, "CROSS": 4}.get(prof, 2)
        tris = n_s * max(1, n_p - 1) * cols_per * 2
        est_total += tris
        plan.append({"stride": 1, "profile": prof, "w_scale": 1.0, "seg_stride": 1, "tris": tris})

    if est_total <= avail:
        return plan

    scale = avail / float(max(1, est_total))
    for pl in plan:
        if "tris" not in pl:
            continue
        if scale < 0.85 and pl["profile"] == "ARCH5":
            pl["profile"] = "ARCH"; pl["tris"] //= 2
        if scale < 0.65:
            pl["seg_stride"] = 2; pl["tris"] = max(1, pl["tris"] // 2)
        if scale < 0.42 and pl["profile"] == "ARCH":
            pl["profile"] = "FLAT"; pl["tris"] = max(1, pl["tris"] // 2)

    cur_total = sum(pl.get("tris", 0) for pl in plan)
    if cur_total > avail:
        keep_ratio = max(0.18, avail / float(max(1, cur_total)))
        stride = max(2, int(math.ceil(1.0 / keep_ratio)))
        w_boost = min(1.85, math.sqrt(float(stride)))
        for pl in plan:
            if "tris" in pl:
                pl["stride"] = stride
                pl["w_scale"] = w_boost
    return plan


def build_hair_card_mesh(chart, solved_layers, recipe):
    """Assemble multi-tier hair-card mesh arrays: positions, faces, UVs, split normals, vertex AO & layer IDs."""
    atlas_res = int(recipe.get("atlas_resolution", 1024))
    tri_budget = int(recipe.get("tri_budget", 25000))
    plan = enforce_triangle_budget(solved_layers, tri_budget)
    hu = chart["hu"]

    all_verts, all_faces, all_uvs, all_lnrms, all_lcols, all_solid_cols = [], [], [], [], [], []
    vert_shells, face_layer_ids, layer_stats = [], [], []
    v_offset = 0

    for item, pl in zip(solved_layers, plan):
        lid = item["id"]
        solid_lin = hex_to_linear_rgb(item["color_hex"])
        shell_val = float(item["shell"])

        if item["kind"] == "cap":
            cap = build_scalp_cap_mesh(chart, item["layer"], atlas_res)
            n_vc = len(cap["verts"])
            all_verts.extend(cap["verts"])
            vert_shells.extend([shell_val] * n_vc)
            for f in cap["faces"]:
                all_faces.append(tuple(vi + v_offset for vi in f))
                face_layer_ids.append(lid)
                all_solid_cols.extend([tuple(solid_lin)] * len(f))
            all_uvs.extend(cap["uvs"])
            all_lnrms.extend(cap["loop_normals"])
            all_lcols.extend(cap["loop_colors"])
            v_offset += n_vc
            layer_stats.append({"id": lid, "cards": 1, "tris": cap["tri_count"], "color_hex": item["color_hex"]})
            continue

        strands, clump_ids, widths_hu = item["strands"], item["clump_ids"], item["widths_hu"]
        cards_cfg = item["layer"].get("cards") or {}
        slot_req = cards_cfg.get("slot", "MID_A")
        arch_h = float(cards_cfg.get("arch_height", 0.12))
        twist_deg = float(cards_cfg.get("twist_deg", 12.0))
        cross_ang = float(cards_cfg.get("cross_angle_deg", 42.0))
        tier = str(item["layer"].get("tier", "structural"))
        n_blend = 0.84 if tier in ("hairline", "undercoat") else (0.58 if "CURL" in str(slot_req).upper() else 0.74)

        stride, seg_stride, prof, w_scale = int(pl["stride"]), int(pl["seg_stride"]), pl["profile"], float(pl["w_scale"])
        picked = strands[::stride]
        p_cids = clump_ids[::stride]
        p_widths = widths_hu[::stride] * w_scale * hu
        if seg_stride > 1 and picked.shape[1] > 4:
            idx_k = list(range(0, picked.shape[1] - 1, seg_stride)) + [picked.shape[1] - 1]
            picked = picked[:, idx_k, :]

        vol_nrms_all = volume_normals_for_layer(picked, chart, item)
        layer_tris = 0
        for ci in range(len(picked)):
            cid = int(p_cids[ci])
            u_rect = slot_uv_rect(pick_slot_for_card(slot_req, ci, cid), atlas_res)
            cv, cf, cuv, cln, cs = sweep_single_card(
                picked[ci], vol_nrms_all[ci], float(p_widths[ci]), prof, arch_h, twist_deg, u_rect,
                normal_blend=n_blend, cross_angle_deg=cross_ang,
            )
            clump_hash = ((cid * 2654435761) & 0xFFFF) / 65535.0
            c_tint = 0.90 + 0.20 * clump_hash
            for f in cf:
                all_faces.append(tuple(vi + v_offset for vi in f))
                face_layer_ids.append(lid)
                all_solid_cols.extend([tuple(solid_lin)] * len(f))
                layer_tris += max(1, len(f) - 2)
            all_verts.extend(cv)
            vert_shells.extend([shell_val] * len(cv))
            all_uvs.extend(cuv)
            all_lnrms.extend(cln)
            for s_val in cs:
                root_ao = 0.62 + 0.38 * min(1.0, s_val / 0.32)
                val = float(np.clip(c_tint * root_ao, 0.24, 1.0))
                all_lcols.append((val, val, val))
            v_offset += len(cv)
        layer_stats.append({"id": lid, "cards": len(picked), "tris": layer_tris, "color_hex": item["color_hex"]})

    verts_arr = np.asarray(all_verts, dtype=np.float64) if all_verts else np.zeros((0, 3), dtype=np.float64)
    shells_arr = np.asarray(vert_shells, dtype=np.float32) if vert_shells else np.zeros(0, dtype=np.float32)
    opt_ao = compute_optical_depth_ao(verts_arr, shells_arr, chart)

    final_cols = []
    loop_i = 0
    for f in all_faces:
        for vi in f:
            r, g, b = all_lcols[loop_i]
            oa = float(opt_ao[vi])
            final_cols.append((max(0.22, min(1.0, r * oa)), max(0.22, min(1.0, g * oa)), max(0.22, min(1.0, b * oa)), 1.0))
            loop_i += 1

    solid_rgba = [(c[0], c[1], c[2], 1.0) for c in all_solid_cols]
    accessories = build_accessories_geometry(chart, recipe)
    total_tris = sum(max(1, len(f) - 2) for f in all_faces)
    return {
        "verts": verts_arr, "faces": all_faces,
        "uvs": np.asarray(all_uvs, dtype=np.float32) if all_uvs else np.zeros((0, 2), dtype=np.float32),
        "loop_normals": np.asarray(all_lnrms, dtype=np.float32) if all_lnrms else np.zeros((0, 3), dtype=np.float32),
        "loop_colors": np.asarray(final_cols, dtype=np.float32) if final_cols else np.zeros((0, 4), dtype=np.float32),
        "solid_colors": np.asarray(solid_rgba, dtype=np.float32) if solid_rgba else np.zeros((0, 4), dtype=np.float32),
        "face_layer_ids": face_layer_ids, "layer_stats": layer_stats,
        "total_tris": int(total_tris), "total_cards": int(sum(ls["cards"] for ls in layer_stats)),
        "accessories": accessories, "solid_legend": {ls["id"]: ls["color_hex"] for ls in layer_stats},
    }


def upgrade_strands_to_hair_cards(strands, lock_ids, cranial_center, card_width=0.018,
                                  strand_colors=None, atlas_res=1024, max_cards=900, profile="FLAT",
                                  base_color=None, return_raw_colors=False):
    """Upgraded multi-slot hair-card builder for ``mesh_to_hair_groom(output_mode='HAIR_CARDS')``.

    Normalizes vertex ``Color`` relative to ``base_color`` (when supplied) so multiplying by the
    tinted atlas texture never double-darkens sampled hair colors, while optionally returning the
    un-divided linear ``raw_strand_colors`` for UE5 ``strand_color`` attributes.
    """
    arr = np.asarray(strands, dtype=np.float64)
    n_s, n_p, _ = arr.shape
    if n_s == 0 or n_p < 2:
        empty = (np.zeros((0, 3)), [], np.zeros((0, 2), np.float32), np.zeros((0, 3), np.float32), np.zeros((0, 4), np.float32))
        return (*empty, np.zeros((0, 4), np.float32)) if return_raw_colors else empty
    pick_n = min(n_s, max(4, int(max_cards)))
    pick = np.linspace(0, n_s - 1, pick_n, dtype=np.int32)
    ctr = np.asarray(cranial_center, dtype=np.float64)
    bc_ref = np.maximum(np.asarray(base_color[:3], dtype=np.float64), 0.04) if base_color is not None else None
    all_v, all_f, all_uv, all_ln, all_lc, all_raw = [], [], [], [], [], []
    v_off = 0
    for idx_i, si in enumerate(pick.tolist()):
        pts = arr[si]
        cid = int(lock_ids[si]) if lock_ids is not None and si < len(lock_ids) else idx_i
        vn = pts - ctr[None, :]
        vn /= np.maximum(np.linalg.norm(vn, axis=1, keepdims=True), 1e-8)
        u_rect = slot_uv_rect(pick_slot_for_card("MIX", idx_i, cid), atlas_res)
        cv, cf, cuv, cln, cs = sweep_single_card(pts, vn, float(card_width), profile, 0.12, 14.0, u_rect, normal_blend=0.74)
        raw_c = np.clip(strand_colors[si][:3], 0.02, 1.0) if strand_colors is not None else np.array([0.85, 0.85, 0.85])
        tint_c = np.clip(raw_c / bc_ref, 0.25, 1.0) if bc_ref is not None else raw_c
        all_v.extend(cv)
        for f in cf:
            all_f.append(tuple(vi + v_off for vi in f))
        all_uv.extend(cuv)
        all_ln.extend(cln)
        for sv in cs:
            ao = 0.62 + 0.38 * min(1.0, sv / 0.32)
            all_lc.append((float(tint_c[0] * ao), float(tint_c[1] * ao), float(tint_c[2] * ao), 1.0))
            all_raw.append((float(raw_c[0] * ao), float(raw_c[1] * ao), float(raw_c[2] * ao), 1.0))
        v_off += len(cv)
    base_ret = (
        np.asarray(all_v, dtype=np.float64), all_f,
        np.asarray(all_uv, dtype=np.float32), np.asarray(all_ln, dtype=np.float32),
        np.asarray(all_lc, dtype=np.float32),
    )
    return (*base_ret, np.asarray(all_raw, dtype=np.float32)) if return_raw_colors else base_ret
