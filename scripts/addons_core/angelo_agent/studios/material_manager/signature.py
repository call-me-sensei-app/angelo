# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Structural backward node-graph material signature hasher & duplicate planner (pure Python, NO_NUMPY_OK)."""

from __future__ import annotations

import hashlib
import json
import re

_NUM_SUFFIX_RE = re.compile(r"^(.*)\.\d{3,}$")

# Pure UI/layout properties ignored during structural shader comparison
_UI_PROP_DENYLIST = frozenset({
    "rna_type", "name", "label", "location", "location_absolute",
    "width", "width_hidden", "height", "color", "use_custom_color",
    "select", "hide", "show_options", "show_preview", "show_texture",
    "parent", "bl_idname", "bl_label", "bl_description", "bl_icon",
    "bl_static_type", "bl_width_default", "bl_width_min", "bl_width_max",
    "bl_height_default", "bl_height_min", "bl_height_max", "internal_links",
    "inputs", "outputs", "interface", "color_ramp", "mapping", "image",
    "image_user", "node_tree", "script", "type", "is_active_output",
    "warning_propagation", "texture_mapping", "color_mapping",
})

# Fallback attribute allowlist for lightweight unit-test mock nodes without bl_rna
_FALLBACK_NODE_PROPS = (
    "operation", "blend_type", "distribution", "subsurface_method", "interpolation",
    "projection", "extension", "space", "clamp", "use_clamp", "data_type", "mode",
    "musgrave_type", "noise_type", "noise_dimensions", "normalize", "voronoi_dimensions",
    "feature", "distance", "uv_map", "attribute_name", "attribute_type", "layer_name",
    "vector_type", "invert", "gradient_type", "wave_type", "bands_direction",
    "rings_direction", "wave_profile", "from_instancer", "interpolation_type",
    "clamp_factor", "clamp_result", "factor_mode", "target", "filepath",
)


def strip_numeric_suffix(name):
    m = _NUM_SUFFIX_RE.match(str(name or ""))
    return m.group(1) if m else str(name or "")


def _is_animated_or_driven(datablock):
    if datablock is None:
        return False
    ad = getattr(datablock, "animation_data", None)
    if ad is None:
        return False
    if getattr(ad, "action", None) is not None:
        return True
    if len(getattr(ad, "drivers", ()) or ()) > 0:
        return True
    if len(getattr(ad, "nla_tracks", ()) or ()) > 0:
        return True
    return False


def _serialize_value(val):
    if val is None or isinstance(val, (bool, int)):
        return val
    if isinstance(val, float):
        return round(val, 5)
    if isinstance(val, str):
        return val
    if hasattr(val, "as_pointer") and hasattr(val, "name"):
        return f"id:{type(val).__name__}:{val.name}:{val.as_pointer()}"
    if hasattr(val, "__len__") and not isinstance(val, (bytes, bytearray)):
        try:
            return [round(float(x), 5) for x in val]
        except Exception:
            try:
                return [_serialize_value(x) for x in val]
            except Exception:
                return str(val)
    return str(val)


def _hash_image_identity(img):
    """Hash image identity uniquely across disk filepaths, packed data, generated buffers & colorspace."""
    if img is None:
        return None
    fp = str(getattr(img, "filepath", "") or "")
    packed = getattr(img, "packed_file", None)
    packed_sha = None
    if packed is not None:
        try:
            packed_sha = hashlib.sha256(bytes(packed.data)).hexdigest()[:24]
        except Exception:
            packed_sha = f"ptr:{img.as_pointer()}" if hasattr(img, "as_pointer") else img.name
    # If unsaved/generated (no filepath and no packed bytes), distinguish distinct datablocks by pointer/id!
    identity = fp if fp else (f"packed:{packed_sha}" if packed_sha else (
        f"ptr:{img.as_pointer()}" if hasattr(img, "as_pointer") else f"obj:{id(img)}:{getattr(img, 'name', '')}"
    ))
    # Never read img.size on unloaded external textures (forces full disk decode into RAM!).
    size_pair = [0, 0]
    if getattr(img, "has_data", False) or not fp:
        size = getattr(img, "size", (0, 0))
        if len(size) >= 2:
            size_pair = [int(size[0]), int(size[1])]
    elif fp:
        try:
            import bpy as _bpy
            from ..vram_relink.solver import read_image_header_info
            resolved = _bpy.path.abspath(fp, library=getattr(img, "library", None)) if hasattr(_bpy, "path") else fp
            hdr = read_image_header_info(resolved)
            if hdr:
                size_pair = [int(hdr["width"]), int(hdr["height"])]
        except Exception:
            pass
    return {
        "identity": identity,
        "source": str(getattr(img, "source", "FILE")),
        "size": size_pair,
        "colorspace": str(getattr(getattr(img, "colorspace_settings", None), "name", "")),
        "alpha_mode": str(getattr(img, "alpha_mode", "STRAIGHT")),
        "packed_sha": packed_sha,
    }


