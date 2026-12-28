# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unified Layered Bone + Matrix-Curve Skinning & Global Deformers (Delta Mush / RBF / Voronoi)."""

from __future__ import annotations

import json

import bpy
import numpy as np

from .skin_deform_math import (
    composite_skin_layers,
    compute_matrix_curve_weights,
    solve_rbf_spatial,
    solve_voronoi_spatial,
)

SKIN_LAYERS_PROP = "angelo_skin_layers_v1"
SKIN_COMPILED_GROUPS_PROP = "angelo_skin_compiled_groups_v1"
DEFORMERS_PROP = "angelo_global_deformers_v1"

_TOPO_CHANGING_MODIFIER_TYPES = frozenset({
    "SUBSURF", "MULTIRES", "BEVEL", "SOLIDIFY", "MIRROR", "REMESH",
    "DECIMATE", "NODES", "ARRAY", "BOOLEAN", "BUILD", "MASK",
    "TRIANGULATE", "SKIN", "SCREW", "WIREFRAME", "WELD", "EDGE_SPLIT",
})


def read_skin_layers(mesh_obj) -> list[dict]:
    if mesh_obj is None or mesh_obj.type != "MESH":
        return []
    raw = mesh_obj.get(SKIN_LAYERS_PROP)
    if not raw:
        return []
    try:
        data = json.loads(str(raw))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def write_skin_layers(mesh_obj, layers: list[dict]) -> None:
    mesh_obj[SKIN_LAYERS_PROP] = json.dumps(layers, separators=(",", ":"))


def read_global_deformers(mesh_obj) -> list[dict]:
    if mesh_obj is None or mesh_obj.type != "MESH":
        return []
    raw = mesh_obj.get(DEFORMERS_PROP)
    if not raw:
        return []
    try:
        data = json.loads(str(raw))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _mesh_local_coords(mesh_obj) -> np.ndarray:
    n = len(mesh_obj.data.vertices)
    arr = np.empty((n, 3), dtype=np.float32)
    mesh_obj.data.vertices.foreach_get("co", arr.ravel())
    return arr.astype(np.float64)


def _sample_curve_points_mesh_local(curve_obj, mesh_obj) -> list[list[float]]:
    inv_m = mesh_obj.matrix_world.inverted()
    cmw = curve_obj.matrix_world
    pts = []
    for sp in curve_obj.data.splines:
        if sp.type == "BEZIER":
            for bp in sp.bezier_points:
                p = inv_m @ (cmw @ bp.co)
                pts.append([float(p.x), float(p.y), float(p.z)])
        else:
            for pt in sp.points:
                p = inv_m @ (cmw @ pt.co.xyz)
                pts.append([float(p.x), float(p.y), float(p.z)])
    return pts


def _bone_chain_points_mesh_local(arm_obj, bone_names: list[str], mesh_obj) -> list[list[float]]:
    inv_m = mesh_obj.matrix_world.inverted()
    amw = arm_obj.matrix_world
    pts = []
    for bn in bone_names:
        b = arm_obj.data.bones.get(bn)
        if b is None:
            continue
        p = inv_m @ (amw @ b.head_local)
        pts.append([float(p.x), float(p.y), float(p.z)])
    if bone_names:
        last_b = arm_obj.data.bones.get(bone_names[-1])
        if last_b is not None:
            pt = inv_m @ (amw @ last_b.tail_local)
            pts.append([float(pt.x), float(pt.y), float(pt.z)])
    return pts


def _read_vertex_group_map(mesh_obj, vg_name: str) -> dict[int, float]:
    if vg_name not in mesh_obj.vertex_groups:
        raise ValueError(f"Vertex group {vg_name!r} not found on mesh {mesh_obj.name!r}")
    vg_idx = mesh_obj.vertex_groups[vg_name].index
    out: dict[int, float] = {}
    for v in mesh_obj.data.vertices:
        for g in v.groups:
            if g.group == vg_idx and g.weight > 1e-6:
                out[v.index] = float(g.weight)
                break
    return out


