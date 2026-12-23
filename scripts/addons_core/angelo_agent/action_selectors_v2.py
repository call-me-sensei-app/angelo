# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Selectors v2: pure-Python vertex/edge/face/object predicates & diagnostics (NO_NUMPY_OK)."""

import fnmatch, math, re  # noqa: E401
from .action_schema_types import (
    MAX_EDGES, MAX_FACES, MAX_VERTICES, array, boolean, enum, integer, nullable, number, obj, text, vector,
)
from .action_selectors import AXES, AXIS_INDEX, bound_epsilon
from .refusal_codes import RefusalError
SPACES, SIDES, DOMAINS = ("LOCAL", "WORLD"), ("MIN", "MAX"), ("VERT", "EDGE", "FACE")
CMP_OPS = ("EQ", "NE", "LT", "LE", "GT", "GE")
FLAG_VALUES = ("BOUNDARY", "SHARP", "SEAM", "CREASE", "BEVEL_WEIGHT", "NON_MANIFOLD", "LOOSE", "FREESTYLE")
OBJECT_TYPES = (
    "MESH", "CURVE", "SURFACE", "META", "FONT", "CURVES", "POINTCLOUD", "VOLUME",
    "GREASEPENCIL", "ARMATURE", "LATTICE", "EMPTY", "LIGHT", "LIGHT_PROBE", "CAMERA", "SPEAKER",
)
RESULT_SET_PATTERN = r"^\$[A-Za-z][A-Za-z0-9_]{0,31}(?:\.[A-Za-z][A-Za-z0-9_]{0,31})?$"
_RESULT_SET_RE, MAX_COMBINATOR_DEPTH = re.compile(RESULT_SET_PATTERN), 2

_BOX_SCHEMA = obj({"min": vector(), "max": vector(), "space": enum(SPACES, "LOCAL")}, required=("min", "max"))
_RANGE_SCHEMA = obj({"axis": enum(AXES), "min": nullable(number(-1e5, 1e5)), "max": nullable(number(-1e5, 1e5)),
                     "space": enum(SPACES, "LOCAL")}, required=("axis",))
_EXTREME_SCHEMA = obj({"axis": enum(AXES), "side": enum(SIDES), "tol": nullable(number(0.0, 1e4))}, required=("axis", "side"))
_NORMAL_SCHEMA = obj({"dir": vector(limit=10.0), "max_angle_deg": number(0.0, 180.0, 30.0)}, required=("dir",))
_NEAR_SCHEMA = obj({"point": vector(), "radius": number(0.0, 1e5)}, required=("point", "radius"))
_MIN_MAX_SCHEMA = obj({"min": nullable(number(0.0, 1e10)), "max": nullable(number(0.0, 1e10))})
_SIDES_SCHEMA = obj({"op": enum(CMP_OPS, "EQ"), "n": integer(3, 1024)}, required=("n",))
_ANGLE_SCHEMA = obj({"min_deg": nullable(number(0.0, 180.0)), "max_deg": nullable(number(0.0, 180.0))})
_VGROUP_SCHEMA = obj({"name": text(64), "min_weight": number(0.0, 1.0, 0.001)}, required=("name",))
_ATTR_SCHEMA = obj({"name": text(64), "op": enum(CMP_OPS, "EQ"),
                    "value": {"oneOf": [{"type": "number", "minimum": -1e9, "maximum": 1e9},
                                        {"type": "boolean"}, {"type": "string", "minLength": 1, "maxLength": 128}]}},
                   required=("name", "value"))
_EXPECT_SCHEMA = obj({"min": nullable(integer(0, MAX_FACES)), "max": nullable(integer(0, MAX_FACES)),
                      "exactly": nullable(integer(0, MAX_FACES))})


def _leaf_props():
    return {
        "box": nullable(_BOX_SCHEMA), "range": nullable(_RANGE_SCHEMA), "extreme": nullable(_EXTREME_SCHEMA),
        "normal": nullable(_NORMAL_SCHEMA), "near": nullable(_NEAR_SCHEMA), "area": nullable(_MIN_MAX_SCHEMA),
        "length": nullable(_MIN_MAX_SCHEMA), "sides": nullable(_SIDES_SCHEMA), "angle": nullable(_ANGLE_SCHEMA),
        "flag": nullable(enum(FLAG_VALUES)), "vertex_group": nullable(_VGROUP_SCHEMA),
        "material": nullable(text(64)), "material_index": nullable(integer(0, 255)), "attribute": nullable(_ATTR_SCHEMA),
        "loop": boolean(False), "ring": boolean(False), "linked": boolean(False),
        "grow": integer(0, 16, 0), "shrink": integer(0, 16, 0), "expect": nullable(_EXPECT_SCHEMA),
        "result_set": nullable(text(64, pattern=RESULT_SET_PATTERN)),
    }
