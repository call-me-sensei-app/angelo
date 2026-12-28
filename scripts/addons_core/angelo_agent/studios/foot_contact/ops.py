# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3 runtime kernels for Angelo v4.0.0 Dynamic Ground-Contact Foot Deformation."""

import json
import os
from pathlib import Path
import tempfile

import bpy
from mathutils import Vector
import numpy as np

from ... import char_studio_ops as cops
from ...action_budget import _update_stage
from ...cloth_refit_weights import find_body_armature
from ...refusal_codes import RefusalError
from ...ui_shell.receipts import make_error_receipt, make_success_receipt
from ...v300_path_guard import require_write_path
from . import bake as fc_bake, engines as fc_engines, math as fc_math
from .bake import (
    floor_world_z_at,
    is_flat_top_floor,  # noqa: F401
    is_plausible_floor_mesh,  # noqa: F401
    resolve_param,
    validate_flat_floor_for_drivers,
)
from .drivers import (
    extract_foot_bone_anchors,
    find_bone_name as _find_bone_name,  # noqa: F401
    install_drivers_from_recipe,
)
from .journal import (
    _is_angelo_foot_key,
    _is_angelo_foot_path,
    _iter_managed_fcurves,
    _journal_foot_contact_state,
    _remove_foot_drivers,
    _remove_foot_fcurves,
)
from .spec import FOOT_CONTACT_PROP


def _maybe_update(context):
    if hasattr(context, "track_id"):
        _update_stage(context)
    elif getattr(context, "view_layer", None) is not None:
        context.view_layer.update()
    elif getattr(bpy.context, "view_layer", None) is not None:
        bpy.context.view_layer.update()


def _resolve_obj(context, name, *, expected_type=None, allow_active_fallback=False):
    scene = getattr(context, "scene", None) or bpy.context.scene
    if name:
        obj = None
        if isinstance(name, str) and name.startswith("scn:") and hasattr(context, "resolve"):
            try:
                obj = context.resolve(name)
            except Exception:
                obj = None
        if obj is None:
            obj = (getattr(context, "objects", None) or {}).get(name) or scene.objects.get(name)
        if obj is None:
            return None
        return obj if (expected_type is None or obj.type == expected_type) else None
    if allow_active_fallback and expected_type == "MESH":
        act = getattr(context, "active_object", None) or getattr(bpy.context, "active_object", None)
        if act is not None and act.type == "MESH" and act.name in scene.objects:
            return act
        return next((o for o in scene.objects if o.type == "MESH"), None)
    return None


def _check_editable_mesh(obj):
    if obj is None or obj.type != "MESH" or obj.data is None:
        return "Target must be an editable MESH object"
    if obj.library or getattr(obj, "override_library", None) or obj.data.library or getattr(obj.data, "override_library", None):
        return f"Cannot modify linked or library-override mesh '{obj.name}'"
    if getattr(obj, "mode", "OBJECT") != "OBJECT" or getattr(obj.data, "is_editmode", False):
        return f"Exit Edit/Sculpt mode on '{obj.name}' before running char_foot_contact"
    if obj.data.users - int(bool(obj.data.use_fake_user)) > 1:
        return f"Mesh data on '{obj.name}' is multi-user; make single-user first"
    if len(obj.data.vertices) < 6:
        return f"Mesh '{obj.name}' needs at least 6 vertices"
    if abs(float(obj.matrix_world.determinant())) < 1e-12:
        return f"Mesh '{obj.name}' has a singular (zero-scale) transform"
    return None


