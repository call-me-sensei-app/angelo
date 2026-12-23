# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Declarative upsert-by-key `scene_assemble` schema, expander, and ownership reconciler (NO_NUMPY_OK)."""

import copy, hashlib, json, math, re

from . import safe_math_ast as _math_ast
from .action_schema_types import ALIAS, SCALE, array, boolean, enum, integer, nullable, number, obj, text, vector
from .generate_kit_spec import (
    GENERATOR_KINDS, SHADE_MODES, dispatch_kit_math, generate_kit_work_counts, validate_kit_part_params,
)

ASSEMBLY_ROOT_PROP, ASSEMBLY_VERSION_PROP = "_angelo_assembly_root", "_angelo_assembly_version"
ASSEMBLY_MANIFEST_PROP, ASSEMBLY_KEY_PROP = "_angelo_assembly_manifest", "_angelo_assembly_key"
GENERATED_FINGERPRINT_PROP, SPEC_FINGERPRINT_PROP = "_angelo_generated_fingerprint", "_angelo_spec_fingerprint"
ASSEMBLY_VERSION, MAX_ASSEMBLY_PARTS = 1, 512

PRIMITIVE_KINDS = ("CUBE", "UV_SPHERE", "ICO_SPHERE", "CYLINDER", "CONE", "PLANE", "GRID", "CIRCLE", "TORUS", "PIPE")
PLACE_FACES, ALIGN_MODES = ("TOP", "BOTTOM", "LEFT", "RIGHT", "FRONT", "BACK"), ("CENTER", "MIN", "MAX", "KEEP")
_ID_PAT, _KEY_PAT, _VAR_PAT = r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}$", r"^[A-Za-z0-9_{}][A-Za-z0-9_.\-/{}]{0,63}$", r"^[A-Za-z][A-Za-z0-9_]{0,31}$"
_EXT_REF_RE = re.compile(r"^(?:o\d+|scn:)")
_NUM_OR_EXPR = {"oneOf": [number(-1e6, 1e6), text(512, pattern=r"^\s*=.*")]}
_VEC3_EXPR = array(_NUM_OR_EXPR, 3, 3)
_SCALAR_OPEN = {"oneOf": [number(-1e6, 1e6), text(512), {"type": "boolean"}, {"type": "null"}]}
_DICT_OPEN = {"type": "object", "properties": {}, "additionalProperties": _SCALAR_OPEN, "maxProperties": 16}
_PARAM_VALUE = {"oneOf": [number(-1e6, 1e6), text(512), {"type": "boolean"}, {"type": "null"}, _DICT_OPEN,
                          array({"oneOf": [_SCALAR_OPEN, array(number(-1e6, 1e6), 1, 8), _DICT_OPEN]}, 0, 128)]}
_OPEN_PARAMS = {"type": "object", "properties": {}, "additionalProperties": _PARAM_VALUE, "maxProperties": 32, "default": {}}
_MOD_SPEC = obj({"type": text(32), "name": nullable(text(64)), "settings": _OPEN_PARAMS}, required=("type",))
_MESH_DATA_SPEC = obj({
    "verts": array(vector(limit=10000), 3, 8192), "faces": array(array(integer(0, 8191), 3, 64), 1, 8192),
    "uvs": nullable(array(array(array(number(-1e4, 1e4), 2, 2), 3, 64), 0, 8192)),
}, required=("verts", "faces"))
_PLACE_SPEC = obj({
    "on": nullable(text(128)), "against": nullable(text(128)), "face": enum(PLACE_FACES, "TOP"), "ground": boolean(False),
    "align": {"oneOf": [enum(ALIGN_MODES), array(enum(ALIGN_MODES), 3, 3)], "default": "CENTER"},
    "offset": array(_NUM_OR_EXPR, 3, 3, [0.0, 0.0, 0.0]),
})
_REPEAT_SPEC = obj({
    "count": nullable(integer(1, MAX_ASSEMBLY_PARTS)), "grid": nullable(array(integer(1, MAX_ASSEMBLY_PARTS), 2, 3)),
    "values": nullable(array(number(-1e6, 1e6), 1, MAX_ASSEMBLY_PARTS)), "var": text(32, default="i", pattern=_VAR_PAT),
    "let": {"type": "object", "properties": {}, "additionalProperties": _NUM_OR_EXPR, "propertyNames": {"pattern": _VAR_PAT}, "maxProperties": 16, "default": {}},
    "location": nullable(_VEC3_EXPR), "rotation_deg": nullable(_VEC3_EXPR), "scale": nullable(_VEC3_EXPR),
})
_OPEN_PART_OBJ = {"type": "object", "properties": {}, "additionalProperties": _PARAM_VALUE, "maxProperties": 24}

