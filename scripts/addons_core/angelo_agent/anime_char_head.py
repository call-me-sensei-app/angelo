# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Clean-quad parametric anime head geometry, UV layout, and anatomical landmarks.

Generates a symmetric (X=0), 100%-quad, watertight sculpted anime head with:
- Smooth cranium, sloped anime jawline, V-chin, subtle 3/4 cheek contour, small stylized nose,
  recessed eye sockets, delicate lip/chin contour, and integrated all-quad stylized anime ears.
- Non-overlapping face-priority UVMap with exact bilateral symmetry around U=0.5 for Face SDF maps.
"""

import math

from mathutils import Vector

from .anime_char_common import (
    N_SEG,
    _clamp,
    _lerp,
    _smoothstep,
    cap_ring_with_quad_grid,
    compute_proportions,  # noqa: F401
)

# Non-uniform vertical profile stops (t in [0, 1] from jaw-neck transition to upper crown ring).
_HEAD_T_STOPS = (
    0.00, 0.05, 0.11, 0.17, 0.23, 0.29, 0.34, 0.39, 0.44, 0.49,
    0.54, 0.59, 0.64, 0.70, 0.76, 0.82, 0.88, 0.94, 0.985,
)


def head_surface_point(theta, t, prop):
    """Evaluate smooth sculpted anime head surface at azimuth ``theta`` (0=front -Y) and height ``t`` in [0, 1]."""
    rx, ry, rz = prop['head_rx'], prop['head_ry'], prop['head_rz']
    cz = prop['head_center_z']
    chibi_t = prop['chibi_t']
    chin_sharp = prop['chin_sharpness'] * (1.0 - 0.55 * chibi_t)
    cheek_full = prop['cheek_fullness'] + 0.35 * chibi_t
    nose_h = prop['nose_height'] * (1.0 - 0.35 * chibi_t)

    cos_t = math.cos(theta)  # +1 at front (-Y), -1 at back (+Y)
    sin_t = math.sin(theta)  # +1 at left (+X), -1 at right (-X)
    front_w = _smoothstep(-0.25, 0.65, cos_t)
    back_w = _smoothstep(0.15, -0.65, cos_t)

    phi = _lerp(-0.46 * math.pi, 0.43 * math.pi, t)
    z_norm = math.sin(phi)
    nape_lift = back_w * 0.28 * (1.0 - _smoothstep(0.0, 0.48, t))
    z_eff = _clamp(z_norm + nape_lift, -1.0, 0.995)

    r_lat = math.sqrt(max(0.015, 1.0 - z_eff * z_eff))
    sx = math.copysign(abs(sin_t) ** 0.96, sin_t)
    sy = -math.copysign(abs(cos_t) ** 0.97, cos_t)  # -Y is front

    jaw_zone = 1.0 - _smoothstep(0.06, 0.44, t)
    lower_chin = 1.0 - _smoothstep(0.02, 0.26, t)
    cran_zone = _smoothstep(0.45, 0.85, t)
    # Genshin/Star Rail jaw silhouette: fuller soft mid-cheek curve -> subtle jaw break -> dainty rounded chin
    x_profile = (1.0 + 0.04 * cran_zone) * (1.0 - jaw_zone * (0.06 + 0.10 * chin_sharp) - lower_chin * (0.08 + 0.10 * chin_sharp))
    v_chin = lower_chin * front_w * (0.050 + 0.065 * chin_sharp) * (1.0 - abs(sin_t)) ** 1.45
    occiput = back_w * 0.08 * math.exp(-((t - 0.58) / 0.26) ** 2)

    x = rx * r_lat * sx * x_profile
    y = ry * r_lat * sy * (1.0 + occiput)

    chin_y_pull = lower_chin * front_w * (0.060 + 0.048 * chin_sharp) * math.exp(-((t - 0.11) / 0.12) ** 2)
    y -= ry * chin_y_pull
    z_local = rz * (z_eff - v_chin * 0.20)

    # Rounded classic anime cheek fullness (soft mid-cheek curve tapering smoothly through jaw corner)
    abs_th = abs(theta)
    cheek_g = math.exp(-((abs_th - 0.56) / 0.36) ** 2) * math.exp(-((t - 0.30) / 0.15) ** 2)
    jaw_corner = math.exp(-((abs_th - 0.88) / 0.32) ** 2) * math.exp(-((t - 0.22) / 0.135) ** 2)
    cheek_amp = 0.052 + 0.068 * cheek_full
    if abs_th > 1e-4:
        x += math.copysign(rx * (cheek_amp * cheek_g + 0.016 * jaw_corner), sin_t)
    y -= ry * (0.045 * cheek_full * cheek_g)

    # Recessed eye sockets matching eye landmarks
    eye_th = math.atan2(prop['eye_x'], max(ry * 0.86, 1e-4))
    eye_t = _clamp((prop['eye_z'] - (cz - rz)) / max(2.0 * rz, 1e-4), 0.15, 0.75)
    d_th = (abs_th - eye_th) / (0.24 * prop['eye_scale'])
    d_et = (t - eye_t) / (0.092 * prop['eye_scale'])
    socket = math.exp(-(d_th * d_th + d_et * d_et)) * front_w
    y += ry * 0.096 * socket

    # Gentle brow ridge overhang above sockets
    brow_g = math.exp(-((abs_th - eye_th * 0.95) / 0.30) ** 2) * math.exp(-((t - (eye_t + 0.13)) / 0.055) ** 2)
    y -= ry * 0.036 * brow_g * front_w

    # Petite dainty anime nose bridge & softly upturned tip (zero bird-beak in side profile!)
    nose_t = _clamp((prop['nose_z'] - (cz - rz)) / max(2.0 * rz, 1e-4), 0.15, 0.55)
    nasion = math.exp(-(abs_th / 0.15) ** 2) * math.exp(-((t - (eye_t + 0.02)) / 0.058) ** 2)
    y += ry * 0.032 * nasion * front_w
    nose_lat = math.exp(-(abs_th / 0.115) ** 2)
    nose_tip_g = math.exp(-((t - nose_t) / 0.045) ** 2)
    nose_bridge_g = 0.36 * math.exp(-((t - (nose_t + 0.072)) / 0.050) ** 2)
    nose_amp = 0.108 + 0.062 * nose_h
    y -= ry * nose_amp * nose_lat * (nose_tip_g + nose_bridge_g) * front_w
    z_local += rz * (0.015 + 0.010 * nose_h) * nose_lat * nose_tip_g * front_w
    # Delicate philtrum recess right below nose tip
    philtrum = math.exp(-(abs_th / 0.16) ** 2) * math.exp(-((t - (nose_t - 0.060)) / 0.032) ** 2)
    y += ry * 0.032 * philtrum * front_w

    # Defined anime S-curve lip contour & gentle labiomental chin cleft
    mouth_t = _clamp((prop['mouth_z'] - (cz - rz)) / max(2.0 * rz, 1e-4), 0.08, 0.35)
    lip_w = math.exp(-(abs_th / 0.21) ** 2) * front_w
    upper_lip = math.exp(-((t - (mouth_t + 0.028)) / 0.022) ** 2)
    mouth_crease = math.exp(-((t - mouth_t) / 0.015) ** 2)
    lower_lip = math.exp(-((t - (mouth_t - 0.028)) / 0.023) ** 2)
    chin_cleft = math.exp(-((t - (mouth_t - 0.066)) / 0.025) ** 2)
    y -= ry * (0.054 * upper_lip - 0.030 * mouth_crease + 0.048 * lower_lip - 0.026 * chin_cleft) * lip_w

    return Vector((x, y, cz + z_local))


def _face_uv(co, prop):
    """Map front face vertices to symmetric [0.04..0.96] x [0.42..0.96] UV island centered at U=0.5."""
    cz, rz = prop['head_center_z'], prop['head_rz']
    theta = math.atan2(co.x, max(-co.y, 1e-6))
    u = 0.5 + 0.44 * _clamp(theta / (0.55 * math.pi), -1.0, 1.0)
    v = 0.44 + 0.50 * _clamp((co.z - (cz - rz)) / max(2.0 * rz, 1e-5), 0.0, 1.0)
    return (_clamp(u, 0.04, 0.96), _clamp(v, 0.42, 0.96))


def _back_head_uv(co, prop):
    """Map back-of-head & scalp vertices to clean non-overlapping [0.04..0.96] x [0.23..0.39] strip."""
    cz, rz = prop['head_center_z'], prop['head_rz']
    theta = math.atan2(co.x, max(co.y, 1e-6))
    u = 0.5 + 0.44 * _clamp(theta / (0.60 * math.pi), -1.0, 1.0)
    v = 0.24 + 0.14 * _clamp((co.z - (cz - rz)) / max(2.0 * rz, 1e-5), 0.0, 1.0)
    return (_clamp(u, 0.04, 0.96), _clamp(v, 0.23, 0.39))


def _add_stylized_ears(bm, head_rings, prop, uv_layer, vgroup_sets):
    """Extrude tucked, rounded all-quad anime ears aligned between nose tip & upper eyelid."""
    rx, ry, rz = prop['head_rx'], prop['head_ry'], prop['head_rz']
    r_lo, r_hi = 7, 9
    ear_len, ear_back = rx * 0.095, ry * 0.145

    for side in (1, -1):
        k_seq = (9, 10, 11) if side == 1 else (21, 22, 23)
        patch_verts = {head_rings[r][k] for r in range(r_lo, r_hi + 1) for k in k_seq}
        remove_faces = [f for f in bm.faces if all(v in patch_verts for v in f.verts)]
        if len(remove_faces) != 4:
            continue
        for f in remove_faces:
            bm.faces.remove(f)

        if side == 1:
            loop = [
                head_rings[r_lo][9], head_rings[r_lo][10], head_rings[r_lo][11],
                head_rings[r_lo + 1][11], head_rings[r_hi][11],
                head_rings[r_hi][10], head_rings[r_hi][9], head_rings[r_lo + 1][9],
            ]
        else:
            loop = [
                head_rings[r_lo][23], head_rings[r_lo][22], head_rings[r_lo][21],
                head_rings[r_lo + 1][21], head_rings[r_hi][21],
                head_rings[r_hi][22], head_rings[r_hi][23], head_rings[r_lo + 1][23],
            ]
        inner_v = head_rings[r_lo + 1][k_seq[1]]
        if inner_v.is_valid and not inner_v.link_faces:
            bm.verts.remove(inner_v)

        center = sum((v.co for v in loop), Vector()) / len(loop)
        rings = [loop]
        # Tuck pinna gracefully back along skull with rounded vertical helix & soft lobe (zero goblin fins!).
        for out_f, back_f, scale_z, scale_y, z_lift in (
            (0.45, 0.34, 1.06, 0.88, 0.004 * rz),
            (0.84, 0.72, 1.12, 0.78, 0.018 * rz),
            (0.88, 0.92, 0.76, 0.46, 0.012 * rz),
        ):
            new_ring = []
            for idx_v, v in enumerate(loop):
                rel = v.co - center
                rel_s = Vector((rel.x * 0.75, rel.y * scale_y, rel.z * scale_z))
                # Upper helix sweeps slightly wider than tucked lower earlobe
                upper_w = 1.05 if rel.z >= 0 else 0.65
                offset = Vector((side * ear_len * out_f * upper_w, ear_back * back_f, z_lift))
                # Gentle forward concha cupping on front edge verts
                if idx_v in (0, 6, 7) and out_f > 0.5:
                    offset.y += ry * 0.035
                nv = bm.verts.new(center + rel_s + offset)
                vgroup_sets['angelo_head'].add(nv)
                new_ring.append(nv)
            rings.append(new_ring)

        u_base = 0.06 if side == -1 else 0.88
        for s_i in range(len(rings) - 1):
            r0, r1 = rings[s_i], rings[s_i + 1]
            for k in range(8):
                kn = (k + 1) % 8
                quad = (r0[k], r0[kn], r1[kn], r1[k]) if side == 1 else (r0[kn], r0[k], r1[k], r1[kn])
                f = bm.faces.new(quad)
                for l_i, lp in enumerate(f.loops):
                    lp[uv_layer].uv = (u_base + 0.05 * (k / 8.0), 0.25 + 0.12 * ((s_i + (1 if l_i >= 2 else 0)) / 3.0))

        _, cap_inner = cap_ring_with_quad_grid(
            bm, rings[-1],
            lambda u, v, coons, _s=side: coons + Vector((
                _s * ear_len * 0.06 * math.sin(math.pi * u) * math.sin(math.pi * v),
                ear_back * 0.06 * math.sin(math.pi * u) * math.sin(math.pi * v), 0.0,
            )),
            uv_layer, lambda _co, _ub=u_base: (_ub + 0.03, 0.37), reverse=(side == -1),
        )
        vgroup_sets['angelo_head'].update(cap_inner)


def build_anime_head(bm, prop, uv_layer, vgroup_sets):
    """Build the clean-quad anime head into ``bm`` and return ``(bottom_ring, landmarks)``."""
    cz, rx, ry, rz = prop['head_center_z'], prop['head_rx'], prop['head_ry'], prop['head_rz']
    thetas = [2.0 * math.pi * k / N_SEG for k in range(N_SEG)]
    thetas = [th if th <= math.pi else th - 2.0 * math.pi for th in thetas]

    neck_top_z = prop['chin_z'] + 0.05 * prop['head_height']
    neck_y_off = ry * 0.14
    neck_ring = []
    for th in thetas:
        v = bm.verts.new(Vector((prop['neck_rx'] * 1.03 * math.sin(th), neck_y_off - prop['neck_ry'] * 1.04 * math.cos(th), neck_top_z)))
        vgroup_sets['angelo_head'].add(v)
        neck_ring.append(v)

    sub_ring = []
    for k, th in enumerate(thetas):
        p0, p1 = neck_ring[k].co, head_surface_point(th, _HEAD_T_STOPS[0], prop)
        co = p0.lerp(p1, 0.56)
        co.z = _lerp(p0.z, p1.z, 0.45)
        v = bm.verts.new(co)
        vgroup_sets['angelo_head'].add(v)
        sub_ring.append(v)

    head_rings = []
    for t_val in _HEAD_T_STOPS:
        ring = []
        for th in thetas:
            v = bm.verts.new(head_surface_point(th, t_val, prop))
            vgroup_sets['angelo_head'].add(v)
            ring.append(v)
        head_rings.append(ring)

    all_rings = [neck_ring, sub_ring] + head_rings
    for r_idx in range(len(all_rings) - 1):
        r0, r1 = all_rings[r_idx], all_rings[r_idx + 1]
        for k in range(N_SEG):
            kn = (k + 1) % N_SEG
            f = bm.faces.new((r0[k], r0[kn], r1[kn], r1[k]))
            is_front = (k < 8 or k >= 24) and r_idx >= 1
            uv_fn = _face_uv if is_front else _back_head_uv
            for lp in f.loops:
                lp[uv_layer].uv = uv_fn(lp.vert.co, prop)

    top_ring = head_rings[-1]
    crown_z = prop['crown_z']

    def _crown_fn(u, v, coons):
        du, dv = 2.0 * u - 1.0, 2.0 * v - 1.0
        dome = math.sqrt(max(0.0, 1.0 - 0.85 * min(1.0, du * du + dv * dv)))
        return Vector((coons.x, coons.y, max(coons.z, _lerp(top_ring[0].co.z, crown_z, dome))))

    _, crown_inner = cap_ring_with_quad_grid(bm, top_ring, _crown_fn, uv_layer, lambda co: _back_head_uv(co, prop))
    vgroup_sets['angelo_head'].update(crown_inner)
    vgroup_sets['angelo_scalp'].update(crown_inner)
    _add_stylized_ears(bm, head_rings, prop, uv_layer, vgroup_sets)

    eye_x, eye_z, eye_w, eye_h, mouth_z = prop['eye_x'], prop['eye_z'], prop['eye_w'], prop['eye_h'], prop['mouth_z']
    neck_excl = set(neck_ring) | set(sub_ring)
    for v in vgroup_sets['angelo_head']:
        if not v.is_valid:
            continue
        co = v.co
        if v not in neck_excl and co.y < 0.08 * ry and co.z >= prop['chin_z'] - 0.04 * rz:
            vgroup_sets['angelo_face'].add(v)
        if co.z > cz + 0.16 * rz or (co.y > 0.02 * ry and co.z > cz - 0.55 * rz):
            vgroup_sets['angelo_scalp'].add(v)
        if co.y < -0.25 * ry:
            if abs(co.x - eye_x) <= 0.72 * eye_w and abs(co.z - eye_z) <= 0.85 * eye_h:
                vgroup_sets['angelo_eye_socket_l'].add(v)
            if abs(co.x + eye_x) <= 0.72 * eye_w and abs(co.z - eye_z) <= 0.85 * eye_h:
                vgroup_sets['angelo_eye_socket_r'].add(v)
            if abs(co.x) <= 0.34 * rx and abs(co.z - mouth_z) <= 0.18 * rz:
                vgroup_sets['angelo_mouth'].add(v)

    eye_th = math.atan2(eye_x, max(ry * 0.86, 1e-4))
    eye_t = _clamp((eye_z - (cz - rz)) / max(2.0 * rz, 1e-4), 0.15, 0.75)
    brow_t = _clamp((prop['brow_z'] - (cz - rz)) / max(2.0 * rz, 1e-4), 0.20, 0.85)
    nose_t = _clamp((prop['nose_z'] - (cz - rz)) / max(2.0 * rz, 1e-4), 0.15, 0.55)
    mouth_t = _clamp((mouth_z - (cz - rz)) / max(2.0 * rz, 1e-4), 0.08, 0.35)

    p_eye_l = head_surface_point(eye_th, eye_t, prop)
    p_brow_l = head_surface_point(eye_th * 0.96, brow_t, prop)
    p_nose = head_surface_point(0.0, nose_t, prop)
    p_mouth = head_surface_point(0.0, mouth_t, prop)
    p_chin = head_surface_point(0.0, 0.0, prop)

    landmarks = {
        'style': prop['style'], 'body_type': prop['body_type'], 'part': prop['part'], 'pose': prop['pose'],
        'head_center': [0.0, 0.0, round(cz, 6)],
        'head_radius': round((rx + ry + rz) / 3.0, 6),
        'head_radii': [round(rx, 6), round(ry, 6), round(rz, 6)],
        'eye_l': [round(p_eye_l.x, 6), round(p_eye_l.y, 6), round(p_eye_l.z, 6)],
        'eye_r': [round(-p_eye_l.x, 6), round(p_eye_l.y, 6), round(p_eye_l.z, 6)],
        'eye_size': [round(eye_w, 6), round(eye_h, 6)],
        'brow_l': [round(p_brow_l.x, 6), round(p_brow_l.y, 6), round(p_brow_l.z, 6)],
        'brow_r': [round(-p_brow_l.x, 6), round(p_brow_l.y, 6), round(p_brow_l.z, 6)],
        'nose_tip': [round(p_nose.x, 6), round(p_nose.y, 6), round(p_nose.z, 6)],
        'mouth_center': [round(p_mouth.x, 6), round(p_mouth.y, 6), round(p_mouth.z, 6)],
        'chin': [round(p_chin.x, 6), round(p_chin.y, 6), round(prop['chin_z'], 6)],
        'crown': [0.0, 0.0, round(crown_z, 6)],
        'neck_base': [0.0, round(neck_y_off, 6), round(prop['neck_base_z'], 6)],
        'neck_radius': [round(prop['neck_rx'], 6), round(prop['neck_ry'], 6)],
        'total_height': round(prop['total_height'], 6),
        'head_height': round(prop['head_height'], 6),
        'heads_ratio': round(prop['heads_ratio'], 4),
    }
    return neck_ring, landmarks
