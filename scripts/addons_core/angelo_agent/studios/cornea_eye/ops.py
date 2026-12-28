# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 dispatch for ``cornea_eye_ops`` (9 operations, linked/shared-mesh safe, partial-update preserving)."""

from __future__ import annotations

import json
from pathlib import Path
import time

from .._shared.fingerprint import sanitize_identifier
from .._shared.image_io import probe_image_header
from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from ...v300_path_guard import require_read_path, require_write_path
from .bake import bake_portable_fallback
from .detect import detect_eye_setup, inspect_cornea_scene, summarize_detect_receipt
from .emitters import generate_runtime_bundle, write_runtime_bundle
from .mesh import build_eyeball_pair
from .node_groups import UV_MAP_EYE, UV_MAP_GAZE
from .nodes import (
    CORNEA_MAT_TAG,
    apply_params_to_cornea_material,
    build_or_update_cornea_eye_material,
    read_cornea_material_params,
)
from .spec import CORNEA_EYE_SCHEMA, EYE_RUNTIME_TARGETS, resolve_eye_params
from .upgrade import run_restore_eyes, run_upgrade_eyes

_ALLOWED_KEYS = frozenset(CORNEA_EYE_SCHEMA["properties"].keys())


def _is_linked(id_block) -> bool:
    if id_block is None:
        return False
    if getattr(id_block, "library", None) is not None:
        return True
    ov = getattr(id_block, "override_library", None)
    return ov is not None and not getattr(ov, "is_system_override", False)


def _check_linked_object_and_data(obj, kind="cornea_eye_ops"):
    if _is_linked(obj):
        return make_error_receipt(kind, "LINKED_DATA", f"Refusing to mutate linked object '{obj.name}'.")
    if getattr(obj, "data", None) is not None and _is_linked(obj.data):
        return make_error_receipt(kind, "LINKED_DATA", f"Refusing to mutate linked mesh '{obj.data.name}'.")
    return None


def _check_shared_mesh(obj, allow_shared: bool, kind="cornea_eye_ops"):
    if getattr(obj, "data", None) is not None and obj.data.users > 1 and not allow_shared:
        return make_error_receipt(
            kind, "SHARED_MESH",
            f"Mesh '{obj.data.name}' is shared by {obj.data.users} objects; pass allow_shared_mesh=True to modify.",
        )
    return None


def _resolve_target_objects(context, p: dict) -> list:
    import bpy

    objs = []
    for name in (p.get("eye_objects") or ()):
        o = bpy.data.objects.get(str(name))
        if o is not None and o.type == "MESH" and o not in objs:
            objs.append(o)
    for key in ("head_object", "target_object"):
        if p.get(key):
            o = bpy.data.objects.get(str(p[key]))
            if o is not None and o.type == "MESH" and o not in objs:
                objs.append(o)
    if not objs:
        act = getattr(context, "active_object", None)
        if act is not None and act.type == "MESH":
            objs.append(act)
    return objs


def _resolve_armature(context, p: dict):
    import bpy

    for key in ("head_object", "target_object"):
        o = bpy.data.objects.get(str(p[key])) if p.get(key) else None
        if o is not None:
            if o.type == "ARMATURE":
                return o
            for mod in getattr(o, "modifiers", ()):
                if mod.type == "ARMATURE" and mod.object is not None:
                    return mod.object
            if o.parent is not None and o.parent.type == "ARMATURE":
                return o.parent
    act = getattr(context, "active_object", None)
    if act is not None and act.type == "ARMATURE":
        return act
    return None


def _load_or_lookup_iris_image(p: dict, *, context=None):
    import bpy

    if p.get("iris_image"):
        img = bpy.data.images.get(str(p["iris_image"]))
        if img is None:
            return None, make_error_receipt("cornea_eye_ops", "NOT_FOUND", f"Iris image '{p['iris_image']}' not found.", field="iris_image")
        if _is_linked(img):
            return None, make_error_receipt("cornea_eye_ops", "LINKED_DATA", f"Refusing to mutate linked image '{img.name}'.", field="iris_image")
        return img, None
    if p.get("iris_image_path"):
        try:
            safe_p = require_read_path(str(p["iris_image_path"]), forbid_symlinks=True)
            probe_image_header(safe_p)
        except Exception as exc:  # noqa: BLE001
            return None, make_error_receipt("cornea_eye_ops", "PATH_REFUSED", str(exc), field="iris_image_path")
        img = bpy.data.images.load(str(safe_p), check_existing=True)
        img.pack()
        if context is not None and hasattr(context, "track_id"):
            context.track_id(img)
        return img, None
    return None, None


