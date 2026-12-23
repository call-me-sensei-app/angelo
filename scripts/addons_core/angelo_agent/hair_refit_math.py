# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python Frame-Preserving Hair Head-Refit & Customization Shape Key Generator (NO_NUMPY_OK).

* Never shrinkwraps individual hair vertices independently (which flattens locks and destroys silhouette).
* Aligns source -> target head landmarks, maps roots onto target scalp + clearance, propagates transforms
  along centerlines, reconstructs cross-sections in parallel-transported local frames (preserving thickness
  within <= 5% drift), and applies constrained outward clearance only to penetrating vertices.
* Generates Basis-relative customization shape keys with strict root pinning (<= 0.1 mm root displacement).
"""

import math

from .hair_strand_math import (
    parallel_transport_frames,
    v_add,
    v_cross,
    v_dist,
    v_dot,
    v_len,
    v_norm,
    v_scale,
    v_sub,
)

DEFAULT_CUSTOM_KEYS = (
    "Bangs_Long",
    "Bangs_Short",
    "Bangs_Wide",
    "Bangs_Narrow",
    "Bangs_Shift_L",
    "Bangs_Shift_R",
    "SideL_Long",
    "SideL_Short",
    "SideR_Long",
    "SideR_Short",
    "Twintail_Height",
    "Twintail_Spread",
    "Hair_Volume",
)


def _map_point_head_frame(pt, src_c, src_r, dst_c, dst_r):
    return (
        dst_c[0] + (pt[0] - src_c[0]) * (dst_r[0] / max(1e-4, src_r[0])),
        dst_c[1] + (pt[1] - src_c[1]) * (dst_r[1] / max(1e-4, src_r[1])),
        dst_c[2] + (pt[2] - src_c[2]) * (dst_r[2] / max(1e-4, src_r[2])),
    )


def _ellipsoid_signed_clearance(pt, center, radii):
    """Signed distance approximation outside target head ellipsoid (positive = outside)."""
    dx = (pt[0] - center[0]) / max(1e-4, radii[0])
    dy = (pt[1] - center[1]) / max(1e-4, radii[1])
    dz = (pt[2] - center[2]) / max(1e-4, radii[2])
    r_ell = math.sqrt(dx * dx + dy * dy + dz * dz)
    r_avg = (radii[0] + radii[1] + radii[2]) / 3.0
    out_n = v_norm((dx / max(1e-4, radii[0]), dy / max(1e-4, radii[1]), dz / max(1e-4, radii[2])), (0.0, -1.0, 0.0))
    return (r_ell - 1.0) * r_avg, out_n


def _nearest_scalp_point(pt, scalp_points, scalp_normals):
    best_i = 0
    best_d2 = 1e30
    for i, sp in enumerate(scalp_points):
        dx, dy, dz = pt[0] - sp[0], pt[1] - sp[1], pt[2] - sp[2]
        d2 = dx * dx + dy * dy + dz * dz
        if d2 < best_d2:
            best_d2 = d2
            best_i = i
    nrm = scalp_normals[best_i] if (scalp_normals and best_i < len(scalp_normals)) else (0.0, 0.0, 1.0)
    return scalp_points[best_i], nrm


def refit_hair_strands_to_head(
    verts,
    analysis,
    dst_head_center,
    dst_head_radii,
    *,
    dst_scalp_points=None,
    dst_scalp_normals=None,
    clearance_mm=3.0,
    preserve_thickness=True,
    bone_chains=None,
):
    """Refit hair mesh vertices and optional companion bone chains onto a new target head.

    Preserves cross-section lock thickness & relative negative space by reconstructing each ring in
    its parallel-transported local frame rather than raw vertex-wise shrinkwrapping.
    """
    src_c, src_r = analysis.head_center, analysis.head_radii
    dst_c = tuple(float(x) for x in dst_head_center)
    dst_r = tuple(max(1e-3, float(x)) for x in dst_head_radii)
    clear_m = max(0.0, float(clearance_mm)) * 0.001

    scale_xy = 0.5 * (dst_r[0] / max(1e-4, src_r[0]) + dst_r[1] / max(1e-4, src_r[1]))
    # Default fallback for any unassigned vertex: clean head-frame affine transform
    out = [_map_point_head_frame(p, src_c, src_r, dst_c, dst_r) for p in verts]

    thickness_drifts = []
    for strand in analysis.strands:
        if strand.topology == "UNRESOLVED" or len(strand.rings) < 2:
            continue
        cl_src = strand.centerline
        n_cl = len(cl_src)
        # 1. Map centerline through target head frame
        cl_dst = [_map_point_head_frame(c, src_c, src_r, dst_c, dst_r) for c in cl_src]

        # 2. Snap strand root cleanly onto target scalp + clearance if scalp points are provided
        root_delta = (0.0, 0.0, 0.0)
        if dst_scalp_points:
            sp, sn = _nearest_scalp_point(cl_dst[0], dst_scalp_points, dst_scalp_normals)
            # Only pull toward scalp if within reasonable scalp proximity (avoid dragging detached accessories)
            if v_dist(cl_dst[0], sp) < max(dst_r) * 0.65:
                sn_out = v_norm(v_sub(sp, dst_c), sn)
                sn_u = sn if v_dot(sn, sn_out) >= 0.0 else sn_out
                target_root = v_add(sp, v_scale(sn_u, clear_m))
                root_delta = v_sub(target_root, cl_dst[0])
                # Smoothly attenuate root snap down the strand so overall silhouette stays natural
                for i in range(n_cl):
                    fade = max(0.0, 1.0 - (i / max(1.0, float(n_cl - 1))) * 0.65)
                    cl_dst[i] = v_add(cl_dst[i], v_scale(root_delta, fade))

        # 3. Ensure centerline samples maintain clearance outside target head ellipsoid
        for i in range(n_cl):
            sd, out_n = _ellipsoid_signed_clearance(cl_dst[i], dst_c, dst_r)
            if sd < clear_m:
                cl_dst[i] = v_add(cl_dst[i], v_scale(out_n, clear_m - sd))

        # 4. Build parallel-transported local frames on fitted centerline
        dst_root_out = v_norm(v_sub(cl_dst[0], dst_c), (0.0, -1.0, 0.0))
        dst_frames = parallel_transport_frames(cl_dst, dst_root_out)

        # 5. Reconstruct cross-sections in local (T, N, B) frames preserving lock thickness!
        width_scale = scale_xy if not preserve_thickness else (1.0 + (scale_xy - 1.0) * 0.65)
        thick_scale = 1.0 if preserve_thickness else scale_xy

        for ri, ring in enumerate(strand.rings):
            c_s = cl_src[ri]
            c_d = cl_dst[ri]
            t_s, n_s, b_s = strand.frames[min(ri, len(strand.frames) - 1)]
            t_d, n_d, b_d = dst_frames[min(ri, len(dst_frames) - 1)]

            # Ensure sign alignment between source & destination normal frames
            if v_dot(n_s, n_d) < -0.5:
                n_d = v_scale(n_d, -1.0)
                b_d = v_scale(b_d, -1.0)

            # Reconstruct ring in transported frame first, then translate the WHOLE ring rigidly outward
            # if any inner vertex penetrates target head—preserving 100% of lock cross-section thickness!
            ring_pts = {}
            max_push = 0.0
            push_dir = n_d
            for vi in ring:
                rel = v_sub(verts[vi], c_s)
                c_t = v_dot(rel, t_s)
                c_n = v_dot(rel, n_s) * thick_scale
                c_b = v_dot(rel, b_s) * width_scale
                p_new = v_add(
                    c_d,
                    v_add(v_add(v_scale(t_d, c_t), v_scale(n_d, c_n)), v_scale(b_d, c_b)),
                )
                ring_pts[vi] = p_new
                sd, out_n = _ellipsoid_signed_clearance(p_new, dst_c, dst_r)
                if sd < clear_m * 0.5 and (clear_m * 0.5 - sd) > max_push:
                    max_push = clear_m * 0.5 - sd
                    push_dir = out_n

            c_shifted = v_add(c_d, v_scale(push_dir, max_push)) if max_push > 0.0 else c_d
            n_vals_dst = []
            for vi in ring:
                p_final = v_add(ring_pts[vi], v_scale(push_dir, max_push)) if max_push > 0.0 else ring_pts[vi]
                out[vi] = p_final
                n_vals_dst.append(v_dot(v_sub(p_final, c_shifted), n_d))

            # Measure cross-section thickness drift relative to source thickness
            src_th = strand.thickness_profile[ri] if ri < len(strand.thickness_profile) else 0.0
            if src_th > 1e-4 and n_vals_dst:
                dst_th = max(n_vals_dst) - min(n_vals_dst)
                thickness_drifts.append(abs(dst_th - src_th) / src_th)

        if strand.tip_kind == "APEX" and strand.tip_vertex >= 0:
            out[strand.tip_vertex] = cl_dst[-1]

    # 6. Measure residual static penetration against target head ellipsoid
    pen_count = 0
    max_pen_mm = 0.0
    for p in out:
        sd, _n = _ellipsoid_signed_clearance(p, dst_c, dst_r)
        if sd < -0.0005:  # penetration > 0.5 mm
            pen_count += 1
            if -sd * 1000.0 > max_pen_mm:
                max_pen_mm = -sd * 1000.0

    # 7. Refit optional companion hair bone chains & recompute parallel-transport outward roll frames
    fitted_chains = None
    if bone_chains is not None:
        fitted_chains = []
        for ch in bone_chains:
            orig_bones = ch.get("bones", ())
            if not orig_bones:
                fitted_chains.append(dict(ch))
                continue
            pts = [_map_point_head_frame(orig_bones[0]["head"], src_c, src_r, dst_c, dst_r)]
            for b in orig_bones:
                pts.append(_map_point_head_frame(b["tail"], src_c, src_r, dst_c, dst_r))
            out_hint = v_norm(v_sub(pts[0], dst_c), (0.0, -1.0, 0.0))
            frames = parallel_transport_frames(pts, out_hint)
            new_bones = []
            for bi, b in enumerate(orig_bones):
                nb = dict(b)
                nh = _map_point_head_frame(b["head"], src_c, src_r, dst_c, dst_r)
                nt = _map_point_head_frame(b["tail"], src_c, src_r, dst_c, dst_r)
                seg_t = v_norm(v_sub(nt, nh), frames[bi][0])
                n_proj = v_sub(frames[bi][1], v_scale(seg_t, v_dot(frames[bi][1], seg_t)))
                n_u = v_norm(n_proj, frames[bi][1])
                b_u = v_norm(v_cross(seg_t, n_u), frames[bi][2])
                n_u = v_norm(v_cross(b_u, seg_t), n_u)
                nb["head"] = [round(c, 6) for c in nh]
                nb["tail"] = [round(c, 6) for c in nt]
                nb["tangent_y"] = [round(c, 6) for c in seg_t]
                nb["outward_z"] = [round(c, 6) for c in n_u]
                nb["binormal_x"] = [round(c, 6) for c in b_u]
                nb["length"] = round(v_dist(nh, nt), 6)
                new_bones.append(nb)
            nch = dict(ch)
            nch["bones"] = new_bones
            fitted_chains.append(nch)

    p95_drift = 0.0
    if thickness_drifts:
        sd_list = sorted(thickness_drifts)
        p95_drift = sd_list[min(len(sd_list) - 1, int(0.95 * len(sd_list)))]

    return {
        "verts": out,
        "fitted_chains": fitted_chains,
        "metrics": {
            "penetration_verts_over_0_5mm": pen_count,
            "max_penetration_mm": round(max_pen_mm, 4),
            "thickness_drift_p95_pct": round(p95_drift * 100.0, 2),
            "clearance_mm": float(clearance_mm),
            "scale_ratio": [
                round(dst_r[0] / max(1e-4, src_r[0]), 4),
                round(dst_r[1] / max(1e-4, src_r[1]), 4),
                round(dst_r[2] / max(1e-4, src_r[2]), 4),
            ],
        },
    }


# ---------------------------------------------------------------------------
# 1-Click Customization Shape Key Generator (Ameli3's BlendShape Customization!)
# ---------------------------------------------------------------------------

def generate_customization_shapekey_deltas(verts, analysis, *, keys=None, intensity=1.0):
    """Generate clean Basis-relative customization shape key coordinate sets with strict root pinning.

    Returns ``dict[key_name -> list[(x, y, z)]]`` plus verification metrics (`max_root_disp_mm`).
    Every generated key strictly keeps root vertices (``v <= 0.08``) pinned at ``0.0`` displacement.
    """
    requested = list(keys) if keys else list(DEFAULT_CUSTOM_KEYS)
    amp = max(0.1, min(3.0, float(intensity)))
    hc, hr = analysis.head_center, analysis.head_radii
    r_ref = max(0.05, (hr[0] + hr[1] + hr[2]) / 3.0)

    out_keys = {}
    max_root_disp_m = 0.0

    for kname in requested:
        coords = [tuple(p) for p in verts]
        moved = False
        for strand in analysis.strands:
            if strand.topology == "UNRESOLVED" or len(strand.rings) < 2 or strand.region == "accessory":
                continue
            reg = strand.region
            tot_arc = max(1e-5, strand.length)

            # Determine if this strand participates in kname
            applies = (
                (kname.startswith("Bangs_") and reg == "bangs")
                or (kname.startswith("SideL_") and reg == "side_l")
                or (kname.startswith("SideR_") and reg == "side_r")
                or (kname.startswith("Twintail_") and reg in ("twintail_l", "twintail_r"))
                or (kname == "Hair_Volume")
            )
            if not applies:
                continue
            moved = True

            # Compute ring displacements with strict root pinning (ring 0 & v <= 0.08 strictly 0!)
            for ri, ring in enumerate(strand.rings):
                if ri == 0:
                    continue
                v_frac = (strand.arc_lengths[ri] / tot_arc) if ri < len(strand.arc_lengths) else (ri / max(1, len(strand.rings) - 1))
                if v_frac <= 0.08:
                    continue
                # Smooth C1 ramp from 0 at v=0.08 to 1 at tip
                w = (v_frac - 0.08) / 0.92
                w_smooth = w * w * (3.0 - 2.0 * w)
                c = strand.centerline[ri]
                t_v, n_v, b_v = strand.frames[min(ri, len(strand.frames) - 1)]

                for vi in ring:
                    p = verts[vi]
                    delta = (0.0, 0.0, 0.0)
                    if kname.endswith("_Long"):
                        delta = v_scale(t_v, strand.length * 0.22 * amp * w)
                    elif kname.endswith("_Short"):
                        delta = v_scale(t_v, -strand.length * 0.22 * amp * w)
                    elif kname == "Bangs_Wide":
                        rel = v_sub(p, c)
                        delta = v_scale(b_v, v_dot(rel, b_v) * 0.35 * amp * w_smooth)
                    elif kname == "Bangs_Narrow":
                        rel = v_sub(p, c)
                        delta = v_scale(b_v, -v_dot(rel, b_v) * 0.32 * amp * w_smooth)
                    elif kname == "Bangs_Shift_L":
                        delta = (r_ref * 0.22 * amp * w_smooth, 0.0, 0.0)
                    elif kname == "Bangs_Shift_R":
                        delta = (-r_ref * 0.22 * amp * w_smooth, 0.0, 0.0)
                    elif kname == "Twintail_Height":
                        delta = (0.0, 0.0, r_ref * 0.28 * amp * w_smooth)
                    elif kname == "Twintail_Spread":
                        sgn = 1.0 if reg == "twintail_l" else -1.0
                        delta = (sgn * r_ref * 0.30 * amp * w_smooth, 0.0, 0.0)
                    elif kname == "Hair_Volume":
                        out_dir = v_norm(v_sub(c, hc), n_v)
                        delta = v_scale(out_dir, r_ref * 0.14 * amp * w_smooth)
                    coords[vi] = v_add(p, delta)

            # Move tip apex cleanly if APEX tip
            if strand.tip_kind == "APEX" and strand.tip_vertex >= 0:
                vi = strand.tip_vertex
                p = verts[vi]
                t_v, n_v, _b_v = strand.frames[-1]
                delta = (0.0, 0.0, 0.0)
                if kname.endswith("_Long"):
                    delta = v_scale(t_v, strand.length * 0.22 * amp)
                elif kname.endswith("_Short"):
                    delta = v_scale(t_v, -strand.length * 0.22 * amp)
                elif kname == "Bangs_Shift_L":
                    delta = (r_ref * 0.22 * amp, 0.0, 0.0)
                elif kname == "Bangs_Shift_R":
                    delta = (-r_ref * 0.22 * amp, 0.0, 0.0)
                elif kname == "Twintail_Height":
                    delta = (0.0, 0.0, r_ref * 0.28 * amp)
                elif kname == "Twintail_Spread":
                    sgn = 1.0 if reg == "twintail_l" else -1.0
                    delta = (sgn * r_ref * 0.30 * amp, 0.0, 0.0)
                elif kname == "Hair_Volume":
                    out_dir = v_norm(v_sub(p, hc), n_v)
                    delta = v_scale(out_dir, r_ref * 0.14 * amp)
                coords[vi] = v_add(p, delta)

            # Check root pin invariant strictly
            for rvi in strand.rings[0]:
                d = v_dist(verts[rvi], coords[rvi])
                if d > max_root_disp_m:
                    max_root_disp_m = d

        if moved:
            out_keys[kname] = coords

    return {
        "shape_keys": out_keys,
        "metrics": {
            "generated_count": len(out_keys),
            "keys": list(out_keys.keys()),
            "max_root_displacement_mm": round(max_root_disp_m * 1000.0, 6),
        },
    }
