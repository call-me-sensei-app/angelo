# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged Blender 5.3 runtime kernels for ``hair_salon_ops`` (Entry #5 & #26)."""

import contextlib
import hashlib
import json

import bpy
from mathutils import Matrix, Vector
import numpy as np

from ...hair_card_studio_spec import HAIR_CARD_STUDIO_PROP
from ...refusal_codes import RefusalError
from . import compiler as hsc
from . import guide_cage_salon as salon_geometry
from . import guide_cage_scene as gcsn
from . import guide_cage_spec as gcs
from . import presets as hsp
from . import salon_plan
from . import spec as hss


def _head_frame_from_blender_obj(head_obj):
    hf, _bvh = gcsn.head_frame_and_bvh_from_obj(head_obj)
    return hf


_build_strand_quad_mesh = gcsn.build_strand_quad_mesh


def _bind_locks_to_rig(arm_obj, bone_chains, lock_objs, world_to_local=None):
    """Bind lock meshes to their corresponding kinematic bone chains via vertex groups + Armature modifier."""
    if not lock_objs:
        return
    chain_by_lid = {str(ch.get("lock_id") or ""): ch for ch in bone_chains}
    for obj in lock_objs:
        if obj.type != "MESH" or obj.data is None or not obj.data.vertices:
            continue
        ch = chain_by_lid.get(str(obj.get("angelo_hair_lock_id") or ""))
        for m in list(obj.modifiers):
            if m.type == "ARMATURE":
                obj.modifiers.remove(m)
        mod = obj.modifiers.new(name="HairRig", type="ARMATURE")
        mod.object = arm_obj
        if ch is None or len(ch.get("joints_xyz") or ()) < 2:
            vg = obj.vertex_groups.get("HairRoot") or obj.vertex_groups.new(name="HairRoot")
            vg.add(list(range(len(obj.data.vertices))), 1.0, "REPLACE")
            continue
        jpts = ch["joints_xyz"]
        b_mids = []
        for idx in range(len(jpts) - 1):
            h_v, t_v = Vector(jpts[idx]), Vector(jpts[idx + 1])
            if world_to_local is not None:
                h_v, t_v = world_to_local @ h_v, world_to_local @ t_v
            b_mids.append((f"{ch['chain_id']}_{idx:02d}", 0.5 * (h_v + t_v)))
        vgs = {bn: (obj.vertex_groups.get(bn) or obj.vertex_groups.new(name=bn)) for bn, _ in b_mids}
        for vi, v in enumerate(obj.data.vertices):
            dists = sorted((((v.co - mid).length, bn) for bn, mid in b_mids), key=lambda it: it[0])
            d0, b0 = dists[0]
            if len(dists) >= 2 and (d0 + dists[1][0]) > 1e-6:
                w0 = dists[1][0] / (d0 + dists[1][0])
                vgs[b0].add([vi], float(w0), "REPLACE")
                vgs[dists[1][1]].add([vi], float(1.0 - w0), "REPLACE")
            else:
                vgs[b0].add([vi], 1.0, "REPLACE")


