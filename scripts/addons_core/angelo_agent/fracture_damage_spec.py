# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python resolver, Merkle graph verifier, and prospective budget for Fracture & Edge Damage.

Strictly Blender-free (NO_NUMPY_OK) and kept under 500 lines.
"""

import hashlib
import json
import math

from .fracture_damage_presets import (  # noqa: F401
    ALL_SOCKET_IDS, ASSET_REL_PATH, ASSET_SHA256, BUNDLE_MERKLE_SHA256, DEFAULT_PARAMS,
    FRACTURE_BAKE_SHARDS_SCHEMA, FRACTURE_DAMAGE_CREATE_KINDS, FRACTURE_DAMAGE_GEOMETRY_KEEPS,
    FRACTURE_DAMAGE_MUTATIONS, FRACTURE_DAMAGE_NOTES, FRACTURE_DAMAGE_SCENE_KINDS,
    FRACTURE_DAMAGE_SCHEMAS, FRACTURE_EDGE_DAMAGE_SCHEMA, FRACTURE_RULES, HELPER_PREFIX,
    INDEX_TO_METHOD, LAST_ISLANDS_KEY, MANUAL_CUT_ORIENTATIONS, MAT_ROLE_KEY, MAT_TAG_KEY,
    MATERIAL_STYLE_NAMES, MATERIAL_STYLE_SPECS, METHOD_MENU_INDEX, MODIFIER_NAME, NODE_GROUP_NAME,
    OWNED_SLOTS_KEY, PARAM_TO_SOCKET, PRESET_NAMES, PRESETS, SOCKET_SPECS, SOCKET_TO_PARAM,
    SOLIDIFY_MODIFIER_NAME, TAG_KEY, TOP_NODE_GROUP_NAME, WEIGHTED_NORMAL_MODIFIER_NAME,
)

# ── Name-independent Merkle structural verifier (root + 22 helper trees) ────

_MODE_PROPS = (
    "mode", "count_mode", "distribute_method", "transform_space", "data_type", "input_type",
    "operation", "noise_dimensions", "component", "domain", "use_clamp", "clamp_result",
    "mute", "blend_type", "fill_type", "offset_type", "curve_type", "length_mode",
    "resolution_mode", "solver", "boolean_type", "noise_type",
)
_ID_SOCKS = frozenset({"OBJECT", "COLLECTION", "MATERIAL", "IMAGE", "TEXTURE"})
_SCALAR_SOCKS = frozenset({"VALUE", "INT", "BOOLEAN", "STRING", "MENU"})
_VEC_SOCKS = frozenset({"VECTOR", "RGBA", "ROTATION", "MATRIX"})
_DENIED_NODES = frozenset({
    "GeometryNodeObjectInfo", "GeometryNodeCollectionInfo", "GeometryNodeImageInfo",
    "GeometryNodeImageTexture", "GeometryNodeImportOBJ", "GeometryNodeImportPLY",
    "GeometryNodeImportSTL", "GeometryNodeImportCSV", "GeometryNodeImportText",
    "GeometryNodeImportVDB", "GeometryNodeBake", "GeometryNodeSimulationInput",
    "GeometryNodeSimulationOutput",
})
_MAX_TREE_DEPTH = 10
_MAX_HELPER_TREES = 128


def _short_hash(payload):
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def _canon_num(val):
    if val is None or isinstance(val, (bool, int, str)):
        return val
    if isinstance(val, float):
        if not math.isfinite(val):
            return "nonfinite"
        return "0" if abs(val) < 1e-12 else f"{val:.5g}"
    return None


def _canon_default(sock):
    st = str(getattr(sock, "type", "") or "")
    dv = getattr(sock, "default_value", None)
    if st in {"CUSTOM", "GEOMETRY", "SHADER"}:
        return None
    if st in _ID_SOCKS:
        return ("ID_SET", str(type(dv).__name__)) if dv is not None else None
    if st in _SCALAR_SOCKS:
        return _canon_num(dv)
    if st in _VEC_SOCKS and dv is not None:
        try:
            return [_canon_num(float(x)) for x in dv]
        except TypeError:
            return _canon_num(dv)
    return None


def _ptr(obj):
    return obj.as_pointer() if hasattr(obj, "as_pointer") else id(obj)


def _sock_id(sock):
    return str(getattr(sock, "identifier", None) or getattr(sock, "name", "") or "")


def _iface_sockets(tree):
    items = getattr(getattr(tree, "interface", None), "items_tree", None)
    if items is None:
        return []
    return [it for it in items if getattr(it, "item_type", "SOCKET") == "SOCKET"]


def compute_fracture_bundle_fingerprint(top_tree):
    """Name-independent structural Merkle SHA-256 over ``top_tree`` and all helper trees.

    Returns ``(hex_digest, detail)``. ``hex_digest`` is ``None`` if the tree violates safety
    invariants (linked library, animated/drivers, tool tree, cycle, depth > 10, >32 trees, or
    denied external-I/O/simulation node).
    """
    if top_tree is None:
        return None, "missing_tree"
    memo = {}
    visiting = set()

    def walk(tree, depth):
        if depth > _MAX_TREE_DEPTH:
            raise ValueError("max_depth_exceeded")
        if len(memo) >= _MAX_HELPER_TREES:
            raise ValueError("max_helpers_exceeded")
        tptr = _ptr(tree)
        if tptr in memo:
            return memo[tptr]
        if tptr in visiting:
            raise ValueError("cycle_detected")
        if getattr(tree, "library", None) is not None:
            raise ValueError("linked_library_tree")
        if getattr(tree, "is_tool", False) or getattr(tree, "node_tool_idname", ""):
            raise ValueError("tool_tree")
        anim = getattr(tree, "animation_data", None)
        if anim is not None and (
            getattr(anim, "action", None) is not None
            or len(getattr(anim, "drivers", ()) or ()) > 0
            or len(getattr(anim, "nla_tracks", ()) or ()) > 0
        ):
            raise ValueError("animated_tree")

        visiting.add(tptr)
        try:
            nodes = list(getattr(tree, "nodes", ()) or ())
            links = [
                lk for lk in (getattr(tree, "links", ()) or ())
                if getattr(lk, "from_node", None) is not None and getattr(lk, "to_node", None) is not None
            ]
            linked_in = {_ptr(getattr(lk, "to_socket", None)) for lk in links}
            base = {}
            for n in nodes:
                kind = str(getattr(n, "bl_idname", "") or "")
                if kind in _DENIED_NODES:
                    raise ValueError(f"denied_node:{kind}")
                props = [
                    (p, _canon_num(getattr(n, p, None)))
                    for p in _MODE_PROPS
                    if hasattr(n, p) and isinstance(getattr(n, p, None), (str, int, float, bool))
                ]
                sub = getattr(n, "node_tree", None)
                if sub is not None:
                    sub_fp = walk(sub, depth + 1)
                    props.append(("__subtree_fp__", sub_fp))
                defaults = [
                    (_sock_id(s), c)
                    for s in (getattr(n, "inputs", ()) or ())
                    if not (getattr(s, "is_linked", False) or _ptr(s) in linked_in or not getattr(s, "enabled", True))
                    and (c := _canon_default(s)) is not None
                ]
                base[_ptr(n)] = (kind, props, defaults)

            sig = {nid: _short_hash(bsig) for nid, bsig in base.items()}
            in_l = {_ptr(n): [] for n in nodes}
            out_l = {_ptr(n): [] for n in nodes}
            for lk in links:
                fp, tp = _ptr(lk.from_node), _ptr(lk.to_node)
                if fp in out_l and tp in in_l:
                    out_l[fp].append(lk)
                    in_l[tp].append(lk)
            for _ in range(2):
                sig = {
                    _ptr(n): _short_hash((
                        sig[_ptr(n)],
                        sorted((sig.get(_ptr(lk.from_node), ""), _sock_id(lk.from_socket), _sock_id(lk.to_socket))
                               for lk in in_l[_ptr(n)]),
                        sorted((_sock_id(lk.from_socket), sig.get(_ptr(lk.to_node), ""), _sock_id(lk.to_socket))
                               for lk in out_l[_ptr(n)]),
                    ))
                    for n in nodes
                }
            payload = {
                "v": 2,
                "nodes": sorted((base[_ptr(n)], sig[_ptr(n)]) for n in nodes),
                "links": sorted((
                    sig.get(_ptr(lk.from_node), ""), _sock_id(lk.from_socket),
                    sig.get(_ptr(lk.to_node), ""), _sock_id(lk.to_socket),
                    bool(getattr(lk, "is_muted", False)),
                ) for lk in links),
                "interface": sorted((
                    str(getattr(it, "in_out", "")),
                    str(getattr(it, "identifier", "")),
                    str(getattr(it, "socket_type", "")),
                    _canon_num(getattr(it, "min_value", None)),
                    _canon_num(getattr(it, "max_value", None)),
                ) for it in _iface_sockets(tree)),
            }
            digest = hashlib.sha256(
                json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest()
            memo[tptr] = digest
            return digest
        finally:
            visiting.discard(tptr)

    try:
        return walk(top_tree, 0), "ok"
    except ValueError as exc:
        return None, str(exc)


def verify_fracture_node_group(tree):
    """Return ``(ok, digest_or_none, detail)`` verifying ``tree`` matches our bundled Merkle graph."""
    if tree is None or not hasattr(tree, "get") or tree.get(TAG_KEY) != 1:
        return False, None, "untagged"
    digest, detail = compute_fracture_bundle_fingerprint(tree)
    if digest is None:
        return False, None, detail
    if BUNDLE_MERKLE_SHA256 and digest != BUNDLE_MERKLE_SHA256:
        return False, digest, "fingerprint_mismatch"
    return True, digest, "ok"


# ── Scale-aware safety, clamping & parameter resolution ─────────────────────

def compute_safe_voxel_size(requested, mesh_dims, iterations=4, edge_subdivisions=1):
    """Clamp SDF relative voxel size so Edge Damage stays responsive on any object size."""
    req = float(requested) if requested is not None else 0.03
    req = max(0.012, min(0.25, req))
    dims = [abs(float(x)) for x in (mesh_dims or (1.0, 1.0, 1.0))]
    max_dim = max(dims) if dims else 1.0
    min_dim = min(d for d in dims if d > 1e-6) if any(d > 1e-6 for d in dims) else max_dim
    it = max(1, int(iterations or 1))
    sub = max(0, min(3, int(edge_subdivisions or 0)))

    # Floor rises gently with iteration count and subdivisions (subdiv multiplies quads by 4^sub).
    floor = 0.016 + max(0, it - 3) * 0.004 + max(0, sub - 1) * 0.010
    if max_dim > 5.0:
        floor = max(floor, min(0.08, 0.024 + 0.002 * min(max_dim, 25.0)))
    if min_dim > 1e-6 and (max_dim / min_dim) > 8.0:
        floor = max(floor, 0.028)
    return round(max(req, floor), 4)


def adapt_params_to_extent(resolved, local_dims, explicit_keys=(), solidify_thickness=None):
    """Adapt/clamp meter-space parameters to local mesh extent so 5cm props & 50m monuments work.

    Returns ``(adapted_params, adjustments, warnings)``.
    """
    out = dict(resolved)
    adjustments = []
    warnings = []
    explicit = set(explicit_keys or ())
    dims = [abs(float(x)) for x in (local_dims or (2.0, 2.0, 2.0))]
    pos_dims = [d for d in dims if d > 1e-6]
    max_dim = max(pos_dims) if pos_dims else 2.0
    min_dim = min(pos_dims) if pos_dims else max_dim
    char_len = max(1e-4, (dims[0] * dims[1] * dims[2]) ** (1.0 / 3.0)) if all(d > 1e-6 for d in dims) else max_dim

    # 1. Scale-normalize preset distance parameters on very small (<0.35m) or huge (>8m) objects
    #    unless the caller explicitly overrode them.
    ref_len = 1.5
    scale_ratio = char_len / ref_len
    if scale_ratio < 0.25 or scale_ratio > 4.5:
        dist_keys = (
            "damage_depth", "hairline_strength", "detail_noise_strength", "mask_distance",
            "edge_noise_strength", "micro_noise_strength", "macro_noise_strength", "edge_mask_min", "edge_mask_max",
        )
        for key in dist_keys:
            if key not in explicit and not (key == "damage_depth" and "chip_depth" in explicit):
                old_v = float(out[key])
                new_v = round(old_v * scale_ratio, 5)
                if abs(new_v - old_v) > 1e-6:
                    out[key] = new_v
                    adjustments.append({"param": key, "from": old_v, "to": new_v, "reason": "scale_adapted"})
        for key in ("noise_scale", "edge_noise_scale", "detail_noise_scale", "micro_noise_scale", "macro_noise_scale"):
            if key not in explicit:
                old_v = float(out[key])
                new_v = round(max(0.01, min(50.0, old_v / max(0.15, min(scale_ratio, 6.0)))), 4)
                if abs(new_v - old_v) > 1e-4:
                    out[key] = new_v
                    adjustments.append({"param": key, "from": old_v, "to": new_v, "reason": "scale_adapted"})

    # 2. Hard safety clamp on inward damage_depth so small objects or auto-solidify shells never vanish!
    if out.get("edge_damage"):
        depth = float(out.get("damage_depth", -0.03))
        max_inward = min_dim * 0.16
        if solidify_thickness is not None and solidify_thickness > 0.0:
            max_inward = min(max_inward, float(solidify_thickness) * 0.38)
        if depth < -max_inward:
            clamped_depth = round(-max_inward, 5)
            out["damage_depth"] = clamped_depth
            adjustments.append({"param": "damage_depth", "from": depth, "to": clamped_depth, "reason": "extent_clamp"})
            warnings.append(f"Clamped edge chip depth from {abs(depth):.4f}m to {abs(clamped_depth):.4f}m to preserve mesh volume.")

    # 3. Safe voxel size clamp (only relevant when edge_damage is active)
    if out.get("edge_damage"):
        req_vox = float(out.get("voxel_size", 0.03))
        eff_it = 1 if (not out.get("enable_fracture") or out.get("method") == "MANUAL") else int(out.get("iterations", 4))
        safe_vox = compute_safe_voxel_size(req_vox, dims, eff_it, out.get("edge_subdivisions", 1))
        if safe_vox > req_vox + 1e-5:
            out["voxel_size"] = safe_vox
            adjustments.append({"param": "voxel_size", "from": req_vox, "to": safe_vox, "reason": "voxel_budget_clamp"})
            warnings.append(f"Raised voxel_size from {req_vox:.4f} to {safe_vox:.4f} to keep SDF evaluation responsive.")

    return out, adjustments, warnings


def resolve_fracture_params(params, existing_state=None, local_bbox_center=None):
    """Merge defaults -> existing (UPDATE/RESEED) -> preset -> explicit parameters cleanly."""
    p = dict(params or {})
    op = str(p.get("operation", "APPLY") or "APPLY").upper()
    reset = bool(p.get("reset", False))
    use_existing = existing_state is not None and (op in ("UPDATE", "RESEED") or (op == "APPLY" and not reset and p.get("preset") == "CUSTOM"))

    out = dict(DEFAULT_PARAMS)
    if use_existing:
        out.update(existing_state)

    preset_name = str(p.get("preset") or ("CUSTOM" if use_existing else "CONCRETE_BLOCK")).upper()
    if preset_name in PRESETS and (op == "APPLY" or ("preset" in p and p["preset"] not in (None, "CUSTOM"))):
        out.update(PRESETS[preset_name])

    # Apply explicit non-None overrides
    for key, val in p.items():
        if key in ("operation", "preset", "reset", "chip_depth", "cut_orientation", "cut_center") or val is None:
            continue
        if key in out:
            out[key] = list(val) if isinstance(val, (list, tuple)) else val

    # Intuitive positive chip_depth overrides damage_depth unless damage_depth was explicitly provided.
    if p.get("chip_depth") is not None and p.get("damage_depth") is None:
        out["damage_depth"] = -abs(float(p["chip_depth"]))

    # Named cut_orientation convenience (if cut_rotation_deg not explicitly given)
    orient = p.get("cut_orientation")
    if orient is not None and str(orient).upper() in MANUAL_CUT_ORIENTATIONS and p.get("cut_rotation_deg") is None:
        out["cut_rotation_deg"] = list(MANUAL_CUT_ORIENTATIONS[str(orient).upper()])

    # BBOX-centered manual cut plane when cut_position not explicitly provided
    cut_center = str(p.get("cut_center") or ("BBOX" if (preset_name == "MANUAL_SLICE" or orient is not None) else "")).upper()
    if cut_center == "BBOX" and p.get("cut_position") is None and local_bbox_center is not None:
        if not use_existing or preset_name == "MANUAL_SLICE" or p.get("cut_center") == "BBOX":
            out["cut_position"] = [round(float(c), 4) for c in local_bbox_center]

    # Clamp numeric bounds defensively
    out["iterations"] = max(1, min(8, int(out["iterations"])))
    out["resolution"] = max(8, min(100, int(out["resolution"])))
    out["edge_subdivisions"] = max(0, min(3, int(out["edge_subdivisions"])))
    out["voxel_size"] = max(0.012, min(0.25, float(out["voxel_size"])))
    out["method"] = "MANUAL" if str(out["method"]).upper() == "MANUAL" else "AUTO"
    if str(out.get("material_style", "")).upper() not in MATERIAL_STYLE_SPECS:
        out["material_style"] = "STONE_INTERIOR"
    else:
        out["material_style"] = str(out["material_style"]).upper()
    return out


# ── Prospective workload budgeting (action_budget + direct artist guard) ────

MAX_FRACTURE_WORK = 420_000


def estimate_fracture_work(
    *, enable_fracture=True, method="AUTO", iterations=4, resolution=32,
    edge_damage=False, voxel_size=0.03, edge_subdivisions=1, base_verts=100, initial_islands=1,
):
    """Estimate bounded worst-case geometry/SDF work for fracture evaluation."""
    bv = max(8, int(base_verts or 8))
    isl = max(1, min(64, int(initial_islands or 1)))
    if not enable_fracture and not edge_damage:
        return bv
    res = max(8, min(100, int(resolution or 32)))
    it = max(1, min(8, int(iterations or 1)))
    sub = max(0, min(3, int(edge_subdivisions or 0)))
    vox = max(0.012, float(voxel_size or 0.03))

    cut_work = 0
    if enable_fracture:
        if str(method).upper() == "MANUAL":
            cut_work = bv + res * res * 2
            est_islands = isl * 2
        else:
            est_islands = min(128, isl * (1 << min(it, 7)))
            cut_work = bv * (1 + it) + est_islands * res * 20
    else:
        est_islands = isl

    edge_work = 0
    if edge_damage:
        # SDF grid extraction scales ~ (1/vox)^2 and each subdivision multiplies quads by 4x.
        sdf_grid = int((0.03 / vox) ** 2 * 1800)
        edge_work = min(64, est_islands) * sdf_grid * (4 ** sub) // 2

    return int(bv + cut_work + edge_work)


def _validate_fracture_op(result, operation=None):
    _ = operation
    p = (result or {}).get("parameters") or {}
    emin, emax = p.get("edge_mask_min"), p.get("edge_mask_max")
    if emin is not None and emax is not None and float(emin) > float(emax):
        raise ValueError(f"edge_mask_min ({emin}) must be <= edge_mask_max ({emax})")
    islt, eslt = p.get("interior_material_slot"), p.get("edge_damage_material_slot")
    if islt is not None and eslt is not None and int(islt) == int(eslt):
        raise ValueError("interior_material_slot and edge_damage_material_slot must be distinct")


def fracture_damage_spec_rules():
    """Return registry semantic validator callables for ``action_v330_registry``."""
    return {"fracture_edge_damage": _validate_fracture_op}


def fracture_damage_references(operation):
    """Return declared scene object references (none beyond target)."""
    _ = operation
    return []


def fracture_damage_work_counts(kind, params, base_counts=None):
    """Return bounded ``(verts, edges, faces)`` estimate for ``action_catalog``."""
    p = params or {}
    bv = int(base_counts[0]) if base_counts and len(base_counts) >= 1 else 100
    if kind == "fracture_bake_shards":
        n = max(2, min(128, int(p.get("max_shards", 64))))
        return (n * 600, n * 900, n * 600)
    if str(p.get("operation", "APPLY")).upper() == "REMOVE":
        return (max(16, bv), max(24, int(bv * 1.5)), max(12, bv))
    resolved = resolve_fracture_params(p)
    work = estimate_fracture_work(
        enable_fracture=resolved["enable_fracture"], method=resolved["method"], iterations=resolved["iterations"],
        resolution=resolved["resolution"], edge_damage=resolved["edge_damage"], voxel_size=resolved["voxel_size"],
        edge_subdivisions=resolved["edge_subdivisions"], base_verts=bv,
    )
    v = min(180_000, max(500, work // 2))
    return (v, int(v * 1.5), v)


def _read_mod_val(modifier, sid, default):
    props = getattr(modifier, "properties", None)
    inputs = getattr(props, "inputs", None) if props is not None else None
    if inputs is not None:
        try:
            entry = inputs[sid]
            if isinstance(entry, dict) or hasattr(entry, "__getitem__"):
                return entry["value"]
        except Exception:
            pass
    return default


def _is_attr_driven(modifier, sid):
    props = getattr(modifier, "properties", None)
    inputs = getattr(props, "inputs", None) if props is not None else None
    if inputs is not None:
        try:
            ent = inputs[sid]
            t = ent.get("type") if isinstance(ent, dict) else getattr(ent, "type", None)
            if t in (2, "ATTRIBUTE"):
                return True
        except Exception:
            pass
    try:
        return bool(modifier.get(sid + "_use_attribute", False))
    except Exception:
        return False


def bounded_fracture_modifier_work(modifier, verts):
    """Return bounded work estimate for a verified fracture GN modifier, or ``None`` if unsafe."""
    tree = getattr(modifier, "node_group", None)
    ok, _fp, _detail = verify_fracture_node_group(tree)
    if not ok:
        return None
    ctrl_keys = ("enable_fracture", "method", "iterations", "resolution", "edge_damage", "voxel_size", "edge_subdivisions")
    for k in ctrl_keys:
        if _is_attr_driven(modifier, PARAM_TO_SOCKET[k][0]):
            return None
    enable_f = bool(_read_mod_val(modifier, PARAM_TO_SOCKET["enable_fracture"][0], True))
    method_raw = _read_mod_val(modifier, PARAM_TO_SOCKET["method"][0], 1)
    method = INDEX_TO_METHOD.get(int(method_raw), "AUTO") if isinstance(method_raw, int) else str(method_raw).upper()
    it = int(_read_mod_val(modifier, PARAM_TO_SOCKET["iterations"][0], 4))
    res = int(_read_mod_val(modifier, PARAM_TO_SOCKET["resolution"][0], 32))
    ed = bool(_read_mod_val(modifier, PARAM_TO_SOCKET["edge_damage"][0], False))
    vox = float(_read_mod_val(modifier, PARAM_TO_SOCKET["voxel_size"][0], 0.03))
    sub = int(_read_mod_val(modifier, PARAM_TO_SOCKET["edge_subdivisions"][0], 1))
    if it < 1 or it > 8 or res < 2 or res > 100 or sub < 0 or sub > 3 or vox < 0.0099:
        return None
    work = estimate_fracture_work(
        enable_fracture=enable_f, method=method, iterations=it, resolution=res,
        edge_damage=ed, voxel_size=vox, edge_subdivisions=sub, base_verts=verts,
    )
    return work if work <= MAX_FRACTURE_WORK else None


def fracture_metadata_summary(tree, resource_fn, work):
    """Return compact verified metadata summary for Angelo's fracture GN tree, else ``None``."""
    if getattr(tree, "bl_idname", None) != "GeometryNodeTree" or not hasattr(tree, "get") or tree.get(TAG_KEY) != 1:
        return None
    ok, digest, _detail = verify_fracture_node_group(tree)
    if not ok:
        return None
    work.take(items=2)
    return {"resource": resource_fn(tree), "scope": "ANGELO_FRACTURE_DAMAGE_V1", "tree_fingerprint": digest,
            "node_count": len(tree.nodes), "link_count": len(tree.links), "nodes": [], "links": [], "revision_limitations": []}
