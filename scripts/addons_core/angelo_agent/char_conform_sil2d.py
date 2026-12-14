# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy 2D turnaround silhouette multi-scale SDF & rank-1 block-SPD ARAP conforming (zero bpy/SciPy)."""

import numpy as np

from . import (char_conform_body3d as body3d, char_conform_ear3d as ear3d, char_conform_face3d as face3d, char_conform_landmarks as lm_mod,
               char_conform_mesh3d as m3d, char_conform_sil2d_lm as sil_lm, char_conform_sil2d_sdf as sdf_mod, char_conform_transfer as xfer, ref_board_overlay)
from .char_conform_sil2d_sdf import _bilinear_sample, clean_mask_specks, compute_coverage_sdf, compute_mask_sdf, project_ref_empties
from .char_conform_spec import validate_landmark_pairs

_VALID_VIEWS, _VERT_VIEWS, _OPP_MAP = sdf_mod._VALID_VIEWS, sdf_mod._VERT_VIEWS, sdf_mod._OPP_MAP


def _smoothstep(x, e0, e1):
    t = np.clip((x - e0) / max(e1 - e0, 1e-9), 0.0, 1.0); return t * t * (3.0 - 2.0 * t)


_inverted_normal_pct = xfer.inverted_normal_pct


def _flip_around_fg_x(arr, mask):
    xs = np.flatnonzero(np.any(mask, axis=0))
    if not len(xs): return arr[:, ::-1]
    w, c2 = arr.shape[1], int(round(float(xs[0] + xs[-1])))
    if abs(c2 - (w - 1)) <= 2: return arr[:, ::-1]
    out, src_x = np.zeros_like(arr), c2 - np.arange(w, dtype=np.int64); ok = (src_x >= 0) & (src_x < w)
    out[:, ok] = arr[:, src_x[ok]]; return out


def _auto_align_side_facing(masks, covs, sv, st, center, half_ext, res, region, warnings, *, calibrated=False, fov_deg=0.0):
    def _skew(m, y_lo, y_hi, f0, f1, f2, f3):
        h = max(y_hi - y_lo, 1)
        if h < 10: return 0.0, 0.0
        a = np.nonzero(m[y_lo + int(f0 * h):min(res, y_lo + max(2, int(f1 * h)))])[1]
        b = np.nonzero(m[y_lo + int(f2 * h):min(res, y_lo + max(3, int(f3 * h)))])[1]
        return (float(np.median(a) - np.median(b)), float(h)) if (len(a) and len(b)) else (0.0, float(h))
    def _h_span(m, is_b):
        ys = np.flatnonzero(np.any(m, axis=1))
        if len(ys) < 16: return 0, 0
        if is_b: return int(ys[0]) + int(0.84 * (int(ys[-1]) - int(ys[0]))), int(ys[-1])
        sp = sil_lm.head_cranial_row_span(m); return sil_lm.detect_head_chin_row(None, m, sp[0], sp[1]), sp[1]
    def _bbox_iou(sm, tm):
        sy, sx = np.nonzero(sm); ty, tx = np.nonzero(tm)
        if not (len(sy) and len(ty)): return 0.0
        al = sdf_mod._place_cov_iso(tm.astype(np.float64), res, float(sy.min()), float(np.median(sx)),
                                    max(float(sy.max() - sy.min()), 1.0) / max(float(ty.max() - ty.min()), 1.0), float(ty.min()), float(np.median(tx))) >= 0.5
        return float(np.count_nonzero(sm & al)) / float(max(int(np.count_nonzero(sm | al)), 1))
    flipped, is_b = [], region in ("FULL_BODY", "BODY")
    for vid in ("left", "right"):
        if vid not in masks: continue
        sm, tm = sil_lm.rasterize_ortho_mask_fast(sv, st, vid, center, half_ext, res, fov_deg=fov_deg), masks[vid]
        if not (np.any(sm) and np.any(tm)): continue
        ys_s, ys_t = np.flatnonzero(np.any(sm, axis=1)), np.flatnonzero(np.any(tm, axis=1))
        ds_f, hs_f = _skew(sm, int(ys_s[0]), int(ys_s[-1]), 0.0, 0.07, 0.10, 0.24) if (is_b and len(ys_s) >= 16) else (0.0, 0.0)
        dt_f, ht_f = _skew(tm, int(ys_t[0]), int(ys_t[-1]), 0.0, 0.07, 0.10, 0.24) if (is_b and len(ys_t) >= 16) else (0.0, 0.0)
        f_sig = abs(ds_f) > 0.015 * hs_f and abs(dt_f) > 0.015 * ht_f; f_opp, f_same = f_sig and (ds_f * dt_f < 0.0), f_sig and (ds_f * dt_f > 0.0)
        ds_h, hs_h = _skew(sm, *_h_span(sm, is_b), 0.15, 0.48, 0.55, 0.86); dt_h, ht_h = _skew(tm, *_h_span(tm, is_b), 0.15, 0.48, 0.55, 0.86)
        h_sig = (region in ("HEAD", "FULL_BODY")) and abs(ds_h) > 0.025 * hs_h and abs(dt_h) > 0.025 * ht_h
        h_opp, h_same = h_sig and (ds_h * dt_h < 0.0), h_sig and (ds_h * dt_h > 0.0)
        iou_s, iou_f = _bbox_iou(sm, tm), _bbox_iou(sm, tm[:, ::-1])
        flip = ((iou_f > iou_s + 0.08) and (f_opp or h_opp)) if calibrated else (
            (f_opp or ((not f_same) and (h_opp or (iou_f > iou_s + 0.05)))) if is_b
            else ((h_opp and iou_f >= iou_s - 0.02) or ((not h_same) and (iou_f > iou_s + 0.05))))
        if flip:
            masks[vid] = _flip_around_fg_x(tm, tm) if calibrated else tm[:, ::-1]
            if covs is not None and vid in covs: covs[vid] = _flip_around_fg_x(covs[vid], tm) if calibrated else covs[vid][:, ::-1]
            xf_m = getattr(masks, "view_xform", None)
            if isinstance(xf_m, dict) and vid in xf_m:
                w_px = (2.0 * float(half_ext)) / float(max(1, res - 1))
                xs_t = np.flatnonzero(np.any(tm, axis=0))
                c_piv = 0.5 * float(xs_t[0] + xs_t[-1]) if (calibrated and len(xs_t)) else 0.5 * float(res - 1)
                r_ax = np.array(ref_board_overlay._VIEW_BASES[vid][0], dtype=np.float64)
                w_piv = float(np.dot(center, r_ax)) + c_piv * w_px - float(half_ext)
                M, b = xf_m[vid]["M"], xf_m[vid]["b"]
                xf_m[vid]["b"] = b + 2.0 * w_piv * M[:, 0]; xf_m[vid]["M"] = np.column_stack([-M[:, 0], M[:, 1]])
            flipped.append(vid); warnings.append(f"auto-flipped '{vid}' reference mask horizontally to match mesh facing")
    if (not calibrated) and len(flipped) == 1 and "left" in masks and "right" in masks:
        sdf_mod.align_opposite_views(masks, covs, warnings, pairs=(("left", "right"),), half_ext=half_ext)


