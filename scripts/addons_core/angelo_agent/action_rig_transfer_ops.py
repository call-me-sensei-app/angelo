# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged transactional ``angelo_scene_program`` kernel for ``rig_transfer`` (v2.5.0).

Runs strictly on disposable staged IDs owned by ``StagedActionContext`` with atomic commit/rollback,
linked-library refusal, zero SCRIPTED drivers, and quantitative read-back.
"""

import json
import re

import bpy
import numpy as np
from mathutils import Matrix

from . import (
    char_conform_ops as conform_ops,
    rig_transfer_backup as backup_mod,
    rig_transfer_drivers as drv_mod,
    rig_transfer_ops as ops_mod,
    rig_transfer_refit as refit_mod,
    rig_transfer_studio_donor as studio_mod,
)
from .action_budget import _modifier_bound, _update_stage
from .action_context import _mesh, _readback
from .cloth_refit_pipeline import _mesh_world_arrays
from .cloth_refit_weights import find_body_armature
from .program_names import name_created
from .refusal_codes import RefusalError
from .rig_transfer_spec import RIG_TRANSFER_BACKUP_PROP, RIG_TRANSFER_PROP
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


def _scrub(value, name_map):
    if isinstance(value, str):
        return name_map[value] if (name_map and value in name_map) else _STAGED_COPY_RE.sub("", value)
    if isinstance(value, dict):
        return {k: _scrub(v, name_map) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub(v, name_map) for v in value]
    if isinstance(value, tuple):
        return tuple(_scrub(v, name_map) for v in value)
    return value


def _track_mesh_keys(context, mesh_obj):
    sk = getattr(getattr(mesh_obj, "data", None), "shape_keys", None)
    if sk is not None and sk not in context.owned_ids:
        context.track_id(sk)


def _verify_bound_armature(context, target_obj, arm_ref, arm_obj):
    """Ensure ``arm_obj`` actually belongs to ``target_obj`` (never mutating an unrelated armature)."""
    bound = find_body_armature(target_obj)
    if bound is arm_obj:
        return
    for m in target_obj.modifiers:
        if m.type == "ARMATURE" and m.object is arm_obj:
            return
    # Also check matching original live object (e.g. staged copy vs modifier reference).
    originals = getattr(context, "originals", None) or {}
    arm_orig = originals.get(arm_ref)
    if arm_orig is not None and bound is arm_orig:
        return
    backup = conform_ops.parse_json_prop(target_obj.data, RIG_TRANSFER_BACKUP_PROP, {})
    live_arm = _live_name(context, arm_ref, arm_obj)
    if isinstance(backup, dict) and conform_ops.clean_name(backup.get("created_rig_name", "")) == live_arm:
        return
    raise RefusalError(
        "rig_transfer donor_armature %r is not bound to target mesh %r" % (live_arm, target_obj.name),
        code="VALIDATION",
    )


def _register_created_rig(context, rig_obj, wanted_name, alias_raw):
    if rig_obj.name in context.collection.objects:
        context.collection.objects.unlink(rig_obj)
    context.add_object(rig_obj, alias_raw)
    alias = ("$" + alias_raw) if alias_raw else None
    committed = name_created(context, rig_obj, wanted_name, alias, bpy.data.objects.get)
    return committed, alias


def _sync_committed_rig_metadata(target_obj, staged_rig_name, committed_rig, name_map):
    """Rewrite staged rig & object names inside stored transfer metadata/backup/RBF to final committed names."""
    drv_mod.retarget_rbf_armature_name(target_obj, staged_rig_name, committed_rig)
    meta = conform_ops.parse_json_prop(target_obj.data, RIG_TRANSFER_PROP, {})
    if isinstance(meta, dict) and meta:
        meta = _scrub(meta, name_map)
        meta["rig_name"] = committed_rig
        target_obj.data[RIG_TRANSFER_PROP] = json.dumps(meta, sort_keys=True)
    backup = conform_ops.parse_json_prop(target_obj.data, RIG_TRANSFER_BACKUP_PROP, {})
    if isinstance(backup, dict) and backup:
        backup = _scrub(backup, name_map)
        backup["created_rig_name"] = committed_rig
        target_obj.data[RIG_TRANSFER_BACKUP_PROP] = json.dumps(backup)


def commit_staged_rig_transfer_restore(stage, live_scene, undo_journal):
    """Reconcile live vertex groups and parent state after a staged FULL ``rig_transfer`` RESTORE."""
    entries = stage.extras.get("v250_rig_transfer_restore_vgs") or ()
    if not entries:
        return
    originals = getattr(stage, "originals", {})
    staged_objs = getattr(stage, "objects", {})
    seen_handles = set()
    for item in entries:
        handle = item.get("target_handle")
        if not handle or handle in seen_handles:
            continue
        seen_handles.add(handle)
        live_obj = originals.get(handle)
        staged_obj = staged_objs.get(handle)
        if live_obj is None or staged_obj is None or live_obj.type != "MESH":
            continue

        # Reconcile against the FINAL staged vertex-group stack (safe across multi-op programs).
        staged_meta = [(vg.name, bool(vg.lock_weight)) for vg in staged_obj.vertex_groups]
        live_meta = [(vg.name, bool(vg.lock_weight)) for vg in live_obj.vertex_groups]
        if live_meta != staged_meta:
            prev_meta = list(live_meta)

            def _rollback_vgs(obj=live_obj, meta=prev_meta):
                obj.vertex_groups.clear()
                for nm, lk in meta:
                    g = obj.vertex_groups.new(name=nm)
                    g.lock_weight = lk

            if undo_journal is not None:
                undo_journal.append(_rollback_vgs)

            staged_names = [nm for nm, _lk in staged_meta]
            live_names = [nm for nm, _lk in live_meta]
            if live_names[:len(staged_names)] == staged_names:
                # Trailing-only removal: never shifts MDeformVert indices 0..len(staged_names)-1.
                for vg in list(live_obj.vertex_groups)[len(staged_names):][::-1]:
                    live_obj.vertex_groups.remove(vg)
                for nm, lk in staged_meta:
                    vg = live_obj.vertex_groups.get(nm)
                    if vg is not None:
                        vg.lock_weight = lk
            else:
                # General case: read weights aligned to staged.vertex_groups before rebuilding live slots.
                idx_to_name = {vg.index: vg.name for vg in staged_obj.vertex_groups}
                buckets = {nm: [] for nm in staged_names}
                for v in live_obj.data.vertices:
                    vi = int(v.index)
                    for g in v.groups:
                        nm = idx_to_name.get(g.group)
                        if nm is not None and g.weight > 1e-6:
                            buckets[nm].append((vi, float(g.weight)))
                live_obj.vertex_groups.clear()
                for nm, lk in staged_meta:
                    vg = live_obj.vertex_groups.new(name=nm)
                    vg.lock_weight = lk
                    rows = buckets.get(nm)
                    if rows:
                        idx = np.array([r[0] for r in rows], dtype=np.int64)
                        vals = np.array([r[1] for r in rows], dtype=np.float32)
                        backup_mod._write_vg_batched(vg, idx, vals)

        par_spec = item.get("restore_parent")
        if isinstance(par_spec, dict):
            prev_par = (
                live_obj.parent,
                live_obj.parent_type,
                live_obj.parent_bone,
                live_obj.matrix_parent_inverse.copy(),
                live_obj.matrix_world.copy(),
            )
            new_par = backup_mod._find_object_in_scene(
                live_scene, par_spec.get("parent_name", ""), uid=par_spec.get("parent_uid", 0),
            ) if (par_spec.get("parent_name") or par_spec.get("parent_uid")) else None
            if new_par is not live_obj.parent or str(par_spec.get("parent_type", "OBJECT")) != live_obj.parent_type:
                def _rollback_parent(obj=live_obj, st=prev_par):
                    obj.parent, obj.parent_type, obj.parent_bone = st[0], st[1], st[2]
                    obj.matrix_parent_inverse = st[3]
                    obj.matrix_world = st[4]

                if undo_journal is not None:
                    undo_journal.append(_rollback_parent)
                world = live_obj.matrix_world.copy()
                live_obj.parent = new_par
                if new_par is not None:
                    live_obj.parent_type = str(par_spec.get("parent_type") or "OBJECT")
                    live_obj.parent_bone = str(par_spec.get("parent_bone") or "")
                    mpi = par_spec.get("matrix_parent_inverse")
                    if isinstance(mpi, list) and len(mpi) == 16:
                        live_obj.matrix_parent_inverse = Matrix([mpi[i:i + 4] for i in range(0, 16, 4)])
                    else:
                        live_obj.matrix_parent_inverse = new_par.matrix_world.inverted()
                else:
                    live_obj.parent_type = "OBJECT"
                    live_obj.parent_bone = ""
                live_obj.matrix_world = world


def apply_rig_transfer(context, obj, operation):
    """Staged kernel for ``rig_transfer`` (``TRANSFER``, ``REFIT_JOINTS``, ``RESTORE``, ``INSPECT``, ``BUILD_STUDIO_DONOR``)."""
    params = operation["parameters"]
    op_mode = str(params.get("operation", "TRANSFER")).upper()
    live_tgt = _live_name(context, operation["target"], obj)
    name_map = {obj.name: live_tgt}

    donor_ref = params.get("donor_mesh")
    donor_obj = None
    if donor_ref is not None:
        donor_obj = context.resolve(donor_ref)
        _mesh(context, donor_obj, readonly=True)
        name_map[donor_obj.name] = _live_name(context, donor_ref, donor_obj)

    arm_ref = params.get("donor_armature")

    if op_mode == "INSPECT":
        _mesh(context, obj, readonly=True)
        d_arm = context.resolve(arm_ref) if arm_ref is not None else (find_body_armature(donor_obj) if donor_obj is not None else None)
        res = refit_mod.inspect_rig_transfer(obj, donor_mesh=donor_obj, donor_arm=d_arm)
        return _readback(obj, operation, target_read_only=True, **_scrub(res, name_map))

    if op_mode == "BUILD_STUDIO_DONOR":
        _mesh(context, obj, readonly=True)
        tv, _e, _t = _mesh_world_arrays(obj)
        height = max(float(np.ptp(tv[:, 2])), 0.4) if len(tv) >= 4 else 1.70
        span_x = max(float(np.ptp(tv[:, 0])), 0.5) if len(tv) >= 4 else 1.0
        loc = (float(np.median(tv[:, 0])) - span_x * 1.15, float(np.median(tv[:, 1])), float(tv[:, 2].min())) if len(tv) >= 4 else (0.0, 0.0, 0.0)
        rig_wanted = (params.get("rig_name") or "").strip() or studio_mod.STUDIO_DONOR_RIG_NAME
        mesh_wanted = studio_mod.STUDIO_DONOR_MESH_NAME
        d_mesh, d_arm, sinfo = studio_mod.build_studio_donor(
            context.collection, mesh_name=mesh_wanted, rig_name=rig_wanted,
            target_height=height, location=loc, stage_context=context,
        )
        drv_mod.assert_no_scripted_drivers(d_arm, d_arm.data, d_mesh, d_mesh.data, getattr(d_mesh.data, "shape_keys", None))
        context.collection.objects.unlink(d_mesh)
        context.add_object(d_mesh, None)
        committed_m = name_created(context, d_mesh, mesh_wanted, None, bpy.data.objects.get)
        committed_r, alias = _register_created_rig(context, d_arm, rig_wanted, params.get("alias"))
        _update_stage(context)
        sinfo["mesh_name"], sinfo["rig_name"] = committed_m, committed_r
        if alias:
            sinfo["alias"] = alias
        return _readback(obj, operation, target_read_only=True, **sinfo)

    # Mutating modes: TRANSFER, REFIT_JOINTS, RESTORE
    _mesh(context, obj)
    _require_private_keys(context, obj)
    _check_not_linked(obj, "rig_transfer target")

    if op_mode == "REFIT_JOINTS":
        if arm_ref is None:
            raise RefusalError("rig_transfer REFIT_JOINTS requires parameters.donor_armature in write_set", code="VALIDATION")
        arm_obj = context.resolve(arm_ref)
        if arm_obj is None or getattr(arm_obj, "type", "") != "ARMATURE":
            raise RefusalError("rig_transfer donor_armature must reference an ARMATURE object", code="VALIDATION")
        _check_not_linked(arm_obj, "rig_transfer armature")
        context.require_private(arm_obj.data)
        _verify_bound_armature(context, obj, arm_ref, arm_obj)
        name_map[arm_obj.name] = _live_name(context, arm_ref, arm_obj)
        try:
            res = refit_mod.run_rig_transfer_refit_joints(
                obj, armature_obj=arm_obj, joint_overrides=params.get("joint_overrides"),
                symmetry_x=bool(params["symmetry_x"]), reproject_weights=bool(params["reproject_weights"]),
                smooth_iters=int(params["smooth_iters"]), view_layer=context.view_layer, stage_context=context,
            )
        except ValueError as err:
            raise RefusalError("rig_transfer REFIT_JOINTS: %s" % err, code="VALIDATION") from err
        _update_stage(context)
        writes = {}
        if not arm_ref.startswith("$"):
            writes[arm_ref] = ["object", "armature", "kind:rig_transfer"]  # i18n: internal write tag
        return _readback(obj, operation, **({"writes": writes} if writes else {}), **_scrub(res, name_map))

    if op_mode == "RESTORE":
        mode_u = str(params.get("restore_mode", "FULL")).upper()
        arm_obj = None
        if mode_u == "LAST_REFIT":
            if arm_ref is None:
                raise RefusalError("rig_transfer RESTORE LAST_REFIT requires parameters.donor_armature in write_set", code="VALIDATION")
            arm_obj = context.resolve(arm_ref)
            if arm_obj is None or getattr(arm_obj, "type", "") != "ARMATURE":
                raise RefusalError("rig_transfer donor_armature must reference an ARMATURE object", code="VALIDATION")
            _check_not_linked(arm_obj, "rig_transfer armature")
            context.require_private(arm_obj.data)
            _verify_bound_armature(context, obj, arm_ref, arm_obj)
            name_map[arm_obj.name] = _live_name(context, arm_ref, arm_obj)
        pre_backup = conform_ops.parse_json_prop(obj.data, RIG_TRANSFER_BACKUP_PROP, {}) if mode_u == "FULL" else {}
        try:
            res = refit_mod.run_rig_transfer_restore(
                obj, restore_mode=mode_u, scene=context.scene, view_layer=context.view_layer,
                armature_obj=arm_obj if mode_u == "LAST_REFIT" else None, stage_context=context,
            )
        except ValueError as err:
            raise RefusalError("rig_transfer RESTORE: %s" % err, code="VALIDATION") from err
        _track_mesh_keys(context, obj)
        if mode_u == "FULL":
            context.extras.setdefault("v250_rig_transfer_restore_vgs", []).append({
                "target_handle": operation["target"],
                "restore_parent": {
                    "parent_name": pre_backup.get("parent_name", ""),
                    "parent_uid": pre_backup.get("parent_uid", 0),
                    "parent_type": pre_backup.get("parent_type", "OBJECT"),
                    "parent_bone": pre_backup.get("parent_bone", ""),
                    "matrix_parent_inverse": pre_backup.get("matrix_parent_inverse"),
                } if isinstance(pre_backup, dict) and pre_backup else None,
            })
        _update_stage(context)
        writes = {}
        if mode_u == "LAST_REFIT" and arm_ref and not arm_ref.startswith("$"):
            writes[arm_ref] = ["object", "armature", "kind:rig_transfer"]  # i18n: internal write tag
        return _readback(obj, operation, **({"writes": writes} if writes else {}), **_scrub(res, name_map))

    # TRANSFER
    d_arm = None
    if arm_ref is not None:
        d_arm = context.resolve(arm_ref)
        if d_arm is None or getattr(d_arm, "type", "") != "ARMATURE":
            raise RefusalError("rig_transfer donor_armature must reference an ARMATURE object", code="VALIDATION")
    elif donor_obj is not None:
        d_arm = find_body_armature(donor_obj)

    garm_refs, garm_objs = list(params.get("cascade_garments") or ()), []
    for ref in garm_refs:
        go = context.resolve(ref)
        _mesh(context, go)
        _require_private_keys(context, go)
        _check_not_linked(go, "rig_transfer garment")
        name_map[go.name] = _live_name(context, ref, go)
        garm_objs.append(go)

    wanted_rig = (params.get("rig_name") or "").strip() or (live_tgt + "_Rig")
    try:
        cloned_arm, res = ops_mod.run_rig_transfer(
            obj, donor_mesh=donor_obj, donor_arm=d_arm, use_studio_donor=bool(params["use_studio_donor"]),
            scene=context.scene, view_layer=context.view_layer, collection=context.collection,
            region=params["region"], custom_pairs=params.get("landmark_pairs") or (),
            joint_overrides=params.get("joint_overrides"),
            transfer_helpers=bool(params["transfer_helpers"]),
            transfer_shape_keys=bool(params["transfer_shape_keys"]),
            include_fingers=bool(params["include_fingers"]),
            cross_section_center=bool(params["cross_section_center"]),
            symmetry_x=bool(params["symmetry_x"]),
            preserve_volume=bool(params["preserve_volume"]),
            max_influences=int(params["max_influences"]),
            smooth_iters=int(params["smooth_iters"]),
            driver_policy=str(params["driver_policy"]),
            cascade_garments=garm_objs, rig_name=wanted_rig,
            stiffness=float(params["stiffness"]), iterations=int(params["iterations"]),
            depsgraph=context.view_layer.depsgraph, identity_map=_stage_identity_map(context),
            stage_context=context,
        )
    except OverflowError as err:
        raise RefusalError("rig_transfer: %s" % err, code="LIMIT_EXCEEDED") from err
    except ValueError as err:
        raise RefusalError("rig_transfer: %s" % err, code="VALIDATION") from err

    staged_rig_name = cloned_arm.name
    committed_rig, alias = _register_created_rig(context, cloned_arm, wanted_rig, params.get("alias"))
    name_map[staged_rig_name] = committed_rig
    name_map[cloned_arm.name] = committed_rig
    _sync_committed_rig_metadata(obj, staged_rig_name, committed_rig, name_map)
    drv_mod.assert_no_scripted_drivers(
        cloned_arm, cloned_arm.data, obj, obj.data, getattr(obj.data, "shape_keys", None),
    )
    _track_mesh_keys(context, obj)
    for go in garm_objs:
        _track_mesh_keys(context, go)
    _update_stage(context)
    _modifier_bound(context, obj, prospective=True)

    writes = {}
    for ref in garm_refs:
        if not ref.startswith("$"):
            writes[ref] = ["object", "mesh", "modifiers", "vertex_groups", "kind:rig_transfer"]  # i18n: internal write tag
    clean = _scrub(res, name_map)
    clean["rig_name"] = committed_rig
    if alias:
        clean["alias"] = alias
    return _readback(obj, operation, **({"writes": writes} if writes else {}), **clean)
