# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3 runtime materializer, safe target/ownership resolver & staged ops for Hair Guide Cage."""

import hashlib
import json

import bpy
from mathutils import Matrix

from ... import hair_card_studio_spec as hc_spec
from ...hair_card_studio_spec import HAIR_CARD_STUDIO_PROP
from ...hair_sculpt_spec import WALL_TAG
from ...refusal_codes import RefusalError
from . import compiler as hsc
from . import guide_cage_4view as gc4v
from . import guide_cage_math as gcm
from . import guide_cage_salon as salon_geometry
from . import guide_cage_scene as gcsn
from . import guide_cage_spec as gcs
from . import spec as hss

_LAST_RECEIPT = {}

# Re-export scene helpers for sibling modules and tests
_is_owned_child = gcsn.is_owned_child
_remove_objects_and_orphan_data = gcsn.remove_objects_and_orphan_data
head_frame_and_bvh_from_obj = gcsn.head_frame_and_bvh_from_obj


def last_receipt():
    return dict(_LAST_RECEIPT)


def record_receipt(data):
    _LAST_RECEIPT.clear()
    _LAST_RECEIPT.update(data)


def materialize_guide_cage(
    scene, compiled_cage, *, root_name="Angelo_HairGuideCage", head_obj=None,
    emit_mode="BOTH", emit_target="STYLIZED_HAIR", use_group_colors=False, generate_rig=False,
    salon_steps=None, salon_anchors=None, dye_ops=None, lock_overrides=None, bvh=None,
    context=None, head_name_override=None, target_obj=None,
):
    """Transactionally materialize guide curves, markers, ghost, meshes, ornaments & bound rig."""
    from . import ops as salon_ops

    mode = str(emit_mode or "BOTH").upper()
    if mode not in gcs.GUIDE_CAGE_EMIT_MODES:
        raise RefusalError(f"Unsupported emit_mode {mode!r} (allowed: {', '.join(gcs.GUIDE_CAGE_EMIT_MODES)})", code="VALIDATION")
    target_mode = str(emit_target or "STYLIZED_HAIR").upper()

    cfg = compiled_cage["config"]
    guides = compiled_cage["guides"]
    hf = compiled_cage["head_frame"]
    salon_recipe = hss.validate_salon_recipe({
        "preset": "",
        "base_hair": {"profile": cfg["profile"], "samples_v": cfg["samples_v"]},
        "anchors": salon_anchors or {},
        "steps": list(salon_steps or ()),
        "dye_ops": list(dye_ops or ()),
        "guide_cage": cfg,
    })
    try:
        compiled_salon = salon_geometry.compile_salon(compiled_cage, salon_recipe, lock_overrides, bvh)
    except (ValueError, KeyError, TypeError, OverflowError) as exc:
        raise RefusalError(f"Cannot compile Guide Cage '{root_name}': {exc}", code="VALIDATION") from exc
    head_label = head_name_override or (head_obj.name if head_obj is not None else "")
    spec_dict = hsc.emit_stylized_hair_spec(compiled_salon, head_object=head_label or "Head")

    existing = target_obj if target_obj is not None else scene.objects.get(root_name)
    gcsn.assert_commit_write_authority(context, scene, root_name, target_obj=existing)
    if existing is not None and (existing.type != "EMPTY" or gcs.HAIR_GUIDE_CAGE_PROP not in existing):
        raise RefusalError(
            f"Refusing to overwrite non-guide-cage object '{root_name}' (type={existing.type}). "
            "Pass a distinct 'root_name' and use 'head_object' for the character head.",
            code="VALIDATION",
        )
    root, created_new_root, col, col_existed = existing, (existing is None), None, True
    old_owned, old_props, _meta_keys = [], None, (
        "angelo_hair_spec_json", "angelo_hair_spec_sha256", "angelo_hair_construction_method",
        hss.HAIR_SALON_PROP, gcs.HAIR_GUIDE_CAGE_PROP, HAIR_CARD_STUDIO_PROP, "angelo_hair_card_salon_recipe", gcsn.CAGE_UID_PROP,
    )
    staged, desired_names, desired_mats = [], [], []
    try:
        if created_new_root:
            root = bpy.data.objects.new(root_name, None)
            scene.collection.objects.link(root)
            owner_label = gcsn.logical_commit_name(context, root)
        else:
            owner_label = gcsn.logical_commit_name(context, root)
            old_owned = gcsn.owned_children_in_scene(root, scene, owner_label)
            gcsn.assert_no_shared_collection_mutation(old_owned, scene, owner_label, root_obj=root)
            old_props = {k: root[k] for k in _meta_keys if k in root}
        cage_uid = gcsn.ensure_root_uid(root)
        pre_cols = set(scene.collection.children)
        col = gcsn.ensure_cage_collection(scene, owner_label, old_owned=old_owned, owner_uid=cage_uid)
        col_existed = col in pre_cols
        inv_root = root.matrix_world.inverted() if root.matrix_world.determinant() != 0.0 else Matrix.Identity(4)
        need_group_mats = mode in ("GUIDES_ONLY", "BOTH") or bool(use_group_colors)
        group_mats = {}
        if need_group_mats:
            for gid in gcs.GUIDE_CAGE_GROUP_ORDER:
                m = gcsn.create_staging_material(f"_tmp_{root.name}_Grp_{gid}", gcs.GUIDE_CAGE_GROUPS[gid]["color_rgba"], roughness=0.30)
                group_mats[gid] = m
                desired_mats.append((m, f"{root.name}_Grp_{gid}"))
        ghost_mat = None
        if mode in ("GUIDES_ONLY", "BOTH") and cfg.get("overlay_baseline"):
            ghost_mat = gcsn.create_staging_material(f"_tmp_{root.name}_BaselineGhost", (0.76, 0.78, 0.82, 0.35), roughness=0.65, alpha=0.35)
            desired_mats.append((ghost_mat, f"{root.name}_BaselineGhost"))
        hair_mat = None
        if mode in ("MESH", "BOTH") and not use_group_colors:
            hair_mat = gcsn.create_staging_material(f"_tmp_{root.name}_HairMat", (0.16, 0.19, 0.34, 1.0), roughness=0.36)
            desired_mats.append((hair_mat, f"{root.name}_HairMat"))

        salon_pts_by_id = {sg.lock_id: sg.points for sg in compiled_salon["guides"]}
        curve_count = 0
        if mode in ("GUIDES_ONLY", "BOTH"):
            in_front = (mode == "BOTH")
            for g in guides:
                disp_pts = salon_pts_by_id.get(g.lock_id, g.points)
                loc_pts = gcsn.world_pts_to_root_local(disp_pts, inv_root)
                cname = f"{root.name}_G_{g.lock_id}"
                co = gcsn.build_guide_curve_obj(
                    cname, loc_pts, group_mats[g.group_id],
                    root=root, col=col, group_id=g.group_id, role="guide",
                    visible=g.visible, in_front=in_front, lock_id=g.lock_id, staged=staged,
                )
                desired_names.append((co, cname))
                curve_count += 1
            if cfg.get("overlay_baseline") and ghost_mat is not None:
                for bg in compiled_cage.get("baseline_guides") or ():
                    if not cfg["groups"][bg.group_id]["visible"]:
                        continue
                    bname = f"{root.name}_Base_{bg.lock_id}"
                    bo = gcsn.build_guide_curve_obj(
                        bname, gcsn.world_pts_to_root_local(bg.points, inv_root), ghost_mat,
                        root=root, col=col, group_id=bg.group_id, role="baseline_ghost", visible=True, bevel_m=0.0010, staged=staged,
                    )
                    desired_names.append((bo, bname))
            if cfg.get("show_roots"):
                ro = gcsn.build_root_markers(root.name, guides, inv_root, root, col, desired_mats=desired_mats, staged=staged)
                desired_names.append((ro, f"{root.name}_Roots"))

        lock_objs, lock_ids = [], []
        if mode in ("MESH", "BOTH"):
            for sg in compiled_salon["guides"]:
                if not getattr(sg, "visible", True):
                    continue
                gid = sg.cage_group or (sg.group.replace("group:", "").upper() if sg.group.startswith("group:") else "BACK_L2")
                lname = f"{root.name}_{sg.lock_id}"
                m = salon_ops._build_strand_quad_mesh(
                    lname, sg, profile=cfg["profile"], head_frame=hf, world_to_local=inv_root,
                )
                obj = gcsn._new_tracked_obj(lname, m, staged)
                obj.parent = root
                obj.data.materials.append(group_mats.get(gid, hair_mat) if use_group_colors else hair_mat)
                obj[WALL_TAG] = True
                obj[gcs.HAIR_GUIDE_OWNER_PROP] = root.name
                obj["angelo_hair_lock_id"] = sg.lock_id
                obj["angelo_hair_layer"] = "L1_Inner" if sg.is_inner else f"L_{gid}"
                obj["angelo_hair_is_inner"] = bool(sg.is_inner)
                obj[gcs.HAIR_GUIDE_GROUP_PROP] = gid
                obj[gcs.HAIR_GUIDE_ROLE_PROP] = "mesh"
                if head_obj is not None:
                    obj["angelo_hair_scalp_ref"] = head_label
                col.objects.link(obj)
                desired_names.append((obj, lname))
                lock_objs.append(obj)
                lock_ids.append(sg.lock_id)
            if compiled_salon["ornaments"]:
                for orn, oo in zip(compiled_salon["ornaments"], gcsn.build_ornament_objs(root.name, compiled_salon["ornaments"], inv_root, root, col, desired_mats=desired_mats, staged=staged)):
                    desired_names.append((oo, f"{root.name}_Orn_{orn.step_id}"))

        rig_obj = None
        if mode in ("MESH", "BOTH") and generate_rig:
            rig_obj = salon_ops._build_bone_rig(root, spec_dict["bone_chains"], col, lock_objs=lock_objs, world_to_local=inv_root, owner_label=owner_label)
            if rig_obj is not None:
                staged.append(rig_obj)
                rig_obj[gcs.HAIR_GUIDE_OWNER_PROP] = owner_label
                rig_obj["angelo_hair_rig_role"] = "cage_rig"
                desired_names.append((rig_obj, f"{root.name}_Rig"))

        if lock_objs and dye_ops:
            for d_op in dye_ops:
                salon_ops._apply_zone_dye_blender(
                    root, dye_zone=d_op.get("dye_zone", "INNER"), dye_rgb=d_op.get("dye_rgb") or [0.92, 0.34, 0.58],
                    bleach_stage=int(d_op.get("bleach_stage", 2)), strength=float(d_op.get("dye_strength", 0.85)),
                    tip_fraction=float(d_op.get("tip_fraction", 0.32)), streak_count=int(d_op.get("streak_count", 6)),
                    targets_override=lock_objs,
                )

        for s_obj in staged:
            s_obj[gcsn.OWNER_UID_PROP] = cage_uid
            if owner_label != root.name and gcs.HAIR_GUIDE_OWNER_PROP in s_obj:
                s_obj[gcs.HAIR_GUIDE_OWNER_PROP] = owner_label
        # Prepare, validate & publish ALL metadata BEFORE destroying old_owned (recoverable on any failure!)
        prev_rev = 0
        if gcs.HAIR_GUIDE_CAGE_PROP in root:
            try:
                prev_rev = int(json.loads(root[gcs.HAIR_GUIDE_CAGE_PROP]).get("revision", 0))
            except Exception:
                prev_rev = 0
        revision = prev_rev + 1
        spec_json = json.dumps(spec_dict, separators=(",", ":"))
        spec_sha = hashlib.sha256(spec_json.encode("utf-8")).hexdigest()
        salon_json = json.dumps(compiled_salon["recipe"], separators=(",", ":"))
        cage_meta_json = json.dumps({
            "config": cfg, "emit_mode": mode, "emit_target": target_mode,
            "use_group_colors": bool(use_group_colors), "generate_rig": bool(generate_rig),
            "head_object": head_label,
            "root_matrix_world": [[round(float(v), 6) for v in row] for row in root.matrix_world],
            "dye_ops": list(dye_ops or ()), "lock_overrides": dict(lock_overrides or {}), "revision": revision,
        }, separators=(",", ":"))
        hc_meta_json = hc_salon_json = hc_info = None
        if target_mode in ("HAIR_CARDS", "BOTH"):
            hc_studio = hsc.emit_hair_card_studio_recipe(compiled_salon)
            hc_salon = hsc.emit_hair_card_recipe(compiled_salon)
            if hc_studio["layers"]:
                hc_spec.validate_recipe(hc_studio)
                hc_meta_json = json.dumps({"recipe": hc_studio, "source": "hair_guide_cage", "root_object": owner_label}, separators=(",", ":"))
                hc_salon_json = json.dumps(hc_salon, separators=(",", ":"))
            hc_info = {"layer_count": len(hc_studio["layers"]), "portable_gltf": True, "studio_recipe_prop": HAIR_CARD_STUDIO_PROP}

        # Run final post-Salon geometry audit INSIDE the recoverable transaction BEFORE mutating/swapping!
        telem = dict(compiled_cage["telemetry"])
        if salon_steps or lock_overrides:
            scalp_eval_fn = (lambda pts: gcsn.eval_scalp_signed_dist_bvh(pts, bvh)) if bvh is not None else None
            telem.update(salon_geometry.audit_salon(compiled_cage, compiled_salon, scalp_eval_fn, "post_salon_guides"))
        else:
            telem["audited_strand_count"] = len(guides)
            telem["telemetry_source"] = "base_guide_cage"

        new_props = {
            "angelo_hair_spec_json": spec_json,
            "angelo_hair_spec_sha256": spec_sha,
            "angelo_hair_construction_method": spec_dict["construction_method"],
            hss.HAIR_SALON_PROP: salon_json,
            gcs.HAIR_GUIDE_CAGE_PROP: cage_meta_json,
            HAIR_CARD_STUDIO_PROP: hc_meta_json if hc_meta_json is not None else gcsn.DEL_PROP,
            "angelo_hair_card_salon_recipe": hc_salon_json if hc_salon_json is not None else gcsn.DEL_PROP,
            gcsn.CAGE_UID_PROP: cage_uid,
        }
    except Exception:
        gcsn.rollback_staged_build(root, created_new_root, old_props, _meta_keys, staged, desired_mats, col=col, col_existed=col_existed)
        raise

    # Two-phase recoverable swap: reversible detach/rename/metadata write first, post-commit orphan GC second
    gcsn.commit_staged_swap(
        root, old_owned, new_props, old_props, _meta_keys, desired_names, desired_mats,
        scene=scene, staged=staged, created_root=created_new_root, col=col, col_existed=col_existed, col_owner_uid=cage_uid,
    )
    rig_name = rig_obj.name if rig_obj is not None else None

    compact_telem = {k: telem[k] for k in (
        "visible_guides", "overlap_violations_after", "surface_intersections", "scalp_profile_penetrations",
        "min_surface_gap_mm", "min_scalp_clearance_mm", "max_root_kink_deg", "baseline_delta_rms_mm",
        "audited_strand_count", "telemetry_source",
    )}
    details = {
        "root_object": owner_label, "head_object": head_label,
        "preset": cfg["preset"], "emit_mode": mode, "revision": revision,
        "guide_curve_count": curve_count, "lock_mesh_count": len(lock_objs),
        "ornament_count": len(compiled_salon["ornaments"]), "rig_object": rig_name or "",
        "telemetry": compact_telem,
    }
    measured = {**compact_telem, "min_inter_layer_gap_mm": telem["min_inter_layer_gap_mm"], "clamped_count": len(compiled_cage["clamped_params"]), "lock_ids": lock_ids[:48]}
    receipt = {
        "root_object": owner_label, "emit_mode": mode, "revision": revision,
        "guide_curve_count": curve_count, "lock_mesh_count": len(lock_objs),
        "ornament_count": len(compiled_salon["ornaments"]), "rig_object": rig_name,
        "spec_sha256": spec_sha, "applied_config": cfg,
        "clamped_params": compiled_cage["clamped_params"], "lock_ids": lock_ids,
        "telemetry": telem, "details": details, "measured": measured,
    }
    if hc_info is not None:
        receipt["hair_cards"] = hc_info
    if getattr(context, "staged_extras", None) is not None:
        receipt["_live_root_obj"] = root
    return receipt


