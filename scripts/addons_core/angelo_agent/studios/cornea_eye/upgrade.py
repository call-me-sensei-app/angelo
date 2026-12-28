# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Non-destructive ``UPGRADE`` & ``RESTORE`` handlers for ``cornea_eye_ops``."""

from __future__ import annotations

import json
import time

from .._shared.fingerprint import sanitize_identifier
from .._shared.validation import make_error_receipt, make_measured_receipt
from .detect import detect_eye_setup
from .mesh import CORNEA_META_PROP, bake_eye_uvs_on_existing_mesh, check_mesh_has_ngons
from .node_groups import UV_MAP_EYE, UV_MAP_GAZE
from .nodes import CORNEA_MAT_TAG, build_or_update_cornea_eye_material, read_cornea_material_params
from .spec import resolve_eye_params


def run_upgrade_eyes(
    context,
    scene,
    p: dict,
    t0: float,
    *,
    allow_shared: bool,
    check_linked,
    check_shared,
    load_iris,
    echo_summary,
) -> dict:
    """Detect, validate upfront, bake gaze/eye UVs & install Cornea Eye material non-destructively."""
    import bpy

    det = detect_eye_setup(
        scene, target_object=p.get("target_object"), eye_objects=p.get("eye_objects"), head_object=p.get("head_object"),
    )
    if not det.get("regions"):
        return make_error_receipt("cornea_eye_ops", "NOT_FOUND", "No eye geometry detected to upgrade; pass target_object, head_object, or eye_objects.")

    if det["topology"] == "SEPARATE_OBJECTS":
        target_objs = [bpy.data.objects[n] for n in det.get("eye_objects", ()) if n in bpy.data.objects]
    else:
        o0 = bpy.data.objects.get(det.get("object") or "")
        target_objs = [o0] if o0 is not None else []
    if not target_objs:
        return make_error_receipt("cornea_eye_ops", "NOT_FOUND", "Detected eye object no longer exists.")

    for o in target_objs:
        err = check_linked(o) or check_shared(o, allow_shared)
        if err is not None:
            return err
        has_ngon, max_v = check_mesh_has_ngons(o.data)
        if has_ngon:
            return make_error_receipt(
                "cornea_eye_ops", "NGON_TOPOLOGY",
                f"Mesh '{o.data.name}' contains an n-gon ({max_v} verts); triangulate eye regions before UPGRADE.",
            )

    iris_img, img_err = load_iris(p, context=context)
    if img_err is not None:
        return img_err

    fit_r_m = float(det["regions"][0].get("radius", 0.012))
    scale_r = max(0.004, fit_r_m) / 0.012
    p_dims = dict(p)
    if p_dims.get("eyeball_radius_mm") is None:
        p_dims["eyeball_radius_mm"] = round(fit_r_m * 1000.0, 3)
    if p_dims.get("cornea_radius_mm") is None:
        p_dims["cornea_radius_mm"] = round(7.8 * scale_r, 3)
    if p_dims.get("limbus_radius_mm") is None:
        p_dims["limbus_radius_mm"] = round(5.85 * scale_r, 3)

    existing_cornea = next(
        (m for o in target_objs for m in o.data.materials if m is not None and m.get(CORNEA_MAT_TAG)),
        None,
    )
    frame_req = str(p.get("frame") or "AUTO").upper()
    frame_mode = det["recommended_frame"] if frame_req == "AUTO" else frame_req

    mat_name = existing_cornea.name if existing_cornea is not None else f"Angelo_CorneaEye_{sanitize_identifier(target_objs[0].name)}"
    mat = build_or_update_cornea_eye_material(
        mat_name, p_dims, frame_mode=frame_mode, existing_material=existing_cornea, iris_image=iris_img,
        context=context, preserve_existing=(existing_cornea is not None),
    )
    resolved = read_cornea_material_params(mat) or resolve_eye_params(p_dims)

    upgraded_names = []
    for o in target_objs:
        me = o.data
        raw_meta = o.get(CORNEA_META_PROP)
        prev_meta = json.loads(raw_meta) if isinstance(raw_meta, str) and raw_meta.startswith("{") else {}
        if prev_meta.get("restore_slots_recorded"):
            restore_slots = list(prev_meta.get("restore_slots") or ())
            orig_slot_count = int(prev_meta.get("orig_slot_count", len(restore_slots)))
        else:
            restore_slots = [{"slot": i, "material": (m.name if m is not None else None)} for i, m in enumerate(me.materials)]
            orig_slot_count = len(me.materials)
        added_uvs = list(prev_meta.get("added_uvs") or [])
        for u_name in (UV_MAP_EYE, UV_MAP_GAZE):
            if u_name not in me.uv_layers and u_name not in added_uvs:
                added_uvs.append(u_name)

        obj_regions = [r for r in det["regions"] if r.get("object", det.get("object")) == o.name]
        bake_eye_uvs_on_existing_mesh(me, obj_regions, resolved)

        slots = det["target_slots"] if det["topology"] != "SEPARATE_OBJECTS" else (obj_regions[0].get("target_slots") or [0])
        if len(me.materials) == 0:
            me.materials.append(mat)
        else:
            for si in slots:
                if 0 <= si < len(me.materials):
                    me.materials[si] = mat

        meta = {
            "schema": "angelo_cornea_eye_v1",
            "topology": det["topology"],
            "frame": frame_mode,
            "preset": resolved["preset"],
            "exterior_coverage": det.get("exterior_coverage", 1.0),
            "restore_slots_recorded": True,
            "orig_slot_count": orig_slot_count,
            "restore_slots": restore_slots,
            "added_uvs": added_uvs,
            "target_slots": slots,
        }
        o[CORNEA_META_PROP] = json.dumps(meta, sort_keys=True)
        upgraded_names.append(o.name)

    cov = float(det.get("exterior_coverage", 1.0))
    measured_up = {
        "upgraded_objects": upgraded_names,
        "topology": det["topology"],
        "frame": frame_mode,
        "material": mat.name,
        "fitted_radius_mm": round(fit_r_m * 1000.0, 2),
        "exterior_coverage": cov,
        "uv_maps_written": [UV_MAP_EYE, UV_MAP_GAZE],
        **echo_summary(resolved),
        "next": "Run APPLY_MATERIAL to tweak optics, SET_IRIS_IMAGE for a photo iris, or RESTORE to revert slots and UVs cleanly.",
    }
    if cov < 0.5:
        measured_up["warning"] = f"Low exterior cornea shell coverage ({cov:.2f}); inner sclera/iris shell may be partially visible outside cornea dome."
    if det.get("non_uniform_scale"):
        measured_up["scale_warning"] = "Non-uniform object scale detected; apply Scale (Ctrl+A) for exact refraction geometry."
    return make_measured_receipt(
        "cornea_eye_ops", "UPGRADE", measured=measured_up,
        changed=[{"name": n, "type": "OBJECT"} for n in upgraded_names] + [{"name": mat.name, "type": "MATERIAL"}],
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
    )


