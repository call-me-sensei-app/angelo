# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Structural graph-fingerprint manifest and modifier-aware static bounds for live GN (v3.3.0)."""

import hashlib, json, math  # noqa: E401

from .action_schema_types import MAX_EVALUATED_VERTICES
from . import node_generic, v400_crowd_gn_policy as _crowd_gn
from .refusal_codes import RefusalError
from .studios.painterly_foliage import gn_policy as _pf_gn_policy

MANIFEST_KEY, MANIFEST_VERSION = "_angelo_gn_manifest", 1
KIT_GENERATORS = frozenset({"STAIRS", "FENCE", "PIPE", "GEAR", "ROCK", "SCATTER"})
VALID_SOURCES = frozenset({"generate_kit", "node_graph_patch", "gsplat_rig", "painterly_foliage", "body_jiggle", "crowd_studio", "painterly_studio", "weathering_studio", "camera_flatten", "through_bangs", "bone_radial_normals", "yarn_weave"})
_MODE_PROPS = ("mode", "count_mode", "distribute_method", "transform_space", "data_type", "input_type", "operation",
               "noise_dimensions", "component", "domain", "use_clamp", "clamp_result", "mute", "blend_type",
               "fill_type", "offset_type", "curve_type", "length_mode", "resolution_mode",
               "clamp_type", "solver", "integer", "boolean", "string")
_SCATTER_OBJ_SOCKETS = frozenset({"Surface", "Instance"})
_JIGGLE_OBJ_SOCKETS = frozenset({f"{p} {r}" for p in ("Anchor", "Jiggle") for r in ("Breast L", "Breast R", "Glute L", "Glute R")})
_TRANSFORM_DEPENDENT = frozenset({"GeometryNodeSelfObject", "GeometryNodeInputActiveCamera", "GeometryNodeCameraInfo",
                                  "GeometryNodeViewportTransform", "GeometryNodeCollectionInfo"})
_SCALAR_MATH_OPS = frozenset({"ADD", "SUBTRACT", "MULTIPLY", "DIVIDE", "MINIMUM", "MAXIMUM",
                              "FLOOR", "CEIL", "ROUND", "TRUNC", "ABSOLUTE"})
_ID_SOCKS = frozenset({"OBJECT", "COLLECTION", "MATERIAL", "IMAGE", "TEXTURE"})
_SCALAR_SOCKS = frozenset({"VALUE", "INT", "BOOLEAN", "STRING", "MENU"})
_VEC_SOCKS = frozenset({"VECTOR", "RGBA", "ROTATION", "MATRIX"})

def _short_hash(payload): return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:24]
def _canon_num(val):
    if val is None or isinstance(val, (bool, int, str)): return val
    return ("nonfinite" if not math.isfinite(val) else ("0" if abs(val) < 1e-12 else f"{val:.5g}")) if isinstance(val, float) else None
def _canon_default(sock, *, ignore_obj_ref=False):
    st, dv = str(getattr(sock, "type", "") or ""), getattr(sock, "default_value", None)
    if st in {"CUSTOM", "GEOMETRY", "SHADER"}: return None
    if st == "OBJECT" and ignore_obj_ref: return "ID_OBJ"
    if st in _ID_SOCKS: return ("ID_SET", getattr(dv, "name", "id")) if dv is not None else None
    if st in _SCALAR_SOCKS: return _canon_num(dv)
    if st in _VEC_SOCKS and dv is not None:
        try: return [_canon_num(float(x)) for x in dv]
        except TypeError: return _canon_num(dv)
    return None
def _ptr(obj): return obj.as_pointer() if hasattr(obj, "as_pointer") else id(obj)
def _sock_id(sock): return str(getattr(sock, "identifier", None) or getattr(sock, "name", "") or "")
def _iface_sockets(tree):
    items = getattr(getattr(tree, "interface", None), "items_tree", None)
    return [it for it in items if getattr(it, "item_type", "SOCKET") == "SOCKET"] if items is not None else []
def _canon_any(val):
    if val is None or isinstance(val, (bool, int, str, float)): return _canon_num(val)
    if hasattr(val, "name") and hasattr(val, "users"): return ("ID_SET", str(getattr(val, "name", "id")))
    try: return [_canon_num(float(x)) for x in val]
    except (TypeError, ValueError): return None