_extract_cage_patch = gcs.extract_guide_cage_patch


def _resolve_scene_targets(context, scene, operation, op):
    """Scene-scoped, fail-closed target & head resolution (also supports newly staged unlinked heads)."""
    raw_target = str(operation.get("target") or "").strip()
    raw_root = str(operation.get("root_name") or "").strip()
    raw_head = str(operation.get("head_object") or "").strip()

    head_obj = None
    if raw_head:
        head_obj = gcsn.resolve_live_or_staged_obj(context, scene, raw_head)
        if head_obj is None or head_obj.type != "MESH":
            raise RefusalError(f"head_object '{raw_head}' not found as a MESH in active scene", code="STALE_DEPENDENCY")

    target_obj = None
    if raw_target:
        target_obj = gcsn.resolve_live_or_staged_obj(context, scene, raw_target)
        if target_obj is None:
            raise RefusalError(f"target '{raw_target}' not found in active scene", code="STALE_DEPENDENCY")
        if op == "GUIDE_CAGE_BUILD" and target_obj.type == "MESH" and gcs.HAIR_GUIDE_CAGE_PROP not in target_obj:
            if head_obj is None:
                head_obj = target_obj
            target_obj = None
    elif raw_root and op != "GUIDE_CAGE_BUILD":
        target_obj = gcsn.resolve_live_or_staged_obj(context, scene, raw_root)
        if target_obj is None:
            raise RefusalError(f"root_name '{raw_root}' not found in active scene", code="STALE_DEPENDENCY")
    elif op == "GUIDE_CAGE_INSPECT":
        target_obj = next((o for o in scene.objects if gcs.HAIR_GUIDE_CAGE_PROP in o), None)

    if head_obj is None and target_obj is not None and gcs.HAIR_GUIDE_CAGE_PROP in target_obj:
        try:
            sm = json.loads(target_obj[gcs.HAIR_GUIDE_CAGE_PROP])
            if sm.get("head_object"):
                cand = gcsn.resolve_live_or_staged_obj(context, scene, sm["head_object"])
                if cand is not None and cand.type == "MESH":
                    head_obj = cand
        except Exception:
            pass
    return target_obj, head_obj


