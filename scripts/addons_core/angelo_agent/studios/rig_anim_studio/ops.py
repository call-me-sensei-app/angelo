# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unified live dispatcher for Angelo v4.0.0 ``rig_anim_studio_ops``."""

from __future__ import annotations

import time

import bpy

from ...puppet_pose_helpers import is_linked_armature
from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from . import direct_pose, layered_skin, live_cage_stream, playback_seq, rig_blueprint, shot_sculpt
from .spec import RIG_ANIM_ALLOWED_KEYS

KIND = "rig_anim_studio_ops"


def cleanup_rig_anim_studio() -> None:
    """Uninstall all studio frame/load/draw handlers and caches cleanly on addon unregister."""
    live_cage_stream.cleanup_cage_stream()
    playback_seq.cleanup_playback_cache()
    direct_pose.invalidate_bvh_cache()


def _resolve_obj(context, name, expected_type=None, *, fallback_active: bool = False, required_if_named: bool = True):
    """Resolve object strictly when named (M6 fix); fallback to active/first only when caller omitted the ref."""
    scene = getattr(context, "scene", None)
    if name:
        obj = (scene.objects.get(str(name)) if scene is not None else None) or bpy.data.objects.get(str(name))
        if obj is None and required_if_named:
            raise LookupError(f"Object {name!r} not found in scene")
    elif fallback_active:
        obj = None
        act = getattr(context, "active_object", None)
        if act is None and getattr(context, "view_layer", None) is not None:
            act = getattr(context.view_layer.objects, "active", None)
        if act is not None and (expected_type is None or act.type == expected_type):
            obj = act
        elif scene is not None and expected_type is not None:
            obj = next((o for o in scene.objects if o.type == expected_type), None)
    else:
        obj = None
    if obj is not None and expected_type is not None and obj.type != expected_type:
        raise ValueError(f"Object {obj.name!r} has type {obj.type!r}, expected {expected_type!r}")
    return obj


def _require_editable(obj, label: str) -> None:
    """Block edits on linked libraries or non-editable library overrides (M11 fix)."""
    if obj is None:
        return
    if obj.type == "ARMATURE" and is_linked_armature(obj):
        raise PermissionError(f"{label} {obj.name!r} is linked from a read-only library")
    if getattr(obj, "library", None) is not None:
        raise PermissionError(f"{label} {obj.name!r} is linked from a read-only library")
    if getattr(obj, "override_library", None) is not None and not getattr(obj, "is_editable", True):
        raise PermissionError(f"{label} {obj.name!r} is a non-editable library override")
    if getattr(obj, "data", None) is not None and getattr(obj.data, "library", None) is not None:
        raise PermissionError(f"{label} data {obj.data.name!r} is linked from a read-only library")


def _extract_warnings(res: dict) -> tuple[str, ...]:
    if not isinstance(res, dict):
        return ()
    w = res.pop("warnings", None)
    return tuple(str(x) for x in w) if w else ()