def validate_staged_foot_contact(context, p, op, queued, prior_created, resolve_ref_fn):
    """Fail-closed staged PREVIEW/APPLY validator called from ``action_v400_registry``."""
    tgt_ref = p.get("target_object")
    if op in {"SETUP_SHAPES", "INSTALL_DRIVERS", "BAKE_ANIMATION", "REMOVE", "EXPORT_ENGINE_RUNTIME"}:
        if not isinstance(tgt_ref, str) or not tgt_ref.strip():
            raise RefusalError(f"char_foot_contact {op} requires target_object", code="VALIDATION")
    if op == "EXPORT_ENGINE_RUNTIME":
        if not p.get("output_dir"):
            raise RefusalError("char_foot_contact EXPORT_ENGINE_RUNTIME requires output_dir", code="VALIDATION")
        require_write_path(p["output_dir"], forbid_symlinks=True)
    resolved_tgt = None
    if tgt_ref and tgt_ref not in prior_created:
        resolved_tgt = resolve_ref_fn(
            context, tgt_ref, "target_object", expected_type="MESH",
            require_editable=(op in {"SETUP_SHAPES", "INSTALL_DRIVERS", "BAKE_ANIMATION", "REMOVE"}),
        )
    if op == "EXPORT_ENGINE_RUNTIME" and resolved_tgt is not None:
        prior_setup = any(
            item.get("kind") == "char_foot_contact"
            and str((item.get("operation", {}).get("parameters") or {}).get("operation", "")).upper() == "SETUP_SHAPES"
            and (item.get("operation", {}).get("parameters") or {}).get("target_object") == tgt_ref
            for item in queued
        )
        if not prior_setup and (resolved_tgt.data is None or FOOT_CONTACT_PROP not in resolved_tgt.data):
            raise RefusalError(
                f"Run char_foot_contact SETUP_SHAPES on '{resolved_tgt.name}' before EXPORT_ENGINE_RUNTIME.",
                code="VALIDATION",
            )
    if p.get("armature") and p["armature"] not in prior_created:
        resolve_ref_fn(context, p["armature"], "armature", expected_type="ARMATURE", require_editable=False)
    if p.get("floor_object") and p["floor_object"] not in prior_created:
        fl_obj = resolve_ref_fn(context, p["floor_object"], "floor_object", require_editable=False)
        if fl_obj is not None and ((op == "SETUP_SHAPES" and bool(p.get("install_drivers", True))) or op == "INSTALL_DRIVERS"):
            dg = getattr(getattr(context, "view_layer", None), "depsgraph", None)
            try:
                validate_flat_floor_for_drivers(fl_obj, depsgraph=dg)
            except ValueError as exc:
                raise RefusalError(str(exc), code="VALIDATION") from exc


def _read_recipe(obj):
    raw = obj.data.get(FOOT_CONTACT_PROP) if (obj is not None and obj.data is not None) else None
    if not raw:
        return None
    try:
        data = json.loads(str(raw))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _write_rest_shape_key(obj, key_name, target_world_verts, rest_world_verts):
    """Write a pure relative Shape Key delta on top of Basis without mutating other Shape Keys."""
    mesh = obj.data
    created_basis = False
    if mesh.shape_keys is None:
        obj.shape_key_add(name="Basis", from_mix=False)
        created_basis = True
    ref_key = mesh.shape_keys.reference_key or mesh.shape_keys.key_blocks[0]
    n_v = len(mesh.vertices)
    ref_co = np.empty(n_v * 3, dtype=np.float32)
    ref_key.data.foreach_get("co", ref_co)
    ref_local = ref_co.reshape(n_v, 3).astype(np.float64)

    inv_mw = np.asarray(obj.matrix_world.inverted(), dtype=np.float64)
    delta_world = np.asarray(target_world_verts, dtype=np.float64) - np.asarray(rest_world_verts, dtype=np.float64)
    sk_local = ref_local + delta_world @ inv_mw[:3, :3].T

    sk = mesh.shape_keys.key_blocks.get(key_name) or obj.shape_key_add(name=key_name, from_mix=False)
    sk.data.foreach_set("co", np.ascontiguousarray(sk_local, dtype=np.float32).ravel())
    sk.slider_min = 0.0
    sk.slider_max = 1.0
    sk.value = 0.0
    return sk, created_basis


