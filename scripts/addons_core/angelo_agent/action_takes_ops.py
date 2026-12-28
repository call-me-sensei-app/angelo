# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged native kernel & atomic commit transfer for ``scene_take_manage``."""

import copy

import bpy

from . import takes_engine as eng
from .refusal_codes import RefusalError
from .takes_spec import (
    CLAY_MATERIAL_TITLE, CLAY_MATERIAL_TOKEN, TAKES_PROP, plan_batch_render, summarize_take_overrides,
)


def prepare_stage_takes(live_scene, stage):
    """Copy read-only takes JSON and live base snapshot onto the disposable stage (never mutates live_scene)."""
    if getattr(live_scene, "library", None) is not None or getattr(live_scene, "override_library", None) is not None:
        raise RefusalError("scene_take_manage requires a local non-linked scene", code="OWNERSHIP")
    raw = live_scene.get(TAKES_PROP)
    if raw:
        stage.scene[TAKES_PROP] = str(raw)
    stage.extras["v250_takes_live_base"] = eng.capture_base_state(live_scene)
    stage.extras["v250_takes_live_names"] = {
        handle: obj.name for handle, obj in getattr(stage, "originals", {}).items()
    }


def _resolve_ref_name(context, handle):
    if not handle:
        return None
    live_names = context.extras.get("v250_takes_live_names") or {}
    if handle in live_names:
        return live_names[handle]
    obj = context.resolve(handle)
    return obj.name


def _exec_take_op(scene, params, cam_name, target_names, light_overrides=None, live_base=None, track_id=None):
    op_mode = params["operation"]
    take_name = params.get("take_name")
    store = eng.load_store(scene)
    if not store.get("base") and live_base is not None:
        store["base"] = copy.deepcopy(live_base)
        eng.save_store(scene, store)

    if op_mode == "LIST":
        store = eng.load_store(scene)
        out = {
            "operation": op_mode,
            "active_take": store.get("active_take"),
            "takes": list(store["order"]),
            "take_summaries": [
                {
                    "name": n,
                    "marked": bool(store["takes"][n].get("marked", True)),
                    "active": n == store.get("active_take"),
                    "summary": summarize_take_overrides(store["takes"][n]),
                }
                for n in store["order"]
            ],
            "take_count": len(store["order"]),
            "batch_plan": plan_batch_render(store),
        }
        if store.get("last_review"):
            out["last_review"] = dict(store["last_review"])
        return out

    if op_mode == "RESTORE_BASE":
        store = eng.restore_base_state(scene)
        return {
            "operation": op_mode,
            "active_take": store.get("active_take"),
            "takes": list(store["order"]),
            "take_count": len(store["order"]),
            "batch_plan": plan_batch_render(store),
        }

    applied_res = None
    warnings = []
    if op_mode == "CAPTURE_CURRENT":
        eng.capture_current_as_take(scene, take_name, marked=True if params.get("marked") is None else params["marked"])
        if params.get("activate"):
            applied_res = eng.apply_take(scene, take_name, track_id=track_id)
    elif op_mode in ("CREATE", "UPDATE"):
        overrides = {}
        if cam_name is not None:
            overrides["camera"] = cam_name
        if params.get("world_strength") is not None:
            overrides["world_strength"] = float(params["world_strength"])
        if params.get("world_color") is not None:
            overrides["world_color"] = [float(c) for c in params["world_color"]]
        if light_overrides:
            overrides["light_overrides"] = dict(light_overrides)
        if params.get("color_preset", "KEEP") != "KEEP":
            overrides["color_preset"] = params["color_preset"]
        if params.get("exposure") is not None:
            overrides["exposure"] = float(params["exposure"])
        if params.get("hidden_collections"):
            overrides["hidden_collections"] = list(params["hidden_collections"])
        if params.get("override_material") is not None:
            mat_name = params["override_material"]
            overrides["override_material"] = mat_name
            if mat_name != CLAY_MATERIAL_TOKEN and bpy.data.materials.get(mat_name) is None:
                warnings.append(f"Override material {mat_name!r} does not exist yet in bpy.data.materials")
        if target_names:
            overrides["override_objects"] = list(target_names)
        if params.get("override_rules"):
            overrides["override_rules"] = list(params["override_rules"])
        if params.get("frame_start") is not None:
            overrides["frame_start"] = int(params["frame_start"])
        if params.get("frame_end") is not None:
            overrides["frame_end"] = int(params["frame_end"])
        if params.get("render_engine", "KEEP") != "KEEP":
            overrides["render_engine"] = params["render_engine"]
        if params.get("samples") is not None:
            overrides["samples"] = int(params["samples"])
        res = eng.create_or_update_take(
            scene, take_name, overrides=overrides,
            marked=params.get("marked"),
            output_suffix=params.get("output_suffix"),
            activate=bool(params.get("activate", False)),
            track_id=track_id,
        )
        if params.get("activate"):
            applied_res = res
    elif op_mode == "ACTIVATE":
        try:
            applied_res = eng.apply_take(scene, take_name, track_id=track_id)
        except KeyError as exc:
            raise RefusalError(str(exc.args[0] if exc.args else exc), code="VALIDATION") from exc
    elif op_mode == "DELETE":
        try:
            eng.delete_take(scene, take_name)
        except KeyError as exc:
            raise RefusalError(str(exc.args[0] if exc.args else exc), code="VALIDATION") from exc
    elif op_mode == "MARK":
        try:
            marked = True if params.get("marked") is None else bool(params["marked"])
            eng.set_take_marked(scene, take_name, marked)
        except KeyError as exc:
            raise RefusalError(str(exc.args[0] if exc.args else exc), code="VALIDATION") from exc
    else:
        raise RefusalError(f"Unsupported scene_take_manage operation: {op_mode}", code="VALIDATION")

    store = eng.load_store(scene)
    receipt = {
        "operation": op_mode,
        "take_name": take_name,
        "active_take": store.get("active_take"),
        "takes": list(store["order"]),
        "take_count": len(store["order"]),
        "batch_plan": plan_batch_render(store),
    }
    if applied_res is not None:
        receipt["applied"] = list(applied_res.get("applied") or ())
        receipt["applied_count"] = int(applied_res.get("applied_count", len(receipt["applied"])))
        warnings.extend(w for w in (applied_res.get("warnings") or ()) if w not in warnings)
    if warnings:
        receipt["warnings"] = warnings
    return receipt


