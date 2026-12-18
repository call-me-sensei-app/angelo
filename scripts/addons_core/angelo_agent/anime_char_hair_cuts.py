# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Head-relative silhouette sheets, short growth patterns and user-authored locks."""

import math

from mathutils import Vector

from .anime_char_common import _lerp, _smoothstep
from .anime_char_hair_parts import head_shell_point


def _sheet(bm, uv, weights, columns, sample):
    """Closed quad patch with independent front/back skins and strand-aligned UVs."""
    rows = 20
    coords = {}

    def quad(a, b, c, d):
        face = bm.faces.new((a, b, c, d))
        for loop in face.loops:
            loop[uv].uv = coords[loop.vert]

    previous = None
    for j in range(rows + 1):
        t = j / rows
        row = []
        for i in range(columns + 1):
            u = i / columns
            outer, inner = sample(u, t)
            pair = bm.verts.new(outer), bm.verts.new(inner)
            for v in pair:
                coords[v] = (u, t)
                weights.append((v, t))
            row.append(pair)
            if i and j:
                a, b = previous[i - 1], previous[i]
                c, d = row[i], row[i - 1]
                quad(a[0], b[0], c[0], d[0])
                quad(d[1], c[1], b[1], a[1])
            if i and j in (0, rows):
                a, b = row[i - 1], pair
                quad(a[0], a[1], b[1], b[0])
            if j and i in (0, columns):
                a, b = previous[i], pair
                quad(a[0], a[1], b[1], b[0])
        previous = row