def _node_base_sig(node, linked_inputs=(), *, ignore_obj_ref=False):
    kind = str(getattr(node, "bl_idname", "") or "")
    props = [(p, _canon_num(getattr(node, p, None))) for p in _MODE_PROPS
             if hasattr(node, p) and isinstance(getattr(node, p, None), (str, int, float, bool))]
    for vp in ("vector", "color"):
        if hasattr(node, vp) and (vv := getattr(node, vp, None)) is not None and not isinstance(vv, (str, bytes)):
            if (cv := _canon_any(vv)) is not None: props.append((vp, cv))
    if kind in ("ShaderNodeValue", "ShaderNodeRGB"):
        outs = getattr(node, "outputs", ()) or ()
        if outs and (ov := _canon_default(outs[0])) is not None: props.append(("__out_val__", ov))
    if (cr := getattr(node, "color_ramp", None)) is not None:
        elems = [(_canon_num(float(el.position)), [_canon_num(float(c)) for c in el.color]) for el in (getattr(cr, "elements", None) or ())]
        props.append(("__color_ramp__", (str(getattr(cr, "color_mode", "")), str(getattr(cr, "interpolation", "")), elems)))
    if (cm := getattr(node, "mapping", None)) is not None and getattr(cm, "curves", None) is not None:
        curves = [[(_canon_num(float(pt.location[0])), _canon_num(float(pt.location[1])), str(getattr(pt, "handle_type", "")))
                   for pt in (getattr(c, "points", None) or ())] for c in cm.curves]
        props.append(("__curve_mapping__", curves))
    if getattr(node, "node_tree", None) is not None: props.append(("__node_tree__", str(getattr(node.node_tree, "name", ""))))
    obj_ign = bool(ignore_obj_ref and kind == "GeometryNodeObjectInfo")
    defaults = [(_sock_id(s), c) for s in (getattr(node, "inputs", ()) or ())
                if not (getattr(s, "is_linked", False) or _ptr(s) in linked_inputs or not getattr(s, "enabled", True))
                and (c := _canon_default(s, ignore_obj_ref=obj_ign)) is not None]
    return (kind, props, defaults)

