# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Profile-free coarse garment alignment, A-pose/T-pose sleeve matching, and rigid trim island preservation.

Re-exports ``BodyFrame``, ``infer_bone_roles``, and ``infer_body_frame`` from ``cloth_refit_frame`` and
rigid-island / garment-region helpers from ``cloth_refit_rigid``. Lazy-imports ``numpy``.
"""

from collections import deque
import math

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
    arm_z_band = (verts[:, 2] >= target.z_shoulder - 0.44 * h) & (verts[:, 2] <= target.z_shoulder + 0.08 * h)
    for side, sign, tgt_ang, given_src, tgt_ay in (
        ("l", 1.0, target.arm_angle_l, src_angle_l, getattr(target, "arm_y_l", target.center_y)),
        ("r", -1.0, target.arm_angle_r, src_angle_r, getattr(target, "arm_y_r", target.center_y)),
    ):
        lat = (verts[:, 0] - target.center_x) * sign
        detached = [
            c for c in comps
            if len(c) >= 4 and float(np.median(lat[c])) > seam_x * 0.80 and float(lat[c].min()) > seam_x * 0.25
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
            g_ang = max(-0.45, min(1.35, float(math.atan2(float(np.dot(dx, dz)), max(float(np.dot(dx, dx)), 1e-6)))))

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
        sleeve_core = cloth_mask & (lat > seam_x * 1.08) & (along > -0.02 * h) & (perp < 0.13 * h)
        torso_core = cloth_mask & (
            (lat <= seam_x * 0.80)
            | ((lat <= seam_x * 1.08) & (verts[:, 2] < piv_z - 0.11 * h))
            | (verts[:, 2] < target.z_waist - 0.06 * h)
        )
        t_w = np.clip((lat - seam_x * 0.80) / max(0.32 * seam_x, 1e-4), 0.0, 1.0)
        t_w[torso_core] = 0.0
        t_w[sleeve_core] = 1.0
        free_m = cloth_mask & (~torso_core) & (~sleeve_core)
        if len(c_edges) and np.any(free_m):
            i0, i1 = c_edges[:, 0], c_edges[:, 1]
            deg = np.zeros(n, dtype=np.float64)
            np.add.at(deg, i0, 1.0)
            np.add.at(deg, i1, 1.0)
            fm = free_m & (deg > 0.0)
            for _ in range(8):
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

        trans_m = cloth_mask & (t_w > 0.04) & (t_w < 0.96)
        if len(c_edges) and np.any(trans_m):
            i0, i1 = c_edges[:, 0], c_edges[:, 1]
            deg = np.zeros(n, dtype=np.float64)
            np.add.at(deg, i0, 1.0)
            np.add.at(deg, i1, 1.0)
            tm = trans_m & (deg > 0.0)
            for _ in range(2):
                acc = np.zeros_like(verts)
                np.add.at(acc, i0, verts[i1])
                np.add.at(acc, i1, verts[i0])
                verts[tm] = 0.78 * verts[tm] + 0.22 * (acc[tm] / deg[tm, None])
    return deltas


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

    verts = np.asarray(garment_verts, dtype=np.float64).copy()
    cloth_mask, rigid_islands = (
        detect_rigid_islands(verts, garment_edges)
        if preserve_rigid_islands
        else (np.ones(len(verts), dtype=bool), [])
    )
    rigid_bindings = bind_rigid_islands(verts, garment_tris, cloth_mask, rigid_islands)

    if align_mode == "NONE" or len(verts) == 0:
        return verts, {"align_mode": align_mode, "region": "NONE", "sleeve_delta_deg": {}}, cloth_mask, rigid_islands, rigid_bindings

    c_idx = np.flatnonzero(cloth_mask)
    cloth = verts[c_idx]
    info = {"align_mode": align_mode, "used_source_body": source_frame is not None}

    cloth_edges_local = None
    if len(garment_edges):
        e_all = np.asarray(garment_edges, dtype=np.int32).reshape(-1, 2)
        in_c = cloth_mask[e_all[:, 0]] & cloth_mask[e_all[:, 1]]
        remap = np.full(len(verts), -1, dtype=np.int32)
        remap[c_idx] = np.arange(len(c_idx), dtype=np.int32)
        cloth_edges_local = remap[e_all[in_c]]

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
        new_z = np.interp(cloth[:, 2], src_lm, tgt_lm)

        scx, scy, srx, sry = source_frame.sample_slice(cloth[:, 2])
        tcx, tcy, trx, try_ = target_frame.sample_slice(new_z)
        dx, dy = cloth[:, 0] - scx, cloth[:, 1] - scy
        sx = np.clip(trx / np.maximum(srx, 1e-4), 0.45, 2.25)
        sy = np.clip(try_ / np.maximum(sry, 1e-4), 0.45, 2.25)
        h_scale = float(np.clip(target_frame.height / max(source_frame.height, 1e-4), 0.55, 1.85))
        sh_scale = float(np.clip(target_frame.shoulder_half_x / max(source_frame.shoulder_half_x, 1e-4), 0.65, 1.65))
        ease_scale = 0.5 * (h_scale + sh_scale)
        # Additive ease preservation: body-interior tracks (sx, sy); free flare/sleeves scale proportionally
        rho = np.sqrt((dx / np.maximum(srx, 1e-4)) ** 2 + (dy / np.maximum(sry, 1e-4)) ** 2)
        in_frac = np.where(rho > 1.0, 1.0 / np.maximum(rho, 1e-6), 1.0)
        ex_frac = 1.0 - in_frac
        verts[c_idx, 0] = tcx + dx * (in_frac * sx + ex_frac * ease_scale)
        verts[c_idx, 1] = tcy + dy * (in_frac * sy + ex_frac * ease_scale)
        verts[c_idx, 2] = new_z
        info["region"] = "SOURCE_MAPPED"
        ginfo_src = _classify_garment_region(cloth, cloth_edges_local)
        info["detected_region"] = ginfo_src["region"]
        # For SOURCE_MAPPED skirts, scale smoothly by waist/hip envelope instead of bumpy per-slice hip ratios
        if ginfo_src["region"] == "SKIRT":
            _, _, swx, swy = source_frame.sample_slice([source_frame.z_waist, source_frame.z_hip])
            _, _, twx, twy = target_frame.sample_slice([target_frame.z_waist, target_frame.z_hip])
            sk_sx = float(np.clip(max(twx[0] / max(swx[0], 1e-4), twx[1] / max(swx[1], 1e-4)), 0.55, 1.95))
            sk_sy = float(np.clip(max(twy[0] / max(swy[0], 1e-4), twy[1] / max(swy[1], 1e-4)), 0.55, 1.95))
            verts[c_idx, 0] = tcx + dx * sk_sx
            verts[c_idx, 1] = tcy + dy * sk_sy
        has_upper = float(new_z.max()) > target_frame.z_chest
        sleeve_deltas = (
            _match_sleeves_to_target(
                verts, cloth_mask, target_frame,
                src_angle_l=source_frame.arm_angle_l, src_angle_r=source_frame.arm_angle_r,
                garment_edges=garment_edges,
            ) if (match_rest_pose and has_upper) else {}
        )
    else:
        ginfo = _classify_garment_region(cloth, cloth_edges_local)
        region = ginfo["region"]
        info["region"] = region
        gz_min, gh, gcx, gcy = ginfo["gz_min"], ginfo["gh"], ginfo["gcx"], ginfo["gcy"]

        _, _, twrx, twry = target_frame.sample_slice([target_frame.z_waist])
        _, _, tcrx, _ = target_frame.sample_slice([target_frame.z_chest])
        tgt_waist_rx, tgt_waist_ry, tgt_chest_rx = float(twrx[0]), float(twry[0]), float(tcrx[0])
        torso_h = max(target_frame.z_shoulder - target_frame.z_waist, 0.12 * target_frame.height)
        leg_h = max(target_frame.z_waist - target_frame.z_min, 0.25 * target_frame.height)
        z_norm = (cloth[:, 2] - gz_min) / gh

        if region == "SKIRT":
            tz_hi = target_frame.z_waist + 0.02 * target_frame.height
            w_scale = max(0.45, min(2.1, (tgt_waist_rx * 1.06) / ginfo["top_rx"]))
            tz_lo = max(target_frame.z_min + 0.04 * target_frame.height, tz_hi - min(gh * w_scale, 0.85 * leg_h))
            new_z = tz_lo + z_norm * (tz_hi - tz_lo)
            tcx, tcy, _trx, _try = target_frame.sample_slice(new_z)
            top_band = cloth[cloth[:, 2] >= gz_min + 0.80 * gh]
            g_top_ry = max(float(np.percentile(np.abs(top_band[:, 1] - gcy), 90)), 1e-4) if len(top_band) >= 4 else ginfo["top_rx"] * 0.75
            sx = float(np.clip((tgt_waist_rx * 1.06) / ginfo["top_rx"], 0.45, 2.2))
            sy = float(np.clip((tgt_waist_ry * 1.06) / g_top_ry, 0.45, 2.2))
            out_x, out_y = tcx + (cloth[:, 0] - gcx) * sx, tcy + (cloth[:, 1] - gcy) * sy
        elif region == "PANTS":
            tz_hi = target_frame.z_waist + 0.015 * target_frame.height
            tz_lo = max(target_frame.z_min + 0.02 * target_frame.height, target_frame.z_min + 0.06 * leg_h)
            new_z = tz_lo + z_norm * (tz_hi - tz_lo)
            tcx, tcy, _trx, _try = target_frame.sample_slice(new_z)
            sx = float(np.clip((tgt_waist_rx * 1.08) / ginfo["top_rx"], 0.45, 2.2))
            out_x, out_y = tcx + (cloth[:, 0] - gcx) * sx, tcy + (cloth[:, 1] - gcy) * sx
        elif region == "DRESS":
            tz_hi = 0.45 * target_frame.z_shoulder + 0.55 * target_frame.z_neck
            w_scale = max(0.45, min(2.1, (tgt_chest_rx * 1.08) / ginfo["trunk_rx"]))
            tz_lo = max(target_frame.z_min + 0.05 * target_frame.height, tz_hi - min(gh * w_scale, 0.75 * target_frame.height))
            new_z = tz_lo + z_norm * (tz_hi - tz_lo)
            tcx, tcy, _trx, _try = target_frame.sample_slice(new_z)
            sx = float(np.clip((tgt_chest_rx * 1.10) / ginfo["trunk_rx"], 0.45, 2.2))
            out_x, out_y = tcx + (cloth[:, 0] - gcx) * sx, tcy + (cloth[:, 1] - gcy) * sx
        else:
            if ginfo["top_neck_rx"] < 0.72 * ginfo["trunk_rx"]:
                tz_hi = min(target_frame.z_neck + 0.012 * target_frame.height, 0.35 * target_frame.z_shoulder + 0.65 * target_frame.z_neck)
            else:
                tz_hi = target_frame.z_shoulder + 0.025 * target_frame.height
            g_rx_base, g_ry_base = ginfo["trunk_rx"], ginfo["trunk_ry"]
            w_scale = max(0.45, min(2.1, (tgt_chest_rx * (1.10 if region == "SLEEVED_UPPER" else 1.08)) / g_rx_base))
            pad_c = 0.14 if region == "SLEEVED_UPPER" else 0.06
            span_z = max(torso_h * (1.05 if region == "SLEEVED_UPPER" else 0.90),
                         min(gh * w_scale, target_frame.z_shoulder - target_frame.z_crotch + pad_c * target_frame.height))
            tz_lo = max(target_frame.z_min + 0.05 * target_frame.height, tz_hi - span_z)
            new_z = tz_lo + z_norm * (tz_hi - tz_lo)
            tcx, tcy, trx, try_ = target_frame.sample_slice(new_z)

            sx = np.clip((trx * 1.08) / g_rx_base, 0.45, 2.2)
            sy = np.clip((try_ * 1.10) / g_ry_base, 0.45, 2.2)
            if region == "SLEEVED_UPPER":
                sh_sx = float(np.clip((target_frame.shoulder_half_x * 1.06) / g_rx_base, 0.45, 2.2))
                lat_w = np.clip((np.abs(cloth[:, 0] - gcx) - g_rx_base * 0.95) / max(0.45 * g_rx_base, 1e-4), 0.0, 1.0)
                sx = sx * (1.0 - lat_w) + sh_sx * lat_w
                sy = sy * (1.0 - lat_w) + float(np.clip(w_scale, 0.55, 1.85)) * lat_w
            out_x, out_y = tcx + (cloth[:, 0] - gcx) * sx, tcy + (cloth[:, 1] - gcy) * sy

        verts[c_idx, 0], verts[c_idx, 1], verts[c_idx, 2] = out_x, out_y, new_z
        sleeve_deltas = (
            _match_sleeves_to_target(verts, cloth_mask, target_frame, garment_edges=garment_edges)
            if (match_rest_pose and region in ("SLEEVED_UPPER", "TORSO_TOP", "DRESS"))
            else {}
        )

    info["sleeve_delta_deg"] = sleeve_deltas
    info["rigid_islands"] = len(rigid_islands)
    if rigid_bindings:
        apply_rigid_islands(verts, rigid_bindings)
    return verts, info, cloth_mask, rigid_islands, rigid_bindings
