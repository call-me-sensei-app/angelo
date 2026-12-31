# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3 runtime execution kernels for ``flex_folds_ops`` (Full 3-Track Audit-Hardened Scope).

Fixes every Neon XHigh & Opus 5.6 XHigh ops finding:
- Strict target resolution (mistyped ``target_object`` refuses with close matches, NEVER edits active_object).
- Linked/overridden datablock & Edit-Mode guards (fail-closed ``READ_ONLY``/``WRONG_MODE``).
- Face-overlap material slot targeting + shared-material protection & owner ref-counting.
- Persistent explicit ``armature`` saved & restored across ``CONFIGURE`` / ``ADD_ZONE`` / ``PREVIEW_BEND``.
- Collision-free monotonic zone IDs, ``ADD_ZONE(joint=...)`` bone/center auto-resolution, and single-zone gizmo cleanup.
- Multi-joint-safe ``PREVIEW_BEND`` backup merging + ``QUATERNION``/``EULER``/``AXIS_ANGLE`` support + Rigify constraint warning.
- Per-material Albedo image tracing for ``RESTING_WRINKLES`` + ``show_when_bent`` + zero double ``hide_when_straight``.
- Pre-validated ``safe_filename`` + per-file ``require_write_path`` + pre-write ``overwrite`` check + ``disk_journal`` on ``EXPORT_RUNTIME``.
- Honest high-signal receipts (``changed``, ``warnings``, ``rest_stale``, ``zone_masked_strain``, ``next_actions``).
"""

from __future__ import annotations

import difflib
import json
import math
import uuid
from pathlib import Path

import bpy
import numpy as np
from mathutils import Euler, Quaternion

from ...refusal_codes import RefusalError
from ...v300_path_guard import require_write_path, safe_filename
from .emitters import emit_runtime_bundle
from .geonodes import (
    auto_detect_humanoid_zones,
    compute_topology_hash,
    find_armature_for_mesh,
    install_flex_folds_geonodes,
    match_joint_bones,
    remove_flex_folds_geonodes,
    resolve_joint_zone_spec,
    update_zone_mask_attributes,
)
from .gizmos import remove_single_zone_gizmo, remove_zone_gizmos, spawn_zone_gizmos, sync_zones_from_gizmos
from .math_core import (
    detect_resting_wrinkle_spots,
    rasterize_drawn_creases,
    synthesize_resting_wrinkle_suppression,
)
from .shader_graph import (
    remove_flex_folds_from_material,
    splice_flex_folds_into_material,
    trace_albedo_image_node,
)
from .spec import (
    ATTR_COMPRESS,
    ATTR_STRETCH,
    ATTR_ZONE_MASK,
    FLEX_MOD_NAME,
    FLEX_PREVIEW_BACKUP_PROP,
    FLEX_STATE_PROP,
    FLEX_TO_CLOTH_FABRIC,
    MAX_RESTING_PATCHES,
    MAX_ZONES,
    list_presets_payload,
    resolve_fabric_config,
)

_LAST_RECEIPT = {}


def last_flex_folds_receipt():
    return dict(_LAST_RECEIPT)


def _record_receipt(data):
    global _LAST_RECEIPT
    _LAST_RECEIPT = dict(data)
    return data


def _check_editable_block(blk, label):
    if blk is None:
        return
    if getattr(blk, "library", None) is not None or getattr(blk, "override_library", None) is not None:
        raise RefusalError(f"flex_folds_ops: {label} {blk.name!r} is linked or library-overridden", code="READ_ONLY")


def _resolve_obj(context, scene, ref):
    if not ref:
        return None
    objs = getattr(context, "objects", {}) or {}
    aliases = getattr(context, "aliases", {}) or {}
    if isinstance(ref, str) and ref in objs:
        return objs[ref]
    if isinstance(ref, str) and ref in aliases:
        return aliases[ref]
    if hasattr(context, "resolve"):
        try:
            return context.resolve(ref)
        except Exception:  # noqa: BLE001
            pass
    if scene is not None and ref in scene.objects:
        return scene.objects[ref]
    return bpy.data.objects.get(ref)


def _resolve_target_mesh(context, scene, operation):
    params = operation.get("parameters") or {}
    explicit_ref = params.get("target_object")
    op_target = operation.get("target")
    # Treat scene handle ``scn:...`` as untargeted so we don't match an object named "Scene".
    if op_target and str(op_target).startswith("scn:"):
        op_target = None
    ref = explicit_ref or op_target

    if ref:
        obj = _resolve_obj(context, scene, ref)
        if obj is None:
            pool = [o.name for o in (scene.objects if scene is not None else bpy.data.objects) if o.type == "MESH"]
            near = difflib.get_close_matches(str(ref), pool, n=3, cutoff=0.4)
            hint = f" (did you mean: {', '.join(near)})" if near else ""
            raise RefusalError(f"flex_folds_ops target_object {ref!r} was not found{hint}", code="VALIDATION")
    else:
        obj = getattr(context, "active_object", None) or getattr(bpy.context, "active_object", None)

    if obj is None or obj.type != "MESH":
        raise RefusalError(
            "flex_folds_ops requires a MESH target_object (or active mesh object)",
            code="VALIDATION",
        )
    return obj


def _resolve_armature(context, scene, params, obj, state=None):
    ref = params.get("armature")
    if ref:
        arm = _resolve_obj(context, scene, ref)
        if arm is None or arm.type != "ARMATURE":
            raise RefusalError(f"flex_folds_ops armature {ref!r} must resolve to an ARMATURE", code="VALIDATION")
        return arm
    saved = (state or {}).get("armature")
    if saved:
        arm = _resolve_obj(context, scene, saved)
        if arm is not None and arm.type == "ARMATURE":
            return arm
    return find_armature_for_mesh(obj)


def _load_state(obj):
    raw = obj.get(FLEX_STATE_PROP)
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                return data
        except (ValueError, TypeError):
            pass
    return None


def _save_state(obj, state):
    obj[FLEX_STATE_PROP] = json.dumps(state, sort_keys=True)


def _materials_overlapping_zones(obj, material_name=None):
    """Select only material slots explicitly named OR overlapping active fold/stretch zones (never eyes/hair!)."""
    if material_name:
        m = bpy.data.materials.get(material_name)
        if m is None:
            raise RefusalError(f"Material {material_name!r} not found", code="VALIDATION")
        return [m], False

    mats = list(obj.data.materials)
    non_null = [m for m in mats if m is not None]
    if not non_null:
        m = bpy.data.materials.new(f"{obj.name[:20]}_FlexFolds_Mat")
        if m.node_tree is None:
            m.use_nodes = True
        obj.data.materials.append(m)
        return [m], True

    if len(non_null) == 1:
        return [non_null[0]], False

    mesh = obj.data
    zm = mesh.attributes.get(ATTR_ZONE_MASK)
    if zm is None or len(zm.data) != len(mesh.vertices):
        return non_null, False
    n_v = len(mesh.vertices)
    w = np.empty(n_v, dtype=np.float32)
    zm.data.foreach_get("value", w)
    hit_slots = set()
    for poly in mesh.polygons:
        if any(w[vi] > 0.05 for vi in poly.vertices):
            hit_slots.add(poly.material_index)
    selected = [mats[i] for i in sorted(hit_slots) if 0 <= i < len(mats) and mats[i] is not None]
    return (selected or [non_null[0]]), False


def _prepare_target_materials(obj, material_name=None, *, allow_shared=False):
    """Validate linked status and protect shared materials from clobbering unrelated objects."""
    mats, created_mat = _materials_overlapping_zones(obj, material_name=material_name)
    out = []
    cloned = []
    for m in mats:
        _check_editable_block(m, "material")
        # If material is shared with OTHER objects and caller didn't opt into allow_shared, make a single-user copy
        # on this mesh's slots so Flex Folds never mutates unrelated objects!
        if not allow_shared and m.users > 1:
            other_users = [
                o.name for o in bpy.data.objects
                if o != obj and o.type == "MESH" and o.data is not None and m in list(o.data.materials)
            ]
            if other_users:
                m_copy = m.copy()
                m_copy.name = f"{m.name[:22]}_Flex"
                for slot_i, slot_m in enumerate(obj.data.materials):
                    if slot_m == m:
                        obj.data.materials[slot_i] = m_copy
                cloned.append({"original": m.name, "copy": m_copy.name, "preserved_objects": other_users})
                m = m_copy
        out.append(m)
    return out, created_mat, cloned


def _extract_albedo_rgba(mat):
    tex_node = trace_albedo_image_node(mat)
    if tex_node is None or tex_node.image is None:
        return None, None
    img = tex_node.image
    w, h = int(img.size[0]), int(img.size[1])
    if w < 16 or h < 16:
        return img, None
    buf = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(buf)
    return img, buf.reshape(h, w, 4)


def _write_packed_image(name, rgba_hw4, *, non_color=False, pack=True):
    h, w = int(rgba_hw4.shape[0]), int(rgba_hw4.shape[1])
    img = bpy.data.images.get(name)
    if img is not None and (int(img.size[0]) != w or int(img.size[1]) != h):
        bpy.data.images.remove(img)
        img = None
    if img is None:
        img = bpy.data.images.new(name=name, width=w, height=h, alpha=True, float_buffer=False)
    if non_color:
        from ... import color_spaces
        try:
            color_spaces.mark_stored(img.colorspace_settings)
        except (AttributeError, TypeError):
            pass
    img.pixels.foreach_set(np.clip(rgba_hw4, 0.0, 1.0).astype(np.float32).ravel())
    img.update()
    if pack:
        try:
            img.pack()
        except RuntimeError:
            pass
    return img


def _apply_material_splices(obj, state, *, mats=None, material_name=None):
    cfg = state["config"]
    drawn_img = state.get("drawn_image_name") or None
    rest_by_mat = state.get("resting_images_by_mat") or {}
    patches = state.get("resting_patches") or []
    rest_active = bool(patches) and state.get("preview_before_after") != "BEFORE"
    hide_str = float(max((p.get("hide_when_straight", 1.0) for p in patches), default=1.0))
    show_bent = float(max((p.get("show_when_bent", 0.65) for p in patches), default=0.65))

    if mats is None:
        mat_names = state.get("spliced_materials") or []
        if material_name:
            m = bpy.data.materials.get(material_name)
            if m is None:
                raise RefusalError(f"Material {material_name!r} not found", code="VALIDATION")
            mats = [m]
        elif mat_names:
            mats = [bpy.data.materials[n] for n in mat_names if n in bpy.data.materials]
        else:
            mats, _ = _materials_overlapping_zones(obj)

    spliced = []
    warnings = []
    for mat in mats:
        try:
            res = splice_flex_folds_into_material(
                mat,
                cfg,
                owner_name=obj.name,
                mask_image_name=cfg.get("mask_image") or None,
                drawn_image_name=drawn_img,
                resting_image_name=rest_by_mat.get(mat.name),
                hide_when_straight=hide_str,
                show_when_bent=show_bent,
                resting_active=rest_active and bool(rest_by_mat.get(mat.name)),
                show_compression=bool(cfg.get("show_compression", False)),
            )
        except ValueError as err:
            raise RefusalError(str(err), code="UNSUPPORTED") from err
        warnings.extend(res.get("warnings") or [])
        spliced.append(res)
    state["spliced_materials"] = [m.name for m in mats]
    return spliced, warnings


def _sample_live_strain_stats(obj, scene):
    """Evaluate depsgraph to report real raw & zone-masked strain (surfaces errors instead of faking 0)."""
    try:
        vl = scene.view_layers[0] if (scene is not None and scene.view_layers) else None
        if vl is not None:
            vl.update()
            dg = vl.depsgraph
        else:
            dg = bpy.context.evaluated_depsgraph_get()
        ev = obj.evaluated_get(dg)
        em = ev.to_mesh()
        try:
            n_v = len(em.vertices)
            c_attr = em.attributes.get(ATTR_COMPRESS)
            s_attr = em.attributes.get(ATTR_STRETCH)
            z_attr = em.attributes.get(ATTR_ZONE_MASK)
            c_arr = np.zeros(n_v, dtype=np.float32)
            s_arr = np.zeros(n_v, dtype=np.float32)
            z_arr = np.ones(n_v, dtype=np.float32)
            if c_attr is not None and len(c_attr.data) == n_v and n_v > 0:
                c_attr.data.foreach_get("value", c_arr)
            if s_attr is not None and len(s_attr.data) == n_v and n_v > 0:
                s_attr.data.foreach_get("value", s_arr)
            if z_attr is not None and len(z_attr.data) == n_v and n_v > 0:
                z_attr.data.foreach_get("value", z_arr)
            masked_c = c_arr * z_arr
            return {
                "evaluated_vertices": n_v,
                "max_compression": round(float(c_arr.max()) if n_v else 0.0, 4),
                "mean_compression": round(float(c_arr.mean()) if n_v else 0.0, 4),
                "peak_visible_gate": round(float(masked_c.max()) if n_v else 0.0, 4),
                "max_stretch": round(float(s_arr.max()) if n_v else 0.0, 4),
                "mean_stretch": round(float(s_arr.mean()) if n_v else 0.0, 4),
            }
        finally:
            ev.to_mesh_clear()
    except Exception as exc:  # noqa: BLE001
        return {"evaluated_vertices": len(obj.data.vertices), "strain_error": str(exc)}


def _snapshot_pose_bone(pb):
    return {
        "mode": pb.rotation_mode,
        "quat": [float(x) for x in pb.rotation_quaternion],
        "euler": [float(x) for x in pb.rotation_euler],
        "axis_angle": [float(x) for x in pb.rotation_axis_angle],
    }


def _restore_one_pose_bone(pb, snap):
    pb.rotation_mode = snap.get("mode", "XYZ")
    if "quat" in snap:
        pb.rotation_quaternion = tuple(snap["quat"])
    if "euler" in snap:
        pb.rotation_euler = tuple(snap["euler"])
    if "axis_angle" in snap:
        pb.rotation_axis_angle = tuple(snap["axis_angle"])


def _restore_preview_pose(arm_obj):
    if arm_obj is None or arm_obj.type != "ARMATURE":
        return {"restored": False, "bones": []}
    raw = arm_obj.get(FLEX_PREVIEW_BACKUP_PROP)
    if not raw:
        return {"restored": False, "bones": []}
    try:
        backup = json.loads(str(raw))
    except (ValueError, TypeError):
        del arm_obj[FLEX_PREVIEW_BACKUP_PROP]
        return {"restored": False, "bones": []}
    restored_bones = []
    for bname, snap in backup.items():
        pb = arm_obj.pose.bones.get(bname)
        if pb is not None:
            _restore_one_pose_bone(pb, snap)
            restored_bones.append(bname)
    del arm_obj[FLEX_PREVIEW_BACKUP_PROP]
    return {"restored": True, "bones": restored_bones}


def _cleanup_generated_images(state):
    removed = []
    if not state:
        return removed
    names = []
    if state.get("drawn_image_name"):
        names.append(state["drawn_image_name"])
    for nm in (state.get("resting_images_by_mat") or {}).values():
        if nm:
            names.append(nm)
    for nm in names:
        img = bpy.data.images.get(nm)
        if img is not None and img.users <= 1:
            bpy.data.images.remove(img)
            removed.append(nm)
    return removed


def _bake_quest_fallback_textures(obj, state, out_dir, resolution=512, *, overwrite=False, disk_journal=None):
    from ...wrinkle_map_baker import _ensure_uv_map, _extract_mesh_and_uv_arrays
    from ...wrinkle_tension_engine import (
        compute_vertex_tangent_basis,
        compute_wrinkle_crease_ao,
        encode_tangent_space_normals,
        rasterize_uv_attribute,
        solve_physics_wrinkle_states,
    )

    res = max(128, min(2048, int(resolution)))
    prefix = safe_filename(obj.name[:24])
    cfg = (state or {}).get("config") or {}
    cloth_preset = FLEX_TO_CLOTH_FABRIC.get(str(cfg.get("fabric_preset", "COTTON")).upper(), "COTTON_POPLIN")

    planned = (
        ("normal_compress", f"{prefix}_FlexFolds_NormalCompress.png", (0.5, 0.5, 1.0, 1.0)),
        ("normal_stretch", f"{prefix}_FlexFolds_NormalStretch.png", (0.5, 0.5, 1.0, 1.0)),
        ("crease_ao", f"{prefix}_FlexFolds_CreaseAO.png", (1.0, 1.0, 1.0, 1.0)),
    )
    out_p = Path(out_dir)
    for _key, fname, _def in planned:
        dest = out_p / fname
        require_write_path(str(dest), forbid_symlinks=True)
        if dest.exists() and not overwrite:
            raise RefusalError(f"Export file already exists (set overwrite=True): {dest}", code="VALIDATION")

    uv_name = _ensure_uv_map(obj)
    v0, edges, tris, uvs = _extract_mesh_and_uv_arrays(obj, uv_name)
    if len(v0) < 3 or len(tris) == 0:
        return {}
    vc, vs = solve_physics_wrinkle_states(v0, edges, tris, fabric_preset=cloth_preset, sim_steps=10)
    bt, bb, bn = compute_vertex_tangent_basis(v0, uvs, tris)
    n_comp, _, _ = encode_tangent_space_normals(vc, tris, bt, bb, bn)
    n_str, _, _ = encode_tangent_space_normals(vs, tris, bt, bb, bn)
    ao = compute_wrinkle_crease_ao(vc, edges, tris)
    arrays = {"normal_compress": n_comp, "normal_stretch": n_str, "crease_ao": ao}

    baked = {}
    out_p.mkdir(parents=True, exist_ok=True)
    for key, fname, def_col in planned:
        buf = rasterize_uv_attribute(uvs, tris, arrays[key], res, res, default_rgba=def_col)
        img = _write_packed_image(f"__ff_bake_{fname}", buf, non_color=True, pack=False)
        dest = out_p / fname
        img.filepath_raw = str(dest)
        img.file_format = "PNG"
        img.save()
        bpy.data.images.remove(img)
        if disk_journal is not None:
            disk_journal.append(str(dest))
        baked[key] = fname
    return baked


def apply_flex_folds_ops(context, operation):
    """Staged / live execution entrypoint for ``flex_folds_ops``."""
    params = operation.get("parameters") or {}
    op = str(params.get("operation") or "INSPECT").upper()
    scene = getattr(context, "scene", None) or bpy.context.scene

    if op == "LIST_PRESETS":
        return _record_receipt({"operation": "LIST_PRESETS", **list_presets_payload()})

    obj = _resolve_target_mesh(context, scene, operation)
    state = _load_state(obj)
    arm_obj = _resolve_armature(context, scene, params, obj, state=state)

    if op == "INSPECT":
        installed = FLEX_MOD_NAME in obj.modifiers and state is not None
        strain = _sample_live_strain_stats(obj, scene) if installed else {}
        cur_topo = compute_topology_hash(obj.data)
        rest_stale = bool(installed and state.get("topology_hash") and state.get("topology_hash") != cur_topo)
        warnings = []
        if rest_stale:
            warnings.append({"code": "REST_STALE", "message": "Mesh topology changed since QUICK_SETUP; re-run CONFIGURE or QUICK_SETUP."})
        return _record_receipt({
            "operation": "INSPECT",
            "object": obj.name,
            "installed": installed,
            "armature": arm_obj.name if arm_obj is not None else None,
            "rest_stale": rest_stale,
            "state": state,
            "live_strain": strain,
            "preview_pose_active": bool(arm_obj is not None and FLEX_PREVIEW_BACKUP_PROP in arm_obj),
            "warnings": warnings,
        })

    # All mutating operations enforce editable datablocks & Object Mode on target mesh.
    _check_editable_block(obj, "object")
    _check_editable_block(obj.data, "mesh")
    if arm_obj is not None and op == "PREVIEW_BEND":
        _check_editable_block(arm_obj, "armature")
    if op != "EXPORT_RUNTIME" and getattr(obj, "mode", "OBJECT") == "EDIT":
        raise RefusalError(f"Switch {obj.name!r} out of Edit Mode before running flex_folds_ops {op}", code="WRONG_MODE")

    if op == "QUICK_SETUP":
        # Validate explicit material_name BEFORE mutating modifiers/state (no partial failures!).
        if params.get("material_name") and bpy.data.materials.get(params["material_name"]) is None:
            raise RefusalError(f"Material {params['material_name']!r} not found", code="VALIDATION")

        override_keys = (
            "shape", "density", "pinch", "uneven_height", "softness", "thin_lines", "strength_mm",
            "stiffness", "grain_angle_deg", "grain_influence", "rest_tension_pct",
            "compress_start_pct", "compress_full_pct", "response_curve", "irregularity", "branching",
            "min_spacing_mm", "max_spacing_mm", "shadow", "shadow_blend", "sheen", "custom_colors",
            "shadow_color", "highlight_color", "denser_folds", "stretch_pct", "stretch_transparency",
            "distance_cull_enabled", "distance_cull_m", "amount", "depth", "mask_image", "show_compression",
        )
        overrides = {k: params[k] for k in override_keys if params.get(k) is not None}
        if params.get("include_sheer_stretch") is not None:
            overrides["enable_sheer_stretch"] = bool(params["include_sheer_stretch"])
            if overrides["enable_sheer_stretch"] and float(overrides.get("stretch_transparency", 0.0)) <= 0.0:
                overrides["stretch_transparency"] = 1.65
            elif not overrides["enable_sheer_stretch"]:
                overrides["stretch_transparency"] = 0.0

        try:
            cfg = resolve_fabric_config(
                preset=params.get("fabric_preset") or "COTTON",
                style=params.get("style") or "STANDARD",
                strength_tier=params.get("strength_tier") or "NATURAL",
                overrides=overrides,
            )
            zones = auto_detect_humanoid_zones(
                obj,
                arm_obj,
                joints=params.get("joints") or [],
                fabric_cfg=cfg,
                include_sheer_stretch=bool(cfg.get("enable_sheer_stretch", False)),
            )
        except ValueError as err:
            raise RefusalError(str(err), code="VALIDATION") from err

        # Clean up prior gizmos & generated images on re-setup so nothing leaks.
        remove_zone_gizmos(obj)
        if state is not None:
            _cleanup_generated_images(state)

        uid = (state or {}).get("uid") or uuid.uuid4().hex[:8]
        gn_info = install_flex_folds_geonodes(obj, cfg, zones=zones, arm_obj=arm_obj, uid=uid)
        mats, created_mat, cloned_mats = _prepare_target_materials(
            obj, material_name=params.get("material_name"), allow_shared=bool(params.get("allow_shared_material", False)),
        )
        new_state = {
            "schema_version": 2,
            "uid": uid,
            "zone_seq": len(zones),
            "topology_hash": gn_info["rest_bake"]["topology_hash"],
            "armature": arm_obj.name if arm_obj is not None else None,
            "material_name": params.get("material_name"),
            "created_material": mats[0].name if created_mat else "",
            "spliced_materials": [m.name for m in mats],
            "config": cfg,
            "zones": zones,
            "drawn_image_name": "",
            "resting_images_by_mat": {},
            "resting_patches": [],
            "preview_before_after": "AFTER",
        }
        spliced, shd_warns = _apply_material_splices(obj, new_state, mats=mats)
        _save_state(obj, new_state)
        gizmos = spawn_zone_gizmos(scene, obj, zones) if bool(params.get("spawn_gizmos", False)) else []
        strain = _sample_live_strain_stats(obj, scene)
        all_warns = list(gn_info["rest_bake"]["coverage"].get("warnings") or []) + shd_warns
        return _record_receipt({
            "operation": "QUICK_SETUP",
            "status": "applied_with_warnings" if all_warns else "applied",
            "object": obj.name,
            "armature": arm_obj.name if arm_obj is not None else None,
            "fabric_preset": cfg["fabric_preset"],
            "wavelength_mm": cfg["wavelength_mm"],
            "shadow_blend": cfg["shadow_blend"],
            "zones_placed": len(zones),
            "zone_ids": [z["zone_id"] for z in zones],
            "geonodes": gn_info,
            "materials": spliced,
            "cloned_shared_materials": cloned_mats,
            "gizmos_spawned": gizmos,
            "live_strain": strain,
            "warnings": all_warns,
            "next_actions": ["PREVIEW_BEND", "CONFIGURE", "EXPORT_RUNTIME"],
        })

    if op == "CONFIGURE":
        if state is None:
            raise RefusalError(f"Flex Folds is not installed on {obj.name!r}; run QUICK_SETUP first", code="VALIDATION")
        cfg = dict(state["config"])
        changed = []

        # Re-resolve base preset ONLY when caller explicitly passes fabric_preset, style, or strength_tier!
        req_preset = params.get("fabric_preset")
        req_style = params.get("style")
        req_tier = params.get("strength_tier")
        if req_preset is not None or req_style is not None or req_tier is not None:
            # Preserve non-preset user settings (mask, custom colors, amount, depth, distance cull, debug view).
            kept = {
                k: cfg[k] for k in (
                    "mask_image", "custom_colors", "shadow_color", "highlight_color",
                    "amount", "depth", "distance_cull_enabled", "distance_cull_m", "show_compression",
                ) if k in cfg
            }
            cfg = resolve_fabric_config(
                preset=req_preset or cfg.get("fabric_preset", "COTTON"),
                style=req_style or cfg.get("style", "STANDARD"),
                strength_tier=req_tier or cfg.get("strength_tier", "NATURAL"),
                overrides=kept,
            )
            for k, val in (("fabric_preset", req_preset), ("style", req_style), ("strength_tier", req_tier)):
                if val is not None:
                    changed.append(f"config.{k}")

        for k in (
            "shape", "density", "pinch", "uneven_height", "softness", "thin_lines", "strength_mm",
            "stiffness", "grain_angle_deg", "grain_influence", "rest_tension_pct",
            "compress_start_pct", "compress_full_pct", "response_curve", "irregularity", "branching",
            "min_spacing_mm", "max_spacing_mm", "shadow", "shadow_blend", "sheen", "custom_colors",
            "shadow_color", "highlight_color", "denser_folds", "stretch_pct", "stretch_transparency",
            "distance_cull_enabled", "distance_cull_m", "amount", "depth", "mask_image", "show_compression",
        ):
            if params.get(k) is not None:
                cfg[k] = params[k]
                changed.append(f"config.{k}")

        if params.get("include_sheer_stretch") is not None:
            sheer_on = bool(params["include_sheer_stretch"])
            cfg["enable_sheer_stretch"] = sheer_on
            changed.append("config.enable_sheer_stretch")
            if not sheer_on:
                cfg["stretch_transparency"] = 0.0
            elif float(cfg.get("stretch_transparency", 0.0)) <= 0.0:
                cfg["stretch_transparency"] = 1.65

        state["config"] = resolve_fabric_config(
            preset=cfg.get("fabric_preset", "COTTON"),
            style=cfg.get("style", "STANDARD"),
            strength_tier=cfg.get("strength_tier", "NATURAL"),
            overrides=cfg,
        )
        # If sheer stretch was just enabled and no STRETCHED_AREA zone exists yet, synthesize them for knee/elbow zones.
        if state["config"].get("enable_sheer_stretch") and not any(
            str(z.get("behavior", "")).upper() == "STRETCHED_AREA" for z in state.get("zones", [])
        ):
            extra_st = []
            seq = int(state.get("zone_seq", len(state.get("zones", []))))
            for z in state.get("zones", []):
                if str(z.get("joint", "")).upper() in ("KNEES", "ELBOWS", "HIPS"):
                    seq += 1
                    sz = dict(z)
                    sz["zone_id"] = f"{z['zone_id']}_stretch_{seq}"
                    sz["behavior"] = "STRETCHED_AREA"
                    sz["wrap"] = False
                    extra_st.append(sz)
            state["zones"].extend(extra_st)
            state["zone_seq"] = seq

        uid = state.get("uid") or uuid.uuid4().hex[:8]
        state["uid"] = uid
        gn_info = install_flex_folds_geonodes(obj, state["config"], zones=state["zones"], arm_obj=arm_obj, uid=uid)
        state["topology_hash"] = gn_info["rest_bake"]["topology_hash"]
        spliced, shd_warns = _apply_material_splices(obj, state, material_name=params.get("material_name"))
        _save_state(obj, state)
        return _record_receipt({
            "operation": "CONFIGURE",
            "status": "applied_with_warnings" if shd_warns else "applied",
            "object": obj.name,
            "changed": changed,
            "config": state["config"],
            "geonodes": gn_info,
            "materials": spliced,
            "warnings": shd_warns,
        })

    if op == "ADD_ZONE":
        if state is None:
            raise RefusalError(f"Flex Folds is not installed on {obj.name!r}; run QUICK_SETUP first", code="VALIDATION")
        zones = list(state.get("zones") or [])
        if len(zones) >= MAX_ZONES:
            raise RefusalError(f"Maximum {MAX_ZONES} Flex Folds zones reached on {obj.name!r}", code="LIMIT_EXCEEDED")
        z_in = {k: v for k, v in (params.get("zone") or {}).items() if v is not None}
        seq = int(state.get("zone_seq", len(zones))) + 1
        state["zone_seq"] = seq

        # Auto-resolve bone, center, bone-aligned orientation & angles if a canonical joint was requested without center!
        req_joint = str(z_in.get("joint") or "AUTO").upper()
        base_z = {}
        if req_joint not in ("AUTO", "OWN_BONES", "FX_FLOAT", "PROXIMITY_CONTACT") and "center" not in z_in:
            resolved = resolve_joint_zone_spec(obj, arm_obj, req_joint, fabric_cfg=state["config"], zone_id_prefix="z")
            if not resolved:
                raise RefusalError(
                    f"No matching bone overlapping {obj.name!r} was found for joint={req_joint!r}; pass explicit center or anchor/moving_bone.",
                    code="VALIDATION",
                )
            base_z = resolved[0]

        merged = {
            "joint": req_joint,
            "behavior": state["config"].get("behavior", "DYNAMIC_CREASES"),
            "shape": state["config"].get("shape", "PINCH_POINTS"),
            "center": [0.0, 0.0, 0.5],
            "rotation_deg": [0.0, 0.0, 0.0],
            "along_cm": 12.0,
            "across_cm": 9.0,
            "strength_mm": state["config"].get("strength_mm", 3.0),
            "density": state["config"].get("density", 8.0),
            "start_deg": 10.0,
            "full_deg": 95.0,
            "sensitivity_pct": 100.0,
            "grow_from_bend": True,
            "wrap": True,
            "all_round": False,
            "mirror": False,
            "enabled": True,
            **base_z,
            **z_in,
        }
        zid = str(merged.get("zone_id") or f"zone_{seq}")
        if any(z.get("zone_id") == zid for z in zones):
            zid = f"{zid}_{seq}"
        merged["zone_id"] = zid
        zones.append(merged)
        state["zones"] = zones
        gn_info = install_flex_folds_geonodes(obj, state["config"], zones=zones, arm_obj=arm_obj, uid=state.get("uid"))
        _save_state(obj, state)
        gizmos = spawn_zone_gizmos(scene, obj, [merged]) if bool(merged.get("spawn_gizmo") or params.get("spawn_gizmos")) else []
        cov = gn_info["rest_bake"]["coverage"]
        return _record_receipt({
            "operation": "ADD_ZONE",
            "status": "applied_with_warnings" if cov.get("warnings") else "applied",
            "object": obj.name,
            "zone_id": zid,
            "zone": merged,
            "zone_count": len(zones),
            "coverage": cov,
            "gizmos_spawned": gizmos,
            "driver": gn_info["driver"],
            "warnings": cov.get("warnings") or [],
        })

    if op == "UPDATE_ZONE":
        if state is None:
            raise RefusalError(f"Flex Folds is not installed on {obj.name!r}; run QUICK_SETUP first", code="VALIDATION")
        zones = list(state.get("zones") or [])
        synced = sync_zones_from_gizmos(obj, zones) if bool(params.get("sync_from_gizmos", False)) else []
        # Only patch fields that are explicitly non-None (preserving every untouched zone field!).
        z_patch = {k: v for k, v in (params.get("zone") or {}).items() if v is not None}
        zid = str(params.get("zone_id") or z_patch.get("zone_id") or "")
        updated_ids = list(synced)
        if zid:
            target_z = next((z for z in zones if z.get("zone_id") == zid), None)
            if target_z is None:
                raise RefusalError(f"Flex Folds zone {zid!r} not found on {obj.name!r}", code="VALIDATION")
            for k, v in z_patch.items():
                if k != "zone_id":
                    target_z[k] = v
            if zid not in updated_ids:
                updated_ids.append(zid)
        state["zones"] = zones
        gn_info = install_flex_folds_geonodes(obj, state["config"], zones=zones, arm_obj=arm_obj, uid=state.get("uid"))
        _save_state(obj, state)
        if bool(params.get("spawn_gizmos", False)):
            spawn_zone_gizmos(scene, obj, zones)
        cov = gn_info["rest_bake"]["coverage"]
        return _record_receipt({
            "operation": "UPDATE_ZONE",
            "status": "applied_with_warnings" if cov.get("warnings") else "applied",
            "object": obj.name,
            "updated_zones": updated_ids,
            "coverage": cov,
            "driver": gn_info["driver"],
            "warnings": cov.get("warnings") or [],
        })

    if op == "REMOVE_ZONE":
        if state is None:
            raise RefusalError(f"Flex Folds is not installed on {obj.name!r}", code="VALIDATION")
        zid = str(params.get("zone_id") or "")
        zones = [z for z in (state.get("zones") or []) if z.get("zone_id") != zid]
        if len(zones) == len(state.get("zones") or []):
            raise RefusalError(f"Flex Folds zone {zid!r} not found on {obj.name!r}", code="VALIDATION")
        state["zones"] = zones
        removed_giz = remove_single_zone_gizmo(obj, zid)
        gn_info = install_flex_folds_geonodes(obj, state["config"], zones=zones, arm_obj=arm_obj, uid=state.get("uid"))
        _save_state(obj, state)
        return _record_receipt({
            "operation": "REMOVE_ZONE",
            "object": obj.name,
            "removed_zone_id": zid,
            "removed_gizmos": removed_giz,
            "remaining_zones": len(zones),
            "coverage": gn_info["rest_bake"]["coverage"],
        })

    if op == "STAMP_DRAWN_CREASES":
        if state is None:
            raise RefusalError(f"Flex Folds is not installed on {obj.name!r}; run QUICK_SETUP first", code="VALIDATION")
        strokes = params.get("strokes") or []
        if not strokes:
            raise RefusalError("STAMP_DRAWN_CREASES requires at least one stroke in 'strokes'", code="VALIDATION")
        space = str(params.get("stroke_space") or "UV").upper()
        norm_strokes = []
        if space == "OBJECT_REST":
            # Project 3D object-space points cleanly to UV via nearest mesh loop!
            mesh = obj.data
            uv_layer = mesh.uv_layers.active
            if uv_layer is None or len(mesh.vertices) == 0:
                raise RefusalError("stroke_space='OBJECT_REST' requires an active UV map on the mesh", code="VALIDATION")
            v_uv = {}
            for poly in mesh.polygons:
                for li in poly.loop_indices:
                    vi = mesh.loops[li].vertex_index
                    if vi not in v_uv:
                        v_uv[vi] = (float(uv_layer.data[li].uv.x), float(uv_layer.data[li].uv.y))
            v_co = np.array([tuple(v.co) for v in mesh.vertices], dtype=np.float64)
            for st in strokes:
                pts_uv = []
                for pt in st.get("points") or ():
                    p3 = np.array([float(pt[0]), float(pt[1]), float(pt[2]) if len(pt) > 2 else 0.0], dtype=np.float64)
                    vi = int(np.argmin(np.sum((v_co - p3[None, :]) ** 2, axis=1)))
                    pts_uv.append(list(v_uv.get(vi, (0.5, 0.5))))
                st2 = dict(st)
                st2["points"] = pts_uv
                norm_strokes.append(st2)
        else:
            norm_strokes = list(strokes)

        pic_size = int(params.get("picture_size", 256))
        height, normal_rgba = rasterize_drawn_creases(norm_strokes, picture_size=pic_size)
        uid = state.get("uid") or uuid.uuid4().hex[:8]
        img_name = f"Angelo_FlexFolds_Drawn_{uid}"
        img = _write_packed_image(img_name, normal_rgba, non_color=True, pack=True)
        state["drawn_image_name"] = img.name
        state["drawn_stroke_count"] = len(norm_strokes)
        spliced, shd_warns = _apply_material_splices(obj, state, material_name=params.get("material_name"))
        _save_state(obj, state)
        return _record_receipt({
            "operation": "STAMP_DRAWN_CREASES",
            "object": obj.name,
            "stroke_space": space,
            "image_name": img.name,
            "resolution": int(height.shape[0]),
            "stroke_count": len(norm_strokes),
            "max_height": round(float(height.max()), 4),
            "materials": spliced,
            "warnings": shd_warns,
        })

    if op == "RESTING_WRINKLES":
        if state is None:
            raise RefusalError(f"Flex Folds is not installed on {obj.name!r}; run QUICK_SETUP first", code="VALIDATION")
        r_act = str(params.get("resting_action") or "AUTO_FIND").upper()
        mat_names = [params["material_name"]] if params.get("material_name") else (state.get("spliced_materials") or [])
        mats = [bpy.data.materials[n] for n in mat_names if n in bpy.data.materials]
        if not mats:
            mats, _ = _materials_overlapping_zones(obj)
        patches = list(state.get("resting_patches") or [])

        if r_act == "CLEAR":
            for nm in (state.get("resting_images_by_mat") or {}).values():
                img = bpy.data.images.get(nm)
                if img is not None and img.users <= 1:
                    bpy.data.images.remove(img)
            state["resting_patches"] = []
            state["resting_images_by_mat"] = {}
            _apply_material_splices(obj, state)
            _save_state(obj, state)
            return _record_receipt({"operation": "RESTING_WRINKLES", "resting_action": "CLEAR", "object": obj.name, "patch_count": 0})

        if r_act == "PREVIEW_COMPARE":
            state["preview_before_after"] = str(params.get("preview_before_after") or "AFTER").upper()
            spliced, _ = _apply_material_splices(obj, state)
            _save_state(obj, state)
            return _record_receipt({
                "operation": "RESTING_WRINKLES",
                "resting_action": "PREVIEW_COMPARE",
                "object": obj.name,
                "mode": state["preview_before_after"],
                "patch_count": len(patches),
                "materials": spliced,
            })

        if r_act == "REMOVE_PATCH":
            pid = str(params.get("patch_id") or "")
            patches = [p for p in patches if p.get("patch_id") != pid]
        elif r_act == "ADD_PATCH":
            if len(patches) >= MAX_RESTING_PATCHES:
                raise RefusalError(f"Maximum {MAX_RESTING_PATCHES} resting-wrinkle patches per material", code="LIMIT_EXCEEDED")
            p_in = dict(params.get("patch") or {})
            p_in["patch_id"] = str(p_in.get("patch_id") or f"wrinkle_patch_{len(patches) + 1}")
            patches.append(p_in)
        else:  # AUTO_FIND — scan primary material's Albedo texture specifically!
            _src_img, src_rgba = _extract_albedo_rgba(mats[0])
            if src_rgba is None:
                return _record_receipt({
                    "operation": "RESTING_WRINKLES",
                    "resting_action": "AUTO_FIND",
                    "object": obj.name,
                    "patch_count": 0,
                    "patches": [],
                    "warnings": [{"code": "NO_ALBEDO_IMAGE", "message": "No Base Color image texture found on target material."}],
                })
            patches = detect_resting_wrinkle_spots(src_rgba, max_patches=int(params.get("max_auto_patches", 4)))[:MAX_RESTING_PATCHES]

        # Synthesize per-material smooth rest copy (never leaking material 0 onto trims/buttons!).
        uid = state.get("uid") or uuid.uuid4().hex[:8]
        rest_by_mat = {}
        for mi, mat in enumerate(mats):
            _src_img, src_rgba = _extract_albedo_rgba(mat)
            if src_rgba is not None and patches:
                patched_rgba, _mask = synthesize_resting_wrinkle_suppression(src_rgba, patches)
                img = _write_packed_image(f"Angelo_FlexFolds_Rest_{uid}_{mi}", patched_rgba, non_color=False, pack=True)
                rest_by_mat[mat.name] = img.name

        state["resting_patches"] = patches
        state["resting_images_by_mat"] = rest_by_mat
        state["preview_before_after"] = "AFTER"
        spliced, shd_warns = _apply_material_splices(obj, state)
        _save_state(obj, state)
        return _record_receipt({
            "operation": "RESTING_WRINKLES",
            "resting_action": r_act,
            "object": obj.name,
            "patch_count": len(patches),
            "patches": patches,
            "resting_images_by_mat": rest_by_mat,
            "resting_image_name": next(iter(rest_by_mat.values()), ""),
            "materials": spliced,
            "warnings": shd_warns,
        })

    if op == "PREVIEW_BEND":
        pmode = str(params.get("preview_mode") or "SET").upper()
        if pmode in ("STOP", "RESET"):
            rest = _restore_preview_pose(arm_obj)
            if state is not None and params.get("show_compression") is not None:
                state["config"]["show_compression"] = bool(params["show_compression"])
                _apply_material_splices(obj, state)
                _save_state(obj, state)
            strain = _sample_live_strain_stats(obj, scene) if state is not None else {}
            return _record_receipt({
                "operation": "PREVIEW_BEND",
                "preview_mode": pmode,
                "object": obj.name,
                "pose_restored": rest["restored"],
                "restored_bones": rest["bones"],
                "live_strain": strain,
            })

        if arm_obj is None:
            raise RefusalError("PREVIEW_BEND requires a bound ARMATURE on the target garment", code="VALIDATION")
        joint = str(params.get("preview_joint") or "KNEES").upper()
        bend_deg = float(params.get("bend_deg", 75.0))
        dir_deg = float(params.get("direction_deg", 0.0))
        bones = match_joint_bones(arm_obj, joint)
        if not bones and state is not None:
            bones = [z["moving_bone"] for z in state.get("zones", []) if z.get("moving_bone") in arm_obj.pose.bones][:2]
        if not bones:
            raise RefusalError(f"No matching bones found for preview_joint {joint!r} on {arm_obj.name!r}", code="VALIDATION")

        # Merge newly touched bones into existing backup (NEVER clobber earlier previewed joints!).
        backup = {}
        raw_bk = arm_obj.get(FLEX_PREVIEW_BACKUP_PROP)
        if raw_bk:
            try:
                backup = json.loads(str(raw_bk))
            except (ValueError, TypeError):
                backup = {}
        for bname in bones:
            pb = arm_obj.pose.bones.get(bname)
            if pb is not None and bname not in backup:
                backup[bname] = _snapshot_pose_bone(pb)
        arm_obj[FLEX_PREVIEW_BACKUP_PROP] = json.dumps(backup, sort_keys=True)

        rad_bend = math.radians(bend_deg)
        rad_dir = math.radians(dir_deg)
        delta_q = Euler((rad_bend, 0.0, rad_dir), "XYZ").to_quaternion()
        warnings = []
        for bname in bones:
            pb = arm_obj.pose.bones.get(bname)
            if pb is None:
                continue
            if any(not c.mute for c in pb.constraints):
                warnings.append({
                    "code": "CONSTRAINT_DRIVEN_BONE",
                    "bone": bname,
                    "message": f"Bone {bname!r} has active constraints (e.g. Rigify DEF); pose the control bone if needed.",
                })
            # Compose bend delta cleanly onto the saved base pose across QUATERNION, EULER, and AXIS_ANGLE!
            base_snap = backup[bname]
            mode = pb.rotation_mode
            if mode == "QUATERNION":
                base_q = Quaternion(base_snap["quat"])
                pb.rotation_quaternion = base_q @ delta_q
            elif mode == "AXIS_ANGLE":
                aa = base_snap["axis_angle"]
                base_q = Quaternion((aa[1], aa[2], aa[3]), aa[0]) if (aa[1] or aa[2] or aa[3]) else Quaternion()
                axis, angle = (base_q @ delta_q).to_axis_angle()
                pb.rotation_axis_angle = (float(angle), float(axis.x), float(axis.y), float(axis.z))
            else:
                base_q = Euler(base_snap["euler"], mode).to_quaternion()
                pb.rotation_euler = (base_q @ delta_q).to_euler(mode)

        if state is not None and params.get("show_compression") is not None:
            state["config"]["show_compression"] = bool(params["show_compression"])
            _apply_material_splices(obj, state)
            _save_state(obj, state)

        strain = _sample_live_strain_stats(obj, scene) if state is not None else {}
        return _record_receipt({
            "operation": "PREVIEW_BEND",
            "status": "applied_with_warnings" if warnings else "applied",
            "preview_mode": "SET",
            "object": obj.name,
            "armature": arm_obj.name,
            "posed_bones": bones,
            "bend_deg": bend_deg,
            "direction_deg": dir_deg,
            "pose_backup_saved": True,
            "backed_up_bone_count": len(backup),
            "live_strain": strain,
            "warnings": warnings,
        })

    if op == "EXPORT_RUNTIME":
        cfg = state["config"] if state is not None else resolve_fabric_config(params.get("fabric_preset") or "COTTON")
        zones = state.get("zones", []) if state is not None else []
        target = str(params.get("runtime_target") or "ALL").upper()
        res = int(params.get("bake_resolution", 512))
        out_dir = params.get("output_dir")
        dry_run = bool(params.get("dry_run", False))
        overwrite = bool(params.get("overwrite", False))
        if not out_dir and not dry_run:
            raise RefusalError(
                "EXPORT_RUNTIME requires output_dir (or set dry_run=True to inspect the bundle manifest without writing).",
                code="VALIDATION",
            )

        baked_files = {}
        written_paths = []
        disk_journal = getattr(context, "disk_journal", None)

        if out_dir and not dry_run:
            safe_dir = require_write_path(out_dir, forbid_symlinks=True)
            out_path = Path(safe_dir)
            # Pre-validate ALL shader output paths & overwrite policy BEFORE writing any PNG or shader file!
            pre_bundle = emit_runtime_bundle(
                target, cfg, mesh_name=obj.name, zones=zones, resolution=res,
                include_menu_toggle=bool(params.get("include_vrchat_menu_toggle", True)),
            )
            for fname in sorted(pre_bundle["files"].keys()):
                dest = out_path / fname
                require_write_path(str(dest), forbid_symlinks=True)
                if dest.exists() and not overwrite:
                    raise RefusalError(f"Export file already exists (set overwrite=True): {dest}", code="VALIDATION")

            if target in ("QUEST_BAKE", "ALL"):
                baked_files = _bake_quest_fallback_textures(
                    obj, state or {}, out_path, resolution=res, overwrite=overwrite, disk_journal=disk_journal,
                )
                written_paths.extend(str(out_path / f) for f in baked_files.values())

            bundle = emit_runtime_bundle(
                target, cfg, mesh_name=obj.name, zones=zones, resolution=res,
                include_menu_toggle=bool(params.get("include_vrchat_menu_toggle", True)),
                baked_files=baked_files,
            )
            out_path.mkdir(parents=True, exist_ok=True)
            for fname, content in sorted(bundle["files"].items()):
                dest = out_path / fname
                dest.write_text(content, encoding="utf-8")
                written_paths.append(str(dest))
                if disk_journal is not None:
                    disk_journal.append(str(dest))
        else:
            bundle = emit_runtime_bundle(
                target, cfg, mesh_name=obj.name, zones=zones, resolution=res,
                include_menu_toggle=bool(params.get("include_vrchat_menu_toggle", True)),
            )

        return _record_receipt({
            "operation": "EXPORT_RUNTIME",
            "object": obj.name,
            "license": "MIT",
            "dry_run": dry_run,
            "runtime_target": target,
            "targets": bundle["targets"],
            "file_names": sorted(bundle["files"].keys()),
            "baked_textures": baked_files,
            "written_paths": written_paths,
            "sha256": bundle["sha256"],
        })

    if op == "REMOVE":
        pose_rest = _restore_preview_pose(arm_obj)
        gn_rem = remove_flex_folds_geonodes(obj)
        gizmo_rem = remove_zone_gizmos(obj)
        mat_rems = []
        spliced_names = set((state or {}).get("spliced_materials") or ())
        for mat in [m for m in obj.data.materials if m is not None]:
            if not spliced_names or mat.name in spliced_names:
                mat_rems.append(remove_flex_folds_from_material(mat, owner_name=obj.name))
        img_rems = _cleanup_generated_images(state)
        created_m = (state or {}).get("created_material")
        if created_m and bpy.data.materials.get(created_m) is not None:
            cm = bpy.data.materials[created_m]
            if cm.users <= 1:
                for i in range(len(obj.data.materials) - 1, -1, -1):
                    if obj.data.materials[i] == cm:
                        obj.data.materials.pop(index=i)
                if cm.users == 0:
                    bpy.data.materials.remove(cm)
        if FLEX_STATE_PROP in obj:
            del obj[FLEX_STATE_PROP]
        return _record_receipt({
            "operation": "REMOVE",
            "object": obj.name,
            "had_state": state is not None,
            "pose_restored": pose_rest["restored"],
            "geonodes": gn_rem,
            "removed_gizmos": gizmo_rem,
            "removed_images": img_rems,
            "materials": mat_rems,
        })

    raise RefusalError(f"Unsupported flex_folds_ops operation {op!r}", code="VALIDATION")