_SEL_ATOM = {"oneOf": [number(-1e10, 1e10), text(128), {"type": "boolean"}, {"type": "null"}]}
_SEL_MAP_L0 = {"type": "object", "properties": {}, "additionalProperties": {"oneOf": [_SEL_ATOM, array(_SEL_ATOM, 0, 16)]}, "maxProperties": 24}
_SEL_MAP_L1 = {"type": "object", "properties": {}, "additionalProperties": {"oneOf": [_SEL_ATOM, _SEL_MAP_L0, array(_SEL_ATOM, 0, 16)]}, "maxProperties": 24}
_SEL_CHILD = {"type": "object", "properties": {}, "additionalProperties": {"oneOf": [_SEL_ATOM, _SEL_MAP_L1, array({"oneOf": [_SEL_ATOM, _SEL_MAP_L1]}, 0, 16)]}, "maxProperties": 24}
def _selector_level(depth):
    props = _leaf_props()
    if depth == 0:
        props.update(all_of=nullable(array(_SEL_CHILD, 1, 16)), any_of=nullable(array(_SEL_CHILD, 1, 16)), **{"not": nullable(_SEL_CHILD)})
    return obj(props)
SELECTOR_V2_INNER = _selector_level(0)
SELECTOR_V2 = nullable(SELECTOR_V2_INNER)
VERTEX_SELECTOR_INNER = obj({
    "box": nullable(_BOX_SCHEMA), "range": nullable(_RANGE_SCHEMA), "extreme": nullable(_EXTREME_SCHEMA),
    "normal": nullable(_NORMAL_SCHEMA), "near": nullable(_NEAR_SCHEMA),
    "flag": nullable(enum(("BOUNDARY", "LOOSE", "NON_MANIFOLD", "CREASE"))),
    "vertex_group": nullable(_VGROUP_SCHEMA), "attribute": nullable(_ATTR_SCHEMA),
    "linked": boolean(False), "grow": integer(0, 16, 0), "shrink": integer(0, 16, 0),
    "expect": nullable(_EXPECT_SCHEMA), "result_set": nullable(text(64, pattern=RESULT_SET_PATTERN)),
})
VERTEX_SELECTOR = nullable(VERTEX_SELECTOR_INNER)
OBJECT_SET_SCHEMA = obj({
    "name_glob": nullable(text(128)), "type": nullable(enum(OBJECT_TYPES)), "collection": nullable(text(64)),
    "material": nullable(text(64)), "has_modifier": nullable(text(64)), "parent": nullable(text(128)),
    "in_bbox": nullable(_BOX_SCHEMA), "expect": nullable(_EXPECT_SCHEMA),
})


def _validate_expect(expect):
    if expect is None: return
    lo, hi, ex = expect.get("min"), expect.get("max"), expect.get("exactly")
    if ex is not None and (lo is not None or hi is not None): raise ValueError("expect.exactly cannot combine with min/max")
    if lo is not None and hi is not None and lo > hi: raise ValueError("expect.min cannot exceed expect.max")

def validate_selector_v2(selector, *, depth=0, max_depth=MAX_COMBINATOR_DEPTH):
    """Validate cross-field constraints and combinator nesting depth <= 2."""
    if selector is None: return
    if not isinstance(selector, dict) or depth > max_depth: raise ValueError(f"Invalid selector or depth > {max_depth}")
    box, rng, nrm = selector.get("box"), selector.get("range"), selector.get("normal")
    if box is not None and any(a > b for a, b in zip(box["min"], box["max"])): raise ValueError("box.min must be <= box.max")
    if rng is not None:
        if rng.get("min") is None and rng.get("max") is None: raise ValueError("range requires min or max")
        if rng.get("min") is not None and rng.get("max") is not None and rng["min"] > rng["max"]: raise ValueError("range.min > range.max")
    if nrm is not None and math.sqrt(sum(float(c) * float(c) for c in nrm["dir"])) < 1e-6: raise ValueError("normal.dir must be nonzero")
    for key, lo_k, hi_k in (("area", "min", "max"), ("length", "min", "max"), ("angle", "min_deg", "max_deg")):
        mm = selector.get(key)
        if mm is not None and mm.get(lo_k) is not None and mm.get(hi_k) is not None and mm[lo_k] > mm[hi_k]: raise ValueError(f"{key}.{lo_k} > {key}.{hi_k}")
    if selector.get("result_set") is not None and not _RESULT_SET_RE.match(selector["result_set"]):
        raise ValueError("result_set must match $handle or $step.slot")
    _validate_expect(selector.get("expect"))
    if any(selector.get(k) is not None for k in ("all_of", "any_of", "not")) and depth >= max_depth:
        raise ValueError(f"Selector combinator nesting exceeds max depth {max_depth}")
    for key in ("all_of", "any_of"):
        if selector.get(key) is not None:
            if not selector[key]: raise ValueError(f"{key} cannot be empty")
            for child in selector[key]: validate_selector_v2(child, depth=depth + 1, max_depth=max_depth)
    if selector.get("not") is not None: validate_selector_v2(selector["not"], depth=depth + 1, max_depth=max_depth)