def apply_scene_take_manage(context, operation):
    """Execute ``scene_take_manage`` on the disposable stage scene and record commit ops."""
    target = operation.get("target")
    if target not in getattr(context, "scene_handles", ()):
        raise RefusalError("scene_take_manage requires the bound scene handle as target", code="VALIDATION")
    if getattr(context.scene, "library", None) is not None:
        raise RefusalError("scene_take_manage requires a local non-linked scene", code="OWNERSHIP")

    params = operation["parameters"]
    cam_handle = params.get("camera")
    if cam_handle:
        cam_obj = context.resolve(cam_handle)
        if cam_obj.type != "CAMERA":
            raise RefusalError("scene_take_manage camera pointer must reference a CAMERA object", code="VALIDATION")
    cam_name = _resolve_ref_name(context, cam_handle)
    target_handles = list(params.get("targets") or ())
    target_names = [_resolve_ref_name(context, h) for h in target_handles]

    light_override_specs = []
    stage_light_overrides = {}
    for entry in params.get("light_overrides") or ():
        l_handle = entry["light"]
        l_obj = context.resolve(l_handle)
        if l_obj.type != "LIGHT":
            raise RefusalError("scene_take_manage light_overrides pointer must reference a LIGHT object", code="VALIDATION")
        stage_light_overrides[l_obj.name] = {"energy": entry.get("energy"), "color": entry.get("color")}
        light_override_specs.append({"handle": l_handle, "energy": entry.get("energy"), "color": entry.get("color")})

    live_base = context.extras.get("v250_takes_live_base")
    track_id = getattr(context, "track_id", None)
    summary = _exec_take_op(
        context.scene, params, cam_name, target_names,
        light_overrides=stage_light_overrides or None, live_base=live_base, track_id=track_id,
    )

    context.extras.setdefault("v250_takes_commit", []).append({
        "params": copy.deepcopy(params),
        "cam_handle": cam_handle,
        "target_handles": target_handles,
        "light_override_specs": light_override_specs,
    })
    return {"kind": "scene_take_manage", "target": target, **summary}


