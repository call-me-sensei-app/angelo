# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender dispatch for ``avatar_optimize_ops`` (VRChat / VTuber / Game Avatar 1-Click Optimizer)."""

from __future__ import annotations

import json
from pathlib import Path
import time

import numpy as np

from ...studio_command_palette import resolve_project_output_dir
from ...v300_path_guard import require_write_path, safe_filename
from .._shared.image_io import read_bpy_image_rgba, save_rgba_float
from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from .atlas import composite_atlas_canvas, pack_rects_no_rotation
from .occlusion import detect_occluded_body_faces
from .rank import estimate_texture_vram_mb, evaluate_avatar_rank
from .spec import AVATAR_OPT_SCHEMA

AVATAR_META_PROP = "angelo_avatar_opt_v1"
AVATAR_EXPORT_PROP = "angelo_avatar_export_copy_v1"
MASK_MOD_PREFIX = "Angelo_HideUnderCloth"


def _collect_avatar_meshes(context, p):
    scene = context.scene
    names = list(p.get("target_objects") or [])
    if not names:
        if p.get("body"):
            names.append(p["body"])
        names.extend(p.get("garments") or [])
    if names:
        missing = [n for n in names if n not in scene.objects or scene.objects[n].type != "MESH"]
        if missing:
            return None, missing
        return [scene.objects[n] for n in dict.fromkeys(names)], []
    return [o for o in scene.objects if o.type == "MESH" and not o.hide_render], []


def _discover_related_avatar_meshes(scene, body_obj):
    """Discover all visible avatar meshes sharing ``body_obj``'s armature/parent (or all scene meshes if unrigged)."""
    if body_obj is None:
        return [o for o in scene.objects if o.type == "MESH" and not o.hide_render and AVATAR_EXPORT_PROP not in o]
    arm_obj = next((m.object for m in body_obj.modifiers if m.type == "ARMATURE" and m.object), None)
    parent = body_obj.parent
    related = []
    for o in scene.objects:
        if o.type != "MESH" or o.hide_render or AVATAR_EXPORT_PROP in o:
            continue
        if o == body_obj:
            related.append(o)
            continue
        o_arm = next((m.object for m in o.modifiers if m.type == "ARMATURE" and m.object), None)
        if (arm_obj is not None and o_arm == arm_obj) or (parent is not None and o.parent == parent):
            related.append(o)
    if len(related) <= 1:
        # Unrigged multi-mesh avatar in scene: include all visible meshes except export copies
        related = [o for o in scene.objects if o.type == "MESH" and not o.hide_render and AVATAR_EXPORT_PROP not in o]
    return related


def _has_principled_bsdf(mat):
    return bool(mat and getattr(mat, "node_tree", None) and any(n.type == "BSDF_PRINCIPLED" for n in mat.node_tree.nodes))


def _classify_material_alpha(mat):
    if mat is None:
        return "OPAQUE"
    srm = str(getattr(mat, "surface_render_method", "DITHERED")).upper()
    if srm == "BLENDED":
        return "BLENDED"
    if getattr(mat, "node_tree", None):
        bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is not None and "Alpha" in bsdf.inputs:
            if bsdf.inputs["Alpha"].is_linked:
                return "CUTOUT"
            if float(bsdf.inputs["Alpha"].default_value) < 0.98:
                return "BLENDED"
    return "OPAQUE"