def validate_vertex_selector(selector, vertex_indices=()):
    if selector is not None:
        if vertex_indices: raise ValueError("Choose vertex_indices or vertex_selector, not both")
        validate_selector_v2(selector)

def validate_object_set(predicate):
    if predicate is not None:
        box = predicate.get("in_bbox")
        if box is not None and any(a > b for a, b in zip(box["min"], box["max"])): raise ValueError("in_bbox.min > in_bbox.max")
        _validate_expect(predicate.get("expect"))

def _cmp(lhs, op, rhs):
    if op == "EQ": return abs(lhs - rhs) <= 1e-6 if isinstance(lhs, (int, float)) and isinstance(rhs, (int, float)) else lhs == rhs
    if op == "NE": return not _cmp(lhs, "EQ", rhs)
    return (lhs < rhs) if op == "LT" else (lhs <= rhs) if op == "LE" else (lhs > rhs) if op == "GT" else (lhs >= rhs)


def _mesh_topo(mesh):
    if getattr(mesh, "verts", None) is not None or getattr(mesh, "vertices", None) is None: return None
    verts, edges, polys = mesh.vertices, getattr(mesh, "edges", ()), getattr(mesh, "polygons", ())
    v_edges, e_faces, f_edges, ek_map = {v.index: [] for v in verts}, {e.index: [] for e in edges}, {}, {}
    for e in edges:
        a, b = int(e.vertices[0]), int(e.vertices[1])
        v_edges.setdefault(a, []).append(e); v_edges.setdefault(b, []).append(e)
        ek_map[(a, b) if a < b else (b, a)] = e
    for f in polys:
        vs, fe = list(f.vertices), []
        for k in range(len(vs)):
            a, b = int(vs[k]), int(vs[(k + 1) % len(vs)])
            e = ek_map.get((a, b) if a < b else (b, a))
            if e is not None: fe.append(e); e_faces[e.index].append(f)
        f_edges[f.index] = fe
    return {"verts": verts, "v_edges": v_edges, "e_faces": e_faces, "f_edges": f_edges}

def _edge_verts(mesh, e):
    if hasattr(e, "verts"): return e.verts
    vs = getattr(mesh, "vertices", ())
    return (vs[e.vertices[0]], vs[e.vertices[1]])

def _elem_pos(mesh, elem, domain, mat=None):
    if domain == "VERT": p = elem.co
    elif domain == "EDGE":
        v0, v1 = (v.co for v in _edge_verts(mesh, elem))
        p = (0.5 * (v0[0] + v1[0]), 0.5 * (v0[1] + v1[1]), 0.5 * (v0[2] + v1[2]))
    else: p = elem.calc_center_median() if callable(getattr(elem, "calc_center_median", None)) else elem.center
    x, y, z = float(p[0]), float(p[1]), float(p[2])
    if mat is None: return (x, y, z)
    return (mat[0][0] * x + mat[0][1] * y + mat[0][2] * z + mat[0][3],
            mat[1][0] * x + mat[1][1] * y + mat[1][2] * z + mat[1][3],
            mat[2][0] * x + mat[2][1] * y + mat[2][2] * z + mat[2][3])

def _elem_normal(elem, domain, topo=None):
    if domain == "EDGE":
        faces = list(getattr(elem, "link_faces", ())) or (topo["e_faces"].get(elem.index, ()) if topo else ())
        if not faces: return (0.0, 0.0, 0.0)
        nx, ny, nz = (sum(float(f.normal[i]) for f in faces) for i in range(3))
    else:
        n = getattr(elem, "normal", (0.0, 0.0, 0.0)); nx, ny, nz = float(n[0]), float(n[1]), float(n[2])
    ln = math.sqrt(nx * nx + ny * ny + nz * nz)
    return (nx / ln, ny / ln, nz / ln) if ln > 1e-12 else (0.0, 0.0, 0.0)

def _edge_len(mesh, e):
    ev = _edge_verts(mesh, e)
    return math.dist((float(ev[0].co[0]), float(ev[0].co[1]), float(ev[0].co[2])), (float(ev[1].co[0]), float(ev[1].co[1]), float(ev[1].co[2])))

def _face_area(f): return float(f.calc_area()) if callable(getattr(f, "calc_area", None)) else float(getattr(f, "area", 0.0))
def _face_sides(f): return len(getattr(f, "verts", None) or getattr(f, "vertices", ()))

