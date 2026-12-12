# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged native kernels for ``anim_space_switch`` and ``anim_rig_picker_build``."""

import re

from . import animator_space_switch as sw, animator_trails_ghost as tg
from .refusal_codes import RefusalError

_STAGED_COPY_RE = re.compile(r"^__angelo_copy_[0-9a-fA-F]+_")
_MAX_RECEIPT_BUTTONS = 32


def _live_object_name(context, handle, staged_obj):
    if staged_obj is None:
        return ""
    originals = getattr(context, "originals", None)
    if isinstance(originals, dict):
        if handle and originals.get(handle) is not None:
            return originals[handle].name
        staged_uid = getattr(staged_obj, "session_uid", None)
        for h, staged in getattr(context, "objects", {}).items():
            if staged is staged_obj or (staged_uid is not None and getattr(staged, "session_uid", None) == staged_uid):
                orig = originals.get(h)
                if orig is not None:
                    return orig.name
    return _STAGED_COPY_RE.sub("", staged_obj.name)


def _find_skinned_mesh(context, arm_handle, staged_arm, live_arm_name):
    originals = getattr(context, "originals", None)
    live_arm = originals.get(arm_handle) if isinstance(originals, dict) else None
    arm_targets = {o for o in (staged_arm, live_arm) if o is not None}
    for o in getattr(getattr(context, "scene", None), "objects", ()):
        if o.type != "MESH":
            continue
        for mod in getattr(o, "modifiers", ()):
            if mod.type == "ARMATURE" and mod.object is not None:
                if mod.object in arm_targets or _STAGED_COPY_RE.sub("", mod.object.name) == live_arm_name:
                    return o
    return None


def apply_anim_space_switch(context, obj, operation):
    """Execute zero-pop space switch on a staged ARMATURE copy."""
    if obj.type != "ARMATURE" or obj.data is None:
        raise RefusalError("anim_space_switch requires an ARMATURE target", code="VALIDATION")
    params = operation["parameters"]
    target_obj = context.resolve(params["target"]) if params.get("target") else None
    try:
        res = sw.zero_pop_space_switch(
            context.scene,
            obj,
            bone_name=params["bone_name"],
            space_type=params["space_type"],
            parent_bone=params.get("parent_bone"),
            target_obj=target_obj,
            frame_start=params["frame_start"],
            frame_end=params["frame_end"],
            frame_step=params["frame_step"],
            key_location=params["key_location"],
            key_rotation=params["key_rotation"],
            mask_preset=params["mask_preset"],
            view_layer=context.view_layer,
        )
    except ValueError as exc:
        raise RefusalError(str(exc), code="VALIDATION") from exc

    created_action = res.pop("created_action", None)
    if created_action is not None:
        context.track_id(created_action)
    if obj.animation_data is not None and obj.animation_data.action is not None:
        context.owned_ids.add(obj.animation_data.action)
    res["armature"] = _live_object_name(context, operation["target"], obj)
    context.extras.setdefault("v250_space_switch_constraints", []).append({
        "kind": "space_constraint",
        "arm_handle": operation["target"],
        "bone_name": params["bone_name"],
        "space_type": params["space_type"],
        "parent_bone": params.get("parent_bone"),
        "target_handle": params.get("target"),
    })
    return {"kind": "anim_space_switch", "target": operation["target"], **res}


