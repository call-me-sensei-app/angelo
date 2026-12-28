# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3 runtime operations for Procedural Fracture & Edge Damage Studio.

Handles verified asset loading, evaluated-prefix manifold checks, transactional Apply/Update/Reseed/Remove,
viewport-scoped Manual 3D gizmo activation, and staged ``angelo_scene_program`` dispatch/commit hooks.
"""

import math
import os
import time
import bpy

from . import fracture_damage_bake as fbake
from . import fracture_damage_materials as fmats
from . import fracture_damage_spec as spec
from .action_budget import _update_stage
from .engine_asset_ops import get_gn_input, set_gn_input
from .refusal_codes import RefusalError


def _asset_blend_path():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), spec.ASSET_REL_PATH)


def find_fracture_modifier(obj):
    if obj is None or not hasattr(obj, "modifiers"):
        return None
    for mod in obj.modifiers:
        if mod.type == "NODES" and mod.node_group is not None and mod.node_group.get(spec.TAG_KEY) == 1:
            return mod
    return None


def _local_bbox_dims_and_center(obj):
    verts = obj.data.vertices
    if not verts:
        return (2.0, 2.0, 2.0), (0.0, 0.0, 0.0)
    xs, ys, zs = [v.co.x for v in verts], [v.co.y for v in verts], [v.co.z for v in verts]
    lo, hi = (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))
    return (max(1e-5, hi[0] - lo[0]), max(1e-5, hi[1] - lo[1]), max(1e-5, hi[2] - lo[2])), (
        (lo[0] + hi[0]) * 0.5, (lo[1] + hi[1]) * 0.5, (lo[2] + hi[2]) * 0.5)


def _has_upstream_solidify(obj, fracture_mod=None):
    for mod in obj.modifiers:
        if fracture_mod is not None and mod is fracture_mod:
            break
        if mod.type == "SOLIDIFY" and mod.show_viewport:
            return mod
    return None


def _has_upstream_geometry_mods(obj, fracture_mod=None):
    for mod in obj.modifiers:
        if fracture_mod is not None and mod is fracture_mod:
            break
        if mod.show_viewport and mod.type in ("MIRROR", "SOLIDIFY", "REMESH", "SKIN", "SCREW", "SUBSURF", "BEVEL", "WELD", "BOOLEAN"):
            return True
    return False


def inspect_mesh_manifold(obj, *, use_cache=False, include_upstream_mods=True):
    from .fracture_damage_stage import inspect_mesh_manifold as _inspect
    return _inspect(obj, use_cache=use_cache, include_upstream_mods=include_upstream_mods)


def clear_manifold_cache():
    from .fracture_damage_stage import clear_manifold_cache as _clear
    _clear()


def ensure_node_group(stage_context=None, existing_mod=None):
    """Load/deduplicate verified ``Angelo Fracture & Edge Damage`` node group with strict stage isolation."""
    if existing_mod is not None and existing_mod.node_group is not None:
        ok, _, detail = spec.verify_fracture_node_group(existing_mod.node_group)
        if ok:
            return existing_mod.node_group
        raise RefusalError(f"Existing fracture node group failed integrity check ({detail}).", code="UNSUPPORTED")

    if stage_context is None:
        for ng in bpy.data.node_groups:
            if ng.get(spec.TAG_KEY) == 1:
                ok, _, _ = spec.verify_fracture_node_group(ng)
                if ok:
                    return ng

    blend_path = _asset_blend_path()
    if not os.path.isfile(blend_path):
        raise RefusalError(f"Bundled fracture asset missing at {blend_path}.", code="UNSUPPORTED")

    before_ptrs = {ng.as_pointer() for ng in bpy.data.node_groups}
    loaded_root = None
    with bpy.data.libraries.load(blend_path, link=False) as (data_from, data_to):
        if spec.TOP_NODE_GROUP_NAME not in data_from.node_groups:
            raise RefusalError(f"Node group '{spec.TOP_NODE_GROUP_NAME}' not found in {blend_path}.", code="UNSUPPORTED")
        data_to.node_groups = [spec.TOP_NODE_GROUP_NAME]
    if data_to.node_groups:
        loaded_root = data_to.node_groups[0]

    new_groups = [ng for ng in bpy.data.node_groups if ng.as_pointer() not in before_ptrs]
    if stage_context is not None:
        for ng in new_groups:
            stage_context.track_id(ng)

    if loaded_root is None:
        for ng in new_groups:
            if ng.get(spec.TAG_KEY) == 1:
                loaded_root = ng
                break
    ok, _, detail = spec.verify_fracture_node_group(loaded_root)
    if not ok:
        for ng in new_groups:
            try:
                if ng.name in bpy.data.node_groups:
                    bpy.data.node_groups.remove(ng, do_unlink=True)
            except Exception:
                pass
        raise RefusalError(f"Loaded fracture asset failed Merkle integrity check ({detail}).", code="UNSUPPORTED")
    return loaded_root


def read_modifier_state(obj):
    """Read current Fracture & Edge Damage modifier inputs and inferred material style."""
    out = dict(spec.DEFAULT_PARAMS)
    mod = find_fracture_modifier(obj)
    if mod is None:
        return out
    for key, sid, kind in spec.SOCKET_SPECS:
        val = get_gn_input(mod, sid, None)
        if val is None:
            continue
        if kind == "bool":
            out[key] = bool(val)
        elif kind == "int":
            out[key] = int(val)
        elif kind == "float":
            out[key] = float(val)
        elif kind == "menu":
            out[key] = spec.INDEX_TO_METHOD.get(int(val), "AUTO") if isinstance(val, int) else str(val).upper()
        elif kind == "vec3":
            seq = list(val.to_list()) if hasattr(val, "to_list") else list(val)
            out[key] = [float(seq[i]) for i in range(3)]
        elif kind == "euler_deg":
            seq = list(val.to_list()) if hasattr(val, "to_list") else list(val)
            out[key] = [round(math.degrees(float(seq[i])), 4) for i in range(3)]

    out["material_style"] = fmats.infer_material_style(
        obj, int(out["interior_material_slot"]), int(out["edge_damage_material_slot"]),
    )
    sol = _has_upstream_solidify(obj, mod)
    out["auto_solidify"] = sol is not None
    if sol is not None:
        out["solidify_thickness"] = round(float(sol.thickness), 4)
    out["finish_normals"] = any(m.type == "WEIGHTED_NORMAL" and m.name == spec.WEIGHTED_NORMAL_MODIFIER_NAME for m in obj.modifiers)
    return out


def _write_socket_value(mod, key, val):
    sid, kind = spec.PARAM_TO_SOCKET[key]
    if kind == "bool":
        v = bool(val)
    elif kind == "int":
        v = int(val)
    elif kind == "float":
        v = float(val)
    elif kind == "menu":
        v = spec.METHOD_MENU_INDEX.get(str(val).upper(), 1)
    elif kind == "vec3":
        v = tuple(float(x) for x in val[:3])
    elif kind == "euler_deg":
        v = tuple(math.radians(float(x)) for x in val[:3])
    else:
        return False
    set_gn_input(mod, sid, v)
    return True


def _set_modifier_active_and_gizmo(obj, mod, *, enable_gizmo=False):
    from .fracture_damage_stage import set_modifier_active_and_gizmo
    return set_modifier_active_and_gizmo(obj, mod, enable_gizmo=enable_gizmo)


def _place_modifier_before(obj, mod, target_mod):
    idx_mod, idx_tgt = list(obj.modifiers).index(mod), list(obj.modifiers).index(target_mod)
    if idx_mod > idx_tgt:
        try:
            obj.modifiers.move(idx_mod, idx_tgt)
        except Exception:
            pass


def _count_evaluated_stats(obj, depsgraph):
    from .fracture_damage_stage import count_evaluated_stats
    return count_evaluated_stats(obj, depsgraph)


def _cut_plane_world(obj, cut_pos, cut_rot_deg):
    from .fracture_damage_stage import cut_plane_world
    return cut_plane_world(obj, cut_pos, cut_rot_deg)


def _remove_fracture_stack(obj):
    removed = []
    fmod = find_fracture_modifier(obj)
    popped_slots = fmats.cleanup_owned_material_slots(obj, fmod) if fmod is not None else []
    for m in list(obj.modifiers):
        if m is fmod or m.name in (spec.SOLIDIFY_MODIFIER_NAME, spec.WEIGHTED_NORMAL_MODIFIER_NAME):
            removed.append(m.name)
            obj.modifiers.remove(m)
    if spec.LAST_ISLANDS_KEY in obj:
        del obj[spec.LAST_ISLANDS_KEY]
    clear_manifold_cache()
    return {"object": obj.name, "operation": "REMOVE", "removed_modifiers": removed, "removed_material_slots": popped_slots}


def run_fracture_edge_damage(obj, params=None, *, stage_context=None, target_handle=None, activate_gizmo=True):
    """Apply, update, reseed, or remove Fracture & Edge Damage on ``obj`` transactionally."""
    t0 = time.perf_counter()
    if obj is None or obj.type != "MESH" or obj.data is None:
        raise RefusalError("fracture_edge_damage requires a mesh object.", code="VALIDATION")
    if obj.library is not None or obj.data.library is not None or getattr(obj, "override_library", None) is not None:
        raise RefusalError(
            f"LINKED_DATA: '{obj.name}' is linked or library-overridden; make object & mesh data local first.",
            code="VALIDATION",
        )

    p = dict(params or {})
    op = str(p.get("operation", "APPLY") or "APPLY").upper()
    if op == "REMOVE":
        return _remove_fracture_stack(obj)

    existing_mod = find_fracture_modifier(obj)
    if op in ("UPDATE", "RESEED") and existing_mod is None:
        raise RefusalError(
            f"NO_FRACTURE_MODIFIER: '{obj.name}' has no Fracture & Edge Damage modifier to {op.lower()}. "
            "Retry with operation='APPLY'.",
            code="VALIDATION",
        )

    existing_state = read_modifier_state(obj) if existing_mod is not None else None
    local_dims, local_ctr = _local_bbox_dims_and_center(obj)
    resolved = spec.resolve_fracture_params(p, existing_state=existing_state, local_bbox_center=local_ctr)
    if op == "RESEED":
        if p.get("seed") is None:
            resolved["seed"] = int(resolved.get("seed", 0)) + 1
        if p.get("edge_seed") is None and resolved.get("edge_damage"):
            resolved["edge_seed"] = int(resolved.get("edge_seed", 0)) + 1

    explicit_keys = {k for k, v in p.items() if v is not None and k not in ("operation", "preset", "reset")}
    if op == "RESEED":
        explicit_keys.update({"seed", "edge_seed"})

    # 1. Evaluated-prefix manifold validation (accepts Mirror-closed half-meshes!)
    base_info = inspect_mesh_manifold(obj, include_upstream_mods=True)
    up_sol = _has_upstream_solidify(obj, existing_mod)
    sol_thickness = None
    if not base_info["is_manifold"] and not resolved["auto_solidify"] and up_sol is None:
        raise RefusalError(
            f"NOT_MANIFOLD: '{obj.name}' has {base_info['boundary_edges']} boundary and "
            f"{base_info['non_manifold_edges']} non-manifold edges. Retry with auto_solidify=True, close holes first, "
            f"or use weathering_ops(operation='SHELL_DECAY') for non-manifold thin-shell dents and rust erosion.",
            code="VALIDATION",
        )
    if resolved["auto_solidify"] or up_sol is not None:
        min_d = min(d for d in local_dims if d > 1e-5)
        sol_thickness = max(float(resolved["solidify_thickness"]), min_d * 0.05)

    # 2. Scale-aware parameter adaptation & prospective workload budget BEFORE any deps.update()!
    resolved, adjustments, warnings = spec.adapt_params_to_extent(
        resolved, local_dims, explicit_keys=explicit_keys, solidify_thickness=sol_thickness,
    )
    est_work = spec.estimate_fracture_work(
        enable_fracture=resolved["enable_fracture"],
        method=resolved["method"],
        iterations=resolved["iterations"],
        resolution=resolved["resolution"],
        edge_damage=resolved["edge_damage"],
        voxel_size=resolved["voxel_size"],
        edge_subdivisions=resolved["edge_subdivisions"],
        base_verts=base_info["verts"],
    )
    if est_work > spec.MAX_FRACTURE_WORK:
        raise RefusalError(
            f"BUDGET_EXCEEDED: Estimated fracture work ({est_work:,}) exceeds limit ({spec.MAX_FRACTURE_WORK:,}). "
            "Reduce iterations, resolution, or edge_subdivisions, or raise voxel_size.",
            code="LIMIT_EXCEEDED",
        )

    # Check non-uniform scale warning
    sx, sy, sz = (abs(float(c)) for c in obj.scale)
    if min(sx, sy, sz) < 1e-6:
        raise RefusalError(f"'{obj.name}' has zero scale ({list(obj.scale)}); apply a positive scale first.", code="VALIDATION")
    if max(sx, sy, sz) / min(sx, sy, sz) > 1.75:
        warnings.append(f"Unapplied non-uniform scale {[round(c, 2) for c in obj.scale]} may stretch procedural noise/chips; consider Apply Scale.")

    # Direct artist transaction snapshot so exceptions leave zero partial mutations (fixes Codex P0-12!)
    direct_snap = None
    if stage_context is None:
        direct_snap = {
            "had_mod": existing_mod is not None,
            "prev_state": dict(existing_state) if existing_state is not None else None,
            "prev_mats": [(slot.link, slot.material) for slot in obj.material_slots],
            "prev_mods": [m.name for m in obj.modifiers],
            "created_mats": [],
        }

    try:
        ng = ensure_node_group(stage_context=stage_context, existing_mod=existing_mod)
        mod = existing_mod
        if mod is None:
            mod = obj.modifiers.new(spec.MODIFIER_NAME, "NODES")
            mod.node_group = ng
        mod.show_viewport = True

        # Optional pre-fracture Solidify for open meshes
        if resolved["auto_solidify"]:
            sol = obj.modifiers.get(spec.SOLIDIFY_MODIFIER_NAME)
            if sol is None or sol.type != "SOLIDIFY":
                sol = obj.modifiers.new(spec.SOLIDIFY_MODIFIER_NAME, "SOLIDIFY")
            sol.thickness = float(sol_thickness)
            sol.offset = -1.0
            sol.use_even_offset = True
            sol.use_rim = True
            _place_modifier_before(obj, sol, mod)
            if not base_info["is_manifold"]:
                warnings.append(f"Inserted pre-fracture Solidify ({sol_thickness:.3f}m) to close open mesh.")

        # Safe, non-clobbering material slots (skip mutating mats on UPDATE/RESEED unless explicitly requested!)
        mat_changed = (
            op == "APPLY"
            or existing_mod is None
            or any(k in explicit_keys for k in ("material_style", "interior_material", "edge_damage_material",
                                                "interior_material_slot", "edge_damage_material_slot", "edge_damage"))
            or ("preset" in p and p["preset"] not in (None, "CUSTOM"))
        )
        if mat_changed:
            mat_res = fmats.assign_fracture_materials(
                obj, mod, resolved, explicit_keys=explicit_keys,
                stage_context=stage_context, target_handle=target_handle,
            )
            if direct_snap is not None:
                direct_snap["created_mats"].extend(mat_res["created_materials"])
            resolved["interior_material_slot"] = mat_res["interior_slot"]
            resolved["edge_damage_material_slot"] = mat_res["edge_slot"]
        else:
            mat_res = {
                "interior_slot": int(resolved["interior_material_slot"]),
                "edge_slot": int(resolved["edge_damage_material_slot"]),
                "interior_material": (m.name if (m := fmats.read_slot_material(obj, int(resolved["interior_material_slot"]))) else None),
                "edge_material": (m.name if (m := fmats.read_slot_material(obj, int(resolved["edge_damage_material_slot"]))) else None),
                "overwrote_slots": [],
            }

        # Write sockets: minimal diff on UPDATE/RESEED so untouched gizmos/sockets stay bit-identical!
        keys_to_write = [k for k, _, _ in spec.SOCKET_SPECS]
        if existing_mod is not None and op in ("UPDATE", "RESEED") and not p.get("reset") and p.get("preset") in (None, "CUSTOM"):
            adj_keys = {a["param"] for a in adjustments}
            changed = set(explicit_keys) | adj_keys | {"interior_material_slot", "edge_damage_material_slot"}
            if "chip_depth" in explicit_keys:
                changed.add("damage_depth")
            if "cut_orientation" in explicit_keys:
                changed.add("cut_rotation_deg")
            if "cut_center" in explicit_keys:
                changed.add("cut_position")
            keys_to_write = [k for k in keys_to_write if k in changed]

        written_sids = []
        for key in keys_to_write:
            if _write_socket_value(mod, key, resolved[key]):
                written_sids.append(spec.PARAM_TO_SOCKET[key][0])

        # Optional post-fracture WeightedNormal finish
        wn = obj.modifiers.get(spec.WEIGHTED_NORMAL_MODIFIER_NAME)
        if resolved["finish_normals"]:
            if wn is None or wn.type != "WEIGHTED_NORMAL":
                wn = obj.modifiers.new(spec.WEIGHTED_NORMAL_MODIFIER_NAME, "WEIGHTED_NORMAL")
            wn.keep_sharp = True
            idx_wn = list(obj.modifiers).index(wn)
            if idx_wn < len(obj.modifiers) - 1:
                try:
                    obj.modifiers.move(idx_wn, len(obj.modifiers) - 1)
                except Exception:
                    pass
        elif wn is not None:
            obj.modifiers.remove(wn)

        # Keep fracture modifier active (critical for Manual 3D gizmo!)
        want_gizmo = bool(activate_gizmo and resolved["enable_fracture"] and resolved["method"] == "MANUAL")
        gizmo_info = _set_modifier_active_and_gizmo(obj, mod, enable_gizmo=want_gizmo)
        if gizmo_info["overlays_hidden"]:
            warnings.append("Viewport Overlays are hidden; enable Overlays to see the Manual 3D cut-plane gizmo.")

        obj.update_tag()
        if stage_context is not None:
            _update_stage(stage_context)
            deps = stage_context.view_layer.depsgraph
        else:
            deps = bpy.context.evaluated_depsgraph_get()
            deps.update()

        ev_stats = _count_evaluated_stats(obj, deps)
        if ev_stats["verts"] == 0 or ev_stats["faces"] == 0:
            raise RefusalError(
                f"EMPTY_RESULT: fracture_edge_damage produced empty geometry on '{obj.name}' "
                "(check manifold closure, chip_depth, or debug_delete_height).",
                code="VALIDATION",
            )
        if resolved["enable_fracture"] and resolved["method"] == "MANUAL" and ev_stats["islands"] == 1:
            warnings.append("Manual cut plane produced 1 island; cut_position may miss the mesh bounds.")

        obj[spec.LAST_ISLANDS_KEY] = int(ev_stats["islands"])
        if stage_context is not None and target_handle is not None:
            stage_context.extras.setdefault("v330_fracture_keep_handles", []).append(target_handle)
            if written_sids:
                gn_map = stage_context.extras.setdefault("v330_gn_inputs", {})
                prev_sids = list((gn_map.get(target_handle, {}).get(mod.name) or {}).get("sids") or ())
                merged = list(dict.fromkeys(prev_sids + list(written_sids)))
                gn_map.setdefault(target_handle, {})[mod.name] = {"sids": merged}
            if resolved["enable_fracture"] and resolved["method"] == "MANUAL":
                stage_context.extras.setdefault("v330_fracture_manual_handles", []).append(target_handle)
        clear_manifold_cache()

        eval_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        return {
            "object": obj.name, "operation": op,
            "preset": str(p.get("preset") or ("CUSTOM" if op in ("UPDATE", "RESEED") else "CONCRETE_BLOCK")).upper(),
            "modifier": mod.name, "node_group": mod.node_group.name,
            "enable_fracture": resolved["enable_fracture"], "method": resolved["method"],
            "seed": resolved["seed"], "edge_seed": resolved["edge_seed"],
            "interior_detail": resolved["interior_detail"], "edge_damage": resolved["edge_damage"],
            "voxel_size": resolved["voxel_size"], "auto_solidify": resolved["auto_solidify"],
            "finish_normals": resolved["finish_normals"],
            "interior_material": mat_res["interior_material"], "edge_damage_material": mat_res["edge_material"],
            "material_slots": {"exterior": 0, "interior": mat_res["interior_slot"], "edge": mat_res["edge_slot"]},
            "overwrote_slots": mat_res["overwrote_slots"],
            "materials": [s.material.name.replace("__angelo_stage_ref_", "").replace("__angelo_stage_", "") if s.material else None for s in obj.material_slots],
            "base": {"vertices": base_info["verts"], "faces": base_info["faces"],
                     "boundary_edges": base_info["boundary_edges"], "non_manifold_edges": base_info["non_manifold_edges"]},
            "evaluated": {"vertices": ev_stats["verts"], "faces": ev_stats["faces"],
                          "islands": ev_stats["islands"], "watertight": ev_stats["watertight"]},
            "effective": {
                "method": resolved["method"], "iterations": resolved["iterations"], "resolution": resolved["resolution"],
                "voxel_size": resolved["voxel_size"], "damage_depth": resolved["damage_depth"],
                "chip_depth": round(max(0.0, -float(resolved["damage_depth"])), 5),
                "material_style": resolved["material_style"],
                "interior_material_slot": mat_res["interior_slot"], "edge_damage_material_slot": mat_res["edge_slot"],
            },
            "cut_world": _cut_plane_world(obj, resolved["cut_position"], resolved["cut_rotation_deg"]) if resolved["method"] == "MANUAL" else None,
            "adjustments": adjustments, "warnings": warnings, "eval_ms": eval_ms,
            "verts": ev_stats["verts"], "faces": ev_stats["faces"], "islands": ev_stats["islands"],
            "watertight": ev_stats["watertight"], "boundary_edges": base_info["boundary_edges"],
            "non_manifold_edges": base_info["non_manifold_edges"], "written_sids": written_sids,
        }
    except Exception:
        if direct_snap is not None:
            _restore_direct_snapshot(obj, direct_snap)
        raise


def _restore_direct_snapshot(obj, snap):
    for m in list(obj.modifiers):
        if m.name not in snap["prev_mods"]:
            try:
                obj.modifiers.remove(m)
            except Exception:
                pass
    if snap["had_mod"] and snap["prev_state"] is not None:
        m_back = find_fracture_modifier(obj)
        if m_back is not None:
            for k, _, _ in spec.SOCKET_SPECS:
                _write_socket_value(m_back, k, snap["prev_state"][k])
    while len(obj.data.materials) > len(snap["prev_mats"]):
        obj.data.materials.pop()
    for idx, (lnk, mt) in enumerate(snap["prev_mats"]):
        if idx < len(obj.material_slots):
            obj.material_slots[idx].link, obj.material_slots[idx].material = lnk, mt
    for cm in snap["created_mats"]:
        try:
            if cm.name in bpy.data.materials and cm.users == 0:
                bpy.data.materials.remove(cm)
        except Exception:
            pass


def run_fracture_bake_shards(obj, params=None, *, stage_context=None, target_handle=None, direct_ui=False):
    """Delegate shard baking to ``fracture_damage_bake`` (re-exported for callers/tests)."""
    return fbake.run_fracture_bake_shards(
        obj, params, stage_context=stage_context, target_handle=target_handle, direct_ui=direct_ui,
    )


def commit_v330_fracture_effects(stage, live_scene, resolve_live, field_journal, undo_journal, keep_roots):
    from .fracture_damage_stage import commit_v330_fracture_effects as _commit
    return _commit(stage, live_scene, resolve_live, field_journal, undo_journal, keep_roots)


def apply_fracture_damage_op(context, obj, operation):
    from .fracture_damage_stage import apply_fracture_damage_op as _apply
    return _apply(context, obj, operation)
