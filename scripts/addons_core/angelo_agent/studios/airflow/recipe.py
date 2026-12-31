# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Safe, bounded declarative physics recipe AST compiler, digester & evaluator (NO_NUMPY_OK).

Closes the declarative parameter-modulation workflow without Python ``eval``/``exec``.
Supports scalar & 3-vector expressions over frame index, normalized time, and scene
custom-property attributes with full-graph cycle detection, duplicate-binding checks,
unit validation, canonical serialization, and deterministic SHA-256 recipe digests.
"""

import hashlib
import json
import math

from .spec import MAX_RECIPE_NODES, RECIPE_NODE_OPS, RECIPE_TARGET_PARAMS

_ALLOWED_OPS = frozenset(RECIPE_NODE_OPS)
_ALLOWED_TARGETS = frozenset(RECIPE_TARGET_PARAMS)

_TARGET_META = {
    "wind_speed": {"kind": "scalar", "units": "m/s", "min": 0.0, "max": 80.0},
    "wind_vec": {"kind": "vector3", "units": "m/s", "min": -80.0, "max": 80.0},
    "air_density": {"kind": "scalar", "units": "kg/m^3", "min": 0.05, "max": 10.0},
    "vorticity": {"kind": "scalar", "units": "1", "min": 0.0, "max": 3.0},
    "nozzle_strength": {"kind": "scalar", "units": "1", "min": 0.0, "max": 1.0},
}


class RecipeValidationError(ValueError):
    """Raised when a declarative physics recipe violates safety, cycle, or domain rules."""


def _finite(val, label, default=None):
    if val is None and default is not None:
        val = default
    try:
        fv = float(val)
    except (TypeError, ValueError) as exc:
        raise RecipeValidationError(f"Invalid number in recipe field {label!r}: {val!r}") from exc
    if not math.isfinite(fv):
        raise RecipeValidationError(f"Non-finite number in recipe field {label!r}")
    return fv


def validate_recipe_binding(binding):
    """Validate and canonicalize a single declarative parameter binding; returns canonical dict."""
    if not isinstance(binding, dict):
        raise RecipeValidationError("Recipe binding must be an object")
    param = str(binding.get("parameter") or "").strip()
    if param not in _ALLOWED_TARGETS:
        raise RecipeValidationError(f"Unsupported recipe target parameter {param!r}")
    out_id = str(binding.get("output_node") or "").strip()
    raw_nodes = binding.get("nodes")
    if not isinstance(raw_nodes, (list, tuple)) or not raw_nodes:
        raise RecipeValidationError(f"Recipe binding {param!r} requires at least one node")
    if len(raw_nodes) > MAX_RECIPE_NODES:
        raise RecipeValidationError(
            f"Recipe binding {param!r} exceeds max {MAX_RECIPE_NODES} nodes ({len(raw_nodes)})"
        )

    nodes_by_id = {}
    ordered_nodes = []
    for raw in raw_nodes:
        if not isinstance(raw, dict):
            raise RecipeValidationError("Recipe node must be an object")
        nid = str(raw.get("id") or "").strip()
        op = str(raw.get("op") or "").strip().upper()
        if not nid:
            raise RecipeValidationError("Recipe node missing 'id'")
        if nid in nodes_by_id:
            raise RecipeValidationError(f"Duplicate recipe node id {nid!r}")
        if op not in _ALLOWED_OPS:
            raise RecipeValidationError(f"Unsupported recipe op {op!r} on node {nid!r}")
        inputs = [str(x).strip() for x in (raw.get("inputs") or ())]
        cnode = {"id": nid, "op": op, "inputs": inputs}
        if op == "CONSTANT":
            if raw.get("vec") is not None:
                vec = [_finite(c, f"{nid}.vec") for c in raw["vec"]]
                if len(vec) != 3:
                    raise RecipeValidationError(f"CONSTANT node {nid!r} vec must have 3 elements")
                cnode["vec"] = vec
            else:
                cnode["value"] = _finite(raw.get("value"), f"{nid}.value", default=0.0)
        elif op == "ATTRIBUTE":
            attr = str(raw.get("attribute") or "").strip()
            if not attr or "." in attr or "/" in attr:
                raise RecipeValidationError(f"ATTRIBUTE node {nid!r} needs a plain attribute name")
            cnode["attribute"] = attr
            if raw.get("default") is not None:
                cnode["default"] = _finite(raw.get("default"), f"{nid}.default")
        elif op == "CURVE":
            pts = raw.get("points") or ()
            if not isinstance(pts, (list, tuple)) or len(pts) < 2:
                raise RecipeValidationError(f"CURVE node {nid!r} requires at least 2 control points")
            parsed_pts = []
            for p_i, p in enumerate(pts):
                if not isinstance(p, (list, tuple)) or len(p) != 2:
                    raise RecipeValidationError(f"CURVE node {nid!r} point[{p_i}] must be a 2-element [x, y] pair")
                parsed_pts.append([_finite(p[0], f"{nid}.x"), _finite(p[1], f"{nid}.y")])
            cnode["points"] = sorted(parsed_pts, key=lambda p: p[0])
            if len(inputs) != 1:
                raise RecipeValidationError(f"CURVE node {nid!r} requires exactly 1 input")
        elif op == "FRAME":
            if inputs:
                raise RecipeValidationError(f"FRAME node {nid!r} takes no inputs")
        elif op in ("ADD", "MULTIPLY"):
            if len(inputs) < 2:
                raise RecipeValidationError(f"{op} node {nid!r} requires at least 2 inputs")
        elif op == "CLAMP":
            if len(inputs) != 1:
                raise RecipeValidationError(f"CLAMP node {nid!r} requires 1 input")
            lo = _finite(raw.get("min_val"), f"{nid}.min_val", default=0.0)
            hi = _finite(raw.get("max_val"), f"{nid}.max_val", default=1.0)
            if lo > hi:
                lo, hi = hi, lo
            cnode["min_val"], cnode["max_val"] = lo, hi
        elif op == "REMAP":
            if len(inputs) != 1:
                raise RecipeValidationError(f"REMAP node {nid!r} requires 1 input")
            cnode["in_min"] = _finite(raw.get("in_min"), f"{nid}.in_min", default=0.0)
            cnode["in_max"] = _finite(raw.get("in_max"), f"{nid}.in_max", default=1.0)
            cnode["out_min"] = _finite(raw.get("out_min"), f"{nid}.out_min", default=0.0)
            cnode["out_max"] = _finite(raw.get("out_max"), f"{nid}.out_max", default=1.0)
        elif op == "MIX":
            if len(inputs) != 3:
                raise RecipeValidationError(f"MIX node {nid!r} requires 3 inputs [a, b, factor]")
        elif op == "SMOOTHSTEP":
            if len(inputs) != 1:
                raise RecipeValidationError(f"SMOOTHSTEP node {nid!r} requires 1 input")
            cnode["in_min"] = _finite(raw.get("in_min"), f"{nid}.in_min", default=0.0)
            cnode["in_max"] = _finite(raw.get("in_max"), f"{nid}.in_max", default=1.0)
        nodes_by_id[nid] = cnode
        ordered_nodes.append(cnode)

    if out_id not in nodes_by_id:
        raise RecipeValidationError(f"Recipe output_node {out_id!r} not found in nodes")

    # Topological cycle & missing-reference check.
    state = {}
    topo = []

    def _visit(nid):
        st = state.get(nid, 0)
        if st == 1:
            raise RecipeValidationError(f"Cycle detected in recipe at node {nid!r}")
        if st == 2:
            return
        state[nid] = 1
        node = nodes_by_id[nid]
        for dep in node["inputs"]:
            if dep not in nodes_by_id:
                raise RecipeValidationError(f"Recipe node {nid!r} references missing input {dep!r}")
            _visit(dep)
        state[nid] = 2
        topo.append(nid)

    # Validate ALL declared nodes (not only those reachable from output_node) so dead cycles never slip past!
    all_state = {}
    def _check_all(nid):
        st = all_state.get(nid, 0)
        if st == 1:
            raise RecipeValidationError(f"Cycle detected in recipe at node {nid!r}")
        if st == 2:
            return
        all_state[nid] = 1
        for dep in nodes_by_id[nid]["inputs"]:
            if dep not in nodes_by_id:
                raise RecipeValidationError(f"Recipe node {nid!r} references missing input {dep!r}")
            _check_all(dep)
        all_state[nid] = 2
    for nid in nodes_by_id:
        _check_all(nid)

    _visit(out_id)
    uses_frame = any(nodes_by_id[nid]["op"] == "FRAME" for nid in topo)
    attrs = sorted({nodes_by_id[nid]["attribute"] for nid in topo if nodes_by_id[nid]["op"] == "ATTRIBUTE"})
    meta = _TARGET_META[param]
    return {
        "parameter": param,
        "output_node": out_id,
        "nodes": [nodes_by_id[nid] for nid in topo],
        "units": meta["units"],
        "kind": meta["kind"],
        "depends_on_frame": uses_frame,
        "attributes": attrs,
    }


def _eval_curve_scalar(x, points):
    if x <= points[0][0]:
        return float(points[0][1])
    if x >= points[-1][0]:
        return float(points[-1][1])
    for i in range(len(points) - 1):
        x0, y0 = points[i]
        x1, y1 = points[i + 1]
        if x0 <= x <= x1:
            span = x1 - x0
            if abs(span) < 1e-12:
                return float(y1)
            t = (x - x0) / span
            return float(y0 + t * (y1 - y0))
    return float(points[-1][1])


def _is_vec(val):
    return isinstance(val, tuple) and len(val) == 3


def _bin_op(a, b, fn):
    if _is_vec(a) and _is_vec(b):
        return (fn(a[0], b[0]), fn(a[1], b[1]), fn(a[2], b[2]))
    if _is_vec(a):
        return (fn(a[0], b), fn(a[1], b), fn(a[2], b))
    if _is_vec(b):
        return (fn(a, b[0]), fn(a, b[1]), fn(a, b[2]))
    return fn(a, b)


def _unary_op(a, fn):
    if _is_vec(a):
        return (fn(a[0]), fn(a[1]), fn(a[2]))
    return fn(a)


def evaluate_recipe_binding(compiled_binding, *, frame=1, frame_start=1, frame_end=24, attributes=None):
    """Evaluate a validated declarative recipe binding at a given frame/attribute state (NO_NUMPY_OK)."""
    attrs = attributes or {}
    span = max(1.0, float(frame_end - frame_start))
    frame_norm = (float(frame) - float(frame_start)) / span
    vals = {}
    for node in compiled_binding["nodes"]:
        nid = node["id"]
        op = node["op"]
        if op == "CONSTANT":
            vals[nid] = tuple(float(c) for c in node["vec"]) if "vec" in node else float(node.get("value", 0.0))
        elif op == "FRAME":
            vals[nid] = float(frame_norm)
        elif op == "ATTRIBUTE":
            aname = node["attribute"]
            if aname in attrs:
                raw = attrs[aname]
            elif "default" in node:
                raw = node["default"]
            else:
                raise RecipeValidationError(f"Recipe ATTRIBUTE {aname!r} is unbound and has no default")
            if isinstance(raw, (list, tuple)):
                if len(raw) != 3:
                    raise RecipeValidationError(f"Recipe ATTRIBUTE {aname!r} sequence must have 3 elements, got {len(raw)}")
                vals[nid] = tuple(_finite(c, f"{nid}.{aname}") for c in raw)
            else:
                vals[nid] = _finite(raw, f"{nid}.{aname}")
        elif op == "CURVE":
            x = vals[node["inputs"][0]]
            pts = node["points"]
            vals[nid] = _unary_op(x, lambda v: _eval_curve_scalar(float(v), pts))
        elif op == "ADD":
            acc = vals[node["inputs"][0]]
            for dep in node["inputs"][1:]:
                acc = _bin_op(acc, vals[dep], lambda a, b: float(a) + float(b))
            vals[nid] = acc
        elif op == "MULTIPLY":
            acc = vals[node["inputs"][0]]
            for dep in node["inputs"][1:]:
                acc = _bin_op(acc, vals[dep], lambda a, b: float(a) * float(b))
            vals[nid] = acc
        elif op == "CLAMP":
            lo, hi = float(node["min_val"]), float(node["max_val"])
            vals[nid] = _unary_op(vals[node["inputs"][0]], lambda v: max(lo, min(hi, float(v))))
        elif op == "REMAP":
            i0, i1 = float(node["in_min"]), float(node["in_max"])
            o0, o1 = float(node["out_min"]), float(node["out_max"])
            denom = (i1 - i0) if abs(i1 - i0) > 1e-12 else 1.0
            vals[nid] = _unary_op(vals[node["inputs"][0]], lambda v: o0 + ((float(v) - i0) / denom) * (o1 - o0))
        elif op == "MIX":
            a_v, b_v, t_v = vals[node["inputs"][0]], vals[node["inputs"][1]], vals[node["inputs"][2]]
            tc = max(0.0, min(1.0, float(t_v[0] if _is_vec(t_v) else t_v)))
            vals[nid] = _bin_op(a_v, b_v, lambda a, b: float(a) * (1.0 - tc) + float(b) * tc)
        elif op == "SMOOTHSTEP":
            e0, e1 = float(node["in_min"]), float(node["in_max"])
            denom = (e1 - e0) if abs(e1 - e0) > 1e-12 else 1.0

            def _ss(v):
                t = max(0.0, min(1.0, (float(v) - e0) / denom))
                return t * t * (3.0 - 2.0 * t)

            vals[nid] = _unary_op(vals[node["inputs"][0]], _ss)
        # Validate every intermediate result stays finite (reject overflow/NaN).
        cur_v = vals[nid]
        if _is_vec(cur_v):
            if not all(math.isfinite(float(c)) for c in cur_v):
                raise RecipeValidationError(f"Non-finite intermediate vector at recipe node {nid!r}")
        elif not math.isfinite(float(cur_v)):
            raise RecipeValidationError(f"Non-finite intermediate scalar at recipe node {nid!r}")

    out_val = vals[compiled_binding["output_node"]]
    meta = _TARGET_META[compiled_binding["parameter"]]
    lo_b, hi_b = float(meta["min"]), float(meta["max"])
    if meta["kind"] == "vector3":
        if not _is_vec(out_val):
            out_val = (float(out_val), 0.0, 0.0)
        return tuple(max(lo_b, min(hi_b, float(c))) for c in out_val)
    scalar = float(out_val[0] if _is_vec(out_val) else out_val)
    return max(lo_b, min(hi_b, scalar))


def compile_physics_recipe(config_dict, *, participants=None, backend_caps=None):
    """Build a canonical, SHA-256-digested physics recipe manifest for INSPECT_RECIPE & staging."""
    bindings = []
    seen_params = set()
    for raw_b in (config_dict.get("recipes") or ()):
        cb = validate_recipe_binding(raw_b)
        if cb["parameter"] in seen_params:
            raise RecipeValidationError(f"Duplicate recipe binding for parameter {cb['parameter']!r}")
        seen_params.add(cb["parameter"])
        bindings.append(cb)
    for idx, noz in enumerate(config_dict.get("nozzles") or ()):
        if isinstance(noz, dict) and str(noz.get("shape") or "").upper() == "MESH":
            obj_ref = noz.get("object")
            if not isinstance(obj_ref, str) or not obj_ref.strip():
                raise RecipeValidationError(f"MESH nozzle #{idx} requires a non-empty 'object' reference")
    norm_parts = {
        str(k): sorted(str(x) for x in (v or ()))
        for k, v in (participants or {}).items()
        if v
    }
    canonical = {
        "schema_version": 2,
        "preset": str(config_dict.get("preset") or "CUSTOM").upper(),
        "cell_size_m": round(float(config_dict.get("cell_size_m", 0.04)), 6),
        "max_cells": int(config_dict.get("max_cells", 262144)),
        "air_density": round(float(config_dict.get("air_density", 1.225)), 5),
        "ambient_wind": [round(float(c), 5) for c in (config_dict.get("ambient_wind") or (0.0, 0.0, 0.0))],
        "vorticity": round(float(config_dict.get("vorticity", 0.35)), 5),
        "viscosity": round(float(config_dict.get("viscosity", 1.5e-5)), 8),
        "cloth_permeability": round(float(config_dict.get("cloth_permeability", 0.05)), 5),
        "cloth_drag_coeff": round(float(config_dict.get("cloth_drag_coeff", 1.2)), 5),
        "hair_drag_coeff": round(float(config_dict.get("hair_drag_coeff", 1.1)), 5),
        "hair_sheltering": round(float(config_dict.get("hair_sheltering", 0.45)), 5),
        "two_way": bool(config_dict.get("two_way", True)),
        "use_bfecc": bool(config_dict.get("use_bfecc", True)),
        "substeps": int(config_dict.get("substeps", 2)),
        "pressure_iters": int(config_dict.get("pressure_iters", 32)),
        "domain_padding_m": round(float(config_dict.get("domain_padding_m", 0.35)), 5),
        "domain_bounds": (
            [round(float(c), 5) for c in config_dict["domain_bounds"]]
            if config_dict.get("domain_bounds") is not None else None
        ),
        "backend": str(config_dict.get("backend") or "AUTO").upper(),
        "nozzles": list(config_dict.get("nozzles") or ()),
        "participants": norm_parts,
        "bindings": bindings,
    }
    blob = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    digest = hashlib.sha256(blob).hexdigest()
    return {
        "recipe": canonical,
        "digest": digest,
        "binding_count": len(bindings),
        "backend_caps": dict(backend_caps or {}),
    }
