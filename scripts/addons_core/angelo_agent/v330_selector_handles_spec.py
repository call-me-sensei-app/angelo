# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python schemas and validation for Selector v2 wiring & topology result handles (NO_NUMPY_OK)."""

import re

from . import action_selectors as _legacy_selectors
from .action_schema_types import MAX_FACES, enum, integer, nullable, obj, text
from .action_selectors_v2 import DOMAINS, SELECTOR_V2_INNER, _validate_expect, validate_selector_v2

HANDLE_NAME_PATTERN = r"^\$[A-Za-z][A-Za-z0-9_]{0,31}$"
HANDLE_NAME_RE = re.compile(HANDLE_NAME_PATTERN)

RESULT_SLOT_NAMES = (
    "inner", "rim", "cap", "side",
    "new_faces", "new_edges", "new_verts",
    "bevel_faces", "bevel_edges", "boundary_edges",
    "selected_faces", "selected_edges", "selected_verts",
)
RESULT_SLOT_DOMAINS = {
    "inner": "FACE", "rim": "FACE", "cap": "FACE", "side": "FACE",
    "new_faces": "FACE", "bevel_faces": "FACE", "selected_faces": "FACE",
    "new_edges": "EDGE", "bevel_edges": "EDGE", "boundary_edges": "EDGE", "selected_edges": "EDGE",
    "new_verts": "VERT", "selected_verts": "VERT",
}

_HANDLE_TEXT = text(33, pattern=HANDLE_NAME_PATTERN)
_OUT_SLOT_PATTERN = r"^(?:inner|rim|cap|side|new_(?:faces|edges|verts)|bevel_(?:faces|edges)|boundary_edges|selected_(?:faces|edges|verts))$"
OUT_DICT_SCHEMA = {
    "type": "object", "properties": {}, "additionalProperties": _HANDLE_TEXT,
    "propertyNames": {"pattern": _OUT_SLOT_PATTERN}, "minProperties": 1, "maxProperties": len(RESULT_SLOT_NAMES),
}
# Omit top-level 'default' on new optional parameters so existing canonical operation dicts remain unchanged when omitted.
OUT_SCHEMA = {"oneOf": [OUT_DICT_SCHEMA, _HANDLE_TEXT, {"type": "null"}]}
EXPECT_COUNT_OBJ = obj({
    "min": nullable(integer(0, MAX_FACES)),
    "max": nullable(integer(0, MAX_FACES)),
    "exactly": nullable(integer(0, MAX_FACES)),
})
EXPECT_COUNT_SCHEMA = {"oneOf": [integer(0, MAX_FACES), EXPECT_COUNT_OBJ, {"type": "null"}]}
OPTIONAL_SELECTOR_V2 = {"oneOf": [SELECTOR_V2_INNER, {"type": "null"}]}
OPTIONAL_SELECTOR_DOMAIN = {"oneOf": [enum(DOMAINS), {"type": "null"}]}

FACE_SELECTOR_V2_KINDS = frozenset({
    "mesh_extrude", "mesh_inset", "mesh_subdivide", "mesh_delete", "mesh_smart_extrude",
})
EDGE_SELECTOR_V2_KINDS = frozenset({"mesh_bevel", "mesh_set_flow"})
BRIDGE_SELECTOR_V2_KINDS = frozenset({"mesh_bridge_fill"})
SELECTOR_V2_MESH_KINDS = FACE_SELECTOR_V2_KINDS | EDGE_SELECTOR_V2_KINDS | BRIDGE_SELECTOR_V2_KINDS
HANDLE_OUT_KINDS = SELECTOR_V2_MESH_KINDS | frozenset({"operator_run"})

_VERT_OPERATORS = frozenset({
    "mesh.vertices_smooth", "mesh.vertices_smooth_laplacian", "mesh.merge", "mesh.remove_doubles",
    "mesh.dissolve_verts", "mesh.extrude_verts_indiv", "mesh.vert_connect", "mesh.vert_connect_concave",
    "mesh.vert_connect_nonplanar", "mesh.vert_connect_path", "mesh.reorder_vertices_spatial",
})
_EDGE_OPERATORS = frozenset({
    "mesh.mark_sharp", "mesh.mark_seam", "mesh.bridge_edge_loops", "mesh.subdivide_edgering",
    "mesh.dissolve_edges", "mesh.delete_edgeloop", "mesh.edge_collapse", "mesh.edge_rotate",
    "mesh.edge_split", "mesh.edges_select_sharp", "mesh.extrude_edges_indiv", "mesh.fill_holes",
    "mesh.fill_grid", "mesh.select_edge_loop_multi", "mesh.select_edge_ring_multi",
    "mesh.select_boundary_loop_multi", "mesh.space_edge_loops_evenly", "mesh.loop_to_region",
})