def _capture_mesh_vertex_group_weights(mesh_obj, arm_obj=None) -> dict[str, dict[str, float]]:
    """Capture current mesh vertex-group weights (filtered to deform bones when ``arm_obj`` is provided)."""
    deform_names = None
    if arm_obj is not None and arm_obj.type == "ARMATURE":
        deform_names = {b.name for b in arm_obj.data.bones if b.use_deform}
    idx_to_name = {
        vg.index: vg.name
        for vg in mesh_obj.vertex_groups
        if deform_names is None or vg.name in deform_names
    }
    weights: dict[str, dict[str, float]] = {}
    for v in mesh_obj.data.vertices:
        for g in v.groups:
            bn = idx_to_name.get(g.group)
            if bn and g.weight > 1e-6:
                weights.setdefault(bn, {})[str(v.index)] = round(float(g.weight), 5)
    return weights


def refresh_auto_seeded_base_layer(mesh_obj, arm_obj=None) -> None:
    """Seed or refresh the single auto-seeded BaseBody layer from live vertex groups before UI bake."""
    if mesh_obj is None or mesh_obj.type != "MESH":
        return
    layers = read_skin_layers(mesh_obj)
    if not layers:
        entry = {
            "name": "BaseBody",
            "kind": "BASE_BODY",
            "blend_mode": "REPLACE",
            "priority": 10,
            "enabled": True,
            "solo": False,
            "opacity": 1.0,
            "mirror_x": False,
            "auto_seeded": True,
            "weights": _capture_mesh_vertex_group_weights(mesh_obj, arm_obj),
        }
        write_skin_layers(mesh_obj, [entry])
    elif len(layers) == 1 and layers[0].get("name") == "BaseBody" and layers[0].get("auto_seeded"):
        layers[0]["weights"] = _capture_mesh_vertex_group_weights(mesh_obj, arm_obj)
        write_skin_layers(mesh_obj, layers)


