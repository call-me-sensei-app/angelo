# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed typed schemas, registry exports, and math dispatch for the 13 `generate` procedural kits (NO_NUMPY_OK)."""

import math

from .action_schema_types import (
    ALIAS,
    NULLABLE_POINTER,
    SCALE,
    _validate,
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
    vector,
)

GENERATOR_KINDS = (
    "STAIRS",
    "ARCH",
    "WALL",
    "WINDOW",
    "DOOR",
    "ROOF",
    "FENCE",
    "PIPE",
    "GEAR",
    "CHAIN",
    "ROCK",
    "TREE_SIMPLE",
    "SCATTER",
)

LIVE_GN_GENERATORS = frozenset({"STAIRS", "FENCE", "PIPE", "GEAR", "ROCK", "SCATTER"})
SHADE_MODES = ("FLAT", "SMOOTH", "AUTO_SMOOTH")

_POINT_3D = vector(limit=10000)
_POINT_2D_OR_3D = array(number(-10000, 10000), 2, 3)

_WALL_OPENING_SCHEMA = obj({
    "x": number(0.0, 100.0),
    "z": number(0.0, 50.0, 0.0),
    "width": number(0.05, 50.0),
    "height": number(0.05, 50.0),
    "arch_height": number(0.0, 25.0, 0.0),
}, required=("x", "width", "height"))

_WALL_CRENELLATIONS_SCHEMA = obj({
    "count": integer(1, 64, 4),
    "width": number(0.05, 10.0, 0.5),
    "height": number(0.05, 10.0, 0.45),
})