def compute_tree_fingerprint(tree):
    """Deterministic SHA-256 over sorted nodes, canonical links, and interface schema."""
    nodes = list(getattr(tree, "nodes", ()) or ())
    links = [lk for lk in (getattr(tree, "links", ()) or ())
             if getattr(lk, "from_node", None) is not None and getattr(lk, "to_node", None) is not None]
    linked_in = {_ptr(getattr(lk, "to_socket", None)) for lk in links}
    # Weathering mask trees reference staged/live contact objects via ObjectInfo; keep structural hash rename-invariant.
    ignore_obj_ref = bool(hasattr(tree, "get") and tree.get("angelo_weathering_masks_v1"))
    base = {_ptr(n): _node_base_sig(n, linked_in, ignore_obj_ref=ignore_obj_ref) for n in nodes}
    sig = {nid: _short_hash(bsig) for nid, bsig in base.items()}
    in_l, out_l = {_ptr(n): [] for n in nodes}, {_ptr(n): [] for n in nodes}
    for lk in links:
        fp, tp = _ptr(lk.from_node), _ptr(lk.to_node)
        if fp in out_l and tp in in_l:
            out_l[fp].append(lk); in_l[tp].append(lk)
    for _ in range(2):
        sig = {_ptr(n): _short_hash((
            sig[_ptr(n)],
            sorted((sig.get(_ptr(lk.from_node), ""), _sock_id(lk.from_socket), _sock_id(lk.to_socket)) for lk in in_l[_ptr(n)]),
            sorted((_sock_id(lk.from_socket), sig.get(_ptr(lk.to_node), ""), _sock_id(lk.to_socket)) for lk in out_l[_ptr(n)]),
        )) for n in nodes}
    payload = {
        "v": MANIFEST_VERSION,
        "nodes": sorted((base[_ptr(n)], sig[_ptr(n)]) for n in nodes),
        "links": sorted((sig.get(_ptr(lk.from_node), ""), _sock_id(lk.from_socket),
                         sig.get(_ptr(lk.to_node), ""), _sock_id(lk.to_socket),
                         bool(getattr(lk, "is_muted", False))) for lk in links),
        "interface": sorted((str(getattr(it, "in_out", "")), str(getattr(it, "name", "")),
                             str(getattr(it, "socket_type", "")),
                             _canon_num(getattr(it, "min_value", None)),
                             _canon_num(getattr(it, "max_value", None)),
                             _canon_any(getattr(it, "default_value", None))) for it in _iface_sockets(tree)),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()

def stamp_verified_tree(tree, *, source_kind, generator=None):
    """Store structural capability manifest JSON on ``tree``."""
    if source_kind not in VALID_SOURCES: raise ValueError(f"Unsupported live GN source_kind: {source_kind!r}")
    gen = str(generator).upper() if generator else None
    if source_kind == "generate_kit" and gen not in KIT_GENERATORS: raise ValueError(f"Unsupported live GN kit generator: {gen!r}")
    manifest = {"version": MANIFEST_VERSION, "source": source_kind, "generator": gen, "fingerprint": compute_tree_fingerprint(tree)}
    tree[MANIFEST_KEY] = json.dumps(manifest, sort_keys=True, separators=(",", ":"))
    return manifest

def read_manifest(tree):
    """Read and validate shape of ``_angelo_gn_manifest`` on ``tree``, or return None."""
    raw = tree.get(MANIFEST_KEY) if (tree is not None and hasattr(tree, "get")) else None
    if not isinstance(raw, str) or not raw or len(raw) > 8192: return None
    try: data = json.loads(raw)
    except (ValueError, TypeError): return None
    ok = (isinstance(data, dict) and data.get("version") == MANIFEST_VERSION and data.get("source") in VALID_SOURCES
          and isinstance(data.get("fingerprint"), str) and len(data["fingerprint"]) == 64)
    return data if ok else None

def _socket_links(sock, tree=None):
    sp = _ptr(sock)
    src = getattr(sock, "links", None) or [lk for lk in (getattr(tree, "links", ()) or ()) if _ptr(lk.to_socket) == sp]
    return [lk for lk in src if getattr(lk, "is_valid", True) and not getattr(lk, "is_muted", False)]

def _is_denied_node(node, manifest, tree):
    kind = str(getattr(node, "bl_idname", "") or "")
    if getattr(node, "node_tree", None) is not None or kind.startswith(node_generic.DENIED_PREFIXES): return True
    if kind not in node_generic.DENIED_NODES: return False
    if manifest and manifest.get("source") == "weathering_studio" and kind in ("GeometryNodeObjectInfo", "GeometryNodeSelfObject"):
        return False
    if kind == "GeometryNodeObjectInfo" and manifest:
        src = manifest.get("source")
        obj_sock = node_generic.find_socket(getattr(node, "inputs", ()), "Object")
        lks = _socket_links(obj_sock, tree) if obj_sock is not None else []
        ok_gi = (len(lks) == 1 and getattr(lks[0].from_node, "bl_idname", "") == "NodeGroupInput")
        sock_name = getattr(lks[0].from_socket, "name", "") if ok_gi else ""
        if src == "generate_kit" and manifest.get("generator") == "SCATTER": return not (ok_gi and sock_name in _SCATTER_OBJ_SOCKETS)
        if src == "gsplat_rig": return False if not lks else not (ok_gi and sock_name == "Source Mesh")
        if src == "yarn_weave": return False if not lks else not (ok_gi and sock_name == "Host Mesh")
        if src == "body_jiggle": return not (ok_gi and sock_name in _JIGGLE_OBJ_SOCKETS)
        if src == "painterly_foliage":
            return _pf_gn_policy.is_denied_painterly_object_info(node, tree, ok_gi, sock_name, _ptr)
    return True

def verify_tree_manifest(tree):
    """Verify structural fingerprint and node policy on ``tree``; returns ``(ok, manifest, detail)``."""
    if tree is None: return False, None, "missing_tree"
    if getattr(tree, "library", None) is not None or getattr(tree, "animation_data", None) is not None: return False, None, "linked_or_animated"
    if getattr(tree, "is_tool", False) or getattr(tree, "node_tool_idname", ""): return False, None, "tool_tree"
    manifest = read_manifest(tree)
    if manifest is None: return False, None, "missing_manifest"
    actual_fp = compute_tree_fingerprint(tree)
    if actual_fp != manifest["fingerprint"]: return False, manifest, "fingerprint_mismatch"
    src = manifest.get("source")
    if src == "crowd_studio":
        p_ok, p_det = _crowd_gn.verify_crowd_tree_policy(tree, manifest)
        return (True, manifest, actual_fp) if p_ok else (False, manifest, p_det)
    if src == "camera_flatten":
        from .studios.puppet_25d import camera_flatten_nodes as _cf_gn_policy
        p_ok, p_det = _cf_gn_policy.verify_camera_flatten_tree_policy(tree, manifest)
        return (True, manifest, actual_fp) if p_ok else (False, manifest, p_det)
    if src == "through_bangs":
        from .studios.puppet_25d import through_bangs_nodes as _tb_gn_policy
        p_ok, p_det = _tb_gn_policy.verify_through_bangs_tree_policy(tree, manifest)
        return (True, manifest, actual_fp) if p_ok else (False, manifest, p_det)
    if src == "bone_radial_normals":
        from . import anime_bone_normals as _bn_gn_policy
        p_ok, p_det = _bn_gn_policy.verify_bone_radial_tree_policy(tree, manifest)
        return (True, manifest, actual_fp) if p_ok else (False, manifest, p_det)
    obj_info_count = 0
    for node in getattr(tree, "nodes", ()) or ():
        kind = str(getattr(node, "bl_idname", "") or "")
        obj_info_count += int(kind == "GeometryNodeObjectInfo")
        if _is_denied_node(node, manifest, tree): return False, manifest, f"denied_node:{kind}"
    max_oi = 66 if src == "weathering_studio" else (8 if src == "body_jiggle" else (1 if src in ("painterly_foliage", "yarn_weave") else 2))
    return (False, manifest, "denied_node:GeometryNodeObjectInfo") if obj_info_count > max_oi else (True, manifest, actual_fp)
def _mod_input_entry(modifier, sid):
    inputs = getattr(getattr(modifier, "properties", None), "inputs", None)
    if inputs is None: return None
    ent = getattr(inputs, sid, None)
    if ent is not None: return ent
    try: return inputs[sid] if sid in inputs else None
    except Exception: return None
def is_modifier_input_attribute_driven(modifier, sid):
    """True when modifier input ``sid`` reads a mesh attribute rather than a concrete scalar."""
    ent = _mod_input_entry(modifier, sid)
    if ent is not None and (ent.get("type") if isinstance(ent, dict) else getattr(ent, "type", None)) in (2, "ATTRIBUTE"): return True
    try: return bool(modifier.get(sid + "_use_attribute", False))
    except Exception: return False
def read_modifier_input_value(modifier, sid, default=None):
    """Read concrete value for GN modifier input ``sid`` across Blender 5.3 and legacy builds."""
    ent = _mod_input_entry(modifier, sid)
    if ent is not None:
        if isinstance(ent, dict) and "value" in ent: return ent["value"]
        return ent.value if hasattr(ent, "value") else (ent.get("value", default) if hasattr(ent, "get") else default)
    try:
        if sid in modifier: return modifier[sid]
    except Exception: pass
    return default
def coerce_socket_value(socket_type, value):
    """Coerce JSON-validated numeric values (e.g. ``18.0`` -> ``18``) for typed Blender sockets."""
    st = str(socket_type or "")
    if st in ("NodeSocketInt", "INT"):
        if isinstance(value, bool): raise RefusalError("Integer socket does not accept boolean value", code="VALIDATION")
        if isinstance(value, float):
            if not math.isfinite(value) or abs(value - round(value)) > 1e-6:
                raise RefusalError(f"Integer socket requires whole number, got {value}", code="VALIDATION")
            return int(round(value))
    elif st in ("NodeSocketFloat", "VALUE") and isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    elif st in ("NodeSocketVector", "VECTOR", "NodeSocketColor", "RGBA") and isinstance(value, (list, tuple)):
        return tuple(float(v) for v in value)
    return value
def _group_input_value(modifier, tree, src_sock):
    sid = _sock_id(src_sock)
    if is_modifier_input_attribute_driven(modifier, sid): return None
    default = next((getattr(it, "default_value", None) for it in _iface_sockets(tree)
                    if getattr(it, "in_out", "") == "INPUT" and (_sock_id(it) == sid or getattr(it, "name", "") == getattr(src_sock, "name", ""))), None)
    return read_modifier_input_value(modifier, sid, default)
def resolve_modifier_linked_scalar(socket, modifier, tree=None, *, _depth=0):
    """Resolve a linked scalar driven ONLY by ``NodeGroupInput``/constants/clamp/basic math."""
    if socket is None or _depth > 8 or modifier is None: return None
    tree = tree or getattr(modifier, "node_group", None)
    if not getattr(socket, "is_linked", False):
        dv = getattr(socket, "default_value", None)
        return float(dv) if isinstance(dv, (int, float)) and not isinstance(dv, bool) and math.isfinite(dv) else None
    links = _socket_links(socket, tree)
    if len(links) != 1: return None
    src, src_sock = links[0].from_node, links[0].from_socket
    kind = str(getattr(src, "bl_idname", "") or "")
    if kind == "NodeGroupInput":
        val = _group_input_value(modifier, tree, src_sock)
        return val if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val) else None
    if kind == "NodeReroute":
        ins = getattr(src, "inputs", ()) or ()
        return resolve_modifier_linked_scalar(ins[0], modifier, tree, _depth=_depth + 1) if ins else None
    if kind == "ShaderNodeValue":
        outs = getattr(src, "outputs", ()) or ()
        dv = getattr(outs[0], "default_value", None) if outs else None
        return float(dv) if isinstance(dv, (int, float)) and not isinstance(dv, bool) and math.isfinite(dv) else None
    if kind == "ShaderNodeClamp":
        v, lo, hi = (resolve_modifier_linked_scalar(node_generic.find_socket(src.inputs, n), modifier, tree, _depth=_depth + 1)
                     for n in ("Value", "Min", "Max"))
        if None in (v, lo, hi): return None
        if getattr(src, "clamp_type", "MINMAX") == "RANGE" and lo > hi: lo, hi = hi, lo
        return min(hi, max(lo, v))
    if kind == "ShaderNodeMath" and (op := str(getattr(src, "operation", "") or "")) in _SCALAR_MATH_OPS:
        shown = [s for s in (getattr(src, "inputs", ()) or ()) if getattr(s, "enabled", True)]
        if not shown: return None
        a = resolve_modifier_linked_scalar(shown[0], modifier, tree, _depth=_depth + 1)
        b = resolve_modifier_linked_scalar(shown[1], modifier, tree, _depth=_depth + 1) if len(shown) > 1 else 0.0
        if a is None or b is None: return None
        fa, fb = float(a), float(b)
        res = {"ADD": fa + fb, "SUBTRACT": fa - fb, "MULTIPLY": fa * fb,
               "DIVIDE": (fa / fb) if abs(fb) > 1e-12 else 0.0, "MINIMUM": min(fa, fb), "MAXIMUM": max(fa, fb),
               "FLOOR": float(math.floor(fa)), "CEIL": float(math.ceil(fa)), "ROUND": float(round(fa)),
               "TRUNC": float(math.trunc(fa)), "ABSOLUTE": abs(fa)}.get(op)
        if res is None or not math.isfinite(res): return None
        return min(1.0, max(0.0, res)) if getattr(src, "use_clamp", False) else res
    return None