def build_cut_sheet(bm, lm, params, uv, groups, strand, rings, *, fringe):
    """Round the crown, carry volume past the ears and roll the hem back in.

    Sample a continuous hem across locks. An eye-covering sweep has a separate
    edge function, so changing the back length never moves the eye opening.
    """
    center = Vector(lm['head_center'])
    rx, ry, rz = lm['head_radii']
    vol = params['volume']
    pad = params['clearance_mm'] * 0.001
    left = params['bangs'] == 'COVER_LEFT'
    covered, open_eye = ('l', 'r') if left else ('r', 'l')
    sign = 1 if left else -1
    eye_h = lm['eye_size'][1]
    count = min(24, max(8, params['strand_count'] // 2))
    locks = 9 if fringe else count
    phase = (params['seed'] % 101) * 0.062

    def sample(u, t):
        # Offset the part toward the exposed eye. Limit shear near the temples.
        wave = math.sin(4 * math.pi * u + phase)
        flow = u + (0.014 * wave + 0.035 * params['curl']) * math.sin(math.pi * u) * math.sin(math.pi * t)
        ridge = 0.5 - 0.5 * math.cos(math.tau * locks * u)
        tip = ridge ** 1.7 * (0.7 + 0.3 * math.sin(17 * math.pi * u + phase))
        if fringe:
            theta = _lerp(-0.99, 0.99, flow) - 0.30 * math.sin(math.pi * u) * (1 - t)
            theta *= sign
            high = lm['brow_' + open_eye][2] + 0.12 * eye_h
            low = lm['eye_' + covered][2] - 0.67 * eye_h
            hem = _lerp(high, low, _smoothstep(0.32, 0.57, u))
            hem -= eye_h * (0.46 * tip + 0.14 * wave + 1.25 * _smoothstep(0.80, 1, u))
            hem = _lerp(center.z + 0.67 * rz, hem, params['fringe_length'])
        else:
            theta = _lerp(0.83, math.tau - 0.83, flow)
            # Length 1 reaches the jaw, with a slightly raised nape.
            hem = _lerp(center.z + 0.78 * rz, lm['chin'][2], params['length'])
            hem += rz * (0.13 * math.sin(math.pi * u) - 0.067 * tip + 0.019 * wave)
        end = (hem - center.z) / rz
        # Uniform arc spacing on the dome, then a tangent continuation below the equator.
        extent = math.acos(max(0, min(0.99, end))) + max(0, -end)
        arc = _lerp(0.055, extent, t)
        radius = math.sin(min(math.pi / 2, arc))
        below = max(0, arc - math.pi / 2)
        z = math.cos(min(math.pi / 2, arc)) - below
        roll = _smoothstep(0.7, 1, t) * _smoothstep(0.0, 0.55, below)
        lift = (0.17 if fringe else 0.14) + 0.045 * ridge + 0.012 * wave
        lift *= _lerp(0.32, 1, _smoothstep(0, 0.28, t))
        depth = pad + rx * vol * (lift - 0.11 * roll + 0.07 * params['curl'] * t * t)
        radial = Vector((math.sin(theta), -math.cos(theta), 0))
        normal = radial * radius + Vector((0, 0, max(0, z)))
        pos = center + Vector((rx * radial.x * radius, ry * radial.y * radius, rz * z))
        thickness = rx * vol * _lerp(0.095, 0.026, t ** 3)
        return pos + normal * depth, pos + normal * (depth - thickness)

    weights = groups['bangs' if fringe else 'back']
    _sheet(bm, uv, weights, locks * 5, sample)

    # Offset and taper a second set of fine locks over the solid mass. Their
    # ends follow the same contour, including the opening above the visible eye.
    for k in range(locks):
        u = (k + 0.5) / locks
        drift = 0.36 * math.sin(11 * u + phase) / locks
        delta = 0.025 + 0.035 * math.sin(21 * u + phase)
        path = []
        for j in range(15):
            t = j / 14
            pos, inside = sample(u + drift * t, t)
            normal = (pos - inside).normalized()
            pos += normal * rx * vol * (0.016 * math.sin(t * math.pi) + 0.009 * t)
            pos.z -= rz * delta * t ** 6
            path.append(pos)
        width = (1.75 if fringe else 3.9) * rx * vol / locks
        strand(bm, path, width, 0.060 * rx * vol, uv, root_taper=0.15, tip_taper=0.11,
               bone_vset=weights, ref_center=center, ring_list=rings)


def build_short_growth(bm, lm, params, rng, uv, groups, strand, rings):
    """Overlapping scalp arcs. The nape and temple edges stop independently of the crown."""
    style = params['back_style']
    if style == 'BUZZ':
        return
    hc = Vector(lm['head_center'])
    rx, ry, rz = lm['head_radii']
    volume = params['volume']
    pad = params['clearance_mm'] * 0.001 + 0.045 * rx * volume
    count = params['strand_count']
    curly = style == 'CURLY_TOP'
    spiky = style == 'SPIKY_SHONEN'
    for level, density in enumerate((1, 0.85, 0.60)):
        n = max(6, round(density * count))
        for i in range(n):
            theta = math.tau * (i + 0.5 * (level % 2) + rng.uniform(-0.14, 0.14)) / n
            front = math.cos(theta)
            temple = math.exp(-((front + 0.31) / 0.35) ** 2)
            above_ear = _smoothstep(-0.79, -0.36, front)
            edge = _lerp(-0.65, 0.08, above_ear) + 0.26 * temple
            if params['bangs'] != 'NONE':
                edge += 0.48 * _smoothstep(0.3, 0.85, front)
            start = (0.98, 1.34, 1.54)[level] + rng.uniform(-0.07, 0.07)
            end = _lerp(edge, 1.4, level * 0.26) + rng.uniform(-0.11, 0.11)
            end = max(-0.76, start - (start - end) * params['length'])
            if spiky and level:
                # Stagger roots across the dome. Lifting only the pole produces
                # an isolated tuft surrounded by a visible horizontal seam.
                start = rng.uniform(0.64, 1.11) if level == 1 else rng.uniform(1.04, 1.52)
                end = start - rng.uniform(0.12, 0.55) * params['length']
            # Keep sideburns close while lifting the second and third layers.
            lift = (0.10, 0.38, 0.53)[level] if spiky else (0.02, 0.09, 0.14)[level]
            lift *= volume * rng.uniform(0.65, 1.22) * params['length']
            sweep = rng.uniform(-0.1, 0.1) + (0 if spiky else 0.30 * front)
            start_phase = rng.uniform(-math.pi, math.pi)
            path = []
            steps = 21 if curly else 10
            for j in range(steps + 1):
                t = j / steps
                bend = math.sin(math.pi * t)
                angle = theta + sweep * (t - 0.35) + 0.15 * params['curl'] * bend
                phi = _lerp(start, end, t)
                height = lift * (t ** 1.6) + volume * (0.05 + level * 0.05) * bend
                if spiky and level:
                    height = lift * t + 0.07 * bend
                    phi += 0.11 * bend
                if curly:
                    phase = start_phase + math.tau * (1.65 + 0.6 * params['curl']) * t
                    angle += 0.11 * math.sin(phase) * bend
                    height += (0.11 + 0.09 * math.cos(phase)) * bend
                    phi += 0.065 * math.cos(phase) * bend
                path.append(head_shell_point(hc, rx, ry, rz, angle, phi, pad + height * rx))
            thickness = rx * volume * (0.21 if curly else 0.16)
            width = rx * volume * min(0.64, (6.8 if curly else 10.8) / count)
            if spiky and level:
                width *= 1.17
                thickness *= 1.6
            strand(bm, path, width, thickness, uv, v_start=0.08 * level, root_taper=0.47,
                   tip_taper=0.32 if curly else 0.045, bone_vset=groups['bangs' if front > 0.65 else 'back'],
                   ref_center=hc, ring_list=rings, roll=0.0)


def build_guides(bm, lm, params, uv, groups, strand, rings):
    """Keep authored changes of direction, including braids, loops and upward locks."""
    hc = Vector(lm['head_center'])
    radii = lm['head_radii']
    for guide in params['guides']:
        path = [hc + Vector(tuple(x * r for x, r in zip(p, radii))) for p in guide['points']]
        strand(bm, path, radii[0] * guide['width'], radii[0] * guide['thickness'], uv,
               root_taper=0.84, tip_taper=guide['tip'], bone_vset=groups[guide['region']],
               ref_center=hc, ring_list=rings, roll=math.radians(guide['roll']))