def _stage1_articulated_rbf_align(sv, st, masks, center, half_ext, res, region, stiffness, custom_pairs, edges=None, fov_deg=0.0, jaw_cov=None):
    """Stage 1: Uniform global fit + articulated limb pose alignment + volumetric RBF warp."""
    v, w_px = sv.copy(), (2.0 * float(half_ext)) / float(max(1, res - 1))
    fb_tgt = masks["front"] if "front" in masks else (masks["back"][:, ::-1] if "back" in masks else None)
    sd_tgt = masks["left"] if "left" in masks else (masks["right"][:, ::-1] if "right" in masks else None)
    top_tgt, vert_views = masks.get("top"), [vid for vid in _VERT_VIEWS if vid in masks]
    s_glob, t_shift, head_cut_z, head_h, z_lo, z_hi = 1.0, np.zeros(3, dtype=np.float64), None, 0.0, [], []
    if vert_views:
        z_lo = [float(center[2]) + (float(ys[0]) * w_px - float(half_ext)) for vid in vert_views for ys in (np.flatnonzero(np.any(masks[vid], axis=1)),) if len(ys) >= 2]
        z_hi = [float(center[2]) + (float(ys[-1]) * w_px - float(half_ext)) for vid in vert_views for ys in (np.flatnonzero(np.any(masks[vid], axis=1)),) if len(ys) >= 2]
        if z_lo:
            if region == "HEAD" and (fb_tgt is not None or sd_tgt is not None):
                def _chin_top(m_fb, m_sd):
                    s1, s2 = (sil_lm.head_cranial_row_span(m_fb) if (m_fb is not None and np.any(m_fb)) else None), (sil_lm.head_cranial_row_span(m_sd) if (m_sd is not None and np.any(m_sd)) else None)
                    sp = s1 or s2
                    if sp is None: return None, None
                    yn = s1[0] if (s1 and s1[3]) else (s2[0] if (s2 and s2[3]) else sp[0])
                    return sil_lm.detect_head_chin_row(m_fb, m_sd, yn, sp[1]), sp[1]
                t_yc, t_yt = _chin_top(fb_tgt, sd_tgt)
                s_fb0 = sil_lm.rasterize_ortho_mask_fast(v, st, "front", center, half_ext, res, fov_deg=fov_deg) if fb_tgt is not None else None
                s_sd0 = sil_lm.rasterize_ortho_mask_fast(v, st, "left", center, half_ext, res, fov_deg=fov_deg) if sd_tgt is not None else None
                s_yc, _s_yt = _chin_top(s_fb0, s_sd0)
                t_lo_z, t_hi_z = float(center[2]) + (float(t_yc) * w_px - float(half_ext)), float(center[2]) + (float(t_yt) * w_px - float(half_ext))
                s_lo_z = float(center[2]) + (float(s_yc) * w_px - float(half_ext)) if s_yc is not None else float(v[:, 2].min())
                head_cut_z, head_h = float(np.median(z_lo)), max(t_hi_z - t_lo_z, 1e-4)
                s_glob = float(np.clip((t_hi_z - t_lo_z) / max(float(v[:, 2].max()) - s_lo_z, 1e-6), 0.45, 2.2))
                v = v * s_glob; t_shift[2] = t_hi_z - float(v[:, 2].max()); v[:, 2] += t_shift[2]
            else:
                s_glob = float(np.clip((float(np.median(z_hi)) - float(np.median(z_lo))) / max(float(np.ptp(v[:, 2])), 1e-6), 0.45, 2.2))
                v = v * s_glob; t_shift[2] = float(np.median(z_lo)) - float(v[:, 2].min()); v[:, 2] += t_shift[2]
    elif top_tgt is not None and len((xs := np.nonzero(top_tgt)[1])) >= 2:
        ys = np.nonzero(top_tgt)[0]
        s_glob = float(np.clip(0.5 * ((max(float(xs.max() - xs.min()), 1.0) * w_px) / max(float(np.ptp(v[:, 0])), 1e-6)
                                      + (max(float(ys.max() - ys.min()), 1.0) * w_px) / max(float(np.ptp(v[:, 1])), 1e-6)), 0.45, 2.2))
        v = v * s_glob
    if fb_tgt is not None or top_tgt is not None:
        t_shift[0] = (float(center[0]) + (float(np.mean(np.nonzero(fb_tgt if fb_tgt is not None else top_tgt)[1])) * w_px - float(half_ext))) - float(np.mean(v[:, 0]))
        v[:, 0] += t_shift[0]
    if sd_tgt is not None:
        sd_c = sil_lm.extract_side_core(sd_tgt)
        if region == "HEAD":
            sp_sd = sil_lm.head_cranial_row_span(sd_tgt); yc_sd = sil_lm.detect_head_chin_row(fb_tgt, sd_tgt, sp_sd[0], sp_sd[1])
            ys_c = [0.5 * (float(xs[0]) + float(xs[-1])) for ry in range(yc_sd, sp_sd[1] + 1) for xs in (np.flatnonzero(sd_tgt[ry]),) if len(xs) >= 2]
            y_t = float(center[1]) - (float(np.median(ys_c)) * w_px - float(half_ext)) if ys_c else float(center[1]) - (float(np.mean(np.nonzero(sd_tgt)[1])) * w_px - float(half_ext))
            hm_y = v[:, 2] >= (float(v[:, 2].max()) - max(head_h, 0.12)) if head_h > 0 else np.ones(len(v), dtype=bool)
            t_shift[1] = y_t - float(np.median(v[hm_y, 1] if np.count_nonzero(hm_y) >= 8 else v[:, 1])); v[:, 1] += t_shift[1]
        else:
            y_t = float(np.median([float(center[1]) - (0.5 * (a + b) * w_px - float(half_ext)) for a, b in sd_c.values()])) if sd_c else float(center[1]) - (float(np.mean(np.nonzero(sd_tgt)[1])) * w_px - float(half_ext))
            t_shift[1] = y_t - float(np.median(v[:, 1])); v[:, 1] += t_shift[1]
    elif top_tgt is not None:
        t_shift[1] = (float(center[1]) + (float(np.mean(np.nonzero(top_tgt)[0])) * w_px - float(half_ext))) - float(np.mean(v[:, 1]))
        v[:, 1] += t_shift[1]

    if region in ("FULL_BODY", "BODY") and fb_tgt is not None:
        tgt_f0 = sil_lm.extract_body_2d_features(fb_tgt, sd_tgt, center, half_ext, res, region=region); has_sa = bool(tgt_f0.get("has_side_arm"))
        src_pts = {k: p * s_glob + t_shift for k, p in lm_mod.extract_mesh_landmarks(sv, st, region=region)["points"].items()}
        src_fb0 = sil_lm.rasterize_ortho_mask_fast(v, st, "front", center, half_ext, res, fov_deg=fov_deg)
        src_sd0 = sil_lm.rasterize_ortho_mask_fast(v, st, "left", center, half_ext, res, fov_deg=fov_deg) if sd_tgt is not None else None
        for k, pt in sil_lm.extract_body_2d_features(src_fb0, src_sd0, center, half_ext, res, region=region)["joints"].items(): src_pts.setdefault(k, pt)
        tgt_pose = {k: (np.array([pt[0], float(src_pts[k][1]), pt[2]]) if ((k in src_pts) and (sd_tgt is None or k.startswith("SHOULDER_")
                    or ((not has_sa) and k.startswith(("ELBOW_", "WRIST_", "HAND_TIP_"))))) else pt) for k, pt in tgt_f0["joints"].items() if not k.startswith("TOE_")}
        v = lm_mod.align_limb_poses(v, {"points": src_pts}, {"points": tgt_pose}, edges=edges)
        if vert_views and z_lo and z_hi:
            zb_t, zt_t, hv_z = float(np.median(z_lo)), float(np.median(z_hi)), max(float(np.ptp(v[:, 2])), 1e-6); v[:, 2] += zb_t - float(v[:, 2].min())
            if hv_z > 1.04 * max(zt_t - zb_t, 1e-4):
                sc_z, mx_v, my_v = (zt_t - zb_t) / hv_z, float(np.mean(v[:, 0])), float(np.median(v[:, 1]))
                v[:, 0], v[:, 1], v[:, 2] = (v[:, 0] - mx_v) * sc_z + mx_v, (v[:, 1] - my_v) * sc_z + my_v, zb_t + (v[:, 2] - zb_t) * sc_z

    aligned_ref, info, has_sa = v.copy(), {"trunk_hw": {}, "spans": {}, "has_side_arm": False}, False
    s_fb = sil_lm.rasterize_ortho_mask_fast(v, st, "front", center, half_ext, res, fov_deg=fov_deg) if fb_tgt is not None else None
    s_sd = sil_lm.rasterize_ortho_mask_fast(v, st, "left", center, half_ext, res, fov_deg=fov_deg) if sd_tgt is not None else None
    s_top = sil_lm.rasterize_ortho_mask_fast(v, st, "top", center, half_ext, res, fov_deg=fov_deg) if top_tgt is not None else None
    _y_at = lambda pts, p: float(0.5 * (float(np.percentile(ys := pts[np.argpartition((pts[:, 0] - p[0]) ** 2 + (pts[:, 2] - p[2]) ** 2, min(31, len(pts) - 1))[:min(32, len(pts))], 1], 5)) + float(np.percentile(ys, 95))))
    if region in ("FULL_BODY", "BODY"):
        tf = sil_lm.extract_body_2d_features(fb_tgt, sd_tgt, center, half_ext, res, region=region, jaw_cov=jaw_cov)
        sf = sil_lm.extract_body_2d_features(s_fb, s_sd, center, half_ext, res, region=region)
        s_anc, t_anc, reg_b, has_sa = sf["anchors"], tf["anchors"], 0.055, bool(tf.get("has_side_arm"))
        s_j = {k: (np.array([p[0], _y_at(aligned_ref, p), p[2]]) if k.startswith(("WRIST_", "HAND_TIP_")) else p) for k, p in sf["joints"].items()}
        info = {"trunk_hw": tf["trunk_hw"], "spans": tf["spans"], "has_side_arm": has_sa, "src_joints": s_j}
    else:
        s_anc, t_anc, reg_b = sil_lm.extract_head_2d_anchors(s_fb, s_sd, s_top, center, half_ext, res), sil_lm.extract_head_2d_anchors(fb_tgt, sd_tgt, top_tgt, center, half_ext, res, jaw_cov=jaw_cov), 0.075
        if head_cut_z is not None: info["spans"] = {"head_z_min": head_cut_z, "head_h": head_h}

    synth_keys = set()
    if top_tgt is None and ((fb_tgt is not None) != (sd_tgt is not None)):
        s_fb_f = s_fb if s_fb is not None else sil_lm.rasterize_ortho_mask_fast(v, st, "front", center, half_ext, res, fov_deg=fov_deg)
        s_sd_f = s_sd if s_sd is not None else sil_lm.rasterize_ortho_mask_fast(v, st, "left", center, half_ext, res, fov_deg=fov_deg)
        s_full = (sil_lm.extract_body_2d_features(s_fb_f, s_sd_f, center, half_ext, res, region=region)["anchors"]
                  if region in ("FULL_BODY", "BODY") else sil_lm.extract_head_2d_anchors(s_fb_f, s_sd_f, None, center, half_ext, res))
        prev_k = set(t_anc); s_anc, t_anc = sil_lm.synthesize_orthogonal_anchors(s_anc, t_anc, s_full, "y" if sd_tgt is None else "x")
        synth_keys = set(t_anc) - prev_k
    src_ears = None
    if region in ("HEAD", "FULL_BODY"):
        e_lm = src_pts if (region == "FULL_BODY" and fb_tgt is not None) else lm_mod.extract_mesh_landmarks(aligned_ref, st, region=region)["points"]
        src_ears = ear3d.detect_ear_envelopes(aligned_ref, st, e_lm)
    has_ears = bool(src_ears and (src_ears.get("L") is not None or src_ears.get("R") is not None))
    s_l, t_l, w_l = [], [], []
    for k in sorted(set(s_anc) & set(t_anc)):
        if has_ears and "EAR_PEAK" in k: continue
        sp, tp = s_anc[k].copy(), t_anc[k].copy()
        if region in ("FULL_BODY", "BODY") and k.startswith(("ELBOW_", "WRIST_", "HAND_TIP_", "ARM_")):
            y_mesh = _y_at(v, sp)
            if k.startswith("ARM_") and ("_F_" in k or "_B_" in k):
                opp = k.replace("_F_", "_B_") if "_F_" in k else k.replace("_B_", "_F_")
                sp[1] = y_mesh + (0.5 * (sp[1] - float(s_anc[opp][1])) if opp in s_anc else 0.0)
            else: sp[1] = y_mesh
        if k.startswith("SHOULDER_") or ((not has_sa) and k.startswith(("ELBOW_", "WRIST_", "HAND_TIP_"))): tp[1] = sp[1]
        if fb_tgt is None and top_tgt is None and k not in synth_keys: tp[0] = sp[0]
        if sd_tgt is None and top_tgt is None and k not in synth_keys and not k.startswith("ARM_"): tp[1] = sp[1]
        s_l.append(sp); t_l.append(tp)
        w_l.append(0.30 if "EAR_PEAK" in k else (0.45 if k.startswith(("HEAD_NOSE", "HEAD_NASION", "HEAD_MOUTH")) else (1.4 if k.startswith(("HEAD_TOP", "CHIN", "GROIN", "ARMPIT", "NECK", "WAIST", "HIP_OUT", "GLUTE_PEAK", "UNDERBUST", "BUST_PEAK", "CHEST", "CROWN", "BOT")) else 1.0)))
    for pair in custom_pairs:
        s_l.append(np.asarray(pair["source"], dtype=np.float64) * s_glob + t_shift); t_l.append(np.asarray(pair["target"], dtype=np.float64)); w_l.append(3.0 * float(pair["weight"]))
    if len(s_l) >= 3:
        disp = lm_mod.eval_rbf_warp(lm_mod.fit_rbf_warp(np.stack(s_l), np.stack(t_l), reg=reg_b * float(stiffness), weights=np.array(w_l)), v) - v
        diag, dlen = max(float(np.linalg.norm(v.max(axis=0) - v.min(axis=0))), 1e-4), np.linalg.norm(disp, axis=1)
        if np.any(over := dlen > 0.40 * diag): disp[over] *= ((0.40 * diag) / np.maximum(dlen[over], 1e-12))[:, None]
        v = v + disp
        if region in ("FULL_BODY", "BODY") and info.get("src_joints"): v = body3d.preserve_hands_similarity(v, aligned_ref, body3d.compute_hand_blend_weights(aligned_ref, info["src_joints"], edges=edges)[1], lm_mod.umeyama_similarity, lm_mod.apply_similarity)
        if has_ears: v, info["ear_mask"], info["ear_groups"] = ear3d.preserve_ears_2d(v, aligned_ref, src_ears, edges, target_ear_ext=ear3d.extract_target_ear_ext(t_anc))
    return v, aligned_ref, info


