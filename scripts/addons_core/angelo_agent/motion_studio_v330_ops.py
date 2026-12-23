# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo v3.3.0 Motion Studio scene-program execution kernels & journaled commit hooks (Blender).

Tracks IDs strictly by ``session_uid``, respects ``StagedActionContext`` isolation, refuses
linked/overridden rigs, and journals custom-property / action / NLA transfers for atomic commit.
"""

import math

import bpy

from . import motion_capability, motion_combo as poses, motion_combo_nla as combo_nla
from . import motion_combo_spec as spec, motion_ggml, motion_install, motion_job_safety as safety
from . import motion_models, motion_preview_rig, motion_prompt_timeline as pt, motion_runtime
from .motion_combo_timeline import TIMELINE_PROPERTY
from .refusal_codes import RefusalError


def _scene_fps(scene):
    return float(scene.render.fps) / max(float(scene.render.fps_base), 1e-6)


def _require_writable_armature(obj, op_name):
    if obj is None or getattr(obj, "type", "") != "ARMATURE":
        raise RefusalError("%s requires an ARMATURE target." % op_name, code="VALIDATION")
    if (obj.library is not None or obj.override_library is not None
            or obj.data is None or obj.data.library is not None or obj.data.override_library is not None):
        raise RefusalError("%s cannot modify a linked or overridden rig '%s'." % (op_name, obj.name),
                           code="UNSUPPORTED")


def _resolve_staged_ref(context, handle):
    """Resolve an object reference strictly through ``StagedActionContext.resolve`` (no live bypass)."""
    if not handle or not isinstance(handle, str):
        return None
    if hasattr(context, "resolve"):
        return context.resolve(handle)
    objects = getattr(context, "objects", None)
    if isinstance(objects, dict) and handle in objects:
        return objects[handle]
    aliases = getattr(context, "aliases", None)
    if isinstance(aliases, dict) and handle in aliases:
        return aliases[handle]
    return None


def _handle_for_staged(context, staged_obj):
    if staged_obj is None:
        return None
    uid = int(staged_obj.session_uid)
    for h, obj in (getattr(context, "objects", None) or {}).items():
        if obj is not None and int(obj.session_uid) == uid:
            return h
    for alias, obj in (getattr(context, "aliases", None) or {}).items():
        if obj is not None and int(obj.session_uid) == uid:
            return alias
    return staged_obj.name


def _is_staged_ctx(context):
    return hasattr(context, "track_id") and hasattr(context, "add_object") and hasattr(context, "collection")


def execute_read_only_motion_op(ro_ctx, kind, op):
    """Execute read-only Motion Studio operations directly without staging, approval, or Undo."""
    params = op.get("parameters") or {}
    if kind == "motion_backend_inspect":
        return run_backend_inspect(params)
    if kind == "motion_prompt_timeline" and str(params.get("operation", "")).upper() == "PLAN_INCREMENTAL":
        tgt = ro_ctx.assert_staged(ro_ctx.resolve(op.get("target")))
        return run_prompt_plan_readonly(tgt, params)
    return None


def apply_motion_studio_v330_scene_op(context, operation):
    kind = operation["kind"]
    params = operation.get("parameters") or {}
    if kind == "motion_backend_inspect":
        return run_backend_inspect(params)
    if kind == "motion_preview_mannequin":
        return _run_preview_mannequin(context, None, params)
    return None


def apply_motion_studio_v330_object_op(context, obj, operation):
    kind = operation["kind"]
    params = operation.get("parameters") or {}
    if kind == "motion_prompt_timeline":
        return _run_prompt_timeline(context, obj, params)
    if kind == "motion_preview_mannequin":
        return _run_preview_mannequin(context, obj, params)
    if kind == "motion_backend_inspect":
        return run_backend_inspect(params)
    return None


def run_backend_inspect(params):
    """Strictly read-only motion backend inspection (never creates directories or mutates disk)."""
    base = motion_install.root()
    facts = motion_capability.recent(str(base)) if base is not None else None
    if facts is None:
        facts = motion_capability.probe(str(base) if base is not None else None, create=False)
    sizes = {p: motion_models.pack_size(p) / 1e9 for p in motion_models.PACKS}
    sizes["kimodo_ggml"] = motion_ggml.GGML_PACK_GB
    requested = str((params or {}).get("engine", "AUTO")).upper()
    engines = ("kimodo", "kimodo_ggml", "motionbricks") if requested == "AUTO" else (requested.lower(),)
    ggml_dir = str(motion_ggml.ggml_root(base)) if base is not None else ""
    ggml_bundle = motion_ggml.inspect_ggml_bundle(ggml_dir, verify_hashes=False) if ggml_dir else None
    report = {}
    for eng in engines:
        is_inst = (
            motion_ggml.ggml_installed(base) if eng == "kimodo_ggml"
            else (base is not None and motion_install.installed(base, eng) and motion_runtime.installed(base, eng))
        )
        v = motion_capability.assess(eng, facts, sizes, already_installed=is_inst) if facts is not None else None
        hw_v = motion_capability.assess(eng, facts, sizes, already_installed=True) if facts is not None else None
        entry = {
            "capable": bool(v and v.ok),
            "hardware_capable": bool(hw_v and hw_v.ok),
            "installed": bool(is_inst),
            "launch_ready": bool(is_inst and v and v.ok),
            "backend": (v.encoder_on or "cpu") if v else "",
            "gpu": v.gpu if v else "",
            "missing": list(v.codes()) if v else ["no_folder"],
            "download_gb": round(sizes.get(eng, 0.0) + motion_capability.RUNTIME_GB.get(eng, 0.0), 2),
        }
        if eng == "kimodo_ggml":
            entry["ggml_dir"] = ggml_dir
            entry["bundle_errors"] = list(ggml_bundle.errors) if ggml_bundle is not None else ["no_folder"]
            entry["supports_constraints"] = bool(ggml_bundle and ggml_bundle.supports_constraints)
            entry["supports_multi_prompt"] = bool(ggml_bundle and ggml_bundle.supports_multi_prompt)
        report[eng] = entry
    chosen, _ = motion_capability.choose_motion_engine(base, facts, sizes) if facts is not None else ("kimodo", None)
    return {"ok": True, "recommended_engine": chosen, "ggml_dir": ggml_dir, "engines": report}


def run_prompt_plan_readonly(rig, params):
    """Read-only incremental cache plan on ``rig`` (no scene mutation, no Undo step)."""
    if rig is None or getattr(rig, "type", "") != "ARMATURE":
        raise RefusalError("motion_prompt_timeline requires an ARMATURE target.", code="VALIDATION")
    saved = combo_nla.load_or_init_timeline_from_rig(rig)
    items = list(saved.get("items") or [])
    g_seed = int(params["global_seed"]) if params.get("global_seed") is not None else int(saved.get("global_seed", 0))
    existing = {a.name for a in bpy.data.actions}
    plan = pt.plan_incremental_generation(items, global_seed=g_seed, existing_actions=existing)
    return {
        "ok": True,
        "operation": "PLAN_INCREMENTAL",
        "global_seed": g_seed,
        "to_generate": plan["to_generate"],
        "reused": plan["reused"],
        "skipped": plan["skipped"],
        "gap_count": len(plan["boundary_gaps"]),
    }


def _find_mannequin_in_context(context, scene):
    pool = []
    for d in (getattr(context, "objects", None), getattr(context, "aliases", None)):
        if isinstance(d, dict):
            pool.extend(o for o in d.values() if o is not None)
    found = motion_preview_rig.find_preview_mannequin(scene, candidates=pool) if pool else None
    return found if found is not None else motion_preview_rig.find_preview_mannequin(scene)


def _run_preview_mannequin(context, obj, params):
    scene = getattr(context, "scene", None) or bpy.context.scene
    op = str(params.get("operation", "CREATE")).upper()
    if op == "CREATE":
        reuse = bool(params.get("reuse_existing", True))
        alias = params.get("alias")
        if _is_staged_ctx(context):
            existing = _find_mannequin_in_context(context, scene) if reuse else None
            if existing is not None and existing in getattr(context, "owned_ids", ()):
                if alias:
                    key = alias if alias.startswith("$") else ("$" + alias)
                    if key not in context.aliases:
                        context.aliases[key] = existing
                return {"ok": True, "created": False, "object": existing.name, "bones": len(existing.data.bones)}
            arm = motion_preview_rig.build_mannequin_in_collection(
                context.collection, name=str(params.get("name") or motion_preview_rig.DEFAULT_NAME),
                stage_context=context, alias=alias,
            )
            return {"ok": True, "created": True, "object": arm.name, "bones": len(arm.data.bones)}
        arm, created = motion_preview_rig.find_or_create_mannequin(
            scene, name=str(params.get("name") or motion_preview_rig.DEFAULT_NAME), reuse=reuse, select=True)
        return {"ok": True, "created": created, "object": arm.name, "bones": len(arm.data.bones)}

    if op == "APPLY_TO_RIG":
        src_ref = params.get("source_object")
        preview = _resolve_staged_ref(context, src_ref) if src_ref else (
            obj if motion_preview_rig.is_preview_mannequin(obj) else _find_mannequin_in_context(context, scene))
        target = _resolve_staged_ref(context, params.get("target_object"))
        if target is None and obj is not None and not motion_preview_rig.is_preview_mannequin(obj):
            target = obj
        if preview is None:
            raise RefusalError("No SOMA Preview Mannequin found in staged context or scene.", code="VALIDATION")
        _require_writable_armature(target, "motion_preview_mannequin")
        try:
            res = motion_preview_rig.apply_preview_action_to_rig(
                preview, target, scene,
                root_motion=str(params.get("root_motion", "KEEP")),
                plant_feet=bool(params.get("plant_feet", True)),
            )
        except ValueError as err:
            raise RefusalError(str(err), code="VALIDATION") from None
        if _is_staged_ctx(context):
            new_act = target.animation_data.action if target.animation_data else None
            if new_act is not None:
                context.track_id(new_act)
            t_handle = params.get("target_object") or _handle_for_staged(context, target)
            if t_handle and hasattr(context, "extras"):
                context.extras.setdefault("v330_motion_apply_action", []).append({
                    "target": t_handle,
                    "action_uid": int(res["action_uid"]),
                    "slot_handle": int(res["action_slot_handle"]),
                })
                if obj is not None and int(obj.session_uid) != int(target.session_uid):
                    res["target_read_only"] = True
                res["writes"] = {t_handle: ["object"]}
        return res
    raise RefusalError("Unknown motion_preview_mannequin operation %r" % op, code="VALIDATION")


def _record_timeline_commit(context, rig, items, transitions, global_seed, *, fake_action_uids=()):
    if hasattr(context, "extras"):
        handle = _handle_for_staged(context, rig)
        if handle:
            prev = (context.extras.get("v330_motion_timelines") or {}).get(handle) or {}
            uids = list(prev.get("fake_action_uids") or ())
            for uid in fake_action_uids:
                if int(uid) not in uids:
                    uids.append(int(uid))
            context.extras.setdefault("v330_motion_timelines", {})[handle] = {
                "raw": str(rig.get(TIMELINE_PROPERTY) or ""),
                "items": items,
                "transitions": transitions,
                "global_seed": int(global_seed),
                "fake_action_uids": uids,
            }


def _apply_timeline_state(context, rig, items, transitions, global_seed, *, fake_action_uids=()):
    """Persist timeline JSON on ``rig``; defer live NLA/fake-user writes to journaled commit when staged."""
    poses.save_timeline_on_rig(rig, {"items": items, "transitions": transitions, "global_seed": global_seed})
    if _is_staged_ctx(context):
        _record_timeline_commit(context, rig, items, transitions, global_seed, fake_action_uids=fake_action_uids)
        return spec.build_nla_sync_plan(items)
    return poses.sync_nla_clips(rig, items)


def _run_prompt_timeline(context, rig, params):
    _require_writable_armature(rig, "motion_prompt_timeline")
    scene = getattr(context, "scene", None) or bpy.context.scene
    fps = _scene_fps(scene)
    op = str(params.get("operation", "")).upper()
    saved = combo_nla.load_or_init_timeline_from_rig(rig)
    items = list(saved.get("items") or [])
    transitions = dict(saved.get("transitions") or {})
    g_seed = int(params["global_seed"]) if params.get("global_seed") is not None else int(saved.get("global_seed", 0))

    try:
        if op == "PLAN_INCREMENTAL":
            return run_prompt_plan_readonly(rig, params)
        if op == "ADD":
            cap = poses.capture(rig, picture=False).channels if (params.get("capture_start_pose") or params.get("capture_end_pose")) else None
            updated, idx = pt.add_prompt_slot(
                items, params.get("text", ""), params.get("seconds", 3.0),
                target_frame=params.get("target_frame"), fps=fps, seed=int(params.get("seed", 0)),
                use_global_seed=True if params.get("use_global_seed") is None else bool(params["use_global_seed"]),
                include_in_generation=True if params.get("include_in_generation") is None else bool(params["include_in_generation"]),
                chain_from_previous=True if params.get("chain_from_previous") is None else bool(params["chain_from_previous"]),
                blend_to_next=True if params.get("blend_to_next") is None else bool(params["blend_to_next"]),
                root_motion=str(params.get("root_motion") or "KEEP"),
                start_pose={k: v[1] for k, v in cap.items()} if (params.get("capture_start_pose") and cap) else None,
                end_pose={k: v[1] for k, v in cap.items()} if (params.get("capture_end_pose") and cap) else None,
            )
            pruned = spec.prune_stale_transitions(updated, transitions)
            _apply_timeline_state(context, rig, updated, pruned, g_seed)
            return {"ok": True, "operation": op, "index": idx, "item": updated[idx], "count": len(updated)}
        if op == "EDIT":
            idx = int(params["item_index"])
            cap = poses.capture(rig, picture=False).channels if (params.get("capture_start_pose") or params.get("capture_end_pose")) else None
            updated, pruned = pt.edit_prompt_slot(
                items, idx,
                text=params.get("text"), seconds=params.get("seconds"), fps=fps, seed=params.get("seed"),
                use_global_seed=params.get("use_global_seed"),
                include_in_generation=params.get("include_in_generation"),
                chain_from_previous=params.get("chain_from_previous"),
                blend_to_next=params.get("blend_to_next"),
                root_motion=params.get("root_motion"),
                start_pose={k: v[1] for k, v in cap.items()} if (params.get("capture_start_pose") and cap) else None,
                end_pose={k: v[1] for k, v in cap.items()} if (params.get("capture_end_pose") and cap) else None,
                clear_start_pose=bool(params.get("clear_start_pose", False)),
                clear_end_pose=bool(params.get("clear_end_pose", False)),
                transitions=transitions,
            )
            _apply_timeline_state(context, rig, updated, pruned, g_seed)
            return {"ok": True, "operation": op, "index": idx, "item": updated[idx], "count": len(updated)}
        if op == "RESIZE":
            idx = int(params["item_index"])
            updated, pruned = pt.resize_prompt_slot(items, idx, params["seconds"], fps=fps, transitions=transitions)
            _apply_timeline_state(context, rig, updated, pruned, g_seed)
            return {"ok": True, "operation": op, "index": idx, "item": updated[idx]}
        if op == "REORDER":
            src, dst = int(params["item_index"]), int(params["dst_index"])
            updated, pruned = pt.reorder_prompt_slot(items, src, dst, transitions=transitions)
            _apply_timeline_state(context, rig, updated, pruned, g_seed)
            return {"ok": True, "operation": op, "src_index": src, "dst_index": dst, "count": len(updated)}
        if op == "REMOVE":
            idx = int(params["item_index"])
            updated, pruned = spec.delete_timeline_item(items, idx, transitions=transitions)
            _apply_timeline_state(context, rig, updated, pruned, g_seed)
            return {"ok": True, "operation": op, "removed_index": idx, "count": len(updated)}
        if op == "MARK_GENERATED":
            idx = int(params["item_index"])
            act_name = str(params["action_name"]).strip()
            act = bpy.data.actions.get(act_name)
            if act is None:
                raise RefusalError("Action %r was not found in bpy.data.actions." % act_name, code="VALIDATION")
            if not _is_staged_ctx(context):
                safety.set_fake(act, True)
            fr = act.frame_range
            src_s = int(math.floor(fr[0]))
            src_e = max(src_s + 1, int(math.ceil(fr[1])))
            slot_h = int(act.slots[0].handle) if getattr(act, "slots", None) and len(act.slots) else 0
            updated = pt.mark_prompt_generated(
                items, idx, act.name, global_seed=g_seed,
                source_frame_start=src_s, source_frame_end=src_e, action_slot_handle=slot_h,
            )
            pruned = spec.prune_stale_transitions(updated, transitions)
            synced = _apply_timeline_state(context, rig, updated, pruned, g_seed, fake_action_uids=(int(act.session_uid),))
            return {"ok": True, "operation": op, "index": idx, "item": updated[idx], "synced_strips": len(synced)}
        if op == "SYNC_NLA":
            plan = spec.build_nla_sync_plan(items)
            missing = [e["action_name"] for e in plan if bpy.data.actions.get(e["action_name"]) is None]
            synced = _apply_timeline_state(context, rig, items, transitions, g_seed)
            return {"ok": True, "operation": op, "strips": len(synced), "planned": len(plan), "missing_actions": missing}
    except ValueError as err:
        raise RefusalError(str(err), code="VALIDATION") from None
    raise RefusalError("Unknown motion_prompt_timeline operation %r" % op, code="VALIDATION")


def commit_v330_motion_effects(stage, live_scene, resolve_live, field_journal, undo_journal, keep_roots):
    """Journaled live transfer of staged ``motion_prompt_timeline`` custom props/NLA and ``motion_preview_mannequin`` actions."""
    from . import anim_nla
    ex = getattr(stage, "extras", None) or {}
    for handle, entry in (ex.get("v330_motion_timelines") or {}).items():
        live_obj = resolve_live(stage, live_scene, handle)
        if live_obj is None:
            continue
        had = TIMELINE_PROPERTY in live_obj
        prev_val = live_obj.get(TIMELINE_PROPERTY)
        had_ad = live_obj.animation_data is not None
        prev_nla = anim_nla.snapshot(live_obj.animation_data) if had_ad else None
        for uid in entry.get("fake_action_uids") or ():
            act = next((a for a in bpy.data.actions if int(a.session_uid) == int(uid)), None)
            if act is not None:
                prev_f = bool(act.use_fake_user)
                safety.set_fake(act, True)
                undo_journal.append(lambda a=act, f=prev_f: safety.set_fake(a, f))
        live_obj[TIMELINE_PROPERTY] = entry["raw"]
        poses.sync_nla_clips(live_obj, entry.get("items") or ())
        def _rb_timeline(o=live_obj, h=had, p=prev_val, had_anim=had_ad, nla_snap=prev_nla):
            if h:
                o[TIMELINE_PROPERTY] = p
            elif TIMELINE_PROPERTY in o:
                del o[TIMELINE_PROPERTY]
            if not had_anim:
                if o.animation_data is not None:
                    o.animation_data_clear()
            elif nla_snap is not None and o.animation_data is not None:
                anim_nla.restore(o.animation_data, nla_snap)
        undo_journal.append(_rb_timeline)
    for item in ex.get("v330_motion_apply_action") or ():
        live_obj = resolve_live(stage, live_scene, item.get("target"))
        act = next((a for a in bpy.data.actions if int(a.session_uid) == int(item.get("action_uid", 0))), None)
        if live_obj is None or act is None:
            continue
        ad = live_obj.animation_data_create()
        prev_act = ad.action
        prev_slot = ad.action_slot
        prev_fake = bool(prev_act.use_fake_user) if prev_act is not None else False
        if prev_act is not None:
            safety.set_fake(prev_act, True)
        field_journal.append((ad, "action_slot", prev_slot))
        field_journal.append((ad, "action", prev_act))
        if prev_act is not None:
            undo_journal.append(lambda a=prev_act, f=prev_fake: safety.set_fake(a, f))
        ad.action = act
        slot_h = int(item.get("slot_handle", 0))
        if slot_h and hasattr(ad, "action_slot_handle"):
            try:
                ad.action_slot_handle = slot_h
            except (AttributeError, RuntimeError, TypeError, ValueError):
                pass
        if keep_roots is not None and act not in keep_roots:
            keep_roots.append(act)