GENERATE_PARAMS_SCHEMAS = {
    "STAIRS": obj({
        "style": enum(("STRAIGHT", "SPIRAL", "L_SHAPED"), "STRAIGHT"),
        "steps": integer(2, 120, 12),
        "rise": number(0.05, 1.0, 0.18),
        "run": number(0.1, 2.0, 0.28),
        "width": number(0.3, 10.0, 1.2),
        "inner_radius": number(0.05, 10.0, 0.3),
        "turns": number(0.1, 4.0, 1.0),
        "stringer": boolean(True),
        "railing": boolean(False),
    }, default={}),
    "ARCH": obj({
        "style": enum(("SEMICIRCLE", "POINTED", "SEGMENTAL", "TUDOR"), "SEMICIRCLE"),
        "width": number(0.2, 20.0, 2.0),
        "spring_height": number(0.0, 20.0, 1.5),
        "depth": number(0.05, 10.0, 0.5),
        "thickness": number(0.05, 5.0, 0.3),
        "voussoirs": integer(4, 48, 11),
        "keystone": boolean(True),
    }, default={}),
    "WALL": obj({
        "length": number(0.2, 100.0, 6.0),
        "height": number(0.2, 50.0, 3.0),
        "thickness": number(0.05, 5.0, 0.3),
        "openings": array(_WALL_OPENING_SCHEMA, 0, 16, []),
        "crenellations": nullable(_WALL_CRENELLATIONS_SCHEMA),
    }, default={}),
    "WINDOW": obj({
        "width": number(0.2, 10.0, 1.2),
        "height": number(0.2, 10.0, 1.5),
        "depth": number(0.05, 2.0, 0.15),
        "frame_width": number(0.02, 0.5, 0.06),
        "mullions_x": integer(0, 8, 1),
        "mullions_y": integer(0, 8, 1),
        "sill": boolean(True),
    }, default={}),
    "DOOR": obj({
        "width": number(0.4, 5.0, 0.9),
        "height": number(1.0, 6.0, 2.1),
        "depth": number(0.05, 1.0, 0.12),
        "frame_width": number(0.02, 0.4, 0.07),
        "panels": integer(0, 6, 4),
        "handle_side": enum(("LEFT", "RIGHT"), "RIGHT"),
    }, default={}),
    "ROOF": obj({
        "style": enum(("GABLE", "HIP", "SHED", "CONE", "PYRAMID"), "GABLE"),
        "width": number(0.5, 50.0, 6.0),
        "depth": number(0.5, 50.0, 8.0),
        "height": number(0.2, 30.0, 2.5),
        "overhang": number(0.0, 3.0, 0.4),
        "thickness": number(0.02, 1.0, 0.15),
    }, default={}),
    "FENCE": obj({
        "length": number(0.5, 200.0, 6.0),
        "points": nullable(array(_POINT_2D_OR_3D, 2, 64)),
        "height": number(0.3, 10.0, 1.2),
        "post_spacing": number(0.3, 10.0, 2.0),
        "post_width": number(0.03, 0.5, 0.1),
        "rails": integer(1, 5, 2),
        "pickets_per_bay": integer(0, 24, 6),
    }, default={}),
    "PIPE": obj({
        "points": array(_POINT_3D, 2, 128, [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [1.0, 1.0, 0.0]]),
        "radius": number(0.005, 5.0, 0.1),
        "inner_radius": number(0.0, 4.99, 0.0),
        "segments": integer(6, 64, 16),
        "flanges": boolean(True),
    }, default={}),
    "GEAR": obj({
        "teeth": integer(6, 120, 16),
        "module": number(0.002, 2.0, 0.05),
        "thickness": number(0.005, 5.0, 0.1),
        "bore_radius": number(0.0, 50.0, 0.1),
        "pressure_angle_deg": number(10.0, 35.0, 20.0),
        "spokes": integer(0, 12, 0),
    }, default={}),
    "CHAIN": obj({
        "links": integer(2, 120, 10),
        "link_length": number(0.02, 2.0, 0.12),
        "link_width": number(0.01, 1.0, 0.06),
        "wire_radius": number(0.002, 0.2, 0.012),
        "segments": integer(6, 24, 10),
        "path": nullable(array(_POINT_3D, 2, 64)),
    }, default={}),
    "ROCK": obj({
        "radius": number(0.05, 50.0, 0.8),
        "subdivisions": integer(1, 4, 2),
        "roughness": number(0.0, 1.0, 0.35),
        "flatness": number(0.0, 0.9, 0.25),
        "seed": nullable(integer(0, 2147483647)),
    }, default={}),
    "TREE_SIMPLE": obj({
        "height": number(0.5, 50.0, 4.5),
        "trunk_radius": number(0.03, 3.0, 0.18),
        "crown_style": enum(("SPHERE", "CONE", "LAYERED", "CANOPY"), "SPHERE"),
        "branches": integer(0, 12, 4),
        "seed": nullable(integer(0, 2147483647)),
    }, default={}),
    "SCATTER": obj({
        "bounds_min": vector([-5.0, -5.0, 0.0], limit=10000),
        "bounds_max": vector([5.0, 5.0, 0.0], limit=10000),
        "surface": NULLABLE_POINTER,
        "source": NULLABLE_POINTER,
        "count": integer(1, 512, 24),
        "min_distance": number(0.0, 100.0, 0.5),
        "scale_range": array(number(0.01, 100.0), 2, 2, [0.8, 1.2]),
        "yaw_random": boolean(True),
        "align_normal": boolean(False),
        "seed": nullable(integer(0, 2147483647)),
    }, default={}),
}


def _generate_common(gen):
    return {
        "alias": ALIAS,
        "name": text(64, default="Angelo " + gen.replace("_", " ").title()),
        "generator": {"const": gen},
        "params": GENERATE_PARAMS_SCHEMAS[gen],
        "live_modifier": boolean(False),
        "material": nullable(text(64)),
        "shade": enum(SHADE_MODES, "AUTO_SMOOTH"),
        "collection": nullable(text(64)),
        "parent": NULLABLE_POINTER,
        "location": vector([0.0, 0.0, 0.0]),
        "rotation_deg": vector([0.0, 0.0, 0.0], limit=3600.0),
        "scale": SCALE,
        "seed": integer(0, 2147483647, 42),
    }