def _arap_residual(x_rest, verts, edges, edge_w):
    n = len(verts)
    if not len(edges) or n == 0: return np.zeros_like(verts)
    rot, scale = xfer.compute_vertex_local_frames(x_rest, verts, edges)
    scale, eu, ev = np.clip(scale, 0.55, 1.85), edges[:, 0], edges[:, 1]
    for _ in range(2):
        s_acc, c_acc = scale.copy(), np.ones(n, dtype=np.float64)
        np.add.at(s_acc, eu, scale[ev]); np.add.at(s_acc, ev, scale[eu]); np.add.at(c_acc, eu, 1.0); np.add.at(c_acc, ev, 1.0); scale = s_acc / c_acc
    d_rest = x_rest[eu] - x_rest[ev]
    t_uv = 0.5 * (np.einsum("eij,ej->ei", rot[eu], d_rest) * scale[eu, None] + np.einsum("eij,ej->ei", rot[ev], d_rest) * scale[ev, None])
    diff_res, out = (t_uv - (verts[eu] - verts[ev])) * edge_w[:, None], np.zeros_like(verts)
    np.add.at(out, eu, diff_res); np.add.at(out, ev, -diff_res); return out


def _solve_block3_cg(n_verts, edges, rhs, H, lam, edge_weights, max_iter=44, tol=1e-5):
    """Solve ``(H + lam * (L (x) I_3)) x = rhs`` via 3x3 Block-Jacobi preconditioned CG."""
    if n_verts == 0: return np.zeros((0, 3), dtype=np.float64)
    lam_f, ew = max(float(lam), 0.0), (np.ones(len(edges)) if edge_weights is None else edge_weights)
    eu, ev = (edges[:, 0], edges[:, 1]) if len(edges) else (np.zeros(0, dtype=np.int32), np.zeros(0, dtype=np.int32))
    deg = np.zeros(n_verts, dtype=np.float64)
    if len(edges): np.add.at(deg, eu, ew); np.add.at(deg, ev, ew)
    D = H.copy(); d_add = lam_f * deg + 1e-8; D[:, 0, 0] += d_add; D[:, 1, 1] += d_add; D[:, 2, 2] += d_add; inv_D = np.linalg.inv(D)
    def _mv(x):
        y = np.einsum("nij,nj->ni", H, x) + 1e-8 * x
        if len(edges) and lam_f > 0.0: diff = (x[eu] - x[ev]) * (lam_f * ew)[:, None]; np.add.at(y, eu, diff); np.add.at(y, ev, -diff)
        return y
    x = np.einsum("nij,nj->ni", inv_D, rhs); r = rhs - _mv(x); z = np.einsum("nij,nj->ni", inv_D, r); p = z.copy()
    rz, b_n2 = float(np.sum(r * z)), max(float(np.sum(rhs * rhs)), 1e-16)
    for _ in range(max_iter):
        if float(np.sum(r * r)) <= (tol * tol) * b_n2 or (pap := float(np.sum(p * (ap := _mv(p))))) <= 1e-18 or rz <= 1e-18: break
        alpha = rz / pap; x += alpha * p; r -= alpha * ap; z = np.einsum("nij,nj->ni", inv_D, r); rz_new = float(np.sum(r * z))
        p, rz = z + (rz_new / rz) * p, rz_new
    return x