def _extract_material_sample(mat):
    """Extract Base Color (with scalar Alpha preserved!), Roughness, Metallic & Normal tiles from Principled BSDF."""
    base_rgba = np.array([0.75, 0.75, 0.75, 1.0], dtype=np.float32)
    rgh_val = np.array([0.5, 0.5, 0.5, 1.0], dtype=np.float32)
    mtl_val = np.array([0.0, 0.0, 0.0, 1.0], dtype=np.float32)
    nrm_val = np.array([0.5, 0.5, 1.0, 1.0], dtype=np.float32)
    w, h = 256, 256
    has_nrm = False
    if mat and getattr(mat, "node_tree", None):
        bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is not None:
            alpha_s = float(bsdf.inputs["Alpha"].default_value) if "Alpha" in bsdf.inputs else 1.0
            bc = bsdf.inputs["Base Color"]
            if bc.is_linked and bc.links[0].from_node.type == "TEX_IMAGE" and bc.links[0].from_node.image:
                img = bc.links[0].from_node.image
                w, h = max(64, int(img.size[0])), max(64, int(img.size[1]))
                base_rgba = read_bpy_image_rgba(img, max_dim=1024)
                if alpha_s < 0.999:
                    base_rgba = base_rgba.copy()
                    base_rgba[..., 3] *= alpha_s
            else:
                c = bc.default_value
                base_rgba = np.array([float(c[0]), float(c[1]), float(c[2]), alpha_s], dtype=np.float32)
            r_inp = bsdf.inputs["Roughness"]
            if r_inp.is_linked and r_inp.links[0].from_node.type == "TEX_IMAGE" and r_inp.links[0].from_node.image:
                rgh_val = read_bpy_image_rgba(r_inp.links[0].from_node.image, max_dim=1024)
            else:
                r = float(r_inp.default_value)
                rgh_val = np.array([r, r, r, 1.0], dtype=np.float32)
            m_inp = bsdf.inputs["Metallic"]
            if m_inp.is_linked and m_inp.links[0].from_node.type == "TEX_IMAGE" and m_inp.links[0].from_node.image:
                mtl_val = read_bpy_image_rgba(m_inp.links[0].from_node.image, max_dim=1024)
            else:
                mv = float(m_inp.default_value)
                mtl_val = np.array([mv, mv, mv, 1.0], dtype=np.float32)
            n_inp = bsdf.inputs.get("Normal")
            if n_inp is not None and n_inp.is_linked:
                nn = n_inp.links[0].from_node
                if nn.type == "NORMAL_MAP" and "Color" in nn.inputs and nn.inputs["Color"].is_linked:
                    src_n = nn.inputs["Color"].links[0].from_node
                    if src_n.type == "TEX_IMAGE" and src_n.image:
                        nrm_val = read_bpy_image_rgba(src_n.image, max_dim=1024)
                        has_nrm = True
    return {"w": w, "h": h, "base": base_rgba, "rough": rgh_val, "metal": mtl_val, "normal": nrm_val, "has_normal": has_nrm}


def _collect_metrics(scene, meshes):
    tris = 0
    mat_slots = 0
    skinned = 0
    bones = 0
    img_dims = []
    seen_imgs = set()
    seen_arms = set()
    for o in meshes:
        tris += sum(max(1, len(poly.vertices) - 2) for poly in o.data.polygons)
        mat_slots += max(1, len(o.data.materials))
        arm_mod = next((m for m in o.modifiers if m.type == "ARMATURE" and m.object), None)
        if arm_mod is not None:
            skinned += 1
            if arm_mod.object.name not in seen_arms:
                seen_arms.add(arm_mod.object.name)
                bones += len(arm_mod.object.data.bones)
        for m in o.data.materials:
            if m and getattr(m, "node_tree", None):
                for node in m.node_tree.nodes:
                    if node.type == "TEX_IMAGE" and node.image and node.image.name not in seen_imgs:
                        seen_imgs.add(node.image.name)
                        img_dims.append((int(node.image.size[0]), int(node.image.size[1])))
    return {
        "tris": tris,
        "material_slots": mat_slots,
        "skinned_meshes": skinned,
        "bones": bones,
        "vram_mb": estimate_texture_vram_mb(img_dims, compressed=True),
        "vram_uncompressed_mb": estimate_texture_vram_mb(img_dims, compressed=False),
        "mesh_count": len(meshes),
    }


