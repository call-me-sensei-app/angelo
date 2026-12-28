# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Single-source-of-truth Time-of-Day relighting rig (C Simple Expression drivers, Steps 25-26).

Drives Sun elevation/azimuth, ``Light.temperature`` (5800 K -> 2350 K), ``Light.energy``,
``AngeloPainterlyEnv`` shader values, and the ``Angelo Painterly Paper`` compositor effect's
``Time Of Day`` input from ``scene["angelo_painterly_tod"]`` in ``[0, 1]`` using pure Blender C
Simple Expressions (``driver.is_simple_expression == True``, works with Auto-Run Python disabled!).
"""

from __future__ import annotations

import math

try:
    import bpy
except ImportError:
    bpy = None

from .._shared.compositor_stack import find_owned_effect, remove_effect_drivers
from .math_layout import tod_lighting_params
from .shaders import ensure_painterly_env_group, env_group_name_for_scene
from .spec import (
    PAINTERLY_PAPER_EFFECT_NAME,
    PAINTERLY_SHELL_PROP,
    PAINTERLY_SKIN_MOD_NAME,
    PAINTERLY_STUDIO_TAG,
    PAINTERLY_SUN_NAME,
    PAINTERLY_TOD_PROP,
)


def _add_scene_prop_driver(target_id, data_path: str, index: int, scene, expr: str, *, prop_name: str = PAINTERLY_TOD_PROP):
    """Attach a guaranteed C Simple Expression driver referencing ``scene[prop_name]``."""
    try:
        target_id.driver_remove(data_path, index)
    except Exception:
        pass
    fc = target_id.driver_add(data_path, index) if index >= 0 else target_id.driver_add(data_path)
    drv = fc.driver
    drv.type = "SCRIPTED"
    drv.expression = expr
    v = drv.variables.new()
    v.name = "tod"
    v.type = "SINGLE_PROP"
    v.targets[0].id_type = "SCENE"
    v.targets[0].id = scene
    v.targets[0].data_path = f'["{prop_name}"]'
    return drv


def _remove_tod_fcurves(scene) -> None:
    """Remove any animation F-curves targeting ``scene['angelo_painterly_tod']`` (P1-20, Blender 5.3 layered + legacy)."""
    ad = getattr(scene, "animation_data", None)
    act = getattr(ad, "action", None) if ad is not None else None
    if act is None:
        return
    dp = f'["{PAINTERLY_TOD_PROP}"]'
    # Blender 5.3 slotted/layered actions
    layers = getattr(act, "layers", None)
    if layers is not None:
        for layer in layers:
            for strip in getattr(layer, "strips", ()):
                for cbag in getattr(strip, "channelbags", ()):
                    fcs = getattr(cbag, "fcurves", None)
                    if fcs is not None:
                        for fc in [c for c in list(fcs) if getattr(c, "data_path", "") == dp]:
                            try:
                                fcs.remove(fc)
                            except Exception:
                                pass
    # Legacy action.fcurves fallback
    fcs_legacy = getattr(act, "fcurves", None)
    if fcs_legacy is not None:
        for fc in [c for c in list(fcs_legacy) if getattr(c, "data_path", "") == dp]:
            try:
                fcs_legacy.remove(fc)
            except Exception:
                pass


def _snapshot_id_drivers(id_block, paths_indices) -> list:
    saved = []
    ad = getattr(id_block, "animation_data", None)
    drvs = getattr(ad, "drivers", None) if ad is not None else None
    if drvs is None:
        return saved
    wanted = set(paths_indices)
    for fc in list(drvs):
        key = (getattr(fc, "data_path", ""), getattr(fc, "array_index", -1))
        if key not in wanted and (key[0], -1) not in wanted:
            continue
        drv = getattr(fc, "driver", None)
        if drv is None:
            continue
        vars_spec = []
        for v in getattr(drv, "variables", ()):
            t0 = v.targets[0] if getattr(v, "targets", None) else None
            vars_spec.append({
                "name": v.name,
                "type": v.type,
                "id_type": getattr(t0, "id_type", "OBJECT") if t0 else "OBJECT",
                "id_name": getattr(getattr(t0, "id", None), "name", "") if t0 else "",
                "data_path": getattr(t0, "data_path", "") if t0 else "",
            })
        saved.append({
            "data_path": fc.data_path,
            "array_index": getattr(fc, "array_index", -1),
            "type": drv.type,
            "expression": drv.expression,
            "variables": vars_spec,
        })
    return saved


def _restore_id_drivers(id_block, saved: list) -> None:
    if id_block is None or not saved or bpy is None:
        return
    coll_map = {
        "SCENE": bpy.data.scenes,
        "OBJECT": bpy.data.objects,
        "LIGHT": bpy.data.lights,
        "MATERIAL": bpy.data.materials,
        "NODETREE": bpy.data.node_groups,
    }
    for spec in saved:
        try:
            idx = int(spec.get("array_index", -1))
            fc = id_block.driver_add(spec["data_path"], idx) if idx >= 0 else id_block.driver_add(spec["data_path"])
            drv = fc.driver
            drv.type = spec.get("type", "SCRIPTED")
            for vs in spec.get("variables") or ():
                var = drv.variables.new()
                var.name = vs["name"]
                var.type = vs.get("type", "SINGLE_PROP")
                if var.targets:
                    id_type = vs.get("id_type", "OBJECT")
                    var.targets[0].id_type = id_type
                    coll = coll_map.get(id_type)
                    if coll is not None and vs.get("id_name"):
                        var.targets[0].id = coll.get(vs["id_name"])
                    var.targets[0].data_path = vs.get("data_path", "")
            drv.expression = spec.get("expression", "")
        except Exception:
            pass


def _restore_user_sun(state: dict) -> None:
    """Restore a previously saved user-supplied sun light (P1-18)."""
    saved = state.pop("saved_user_sun", None)
    if not isinstance(saved, dict) or bpy is None:
        return
    so = bpy.data.objects.get(str(saved.get("name") or ""))
    if so is None:
        return
    for dp, idx in (("rotation_euler", 0), ("rotation_euler", 2)):
        try:
            so.driver_remove(dp, idx)
        except Exception:
            pass
    if so.data is not None:
        for dp in ("energy", "temperature"):
            try:
                so.data.driver_remove(dp)
            except Exception:
                pass
    try:
        if saved.get("rotation_mode"):
            so.rotation_mode = saved["rotation_mode"]
        if saved.get("rotation_euler") and len(saved["rotation_euler"]) == 3:
            so.rotation_euler = tuple(float(x) for x in saved["rotation_euler"])
        if so.data is not None:
            if "energy" in saved:
                so.data.energy = float(saved["energy"])
            if "use_temperature" in saved and hasattr(so.data, "use_temperature"):
                so.data.use_temperature = bool(saved["use_temperature"])
            if "temperature" in saved and hasattr(so.data, "temperature"):
                so.data.temperature = float(saved["temperature"])
    except Exception:
        pass
    _restore_id_drivers(so, saved.get("obj_drivers") or [])
    if so.data is not None:
        _restore_id_drivers(so.data, saved.get("data_drivers") or [])


def _snapshot_user_sun_if_needed(sun_obj, state: dict) -> None:
    if state.get("sun_owned"):
        return
    saved = state.get("saved_user_sun")
    if isinstance(saved, dict) and saved.get("name") == sun_obj.name:
        return
    if isinstance(saved, dict):
        _restore_user_sun(state)
    sdata = sun_obj.data
    rec = {
        "name": sun_obj.name,
        "rotation_mode": str(sun_obj.rotation_mode),
        "rotation_euler": [float(sun_obj.rotation_euler[0]), float(sun_obj.rotation_euler[1]), float(sun_obj.rotation_euler[2])],
        "obj_drivers": _snapshot_id_drivers(sun_obj, (("rotation_euler", 0), ("rotation_euler", 2))),
        "data_drivers": _snapshot_id_drivers(sdata, (("energy", -1), ("temperature", -1))) if sdata is not None else [],
    }
    if sdata is not None:
        rec["energy"] = float(getattr(sdata, "energy", 2.8))
        if hasattr(sdata, "use_temperature"):
            rec["use_temperature"] = bool(sdata.use_temperature)
        if hasattr(sdata, "temperature"):
            rec["temperature"] = float(sdata.temperature)
    state["saved_user_sun"] = rec


def rebind_shells_sun(scene, sun_obj) -> None:
    """Update ``Sun Light`` modifier input on every painterly shell in ``scene`` (P1-19)."""
    if scene is None or sun_obj is None:
        return
    for obj in scene.objects:
        if obj.type != "MESH" or PAINTERLY_SHELL_PROP not in obj:
            continue
        mod = obj.modifiers.get(PAINTERLY_SKIN_MOD_NAME)
        ng = getattr(mod, "node_group", None) if (mod is not None and mod.type == "NODES") else None
        if mod is None or ng is None:
            continue
        for item in ng.interface.items_tree:
            if getattr(item, "item_type", "SOCKET") == "SOCKET" and item.in_out == "INPUT" and item.name == "Sun Light":
                holder = getattr(getattr(mod, "properties", None), "inputs", None)
                if holder is not None and hasattr(holder, item.identifier):
                    setattr(getattr(holder, item.identifier), "value", sun_obj)
                else:
                    try:
                        mod[item.identifier] = sun_obj
                    except Exception:
                        pass
                break
        obj.update_tag()


def ensure_painterly_sun(scene, state: dict, *, sun_object_name: str | None = None):
    """Return an existing explicit/owned Sun light or create ``Angelo_Painterly_Sun``."""
    if sun_object_name:
        nm = str(sun_object_name)
        obj = scene.objects.get(nm)
        if obj is None or obj.type != "LIGHT" or getattr(obj.data, "type", None) != "SUN":
            raise ValueError(f"VALIDATION: sun_object {nm!r} must be an existing SUN light in the scene")
        # P1-17: Preserve sun_owned=True when re-referencing our own Angelo sun!
        if state.get("sun_object") == obj.name and state.get("sun_owned"):
            return obj
        # If switching away from an earlier user sun, restore it cleanly first
        if state.get("saved_user_sun") and state["saved_user_sun"].get("name") != obj.name:
            _restore_user_sun(state)
        state["sun_object"] = obj.name
        state["sun_owned"] = False
        return obj

    existing_name = state.get("sun_object")
    if existing_name:
        obj = scene.objects.get(str(existing_name))
        if obj is not None and obj.type == "LIGHT" and getattr(obj.data, "type", None) == "SUN":
            return obj

    owned_cand = scene.objects.get(PAINTERLY_SUN_NAME)
    if owned_cand is not None and owned_cand.type == "LIGHT" and getattr(owned_cand.data, "type", None) == "SUN":
        state["sun_object"] = owned_cand.name
        state["sun_owned"] = True
        return owned_cand

    ldata = bpy.data.lights.new(PAINTERLY_SUN_NAME, type="SUN")
    ldata.energy = 2.8
    if hasattr(ldata, "use_temperature"):
        ldata.use_temperature = True
        ldata.temperature = 5800.0
    lobj = bpy.data.objects.new(PAINTERLY_SUN_NAME, ldata)
    lobj.location = (0.0, 0.0, 6.0)
    scene.collection.objects.link(lobj)
    state["sun_object"] = lobj.name
    state["sun_owned"] = True
    return lobj


def setup_relight_rig(
    scene,
    state: dict,
    *,
    tod: float = 0.0,
    sun_object_name: str | None = None,
    world_mode: str = "KEEP",
    animate: dict | None = None,
) -> dict:
    """Configure ``angelo_painterly_tod`` and wire C Simple Expression drivers across Sun, Env & Paper."""
    if bpy is None:
        raise RuntimeError("setup_relight_rig requires Blender (bpy)")

    t = max(0.0, min(1.0, float(tod)))
    scene[PAINTERLY_TOD_PROP] = t
    try:
        ui = scene.id_properties_ui(PAINTERLY_TOD_PROP)
        ui.update(min=0.0, max=1.0, soft_min=0.0, soft_max=1.0, description="Painterly Time of Day (0=Noon, 1=Sunset)")
    except Exception:
        pass

    sun_obj = ensure_painterly_sun(scene, state, sun_object_name=sun_object_name)
    _snapshot_user_sun_if_needed(sun_obj, state)
    rebind_shells_sun(scene, sun_obj)
    sun_data = sun_obj.data
    if hasattr(sun_data, "use_temperature"):
        sun_data.use_temperature = True

    params = tod_lighting_params(t)
    # Apply immediate values too so static reads match even before depsgraph frame step
    # Rotation X = (90 - elevation), Rotation Z = azimuth
    rx_noon = math.radians(90.0 - 62.0)
    rx_sunset = math.radians(90.0 - 18.0)
    rz_noon = math.radians(32.0)
    rz_sunset = math.radians(-44.0)
    sun_obj.rotation_mode = "XYZ"
    sun_obj.rotation_euler = (
        math.radians(90.0 - params["elevation_deg"]),
        0.0,
        math.radians(params["azimuth_deg"]),
    )
    sun_data.energy = params["sun_energy"]
    if hasattr(sun_data, "temperature"):
        sun_data.temperature = params["temperature_k"]

    drivers_checked = []
    # 1. Sun rotation X & Z C Simple Expression drivers (smoothstep via pure polynomial)
    d_rx = _add_scene_prop_driver(
        sun_obj, "rotation_euler", 0, scene,
        f"{rx_noon:.6f} + ({rx_sunset - rx_noon:.6f}) * (tod * tod * (3.0 - 2.0 * tod))",
    )
    d_rz = _add_scene_prop_driver(
        sun_obj, "rotation_euler", 2, scene,
        f"{rz_noon:.6f} + ({rz_sunset - rz_noon:.6f}) * (tod * tod * (3.0 - 2.0 * tod))",
    )
    drivers_checked.extend((("sun.rot_x", bool(d_rx.is_simple_expression)), ("sun.rot_z", bool(d_rz.is_simple_expression))))

    # 2. Sun temperature & energy drivers
    d_en = _add_scene_prop_driver(
        sun_data, "energy", -1, scene,
        "2.8 + (-0.6) * (tod * tod * (3.0 - 2.0 * tod))",
    )
    drivers_checked.append(("sun.energy", bool(d_en.is_simple_expression)))
    if hasattr(sun_data, "temperature"):
        d_tmp = _add_scene_prop_driver(
            sun_data, "temperature", -1, scene,
            "5800.0 + (-3450.0) * (tod * tod * (3.0 - 2.0 * tod))",
        )
        drivers_checked.append(("sun.temperature", bool(d_tmp.is_simple_expression)))

    # 3. Per-scene AngeloPainterlyEnv ShaderNodeGroup ToD & FlowTime drivers (P2-6)
    env_ng = ensure_painterly_env_group(tod=t, scene_name=scene.name)
    state["env_group_name"] = env_ng.name
    v_tod = env_ng.nodes.get("ToD_Value")
    if v_tod is not None:
        d_env = _add_scene_prop_driver(env_ng, 'nodes["ToD_Value"].outputs[0].default_value', -1, scene, "tod")
        drivers_checked.append(("env.tod", bool(d_env.is_simple_expression)))
    v_ft = env_ng.nodes.get("FlowTime_Value")
    if v_ft is not None:
        try:
            env_ng.driver_remove('nodes["FlowTime_Value"].outputs[0].default_value')
        except Exception:
            pass
        fc_ft = env_ng.driver_add('nodes["FlowTime_Value"].outputs[0].default_value')
        fc_ft.driver.type = "SCRIPTED"
        fps = max(1.0, float(getattr(scene.render, "fps", 24) or 24))
        fc_ft.driver.expression = f"frame / {fps:.4f}"
        drivers_checked.append(("env.flow_time", bool(fc_ft.driver.is_simple_expression)))

    # 4. Compositor effect Time Of Day input driver (verified in Blender 5.3.1!)
    paper_eff = find_owned_effect(scene, PAINTERLY_STUDIO_TAG, fallback_name=PAINTERLY_PAPER_EFFECT_NAME)
    if paper_eff is not None and paper_eff.node_group is not None:
        tod_sock = next(
            (it for it in paper_eff.node_group.interface.items_tree if getattr(it, "in_out", "") == "INPUT" and it.name == "Time Of Day"),
            None,
        )
        if tod_sock is not None:
            holder = getattr(paper_eff.properties.inputs, tod_sock.identifier, None)
            if holder is not None:
                holder.value = t
                try:
                    d_pap = _add_scene_prop_driver(holder, "value", -1, scene, "tod")
                    drivers_checked.append(("paper.tod", bool(d_pap.is_simple_expression)))
                except Exception:
                    pass

    # 5. World handling (default KEEP so non-painterly objects are never blacked out!)
    warnings = []
    wmode = str(world_mode or "KEEP").upper()
    if wmode == "PAINTERLY" and scene.world is not None and scene.world.use_nodes and scene.world.node_tree:
        bg = next((n for n in scene.world.node_tree.nodes if n.type == "BACKGROUND"), None)
        if bg is not None:
            if "saved_world_strength" not in state:
                state["saved_world_strength"] = float(bg.inputs["Strength"].default_value)
            bg.inputs["Strength"].default_value = 0.0
            state["applied_world_zero"] = True
    elif wmode == "KEEP":
        if state.get("applied_world_zero") and "saved_world_strength" in state:
            if scene.world is not None and scene.world.use_nodes and scene.world.node_tree:
                bg = next((n for n in scene.world.node_tree.nodes if n.type == "BACKGROUND"), None)
                if bg is not None:
                    bg.inputs["Strength"].default_value = float(state.pop("saved_world_strength"))
            state.pop("applied_world_zero", None)

    # 6. Clear old ToD keyframes first (P1-20), then optionally insert fresh noon->sunset keyframes
    _remove_tod_fcurves(scene)
    animated_frames = None
    if isinstance(animate, dict):
        fs = int(animate.get("frame_start", 1))
        fe = max(fs + 1, int(animate.get("frame_end", 72)))
        ts = max(0.0, min(1.0, float(animate.get("tod_start", 0.0))))
        te = max(0.0, min(1.0, float(animate.get("tod_end", 1.0))))
        scene[PAINTERLY_TOD_PROP] = ts
        scene.keyframe_insert(data_path=f'["{PAINTERLY_TOD_PROP}"]', frame=fs)
        scene[PAINTERLY_TOD_PROP] = te
        scene.keyframe_insert(data_path=f'["{PAINTERLY_TOD_PROP}"]', frame=fe)
        scene[PAINTERLY_TOD_PROP] = t
        animated_frames = (fs, fe)

    return {
        "time_of_day": t,
        "sun_object": sun_obj.name,
        "sun_elevation_deg": round(params["elevation_deg"], 2),
        "sun_temperature_k": round(params["temperature_k"], 1),
        "all_simple_expressions": all(ok for _, ok in drivers_checked),
        "drivers": dict(drivers_checked),
        "animated_frames": animated_frames,
        "warnings": warnings,
    }


def teardown_relight_rig(scene, state: dict) -> None:
    """Cleanly remove owned sun/drivers/keyframes/env group and restore user sun & world strength."""
    if bpy is None:
        return
    # Remove ToD animation F-curves & any lingering compositor-effect drivers (P1-20)
    _remove_tod_fcurves(scene)
    remove_effect_drivers(scene, PAINTERLY_PAPER_EFFECT_NAME)

    if state.get("applied_world_zero") and "saved_world_strength" in state:
        if scene.world is not None and scene.world.use_nodes and scene.world.node_tree:
            bg = next((n for n in scene.world.node_tree.nodes if n.type == "BACKGROUND"), None)
            if bg is not None:
                bg.inputs["Strength"].default_value = float(state.pop("saved_world_strength"))
        state.pop("applied_world_zero", None)

    # Restore saved user-supplied sun BEFORE clearing sun_object metadata (P1-18)
    _restore_user_sun(state)

    sun_name = state.pop("sun_object", None)
    sun_owned = bool(state.pop("sun_owned", False))
    if sun_name:
        so = bpy.data.objects.get(str(sun_name))
        if so is not None:
            for dp, idx in (("rotation_euler", 0), ("rotation_euler", 2)):
                try:
                    so.driver_remove(dp, idx)
                except Exception:
                    pass
            if so.data is not None:
                for dp in ("energy", "temperature"):
                    try:
                        so.data.driver_remove(dp)
                    except Exception:
                        pass
            if sun_owned:
                sdata = so.data
                bpy.data.objects.remove(so, do_unlink=True)
                if sdata is not None and sdata.users == 0:
                    bpy.data.lights.remove(sdata)

    # Clean up per-scene env node group & its drivers when no longer used (P2-2)
    env_name = state.pop("env_group_name", None) or env_group_name_for_scene(scene.name)
    env_ng = bpy.data.node_groups.get(env_name)
    if env_ng is not None:
        for dp in ('nodes["ToD_Value"].outputs[0].default_value', 'nodes["FlowTime_Value"].outputs[0].default_value'):
            try:
                env_ng.driver_remove(dp)
            except Exception:
                pass
        if env_ng.users == 0:
            try:
                bpy.data.node_groups.remove(env_ng)
            except Exception:
                pass