def _edge_angle_deg(e, topo=None):
    if hasattr(e, "calc_face_angle"): return math.degrees(float(e.calc_face_angle(0.0))) if getattr(e, "is_manifold", True) else 0.0
    if hasattr(e, "angle_deg"): return float(e.angle_deg)
    faces = topo["e_faces"].get(e.index, ()) if topo else ()
    if len(faces) == 2:
        n0, n1 = faces[0].normal, faces[1].normal
        return math.degrees(math.acos(max(-1.0, min(1.0, float(n0[0]) * float(n1[0]) + float(n0[1]) * float(n1[1]) + float(n0[2]) * float(n1[2])))))
    return 0.0

_ATTR_DOMAINS = {"VERT": "POINT", "EDGE": "EDGE", "FACE": "FACE"}
def _attr_value(mesh, elem, name, domain=None):
    attrs = getattr(mesh, "attributes", None)
    attr = attrs.get(name) if attrs is not None and hasattr(attrs, "get") else None
    if attr is None or (domain is not None and hasattr(attr, "domain") and attr.domain != _ATTR_DOMAINS.get(domain)): return None
    data = getattr(attr, "data", attr)
    return getattr(data[elem.index], "value", data[elem.index]) if 0 <= elem.index < len(data) else None
def _non_manifold(elem, domain, topo):
    if topo is None:
        if domain == "FACE" and not hasattr(elem, "is_manifold"):
            return any(not bool(getattr(e, "is_manifold", True)) for e in getattr(elem, "edges", ()))
        return not bool(getattr(elem, "is_manifold", True))
    ef = topo["e_faces"]
    if domain == "EDGE": return len(ef.get(elem.index, ())) != 2
    if domain == "FACE":
        fe = topo["f_edges"].get(elem.index, ())
        return (not fe) or any(len(ef.get(e.index, ())) != 2 for e in fe)
    ve = topo["v_edges"].get(elem.index, ())
    if not ve or any(len(ef.get(e.index, ())) != 2 for e in ve): return True
    v_faces = {f.index for e in ve for f in ef.get(e.index, ())}
    if not v_faces: return True
    adj = {fi: [] for fi in v_faces}
    for e in ve: a, b = ef[e.index][0].index, ef[e.index][1].index; adj[a].append(b); adj[b].append(a)
    seen, stack = set(), [next(iter(v_faces))]
    while stack:
        cur = stack.pop()
        if cur not in seen: seen.add(cur); stack.extend(adj[cur])
    return len(seen) != len(v_faces)
def _flag_match(mesh, elem, domain, flag, topo=None):
    flag = str(flag).upper()
    if flag == "BOUNDARY":
        if topo is not None:
            if domain == "EDGE": return len(topo["e_faces"].get(elem.index, ())) == 1
            if domain == "VERT": return any(len(topo["e_faces"].get(e.index, ())) == 1 for e in topo["v_edges"].get(elem.index, ()))
            return any(len(topo["e_faces"].get(e.index, ())) == 1 for e in topo["f_edges"].get(elem.index, ()))
        return any(getattr(e, "is_boundary", False) for e in getattr(elem, "edges", ())) if domain == "FACE" else bool(getattr(elem, "is_boundary", False))
    if flag == "SHARP":
        if domain == "EDGE" and (av := _attr_value(mesh, elem, "sharp_edge", "EDGE")) is not None: return bool(av)
        if domain == "FACE" and hasattr(elem, "use_smooth"): return not bool(elem.use_smooth)
        return not bool(getattr(elem, "smooth", True))
    if flag == "SEAM": return bool(getattr(elem, "use_seam", getattr(elem, "seam", False)))
    if flag == "FREESTYLE":
        av = _attr_value(mesh, elem, "freestyle_edge" if domain == "EDGE" else "freestyle_face", domain)
        return bool(av) if av is not None else bool(getattr(elem, "freestyle", False))
    if flag in ("CREASE", "BEVEL_WEIGHT"):
        av = _attr_value(mesh, elem, f"{flag.lower()}_{'edge' if domain == 'EDGE' else 'vert'}", domain)
        return (float(av) if av is not None else float(getattr(elem, flag.lower(), 0.0))) > 1e-6
    if flag == "NON_MANIFOLD": return _non_manifold(elem, domain, topo)
    if flag == "LOOSE":
        if topo is not None: return len(topo["v_edges"].get(elem.index, ())) == 0 if domain == "VERT" else (len(topo["e_faces"].get(elem.index, ())) == 0 if domain == "EDGE" else False)
        return len(getattr(elem, "link_edges", ())) == 0 if domain == "VERT" else (len(getattr(elem, "link_faces", ())) == 0 if domain == "EDGE" else False)
    return False