def _plan_atlas_groups(meshes, atlas_size=2048, padding_px=4, clamp_tiled_uvs=False):
    """Two-pass material partition: excludes tiled materials if ANY user tiles them, and skips non-Principled shaders."""
    tiled_mats = set()
    unsupported_mats = set()
    # Pass 1: detect tiled UVs across ALL participating meshes AND unsupported shaders (e.g. custom MToon)
    for o in meshes:
        uv_layer = o.data.uv_layers.active
        mats = list(o.data.materials)
        for slot_i, mat in enumerate(mats):
            if mat is None or getattr(mat, "library", None) is not None:
                continue
            if not _has_principled_bsdf(mat):
                unsupported_mats.add(mat.name)
                continue
            if uv_layer is not None and not clamp_tiled_uvs:
                for poly in o.data.polygons:
                    if poly.material_index != slot_i:
                        continue
                    for li in poly.loop_indices:
                        uv = uv_layer.data[li].uv
                        if uv.x < -0.005 or uv.x > 1.005 or uv.y < -0.005 or uv.y > 1.005:
                            tiled_mats.add(mat.name)
                            break
                    if mat.name in tiled_mats:
                        break

    # Pass 2: group eligible materials by alpha class (never merges OPAQUE / CUTOUT / BLENDED)
    by_class = {"OPAQUE": {}, "CUTOUT": {}, "BLENDED": {}}
    for o in meshes:
        for mat in o.data.materials:
            if mat is None or getattr(mat, "library", None) is not None:
                continue
            if mat.name in tiled_mats or mat.name in unsupported_mats:
                continue
            cls = _classify_material_alpha(mat)
            if mat.name not in by_class[cls]:
                w, h = 256, 256
                if getattr(mat, "node_tree", None):
                    for n in mat.node_tree.nodes:
                        if n.type == "TEX_IMAGE" and n.image and int(n.image.size[0]) > 0:
                            w = max(w, int(n.image.size[0]))
                            h = max(h, int(n.image.size[1]))
                by_class[cls][mat.name] = {"id": mat.name, "w": min(1024, w), "h": min(1024, h)}

    groups = []
    for cls, mat_dict in by_class.items():
        if len(mat_dict) < 2:
            continue
        placements, util = pack_rects_no_rotation(list(mat_dict.values()), atlas_size=atlas_size, padding_px=padding_px)
        groups.append({
            "alpha_class": cls,
            "material_count": len(mat_dict),
            "materials": sorted(mat_dict.keys()),
            "utilization": util,
            "placements": placements,
        })
    return groups, sorted(tiled_mats), sorted(unsupported_mats)


def _restore_body_mask_state(body_obj, vg_name):
    """Idempotently remove Angelo Mask modifiers, vertex group, MToon attribute & UV discard shifts on ``body_obj``."""
    removed_mods = []
    for mod in list(body_obj.modifiers):
        if mod.name.startswith(MASK_MOD_PREFIX):
            m_name = mod.name  # Capture BEFORE remove to avoid ReferenceError!
            body_obj.modifiers.remove(mod)
            removed_mods.append(m_name)
    vg = body_obj.vertex_groups.get(vg_name)
    if vg is not None:
        body_obj.vertex_groups.remove(vg)
    restored_uv = False
    if AVATAR_META_PROP in body_obj:
        meta = json.loads(body_obj[AVATAR_META_PROP])
        shift_u = float(meta.get("uv_discard_shift_u", 0.0))
        shifted_faces = set(meta.get("occluded_face_indices") or ())
        uv_layer_name = meta.get("uv_layer_name")
        uv_layer = (body_obj.data.uv_layers.get(uv_layer_name) if uv_layer_name else None) or body_obj.data.uv_layers.active
        if shift_u and shifted_faces and uv_layer is not None:
            uv = uv_layer.data
            for poly in body_obj.data.polygons:
                if poly.index in shifted_faces:
                    for li in poly.loop_indices:
                        uv[li].uv.x -= shift_u
            restored_uv = True
        mtoon_attr = meta.get("mtoon_color_attribute")
        if mtoon_attr and mtoon_attr in body_obj.data.color_attributes:
            body_obj.data.color_attributes.remove(body_obj.data.color_attributes[mtoon_attr])
        del body_obj[AVATAR_META_PROP]
    return removed_mods, restored_uv


def _compact_det_summary(det):
    """Strip large face/vertex index arrays from agent receipts while retaining full counts."""
    out = {k: v for k, v in det.items() if k not in ("occluded_face_indices", "occluded_vertex_indices")}
    out["occluded_face_count"] = len(det.get("occluded_face_indices") or ())
    out["occluded_vertex_count"] = len(det.get("occluded_vertex_indices") or ())
    return out