def commit_staged_takes(stage, live_scene, undo_journal):
    """Atomically replay staged take operations onto ``live_scene`` with undo_journal rollback."""
    ops = stage.extras.get("v250_takes_commit") or ()
    if not ops:
        return
    had_prop = TAKES_PROP in live_scene
    prev_raw = str(live_scene[TAKES_PROP]) if had_prop else None
    prev_state = eng.capture_base_state(live_scene)
    created_ids = getattr(stage.context, "created_ids", ())
    stage_clay = bpy.data.materials.get(CLAY_MATERIAL_TITLE)
    clay_was_staged = stage_clay is not None and stage_clay in created_ids
    had_clay = stage_clay is not None and not clay_was_staged
    originals = getattr(stage, "originals", {})
    aliases = getattr(stage.context, "aliases", {})
    untrack = getattr(stage.context, "untrack_id", None)
    track = getattr(stage.context, "track_id", None)
    untracked_clay = [False]

    def _unlink_clay_from_staged(clay):
        seen = set()
        candidates = []
        stage_scene = getattr(stage, "scene", None)
        if stage_scene is not None:
            candidates.extend(getattr(stage_scene, "objects", ()))
        candidates.extend(getattr(stage, "objects", {}).values())
        candidates.extend(aliases.values())
        for s_obj in candidates:
            for slot in getattr(s_obj, "material_slots", ()):
                if slot.material == clay:
                    slot.material = None
            s_data = getattr(s_obj, "data", None)
            if s_data is None or s_data in seen or not hasattr(s_data, "materials"):
                continue
            seen.add(s_data)
            for idx in range(len(s_data.materials)):
                if s_data.materials[idx] == clay:
                    s_data.materials[idx] = None

    def _rollback():
        tmp = eng.load_store(live_scene)
        tmp["base"] = prev_state
        eng.restore_base_state(live_scene, tmp)
        if not had_clay:
            clay = bpy.data.materials.get(CLAY_MATERIAL_TITLE)
            if clay is not None:
                _unlink_clay_from_staged(clay)
                if clay.users == 0:
                    if callable(untrack):
                        untrack(clay)
                    bpy.data.materials.remove(clay)
                elif untracked_clay[0] and clay_was_staged and callable(track):
                    track(clay)
        if had_prop:
            live_scene[TAKES_PROP] = prev_raw
        elif TAKES_PROP in live_scene:
            del live_scene[TAKES_PROP]

    undo_journal.append(_rollback)

    def _live_name(handle):
        if not handle:
            return None
        obj = originals.get(handle) or aliases.get(handle) or aliases.get(str(handle).lstrip("$"))
        return obj.name if obj is not None else None

    for item in ops:
        params = item["params"]
        cam_name = _live_name(item["cam_handle"])
        target_names = [n for n in (_live_name(h) for h in item["target_handles"]) if n]
        live_lights = {}
        for spec in item.get("light_override_specs") or ():
            lname = _live_name(spec["handle"])
            if lname:
                live_lights[lname] = {"energy": spec.get("energy"), "color": spec.get("color")}
        _exec_take_op(live_scene, params, cam_name, target_names, light_overrides=live_lights or None)
    # Only untrack staged Angelo_Take_Clay when live_scene actually references it.
    if clay_was_staged and stage_clay is not None and callable(untrack):
        live_uses_clay = any(
            slot.material == stage_clay
            for obj in live_scene.objects
            for slot in getattr(obj, "material_slots", ())
        )
        if live_uses_clay:
            untrack(stage_clay)
            untracked_clay[0] = True
    # Persist deterministic JSON
    eng.save_store(live_scene, eng.load_store(live_scene))