def _vgroup_weight(mesh, elem, domain, group_name, obj=None):
    weights = getattr(mesh, "vertex_group_weights", None)
    if isinstance(weights, dict) and group_name in weights:
        gmap = weights[group_name]
        if domain == "VERT": return float(gmap.get(elem.index, 0.0))
        vs = getattr(elem, "verts", None) or getattr(elem, "vertices", ())
        vals = [float(gmap.get(v.index if hasattr(v, "index") else v, 0.0)) for v in vs]
        return sum(vals) / len(vals) if vals else 0.0
    vgroups = getattr(obj, "vertex_groups", None) if obj is not None else getattr(mesh, "vertex_groups", None)
    vg = vgroups.get(group_name) if vgroups is not None and hasattr(vgroups, "get") else None
    if vg is None: return 0.0
    if domain == "VERT": return next((float(g.weight) for g in getattr(elem, "groups", ()) if g.group == vg.index), 0.0)
    verts, idxs = getattr(mesh, "vertices", ()), getattr(elem, "vertices", ())
    vals = [next((float(g.weight) for g in getattr(verts[i], "groups", ()) if g.group == vg.index), 0.0) for i in idxs if i < len(verts)]
    return sum(vals) / len(vals) if vals else 0.0
def _material_match(mesh, elem, mat_ref, obj=None):
    idx = getattr(elem, "material_index", None)
    if idx is None: return False
    if isinstance(mat_ref, int): return idx == mat_ref
    mats = list(getattr(mesh, "materials", ()) or getattr(getattr(obj, "data", None), "materials", ()))
    return 0 <= idx < len(mats) and getattr(mats[idx], "name", mats[idx]) == mat_ref
def _eid(elem):
    idx = getattr(elem, "index", None)
    return idx if isinstance(idx, int) and idx >= 0 else id(elem)
def _neighbors(mesh, elem, domain, topo=None):
    me = _eid(elem)
    if topo is not None:
        if domain == "VERT": return {vi: topo["verts"][vi] for e in topo["v_edges"].get(elem.index, ()) for vi in e.vertices if vi != me}
        if domain == "EDGE": return {e.index: e for vi in elem.vertices for e in topo["v_edges"].get(vi, ()) if e.index != me}
        return {f.index: f for e in topo["f_edges"].get(elem.index, ()) for f in topo["e_faces"].get(e.index, ()) if f.index != me}
    if domain == "VERT": return {v_id: v for e in getattr(elem, "link_edges", ()) for v in getattr(e, "verts", ()) for v_id in (_eid(v),) if v_id != me}
    if domain == "EDGE": return {e_id: e for v in getattr(elem, "verts", ()) for e in getattr(v, "link_edges", ()) for e_id in (_eid(e),) if e_id != me}
    return {f_id: f for e in getattr(elem, "edges", ()) for f in getattr(e, "link_faces", ()) for f_id in (_eid(f),) if f_id != me}
def _walk_bfs(seed_ids, by_id, step_fn):
    queue, visited = list(seed_ids), set(seed_ids)
    while queue:
        elem = by_id.get(queue.pop())
        if elem is None: continue
        for nb_id in step_fn(elem):
            if nb_id in by_id and nb_id not in visited: visited.add(nb_id); queue.append(nb_id)
    return visited
def _expand_topology(mesh, by_id, matched_ids, domain, selector, topo=None):
    cur = set(matched_ids)
    if not cur: return cur
    if selector.get("linked"): cur = _walk_bfs(cur, by_id, lambda it: _neighbors(mesh, it, domain, topo))
    if domain == "EDGE" and selector.get("loop"):
        def _loop_step(e):
            ef = {_eid(f) for f in (topo["e_faces"].get(e.index, ()) if topo else getattr(e, "link_faces", ()))}
            for v in _edge_verts(mesh, e):
                le = list(topo["v_edges"].get(v.index, ()) if topo else getattr(v, "link_edges", ()))
                if len(le) == 4:
                    for c in le:
                        if not (ef & {_eid(f) for f in (topo["e_faces"].get(c.index, ()) if topo else getattr(c, "link_faces", ()))}): yield _eid(c)
        cur = _walk_bfs(cur, by_id, _loop_step)
    if domain == "EDGE" and selector.get("ring"):
        def _ring_step(e):
            ev = {_eid(v) for v in _edge_verts(mesh, e)}
            for f in (topo["e_faces"].get(e.index, ()) if topo else getattr(e, "link_faces", ())):
                fe = list(topo["f_edges"].get(f.index, ()) if topo else getattr(f, "edges", ()))
                if len(fe) == 4:
                    for c in fe:
                        if not (ev & {_eid(v) for v in _edge_verts(mesh, c)}): yield _eid(c)
        cur = _walk_bfs(cur, by_id, _ring_step)
    for _ in range(int(selector.get("grow") or 0)):
        cur = cur | {nb for i in cur if i in by_id for nb in _neighbors(mesh, by_id[i], domain, topo) if nb in by_id}
    for _ in range(int(selector.get("shrink") or 0)):
        cur = {i for i in cur if i in by_id and all(nb in cur for nb in _neighbors(mesh, by_id[i], domain, topo) if nb in by_id)}
    return cur
