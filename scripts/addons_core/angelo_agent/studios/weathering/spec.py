# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python schema, refusal codes & dependency-cycle verifier for ``weathering_ops`` (NO_NUMPY_OK)."""

from __future__ import annotations

from ...action_schema_types import array, boolean, enum, integer, nullable, number, obj, text
from .scratches_math import (
    SCRATCHES_SCHEMA,
    SCRATCH_PRESET_NAMES,
    WEATHERING_EFFECT_TARGETS,
    validate_scratches_param,
)

WEATHERING_OPS = (
    "INSPECT",
    "DIAGNOSE",
    "ADD_MASKS",
    "APPLY_SHADER",
    "SCATTER_AROUND",
    "GROW_AROUND",
    "SHELL_DECAY",
    "BAKE",
    "FREEZE",
    "REMOVE",
    "RECIPE",
)

WEATHERING_PRESETS = (
    "RUSTED_CORRUGATED",
    "MOSSY_RUIN",
    "URBAN_GRIME",
    "DAMP_FLOODLINE",
    "DUSTY_INTERIOR",
    "PEELING_PAINT",
    "SOOT_SCORCH",
    "POST_APOC_SHACK",
    "WINTER_SNOWFALL",
)

EVALUATE_MODES = ("AUTO", "REST", "DEFORMED")
MASK_DETAIL_MODES = ("AUTO", "VERTEX", "SUBDIVIDE")
SCATTER_ON_MODES = ("GROUND", "HOST")
GROWTH_MODES = ("NONE", "IVY", "VINE", "ROOTS")
BAKE_RESOLUTIONS = ("512", "1024", "2048", "4096")
BAKE_MODES = ("PBR", "MASK_ATLAS")
RECEIPT_MODES = ("SUMMARY", "FULL")

MASK_ATTR_PREFIX = "angelo_w_"
MASK_ATTR_NAMES = (
    "angelo_w_ground",
    "angelo_w_proximity",
    "angelo_w_crevice",
    "angelo_w_edge_wear",
    "angelo_w_slope_up",
    "angelo_w_drip",
)
REST_ATTR_NAME = "angelo_w_rest"
MASKS_MODIFIER_NAME = "Angelo Weathering Masks"
DECAY_MODIFIER_NAME = "Angelo Shell Decay"
SHADER_GROUP_NAME = "Angelo_Weathering_Shader"
SHADER_NODE_NAME = "Angelo_Weathering_Splice"
SHADER_SPLICE_PROP = "angelo_weathering_splice_v1"
OBJECT_META_PROP = "angelo_weathering_meta_v1"

REFUSAL_CODES = (
    "WT_NO_TARGET",
    "WT_LINKED_DATA",
    "WT_NO_PRINCIPLED",
    "WT_SELF_IN_CONTACTS",
    "WT_DEPENDENCY_CYCLE",
    "WT_SHARED_MATERIAL_CONFLICT",
    "WT_TOPOLOGY_LOCKED",
    "WT_NO_SCATTER_ASSETS",
    "WT_NOT_APPLIED",
    "WT_COAT_ANISOTROPY_UNSUPPORTED",
    "WT_MISSING_UV_TANGENT",
    "WT_MISSING_SCRATCH_IMAGE",
    "WT_INVALID_SCRATCH_IMAGE",
)

WEATHERING_SCHEMA = obj(
    {
        "operation": enum(WEATHERING_OPS, "INSPECT"),
        "target_objects": array(text(64), 0, 64, []),
        "scratches": nullable(SCRATCHES_SCHEMA),
        "effect": enum(WEATHERING_EFFECT_TARGETS, "ALL"),
        "preset": enum(WEATHERING_PRESETS, "RUSTED_CORRUGATED"),
        "ground_object": nullable(text(64)),
        "contact_objects": array(text(64), 0, 64, []),
        "evaluate": enum(EVALUATE_MODES, "AUTO"),
        "mask_detail": enum(MASK_DETAIL_MODES, "AUTO"),
        "mask_subdiv_levels": integer(0, 3, 2),
        "ground_height_m": nullable(number(0.0, 50.0)),
        "contact_radius_m": nullable(number(0.0, 50.0)),
        "crevice_rays": integer(0, 16, 8),
        "slope_up_deg": nullable(number(0.0, 90.0)),
        "drip_length_m": nullable(number(0.0, 20.0)),
        "strength": nullable(number(0.0, 1.0)),
        "rust": nullable(number(0.0, 1.0)),
        "moss": nullable(number(0.0, 1.0)),
        "grime": nullable(number(0.0, 1.0)),
        "damp": nullable(number(0.0, 1.0)),
        "peel": nullable(number(0.0, 1.0)),
        "dust": nullable(number(0.0, 1.0)),
        "snow": nullable(number(0.0, 1.0)),
        "frost": nullable(number(0.0, 1.0)),
        "scatter_assets": array(text(64), 0, 16, []),
        "scatter_on": enum(SCATTER_ON_MODES, "GROUND"),
        "scatter_density": nullable(number(0.0, 100.0)),
        "growth_mode": nullable(enum(GROWTH_MODES)),
        "dent_depth_m": nullable(number(0.0, 0.2)),
        "dent_scale": number(0.1, 20.0, 2.5),
        "erosion": nullable(number(0.0, 1.0)),
        "cut_holes": boolean(False),
        "bake_resolution": enum(BAKE_RESOLUTIONS, "2048"),
        "bake_mode": enum(BAKE_MODES, "MASK_ATLAS"),
        "output_dir": nullable(text(512)),
        "single_user_materials": boolean(False),
        "allow_mix_fallback": boolean(False),
        "dry_run": boolean(False),
        "seed": integer(0, 1000000, 7),
        "receipt": enum(RECEIPT_MODES, "SUMMARY"),
    }
)

