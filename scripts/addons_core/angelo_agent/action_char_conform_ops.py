# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged transactional ``angelo_scene_program`` kernel for Character Conform (v2.5.0).

Runs strictly on disposable staged IDs owned by ``StagedActionContext`` with atomic commit/rollback,
linked-library refusal, deny-read policy enforcement, and quantitative read-back.
"""

import re

import numpy as np

from . import (
    char_conform_landmarks as lm_mod,
    char_conform_ops as conform_ops,
    char_conform_pin_modal as pin_modal,
    char_conform_regions as regions_mod,
    policy_deny_read,
    ref_board_overlay as ref_ov,
)
from .action_budget import _modifier_bound, _update_stage
from .action_context import _mesh, _readback
from .char_conform_spec import BACKUP_SHAPE_KEY, CONFORM_PROP, CONFORM_SHAPE_KEY, REF_IMAGE_VIEWS
from .cloth_refit_pipeline import _mesh_world_arrays
from .cloth_refit_weights import find_body_armature
from .refusal_codes import RefusalError
from .shape_key_ops import _require_private_keys, _stage_identity_map

_STAGED_COPY_RE = re.compile(r"__angelo_copy_[0-9a-fA-F]+_")


def _check_not_linked(obj, label):
    if obj is None:
        return
    sk = getattr(obj.data, "shape_keys", None) if obj.type == "MESH" else None
    for blk in (obj, obj.data, sk):
        if blk is not None and (blk.library is not None or getattr(blk, "override_library", None) is not None):
            raise RefusalError("%s %r comes from a linked or overridden library" % (label, obj.name), code="UNSUPPORTED")


def _live_name(context, handle, staged_obj):
    originals = getattr(context, "originals", None)
    if isinstance(originals, dict):
        if handle and originals.get(handle) is not None:
            return originals[handle].name
        uid = getattr(staged_obj, "session_uid", None)
        for h, staged in getattr(context, "objects", {}).items():
            if staged is staged_obj or (uid is not None and getattr(staged, "session_uid", None) == uid):
                orig = originals.get(h)
                if orig is not None:
                    return orig.name
    if handle:
        live = context.extras.get("live_names", {}).get(handle)
        if live:
            return _STAGED_COPY_RE.sub("", live)
    return _STAGED_COPY_RE.sub("", staged_obj.name)


def _scrub_receipt(value, name_map):
    if isinstance(value, str):
        return name_map[value] if (name_map and value in name_map) else _STAGED_COPY_RE.sub("", value)
    if isinstance(value, dict):
        return {k: _scrub_receipt(v, name_map) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub_receipt(v, name_map) for v in value]
    if isinstance(value, tuple):
        return tuple(_scrub_receipt(v, name_map) for v in value)
    return value


def _find_staged_armature(context, obj, explicit_ref=None):
    if explicit_ref is not None:
        arm = context.resolve(explicit_ref)
        if arm is None or getattr(arm, "type", "") != "ARMATURE":
            raise RefusalError("character_conform armature must reference an ARMATURE object", code="VALIDATION")
        return explicit_ref, arm
    raw = find_body_armature(obj)
    if raw is None:
        return None, None
    originals = getattr(context, "originals", None) or {}
    objects = getattr(context, "objects", None) or {}
    raw_uid = getattr(raw, "session_uid", None)
    for handle, staged in objects.items():
        if staged is raw or (raw_uid is not None and getattr(staged, "session_uid", None) == raw_uid):
            return handle, staged
        orig = originals.get(handle)
        if orig is not None and (orig is raw or (raw_uid is not None and getattr(orig, "session_uid", None) == raw_uid)):
            return handle, staged
    return None, raw


def _track_mesh_keys(context, mesh_obj):
    sk = getattr(getattr(mesh_obj, "data", None), "shape_keys", None)
    if sk is not None and sk not in context.owned_ids:
        context.track_id(sk)


def _ref_scene(context):
    """Return the scene holding read-only ``Angelo_Ref_*`` planes (staged scene or live source scene)."""
    import bpy

    sc = getattr(context, "scene", None)
    if sc is not None and any(conform_ops.find_ref_empty(sc, v) is not None for v in REF_IMAGE_VIEWS):
        return sc
    for orig in (getattr(context, "originals", None) or {}).values():
        for live_sc in getattr(orig, "users_scene", ()):
            if live_sc != sc:
                return live_sc
    return getattr(bpy.context, "scene", None) or sc


def _count_lock_vg_verts(source_obj, vg_name=None):
    name = vg_name or conform_ops.DEFAULT_LOCK_VG
    vg = source_obj.vertex_groups.get(name) if getattr(source_obj, "vertex_groups", None) else None
    if vg is None:
        return 0
    g_idx, count = vg.index, 0
    for v in source_obj.data.vertices:
        if any(g.group == g_idx and g.weight > 1e-4 for g in v.groups):
            count += 1
    return count


def _inspect_character_conform(source_obj, *, target_obj=None, scene=None, lock_vg=None):
    """Read-only inspection of Character Conform state, 3D/2D alignment, region errors, and preflight checks."""
    arm = find_body_armature(source_obj)
    sk = getattr(source_obj.data, "shape_keys", None)
    key_names = [kb.name for kb in sk.key_blocks[1:]] if sk is not None else []
    pins = pin_modal.load_pins(source_obj.data)
    last_meta = conform_ops.parse_json_prop(source_obj.data, CONFORM_PROP, {})
    ref_views = [v.upper() for v in REF_IMAGE_VIEWS if conform_ops.find_ref_empty(scene, v) is not None]
    detected_atts = []
    if scene is not None:
        src_n = conform_ops.clean_name(source_obj.name)
        tgt_n = conform_ops.clean_name(target_obj.name) if target_obj is not None else ""
        arm_n = conform_ops.clean_name(arm.name) if arm is not None else ""
        for o in scene.objects:
            o_n = conform_ops.clean_name(o.name)
            if o.type != "MESH" or o.library is not None or o_n in (src_n, tgt_n):
                continue
            par_n = conform_ops.clean_name(o.parent.name) if o.parent is not None else ""
            o_arm = find_body_armature(o)
            o_arm_n = conform_ops.clean_name(o_arm.name) if o_arm is not None else ""
            if par_n == src_n or (arm_n and o_arm_n == arm_n and conform_ops._ATTACH_NAME_RE.search(o_n)):
                detected_atts.append(o_n)
    uv_ready = bool(
        getattr(source_obj.data.uv_layers, "active", None) is not None
        and (target_obj is None or getattr(target_obj.data.uv_layers, "active", None) is not None)
    )
    lock_vg_verts = _count_lock_vg_verts(source_obj, lock_vg)
    preflight = []
    if target_obj is None and not ref_views:
        preflight.append("no target_mesh or Angelo_Ref_* turnaround planes detected")
    if arm is not None:
        preflight.append("pass parameters.armature so skeleton refit receives write ownership")
    if not uv_ready:
        preflight.append("active UV map missing on source or target; match_by_uv unavailable")
    if lock_vg and source_obj.vertex_groups.get(lock_vg) is None:
        preflight.append("requested lock_vertex_group '%s' not found on source" % lock_vg)
    out = {
        "source": conform_ops.clean_name(source_obj.name),
        "vertex_count": len(source_obj.data.vertices),
        "face_count": len(source_obj.data.polygons),
        "armature": conform_ops.clean_name(arm.name) if arm is not None else "",
        "armature_bone_count": len(arm.data.bones) if arm is not None else 0,
        "shape_key_count": sum(1 for k in key_names if k not in (BACKUP_SHAPE_KEY, CONFORM_SHAPE_KEY)),
        "has_backup": BACKUP_SHAPE_KEY in key_names,
        "has_conform_key": CONFORM_SHAPE_KEY in key_names,
        "saved_pins_count": len(pins),
        "ref_views": ref_views,
        "uv_match_ready": uv_ready,
        "lock_vertex_group_verts": lock_vg_verts,
        "detected_attachments": detected_atts,
        "preflight_warnings": preflight,
        "last_conform": last_meta if isinstance(last_meta, dict) else {},
    }
    if target_obj is not None:
        sv, _se, st = _mesh_world_arrays(source_obj)
        tv, _te, tt = _mesh_world_arrays(target_obj)
        audit = ref_ov.audit_meshes_five_views(sv, st, tv, tt, resolution=96)
        q_fn = conform_ops._make_bvh_nearest_query(tv, tt)
        d_mm = np.linalg.norm(sv - q_fn(sv)[0], axis=1) * 1000.0
        src_lm = lm_mod.extract_mesh_landmarks(sv, st, region="AUTO")
        reg_diag = regions_mod.compute_region_errors(sv, d_mm, src_lm, region=src_lm["region"])
        out.update({
            "target": conform_ops.clean_name(target_obj.name),
            "current_min_iou": audit["min_iou"],
            "current_worst_p95_mm": audit["worst_p95_mm"],
            "current_mean_surface_mm": round(float(np.mean(d_mm)), 3) if len(d_mm) else 0.0,
            "current_p95_surface_mm": round(float(np.percentile(d_mm, 95)), 3) if len(d_mm) else 0.0,
            "region_errors": reg_diag["region_errors"],
            "worst_region": reg_diag["worst_region"],
            "top_hotspots": reg_diag["top_hotspots"],
        })
    if out["shape_key_count"] > 0 and source_obj.data.shape_keys is not None:
        try:
            from . import face_rig_facts
            sv_m, _se_m, st_m = _mesh_world_arrays(source_obj)
            kbs = [kb for kb in source_obj.data.shape_keys.key_blocks[1:] if kb.name not in (BACKUP_SHAPE_KEY, CONFORM_SHAPE_KEY)]
            mw_s = np.array(source_obj.matrix_world, dtype=np.float64)
            buf, sh = np.empty(len(sv_m) * 3, dtype=np.float32), {}
            for kb in kbs[:32]:
                if len(kb.data) == len(sv_m):
                    kb.data.foreach_get("co", buf)
                    sh[kb.name] = (buf.reshape(-1, 3).astype(np.float64) @ mw_s[:3, :3].T + mw_s[:3, 3]) - sv_m
            if sh:
                sw = face_rig_facts.sweep_motion(sv_m, st_m, sh, landmarks=None)
                out["facial_motion_sweep"] = {
                    "ok": sw["ok"], "poses_tested": sw["poses_tested"],
                    "issue_count": sw["issue_count"], "issues": sw["issues"][:6],
                }
        except Exception:  # noqa: BLE001
            pass
    return out


def detect_character_landmarks(source_obj, *, region="AUTO", target_obj=None):
    """Read-only anatomical landmark extraction with FOUND/GUESSED provenance and optional target match."""
    sv, _se, st = _mesh_world_arrays(source_obj)
    res = lm_mod.extract_mesh_landmarks(sv, st, region=region)
    out = {
        "source": conform_ops.clean_name(source_obj.name),
        "region": res["region"],
        "found_count": int(res["found_count"]),
        "guessed_count": int(res["guessed_count"]),
        "landmarks": {k: [round(float(c), 5) for c in v] for k, v in res["points"].items()},
        "sources": dict(res["sources"]),
    }
    if target_obj is not None:
        tv, _te, tt = _mesh_world_arrays(target_obj)
        t_res = lm_mod.extract_mesh_landmarks(tv, tt, region=res["region"])
        _ms, _mt, _mw, m_names = lm_mod.match_landmarks(res, t_res)
        out.update({
            "target": conform_ops.clean_name(target_obj.name),
            "target_found_count": int(t_res["found_count"]),
            "target_guessed_count": int(t_res["guessed_count"]),
            "target_landmarks": {k: [round(float(c), 5) for c in v] for k, v in t_res["points"].items()},
            "target_sources": dict(t_res["sources"]),
            "matched_count": int(len(m_names)),
        })
    return out


def _apply_restore(context, obj, operation, params, name_map):
    from . import char_conform_ui as conform_ui

    _mesh(context, obj)
    _require_private_keys(context, obj)
    _check_not_linked(obj, "character_conform source")

    att_refs, att_objs = list(params.get("attachments") or ()), []
    for ref in att_refs:
        ao = context.resolve(ref)
        _mesh(context, ao); _require_private_keys(context, ao)
        _check_not_linked(ao, "character_conform attachment")
        name_map[ao.name] = _live_name(context, ref, ao)
        att_objs.append(ao)

    arm_handle, arm_obj = _find_staged_armature(context, obj, explicit_ref=params.get("armature"))
    rig_skipped_unowned = False
    if arm_obj is not None:
        _check_not_linked(arm_obj, "character_conform armature")
        if arm_obj in context.owned_ids:
            context.require_private(arm_obj.data)
            name_map[arm_obj.name] = _live_name(context, arm_handle, arm_obj)
        else:
            arm_obj, rig_skipped_unowned = None, True

    try:
        res = conform_ui.restore_pre_conform(
            obj, scene=context.scene, view_layer=context.view_layer,
            armature_obj=arm_obj, attachments=att_objs, stage_context=context,
        )
    except ValueError as err:
        raise RefusalError("character_conform RESTORE: %s" % err, code="VALIDATION") from err

    _track_mesh_keys(context, obj)
    for ao in att_objs:
        _track_mesh_keys(context, ao)
    _update_stage(context)
    _modifier_bound(context, obj, prospective=True)

    writes = {}
    if arm_obj is not None and arm_handle and not arm_handle.startswith("$") and res.get("bones_restored", 0) > 0:
        writes[arm_handle] = ["object", "armature", "kind:character_conform"]  # i18n: internal write tag
    for ref in att_refs:
        if not ref.startswith("$"):
            writes[ref] = ["object", "mesh", "kind:character_conform"]  # i18n: internal write tag
    if rig_skipped_unowned:
        res["rig_skipped_unowned"] = True
        res["warnings"] = ["armature was not owned in write_set; pass parameters.armature to restore rig bones"]
    clean = _scrub_receipt(res, name_map)
    return _readback(obj, operation, **({"writes": writes} if writes else {}), **clean)


def apply_character_conform(context, obj, operation):
    """Staged kernel for ``character_conform`` (``INSPECT``, ``DETECT_LANDMARKS``, ``RESTORE``, ``CONFORM``)."""
    params = operation["parameters"]
    op_mode = str(params.get("operation", "CONFORM")).upper()

    ref_images = params.get("reference_images")
    if ref_images:
        try:
            conform_ops.validate_reference_images(ref_images)
        except policy_deny_read.Denied as err:
            raise RefusalError(str(err), code="DECLINED", details={"policy": "deny_read"}) from err
        except ValueError as err:
            raise RefusalError("character_conform: %s" % err, code="VALIDATION") from err

    tgt_ref = params.get("target_mesh")
    tgt_obj = None
    if tgt_ref is not None:
        tgt_obj = context.resolve(tgt_ref)
        _mesh(context, tgt_obj, readonly=True)

    live_src = _live_name(context, operation["target"], obj)
    name_map = {obj.name: live_src}
    if tgt_obj is not None:
        name_map[tgt_obj.name] = _live_name(context, tgt_ref, tgt_obj)

    if op_mode == "INSPECT":
        _mesh(context, obj, readonly=True)
        try:
            res = _inspect_character_conform(
                obj, target_obj=tgt_obj, scene=_ref_scene(context), lock_vg=params.get("lock_vertex_group"),
            )
        except ValueError as err:
            raise RefusalError("character_conform INSPECT: %s" % err, code="VALIDATION") from err
        return _readback(obj, operation, target_read_only=True, **_scrub_receipt(res, name_map))

    if op_mode == "DETECT_LANDMARKS":
        _mesh(context, obj, readonly=True)
        try:
            res = detect_character_landmarks(obj, region=params["region"], target_obj=tgt_obj)
        except ValueError as err:
            raise RefusalError("character_conform DETECT_LANDMARKS: %s" % err, code="VALIDATION") from err
        return _readback(obj, operation, target_read_only=True, **_scrub_receipt(res, name_map))

    if op_mode == "REPAIR_PROXY":
        from . import char_conform_guard as cguard

        _mesh(context, obj, readonly=True)
        src_audit = cguard.audit_mesh_topology_guard(obj)
        tgt_audit = cguard.audit_mesh_topology_guard(tgt_obj) if tgt_obj is not None else None
        out = {
            "source_audit": src_audit,
            "target_audit": tgt_audit,
            "vertex_order_preserved": True,
            "topology_hash_before": src_audit["topology_hash"],
            "topology_hash_after": src_audit["topology_hash"],
        }
        return _readback(obj, operation, target_read_only=True, **_scrub_receipt(out, name_map))

    if op_mode == "RESTORE":
        return _apply_restore(context, obj, operation, params, name_map)

    # CONFORM (mutating)
    from . import char_conform_guard as cguard
    from .studios._shared.fingerprint import topology_hash_from_blender_mesh

    _mesh(context, obj); _require_private_keys(context, obj)
    _check_not_linked(obj, "character_conform source")
    guard_on = bool(params.get("guard_broken_topology", True))
    _CONFORM_IGNORE_SKS = ("Basis", BACKUP_SHAPE_KEY, CONFORM_SHAPE_KEY)
    src_guard_audit = cguard.audit_mesh_topology_guard(obj) if guard_on else None
    topo_hash_before = src_guard_audit["topology_hash"] if src_guard_audit else topology_hash_from_blender_mesh(obj.data, ignore_shape_keys=_CONFORM_IGNORE_SKS)
    pre_world_verts = _mesh_world_arrays(obj)[0] if (guard_on and src_guard_audit and src_guard_audit["needs_proxy_guard"]) else None

    att_refs, att_objs = list(params.get("attachments") or ()), []
    for ref in att_refs:
        ao = context.resolve(ref)
        _mesh(context, ao); _require_private_keys(context, ao)
        _check_not_linked(ao, "character_conform attachment")
        name_map[ao.name] = _live_name(context, ref, ao); att_objs.append(ao)

    garm_refs, garm_objs = list(params.get("cascade_garments") or ()), []
    for ref in garm_refs:
        go = context.resolve(ref)
        _mesh(context, go); _require_private_keys(context, go)
        _check_not_linked(go, "character_conform garment")
        name_map[go.name] = _live_name(context, ref, go); garm_objs.append(go)

    arm_handle, arm_obj = _find_staged_armature(context, obj, explicit_ref=params.get("armature"))
    write_sk = bool(params["write_as_shape_key"])
    eff_rig_fit, rig_skipped_unowned = bool(params["rig_fit"]) and not write_sk, False
    if eff_rig_fit and arm_obj is not None:
        _check_not_linked(arm_obj, "character_conform armature")
        if arm_obj in context.owned_ids:
            context.require_private(arm_obj.data)
            name_map[arm_obj.name] = _live_name(context, arm_handle, arm_obj)
        else:
            eff_rig_fit, arm_obj, rig_skipped_unowned = False, None, True

    try:
        res = conform_ops.run_character_conform(
            obj, target_obj=tgt_obj, scene=context.scene, view_layer=context.view_layer,
            mode=params["mode"], region=params["region"], reference_images=ref_images,
            custom_pairs=params.get("landmark_pairs") or (), match_by_uv=bool(params["match_by_uv"]),
            symmetry_x=bool(params["symmetry_x"]), preserve_loops=bool(params["preserve_loops"]),
            rig_fit=eff_rig_fit, armature_obj=arm_obj, transfer_shape_keys=bool(params["transfer_shape_keys"]),
            attachments=att_objs, auto_attachments=False, cascade_garments=garm_objs,
            stiffness=float(params["stiffness"]), iterations=int(params["iterations"]),
            write_as_shape_key=write_sk, projection_mode=str(params["projection_mode"]),
            detail_projection=params.get("detail_projection"), lock_vertex_group=params.get("lock_vertex_group"),
            lock_regions=tuple(params.get("lock_regions") or ()), lock_behavior=str(params["lock_behavior"]),
            write_heatmap=bool(params["write_heatmap"]), depsgraph=context.view_layer.depsgraph,
            identity_map=_stage_identity_map(context), stage_context=context, source_name_override=live_src,
            target_name_override=(name_map.get(tgt_obj.name) if tgt_obj is not None else None),
            ref_scene=_ref_scene(context),
        )
    except policy_deny_read.Denied as err:
        raise RefusalError(str(err), code="DECLINED", details={"policy": "deny_read"}) from err
    except OverflowError as err:
        raise RefusalError("character_conform: %s" % err, code="LIMIT_EXCEEDED") from err
    except ValueError as err:
        raise RefusalError("character_conform: %s" % err, code="VALIDATION") from err

    if guard_on and src_guard_audit and src_guard_audit["needs_proxy_guard"] and pre_world_verts is not None:
        sk_grp = getattr(obj.data, "shape_keys", None)
        if write_sk and sk_grp is not None and CONFORM_SHAPE_KEY in sk_grp.key_blocks:
            n_v = len(obj.data.vertices)
            sk_loc = np.empty(n_v * 3, dtype=np.float32)
            sk_grp.key_blocks[CONFORM_SHAPE_KEY].data.foreach_get("co", sk_loc)
            mw = np.array(obj.matrix_world, dtype=np.float64)
            post_world = sk_loc.reshape(n_v, 3).astype(np.float64) @ mw[:3, :3].T + mw[:3, 3][None, :]
        else:
            post_world = _mesh_world_arrays(obj)[0]
        guarded_world, guard_stats = cguard.apply_rigid_shell_preservation(obj, pre_world_verts, post_world, src_guard_audit)
        if guard_stats["shells_rigid"] > 0 or guard_stats["loose_bound"] > 0:
            loc_pts = conform_ops._world_to_local(obj, guarded_world).astype(np.float32)
            if write_sk and sk_grp is not None and CONFORM_SHAPE_KEY in sk_grp.key_blocks:
                sk_grp.key_blocks[CONFORM_SHAPE_KEY].data.foreach_set("co", loc_pts.ravel())
            else:
                if sk_grp is not None and len(sk_grp.key_blocks) > 0:
                    sk_grp.key_blocks[0].data.foreach_set("co", loc_pts.ravel())
                obj.data.vertices.foreach_set("co", loc_pts.ravel())
            obj.data.update()
        res["shells_rigid"] = guard_stats["shells_rigid"]
        res["loose_bound"] = guard_stats["loose_bound"]
    topo_hash_after = topology_hash_from_blender_mesh(obj.data, ignore_shape_keys=_CONFORM_IGNORE_SKS)
    res["topology_hash_before"] = topo_hash_before
    res["topology_hash_after"] = topo_hash_after
    res["vertex_order_preserved"] = (topo_hash_before == topo_hash_after)
    if src_guard_audit is not None:
        res["topology_guard"] = {
            k: src_guard_audit[k]
            for k in ("shell_count", "floating_shell_count", "loose_verts", "non_manifold_edges", "degenerate_faces", "inverted_closed_shells")
        }

    _track_mesh_keys(context, obj)
    for extra_obj in att_objs + garm_objs:
        _track_mesh_keys(context, extra_obj)
    _update_stage(context)
    _modifier_bound(context, obj, prospective=True)

    writes = {}
    if eff_rig_fit and arm_handle and not arm_handle.startswith("$") and res.get("rig_bones_refit", 0) > 0:
        writes[arm_handle] = ["object", "armature", "kind:character_conform"]  # i18n: internal write tag
    if not write_sk:
        for ref in att_refs + garm_refs:
            if not ref.startswith("$"):
                writes[ref] = ["object", "mesh", "kind:character_conform"]  # i18n: internal write tag

    warns = list(res.get("warnings") or ())
    if rig_skipped_unowned:
        res["rig_skipped_unowned"] = True
        warns.append("armature was not owned in write_set; pass parameters.armature so skeleton refit is included automatically")
    if write_sk:
        skipped = ([k for k, cond in (("rig_fit", bool(params["rig_fit"]) and arm_obj is not None),
                                      ("attachments", bool(att_objs)), ("cascade_garments", bool(garm_objs))) if cond])
        if skipped:
            warns.append("write_as_shape_key=True skipped: " + ", ".join(skipped))
    if warns:
        res["warnings"] = warns
    clean = _scrub_receipt(res, name_map)
    return _readback(obj, operation, **({"writes": writes} if writes else {}), **clean)