def set_skin_layer(mesh_obj, params: dict, *, arm_obj=None, curve_obj=None) -> dict:
    """Create, update, toggle, list, or remove a hierarchical skinning layer on ``mesh_obj``."""
    subop = str(params.get("layer_op", "SET")).upper()
    layers = read_skin_layers(mesh_obj)

    if subop == "LIST":
        summary = [
            {
                "name": ly.get("name"),
                "kind": ly.get("kind"),
                "blend_mode": ly.get("blend_mode"),
                "priority": ly.get("priority"),
                "enabled": ly.get("enabled", True),
                "solo": ly.get("solo", False),
                "opacity": ly.get("opacity", 1.0),
                "bones": len(ly.get("weights") or {}),
            }
            for ly in layers
        ]
        return {"mesh": mesh_obj.name, "layer_count": len(layers), "layers": summary}

    lname = str(params.get("layer_name") or "").strip()
    if not lname:
        raise ValueError(f"SKIN_LAYER_SET ({subop}) requires a non-empty layer_name")

    if subop == "REMOVE":
        kept = [ly for ly in layers if ly.get("name") != lname]
        if len(kept) == len(layers):
            raise ValueError(f"Skinning layer {lname!r} not found on {mesh_obj.name!r}")
        write_skin_layers(mesh_obj, kept)
        return {"mesh": mesh_obj.name, "removed_layer": lname, "layer_count": len(kept)}

    if subop == "TOGGLE":
        found = next((ly for ly in layers if ly.get("name") == lname), None)
        if found is None:
            raise ValueError(f"Skinning layer {lname!r} not found on {mesh_obj.name!r}")
        if "enabled" in params and params["enabled"] is not None:
            found["enabled"] = bool(params["enabled"])
        else:
            found["enabled"] = not bool(found.get("enabled", True))
        if "solo" in params and params["solo"] is not None:
            found["solo"] = bool(params["solo"])
        write_skin_layers(mesh_obj, layers)
        return {"mesh": mesh_obj.name, "layer_name": lname, "enabled": found["enabled"], "solo": found.get("solo", False)}

    existing_ly = next((ly for ly in layers if ly.get("name") == lname), None)
    kind = (
        str(params["skin_layer_kind"]).upper()
        if params.get("skin_layer_kind") is not None
        else str(existing_ly.get("kind", "BASE_BODY") if existing_ly else "BASE_BODY").upper()
    )
    blend_mode = (
        str(params["blend_mode"]).upper()
        if params.get("blend_mode") is not None
        else str(existing_ly.get("blend_mode", "REPLACE") if existing_ly else "REPLACE").upper()
    )
    n = len(mesh_obj.data.vertices)
    weights: dict[str, dict[str, float]] = {}
    explicit_weight_source = False

    if params.get("bone_weights"):
        explicit_weight_source = True
        for entry in params["bone_weights"]:
            bname = str(entry["bone"])
            vis = entry.get("vertex_indices") or []
            ws = entry.get("weights") or []
            uni = entry.get("uniform_weight")
            if ws and len(ws) != len(vis):
                raise ValueError(f"bone_weights for {bname!r} has {len(ws)} weights != {len(vis)} vertex_indices")
            bmap: dict[str, float] = {}
            if vis:
                for idx_k, vi in enumerate(vis):
                    vi_i = int(vi)
                    if 0 <= vi_i < n:
                        w = float(ws[idx_k]) if idx_k < len(ws) else (float(uni) if uni is not None else 1.0)
                        if w > 1e-6:
                            bmap[str(vi_i)] = w
            elif uni is not None and float(uni) > 1e-6:
                uval = float(uni)
                bmap = {str(i): uval for i in range(n)}
            if bmap:
                weights[bname] = bmap
    elif params.get("curve_bones") or curve_obj is not None or (existing_ly is None and kind in ("CURVE_DEFORM", "FACIAL_CURVE", "TWIST_RIBBON")):
        explicit_weight_source = True
        cbones = list(params.get("curve_bones") or [])
        if curve_obj is not None and curve_obj.type == "CURVE":
            cpts = _sample_curve_points_mesh_local(curve_obj, mesh_obj)
            if not cbones and curve_obj.get("angelo_rig_curve_bones"):
                try:
                    cbones = json.loads(str(curve_obj["angelo_rig_curve_bones"]))
                except Exception:
                    cbones = []
        elif arm_obj is not None and cbones:
            cpts = _bone_chain_points_mesh_local(arm_obj, cbones, mesh_obj)
        else:
            raise ValueError(f"SKIN_LAYER_SET ({kind}) requires curve_object or armature + curve_bones")
        if not cbones:
            raise ValueError(f"SKIN_LAYER_SET ({kind}) requires curve_bones")
        coords = _mesh_local_coords(mesh_obj)
        raw_w = compute_matrix_curve_weights(
            coords, cpts, cbones, radius=float(params.get("influence_radius", 0.25)),
        )
        weights = {bn: {str(vi): round(float(w), 5) for vi, w in wm.items()} for bn, wm in raw_w.items()}
    elif blend_mode == "MASK":
        # MASK layers attenuate underlying weights via mask_weights and must NOT auto-capture all mesh bone weights.
        if existing_ly is not None and existing_ly.get("blend_mode") == "MASK":
            weights = dict(existing_ly.get("weights") or {})
        else:
            weights = {}
    elif existing_ly is not None:
        # Partial update on an existing layer (e.g. opacity/priority/mirror_x/vertex_group): preserve authored weights.
        weights = dict(existing_ly.get("weights") or {})
    else:
        # New BASE_BODY layer: capture from existing deform vertex groups.
        weights = _capture_mesh_vertex_group_weights(mesh_obj, arm_obj)

    mask_weights = existing_ly.get("mask_weights") if existing_ly is not None else None
    vg_mask = params.get("vertex_group")
    if vg_mask:
        mask_map = _read_vertex_group_map(mesh_obj, vg_mask)
        mask_weights = {str(vi): round(w, 5) for vi, w in mask_map.items()}

    entry = {
        "name": lname,
        "kind": kind,
        "blend_mode": blend_mode,
        "priority": int(params["priority"]) if params.get("priority") is not None else int(existing_ly.get("priority", 10) if existing_ly else 10),
        "enabled": bool(params["enabled"]) if params.get("enabled") is not None else bool(existing_ly.get("enabled", True) if existing_ly else True),
        "solo": bool(params["solo"]) if params.get("solo") is not None else bool(existing_ly.get("solo", False) if existing_ly else False),
        "opacity": float(params["opacity"]) if params.get("opacity") is not None else float(existing_ly.get("opacity", 1.0) if existing_ly else 1.0),
        "mirror_x": bool(params["mirror_x"]) if params.get("mirror_x") is not None else bool(existing_ly.get("mirror_x", False) if existing_ly else False),
        "weights": weights,
    }
    if existing_ly is not None and existing_ly.get("auto_seeded") and not explicit_weight_source:
        entry["auto_seeded"] = True
    if mask_weights is not None:
        entry["mask_weights"] = mask_weights

    layers = [ly for ly in layers if ly.get("name") != lname]
    layers.append(entry)
    write_skin_layers(mesh_obj, layers)
    weighted_verts = len({vi for wm in weights.values() for vi in wm})
    return {
        "mesh": mesh_obj.name,
        "layer_name": lname,
        "kind": kind,
        "blend_mode": blend_mode,
        "bones_in_layer": len(weights),
        "weighted_vertices": weighted_verts,
        "layer_count": len(layers),
        "warnings": (["Skin layer captured 0 weighted vertices"] if weighted_verts == 0 and blend_mode != "MASK" else []),
    }