def _echo_optical_summary(resolved: dict) -> dict:
    return {
        "preset": resolved["preset"],
        "pupil_shape": resolved["pupil_shape"],
        "pupil_dilation": round(float(resolved["pupil_dilation"]), 4),
        "ior": round(float(resolved["ior"]), 4),
        "bowl_curvature": round(float(resolved["bowl_curvature"]), 4),
        "caustic_strength": round(float(resolved["caustic_strength"]), 4),
        "eyeshine_strength": round(float(resolved["eyeshine_strength"]), 4),
        "iris_image_weight": round(float(resolved["iris_image_weight"]), 4),
        "shader_profile": resolved["shader_profile"],
    }


def apply_cornea_eye_ops(context, operation: dict) -> dict:
    """Execute ``cornea_eye_ops`` live inside Blender 5.3."""
    import bpy

    t0 = time.perf_counter()
    p = dict(operation.get("parameters") or {})
    op = str(p.get("operation") or "INSPECT").upper()
    key_err = validate_allowed_keys(p, _ALLOWED_KEYS, "cornea_eye_ops", op)
    if key_err is not None:
        return key_err

    scene = context.scene
    allow_shared = bool(p.get("allow_shared_mesh", False))
    is_full = str(p.get("receipt") or "SUMMARY").upper() == "FULL"

    if op == "INSPECT":
        info = inspect_cornea_scene(scene, target_object=p.get("target_object"))
        info["next"] = (
            "Run cornea_eye_ops(operation='UPGRADE') to restore drifted GNM materials."
            if info.get("has_drift")
            else (
                "Run cornea_eye_ops(operation='APPLY_MATERIAL') to tune optics, BAKE_FALLBACK for glTF/Quest, or EXPORT_RUNTIME for engine shaders."
                if info.get("count")
                else "Run cornea_eye_ops(operation='DETECT') on an existing character or BUILD_PAIR to create anatomical eyeballs."
            )
        )
        return make_measured_receipt(
            "cornea_eye_ops", op, measured=info, scene_changed=False, undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "DETECT":
        det = detect_eye_setup(
            scene,
            target_object=p.get("target_object"),
            eye_objects=p.get("eye_objects"),
            head_object=p.get("head_object"),
        )
        summary = summarize_detect_receipt(det, full=is_full)
        summary["next"] = (
            f"Run cornea_eye_ops(operation='UPGRADE', frame='{det.get('recommended_frame', 'UV')}') to install refraction & gaze UVs non-destructively."
            if det.get("found")
            else "No eye mesh detected; run cornea_eye_ops(operation='BUILD_PAIR') or pass explicit eye_objects / head_object."
        )
        return make_measured_receipt(
            "cornea_eye_ops", op, measured=summary, scene_changed=False, undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "EXPORT_RUNTIME":
        targets = p.get("targets") or list(EYE_RUNTIME_TARGETS)
        tier = str(p.get("tier") or "DESKTOP").upper()
        # Inherit target object's live cornea material params when no explicit preset/override overrides them
        base_mat_p = None
        ref_objs = _resolve_target_objects(context, p)
        if ref_objs:
            ref_mat = next((m for m in ref_objs[0].data.materials if m is not None and m.get(CORNEA_MAT_TAG)), None)
            base_mat_p = read_cornea_material_params(ref_mat)
        resolved_exp = resolve_eye_params(p, base_params=base_mat_p)

        if bool(p.get("dry_run", False)):
            bundle = generate_runtime_bundle(resolved_exp, targets=targets, tier=tier)
            measured = {
                "dry_run": True,
                "preset": resolved_exp["preset"],
                "targets": bundle["targets"],
                "tier": bundle["tier"],
                "file_count": len(bundle["files"]),
                "files": sorted(bundle["files"].keys()),
                "manifest": bundle["manifest"],
                "next": "Re-run EXPORT_RUNTIME with dry_run=False and output_dir='<folder>' to write MIT shaders + SHA-256 manifest.json to disk.",
            }
            if is_full:
                measured["sources"] = bundle["files"]
            return make_measured_receipt(
                "cornea_eye_ops", op, measured=measured, scene_changed=False, undo_steps=0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        if not p.get("output_dir"):
            return make_error_receipt(
                "cornea_eye_ops", "VALIDATION",
                "EXPORT_RUNTIME requires output_dir when dry_run=False (or pass dry_run=True to preview in memory).",
                field="output_dir",
            )
        try:
            safe_out = require_write_path(str(p["output_dir"]), forbid_symlinks=True)
            res = write_runtime_bundle(safe_out, resolved_exp, targets=targets, tier=tier)
        except Exception as exc:  # noqa: BLE001
            return make_error_receipt("cornea_eye_ops", "PATH_REFUSED", str(exc), field="output_dir")
        res["preset"] = resolved_exp["preset"]
        res["next"] = "Export your eye mesh with explicit normals & MikkTSpace tangents (AngeloEye UV0 + AngeloEyeGaze UV1)."
        return make_measured_receipt(
            "cornea_eye_ops", op, measured=res,
            artifacts=[{"path": str(Path(safe_out) / rel), "kind": "shader"} for rel in sorted(res["files"].keys())],
            external_effects=[f"write_dir:{safe_out}"], scene_changed=False, undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "BUILD_PAIR":
        iris_img, img_err = _load_or_lookup_iris_image(p, context=context)
        if img_err is not None:
            return img_err
        resolved = resolve_eye_params(p)
        frame_req = str(p.get("frame") or "AUTO").upper()
        frame_mode = "OBJECT" if frame_req in ("AUTO", "OBJECT") else "UV"
        prefix = sanitize_identifier(str(p["name_prefix"]), prefix="Eye_") if p.get("name_prefix") else f"Angelo_CorneaEye_{resolved['preset']}"
        mat_name = prefix if prefix.startswith("Angelo_CorneaEye_") else f"Angelo_CorneaEye_{prefix}"
        mat = build_or_update_cornea_eye_material(
            mat_name, resolved, frame_mode=frame_mode, iris_image=iris_img, context=context, preserve_existing=False,
        )
        arm = _resolve_armature(context, p) if bool(p.get("parent_bones", False)) else None
        built = build_eyeball_pair(scene, p, mat=mat, armature=arm, frame_mode=frame_mode, context=context)
        return make_measured_receipt(
            "cornea_eye_ops", op,
            measured={
                "eye_objects": built["eye_objects"],
                "parented_bones": built["parented_bones"],
                "material": mat.name,
                "frame": frame_mode,
                **_echo_optical_summary(resolved),
                "verts_per_eye": built["verts_per_eye"],
                "polys_per_eye": built["polys_per_eye"],
                "ipd_mm": built["ipd_mm"],
                "next": "Run APPLY_MATERIAL for partial optical tweaks, SET_IRIS_IMAGE to bind a photo iris, or EXPORT_RUNTIME for MIT engine shaders.",
            },
            changed=[{"name": n, "type": "OBJECT"} for n in built["eye_objects"]] + [{"name": mat.name, "type": "MATERIAL"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "APPLY_MATERIAL":
        objs = _resolve_target_objects(context, p)
        if not objs:
            return make_error_receipt("cornea_eye_ops", "NOT_FOUND", "Select or specify a target eyeball mesh first.")
        for o in objs:
            err = _check_linked_object_and_data(o) or _check_shared_mesh(o, allow_shared)
            if err is not None:
                return err
            for m in o.data.materials:
                if m is not None and _is_linked(m):
                    return make_error_receipt("cornea_eye_ops", "LINKED_DATA", f"Refusing to mutate linked material '{m.name}'.")
        iris_img, img_err = _load_or_lookup_iris_image(p, context=context)
        if img_err is not None:
            return img_err

        existing_cornea = next(
            (m for o in objs for m in o.data.materials if m is not None and m.get(CORNEA_MAT_TAG)),
            None,
        )
        # Refuse silently clobbering slot 0 (e.g. skin) on a multi-material non-cornea mesh -> guide to UPGRADE
        if existing_cornea is None and any(len(o.data.materials) > 1 for o in objs):
            return make_error_receipt(
                "cornea_eye_ops", "VALIDATION",
                "Target mesh has multiple material slots and no Cornea Eye material yet; run operation='UPGRADE' so only eye slots are modified.",
            )

        frame_req = str(p.get("frame") or "AUTO").upper()
        if frame_req == "AUTO":
            if existing_cornea is not None and existing_cornea.get("angelo_cornea_frame") in ("OBJECT", "UV"):
                frame_mode = str(existing_cornea.get("angelo_cornea_frame"))
            else:
                has_gaze_uv = all(UV_MAP_EYE in o.data.uv_layers and UV_MAP_GAZE in o.data.uv_layers for o in objs)
                skinned = any(any(mod.type == "ARMATURE" for mod in o.modifiers) for o in objs)
                frame_mode = "UV" if (skinned or has_gaze_uv) else "OBJECT"
        else:
            frame_mode = frame_req

        mat_name = existing_cornea.name if existing_cornea is not None else f"Angelo_CorneaEye_{sanitize_identifier(objs[0].name)}"
        mat = build_or_update_cornea_eye_material(
            mat_name, p, frame_mode=frame_mode, existing_material=existing_cornea, iris_image=iris_img,
            context=context, preserve_existing=True,
        )
        resolved = read_cornea_material_params(mat) or resolve_eye_params(p)
        for o in objs:
            if len(o.data.materials) == 0:
                o.data.materials.append(mat)
            else:
                replaced = False
                for i, m in enumerate(o.data.materials):
                    if m is not None and m.get(CORNEA_MAT_TAG):
                        o.data.materials[i] = mat
                        replaced = True
                if not replaced:
                    o.data.materials[0] = mat
        return make_measured_receipt(
            "cornea_eye_ops", op,
            measured={
                "objects": [o.name for o in objs],
                "material": mat.name,
                "frame": frame_mode,
                **_echo_optical_summary(resolved),
                "next": "Run BAKE_FALLBACK for glTF/VRM/Quest maps or EXPORT_RUNTIME for live engine shaders.",
            },
            changed=[{"name": mat.name, "type": "MATERIAL"}] + [{"name": o.name, "type": "OBJECT"} for o in objs],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "UPGRADE":
        return run_upgrade_eyes(
            context, scene, p, t0, allow_shared=allow_shared,
            check_linked=_check_linked_object_and_data,
            check_shared=_check_shared_mesh,
            load_iris=_load_or_lookup_iris_image,
            echo_summary=_echo_optical_summary,
        )

    if op == "SET_IRIS_IMAGE":
        objs = _resolve_target_objects(context, p)
        if not objs:
            return make_error_receipt("cornea_eye_ops", "NOT_FOUND", "Select or specify an eye object to bind an iris image.")
        for o in objs:
            err = _check_linked_object_and_data(o) or _check_shared_mesh(o, allow_shared)
            if err is not None:
                return err
        iris_img, img_err = _load_or_lookup_iris_image(p, context=context)
        if img_err is not None:
            return img_err
        if iris_img is None:
            return make_error_receipt("cornea_eye_ops", "VALIDATION", "SET_IRIS_IMAGE requires iris_image or iris_image_path.", field="iris_image")

        # Respect existing portrait stamp unless caller explicitly supplied iris_pupil_ref
        if p.get("iris_pupil_ref") is not None:
            eff_pupil_ref = float(p["iris_pupil_ref"])
            iris_img["angelo_iris_pupil_r"] = eff_pupil_ref
        else:
            eff_pupil_ref = float(iris_img.get("angelo_iris_pupil_r", 0.30))
            if "angelo_iris_pupil_r" not in iris_img:
                iris_img["angelo_iris_pupil_r"] = eff_pupil_ref
        iris_img["angelo_iris_limbus_r"] = 1.0
        eff_weight = 1.0 if p.get("iris_image_weight") is None else float(p["iris_image_weight"])
        patch = {**p, "iris_pupil_ref": eff_pupil_ref, "iris_image_weight": eff_weight}

        updated_mats = []
        seen_mats = set()
        for o in objs:
            c_slots = [(i, m) for i, m in enumerate(o.data.materials) if m is not None and m.get(CORNEA_MAT_TAG)]
            if not c_slots:
                if len(o.data.materials) > 1:
                    return make_error_receipt(
                        "cornea_eye_ops", "VALIDATION",
                        f"Object '{o.name}' has multiple material slots and no Cornea Eye material; run UPGRADE first.",
                    )
                has_gaze = UV_MAP_EYE in o.data.uv_layers and UV_MAP_GAZE in o.data.uv_layers
                fmode = "UV" if has_gaze else "OBJECT"
                mat = build_or_update_cornea_eye_material(
                    f"Angelo_CorneaEye_{sanitize_identifier(o.name)}", patch, frame_mode=fmode,
                    iris_image=iris_img, context=context, preserve_existing=False,
                )
                if len(o.data.materials) == 0:
                    o.data.materials.append(mat)
                else:
                    o.data.materials[0] = mat
                if mat.name not in seen_mats:
                    seen_mats.add(mat.name)
                    updated_mats.append(mat)
            else:
                for si, m in c_slots:
                    if _is_linked(m):
                        return make_error_receipt("cornea_eye_ops", "LINKED_DATA", f"Refusing to mutate linked material '{m.name}'.")
                    # Clone material if mirror_iris is explicitly toggled on a shared pair material so Eye_L isn't flipped!
                    if p.get("mirror_iris") is not None and m.users > 1 and len(objs) == 1:
                        m = m.copy()
                        m.name = f"{m.name}_{sanitize_identifier(o.name)}"
                        m.use_fake_user = False
                        if hasattr(context, "track_id"):
                            context.track_id(m)
                        o.data.materials[si] = m
                    if m.name not in seen_mats:
                        apply_params_to_cornea_material(m, patch, iris_image=iris_img, preserve_existing=True)
                        seen_mats.add(m.name)
                        updated_mats.append(m)

        return make_measured_receipt(
            "cornea_eye_ops", op,
            measured={
                "image": iris_img.name,
                "materials": [m.name for m in updated_mats],
                "iris_pupil_ref": eff_pupil_ref,
                "iris_image_weight": eff_weight,
                "next": "Run APPLY_MATERIAL(pupil_dilation=...) to verify dynamic pupil dilation over the bound iris texture.",
            },
            changed=[{"name": m.name, "type": "MATERIAL"} for m in updated_mats],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "BAKE_FALLBACK":
        objs = _resolve_target_objects(context, p)
        if not objs:
            return make_error_receipt("cornea_eye_ops", "NOT_FOUND", "Select or specify an eye object for BAKE_FALLBACK.")
        obj = objs[0]
        err = _check_linked_object_and_data(obj)
        if err is not None:
            return err
        cmat = next((m for m in obj.data.materials if m is not None and m.get(CORNEA_MAT_TAG)), None)
        if cmat is None:
            return make_error_receipt("cornea_eye_ops", "NOT_FOUND", f"Object '{obj.name}' has no Angelo Cornea Eye material; run APPLY_MATERIAL or UPGRADE first.")
        return bake_portable_fallback(context, obj, cmat, p, t0)

    if op == "RESTORE":
        return run_restore_eyes(
            _resolve_target_objects(context, p), t0, allow_shared=allow_shared,
            check_linked=_check_linked_object_and_data,
            check_shared=_check_shared_mesh,
        )

    return make_error_receipt("cornea_eye_ops", "UNSUPPORTED_OP", f"Unknown cornea_eye_ops operation: {op}", field="operation")


__all__ = ("apply_cornea_eye_ops",)