def _build_bone_rig(root_empty, bone_chains, collection, *, lock_objs=None, world_to_local=None, owner_label=None):
    """Build hair armature, safely restoring active object/mode, and bind lock meshes to bones."""
    if not bone_chains:
        return None
    vl = bpy.context.view_layer
    _ov = lambda ob: bpy.context.temp_override(active_object=ob, object=ob) if (ob is not None and hasattr(bpy.context, "temp_override")) else contextlib.nullcontext()
    prev_active = vl.objects.active
    prev_mode = getattr(prev_active, "mode", "OBJECT") if prev_active is not None else "OBJECT"
    if prev_active is not None and prev_mode != "OBJECT":
        try:
            with _ov(prev_active):
                bpy.ops.object.mode_set(mode="OBJECT")
        except (RuntimeError, TypeError):
            pass

    arm_data = bpy.data.armatures.new(f"{root_empty.name}_Rig")
    arm_obj = None
    try:
        arm_obj = bpy.data.objects.new(f"{root_empty.name}_Rig", arm_data)
        collection.objects.link(arm_obj)
        arm_obj.parent = root_empty
        vl.objects.active = arm_obj
        try:
            with _ov(arm_obj):
                bpy.ops.object.mode_set(mode="EDIT")
            root_eb = arm_data.edit_bones.new("HairRoot")
            root_eb.head, root_eb.tail = Vector((0.0, 0.0, 0.0)), Vector((0.0, 0.0, 0.05))
            for ch in bone_chains:
                pts, parent_eb = ch["joints_xyz"], root_eb
                for idx in range(len(pts) - 1):
                    eb = arm_data.edit_bones.new(f"{ch['chain_id']}_{idx:02d}")
                    hv, tv = Vector(pts[idx]), Vector(pts[idx + 1])
                    if world_to_local is not None:
                        hv, tv = world_to_local @ hv, world_to_local @ tv
                    eb.head, eb.tail = hv, tv if (tv - hv).length >= 1e-4 else hv + Vector((0.0, 0.0, -0.02))
                    eb.parent, eb.use_connect, parent_eb = parent_eb, idx > 0, eb
        finally:
            if arm_obj is not None and arm_obj.mode != "OBJECT":
                with _ov(arm_obj):
                    bpy.ops.object.mode_set(mode="OBJECT")
            if prev_active is not None and prev_active.name in bpy.data.objects:
                vl.objects.active = prev_active
                if prev_mode != "OBJECT":
                    try:
                        with _ov(prev_active):
                            bpy.ops.object.mode_set(mode=prev_mode)
                    except (RuntimeError, TypeError):
                        pass
        arm_obj["angelo_hair_rig_role"] = "salon_rig"
        arm_obj["angelo_hair_rig_meta"] = json.dumps({"chains": len(bone_chains), "root": owner_label or root_empty.name})
        if lock_objs:
            _bind_locks_to_rig(arm_obj, bone_chains, lock_objs, world_to_local=world_to_local)
        return arm_obj
    except Exception:
        if arm_obj is not None:
            try:
                bpy.data.objects.remove(arm_obj, do_unlink=True)
            except ReferenceError:
                pass
        if arm_data.users == 0:
            bpy.data.armatures.remove(arm_data)
        raise