def resolve_modifier_linked_vector(socket, modifier, tree=None, *, _depth=0):
    """Resolve a linked 3-vector driven by ``NodeGroupInput`` or ``ShaderNodeCombineXYZ``."""
    if socket is None or _depth > 8 or modifier is None: return None
    tree = tree or getattr(modifier, "node_group", None)
    links = _socket_links(socket, tree)
    if len(links) != 1: return None
    src, src_sock = links[0].from_node, links[0].from_socket
    kind = str(getattr(src, "bl_idname", "") or "")
    if kind == "NodeGroupInput":
        val = _group_input_value(modifier, tree, src_sock)
        if val is not None and hasattr(val, "__len__") and len(val) >= 3:
            nums = [abs(float(val[i])) for i in range(3)]
            return nums if all(math.isfinite(x) for x in nums) else None
    if kind == "ShaderNodeCombineXYZ":
        vals = [resolve_modifier_linked_scalar(node_generic.find_socket(src.inputs, ax), modifier, tree, _depth=_depth + 1)
                for ax in ("X", "Y", "Z")]
        return [abs(float(v)) for v in vals] if all(v is not None for v in vals) else None
    if kind == "NodeReroute":
        ins = getattr(src, "inputs", ()) or ()
        return resolve_modifier_linked_vector(ins[0], modifier, tree, _depth=_depth + 1) if ins else None
    return None