def _collect_node_props(node):
    """Collect ALL semantic RNA properties on ``node`` (excluding pure UI layout) plus mute state."""
    props = {"mute": bool(getattr(node, "mute", False))}
    bl_rna = getattr(node, "bl_rna", None)
    if bl_rna is not None and hasattr(bl_rna, "properties"):
        for rprop in bl_rna.properties:
            pid = rprop.identifier
            if pid in _UI_PROP_DENYLIST or getattr(rprop, "is_readonly", False):
                continue
            try:
                val = getattr(node, pid)
            except Exception:
                continue
            props[pid] = _serialize_value(val)
    else:
        for pname in _FALLBACK_NODE_PROPS:
            if hasattr(node, pname):
                props[pname] = _serialize_value(getattr(node, pname))
    return props


def _hash_node_backward(node, active_stack, memo):
    """Memoized structural serialization of a shader node backward from output (O(V+E), cycle-safe)."""
    if node is None:
        return None
    nid = node.as_pointer() if hasattr(node, "as_pointer") else id(node)
    if nid in active_stack:
        return {"cycle_ref": getattr(node, "bl_idname", "")}
    if nid in memo:
        return memo[nid]

    active_stack.add(nid)
    try:
        props = _collect_node_props(node)
        ntype = str(getattr(node, "type", ""))

        # Image & Environment texture identity + image_user frame settings
        if ntype in {"TEX_IMAGE", "TEX_ENVIRONMENT"}:
            props["image"] = _hash_image_identity(getattr(node, "image", None))
            iu = getattr(node, "image_user", None)
            if iu is not None:
                props["image_user"] = {
                    "frame_duration": int(getattr(iu, "frame_duration", 1)),
                    "frame_start": int(getattr(iu, "frame_start", 1)),
                    "frame_offset": int(getattr(iu, "frame_offset", 0)),
                    "use_cyclic": bool(getattr(iu, "use_cyclic", False)),
                    "use_auto_refresh": bool(getattr(iu, "use_auto_refresh", False)),
                }

        # OSL Script node
        if ntype == "SCRIPT":
            scr = getattr(node, "script", None)
            if scr is not None:
                body = scr.as_string() if hasattr(scr, "as_string") else getattr(scr, "name", "")
                props["script_sha"] = hashlib.sha256(str(body).encode("utf-8")).hexdigest()[:24]

        # ColorRamp stops + hue_interpolation
        if hasattr(node, "color_ramp") and node.color_ramp is not None:
            cr = node.color_ramp
            props["color_ramp"] = {
                "color_mode": str(cr.color_mode),
                "interpolation": str(cr.interpolation),
                "hue_interpolation": str(getattr(cr, "hue_interpolation", "NEAR")),
                "elements": [
                    {"pos": round(float(el.position), 5), "color": [round(float(c), 5) for c in el.color]}
                    for el in cr.elements
                ],
            }

        # Float/RGB curves
        if hasattr(node, "mapping") and getattr(node.mapping, "curves", None) is not None:
            props["curves"] = [
                [[round(float(pt.location[0]), 5), round(float(pt.location[1]), 5)] for pt in cv.points]
                for cv in node.mapping.curves
            ]

        # Node groups recurse structurally across all group output nodes
        if ntype == "GROUP" and getattr(node, "node_tree", None) is not None:
            gtree = node.node_tree
            g_outs = [n for n in gtree.nodes if getattr(n, "type", "") == "GROUP_OUTPUT"]
            props["group_tree"] = (
                [_hash_node_backward(go, active_stack, memo) for go in g_outs]
                if g_outs else gtree.name
            )

        inputs = []
        for idx, sock in enumerate(getattr(node, "inputs", ())):
            sid = str(getattr(sock, "identifier", "") or getattr(sock, "name", f"in_{idx}"))
            if getattr(sock, "is_linked", False) and getattr(sock, "links", ()):
                lk = sock.links[0]
                fsock = lk.from_socket
                fsid = str(getattr(fsock, "identifier", "") or getattr(fsock, "name", ""))
                inputs.append({
                    "id": sid,
                    "linked": True,
                    "from_socket": fsid,
                    "from_node": _hash_node_backward(lk.from_node, active_stack, memo),
                })
            else:
                val = _serialize_value(getattr(sock, "default_value", None)) if hasattr(sock, "default_value") else None
                inputs.append({"id": sid, "linked": False, "value": val})

        # Hash output default_values too! (Critical for ShaderNodeRGB, ShaderNodeValue, etc. which store their value on outputs[0]!)
        out_defaults = []
        for idx, osock in enumerate(getattr(node, "outputs", ())):
            if hasattr(osock, "default_value"):
                osid = str(getattr(osock, "identifier", "") or getattr(osock, "name", f"out_{idx}"))
                out_defaults.append({"id": osid, "value": _serialize_value(osock.default_value)})

        result = {
            "bl_idname": getattr(node, "bl_idname", ""),
            "props": props,
            "inputs": inputs,
            "out_defaults": out_defaults,
        }
        memo[nid] = result
        return result
    finally:
        active_stack.discard(nid)