def attach_selector_v2_fields(parameter_schemas):
    """Attach optional Selector v2, expect_count, and out handle schemas to the 8 modeling verbs."""
    for kind in SELECTOR_V2_MESH_KINDS:
        schema = parameter_schemas.get(kind)
        if not isinstance(schema, dict) or "properties" not in schema:
            continue
        props = schema["properties"]
        props.setdefault("selector", OPTIONAL_SELECTOR_V2)
        props.setdefault("expect_count", EXPECT_COUNT_SCHEMA)
        props.setdefault("out", OUT_SCHEMA)


def normalize_expect_count(expect_count):
    """Normalize shorthand expect_count (int or {min, max, exactly}) into an expect dict or None."""
    if expect_count is None:
        return None
    if type(expect_count) is int:
        if expect_count < 0 or expect_count > MAX_FACES:
            raise ValueError(f"expect_count must be between 0 and {MAX_FACES}")
        return {"min": None, "max": None, "exactly": expect_count}
    if isinstance(expect_count, dict):
        _validate_expect(expect_count)
        lo, hi, ex = expect_count.get("min"), expect_count.get("max"), expect_count.get("exactly")
        if lo is None and hi is None and ex is None:
            raise ValueError("expect_count object requires at least one of min, max, or exactly")
        return {"min": lo, "max": hi, "exactly": ex}
    raise ValueError("expect_count must be a non-negative integer or {min, max, exactly} object")


def merge_selector_expect(selector, expect_count):
    """Combine top-level expect_count into a shallow copy of selector, refusing conflicting expect."""
    if selector is None or expect_count is None:
        return selector
    norm = normalize_expect_count(expect_count)
    if selector.get("expect") is not None:
        raise ValueError("Specify expect inside selector or top-level expect_count, not both")
    merged = dict(selector)
    merged["expect"] = norm
    return merged


def validate_out_spec(out):
    """Validate an operation's optional ``out`` handle mapping or single ``$step`` alias."""
    if out is None:
        return
    if isinstance(out, str):
        if not HANDLE_NAME_RE.fullmatch(out):
            raise ValueError("out alias must match $name (e.g. '$step1')")
        return
    if isinstance(out, dict):
        if not out:
            raise ValueError("out mapping cannot be empty")
        seen = {}
        for slot, handle in out.items():
            if slot not in RESULT_SLOT_DOMAINS:
                raise ValueError(f"Unsupported out slot {slot!r}; allowed: {', '.join(RESULT_SLOT_NAMES)}")
            if not isinstance(handle, str) or not HANDLE_NAME_RE.fullmatch(handle):
                raise ValueError(f"out.{slot} handle {handle!r} must match $name (e.g. '$panel')")
            if handle in seen:
                raise ValueError(f"out assigns duplicate handle {handle!r} to both {seen[handle]!r} and {slot!r}")
            seen[handle] = slot
        return
    raise ValueError("out must be a mapping of semantic slot names to $handle strings, or a single $step alias")


def collect_result_set_refs(selector):
    """Collect all unique ``result_set`` handles referenced anywhere in a Selector v2 tree."""
    refs = []
    if not isinstance(selector, dict):
        return refs

    def _walk(node):
        if not isinstance(node, dict):
            return
        rs = node.get("result_set")
        if isinstance(rs, str) and rs not in refs:
            refs.append(rs)
        for key in ("all_of", "any_of"):
            children = node.get(key)
            if isinstance(children, (list, tuple)):
                for child in children:
                    _walk(child)
        neg = node.get("not")
        if isinstance(neg, dict):
            _walk(neg)

    _walk(selector)
    return refs


def validate_selector_and_out(kind, params):
    """Validate legacy selectors, Selector v2, expect_count, and out handles for native actions."""
    face_sel, edge_sel = params.get("face_selector"), params.get("edge_selector")
    _legacy_selectors.validate_face_selector(face_sel, params.get("face_indices"))
    _legacy_selectors.validate_edge_selector(edge_sel, params.get("edge_indices"))

    sel_v2 = params.get("selector")
    expect_count = params.get("expect_count")
    out = params.get("out")
    if sel_v2 is not None and kind in HANDLE_OUT_KINDS:
        validate_selector_v2(sel_v2)
    if expect_count is not None and kind in HANDLE_OUT_KINDS:
        normalize_expect_count(expect_count)
        if sel_v2 is not None and sel_v2.get("expect") is not None:
            raise ValueError("Specify expect inside selector or top-level expect_count, not both")
    if out is not None and kind in HANDLE_OUT_KINDS:
        validate_out_spec(out)

    if kind in FACE_SELECTOR_V2_KINDS:
        if sel_v2 is not None and (params.get("face_indices") or face_sel is not None):
            raise ValueError("Choose face_indices, face_selector, or selector, not multiple")
        if kind in {"mesh_extrude", "mesh_inset", "mesh_subdivide", "mesh_delete"}:
            if not params["face_indices"] and face_sel is None and sel_v2 is None:
                raise ValueError("This mesh action requires explicit face indexes or a rule-based selector")
    elif kind in EDGE_SELECTOR_V2_KINDS:
        if sel_v2 is not None and (params.get("edge_indices") or edge_sel is not None):
            raise ValueError("Choose edge_indices, edge_selector, or selector, not multiple")
        if kind == "mesh_bevel" and not params["edge_indices"] and edge_sel is None and sel_v2 is None:
            raise ValueError("Bevel requires explicit edge indexes or a rule-based selector")