def _damp_bad_geom(v_prev, v_cand, tris, edges, rest_elen):
    out = v_cand.copy()
    if not len(tris): return out
    n_prev = np.cross(v_prev[tris[:, 1]] - v_prev[tris[:, 0]], v_prev[tris[:, 2]] - v_prev[tris[:, 0]]); p_valid = np.linalg.norm(n_prev, axis=1) > 1e-12
    lim_el = np.maximum(3.2 * rest_elen, 2.5 * np.linalg.norm(v_prev[edges[:, 0]] - v_prev[edges[:, 1]], axis=1)) if len(edges) else np.zeros(0)
    for alpha in (0.5, 0.25, 0.0, 0.0):
        nb = np.cross(out[tris[:, 1]] - out[tris[:, 0]], out[tris[:, 2]] - out[tris[:, 0]])
        bad_t = p_valid & ((np.linalg.norm(nb, axis=1) <= 1e-12) | (np.sum(n_prev * nb, axis=1) <= 0.0))
        vi_l = ([tris[bad_t].ravel()] if np.any(bad_t) else []) + ([edges[bad_e].ravel()] if (len(edges) and np.any(bad_e := (rest_elen > 1e-6) & (np.linalg.norm(out[edges[:, 0]] - out[edges[:, 1]], axis=1) > lim_el))) else [])
        if not vi_l: break
        vi = np.unique(np.concatenate(vi_l)); out[vi] = (1.0 - alpha) * v_prev[vi] + alpha * v_cand[vi]
    return out
def _classify_arm_verts(verts, info, pivot_x, center, half_ext, res):
    arm, hand, thw, sp = np.zeros(len(verts), dtype=bool), np.zeros(len(verts), dtype=bool), info.get("trunk_hw") or {}, info.get("spans") or {}
    if not thw or "groin_z" not in sp: return arm, hand
    h_m = max(float(sp.get("h_m", 1.0)), 1e-3); in_z = (verts[:, 2] >= float(sp["groin_z"]) - 0.14 * h_m) & (verts[:, 2] <= float(sp.get("neck_z", sp["z_top"])) - 0.01 * h_m)
    if np.any(in_z):
        rows = np.array(sorted(thw), dtype=np.float64)
        arm[in_z] = np.abs(verts[in_z, 0] - pivot_x) > (np.interp((verts[in_z, 2] - float(center[2]) + float(half_ext)) * (float(res - 1) / (2.0 * float(half_ext))), rows, np.array([thw[int(r)] for r in rows])) + 0.006 * h_m)
        if (wdx := float(sp.get("wrist_dx", 0.0))) > 0.05 * h_m: hand = arm & (np.abs(verts[:, 0] - pivot_x) >= 0.94 * wdx)
    return arm, hand
