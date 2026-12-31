# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3 runtime kernels, staged PREVIEW validator & Hand-Sweep Test for v4.0.0 Strand Hair Dynamics."""

import json
import time

import bpy

from ...action_budget import _update_stage
from ...refusal_codes import RefusalError
from ...studio_command_palette import resolve_project_output_dir
from ...ui_shell.receipts import make_error_receipt, make_success_receipt
from ...v300_path_guard import safe_filename
from .attach import attach_curves_to_surface, convert_source_to_curves
from .graph import (
    build_collider_modifier,
    build_hair_dynamics_stack,
    ensure_wind_effector,
    load_local_dynamics_assets,
)
from .journal import journal_hair_dynamics_state
from .math import collider_role_defaults, recommended_max_segment_m, resolve_preset_params
from .measure import inspect_hair_dynamics, read_recipe
from .proxies import analyze_collider, prepare_collider_targets
from .spec import (
    HAIR_CHILD_PUSHOUT_MOD_NAME,
    HAIR_COLLIDER_MOD_NAME,
    HAIR_DYNAMICS_MOD_NAME,
    HAIR_DYNAMICS_PROP,
    HAIR_EFF_COLLECTION_PREFIX,
    validate_staged_hair_dynamics,  # noqa: F401
)


def _maybe_update(context):
    if getattr(context, "track_id", None) is not None and hasattr(context, "collection"):
        _update_stage(context)
    elif getattr(context, "view_layer", None) is not None:
        context.view_layer.update()
    elif getattr(bpy.context, "view_layer", None) is not None:
        bpy.context.view_layer.update()


def _resolve_obj(context, name):
    if not name:
        return None
    scene = getattr(context, "scene", None) or bpy.context.scene
    obj = None
    if isinstance(name, str) and name.startswith("scn:") and hasattr(context, "resolve"):
        try:
            obj = context.resolve(name)
        except Exception:
            obj = None
    if obj is None:
        obj = (getattr(context, "objects", None) or {}).get(name) or (scene.objects.get(name) if scene else None)
    return obj


def _is_linked_or_ro(obj):
    if obj is None:
        return False
    if obj.library is not None:
        return True
    if getattr(obj, "override_library", None) is not None and not getattr(obj, "is_editable", True):
        return True
    data = getattr(obj, "data", None)
    if data is not None and getattr(data, "library", None) is not None:
        return True
    return False


def _infer_surface_object(scene, groom_obj):
    if groom_obj is None or scene is None:
        return None
    if groom_obj.type == "CURVES" and groom_obj.data is not None and groom_obj.data.surface is not None:
        return groom_obj.data.surface
    if groom_obj.parent is not None and groom_obj.parent.type == "MESH":
        return groom_obj.parent
    # Check custom scalp reference property set by Stylized Hair / Mesh-to-Hair
    for key in ("angelo_hair_scalp_ref", "angelo_scalp_object"):
        nm = groom_obj.get(key)
        if isinstance(nm, str) and nm in scene.objects and scene.objects[nm].type == "MESH":
            return scene.objects[nm]
    # Look for a plausibly named Head / Body / Scalp mesh in the same scene
    for o in scene.objects:
        if o.type == "MESH" and o != groom_obj and any(k in o.name.lower() for k in ("head", "scalp", "mannequin", "bust")):
            return o
    return None


def _ensure_effectors_collection(scene, groom_name, existing_name=""):
    col = bpy.data.collections.get(existing_name) if existing_name else None
    if col is None:
        col_name = f"{HAIR_EFF_COLLECTION_PREFIX}{safe_filename(groom_name, fallback='Groom')[:32]}"
        col = bpy.data.collections.get(col_name) or bpy.data.collections.new(col_name)
    if col.name not in scene.collection.children:
        try:
            scene.collection.children.link(col)
        except RuntimeError:
            pass
    return col