def _atomic_write_text(dest_path, text_body, *, undo_journal=None):
    dest = Path(dest_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    existed = dest.exists()
    prev_bytes = dest.read_bytes() if existed else None
    fd, tmp_name = tempfile.mkstemp(prefix=".angelo_fc_", suffix=dest.suffix, dir=str(dest.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text_body)
        try:
            os.chmod(tmp_name, 0o644)
        except OSError:
            pass
        os.replace(tmp_name, dest)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise

    if undo_journal is not None:
        def _undo_file():
            try:
                if existed and prev_bytes is not None:
                    dest.write_bytes(prev_bytes)
                elif dest.exists():
                    dest.unlink()
            except OSError:
                pass
        undo_journal.append(_undo_file)
    return str(dest)


def _export_engine_runtime(context, obj, recipe, params):
    raw_dir = params.get("output_dir")
    if not raw_dir:
        raise ValueError("EXPORT_ENGINE_RUNTIME requires output_dir")
    out_dir = Path(require_write_path(raw_dir, forbid_symlinks=True))
    out_dir.mkdir(parents=True, exist_ok=True)
    eng = str(params.get("engine", "ALL")).upper()
    uj = getattr(context, "undo_journal", None)

    manifest = fc_engines.build_foot_contact_manifest(obj.name, recipe)
    written = {
        "manifest": _atomic_write_text(
            out_dir / "angelo_foot_contact_manifest.json",
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", undo_journal=uj,
        ),
    }
    if eng in ("ALL", "UNITY"):
        written["unity_cs"] = _atomic_write_text(
            out_dir / "AngeloFootContactDeformer.cs", fc_engines.generate_unity_foot_contact_cs(manifest), undo_journal=uj,
        )
    if eng in ("ALL", "GODOT"):
        written["godot_gd"] = _atomic_write_text(
            out_dir / "angelo_foot_contact_deformer.gd", fc_engines.generate_godot_foot_contact_gd(manifest), undo_journal=uj,
        )
    if eng in ("ALL", "UNREAL"):
        written["unreal_h"] = _atomic_write_text(
            out_dir / "AngeloFootContactDeformer.h", fc_engines.generate_unreal_foot_contact_h(manifest), undo_journal=uj,
        )
        written["unreal_cpp"] = _atomic_write_text(
            out_dir / "AngeloFootContactDeformer.cpp", fc_engines.generate_unreal_foot_contact_cpp(manifest), undo_journal=uj,
        )
    if eng in ("ALL", "THREEJS"):
        written["threejs_js"] = _atomic_write_text(
            out_dir / "angelo_foot_contact_threejs.js", fc_engines.generate_threejs_foot_contact_js(manifest), undo_journal=uj,
        )
    return {"output_dir": str(out_dir), "engine": eng, "files": written, "count": len(written)}


def _inspect_foot_contact(obj, arm_obj, floor_obj):
    sk = getattr(obj.data, "shape_keys", None)
    recipe = _read_recipe(obj)
    keys = {kb.name: round(float(kb.value), 4) for kb in (sk.key_blocks if sk is not None else ()) if _is_angelo_foot_key(kb.name)}
    drivers = [
        {"data_path": fc.data_path, "mute": bool(fc.mute), "simple": bool(getattr(fc.driver, "is_simple_expression", False))}
        for fc in (sk.animation_data.drivers if (sk is not None and sk.animation_data is not None) else ())
        if _is_angelo_foot_path(fc.data_path)
    ]
    baked_curves = [
        {"data_path": fc.data_path, "keys": len(fc.keyframe_points), "mute": bool(fc.mute)}
        for _coll, fc in (_iter_managed_fcurves(sk) if sk is not None else ())
    ]
    return {
        "object": obj.name, "armature": arm_obj.name if arm_obj is not None else None,
        "floor_object": floor_obj.name if floor_obj is not None else None,
        "configured": recipe is not None, "mode": recipe.get("mode") if recipe else None,
        "ground_z": recipe.get("ground_z") if recipe else None,
        "foot_zones": list((recipe.get("foot_zones") or {}).keys()) if recipe else [],
        "shape_keys": keys, "drivers": drivers, "baked_curves": baked_curves,
    }


def apply_char_foot_contact(context, operation):
    """Execute ``char_foot_contact`` (SETUP_SHAPES, INSTALL_DRIVERS, BAKE_ANIMATION, EXPORT_ENGINE_RUNTIME, INSPECT, REMOVE)."""
    _maybe_update(context)
    p = dict(operation.get("parameters") or {})
    op = str(p.get("operation", "SETUP_SHAPES")).upper()
    allow_fallback = op == "INSPECT"
    if not allow_fallback and not (isinstance(p.get("target_object"), str) and p["target_object"].strip()):
        return make_error_receipt("char_foot_contact", "VALIDATION", f"char_foot_contact {op} requires target_object.", field="target_object")

    obj = _resolve_obj(context, p.get("target_object"), expected_type="MESH", allow_active_fallback=allow_fallback)
    if obj is None:
        return make_error_receipt("char_foot_contact", "MISSING_MESH", "Target foot or character mesh not found.", field="target_object")

    arm_obj = _resolve_obj(context, p.get("armature"), expected_type="ARMATURE") if p.get("armature") else find_body_armature(obj)
    floor_obj = _resolve_obj(context, p.get("floor_object")) if p.get("floor_object") else None

    if op == "INSPECT":
        return make_success_receipt("char_foot_contact", scene_changed=False, undo_steps=0, details=_inspect_foot_contact(obj, arm_obj, floor_obj))

    if op == "EXPORT_ENGINE_RUNTIME":
        recipe = _read_recipe(obj)
        if recipe is None:
            return make_error_receipt(
                "char_foot_contact", "NOT_CONFIGURED",
                f"Run char_foot_contact SETUP_SHAPES on '{obj.name}' before EXPORT_ENGINE_RUNTIME.",
                suggested_call={"kind": "char_foot_contact", "parameters": {"operation": "SETUP_SHAPES", "target_object": obj.name}},
            )
        try:
            exp = _export_engine_runtime(context, obj, recipe, p)
        except Exception as exc:
            return make_error_receipt("char_foot_contact", "EXPORT_FAILED", str(exc), field="output_dir")
        return make_success_receipt("char_foot_contact", scene_changed=False, undo_steps=0, details=exp)

    if (err := _check_editable_mesh(obj)) is not None:
        return make_error_receipt("char_foot_contact", "VALIDATION", err, field="target_object")

    dg = getattr(getattr(context, "view_layer", None), "depsgraph", None)
    if op == "SETUP_SHAPES" and bool(p.get("install_drivers", True)) and floor_obj is not None:
        try:
            validate_flat_floor_for_drivers(floor_obj, depsgraph=dg)
        except ValueError as exc:
            return make_error_receipt("char_foot_contact", "VALIDATION", str(exc), field="floor_object")

    if op == "REMOVE":
        _journal_foot_contact_state(context, obj)
        recipe_prev = _read_recipe(obj) or {}
        sk = obj.data.shape_keys
        removed_drv = _remove_foot_drivers(sk)
        removed_fc = _remove_foot_fcurves(sk) if sk is not None else 0
        removed_keys = []
        if sk is not None and not bool(p.get("keep_shapes", False)):
            for kb in reversed(list(sk.key_blocks)):
                if _is_angelo_foot_key(kb.name):
                    removed_keys.append(kb.name)
                    obj.shape_key_remove(kb)
            if (sk is not None and len(sk.key_blocks) == 1 and sk.key_blocks[0].name == "Basis"
                    and bool(recipe_prev.get("created_basis", False))):
                obj.shape_key_clear()
        if FOOT_CONTACT_PROP in obj.data:
            del obj.data[FOOT_CONTACT_PROP]
        obj.data.update()
        _maybe_update(context)
        return make_success_receipt(
            "char_foot_contact", changed=[{"name": obj.name, "type": "OBJECT"}],
            details={"removed_drivers": removed_drv, "removed_curves": removed_fc, "removed_shape_keys": removed_keys},
        )

    if op == "SETUP_SHAPES":
        verts, edges = cops._extract_mesh_arrays(obj, world_space=True, eval_shape_keys=False)
        anchors = extract_foot_bone_anchors(arm_obj)
        sole_z_rest = float(np.min(verts[:, 2]))
        setup_p = dict(p)
        if setup_p.get("ground_z") is None and floor_obj is not None:
            low_pts = verts[verts[:, 2] <= sole_z_rest + 0.04]
            probe_list = [np.median(low_pts, axis=0)] if len(low_pts) else [np.median(verts, axis=0)]
            fl_z = floor_world_z_at(floor_obj, xy_probes=probe_list, fallback_z=sole_z_rest, depsgraph=dg)
            # R3: Refuse a closed cube/room whose roof sits well above the character's feet.
            if bool(p.get("install_drivers", True)) and floor_obj.type == "MESH" and (fl_z - sole_z_rest) > 0.50:
                return make_error_receipt(
                    "char_foot_contact", "VALIDATION",
                    f"Floor mesh '{floor_obj.name}' top surface ({fl_z:.2f} m) is more than 0.50 m above "
                    f"'{obj.name}' feet ({sole_z_rest:.2f} m); select an open floor mesh or use BAKE_ANIMATION.",
                    field="floor_object",
                )
            setup_p["ground_z"] = fl_z
        built = fc_math.build_foot_contact_shapes(verts, edges, setup_p, bone_anchors=anchors)
        if not built["shapes"]:
            return make_error_receipt("char_foot_contact", "NO_FEET_DETECTED", f"Could not isolate foot geometry on '{obj.name}'.")

        _journal_foot_contact_state(context, obj)
        prev_recipe = _read_recipe(obj) or {}
        created_basis = bool(prev_recipe.get("created_basis", False))
        created_keys = []
        for kname, target_v in built["shapes"].items():
            _, made_basis = _write_rest_shape_key(obj, kname, target_v, verts)
            created_basis = created_basis or made_basis
            created_keys.append(kname)

        sk = obj.data.shape_keys
        new_key_set = set(created_keys)
        if sk is not None:
            _remove_foot_drivers(sk)
            _remove_foot_fcurves(sk, keep_keys=new_key_set)
            for kb in reversed(list(sk.key_blocks)):
                if _is_angelo_foot_key(kb.name) and kb.name not in new_key_set:
                    obj.shape_key_remove(kb)

        inv_mw = obj.matrix_world.inverted()
        for sfx, zinfo in built["foot_zones"].items():
            zinfo["anchors_local"] = {
                ak: [round(float(lv.x), 5), round(float(lv.y), 5), round(float(lv.z), 5)]
                for ak, av in (zinfo.get("anchors") or {}).items()
                for lv in (inv_mw @ Vector((float(av[0]), float(av[1]), float(av[2]))),)
            }
            fb = _find_bone_name(arm_obj, sfx, role="foot") if arm_obj is not None else None
            tb = _find_bone_name(arm_obj, sfx, role="toe") if arm_obj is not None else None
            zinfo["foot_bone"], zinfo["toe_bone"] = fb, tb
            z_sole_side = float(zinfo.get("sole_z_rest", sole_z_rest))
            if arm_obj is not None and fb is not None:
                z_fb = float((arm_obj.matrix_world @ arm_obj.data.bones[fb].head_local).z)
                zinfo["rest_foot_bone_offset_z"] = round(max(0.005, z_fb - z_sole_side), 5)
            if arm_obj is not None and tb is not None:
                z_tb = float((arm_obj.matrix_world @ arm_obj.data.bones[tb].head_local).z)
                zinfo["rest_toe_bone_offset_z"] = round(max(0.002, z_tb - z_sole_side), 5)

        recipe = {
            "version": 2, "mode": built["mode"], "facing_axis": built["facing_axis"],
            "forward_xy": built["forward_xy"], "ground_z": built["ground_z"],
            "sole_z_rest": round(sole_z_rest, 5),
            "rest_obj_offset_z": round(float(obj.matrix_world.translation.z) - sole_z_rest, 5),
            "rest_vertex_count": len(obj.data.vertices), "created_basis": created_basis,
            "is_standalone": built["is_standalone"],
            "armature": arm_obj.name if arm_obj is not None else None,
            "floor_object": floor_obj.name if floor_obj is not None else None,
            "contact_margin_mm": resolve_param(p, None, "contact_margin_mm"),
            "press_depth_mm": resolve_param(p, None, "press_depth_mm"),
            "single_support_boost": resolve_param(p, None, "single_support_boost"),
            "attack_ms": resolve_param(p, None, "attack_ms"),
            "release_ms": resolve_param(p, None, "release_ms"),
            "foot_zones": built["foot_zones"],
        }
        obj.data[FOOT_CONTACT_PROP] = json.dumps(recipe, sort_keys=True)
        drv_info = {"installed": 0, "drivers": [], "driver_mode": "NONE", "warnings": []}
        if bool(p.get("install_drivers", True)):
            drv_info = install_drivers_from_recipe(
                obj, recipe, arm_obj=arm_obj, floor_obj=floor_obj,
                contact_margin_m=recipe["contact_margin_mm"] * 0.001,
                press_depth_m=recipe["press_depth_mm"] * 0.001,
                depsgraph=dg,
            )
        obj.data.update()
        _maybe_update(context)
        return make_success_receipt(
            "char_foot_contact", changed=[{"name": obj.name, "type": "OBJECT"}],
            details={
                "object": obj.name, "mode": built["mode"], "facing_axis": built["facing_axis"],
                "ground_z": built["ground_z"], "shape_keys": created_keys,
                "max_displacement_mm": built["max_displacement_mm"], "drivers": drv_info,
            },
        )

    recipe = _read_recipe(obj)
    if recipe is None:
        return make_error_receipt(
            "char_foot_contact", "NOT_CONFIGURED",
            f"Run char_foot_contact SETUP_SHAPES on '{obj.name}' before {op}.",
            suggested_call={"kind": "char_foot_contact", "parameters": {"operation": "SETUP_SHAPES", "target_object": obj.name}},
        )

    if op == "INSTALL_DRIVERS":
        if arm_obj is None and recipe.get("armature"):
            arm_obj = _resolve_obj(context, recipe["armature"], expected_type="ARMATURE")
        if floor_obj is None and recipe.get("floor_object"):
            floor_obj = _resolve_obj(context, recipe["floor_object"])
        try:
            validate_flat_floor_for_drivers(floor_obj, depsgraph=dg)
        except ValueError as exc:
            return make_error_receipt("char_foot_contact", "VALIDATION", str(exc), field="floor_object")
        _journal_foot_contact_state(context, obj)
        drv_info = install_drivers_from_recipe(
            obj, recipe, arm_obj=arm_obj, floor_obj=floor_obj,
            contact_margin_m=resolve_param(p, recipe, "contact_margin_mm") * 0.001,
            press_depth_m=resolve_param(p, recipe, "press_depth_mm") * 0.001,
            depsgraph=dg,
        )
        _maybe_update(context)
        return make_success_receipt("char_foot_contact", changed=[{"name": obj.name, "type": "OBJECT"}], details=drv_info)

    if op == "BAKE_ANIMATION":
        if arm_obj is None and recipe.get("armature"):
            arm_obj = _resolve_obj(context, recipe["armature"], expected_type="ARMATURE")
        if floor_obj is None and recipe.get("floor_object"):
            floor_obj = _resolve_obj(context, recipe["floor_object"])
        _journal_foot_contact_state(context, obj)
        try:
            baked = fc_bake.bake_contact_animation(
                context, obj, recipe, p, arm_obj=arm_obj, floor_obj=floor_obj, update_fn=_maybe_update,
            )
        except Exception as exc:
            code = getattr(exc, "code", None) or getattr(exc, "refusal_code", None) or "VALIDATION"
            return make_error_receipt("char_foot_contact", str(code), str(exc))
        return make_success_receipt("char_foot_contact", changed=[{"name": obj.name, "type": "OBJECT"}], details=baked)

    return make_error_receipt("char_foot_contact", "UNSUPPORTED_OP", f"Unknown char_foot_contact operation: {op}", field="operation")
