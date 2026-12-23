# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""v3.3.0 Motion from Words card extras: local GGML readiness, non-modal viewport pose capture,
reproducible Seed, continuous duration display, zero-rig SOMA auditioning, and safe A/B comparison.

Split from ``motion_card.py`` / ``motion_card_actions.py`` to stay well under the 500-line rule.
Tracks IDs strictly by ``session_uid``.
"""

import random
import time

import bpy

from . import card_kit as kit, card_scene, motion_text as T
from .job_motion_spec import MAX_SECONDS, MAX_SEED, MIN_SECONDS
from .ui_text import iface_

STEP_DELTA_S = 0.5


def resolve_card_readiness(card, base, facts, sizes):
    """Evaluate CUDA vs local GGML readiness cleanly (resetting pack/engine on every check)."""
    from . import motion_capability, motion_ggml, motion_install, motion_runtime
    if getattr(card, "T", None) is not T and card.engine != "kimodo":
        # Non-Kimodo sibling card (e.g. In-between / MotionBricks) keeps its own pack & engine.
        verdict = motion_capability.assess(card.engine, facts, sizes) if facts else None
        ready = base is not None and motion_install.installed(base, card.pack) and motion_runtime.installed(base, card.engine)
        return verdict, ready, None

    card.engine = card.pack = "kimodo"
    sizes_all = dict(sizes or {})
    sizes_all["kimodo_ggml"] = motion_ggml.GGML_PACK_GB
    if facts is None:
        card.ggml_capable = False
        return None, False, "unavailable"

    ggml_ready = base is not None and motion_ggml.ggml_installed(base)
    ggml_v = motion_capability.assess("kimodo_ggml", facts, sizes_all, already_installed=ggml_ready)
    card.ggml_capable = ggml_v.ok
    chosen, verdict = motion_capability.choose_motion_engine(base, facts, sizes_all)
    card.engine = card.pack = chosen
    if chosen == "kimodo_ggml":
        if ggml_ready and verdict.ok:
            return verdict, True, "compose"
        if ggml_v.ok:
            return ggml_v, False, "setup_local"
        return verdict, False, "unavailable"
    cuda_ready = base is not None and motion_install.installed(base, "kimodo") and motion_runtime.installed(base, "kimodo")
    if verdict.ok:
        return verdict, cuda_ready, ("compose" if cuda_ready else "setup")
    if ggml_v.ok:
        card.engine = card.pack = "kimodo_ggml"
        return ggml_v, ggml_ready, ("compose" if ggml_ready else "setup_local")
    return verdict, False, "unavailable"


def format_seconds(value):
    val = round(float(value), 2)
    return "%d" % int(val) if abs(val - round(val)) < 1e-4 else ("%g" % val)


def draw_step_duration(b, index, seconds, choices):
    """Draw explicit current duration readout with continuous -0.5/+0.5 steppers beside quick chips."""
    cur_str = format_seconds(seconds)
    can_dec = float(seconds) - STEP_DELTA_S >= MIN_SECONDS - 1e-6
    can_inc = float(seconds) + STEP_DELTA_S <= MAX_SECONDS + 1e-6
    b.buttons([
        ("step_sec_dec", str(index), iface_(T.STEP_DEC), "secondary", can_dec),
        ("noop_sec", None, iface_(T.SECONDS, count=cur_str), "ghost", False),
        ("step_sec_inc", str(index), iface_(T.STEP_INC), "secondary", can_inc),
    ], align="left", size=12, height=25)
    b.gap(3)
    b.segmented("seconds:%d" % index, [(str(s), iface_(T.SECONDS, count=s)) for s in choices], cur_str)


def draw_character_picker(b, card, rig):
    """Show the active character with a [Hero | Preview Mannequin] toggle for fast zero-rig auditioning."""
    from . import motion_preview_rig
    is_mannequin = motion_preview_rig.is_preview_mannequin(rig)
    real_ref = getattr(card, "_real_rig", None)
    real_obj = real_ref.get() if real_ref is not None else None
    if is_mannequin and real_obj is not None:
        b.segmented("rig_mode", [("real", real_obj.name), ("preview", iface_(T.MANNEQUIN_SHORT))], "preview")
    elif not is_mannequin and rig is not None:
        b.segmented("rig_mode", [("real", rig.name), ("preview", iface_(T.MANNEQUIN_SHORT))], "real")
    else:
        b.paragraph(rig.name if rig is not None else "", 13, kit.TEXT)


def draw_compose_options(b, card, rig):
    """Draw compact Options block: local engine badge, Seed controls, and non-modal Start/End Pose button."""
    if getattr(card, "engine", "") == "kimodo_ggml":
        backend = (card.verdict.encoder_on if card.verdict and card.verdict.encoder_on else "cpu").upper()
        b.paragraph(iface_(T.LOCAL_ACTIVE_BADGE, backend=backend), 11.5, kit.MUTED)
        b.gap(6)

    has_start = getattr(card, "start_pose_snap", None) is not None
    has_end = getattr(card, "end_pose_snap", None) is not None
    pose_row = [("enter_posing", None, iface_(T.POSE_ENDPOINTS_BTN), "secondary", rig is not None)]
    if has_start:
        pose_row.append(("clear_start_pose", None, iface_(T.CLEAR_START_POSE), "ghost", True))
    if has_end:
        pose_row.append(("clear_end_pose", None, iface_(T.CLEAR_END_POSE), "ghost", True))
    b.buttons(pose_row, align="left", size=12, height=26)
    if has_start or has_end:
        parts = []
        if has_start:
            parts.append(iface_(T.START_CAPTURED))
        if has_end:
            parts.append(iface_(T.END_CAPTURED))
        b.paragraph(" · ".join(parts), 11.5, kit.MUTED)
    b.gap(8)

    b.paragraph(iface_(T.SEED_LABEL, seed=int(card.seed)), 12.5, x=b.pad + 2 * b.s)
    b.gap(4)
    b.buttons([
        ("seed_dec", None, "-1", "secondary", int(card.seed) > 0),   # i18n: numeric step
        ("seed_inc", None, "+1", "secondary", int(card.seed) < MAX_SEED),   # i18n: numeric step
        ("seed_rand", None, iface_(T.SEED_RANDOM), "secondary", True),
    ], align="left", size=12, height=26)
    b.gap(10)


def draw_posing_corner(b, card):
    """Draw the non-modal docked viewport posing panel so the artist can orbit and pose bones freely."""
    rig = card.rig_object()
    name = rig.name if rig is not None else ""
    card._heading(b, "motion", iface_(T.POSING_TITLE), iface_(T.POSING_WHY, name=name))
    has_start = getattr(card, "start_pose_snap", None) is not None
    has_end = getattr(card, "end_pose_snap", None) is not None
    b.buttons([
        ("capture_start", None, iface_(T.CAPTURE_START_POSE), "secondary", rig is not None),
        ("capture_end", None, iface_(T.CAPTURE_END_POSE), "secondary", rig is not None),
    ], align="left", size=12, height=28)
    b.gap(6)
    status = []
    if has_start:
        status.append(iface_(T.START_CAPTURED))
    if has_end:
        status.append(iface_(T.END_CAPTURED))
    if status:
        b.paragraph(" · ".join(status), 12, kit.TEXT)
        clear_row = []
        if has_start:
            clear_row.append(("clear_start_pose", None, iface_(T.CLEAR_START_POSE), "ghost", True))
        if has_end:
            clear_row.append(("clear_end_pose", None, iface_(T.CLEAR_END_POSE), "ghost", True))
        b.buttons(clear_row, align="left", size=11.5, height=24)
    else:
        b.paragraph(iface_(T.CAPTURE_POSE_HINT), 11.5, kit.MUTED)
    if card.error:
        b.gap(6)
        b.notice("error", card.error)
    b.gap(10)
    b.scroll_end()
    b.buttons([("leave_posing", None, iface_(T.BACK_TO_MOTION), "primary", True)])


def draw_no_character_actions(b):
    """Offer zero-rig SOMA Preview Mannequin right from the no-character or non-humanoid state."""
    b.buttons([
        ("close", None, iface_(T.CLOSE), "secondary", True),
        ("spawn_preview", None, iface_(T.PREVIEW_MANNEQUIN), "primary", True),
    ])


def _find_action_by_uid_or_name(uid, name):
    if uid:
        found = next((a for a in bpy.data.actions if int(a.session_uid) == int(uid)), None)
        if found is not None:
            return found
    return bpy.data.actions.get(name) if name else None


def _bind_action_and_slot(rig, action, slot_handle):
    ad = rig.animation_data_create()
    ad.action = action
    if action is not None and slot_handle and hasattr(ad, "action_slot_handle"):
        try:
            ad.action_slot_handle = int(slot_handle)
        except (AttributeError, RuntimeError, TypeError, ValueError):
            pass


def _resolve_apply_target(card, scene):
    from . import motion_preview_rig
    candidates = motion_preview_rig.local_humanoid_rigs(scene, exclude_preview=True)
    if not candidates:
        return None, []
    cur_ref = getattr(card, "_apply_target", None) or getattr(card, "_real_rig", None)
    cur = cur_ref.get() if cur_ref is not None else None
    if cur is not None and any(int(c.session_uid) == int(cur.session_uid) for c in candidates):
        return cur, candidates
    return candidates[0], candidates


def draw_done_controls(b, card):
    """Draw Play Take / Stop, [New Take | Previous], Apply to Character target picker, notices, and Make Another."""
    from . import motion_preview_rig
    receipt = (card.record or {}).get("receipt") or {}
    rig = card.rig_object()
    scene = card_scene.scene_of(card) or bpy.context.scene
    playing = getattr(card, "playing", None) is not None
    new_act = _find_action_by_uid_or_name(receipt.get("action_uid", 0), receipt.get("action", ""))
    prev_act = _find_action_by_uid_or_name(receipt.get("previous_action_uid", 0), receipt.get("previous_action", ""))
    showing_prev = bool(getattr(card, "comparing_previous", False))

    if rig is not None and new_act is not None:
        b.buttons([("play_take", None, iface_(T.STOP_PLAY if playing else T.PLAY_TAKE), "secondary", True)],
                  align="left", size=12, height=27)
        b.gap(6)
    if rig is not None and new_act is not None and prev_act is not None:
        b.segmented("compare_mode", [("new", iface_(T.TAKE_NEW)), ("prev", iface_(T.TAKE_PREV))],
                    "prev" if showing_prev else "new")
        b.gap(8)

    if rig is not None and motion_preview_rig.is_preview_mannequin(rig):
        target, candidates = _resolve_apply_target(card, scene)
        if target is not None:
            row = [("apply_preview", None, iface_(T.APPLY_TO_CHAR, name=target.name), "primary", True)]
            if len(candidates) > 1:
                row.append(("cycle_apply_target", None, iface_(T.NEXT_CHAR), "secondary", True))
            b.buttons(row, align="left", size=12, height=28)
            b.gap(6)
        else:
            b.paragraph(iface_(T.ADD_CHAR_TO_APPLY), 11.5, kit.MUTED)
            b.gap(6)

    if getattr(card, "apply_notice", ""):
        b.notice("info", card.apply_notice)
        b.gap(6)
    if card.error:
        b.notice("error", card.error)
        b.gap(6)

    b.buttons([
        ("close", None, iface_(T.CLOSE), "secondary", True),
        ("again", None, iface_(T.AGAIN), "primary", True),
    ])


def restore_on_close(card):
    """Stop playback cleanly and restore New Take if the artist closes the Done card while comparing Previous."""
    card.playing = None
    if getattr(card, "comparing_previous", False):
        _set_compare_mode(card, False)


def handle_extra_action(card, action, value, host):
    """Handle v3.3.0 MotionCard actions; returns True if handled."""
    from . import motion_card_local
    if motion_card_local.handle_local_action(card, action, value, host):
        return True
    if action == "step_sec_dec":
        idx = int(value)
        card.steps[idx][1] = max(MIN_SECONDS, round((float(card.steps[idx][1]) - STEP_DELTA_S) * 2.0) / 2.0)
        return True
    if action == "step_sec_inc":
        idx = int(value)
        card.steps[idx][1] = min(MAX_SECONDS, round((float(card.steps[idx][1]) + STEP_DELTA_S) * 2.0) / 2.0)
        return True
    if action == "seed_dec":
        card.seed = max(0, int(card.seed) - 1)
        return True
    if action == "seed_inc":
        card.seed = min(MAX_SEED, int(card.seed) + 1)
        return True
    if action == "seed_rand":
        card.seed = random.SystemRandom().randint(1, 999999)
        return True
    if action == "enter_posing":
        card.phase, card.error = "posing", ""
        return True
    if action == "leave_posing":
        card.phase, card.error = "compose", ""
        return True
    if action == "clear_start_pose":
        card.start_pose_snap = None
        return True
    if action == "clear_end_pose":
        card.end_pose_snap = None
        return True
    if action in ("capture_start", "capture_end"):
        rig = card.rig_object()
        if rig is None:
            return True
        from . import motion_combo as poses
        attr = "start_pose_snap" if action == "capture_start" else "end_pose_snap"
        try:
            setattr(card, attr, poses.capture(rig, picture=False))
            card.error = ""
        except ValueError as err:
            card.error = str(err)
        return True
    if action == "rig_mode":
        if value == "preview":
            _spawn_preview(card, host)
        elif value == "real" and getattr(card, "_real_rig", None) is not None:
            real_obj = card._real_rig.get()
            if real_obj is not None:
                from .card_identity import Ref
                from .motion_target import _humanoid
                card._rig = Ref(real_obj)
                card.humanoid = _humanoid(real_obj)
                card.start_pose_snap = card.end_pose_snap = None
        return True
    if action == "spawn_preview":
        _spawn_preview(card, host)
        return True
    if action == "cycle_apply_target":
        _cycle_apply_target(card, host)
        return True
    if action == "apply_preview":
        _apply_preview(card, host)
        return True
    if action == "play_take":
        _toggle_play_take(card, host)
        return True
    if action == "compare_mode":
        _set_compare_mode(card, value == "prev")
        return True
    if action == "compare_prev":
        _set_compare_mode(card, not bool(getattr(card, "comparing_previous", False)))
        return True
    return False


def _spawn_preview(card, host):
    from . import motion_preview_rig
    from .card_identity import Ref
    scene = card_scene.scene(card, host) or bpy.context.scene
    cur_rig = card.rig_object()
    if cur_rig is not None and not motion_preview_rig.is_preview_mannequin(cur_rig):
        card._real_rig = Ref(cur_rig)
        card._apply_target = Ref(cur_rig)
    arm, created = motion_preview_rig.find_or_create_mannequin(scene, reuse=True, select=True)
    if created:
        try:
            bpy.ops.ed.undo_push(message="Create SOMA Preview Mannequin")   # i18n: Blender undo history entry
        except RuntimeError:
            pass
    card._rig = Ref(arm)
    card.humanoid = True
    card.start_pose_snap = card.end_pose_snap = None
    card.error = ""


def _cycle_apply_target(card, host):
    from .card_identity import Ref
    scene = card_scene.scene(card, host) or bpy.context.scene
    cur, candidates = _resolve_apply_target(card, scene)
    if len(candidates) <= 1 or cur is None:
        return
    uids = [int(c.session_uid) for c in candidates]
    nxt = candidates[(uids.index(int(cur.session_uid)) + 1) % len(candidates)]
    card._apply_target = Ref(nxt)


def _apply_preview(card, host):
    from . import motion_preview_rig
    scene = card_scene.scene(card, host) or bpy.context.scene
    preview = card.rig_object()
    target, _ = _resolve_apply_target(card, scene)
    if preview is None or target is None:
        card.error = iface_(T.ADD_CHAR_TO_APPLY)
        return
    try:
        motion_preview_rig.apply_preview_action_to_rig(preview, target, scene, root_motion=card.root_motion)
        res = bpy.ops.ed.undo_push(message="Apply Preview Motion")   # i18n: Blender undo history entry
        if "FINISHED" not in res:
            raise RuntimeError("Undo step could not be recorded")
        card.error = ""
        card.apply_notice = iface_(T.APPLIED_TO_CHAR, name=target.name)
    except Exception as err:   # noqa: BLE001
        card.apply_notice = ""
        card.error = str(err)


def _toggle_play_take(card, host):
    scene = card_scene.scene(card, host)
    if getattr(card, "playing", None) is not None:
        card.playing = None
        if scene is not None and getattr(card, "_play_restore_frame", None) is not None:
            scene.frame_set(int(card._play_restore_frame))
        return
    rig = card.rig_object()
    if rig is None or scene is None or rig.animation_data is None or rig.animation_data.action is None:
        return
    screen = getattr(host.window(), "screen", None) if host and hasattr(host, "window") and host.window() else None
    if screen is not None and getattr(screen, "is_animation_playing", False):
        try:
            bpy.ops.screen.animation_play()
        except RuntimeError:
            pass
    action_block = rig.animation_data.action
    first, last = int(round(action_block.frame_range[0])), int(round(action_block.frame_range[1]))
    if last <= first:
        return
    card._play_restore_frame = int(scene.frame_current)
    target_uid = int(action_block.session_uid)
    card.playing = start = time.monotonic()
    rate = float(scene.render.fps) / max(float(scene.render.fps_base), 1e-6)

    def tick():
        live = card_scene.scene(card, host)
        if getattr(card, "playing", None) != start:
            return None
        cur_rig = card.rig_object()
        cur_act = cur_rig.animation_data.action if (cur_rig and cur_rig.animation_data) else None
        if live is None or cur_act is None or int(cur_act.session_uid) != target_uid:
            card.playing = None
            host.redraw()
            return None
        frame = first + round((time.monotonic() - start) * rate)
        live.frame_set(min(frame, last))
        if frame >= last:
            card.playing = None
            live.frame_set(int(getattr(card, "_play_restore_frame", first)))
            host.redraw()
            return None
        return 1.0 / rate

    host.after(0.0, tick)


def _set_compare_mode(card, want_prev):
    from . import motion_job_safety
    rig = card.rig_object()
    receipt = (card.record or {}).get("receipt") or {}
    if rig is None or rig.animation_data is None:
        return
    new_act = _find_action_by_uid_or_name(receipt.get("action_uid", 0), receipt.get("action", ""))
    prev_act = _find_action_by_uid_or_name(receipt.get("previous_action_uid", 0), receipt.get("previous_action", ""))
    if new_act is None or prev_act is None:
        return
    card.playing = None
    # Protect both takes with fake user before switching so saving while comparing never drops New Take.
    motion_job_safety.set_fake(new_act, True)
    motion_job_safety.set_fake(prev_act, True)
    if want_prev:
        _bind_action_and_slot(rig, prev_act, receipt.get("previous_action_slot_handle", 0))
    else:
        _bind_action_and_slot(rig, new_act, receipt.get("action_slot_handle", 0))
    card.comparing_previous = bool(want_prev)