def compute_material_signature(mat):
    """Compute structural SHA-256 signature of ``mat`` and report merge-safety eligibility."""
    if mat is None:
        return None, "null_material"
    if getattr(mat, "library", None) is not None:
        return None, "linked_library"
    if getattr(mat, "override_library", None) is not None:
        return None, "library_override"
    if getattr(mat, "is_grease_pencil", False) or getattr(mat, "grease_pencil", None) is not None:
        return None, "grease_pencil_material"
    if getattr(mat, "asset_data", None) is not None:
        return None, "asset_datablock"
    if _is_animated_or_driven(mat):
        return None, "animated_or_driven_material"
    nt = getattr(mat, "node_tree", None)
    if nt is not None and _is_animated_or_driven(nt):
        return None, "animated_or_driven_nodetree"

    custom_props = {}
    if hasattr(mat, "keys"):
        try:
            for k in sorted(mat.keys()):
                if not str(k).startswith("angelo_"):
                    custom_props[str(k)] = _serialize_value(mat[k])
        except Exception:
            pass

    payload = {
        "use_nodes": bool(getattr(mat, "use_nodes", True)),
        "surface_render_method": str(getattr(mat, "surface_render_method", "DITHERED")),
        "use_backface_culling": bool(getattr(mat, "use_backface_culling", False)),
        "use_transparent_shadow": bool(getattr(mat, "use_transparent_shadow", True)),
        "displacement_method": str(getattr(mat, "displacement_method", "BUMP")),
        "pass_index": int(getattr(mat, "pass_index", 0)),
        "diffuse_color": _serialize_value(getattr(mat, "diffuse_color", (0.8, 0.8, 0.8, 1.0))),
        "custom_props": custom_props,
    }
    if nt is not None:
        # Hash ALL OUTPUT_MATERIAL targets (ALL / EEVEE / CYCLES) sorted deterministically!
        out_nodes = [n for n in nt.nodes if getattr(n, "type", "") == "OUTPUT_MATERIAL"]
        out_nodes.sort(key=lambda n: (str(getattr(n, "target", "ALL")), not bool(getattr(n, "is_active_output", False))))
        memo = {}
        payload["outputs"] = [
            {
                "target": str(getattr(on, "target", "ALL")),
                "active": bool(getattr(on, "is_active_output", False)),
                "graph": _hash_node_backward(on, set(), memo),
            }
            for on in out_nodes
        ]
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest(), None


def plan_duplicate_consolidation(materials, *, only_numbered_suffix=False):
    """Group structurally identical materials and return ``(groups, skipped, plan_hash)``."""
    buckets = {}
    skipped = []
    for mat in materials:
        sig, skip_reason = compute_material_signature(mat)
        if skip_reason is not None:
            skipped.append({"material": mat.name, "reason": skip_reason})
            continue
        key = (sig, strip_numeric_suffix(mat.name)) if only_numbered_suffix else sig
        buckets.setdefault(key, []).append(mat)

    groups = []
    for key, mats in buckets.items():
        if len(mats) < 2:
            continue
        mats_sorted = sorted(
            mats,
            key=lambda m: (1 if _NUM_SUFFIX_RE.match(m.name) else 0, -int(getattr(m, "users", 0)), m.name),
        )
        keep = mats_sorted[0]
        merge = [m.name for m in mats_sorted[1:]]
        sig_str = key[0] if isinstance(key, tuple) else key
        groups.append({
            "keep": keep.name,
            "merge": merge,
            "reason": "structural_node_graph_match",
            "signature": sig_str[:16],
        })

    groups.sort(key=lambda g: g["keep"])
    plan_payload = json.dumps(
        [{"keep": g["keep"], "merge": g["merge"], "sig": g["signature"]} for g in groups],
        sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    plan_hash = hashlib.sha256(plan_payload).hexdigest()[:16]
    return groups, skipped, plan_hash