def apply_avatar_optimize_ops(context, operation):
    """Execute ``avatar_optimize_ops`` live."""
    import bpy
    import bmesh

    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    bad = validate_allowed_keys(p, AVATAR_OPT_SCHEMA["properties"].keys(), "avatar_optimize_ops")
    if bad is not None:
        return bad
    op = str(p.get("operation") or "ANALYZE").upper()
    scene = context.scene
    platform = str(p.get("platform") or "VRCHAT_PC").upper()

    meshes, missing_names = _collect_avatar_meshes(context, p)
    if missing_names:
        return make_error_receipt("avatar_optimize_ops", "NOT_FOUND", f"Avatar mesh object(s) not found: {missing_names}", field="target_objects")

    if op == "ANALYZE":
        metrics = _collect_metrics(scene, meshes)
        rank_report = evaluate_avatar_rank(metrics, platform=platform)
        return make_measured_receipt(
            "avatar_optimize_ops", op,
            measured={"meshes": [o.name for o in meshes], "before": metrics, **rank_report},
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op in {"DETECT_HIDDEN", "APPLY_MASK", "BUILD_EXPORT_COPY", "RESTORE"}:
        body_name = p.get("body")
        body_obj = scene.objects.get(body_name) if body_name else (meshes[0] if meshes else None)
        if body_obj is None or body_obj.type != "MESH":
            return make_error_receipt("avatar_optimize_ops", "MISSING_MESH", "Body mesh object not found", field="body")
        if op != "DETECT_HIDDEN" and getattr(body_obj, "mode", "OBJECT") != "OBJECT":
            return make_error_receipt("avatar_optimize_ops", "VALIDATION", f"Body mesh '{body_obj.name}' must be in Object Mode", field="body")

        if op == "RESTORE":
            vg_name = str(p.get("vertex_group_name") or "Angelo_HiddenUnderCloth")
            try:
                removed_mods, restored_uv = _restore_body_mask_state(body_obj, vg_name)
            except Exception as err:
                return make_error_receipt("avatar_optimize_ops", "VALIDATION", f"Failed to restore avatar mask cleanly: {err}", field="body")
            return make_measured_receipt(
                "avatar_optimize_ops", op,
                measured={"body": body_obj.name, "removed_modifiers": removed_mods, "restored_uv_discard": restored_uv, "restored": True},
                changed=[{"name": body_obj.name, "type": "MESH"}],
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        g_names = list(p.get("garments") or [])
        if g_names:
            missing_g = [n for n in g_names if n not in scene.objects or scene.objects[n].type != "MESH"]
            if missing_g:
                return make_error_receipt("avatar_optimize_ops", "NOT_FOUND", f"Garment mesh(es) not found: {missing_g}", field="garments")
            garment_objs = [scene.objects[n] for n in g_names if scene.objects[n] != body_obj]
        else:
            candidates = meshes if len(meshes) > 1 else _discover_related_avatar_meshes(scene, body_obj)
            garment_objs = [o for o in candidates if o != body_obj]
        if not garment_objs:
            return make_error_receipt("avatar_optimize_ops", "VALIDATION", "At least one garment mesh is required", field="garments")

        mode = str(p.get("mode") or "TOGGLEABLE_MASK").upper()
        # Validate ALL mode prerequisites BEFORE running detection or mutating body_obj!
        if op == "APPLY_MASK":
            if mode == "BAKED_OUTFIT":
                return make_error_receipt("avatar_optimize_ops", "VALIDATION", "Use operation='BUILD_EXPORT_COPY' for baked face deletion (BAKED_OUTFIT)", field="mode")
            if mode == "UV_TILE_DISCARD" and body_obj.data.uv_layers.active is None:
                return make_error_receipt("avatar_optimize_ops", "VALIDATION", "UV_TILE_DISCARD requires an active UV layer on body", field="body")

        det = detect_occluded_body_faces(
            body_obj, garment_objs,
            margin_mm=float(p.get("margin_mm", 18.0)),
            hit_threshold=float(p.get("hit_threshold", 0.85)),
            erode_rings=int(p.get("erode_rings", 2)),
        )
        if op == "DETECT_HIDDEN":
            return make_measured_receipt(
                "avatar_optimize_ops", op,
                measured={"body": body_obj.name, "garments": [g.name for g in garment_objs], **_compact_det_summary(det)},
                next_ops=[{"kind": "avatar_optimize_ops", "operation": "APPLY_MASK"}],
                scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        occ_faces = det["occluded_face_indices"]
        occ_verts = det["occluded_vertex_indices"]

        if op == "APPLY_MASK":
            vg_name = str(p.get("vertex_group_name") or "Angelo_HiddenUnderCloth")
            # Idempotency: cleanly restore any prior Angelo mask/UV-shift before applying new state!
            if AVATAR_META_PROP in body_obj:
                _restore_body_mask_state(body_obj, vg_name)
            vg = body_obj.vertex_groups.get(vg_name) or body_obj.vertex_groups.new(name=vg_name)
            if len(body_obj.data.vertices):
                vg.remove(list(range(len(body_obj.data.vertices))))
            if occ_verts:
                vg.add(occ_verts, 1.0, "REPLACE")

            stored_meta = {"mode": mode, "vertex_group": vg.name, **det}
            if mode == "TOGGLEABLE_MASK":
                mod_name = f"{MASK_MOD_PREFIX}_{vg.name}"
                mod = body_obj.modifiers.get(mod_name) or body_obj.modifiers.new(mod_name, "MASK")
                mod.mode = "VERTEX_GROUP"
                mod.vertex_group = vg.name
                mod.invert_vertex_group = True
                stored_meta["modifier"] = mod.name
            elif mode == "UV_TILE_DISCARD":
                uv_layer = body_obj.data.uv_layers.active
                shift_u = float(int(p.get("discard_tile_u", 1)))
                occ_set = set(occ_faces)
                for poly in body_obj.data.polygons:
                    if poly.index in occ_set:
                        for li in poly.loop_indices:
                            uv_layer.data[li].uv.x += shift_u
                stored_meta["uv_discard_shift_u"] = shift_u
                stored_meta["uv_layer_name"] = uv_layer.name
            elif mode == "MTOON_ALPHA":
                ca = body_obj.data.color_attributes.get("Angelo_MToonMask") or body_obj.data.color_attributes.new(
                    name="Angelo_MToonMask", type="FLOAT_COLOR", domain="CORNER",
                )
                occ_set = set(occ_faces)
                for poly in body_obj.data.polygons:
                    val = (0.0, 0.0, 0.0, 0.0) if poly.index in occ_set else (1.0, 1.0, 1.0, 1.0)
                    for li in poly.loop_indices:
                        ca.data[li].color = val
                stored_meta["mtoon_color_attribute"] = ca.name
            body_obj[AVATAR_META_PROP] = json.dumps(stored_meta)
            receipt_meta = {k: v for k, v in stored_meta.items() if k not in ("occluded_face_indices", "occluded_vertex_indices")}
            receipt_meta["occluded_face_count"] = len(occ_faces)
            receipt_meta["occluded_vertex_count"] = len(occ_verts)
            return make_measured_receipt(
                "avatar_optimize_ops", op,
                measured=receipt_meta, changed=[{"name": body_obj.name, "type": "MESH"}],
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if op == "BUILD_EXPORT_COPY":
            copy_name = str(p.get("export_copy_name") or f"{body_obj.name}_BakedExport")
            protected_names = {body_obj.name, *(g.name for g in garment_objs)}
            if copy_name in protected_names:
                return make_error_receipt(
                    "avatar_optimize_ops", "VALIDATION",
                    f"export_copy_name {copy_name!r} collides with source body or garment mesh",
                    field="export_copy_name",
                )
            old = scene.objects.get(copy_name)
            if old is not None:
                if AVATAR_EXPORT_PROP not in old:
                    return make_error_receipt(
                        "avatar_optimize_ops", "VALIDATION",
                        f"Existing object {copy_name!r} was not created by Angelo Avatar Optimizer; refusing to overwrite",
                        field="export_copy_name",
                    )
                bpy.data.objects.remove(old, do_unlink=True)

            before_m = _collect_metrics(scene, [body_obj, *garment_objs])
            # Clone body_obj (NOT objects.new!) so vertex_groups, Armature modifier, parent & matrix_parent_inverse survive!
            exp_obj = body_obj.copy()
            exp_obj.name = copy_name
            exp_obj.data = body_obj.data.copy()
            exp_obj.data.name = f"{copy_name}_Mesh"
            scene.collection.objects.link(exp_obj)
            # Remove only Angelo Mask modifiers on export copy since occluded faces are baked-deleted
            for mod in list(exp_obj.modifiers):
                if mod.name.startswith(MASK_MOD_PREFIX):
                    exp_obj.modifiers.remove(mod)

            bm = bmesh.new()
            bm.from_mesh(exp_obj.data)
            bm.faces.ensure_lookup_table()
            del_faces = [bm.faces[i] for i in occ_faces if 0 <= i < len(bm.faces)]
            if del_faces:
                bmesh.ops.delete(bm, geom=del_faces, context="FACES")
            bm.to_mesh(exp_obj.data)
            bm.free()
            exp_obj.data.update()
            exp_obj[AVATAR_EXPORT_PROP] = json.dumps({"source_body": body_obj.name, "deleted_faces": len(del_faces)})

            after_m = _collect_metrics(scene, [exp_obj, *garment_objs])
            rank_after = evaluate_avatar_rank(after_m, platform=platform)
            shape_keys_kept = len(exp_obj.data.shape_keys.key_blocks) if exp_obj.data.shape_keys else 0
            return make_measured_receipt(
                "avatar_optimize_ops", op,
                measured={
                    "export_copy": exp_obj.name,
                    "source_body": body_obj.name,
                    "deleted_faces": len(del_faces),
                    "shape_keys_preserved": shape_keys_kept,
                    "vertex_groups_preserved": len(exp_obj.vertex_groups),
                    "has_armature_modifier": any(m.type == "ARMATURE" for m in exp_obj.modifiers),
                    "before": before_m,
                    "after": after_m,
                    "tris_saved": int(before_m["tris"] - after_m["tris"]),
                    **rank_after,
                },
                changed=[{"name": exp_obj.name, "type": "MESH"}],
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

    if op in {"PLAN_ATLAS", "BUILD_ATLAS"}:
        if not meshes:
            return make_error_receipt("avatar_optimize_ops", "MISSING_MESH", "No meshes found for atlas merge")
        if op == "BUILD_ATLAS":
            for o in meshes:
                if getattr(o, "mode", "OBJECT") != "OBJECT":
                    return make_error_receipt("avatar_optimize_ops", "VALIDATION", f"Mesh '{o.name}' must be in Object Mode for BUILD_ATLAS")
        atlas_size = int(p.get("atlas_size", 2048))
        pad_px = int(p.get("atlas_padding_px", 4))
        clamp_tiled = bool(p.get("clamp_tiled_uvs", False))
        before_m = _collect_metrics(scene, meshes)
        groups, skipped_tiled, skipped_unsupported = _plan_atlas_groups(
            meshes, atlas_size=atlas_size, padding_px=pad_px, clamp_tiled_uvs=clamp_tiled,
        )

        if op == "PLAN_ATLAS":
            return make_measured_receipt(
                "avatar_optimize_ops", op,
                measured={
                    "before": before_m,
                    "atlas_groups": groups,
                    "skipped_tiled_materials": skipped_tiled,
                    "skipped_unsupported_materials": skipped_unsupported,
                    "projected_slots_saved": sum(g["material_count"] - 1 for g in groups),
                },
                next_ops=[{"kind": "avatar_optimize_ops", "operation": "BUILD_ATLAS"}],
                scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        out_dir = Path(require_write_path(p.get("output_dir") or resolve_project_output_dir("Exports/AvatarAtlas")))
        out_dir.mkdir(parents=True, exist_ok=True)
        overwrite = bool(p.get("overwrite", False))
        files = []
        created_mats = []
        ts_tag = "" if overwrite else f"_{int(time.time()) % 100000}"

        for grp in groups:
            cls = grp["alpha_class"]
            placements = grp["placements"]
            rect_by_mat = {pl["id"]: pl for pl in placements}
            base_tiles, rough_tiles, metal_tiles, nrm_tiles = {}, {}, {}, {}
            any_nrm = False
            for mname in grp["materials"]:
                mat = bpy.data.materials.get(mname)
                samp = _extract_material_sample(mat)
                base_tiles[mname] = samp["base"]
                rough_tiles[mname] = samp["rough"]
                metal_tiles[mname] = samp["metal"]
                nrm_tiles[mname] = samp["normal"]
                if samp["has_normal"]:
                    any_nrm = True

            base_canvas = composite_atlas_canvas(placements, base_tiles, atlas_size=atlas_size, default_rgba=(0.5, 0.5, 0.5, 1.0))
            rgh_canvas = composite_atlas_canvas(placements, rough_tiles, atlas_size=atlas_size, default_rgba=(0.5, 0.5, 0.5, 1.0))
            mtl_canvas = composite_atlas_canvas(placements, metal_tiles, atlas_size=atlas_size, default_rgba=(0.0, 0.0, 0.0, 1.0))
            base_fp = save_rgba_float(out_dir / f"AvatarAtlas_{cls}_BaseColor{ts_tag}.png", base_canvas, colorspace="sRGB", overwrite=overwrite)
            rgh_fp = save_rgba_float(out_dir / f"AvatarAtlas_{cls}_Roughness{ts_tag}.png", rgh_canvas, colorspace="Non-Color", overwrite=overwrite)
            mtl_fp = save_rgba_float(out_dir / f"AvatarAtlas_{cls}_Metallic{ts_tag}.png", mtl_canvas, colorspace="Non-Color", overwrite=overwrite)
            files.extend([base_fp, rgh_fp, mtl_fp])
            nrm_fp = None
            if any_nrm:
                nrm_canvas = composite_atlas_canvas(placements, nrm_tiles, atlas_size=atlas_size, default_rgba=(0.5, 0.5, 1.0, 1.0))
                nrm_fp = save_rgba_float(out_dir / f"AvatarAtlas_{cls}_Normal{ts_tag}.png", nrm_canvas, colorspace="Non-Color", overwrite=overwrite)
                files.append(nrm_fp)

            atlas_mat = bpy.data.materials.new(f"Angelo_AvatarAtlas_{cls}")
            if getattr(atlas_mat, "node_tree", None) is None and hasattr(atlas_mat, "use_nodes"):
                atlas_mat.use_nodes = True
            if cls == "BLENDED" and hasattr(atlas_mat, "surface_render_method"):
                atlas_mat.surface_render_method = "BLENDED"
            nt = atlas_mat.node_tree
            bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if bsdf is not None:
                tb = nt.nodes.new("ShaderNodeTexImage")
                tb.image = bpy.data.images.load(base_fp, check_existing=True)
                tb.image.reload()
                nt.links.new(tb.outputs["Color"], bsdf.inputs["Base Color"])
                if cls in {"CUTOUT", "BLENDED"}:
                    nt.links.new(tb.outputs["Alpha"], bsdf.inputs["Alpha"])
                tr = nt.nodes.new("ShaderNodeTexImage")
                tr.image = bpy.data.images.load(rgh_fp, check_existing=True)
                tr.image.colorspace_settings.name = "Non-Color"
                tr.image.reload()
                nt.links.new(tr.outputs["Color"], bsdf.inputs["Roughness"])
                tm = nt.nodes.new("ShaderNodeTexImage")
                tm.image = bpy.data.images.load(mtl_fp, check_existing=True)
                tm.image.colorspace_settings.name = "Non-Color"
                tm.image.reload()
                nt.links.new(tm.outputs["Color"], bsdf.inputs["Metallic"])
                if nrm_fp is not None:
                    tn = nt.nodes.new("ShaderNodeTexImage")
                    tn.image = bpy.data.images.load(nrm_fp, check_existing=True)
                    tn.image.colorspace_settings.name = "Non-Color"
                    tn.image.reload()
                    nm = nt.nodes.new("ShaderNodeNormalMap")
                    nt.links.new(tn.outputs["Color"], nm.inputs["Color"])
                    nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
            created_mats.append(atlas_mat.name)

            # Remap UVs & rebuild material slots BEFORE writing new polygon material_index (prevents clear() resetting to 0!)
            for o in meshes:
                mats = list(o.data.materials)
                hit_slots = {i: mats[i].name for i in range(len(mats)) if mats[i] and mats[i].name in rect_by_mat}
                if not hit_slots:
                    continue
                uv_layer = o.data.uv_layers.active or o.data.uv_layers.new(name="UVMap")
                new_mats = []
                remap = {}
                atlas_idx = None
                for i, m in enumerate(mats):
                    if i in hit_slots:
                        if atlas_idx is None:
                            atlas_idx = len(new_mats)
                            new_mats.append(atlas_mat)
                        remap[i] = atlas_idx
                    else:
                        remap[i] = len(new_mats)
                        new_mats.append(m)

                new_poly_indices = []
                for poly in o.data.polygons:
                    old_idx = int(poly.material_index)
                    mname = hit_slots.get(old_idx)
                    if mname is not None:
                        pl = rect_by_mat[mname]
                        du, dv = pl["u1"] - pl["u0"], pl["v1"] - pl["v0"]
                        for li in poly.loop_indices:
                            u = float(uv_layer.data[li].uv.x)
                            v = float(uv_layer.data[li].uv.y)
                            if clamp_tiled:
                                u = max(0.0, min(1.0, u))
                                v = max(0.0, min(1.0, v))
                            else:
                                u = max(0.0, min(1.0, u))
                                v = max(0.0, min(1.0, v))
                            uv_layer.data[li].uv = (pl["u0"] + u * du, pl["v0"] + v * dv)
                    new_poly_indices.append(remap.get(old_idx, 0))

                # Clear & rebuild materials FIRST, THEN assign remapped polygon indices!
                o.data.materials.clear()
                for m in new_mats:
                    o.data.materials.append(m)
                if new_poly_indices:
                    o.data.polygons.foreach_set("material_index", new_poly_indices)

        after_m = _collect_metrics(scene, meshes)
        rank_after = evaluate_avatar_rank(after_m, platform=platform)
        return make_measured_receipt(
            "avatar_optimize_ops", op,
            measured={
                "before": before_m,
                "after": after_m,
                "draw_calls_saved": max(0, int(before_m["material_slots"] - after_m["material_slots"])),
                "vram_saved_mb": round(max(0.0, float(before_m["vram_mb"] - after_m["vram_mb"])), 3),
                "atlas_materials": created_mats,
                "skipped_tiled_materials": skipped_tiled,
                "skipped_unsupported_materials": skipped_unsupported,
                "files": files,
                **rank_after,
            },
            changed=[{"name": o.name, "type": "MESH"} for o in meshes],
            artifacts=files,
            external_effects=[f"write:{f}" for f in files],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    return make_error_receipt("avatar_optimize_ops", "UNSUPPORTED_OP", f"Unknown avatar_optimize_ops op: {op}", field="operation")


def run_avatar_card_action(action, scene, layer, obj, body, params):
    """Bridge Character Studio card actions to ``apply_avatar_optimize_ops`` with full avatar mesh discovery."""
    from types import SimpleNamespace
    from ...ui_text import iface_

    op_map = {
        "avatar_analyze": "ANALYZE",
        "avatar_mask": "APPLY_MASK",
        "avatar_atlas": "BUILD_ATLAS",
        "avatar_export_copy": "BUILD_EXPORT_COPY",
        "avatar_restore": "RESTORE",
    }
    op_name = op_map[action]
    body_obj = body or obj
    avatar_meshes = _discover_related_avatar_meshes(scene, body_obj)
    if body_obj is None and avatar_meshes:
        body_obj = avatar_meshes[0]
    garment_names = [o.name for o in avatar_meshes if body_obj is not None and o != body_obj]

    op_params = {
        "operation": op_name,
        "platform": str(params.get("avatar_platform") or "VRCHAT_PC"),
        "mode": str(params.get("avatar_mode") or "TOGGLEABLE_MASK"),
    }
    if op_name in {"ANALYZE", "BUILD_ATLAS"}:
        if avatar_meshes:
            op_params["target_objects"] = [o.name for o in avatar_meshes]
    else:
        if body_obj is not None:
            op_params["body"] = body_obj.name
        if op_name in {"APPLY_MASK", "BUILD_EXPORT_COPY"} and garment_names:
            op_params["garments"] = garment_names

    live_ctx = SimpleNamespace(scene=scene, view_layer=layer, active_object=obj, is_live_card=True)
    rec = apply_avatar_optimize_ops(live_ctx, {"kind": "avatar_optimize_ops", "target": None, "parameters": op_params})
    if not rec.get("ok"):
        return False, str(rec.get("message") or action), "", False
    m = rec.get("measured") or {}
    detail = iface_("Rank: {rank} ({metric})", rank=m["rank"], metric=m.get("limiting_metric", "")) if "rank" in m else ""
    label_map = {
        "ANALYZE": iface_("Avatar rank analyzed."),
        "APPLY_MASK": iface_("Hidden body mask applied."),
        "BUILD_ATLAS": iface_("Avatar texture atlas built."),
        "BUILD_EXPORT_COPY": iface_("Baked export copy created."),
        "RESTORE": iface_("Body mask restored."),
    }
    return True, label_map.get(op_name, iface_("Avatar optimization complete.")), detail, bool(rec.get("scene_changed"))