def _in_range(val, lo, hi, tol=1e-9):
    return (lo is None or val >= float(lo) - tol) and (hi is None or val <= float(hi) + tol)
def _elem_passes(mesh, elem, domain, sel, ext_state, nrm_state, world_matrix, obj, topo):
    box, rng, near = sel.get("box"), sel.get("range"), sel.get("near")
    if box is not None and not all(box["min"][i] - 1e-6 <= _elem_pos(mesh, elem, domain, world_matrix if box.get("space") == "WORLD" else None)[i] <= box["max"][i] + 1e-6 for i in range(3)): return False
    if rng is not None and not _in_range(_elem_pos(mesh, elem, domain, world_matrix if rng.get("space") == "WORLD" else None)[AXIS_INDEX[rng["axis"]]], rng.get("min"), rng.get("max"), 1e-6): return False
    if ext_state is not None:
        idx, side, target, eps = ext_state
        v = _elem_pos(mesh, elem, domain)[idx]
        if (side == "MAX" and v < target - eps) or (side == "MIN" and v > target + eps): return False
    if nrm_state is not None:
        dn, cos_th = nrm_state
        en = _elem_normal(elem, domain, topo)
        if en[0] * dn[0] + en[1] * dn[1] + en[2] * dn[2] < cos_th: return False
    if near is not None and math.dist(_elem_pos(mesh, elem, domain), tuple(float(c) for c in near["point"])) > float(near["radius"]) + 1e-6: return False
    if sel.get("area") is not None and domain == "FACE" and not _in_range(_face_area(elem), sel["area"].get("min"), sel["area"].get("max")): return False
    if sel.get("length") is not None and domain == "EDGE" and not _in_range(_edge_len(mesh, elem), sel["length"].get("min"), sel["length"].get("max")): return False
    if sel.get("sides") is not None and domain == "FACE" and not _cmp(_face_sides(elem), sel["sides"].get("op", "EQ"), int(sel["sides"]["n"])): return False
    if sel.get("angle") is not None and domain == "EDGE" and not _in_range(_edge_angle_deg(elem, topo), sel["angle"].get("min_deg"), sel["angle"].get("max_deg"), 1e-6): return False
    if sel.get("flag") is not None and not _flag_match(mesh, elem, domain, sel["flag"], topo): return False
    if sel.get("vertex_group") is not None and _vgroup_weight(mesh, elem, domain, sel["vertex_group"]["name"], obj) < float(sel["vertex_group"].get("min_weight", 0.001)) - 1e-7: return False
    if sel.get("material") is not None and not _material_match(mesh, elem, sel["material"], obj): return False
    if sel.get("material_index") is not None and not _material_match(mesh, elem, int(sel["material_index"]), obj): return False
    if sel.get("attribute") is not None:
        av = _attr_value(mesh, elem, sel["attribute"]["name"], domain)
        if av is None or not _cmp(av, sel["attribute"].get("op", "EQ"), sel["attribute"]["value"]): return False
    return True
def _eval_ids(mesh, elems, by_id, domain, sel, result_sets, world_matrix, obj, topo):
    all_ids = set(by_id)
    if not all_ids: return set()
    base = set(all_ids)
    if sel.get("all_of") is not None:
        base &= set.intersection(*(_eval_ids(mesh, elems, by_id, domain, s, result_sets, world_matrix, obj, topo) for s in sel["all_of"]))
    if sel.get("any_of") is not None:
        base &= set.union(*(_eval_ids(mesh, elems, by_id, domain, s, result_sets, world_matrix, obj, topo) for s in sel["any_of"]))
    if sel.get("not") is not None:
        base -= _eval_ids(mesh, elems, by_id, domain, sel["not"], result_sets, world_matrix, obj, topo)
    if sel.get("result_set") is not None:
        allowed = set((result_sets or {}).get(sel["result_set"], ()))
        base = {i for i in base if getattr(by_id[i], "index", i) in allowed}
    ext, ext_state = sel.get("extreme"), None
    if ext is not None and base:
        idx = AXIS_INDEX[ext["axis"]]
        vals = [_elem_pos(mesh, e, domain)[idx] for e in elems]
        target = max(vals) if ext["side"] == "MAX" else min(vals)
        ext_state = (idx, ext["side"], target, float(ext["tol"]) if ext.get("tol") is not None else bound_epsilon(max(vals) - min(vals), target))
    nrm, nrm_state = sel.get("normal"), None
    if nrm is not None:
        d = [float(c) for c in nrm["dir"]]
        ln = math.sqrt(d[0] * d[0] + d[1] * d[1] + d[2] * d[2])
        nrm_state = ((d[0] / ln, d[1] / ln, d[2] / ln), math.cos(math.radians(float(nrm.get("max_angle_deg", 30.0)))) - 1e-7)
    hits = {i for i in base if _elem_passes(mesh, by_id[i], domain, sel, ext_state, nrm_state, world_matrix, obj, topo)}
    return _expand_topology(mesh, by_id, hits, domain, sel, topo)
