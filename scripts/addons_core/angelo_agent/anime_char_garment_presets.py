# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""7 parametric BVH-sampled anime garment preset geometry builders.

Every preset samples the target body's actual cross-sections via part-filtered BVH ray-casts
(torso+legs BVH excluding arms for skirts/tops/dresses/pants/collars; arm-aligned tubes for
sleeves) so every garment drapes naturally across all 5 presets (including CHIBI) and sliders.
"""

import math

import bmesh
from mathutils import Vector

from .anime_char_common import _clamp, _lerp
from .anime_char_garment_detail import (
    add_dress_shoulder_straps,
    build_boots as _build_boots_detail,
    build_collar_ribbon as _build_collar_ribbon_detail,
)


def _sample_ring_radii(bvh, cx, cy, z_val, n_seg, max_r, fallback_rx, fallback_ry, z_filter=None):
    """Sample bilateral-symmetric radial distances around ``(cx, cy, z_val)`` by ray-casting inward."""
    raw = []
    for k in range(n_seg):
        th = 2.0 * math.pi * k / n_seg  # 0 = front (-Y), pi/2 = +X, pi = back (+Y)
        dir_out = Vector((math.sin(th), -math.cos(th), 0.0))
        origin = Vector((cx, cy, z_val)) + dir_out * max_r
        hit, _norm, _idx, _dist = bvh.ray_cast(origin, -dir_out, max_r * 1.15)
        if hit is not None and (z_filter is None or z_filter(hit)):
            r = _clamp((Vector((hit.x - cx, hit.y - cy, 0.0))).dot(dir_out), 0.015, max_r * 0.96)
        else:
            r = math.hypot(fallback_rx * math.sin(th), fallback_ry * math.cos(th))
        raw.append(r)

    sym = list(raw)
    if abs(cx) < 1e-4:
        for k in range(n_seg):
            km = (n_seg - k) % n_seg
            m = max(raw[k], raw[km])
            sym[k] = m
    return [0.22 * sym[(k - 1) % n_seg] + 0.56 * sym[k] + 0.22 * sym[(k + 1) % n_seg] for k in range(n_seg)]


def _loft_closed_rings(bm, rings, uv_layer, mat_fn, v_flip=False):
    """Connect a sequence of equal-length rings with clean quads and outward normals."""
    n_rings = len(rings)
    n_seg = len(rings[0])
    for i in range(n_rings - 1):
        r0, r1 = rings[i], rings[i + 1]
        v0 = (1.0 - i / (n_rings - 1)) if v_flip else (i / (n_rings - 1))
        v1 = (1.0 - (i + 1) / (n_rings - 1)) if v_flip else ((i + 1) / (n_rings - 1))
        mat_idx = mat_fn(i, n_rings - 1)
        for k in range(n_seg):
            kn = (k + 1) % n_seg
            f = bm.faces.new((r1[k], r1[kn], r0[kn], r0[k]))
            f.material_index = mat_idx
            for lp, uv in zip(f.loops, ((k / n_seg, v1), ((k + 1) / n_seg, v1), ((k + 1) / n_seg, v0), (k / n_seg, v0))):
                lp[uv_layer].uv = uv


def _add_sleeve_pair(bm, full_bvh, lm, clearance_m, length_frac, cuff_mat, uv_layer):
    """Build smooth set-in anime sleeves aligned concentrically with actual arm axes & arm radii."""
    sh_l = Vector(lm.get('shoulder_l', [0.16, 0.01, 1.20]))
    el_l = Vector(lm.get('elbow_l', [0.28, 0.01, 1.00]))
    wr_l = Vector(lm.get('wrist_l', [0.38, 0.01, 0.80]))
    # Derive exact armhole centerline (falls back to extrapolating elbow->wrist if landmark absent).
    raw_orig_l = lm.get('shoulder_origin_l')
    if raw_orig_l is not None:
        orig_l = Vector(raw_orig_l)
    else:
        seg_ew = wr_l - el_l
        orig_l = el_l - seg_ew * (0.45 / 0.38) if seg_ew.length > 1e-4 else Vector((sh_l.x, sh_l.y, sh_l.z - 0.04))

    base_arm_r = float(lm.get('arm_radius', 0.042))
    ease = clearance_m + (0.0085 if length_frac > 0.5 else 0.0065)
    n_seg = 18
    segs = 10

    for side in (1, -1):
        p0 = Vector((side * abs(orig_l.x), orig_l.y, orig_l.z))
        p1 = Vector((side * abs(el_l.x), el_l.y, el_l.z))
        p2 = Vector((side * abs(wr_l.x), wr_l.y, wr_l.z))
        axis = p2 - p0
        total_l = max(axis.length, 0.08)
        ax = axis.normalized()
        fwd = Vector((0.0, -1.0, 0.0))
        up = ax.cross(fwd)
        if up.length < 1e-4:
            up = Vector((0.0, 0.0, 1.0))
        up.normalize()
        if up.z < 0:
            up = -up
        fwd = up.cross(ax).normalized()

        sl_len = total_l * _clamp(length_frac, 0.18, 0.90)
        start_offset = -0.004  # Overlap open armhole rim cleanly inside shoulder yoke (zero gap!)
        rings = []
        for i in range(segs + 1):
            t = i / segs
            dist = start_offset + (sl_len - start_offset) * t
            cap_blend = max(0.0, 1.0 - t / 0.22) ** 1.6
            c = p0 + ax * dist - Vector((side * 0.004 * cap_blend, 0.0, 0.002 * cap_blend))
            # Match actual anime arm taper (fuller deltoid -> sleek forearm -> tailored cuff)
            if length_frac > 0.5:
                arm_scale = _lerp(0.98, 0.56, t ** 0.92)
            else:
                puff = 0.07 * math.sin(math.pi * (t ** 0.85))
                arm_scale = _lerp(0.98, 0.78, t) + puff
            r_param = base_arm_r * arm_scale + ease

            # Sample actual arm cross-section via BVH raycast along the arm (safe beyond shoulder seam)
            sampled = []
            max_probe = max(base_arm_r * 2.1 + ease, 0.09)
            for k in range(n_seg):
                a = 2.0 * math.pi * k / n_seg
                dir_v = fwd * math.cos(a) + up * math.sin(a)
                r_k = r_param
                if t >= 0.12:
                    hit, _norm, _idx, _d = full_bvh.ray_cast(c + dir_v * max_probe, -dir_v, max_probe * 1.05)
                    if hit is not None:
                        r_hit = (hit - c).dot(dir_v)
                        if 0.008 < r_hit < base_arm_r * 1.45:
                            r_k = max(r_k, r_hit + ease)
                # Gently seat top shoulder cap onto shoulder slope with generous deltoid clearance!
                if i == 0:
                    r_k *= 1.06 if math.sin(a) > 0.0 else 1.02
                sampled.append(r_k)
            # Smooth circumferential radii for crisp clean sleeve folds
            smooth_r = [0.22 * sampled[(k - 1) % n_seg] + 0.56 * sampled[k] + 0.22 * sampled[(k + 1) % n_seg]
                        for k in range(n_seg)]
            ring = []
            for k in range(n_seg):
                a = 2.0 * math.pi * k / n_seg
                dir_v = fwd * math.cos(a) + up * math.sin(a)
                ring.append(bm.verts.new(c + dir_v * smooth_r[k]))
            rings.append(ring)

        for i in range(segs):
            ra, rb = rings[i], rings[i + 1]
            m_idx = cuff_mat if i >= segs - 1 else 0
            for k in range(n_seg):
                kn = (k + 1) % n_seg
                q = (ra[k], ra[kn], rb[kn], rb[k]) if side == 1 else (ra[kn], ra[k], rb[k], rb[kn])
                f = bm.faces.new(q)
                f.material_index = m_idx
                for lp, uv in zip(f.loops, ((k / n_seg, i / segs), ((k + 1) / n_seg, i / segs),
                                            ((k + 1) / n_seg, (i + 1) / segs), (k / n_seg, (i + 1) / segs))):
                    lp[uv_layer].uv = uv


def _build_pleated_skirt(bm, torso_bvh, lm, params, uv_layer):
    """Fitted A-line anime pleated academy skirt with snug waistband & crisp contrast hem stripe."""
    clearance_m = float(params['clearance_mm']) * 0.001
    hem_len = float(params['hem_length'])
    pleats = int(params['pleat_count'])
    n_seg = max(36, pleats * 4)
    head_h = float(lm['head_height'])
    waist_z = float(lm['waist_z'])
    hip_z = float(lm['hip_center'][2])
    knee_z = float(lm['knee_z'])
    ankle_z = float(lm['ankle_z'])
    cy = float(lm['hip_center'][1])
    wrx, wry = [float(v) for v in lm.get('torso_radii', [0.09, 0.07])]
    hrx, hry = [float(v) for v in lm.get('hip_radii', [0.14, 0.10])]

    z_top = waist_z + 0.05 * head_h
    z_band = waist_z - 0.07 * head_h
    z_bot = max(ankle_z + 0.04, waist_z - max(waist_z - knee_z, 0.22 * head_h) * 0.62 * hem_len)
    n_rows = 14
    max_scan = max(hrx, 0.14) * 1.85
    # Sample ONLY torso+legs BVH (never hanging A-pose arms!)
    r_waist = _sample_ring_radii(torso_bvh, 0.0, cy, z_top, n_seg, max_scan, wrx, wry)
    r_hip = _sample_ring_radii(torso_bvh, 0.0, cy, hip_z, n_seg, max_scan, hrx, hry)

    rings = []
    for i in range(n_rows + 1):
        t = i / n_rows
        z_i = _lerp(z_top, z_bot, t)
        in_band = z_i >= z_band
        flare_t = 0.0 if in_band else _clamp((z_band - z_i) / max(z_band - z_bot, 1e-4), 0.0, 1.0)
        # Smooth hip interpolation from snug waist -> hip curve -> graceful A-line hem flare
        hip_t = _clamp((z_top - z_i) / max(z_top - hip_z, 1e-4), 0.0, 1.0)
        hip_s = hip_t * hip_t * (3.0 - 2.0 * hip_t)
        pleat_amp = (0.0085 + 0.0085 * flare_t) * (0.0 if in_band else (flare_t ** 0.75))
        ring = []
        for k in range(n_seg):
            th = 2.0 * math.pi * k / n_seg
            base_r = _lerp(r_waist[k], max(r_waist[k] * 1.06, r_hip[k]), hip_s) + clearance_m + 0.005
            # Classic anime A-line flare (~5-7 cm at hem, sleek and proportional!)
            a_flare = base_r + (0.046 * (0.65 + 0.35 * hem_len)) * (flare_t ** 1.15)
            # Crisp smooth knife-pleat fold (rounded ridge to stay Solidify-outline safe)
            pleat = math.sin(2.0 * math.pi * pleats * (k / n_seg)) * pleat_amp
            r = a_flare + pleat
            ring.append(bm.verts.new(Vector((r * math.sin(th), cy - r * math.cos(th), z_i))))
        rings.append(ring)

    _loft_closed_rings(bm, rings, uv_layer, lambda i, total: 1 if (i == 0 or i == total - 2) else 0)
    return z_bot, z_top


def _build_torso_garment(bm, torso_bvh, full_bvh, lm, params, uv_layer, style):
    """Build TUNIC_TOP, JACKET_COAT, or SLEEVELESS_DRESS conformed to torso cross-sections."""
    clearance_m = float(params['clearance_mm']) * 0.001
    hem_len = float(params['hem_length'])
    head_h = float(lm['head_height'])
    n_seg = 36
    cy = float(lm['hip_center'][1])
    z_top = float(lm['neck_base'][2]) - (0.02 if style == 'SLEEVELESS_DRESS' else 0.015) * head_h
    if style == 'SLEEVELESS_DRESS':
        # Sit cleanly across upper chest BELOW the armpit so bodice never collides with arms (straps carry shoulders!)
        z_top = _lerp(float(lm['bust_z']), float(lm['shoulder_l'][2]), 0.14)
        z_bot = max(float(lm['ankle_z']) + 0.04, float(lm['waist_z']) - max(float(lm['waist_z']) - float(lm['knee_z']), 0.22 * head_h) * 0.68 * hem_len)
    elif style == 'JACKET_COAT':
        z_bot = max(float(lm['knee_z']), float(lm['crotch_z']) - 0.30 * head_h * hem_len)
    else:  # TUNIC_TOP — sits cleanly right past waist_z to meet/overlap skirt waistband
        z_bot = max(float(lm['crotch_z']) + 0.06 * head_h, float(lm['waist_z']) - 0.14 * head_h * hem_len)

    waist_z = float(lm['waist_z'])
    hrx, hry = [float(v) for v in lm.get('hip_radii', [0.14, 0.10])]
    sh_w = abs(float(lm['shoulder_l'][0]))
    arm_r = max(0.022, float(lm.get('arm_radius', head_h * 0.14)))
    n_rows = 14
    rings = []
    for i in range(n_rows + 1):
        t = i / n_rows
        z_i = _lerp(z_top, z_bot, t)
        r_limit = sh_w * 0.94 if z_i > float(lm['bust_z']) - 0.08 * head_h else max(hrx, sh_w) * 1.10
        radii = _sample_ring_radii(torso_bvh, 0.0, cy, z_i, n_seg, r_limit * 1.45, r_limit * 0.72, hry)
        ease = clearance_m + (0.012 if style == 'JACKET_COAT' else 0.006)
        if style == 'SLEEVELESS_DRESS' and z_i < waist_z:
            below = (waist_z - z_i) / max(waist_z - z_bot, 1e-4)
            ease += 0.065 * (below ** 1.15)
        elif style == 'JACKET_COAT' and z_i < waist_z:
            below = (waist_z - z_i) / max(waist_z - z_bot, 1e-4)
            ease += 0.028 * below
        ring = []
        for k in range(n_seg):
            th = 2.0 * math.pi * k / n_seg
            r = radii[k] + ease
            # Gentle front V-scoop neckline on top rings
            z_adj = z_i - (0.022 * head_h * max(0.0, math.cos(th)) ** 2 if i == 0 and style != 'SLEEVELESS_DRESS' else 0.0)
            ring.append(bm.verts.new(Vector((r * math.sin(th), cy - r * math.cos(th), z_adj))))
        rings.append(ring)

    def _mat_fn(i, total):
        if style == 'SLEEVELESS_DRESS':
            z_mid = _lerp(z_top, z_bot, (i + 0.5) / total)
            return 1 if (abs(z_mid - waist_z) < 0.03 * head_h or i >= total - 1) else 0
        return 1 if (i == 0 or i >= total - 1) else 0

    _loft_closed_rings(bm, rings, uv_layer, _mat_fn)
    if style in ('TUNIC_TOP', 'JACKET_COAT'):
        # Open ONLY the sleeve-covered arm-exit tunnel (strictly below top shoulder yoke -> zero visible notch!)
        armholes = [
            (Vector(lm.get('shoulder_origin_l', lm['shoulder_l'])), 1),
            (Vector(lm.get('shoulder_origin_r', lm['shoulder_r'])), -1),
        ]
        to_remove = []
        for f in bm.faces:
            c = f.calc_center_median()
            for orig, side in armholes:
                if (c.x * side > sh_w * 0.56 and abs(c.y - orig.y) < arm_r * 1.15
                        and (orig.z - arm_r * 1.45) <= c.z <= (orig.z + arm_r * 0.15)):
                    to_remove.append(f)
                    break
        for f in to_remove:
            bm.faces.remove(f)
        for v in [v for v in bm.verts if not v.link_faces]:
            bm.verts.remove(v)
    if style == 'TUNIC_TOP':
        _add_sleeve_pair(bm, full_bvh, lm, clearance_m, 0.30, 1, uv_layer)
    elif style == 'JACKET_COAT':
        _add_sleeve_pair(bm, full_bvh, lm, clearance_m + 0.002, 0.82, 1, uv_layer)
    elif style == 'SLEEVELESS_DRESS':
        add_dress_shoulder_straps(bm, torso_bvh, lm, clearance_m, z_top, uv_layer, mat_idx=1)
    return z_bot, z_top


def _build_fitted_pants(bm, torso_bvh, lm, params, uv_layer):
    """Build tailored waist-to-crotch pelvis band + left/right tapered leg tubes."""
    clearance_m = float(params['clearance_mm']) * 0.001
    hem_len = float(params['hem_length'])
    head_h = float(lm['head_height'])
    waist_z, crotch_z = float(lm['waist_z']), float(lm['crotch_z'])
    knee_z, ankle_z = float(lm['knee_z']), float(lm['ankle_z'])
    cy = float(lm['hip_center'][1])
    hrx, hry = [float(v) for v in lm.get('hip_radii', [0.14, 0.10])]

    z_top = waist_z + 0.05 * head_h
    n_seg = 32
    pelv_rings = []
    for i in range(6):
        z_i = _lerp(z_top, crotch_z, i / 5.0)
        radii = _sample_ring_radii(torso_bvh, 0.0, cy, z_i, n_seg, hrx * 1.85, hrx, hry)
        pelv_rings.append([bm.verts.new(Vector(((radii[k] + clearance_m + 0.005) * math.sin(2.0 * math.pi * k / n_seg),
                                                cy - (radii[k] + clearance_m + 0.005) * math.cos(2.0 * math.pi * k / n_seg), z_i)))
                           for k in range(n_seg)])
    _loft_closed_rings(bm, pelv_rings, uv_layer, lambda i, _tot: 1 if i == 0 else 0)

    z_bot = _lerp(knee_z, ankle_z + 0.015, _clamp(hem_len, 0.35, 1.0))
    n_leg = 18
    for side in (1, -1):
        rings = []
        for i in range(11):
            t = i / 10.0
            z_i = _lerp(crotch_z + 0.02 * head_h, z_bot, t)
            cx = side * hrx * _lerp(0.49, 0.55, t)
            radii = _sample_ring_radii(
                torso_bvh, cx, cy, z_i, n_leg, hrx * 0.95, hrx * 0.42, hry * 0.70,
                z_filter=lambda h, _s=side: h.x * _s > -0.004,
            )
            rings.append([bm.verts.new(Vector((cx + (radii[k] + clearance_m + 0.005) * math.sin(2.0 * math.pi * k / n_leg),
                                               cy - (radii[k] + clearance_m + 0.005) * math.cos(2.0 * math.pi * k / n_leg), z_i)))
                          for k in range(n_leg)])
        _loft_closed_rings(bm, rings, uv_layer, lambda i, tot: 1 if i >= tot - 1 else 0)
    return z_bot, z_top


def _build_collar_ribbon(bm, torso_bvh, lm, params, uv_layer):
    """Build crisp outer sailor collar + sculpted 3D ribbon bow (delegated to detail module)."""
    return _build_collar_ribbon_detail(bm, torso_bvh, lm, params, uv_layer, _sample_ring_radii, _loft_closed_rings)


def _build_boots(bm, torso_bvh, lm, params, uv_layer, body_verts=None):
    """Build toe-safe knee/calf-high anime boots (delegated to detail module)."""
    return _build_boots_detail(
        bm, torso_bvh, lm, params, uv_layer, _sample_ring_radii, _loft_closed_rings, body_verts=body_verts,
    )


def build_garment_preset_bmesh(bm, torso_bvh, full_bvh, lm, params, uv_layer, body_verts=None):
    """Dispatch to the requested starter anime garment preset; return ``(z_min, z_max)`` coverage."""
    preset = params['garment_preset']
    if preset == 'PLEATED_SKIRT':
        return _build_pleated_skirt(bm, torso_bvh, lm, params, uv_layer)
    if preset in ('TUNIC_TOP', 'JACKET_COAT', 'SLEEVELESS_DRESS'):
        return _build_torso_garment(bm, torso_bvh, full_bvh, lm, params, uv_layer, preset)
    if preset == 'FITTED_PANTS':
        return _build_fitted_pants(bm, torso_bvh, lm, params, uv_layer)
    if preset == 'COLLAR_RIBBON':
        return _build_collar_ribbon(bm, torso_bvh, lm, params, uv_layer)
    if preset == 'BOOTS':
        return _build_boots(bm, torso_bvh, lm, params, uv_layer, body_verts=body_verts)
    raise ValueError(f'Unsupported garment_preset: {preset!r}')