def compile_skin_layers(mesh_obj, params: dict, *, arm_obj=None) -> dict:
    """Compile the mesh's hierarchical skinning layers into normalized Blender vertex groups."""
    layers = read_skin_layers(mesh_obj)
    if not layers:
        raise ValueError(f"No skinning layers authored on {mesh_obj.name!r}; run SKIN_LAYER_SET first")
    n = len(mesh_obj.data.vertices)
    coords = _mesh_local_coords(mesh_obj)
    max_inf = int(params.get("max_influences", 4))
    compiled = composite_skin_layers(n, layers, max_influences=max_inf, mesh_verts=coords)

    bone_to_verts: dict[str, list[tuple[int, float]]] = {}
    for vi, bmap in compiled.items():
        for bn, w in bmap.items():
            bone_to_verts.setdefault(bn, []).append((vi, w))

    # Remove previously compiled vertex groups that are no longer emitted by the active layer stack
    # (preserving unrelated manual vertex groups never owned by compiled skin layers).
    prev_compiled: set[str] = set()
    raw_prev = mesh_obj.get(SKIN_COMPILED_GROUPS_PROP)
    if raw_prev:
        try:
            loaded_prev = json.loads(str(raw_prev))
            if isinstance(loaded_prev, list):
                prev_compiled = {str(x) for x in loaded_prev}
        except Exception:
            prev_compiled = set()
    stale_removed = 0
    for stale_bn in sorted(prev_compiled - set(bone_to_verts.keys())):
        vg_stale = mesh_obj.vertex_groups.get(stale_bn)
        if vg_stale is not None:
            mesh_obj.vertex_groups.remove(vg_stale)
            stale_removed += 1

    # Only overwrite vertex groups actually produced by the compiled stack; preserve unrelated manual groups.
    for bn, pairs in bone_to_verts.items():
        vg = mesh_obj.vertex_groups.get(bn)
        if vg is not None:
            mesh_obj.vertex_groups.remove(vg)
        vg = mesh_obj.vertex_groups.new(name=bn)
        # Group identical weights into batch vg.add calls for faster writing on dense meshes.
        by_w: dict[float, list[int]] = {}
        for vi, w in pairs:
            by_w.setdefault(round(float(w), 5), []).append(int(vi))
        for w, idxs in by_w.items():
            vg.add(idxs, w, "REPLACE")

    mesh_obj[SKIN_COMPILED_GROUPS_PROP] = json.dumps(sorted(bone_to_verts.keys()), separators=(",", ":"))

    arm_mod_name = None
    if arm_obj is not None and arm_obj.type == "ARMATURE":
        mod = next((m for m in mesh_obj.modifiers if m.type == "ARMATURE" and m.object == arm_obj), None)
        if mod is None:
            mod = mesh_obj.modifiers.new(name="Angelo_SkinArmature", type="ARMATURE")
            mod.object = arm_obj
        mod.use_deform_preserve_volume = True
        arm_mod_name = mod.name

    return {
        "mesh": mesh_obj.name,
        "layer_count": len(layers),
        "vertex_groups_written": len(bone_to_verts),
        "stale_groups_removed": stale_removed,
        "weighted_vertices": len(compiled),
        "max_influences": max_inf,
        "armature_modifier": arm_mod_name,
    }