def _common_part_fields():
    return {
        "primitive": nullable(enum(PRIMITIVE_KINDS)), "generator": nullable(enum(GENERATOR_KINDS)),
        "mesh_data": nullable(_MESH_DATA_SPEC), "params": _OPEN_PARAMS, "location": nullable(_VEC3_EXPR),
        "rotation_deg": nullable(_VEC3_EXPR), "scale": nullable(_VEC3_EXPR), "material": nullable(text(64)),
        "shade": nullable(enum(SHADE_MODES)), "modifiers": array(_MOD_SPEC, 0, 8, []), "collection": nullable(text(64)),
    }

def _part_schema(depth=1):
    props = {"key": text(64, pattern=_KEY_PAT), "name": nullable(text(64)), "use": nullable(text(64)),
             "place": nullable(_PLACE_SPEC), "repeat": nullable(_REPEAT_SPEC), **_common_part_fields()}
    props["children"] = array(_part_schema(depth - 1) if depth > 0 else _OPEN_PART_OBJ, 0, 64, [])
    return obj(props, required=("key",))

_DEF_SCHEMA = obj({**_common_part_fields(), "children": array(_OPEN_PART_OBJ, 0, 32, [])})
SCENE_ASSEMBLE_SCHEMA = obj({
    "assembly_id": text(64, pattern=_ID_PAT), "alias": ALIAS, "mode": enum(("UPSERT", "CREATE"), "UPSERT"),
    "prune": boolean(False), "strict_names": boolean(False), "force_overwrite_modified": boolean(False),
    "collection": nullable(text(64)), "location": vector([0.0, 0.0, 0.0]), "rotation_deg": vector([0.0, 0.0, 0.0], limit=3600.0),
    "scale": SCALE, "defs": {"type": "object", "properties": {}, "additionalProperties": _DEF_SCHEMA,
                             "propertyNames": {"pattern": _ID_PAT}, "maxProperties": 64, "default": {}},
    "parts": array(_part_schema(1), 1, 128),
}, required=("assembly_id", "parts"))
SCENE_ASSEMBLE_SCHEMAS = {"scene_assemble": SCENE_ASSEMBLE_SCHEMA}
SCENE_ASSEMBLE_SCENE_KINDS, SCENE_ASSEMBLE_CREATE_KINDS = frozenset({"scene_assemble"}), frozenset()
SCENE_ASSEMBLE_MUTATIONS = {"scene_assemble": ("scene", "object", "mesh", "transforms", "materials", "modifiers", "collections")}
SCENE_ASSEMBLE_CREATES, SCENE_ASSEMBLE_GEOMETRY_KEEPS = {"scene_assemble": ["object", "mesh"]}, frozenset({"scene_assemble"})
SCENE_ASSEMBLE_NOTES = {
    "scene_assemble": (
        "scene_assemble: declarative upsert-by-key scene builder with reusable defs, safe_math_ast repeat/expr, "
        "dependency-ordered bbox placement, manifest/fingerprint ownership tracking, conflict protection for "
        "human-edited objects, and safe prune of unmodified surplus owned members (max 512 parts, single Undo)."
    ),
}

def assembly_manifest_hash(keys):
    return hashlib.sha256(json.dumps(sorted(str(k) for k in keys), separators=(",", ":")).encode("utf-8")).hexdigest()