def _materialize_stylized_hair(scene, compiled, *, root_name="Angelo_HairSalon", head_obj=None, generate_rig=False, emit_target="STYLIZED_HAIR", context=None, target_obj=None):
    existing = target_obj if target_obj is not None else scene.objects.get(root_name)
    gcsn.assert_commit_write_authority(context, scene, root_name, target_obj=existing)
    col = scene.collection
    if existing is not None and existing.type != "EMPTY":
        raise RefusalError(f"Refusing to overwrite non-Empty object '{root_name}'", code="VALIDATION")
    root, created_root = existing, (existing is None)
    _meta_keys = ("angelo_hair_spec_json", "angelo_hair_spec_sha256", "angelo_hair_construction_method", hss.HAIR_SALON_PROP, gcs.HAIR_GUIDE_CAGE_PROP, HAIR_CARD_STUDIO_PROP, "angelo_hair_card_salon_recipe", gcsn.CAGE_UID_PROP)
    old_owned, old_props, staged_new, desired_names, desired_mats, created_locks, orn_objs, rig_obj = [], None, [], [], [], [], [], None
    head_label = gcsn.logical_commit_name(context, head_obj) if head_obj is not None else "Head"
    hc_meta_json = hc_salon_json = hc_info = None
    cards_only = (emit_target == "HAIR_CARDS")
    try:
        if created_root:
            root = bpy.data.objects.new(root_name, None)
            col.objects.link(root)
            owner_lbl = gcsn.logical_commit_name(context, root)
        else:
            owner_lbl = gcsn.logical_commit_name(context, root)
            if not cards_only:
                old_owned = gcsn.owned_children_in_scene(root, scene, owner_lbl)
            gcsn.assert_no_shared_collection_mutation(old_owned, scene, owner_lbl, root_obj=root)
            old_props = {k: root[k] for k in _meta_keys if k in root}
        cage_uid = gcsn.ensure_root_uid(root)
        spec_dict = hsc.emit_stylized_hair_spec(compiled, head_object=head_label or "Head")
        if not cards_only:
            inv_root = root.matrix_world.inverted() if root.matrix_world.determinant() != 0.0 else Matrix.Identity(4)
            hf = compiled.get("head_frame")
            mat = gcsn.create_staging_material(f"_tmp_{root.name}_Mat", (0.14, 0.09, 0.07, 1.0), roughness=0.38)
            desired_mats.append((mat, f"{root.name}_Mat"))
            for g in compiled["guides"]:
                if not getattr(g, "visible", True):
                    continue
                lname = f"{root.name}_{g.lock_id}"
                m = _build_strand_quad_mesh(lname, g, head_frame=hf, world_to_local=inv_root)
                obj = gcsn._new_tracked_obj(lname, m, staged_new)
                obj.parent = root
                obj.data.materials.append(mat)
                obj["angelo_hair_wall"], obj["angelo_hair_lock_id"], obj[gcs.HAIR_GUIDE_OWNER_PROP] = True, g.lock_id, owner_lbl
                obj["angelo_hair_layer"], obj["angelo_hair_is_inner"] = ("L1_Inner" if g.is_inner else f"L_{g.role}"), bool(g.is_inner)
                if head_obj is not None:
                    obj["angelo_hair_scalp_ref"] = head_label
                col.objects.link(obj)
                desired_names.append((obj, lname))
                created_locks.append(obj)
            orn_objs = gcsn.build_ornament_objs(root.name, compiled["ornaments"], inv_root, root, col, desired_mats=desired_mats, staged=staged_new)
            for orn, oo in zip(compiled["ornaments"], orn_objs):
                oo[gcs.HAIR_GUIDE_OWNER_PROP] = owner_lbl
                desired_names.append((oo, f"{root.name}_Orn_{orn.step_id}"))
            rig_obj = _build_bone_rig(root, spec_dict["bone_chains"], col, lock_objs=created_locks, world_to_local=inv_root, owner_label=owner_lbl) if generate_rig else None
            if rig_obj is not None:
                staged_new.append(rig_obj)
                rig_obj[gcs.HAIR_GUIDE_OWNER_PROP] = owner_lbl
                desired_names.append((rig_obj, f"{root.name}_Rig"))
            for s_obj in staged_new:
                s_obj[gcsn.OWNER_UID_PROP] = cage_uid
        if emit_target in ("HAIR_CARDS", "BOTH"):
            hc_studio, hc_salon = hsc.emit_hair_card_studio_recipe(compiled), hsc.emit_hair_card_recipe(compiled)
            if hc_studio["layers"]:
                hc_meta_json = json.dumps({"recipe": hc_studio, "source": "hair_salon", "root_object": owner_lbl}, separators=(",", ":"))
                hc_salon_json = json.dumps(hc_salon, separators=(",", ":"))
            hc_info = {"layer_count": len(hc_studio["layers"]), "portable_gltf": True, "flow_types": sorted({l["flow"] for l in hc_salon["layers"]})}
        new_props = {}
        if not cards_only or created_root:
            spec_json = json.dumps(spec_dict, separators=(",", ":"))
            new_props.update({
                "angelo_hair_spec_json": spec_json,
                "angelo_hair_spec_sha256": hashlib.sha256(spec_json.encode("utf-8")).hexdigest(),
                "angelo_hair_construction_method": spec_dict["construction_method"],
                hss.HAIR_SALON_PROP: json.dumps(compiled["recipe"], separators=(",", ":")),
                gcs.HAIR_GUIDE_CAGE_PROP: gcsn.DEL_PROP,
                gcsn.CAGE_UID_PROP: cage_uid,
            })
        new_props[HAIR_CARD_STUDIO_PROP] = hc_meta_json if hc_meta_json is not None else gcsn.DEL_PROP
        new_props["angelo_hair_card_salon_recipe"] = hc_salon_json if hc_salon_json is not None else gcsn.DEL_PROP
    except Exception:
        gcsn.rollback_staged_build(root, created_root, old_props, _meta_keys, staged_new, desired_mats)
        raise
    gcsn.commit_staged_swap(
        root, old_owned, new_props, old_props, _meta_keys, desired_names, desired_mats,
        scene=scene, staged=staged_new, created_root=created_root,
    )
    out = {"root_object": owner_lbl, "lock_count": len(created_locks), "ornament_count": len(orn_objs), "rig_object": rig_obj.name if rig_obj is not None else None, "spec_sha256": root.get("angelo_hair_spec_sha256"), "_hc_info": hc_info}
    if getattr(context, "staged_extras", None) is not None:
        out["_live_root_obj"] = root
    return out


