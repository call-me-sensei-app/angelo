# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bounded fairing of the *built* surface, after root seating, curl and collision offsets.

A strip is a list of equal-width rows of (front index, back index) pairs.
The tip repeats the same vertex across the row. Adjacent sheet strips share
boundary pairs above the split. They must vote on one position at a seam.
"""

import math

from .hair_sculpt_math import v_add, v_dist, v_dot, v_len, v_lerp, v_scale, v_sub
from .hair_sculpt_spec_smooth import polyline_turn_angles_deg
from .refusal_codes import RefusalError

KEY = "silhouette_fairing"
_ZERO = (0.0, 0.0, 0.0)


def settings(scope, inherited=None):
    """A local object replaces its parent. False pins a complete layer or lock."""
    if KEY not in scope:
        return inherited
    value = scope[KEY]
    if value is False:
        return None
    if not isinstance(value, dict) or set(value) - {'max_shift_mm', 'target_turn_deg', 'range_v'}:
        raise RefusalError(f'{KEY} expects false or max_shift_mm with optional target_turn_deg and range_v',
                           code='VALIDATION')
    shift = value.get('max_shift_mm')
    turn = value.get('target_turn_deg', 25.0)
    for field, number, lo, hi in (('max_shift_mm', shift, 0.0, 10.0), ('target_turn_deg', turn, 5.0, 60.0)):
        if type(number) not in (float, int) or not lo <= number <= hi:
            where = scope.get('id') or scope.get('name') or "spec"
            raise RefusalError(f'{where}: {KEY}.{field} must be a number in [{lo}, {hi}]', code='VALIDATION')
    span = value.get('range_v', [0, 1])
    if (not isinstance(span, list) or len(span) != 2
            or any(type(v) not in (float, int) for v in span) or not 0 <= span[0] < span[1] <= 1):
        raise RefusalError(f'{KEY}.range_v needs [start, end] with 0 <= start < end <= 1', code='VALIDATION')
    return shift * 0.001, float(turn), tuple(span)


def lock_strip(groups):
    """Paired surfaces on a closed, tip-collapsed wall."""
    width = len(groups[0]) // 2 if groups else 0
    if width < 2 or len(groups[-1]) != 1 or any(len(row) != 2 * width for row in groups[:-1]):
        raise RefusalError(f'{KEY} needs a thickened lock with one collapsed tip', code='VALIDATION')
    rows = [list(zip(row[:width], row[width:])) for row in groups[:-1]]
    tip = groups[-1][0]
    return rows + [[(tip, tip)] * width]


def sheet_strips(upper_f, upper_b, prong_f, prong_b, tips):
    """Use the loft's actual indices, including the common split row."""
    strips = []
    for k, (front, back, tip) in enumerate(zip(prong_f, prong_b, tips)):
        width = len(front[0])
        start = k * (width - 1)
        cols = slice(start, start + width)
        rows = [list(zip(f[cols], b[cols])) for f, b in zip(upper_f[:-1], upper_b[:-1])]
        rows.extend(list(zip(f, b)) for f, b in zip(front, back))
        strips.append(rows + [[(tip, tip)] * width])
    return strips


def _average(points):
    total = _ZERO
    for p in points:
        total = v_add(total, p)
    return v_scale(total, 1.0 / len(points))


def _bend_step(a, b, c, limit, pin_left, pin_right):
    """Project a three-point turn onto the angle limit along its gradient.

    Sharing the correction with the shoulders of the bend keeps a curl round
    without dragging only its apex inwards. Unevenly spaced rings need the
    inverse segment lengths in the gradient, particularly near a tip.
    """
    left, right = v_sub(b, a), v_sub(c, b)
    l1, l2 = v_len(left), v_len(right)
    if min(l1, l2) <= 1e-8:
        return None
    u, v = v_scale(left, 1 / l1), v_scale(right, 1 / l2)
    dot = max(-1.0, v_dot(u, v))
    if dot >= limit:
        return None
    da = v_scale(v_sub(v_scale(u, dot), v), 1 / l1)
    dc = v_scale(v_sub(u, v_scale(v, dot)), 1 / l2)
    db = v_scale(v_add(da, dc), -1.0)
    if pin_left:
        da = _ZERO
    if pin_right:
        dc = _ZERO
    # Favor rounding the apex over moving its shoulders. Full opposing
    # corrections would cancel through a run of similarly tight turns.
    share = 0.35
    norm = v_dot(db, db) + share * (v_dot(da, da) + v_dot(dc, dc))
    da, dc = v_scale(da, share), v_scale(dc, share)
    if norm < 1e-14:
        return None
    step = (math.acos(dot) - math.acos(limit)) * math.sqrt(1 - dot * dot) / norm
    return tuple(v_scale(g, step) for g in (da, db, dc))


