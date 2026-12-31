# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Aggregated Angelo v3.3.0 Tier-0 tools: angelo_query, angelo_measure & angelo_action_catalog_search (NO_NUMPY_OK).

Kept in a dedicated registry so ``tool_specs.py``, ``blender_tools.py``, and
``query_tool_ops.py`` stay cleanly within module line caps.
"""

import copy
import fnmatch
from itertools import islice
import json
import math
import re

from .measure_tool_spec import MEASURE_NAMES, MEASURE_TOOLS, validate_measure
from .query_tool_spec import NODE_FAMILIES, QUERY_NAMES, QUERY_TOOLS, validate_query

CATALOG_SEARCH_NAME = "angelo_action_catalog_search"
CATALOG_SCOPES = ("ACTION", "TOOL", "NODE_TYPE", "FEATURE")
NODE_ID_PREFIXES = ("ShaderNode", "GeometryNode", "FunctionNode", "CompositorNode",
                    "NodeReroute", "NodeGroupInput", "NodeGroupOutput")
ABSTRACT_NODES = frozenset({
    "Node", "NodeInternal", "ShaderNode", "GeometryNode", "CompositorNode", "FunctionNode",
    "ShaderNodeTree", "GeometryNodeTree", "CompositorNodeTree", "ShaderNodeCustomGroup",
    "GeometryNodeCustomGroup", "CompositorNodeCustomGroup",
})
_BASE_NODE_PROPS = frozenset({
    "rna_type", "type", "location", "location_absolute", "width", "height", "dimensions", "name", "label",
    "inputs", "outputs", "internal_links", "parent", "use_custom_color", "color", "select", "show_options",
    "show_preview", "hide", "mute", "show_texture", "bl_idname", "bl_label", "bl_description", "bl_icon",
    "bl_static_type", "bl_width_default", "bl_width_min", "bl_width_max", "bl_height_default",
    "bl_height_min", "bl_height_max", "warning_propagation",
})

CATALOG_SEARCH_TOOL = {
    "name": CATALOG_SEARCH_NAME,
    "description": (
        "Instant read-only search across Angelo scene-program actions (scope='ACTION'), top-level tools (scope='TOOL'), "
        "live Blender 5.3 node sockets (scope='NODE_TYPE'), built-in Angelo studios/features (scope='FEATURE'), or "
        "ultra-compact domain map (family_index=true). Supports single query or batch queries[]. No mutation or Undo."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "query": {"type": "string", "maxLength": 128,
                      "description": "Action kind, tool name, node bl_idname, feature, or keyword query."},
            "queries": {"type": "array", "minItems": 1, "maxItems": 8,
                        "items": {"type": "string", "minLength": 1, "maxLength": 128},
                        "description": "Batch 1-8 keyword queries in one read-only call."},
            "kinds": {"type": "array", "minItems": 1, "maxItems": 16,
                      "items": {"type": "string", "minLength": 1, "maxLength": 96},
                      "description": "Batch 1-16 exact action kinds returning compact <=600B signatures."},
            "studios": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 32}, "description": "Studio pack signatures in 1 call."},
            "profile": {"type": "string", "maxLength": 128, "description": "Studio profile name(s)."},
            "scope": {"type": "string", "enum": list(CATALOG_SCOPES), "default": "ACTION",
                      "description": "Search scope: ACTION (default), TOOL, NODE_TYPE, or FEATURE (built-in studios)."},
            "family_index": {"type": "boolean", "default": False,
                             "description": "Return ultra-compact (< 2 KB) domain-by-domain index of all action families."},
            "category": {"type": "string", "maxLength": 32,
                         "description": "Optional domain/category filter (or node family for scope='NODE_TYPE')."},
            "limit": {"type": "integer", "minimum": 1, "maximum": 25, "default": 6,
                      "description": "Maximum matches per query (1-25, default 6)."},
            "compact": {"type": "boolean",
                        "description": "Compact summaries for multi-match discovery (default true when limit > 1)."},
            "include_schema": {"type": "boolean", "default": False,
                               "description": "Include full parameter schemas and minimal_example on every match."},
        },
        "additionalProperties": False,
    },
    "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
}

V330_TOOLS = list(QUERY_TOOLS) + list(MEASURE_TOOLS) + [CATALOG_SEARCH_TOOL]
V330_NAMES = QUERY_NAMES | MEASURE_NAMES | frozenset({CATALOG_SEARCH_NAME})

# Compact pure-Python offline fallback table for Blender 5.3 core node types (NO_NUMPY_OK).
_OFFLINE_NODES = {
    "ShaderNodeBsdfPrincipled": ("Principled BSDF", "SHADER", [
        ("Base Color", "Base Color", "RGBA", [0.8, 0.8, 0.8, 1.0], False), ("Metallic", "Metallic", "VALUE", 0.0, False),
        ("Roughness", "Roughness", "VALUE", 0.5, False), ("IOR", "IOR", "VALUE", 1.5, False),
        ("Alpha", "Alpha", "VALUE", 1.0, False), ("Normal", "Normal", "VECTOR", [0.0, 0.0, 0.0], False),
        ("Subsurface Weight", "Subsurface Weight", "VALUE", 0.0, False), ("Specular IOR Level", "Specular IOR Level", "VALUE", 0.5, False),
        ("Coat Weight", "Coat Weight", "VALUE", 0.0, False), ("Emission Color", "Emission Color", "RGBA", [1.0, 1.0, 1.0, 1.0], False),
        ("Emission Strength", "Emission Strength", "VALUE", 0.0, False),
    ], [("BSDF", "BSDF", "SHADER")], [("distribution", "ENUM", "MULTI_GGX", ["GGX", "MULTI_GGX"]),
                                       ("subsurface_method", "ENUM", "RANDOM_WALK", ["BURLEY", "RANDOM_WALK", "RANDOM_WALK_SKIN"])]),
    "ShaderNodeTexNoise": ("Noise Texture", "SHADER", [
        ("Vector", "Vector", "VECTOR", [0.0, 0.0, 0.0], False), ("Scale", "Scale", "VALUE", 5.0, False),
        ("Detail", "Detail", "VALUE", 2.0, False), ("Roughness", "Roughness", "VALUE", 0.5, False),
        ("Distortion", "Distortion", "VALUE", 0.0, False),
    ], [("Fac", "Fac", "VALUE"), ("Color", "Color", "RGBA")], [("noise_dimensions", "ENUM", "3D", ["1D", "2D", "3D", "4D"]), ("normalize", "BOOLEAN", True, None)]),
    "ShaderNodeTexVoronoi": ("Voronoi Texture", "SHADER", [
        ("Vector", "Vector", "VECTOR", [0.0, 0.0, 0.0], False), ("Scale", "Scale", "VALUE", 5.0, False),
        ("Randomness", "Randomness", "VALUE", 1.0, False),
    ], [("Distance", "Distance", "VALUE"), ("Color", "Color", "RGBA"), ("Position", "Position", "VECTOR")],
     [("feature", "ENUM", "F1", ["F1", "F2", "SMOOTH_F1", "DISTANCE_TO_EDGE", "N_SPHERE_RADIUS"])]),
    "ShaderNodeTexImage": ("Image Texture", "SHADER", [("Vector", "Vector", "VECTOR", [0.0, 0.0, 0.0], False)],
                           [("Color", "Color", "RGBA"), ("Alpha", "Alpha", "VALUE")],
                           [("interpolation", "ENUM", "Linear", ["Linear", "Closest", "Cubic", "Smart"]),
                            ("extension", "ENUM", "REPEAT", ["REPEAT", "EXTEND", "CLIP", "MIRROR"])]),
    "ShaderNodeValToRGB": ("Color Ramp", "SHADER", [("Fac", "Fac", "VALUE", 0.5, False)], [("Color", "Color", "RGBA"), ("Alpha", "Alpha", "VALUE")], []),
    "ShaderNodeMix": ("Mix", "SHADER", [("Factor", "Factor_Float", "VALUE", 0.5, False), ("A", "A_Float", "VALUE", 0.0, False), ("B", "B_Float", "VALUE", 0.0, False)],
                      [("Result", "Result_Float", "VALUE")], [("data_type", "ENUM", "FLOAT", ["FLOAT", "VECTOR", "RGBA"]), ("blend_type", "ENUM", "MIX", ["MIX", "MULTIPLY", "ADD", "SCREEN"])]),
    "ShaderNodeBump": ("Bump", "SHADER", [("Strength", "Strength", "VALUE", 1.0, False), ("Distance", "Distance", "VALUE", 1.0, False),
                                          ("Height", "Height", "VALUE", 1.0, False), ("Normal", "Normal", "VECTOR", [0.0, 0.0, 0.0], False)],
                       [("Normal", "Normal", "VECTOR")], [("invert", "BOOLEAN", False, None)]),
    "ShaderNodeMapping": ("Mapping", "SHADER", [("Vector", "Vector", "VECTOR", [0.0, 0.0, 0.0], False), ("Location", "Location", "VECTOR", [0.0, 0.0, 0.0], False),
                                                ("Rotation", "Rotation", "VECTOR", [0.0, 0.0, 0.0], False), ("Scale", "Scale", "VECTOR", [1.0, 1.0, 1.0], False)],
                          [("Vector", "Vector", "VECTOR")], [("vector_type", "ENUM", "POINT", ["POINT", "TEXTURE", "VECTOR", "NORMAL"])]),
    "ShaderNodeTexCoord": ("Texture Coordinate", "SHADER", [], [("Generated", "Generated", "VECTOR"), ("Normal", "Normal", "VECTOR"), ("UV", "UV", "VECTOR"), ("Object", "Object", "VECTOR")], []),
    "ShaderNodeOutputMaterial": ("Material Output", "SHADER", [("Surface", "Surface", "SHADER", None, False), ("Volume", "Volume", "SHADER", None, False), ("Displacement", "Displacement", "VECTOR", [0.0, 0.0, 0.0], False)], [], []),
    "ShaderNodeBackground": ("Background", "SHADER", [("Color", "Color", "RGBA", [0.8, 0.8, 0.8, 1.0], False), ("Strength", "Strength", "VALUE", 1.0, False)], [("Background", "Background", "SHADER")], []),
    "ShaderNodeOutputWorld": ("World Output", "SHADER", [("Surface", "Surface", "SHADER", None, False), ("Volume", "Volume", "SHADER", None, False)], [], []),
    "ShaderNodeScript": ("Script", "SHADER", [], [], []),
    "GeometryNodeSetPosition": ("Set Position", "GEOMETRY", [
        ("Geometry", "Geometry", "GEOMETRY", None, False), ("Selection", "Selection", "BOOLEAN", True, False),
        ("Position", "Position", "VECTOR", [0.0, 0.0, 0.0], False), ("Offset", "Offset", "VECTOR", [0.0, 0.0, 0.0], False),
    ], [("Geometry", "Geometry", "GEOMETRY")], []),
    "GeometryNodeMeshCube": ("Cube", "GEOMETRY", [
        ("Size", "Size", "VECTOR", [1.0, 1.0, 1.0], False), ("Vertices X", "Vertices X", "INT", 2, False),
        ("Vertices Y", "Vertices Y", "INT", 2, False), ("Vertices Z", "Vertices Z", "INT", 2, False),
    ], [("Mesh", "Mesh", "GEOMETRY"), ("UV Map", "UV Map", "VECTOR")], []),
    "GeometryNodeMeshGrid": ("Grid", "GEOMETRY", [
        ("Size X", "Size X", "VALUE", 1.0, False), ("Size Y", "Size Y", "VALUE", 1.0, False),
        ("Vertices X", "Vertices X", "INT", 3, False), ("Vertices Y", "Vertices Y", "INT", 3, False),
    ], [("Mesh", "Mesh", "GEOMETRY"), ("UV Map", "UV Map", "VECTOR")], []),
    "GeometryNodeTransform": ("Transform Geometry", "GEOMETRY", [
        ("Geometry", "Geometry", "GEOMETRY", None, False), ("Translation", "Translation", "VECTOR", [0.0, 0.0, 0.0], False),
        ("Rotation", "Rotation", "ROTATION", [0.0, 0.0, 0.0], False), ("Scale", "Scale", "VECTOR", [1.0, 1.0, 1.0], False),
    ], [("Geometry", "Geometry", "GEOMETRY")], []),
    "GeometryNodeJoinGeometry": ("Join Geometry", "GEOMETRY", [("Geometry", "Geometry", "GEOMETRY", None, True)], [("Geometry", "Geometry", "GEOMETRY")], []),
    "GeometryNodeInstanceOnPoints": ("Instance on Points", "GEOMETRY", [
        ("Points", "Points", "GEOMETRY", None, False), ("Selection", "Selection", "BOOLEAN", True, False),
        ("Instance", "Instance", "GEOMETRY", None, False), ("Pick Instance", "Pick Instance", "BOOLEAN", False, False),
        ("Rotation", "Rotation", "ROTATION", [0.0, 0.0, 0.0], False), ("Scale", "Scale", "VECTOR", [1.0, 1.0, 1.0], False),
    ], [("Instances", "Instances", "GEOMETRY")], []),
    "GeometryNodeDistributePointsOnFaces": ("Distribute Points on Faces", "GEOMETRY", [
        ("Mesh", "Mesh", "GEOMETRY", None, False), ("Selection", "Selection", "BOOLEAN", True, False),
        ("Density", "Density", "VALUE", 10.0, False), ("Seed", "Seed", "INT", 0, False),
    ], [("Points", "Points", "GEOMETRY"), ("Normal", "Normal", "VECTOR"), ("Rotation", "Rotation", "ROTATION")],
     [("distribute_method", "ENUM", "RANDOM", ["RANDOM", "POISSON"])]),
    "GeometryNodeSubdivideMesh": ("Subdivide Mesh", "GEOMETRY", [("Mesh", "Mesh", "GEOMETRY", None, False), ("Level", "Level", "INT", 1, False)], [("Mesh", "Mesh", "GEOMETRY")], []),
    "FunctionNodeRandomValue": ("Random Value", "GEOMETRY", [("Min", "Min", "VALUE", 0.0, False), ("Max", "Max", "VALUE", 1.0, False), ("Seed", "Seed", "INT", 0, False)],
                                [("Value", "Value", "VALUE")], [("data_type", "ENUM", "FLOAT", ["FLOAT", "INT", "FLOAT_VECTOR", "BOOLEAN"])]),
    "NodeGroupInput": ("Group Input", "GEOMETRY", [], [("Geometry", "Geometry", "GEOMETRY")], []),
    "NodeGroupOutput": ("Group Output", "GEOMETRY", [("Geometry", "Geometry", "GEOMETRY", None, False)], [], []),
    "NodeReroute": ("Reroute", "ALL", [("Input", "Input", "CUSTOM", None, False)], [("Output", "Output", "CUSTOM")], []),
    "CompositorNodeGlare": ("Glare", "COMPOSITOR", [("Image", "Image", "RGBA", [1.0, 1.0, 1.0, 1.0], False)], [("Image", "Image", "RGBA")],
                            [("glare_type", "ENUM", "FOG_GLOW", ["FOG_GLOW", "BLOOM", "GHOSTS", "STREAKS", "SIMPLE_STAR"]), ("quality", "ENUM", "MEDIUM", ["HIGH", "MEDIUM", "LOW"])]),
    "CompositorNodeComposite": ("Composite", "COMPOSITOR", [("Image", "Image", "RGBA", [0.0, 0.0, 0.0, 1.0], False)], [], []),
    "CompositorNodeRLayers": ("Render Layers", "COMPOSITOR", [], [("Image", "Image", "RGBA"), ("Alpha", "Alpha", "VALUE")], []),
    "CompositorNodeBlur": ("Blur", "COMPOSITOR", [("Image", "Image", "RGBA", [1.0, 1.0, 1.0, 1.0], False), ("Size", "Size", "VALUE", 1.0, False)],
                           [("Image", "Image", "RGBA")], [("filter_type", "ENUM", "GAUSS", ["FLAT", "TENT", "QUAD", "CUBIC", "GAUSS", "FAST_GAUSS", "CATROM", "MITCH"])]),
    "CompositorNodeOutputFile": ("File Output", "COMPOSITOR", [("Image", "Image", "RGBA", [0.0, 0.0, 0.0, 1.0], False)], [], []),
}
from .matsynth_pbr_spec import MATSYNTH_OFFLINE_NODES as _MATSYNTH_OFFLINE_NODES  # noqa: E402
from .studios.weathering.scratches_math import ANGELO_SCRATCHES_OFFLINE_NODES as _SCRATCHES_OFFLINE_NODES; _OFFLINE_NODES.update(_MATSYNTH_OFFLINE_NODES); _OFFLINE_NODES.update(_SCRATCHES_OFFLINE_NODES)  # noqa: E402,E702


def node_family_of(bl_idname):
    if bl_idname.startswith("ShaderNode"): return "SHADER"
    if bl_idname.startswith(("GeometryNode", "FunctionNode")) or bl_idname in ("NodeGroupInput", "NodeGroupOutput"): return "GEOMETRY"
    if bl_idname.startswith("CompositorNode"): return "COMPOSITOR"
    return "ALL" if bl_idname == "NodeReroute" else "UNKNOWN"


def node_policy_flags(bl_idname, fam, has_geo_output=False):
    from . import node_generic
    denied = (bl_idname in node_generic.DENIED_NODES or bl_idname.startswith(node_generic.DENIED_PREFIXES)
              or bl_idname == "CompositorNodeOutputFile")
    if denied: return True, False
    if fam == "SHADER" or bl_idname == "NodeReroute":
        return False, bool(node_generic.is_generic(bl_idname) and bl_idname.startswith(node_generic.SHADER_PREFIXES))
    if fam == "GEOMETRY":
        bounded = (bl_idname in node_generic.GEOMETRY_BOUNDS or bl_idname in node_generic.AREA_BOUNDS
                   or bl_idname in ("NodeGroupInput", "NodeGroupOutput", "NodeReroute") or not has_geo_output)
        return False, bool(node_generic.is_generic(bl_idname) and bl_idname.startswith(node_generic.GEOMETRY_PREFIXES) and bounded)
    return False, False


def match_node_pattern(bl_idname, bl_label, pat_low):
    if not pat_low: return True
    if "*" in pat_low or "?" in pat_low:
        return fnmatch.fnmatchcase(bl_idname.lower(), pat_low) or fnmatch.fnmatchcase(bl_label.lower(), pat_low)
    return pat_low in bl_idname.lower() or pat_low in bl_label.lower()


def _json_safe_node_val(value):
    if value is None or isinstance(value, (bool, int, str)): return value
    if isinstance(value, float): return value if math.isfinite(value) else None
    if hasattr(value, "__iter__") and not isinstance(value, (bytes, bytearray, dict)):
        out = []
        for item in islice(value, 16):
            if isinstance(item, (bool, int, str)): out.append(item)
            elif isinstance(item, float): out.append(item if math.isfinite(item) else None)
            else:
                try: f = float(item); out.append(f if math.isfinite(f) else None)
                except (TypeError, ValueError): return None
        return out
    return None


def read_live_node_spec(node, bl_idname, fallback_fam):
    """Extract JSON-safe socket/property metadata from a live or duck-typed Blender Node."""
    fam = node_family_of(bl_idname)
    if fam == "UNKNOWN": fam = fallback_fam
    inputs = [{"name": str(getattr(s, "name", "")), "identifier": str(getattr(s, "identifier", "")),
               "type": str(getattr(s, "type", "")), "default_value": _json_safe_node_val(getattr(s, "default_value", None)),
               "is_multi_input": bool(getattr(s, "is_multi_input", False)), "enabled": bool(getattr(s, "enabled", True))}
              for s in getattr(node, "inputs", ())]
    outputs = [{"name": str(getattr(s, "name", "")), "identifier": str(getattr(s, "identifier", "")),
                "type": str(getattr(s, "type", "")), "enabled": bool(getattr(s, "enabled", True))}
               for s in getattr(node, "outputs", ())]
    props, rna = [], getattr(node, "bl_rna", None)
    for p in getattr(rna, "properties", ()):
        pid, ptype = getattr(p, "identifier", ""), getattr(p, "type", "")
        if not pid or pid in _BASE_NODE_PROPS or getattr(p, "is_readonly", False) or getattr(p, "is_hidden", False): continue
        if ptype not in ("ENUM", "BOOLEAN", "INT", "FLOAT", "STRING"): continue
        row = {"name": pid, "type": ptype, "default": _json_safe_node_val(getattr(node, pid, getattr(p, "default", None)))}
        if ptype == "ENUM":
            try: row["enum_items"] = [str(it.identifier) for it in getattr(p, "enum_items", ())][:32]
            except Exception: row["enum_items"] = []  # noqa: BLE001
        props.append(row)
    denied, admitted = node_policy_flags(bl_idname, fam, any(o["type"] == "GEOMETRY" for o in outputs))
    label = str(getattr(node, "bl_label", "") or getattr(rna, "name", "") or bl_idname)
    return {"bl_idname": str(getattr(node, "bl_idname", bl_idname)), "bl_label": label, "family": fam,
            "inputs": inputs, "outputs": outputs, "properties": props, "denied": denied, "generic_admitted": admitted}


def offline_introspect_node_types(*, explicit=None, pattern="", family="ALL", limit=16):
    """Deterministic pure-Python offline fallback for ``NODE_TYPE`` socket introspection."""
    from . import node_generic
    all_names = sorted(set(_OFFLINE_NODES) | set(node_generic.GEOMETRY_BOUNDS) | set(node_generic.AREA_BOUNDS) | set(node_generic.DENIED_NODES))
    pat_low = str(pattern or "").strip().lower()

    def _entry(name):
        spec = _OFFLINE_NODES.get(name)
        if spec is not None:
            label, fam, ins, outs, props = spec
            inputs = [{"name": n, "identifier": i, "type": t, "default_value": d, "is_multi_input": m, "enabled": True} for n, i, t, d, m in ins]
            outputs = [{"name": n, "identifier": i, "type": t, "enabled": True} for n, i, t in outs]
            properties = [{"name": n, "type": t, "default": d, **({"enum_items": e} if e else {})} for n, t, d, e in props]
        else:
            fam = node_family_of(name)
            label = name.removeprefix("GeometryNode").removeprefix("ShaderNode").removeprefix("CompositorNode") or name
            has_geo = name in node_generic.GEOMETRY_BOUNDS or name in node_generic.AREA_BOUNDS
            inputs = [{"name": "Geometry", "identifier": "Geometry", "type": "GEOMETRY", "default_value": None, "is_multi_input": False, "enabled": True}] if has_geo else []
            outputs = [{"name": "Geometry", "identifier": "Geometry", "type": "GEOMETRY", "enabled": True}] if has_geo else []
            properties = []
        denied, admitted = node_policy_flags(name, fam, any(o["type"] == "GEOMETRY" for o in outputs))
        return {"bl_idname": name, "bl_label": label, "family": fam, "inputs": inputs, "outputs": outputs,
                "properties": properties, "denied": denied, "generic_admitted": admitted}

    if explicit is not None:
        nodes, missing = [], []
        for name in explicit:
            if name in all_names: nodes.append(_entry(name))
            else:
                d, _a = node_policy_flags(name, node_family_of(name))
                missing.append(name)
                nodes.append({"bl_idname": name, "found": False, "denied": d, "generic_admitted": False})
        return {"source": "offline_fallback", "family": family, "total_matched": len(nodes) - len(missing),
                "nodes": nodes, **({"missing": missing} if missing else {})}
    matched = [e for n in all_names for e in (_entry(n),)
               if (family == "ALL" or e["family"] in (family, "ALL")) and match_node_pattern(n, e["bl_label"], pat_low)]
    matched.sort(key=lambda e: (e["bl_idname"].lower() != pat_low, not e["bl_idname"].lower().startswith(pat_low), e["bl_idname"]))
    return {"source": "offline_fallback", "family": family, "total_matched": len(matched), "nodes": matched[:limit]}


def validate_v330_tool(name, args):
    if name in QUERY_NAMES: return validate_query(name, args)
    if name in MEASURE_NAMES: return validate_measure(name, args)
    if name == CATALOG_SEARCH_NAME:
        if not isinstance(args, dict): raise ValueError("angelo_action_catalog_search arguments must be an object")
        allowed = set(CATALOG_SEARCH_TOOL["inputSchema"]["properties"])
        extra = set(args) - allowed
        if extra: raise ValueError("Unexpected arguments for angelo_action_catalog_search: %s" % ", ".join(sorted(extra)))
        out = {}
        if "query" in args:
            q = args["query"]
            if not isinstance(q, str) or len(q) > 128 or any(ord(c) < 32 for c in q): raise ValueError("query must be printable text <= 128 chars")
            out["query"] = q.strip()
        if "queries" in args:
            qs = args["queries"]
            if not isinstance(qs, list) or not (1 <= len(qs) <= 8): raise ValueError("queries must be a list of 1-8 non-empty strings")
            cleaned = []
            for item in qs:
                if not isinstance(item, str) or not item.strip() or len(item) > 128 or any(ord(c) < 32 for c in item):
                    raise ValueError("Each item in queries must be printable text (1-128 chars)")
                cleaned.append(item.strip())
            out["queries"] = cleaned
        if "kinds" in args:
            ks = args["kinds"]
            if not isinstance(ks, list) or not (1 <= len(ks) <= 16):
                raise ValueError("kinds must be a list of 1-16 non-empty action kind names")
            cleaned_k = []
            for item in ks:
                if not isinstance(item, str) or not item.strip() or len(item) > 96 or any(ord(c) < 32 for c in item):
                    raise ValueError("Each item in kinds must be printable text (1-96 chars)")
                cleaned_k.append(item.strip())
            out["kinds"] = cleaned_k
        if "studios" in args or "profile" in args:
            from . import studio_profiles
            out["studios"] = studio_profiles.extract_requested_profiles(args)
            if "profile" in args: out["profile"] = str(args["profile"])
        scope = args.get("scope", "ACTION")
        if type(scope) is not str or scope not in CATALOG_SCOPES: raise ValueError("scope must be one of: %s" % ", ".join(CATALOG_SCOPES))
        out["scope"] = scope
        fam_idx = args.get("family_index", False)
        if type(fam_idx) is not bool: raise ValueError("family_index must be a boolean")
        out["family_index"] = fam_idx
        if "category" in args:
            cat = args["category"]
            if not isinstance(cat, str) or len(cat) > 32 or any(ord(c) < 32 for c in cat): raise ValueError("category must be printable text <= 32 chars")
            out["category"] = cat.strip()
        if "limit" in args:
            limit = args["limit"]
            if type(limit) is not int or not (1 <= limit <= 25): raise ValueError("limit must be an integer from 1 to 25")
            out["limit"] = limit
        if "compact" in args:
            if type(args["compact"]) is not bool: raise ValueError("compact must be a boolean")
            out["compact"] = args["compact"]
        inc = args.get("include_schema", False)
        if type(inc) is not bool: raise ValueError("include_schema must be a boolean")
        out["include_schema"] = inc
        return out
    raise ValueError("Unknown v3.3.0 tool: %s" % name)


def build_action_family_index():
    """Return an ultra-compact (< 2 KB) domain-by-domain index of all action families and canonical verbs."""
    from . import action_signature_card, agent_catalog_ux, agent_discovery_guides
    schemas, _notes, _scene_kinds = agent_catalog_ux._collect_all_actions()
    tier_a_rank = {k: i for i, k in enumerate(action_signature_card.TIER_A_CORE_ACTIONS)}
    showcase = agent_discovery_guides.DOMAIN_REPRESENTATIVE_VERBS
    grouped = {d: [] for d in action_signature_card.DOMAIN_ORDER}
    for kind in sorted(schemas):
        grouped.setdefault(action_signature_card.classify_domain(kind), []).append(kind)
    max_verbs = 6
    while max_verbs >= 2:
        domains = []
        for domain in action_signature_card.DOMAIN_ORDER:
            kinds = grouped.get(domain) or []
            if not kinds: continue
            rep_rank = {k: i for i, k in enumerate(showcase.get(domain, ()))}
            ranked = sorted(kinds, key=lambda k: (k not in rep_rank, rep_rank.get(k, 999), k not in tier_a_rank, tier_a_rank.get(k, 999), k))
            domains.append({"domain": domain, "count": len(kinds), "verbs": ranked[:max_verbs]})
        out = {
            "ok": True, "family_index": True, "total_actions": len(schemas), "domain_count": len(domains),
            "domains": domains,
            "hint": "Use angelo_action_catalog_search(query=..., scope='ACTION'|'TOOL'|'NODE_TYPE'|'FEATURE') for schemas/studios.",
        }
        if len(json.dumps(out, separators=(",", ":")).encode("utf-8")) < 2048:
            return out
        max_verbs -= 1
    return out


def search_tool_catalog(query="", category=None, limit=6, *, compact=None, include_schema=False, tool_context=None):
    """Search registered ``TOOL_MAP`` tools (or mode-filtered MCP tools when ``tool_context`` is supplied)."""
    if tool_context is not None:
        from . import mcp_tool_routing
        return mcp_tool_routing.search_mode_tool_catalog(query=query, category=category, limit=limit, compact=compact, include_schema=include_schema, tool_context=tool_context)
    from . import agent_catalog_examples, tool_specs, view_diag_math
    q_raw, cat_low = str(query or "").strip().lower(), str(category or "").strip().lower()
    tokens, scored = [t for t in re.split(r"[^a-z0-9\u3040-\u9fff]+", q_raw) if t], []
    diag_kw = view_diag_math.TOOL_DIAG_KEYWORDS
    for name, tool in tool_specs.TOOL_MAP.items():
        desc = str(tool.get("description") or "")
        schema = tool.get("inputSchema") if isinstance(tool.get("inputSchema"), dict) else {}
        props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        name_low, desc_low, props_low = name.lower(), desc.lower(), tuple(p.lower() for p in props)
        kw_blob = " ".join(diag_kw.get(name, ()))
        if cat_low and cat_low not in " ".join((name_low, desc_low, " ".join(props_low), kw_blob)):
            continue
        if not tokens:
            score = 1.0
        else:
            score = 10000.0 if q_raw == name_low else (400.0 if q_raw and name_low.startswith(q_raw) else 0.0)
            if kw_blob and q_raw and any(q_raw == kw or kw in q_raw for kw in diag_kw.get(name, ())):
                score += 60.0
            for tok in tokens:
                if tok in name_low.split("_"): score += 25.0
                elif tok in name_low: score += 10.0
                if tok in desc_low: score += 3.0
                if any(tok in p for p in props_low): score += 2.0
                if kw_blob and tok in kw_blob: score += 15.0
        if score > 0.0:
            scored.append((score, name, tool, desc, schema))
    scored.sort(key=lambda x: (-x[0], x[1]))
    matches = []
    for _sc, name, tool, desc, schema in scored[:max(1, min(25, int(limit)))]:
        params_out, _raw = agent_catalog_examples._compact_param_summary(schema)
        ann = tool.get("annotations") or {}
        entry = {"name": name, "kind": name, "description": desc[:220], "read_only": bool(ann.get("readOnlyHint", False)),
                 "required": list(schema.get("required") or ()), "parameters": params_out}
        if include_schema: entry["inputSchema"] = copy.deepcopy(schema)
        matches.append(entry)
    return {"ok": True, "scope": "TOOL", "total_tools": len(tool_specs.TOOL_MAP), "query": str(query or ""), "matches": matches}


def search_node_type_catalog(query="", family="ALL", limit=16, *, bpy_module=None):
    """Delegate ``scope='NODE_TYPE'`` catalog search to ``query_tool_ops.introspect_node_types``."""
    from . import query_tool_ops
    q = str(query or "").strip()
    fam = str(family or "ALL").strip().upper()
    if fam not in NODE_FAMILIES: fam = "ALL"
    lim = max(1, min(64, int(limit)))
    if q and q.startswith(NODE_ID_PREFIXES) and not any(ch in q for ch in ("*", "?", " ")):
        exact = query_tool_ops.introspect_node_types(node_type=q, family=fam, limit=lim, bpy_module=bpy_module)
        if exact["nodes"] and exact["nodes"][0].get("found", True) is not False:
            return {"ok": True, "scope": "NODE_TYPE", "query": q, "family": exact["family"],
                    "source": exact["source"], "total_matched": exact["total_matched"],
                    "matches": exact["nodes"], "nodes": exact["nodes"]}
    info = query_tool_ops.introspect_node_types(pattern=q, family=fam, limit=lim, bpy_module=bpy_module)
    return {"ok": True, "scope": "NODE_TYPE", "query": q, "family": info["family"], "source": info["source"],
            "total_matched": info["total_matched"], "matches": info["nodes"], "nodes": info["nodes"]}


def execute_catalog_search(arguments, *, tool_context=None):
    """Run read-only catalog search across ACTION, TOOL, NODE_TYPE scopes, batch kinds, or return family_index."""
    from . import agent_catalog_ux, headless_mcp_contract
    if arguments.get("family_index"):
        return build_action_family_index()
    if "studios" in arguments or "profile" in arguments:
        from . import studio_profiles
        return studio_profiles.catalog_search_profiles(arguments.get("studios") or arguments.get("profile"))
    kinds = arguments.get("kinds")
    compact = arguments.get("compact")
    include_schema = bool(arguments.get("include_schema", False))
    if isinstance(kinds, list) and kinds:
        if include_schema or compact is False:
            return _full_kind_signatures(kinds, include_schema=include_schema)
        return headless_mcp_contract.compact_kind_signatures(kinds)
    scope = str(arguments.get("scope") or "ACTION").upper()
    cat, limit = arguments.get("category") or "", arguments.get("limit", 6)
    queries = arguments.get("queries")

    def _one(q):
        if scope == "TOOL": return search_tool_catalog(query=q, category=cat, limit=limit, compact=compact, include_schema=include_schema, tool_context=tool_context)
        if scope == "NODE_TYPE": return search_node_type_catalog(query=q, family=cat or "ALL", limit=limit)
        if scope == "FEATURE":
            from . import agent_discovery_guides
            return agent_discovery_guides.search_feature_catalog(query=q, category=cat, limit=limit, include_schema=include_schema)
        return agent_catalog_ux.search_action_catalog(query=q, category=cat, limit=limit, compact=compact, include_schema=include_schema)

    if isinstance(queries, list) and queries:
        batch_compact = True if (compact is None and not include_schema and len(queries) > 1) else compact
        batch_lim = min(limit, 4) if (len(queries) > 1 and "limit" not in arguments) else limit
        def _one_batch(q):
            if scope == "TOOL": return search_tool_catalog(query=q, category=cat, limit=batch_lim, compact=batch_compact, include_schema=include_schema, tool_context=tool_context)
            if scope == "NODE_TYPE": return search_node_type_catalog(query=q, family=cat or "ALL", limit=batch_lim)
            if scope == "FEATURE":
                from . import agent_discovery_guides
                return agent_discovery_guides.search_feature_catalog(query=q, category=cat, limit=batch_lim, include_schema=include_schema)
            return agent_catalog_ux.search_action_catalog(query=q, category=cat, limit=batch_lim, compact=batch_compact, include_schema=include_schema)
        return {"ok": True, "read_only": True, "batch": True, "scope": scope, "results": {q: _one_batch(q) for q in queries}}
    return _one(arguments.get("query", ""))


def _full_kind_signatures(kinds, *, include_schema=False):
    """Return full (untruncated) parameter summaries & minimal examples for 1-16 requested action kinds."""
    from . import agent_catalog_examples, agent_catalog_ux, headless_mcp_contract
    schemas, notes, scene_kinds = agent_catalog_ux._collect_all_actions()
    create_kinds = agent_catalog_ux._create_kinds()
    matches, missing, seen = [], [], set()
    brief = (len(kinds) > 2 and not include_schema)
    for raw in kinds[:headless_mcp_contract.MAX_TIER2_BATCH_KINDS]:
        k = str(raw or "").strip()
        if not k or k in seen: continue
        seen.add(k)
        schema = schemas.get(k)
        if schema is None: missing.append({"kind": k}); continue
        scope = "create" if k in create_kinds else ("scene" if k in scene_kinds else "object")
        params_out, _ex = agent_catalog_examples._compact_param_summary(schema)
        entry = {"kind": k, "target_scope": scope, "summary": str(notes.get(k, ""))[:140 if brief else 240], "parameters": params_out}
        if not brief:
            entry["minimal_example"] = agent_catalog_examples.minimal_example_for_action(k, schema, scene_kinds=scene_kinds, create_kinds=create_kinds)
        if include_schema:
            exact = agent_catalog_ux._exact_parameters_schema(k, schema)
            if exact is not None:
                entry["parameters_schema"] = headless_mcp_contract._strip_descriptions(exact, root=False) if len(kinds) > 2 else exact
        matches.append(entry)
    out = {"ok": True, "scope": "ACTION", "compact": False, "total_actions": len(schemas), "matches": matches}
    if missing: out["missing"] = missing
    return out


def execute_v330_tool(executor, name, arguments):
    """Dispatch v3.3.0 Tier-0 tools from ``BlenderExecutor`` (lazy Blender imports)."""
    if name == CATALOG_SEARCH_NAME: return execute_catalog_search(arguments)
    if name in QUERY_NAMES:
        from . import query_tool_ops
        ws = getattr(getattr(executor, "studio_context", None), "workspace", None)
        return query_tool_ops.execute(executor.window, arguments, workspace=ws, controller=executor.studio_context)
    if name in MEASURE_NAMES:
        from . import measure_tool_ops
        return measure_tool_ops.execute(executor.window, arguments)
    raise ValueError("Unknown v3.3.0 tool: %s" % name)