def apply_global_deformer(mesh_obj, params: dict) -> dict:
    """Apply or remove a Global Scene Deformer (DELTA_MUSH, RBF_GLOBAL, or VORONOI_GLOBAL)."""
    subop = str(params.get("deformer_op", "APPLY")).upper()
    dkind = str(params.get("deformer_kind", "DELTA_MUSH")).upper()
    defs = read_global_deformers(mesh_obj)

    if subop == "REMOVE":
        target_nm = str(params.get("shape_key_name") or "").strip()
        if dkind == "DELTA_MUSH":
            mname = target_nm or "Angelo_DeltaMush"
            mod = mesh_obj.modifiers.get(mname)
            if mod is None:
                raise ValueError(f"Delta Mush modifier {mname!r} not found on {mesh_obj.name!r}")
            mesh_obj.modifiers.remove(mod)
            mesh_obj[DEFORMERS_PROP] = json.dumps([d for d in defs if d.get("modifier") != mname], separators=(",", ":"))
            return {"mesh": mesh_obj.name, "deformer_kind": dkind, "removed": mname}
        sk_name = target_nm or (f"Angelo_{dkind}")
        keys = mesh_obj.data.shape_keys
        sk = keys.key_blocks.get(sk_name) if keys is not None else None
        if sk is None:
            raise ValueError(f"Deformer shape key {sk_name!r} not found on {mesh_obj.name!r}")
        mesh_obj.shape_key_remove(sk)
        mesh_obj[DEFORMERS_PROP] = json.dumps([d for d in defs if d.get("shape_key") != sk_name], separators=(",", ":"))
        return {"mesh": mesh_obj.name, "deformer_kind": dkind, "removed": sk_name}

    if dkind == "DELTA_MUSH":
        mname = str(params.get("shape_key_name") or "Angelo_DeltaMush")
        vg_name = params.get("vertex_group") or ""
        if vg_name and vg_name not in mesh_obj.vertex_groups:
            raise ValueError(f"Vertex group {vg_name!r} not found on mesh {mesh_obj.name!r}")
        mod = mesh_obj.modifiers.get(mname)
        if mod is None or mod.type != "CORRECTIVE_SMOOTH":
            mod = mesh_obj.modifiers.new(name=mname, type="CORRECTIVE_SMOOTH")
        mod.smooth_type = "LENGTH_WEIGHTED"
        mod.factor = float(params.get("smooth_factor", 0.5))
        mod.iterations = int(params.get("smooth_iterations", 8))
        mod.use_only_smooth = False
        mod.rest_source = "ORCO"
        if vg_name:
            mod.vertex_group = vg_name
        # Keep Delta Mush (CORRECTIVE_SMOOTH with ORCO) above topology-changing modifiers (Subsurf/Mirror/Solidify)
        # so its evaluated vertex count always matches base mesh rest coordinates.
        mod_list = list(mesh_obj.modifiers)
        cur_idx = next((i for i, m in enumerate(mod_list) if m == mod), -1)
        first_topo_idx = next((i for i, m in enumerate(mod_list) if m.type in _TOPO_CHANGING_MODIFIER_TYPES), -1)
        if cur_idx >= 0 and first_topo_idx >= 0 and cur_idx > first_topo_idx:
            mesh_obj.modifiers.move(cur_idx, first_topo_idx)
        defs = [d for d in defs if d.get("modifier") != mod.name]
        defs.append({"kind": "DELTA_MUSH", "modifier": mod.name, "iterations": mod.iterations, "factor": mod.factor})
        mesh_obj[DEFORMERS_PROP] = json.dumps(defs, separators=(",", ":"))
        return {
            "mesh": mesh_obj.name,
            "deformer_kind": "DELTA_MUSH",
            "modifier": mod.name,
            "iterations": mod.iterations,
            "factor": mod.factor,
        }

    pairs = params.get("control_pairs") or []
    if not pairs:
        raise ValueError(f"DEFORMER_APPLY ({dkind}) requires at least one control_pairs entry")
    ctrl_rest = [p["rest"] for p in pairs]
    ctrl_deltas = [p["delta"] for p in pairs]

    vg_name = params.get("vertex_group")
    mask = None
    if vg_name:
        mmap = _read_vertex_group_map(mesh_obj, vg_name)
        mask = np.zeros(len(mesh_obj.data.vertices), dtype=np.float64)
        for vi, w in mmap.items():
            mask[vi] = w

    if mesh_obj.data.shape_keys is None:
        mesh_obj.shape_key_add(name="Basis", from_mix=False)
    keys = mesh_obj.data.shape_keys
    n = len(keys.reference_key.data)
    rest = np.empty((n, 3), dtype=np.float32)
    keys.reference_key.data.foreach_get("co", rest.ravel())
    rest64 = rest.astype(np.float64)

    if dkind == "RBF_GLOBAL":
        raw_d = solve_rbf_spatial(
            rest64, ctrl_rest, ctrl_deltas,
            kernel=str(params.get("rbf_kernel", "THIN_PLATE")),
            radius=float(params.get("rbf_radius", 0.25)),
        )
    elif dkind == "VORONOI_GLOBAL":
        raw_d = solve_voronoi_spatial(
            rest64, ctrl_rest, ctrl_deltas,
            power=float(params.get("voronoi_power", 2.0)),
            max_neighbors=int(params.get("voronoi_neighbors", 8)),
        )
    else:
        raise ValueError(f"Unsupported deformer_kind: {dkind!r}")

    deltas = np.asarray(raw_d, dtype=np.float64)
    if mask is not None:
        deltas *= mask[:, None]

    strength = float(params.get("strength", 1.0))
    sk_name = str(params.get("shape_key_name") or f"Angelo_{dkind}")
    sk = keys.key_blocks.get(sk_name) or mesh_obj.shape_key_add(name=sk_name, from_mix=False)
    sk.slider_max = max(float(sk.slider_max), strength, 2.0)
    sk.data.foreach_set("co", (rest64 + deltas).astype(np.float32).ravel())
    sk.value = strength

    defs = [d for d in defs if d.get("shape_key") != sk.name]
    defs.append({"kind": dkind, "shape_key": sk.name, "control_count": len(pairs), "strength": strength})
    mesh_obj[DEFORMERS_PROP] = json.dumps(defs, separators=(",", ":"))
    mags = np.linalg.norm(deltas, axis=1)
    return {
        "mesh": mesh_obj.name,
        "deformer_kind": dkind,
        "shape_key": sk.name,
        "control_count": len(pairs),
        "moved_vertices": int(np.count_nonzero(mags > 1e-6)),
        "max_delta_mm": round(float(np.max(mags) * 1000.0) if len(mags) else 0.0, 3),
    }