def _corrections(points, limit):
    shifts = [_ZERO] * len(points)
    for i in range(1, len(points) - 1):
        move = _bend_step(points[i - 1], points[i], points[i + 1], limit, i == 1, i == len(points) - 2)
        if move:
            for j, shift in enumerate(move, start=i - 1):
                shifts[j] = v_add(shifts[j], shift)
    return shifts


def fair_strips(vertices, strips, max_shift_m, target_turn_deg, range_v=(0.0, 1.0)):
    """Relax longitudinal bends, retaining root, tips and each front/back offset.

    Simultaneous updates avoid a sweep-direction bias. The travel limit is
    relative to the initial mesh, not a per-pass allowance.
    """
    if not max_shift_m:
        return list(vertices)
    # Solve only inside the requested open interval. Bordering rings
    # are fixed endpoints, including the root and collapsed tip.
    active = []
    for strip in strips:
        n = len(strip) - 1
        interior = [i for i in range(1, n) if range_v[0] < i / n < range_v[1]]
        if interior:
            active.append(strip[interior[0] - 1:interior[-1] + 2])
    pairs = {pair for strip in active for row in strip for pair in row}
    original = {(a, b): v_lerp(vertices[a], vertices[b], 0.5) for a, b in pairs}
    current = original.copy()
    limit = math.cos(math.radians(target_turn_deg))
    for _ in range(24):
        votes = {}
        for strip in active:
            rows = [[current[pair] for pair in row] for row in strip]
            centers = [_average(row) for row in rows]
            spine = _corrections(centers, limit)
            rails = [_corrections(column, limit) for column in zip(*rows)]
            for i in range(1, len(rows) - 1):
                shifts = [rail[i] for rail in rails]
                common = v_lerp(spine[i], _average(shifts), 0.5)
                for pair, shift in zip(strip[i], shifts):
                    votes.setdefault(pair, []).append(v_scale(v_lerp(shift, common, 0.40), 0.55))
        largest = 0.0
        for pair, choices in votes.items():
            point = current[pair]
            delta = v_sub(v_add(point, _average(choices)), original[pair])
            distance = v_len(delta)
            if distance > max_shift_m:
                delta = v_scale(delta, max_shift_m / distance)
            current[pair] = v_add(original[pair], delta)
            largest = max(largest, v_dist(current[pair], point))
        if largest < 1e-7:
            break

    result = list(vertices)
    for (a, b), point in current.items():
        shift = v_sub(point, original[a, b])
        result[a] = v_add(vertices[a], shift)
        result[b] = v_add(vertices[b], shift)
    return result


def bends(vertices, strips):
    """Measure actual centerlines and both edges through each collapsed tip."""
    rows = []
    for i, strip in enumerate(strips):
        pairs = [[v_lerp(vertices[a], vertices[b], 0.5) for a, b in row] for row in strip]
        center = [_average(row) for row in pairs]
        turns = polyline_turn_angles_deg(center)
        edges = [polyline_turn_angles_deg([row[j] for row in pairs]) for j in (0, -1)]
        # Match the lock audit's wide root-edge exception, but include the tip segment.
        peak, ring, rail = max(((a, j + 1, label)
                               for label, angles in zip(('center', 'left', 'right'), [turns] + edges)
                               for j, a in enumerate(angles) if label == 'center' or j > 0),
                              default=(0.0, 0, 'center'))
        rows.append({'strand': i, 'turn_deg': round(peak, 2), 'ring': ring, 'rail': rail,
                     'v': round(ring / (len(strip) - 1), 5)})
    return rows


def validate_scope(spec, infer_mode):
    """Check each override before creating any datablocks, including disabled layers."""
    global_config = settings(spec)
    cells = 0
    for layer in spec['layers']:
        layer_config = settings(layer, global_config)
        for lock in layer.get('locks', ()):
            if settings(lock, layer_config) is None:
                continue
            count = lock.get('samples_v', layer.get('samples_v', 18))
            columns = lock.get('subdiv_u', layer.get('subdiv_u', 2))
            mode = infer_mode(lock)
            sheet = lock['strands'] if mode == 'sculpted_sheet' else None
            thickness = lock.get('thickness_mm', layer.get('thickness_mm', 3.5))
            variable = mode == 'spline_3d' and isinstance(lock.get('thicknesses_mm'), list) and lock['thicknesses_mm']
            if not variable and (type(thickness) not in (int, float) or not thickness > 0.001):
                raise RefusalError(f"{lock['id']}: {KEY} requires thickness_mm > 0.001", code='VALIDATION')
            if type(count) is not int or not 4 <= count <= 64:
                raise RefusalError(f"{lock['id']}: {KEY} needs 4–64 samples_v", code='VALIDATION')
            if sheet and (type(columns) is not int or not 2 <= columns <= 16 or len(sheet) > 64):
                raise RefusalError(f"{lock['id']}: {KEY} needs 2–16 subdiv_u and at most 64 strands", code='VALIDATION')
            cells += max(count, 8) * (len(sheet) * (columns + 1) if sheet else 5)
            if cells > 32768:
                raise RefusalError(f'{KEY} exceeds 32768 sections × columns. Reduce samples_v or disable on layers.',
                                   code='VALIDATION')