def validate_bridge_selector_and_out(params, op, is_edge_op):
    """Validate Selector v2, expect_count, and out on ``mesh_bridge_fill``."""
    sel_v2 = params.get("selector")
    expect_count = params.get("expect_count")
    out = params.get("out")
    if sel_v2 is not None:
        validate_selector_v2(sel_v2)
        if (params.get("edge_indices") is not None or params.get("edge_selector") is not None
                or params.get("face_indices") is not None or params.get("face_selector") is not None):
            raise ValueError(
                f"mesh_bridge_fill {op} cannot combine selector with edge_indices/edge_selector/face_indices/face_selector"
            )
    if expect_count is not None:
        normalize_expect_count(expect_count)
        if sel_v2 is not None and sel_v2.get("expect") is not None:
            raise ValueError("Specify expect inside selector or top-level expect_count, not both")
    if out is not None:
        validate_out_spec(out)
    return sel_v2 is not None


def _selector_domain_hints(selector):
    """Inspect leaf predicates in a Selector v2 tree for domain-specific clues."""
    hints = set()

    def _walk(node):
        if not isinstance(node, dict):
            return
        if any(node.get(k) is not None for k in ("area", "sides", "material", "material_index")):
            hints.add("FACE")
        if any(node.get(k) is not None for k in ("length", "angle")) or node.get("loop") or node.get("ring"):
            hints.add("EDGE")
        for key in ("all_of", "any_of"):
            for child in (node.get(key) or ()):
                _walk(child)
        if isinstance(node.get("not"), dict):
            _walk(node["not"])

    _walk(selector)
    return hints


def infer_operator_selector_domain(idname, selector, selector_domain=None, select_mode=None, handle_domains=None):
    """Infer VERT, EDGE, or FACE domain for ``operator_run`` when using Selector v2."""
    if selector_domain is not None:
        return selector_domain
    if select_mode is not None:
        return select_mode
    if handle_domains and len(handle_domains) == 1:
        return next(iter(handle_domains))
    hints = _selector_domain_hints(selector)
    if len(hints) == 1:
        return next(iter(hints))
    if idname in _VERT_OPERATORS:
        return "VERT"
    if idname in _EDGE_OPERATORS:
        return "EDGE"
    return "FACE"


def validate_operator_selector_and_out(idname, params, target_types, error_cls):
    """Validate Selector v2, selector_domain, expect_count, and out on ``operator_run``."""
    sel_v2 = params.get("selector")
    sel_dom = params.get("selector_domain")
    expect_count = params.get("expect_count")
    out = params.get("out")
    if sel_dom is not None and sel_v2 is None:
        raise error_cls("SELECTION", "selector_domain requires selector")
    if sel_v2 is not None:
        if "MESH" not in target_types:
            raise error_cls("SELECTION", "element selectors select mesh elements only")
        has_legacy = (any(params.get(k) for k in ("vertex_indices", "edge_indices", "face_indices"))
                      or any(params.get(k) is not None for k in ("vertex_selector", "edge_selector", "face_selector")))
        if has_legacy:
            raise error_cls("SELECTION", "selector cannot combine with legacy indices or vertex/edge/face_selector")
        if params["select"] not in (None, "SELECTOR"):
            raise error_cls("SELECTION", "selector requires select to be omitted or SELECTOR")
        if sel_dom is not None and params["select_mode"] not in (None, sel_dom):
            raise error_cls("SELECTION", "select_mode must match selector_domain")
        validate_selector_v2(sel_v2)
        params["select"] = "SELECTOR"
    if expect_count is not None:
        normalize_expect_count(expect_count)
        if sel_v2 is not None and sel_v2.get("expect") is not None:
            raise ValueError("Specify expect inside selector or top-level expect_count, not both")
    if out is not None:
        if "MESH" not in target_types:
            raise error_cls("SELECTION", "out topology result handles require a MESH operator")
        validate_out_spec(out)