def _apply_zone_dye_blender(root_or_obj, *, dye_zone, dye_rgb, bleach_stage, strength, tip_fraction, streak_count, targets_override=None, scene=None, owner_label=None):
    """Apply Track 2 semantic Zone Dye & Bleach across Stylized Hair locks & Hair Card materials."""
    if targets_override is not None:
        targets = list(targets_override)
    else:
        targets = salon_plan.dye_targets(root_or_obj, scene, owner_label)
    if not targets:
        raise RefusalError(f"ZONE_DYE found no hair meshes under '{root_or_obj.name}'", code="VALIDATION")
    if scene is not None and (gcsn.is_linked_in_other_scene(root_or_obj, scene) or any(gcsn.is_linked_in_other_scene(obj, scene) for obj in targets)):
        raise RefusalError(f"Refusing to run ZONE_DYE on hair object under '{owner_label or root_or_obj.name}' shared with another scene", code="OWNERSHIP")

    zone, updated_meshes = str(dye_zone or "WHOLE").upper(), 0
    gcsn.prepare_dye_targets(targets)
    for idx_m, obj in enumerate(targets):
        mesh = obj.data
        n_v = len(mesh.vertices)
        if n_v == 0:
            continue
        col_attr = mesh.color_attributes.get("angelo_salon_dye") or mesh.color_attributes.new(name="angelo_salon_dye", type="FLOAT_COLOR", domain="POINT")
        base_attr = mesh.color_attributes.get("angelo_salon_base")
        if base_attr is None:
            base_attr = mesh.color_attributes.new(name="angelo_salon_base", type="FLOAT_COLOR", domain="POINT")
            base_c = (0.14, 0.09, 0.07, 1.0)
            if obj.data.materials and obj.data.materials[0] and getattr(obj.data.materials[0], "node_tree", None):
                bsdf = next((n for n in obj.data.materials[0].node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
                if bsdf is not None:
                    base_c = tuple(bsdf.inputs["Base Color"].default_value)
            base_arr = np.tile(np.array(base_c, dtype=np.float32), (n_v, 1))
            base_attr.data.foreach_set("color", base_arr.ravel())
        else:
            raw_b = np.empty(n_v * 4, dtype=np.float32)
            base_attr.data.foreach_get("color", raw_b)
            base_arr = raw_b.reshape(n_v, 4)

        if zone == "RESET":
            col_attr.data.foreach_set("color", base_arr.ravel())
            updated_meshes += 1
            continue

        zs = np.array([v.co.z for v in mesh.vertices], dtype=np.float32)
        z_span = max(float(zs.max() - zs.min()), 1e-5)
        v_coord = np.clip((zs.max() - zs) / z_span, 0.0, 1.0)
        u_coord = np.full(n_v, float(idx_m) / max(len(targets), 1), dtype=np.float32)
        is_inner = np.full(n_v, 1.0 if obj.get("angelo_hair_is_inner") else 0.0, dtype=np.float32)
        dyed_rgb, _ = hsc.apply_zone_dye_and_bleach(
            base_arr[:, :3], dye_zone=zone, dye_rgb=dye_rgb, bleach_stage=bleach_stage,
            strength=strength, tip_fraction=tip_fraction, streak_count=streak_count,
            is_inner_mask=is_inner, v_coord_map=v_coord, u_coord_map=u_coord,
        )
        out_rgba = np.column_stack([dyed_rgb, np.ones(n_v, dtype=np.float32)]).astype(np.float32)
        col_attr.data.foreach_set("color", out_rgba.ravel())

        if obj.data.materials and obj.data.materials[0] and getattr(obj.data.materials[0], "node_tree", None):
            nt = obj.data.materials[0].node_tree
            bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if bsdf is not None:
                attr_node = next((n for n in nt.nodes if n.type == "ATTRIBUTE" and n.attribute_name == "angelo_salon_dye"), None)
                if attr_node is None:
                    attr_node = nt.nodes.new("ShaderNodeAttribute")
                    attr_node.attribute_name = "angelo_salon_dye"
                if not any(l.from_node == attr_node and l.to_socket == bsdf.inputs["Base Color"] for l in nt.links):
                    nt.links.new(attr_node.outputs["Color"], bsdf.inputs["Base Color"])
        updated_meshes += 1

    return {"updated_meshes": updated_meshes, "dye_zone": zone, "bleach_stage": int(bleach_stage)}


def _record_cage_dye_op(target_obj, dye_record):
    is_reset = str(dye_record.get("dye_zone", "")).upper() == "RESET"
    if is_reset and hss.HAIR_SALON_PROP in target_obj:
        try:
            sm = json.loads(target_obj[hss.HAIR_SALON_PROP])
            sm["dye_ops"] = []
            target_obj[hss.HAIR_SALON_PROP] = json.dumps(sm, separators=(",", ":"))
        except Exception:
            pass
    if gcs.HAIR_GUIDE_CAGE_PROP not in target_obj:
        return
    try:
        meta = json.loads(target_obj[gcs.HAIR_GUIDE_CAGE_PROP])
    except Exception:
        return
    meta["dye_ops"] = [] if is_reset else (list(meta.get("dye_ops") or ()) + [dye_record])
    target_obj[gcs.HAIR_GUIDE_CAGE_PROP] = json.dumps(meta, separators=(",", ":"))


def apply_hair_salon_ops(context, operation):
    """Staged kernel entrypoint for ``hair_salon_ops``."""
    from . import guide_cage_ops as gcops

    if isinstance(operation.get("parameters"), dict):
        operation = operation["parameters"]
    op = str(operation.get("operation") or "").upper()
    if op in ("GUIDE_CAGE_INSPECT", "GUIDE_CAGE_BUILD", "GUIDE_CAGE_PATCH", "GUIDE_CAGE_RENDER_4VIEW"):
        return gcops.apply_guide_cage_op(context, operation)
    if op == "LIST_PRESETS":
        return {"ok": True, "operation": op, "presets": hsp.list_salon_presets(), "guide_cage_presets": gcs.list_guide_cage_presets()}

    scene = context.scene
    raw_target = str(operation.get("target") or "").strip()
    target_name = raw_target or str(operation.get("root_name") or "").strip()
    target_obj = gcsn.resolve_live_or_staged_obj(context, scene, target_name) if target_name else None
    if op == "INSPECT":
        saved = None
        if target_obj is not None and hss.HAIR_SALON_PROP in target_obj:
            try:
                saved = json.loads(target_obj[hss.HAIR_SALON_PROP])
            except Exception:
                saved = None
        return {
            "ok": True, "operation": op, "target": gcsn.logical_commit_name(context, target_obj) if target_obj else None,
            "has_salon_recipe": saved is not None, "has_guide_cage": target_obj is not None and gcs.HAIR_GUIDE_CAGE_PROP in target_obj,
            "recipe": saved, "step_kinds": list(hss.SALON_STEP_KINDS), "dye_zones": list(hss.DYE_ZONES),
            "presets": [p["id"] for p in hsp.list_salon_presets()], "guide_cage_presets": list(gcs.GUIDE_CAGE_PRESET_NAMES),
        }

    head_name = str(operation.get("head_object") or "").strip()
    head_obj = gcsn.resolve_live_or_staged_obj(context, scene, head_name) if head_name else None
    if head_obj is None and target_obj is not None and gcs.HAIR_GUIDE_CAGE_PROP in target_obj:
        try:
            sm = json.loads(target_obj[gcs.HAIR_GUIDE_CAGE_PROP])
            if sm.get("head_object"):
                head_obj = gcsn.resolve_live_or_staged_obj(context, scene, sm["head_object"])
        except Exception:
            pass
    hf, emit_target = _head_frame_from_blender_obj(head_obj), str(operation.get("emit_target") or "STYLIZED_HAIR").upper()
    req_rn = str(operation.get("root_name") or "").strip()
    target_logical = gcsn.logical_commit_name(context, target_obj) if target_obj is not None else ""
    if op == "COMPILE" and target_obj is not None and req_rn and req_rn not in (target_obj.name, target_logical):
        raise RefusalError(f"Conflicting COMPILE target '{target_obj.name}' and root_name '{req_rn}'", code="VALIDATION")
    root_name = target_obj.name if target_obj is not None else (req_rn or "Angelo_HairSalon")

    try:
        if op == "COMPILE":
            if raw_target and target_obj is None:
                raise RefusalError(f"COMPILE target '{raw_target}' not found in active scene", code="STALE_DEPENDENCY")
            raw_recipe = salon_plan.compile_recipe(operation)
            if target_obj is not None and gcs.HAIR_GUIDE_CAGE_PROP in target_obj and raw_recipe.get("guide_cage"):
                if emit_target != "HAIR_CARDS":
                    gc_op = {**operation, "operation": "GUIDE_CAGE_BUILD", "_receipt_op": "COMPILE", "target": target_obj.name, "root_name": root_name, "emit_mode": operation.get("emit_mode", "MESH"), "guide_cage": raw_recipe["guide_cage"], "steps": raw_recipe.get("steps") or [], "anchors": raw_recipe.get("anchors") or {}}
                    gc_op.pop("guide_cage_preset", None)
                    return gcops.apply_guide_cage_op(context, gc_op)
                from . import guide_cage_math as gcm
                hf_c, bvh_c = gcsn.head_frame_and_bvh_from_obj(head_obj)
                bvh_cb = (lambda gs: gcsn.clear_guides_against_bvh(gs, bvh_c)) if bvh_c is not None else None
                bvh_ev = (lambda pts: gcsn.eval_scalp_signed_dist_bvh(pts, bvh_c)) if bvh_c is not None else None
                cc = gcm.compile_guide_cage(raw_recipe["guide_cage"], head=hf_c, preset=raw_recipe["guide_cage"].get("preset"), scalp_clearance_fn=bvh_cb, scalp_eval_fn=bvh_ev)
                compiled = hsc.compile_salon_recipe(raw_recipe, head=hf_c, precompiled_guides=gcm.guide_cage_to_salon_guides(cc))
            else:
                compiled = hsc.compile_salon_recipe(raw_recipe, head=hf)
        elif op == "PATCH_STEP":
            if target_obj is None or hss.HAIR_SALON_PROP not in target_obj:
                raise RefusalError("PATCH_STEP requires a target hair root compiled by hair_salon_ops", code="VALIDATION")
            cur = json.loads(target_obj[hss.HAIR_SALON_PROP])
            patched = salon_plan.patch_recipe(cur, operation)
            # Route Guide Cage roots through cage-aware materialization so curves, dye & head binding stay intact!
            if gcs.HAIR_GUIDE_CAGE_PROP in target_obj:
                return gcops.apply_guide_cage_op(context, {
                    "operation": "GUIDE_CAGE_PATCH", "_receipt_op": "PATCH_STEP", "target": target_obj.name, "head_object": head_obj.name if head_obj else "",
                    "steps": patched["steps"], "anchors": patched["anchors"],
                    **{k: operation[k] for k in ("generate_rig", "emit_target") if k in operation},
                })
            compiled = hsc.compile_salon_recipe(patched, head=hf)
        elif op == "ZONE_DYE":
            if target_obj is None:
                raise RefusalError("ZONE_DYE requires an existing hair target object", code="VALIDATION")
            gcsn.assert_commit_write_authority(context, scene, target_obj.name, target_obj=target_obj)
            dye_rec = {
                "dye_zone": operation.get("dye_zone", "INNER"), "dye_rgb": list(operation.get("dye_rgb") or [0.92, 0.34, 0.58]),
                "bleach_stage": int(operation.get("bleach_stage", 2)), "dye_strength": float(operation.get("dye_strength", 0.85)),
                "tip_fraction": float(operation.get("tip_fraction", 0.32)), "streak_count": int(operation.get("streak_count", 6)),
            }
            out_lbl = gcsn.logical_commit_name(context, target_obj)
            res = _apply_zone_dye_blender(target_obj, dye_zone=dye_rec["dye_zone"], dye_rgb=dye_rec["dye_rgb"], bleach_stage=dye_rec["bleach_stage"], strength=dye_rec["dye_strength"], tip_fraction=dye_rec["tip_fraction"], streak_count=dye_rec["streak_count"], scene=scene, owner_label=out_lbl)
            _record_cage_dye_op(target_obj, dye_rec)
            z_out = {"ok": True, "operation": op, "target": out_lbl, "root_object": out_lbl, "details": {"target": out_lbl, "root_object": out_lbl, **res}, **res}
            if getattr(context, "staged_extras", None) is not None:
                z_out["_live_root_obj"] = target_obj
            return z_out
        elif op == "BLOW_DRY":
            if target_obj is None or hss.HAIR_SALON_PROP not in target_obj:
                raise RefusalError("BLOW_DRY requires a hair root compiled by hair_salon_ops", code="VALIDATION")
            cur = json.loads(target_obj[hss.HAIR_SALON_PROP])
            origin = operation.get("airflow_origin") or (hf.center + np.array([0.25, -0.15, 0.05])).tolist()
            direction = operation.get("airflow_dir") or [-1.0, 0.35, 0.05]
            rad_m, stren = float(operation.get("airflow_radius", 0.45)), float(operation.get("airflow_strength", 0.75))
            head_logical = gcsn.logical_commit_name(context, head_obj) if head_obj is not None else ""
            if gcs.HAIR_GUIDE_CAGE_PROP in target_obj:
                from . import guide_cage_math as gcm
                sm = json.loads(target_obj[gcs.HAIR_GUIDE_CAGE_PROP])
                hf_c, bvh_c = gcsn.head_frame_and_bvh_from_obj(head_obj)
                bvh_cb = (lambda gs: gcsn.clear_guides_against_bvh(gs, bvh_c)) if bvh_c is not None else None
                bvh_ev = (lambda pts: gcsn.eval_scalp_signed_dist_bvh(pts, bvh_c)) if bvh_c is not None else None
                cc = gcm.compile_guide_cage(sm.get("config"), head=hf_c, scalp_clearance_fn=bvh_cb, scalp_eval_fn=bvh_ev)
                cs = salon_geometry.compile_salon(cc, cur, sm.get("lock_overrides"), bvh_c)
                affected = hsc.apply_blow_dry_airflow(cs["guides"], hf_c, origin=origin, direction=direction, radius_m=rad_m, strength=stren)
                out_mat = gcops.materialize_guide_cage(
                    scene, cc, root_name=target_obj.name, head_obj=head_obj, emit_mode=sm.get("emit_mode", "BOTH"),
                    emit_target=sm.get("emit_target", "STYLIZED_HAIR"), use_group_colors=bool(sm.get("use_group_colors", False)),
                    generate_rig=bool(operation.get("generate_rig", sm.get("generate_rig", False))),
                    salon_steps=cur.get("steps", []), salon_anchors=cur.get("anchors", {}),
                    dye_ops=list(sm["dye_ops"]) if "dye_ops" in sm else list(cur.get("dye_ops") or ()),
                    lock_overrides={sg.lock_id: np.round(sg.points, 5).tolist() for sg in cs["guides"]},
                    bvh=bvh_c, context=context, head_name_override=head_logical, target_obj=target_obj,
                )
                return {"ok": True, "operation": op, "affected_strands": affected, **out_mat}
            compiled = hsc.compile_salon_recipe(cur, head=hf)
            affected = hsc.apply_blow_dry_airflow(compiled["guides"], hf, origin=origin, direction=direction, radius_m=rad_m, strength=stren)
            out_mat = _materialize_stylized_hair(scene, compiled, root_name=target_obj.name, head_obj=head_obj, generate_rig=bool(operation.get("generate_rig", False)), context=context, target_obj=target_obj)
            live_r = out_mat.pop("_live_root_obj", None)
            bd_out = {"ok": True, "operation": op, "affected_strands": affected, "details": out_mat, **out_mat}
            if live_r is not None:
                bd_out["_live_root_obj"] = live_r
            return bd_out
        else:
            raise RefusalError(f"Unsupported hair_salon_ops operation {op!r}", code="VALIDATION")
    except RefusalError:
        raise
    except (ValueError, TypeError, KeyError, OverflowError) as exc:
        raise RefusalError(str(exc), code="VALIDATION") from exc

    receipt = {"ok": True, "operation": op, "emit_target": emit_target, "guide_count": len(compiled["guides"]), "step_receipts": compiled["step_receipts"]}
    if emit_target in ("STYLIZED_HAIR", "BOTH", "HAIR_CARDS"):
        mat_out = _materialize_stylized_hair(scene, compiled, root_name=root_name, head_obj=head_obj, generate_rig=bool(operation.get("generate_rig", False)), emit_target=emit_target, context=context, target_obj=target_obj)
        hc_built, live_r = mat_out.pop("_hc_info", None), mat_out.pop("_live_root_obj", None)
        receipt["root_object"] = mat_out["root_object"]
        if emit_target in ("STYLIZED_HAIR", "BOTH"):
            receipt["stylized_hair"], receipt["details"] = mat_out, mat_out
        else:
            receipt["details"] = {"root_object": mat_out["root_object"], **(hc_built or {})}
        if hc_built is not None:
            receipt["hair_cards"] = hc_built
        if live_r is not None:
            receipt["_live_root_obj"] = live_r
    return receipt