def _guard_surface(bm, original, proposed, strips, anatomy, clearance_m, before):
    """Limit the pairs of a risky face locally, falling back to the cleared input.

    Full meshes are tiny relative to the anatomy. Only changed vertices need
    nearest-point queries. BVH triangle checks also catch chords passing through
    a thin ear when all three corners are clear.
    """
    from mathutils.bvhtree import BVHTree

    pairs = {v: pair for strip in strips for row in strip for pair in row for v in pair}
    bm.faces.ensure_lookup_table()
    bm.normal_update()
    normals = [f.normal.copy() for f in bm.faces]
    trees = getattr(anatomy, 'trees', (anatomy,)) if anatomy is not None else ()
    weights = [1.0 if a != b else 0.0 for a, b in zip(original, proposed)]
    reasons = set()
    for _ in range(12):
        unsafe = set()
        for v, a, b, w in zip(bm.verts, original, proposed, weights):
            v.co = v_lerp(a, b, w)
            if w and anatomy is not None:
                point, normal, _, _ = anatomy.find_nearest(v.co)
                if point is not None and (v.co - point).dot(normal) < clearance_m:
                    reasons.add('clearance')
                    unsafe.add(v.index)
        bm.normal_update()
        for n, face in zip(normals, bm.faces):
            if n.length_squared > 0 and face.normal.dot(n) <= 0:
                reasons.add('face reversal')
                unsafe.update(v.index for v in face.verts)
        if trees:
            tree = BVHTree.FromBMesh(bm)
            for other in trees:
                for fi, _ in tree.overlap(other):
                    reasons.add('anatomy')
                    unsafe.update(v.index for v in bm.faces[fi].verts)
        if not unsafe:
            # Local back-off can otherwise introduce a sharper kink a row away.
            for old, new in zip(before, bends([tuple(v.co) for v in bm.verts], strips)):
                if new['turn_deg'] > old['turn_deg']:
                    reasons.add('sharper turn')
                    strip = strips[new['strand']]
                    ring = new['ring']
                    unsafe.update(v for row in strip[ring - 1:ring + 2] for pair in row for v in pair)
        if not unsafe:
            return sorted(reasons)
        for a, b in {pairs[i] for i in unsafe}:
            weights[a] = weights[b] = weights[a] * 0.5 if weights[a] > 0.25 else 0.0
    for v, co in zip(bm.verts, original):
        v.co = co
    bm.normal_update()
    return sorted(reasons | {'restored'})


def finish(bm, config, strips, anatomy, clearance_m):
    """Apply bounded shifts in world space and measure the actual result."""
    bm.verts.index_update()
    original = [tuple(v.co) for v in bm.verts]
    limit, target, span = config
    before = bends(original, strips)
    proposed = fair_strips(original, strips, limit, target, span)
    reasons, final, after = [], original, before
    if proposed != original:
        reasons = _guard_surface(bm, original, proposed, strips, anatomy, clearance_m, before)
        final = [tuple(v.co) for v in bm.verts]
        after = bends(final, strips)
    return {
        'max_shift_mm': round(max(v_dist(a, b) for a, b in zip(original, final)) * 1000, 4),
        'budget_mm': limit * 1000, 'target_turn_deg': target, 'range_v': list(span), 'limited_by': reasons,
        'before': before, 'after': after,
    }


def summarize(records):
    """Small model-facing receipt. Full per-strand diagnostics stay in the review JSON."""
    measurements = []
    limits = []
    for record in records:
        report = record.get('fairing')
        if not report:
            continue
        limits.append(report['max_shift_mm'])
        for old, new in zip(report['before'], report['after']):
            measurements.append({
                'id': record['id'], 'layer': record['layer'], **new,
                'before_deg': old['turn_deg'], 'limited_by': report['limited_by'],
            })
    if not measurements:
        return None
    measurements.sort(key=lambda item: -item['turn_deg'])
    return {
        'locks': len(limits), 'strands': len(measurements), 'max_shift_mm': max(limits),
        'worst_before_deg': max(m['before_deg'] for m in measurements),
        'worst_after_deg': measurements[0]['turn_deg'], 'worst': measurements[:6],
    }