WEATHERING_SCHEMAS = {"weathering_ops": WEATHERING_SCHEMA}
WEATHERING_SCENE_KINDS = {"weathering_ops"}
WEATHERING_MUTATIONS = {
    "weathering_ops": ("scene", "object", "mesh", "materials", "images"),
}
WEATHERING_GEOMETRY_KEEPS = frozenset()
WEATHERING_NOTES = {
    "weathering_ops": (
        "Live UV-free weathering (rust/moss/grime/damp/peel/dust/snow/scratches), reversible anisotropic "
        "micro-scratches (scratches={preset,source,surface,amount,width_m,length_m}), shell decay, scatter & ivy · "
        "Not solid fracture -> fracture_edge_damage, UV paint -> pbr_paint_layer, stickers -> decal_place."
    ),
}


def detect_dependency_cycle(edges: dict[str, set[str]]) -> list[str] | None:
    """Detect any directed cycle in ``host -> contact_objects`` dependencies.

    Returns the cycle path as a list of object names (e.g. ``["A", "B", "A"]``) or ``None``.
    """
    state: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    parent: dict[str, str] = {}

    for start in sorted(edges.keys()):
        if state.get(start, 0) != 0:
            continue
        stack = [(start, iter(sorted(edges.get(start, ()))))]
        state[start] = 1
        while stack:
            node, children = stack[-1]
            nxt = next(children, None)
            if nxt is None:
                state[node] = 2
                stack.pop()
                continue
            if nxt == node:
                return [node, node]
            st = state.get(nxt, 0)
            if st == 1:
                cycle = [nxt]
                cur = node
                while cur != nxt and cur in parent:
                    cycle.append(cur)
                    cur = parent[cur]
                cycle.append(nxt)
                cycle.reverse()
                return cycle
            if st == 0:
                parent[nxt] = node
                state[nxt] = 1
                stack.append((nxt, iter(sorted(edges.get(nxt, ())))))
    return None


def validate_weathering_params(params: dict) -> None:
    """Pure-Python cross-field rules for ``v400_spec_rules`` (raises ValueError on violation)."""
    op = str(params.get("operation") or "INSPECT").upper()
    if op not in WEATHERING_OPS:
        raise ValueError(f"VALIDATION: unknown operation '{op}' (expected one of {WEATHERING_OPS})")
    if "preset" in params and params["preset"] is not None:
        preset = str(params["preset"]).upper()
        if preset not in WEATHERING_PRESETS:
            raise ValueError(f"VALIDATION: unknown preset '{preset}' (expected one of {WEATHERING_PRESETS})")
    targets = [str(t) for t in (params.get("target_objects") or ()) if t]
    if op not in {"INSPECT", "DIAGNOSE"} and not targets:
        raise ValueError(f"WT_NO_TARGET: {op} requires at least one object handle (o<n> or $alias) in target_objects")
    ground = str(params.get("ground_object") or "").strip()
    if ground and ground in targets:
        raise ValueError(f"WT_SELF_IN_CONTACTS: ground_object '{ground}' cannot also appear in target_objects")
    contacts = [str(c) for c in (params.get("contact_objects") or ()) if c]
    if targets and contacts:
        overlap = sorted(set(targets) & set(contacts))
        if overlap:
            raise ValueError(f"WT_SELF_IN_CONTACTS: target object(s) {overlap} cannot also appear in contact_objects")
    if op == "SCATTER_AROUND" and not (params.get("scatter_assets") or ()):
        raise ValueError("WT_NO_SCATTER_ASSETS: SCATTER_AROUND requires at least one object handle (o<n> or $alias) in scatter_assets")
    if op == "GROW_AROUND" and str(params.get("growth_mode") or "NONE").upper() == "NONE":
        raise ValueError("GROW_AROUND requires growth_mode in (IVY, VINE, ROOTS)")
    if "effect" in params and params["effect"] is not None:
        eff = str(params["effect"]).upper()
        if eff not in WEATHERING_EFFECT_TARGETS:
            raise ValueError(f"VALIDATION: unknown effect '{eff}' (expected one of {WEATHERING_EFFECT_TARGETS})")
    if params.get("scratches") is not None:
        validate_scratches_param(params.get("scratches"))


__all__ = (
    "BAKE_MODES",
    "BAKE_RESOLUTIONS",
    "DECAY_MODIFIER_NAME",
    "EVALUATE_MODES",
    "GROWTH_MODES",
    "MASK_ATTR_NAMES",
    "MASK_ATTR_PREFIX",
    "MASK_DETAIL_MODES",
    "MASKS_MODIFIER_NAME",
    "OBJECT_META_PROP",
    "RECEIPT_MODES",
    "REFUSAL_CODES",
    "REST_ATTR_NAME",
    "SCATTER_ON_MODES",
    "SHADER_GROUP_NAME",
    "SHADER_NODE_NAME",
    "SHADER_SPLICE_PROP",
    "WEATHERING_GEOMETRY_KEEPS",
    "WEATHERING_MUTATIONS",
    "WEATHERING_NOTES",
    "WEATHERING_OPS",
    "WEATHERING_PRESETS",
    "WEATHERING_SCENE_KINDS",
    "WEATHERING_SCHEMA",
    "WEATHERING_SCHEMAS",
    "detect_dependency_cycle",
    "validate_weathering_params",
)