def run_restore_eyes(objs: list, t0: float, *, allow_shared: bool, check_linked, check_shared) -> dict:
    """Restore original material slots (including 0-slot meshes) and remove added Cornea Eye UV layers."""
    import bpy

    if not objs:
        return make_error_receipt("cornea_eye_ops", "NOT_FOUND", "Select or specify an upgraded eye object to restore.")
    restored = []
    for o in objs:
        err = check_linked(o) or check_shared(o, allow_shared)
        if err is not None:
            return err
        raw = o.get(CORNEA_META_PROP)
        if not isinstance(raw, str) or not raw.startswith("{"):
            continue
        meta = json.loads(raw)
        me = o.data
        if meta.get("restore_slots_recorded") or meta.get("restore_slots"):
            orig_count = int(meta.get("orig_slot_count", len(meta.get("restore_slots") or ())))
            for entry in meta.get("restore_slots") or ():
                si = int(entry["slot"])
                mname = entry.get("material")
                if 0 <= si < len(me.materials):
                    me.materials[si] = bpy.data.materials.get(mname) if mname else None
            while len(me.materials) > orig_count:
                me.materials.pop()
        for u_name in meta.get("added_uvs") or ():
            uv = me.uv_layers.get(u_name)
            if uv is not None:
                me.uv_layers.remove(uv)
        if CORNEA_META_PROP in o:
            del o[CORNEA_META_PROP]
        restored.append(o.name)
    if not restored:
        return make_error_receipt("cornea_eye_ops", "NOT_FOUND", "No Cornea Eye restore metadata found on target object(s).")
    return make_measured_receipt(
        "cornea_eye_ops", "RESTORE",
        measured={"restored_objects": restored, "next": "Original eye material slots and UV maps have been restored."},
        changed=[{"name": n, "type": "OBJECT"} for n in restored],
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
    )


__all__ = ("run_restore_eyes", "run_upgrade_eyes")