def apply_rig_anim_studio_ops(context, operation):
    t0 = time.perf_counter()
    params = dict(operation.get("parameters") or {})
    op = str(params.get("operation") or "INSPECT").upper()
    if op not in RIG_ANIM_ALLOWED_KEYS:
        return make_error_receipt(KIND, "UNSUPPORTED_OP", f"Unsupported rig_anim_studio_ops operation: {op!r}")
    err = validate_allowed_keys(params, RIG_ANIM_ALLOWED_KEYS[op], kind=KIND, operation=op)
    if err is not None:
        return err

    scene = getattr(context, "scene", None) or bpy.context.scene
    vl = getattr(context, "view_layer", None) or (scene.view_layers[0] if scene.view_layers else bpy.context.view_layer)
    if scene is None:
        return make_error_receipt(KIND, "NOT_FOUND", "No active scene available")

    try:
        if op == "INSPECT":
            arm = _resolve_obj(context, params.get("armature"), "ARMATURE", fallback_active=True)
            mesh = _resolve_obj(context, params.get("target_mesh"), "MESH", fallback_active=True)
            if mesh is None and arm is not None:
                bound = direct_pose.find_bound_meshes(scene, arm)
                mesh = bound[0] if bound else None
            bp = rig_blueprint.read_blueprint(arm) if arm is not None else {}
            rl = rig_blueprint.read_ref_layers(arm) if arm is not None else []
            sk_layers = layered_skin.read_skin_layers(mesh) if mesh is not None else []
            sc_layers = shot_sculpt.read_shot_sculpt_layers(mesh) if mesh is not None else []
            st_layers = shot_sculpt.read_sticky_layers(mesh) if mesh is not None else []
            from ..parametric_character import secondary_chains as sc_mod
            measured = {
                "armature": arm.name if arm is not None else None,
                "target_mesh": mesh.name if mesh is not None else None,
                "rig_blueprint": {
                    "preset": bp.get("preset") if bp else None,
                    "module_count": len(bp.get("modules") or ()) if bp else 0,
                    "modules": [m.get("id") for m in (bp.get("modules") or ())] if bp else [],
                },
                "ref_layers": [{"name": ly.get("name"), "priority": ly.get("priority", 10), "enabled": ly.get("enabled", True), "solo": ly.get("solo", False)} for ly in rl],
                "skin_layers": [{"name": ly.get("name"), "kind": ly.get("kind"), "blend_mode": ly.get("blend_mode"), "opacity": ly.get("opacity", 1.0), "enabled": ly.get("enabled", True)} for ly in sk_layers],
                "shot_sculpt_layers": sc_layers,
                "sticky_pin_layers": st_layers,
                "secondary_chains": sc_mod.inspect_secondary_bone_chains(arm, target_mesh=mesh) if arm is not None else None,
                "cage_stream": live_cage_stream.read_cage_stream_config(scene),
                "playback_cache": playback_seq.playback_cache_status(scene),
                "sequence_shots": playback_seq.read_sequence_shots(scene),
            }
            next_ops = () if arm is not None else ("RIG_BLUEPRINT_BUILD",)
            return make_measured_receipt(
                KIND, op, measured=measured, next_ops=next_ops, scene_changed=False, undo_steps=0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if op == "DIRECT_MESH_POSE":
            arm = _resolve_obj(context, params.get("armature"), "ARMATURE", fallback_active=True)
            if arm is None:
                return make_error_receipt(KIND, "NOT_FOUND", "DIRECT_MESH_POSE requires an Armature in scene")
            _require_editable(arm, "Armature")
            mesh = _resolve_obj(context, params.get("target_mesh"), "MESH", fallback_active=False)
            res = direct_pose.apply_direct_mesh_pose(scene, vl, arm, params, target_mesh=mesh)
            warns = _extract_warnings(res)
            return make_measured_receipt(
                KIND, op, measured=res, changed=(arm.name,), warnings=warns,
                next_ops=("SHOT_SCULPT_CAPTURE", "PLAYBACK_CACHE_OP"),
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if op == "SHOT_SCULPT_CAPTURE":
            mesh = _resolve_obj(context, params.get("target_mesh"), "MESH", fallback_active=True)
            if mesh is None:
                return make_error_receipt(KIND, "NOT_FOUND", "SHOT_SCULPT_CAPTURE requires target_mesh")
            _require_editable(mesh, "Mesh")
            arm = _resolve_obj(context, params.get("armature"), "ARMATURE", fallback_active=False)
            posed = _resolve_obj(context, params.get("posed_target_mesh"), "MESH", fallback_active=False)
            res = shot_sculpt.capture_shot_sculpt(scene, vl, mesh, params, arm_obj=arm, posed_target_mesh=posed)
            warns = _extract_warnings(res)
            return make_measured_receipt(
                KIND, op, measured=res, changed=(mesh.name,), warnings=warns,
                next_ops=("SHOT_SCULPT_RETIME", "CAGE_STREAM_CONFIG"),
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if op == "SHOT_SCULPT_RETIME":
            mesh = _resolve_obj(context, params.get("target_mesh"), "MESH", fallback_active=True)
            if mesh is None:
                return make_error_receipt(KIND, "NOT_FOUND", "SHOT_SCULPT_RETIME requires target_mesh")
            _require_editable(mesh, "Mesh")
            res = shot_sculpt.retime_shot_sculpt(mesh, params)
            return make_measured_receipt(KIND, op, measured=res, changed=(mesh.name,), elapsed_ms=(time.perf_counter() - t0) * 1000.0)

        if op == "SHOT_SCULPT_REMOVE":
            mesh = _resolve_obj(context, params.get("target_mesh"), "MESH", fallback_active=True)
            if mesh is None:
                return make_error_receipt(KIND, "NOT_FOUND", "SHOT_SCULPT_REMOVE requires target_mesh")
            _require_editable(mesh, "Mesh")
            res = shot_sculpt.remove_shot_sculpt(mesh, str(params.get("sculpt_name") or ""))
            return make_measured_receipt(KIND, op, measured=res, changed=(mesh.name,), elapsed_ms=(time.perf_counter() - t0) * 1000.0)

        if op == "STICKY_PIN_APPLY":
            mesh = _resolve_obj(context, params.get("target_mesh"), "MESH", fallback_active=True)
            if mesh is None:
                return make_error_receipt(KIND, "NOT_FOUND", "STICKY_PIN_APPLY requires target_mesh")
            _require_editable(mesh, "Mesh")
            arm = _resolve_obj(context, params.get("armature"), "ARMATURE", fallback_active=False)
            pin_obj = _resolve_obj(context, params.get("pin_target_object"), None, fallback_active=False)
            res = shot_sculpt.apply_sticky_pin_layer(scene, vl, mesh, params, arm_obj=arm, pin_target_obj=pin_obj)
            return make_measured_receipt(
                KIND, op, measured=res, changed=(mesh.name,),
                next_ops=("PLAYBACK_CACHE_OP",),
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if op == "RIG_BLUEPRINT_BUILD":
            arm = _resolve_obj(context, params.get("armature"), "ARMATURE", fallback_active=False) if params.get("armature") else None
            if arm is not None:
                _require_editable(arm, "Armature")
            res = rig_blueprint.build_modular_rig(scene, vl, params, existing_arm=arm)
            warns = _extract_warnings(res)
            return make_measured_receipt(
                KIND, op, measured=res, changed=(res["armature"],), warnings=warns,
                next_ops=("RIG_REF_LAYER_ADD", "SKIN_LAYER_SET"),
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if op == "RIG_BLUEPRINT_REBUILD":
            arm = _resolve_obj(context, params.get("armature"), "ARMATURE", fallback_active=True)
            if arm is None:
                return make_error_receipt(KIND, "NOT_FOUND", "RIG_BLUEPRINT_REBUILD requires an Armature")
            _require_editable(arm, "Armature")
            bp = rig_blueprint.read_blueprint(arm)
            if not bp:
                return make_error_receipt(KIND, "NOT_CONFIGURED", f"Armature {arm.name!r} has no procedural rig blueprint")
            if params.get("preset") is not None:
                new_preset = str(params["preset"]).upper()
                if new_preset != str(bp.get("preset") or "").upper() and params.get("modules") is None:
                    bp["modules"] = None
                bp["preset"] = new_preset
            if params.get("height_m") is not None:
                bp["height_m"] = float(params["height_m"])
            if params.get("modules") is not None:
                bp["modules"] = list(params["modules"])
            res = rig_blueprint.apply_resolved_blueprint(
                scene, vl, arm, bp, rig_blueprint.read_ref_layers(arm),
                preserve_animation=bool(params.get("preserve_animation", True)),
                allow_overwrite_bones=bool(params.get("allow_overwrite_bones", False)),
            )
            warns = _extract_warnings(res)
            return make_measured_receipt(
                KIND, op, measured=res, changed=(arm.name,), warnings=warns,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if op == "RIG_REF_LAYER_ADD":
            arm = _resolve_obj(context, params.get("armature"), "ARMATURE", fallback_active=True)
            if arm is None:
                return make_error_receipt(KIND, "NOT_FOUND", "RIG_REF_LAYER_ADD requires an Armature")
            _require_editable(arm, "Armature")
            res = rig_blueprint.add_reference_layer(scene, vl, arm, params)
            warns = _extract_warnings(res)
            return make_measured_receipt(
                KIND, op, measured=res, changed=(arm.name,), warnings=warns,
                next_ops=("RIG_BLUEPRINT_REBUILD", "RIG_REF_LAYER_REMOVE"),
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if op == "RIG_REF_LAYER_REMOVE":
            arm = _resolve_obj(context, params.get("armature"), "ARMATURE", fallback_active=True)
            if arm is None:
                return make_error_receipt(KIND, "NOT_FOUND", "RIG_REF_LAYER_REMOVE requires an Armature")
            _require_editable(arm, "Armature")
            res = rig_blueprint.remove_reference_layer(scene, vl, arm, params)
            warns = _extract_warnings(res)
            return make_measured_receipt(
                KIND, op, measured=res, changed=(arm.name,), warnings=warns,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if op == "SKIN_LAYER_SET":
            sub = str(params.get("layer_op", "SET")).upper()
            mesh = _resolve_obj(context, params.get("target_mesh"), "MESH", fallback_active=True)
            if mesh is None:
                return make_error_receipt(KIND, "NOT_FOUND", "SKIN_LAYER_SET requires target_mesh")
            if sub != "LIST":
                _require_editable(mesh, "Mesh")
            arm = _resolve_obj(context, params.get("armature"), "ARMATURE", fallback_active=False)
            cobj = _resolve_obj(context, params.get("curve_object"), "CURVE", fallback_active=False) if params.get("curve_object") else None
            res = layered_skin.set_skin_layer(mesh, params, arm_obj=arm, curve_obj=cobj)
            warns = _extract_warnings(res)
            is_ro = sub == "LIST"
            return make_measured_receipt(
                KIND, op, measured=res, changed=() if is_ro else (mesh.name,), warnings=warns,
                next_ops=("SKIN_LAYER_COMPILE",) if not is_ro else (),
                scene_changed=not is_ro, undo_steps=0 if is_ro else 1,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if op == "SKIN_LAYER_COMPILE":
            mesh = _resolve_obj(context, params.get("target_mesh"), "MESH", fallback_active=True)
            if mesh is None:
                return make_error_receipt(KIND, "NOT_FOUND", "SKIN_LAYER_COMPILE requires target_mesh")
            _require_editable(mesh, "Mesh")
            arm = _resolve_obj(context, params.get("armature"), "ARMATURE", fallback_active=False)
            res = layered_skin.compile_skin_layers(mesh, params, arm_obj=arm)
            return make_measured_receipt(
                KIND, op, measured=res, changed=(mesh.name,),
                next_ops=("DEFORMER_APPLY", "DIRECT_MESH_POSE"),
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if op == "DEFORMER_APPLY":
            mesh = _resolve_obj(context, params.get("target_mesh"), "MESH", fallback_active=True)
            if mesh is None:
                return make_error_receipt(KIND, "NOT_FOUND", "DEFORMER_APPLY requires target_mesh")
            _require_editable(mesh, "Mesh")
            res = layered_skin.apply_global_deformer(mesh, params)
            return make_measured_receipt(
                KIND, op, measured=res, changed=(mesh.name,),
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if op == "CAGE_STREAM_CONFIG":
            mesh = _resolve_obj(context, params.get("target_mesh"), "MESH", fallback_active=True)
            if mesh is not None:
                _require_editable(mesh, "Mesh")
            res = live_cage_stream.configure_cage_stream(scene, vl, mesh, params)
            warns = _extract_warnings(res)
            changed = bool(res.pop("config_changed", True))
            return make_measured_receipt(
                KIND, op, measured=res, changed=(scene.name,) if changed else (),
                warnings=warns, next_ops=("CAGE_CACHE_EXPORT",),
                scene_changed=changed, undo_steps=1 if changed else 0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if op == "CAGE_CACHE_EXPORT":
            mesh = _resolve_obj(context, params.get("target_mesh"), "MESH", fallback_active=True)
            if mesh is None:
                return make_error_receipt(KIND, "NOT_FOUND", "CAGE_CACHE_EXPORT requires target_mesh")
            _require_editable(mesh, "Mesh")
            res = live_cage_stream.export_cage_cache_sequence(scene, vl, mesh, params)
            warns = _extract_warnings(res)
            return make_measured_receipt(
                KIND, op, measured=res, artifacts=tuple(res.get("artifacts") or ()), warnings=warns,
                external_effects=(f"write_dir:{params.get('output_dir') or 'Exports/CageCache'}",),
                scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if op == "PLAYBACK_CACHE_OP":
            sub = str(params.get("cache_op", "STATUS")).upper()
            if sub == "STATUS":
                res = playback_seq.playback_cache_status(scene)
                return make_measured_receipt(KIND, op, measured=res, scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0)
            if sub == "CLEAR":
                res = playback_seq.clear_zm_playback_cache()
                return make_measured_receipt(KIND, op, measured=res, scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0)
            if sub == "SCRUB":
                f = int(params["frame"]) if params.get("frame") is not None else int(scene.frame_current)
                res = playback_seq.scrub_zm_playback_cache(scene, f)
                f_chg = bool(res.pop("frame_changed", False))
                return make_measured_receipt(
                    KIND, op, measured=res, changed=(scene.name,) if f_chg else (),
                    scene_changed=f_chg, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                )
            mesh = _resolve_obj(context, params.get("target_mesh"), "MESH", fallback_active=False)
            res = playback_seq.build_zm_playback_cache(scene, vl, params, target_mesh=mesh)
            warns = _extract_warnings(res)
            return make_measured_receipt(
                KIND, op, measured=res, warnings=warns, next_ops=("PLAYBACK_CACHE_OP",),
                scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if op == "SEQUENCE_SHOT_OP":
            cam = _resolve_obj(context, params.get("camera_object"), "CAMERA", fallback_active=False) if params.get("camera_object") else None
            sub = str(params.get("sequence_op", "LIST")).upper()
            res = playback_seq.handle_sequence_shot_op(scene, vl, params, camera_obj=cam)
            warns = _extract_warnings(res)
            return make_measured_receipt(
                KIND, op, measured=res, changed=(scene.name,) if sub != "LIST" else (),
                warnings=warns, next_ops=("SEQUENCE_SHOT_OP",) if sub == "ADD" else (),
                scene_changed=(sub != "LIST"), undo_steps=(1 if sub != "LIST" else 0),
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if op in ("SECONDARY_CHAIN_BUILD", "SECONDARY_CHAIN_INSPECT", "SECONDARY_CHAIN_REMOVE"):
            from ..parametric_character import secondary_chains as sc_mod
            is_card = bool(getattr(context, "is_live_card", False))
            arm = _resolve_obj(context, params.get("armature"), "ARMATURE", fallback_active=(is_card or op == "SECONDARY_CHAIN_INSPECT"))
            mesh = _resolve_obj(context, params.get("target_mesh"), "MESH", fallback_active=is_card)
            if op == "SECONDARY_CHAIN_INSPECT":
                res = sc_mod.inspect_secondary_bone_chains(arm, target_mesh=mesh)
                return make_measured_receipt(KIND, op, measured=res, scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0)
            if op == "SECONDARY_CHAIN_REMOVE":
                if arm is None:
                    return make_error_receipt(KIND, "VALIDATION", "SECONDARY_CHAIN_REMOVE requires an explicit armature reference")
                remove_all = bool(params.get("remove_all", False))
                if mesh is None and not remove_all:
                    return make_error_receipt(KIND, "VALIDATION", "SECONDARY_CHAIN_REMOVE requires target_mesh (or explicit remove_all=True)")
                _require_editable(arm, "Armature")
                if mesh is not None:
                    _require_editable(mesh, "Mesh")
                res = sc_mod.remove_secondary_bone_chains(arm, target_mesh=mesh, scene=scene, view_layer=vl, remove_all=remove_all)
                changed_ids = (arm.name, mesh.name) if mesh is not None else (arm.name,)
                return make_measured_receipt(KIND, op, measured=res, changed=changed_ids, elapsed_ms=(time.perf_counter() - t0) * 1000.0)
            if mesh is None:
                return make_error_receipt(KIND, "VALIDATION", "SECONDARY_CHAIN_BUILD requires an explicit target_mesh reference")
            _require_editable(mesh, "Mesh")
            if arm is not None:
                _require_editable(arm, "Armature")
            body = _resolve_obj(context, params.get("body_object"), "MESH", fallback_active=False) if params.get("body_object") else None
            res = sc_mod.build_secondary_bone_chains(
                mesh, arm, scene, body_obj=body,
                chain_layout=params.get("chain_layout", "AUTO"),
                chain_count=int(params.get("chain_count", 8)),
                segments_per_chain=int(params.get("segments_per_chain", 4)),
                spring_preset=params.get("spring_preset", "BOUNCY_IDOL"),
                add_colliders=bool(params.get("add_colliders", True)),
                parent_bone=str(params.get("parent_bone") or ""),
                view_layer=vl,
            )
            return make_measured_receipt(
                KIND, op, measured=res, changed=(res["armature"], mesh.name),
                next_ops=("SECONDARY_CHAIN_INSPECT",), elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
    except LookupError as exc:
        return make_error_receipt(KIND, "NOT_FOUND", str(exc))
    except PermissionError as exc:
        return make_error_receipt(KIND, "READ_ONLY", str(exc))
    except ValueError as exc:
        return make_error_receipt(KIND, "VALIDATION", str(exc))
    except Exception as exc:
        return make_error_receipt(KIND, "INTERNAL_ERROR", f"{op} failed: {exc}")

    return make_error_receipt(KIND, "UNSUPPORTED_OP", f"Unhandled operation {op!r}")