def _write_recipe(groom_obj, recipe):
    groom_obj[HAIR_DYNAMICS_PROP] = json.dumps(recipe, sort_keys=True, separators=(",", ":"))


def _remove_collider_entry(eff_col, entry):
    for pnm in entry.get("proxy_objects", ()):
        po = bpy.data.objects.get(pnm)
        if po is None:
            continue
        if entry.get("is_proxy", False):
            old_me = po.data
            old_ngs = [m.node_group for m in po.modifiers if m.type == "NODES" and m.node_group is not None]
            for m in list(po.modifiers):
                po.modifiers.remove(m)
            bpy.data.objects.remove(po, do_unlink=True)
            if old_me is not None and old_me.users == 0:
                bpy.data.meshes.remove(old_me)
            for ng in old_ngs:
                if ng.users == 0 and ng.name.startswith("Angelo_HairCol_"):
                    bpy.data.node_groups.remove(ng)
        else:
            if HAIR_COLLIDER_MOD_NAME in po.modifiers:
                ng = po.modifiers[HAIR_COLLIDER_MOD_NAME].node_group
                po.modifiers.remove(po.modifiers[HAIR_COLLIDER_MOD_NAME])
                if ng is not None and ng.users == 0 and ng.name.startswith("Angelo_HairCol_"):
                    bpy.data.node_groups.remove(ng)
            if eff_col is not None and po.name in eff_col.objects:
                eff_col.objects.unlink(po)


def _add_colliders_internal(scene, groom_obj, recipe, eff_col, assets, col_specs, *, proxy_mode="AUTO"):
    """Add or replace collider entries on ``recipe`` and return ``(added_entries, max_req_substeps)``."""
    fs = int(recipe.get("frame_start") or scene.frame_start)
    fe = int(recipe.get("frame_end") or scene.frame_end)
    existing, added, max_req = list(recipe.get("colliders") or ()), [], 8

    for col_obj, role, margin_override, friction_override, edge_override in col_specs:
        if col_obj == groom_obj:
            continue
        rdef = collider_role_defaults(role)
        kept = []
        for ex in existing:
            if ex.get("source_object") == col_obj.name:
                _remove_collider_entry(eff_col, ex)
            else:
                kept.append(ex)
        existing = kept

        stats = analyze_collider(col_obj, role=rdef["role"], scene=scene, frame_start=fs, frame_end=fe, sample_motion=True)
        max_req = max(max_req, int(stats["required_substeps"]))
        margin_mm = float(margin_override if margin_override is not None else rdef["margin_mm"])
        fric = float(friction_override if friction_override is not None else rdef["friction"])
        edge_c = bool(edge_override if edge_override is not None else rdef["edge_contacts"])

        targets = prepare_collider_targets(scene, col_obj, rdef["role"], eff_col, proxy_mode=proxy_mode)
        if not targets:
            continue
        proxy_names, is_proxy_any = [], False
        for t_obj, is_def, is_px in targets:
            build_collider_modifier(
                t_obj, assets["Collider"], assets["Set Effector"],
                deforming=bool(is_def), edge_contacts=edge_c, margin_m=margin_mm * 0.001, friction=fric,
            )
            proxy_names.append(t_obj.name)
            is_proxy_any = is_proxy_any or is_px

        entry = {
            "source_object": col_obj.name, "role": rdef["role"], "proxy_objects": proxy_names,
            "is_proxy": bool(is_proxy_any), "margin_mm": round(margin_mm, 3), "friction": round(fric, 4),
            "edge_contacts": bool(edge_c), "min_radius_m": stats["min_radius_m"],
            "peak_speed_m_s": stats["peak_speed_m_s"], "required_substeps": stats["required_substeps"],
        }
        existing.append(entry)
        added.append(entry)

    recipe["colliders"] = existing
    return added, max_req


