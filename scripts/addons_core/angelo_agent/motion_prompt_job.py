# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Incremental per-strip generation coordinator for Pose Connector's Prompt Timeline.

Runs pending/dirty prompt strips sequentially through Angelo's shared MOTION job queue:
- Exempts ``PoseConnectorClips`` NLA track so existing cached clips/prompts never block generation.
- Chains each strip's start pose from the preceding strip's real generated/cached end pose.
- On completion, protects each strip Action with ``motion_job_safety.set_fake``, updates the
  content-addressed cache via ``motion_prompt_timeline.mark_prompt_generated``, syncs NLA strips,
  and automatically advances to the next pending strip in dependency order.

Tracks IDs strictly by ``session_uid``.
"""

import math

import bpy

from . import motion_combo as poses, motion_combo_nla as combo_nla, motion_combo_spec as spec
from . import motion_job_safety as safety, motion_prompt_timeline as pt
from .job_motion import MotionRunner


def _capture_action_pose_channels(scene, rig, action, frame, *, slot_handle=0):
    """Sample a rig's pose channels at ``frame`` of ``action`` inside an isolated work scene."""
    from . import motion_workspace
    if rig is None or action is None:
        return None
    work = motion_workspace.Workspace(scene)
    try:
        with work.override():
            reader = work.copy_reader_rig(rig)
            ad = reader.animation_data_create()
            ad.use_nla = False
            ad.action = action
            if slot_handle and hasattr(ad, "action_slot_handle"):
                try:
                    ad.action_slot_handle = int(slot_handle)
                except (AttributeError, RuntimeError, TypeError, ValueError):
                    pass
            work.scene.frame_set(int(frame))
            work.scene.view_layers[0].update()
            snap = poses.capture(reader, picture=False)
            return {k: v[1] for k, v in snap.channels.items()}
    except Exception:
        return None
    finally:
        work.close()


def _channels_to_snapshot(rig, channels):
    """Build a ``motion_combo.Snapshot`` on ``rig`` from stored normalized pose channels."""
    if rig is None or not channels:
        return None
    try:
        base = poses.capture(rig, picture=False)
        merged = {}
        for path, (owner, vals) in base.channels.items():
            if path in channels and len(channels[path]) == len(vals):
                merged[path] = (owner, tuple(channels[path]))
            else:
                merged[path] = (owner, vals)
        from dataclasses import replace
        return replace(base, channels=merged)
    except Exception:
        return None


def _resolve_strip_snapshots(scene, rig, items, idx):
    """Build ``(start_snapshot, end_snapshot)`` for prompt strip ``idx`` (captured or auto-chained)."""
    slot = items[idx]
    start_channels = None
    if slot.get("start_pose_source") == "CAPTURED" and slot.get("start_pose"):
        start_channels = slot["start_pose"]
    elif idx > 0:
        prev = items[idx - 1]
        chained = pt.chain_pose_handoff(prev, slot)
        if chained:
            start_channels = chained
        elif slot.get("chain_from_previous", True) and slot.get("start_pose_source") != "CAPTURED":
            prev_act_name = prev.get("cached_action") or prev.get("action_name")
            prev_act = bpy.data.actions.get(prev_act_name) if prev_act_name else None
            if prev_act is not None:
                end_f = int(prev.get("source_frame_end") or round(prev_act.frame_range[1]))
                start_channels = _capture_action_pose_channels(
                    scene, rig, prev_act, end_f, slot_handle=int(prev.get("cached_action_slot") or 0))
    end_channels = slot.get("end_pose") if slot.get("end_pose_source") == "CAPTURED" and slot.get("end_pose") else None
    return _channels_to_snapshot(rig, start_channels), _channels_to_snapshot(rig, end_channels)