def apply_guide_cage_op(context, operation):
    """Handle GUIDE_CAGE_INSPECT / GUIDE_CAGE_BUILD / GUIDE_CAGE_PATCH / GUIDE_CAGE_RENDER_4VIEW."""
    if isinstance(operation.get("parameters"), dict):
        operation = operation["parameters"]
    op = str(operation.get("operation") or "").upper()
    receipt_op = str(operation.get("_receipt_op") or op).upper()
    scene = context.scene
    target_obj, head_obj = _resolve_scene_targets(context, scene, operation, op)

    if op == "GUIDE_CAGE_INSPECT":
        saved, telemetry, live_metrics, salon_telemetry = None, None, None, None
        target_lbl = gcsn.logical_commit_name(context, target_obj) if target_obj is not None else None
        if target_obj is not None and gcs.HAIR_GUIDE_CAGE_PROP in target_obj:
            try:
                saved = json.loads(target_obj[gcs.HAIR_GUIDE_CAGE_PROP])
            except Exception as exc:
                raise RefusalError(f"Corrupt {gcs.HAIR_GUIDE_CAGE_PROP} metadata on '{target_lbl}': {exc}", code="VALIDATION") from exc
            hf, bvh = gcsn.head_frame_and_bvh_from_obj(head_obj)
            bvh_cb = (lambda gs: gcsn.clear_guides_against_bvh(gs, bvh)) if bvh is not None else None
            bvh_ev = (lambda pts: gcsn.eval_scalp_signed_dist_bvh(pts, bvh)) if bvh is not None else None
            try:
                if not isinstance(saved, dict):
                    raise ValueError("expected Guide Cage metadata")
                cage = gcm.compile_guide_cage(saved.get("config"), head=hf, scalp_clearance_fn=bvh_cb, scalp_eval_fn=bvh_ev)
                telemetry = {**cage["telemetry"], "telemetry_source": "recompiled_config"}
                recipe = json.loads(target_obj.get(hss.HAIR_SALON_PROP, "{}"))
                overrides = saved.get("lock_overrides")
                if recipe.get("steps") or overrides:
                    replay = salon_geometry.compile_salon(cage, recipe, overrides, bvh)
                    salon_telemetry = salon_geometry.audit_salon(cage, replay, bvh_ev, "recompiled_salon")
            except (AttributeError, ValueError, KeyError, TypeError, OverflowError) as exc:
                raise RefusalError(f"Cannot replay Guide Cage '{target_lbl}': {exc}", code="VALIDATION") from exc
            live_metrics = gcsn.inspect_live_children(target_obj, scene=scene, owner_label=target_lbl)
        # Direct responses retain at most ten scalar fields per nested object.
        audit = salon_telemetry or telemetry or {}
        compact = {key: audit[key] for key in (
            "telemetry_source", "audited_strand_count", "min_frame_outward_dot", "surface_intersections",
            "overlap_violations_after", "min_inter_layer_gap_mm", "min_scalp_clearance_mm",
            "scalp_profile_penetrations", "base_surface_intersections", "base_overlap_violations",
        ) if key in audit}
        return {
            "ok": True,
            "operation": op,
            "target": target_lbl,
            "has_guide_cage": saved is not None,
            "saved_state": saved,
            "telemetry": telemetry,
            "salon_telemetry": salon_telemetry,
            "live_metrics": live_metrics,
            "presets": gcs.list_guide_cage_presets(),
            "bounds": gcs.guide_cage_bounds_summary(),
            "details": {"target": target_lbl or "", "has_guide_cage": saved is not None, "telemetry": compact},
            "measured": live_metrics or {"preset_count": len(gcs.GUIDE_CAGE_PRESET_NAMES)},
        }

    if op == "GUIDE_CAGE_RENDER_4VIEW":
        if target_obj is None or gcs.HAIR_GUIDE_CAGE_PROP not in target_obj:
            raise RefusalError("GUIDE_CAGE_RENDER_4VIEW requires a valid guide cage target in active scene", code="VALIDATION")
        hf, _bvh = gcsn.head_frame_and_bvh_from_obj(head_obj)
        return gc4v.render_guide_cage_4view(
            scene, target_obj, head_obj=head_obj, head_frame=hf,
            output_path=str(operation.get("output_path") or ""),
            resolution=int(operation.get("resolution", 1024)),
            show_head=bool(operation.get("show_head", True)),
            disk_journal=getattr(context, "disk_journal", None),
            owner_label=gcsn.logical_commit_name(context, target_obj),
        )

    hf, bvh = gcsn.head_frame_and_bvh_from_obj(head_obj)
    bvh_cb = (lambda gs: gcsn.clear_guides_against_bvh(gs, bvh)) if bvh is not None else None
    bvh_ev = (lambda pts: gcsn.eval_scalp_signed_dist_bvh(pts, bvh)) if bvh is not None else None
    clamp_oof = bool(operation.get("clamp_out_of_range", True))

    head_logical = gcsn.logical_commit_name(context, head_obj) if head_obj is not None else ""
    try:
        if op == "GUIDE_CAGE_BUILD":
            raw_cfg = _extract_cage_patch(operation)
            compiled = gcm.compile_guide_cage(
                raw_cfg, head=hf, preset=raw_cfg.get("preset") or operation.get("guide_cage_preset"),
                clamp_out_of_range=clamp_oof, scalp_clearance_fn=bvh_cb, scalp_eval_fn=bvh_ev,
            )
            default_rn = f"{head_logical}_HairGuideCage" if head_logical else "Angelo_HairGuideCage"
            req_rn = str(operation.get("root_name") or "").strip()
            target_logical = gcsn.logical_commit_name(context, target_obj) if target_obj is not None else ""
            if target_obj is not None and req_rn and req_rn not in (target_obj.name, target_logical):
                raise RefusalError(f"Conflicting GUIDE_CAGE_BUILD target '{target_obj.name}' and root_name '{req_rn}'", code="VALIDATION")
            root_name = target_obj.name if target_obj is not None else (req_rn or default_rn)
            emit_mode = str(operation.get("emit_mode") or "BOTH").upper()
            emit_target = str(operation.get("emit_target") or "STYLIZED_HAIR").upper()
            use_grp_col = bool(operation.get("use_group_colors", False))
            generate_rig = bool(operation.get("generate_rig", False))
            steps = operation.get("steps") or []
            anchors = operation.get("anchors") or {}
            dye_ops, lock_overrides = [], {}
        elif op == "GUIDE_CAGE_PATCH":
            if target_obj is None or gcs.HAIR_GUIDE_CAGE_PROP not in target_obj:
                raise RefusalError("GUIDE_CAGE_PATCH requires an existing guide cage root in active scene", code="VALIDATION")
            saved_meta = json.loads(target_obj[gcs.HAIR_GUIDE_CAGE_PROP])
            if not isinstance(saved_meta, dict) or not isinstance(saved_meta.get("config", {}), dict):
                raise ValueError("Malformed Guide Cage metadata")
            patch_in = _extract_cage_patch(operation)
            prev_preset = str((saved_meta.get("config") or {}).get("preset") or "")
            patched_cfg, clamped = gcs.patch_guide_cage_config(
                saved_meta.get("config"), patch_in, clamp_out_of_range=clamp_oof,
            )
            compiled = gcm.compile_guide_cage(
                patched_cfg, head=hf, clamp_out_of_range=clamp_oof, scalp_clearance_fn=bvh_cb, scalp_eval_fn=bvh_ev,
            )
            compiled["clamped_params"].update(clamped)
            root_name = target_obj.name
            emit_mode = str(operation.get("emit_mode") or saved_meta.get("emit_mode") or "BOTH").upper()
            emit_target = str(operation.get("emit_target") or saved_meta.get("emit_target") or "STYLIZED_HAIR").upper()
            use_grp_col = bool(operation.get("use_group_colors", saved_meta.get("use_group_colors", False)))
            generate_rig = bool(operation.get("generate_rig", saved_meta.get("generate_rig", False)))
            cur_salon = json.loads(target_obj[hss.HAIR_SALON_PROP]) if hss.HAIR_SALON_PROP in target_obj else {}
            steps = operation.get("steps") if operation.get("steps") is not None else cur_salon.get("steps", [])
            anchors = operation.get("anchors") if operation.get("anchors") is not None else cur_salon.get("anchors", {})
            dye_ops = list(saved_meta["dye_ops"]) if "dye_ops" in saved_meta else list(cur_salon.get("dye_ops") or ())
            clear_ov = bool(patch_in.get("reset_to_baseline")) or (bool(patch_in.get("preset")) and str(patch_in["preset"]).upper() != prev_preset)
            lock_overrides = {} if clear_ov else dict(saved_meta.get("lock_overrides") or {})
        else:
            raise RefusalError(f"Unsupported guide cage operation {op!r}", code="VALIDATION")
    except RefusalError:
        raise
    except (ValueError, TypeError, KeyError, OverflowError) as exc:
        raise RefusalError(str(exc), code="VALIDATION") from exc

    mat_res = materialize_guide_cage(
        scene, compiled, root_name=root_name, head_obj=head_obj,
        emit_mode=emit_mode, emit_target=emit_target, use_group_colors=use_grp_col,
        generate_rig=generate_rig, salon_steps=steps, salon_anchors=anchors,
        dye_ops=dye_ops, lock_overrides=lock_overrides, bvh=bvh,
        context=context, head_name_override=head_logical, target_obj=target_obj,
    )
    live_root_obj = mat_res.pop("_live_root_obj", None)
    out = {"ok": True, "operation": receipt_op, **mat_res}
    record_receipt(out)
    if live_root_obj is not None:
        out["_live_root_obj"] = live_root_obj
    return out