def _num_in_range(vals, attrs, key, lo, hi, default):
    if key in attrs: raise RefusalError(f"Live GN parameter '{key}' cannot be attribute-driven", code="UNSUPPORTED")
    raw = default if vals.get(key) is None else vals[key]
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(float(raw)):
        raise RefusalError(f"Live GN parameter '{key}' must be finite numeric", code="VALIDATION")
    v = float(raw)
    if v < lo or v > hi: raise RefusalError(f"Live GN parameter '{key}'={v} exceeds safety ceiling [{lo}, {hi}]", code="LIMIT_EXCEEDED")
    return v

def _require_staged_mesh(context, obj, label):
    if hasattr(context, "assert_staged"): context.assert_staged(obj)
    if getattr(obj, "type", None) != "MESH" or getattr(obj, "data", None) is None:
        raise RefusalError(f"Live SCATTER {label} must be a staged mesh object", code="UNSUPPORTED")
    return obj.data

def _world_area_scale(obj):
    mw = getattr(obj, "matrix_world", None)
    if mw is not None:
        try:
            cols = [(float(mw[0][j]), float(mw[1][j]), float(mw[2][j])) for j in range(3)]
            cn = lambda a, b: math.hypot(a[1]*b[2] - a[2]*b[1], a[2]*b[0] - a[0]*b[2], a[0]*b[1] - a[1]*b[0])
            fac = max(cn(cols[0], cols[1]), cn(cols[1], cols[2]), cn(cols[2], cols[0]))
            return fac if math.isfinite(fac) else 1.0
        except (TypeError, IndexError, ValueError):
            pass
    sx, sy, sz = (abs(float(c)) for c in getattr(obj, "scale", (1.0, 1.0, 1.0)))
    return max(sx * sy, sy * sz, sz * sx)

def _mesh_base_work(md):
    return max(1, len(md.vertices), 2 * len(md.edges), 4 * len(md.polygons), len(md.loops))

