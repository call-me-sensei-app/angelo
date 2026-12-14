# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Clean-quad parametric anime body geometry stitched seamlessly to the anime head.

Builds a 100%-quad, watertight, symmetric (X=0) stylized anime body with:
- Smooth neck-to-clavicle blend, sculpted bust/chest, slender waist, graceful hip/glute S-curve.
- All-quad 4-face crotch bridge splitting into symmetric 16-vert leg loops with knee/ankle joint
  loops, calf silhouette, and stylized flat-soled feet capped with 4x4 quad grids.
- All-quad 12-vert shoulder sockets branching into A_POSE or T_POSE arms with elbow/wrist loops,
  stylized anime palms, integrated all-quad thumbs, and 3x3 quad-grid fingertip caps.
- Clean non-overlapping UV islands occupying V in [0.02, 0.20], completely disjoint from the
  head/face SDF UV space.
"""

import math

from mathutils import Vector

from .anime_char_common import N_SEG, _clamp, _lerp, _smoothstep, cap_ring_with_quad_grid


def _torso_point(theta, z_val, rx, ry, y_shift, prop, bust_w=0.0, glute_w=0.0, clav_w=0.0):
    """Evaluate a stylized anime torso cross-section vertex at azimuth ``theta`` (0=front -Y)."""
    sin_t = math.sin(theta)
    cos_t = math.cos(theta)  # +1 front (-Y), -1 back (+Y)
    front_w = _smoothstep(-0.15, 0.65, cos_t)
    back_w = _smoothstep(0.15, -0.65, cos_t)
    abs_th = abs(theta)

    # Gentle anatomical superellipse: slightly wider/flatter front-back than pure oval
    sx = math.copysign(abs(sin_t) ** 0.94, sin_t)
    sy = -math.copysign(abs(cos_t) ** 0.96, cos_t)
    x = rx * sx
    y = y_shift + ry * sy

    # Delicate collarbone hollow & deltoid slope near neck-shoulder transition
    if clav_w > 1e-4:
        pit = math.exp(-(abs_th / 0.22) ** 2) * front_w
        y += ry * 0.08 * clav_w * pit

    # Sculpted anime bust / chest volume (bilaterally symmetric dual lobes)
    if bust_w > 1e-4:
        b_size = prop['bust_size']
        if prop['body_type'] == 'MALE':
            pec = math.exp(-((abs_th - 0.42) / 0.36) ** 2) * front_w
            y -= ry * (0.14 + 0.08 * b_size) * bust_w * pec
        else:
            # Smooth soft dual bust lobes with gentle sternum valley
            lobe = math.exp(-((abs_th - 0.46) / 0.34) ** 2) * front_w
            amp = (0.12 + 0.56 * b_size) * (1.0 - 0.72 * prop['chibi_t'])
            y -= ry * amp * bust_w * lobe
            # Subtle upward support below bust vs gentle curve at peak
            x += math.copysign(rx * 0.06 * b_size * bust_w * lobe, sin_t) if abs_th > 1e-4 else 0.0

    # Natural back spine groove + stylized glute contour on lower pelvis/hips
    spine_groove = math.exp(-((math.pi - abs_th) / 0.22) ** 2) * back_w
    y -= ry * 0.055 * spine_groove
    if glute_w > 1e-4:
        glute = math.exp(-((math.pi - abs_th - 0.38) / 0.44) ** 2) * back_w
        g_amp = (0.28 if prop['body_type'] == 'FEMALE' else 0.16) * (1.0 - 0.35 * prop['chibi_t'])
        y += ry * g_amp * glute_w * glute

    return Vector((x, y, z_val))


def _torso_uv(k, r_frac):
    """Map torso to U in [0.03, 0.47], V in [0.03, 0.19]."""
    return (0.03 + 0.44 * (k / N_SEG), 0.03 + 0.16 * _clamp(r_frac, 0.0, 1.0))


def _build_neck_only(bm, neck_top_ring, prop, uv_layer, vgroup_sets, landmarks):
    """Extrude clean neck cylinder down to Z=0 and cap with an 8x8 quad grid for HEAD_ONLY."""
    thetas = [2.0 * math.pi * k / N_SEG for k in range(N_SEG)]
    thetas = [th if th <= math.pi else th - 2.0 * math.pi for th in thetas]
    z_top = neck_top_ring[0].co.z
    z_bot = prop['neck_base_z']
    y_off = landmarks['neck_base'][1]
    nrx, nry = prop['neck_rx'], prop['neck_ry']

    rings = [neck_top_ring]
    for s in (0.28, 0.58, 0.84, 1.0):
        z = _lerp(z_top, z_bot, s)
        flare = 1.0 + 0.24 * (s ** 2.2)
        ring = []
        for th in thetas:
            co = Vector((nrx * flare * math.sin(th), y_off - nry * flare * math.cos(th), z))
            v = bm.verts.new(co)
            vgroup_sets['angelo_torso'].add(v)
            ring.append(v)
        rings.append(ring)

    for i in range(len(rings) - 1):
        r0, r1 = rings[i], rings[i + 1]
        for k in range(N_SEG):
            kn = (k + 1) % N_SEG
            # Downward extrusion: preserve outward winding (r1[k], r1[kn], r0[kn], r0[k])
            f = bm.faces.new((r1[k], r1[kn], r0[kn], r0[k]))
            v0, v1 = i / (len(rings) - 1), (i + 1) / (len(rings) - 1)
            for l_i, lp in enumerate(f.loops):
                lp[uv_layer].uv = _torso_uv(k if l_i in (0, 3) else kn, v1 if l_i in (0, 1) else v0)

    _, cap_inner = cap_ring_with_quad_grid(
        bm, rings[-1], lambda _u, _v, coons: Vector((coons.x, coons.y, z_bot)),
        uv_layer, lambda _co: (0.25, 0.03), reverse=True,
    )
    vgroup_sets['angelo_torso'].update(cap_inner)

    landmarks.update({
        'shoulder_l': [round(prop['shoulder_w'], 6), round(y_off, 6), 0.0],
        'shoulder_r': [round(-prop['shoulder_w'], 6), round(y_off, 6), 0.0],
        'hip_center': [0.0, round(y_off, 6), 0.0],
        'waist_z': 0.0,
        'bust_z': 0.0,
        'crotch_z': 0.0,
        'knee_z': 0.0,
        'ankle_z': 0.0,
        'torso_radii': [round(nrx, 6), round(nry, 6)],
    })


def _attach_arms(bm, torso_rings, shoulder_rows, prop, uv_layer, vgroup_sets, landmarks):
    """Extrude symmetric 12-vert all-quad arms + hands + thumbs from upper torso deltoid patches."""
    r0, r1, r2 = shoulder_rows  # 3 torso rings bounding 2 vertical quad rows
    pose = prop['pose']
    head_h = prop['head_height']
    chibi_t = prop['chibi_t']
    sh_w = prop['shoulder_w']
    sh_z = prop['shoulder_z']
    sh_y = prop['head_ry'] * 0.14

    down_deg = 48.0 if pose == 'A_POSE' else 3.0
    ang = math.radians(down_deg)
    arm_len = (sh_z - prop['crotch_z']) + _lerp(0.28, 0.12, chibi_t) * head_h
    arm_r_base = head_h * _lerp(0.148 if prop['body_type'] == 'FEMALE' else 0.19, 0.142, chibi_t)

    # Profile stations along arm (frac, rx_scale, ry_scale, fwd_bend) — sleek feminine anime taper
    arm_stations = (
        (0.06, 0.96, 0.94, 0.00),   # Soft rounded deltoid cap
        (0.16, 0.80, 0.78, 0.00),   # Upper bicep
        (0.30, 0.72, 0.70, 0.00),   # Mid upper arm
        (0.41, 0.65, 0.63, 0.01),   # Above elbow (joint loop 1)
        (0.45, 0.63, 0.61, 0.02),   # Elbow center (joint loop 2)
        (0.49, 0.65, 0.63, 0.01),   # Below elbow (joint loop 3)
        (0.62, 0.60, 0.58, -0.01),  # Soft forearm curve
        (0.75, 0.48, 0.45, -0.02),  # Slender lower forearm taper
        (0.81, 0.40, 0.34, -0.02),  # Delicate wrist loop 1
        (0.84, 0.39, 0.33, -0.02),  # Delicate wrist loop 2
        (0.89, 0.50, 0.25, -0.02),  # Graceful palm base
        (0.94, 0.48, 0.22, -0.02),  # Knuckles
        (0.98, 0.38, 0.17, -0.02),  # Mid fingers
        (1.00, 0.25, 0.12, -0.02),  # Finger tips (capped with 3x3 quad grid)
    )

    arm_dirs = {}
    elbows = {}
    wrists = {}
    origins = {}
    for side in (1, -1):
        # Left (+X): k in 6..10 (5 verts, 4 edges); Right (-X): exact mirror k in 22..26
        k_seq = (6, 7, 8, 9, 10) if side == 1 else (26, 25, 24, 23, 22)
        patch_verts = {torso_rings[r][k] for r in (r0, r1, r2) for k in k_seq}
        remove_faces = [f for f in bm.faces if all(v in patch_verts for v in f.verts)]
        for f in remove_faces:
            bm.faces.remove(f)
        for inner_k in k_seq[1:-1]:
            iv = torso_rings[r1][inner_k]
            if iv.is_valid and not iv.link_faces:
                bm.verts.remove(iv)

        # Ordered 12-vert boundary loop around shoulder opening (bottom->back->top->front)
        # Note: r0 is TOP ring (higher Z), r2 is BOTTOM ring (lower Z)
        loop = [
            torso_rings[r2][k_seq[0]], torso_rings[r2][k_seq[1]], torso_rings[r2][k_seq[2]],
            torso_rings[r2][k_seq[3]], torso_rings[r2][k_seq[4]],
            torso_rings[r1][k_seq[4]], torso_rings[r0][k_seq[4]],
            torso_rings[r0][k_seq[3]], torso_rings[r0][k_seq[2]], torso_rings[r0][k_seq[1]],
            torso_rings[r0][k_seq[0]], torso_rings[r1][k_seq[0]],
        ]
        origin = sum((v.co for v in loop), Vector()) / len(loop)
        axis = Vector((side * math.cos(ang), 0.0, -math.sin(ang))).normalized()
        up_ax = Vector((side * math.sin(ang), 0.0, math.cos(ang))).normalized()
        fwd_ax = Vector((0.0, -1.0, 0.0))  # Character front (-Y)

        # Measure each boundary vert's angle around the shoulder opening so loft twists 0 deg
        base_angles = []
        for v in loop:
            rel = v.co - origin
            base_angles.append(math.atan2(rel.dot(up_ax), rel.dot(fwd_ax)))

        arm_rings = [loop]
        for s_frac, s_u, s_f, bend in arm_stations:
            dist = s_frac * arm_len
            center = origin + axis * dist + fwd_ax * (bend * arm_len)
            r_u = arm_r_base * s_u
            r_f = arm_r_base * s_f
            ring = []
            for a_ang in base_angles:
                co = center + fwd_ax * (r_f * math.cos(a_ang)) + up_ax * (r_u * math.sin(a_ang))
                # Blend first ring smoothly from torso hole to circular deltoid
                if s_frac < 0.08:
                    idx_v = len(ring)
                    co = (loop[idx_v].co + axis * (0.04 * arm_len)).lerp(co, 0.65)
                nv = bm.verts.new(co)
                vgroup_sets['angelo_arms'].add(nv)
                ring.append(nv)
            arm_rings.append(ring)

        u_off = 0.77 if side == 1 else 0.88
        for i in range(len(arm_rings) - 1):
            ra, rb = arm_rings[i], arm_rings[i + 1]
            v0, v1 = 0.03 + 0.16 * (i / len(arm_stations)), 0.03 + 0.16 * ((i + 1) / len(arm_stations))
            for k in range(12):
                kn = (k + 1) % 12
                quad = (ra[k], ra[kn], rb[kn], rb[k]) if side == 1 else (ra[kn], ra[k], rb[k], rb[kn])
                f = bm.faces.new(quad)
                for l_i, lp in enumerate(f.loops):
                    lp[uv_layer].uv = (u_off + 0.09 * (k / 12.0), v0 if l_i < 2 else v1)

        # Cap fingertips with 3x3 quad grid (12 boundary verts)
        tip_ring = arm_rings[-1]

        def _hand_cap_fn(u, v, coons, _ax=axis, _r=arm_r_base):
            d = math.sin(math.pi * u) * math.sin(math.pi * v)
            return coons + _ax * (_r * 0.28 * d)

        _, cap_in = cap_ring_with_quad_grid(
            bm, tip_ring, _hand_cap_fn, uv_layer,
            lambda _co, _uo=u_off: (_uo + 0.045, 0.19),
            reverse=(side == -1),
        )
        vgroup_sets['angelo_arms'].update(cap_in)

        # Integrated all-quad thumb extruded from front-inner palm (rings 10..12, k around 10,11,0)
        p_rings = (arm_rings[10], arm_rings[11], arm_rings[12])
        tk = (10, 11, 0)
        t_verts = {pr[k] for pr in p_rings for k in tk}
        t_faces = [f for f in bm.faces if all(v in t_verts for v in f.verts)]
        if len(t_faces) == 4:
            for f in t_faces:
                bm.faces.remove(f)
            iv = p_rings[1][tk[1]]
            if iv.is_valid and not iv.link_faces:
                bm.verts.remove(iv)
            t_loop = [
                p_rings[0][tk[0]], p_rings[0][tk[1]], p_rings[0][tk[2]],
                p_rings[1][tk[2]], p_rings[2][tk[2]],
                p_rings[2][tk[1]], p_rings[2][tk[0]], p_rings[1][tk[0]],
            ]
            t_orig = sum((v.co for v in t_loop), Vector()) / len(t_loop)
            t_dir = (fwd_ax * 0.62 + axis * 0.72 - up_ax * 0.14).normalized()
            t_len = arm_len * 0.068
            t_rings = [t_loop]
            for tf, ts in ((0.45, 0.78), (0.85, 0.60), (1.0, 0.42)):
                tr = []
                for v in t_loop:
                    co = t_orig + (v.co - t_orig) * ts + t_dir * (tf * t_len)
                    nv = bm.verts.new(co)
                    vgroup_sets['angelo_arms'].add(nv)
                    tr.append(nv)
                t_rings.append(tr)
            for ti in range(len(t_rings) - 1):
                ta, tb = t_rings[ti], t_rings[ti + 1]
                for k in range(8):
                    kn = (k + 1) % 8
                    quad = (ta[k], ta[kn], tb[kn], tb[k]) if side == 1 else (ta[kn], ta[k], tb[k], tb[kn])
                    f = bm.faces.new(quad)
                    for lp in f.loops:
                        lp[uv_layer].uv = (u_off + 0.045, 0.17)
            _, t_cap = cap_ring_with_quad_grid(
                bm, t_rings[-1],
                lambda u, v, coons, _td=t_dir, _tl=t_len: coons + _td * (_tl * 0.14 * math.sin(math.pi * u) * math.sin(math.pi * v)),
                uv_layer, lambda _co, _uo=u_off: (_uo + 0.045, 0.18),
                reverse=(side == -1),
            )
            vgroup_sets['angelo_arms'].update(t_cap)

        key = 'l' if side == 1 else 'r'
        origins[key] = [round(origin.x, 6), round(origin.y, 6), round(origin.z, 6)]
        arm_dirs[key] = [round(axis.x, 6), round(axis.y, 6), round(axis.z, 6)]
        elbows[key] = [round(v, 6) for v in (origin + axis * (0.45 * arm_len))]
        wrists[key] = [round(v, 6) for v in (origin + axis * (0.83 * arm_len))]

    landmarks.update({
        'shoulder_l': [round(sh_w, 6), round(sh_y, 6), round(sh_z, 6)],
        'shoulder_r': [round(-sh_w, 6), round(sh_y, 6), round(sh_z, 6)],
        'shoulder_origin_l': origins['l'],
        'shoulder_origin_r': origins['r'],
        'arm_radius': round(arm_r_base, 6),
        'elbow_l': elbows['l'],
        'elbow_r': elbows['r'],
        'wrist_l': wrists['l'],
        'wrist_r': wrists['r'],
        'arm_dir_l': arm_dirs['l'],
        'arm_dir_r': arm_dirs['r'],
    })


def _attach_legs(bm, pelvis_ring, prop, uv_layer, vgroup_sets):
    """Split the 32-vert pelvis ring via a 4-quad crotch bridge into two symmetric 16-vert legs + feet."""
    crotch_z = prop['crotch_z']
    knee_z = prop['knee_z']
    ankle_z = prop['ankle_z']
    hip_rx = prop['hip_rx']
    hip_ry = prop['hip_ry']
    chibi_t = prop['chibi_t']
    y_pelvis = prop['head_ry'] * 0.10

    # 3 central crotch bridge vertices forming a graceful V-junction (no boxy Π-arch shelf!)
    c_half = hip_rx * 0.055
    c_z = crotch_z - prop['head_height'] * _lerp(0.068, 0.042, chibi_t)
    c_r = bm.verts.new(Vector((-c_half, y_pelvis + 0.02 * hip_ry, c_z + 0.010 * prop['head_height'])))
    c_0 = bm.verts.new(Vector((0.0, y_pelvis + 0.03 * hip_ry, c_z - 0.006 * prop['head_height'])))
    c_l = bm.verts.new(Vector((c_half, y_pelvis + 0.02 * hip_ry, c_z + 0.010 * prop['head_height'])))
    for cv in (c_r, c_0, c_l):
        vgroup_sets['angelo_torso'].add(cv)
        vgroup_sets['angelo_legs'].add(cv)

    # 4 clean crotch bridge quads connecting front [31, 0, 1] to back [17, 16, 15] (outward downward normals)
    crotch_quads = (
        (pelvis_ring[0], pelvis_ring[31], c_r, c_0),
        (pelvis_ring[1], pelvis_ring[0], c_0, c_l),
        (pelvis_ring[17], pelvis_ring[16], c_0, c_r),
        (pelvis_ring[16], pelvis_ring[15], c_l, c_0),
    )
    for quad in crotch_quads:
        f = bm.faces.new(quad)
        for lp in f.loops:
            lp[uv_layer].uv = (0.25, 0.04)

    # Left 16-vert loop: [1..15, c_l]; Right 16-vert loop: [17..31, c_r]
    left_loop = [pelvis_ring[k] for k in range(1, 16)] + [c_l]
    right_loop = [pelvis_ring[k] for k in range(17, 32)] + [c_r]

    thigh_rx = hip_rx * _lerp(0.47, 0.45, chibi_t)
    thigh_ry = hip_ry * _lerp(0.76, 0.80, chibi_t)
    stance_x = hip_rx * _lerp(0.45, 0.44, chibi_t)
    foot_len = prop['head_height'] * _lerp(0.74, 0.44, chibi_t)

    # Leg downward profile stations: (z, x_center_scale, rx_scale, ry_scale, y_shift)
    # Graceful Genshin/VRM leg S-curve: fuller upper thigh -> slender knee -> sculpted calf -> dainty ankle
    leg_stations = (
        (c_z - 0.04 * crotch_z, 1.00, 0.99, 0.98, 0.000),
        (_lerp(c_z, knee_z, 0.28), 1.03, 0.93, 0.92, -0.008),  # Shapely upper thigh curve
        (_lerp(c_z, knee_z, 0.64), 1.05, 0.71, 0.72, -0.012),  # Lower thigh taper
        (knee_z + 0.06 * crotch_z, 1.06, 0.55, 0.56, -0.014),  # Above knee
        (knee_z, 1.06, 0.51, 0.54, -0.015),                    # Slender contoured knee
        (knee_z - 0.05 * crotch_z, 1.07, 0.50, 0.52, -0.004),  # Below knee hollow
        (_lerp(knee_z, ankle_z, 0.28), 1.09, 0.62, 0.66, 0.018),  # Sculpted anime calf peak
        (_lerp(knee_z, ankle_z, 0.62), 1.11, 0.44, 0.48, 0.012),  # Graceful lower calf taper
        (ankle_z + 0.03 * crotch_z, 1.12, 0.31, 0.35, 0.004),  # Slender upper ankle
        (ankle_z, 1.12, 0.29, 0.34, 0.002),                    # Dainty ankle
        (ankle_z * 0.52, 1.13, 0.34, 0.52, -0.022),            # Curved instep arch & heel
        (ankle_z * 0.22, 1.14, 0.37, 0.66, -0.044),            # Rounded fuller toe-box volume
    )

    for side, start_loop in ((1, left_loop), (-1, right_loop)):
        c_top = sum((v.co for v in start_loop), Vector()) / 16.0
        loop_angles = [math.atan2(v.co.x - c_top.x, -(v.co.y - c_top.y)) for v in start_loop]

        leg_rings = [start_loop]
        for z_s, xs, rxs, rys, ys in leg_stations:
            cx = side * stance_x * xs
            cy = y_pelvis + ys * prop['head_height']
            rx = thigh_rx * rxs
            ry = thigh_ry * rys
            ring = []
            for ang in loop_angles:
                co = Vector((cx + rx * math.sin(ang), cy - ry * math.cos(ang), z_s))
                nv = bm.verts.new(co)
                vgroup_sets['angelo_legs'].add(nv)
                ring.append(nv)
            leg_rings.append(ring)

        # Sleek almond-toe forefoot resting flat at Z = 0.0 (graceful heel-to-toe taper, zero boxy block!)
        fx = side * stance_x * 1.14
        f_rx = thigh_rx * 0.36
        heel_y = y_pelvis + 0.30 * foot_len
        toe_y = y_pelvis - 0.64 * foot_len
        foot_mid_y = 0.5 * (heel_y + toe_y)
        foot_ry = 0.5 * (heel_y - toe_y)

        sole_edge = []
        for ang in loop_angles:
            ca, sa = math.cos(ang), math.sin(ang)
            # Almond toe narrows gently at front tip (ca > 0.6) & sleeks in at heel (ca < 0)
            width_mod = (1.0 - 0.28 * max(0.0, ca - 0.35) ** 1.4) if ca > 0 else (0.74 + 0.26 * (1.0 + ca))
            co = Vector((fx + f_rx * width_mod * sa, foot_mid_y - foot_ry * ca, 0.0))
            nv = bm.verts.new(co)
            vgroup_sets['angelo_legs'].add(nv)
            sole_edge.append(nv)
        leg_rings.append(sole_edge)

        u_off = 0.53 if side == 1 else 0.64
        n_steps = len(leg_rings) - 1
        for i in range(n_steps):
            ra, rb = leg_rings[i], leg_rings[i + 1]
            v0, v1 = 0.03 + 0.16 * (i / n_steps), 0.03 + 0.16 * ((i + 1) / n_steps)
            for k in range(16):
                kn = (k + 1) % 16
                quad = (rb[k], rb[kn], ra[kn], ra[k]) if side == 1 else (rb[k], rb[kn], ra[kn], ra[k])
                f = bm.faces.new(quad)
                for l_i, lp in enumerate(f.loops):
                    lp[uv_layer].uv = (u_off + 0.095 * (k / 16.0), v1 if l_i < 2 else v0)

        _, sole_inner = cap_ring_with_quad_grid(
            bm, sole_edge, lambda _u, _v, coons: Vector((coons.x, coons.y, 0.0)),
            uv_layer, lambda _co, _uo=u_off: (_uo + 0.048, 0.03),
            reverse=True,
        )
        vgroup_sets['angelo_legs'].update(sole_inner)


def build_anime_body(bm, neck_top_ring, prop, uv_layer, vgroup_sets, landmarks):
    """Build full anime body (or neck pedestal for HEAD_ONLY) stitched seamlessly to ``neck_top_ring``."""
    if prop['part'] == 'HEAD_ONLY':
        _build_neck_only(bm, neck_top_ring, prop, uv_layer, vgroup_sets, landmarks)
        return

    thetas = [2.0 * math.pi * k / N_SEG for k in range(N_SEG)]
    thetas = [th if th <= math.pi else th - 2.0 * math.pi for th in thetas]

    z_ntop = neck_top_ring[0].co.z
    z_nbase = prop['neck_base_z']
    z_sh = prop['shoulder_z']
    z_bust = prop['bust_z']
    z_waist = prop['waist_z']
    z_hip = prop['hip_z']
    z_crotch = prop['crotch_z']
    head_h = prop['head_height']
    y_n = prop['head_ry'] * 0.14

    nrx, nry = prop['neck_rx'], prop['neck_ry']
    sh_rx = prop['shoulder_w']
    chest_rx = _lerp(prop['waist_rx'], sh_rx, 0.72)
    chest_ry = _lerp(prop['waist_ry'], prop['hip_ry'], 0.65)
    wrx, wry = prop['waist_rx'], prop['waist_ry']
    hrx, hry = prop['hip_rx'], prop['hip_ry']

    # Torso downward loft specification: (z, rx, ry, y_shift, bust_w, glute_w, clav_w)
    # Rings 4, 5, 6 form the shoulder/armhole opening (r0=4, r1=5, r2=6)
    torso_spec = (
        (_lerp(z_ntop, z_nbase, 0.40), nrx * 0.96, nry * 0.96, y_n, 0.0, 0.0, 0.0),          # 1: slender mid neck
        (_lerp(z_ntop, z_nbase, 0.78), nrx * 1.06, nry * 1.05, y_n, 0.0, 0.0, 0.25),         # 2: gentle lower neck flare
        (z_nbase, _lerp(nrx, sh_rx, 0.38), nry * 1.32, y_n * 0.94, 0.0, 0.0, 0.85),          # 3: soft trapezius/clavicle
        (z_sh, sh_rx * 0.96, chest_ry * 0.88, y_n * 0.85, 0.05, 0.0, 0.9),                   # 4: shoulder top (arm r0)
        (_lerp(z_sh, z_bust, 0.48), sh_rx * 0.98, chest_ry * 1.02, y_n * 0.75, 0.45, 0.0, 0.3),  # 5: upper chest (arm r1)
        (z_bust, chest_rx * 0.95, chest_ry * 1.04, y_n * 0.65, 1.00, 0.0, 0.0),              # 6: bust peak (arm r2)
        (_lerp(z_bust, z_waist, 0.36), chest_rx * 0.85, chest_ry * 0.92, y_n * 0.78, 0.35, 0.0, 0.0),  # 7: underbust
        (_lerp(z_bust, z_waist, 0.72), _lerp(chest_rx, wrx, 0.75), _lerp(chest_ry, wry, 0.78), y_n * 0.92, 0.0, 0.0, 0.0),
        (z_waist, wrx, wry, y_n * 1.02, 0.0, 0.0, 0.0),                                      # 9: slender waist
        (_lerp(z_waist, z_hip, 0.42), _lerp(wrx, hrx, 0.48), _lerp(wry, hry, 0.48), y_n * 0.88, 0.0, 0.25, 0.0),
        (_lerp(z_waist, z_hip, 0.78), _lerp(wrx, hrx, 0.88), _lerp(wry, hry, 0.86), y_n * 0.76, 0.0, 0.78, 0.0),
        (z_hip, hrx, hry, y_n * 0.72, 0.0, 1.00, 0.0),                                       # 12: full hip & glute peak
        (z_crotch, hrx * 0.95, hry * 0.92, y_n * 0.78, 0.0, 0.72, 0.0),                      # 13: pelvis split ring
    )

    torso_rings = [neck_top_ring]
    for z_v, rx, ry, ys, bw, gw, cw in torso_spec:
        ring = []
        for th in thetas:
            co = _torso_point(th, z_v, rx, ry, ys, prop, bw, gw, cw)
            v = bm.verts.new(co)
            vgroup_sets['angelo_torso'].add(v)
            ring.append(v)
        torso_rings.append(ring)

    n_rings = len(torso_rings) - 1
    for i in range(n_rings):
        r0, r1 = torso_rings[i], torso_rings[i + 1]
        v0, v1 = 1.0 - (i / n_rings), 1.0 - ((i + 1) / n_rings)
        for k in range(N_SEG):
            kn = (k + 1) % N_SEG
            f = bm.faces.new((r1[k], r1[kn], r0[kn], r0[k]))
            for l_i, lp in enumerate(f.loops):
                lp[uv_layer].uv = _torso_uv(k if l_i in (0, 3) else kn, v1 if l_i in (0, 1) else v0)

    # Branch all-quad arms from rings (4, 5, 6) and legs from pelvis ring (-1)
    _attach_arms(bm, torso_rings, (4, 5, 6), prop, uv_layer, vgroup_sets, landmarks)
    _attach_legs(bm, torso_rings[-1], prop, uv_layer, vgroup_sets)

    landmarks.update({
        'hip_center': [0.0, round(y_n * 0.75, 6), round(z_hip, 6)],
        'waist_z': round(z_waist, 6),
        'bust_z': round(z_bust, 6),
        'crotch_z': round(z_crotch, 6),
        'knee_z': round(prop['knee_z'], 6),
        'ankle_z': round(prop['ankle_z'], 6),
        'torso_radii': [round(wrx, 6), round(wry, 6)],
        'hip_radii': [round(hrx, 6), round(hry, 6)],
        'chest_radii': [round(chest_rx, 6), round(chest_ry, 6)],
    })
