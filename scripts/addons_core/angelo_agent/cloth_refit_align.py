# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Profile-free coarse garment alignment, A-pose/T-pose sleeve matching, and rigid trim island preservation.

Re-exports ``BodyFrame``, ``infer_bone_roles``, and ``infer_body_frame`` from ``cloth_refit_frame`` and
rigid-island / garment-region helpers from ``cloth_refit_rigid``. Lazy-imports ``numpy``.
"""

from collections import deque
import math

from .cloth_sleeve_fit import fit_open_sleeves
from .cloth_refit_frame import (  # noqa: F401
    BodyFrame,
    N_SLICES,
    infer_body_frame,
    infer_bone_roles,
)
from .cloth_refit_rigid import (  # noqa: F401
    _tri_frame,
    _tri_frame_checked,
    apply_rigid_islands,
    bind_rigid_islands,
    classify_garment_region as _classify_garment_region,
    detect_rigid_islands,
    sample_garment_trunk_profile as _sample_garment_profile,
)


def _match_sleeves_to_target(verts, cloth_mask, target, src_angle_l=None, src_angle_r=None, garment_edges=None):
    """Rotate sleeve vertices around shoulder pivots (rigid on detached sleeves, harmonic blend on stitched)."""
    import numpy as np

    n = len(verts)
    seam_x = target.shoulder_half_x * 0.92
    h = target.height
    c_edges = np.zeros((0, 2), dtype=np.int32)
    comps = []
    if garment_edges is not None and len(garment_edges):
        e = np.asarray(garment_edges, dtype=np.int32).reshape(-1, 2)
        c_edges = e[(e[:, 0] >= 0) & (e[:, 0] < n) & (e[:, 1] >= 0) & (e[:, 1] < n)]
        c_edges = c_edges[cloth_mask[c_edges[:, 0]] & cloth_mask[c_edges[:, 1]]]
        adj = [[] for _ in range(n)]
        for a, b in c_edges:
            ia, ib = int(a), int(b)
            if ia != ib:
                adj[ia].append(ib)
                adj[ib].append(ia)
        seen = np.zeros(n, dtype=bool)
        for u in np.flatnonzero(cloth_mask):
            iu = int(u)
            if seen[iu]:
                continue
            q, comp = deque([iu]), []
            seen[iu] = True
            while q:
                cur = q.popleft()
                comp.append(cur)
                for nb in adj[cur]:
                    if not seen[nb]:
                        seen[nb] = True
                        q.append(nb)
            comps.append(np.asarray(comp, dtype=np.int32))

    deltas = {}
    arm_z_lo = target.z_shoulder - 0.44 * h
    arm_z_hi = target.z_shoulder + 0.08 * h
    arm_z_band = (verts[:, 2] >= arm_z_lo) & (verts[:, 2] <= arm_z_hi)
    for side, sign, tgt_ang, given_src, tgt_ay in (
        ("l", 1.0, target.arm_angle_l, src_angle_l, getattr(target, "arm_y_l", target.center_y)),
        ("r", -1.0, target.arm_angle_r, src_angle_r, getattr(target, "arm_y_r", target.center_y)),
    ):
        lat = (verts[:, 0] - target.center_x) * sign
        # Require detached sleeve candidates to overlap the shoulder-to-wrist height band
        # so detached boots, knee pads, and hip pouches are never rotated as sleeves.
        detached = [
            c for c in comps
            if len(c) >= 4
            and float(np.median(lat[c])) > seam_x * 0.80
            and float(lat[c].min()) > seam_x * 0.25
            and float(np.median(verts[c, 2])) >= arm_z_lo
            and float(verts[c, 2].max()) >= target.z_shoulder - 0.16 * h
            and float(verts[c, 2].min()) <= arm_z_hi
        ]
        if detached:
            det_idx = np.concatenate(detached)
            arm_pts_idx = det_idx
        else:
            arm_pts_idx = np.flatnonzero(cloth_mask & arm_z_band & (lat > seam_x * 1.15))
        if len(arm_pts_idx) < 4:
            deltas[side] = 0.0
            continue

        piv_x, piv_z = target.center_x + sign * seam_x, target.z_shoulder
        if given_src is not None:
            g_ang = float(given_src)
        else:
            dx = np.maximum(lat[arm_pts_idx] - seam_x, 0.0)
            dz = piv_z - verts[arm_pts_idx, 2]
            # Use distal sleeve centroid (unbiased by cross-section radius variance, unlike OLS dot(dx,dz)/dot(dx,dx)).
            r_arm = np.hypot(dx, np.maximum(dz, 0.0))
            if float(np.percentile(r_arm, 90)) < 0.055 * h:
                deltas[side] = 0.0
                continue
            dist_m = r_arm >= float(np.percentile(r_arm, 45))
            mx = float(np.mean(dx[dist_m])) if np.any(dist_m) else float(np.mean(dx))
            mz = float(np.mean(dz[dist_m])) if np.any(dist_m) else float(np.mean(dz))
            g_ang = max(-0.45, min(1.35, float(math.atan2(mz, max(mx, 1e-5)))))

        delta = max(-1.15, min(1.15, tgt_ang - g_ang))
        deltas[side] = round(math.degrees(delta), 2)
        dy_arm = float(tgt_ay) - float(np.median(verts[arm_pts_idx, 1]))
        dy_arm = max(-0.08 * h, min(0.08 * h, dy_arm))

        if detached:
            # Pivot detached sleeve around its upper-medial shoulder anchor and center on target arm Y
            det_lat = lat[det_idx]
            med_mask = (det_lat <= float(np.percentile(det_lat, 30)) + 1e-4) & (
                verts[det_idx, 2] >= float(np.percentile(verts[det_idx, 2], 65)) - 1e-4
            )
            mp = verts[det_idx[med_mask]] if np.any(med_mask) else verts[det_idx]
            sp_x, sp_y, sp_z = float(mp[:, 0].mean()), float(mp[:, 1].mean()), float(mp[:, 2].mean())
            if abs(delta) >= 0.015:
                rx, rz = verts[det_idx, 0] - sp_x, verts[det_idx, 2] - sp_z
                c, s = math.cos(delta), math.sin(delta)
                verts[det_idx, 0] = sp_x + c * rx + sign * s * rz
                verts[det_idx, 2] = sp_z - sign * s * rx + c * rz
            verts[det_idx, 1] += max(-0.08 * h, min(0.08 * h, float(tgt_ay) - sp_y))
            continue

        if abs(delta) < 0.015 and abs(dy_arm) < 0.004 * h:
            continue

        ca, sa = math.cos(g_ang), math.sin(g_ang)
        along = (lat - seam_x) * ca + (piv_z - verts[:, 2]) * sa
        perp = np.abs(-(lat - seam_x) * sa + (piv_z - verts[:, 2]) * ca)
        sleeve_core = cloth_mask & (lat > seam_x * 1.20) & (along > -0.02 * h) & (perp < 0.13 * h)
        torso_core = cloth_mask & (
            (lat <= seam_x * 0.72)
            | ((lat <= seam_x * 1.12) & (verts[:, 2] > piv_z + 0.025 * h))
            | ((lat <= seam_x * 1.08) & (verts[:, 2] < piv_z - 0.11 * h))
            | (verts[:, 2] < target.z_waist - 0.06 * h)
        )
        t_w = np.clip((lat - seam_x * 0.72) / max(0.50 * seam_x, 1e-4), 0.0, 1.0)
        t_w[torso_core] = 0.0
        t_w[sleeve_core] = 1.0
        free_m = cloth_mask & (~torso_core) & (~sleeve_core)
        if len(c_edges) and np.any(free_m):
            i0, i1 = c_edges[:, 0], c_edges[:, 1]
            deg = np.zeros(n, dtype=np.float64)
            np.add.at(deg, i0, 1.0)
            np.add.at(deg, i1, 1.0)
            fm = free_m & (deg > 0.0)
            n_free = int(np.count_nonzero(fm))
            blend_iters = min(36, max(12, int(math.sqrt(max(n_free, 1)) * 1.6)))
            for _ in range(blend_iters):
                acc = np.zeros(n, dtype=np.float64)
                np.add.at(acc, i0, t_w[i1])
                np.add.at(acc, i1, t_w[i0])
                t_w[fm] = acc[fm] / deg[fm]
        active_m = cloth_mask & (t_w > 1e-4)
        sw = t_w[active_m] * t_w[active_m] * (3.0 - 2.0 * t_w[active_m])
        if abs(delta) >= 0.015:
            theta = sw * delta
            rx, rz = verts[active_m, 0] - piv_x, verts[active_m, 2] - piv_z
            c, s = np.cos(theta), np.sin(theta)
            verts[active_m, 0] = piv_x + c * rx + sign * s * rz
            verts[active_m, 2] = piv_z - sign * s * rx + c * rz
        # Center sleeve tube onto target arm Y-axis so bust-shifted torso center_y never crosses the arm axis
        if abs(dy_arm) >= 0.004 * h:
            verts[active_m, 1] += sw * dy_arm

        # 2-Segment Elbow Alignment: smoothly bend forearm sleeve from elbow pivot to match bent forearms.
        el_map = getattr(target, "elbow_info", None) or {}
        if side in el_map:
            el_x, el_y, el_z, fa_ang, wrist_y = el_map[side]
            el_delta = max(-0.75, min(0.75, float(fa_ang) - float(tgt_ang)))
            if abs(el_delta) >= 0.04:
                cu, su = math.cos(tgt_ang), math.sin(tgt_ang)
                el_along = (verts[active_m, 0] - el_x) * sign * cu + (el_z - verts[active_m, 2]) * su
                ew_raw = np.clip((el_along + 0.025 * h) / max(0.070 * h, 1e-4), 0.0, 1.0)
                ew = sw * ew_raw * ew_raw * (3.0 - 2.0 * ew_raw)
                eth = ew * el_delta
                erx, erz = verts[active_m, 0] - el_x, verts[active_m, 2] - el_z
                ec, es = np.cos(eth), np.sin(eth)
                verts[active_m, 0] = el_x + ec * erx + sign * es * erz
                verts[active_m, 2] = el_z - sign * es * erx + ec * erz
                fa_dy = max(-0.06 * h, min(0.06 * h, (0.35 * el_y + 0.65 * wrist_y) - float(tgt_ay)))
                verts[active_m, 1] += ew * fa_dy

        trans_m = cloth_mask & (t_w > 0.03) & (t_w < 0.97)
        if len(c_edges) and np.any(trans_m):
            i0, i1 = c_edges[:, 0], c_edges[:, 1]
            deg = np.zeros(n, dtype=np.float64)
            np.add.at(deg, i0, 1.0)
            np.add.at(deg, i1, 1.0)
            tm = trans_m & (deg > 0.0)
            for _ in range(4):
                acc = np.zeros_like(verts)
                np.add.at(acc, i0, verts[i1])
                np.add.at(acc, i1, verts[i0])
                verts[tm] = 0.68 * verts[tm] + 0.32 * (acc[tm] / deg[tm, None])
    return deltas


def _interp_extrap(vals, xp, fp):
    """Piecewise linear interpolation with linear endpoint extrapolation (prevents hood/sole clamping)."""
    import numpy as np

    x = np.asarray(vals, dtype=np.float64)
    out = np.interp(x, xp, fp)
    if len(xp) >= 2:
        lo_m = x < xp[0]
        if np.any(lo_m):
            slope_lo = (fp[1] - fp[0]) / max(xp[1] - xp[0], 1e-6)
            slope_lo = max(0.35, min(2.5, float(slope_lo)))
            out[lo_m] = fp[0] + (x[lo_m] - xp[0]) * slope_lo
        hi_m = x > xp[-1]
        if np.any(hi_m):
            slope_hi = (fp[-1] - fp[-2]) / max(xp[-1] - xp[-2], 1e-6)
            slope_hi = max(0.35, min(2.5, float(slope_hi)))
            out[hi_m] = fp[-1] + (x[hi_m] - xp[-1]) * slope_hi
    return out


def align_garment_profile_free(
    garment_verts,
    garment_edges,
    garment_tris,
    target_frame,
    source_frame=None,
    *,
    align_mode="AUTO",
    match_rest_pose=True,
    preserve_rigid_islands=True,
):
    """Align ``garment_verts`` onto ``target_frame`` without conversion profiles.

    Returns ``(aligned_verts, align_info, cloth_mask, rigid_islands, rigid_bindings)``.
    """
    import numpy as np

    raw_verts = np.asarray(garment_verts, dtype=np.float64).copy()
    tgt_orient = getattr(target_frame, "orient", None)
    src_orient = getattr(source_frame, "orient", None) if source_frame is not None else None
    if src_orient is not None and align_mode != "NONE":
        verts = src_orient.to_canonical(raw_verts)
    elif tgt_orient is not None and not tgt_orient.is_canonical:
        verts = tgt_orient.to_canonical(raw_verts)
    else:
        verts = raw_verts
    cloth_mask, rigid_islands = (
        detect_rigid_islands(verts, garment_edges)
        if preserve_rigid_islands
        else (np.ones(len(verts), dtype=bool), [])
    )
    rigid_bindings = bind_rigid_islands(verts, garment_tris, cloth_mask, rigid_islands)

    if align_mode == "NONE" or len(verts) == 0:
        if tgt_orient is not None and not tgt_orient.is_canonical:
            verts = raw_verts
            rigid_bindings = bind_rigid_islands(verts, garment_tris, cloth_mask, rigid_islands)
        return verts, {"align_mode": align_mode, "region": "NONE", "sleeve_delta_deg": {}}, cloth_mask, rigid_islands, rigid_bindings

    c_idx = np.flatnonzero(cloth_mask)
    cloth = verts[c_idx]
    info = {
        "align_mode": align_mode,
        "used_source_body": source_frame is not None,
        "yaw_deg": float(getattr(tgt_orient, "yaw_deg", 0.0)) if tgt_orient is not None else 0.0,
    }

    cloth_edges_local = None
    if len(garment_edges):
        e_all = np.asarray(garment_edges, dtype=np.int32).reshape(-1, 2)
        in_c = cloth_mask[e_all[:, 0]] & cloth_mask[e_all[:, 1]]
        remap = np.full(len(verts), -1, dtype=np.int32)
        remap[c_idx] = np.arange(len(c_idx), dtype=np.int32)
        cloth_edges_local = remap[e_all[in_c]]

    ginfo = _classify_garment_region(cloth, cloth_edges_local)
    if source_frame is not None:
        src_lm = np.array([
            source_frame.z_min, source_frame.z_crotch, source_frame.z_hip,
            source_frame.z_waist, source_frame.z_chest, source_frame.z_shoulder,
            source_frame.z_neck, source_frame.z_max,
        ], dtype=np.float64)
        tgt_lm = np.array([
            target_frame.z_min, target_frame.z_crotch, target_frame.z_hip,
            target_frame.z_waist, target_frame.z_chest, target_frame.z_shoulder,
            target_frame.z_neck, target_frame.z_max,
        ], dtype=np.float64)
        src_lm = np.maximum.accumulate(src_lm + np.arange(len(src_lm)) * 1e-6)
        tgt_lm = np.maximum.accumulate(tgt_lm + np.arange(len(tgt_lm)) * 1e-6)
        new_z = _interp_extrap(cloth[:, 2], src_lm, tgt_lm)

        scx, scy, srx, sry = source_frame.sample_slice(cloth[:, 2])
        tcx, tcy, trx, try_ = target_frame.sample_slice(new_z)
        # If the user already dragged the garment onto target_body before passing source_body, avoid double-offsetting XY.
        g_med_x = float(np.median(cloth[:, 0]))
        g_med_y = float(np.median(cloth[:, 1]))
        off_src = math.hypot(g_med_x - source_frame.center_x, g_med_y - source_frame.center_y)
        off_tgt = math.hypot(g_med_x - target_frame.center_x, g_med_y - target_frame.center_y)
        shift_x = (g_med_x - source_frame.center_x) if (off_src > max(0.30 * source_frame.height, 0.35) and off_tgt < off_src) else 0.0
        shift_y = (g_med_y - source_frame.center_y) if (off_src > max(0.30 * source_frame.height, 0.35) and off_tgt < off_src) else 0.0
        dx, dy = (cloth[:, 0] - shift_x) - scx, (cloth[:, 1] - shift_y) - scy
        sx = np.clip(trx / np.maximum(srx, 1e-4), 0.45, 2.25)
        sy = np.clip(try_ / np.maximum(sry, 1e-4), 0.45, 2.25)
        h_scale = float(np.clip(target_frame.height / max(source_frame.height, 1e-4), 0.55, 1.85))
        sh_scale = float(np.clip(target_frame.shoulder_half_x / max(source_frame.shoulder_half_x, 1e-4), 0.65, 1.65))
        ease_scale = 0.5 * (h_scale + sh_scale)
        arm_r_scale = float(np.clip(0.55 * h_scale + 0.45 * min(sh_scale, h_scale * 1.25), 0.65, 1.45))
        info["detected_region"] = ginfo["region"]
        # Map sleeves relative to the shoulder pivot along the source arm axis: axial length tracks
        # height ratio while sleeve radius tracks arm_r_scale (zero torso-width inflation!).
        if ginfo["region"] in ("SLEEVED_UPPER", "SLEEVED_DRESS"):
            arm_lat = np.abs((cloth[:, 0] - shift_x) - source_frame.center_x)
            # Guard curvy hip hems (where hip srx > shoulder_half_x!) so lower jacket hems never map as sleeves!
            arm_thr = np.maximum(source_frame.shoulder_half_x * 1.04, srx * 1.20)
            arm_w = np.clip((arm_lat - arm_thr) / max(0.22 * source_frame.shoulder_half_x, 1e-4), 0.0, 1.0)
            arm_w = arm_w * arm_w * (3.0 - 2.0 * arm_w)
            arm_z_ok = (cloth[:, 2] >= source_frame.z_crotch - 0.06 * source_frame.height) & (cloth[:, 2] <= source_frame.z_shoulder + 0.08 * source_frame.height)
            arm_w = np.where(arm_z_ok, arm_w, 0.0)
        else:
            arm_w = np.zeros(len(cloth), dtype=np.float64)
        # Additive ease preservation on trunk: body-interior tracks (sx, sy); free flare tracks ease_scale.
        rho = np.sqrt((dx / np.maximum(srx, 1e-4)) ** 2 + (dy / np.maximum(sry, 1e-4)) ** 2)
        in_frac = np.where(rho > 1.0, 1.0 / np.maximum(rho, 1e-6), 1.0)
        ex_frac = 1.0 - in_frac
        trunk_x = tcx + dx * (in_frac * sx + ex_frac * ease_scale)
        trunk_y = tcy + dy * (in_frac * sy + ex_frac * ease_scale)

        is_left = (cloth[:, 0] - shift_x) >= source_frame.center_x
        sgn = np.where(is_left, 1.0, -1.0)
        src_ay = np.where(is_left, getattr(source_frame, "arm_y_l", source_frame.center_y), getattr(source_frame, "arm_y_r", source_frame.center_y))
        tgt_ay = np.where(is_left, getattr(target_frame, "arm_y_l", target_frame.center_y), getattr(target_frame, "arm_y_r", target_frame.center_y))
        src_ang = np.where(is_left, source_frame.arm_angle_l, source_frame.arm_angle_r)
        ca_s, sa_s = np.cos(src_ang), np.sin(src_ang)
        ux = (cloth[:, 0] - shift_x) - (source_frame.center_x + sgn * source_frame.shoulder_half_x)
        uy = (cloth[:, 1] - shift_y) - src_ay
        uz = cloth[:, 2] - source_frame.z_shoulder
        along_s = ux * sgn * ca_s - uz * sa_s
        perp_s = ux * sgn * sa_s + uz * ca_s
        sleeve_x = (target_frame.center_x + sgn * target_frame.shoulder_half_x) + sgn * (along_s * h_scale * ca_s + perp_s * arm_r_scale * sa_s)
        sleeve_y = tgt_ay + uy * arm_r_scale
        sleeve_z = target_frame.z_shoulder + (-along_s * h_scale * sa_s + perp_s * arm_r_scale * ca_s)

        verts[c_idx, 0] = trunk_x * (1.0 - arm_w) + sleeve_x * arm_w
        verts[c_idx, 1] = trunk_y * (1.0 - arm_w) + sleeve_y * arm_w
        verts[c_idx, 2] = new_z * (1.0 - arm_w) + sleeve_z * arm_w
        new_z = verts[c_idx, 2]
        info["region"] = "SOURCE_MAPPED"
        # For SOURCE_MAPPED skirts, interpolate smoothly between waist and hip scale (never inflate hips by waist ratio!).
        if ginfo["region"] == "SKIRT":
            scx_wh, scy_wh, swx, swy = source_frame.sample_slice([source_frame.z_waist, source_frame.z_hip])
            tcx_wh, tcy_wh, twx, twy = target_frame.sample_slice([target_frame.z_waist, target_frame.z_hip])
            sx_w = float(np.clip(twx[0] / max(swx[0], 1e-4), 0.55, 1.95))
            sy_w = float(np.clip(twy[0] / max(swy[0], 1e-4), 0.55, 1.95))
            sx_h = float(np.clip(twx[1] / max(swx[1], 1e-4), 0.55, 1.95))
            sy_h = float(np.clip(twy[1] / max(swy[1], 1e-4), 0.55, 1.95))
            t_wh = np.clip((source_frame.z_waist - cloth[:, 2]) / max(source_frame.z_waist - source_frame.z_hip, 1e-4), 0.0, 1.0)
            s_cx_sm = scx_wh[0] * (1.0 - t_wh) + scx_wh[1] * t_wh
            s_cy_sm = scy_wh[0] * (1.0 - t_wh) + scy_wh[1] * t_wh
            t_cx_sm = tcx_wh[0] * (1.0 - t_wh) + tcx_wh[1] * t_wh
            t_cy_sm = tcy_wh[0] * (1.0 - t_wh) + tcy_wh[1] * t_wh
            verts[c_idx, 0] = t_cx_sm + ((cloth[:, 0] - shift_x) - s_cx_sm) * (sx_w * (1.0 - t_wh) + sx_h * t_wh)
            verts[c_idx, 1] = t_cy_sm + ((cloth[:, 1] - shift_y) - s_cy_sm) * (sy_w * (1.0 - t_wh) + sy_h * t_wh)
        has_upper = float(new_z.max()) > target_frame.z_chest
        # Shoulder-pivot sleeve mapping preserves exact source arm axis angle (zero shear).
        sleeve_deltas = (
            _match_sleeves_to_target(
                verts, cloth_mask, target_frame,
                src_angle_l=source_frame.arm_angle_l, src_angle_r=source_frame.arm_angle_r,
                garment_edges=garment_edges,
            ) if (match_rest_pose and has_upper) else {}
        )
    else:
        region = ginfo["region"]
        info["region"] = region
        gz_min, gh, gcx, gcy = ginfo["gz_min"], ginfo["gh"], ginfo["gcx"], ginfo["gcy"]

        _, _, twrx, twry = target_frame.sample_slice([target_frame.z_waist])
        _, _, tcrx, tcry = target_frame.sample_slice([target_frame.z_chest])
        tgt_waist_rx, tgt_waist_ry = float(twrx[0]), float(twry[0])
        # Cap chest half-width against shoulder/waist envelope so hanging A-pose arms on unrigged bodies never inflate tops.
        tgt_chest_cap = max(tgt_waist_rx * 1.38, target_frame.shoulder_half_x * 0.78)
        tgt_chest_rx = min(float(tcrx[0]), tgt_chest_cap)
        tgt_chest_ry = float(tcry[0])
        tgt_mid_rx = 0.5 * (tgt_waist_rx + tgt_chest_rx)
        torso_h = max(target_frame.z_shoulder - target_frame.z_waist, 0.12 * target_frame.height)
        leg_h = max(target_frame.z_waist - target_frame.z_min, 0.25 * target_frame.height)
        z_norm = (cloth[:, 2] - gz_min) / gh
        g_top_ry = float(ginfo.get("top_ry", ginfo["trunk_ry"]))
        gcx_z, gcy_z, grx_z, gry_z = _sample_garment_profile(cloth, ginfo, cloth[:, 2])

        if region == "SKIRT":
            tz_hi = target_frame.z_waist + 0.02 * target_frame.height
            w_scale = max(0.45, min(2.1, (tgt_waist_rx * 1.04) / ginfo["top_rx"]))
            tz_lo = max(target_frame.z_min + 0.04 * target_frame.height, tz_hi - min(gh * w_scale, 0.85 * leg_h))
            new_z = tz_lo + z_norm * (tz_hi - tz_lo)
            tcx_wh, tcy_wh, twx_wh, twy_wh = target_frame.sample_slice([target_frame.z_waist, target_frame.z_hip])
            z_hip_g = gz_min + gh * float(np.clip((target_frame.z_hip - tz_lo) / max(tz_hi - tz_lo, 1e-4), 0.15, 0.85))
            gcx_wh, gcy_wh, gwx_wh, gwy_wh = _sample_garment_profile(cloth, ginfo, np.array([gz_min + 0.94 * gh, z_hip_g]))
            sx_w = float(np.clip((twx_wh[0] * 1.04) / max(gwx_wh[0], 1e-4), 0.45, 2.2))
            sy_w = float(np.clip((twy_wh[0] * 1.04) / max(gwy_wh[0], 1e-4), 0.45, 2.2))
            sx_h = max(sx_w, float(np.clip((twx_wh[1] * 1.04) / max(gwx_wh[1], 1e-4), 0.45, 2.2)))
            sy_h = max(sy_w, float(np.clip((twy_wh[1] * 1.04) / max(gwy_wh[1], 1e-4), 0.45, 2.2)))
            t_wh = np.clip((target_frame.z_waist - new_z) / max(target_frame.z_waist - target_frame.z_hip, 1e-4), 0.0, 1.0)
            tcx_sm = tcx_wh[0] * (1.0 - t_wh) + tcx_wh[1] * t_wh
            tcy_sm = tcy_wh[0] * (1.0 - t_wh) + tcy_wh[1] * t_wh
            gcx_sm = gcx_wh[0] * (1.0 - t_wh) + gcx_wh[1] * t_wh
            gcy_sm = gcy_wh[0] * (1.0 - t_wh) + gcy_wh[1] * t_wh
            out_x = tcx_sm + (cloth[:, 0] - gcx_sm) * (sx_w * (1.0 - t_wh) + sx_h * t_wh)
            out_y = tcy_sm + (cloth[:, 1] - gcy_sm) * (sy_w * (1.0 - t_wh) + sy_h * t_wh)
        elif region == "PANTS":
            tz_hi = target_frame.z_waist + 0.015 * target_frame.height
            sx = float(np.clip((tgt_waist_rx * 1.06) / ginfo["top_rx"], 0.45, 2.2))
            sy = float(np.clip((tgt_waist_ry * 1.06) / max(g_top_ry, 1e-4), 0.45, 2.2))
            span_leg = min(gh * sx, 0.96 * leg_h)
            tz_lo = max(target_frame.z_min + 0.02 * target_frame.height, tz_hi - max(span_leg, 0.22 * leg_h))
            new_z = tz_lo + z_norm * (tz_hi - tz_lo)
            tcx, tcy, _trx, _try = target_frame.sample_slice(new_z)
            out_x, out_y = tcx + (cloth[:, 0] - gcx_z) * sx, tcy + (cloth[:, 1] - gcy_z) * sy
        elif region in ("DRESS", "SLEEVED_DRESS"):
            tz_hi = 0.45 * target_frame.z_shoulder + 0.55 * target_frame.z_neck
            w_scale = max(0.45, min(2.1, (tgt_mid_rx * 1.05) / ginfo["trunk_rx"]))
            tz_lo = max(target_frame.z_min + 0.04 * target_frame.height, tz_hi - min(gh * w_scale, 0.80 * target_frame.height))
            new_z = tz_lo + z_norm * (tz_hi - tz_lo)
            tcx, tcy, _trx, _try = target_frame.sample_slice(new_z)
            sx = float(np.clip((tgt_mid_rx * 1.05) / ginfo["trunk_rx"], 0.45, 2.2))
            sy = float(np.clip((tgt_chest_ry * 1.05) / max(ginfo["trunk_ry"], 1e-4), 0.45, 2.2))
            out_x, out_y = tcx + (cloth[:, 0] - gcx_z) * sx, tcy + (cloth[:, 1] - gcy_z) * sy
        else:
            if ginfo["top_neck_rx"] < 0.88 * ginfo["trunk_rx"]:
                # Standing collars sit cleanly around the neck base (never shoved down into upper chest!).
                tz_hi = min(target_frame.z_neck + 0.014 * target_frame.height, target_frame.z_max - 0.08 * target_frame.height)
            else:
                tz_hi = 0.25 * target_frame.z_shoulder + 0.75 * target_frame.z_neck
            g_med_rx = float(np.median(grx_z))
            w_scale = max(0.55, min(1.95, (tgt_mid_rx * 1.04) / max(g_med_rx, 1e-4)))
            pad_c = 0.14 if region == "SLEEVED_UPPER" else 0.06
            span_z = max(torso_h * (1.05 if region == "SLEEVED_UPPER" else 0.90),
                         min(gh * w_scale, target_frame.z_shoulder - target_frame.z_crotch + pad_c * target_frame.height))
            tz_lo = max(target_frame.z_min + 0.05 * target_frame.height, tz_hi - span_z)
            new_z = tz_lo + z_norm * (tz_hi - tz_lo)
            tcx, tcy, trx, try_ = target_frame.sample_slice(new_z)
            trx = np.minimum(trx, max(tgt_waist_rx * 1.45, target_frame.shoulder_half_x * 0.96))
            # Per-slice ratio against garment's OWN cross-section avoids doubling pre-existing bust/chest curves!
            sx = np.clip((trx * 1.04) / np.maximum(grx_z, 1e-4), 0.50, 2.0)
            sy = np.clip((try_ * 1.04) / np.maximum(gry_z, 1e-4), 0.50, 2.0)
            out_x = tcx + (cloth[:, 0] - gcx_z) * sx
            out_y = tcy + (cloth[:, 1] - gcy_z) * sy
            if region == "SLEEVED_UPPER":
                # Map sleeves smoothly relative to shoulder pivot (keep vertical scale continuous with trunk!).
                up_m = z_norm >= 0.65
                g_sh_x = float(np.clip(
                    np.percentile(grx_z[up_m], 85) if np.any(up_m) else ginfo["trunk_rx"],
                    ginfo["trunk_rx"] * 0.95, ginfo["trunk_rx"] * 1.32,
                ))
                arm_s = float(np.clip((target_frame.shoulder_half_x * 1.03) / max(g_sh_x, 1e-4), 0.55, 1.50))
                lat = np.abs(cloth[:, 0] - gcx)
                arm_thr_u = np.maximum(g_sh_x * 1.02, grx_z * 1.15)
                lat_w = np.clip((lat - arm_thr_u) / max(0.30 * g_sh_x, 1e-4), 0.0, 1.0)
                lat_w = lat_w * lat_w * (3.0 - 2.0 * lat_w)
                is_l = cloth[:, 0] >= gcx
                sgn = np.where(is_l, 1.0, -1.0)
                tgt_ay = np.where(is_l, getattr(target_frame, "arm_y_l", target_frame.center_y), getattr(target_frame, "arm_y_r", target_frame.center_y))
                arm_m = lat > g_sh_x * 1.10
                g_ay_l = float(np.median(cloth[arm_m & is_l, 1])) if np.any(arm_m & is_l) else gcy
                g_ay_r = float(np.median(cloth[arm_m & (~is_l), 1])) if np.any(arm_m & (~is_l)) else gcy
                g_ay = np.where(is_l, g_ay_l, g_ay_r)
                sl_x = (target_frame.center_x + sgn * target_frame.shoulder_half_x) + (cloth[:, 0] - (gcx + sgn * g_sh_x)) * arm_s
                sl_y = tgt_ay + (cloth[:, 1] - g_ay) * arm_s
                out_x = out_x * (1.0 - lat_w) + sl_x * lat_w
                out_y = out_y * (1.0 - lat_w) + sl_y * lat_w

        verts[c_idx, 0], verts[c_idx, 1], verts[c_idx, 2] = out_x, out_y, new_z
        sleeve_deltas = (
            _match_sleeves_to_target(verts, cloth_mask, target_frame, garment_edges=garment_edges)
            if (match_rest_pose and region in ("SLEEVED_UPPER", "SLEEVED_DRESS", "TORSO_TOP", "DRESS"))
            else {}
        )

    if match_rest_pose and len(garment_tris) and cloth_edges_local is not None:
        tris = np.asarray(garment_tris, dtype=np.int32).reshape(-1, 3)
        cloth_tris = remap[tris[np.all(cloth_mask[tris], axis=1)]]
        mapped = verts[c_idx]
        fit_open_sleeves(cloth, cloth_edges_local, cloth_tris, ginfo, source_frame, target_frame, mapped)
        verts[c_idx] = mapped
    info["sleeve_delta_deg"] = sleeve_deltas
    info["rigid_islands"] = len(rigid_islands)
    if rigid_bindings:
        apply_rigid_islands(verts, rigid_bindings)
    if tgt_orient is not None and not tgt_orient.is_canonical:
        verts = tgt_orient.from_canonical(verts)
        if rigid_islands:
            rigid_bindings = bind_rigid_islands(verts, garment_tris, cloth_mask, rigid_islands)
    return verts, info, cloth_mask, rigid_islands, rigid_bindings