def _bound_kit_tree(context, tree, modifier, generator, input_count, input_area, obj=None):
    vals, attrs = {}, set()
    for it in _iface_sockets(tree):
        if getattr(it, "in_out", "") == "INPUT" and getattr(it, "socket_type", "") != "NodeSocketGeometry":
            sid = _sock_id(it)
            if is_modifier_input_attribute_driven(modifier, sid): attrs.add(it.name)
            vals[it.name] = read_modifier_input_value(modifier, sid, getattr(it, "default_value", None))
    scatter_bounds = None
    if generator == "STAIRS":
        steps = int(round(_num_in_range(vals, attrs, "Steps", 0, 200, 12)))
        for k in ("Rise", "Run", "Width"): _num_in_range(vals, attrs, k, 0.0, 1000.0, 1.0)
        bound = max(input_count, steps * 32 + 32)
    elif generator == "FENCE":
        length, spacing = _num_in_range(vals, attrs, "Length", 0.0, 500.0, 6.0), _num_in_range(vals, attrs, "Post Spacing", 0.05, 500.0, 2.0)
        rails = int(round(_num_in_range(vals, attrs, "Rails", 0, 20, 2)))
        for k in ("Height", "Post Width"): _num_in_range(vals, attrs, k, 0.0, 1000.0, 1.0)
        post_cnt = max(1, math.ceil(length / max(spacing, 0.1))) + 1
        if post_cnt > 2000: raise RefusalError(f"Live FENCE post count ({post_cnt}) exceeds safety ceiling", code="LIMIT_EXCEEDED")
        bound = max(input_count, (post_cnt + rails) * 32 + 32)
    elif generator == "PIPE":
        segs = int(round(_num_in_range(vals, attrs, "Segments", 3, 128, 16)))
        _num_in_range(vals, attrs, "Radius", 0.0, 100.0, 0.1)
        bound = max(input_count, max(input_count, 2) * segs * 6 + segs * 4)
    elif generator == "GEAR":
        teeth = int(round(_num_in_range(vals, attrs, "Teeth", 3, 200, 16)))
        for k in ("Module", "Thickness"): _num_in_range(vals, attrs, k, 0.0, 100.0, 0.1)
        bound = max(input_count, teeth * 48 + 64)
    elif generator == "ROCK":
        sub = int(round(_num_in_range(vals, attrs, "Subdivisions", 0, 5, 2)))
        _num_in_range(vals, attrs, "Radius", 0.0, 1000.0, 0.8)
        bound = max(input_count, 20 * (4 ** sub) * 4 + 12)
    elif generator == "SCATTER":
        density = _num_in_range(vals, attrs, "Density", 0.0, 1000.0, 1.0)
        _num_in_range(vals, attrs, "Min Distance", 0.0, 1000.0, 0.5)
        surf, inst = vals.get("Surface"), vals.get("Instance")
        if (surf is not None and surf == obj) or (inst is not None and inst == obj):
            raise RefusalError("Live SCATTER Surface/Instance cannot reference the host object itself", code="VALIDATION")
        if surf is not None:
            sd = _require_staged_mesh(context, surf, "Surface")
            if hasattr(sd, "calc_loop_triangles"): sd.calc_loop_triangles()
            raw_area = node_generic.mesh_area(sd) if hasattr(sd, "loop_triangles") else 100.0
            surf_base = _mesh_base_work(sd)
            surf_eval = surf_base
            if getattr(surf, "modifiers", None):
                from .action_budget import _modifier_bound
                surf_eval = max(surf_base, int(_modifier_bound(context, surf)))
            area = raw_area * _world_area_scale(surf) * max(1.0, surf_eval / max(1, surf_base))
            surf_faces = max(len(sd.polygons), surf_eval // 4)
        elif input_area is not None:
            area, surf_faces, surf_eval = float(input_area()), max(1, input_count // 4), max(1, input_count)
        else:
            raise RefusalError("Live SCATTER requires a bounded host surface area", code="UNSUPPORTED")
        md = _require_staged_mesh(context, inst, "Instance") if inst is not None else None
        inst_bound = _mesh_base_work(md) if md is not None else 320
        if inst is not None and getattr(inst, "modifiers", None):
            from .action_budget import _modifier_bound
            inst_bound = max(inst_bound, int(_modifier_bound(context, inst)))
        scatter_bounds = {"Surface": (surf_eval if surf is not None else 0, area if surf is not None else 0.0),
                          "Instance": (inst_bound if inst is not None else 0, None)}
        bound = max(input_count, (math.ceil(density * max(0.0, area)) + surf_faces) * inst_bound)
    else:
        raise RefusalError(f"Unknown live GN kit generator: {generator!r}", code="UNSUPPORTED")
    if bound > MAX_EVALUATED_VERTICES: raise RefusalError(f"Live GN {generator} bound ({bound}) exceeds {MAX_EVALUATED_VERTICES}", code="LIMIT_EXCEEDED")
    return int(bound), scatter_bounds

def is_transform_independent_gn(tree):
    """True when ``tree`` has no world-space, self-object, camera, ObjectInfo, or denied external dependencies."""
    if tree is None or getattr(tree, "animation_data", None) is not None: return False
    for node in getattr(tree, "nodes", ()) or ():
        kind = str(getattr(node, "bl_idname", "") or "")
        if kind in _TRANSFORM_DEPENDENT or getattr(node, "node_tree", None) is not None: return False
        if kind in node_generic.DENIED_NODES or kind.startswith(node_generic.DENIED_PREFIXES): return False
    return True

def _mentions_any(val, refs):
    if isinstance(val, str): return val in refs
    if isinstance(val, dict): return any(_mentions_any(v, refs) for v in val.values())
    if isinstance(val, (list, tuple)): return any(_mentions_any(v, refs) for v in val)
    return False

def allow_transform_only_bypass(context, obj, modifier):
    """Allow object-level ``transform`` on a valid live GN object when the program only transforms it."""
    tree = getattr(modifier, "node_group", None)
    if tree is None or getattr(tree, "library", None) is not None or getattr(tree, "animation_data", None) is not None: return False
    extras = getattr(context, "extras", None)
    if not (getattr(context, "transform_only", False) or (isinstance(extras, dict) and extras.get("transform_only") is True)):
        ops = (getattr(context, "program_operations", None) or getattr(context, "operations", None)
               or (extras.get("program_operations") if isinstance(extras, dict) else None))
        if ops is None:
            prog = getattr(context, "program", None) or (getattr(context, "binding", None) or {}).get("program")
            ops = prog.get("operations") if isinstance(prog, dict) else None
        if not ops: return False
        refs = {k for cm in (getattr(context, "objects", None), getattr(context, "aliases", None))
                if isinstance(cm, dict) for k, v in cm.items() if v == obj}
        if not refs: return False
        touching = [op for op in ops if isinstance(op, dict) and (op.get("target") in refs or _mentions_any(op.get("parameters"), refs))]
        if not (touching and all(op.get("kind") == "transform" and op.get("target") in refs and not _mentions_any(op.get("parameters"), refs) for op in touching)):
            return False
    return verify_tree_manifest(tree)[0] if read_manifest(tree) is not None else is_transform_independent_gn(tree)

def verify_and_bound_live_gn(context, obj, modifier, input_count, input_area=None):
    """Verify structural manifest & compute concrete modifier-aware static bound, or return None."""
    tree = getattr(modifier, "node_group", None)
    if tree is None: return None
    if tree.get("angelo_flex_folds_gn_v1") == 1:
        from .studios.flex_folds.geonodes import verify_flex_folds_gn_tree
        if verify_flex_folds_gn_tree(tree): return int(input_count)
    manifest = read_manifest(tree)
    if manifest is None:
        if not allow_transform_only_bypass(context, obj, modifier): return None
        bound = max(int(input_count), int(node_generic.tree_bound(tree, input_count, input_area, modifier=modifier)))
        if bound > MAX_EVALUATED_VERTICES: raise RefusalError(f"Live GN tree bound ({bound}) exceeds {MAX_EVALUATED_VERTICES}", code="LIMIT_EXCEEDED")
        return bound
    ok, _, detail = verify_tree_manifest(tree)
    if not ok: raise RefusalError(f"LIVE_GN_VERIFICATION_FAILED ({detail}): Geometry Nodes tree failed structural verification", code="UNSUPPORTED")
    if manifest["source"] in ("gsplat_rig", "body_jiggle"): return int(input_count)
    if manifest["source"] == "camera_flatten":
        from .studios.puppet_25d import camera_flatten_nodes as _cf_gn_policy
        _cf_gn_policy.verify_camera_flatten_modifier_inputs(tree, modifier, _iface_sockets, _sock_id, is_modifier_input_attribute_driven, read_modifier_input_value)
        return int(input_count)
    if manifest["source"] == "through_bangs":
        from .studios.puppet_25d import through_bangs_nodes as _tb_gn_policy
        _tb_gn_policy.verify_through_bangs_modifier_inputs(tree, modifier, _iface_sockets, _sock_id, is_modifier_input_attribute_driven, read_modifier_input_value)
        return int(input_count)
    if manifest["source"] == "bone_radial_normals":
        from . import anime_bone_normals as _bn_gn_policy
        _bn_gn_policy.verify_bone_radial_modifier_inputs(tree, modifier, _iface_sockets, _sock_id, is_modifier_input_attribute_driven, read_modifier_input_value)
        return int(input_count)
    if manifest["source"] == "painterly_foliage":
        _pf_gn_policy.verify_painterly_camera_socket(tree, modifier, _iface_sockets, _sock_id, is_modifier_input_attribute_driven, read_modifier_input_value)
        card_b = max(int(input_count), int(node_generic.tree_bound(tree, input_count, input_area, modifier=modifier, scatter_object_bounds={"View Camera": (0, 0.0)})))
        if card_b > MAX_EVALUATED_VERTICES: raise RefusalError(f"Live GN painterly_foliage bound ({card_b}) exceeds {MAX_EVALUATED_VERTICES}", code="LIMIT_EXCEEDED")
        return int(card_b)
    if manifest["source"] == "crowd_studio":
        bound = int(_crowd_gn.bound_crowd_live_gn(obj, modifier, input_count))
        if bound > MAX_EVALUATED_VERTICES: raise RefusalError(f"Live GN crowd bound ({bound}) exceeds {MAX_EVALUATED_VERTICES}", code="LIMIT_EXCEEDED")
        return bound
    if manifest["source"] == "painterly_studio":
        role = str(tree.get("angelo_live_gn_role", "")) if hasattr(tree, "get") else ""
        return int(input_count) if role == "skin" else int(node_generic.tree_bound(tree, input_count, input_area, modifier=modifier))
    if manifest["source"] == "weathering_studio":
        sub = max(0, min(3, int(tree.get("angelo_weathering_subdiv", 0)))) if hasattr(tree, "get") else 0
        bound = int(input_count) * (4 ** sub)
        if bound > MAX_EVALUATED_VERTICES: raise RefusalError(f"Live GN weathering bound ({bound}) exceeds {MAX_EVALUATED_VERTICES}", code="LIMIT_EXCEEDED")
        return bound
    if manifest["source"] == "yarn_weave":
        mult = max(1, min(12, int(tree.get("angelo_yarn_bound_mult", 1)))) if hasattr(tree, "get") else 1
        bound = int(input_count) * mult
        if bound > MAX_EVALUATED_VERTICES: raise RefusalError(f"Live GN yarn_weave bound ({bound}) exceeds {MAX_EVALUATED_VERTICES}", code="LIMIT_EXCEEDED")
        return bound
    if manifest["source"] == "generate_kit":
        gen = manifest.get("generator")
        if tree.get("angelo_generate_kit") != gen: raise RefusalError("LIVE_GN_VERIFICATION_FAILED: generator property disagrees with manifest", code="UNSUPPORTED")
        kit_bound, scatter_bounds = _bound_kit_tree(context, tree, modifier, gen, input_count, input_area, obj=obj)
        bound = max(kit_bound, int(node_generic.tree_bound(tree, input_count, input_area, modifier=modifier, scatter_object_bounds=scatter_bounds)))
        if bound > MAX_EVALUATED_VERTICES: raise RefusalError(f"Live GN {gen} bound ({bound}) exceeds {MAX_EVALUATED_VERTICES}", code="LIMIT_EXCEEDED")
        return int(bound)
    bound = node_generic.tree_bound(tree, input_count, input_area, modifier=modifier)
    if bound > MAX_EVALUATED_VERTICES: raise RefusalError(f"Live GN tree bound ({bound}) exceeds {MAX_EVALUATED_VERTICES}", code="LIMIT_EXCEEDED")
    return int(bound)
def _mod_attr_name(modifier, sid, group="inputs"):
    coll = getattr(getattr(modifier, "properties", None), group, None)
    ent = getattr(coll, sid, None) if coll is not None else None
    if ent is None and coll is not None:
        try: ent = coll[sid] if sid in coll else None
        except Exception: ent = None
    if ent is not None:
        an = ent.get("attribute_name", "") if isinstance(ent, dict) else getattr(ent, "attribute_name", "")
        if isinstance(an, str): return an
    try: return val if isinstance(val := modifier.get(sid + "_attribute_name", ""), str) else ""
    except Exception: return ""
def read_verified_live_gn_metadata(modifier, metadata, work, tree_fields):
    """Exact read-only revision metadata for a verified live GN modifier (returns None to fail closed)."""
    tree = getattr(modifier, "node_group", None)
    ok, manifest, fp = verify_tree_manifest(tree)
    if not ok: return None
    iface = _iface_sockets(tree)
    in_socks = [it for it in iface if getattr(it, "in_out", "") == "INPUT" and getattr(it, "socket_type", "") != "NodeSocketGeometry"]
    out_socks = [it for it in iface if getattr(it, "in_out", "") == "OUTPUT" and getattr(it, "socket_type", "") != "NodeSocketGeometry"]
    bakes = list(getattr(modifier, "bakes", None) or ())
    work.take(items=len(in_socks) + len(out_socks) + len(bakes) + 4)
    sock_vals = {}
    for it in in_socks:
        sid, val, use_attr = _sock_id(it), read_modifier_input_value(modifier, _sock_id(it), getattr(it, "default_value", None)), is_modifier_input_attribute_driven(modifier, _sock_id(it))
        sock_vals[sid] = {"name": str(getattr(it, "name", "")), "value": metadata.safe_value(list(val.to_list()) if hasattr(val, "to_list") else val),
                          "use_attribute": use_attr, "attribute_name": _mod_attr_name(modifier, sid, "inputs") if use_attr else ""}
    out_attrs = {sid: {"name": str(getattr(it, "name", "")), "attribute_name": _mod_attr_name(modifier, sid, "outputs")} for it in out_socks for sid in (_sock_id(it),)}
    bake_rows = [{"bake_id": int(getattr(b, "bake_id", i)), "bake_mode": str(getattr(b, "bake_mode", "")),
                  "frame_start": int(getattr(b, "frame_start", 0)), "frame_end": int(getattr(b, "frame_end", 0)),
                  "use_custom_simulation_frame_range": bool(getattr(b, "use_custom_simulation_frame_range", False)),
                  "use_custom_path": bool(getattr(b, "use_custom_path", False)),
                  "directory_hash": _short_hash(str(getattr(b, "directory", ""))) if getattr(b, "directory", "") else ""} for i, b in enumerate(bakes)]
    return {"resource": metadata.resource(tree), "settings": metadata.settings(tree, tree_fields), "fingerprint": fp,
            "source": manifest["source"], "generator": manifest.get("generator"), "socket_values": sock_vals,
            "output_attributes": out_attrs, "bakes": bake_rows, "node_count": len(tree.nodes),
            "link_count": len(tree.links), "revision_limitations": [], "scope": "ANGELO_LIVE_GN_V1"}