def commit_staged_space_switch_constraints(stage, undo_journal):
    """Apply staged space-switch constraints and ghost overlays onto live state with undo rollback."""
    entries = stage.extras.get("v250_space_switch_constraints") or ()
    if not entries:
        return
    originals = getattr(stage, "originals", {})
    aliases = getattr(stage.context, "aliases", {})
    for item in entries:
        if item.get("kind") == "ghost_overlay":
            prev_active = tg.overlay_active()
            prev_past = list(tg._OVERLAY["ghost_lines_past"])
            prev_future = list(tg._OVERLAY["ghost_lines_future"])

            def _rollback_overlay(was_active=prev_active, past=prev_past, future=prev_future):
                if was_active:
                    tg.install_ghost_overlay(past_lines=past, future_lines=future)
                else:
                    tg.clear_ghost_overlay()

            undo_journal.append(_rollback_overlay)
            tg.install_ghost_overlay(past_lines=item["past_lines"], future_lines=item["future_lines"])
            continue

        live_arm = originals.get(item["arm_handle"]) or aliases.get(item["arm_handle"])
        if live_arm is None or live_arm.type != "ARMATURE":
            continue
        pbone = live_arm.pose.bones.get(item["bone_name"])
        if pbone is None:
            continue
        prev_con = pbone.constraints.get(sw.SPACE_CONSTRAINT_TITLE)
        prev_state = (
            (prev_con.target, prev_con.subtarget, float(prev_con.influence), prev_con.inverse_matrix.copy())
            if prev_con is not None else None
        )

        def _rollback(pb=pbone, state=prev_state):
            cur = pb.constraints.get(sw.SPACE_CONSTRAINT_TITLE)
            if state is None:
                if cur is not None:
                    pb.constraints.remove(cur)
            else:
                if cur is None:
                    cur = pb.constraints.new("CHILD_OF")
                    cur.name = sw.SPACE_CONSTRAINT_TITLE
                cur.target, cur.subtarget, cur.influence, cur.inverse_matrix = state

        undo_journal.append(_rollback)
        tgt_handle = item.get("target_handle")
        live_tgt = (originals.get(tgt_handle) or aliases.get(tgt_handle)) if tgt_handle else None
        sw._configure_space_constraint(
            live_arm, pbone, item["space_type"],
            parent_bone=item.get("parent_bone"), target_obj=live_tgt,
        )


def apply_anim_rig_picker_build(context, obj, operation):
    """Build normalized 2D Rig Picker layout and optional 3D mesh ghosts on a staged ARMATURE copy."""
    if obj.type != "ARMATURE" or obj.data is None:
        raise RefusalError("anim_rig_picker_build requires an ARMATURE target", code="VALIDATION")
    params = operation["parameters"]
    live_arm_name = _live_object_name(context, operation["target"], obj)
    res = tg.build_rig_picker_data(
        obj,
        include_deform_only=params["include_deform_only"],
        mask_preset=params["mask_preset"],
    )
    all_buttons = list(res["buttons"])
    ghost_frames = [int(f) for f in (params.get("ghost_frames") or ())]
    ghost_mode = str(params.get("ghost_mode") or "WIREFRAME").upper()
    install_overlay = bool(params.get("install_overlay", False))

    ghost_count = 0
    ghost_edge_counts = {}
    ghost_mesh_name = ""
    overlay_staged = False
    if ghost_frames:
        skin = _find_skinned_mesh(context, operation["target"], obj, live_arm_name)
        if skin is not None:
            ghost_mesh_name = _live_object_name(context, None, skin)
            g_res = tg.capture_mesh_ghosts(
                context.scene, skin, frames=ghost_frames, ghost_mode=ghost_mode, view_layer=context.view_layer,
            )
            ghost_count = len(g_res["frames"])
            ghost_edge_counts = {str(k): int(v) for k, v in g_res["edge_counts"].items()}
            if install_overlay:
                context.extras.setdefault("v250_space_switch_constraints", []).append({
                    "kind": "ghost_overlay",
                    "past_lines": g_res["past_lines"],
                    "future_lines": g_res["future_lines"],
                })
                overlay_staged = True

    out = {
        "kind": "anim_rig_picker_build",
        "target": operation["target"],
        "armature": live_arm_name,
        "button_count": res["button_count"],
        "buttons": all_buttons[:_MAX_RECEIPT_BUTTONS],
        "buttons_truncated": len(all_buttons) > _MAX_RECEIPT_BUTTONS,
        "ghost_mode": ghost_mode,
        "ghost_count": ghost_count,
        "overlay_installed": overlay_staged,
    }
    if ghost_edge_counts:
        out["ghost_edge_counts"] = ghost_edge_counts
    if ghost_mesh_name:
        out["ghost_mesh"] = ghost_mesh_name
    return out