def part_spec_hash(part):
    stable = {
        "key": part["key"], "source_kind": part["source_kind"], "primitive": part.get("primitive"),
        "generator": part.get("generator"), "mesh_data": part.get("mesh_data"), "params": part.get("params"),
        "location": [round(x, 6) for x in part["location"]], "rotation_deg": [round(x, 6) for x in part["rotation_deg"]],
        "scale": [round(x, 6) for x in part["scale"]], "parent_key": part.get("parent_key"),
        "material": part.get("material"), "shade": part.get("shade"), "modifiers": part.get("modifiers"),
    }
    return hashlib.sha256(json.dumps(stable, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()

def compute_state_fingerprint(verts, faces, location, rotation_euler, scale, materials=(), modifiers=()):
    """Deterministic sha256 fingerprint of an object's geometry, transform, materials, and modifiers."""
    h = hashlib.sha256()
    meta = {"v": len(verts), "f": len(faces), "loc": [round(float(x), 4) for x in location],
            "rot": [round(float(x), 4) for x in rotation_euler], "scl": [round(float(x), 4) for x in scale],
            "mat": list(materials), "mod": list(modifiers)}
    h.update(json.dumps(meta, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    for p in verts: h.update(f"{round(float(p[0]), 4)},{round(float(p[1]), 4)},{round(float(p[2]), 4)};".encode("ascii"))
    for f in faces: h.update((",".join(str(int(i)) for i in f) + ";").encode("ascii"))
    return h.hexdigest()

def _eval_val(val, env):
    if _math_ast.is_expr_string(val): return _math_ast.resolve_number_or_expr(val, env=env, allowed_vars=tuple(env.keys()))
    if isinstance(val, (bool, int, float)): return val
    if isinstance(val, list): return [_eval_val(item, env) for item in val]
    if isinstance(val, dict): return {k: _eval_val(v, env) for k, v in val.items()}
    return val

def _validate_part_params(src_kind, prim, gen, mdata, params, full_rel):
    if src_kind == "GENERATOR" and gen: return validate_kit_part_params(gen, params, path=f"parts.{full_rel}.params")
    if src_kind == "PRIMITIVE" and prim:
        p = dict(params or {})
        if p.get("subdivisions") is not None: p["subdivisions"] = max(1, min(6, int(p["subdivisions"])))
        for k in ("segments", "rings", "major_segments", "minor_segments", "x_segments", "y_segments", "vertices"):
            if p.get(k) is not None: p[k] = max(3, min(256, int(p[k])))
        for k, strict in (("size", True), ("radius", True), ("depth", True), ("major_radius", True),
                          ("minor_radius", True), ("outer_radius", True), ("radius_top", False)):
            if p.get(k) is not None:
                fv = float(p[k])
                if not math.isfinite(fv) or (fv <= 0.0 if strict else fv < 0.0):
                    raise ValueError(f"scene_assemble key {full_rel!r}: {k} out of valid range")
                p[k] = fv
        if prim == "PIPE":
            ro, ri = float(p.get("outer_radius", 1.0)), float(p.get("inner_radius", 0.8))
            if not math.isfinite(ri) or ri <= 0.0 or ri >= ro: raise ValueError(f"scene_assemble key {full_rel!r}: PIPE inner_radius invalid")
        return p
    if src_kind == "MESH_DATA" and mdata:
        nv = len(mdata["verts"])
        if any(int(idx) < 0 or int(idx) >= nv for f in mdata["faces"] for idx in f):
            raise ValueError(f"scene_assemble key {full_rel!r}: mesh_data face index out of range")
    return params or {}

def _eval_vec3(raw, default, env):
    src = default if raw is None else raw
    return [float(_eval_val(src[i], env)) for i in range(3)]

def _format_key(template, env, suffix_idx=None):
    def _sub(m):
        if m.group(1) not in env: return m.group(0)
        v = env[m.group(1)]
        return str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)
    out = re.sub(r"\{([A-Za-z][A-Za-z0-9_]*)\}", _sub, template)
    return f"{out}_{suffix_idx}" if (suffix_idx is not None and out == template) else out

def _repeat_envs(rep, base_env):
    if not rep: return [(dict(base_env), None)]
    var, let_map = rep.get("var", "i"), rep.get("let") or {}
    if sum(rep.get(k) is not None for k in ("count", "grid", "values")) != 1:
        raise ValueError("scene_assemble repeat must specify exactly one of count, grid, or values")
    if rep.get("count") is not None:
        n = int(rep["count"])
        raw_envs = [{**base_env, "i": float(k), var: float(k), "n": float(n)} for k in range(n)]
    elif rep.get("grid") is not None:
        dims = [int(d) for d in rep["grid"]]
        nx, ny, nz = dims[0], dims[1], (dims[2] if len(dims) == 3 else 1)
        if nx * ny * nz > MAX_ASSEMBLY_PARTS:
            raise ValueError(f"scene_assemble repeat grid {dims} exceeds MAX_ASSEMBLY_PARTS ({MAX_ASSEMBLY_PARTS})")
        raw_envs = [{**base_env, "i": float(iz * ny * nx + iy * nx + ix), var: float(iz * ny * nx + iy * nx + ix),
                     "ix": float(ix), "iy": float(iy), "iz": float(iz), "nx": float(nx), "ny": float(ny), "nz": float(nz)}
                    for iz in range(nz) for iy in range(ny) for ix in range(nx)]
    else:
        vals = list(rep["values"])
        raw_envs = [{**base_env, "i": float(k), var: float(v), "v": float(v), "n": float(len(vals))} for k, v in enumerate(vals)]
    for env in raw_envs:
        for lname, lexpr in let_map.items(): env[lname] = float(_eval_val(lexpr, env))
    return [(env, idx) for idx, env in enumerate(raw_envs)]

def _estimate_local_bounds(source_kind, primitive, generator, mesh_data, params, cache=None):
    if source_kind == "MESH_DATA" and mesh_data:
        vs = mesh_data["verts"]
        return [min(p[i] for p in vs) for i in range(3)], [max(p[i] for p in vs) for i in range(3)]
    if source_kind == "GENERATOR" and generator:
        kp = params or {}
        ckey = (generator, json.dumps(kp, sort_keys=True, separators=(",", ":"))) if cache is not None else None
        if ckey is not None and ckey in cache: return [list(cache[ckey][0]), list(cache[ckey][1])]
        sd = int(kp["seed"]) if kp.get("seed") is not None else 42
        _, _, _, meta = dispatch_kit_math(generator, kp, seed=sd)
        res = (list(meta["bounds_min"]), list(meta["bounds_max"]))
        if ckey is not None: cache[ckey] = res
        return [list(res[0]), list(res[1])]
    if source_kind == "PRIMITIVE" and primitive:
        p = params or {}
        if primitive == "CUBE": h = 0.5 * float(p.get("size", 2.0)); return [-h, -h, -h], [h, h, h]
        if primitive in ("PLANE", "GRID"): h = 0.5 * float(p.get("size", 2.0)); return [-h, -h, 0.0], [h, h, 0.0]
        if primitive in ("UV_SPHERE", "ICO_SPHERE"): r = float(p.get("radius", 1.0)); return [-r, -r, -r], [r, r, r]
        if primitive in ("CYLINDER", "CONE", "PIPE"):
            r, hd = float(p.get("outer_radius", p.get("radius", 1.0))), 0.5 * float(p.get("depth", 2.0)); return [-r, -r, -hd], [r, r, hd]
        if primitive == "TORUS":
            R, r = float(p.get("major_radius", 1.0)), float(p.get("minor_radius", 0.25)); return [-(R + r), -(R + r), -r], [R + r, R + r, r]
        if primitive == "CIRCLE": r = float(p.get("radius", 1.0)); return [-r, -r, 0.0], [r, r, 0.0]
    return [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]

def _mat_trs(loc, rot_deg, scl):
    rx, ry, rz = (math.radians(a) for a in rot_deg)
    cx, sx, cy, sy, cz, sz = math.cos(rx), math.sin(rx), math.cos(ry), math.sin(ry), math.cos(rz), math.sin(rz)
    s0, s1, s2 = float(scl[0]), float(scl[1]), float(scl[2])
    A = ((cy * cz * s0, (cz * sx * sy - cx * sz) * s1, (cx * cz * sy + sx * sz) * s2),
         (cy * sz * s0, (cx * cz + sx * sy * sz) * s1, (-cz * sx + cx * sy * sz) * s2),
         (-sy * s0, cy * sx * s1, cx * cy * s2))
    return A, (float(loc[0]), float(loc[1]), float(loc[2]))

def _mat_mul(m1, m2):
    A, t1 = m1; B, t2 = m2
    return (tuple(tuple(A[r][0] * B[0][c] + A[r][1] * B[1][c] + A[r][2] * B[2][c] for c in range(3)) for r in range(3)),
            tuple(A[r][0] * t2[0] + A[r][1] * t2[1] + A[r][2] * t2[2] + t1[r] for r in range(3)))

def _mat_pt(m, p):
    A, t = m; return [A[r][0] * p[0] + A[r][1] * p[1] + A[r][2] * p[2] + t[r] for r in range(3)]

def _mat_inv(m):
    (a, b, c), (d, e, f), (g, h, i) = m[0]; t = m[1]
    c00, c01, c02 = e * i - f * h, c * h - b * i, b * f - c * e
    c10, c11, c12 = f * g - d * i, a * i - c * g, c * d - a * f
    c20, c21, c22 = d * h - e * g, b * g - a * h, a * e - b * d
    det = a * c00 + b * c10 + c * c20
    if abs(det) < 1e-12: raise ValueError("scene_assemble singular parent transform")
    inv = ((c00 / det, c01 / det, c02 / det), (c10 / det, c11 / det, c12 / det), (c20 / det, c21 / det, c22 / det))
    return inv, tuple(-(inv[r][0] * t[0] + inv[r][1] * t[1] + inv[r][2] * t[2]) for r in range(3))

def _lin_aabb(local_min, local_max, A):
    pts = [(ix, iy, iz) for ix in (local_min[0], local_max[0]) for iy in (local_min[1], local_max[1]) for iz in (local_min[2], local_max[2])]
    return ([min(A[r][0] * x + A[r][1] * y + A[r][2] * z for x, y, z in pts) for r in range(3)],
            [max(A[r][0] * x + A[r][1] * y + A[r][2] * z for x, y, z in pts) for r in range(3)])

def _topo_sort_parts(parts_by_key, deps):
    state, order, stack = {}, [], []
    def _visit(k):
        st = state.get(k, 0)
        if st == 2: return
        if st == 1: raise ValueError(f"scene_assemble PLACE_CYCLE: dependency cycle detected: {' -> '.join(stack[stack.index(k):] + [k])}")
        state[k] = 1; stack.append(k)
        for dep in deps.get(k, ()): _visit(dep)
        stack.pop(); state[k] = 2; order.append(parts_by_key[k])
    for k in parts_by_key: _visit(k)
    return order

def _apply_place_bounds(loc, rmin, rmax, place, bounds_map, strict_target=False, part_key=""):
    if not place: return loc
    out, off, target_key = list(loc), place["offset"], (place.get("on") or place.get("against"))
    if target_key and target_key in bounds_map:
        tmin, tmax = bounds_map[target_key]
        face = str(place.get("face") or ("RIGHT" if place.get("against") and not place.get("on") else "TOP")).upper()
        axis, side = {"TOP": (2, 1), "BOTTOM": (2, -1), "RIGHT": (0, 1), "LEFT": (0, -1), "BACK": (1, 1), "FRONT": (1, -1)}[face]
        out[axis] = (tmax[axis] - rmin[axis] if side > 0 else tmin[axis] - rmax[axis]) + off[axis]
        raw_align = place.get("align", "CENTER")
        aligns = list(raw_align) if isinstance(raw_align, list) else [raw_align] * 3
        for a in range(3):
            if a == axis: continue
            mode = str(aligns[a]).upper()
            if mode == "CENTER": out[a] = 0.5 * (tmin[a] + tmax[a]) - 0.5 * (rmin[a] + rmax[a]) + off[a]
            elif mode == "MIN": out[a] = tmin[a] - rmin[a] + off[a]
            elif mode == "MAX": out[a] = tmax[a] - rmax[a] + off[a]
            else: out[a] += off[a]
        return out
    if target_key and strict_target:
        raise ValueError(f"scene_assemble UNKNOWN_PLACE_TARGET: part {part_key!r} target {target_key!r} has no bounds")
    if place.get("ground"): return [out[0] + off[0], out[1] + off[1], -rmin[2] + off[2]]
    return [out[i] + off[i] for i in range(3)]

def _merge_def(defs, raw_part):
    use_name = raw_part.get("use")
    if use_name and use_name not in defs:
        raise ValueError(f"scene_assemble UNKNOWN_DEF: template {use_name!r} not found in defs")
    merged = copy.deepcopy(defs[use_name]) if use_name else {}
    for k, v in raw_part.items():
        if k == "params": merged["params"] = {**(merged.get("params") or {}), **(v or {})}
        elif k in ("modifiers", "children"): merged[k] = list(merged.get(k) or ()) + list(v or ())
        elif v is not None or k not in merged: merged[k] = v
    return merged

def _make_part_entry(assembly_id, merged, rep, parent_key, full_rel, env, sidx, cache=None):
    loc = _eval_vec3(rep["location"] if (rep and rep.get("location") is not None) else merged.get("location"), [0.0, 0.0, 0.0], env)
    rot = _eval_vec3(rep["rotation_deg"] if (rep and rep.get("rotation_deg") is not None) else merged.get("rotation_deg"), [0.0, 0.0, 0.0], env)
    scl = _eval_vec3(rep["scale"] if (rep and rep.get("scale") is not None) else merged.get("scale"), [1.0, 1.0, 1.0], env)
    if any(abs(v) < 1e-6 for v in scl): raise ValueError(f"scene_assemble key {full_rel!r}: scale components must be nonzero")
    prim, gen, mdata = merged.get("primitive"), merged.get("generator"), merged.get("mesh_data")
    if sum(x is not None for x in (prim, gen, mdata)) > 1:
        raise ValueError(f"scene_assemble key {full_rel!r}: specify at most one of primitive, generator, or mesh_data")
    src_kind = "PRIMITIVE" if prim else ("GENERATOR" if gen else ("MESH_DATA" if mdata else "EMPTY"))
    ev_params = _validate_part_params(src_kind, prim, gen, mdata, _eval_val(merged.get("params") or {}, env), full_rel)
    place = None
    if merged.get("place"):
        place = dict(merged["place"], offset=_eval_vec3(merged["place"].get("offset"), [0.0, 0.0, 0.0], env))
        for f in ("on", "against"):
            if place.get(f): place[f] = _format_key(str(place[f]), env)
    disp = _format_key(str(merged["name"]), env, suffix_idx=sidx) if merged.get("name") else f"{assembly_id}_{full_rel.replace('/', '_')}"
    lmin, lmax = _estimate_local_bounds(src_kind, prim, gen, mdata, ev_params, cache=cache)
    return {
        "key": full_rel, "full_key": f"{assembly_id}/{full_rel}", "name": disp[:63], "parent_key": parent_key,
        "source_kind": src_kind, "primitive": prim, "generator": gen, "mesh_data": mdata, "params": ev_params,
        "location": loc, "rotation_deg": rot, "scale": scl, "place": place, "material": merged.get("material"),
        "shade": merged.get("shade") or "AUTO_SMOOTH", "modifiers": _eval_val(merged.get("modifiers") or [], env),
        "collection": merged.get("collection"), "local_bounds": [lmin, lmax],
    }

def expand_assembly_parts(
    assembly_id, defs, parts, external_bounds=None,
    root_location=(0.0, 0.0, 0.0), root_rotation_deg=(0.0, 0.0, 0.0), root_scale=(1.0, 1.0, 1.0),
):
    """Expand `defs`, `repeat`, `=expr`, `children`, and world-frame dependency-ordered `place` (<= 512 parts)."""
    defs, flat, seen_keys, cache = defs or {}, [], set(), {}
    def _expand_node(raw_part, parent_key, parent_env):
        merged = _merge_def(defs, raw_part); rep = merged.get("repeat")
        for env, sidx in _repeat_envs(rep, parent_env):
            if len(flat) >= MAX_ASSEMBLY_PARTS: raise ValueError(f"scene_assemble exceeds MAX_ASSEMBLY_PARTS ({MAX_ASSEMBLY_PARTS})")
            local_key = _format_key(str(merged["key"]), env, suffix_idx=sidx)
            full_rel = f"{parent_key}/{local_key}" if parent_key else local_key
            if full_rel in seen_keys: raise ValueError(f"scene_assemble DUPLICATE_KEY: logical key {full_rel!r} defined more than once")
            seen_keys.add(full_rel)
            flat.append(_make_part_entry(assembly_id, merged, rep, parent_key, full_rel, env, sidx, cache=cache))
            for child in merged.get("children") or (): _expand_node(child, full_rel, env)
    for raw_part in parts or (): _expand_node(raw_part, None, {})
    by_key, ext_map, deps, strict_ext = {p["key"]: p for p in flat}, dict(external_bounds or {}), {}, (external_bounds is not None)
    for p in flat:
        dlist = [p["parent_key"]] if (p["parent_key"] and p["parent_key"] in by_key) else []
        for field in ("on", "against"):
            ref = (p.get("place") or {}).get(field)
            if not ref: continue
            if ref in by_key: dlist.append(ref)
            elif ref not in ext_map and (strict_ext or not (ref.startswith("$") or _EXT_REF_RE.match(ref))):
                raise ValueError(f"scene_assemble UNKNOWN_PLACE_TARGET: part {p['key']!r} references unknown key {ref!r}")
        deps[p["key"]] = dlist
    ordered, bounds_map, m_root, world_mats = _topo_sort_parts(by_key, deps), dict(ext_map), _mat_trs(root_location, root_rotation_deg, root_scale), {}
    for p in ordered:
        pmat = world_mats[p["parent_key"]] if p["parent_key"] in world_mats else m_root
        w_lin = _mat_mul(pmat, _mat_trs((0.0, 0.0, 0.0), p["rotation_deg"], p["scale"]))[0]
        rmin, rmax = _lin_aabb(p["local_bounds"][0], p["local_bounds"][1], w_lin)
        w_orig = _mat_pt(pmat, p["location"])
        if p.get("place"):
            w_orig = _apply_place_bounds(w_orig, rmin, rmax, p["place"], bounds_map, strict_target=strict_ext, part_key=p["key"])
            p["location"] = _mat_pt(_mat_inv(pmat), w_orig)
        world_mats[p["key"]] = (w_lin, tuple(w_orig))
        wmin, wmax = [round(w_orig[i] + rmin[i], 6) for i in range(3)], [round(w_orig[i] + rmax[i], 6) for i in range(3)]
        p["world_bounds"], p["spec_hash"] = [wmin, wmax], part_spec_hash(p)
        bounds_map[p["key"]] = (wmin, wmax)
    return ordered, {p["key"]: p["world_bounds"] for p in ordered}

def reconcile_assembly_plan(
    assembly_id, desired_parts, existing_objects, *,
    mode="UPSERT", prune=False, strict_names=False, force_overwrite_modified=False,
):
    """Pure-Python upsert/ownership reconciliation enforcing CONTRIBUTING.md safety invariants."""
    desired_by_full = {p["full_key"]: p for p in desired_parts}
    roots, owned_by_key, unrelated_by_name, ambiguous = [], {}, {}, []
    for info in existing_objects or ():
        ar, ak = info.get("assembly_root"), info.get("assembly_key")
        if ar == assembly_id and info.get("is_root") and not ak: roots.append(info)
        elif ar == assembly_id and ak:
            if ak in owned_by_key: ambiguous.append({"assembly_key": ak, "handles": [owned_by_key[ak]["handle"], info["handle"]]})
            else: owned_by_key[ak] = info
        else: unrelated_by_name[info["name"]] = info
    plan = {"assembly_id": assembly_id, "manifest": assembly_manifest_hash(p["key"] for p in desired_parts),
            "root_action": "REUSE" if roots else "CREATE", "root_existing": roots[0] if roots else None,
            "create": [], "update": [], "reuse": [], "prune": [], "conflicts": [],
            "name_collisions": [], "ambiguous": ambiguous, "ok": True, "error_code": None, "error_message": None}
    if len(roots) > 1 or ambiguous:
        plan.update(ok=False, error_code="AMBIGUOUS_OWNERSHIP", error_message=f"Duplicate owned assembly root or _angelo_assembly_key for {assembly_id!r}"); return plan
    if str(mode).upper() == "CREATE" and (roots or owned_by_key):
        plan.update(ok=False, error_code="ASSEMBLY_EXISTS", error_message=f"Assembly {assembly_id!r} already exists (use mode='UPSERT')"); return plan
    _is_mod = lambda ex: ex.get("stored_fingerprint") is not None and ex.get("current_fingerprint") is not None and ex["stored_fingerprint"] != ex["current_fingerprint"]
    for part in desired_parts:
        ex = owned_by_key.get(part["full_key"])
        if ex is None:
            if part["name"] in unrelated_by_name:
                plan["name_collisions"].append({"key": part["key"], "name": part["name"], "unrelated_handle": unrelated_by_name[part["name"]]["handle"]})
            plan["create"].append(part)
        else:
            mod = _is_mod(ex)
            if mod and not force_overwrite_modified: plan["conflicts"].append({"key": part["key"], "handle": ex["handle"], "name": ex["name"], "reason": "MODIFIED_BY_USER"})
            elif not mod and ex.get("stored_spec_hash") == part["spec_hash"]: plan["reuse"].append({"part": part, "existing": ex})
            else: plan["update"].append({"part": part, "existing": ex, "forced": mod})
    if prune:
        for fk, ex in sorted(owned_by_key.items()):
            if fk in desired_by_full: continue
            if _is_mod(ex) and not force_overwrite_modified: plan["conflicts"].append({"key": fk, "handle": ex["handle"], "name": ex["name"], "reason": "MODIFIED_SURPLUS_MEMBER"})
            else: plan["prune"].append(ex)
    if plan["conflicts"]:
        plan.update(ok=False, error_code="CONFLICT", error_message=f"Refusing to overwrite/prune modified members ({', '.join(c['key'] for c in plan['conflicts'][:6])}); pass force_overwrite_modified=true")
    elif strict_names and plan["name_collisions"]:
        plan.update(ok=False, error_code="NAME_COLLISION", error_message=f"Unrelated objects hold requested names ({', '.join(c['name'] for c in plan['name_collisions'][:6])}) with strict_names=true")
    return plan

def canonical_scene_assemble(result, _raw):
    p = result["parameters"]
    if isinstance(p.get("scale"), list) and any(abs(float(v)) < 1e-6 for v in p["scale"]):
        raise ValueError("scene_assemble scale components must be nonzero")
    try:
        expand_assembly_parts(p["assembly_id"], p.get("defs") or {}, p["parts"],
                              root_location=p["location"], root_rotation_deg=p["rotation_deg"], root_scale=p["scale"])
    except (ArithmeticError, KeyError, IndexError, TypeError) as err:
        raise ValueError(f"scene_assemble invalid parameters: {err}") from None

def scene_assemble_spec_rules(): return {"scene_assemble": canonical_scene_assemble}

def scene_assemble_references(operation):
    if operation.get("kind") != "scene_assemble": return []
    p, refs, seen = operation.get("parameters") or {}, [], set()
    try: items, _ = expand_assembly_parts(p["assembly_id"], p.get("defs") or {}, p.get("parts") or ())
    except Exception:
        items = []
        def _collect(nodes):
            for it in nodes or ():
                if isinstance(it, dict): items.append(it); _collect(it.get("children"))
        _collect(p.get("parts")); _collect((p.get("defs") or {}).values())
    for item in items:
        pl = item.get("place") or {}
        for k in ("on", "against"):
            v = pl.get(k)
            if isinstance(v, str) and (v.startswith("$") or _EXT_REF_RE.match(v)) and v not in seen: seen.add(v); refs.append(v)
    return refs

def _part_work_counts(part, cache):
    kind = part["source_kind"]
    if kind == "EMPTY": return 0, 0, 0
    if kind == "MESH_DATA" and part.get("mesh_data"):
        nv, nf = len(part["mesh_data"]["verts"]), len(part["mesh_data"]["faces"]); return nv, max(nv, nf * 2), nf
    prim, gen, p = part.get("primitive"), part.get("generator"), part.get("params") or {}
    ck = (kind, prim, gen, json.dumps(p, sort_keys=True, separators=(",", ":")))
    if ck in cache: return cache[ck]
    if kind == "GENERATOR" and gen: res = generate_kit_work_counts("generate", {"generator": gen, "params": p}, (0, 0, 0))
    elif prim == "CUBE": res = (8, 12, 6)
    elif prim == "PLANE": res = (4, 4, 1)
    elif prim == "GRID": nx, ny = int(p.get("x_segments", 8)), int(p.get("y_segments", 8)); res = ((nx + 1) * (ny + 1), nx * (ny + 1) + ny * (nx + 1), nx * ny)
    elif prim == "UV_SPHERE": s, r = int(p.get("segments", 24)), int(p.get("rings", 12)); res = (s * (r - 1) + 2, s * (2 * r - 1), s * r)
    elif prim == "ICO_SPHERE": m = 4 ** int(p.get("subdivisions", 2)); res = (10 * m + 2, 30 * m, 20 * m)
    elif prim in ("CYLINDER", "CONE"): s = int(p.get("segments", p.get("vertices", 24))); res = (2 * s, 3 * s, s + 2)
    elif prim == "CIRCLE": s = int(p.get("segments", p.get("vertices", 24))); res = (s, s, 1 if p.get("fill") else 0)
    elif prim == "TORUS": a, b = int(p.get("major_segments", 32)), int(p.get("minor_segments", 12)); res = (a * b, 2 * a * b, a * b)
    elif prim == "PIPE": s = int(p.get("segments", 24)); res = (4 * s, 8 * s, 4 * s)
    else: res = (8, 12, 6)
    cache[ck] = res
    return res

def scene_assemble_work_counts(kind, params, base_counts):
    if kind != "scene_assemble": return None
    v, e, f, cache = int(base_counts[0]), int(base_counts[1]), int(base_counts[2]), {}
    try:
        expanded, _ = expand_assembly_parts(params["assembly_id"], params.get("defs") or {}, params.get("parts") or ())
        for part in expanded: pv, pe, pf = _part_work_counts(part, cache); v += pv; e += pe; f += pf
        return v, e, f
    except Exception:
        n = max(1, len(params.get("parts") or ())); return v + n * 64, e + n * 128, f + n * 64