GENERATE_SCHEMA = {
    "oneOf": [obj(_generate_common(gen), required=("generator",)) for gen in GENERATOR_KINDS],
}

GENERATE_KIT_SCHEMAS = {"generate": GENERATE_SCHEMA}
GENERATE_KIT_SCENE_KINDS = frozenset()
GENERATE_KIT_CREATE_KINDS = frozenset({"generate"})
GENERATE_KIT_MUTATIONS = {"generate": ("object", "mesh", "modifiers", "materials")}
GENERATE_KIT_CREATES = {"generate": ["object", "mesh"]}
GENERATE_KIT_GEOMETRY_KEEPS = frozenset({"generate"})
GENERATE_KIT_NOTES = {
    "generate": (
        "generate: single-kind registry of 13 pure-Python watertight procedural kits "
        "(STAIRS, ARCH, WALL, WINDOW, DOOR, ROOF, FENCE, PIPE, GEAR, CHAIN, ROCK, TREE_SIMPLE, SCATTER) "
        "with optional live_modifier=true GeometryNodeTree builder for STAIRS/FENCE/PIPE/GEAR/ROCK/SCATTER."
    ),
}


def _validate_kit_params(gen, kp):
    if gen == "PIPE":
        rad, ir = float(kp["radius"]), float(kp["inner_radius"])
        if ir > 0.0 and ir >= rad - 1e-5:
            raise ValueError("generate PIPE inner_radius must be strictly less than radius")
        pts = kp["points"]
        distinct = [pts[0]]
        for pt in pts[1:]:
            if math.dist(pt, distinct[-1]) > 1e-6:
                distinct.append(pt)
        if len(distinct) < 2:
            raise ValueError("generate PIPE points requires at least 2 distinct 3D points")
    elif gen == "WINDOW":
        if 2.0 * float(kp["frame_width"]) >= min(float(kp["width"]), float(kp["height"])) - 1e-4:
            raise ValueError("generate WINDOW 2 * frame_width must be less than min(width, height)")
    elif gen == "DOOR":
        fw = float(kp["frame_width"])
        if 2.0 * fw >= float(kp["width"]) - 1e-4 or fw >= float(kp["height"]) - 1e-4:
            raise ValueError("generate DOOR frame_width exceeds door width or height")
    elif gen == "WALL":
        for idx, op in enumerate(kp.get("openings") or ()):
            if float(op.get("arch_height", 0.0)) > float(op["height"]):
                raise ValueError(f"generate WALL openings[{idx}].arch_height exceeds opening height")
    elif gen == "CHAIN":
        wr, lw, ll = float(kp["wire_radius"]), float(kp["link_width"]), float(kp["link_length"])
        if wr * 2.5 >= lw:
            raise ValueError("generate CHAIN wire_radius is too large for link_width")
        if lw > ll * 1.25:
            raise ValueError("generate CHAIN link_width cannot exceed 1.25 * link_length")
    elif gen == "SCATTER":
        lo, hi = kp["bounds_min"], kp["bounds_max"]
        if any(lo[i] > hi[i] for i in range(3)):
            raise ValueError("generate SCATTER bounds_min must be <= bounds_max on every axis")
        sr = kp["scale_range"]
        if float(sr[0]) > float(sr[1]):
            raise ValueError("generate SCATTER scale_range[0] must be <= scale_range[1]")


