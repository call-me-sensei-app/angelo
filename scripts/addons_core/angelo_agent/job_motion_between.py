# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The MOTION job's in-between: fills the motion between two keyed frames with MotionBricks (doc/angelo/ai_motion.rst,
"In-between"; ``job_motion_spec`` ``between``). Reads four context and four target poses onto SOMA, generates the gap,
retargets (on control rigs: pose-seamed, baked underneath, merged with rotation continuity, and verified through the
rig's own solve at whole and affected fractional times), and keeps the original action."""

import bpy
import numpy as np

from . import job_motion_spec as spec, motion_job_safety as safety, owned_paths, timer_jobs
from .job_manager import JobStartError
from .job_motion import FAILED, MotionRunner, admit_rig, refusal
from .motion_world import takes_over
from .ui_text import n_

NOT_INSTALLED = n_("In-betweens aren't set up on this computer yet: open In-between from the + menu to download the "
                   "model")
NO_ACTION = n_("{name} has no animation to fill: key its pose at both frames first")
CURVE_FORMS = n_("{name}'s action has curves In-between can't fill ({curves}): it needs keyed curves without modifiers "
                 "or baked samples. Remove the modifiers or apply them to the keys, and turn samples back into keys, "
                 "then try again")
SWITCHES = n_("{name}'s {channel} changes how the in-between's bones move, and it doesn't hold one value through the "
              "gap (from frame {frame}): keep it the same there (equal keys, with Constant, Linear or level Bezier "
              "handles), then try again")
LAYERED = n_("{name}'s animation plays from more than its bottom layer; merge its layers first (Merge All "
                 "in the Animation Layers panel)")
GAP = n_("The two frames are {seconds} s apart; an in-between spans {low} to {high} s")
TAKEOVER = n_("{name}'s {setting} is animated (keyed, driven or played by the NLA), so its bones move differently as "
              "it plays than the in-between can measure: remove that animation, or bake the motion into bone keys, "
              "then try again")
NLA_STRIPS = n_("{name} has NLA strips that can play ({count}), and an in-between fills its active action only: "
                "bake or merge them into the action, mute their tracks or remove them, then try again")
NLA_SOLO = n_("{name}'s NLA track {track} is set to Solo, so its active action doesn't play as keyed: turn Solo off on "
              "that track, then try again")
NLA_TWEAK = n_("{name}'s NLA strip is being edited in tweak mode: finish tweaking it in the NLA editor, then try again")
CONTEXT_POSES = TARGET_POSES = 4
PACK = "motionbricks"   # Its runtime engine has the same name (motion_runtime, motion_engine.WORKERS).


def skeleton():
    """The worker's SOMA skeleton (joints, parents, rest), read from the worker's own pose module (one source)."""
    import importlib.util
    from . import motion_engine
    path = motion_engine.WORKER_DIR / "motionbricks_pose.py"
    found = importlib.util.spec_from_file_location("angelo_motionbricks_pose", path)
    module = importlib.util.module_from_spec(found)
    found.loader.exec_module(module)
    return {"joints": list(module.JOINTS), "parents": list(module.PARENTS),
            "rest": module.SOMA_REST.round(6).tolist(), "fps": module.FPS}


class BetweenRunner(MotionRunner):
    UNDO_STEP = "In-between"   # i18n: undo history entry, named in English as Blender's own are.
    pinned, replaces_action = True, False   # The model works from the action's own poses: a changed action is refused.

    def admit(self):
        from . import motion_install, motion_layers, motion_runtime
        from .job_motion import refuse_stretched_time
        from .motion_between_control import refuse
        target = self.target
        name = admit_rig(target)
        ad = target.animation_data
        if ad is None or ad.action is None or getattr(ad, "action_slot", None) is None:
            raise refusal(NO_ACTION, "VALIDATION", name=name)
        self.name = name
        refuse(self, None)   # Before anything is copied or evaluated (hardening r1 SHOULD).
        refuse_stretched_time(self.scene)
        _refuse_curve_forms(target, name)
        if motion_layers.absolute_refused(target):   # The fill is absolute poses in the bottom layer (motion_layers).
            raise refusal(LAYERED, "VALIDATION", name=name)
        _refuse_nla(target, name)
        fps = self.scene.render.fps / self.scene.render.fps_base
        self.gap = spec.between_gap(self.request["between"], fps)
        if self.gap is None:
            seconds = (self.request["between"][1] - self.request["between"][0]) / fps
            low, high = spec.BETWEEN_SECONDS
            raise refusal(GAP, "VALIDATION", seconds="%.2f" % seconds, low="%.2f" % low, high="%.2f" % high)
        base = motion_install.root()
        if base is None or not motion_install.installed(base, PACK) or not motion_runtime.installed(base, PACK):
            raise refusal(NOT_INSTALLED, "UNSUPPORTED")
        self.name, self.base = name, base

    def describe(self):
        return {"objects": [self.name], "between": list(self.request["between"])}

    def _copy_values(self):
        """Copy starts at the gap's first frame (all playing channels, switches included)."""
        from . import motion_workspace
        return motion_workspace.values_at(self.target, self.request["between"][0])

    def _basis(self):
        """Basis recorded at start and compared up to hand-over (action, rig record, and playback settings)."""
        from . import motion_revision
        return (motion_revision.action_print(self.target),
                motion_revision.rig_print(self.target, skip_action=True, scene=self.scene),
                motion_revision.playback_print(self.target))

    def _hand_over(self, ready):
        """The merged action onto the person's rig in place of theirs, which is kept (``motion_job_safety.keep``)."""
        from . import motion_layers, motion_seam_rotation
        from .motion_between_control import refuse
        if motion_layers.absolute_refused(self.target):   # A layer was keyed or changed meanwhile (also a ``_basis`` change).
            raise refusal(LAYERED, "VALIDATION", name=self.name)
        refuse(self, None)   # Again before assignment: drivers changed while it waited (hardening r1 MUST 3).
        _refuse_nla(self.target, self.name)   # A strip added while it waited (hardening r4).
        # Re-check NLA/constraint takeover for FK rigs (control-rig switches are checked at the rig stage).
        found = takes_over(self.target) if self.plan is None else None
        if found:
            raise refusal(TAKEOVER, "UNSUPPORTED", name=self.name, setting=found)
        if ready.get("shifts"):
            motion_seam_rotation.refuse_shifted_readers(self.target, ready["shifts"], ready["last"])
        ad = self.target.animation_data
        original, merged = ad.action, ready["action"]
        motion_layers.bind_slot(ad, merged, ready["slot"])
        safety.keep(original, merged)   # The person can switch back to it; linked data never written.

    def _rig_steps(self):
        """Run ``MotionRunner._rig_steps`` at the gap's start frame, then ``motion_between_control.refuse_steps`` or
        ``takes_over`` on FK rigs."""
        scene = self.work.scene
        current, sub = scene.frame_current, scene.frame_subframe
        scene.frame_set(int(self.request["between"][0]))
        try:
            plan = yield from super()._rig_steps()
        finally:
            if not timer_jobs.leaving() and self.work.scene is not None:
                self.work.scene.frame_set(current, subframe=sub)
        from .motion_between_control import refuse_steps
        yield from refuse_steps(self, plan)   # Drivers reading the scene; a control rig's switches through the gap.
        if plan is None and (found := takes_over(self.target)):   # FK rigs only; control-rig constraints are its switches'.
            raise refusal(TAKEOVER, "UNSUPPORTED", name=self.name, setting=found)
        return plan

    def _begin(self):
        """Read poses on a work-scene copy and launch the motion worker."""
        import os, time  # noqa: E401
        from . import motion_poses, motion_runtime
        from .motion_conditions import job_fps
        first, last = self.request["between"]
        step = job_fps(self) / 30.0   # One model frame in scene frames, at the job's own rate (r7 MUST 5).
        times = [first - step * (CONTEXT_POSES - 1 - i) for i in range(CONTEXT_POSES)] + \
                [last + step * i for i in range(TARGET_POSES)]
        try:
            self.soma = skeleton()
            reader = self.reader()
            with self.work.override():
                rotations, positions = motion_poses.world_poses(reader, self.soma, times, self.work.scene,
                                                                canonical=True)   # An IK rig's limb twist is its own.
                self.ends = _joint_positions(reader, (first, last), self.work.scene)
        except Exception as error:   # noqa: BLE001 - the rig couldn't be read: said, nothing changed.
            if getattr(error, "template", None):   # A refusal: its own translated words reach the card (r10 MUST 3).
                raise
            raise JobStartError(safety.path_free("The character's poses couldn't be read: %s" % error,
                                                 self.base)) from None
        stem = self.base / "clips" / ("%s-%s" % (self.identity or "job", int(time.time())))
        os.makedirs(owned_paths.require_writable(stem.parent), exist_ok=True)
        pose = lambda a, b: {"positions": positions[a:b].round(6).tolist(),   # noqa: E731
                             "rotations": rotations[a:b].round(6).tolist()}
        try:
            worker = motion_runtime.engine(self.base, PACK)
            self.pending = worker.request("generate", context=pose(0, CONTEXT_POSES),
                                          target=pose(CONTEXT_POSES, CONTEXT_POSES + TARGET_POSES),
                                          frames=self.gap, seed=self.request["seed"], out=str(stem))
        except Exception as error:   # noqa: BLE001 - the worker couldn't start: said, nothing changed.
            raise JobStartError(safety.path_free("The motion model couldn't start: %s" % error, self.base)) from None
        self.clip_stem, self.started_at = stem, time.monotonic()

    def _apply_steps(self, answer):
        """The in-between on the character as steps (motion_steps), run in time slices by ``MotionRunner``."""
        from . import job_motion_apply, motion_clip, motion_conditions
        self.rollback = None
        try:
            clip = motion_clip.read(answer["clip"])
            motion_conditions.hold(self)   # At the frame rate the samples were asked at (r6 MUST 2): fitted and staged at it.
            spec.fit_to_gap(clip, self.request["between"], motion_conditions.job_fps(self))
            settled = motion_clip.settle_on_floor(clip, pinned=True)   # The fill's feet on the floor, ends untouched.
            self.rollback = safety.Rollback(self.target, pose=False, assign=False, owned=self.work.removable_actions)
            self.ready = None
            yield 0.0
            yield from job_motion_apply.refresh_copy(self)
            yield
            return (yield from self._clip_steps(answer, clip, settled))
        except Exception as error:   # noqa: BLE001 - every change undone before the failure is reported.
            raise safety.ApplyFailed(error, self.rollback.undo() if self.rollback is not None else []) from error

    def _clip_steps(self, answer, clip, settled):
        from . import motion_between_control as mbc, motion_checks, motion_clip, motion_plant, motion_world
        from .game_rig import role_map
        from .motion_steps import scaled
        scene, target, copy = self.work.scene, self.target, self.copy
        first, last = self.request["between"]
        frames = list(range(first, last + 1))
        times = mbc.sample_times(first, last) if self.plan is not None else frames
        if self.plan is not None:   # Its match held in the world at every sampled whole and fractional time.
            self.plan.world = motion_world.of(target, times, self.scene,
                                              bones=motion_world.plan_bones(target, self.plan))
        original = target.animation_data.action
        collection = self.work.own(bpy.data.collections.new("Angelo motion source"))
        scene.collection.children.link(collection)
        source, generated, source_roles, under, seamed_desired = None, None, {}, None, None
        unkeyed = safety.snapshot(target)   # What the rig's unkeyed channels hold (read only: the copy is posed).
        try:
            source = yield from scaled(motion_clip.build_source_steps(clip, "MotionSource", collection, scene,
                                                                      start_frame=first), 0.0, 0.2, clip.frames + 8)
            if clip.contacts is not None:   # Which clip joint plays each foot role, to read its contact column.
                source_roles = role_map(source)[0]
            seam = None
            if self.plan is not None:
                from .motion_between_seam import own_ends, person_under, planted_ends, seamed
                from .motion_control_transfer import _proxy_parents   # The planted poses' own hierarchy.
                own = own_ends(self.reader(), (first, last), self.work)
                under = self.work.adopt(person_under(copy, original, target.animation_data.action_slot, first, last))
                roles = self.plan.roles
                parents = {roles[r]: roles[p] for r, p in _proxy_parents(
                    copy, roles, getattr(self.plan, "proxy_parents", None)).items()}
                ends = [roles[chain[2]] for chain in self.plan.chains]   # Each IK limb's hand or foot.
                seam = lambda poses: planted_ends(seamed(poses, first, last, own, parents), poses, own, first, last, ends, parents)  # noqa: E731
            result = yield from scaled(motion_plant.retarget_planted_steps(
                source, copy, 'KEEP', plant=clip.contacts is not None, plan=self.plan,
                control=self.plan is not None, seam=seam, underlay=under), 0.2, 0.8, 4 * (last - first + 1))
            seamed_desired, generated, fk_seamed = result.pop("desired", None), result["action"], False
            if self.plan is None and clip.contacts is not None:
                from .motion_between_seam import fk_seam_steps
                fk_seamed = yield from fk_seam_steps(copy, self.reader(), first, last, self.work)
            if self.plan is not None:   # Its switches play one value through the gap: only the controls merge.
                _drop_switches(self.plan, copy)
                from .motion_between_seam import played_steps
                from .motion_seam_rotation import prepare_seam_neighbors_steps, restore_seam_neighbors_steps
                try:
                    touched = yield from prepare_seam_neighbors_steps(copy, target, first, last)
                    desired = yield from played_steps(copy, times, self.work)
                    yield from restore_seam_neighbors_steps(touched, first, last)
                except BaseException:   # Cancel/abandon: discard staging without yielding in finally.
                    if not timer_jobs.leaving() and copy.animation_data is not None:
                        copy.animation_data.action = None
                    raise
        finally:   # The source and anything else made in its collection, even when stopped while it was built.
            if not timer_jobs.leaving():   # A load or quit frees this with the file: touch nothing then.
                if generated is None and under is not None and copy.animation_data is not None:
                    copy.animation_data.action = None
                from .motion_workspace import remove_collection
                remove_collection(collection)
        yield
        from .job_motion_apply import stale
        if stale(self):
            raise ValueError("the character or its action changed while the motion was being made; nothing changed on "
                             "it: run it again")
        merged = self.work.adopt(safety.own_copy(original))   # Local, even of an override action (hardening r1 MUST 2; r8 MUST 2).
        merged.name = _action_name(original)
        reader, ad_target, shifts = self.reader(), target.animation_data, {}
        slot_handle = ad_target.action_slot.handle if ad_target is not None and ad_target.action_slot is not None else None
        try:
            inside = _curves_inside(copy, generated, first, last)
            from .motion_layers import absolute_refused, bind_slot
            if absolute_refused(target):   # A layer was keyed or changed while the model ran.
                raise refusal(LAYERED, "VALIDATION", name=self.name)
            bind_slot(reader.animation_data, merged, slot_handle)
            replaced, seam = yield from _replace_inside_steps(target, inside, first, last, unkeyed, carrier=reader,
                                                              fade=self.plan is None and not fk_seamed, shifts=shifts)
        finally:
            if not timer_jobs.leaving():   # A load or quit frees this with the file: touch nothing then.
                if copy.animation_data is not None:
                    copy.animation_data.action = None
                if generated.users == 0:   # Unless someone took it meanwhile (a fake user counts): theirs (r9 MUST 1).
                    bpy.data.actions.remove(generated)
        self.ready = {"action": merged, "slot": slot_handle, "frames": times, "replacing": False,
                      "shifts": shifts, "last": last}
        control = None
        if self.plan is not None:   # The merged action through the rig's own solve (motion_between_control).
            control = yield from mbc.verify_steps(self.plan, reader, desired, first, last, self.work,
                                                  reference=seamed_desired)
            if not control["ok"]:
                raise RuntimeError(mbc.failure_detail(control))
        roles, _, _ = role_map(reader)
        floor, height = motion_checks.rest_floor_and_height(reader)
        from .motion_workspace import scene_fps
        fps = scene_fps(scene)   # The job's own rate in its work scene (r10 MUST 3).
        clearance = motion_checks.rest_clearance(reader, roles, floor)
        contacts = {}
        if clip.contacts is not None:
            feet = [k for k in ("LeftFoot", "RightFoot", "LeftToes", "RightToes") if k in roles]
            for role, column in motion_checks.contact_columns(source_roles, clip.contact_joints, feet).items():
                contacts[role] = motion_checks.contacts_on_frames(clip.contacts[:, column], clip.fps, fps,
                                                                  len(frames))
        if contacts and self.plan is None:
            from .motion_ik_contacts import plant_steps
            yield from scaled(plant_steps(reader, roles, frames, contacts, fps, shifts), .8, .9, len(frames))
        after = _joint_positions(reader, (first, last), scene)
        knee_tracks = []
        hips, feet = yield from scaled(motion_checks.sample_steps(reader, roles, frames, knee_tracks=knee_tracks), .9, 1., len(frames))
        checks = motion_checks.measure(feet, contacts, hips, height, floor, fps, clearance=clearance,
                                       knee_tracks=knee_tracks or None)
        checks["ends"] = _ends_check(self.ends, after, height)
        checks["ground"]["settled"] = round(settled, 4)
        if answer.get("model_foot_slide") is not None:   # The model's own, on its skeleton (meters), for comparison.
            checks["foot_slide"]["model_worst"] = answer["model_foot_slide"]
        if not motion_checks.finite(checks):
            raise ValueError("the result's measurements aren't finite numbers; the rig may be broken")
        if not checks["ends"]["ok"]:   # The fill must meet the character's own keys; else nothing goes on it.
            raise ValueError("the in-between doesn't meet the character's keys at its ends (%s)" % checks["ends"])
        kept = "previous action kept: %s" % original.name + ("" if safety.local(original) else " (linked; held by %s)" % merged.name)
        notes = [kept, "%d channels filled" % replaced]
        checks["ends"]["seam_correction"] = round(seam, 4)   # How far retargeting's ends were from the keys.
        receipt = spec.receipt(merged.name, len(frames), round(len(frames) / fps, 2), checks, {},
                               self.request["seed"], "MotionBricks-SOMA-RP-v1", notes)
        receipt["between"] = [first, last]
        receipt["action_uid"] = merged.session_uid
        from . import motion_combo_spec as combo
        saved = combo.saved(original)
        if saved:
            times = list(combo.timing(saved["poses"], saved["start"]))
            if any((a[1], b[0]) == (first, last) for a, b in zip(times, times[1:])):
                merged[combo.gap_seed_key(first, last)] = self.request["seed"]
        if "target_poses" in answer:
            receipt["variation"] = {"tokens": answer["tokens"], "target_poses": answer["target_poses"]}
        if control is not None:   # How the merged control action measured through the solve (the evidence).
            receipt["control"] = {k: control[k] for k in ("inside", "ends", "worst")}
        return receipt


def _refuse_nla(target, name):
    """Refuse NLA strips that can play beside the active action (muted, unsoloed stashes & ``use_nla=False`` admitted)."""
    from .motion_revision import playback_owners
    from .motion_layers import nla_animated
    count = 0
    for owner in playback_owners(target):
        ad = getattr(owner, "animation_data", None)
        if ad is None:
            continue
        if getattr(ad, "use_tweak_mode", False) or getattr(ad, "action_tweak_storage", None) is not None:
            raise refusal(NLA_TWEAK, "UNSUPPORTED", name=name)
        found = nla_animated(ad)
        if found:
            raise refusal(TAKEOVER, "UNSUPPORTED", name=name, setting=found)
        if not getattr(ad, "use_nla", True):
            continue
        for track in getattr(ad, "nla_tracks", ()):
            if getattr(track, "is_solo", False):
                raise refusal(NLA_SOLO, "UNSUPPORTED", name=name, track=track.name)
            if not getattr(track, "mute", False):
                count += len(getattr(track, "strips", ()))
    if count:
        raise refusal(NLA_STRIPS, "UNSUPPORTED", name=name, count=count)


def _refuse_curve_forms(target, name):
    """Refuse curves with active modifiers or baked samples that In-between cannot key or fingerprint."""
    from .motion_layers import curves
    odd = ["%s[%d]" % (c.data_path.rsplit(".", 1)[-1], c.array_index) for c in curves(target)
           if any(not m.mute for m in c.modifiers) or len(c.sampled_points)]
    if odd:
        raise refusal(CURVE_FORMS, "UNSUPPORTED", name=name, curves=", ".join(odd[:4]))


def _action_name(original):
    return (original.name[:50] + " + in-between")[:63]


def _joint_positions(target, frames, scene):
    """{frame: [B, 3]} world head positions of every deforming bone at each frame (the measure of the ends)."""
    current, sub = scene.frame_current, scene.frame_subframe
    bones = [b.name for b in target.data.bones if b.use_deform] or [b.name for b in target.data.bones]
    out = {}
    try:
        for frame in frames:
            scene.frame_set(int(frame))
            out[frame] = np.array([tuple(target.matrix_world @ target.pose.bones[n].head) for n in bones])
    finally:
        scene.frame_set(current, subframe=sub)
    return out


def _ends_check(before, after, height):
    """How far the in-between moved any joint at its two ends (it should move none): meters and share of height."""
    worst = max(float(np.max(np.linalg.norm(after[f] - before[f], axis=1))) for f in before)
    return {"worst": round(worst, 4), "worst_share": round(worst / max(height, 1e-6), 4), "bound_share": 0.02,
            "ok": worst <= 0.02 * height}


def _curves_inside(target, action, first, last, slot=None):
    """{(data_path, index): (group, [(frame, value)] in (first, last), val_first, val_last)} on ``target``'s slot."""
    from .motion_layers import read_curves_inside
    return read_curves_inside(target, action, first, last, slot=slot)


def _static(target, data_path, index, unkeyed):
    """An unkeyed channel's value (what it holds at every frame): from the snapshot taken before retargeting."""
    if (data_path, index) in unkeyed:
        return unkeyed[(data_path, index)]
    try:
        value = target.path_resolve(data_path)
    except ValueError:
        return None
    return float(value[index]) if hasattr(value, "__getitem__") else float(value)


def _replace_inside(target, inside, first, last, unkeyed, carrier=None, fade=True):
    """Synchronous ``_replace_inside_steps``."""
    from .motion_steps import drain
    return drain(_replace_inside_steps(target, inside, first, last, unkeyed, carrier=carrier, fade=fade))


def _replace_inside_steps(target, inside, first, last, unkeyed, carrier=None, fade=True, per_step=2, shifts=None,
                          handles=None):
    """Merge ``inside`` into the bottom layer of ``carrier``/``target`` between ``first`` and ``last``, preserving
    rotation continuity and exterior playback, yielding every ``per_step`` curves. Returns (channels, max seam)."""
    import math
    from . import motion_seam
    from .motion_layers import base_bag, curve_plays, refuse_muted_base
    from .motion_seam_rotation import continuous_merge
    bag = base_bag(carrier or target, ensure=True)   # The bottom layer, whatever layer is active (motion_layers).
    if bag is None:
        raise ValueError("the character's action has no assigned slot; assign a slot before running In-between")
    curves = {(c.data_path, c.array_index): c for c in bag.fcurves}
    refuse_muted_base(bag, curves, inside)
    own = {k: (curves[k].evaluate(first), curves[k].evaluate(last))
           if k in curves and curve_plays(curves[k], target)
           else (_static(target, k[0], k[1], unkeyed),) * 2 for k in inside}
    turned, after_shift = continuous_merge(target, inside, own, first, last, fade_ends=fade)
    if shifts is not None:
        shifts.update(after_shift)
    yield   # Start curve-edit loop in a fresh slice (separates continuous_merge / deferred user_map from edits).
    largest, span = 0.0, float(last - first)
    for count, (key, (group, points, start, end)) in enumerate(inside.items(), 1):
        data_path, index = key
        mine_first, mine_last = own[key]
        if mine_first is None:
            continue
        delta_after, sign_after = after_shift.get(key, (0.0, 1.0))
        end_value = sign_after * mine_last + delta_after
        offset = 2.0 * math.pi * round((mine_first - start) / (2.0 * math.pi)) if data_path.endswith(
            "rotation_euler") else 0.0
        d_start, d_end = mine_first - (start + offset), end_value - (end + offset)
        largest = max(largest, abs(d_start), abs(d_end))
        if not fade:
            d_start = d_end = 0.0
        curve, exterior = curves.get(key), None
        if curve is None:
            curve = bag.fcurves.new(data_path, index=index)
            if group:
                found = bag.groups.get(group) if hasattr(bag.groups, "get") else None
                curve.group = found or bag.groups.new(group)
        elif getattr(curve, "is_empty", False):   # Empty Base curve holds static value outside the gap.
            curve.extrapolation = 'CONSTANT'
        else:   # Its playback outside the gap kept exactly (motion_seam: r5 MUST 4).
            motion_seam.refuse_modifiers(curve)
            exterior = motion_seam.Exterior(curve, first, last)
            exterior.shift_after(delta_after, sign_after)
        pts, xs, order = motion_seam._curve_times(curve)
        lo_i, hi_i = int(np.searchsorted(xs, first, side="right")), int(np.searchsorted(xs, last, side="left"))
        for idx in sorted((int(order[i]) if order is not None else i for i in range(lo_i, hi_i)), reverse=True):
            curve.keyframe_points.remove(pts[idx], fast=True)
        for frame, value in ((first, mine_first), (last, end_value)):   # Both ends pinned to the character's own.
            curve.keyframe_points.insert(frame, value, options={'FAST'})
        for frame, value in turned.get(key) or [(f, v + offset + d_start * (1.0 - (u := (f - first) / span) * u * (3.0 - 2.0 * u))
                                                 + d_end * (u * u * (3.0 - 2.0 * u))) for f, v in points]:
            pt = curve.keyframe_points.insert(frame, value, options={'FAST'})
            pt.interpolation = 'BEZIER'
            pt.handle_left_type = pt.handle_right_type = 'AUTO_CLAMPED'
        pts, xs, order = motion_seam._curve_times(curve)
        for frame, side in ((first, "right"), (last, "left")):
            pt = motion_seam._key_at(pts, xs, order, frame)
            if pt is not None:
                if side == "right":
                    pt.interpolation = 'BEZIER'
                setattr(pt, "handle_%s_type" % side, 'AUTO_CLAMPED')
        curve.update()
        if handles and key in handles:
            pts, xs, order = motion_seam._curve_times(curve)
            for frame, right, left in handles[key]:
                a, b = motion_seam._key_at(pts, xs, order, frame), motion_seam._key_at(pts, xs, order, frame + 1)
                a.handle_left_type = a.handle_right_type = b.handle_left_type = b.handle_right_type = 'FREE'
                a.handle_right, b.handle_left = (frame + 1. / 3., right), (frame + 2. / 3., left)
            curve.update()
        if exterior is not None:
            exterior.restore()
            exterior.check()
        if count % per_step == 0:
            yield
    return len(inside), largest


__all__ = ("BetweenRunner", "FAILED")


def _drop_switches(plan, copy):
    """The generated action's switch curves removed (the person's own play through the gap)."""
    from . import anim_channels
    from .motion_control_rig import switch_path
    paths = {switch_path(b, p) for b, p in plan.modes}
    bag = anim_channels.channelbag(copy)
    for curve in [c for c in (bag.fcurves if bag is not None else ()) if c.data_path in paths]:
        bag.fcurves.remove(curve)
