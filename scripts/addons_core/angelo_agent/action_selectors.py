# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Axis- and bound-relative semantic face and edge selectors (no bpy dependency).

Owns closed selector schemas, cross-field validation and pure-math evaluation
over Blender Mesh/BMesh objects (and duck-typed host test fixtures). Tolerances
combine relative span, float32 ULP precision and distinct-level capping so
selections stay exact even at large local coordinate offsets.
"""

import math
from .action_schema_types import (
    MAX_EDGES, MAX_FACES, array, boolean, enum, integer, nullable, number, obj, vector,
)
from .refusal_codes import RefusalError

AXES = ('X', 'Y', 'Z')
AXIS_INDEX = {'X': 0, 'Y': 1, 'Z': 2}

# Matches Blender / view_framing directional conventions in object local space.
NORMAL_PRESETS = {
    'TOP': (0.0, 0.0, 1.0),
    'BOTTOM': (0.0, 0.0, -1.0),
    'FRONT': (0.0, -1.0, 0.0),
    'BACK': (0.0, 1.0, 0.0),
    'LEFT': (-1.0, 0.0, 0.0),
    'RIGHT': (1.0, 0.0, 0.0),
}
BOUND_PRESETS = {
    'MAX_Z': (2, True), 'MIN_Z': (2, False),
    'MAX_X': (0, True), 'MIN_X': (0, False),
    'MAX_Y': (1, True), 'MIN_Y': (1, False),
}
FACE_PRESETS = tuple(NORMAL_PRESETS) + ('SIDES',) + tuple(BOUND_PRESETS)
EDGE_PRESETS = ('VERTICAL', 'HORIZONTAL', 'TOP_RIM', 'BOTTOM_RIM', 'OUTER_RIM')

FACE_SELECTOR_INNER = obj({
    'normal': nullable(vector(limit=1)),
    'normal_angle': number(0, math.pi, math.pi / 6),
    'material_index': nullable(integer(0, 31)),
    'face_set': nullable(integer(0, 1000000)),
    'area_min': number(0, 10000000000, 0),
    'area_max': number(0, 10000000000, 10000000000),
    'preset': nullable(enum(FACE_PRESETS)),
    'coord_axis': nullable(enum(AXES)),
    'coord_min': nullable(number(-100000, 100000)),
    'coord_max': nullable(number(-100000, 100000)),
    'coord_min_exclusive': boolean(False),
    'coord_max_exclusive': boolean(False),
})
FACE_SELECTOR = nullable(FACE_SELECTOR_INNER)

EDGE_SELECTOR_INNER = obj({
    'angle_min': number(0, math.pi, 0),
    'angle_max': number(0, math.pi, math.pi),
    'boundary': enum(['ANY', 'ONLY', 'EXCLUDE'], 'ANY'),
    'sharp': nullable({'type': 'boolean'}),
    'preset': nullable(enum(EDGE_PRESETS)),
    'between_faces': nullable(array(FACE_SELECTOR_INNER, 2, 2)),
})
EDGE_SELECTOR = nullable(EDGE_SELECTOR_INNER)

SELECTION_OVER = (
    "The rule-based %s selector matched more than %s %s, the typed programs' mesh limit; narrow it "
    "(%s) or edit with angelo_execute_python"
)


def _ulp32(coord):
    a = abs(float(coord))
    if a == 0.0 or not math.isfinite(a):
        return 0.0
    return math.ldexp(1.0, int(math.floor(math.log2(a))) - 23)


def bound_epsilon(span, coord=0.0, *, nearest_gap=None):
    """Relative + float32-ULP + absolute floor tolerance, capped to keep distinct levels separate."""
    base = max(1e-6 * max(float(span), 0.0), 0.5 * _ulp32(coord), 1e-7)
    if nearest_gap is not None and nearest_gap > 0.0:
        return min(base, 0.4 * nearest_gap)
    return base


def _nearest_distinct_gap(values, target, span):
    """Distance from ``target`` to the closest distinct coordinate level (above float32 coplanar noise)."""
    floor = max(1e-7, 1e-6 * max(float(span), 0.0))
    gap = None
    for v in values:
        diff = abs(v - target)
        if diff > floor and (gap is None or diff < gap):
            gap = diff
    return gap


def validate_face_selector(selector, face_indices=()):
    """Cross-field validation and unit-normal canonicalization for a face selector."""
    if selector is None:
        return
    if face_indices or selector['area_min'] > selector['area_max']:
        raise ValueError('Choose indexes or one valid rule-based face selector, not both')
    if selector['normal'] is not None:
        length = math.sqrt(sum(value * value for value in selector['normal']))
        if length < 1e-6:
            raise ValueError('Face selector normal must be nonzero')
        selector['normal'] = [value / length for value in selector['normal']]
    c_axis, c_min, c_max = selector.get('coord_axis'), selector.get('coord_min'), selector.get('coord_max')
    if c_axis is None and (c_min is not None or c_max is not None):
        raise ValueError('Face selector coord_min/coord_max requires coord_axis')
    if c_axis is not None and c_min is None and c_max is None:
        raise ValueError('Face selector coord_axis requires coord_min or coord_max')
    if c_min is not None and c_max is not None:
        if c_min > c_max:
            raise ValueError('Face selector coord_min cannot exceed coord_max')
        if c_min == c_max and (selector.get('coord_min_exclusive') or selector.get('coord_max_exclusive')):
            raise ValueError('Strict coordinate bounds cannot form an empty interval')


def validate_edge_selector(selector, edge_indices=()):
    """Cross-field validation for an edge selector and any nested between_faces rules."""
    if selector is None:
        return
    if edge_indices or selector['angle_min'] > selector['angle_max']:
        raise ValueError('Choose indexes or one valid rule-based edge selector, not both')
    pair = selector.get('between_faces')
    if pair is not None:
        if len(pair) != 2:
            raise ValueError('Edge selector between_faces requires exactly two face selectors')
        validate_face_selector(pair[0])
        validate_face_selector(pair[1])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _face_center(face):
    calc = getattr(face, 'calc_center_median', None)
    if callable(calc):
        c = calc()
        return (float(c[0]), float(c[1]), float(c[2]))
    c = face.center
    return (float(c[0]), float(c[1]), float(c[2]))


def _face_area(face):
    calc = getattr(face, 'calc_area', None)
    return float(calc()) if callable(calc) else float(face.area)


def _face_normal(face):
    n = face.normal
    return (float(n[0]), float(n[1]), float(n[2]))


def _coord_spans(verts, centers):
    if verts:
        xs = [float(v.co[0]) for v in verts]
        ys = [float(v.co[1]) for v in verts]
        zs = [float(v.co[2]) for v in verts]
        return (max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs))
    if centers:
        xs = [c[0] for c in centers]
        ys = [c[1] for c in centers]
        zs = [c[2] for c in centers]
        return (max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs))
    return (0.0, 0.0, 0.0)


def _match_faces_generic(faces, verts, selector, face_set_reader=None, *, max_faces=MAX_FACES, require_nonempty=True):
    """Evaluate a canonical face_selector over Mesh polygons or BMesh faces."""
    face_list = list(faces)
    if not face_list:
        if require_nonempty:
            raise RefusalError('Rule-based face selector matched no staged faces', code='VALIDATION')
        return []
    preset = selector.get('preset')
    c_axis = selector.get('coord_axis')
    c_min, c_max = selector.get('coord_min'), selector.get('coord_max')
    c_min_excl = bool(selector.get('coord_min_exclusive', False))
    c_max_excl = bool(selector.get('coord_max_exclusive', False))
    needs_centers = preset in BOUND_PRESETS or c_axis is not None
    centers = [_face_center(face) for face in face_list] if needs_centers else None
    spans = _coord_spans(verts, centers) if needs_centers else (0.0, 0.0, 0.0)

    bound_axis = bound_target = bound_is_max = bound_eps = None
    if preset in BOUND_PRESETS:
        bound_axis, bound_is_max = BOUND_PRESETS[preset]
        vals = [c[bound_axis] for c in centers]
        bound_target = max(vals) if bound_is_max else min(vals)
        gap = _nearest_distinct_gap(vals, bound_target, spans[bound_axis])
        bound_eps = bound_epsilon(spans[bound_axis], bound_target, nearest_gap=gap)

    c_idx = AXIS_INDEX[c_axis] if c_axis is not None else None
    c_min_eps = bound_epsilon(spans[c_idx], c_min) if c_idx is not None and c_min is not None else 0.0
    c_max_eps = bound_epsilon(spans[c_idx], c_max) if c_idx is not None and c_max is not None else 0.0

    normal = tuple(selector['normal']) if selector['normal'] is not None else None
    angle = selector['normal_angle']
    cos_thresh = math.cos(angle) - 1e-7
    sides_sin = math.sin(min(angle, math.pi / 2.0)) + 1e-7
    preset_normal = NORMAL_PRESETS.get(preset)
    mat_idx = selector['material_index']
    face_set = selector['face_set']
    area_min, area_max = selector['area_min'], selector['area_max']

    selected = []
    for idx, face in enumerate(face_list):
        if normal is not None or preset_normal is not None or preset == 'SIDES':
            fn = _face_normal(face)
            if normal is not None and _dot(fn, normal) < cos_thresh:
                continue
            if preset_normal is not None and _dot(fn, preset_normal) < cos_thresh:
                continue
            if preset == 'SIDES' and abs(fn[2]) > sides_sin:
                continue
        if mat_idx is not None and face.material_index != mat_idx:
            continue
        if face_set is not None and face_set_reader(face) != face_set:
            continue
        area = _face_area(face)
        if not area_min <= area <= area_max:
            continue
        if bound_axis is not None:
            val = centers[idx][bound_axis]
            if bound_is_max and val < bound_target - bound_eps:
                continue
            if not bound_is_max and val > bound_target + bound_eps:
                continue
        if c_idx is not None:
            val = centers[idx][c_idx]
            if c_min is not None:
                if c_min_excl:
                    if val <= c_min + c_min_eps:
                        continue
                elif val < c_min - c_min_eps:
                    continue
            if c_max is not None:
                if c_max_excl:
                    if val >= c_max - c_max_eps:
                        continue
                elif val > c_max + c_max_eps:
                    continue
        selected.append(face)
        if len(selected) > max_faces:
            raise RefusalError(
                SELECTION_OVER % ('face', format(max_faces, ','), 'faces',
                                  'preset, coord range, normal_angle, material_index, face_set or area range'),
                code='LIMIT_EXCEEDED',
            )
    if require_nonempty and not selected:
        raise RefusalError('Rule-based face selector matched no staged faces', code='VALIDATION')
    return selected


def select_faces(mesh, selector, max_faces=MAX_FACES):
    """Evaluate a canonical face_selector over a Blender Mesh (or duck-typed mesh)."""
    reader = None
    if selector['face_set'] is not None:
        face_sets = mesh.attributes.get('.sculpt_face_set')
        if face_sets is None or face_sets.domain != 'FACE' or face_sets.data_type != 'INT':
            raise RefusalError('Face-set selector requires the staged integer FACE .sculpt_face_set attribute',
                               code='VALIDATION')
        data = face_sets.data
        reader = lambda face: data[face.index].value
    return _match_faces_generic(mesh.polygons, mesh.vertices, selector, reader, max_faces=max_faces)


def select_bm_faces(bm, selector):
    """Evaluate a canonical face_selector over a BMesh, returning a set of matching BMFaces."""
    reader = None
    if selector['face_set'] is not None:
        face_sets = bm.faces.layers.int.get('.sculpt_face_set')
        if face_sets is None:
            raise RefusalError('Face-set selector requires the staged integer FACE .sculpt_face_set attribute',
                               code='VALIDATION')
        reader = lambda face: face[face_sets]
    matched = _match_faces_generic(bm.faces, bm.verts, selector, reader, max_faces=MAX_FACES, require_nonempty=False)
    return set(matched)


def _point_in_poly_2d(px, py, poly):
    inside = False
    n = len(poly)
    for i in range(n):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % n]
        if (y0 > py) != (y1 > py):
            if px < x0 + (py - y0) * (x1 - x0) / (y1 - y0):
                inside = not inside
    return inside


def _poly_abs_area_2d(poly):
    n = len(poly)
    if n < 3:
        return 0.0
    return abs(0.5 * sum(poly[i][0] * poly[(i + 1) % n][1] - poly[(i + 1) % n][0] * poly[i][1] for i in range(n)))


def _exterior_edges_from_loops(boundary_edges):
    """Trace 2D XY loops from ``boundary_edges`` and return the edges belonging to depth-0 exterior loops."""
    if not boundary_edges:
        return set()
    adj = {}
    for edge in boundary_edges:
        v0, v1 = edge.verts[0], edge.verts[1]
        adj.setdefault(v0, []).append((edge, v1))
        adj.setdefault(v1, []).append((edge, v0))
    used = set()
    loops = []  # (poly_2d, edge_list)
    for seed in boundary_edges:
        if seed in used:
            continue
        used.add(seed)
        v0, v1 = seed.verts[0], seed.verts[1]
        verts = [v0, v1]
        edge_list = [seed]
        cur = v1
        while cur is not v0:
            nxt = None
            for cand_e, cand_v in adj.get(cur, ()):
                if cand_e not in used:
                    nxt = (cand_e, cand_v)
                    break
            if nxt is None:
                break
            used.add(nxt[0])
            edge_list.append(nxt[0])
            verts.append(nxt[1])
            cur = nxt[1]
        if cur is v0 and len(verts) >= 4:
            verts.pop()
        poly = [(float(v.co[0]), float(v.co[1])) for v in verts]
        loops.append((poly, edge_list))
    areas = [_poly_abs_area_2d(poly) for poly, _ in loops]
    outer = set()
    for i, (poly, edge_list) in enumerate(loops):
        if not poly:
            continue
        px, py = poly[0]
        depth = 0
        for j, (other, _) in enumerate(loops):
            if i == j or areas[j] <= areas[i] + 1e-12 or len(other) < 3:
                continue
            if _point_in_poly_2d(px, py, other):
                depth += 1
        if depth % 2 == 0:
            outer.update(edge_list)
    return outer


def _compute_outer_rim_edges(edges, is_flat_2d):
    """O(E) exterior XY rim detection supporting concave plates, multiple islands, pipes, and folded caps."""
    if is_flat_2d:
        return _exterior_edges_from_loops([e for e in edges if e.is_boundary])
    # Collect boundary edges of upward-facing and downward-facing face sheets separately:
    # interior folds on a pitched/folded cap have 2 incident sheet faces so they are excluded,
    # while concave reentrant borders and disjoint islands form depth-0 exterior loops and bores have depth 1.
    top_edges, bot_edges = [], []
    for edge in edges:
        linked = list(edge.link_faces)
        if not linked:
            continue
        top_cnt = sum(1 for f in linked if _face_normal(f)[2] > 0.1)
        bot_cnt = sum(1 for f in linked if _face_normal(f)[2] < -0.1)
        if top_cnt == 1:
            top_edges.append(edge)
        if bot_cnt == 1:
            bot_edges.append(edge)
    outer = set()
    if top_edges:
        outer.update(_exterior_edges_from_loops(top_edges))
    if bot_edges:
        outer.update(_exterior_edges_from_loops(bot_edges))
    if not outer:
        # Open vertical shells (e.g. uncapped cylinder/tube) have no cap faces: use boundary loops directly.
        outer.update(_exterior_edges_from_loops([e for e in edges if e.is_boundary]))
    return outer


def _edge_preset_matches(edge, preset, angle, z_min, z_max, eps_z_min, eps_z_max, outer_edges, is_flat_2d):
    v0, v1 = edge.verts[0].co, edge.verts[1].co
    dx, dy, dz = float(v1[0] - v0[0]), float(v1[1] - v0[1]), float(v1[2] - v0[2])
    length = math.sqrt(dx * dx + dy * dy + dz * dz)
    if length <= 1e-12:
        return False
    abs_uz = abs(dz) / length
    if preset == 'VERTICAL':
        return abs_uz >= math.cos(math.pi / 6) - 1e-7
    if preset == 'HORIZONTAL':
        return abs_uz <= math.sin(math.pi / 12) + 1e-7
    if preset == 'TOP_RIM':
        if float(v0[2]) < z_max - eps_z_max or float(v1[2]) < z_max - eps_z_max:
            return False
        if edge.is_boundary:
            return True
        linked = list(edge.link_faces)
        if len(linked) < 2:
            return False
        has_top = any(_face_normal(f)[2] >= math.cos(math.pi / 6) - 1e-7 for f in linked)
        has_non_top = any(_face_normal(f)[2] < math.cos(math.pi / 6) - 1e-7 for f in linked)
        return (has_top and has_non_top) or angle > 1e-3
    if preset == 'BOTTOM_RIM':
        if float(v0[2]) > z_min + eps_z_min or float(v1[2]) > z_min + eps_z_min:
            return False
        if edge.is_boundary:
            return True
        linked = list(edge.link_faces)
        if len(linked) < 2:
            return False
        has_bot = any(_face_normal(f)[2] <= -math.cos(math.pi / 6) + 1e-7 for f in linked)
        has_non_bot = any(_face_normal(f)[2] > -math.cos(math.pi / 6) + 1e-7 for f in linked)
        return (has_bot and has_non_bot) or angle > 1e-3
    if preset == 'OUTER_RIM':
        if is_flat_2d:
            if not edge.is_boundary:
                return False
        else:
            if abs_uz >= math.cos(math.pi / 6) - 1e-7:
                return False
            if not edge.is_boundary and angle <= math.radians(15) - 1e-7:
                return False
        return edge in outer_edges
    return False


def select_edges(bm, selector, max_edges=MAX_EDGES):
    """Evaluate a canonical edge_selector over a BMesh (or duck-typed fixture)."""
    edges = list(bm.edges)
    if not edges:
        raise RefusalError('Rule-based edge selector matched no staged edges', code='VALIDATION')
    preset = selector.get('preset')
    between = selector.get('between_faces')
    faces_a = faces_b = None
    if between is not None:
        faces_a = select_bm_faces(bm, between[0])
        faces_b = select_bm_faces(bm, between[1])

    z_min = z_max = eps_z_min = eps_z_max = 0.0
    outer_edges, is_flat_2d = set(), False
    if preset in ('TOP_RIM', 'BOTTOM_RIM', 'OUTER_RIM'):
        verts = list(bm.verts)
        xs = [float(v.co[0]) for v in verts]
        ys = [float(v.co[1]) for v in verts]
        zs = [float(v.co[2]) for v in verts]
        z_min, z_max = (min(zs), max(zs)) if zs else (0.0, 0.0)
        z_span = z_max - z_min
        eps_z_min = bound_epsilon(z_span, z_min, nearest_gap=_nearest_distinct_gap(zs, z_min, z_span))
        eps_z_max = bound_epsilon(z_span, z_max, nearest_gap=_nearest_distinct_gap(zs, z_max, z_span))
        if preset == 'OUTER_RIM':
            xy_span = max((max(xs) - min(xs)) if xs else 0.0, (max(ys) - min(ys)) if ys else 0.0)
            is_flat_2d = z_span <= bound_epsilon(max(xy_span, z_span), max(abs(z_min), abs(z_max)))
            outer_edges = _compute_outer_rim_edges(edges, is_flat_2d)

    boundary_mode = selector['boundary']
    sharp_flag = selector['sharp']
    angle_min, angle_max = selector['angle_min'] - 1e-7, selector['angle_max'] + 1e-7

    result = []
    for edge in edges:
        if boundary_mode == 'ONLY' and not edge.is_boundary:
            continue
        if boundary_mode == 'EXCLUDE' and edge.is_boundary:
            continue
        if sharp_flag is not None and (not edge.smooth) != sharp_flag:
            continue
        angle = float(edge.calc_face_angle(0)) if edge.is_manifold else 0.0
        if not angle_min <= angle <= angle_max:
            continue
        if preset is not None and not _edge_preset_matches(
                edge, preset, angle, z_min, z_max, eps_z_min, eps_z_max, outer_edges, is_flat_2d):
            continue
        if between is not None:
            in_a = in_b = in_both = 0
            for face in edge.link_faces:
                a_hit = face in faces_a
                b_hit = face in faces_b
                if a_hit:
                    in_a += 1
                if b_hit:
                    in_b += 1
                if a_hit and b_hit:
                    in_both += 1
            if not (in_a and in_b and (in_a + in_b - in_both >= 2)):
                continue
        result.append(edge)
        if len(result) > max_edges:
            raise RefusalError(
                SELECTION_OVER % ('edge', format(max_edges, ','), 'edges',
                                  'preset, between_faces, angle range, boundary or sharp'),
                code='LIMIT_EXCEEDED',
            )
    if not result:
        raise RefusalError('Rule-based edge selector matched no staged edges', code='VALIDATION')
    return result