def _validate_live_gn_params(gen, kp, raw_kp):
    unsupported = []
    if gen == "STAIRS":
        if kp.get("style") != "STRAIGHT":
            unsupported.append("style")
        if "stringer" in raw_kp:
            if raw_kp.get("stringer") is True:
                unsupported.append("stringer")
        else:
            kp["stringer"] = False
        if kp.get("railing"):
            unsupported.append("railing")
    elif gen == "FENCE":
        if kp.get("points") is not None:
            unsupported.append("points")
        if "pickets_per_bay" in raw_kp:
            if int(kp.get("pickets_per_bay", 0)) > 0:
                unsupported.append("pickets_per_bay")
        else:
            kp["pickets_per_bay"] = 0
    elif gen == "PIPE":
        if float(kp.get("inner_radius", 0.0)) > 0.0:
            unsupported.append("inner_radius")
        if "flanges" in raw_kp:
            if raw_kp.get("flanges") is True:
                unsupported.append("flanges")
        else:
            kp["flanges"] = False
    elif gen == "GEAR":
        if "bore_radius" in raw_kp:
            if float(kp.get("bore_radius", 0.0)) > 0.0:
                unsupported.append("bore_radius")
        else:
            kp["bore_radius"] = 0.0
        if abs(float(kp.get("pressure_angle_deg", 20.0)) - 20.0) > 1e-6:
            unsupported.append("pressure_angle_deg")
        if int(kp.get("spokes", 0)) > 0:
            unsupported.append("spokes")
    elif gen == "SCATTER":
        if kp.get("align_normal"):
            unsupported.append("align_normal")
        if kp.get("yaw_random") is False:
            unsupported.append("yaw_random")
    if unsupported:
        joined = ", ".join(unsupported)
        raise ValueError(
            f"generate {gen} with live_modifier=True does not support {joined}; pass live_modifier=False"
        )


def canonical_generate(result, _raw):
    """Cross-field validation for `generate` action."""
    p = result["parameters"]
    scale = p.get("scale")
    if isinstance(scale, list) and any(abs(float(v)) < 1e-6 for v in scale):
        raise ValueError("generate scale components must be nonzero")
    gen = p["generator"]
    if p.get("live_modifier"):
        if gen not in LIVE_GN_GENERATORS:
            allowed = ", ".join(sorted(LIVE_GN_GENERATORS))
            raise ValueError(f"generate live_modifier=True is only supported for: {allowed}")
        raw_p = (_raw.get("parameters") if isinstance(_raw, dict) and isinstance(_raw.get("parameters"), dict) else _raw) or {}
        raw_kp = raw_p.get("params") if isinstance(raw_p.get("params"), dict) else {}
        _validate_live_gn_params(gen, p["params"], raw_kp)
    _validate_kit_params(gen, p["params"])


def generate_kit_spec_rules():
    return {"generate": canonical_generate}


def generate_kit_references(operation):
    if operation.get("kind") != "generate":
        return []
    p = operation.get("parameters") or {}
    refs = []
    if isinstance(p.get("parent"), str) and p["parent"].strip():
        refs.append(p["parent"])
    kp = p.get("params") or {}
    if p.get("generator") == "SCATTER":
        for k in ("surface", "source"):
            v = kp.get(k)
            if isinstance(v, str) and v.strip():
                refs.append(v)
    return refs


def generate_kit_work_counts(kind, params, base_counts):
    if kind != "generate":
        return None
    gen = params.get("generator", "STAIRS")
    kp = params.get("params") or {}
    if gen == "STAIRS":
        st = int(kp.get("steps", 12))
        v = st * 24 + (st * 24 if kp.get("railing") else 0) + 64
        return v, v * 2, v
    if gen == "ARCH":
        vv = int(kp.get("voussoirs", 11))
        return vv * 12 + 32, vv * 24 + 48, vv * 8 + 24
    if gen == "WALL":
        ops = len(kp.get("openings") or ())
        cren = int((kp.get("crenellations") or {}).get("count", 0))
        boxes = (ops + 2) * (ops + 2) + cren + ops * 4
        return boxes * 12, boxes * 24, boxes * 10
    if gen in ("WINDOW", "DOOR"):
        parts = 16 + int(kp.get("mullions_x", 1)) + int(kp.get("mullions_y", 1)) + int(kp.get("panels", 4)) * 2
        return parts * 8, parts * 12, parts * 6
    if gen == "ROOF":
        return 128, 256, 128
    if gen == "FENCE":
        bays = max(1, int(math.ceil(float(kp.get("length", 6.0)) / max(0.3, float(kp.get("post_spacing", 2.0))))))
        boxes = bays * (2 + int(kp.get("rails", 2)) + int(kp.get("pickets_per_bay", 6))) + 4
        return boxes * 8, boxes * 12, boxes * 6
    if gen == "PIPE":
        n = max(2, len(kp.get("points") or ()))
        s = int(kp.get("segments", 16))
        mult = 2 if float(kp.get("inner_radius", 0.0)) > 0.0 else 1
        v = n * s * mult + s * 8
        return v, v * 2, v
    if gen == "GEAR":
        t = int(kp.get("teeth", 16))
        v = t * 24 + int(kp.get("spokes", 0)) * 16 + 64
        return v, v * 2, v
    if gen == "CHAIN":
        lk = int(kp.get("links", 10))
        s = int(kp.get("segments", 10))
        v = lk * s * s
        return v, v * 2, v
    if gen == "ROCK":
        m = 4 ** int(kp.get("subdivisions", 2))
        return 10 * m + 2, 30 * m, 20 * m
    if gen == "TREE_SIMPLE":
        br = int(kp.get("branches", 4))
        return 420 + br * 64, 960 + br * 128, 640 + br * 64
    if gen == "SCATTER":
        cnt = int(kp.get("count", 24))
        return cnt * 42, cnt * 120, cnt * 80
    return int(base_counts[0]), int(base_counts[1]), int(base_counts[2])