class PromptStripRunner(MotionRunner):
    """Generates one prompt timeline strip, publishes it to cache + NLA, and chains the next pending strip."""

    UNDO_STEP = "Prompt Timeline Strip"
    allow_nla_tracks = (spec.NLA_TRACK_NAME,)

    def __init__(self, *args, strip_id="", global_seed=0, remaining_ids=(), preferred_engine=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.strip_id = str(strip_id)
        self.global_seed = int(global_seed)
        self.remaining_ids = tuple(remaining_ids)
        if preferred_engine in ("kimodo", "kimodo_ggml"):
            self.preferred_engine = preferred_engine

    def admit(self):
        super().admit()
        saved = combo_nla.load_or_init_timeline_from_rig(self.target)
        items = list(saved.get("items") or [])
        slot = next((it for it in items if it.get("kind") == "prompt" and it.get("id") == self.strip_id), None)
        if slot is not None:
            self.start_frame = int(slot["start"])

    def _hand_over(self, ready):
        action = ready["action"]
        slot_obj = ready["slot"]
        slot_handle = int(getattr(slot_obj, "handle", 0)) if slot_obj is not None else 0
        # Protect both the rig's previous active action and the new cached strip action.
        ad = self.target.animation_data_create()
        prev_act = ad.action
        if prev_act is not None:
            safety.set_fake(prev_act, True)
        safety.set_fake(action, True)
        try:
            if slot_obj is not None:
                slot_obj.name_display = self.target.name
        except (AttributeError, TypeError, RuntimeError):
            pass

        fr = action.frame_range
        src_s = int(math.floor(fr[0]))
        src_e = max(src_s + 1, int(math.ceil(fr[1])))
        end_channels = _capture_action_pose_channels(self.scene, self.target, action, src_e, slot_handle=slot_handle)
        saved = combo_nla.load_or_init_timeline_from_rig(self.target)
        items = list(saved.get("items") or [])
        transitions = dict(saved.get("transitions") or {})
        idx = next((i for i, it in enumerate(items) if it.get("kind") == "prompt" and it.get("id") == self.strip_id), None)
        if idx is None:
            raise ValueError("Prompt strip %r was removed before generation finished" % self.strip_id)
        updated = pt.mark_prompt_generated(
            items, idx, action.name, global_seed=self.global_seed, end_pose=end_channels,
            source_frame_start=src_s, source_frame_end=src_e, action_slot_handle=slot_handle,
        )
        pruned = spec.prune_stale_transitions(updated, transitions)
        # Clear conflicting active action so the synchronized PoseConnectorClips NLA track plays the full sequence.
        ad.action = None
        poses.sync_nla_clips(self.target, updated)
        poses.save_timeline_on_rig(self.target, {"items": updated, "transitions": pruned, "global_seed": self.global_seed})
        _sync_open_combo_card(self.target, updated, pruned, self.global_seed)

        receipt = self.apply_slices.result
        receipt["strip_id"] = self.strip_id
        receipt["action_uid"] = int(action.session_uid)
        receipt["action_slot_handle"] = slot_handle
        receipt["remaining_strips"] = len(self.remaining_ids)
        if self.remaining_ids:
            _schedule_next_strip(self.window, self.target, self.global_seed, self.preferred_engine)


def _sync_open_combo_card(rig, items, transitions, global_seed, note=""):
    from .motion_combo_ops import _active_combo_card, refresh_ghost_overlay
    card = _active_combo_card()
    if card is None:
        return
    c_rig = card.rig_object()
    if c_rig is None or int(c_rig.session_uid) != int(rig.session_uid):
        return
    card.timeline_items = list(items)
    card.transitions = dict(transitions)
    card.prompt_global_seed = int(global_seed)
    if note:
        card.status_note = note
    card._version += 1
    refresh_ghost_overlay(card)


def _schedule_next_strip(window, rig, global_seed, preferred_engine):
    rig_uid = int(rig.session_uid)

    def _kick():
        from . import ui
        live_rig = next((o for o in bpy.data.objects if int(o.session_uid) == rig_uid), None)
        if live_rig is None:
            return None
        try:
            submit_prompt_sequence(ui.get_controller(), window, live_rig, global_seed=global_seed,
                                   preferred_engine=preferred_engine)
        except Exception:   # noqa: BLE001
            pass
        return None

    bpy.app.timers.register(_kick, first_interval=0.1)


def submit_prompt_sequence(controller, window, rig, *, global_seed=0, card=None, preferred_engine=None, submit=True):
    """Plan incremental prompt strips and submit the next pending strip via ``PromptStripRunner``."""
    from . import job_host, job_ui
    from .scene_queries import object_handle
    scene = window.scene if window is not None else bpy.context.scene
    saved = combo_nla.load_or_init_timeline_from_rig(rig)
    items = list(saved.get("items") or [])
    transitions = dict(saved.get("transitions") or {})
    existing_actions = {a.name for a in bpy.data.actions}
    plan = pt.plan_incremental_generation(items, global_seed=int(global_seed), existing_actions=existing_actions)
    pending = plan["to_generate"]
    reused = plan["reused"]
    if not pending or not submit:
        return {"ok": True, "queued": 0, "pending": len(pending), "reused": len(reused), "plan": plan}

    first = pending[0]
    idx = int(first["index"])
    slot = plan["items"][idx]
    args = {
        "kind": "MOTION",
        "target": object_handle(rig),
        "segments": [{"text": first["text"], "seconds": float(first["seconds"]), "seed": int(first["seed"])}],
        "root_motion": slot.get("root_motion", "KEEP"),
        "seed": int(first["seed"]),
    }
    # Admit BEFORE mutating timeline or NLA so refusals change nothing.
    request, base_runner = job_host._admit(controller, window, args, person=True)
    runner = PromptStripRunner(
        base_runner.window, base_runner.request, base_runner.target, base_runner.base,
        strip_id=first["id"], global_seed=int(global_seed),
        remaining_ids=[entry["id"] for entry in pending[1:]],
        preferred_engine=preferred_engine,
    )
    runner.admit()
    start_snap, end_snap = _resolve_strip_snapshots(scene, rig, plan["items"], idx)
    runner.start_snapshot = start_snap
    runner.end_snapshot = end_snap

    updated_items = list(plan["items"])
    updated_items[idx]["status"] = "RUNNING"
    pruned = spec.prune_stale_transitions(updated_items, transitions)
    poses.save_timeline_on_rig(rig, {"items": updated_items, "transitions": pruned, "global_seed": int(global_seed)})
    if card is not None:
        _sync_open_combo_card(rig, updated_items, pruned, int(global_seed))

    record = job_ui.manager().submit(controller.state["id"], "", request, runner)
    job_ui.redraw()
    return {
        "ok": True,
        "job": record["id"],
        "strip_id": first["id"],
        "queued": 1,
        "pending": len(pending),
        "reused": len(reused),
        "plan": plan,
    }