def apply_hair_dynamics_sim(context, operation):
    """Execute ``hair_dynamics_sim`` (SETUP, CONFIGURE, ADD_COLLIDER, REMOVE_COLLIDER, INSPECT, REMOVE)."""
    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    op = str(p.get("operation") or "SETUP").upper()
    scene = getattr(context, "scene", None) or bpy.context.scene
    g_name = str(p.get("groom_object") or "").strip()

    groom_obj = _resolve_obj(context, g_name)
    if groom_obj is None:
        return make_error_receipt(
            "hair_dynamics_sim", "STALE_DEPENDENCY",
            f"Groom object {g_name!r} not found in scene.", field="groom_object",
        )

    if op == "INSPECT":
        return make_success_receipt(
            "hair_dynamics_sim", scene_changed=False, undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details=inspect_hair_dynamics(groom_obj, scene),
        )

    if _is_linked_or_ro(groom_obj):
        return make_error_receipt(
            "hair_dynamics_sim", "READ_ONLY",
            f"Cannot modify linked or read-only groom '{groom_obj.name}'.", field="groom_object",
        )

    # Resolve optional surface and colliders up front so journal captures everything
    surf_obj = _resolve_obj(context, p.get("surface_object")) if p.get("surface_object") else None
    col_objs = []
    if p.get("collider_object"):
        co = _resolve_obj(context, p["collider_object"])
        if co is None:
            return make_error_receipt(
                "hair_dynamics_sim", "STALE_DEPENDENCY",
                f"Collider object {p['collider_object']!r} not found in scene.", field="collider_object",
            )
        col_objs.append(co)
    for cname in (p.get("collider_objects") or ()):
        co = _resolve_obj(context, cname)
        if co is None:
            return make_error_receipt(
                "hair_dynamics_sim", "STALE_DEPENDENCY",
                f"Collider object {cname!r} not found in scene.", field="collider_objects",
            )
        if co not in col_objs:
            col_objs.append(co)

    if op == "BAKE_COSSERAT":
        from ... import ipc_physics_ops
        from ...ipc_physics_bridge import IpcPhysicsError, IpcPhysicsStopped
        journal_hair_dynamics_state(context, groom_obj, surf_obj, col_objs)
        cols = list(col_objs)
        if surf_obj is not None and surf_obj not in cols:
            cols.append(surf_obj)
        wind_v = tuple(p.get("wind") or (0.0, 0.0, 0.0))
        try:
            c_res = ipc_physics_ops.run_ipc_cosserat_hair(
                groom_obj,
                scene,
                colliders=cols,
                fibre_preset=p.get("fibre_preset") or p.get("preset") or "HUMAN_HAIR",
                hold_groom=float(p.get("hold_groom", 0.65)),
                frames=int(p.get("frames", 24)),
                start_frame=(p.get("frame_start") if p.get("frame_start") is not None else p.get("start_frame")),
                wind=wind_v,
                gap_mm=float(p.get("margin_mm") or 1.0),
                bake_animation=True,
                view_layer=getattr(context, "view_layer", None),
                airflow=p.get("airflow"),
                track_id=getattr(context, "track_id", None),
                resolver=getattr(context, "resolve", None),
            )
        except (ValueError, IpcPhysicsError, IpcPhysicsStopped) as err:
            return make_error_receipt("hair_dynamics_sim", "VALIDATION", str(err), field="groom_object")
        air_st = c_res.pop("_air_cache_stage", None) if isinstance(c_res, dict) else None
        if air_st and getattr(context, "track_id", None) is not None and hasattr(context, "extras"):
            context.extras["v300_staged_airflow_cache"] = air_st
            context.extras.setdefault("v300_multiphysics_commits", []).append({"rigids": [], "cloths": [], "strands": [], "airflow_cache_stage": air_st})
        _maybe_update(context)
        return make_success_receipt(
            "hair_dynamics_sim",
            changed=[{"name": groom_obj.name, "type": "OBJECT"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details=c_res,
        )

    if op == "REMOVE":
        recipe = read_recipe(groom_obj)
        journal_hair_dynamics_state(context, groom_obj, surf_obj, col_objs)
        eff_col = bpy.data.collections.get((recipe or {}).get("effectors_collection", ""))
        if recipe:
            for entry in list(recipe.get("colliders") or ()):
                _remove_collider_entry(eff_col, entry)
        # Remove wind object if present
        if eff_col is not None:
            for o in list(eff_col.objects):
                if o.get("angelo_hair_wind_for") == groom_obj.name:
                    old_me = o.data
                    for m in list(o.modifiers):
                        o.modifiers.remove(m)
                    bpy.data.objects.remove(o, do_unlink=True)
                    if old_me is not None and old_me.users == 0:
                        bpy.data.meshes.remove(old_me)
        for mname in (HAIR_CHILD_PUSHOUT_MOD_NAME, HAIR_DYNAMICS_MOD_NAME):
            m = groom_obj.modifiers.get(mname)
            if m is not None:
                ng = m.node_group
                groom_obj.modifiers.remove(m)
                if ng is not None and ng.users == 0 and ng.name.startswith("Angelo_HairChildPushout_"):
                    bpy.data.node_groups.remove(ng)
        if eff_col is not None and len(eff_col.objects) == 0:
            bpy.data.collections.remove(eff_col)
        if HAIR_DYNAMICS_PROP in groom_obj:
            del groom_obj[HAIR_DYNAMICS_PROP]
        _maybe_update(context)
        return make_success_receipt(
            "hair_dynamics_sim",
            changed=[{"name": groom_obj.name, "type": "OBJECT"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details={"removed": True, "groom_object": groom_obj.name},
        )

    if op == "SETUP":
        if surf_obj is None:
            surf_obj = _infer_surface_object(scene, groom_obj)
        if surf_obj is not None and _is_linked_or_ro(surf_obj):
            return make_error_receipt(
                "hair_dynamics_sim", "READ_ONLY",
                f"Cannot attach Hair Dynamics to linked/read-only scalp surface '{surf_obj.name}'.",
                field="surface_object",
            )
        journal_hair_dynamics_state(context, groom_obj, surf_obj, col_objs)

        # Convert CURVE or Particle Hair MESH into CURVES when convert_input is True
        conv_info = {"converted": False, "source_type": groom_obj.type}
        if groom_obj.type != "CURVES":
            if not bool(p.get("convert_input", True)):
                return make_error_receipt(
                    "hair_dynamics_sim", "VALIDATION",
                    f"Groom '{groom_obj.name}' has type {groom_obj.type!r}; pass convert_input=True to convert to CURVES.",
                    field="groom_object",
                )
            try:
                groom_obj, conv_info = convert_source_to_curves(scene, groom_obj)
            except RefusalError as exc:
                suggested = None
                if "hair_physics_rig" in str(exc):
                    suggested = {"kind": "hair_physics_rig", "target": g_name, "parameters": {}}
                return make_error_receipt(
                    "hair_dynamics_sim", exc.code, str(exc), field="groom_object", suggested_call=suggested,
                )
            if surf_obj is None and conv_info.get("inferred_surface"):
                surf_obj = scene.objects.get(conv_info["inferred_surface"])

        assets = load_local_dynamics_assets()
        eff_col = _ensure_effectors_collection(scene, groom_obj.name)

        # Optional resampling for thin-finger edge contact accuracy
        max_seg_m = None
        if bool(p.get("resample_for_fingers", False)) or str(p.get("collider_role", "")).upper() == "HAND":
            max_seg_m = recommended_max_segment_m(0.008)

        attach_info = None
        if surf_obj is not None and surf_obj.type == "MESH":
            attach_info = attach_curves_to_surface(
                groom_obj, surf_obj, assets["Capture Rest Geometry"],
                snap_roots=True, max_seg_m=max_seg_m,
            )

        fs = int(p.get("frame_start") if p.get("frame_start") is not None else scene.frame_start)
        fe = int(p.get("frame_end") if p.get("frame_end") is not None else scene.frame_end)
        recipe = {
            "version": 1, "groom_object": groom_obj.name,
            "surface_object": surf_obj.name if surf_obj is not None else "",
            "effectors_collection": eff_col.name, "frame_start": fs, "frame_end": fe,
            "colliders": [], "baked_hash": "",
        }
        role_u = str(p.get("collider_role") or "BODY").upper()
        col_specs = [(co, role_u, p.get("margin_mm"), p.get("friction"), p.get("edge_contacts")) for co in col_objs]
        _added_cols, max_req_sub = _add_colliders_internal(
            scene, groom_obj, recipe, eff_col, assets, col_specs, proxy_mode=str(p.get("proxy_mode") or "AUTO"),
        )
        if surf_obj is not None:
            s_stats = analyze_collider(surf_obj, role="HEAD", scene=scene, frame_start=fs, frame_end=fe, sample_motion=True)
            max_req_sub = max(max_req_sub, int(s_stats["required_substeps"]))

        cfg = resolve_preset_params(preset=p.get("preset", "NATURAL"), quality=p.get("quality", "GOOD"), overrides=p, required_sub=max_req_sub)
        recipe["preset"], recipe["quality"], recipe["params"] = cfg["preset"], cfg["quality"], cfg
        ensure_wind_effector(scene, eff_col, groom_obj.name, cfg["wind"], assets["Custom Force"], assets["Set Effector"])
        build_hair_dynamics_stack(groom_obj, assets["Hair Dynamics"], eff_col, cfg)
        _write_recipe(groom_obj, recipe)
        _maybe_update(context)

        cache_out = resolve_project_output_dir(f"Exports/SimCache/hair/{safe_filename(groom_obj.name, fallback='Groom')}")
        insp = inspect_hair_dynamics(groom_obj, scene)
        insp["conversion"], insp["attachment"] = conv_info, attach_info
        insp["suggested_job"] = {"kind": "BAKE_SIMULATION", "target": groom_obj.name, "output": cache_out}
        return make_success_receipt(
            "hair_dynamics_sim", changed=[{"name": groom_obj.name, "type": "OBJECT"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0, details=insp,
        )

    # Operations requiring an existing SETUP
    recipe = read_recipe(groom_obj)
    if recipe is None or groom_obj.modifiers.get(HAIR_DYNAMICS_MOD_NAME) is None:
        return make_error_receipt(
            "hair_dynamics_sim", "NOT_CONFIGURED",
            f"Run hair_dynamics_sim SETUP on '{groom_obj.name}' before {op}.",
            field="groom_object",
            suggested_call={"kind": "hair_dynamics_sim", "parameters": {"operation": "SETUP", "groom_object": groom_obj.name}},
        )

    journal_hair_dynamics_state(context, groom_obj, surf_obj, col_objs)
    assets = load_local_dynamics_assets()
    eff_col = _ensure_effectors_collection(scene, groom_obj.name, recipe.get("effectors_collection", ""))
    recipe["effectors_collection"] = eff_col.name

    if op == "ADD_COLLIDER":
        if not col_objs:
            return make_error_receipt(
                "hair_dynamics_sim", "VALIDATION",
                "ADD_COLLIDER requires collider_object or collider_objects.", field="collider_object",
            )
        role_u = str(p.get("collider_role") or "BODY").upper()
        col_specs = [
            (co, role_u, p.get("margin_mm"), p.get("friction"), p.get("edge_contacts"))
            for co in col_objs
        ]
        _added, max_req = _add_colliders_internal(
            scene, groom_obj, recipe, eff_col, assets, col_specs,
            proxy_mode=str(p.get("proxy_mode") or "AUTO"),
        )
        cur_cfg = dict(recipe.get("params") or {})
        if cur_cfg.get("substeps_auto", True) and max_req > int(cur_cfg.get("substeps", 8)):
            cur_cfg["substeps"] = min(64, int(max_req))
        if role_u == "HAND":
            cur_cfg["edge_contacts"] = True
        recipe["params"] = cur_cfg
        build_hair_dynamics_stack(groom_obj, assets["Hair Dynamics"], eff_col, cur_cfg)
        _write_recipe(groom_obj, recipe)
        _maybe_update(context)
        return make_success_receipt(
            "hair_dynamics_sim",
            changed=[{"name": groom_obj.name, "type": "OBJECT"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details=inspect_hair_dynamics(groom_obj, scene),
        )

    if op == "REMOVE_COLLIDER":
        rem_names = {co.name for co in col_objs}
        if not rem_names:
            return make_error_receipt(
                "hair_dynamics_sim", "VALIDATION",
                "REMOVE_COLLIDER requires collider_object or collider_objects.", field="collider_object",
            )
        kept = []
        removed = []
        for ex in list(recipe.get("colliders") or ()):
            if ex.get("source_object") in rem_names or any(pn in rem_names for pn in ex.get("proxy_objects", ())):
                _remove_collider_entry(eff_col, ex)
                removed.append(ex.get("source_object"))
            else:
                kept.append(ex)
        recipe["colliders"] = kept
        cur_cfg = dict(recipe.get("params") or {})
        build_hair_dynamics_stack(groom_obj, assets["Hair Dynamics"], eff_col, cur_cfg)
        _write_recipe(groom_obj, recipe)
        _maybe_update(context)
        insp = inspect_hair_dynamics(groom_obj, scene)
        insp["removed_colliders"] = removed
        return make_success_receipt(
            "hair_dynamics_sim", changed=[{"name": groom_obj.name, "type": "OBJECT"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0, details=insp,
        )

    if op == "CONFIGURE":
        if p.get("frame_start") is not None:
            recipe["frame_start"] = int(p["frame_start"])
        if p.get("frame_end") is not None:
            recipe["frame_end"] = int(p["frame_end"])
        req_sub = max([8] + [int(c.get("required_substeps", 8)) for c in recipe.get("colliders", ())])
        merged_overrides = dict(recipe.get("params") or {})
        if p.get("preset") != recipe.get("preset") or p.get("quality") != recipe.get("quality"):
            merged_overrides = {k: v for k, v in p.items() if v is not None}
        else:
            merged_overrides.update({k: v for k, v in p.items() if v is not None})
        cfg = resolve_preset_params(
            preset=p.get("preset") or recipe.get("preset", "NATURAL"),
            quality=p.get("quality") or recipe.get("quality", "GOOD"),
            overrides=merged_overrides, required_sub=req_sub,
        )
        recipe.update({"preset": cfg["preset"], "quality": cfg["quality"], "params": cfg})
        ensure_wind_effector(scene, eff_col, groom_obj.name, cfg["wind"], assets["Custom Force"], assets["Set Effector"])
        build_hair_dynamics_stack(groom_obj, assets["Hair Dynamics"], eff_col, cfg)
        _write_recipe(groom_obj, recipe)
        _maybe_update(context)
        insp = inspect_hair_dynamics(groom_obj, scene)
        cache_out = resolve_project_output_dir(f"Exports/SimCache/hair/{safe_filename(groom_obj.name, fallback='Groom')}")
        insp["suggested_job"] = {"kind": "BAKE_SIMULATION", "target": groom_obj.name, "output": cache_out}
        return make_success_receipt(
            "hair_dynamics_sim", changed=[{"name": groom_obj.name, "type": "OBJECT"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0, details=insp,
        )

    return make_error_receipt("hair_dynamics_sim", "UNSUPPORTED_OP", f"Unknown hair_dynamics_sim operation: {op}", field="operation")


from .bake import bake_hair_dynamics_to_sim_cache, build_hand_sweep_demo_fixture  # noqa: F401