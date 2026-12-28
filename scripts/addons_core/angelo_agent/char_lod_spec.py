# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed typed contract for Angelo v3.3.0 Morph-Preserving Character LOD0-LOD3 Chain (NO_NUMPY_OK)."""

from .action_schema_types import (
    NULLABLE_POINTER,
    array,
    boolean,
    integer,
    nullable,
    number,
    obj,
    text,
)

CHAR_LOD_CHAIN_SCHEMA = obj({
    "ratios": array(number(0.05, 0.95), 1, 4, [0.55, 0.28, 0.14]),
    "armature": NULLABLE_POINTER,
    "protect_morph_weight": number(0.0, 5.0, 2.0),
    "protect_painted_lines": boolean(True),
    "line_weight_group": nullable(text(63)),
    "line_threshold": number(0.05, 0.95, 0.22),
    "preserve_outlines": boolean(True),
    "weld_expressions": boolean(True),
    "preserve_shape_keys": boolean(True),
    "preserve_drivers": boolean(True),
    "reduce_skin_weights": boolean(True),
    "max_bone_influences": integer(1, 8, 4),
    "collection_name": nullable(text(63)),
    "lod_prefix": nullable(text(48)),
})

CHAR_LOD_SCHEMAS = {"char_lod_chain": CHAR_LOD_CHAIN_SCHEMA}
CHAR_LOD_SCENE_KINDS = frozenset()
CHAR_LOD_CREATE_KINDS = frozenset()
CHAR_LOD_GEOMETRY_KEEPS = frozenset({"char_lod_chain"})
CHAR_LOD_MUTATIONS = {"char_lod_chain": ("object", "mesh", "collection")}
CHAR_LOD_NOTES = {
    "char_lod_chain": (
        "Generates morph-preserving character LOD1-LOD3 meshes via meshoptimizer with morph-importance "
        "protection, exact retained-vertex & normal-constrained barycentric shape-key transfer "
        "(preserving relative keys, ranges, drivers), and <=4-bone skin weight reduction per LOD."
    ),
}


def char_lod_spec_rules():
    def _check_lod(result, _raw=None):
        ratios = result["parameters"].get("ratios") or []
        if not ratios:
            raise ValueError("char_lod_chain requires at least one LOD ratio")
        for i in range(1, len(ratios)):
            if float(ratios[i]) >= float(ratios[i - 1]):
                raise ValueError("char_lod_chain ratios must be strictly descending (e.g. [0.55, 0.28, 0.14])")
        return result

    return {"char_lod_chain": _check_lod}


def char_lod_references(operation):
    val = (operation.get("parameters") or {}).get("armature")
    return [val] if isinstance(val, str) and val else []


def toposort_key_meta(key_meta, ref_name):
    """Topologically sort shape-key metadata by ``relative_key`` dependency, raising ``ValueError`` on cycles."""
    by_name, state, ordered = {m["name"]: m for m in key_meta}, {}, []

    def _visit(name):
        st = state.get(name, 0)
        if st == 2:
            return
        if st == 1:
            raise ValueError(f"char_lod_chain: cyclic shape-key relative_key dependency involving '{name}'")
        state[name] = 1
        rel = by_name[name]["relative_key"]
        if rel != ref_name and rel in by_name:
            _visit(rel)
        state[name] = 2
        ordered.append(by_name[name])

    for m in key_meta:
        if state.get(m["name"], 0) == 0:
            _visit(m["name"])
    return ordered