def _coerce_schema_ints(val, schema):
    if not isinstance(schema, dict):
        return val
    if "oneOf" in schema:
        if val is None:
            return None
        for cand in schema["oneOf"]:
            if cand.get("type") != "null":
                return _coerce_schema_ints(val, cand)
        return val
    t = schema.get("type")
    if t == "integer" and isinstance(val, float) and val.is_integer():
        return int(val)
    if t == "object" and isinstance(val, dict):
        props = schema.get("properties") or {}
        return {k: _coerce_schema_ints(v, props[k]) if k in props else v for k, v in val.items()}
    if t == "array" and isinstance(val, list) and "items" in schema:
        return [_coerce_schema_ints(v, schema["items"]) for v in val]
    return val


def validate_kit_part_params(generator, params, path="params"):
    """Validate and canonicalize kit ``params`` against ``GENERATE_PARAMS_SCHEMAS`` + cross-field rules."""
    gen = str(generator).upper()
    if gen not in GENERATE_PARAMS_SCHEMAS:
        raise ValueError(f"Unknown procedural kit generator {gen!r}")
    schema = GENERATE_PARAMS_SCHEMAS[gen]
    kp = _validate(_coerce_schema_ints(params or {}, schema), schema, path)
    _validate_kit_params(gen, kp)
    return kp


def dispatch_kit_math(generator, kit_params, seed=42):
    """Run the pure-Python geometry builder for ``generator`` -> ``(verts, faces, uvs, meta)``."""
    from . import generate_kit_arch_math as _arch
    from . import generate_kit_mech_math as _mech
    from . import generate_kit_nature_math as _nat

    gen = str(generator).upper()
    kp = dict(kit_params or {})
    if gen in ("ROCK", "TREE_SIMPLE", "SCATTER"):
        kp["seed"] = int(seed) if kp.get("seed") is None else int(kp["seed"])
    builders = {
        "STAIRS": _arch.build_stairs,
        "ARCH": _arch.build_arch,
        "WALL": _arch.build_wall,
        "WINDOW": _arch.build_window,
        "DOOR": _arch.build_door,
        "ROOF": _arch.build_roof,
        "PIPE": _mech.build_pipe,
        "GEAR": _mech.build_gear,
        "CHAIN": _mech.build_chain,
        "FENCE": _mech.build_fence,
        "ROCK": lambda p: _nat.build_rock(p, seed=seed),
        "TREE_SIMPLE": lambda p: _nat.build_tree_simple(p, seed=seed),
        "SCATTER": lambda p: _nat.build_scatter(p, seed=seed),
    }
    if gen not in builders:
        raise ValueError(f"Unknown procedural kit generator {gen!r}")
    return builders[gen](kp)