def _clause_diag(elems, domain, selector, world_matrix, mesh, topo, result_sets, obj, by_id):
    parts, lbl = [], domain.lower() + "s"
    by_id = {_eid(e): e for e in elems} if by_id is None else by_id
    for key in ("all_of", "any_of"):
        if selector.get(key) is not None:
            counts = []
            for idx, cl in enumerate(selector[key]):
                n = len(_eval_ids(mesh, elems, by_id, domain, cl, result_sets, world_matrix, obj, topo))
                counts.append(n)
                parts.append(f"{key}[{idx}] matched 0 {lbl} ({nearest_miss_diagnostic(elems, domain, cl, world_matrix, mesh, topo, result_sets=result_sets, obj=obj, by_id=by_id)})" if n == 0 else f"{key}[{idx}] matched {n} {lbl}")
            if key == "all_of" and counts and all(c > 0 for c in counts): parts.append("intersection of all_of clauses was empty")
    if selector.get("not") is not None:
        parts.append(f"not excluded {len(_eval_ids(mesh, elems, by_id, domain, selector['not'], result_sets, world_matrix, obj, topo))}/{len(elems)} {lbl}")
    if selector.get("result_set") is not None:
        rs, vals = selector["result_set"], (result_sets or {}).get(selector["result_set"])
        parts.append(f"result_set {rs!r} has {len(vals)} indices" if vals is not None else f"result_set {rs!r} missing")
    return parts
def nearest_miss_diagnostic(elems, domain, selector, world_matrix=None, mesh=None, topo=None, *, result_sets=None, obj=None, by_id=None):
    """Build an actionable nearest-miss diagnostic string (including per-clause breakdown) on zero-match."""
    if not elems: return f"mesh has 0 {domain.lower()} elements"
    hints = _clause_diag(elems, domain, selector, world_matrix, mesh, topo, result_sets, obj, by_id)
    if selector.get("range") is not None:
        rng = selector["range"]
        vals = [_elem_pos(mesh, e, domain, world_matrix if rng.get("space") == "WORLD" else None)[AXIS_INDEX[rng["axis"]]] for e in elems]
        hints.append(f"{rng['axis']} in [{min(vals):.3f}, {max(vals):.3f}] vs requested [{rng.get('min')}, {rng.get('max')}]")
    if selector.get("box") is not None:
        pts = [_elem_pos(mesh, e, domain, world_matrix if selector["box"].get("space") == "WORLD" else None) for e in elems]
        hints.append("bounds [" + ", ".join(f"{min(p[i] for p in pts):.3f}..{max(p[i] for p in pts):.3f}" for i in range(3)) + "]")
    if selector.get("near") is not None:
        pt = tuple(float(c) for c in selector["near"]["point"])
        hints.append(f"nearest distance {min(math.dist(_elem_pos(mesh, e, domain), pt) for e in elems):.3f} > radius {selector['near']['radius']}")
    if selector.get("area") is not None and domain == "FACE":
        areas = [_face_area(e) for e in elems]; hints.append(f"area in [{min(areas):.4f}, {max(areas):.4f}]")
    if selector.get("length") is not None and domain == "EDGE":
        lens = [_edge_len(mesh, e) for e in elems]; hints.append(f"length in [{min(lens):.4f}, {max(lens):.4f}]")
    if selector.get("sides") is not None and domain == "FACE":
        hints.append(f"face side counts present: {sorted({_face_sides(e) for e in elems})[:8]}")
    if selector.get("normal") is not None:
        d = [float(c) for c in selector["normal"]["dir"]]
        ln = max(1e-12, math.sqrt(d[0] * d[0] + d[1] * d[1] + d[2] * d[2]))
        best = max(sum(en[i] * d[i] / ln for i in range(3)) for en in (_elem_normal(e, domain, topo) for e in elems))
        hints.append(f"closest normal angle {math.degrees(math.acos(max(-1.0, min(1.0, best)))):.1f}deg > {selector['normal'].get('max_angle_deg', 30.0)}deg")
    if selector.get("flag") is not None:
        n_fl = sum(1 for e in elems if _flag_match(mesh, e, domain, selector["flag"], topo))
        hints.append(f"flag {selector['flag']} on {n_fl}/{len(elems)} {domain.lower()}s")
    return "; ".join(hints) if hints else f"{len(elems)} {domain.lower()} elements inspected"