def _build_mirror_cache(rest_verts):
    n = len(rest_verts)
    if n == 0: return None
    diag = max(float(np.linalg.norm(rest_verts.max(axis=0) - rest_verts.min(axis=0))), 1e-6)
    rest_px = 0.5 * (float(np.percentile(rest_verts[:, 0], 1)) + float(np.percentile(rest_verts[:, 0], 99)))
    mir = rest_verts.copy(); mir[:, 0] = 2.0 * rest_px - mir[:, 0]
    partner, best_d2 = np.empty(n, dtype=np.int64), np.empty(n, dtype=np.float64)
    order = np.argsort(rest_verts[:, 2], kind="stable"); r_sort = rest_verts[order]
    slab = n if n <= 1024 else max(128, min(256, n // 16))
    for s0 in range(0, n, slab):
        s1 = min(n, s0 + slab); q_idx, c0, c1 = order[s0:s1], max(0, s0 - slab), min(n, s1 + slab)
        d2 = np.sum((mir[q_idx][:, None, :] - r_sort[c0:c1][None, :, :]) ** 2, axis=2)
        loc = np.argmin(d2, axis=1); partner[q_idx], best_d2[q_idx] = order[c0 + loc], d2[np.arange(len(q_idx)), loc]
    midline = (partner == np.arange(n)) | (np.abs(rest_verts[:, 0] - rest_px) <= 1e-4 * diag)
    idx = np.flatnonzero((~midline) & (np.sqrt(np.maximum(best_d2, 0.0)) <= 0.04 * diag))
    return (midline, idx, partner[idx])
def _apply_mirror_cache(verts, cache, pivot_x, strength):
    s = float(np.clip(strength, 0.0, 1.0))
    if cache is None or s <= 0.0 or len(verts) == 0: return verts
    midline, idx, pj = cache; out = verts.copy()
    if np.any(midline): out[midline, 0] = (1.0 - s) * verts[midline, 0] + s * float(pivot_x)
    if len(idx):
        sym = np.column_stack([float(pivot_x) + 0.5 * ((verts[idx, 0] - pivot_x) - (verts[pj, 0] - pivot_x)), 0.5 * (verts[idx, 1] + verts[pj, 1]), 0.5 * (verts[idx, 2] + verts[pj, 2])])
        out[idx] = (1.0 - s) * verts[idx] + s * sym
    return out
def _build_scale_sdfs(views_used, masks, covs, resolved, *, jaw_cov=None):
    def _consensus(d, va, vb):
        if va in d and vb in d:
            sc = 0.5 * (d[va][0] + d[vb][0][:, ::-1]); gxc, gyc = sdf_mod._grad_unit(sc, smooth_grad=False)
            d[va], d[vb] = (sc, gxc, gyc), (sc[:, ::-1], -gxc[:, ::-1], gyc[:, ::-1])
    sdfs = {vid: compute_coverage_sdf(covs[vid]) for vid in views_used}
    _consensus(sdfs, "front", "back"); _consensus(sdfs, "left", "right")
    core_sdfs, cran_sdfs, has_sa, face_env = {}, {}, {}, None
    if resolved in ("FULL_BODY", "BODY"):
        for vid in ("left", "right"):
            if vid not in masks: continue
            m_can, c_can = (masks[vid], covs[vid]) if vid == "left" else (masks[vid][:, ::-1], covs[vid][:, ::-1])
            sc = sil_lm.extract_side_core(m_can); sa = sil_lm.extract_side_detached_arm(m_can, sc); has_sa[vid] = bool(sa)
            if sa:
                sc = sil_lm.clean_side_core_merges(sc, sa); h, w = m_can.shape
                cm, am = np.zeros((h, w), dtype=bool), np.zeros((h, w), dtype=bool)
                for ry, (a, b) in sc.items(): cm[ry, max(0, int(round(a))):min(w, int(round(b)) + 1)] = True
                for ry, (a, b) in sa.items(): am[ry, max(0, int(round(a))):min(w, int(round(b)) + 1)] = True
                if np.any((cc := np.where(sdf_mod._dilate1(cm) & (~am), c_can, 0.0)) >= 0.5):
                    core_sdfs[vid] = compute_coverage_sdf(cc if vid == "left" else cc[:, ::-1])
        _consensus(core_sdfs, "left", "right")
    if resolved in ("HEAD", "FULL_BODY"):
        sd_ref = masks["left"] if "left" in masks else (masks["right"][:, ::-1] if "right" in masks else None)
        for vid in ("front", "back"):
            if vid not in masks: continue
            m_fb, c_fb = (masks[vid], covs[vid]) if vid == "front" else (masks[vid][:, ::-1], covs[vid][:, ::-1])
            if len((ys_xs := np.nonzero(m_fb))[0]) < 32: continue
            mx = float(np.median(ys_xs[1]))
            if resolved == "HEAD": sp = sil_lm.head_cranial_row_span(m_fb); yc, yt = sil_lm.detect_head_chin_row(m_fb, sd_ref, sp[0], sp[1]), sp[1]
            else: ry0, yt = int(ys_xs[0].min()), int(ys_xs[0].max()); yc = sil_lm.detect_head_chin_row(m_fb, sd_ref, sil_lm._detect_neck_groin(m_fb, mx, ry0, yt, max(float(yt - ry0), 1.0), "FULL_BODY")[0], yt)
            if yt - yc < 10: continue
            _s, ear_pk, (yc0, cr, cl, spike) = sil_lm._sample_head_front_ear_aware(m_fb, yc, yt, mx, return_env=True, jaw_cov=(jaw_cov if vid == "front" else None))
            if vid == "front": face_env = (yc0, cr, cl)
            if ear_pk is not None and np.any(spike):
                c_ne, xx = c_fb.copy(), np.arange(m_fb.shape[1], dtype=np.float64)
                for r in np.flatnonzero(spike): c_ne[yc0 + r, (xx < mx - cr[r] - 0.5) | (xx > mx + cl[r] + 0.5)] = 0.0
                cran_sdfs[vid] = compute_coverage_sdf(c_ne if vid == "front" else c_ne[:, ::-1])
    return sdfs, core_sdfs, cran_sdfs, has_sa, face_env
def _compute_edge_weights(edges, x_rest, prot, lock_w, lock_behavior):
    if not len(edges): return np.zeros(0, dtype=np.float64), np.zeros(0, dtype=np.float64)
    eu, ev = edges[:, 0], edges[:, 1]; elen = np.linalg.norm(x_rest[eu] - x_rest[ev], axis=1)
    inv_l = np.clip(max(float(np.median(elen)), 1e-6) / np.maximum(elen, 1e-6), 0.35, 3.0)
    ew = inv_l * (1.0 + 4.0 * np.maximum(prot[eu], prot[ev])) / max(2.0 * float(len(edges)) / float(max(len(x_rest), 1)), 1.0)
    if lock_w is not None and lock_behavior == "PRESERVE_SHAPE": ew *= (1.0 + 12.0 * np.maximum(lock_w[eu], lock_w[ev]))
    return ew, elen
def conform_to_silhouettes_2d(
    src_verts, src_tris, view_masks, *, region="AUTO", view_bounds=None, custom_pairs=(), symmetry_x=True, preserve_loops=True,
    stiffness=1.0, iterations=4, resolution=160, lock_weights=None, lock_behavior="PRESERVE_SHAPE", refine_only=False,
    anchor_weight=0.0, anchor_verts=None, pin_vindices=None, coverage_masks=None, fov_deg=0.0,
):
    """Conform source mesh to multi-view turnaround silhouettes via multi-scale rank-1 block-SPD ARAP."""
    sv, st = np.asarray(src_verts, dtype=np.float64).reshape(-1, 3), np.asarray(src_tris, dtype=np.int64).reshape(-1, 3)
    res_in, req_r, warnings, fov = max(32, min(512, int(resolution))), str(region or "AUTO").upper(), [], max(0.0, float(fov_deg or 0.0))
    res_f, cov_in = (min(320, max(256, res_in)) if res_in >= 192 else res_in), (coverage_masks if coverage_masks is not None else getattr(view_masks, "coverage_masks", None))
    resolved = lm_mod.detect_region(sv, st) if req_r == "AUTO" else (req_r if req_r in ("HEAD", "BODY", "FULL_BODY") else "FULL_BODY")
    if view_bounds is None:
        masks_f, covs_f, center, half_ext, n_warn = sdf_mod.normalize_uncalibrated_masks(view_masks, res_f, sv, coverage_masks=cov_in); warnings.extend(n_warn)
    else:
        masks_f, covs_f = {}, {}
        for k, raw_m in (view_masks or {}).items():
            if (vk := str(k).lower()) not in _VALID_VIEWS or raw_m is None: continue
            rc = cov_in.get(vk, cov_in.get(k)) if isinstance(cov_in, dict) else None
            c_arr = sdf_mod._resample_coverage(rc, res_f) if (rc is not None and np.asarray(rc).ndim == 2) else sdf_mod._resample_coverage(clean_mask_specks(raw_m).astype(np.float64), res_f)
            if np.any(m_arr := (c_arr >= 0.5) if np.any(c_arr >= 0.5) else (c_arr > 0.25)): masks_f[vk], covs_f[vk] = m_arr, c_arr
        if isinstance(cov_in, dict) and cov_in.get("front_jaw") is not None: covs_f["front_jaw"] = sdf_mod._resample_coverage(cov_in["front_jaw"], res_f)
        if getattr(view_masks, "view_xform", None): masks_f = sdf_mod._MaskDict(masks_f); masks_f.view_xform = {k: {**v, "M": v["M"].copy(), "b": v["b"].copy()} for k, v in view_masks.view_xform.items()}
        center, half_ext = ((np.asarray(view_bounds["center"], dtype=np.float64).reshape(3), float(view_bounds["half_ext"])) if isinstance(view_bounds, dict) else (np.asarray(view_bounds[0], dtype=np.float64).reshape(3), float(view_bounds[1])))
    if masks_f and len(sv) and len(st): _auto_align_side_facing(masks_f, covs_f, sv, st, center, half_ext, res_f, resolved, warnings, calibrated=(view_bounds is not None), fov_deg=fov)
    if not masks_f: raise ValueError("conform_to_silhouettes_2d requires at least one non-empty valid view mask")
    views_used = [vid for vid in _VALID_VIEWS if vid in masks_f]
    if not len(sv) or not len(st):
        b_st = {vid: sdf_mod.measure_view(sv, st, vid, masks_f[vid], center, half_ext, res_f, fov_deg=fov) for vid in views_used}
        mb, pb = min(b[0] for b in b_st.values()), max(b[2] for b in b_st.values())
        return sv.copy(), {"region": resolved, "views_used": views_used, "views": {vid: {"iou_before": round(b[0], 4), "iou_after": round(b[0], 4), "mean_mm_before": round(b[1], 3), "mean_mm_after": round(b[1], 3), "p95_mm_before": round(b[2], 3), "p95_mm_after": round(b[2], 3)} for vid, b in b_st.items()}, "min_iou_before": round(mb, 4), "min_iou_after": round(mb, 4), "worst_p95_mm_before": round(pb, 3), "worst_p95_mm_after": round(pb, 3), "inverted_normal_pct": 0.0, "warnings": ["empty mesh"]}
    valid_pairs, stiff, lb_mode = validate_landmark_pairs(custom_pairs or ()), float(np.clip(stiffness, 0.1, 5.0)), str(lock_behavior or "PRESERVE_SHAPE").upper()
    lw = np.clip(np.asarray(lock_weights, dtype=np.float64).reshape(-1), 0.0, 1.0) if (lock_weights is not None and len(lock_weights) == len(sv)) else None
    anc_w, edges = max(0.0, float(anchor_weight or 0.0)), m3d.build_mesh_edges(st)
    anc_v = (np.asarray(anchor_verts, dtype=np.float64).reshape(-1, 3) if (anchor_verts is not None and len(anchor_verts) == len(sv)) else sv) if anc_w > 0.0 else None
    if refine_only:
        verts, aligned_ref, s1_info = sv.copy(), sv.copy(), {"trunk_hw": {}, "spans": {}}
        fb_m, sd_m = (masks_f["front"] if "front" in masks_f else (masks_f["back"][:, ::-1] if "back" in masks_f else None)), (masks_f["left"] if "left" in masks_f else (masks_f["right"][:, ::-1] if "right" in masks_f else None))
        if resolved in ("FULL_BODY", "BODY") and fb_m is not None:
            tf = sil_lm.extract_body_2d_features(fb_m, sd_m, center, half_ext, res_f, region=resolved); s1_info = {"trunk_hw": tf["trunk_hw"], "spans": tf["spans"], "has_side_arm": bool(tf.get("has_side_arm"))}
        elif resolved == "HEAD" and (fb_m is not None or sd_m is not None):
            w_f = (2.0 * float(half_ext)) / float(max(1, res_f - 1))
            z_lo = [float(center[2]) + (float(ys[0]) * w_f - float(half_ext)) for vid in _VERT_VIEWS if vid in masks_f for ys in (np.flatnonzero(np.any(masks_f[vid], axis=1)),) if len(ys) >= 2]
            sp = sil_lm.head_cranial_row_span(fb_m if fb_m is not None else sd_m)
            if z_lo: s1_info["spans"] = {"head_z_min": float(np.median(z_lo)), "head_h": max(float(sp[1] - sil_lm.detect_head_chin_row(fb_m, sd_m, sp[0], sp[1])) * w_f, 1e-4)}
    else:
        verts, aligned_ref, s1_info = _stage1_articulated_rbf_align(sv, st, masks_f, center, half_ext, res_f, resolved, stiff, valid_pairs, edges=edges, fov_deg=fov, jaw_cov=covs_f.get("front_jaw"))
        if lw is not None and lb_mode == "PIN_WORLD": verts = (1.0 - lw[:, None]) * verts + lw[:, None] * sv
    w_px_f, fb_c = (2.0 * float(half_ext)) / float(max(1, res_f - 1)), [float(np.mean(np.nonzero(masks_f[v] if v == "front" else masks_f[v][:, ::-1])[1])) for v in ("front", "back") if v in masks_f]
    pivot_x = float(center[0]) + (float(np.mean(fb_c)) * w_px_f - float(half_ext)) if fb_c else float(np.median(verts[:, 0]))
    sv_sym = sv.copy(); sv_sym[:, 0] += pivot_x - float(np.median(sv[:, 0])); mirror_cache = _build_mirror_cache(sv_sym) if symmetry_x else None
    if symmetry_x and not refine_only: verts = _apply_mirror_cache(verts, mirror_cache, pivot_x, 0.65)
    x_rest, prot = verts.copy(), (m3d.classify_protected_vertices(sv, st, region=resolved) if preserve_loops else np.zeros(len(sv)))
    x_rest0 = x_rest.copy()
    pins = [((int(pin_vindices[i]) if (pin_vindices is not None and i < len(pin_vindices) and 0 <= int(pin_vindices[i]) < len(sv)) else int(np.argmin(np.sum((sv - np.asarray(p["source"])[None, :]) ** 2, axis=1)))),
             np.asarray(p["target"], dtype=np.float64), 4.0 * float(p["weight"])) for i, p in enumerate(valid_pairs)]
    arm_mask, hand_mask = _classify_arm_verts(x_rest, s1_info, pivot_x, center, half_ext, res_f) if resolved in ("FULL_BODY", "BODY") else (np.zeros(len(sv), dtype=bool), np.zeros(len(sv), dtype=bool))
    hand_groups = (body3d.compute_hand_blend_weights(aligned_ref, s1_info["src_joints"], edges=edges) if (resolved in ("FULL_BODY", "BODY") and not refine_only and s1_info.get("src_joints")) else (np.zeros(len(sv), dtype=bool), []))
    hand_mask, arm_mask, hand_groups = hand_mask | hand_groups[0], arm_mask | hand_groups[0], hand_groups[1]
    edge_w, rest_elen = _compute_edge_weights(edges, x_rest, prot, lw, lb_mode)
    if len(edges) and np.any(arm_mask): edge_w[(arm_mask & (~hand_mask))[edges[:, 0]] | (arm_mask & (~hand_mask))[edges[:, 1]]] *= 1.6
    if len(edges) and np.any(hand_mask): edge_w[hand_mask[edges[:, 0]] | hand_mask[edges[:, 1]]] *= (2.2 if hand_groups else 2.4)
    h_sp = s1_info.get("spans") or {}; groin_z, h_hh = float(h_sp.get("groin_z", x_rest[:, 2].min() + 0.45 * np.ptp(x_rest[:, 2]))), max(float(h_sp.get("head_h", 0.2)), 1e-3)
    h_zcut = float(h_sp["head_z_min"]) if (resolved == "HEAD" and "head_z_min" in h_sp and x_rest[:, 2].min() < float(h_sp["head_z_min"]) - 0.06 * h_hh) else None
    cran_mask, ear_mask, cav_2d, jaw_lat_m, jaw_ant_m = (np.zeros(len(sv), dtype=bool) for _ in range(5)); jaw_ctx = None
    ear_groups, face_idx, face_fit, face_tw, face_wn, face_mu = (s1_info.get("ear_groups") or []), np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64), np.zeros(0), np.zeros(0), np.zeros(3)
    if resolved in ("HEAD", "FULL_BODY"):
        z_h0 = (h_zcut if h_zcut is not None else float(x_rest[:, 2].min())) if resolved == "HEAD" else float(h_sp.get("neck_z", x_rest[:, 2].min() + 0.84 * np.ptp(x_rest[:, 2])))
        hm = x_rest[:, 2] >= z_h0
        if np.count_nonzero(hm) >= 16:
            z_h1, yf, yb = float(x_rest[hm, 2].max()), float(np.percentile(x_rest[hm, 1], 2)), float(np.percentile(x_rest[hm, 1], 98))
            z_rel, y_rel = (x_rest[:, 2] - z_h0) / max(z_h1 - z_h0, 1e-4), (x_rest[:, 1] - yf) / max(yb - yf, 1e-4)
            upper = hm & (z_rel >= 0.70) & (z_rel <= 0.90)
            cran_hw = float(np.percentile(np.abs(x_rest[upper, 0] - pivot_x), 98)) if np.count_nonzero(upper) >= 8 else float(np.percentile(np.abs(x_rest[hm, 0] - pivot_x), 88))
            em_s1 = s1_info.get("ear_mask")
            ear_mask = em_s1 if (em_s1 is not None and np.any(em_s1)) else (hm & (z_rel >= 0.16) & (z_rel <= 0.72) & (y_rel >= 0.36) & (y_rel <= 0.80) & (np.abs(x_rest[:, 0] - pivot_x) > 1.03 * cran_hw))
            cran_mask = hm & (~ear_mask)
            if np.count_nonzero(hm) >= 24:
                h_idx = np.flatnonzero(hm); rm_h = np.full(len(sv), -1, dtype=np.int64); rm_h[h_idx] = np.arange(len(h_idx), dtype=np.int64)
                if len(sub_t := rm_h[st[hm[st].all(axis=1)]]) >= 12: cav_2d[h_idx] = face3d.classify_face_cavities(aligned_ref[h_idx], sub_t)
            x_rel, x_lim = np.abs(x_rest[:, 0] - pivot_x) / max(cran_hw, 1e-4), 0.56 * np.clip(0.55 + 1.15 * z_rel, 0.55, 1.0)
            zf_rel, zf0 = ((x_rest[:, 2] - float(h_sp["chin_z"])) / max(z_h1 - float(h_sp["chin_z"]), 1e-4), 0.15 if covs_f.get("front_jaw") is not None else 0.08) if "chin_z" in h_sp else (z_rel, 0.14)
            fw = np.where(hm & (~ear_mask), (1.0 - _smoothstep(x_rel / x_lim, 0.72, 1.0)) * (1.0 - _smoothstep(y_rel, 0.28, 0.42)) * _smoothstep(zf_rel, zf0, zf0 + 0.10) * (1.0 - _smoothstep(zf_rel, 0.72, 0.84)), 0.0) * (1.0 if lw is None else (1.0 - lw))
            jaw_z_hi = float(h_sp.get("chin_z", z_h0)) + 0.34 * max(z_h1 - float(h_sp.get("chin_z", z_h0)), 1e-4)
            jaw_ant_m = hm & (~ear_mask) & (x_rest[:, 2] <= jaw_z_hi) & (x_rest[:, 1] < float(h_sp.get("neck_y_f", yf + 0.45 * (yb - yf))))
            jaw_lat_m, jaw_ctx = jaw_ant_m & (x_rel > 0.32), (hm, z_h1, yf, yb)
            if not refine_only and np.count_nonzero(fm := (fw > 0.02)) >= 24:
                face_idx, face_tw, face_fit = np.flatnonzero(fm), fw[fm], (np.flatnonzero(fm & (~cav_2d)) if np.count_nonzero(fm & (~cav_2d)) >= 24 else np.flatnonzero(fm))
                face_wn, ax_med = fw[face_fit] / max(float(fw[face_fit].sum()), 1e-12), float(np.median(aligned_ref[face_fit, 0]))
                sx_f = float(np.clip(float(np.percentile(np.abs(x_rest0[face_fit, 0] - pivot_x), 90)) / max(float(np.percentile(np.abs(aligned_ref[face_fit, 0] - ax_med), 90)), 1e-4), 0.68, 1.20))
                face_ref = aligned_ref.copy(); face_ref[:, 0] = ax_med + (aligned_ref[:, 0] - ax_med) * sx_f; face_mu = np.sum(face_wn[:, None] * face_ref[face_fit], axis=0)
    has_cav, z_clip, b_cache, n_req = bool(np.any(cav_2d)), ((h_zcut + 0.02 * h_hh) if h_zcut is not None else None), {}, max(1, min(8, int(iterations)))
    before_stats = {vid: sdf_mod.measure_view(sv, st, vid, masks_f[vid], center, half_ext, res_f, z_min_clip=z_clip, cur_mask_cache=b_cache, fov_deg=fov) for vid in views_used}
    stages = ([(res_f, n_req, 1.8, 0.70, 0.08, 0.55)] if refine_only else ([(160, max(2, (n_req + 1) // 2), 5.5, 2.2, 0.15, 0.80), (res_f, max(2, n_req), 2.0, 0.75, 0.08, 0.55)] if (res_in >= 192 and res_f > 160) else [(res_f, max(2, n_req), 3.5, 0.65, 0.10, 0.65)]))
    pair_w, v_axes = {vid: (0.5 if _OPP_MAP.get(vid) in views_used else 1.0) for vid in views_used}, {vid: tuple(np.array(ax, dtype=np.float64) for ax in ref_board_overlay._VIEW_BASES[vid]) for vid in views_used}
    v_planes = {vid: np.outer(v_axes[vid][0], v_axes[vid][0]) + np.outer(v_axes[vid][1], v_axes[vid][1]) for vid in views_used}
    has_head_roi = bool(resolved in ("FULL_BODY", "HEAD") and not refine_only and fov <= 0.0 and getattr(masks_f, "view_xform", None))
    for st_i, (s_res, n_it, l_hi, l_lo, deadz, ramp) in enumerate(stages):
        if st_i > 0:
            x_rest = verts.copy(); edge_w, rest_elen = _compute_edge_weights(edges, x_rest, prot, lw, lb_mode)
            if len(edges) and np.any(arm_mask): edge_w[(arm_mask & (~hand_mask))[edges[:, 0]] | (arm_mask & (~hand_mask))[edges[:, 1]]] *= 1.6
            if len(edges) and np.any(hand_mask): edge_w[hand_mask[edges[:, 0]] | hand_mask[edges[:, 1]]] *= (2.2 if hand_groups else 2.4)
        s_covs = covs_f if s_res == res_f else {vid: sdf_mod._resample_coverage(covs_f[vid], s_res) for vid in views_used}
        jaw_cov_s = None if has_head_roi else ((covs_f["front_jaw"] if s_res == res_f else sdf_mod._resample_coverage(covs_f["front_jaw"], s_res)) if covs_f.get("front_jaw") is not None else None)
        sdfs, core_sdfs, cran_sdfs, has_sa_v, face_env_s = _build_scale_sdfs(views_used, masks_f if s_res == res_f else {vid: (s_covs[vid] >= 0.5) for vid in views_used}, s_covs, ("BODY" if has_head_roi and resolved == "FULL_BODY" else resolved), jaw_cov=jaw_cov_s)
        w_px, max_step_px = (2.0 * float(half_ext)) / float(max(1, s_res - 1)), max(2.5, 0.045 * float(s_res))
        for it in range(n_it):
            arap_res = _arap_residual(x_rest, verts, edges, edge_w)
            fn = np.cross(verts[st[:, 1]] - verts[st[:, 0]], verts[st[:, 2]] - verts[st[:, 0]]); v_n = np.zeros_like(verts)
            for k_c in range(3): np.add.at(v_n, st[:, k_c], fn)
            nl = np.linalg.norm(v_n, axis=1); v_n[nl > 1e-12] /= nl[nl > 1e-12, None]; v_n[nl <= 1e-12] = (0.0, 0.0, 1.0)
            H, rhs, r_cache = np.zeros((len(verts), 3, 3)), np.zeros((len(verts), 3)), {}
            for vid in views_used:
                r_ax, u_ax, d_ax = v_axes[vid]; px, py = sil_lm._project_view_coords(verts, vid, center, half_ext, s_res, fov_deg=fov)
                sdf_f, gx_f, gy_f = sdfs[vid]; sdf_v, gx_v, gy_v = _bilinear_sample(sdf_f, px, py), _bilinear_sample(gx_f, px, py), _bilinear_sample(gy_f, px, py)
                if vid in core_sdfs and np.any(~arm_mask): sc_g, sc_x, sc_y = core_sdfs[vid]; na = ~arm_mask; sdf_v[na], gx_v[na], gy_v[na] = _bilinear_sample(sc_g, px[na], py[na]), _bilinear_sample(sc_x, px[na], py[na]), _bilinear_sample(sc_y, px[na], py[na])
                if vid in cran_sdfs and np.any(cran_mask): cg, cx, cy = cran_sdfs[vid]; sdf_v[cran_mask], gx_v[cran_mask], gy_v[cran_mask] = _bilinear_sample(cg, px[cran_mask], py[cran_mask]), _bilinear_sample(cx, px[cran_mask], py[cran_mask]), _bilinear_sample(cy, px[cran_mask], py[cran_mask])
                if vid == "front" and jaw_cov_s is not None and jaw_ctx is not None: sdf_mod.apply_front_jaw_taper(jaw_cov_s, px, py, verts, x_rest0, jaw_ctx[0], ear_mask, cav_2d, h_sp, jaw_ctx[1], jaw_ctx[2], jaw_ctx[3], w_px, max_step_px, r_ax, H, rhs, prot, lw, center, half_ext, face_env=face_env_s)
                cur_m = r_cache[_OPP_MAP[vid]][:, ::-1] if (fov <= 0.0 and _OPP_MAP.get(vid) in r_cache) else sil_lm.rasterize_ortho_mask_fast(verts, st, vid, center, half_ext, s_res, fov_deg=fov); r_cache[vid] = cur_m
                w_rim = np.clip((3.2 - _bilinear_sample(sdf_mod.chamfer_edge_dist(cur_m).astype(np.float64), px, py)) / 2.2, 0.0, 1.0)
                fdot = fn @ d_ax; hp, hn = np.zeros(len(verts), dtype=bool), np.zeros(len(verts), dtype=bool)
                if np.any(fdot > 0.0): hp[st[fdot > 0.0].ravel()] = True
                if np.any(fdot < 0.0): hn[st[fdot < 0.0].ravel()] = True
                nr, nu = v_n @ r_ax, v_n @ u_ax; n2 = np.hypot(nr, nu); align = (nr * gx_v + nu * gy_v) / np.maximum(n2, 1e-6)
                w_geo, wv, out_m = np.where(hp & hn, 1.0, 0.35 * np.clip((n2 - 0.35) / 0.45, 0.0, 1.0)), np.zeros(len(verts)), sdf_v > deadz
                in_m = (~out_m) & (sdf_v < -deadz) & (w_rim > 0.01) & (align > 0.10) & (w_geo > 0.01)
                wv[out_m] = 1.30 * np.where(w_rim[out_m] > 0.05, 1.0, np.maximum(w_geo[out_m], 0.30)) * np.clip((sdf_v[out_m] - deadz) / ramp, 0.0, 1.0)
                wv[in_m] = 1.25 * w_rim[in_m] * w_geo[in_m] * np.clip((align[in_m] - 0.10) / 0.50, 0.0, 1.0) * np.clip((-sdf_v[in_m] - deadz) / ramp, 0.0, 1.0)
                if vid in ("left", "right") and np.any(arm_mask):
                    wv[arm_mask & (~hand_mask)] *= (0.12 if has_sa_v.get(vid, False) else 0.08)
                    if np.any(hand_mask): wv[hand_mask] = (wv[hand_mask] * 0.48) if (has_sa_v.get(vid, False) and hand_groups) else 0.0
                if vid in ("front", "back") and np.any(hand_mask) and hand_groups: wv[hand_mask] *= 0.35
                if vid in ("left", "right") and np.any(ear_mask | jaw_lat_m): wv[ear_mask | (jaw_lat_m & in_m)] = 0.0
                if vid in ("front", "back") and np.any(jaw_ant_m): wv[jaw_ant_m & in_m] = 0.0
                if vid in ("front", "back") and np.any(ear_mask): wv[ear_mask] *= (0.45 if ear_groups else 0.35)
                if h_zcut is not None: wv *= _smoothstep(verts[:, 2], h_zcut + 0.02 * h_hh, h_zcut + 0.16 * h_hh)
                if has_cav: wv[cav_2d] = 0.0
                wv *= (1.0 - 0.45 * prot)
                if lw is not None: wv *= (1.0 - lw)
                g3 = gx_v[:, None] * r_ax[None, :] + gy_v[:, None] * u_ax[None, :]; disp = (np.clip(-sdf_v, -max_step_px, max_step_px) * w_px)[:, None] * g3
                if vid in ("front", "back") and resolved in ("FULL_BODY", "BODY") and np.any(cross := (verts[:, 2] < groin_z) & (np.abs(verts[:, 0] - pivot_x) > 0.008) & (((verts[:, 0] - pivot_x) * (verts[:, 0] + disp[:, 0] - pivot_x)) < 0.0)):
                    disp[cross, 0] = 0.0; wv[cross] *= 0.1
                wt = pair_w[vid] * wv; H += wt[:, None, None] * (0.95 * (g3[:, :, None] * g3[:, None, :]) + 0.05 * v_planes[vid][None, :, :]); rhs += wt[:, None] * disp
            if anc_v is not None and anc_w > 0.0: H[:, 0, 0] += anc_w; H[:, 1, 1] += anc_w; H[:, 2, 2] += anc_w; rhs += anc_w * (anc_v - verts)
            if lw is not None and lb_mode == "PIN_WORLD": pw_l = 25.0 * lw; H[:, 0, 0] += pw_l; H[:, 1, 1] += pw_l; H[:, 2, 2] += pw_l; rhs += pw_l[:, None] * (sv - verts)
            for vi, pt_t, pw in pins: H[vi, 0, 0] += pw; H[vi, 1, 1] += pw; H[vi, 2, 2] += pw; rhs[vi] += pw * (pt_t - verts[vi])
            lam = stiff * (l_hi * ((l_lo / max(l_hi, 1e-6)) ** (float(it) / float(max(1, n_it - 1)))))
            if len(face_idx):
                s_f, R_f, _t = lm_mod.umeyama_similarity(face_ref[face_fit], verts[face_fit], weights=face_wn)
                s_f, R_f = float(np.clip(s_f, 0.55, 1.85)), (np.eye(3) if float(np.linalg.det(R_f)) < 0.0 else R_f)
                v_sim, w_f = lm_mod.apply_similarity(face_ref[face_idx], s_f, R_f, np.sum(face_wn[:, None] * verts[face_fit], axis=0) - s_f * (R_f @ face_mu)), (0.34 * lam) * face_tw
                H[face_idx, 0, 0] += w_f; H[face_idx, 1, 1] += w_f; H[face_idx, 2, 2] += w_f; rhs[face_idx] += w_f[:, None] * (v_sim - verts[face_idx])
            if hand_groups: body3d.add_hand_similarity_terms(H, rhs, verts, aligned_ref, hand_groups, lam, lm_mod.umeyama_similarity, lm_mod.apply_similarity, strength=1.65, lock_w=lw)
            if ear_groups: ear3d.add_ear_similarity_terms(H, rhs, verts, ear_groups, lam, lm_mod.umeyama_similarity, lm_mod.apply_similarity, strength=1.25, lock_w=lw)
            v_cand = verts + 0.85 * _solve_block3_cg(len(verts), edges, rhs + lam * arap_res, H, lam, edge_w, max_iter=44)
            if symmetry_x: v_cand = _apply_mirror_cache(v_cand, mirror_cache, pivot_x, 1.0 if ((st_i == len(stages) - 1) and (it == n_it - 1)) else 0.55)
            verts = _damp_bad_geom(verts, v_cand, st, edges, rest_elen)
    if lw is not None and lb_mode == "PIN_WORLD":
        verts[lw >= 0.99] = sv[lw >= 0.99]
    if not has_head_roi or resolved == "FULL_BODY":
        verts = xfer.repair_foldovers(aligned_ref, verts, st, edges, lw)
    head_roi_rep = None
    if has_head_roi:
        from . import char_conform_head_roi as head_roi
        verts, head_roi_rep = head_roi.refine_head_roi(verts, st, masks_f.view_xform, s1_info, v_ref=aligned_ref, resolved=resolved, pivot_x=pivot_x, symmetry_x=symmetry_x, preserve_loops=preserve_loops, stiffness=stiff, iterations=n_req, lock_weights=lw, lock_behavior=lb_mode, pins=pins)
    a_cache = {}; after_stats = {vid: sdf_mod.measure_view(verts, st, vid, masks_f[vid], center, half_ext, res_f, z_min_clip=z_clip, cur_mask_cache=a_cache, fov_deg=fov) for vid in views_used}
    per_view = {vid: {"iou_before": round(before_stats[vid][0], 4), "iou_after": round(after_stats[vid][0], 4), "mean_mm_before": round(before_stats[vid][1], 3), "mean_mm_after": round(after_stats[vid][1], 3), "p95_mm_before": round(before_stats[vid][2], 3), "p95_mm_after": round(after_stats[vid][2], 3), **({"cranial_iou_before": round(before_stats[vid][3], 4), "cranial_iou_after": round(after_stats[vid][3], 4), "cranial_p95_mm_before": round(before_stats[vid][4], 3), "cranial_p95_mm_after": round(after_stats[vid][4], 3)} if z_clip is not None else {})} for vid in views_used}
    min_b, min_a, p95_b, p95_a, inv_pct = min(b[0] for b in before_stats.values()), min(a[0] for a in after_stats.values()), max(b[2] for b in before_stats.values()), max(a[2] for a in after_stats.values()), _inverted_normal_pct(aligned_ref, verts, st)
    if min_a < min_b: warnings.append("silhouette IoU did not improve on worst view; check view alignment or stiffness")
    if inv_pct > 1.0: warnings.append(f"{inv_pct:.2f}% triangles inverted normals during silhouette conform")
    report = {"region": resolved, "views_used": views_used, "views": per_view, "min_iou_before": round(min_b, 4), "min_iou_after": round(min_a, 4), "worst_p95_mm_before": round(p95_b, 3), "worst_p95_mm_after": round(p95_a, 3), "inverted_normal_pct": round(inv_pct, 3), "warnings": warnings, **({"head_roi": head_roi_rep} if head_roi_rep else {})}
    if z_clip is not None: report["cranial_iou_after"], report["cranial_p95_mm_after"] = round(min(a[3] for a in after_stats.values()), 4), round(max(a[4] for a in after_stats.values()), 3)
    return verts, report