def _check_expect(count, expect, label, diag):
    if expect is None:
        if count == 0: raise RefusalError(f"Selector v2 matched 0 {label} (nearest miss: {diag})", code="VALIDATION")
        return
    ex, lo, hi = expect.get("exactly"), expect.get("min"), expect.get("max")
    if (ex is not None and count != ex) or (lo is not None and count < lo) or (hi is not None and count > hi):
        raise RefusalError(f"Selector v2 matched {count} {label}, violated expect {expect} ({diag})", code="VALIDATION")
def select_elements_v2(mesh_or_bm, domain, selector, *, result_sets=None, world_matrix=None, max_count=None, obj=None):
    """Evaluate a Selector v2 predicate over duck-typed Mesh/BMesh vertices, edges, or faces."""
    validate_selector_v2(selector)
    dom_map = {"VERT": (getattr(mesh_or_bm, "verts", None) or getattr(mesh_or_bm, "vertices", ()), MAX_VERTICES),
               "EDGE": (getattr(mesh_or_bm, "edges", ()), MAX_EDGES),
               "FACE": (getattr(mesh_or_bm, "faces", None) or getattr(mesh_or_bm, "polygons", ()), MAX_FACES)}
    if domain not in dom_map: raise RefusalError(f"Unsupported selector domain: {domain}", code="VALIDATION")
    elems, limit = list(dom_map[domain][0]), (dom_map[domain][1] if max_count is None else max_count)
    by_id, topo = {_eid(e): e for e in elems}, _mesh_topo(mesh_or_bm)
    matched_ids = _eval_ids(mesh_or_bm, elems, by_id, domain, selector, result_sets, world_matrix, obj, topo)
    ordered = [e for e in elems if _eid(e) in matched_ids]
    if len(ordered) > limit:
        raise RefusalError(f"Selector v2 matched {len(ordered)} {domain.lower()} elements, over limit {limit}", code="LIMIT_EXCEEDED")
    exp = selector.get("expect")
    bad = (not ordered) if exp is None else ((exp.get("exactly") is not None and len(ordered) != exp["exactly"]) or (exp.get("min") is not None and len(ordered) < exp["min"]) or (exp.get("max") is not None and len(ordered) > exp["max"]))
    if bad: _check_expect(len(ordered), exp, domain.lower() + "s", nearest_miss_diagnostic(elems, domain, selector, world_matrix, mesh_or_bm, topo, result_sets=result_sets, obj=obj, by_id=by_id))
    return ordered
def select_vertices_v2(mesh_or_bm, selector, *, result_sets=None, world_matrix=None, max_verts=MAX_VERTICES, obj=None):
    return select_elements_v2(mesh_or_bm, "VERT", selector, result_sets=result_sets, world_matrix=world_matrix, max_count=max_verts, obj=obj)
def select_edges_v2(mesh_or_bm, selector, *, result_sets=None, world_matrix=None, max_edges=MAX_EDGES, obj=None):
    return select_elements_v2(mesh_or_bm, "EDGE", selector, result_sets=result_sets, world_matrix=world_matrix, max_count=max_edges, obj=obj)
def select_faces_v2(mesh_or_bm, selector, *, result_sets=None, world_matrix=None, max_faces=MAX_FACES, obj=None):
    return select_elements_v2(mesh_or_bm, "FACE", selector, result_sets=result_sets, world_matrix=world_matrix, max_count=max_faces, obj=obj)
def select_objects(objects, predicate):
    """Evaluate OBJECT_SET_SCHEMA against a sequence of Blender/duck-typed objects."""
    validate_object_set(predicate)
    objs, matched = list(objects), []
    ng, ot, cn, mn, modn, pn, bb = (predicate.get(k) for k in ("name_glob", "type", "collection", "material", "has_modifier", "parent", "in_bbox"))
    for o in objs:
        if ng is not None and not fnmatch.fnmatchcase(getattr(o, "name", ""), ng): continue
        if ot is not None and getattr(o, "type", None) != ot: continue
        if cn is not None and cn not in [getattr(c, "name", c) for c in getattr(o, "users_collection", ())]: continue
        if mn is not None and mn not in [getattr(m, "name", m) for m in getattr(getattr(o, "data", None), "materials", ()) if m is not None]: continue
        if modn is not None and not any(getattr(m, "name", "") == modn or getattr(m, "type", "") == modn for m in getattr(o, "modifiers", ())): continue
        if pn is not None and getattr(getattr(o, "parent", None), "name", getattr(o, "parent", None)) != pn: continue
        if bb is not None and not all(bb["min"][i] - 1e-6 <= float(getattr(o, "location", (0.0, 0.0, 0.0))[i]) <= bb["max"][i] + 1e-6 for i in range(3)): continue
        matched.append(o)
    _check_expect(len(matched), predicate.get("expect"), "objects",
                  f"0/{len(objs)} objects matched (available: {', '.join(getattr(o, 'name', '?') for o in objs[:6]) or 'none'})")
    return matched
