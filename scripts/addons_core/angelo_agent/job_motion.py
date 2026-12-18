# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The MOTION job: motion from words onto a character (``job_runners.Runner``'s contract; doc/angelo/ai_motion.rst).

The motion model runs in Angelo's private runtime (``motion_runtime``), never in Blender: ``_start`` sends one request
to the worker and returns; ``poll`` reads its progress; when the clip is written, ``_finish`` (main thread) reads it
(``motion_clip``), keys it on a temporary source armature, retargets it onto the target by role (``retarget``: the
person's own rig, Angelo IK rigs included, feet planted when the model says they touch the ground), removes the source,
and measures the result on the target (``motion_checks``) for the receipt. The previous action is kept with a fake user.
"""

from . import job_motion_spec as spec
from . import motion_job_safety as safety
from . import owned_paths
from .job_manager import JobStartError
from .job_runners import CANCELLED_NOTHING, Runner
from .job_spec import JobRequestError
from .motion_conditions import (refusal_of, refuse_nla_playback, refuse_rest_position, refuse_stretched_time)  # noqa: F401
from .ui_text import n_

ENGINE, PACK = "kimodo", "kimodo"
MODEL_FPS = 30.0
NOT_INSTALLED = n_("Motion from Words isn't set up on this computer yet: open it from the + menu to download it")
DRIVEN = n_("{name}'s body follows controls of its own that Angelo couldn't work out ({bones}), so keys written to it "
            "wouldn't show. Animate a deform-only copy (Rig > Make Game Rig), or bake its controls into its bones first.")
CONTROL_ROOT = n_("{name} moves through controls of its own, so its travel stays on them: choose Moves or In Place, not On the Root Bone")
SCALE_CHANGES = n_("{name}'s size or place in the world can change while it plays in a way Angelo can't follow ({why}), "
                   "so its controls can't be held to the motion within 1 cm. Keep them fixed for the motion's frames, or animate a deform-only copy (Rig > Make Game Rig).")
REMOVED = n_("The character was removed")
NOT_ARMATURE = n_("{name} isn't an armature; motion goes on an armature (the character's rig)")
LINKED = n_("{name} is linked from another file; motion needs a rig of this file")
NOT_HUMANOID = n_("{name} isn't a humanoid rig Angelo can read (no hips and legs found)")
NO_POSES = n_("{name} has no animation to take poses from: key its pose at those frames first")
PATH_NOT_CURVE = n_("The path is a curve object; {name} isn't a curve")
POSE_OUTSIDE = n_("The pose at frame {frame} is outside the motion (frames {start} to {last})")
TIME_STRETCHED = n_("The scene stretches time (Time Stretching {old} to {new}), and motion is made in the scene's own time: set Time Stretching back to equal values, then try again")


def refusal(template, code, **fields):
    """A ``JobRequestError`` worded from an ``n_`` template: its English text for the agent, and the template and
    fields (``template``, ``fields``) so a card translates it at display time (2.2.0 break-it NIT5)."""
    error = JobRequestError(template.format(**fields), code=code)
    error.template, error.fields = template, fields
    return error


def admit_rig(target, *, humanoid=True, allow_nla_tracks=()):
    """Check the target and return its name. Connecting the rig's own poses needs no humanoid mapping."""
    from .game_rig import role_map
    try:
        name, kind = target.name, target.type
    except ReferenceError:
        raise refusal(REMOVED, "STALE_REVISION") from None
    if kind != 'ARMATURE':
        raise refusal(NOT_ARMATURE, "VALIDATION", name=name)
    if target.library is not None or target.override_library is not None:
        raise refusal(LINKED, "UNSUPPORTED", name=name)
    if not humanoid:
        refuse_rest_position(target, name)
        refuse_nla_playback(target, name, allow_tracks=allow_nla_tracks)
        return name
    from .skeleton_facts import FactsError
    try:
        roles, _, _ = role_map(target)
    except FactsError:   # No bones, or more than the reader takes: not a rig Angelo can read as a humanoid.
        raise refusal(NOT_HUMANOID, "VALIDATION", name=name) from None
    if "Hips" not in roles or not ({"LeftUpperLeg", "RightUpperLeg"} <= set(roles)):
        raise refusal(NOT_HUMANOID, "VALIDATION", name=name)
    refuse_rest_position(target, name)
    refuse_nla_playback(target, name, allow_tracks=allow_nla_tracks)
    return name


def control_refusal(target, error):
    """The refusal for a control rig ``motion_control_rig.probe`` couldn't work out (``Unsupported``)."""
    from .motion_control_rig import POLE_ON
    return refusal(POLE_ON if error.code == "pole_on" else DRIVEN, "UNSUPPORTED", name=target.name,
                   bones=", ".join(error.bones[:6]))


def refuse_driven(target, root_motion="KEEP", replacing=True):
    """What a job's rig stage decides, on ``target`` itself and at once (tests and small callers; a job runs it on
    its copy in time slices, ``MotionRunner._rig_steps``): None for a rig whose body follows its own keys, else the
    control rig's ``Plan``; refused when Angelo can't work its controls out, or for travel on the root bone."""
    from . import motion_control_rig as control
    from .motion_steps import drain
    driven, _ = drain(control.keys_not_shown_steps(target))
    if not driven:
        return None
    if root_motion == "ROOT":
        raise refusal(CONTROL_ROOT, "UNSUPPORTED", name=target.name)
    try:
        plan = drain(control.probe_steps(target, driven))
    except control.Unsupported as error:
        raise control_refusal(target, error) from None
    refuse_scaling(target, plan, replacing=replacing)
    return plan


def refuse_scaling(target, plan, replacing=False, frames=None, scene=None):
    """A control rig's match is held in the world at every key: refused when ``motion_world.unbounded`` for the
    bones its motion depends on (``plan``)."""
    from . import motion_world
    why = motion_world.unbounded(target, motion_world.plan_bones(target, plan, replacing=replacing),
                                 replacing=replacing, frames=frames, scene=scene)
    if why is not None:
        raise refusal(SCALE_CHANGES, "UNSUPPORTED", name=target.name, why=why)


FAILED = n_("The motion model stopped without a result")
APPLY_FAILED = n_("The motion couldn't be put on the character; the rig is as it was")


class MotionRunner(Runner):
    job_type = "MOTION"
    publishes = "file"
    UNDO_STEP = "Motion from Words"   # i18n: undo history entry, named in English as Blender's own are.
    replaces_action = True
    uses_worker = True

    def __init__(self, window, request, workspace, target, path=None, reach=()):
        super().__init__(window, request, workspace)
        self.target, self.path_object, self.reach_objects = target, path, list(reach)
        self.pending, self.clip_stem, self.started_at = None, None, None
        self.stage, self.generate_fields = "generate", None
        self.admit()

    def admit(self):
        from . import motion_install, motion_runtime
        target = self.target
        name = admit_rig(target)
        base = motion_install.root()
        if base is None or not motion_install.installed(base, PACK) or not motion_runtime.installed(base, ENGINE):
            raise refusal(NOT_INSTALLED, "UNSUPPORTED")
        refuse_stretched_time(self.scene)
        # Where the motion begins: the playhead at admission (frame 0 included), never wherever it is when the model
        # finishes, so a queued job and the poses measured from it land where the person asked.
        self.start_frame = self.scene.frame_current
        poses = self.request.get("poses")
        if poses:   # The character's own poses: read from its animation, inside the motion's span.
            if target.animation_data is None or target.animation_data.action is None:
                raise refusal(NO_POSES, "VALIDATION", name=name)
            scene = self.scene
            self.pose_start = self.start_frame
            _, problem = spec.pose_frames(poses, self.pose_start, self.request["segments"],
                                          scene.render.fps / scene.render.fps_base)
            if problem:
                raise refusal(POSE_OUTSIDE, "VALIDATION", **problem)
        if self.path_object is not None and self.path_object.type != 'CURVE':
            raise refusal(PATH_NOT_CURVE, "VALIDATION", name=self.path_object.name)
        self.name, self.base = name, base

    def describe(self):
        return {"objects": [self.name], "segments": [s["text"] for s in self.request["segments"]],
                "seconds": round(sum(s["seconds"] for s in self.request["segments"]), 2)}

    def _constraints(self):
        from . import motion_constraints
        # In hip heights (Placement with a model hip height of 1): the worker turns them into its own skeleton's
        # meters, so a place lands where asked whatever skeleton generates (motion_constraints, "Units").
        placement = motion_constraints.Placement.of(self.target, 1.0)
        frames = sum(max(2, int(round(s["seconds"] * MODEL_FPS))) for s in self.request["segments"])
        if self.path_object is not None:
            from .job_motion_apply import _curve_points
            points = _curve_points(self.path_object)
            return [motion_constraints.path(placement, points, frames)], placement
        if self.reach_objects:
            ends = spec.segment_frames(self.request["segments"], MODEL_FPS)
            points = [tuple(obj.matrix_world.translation)[:2] for obj in self.reach_objects]
            at = [ends[entry["segment"]] for entry in self.request["reach"]]
            return [motion_constraints.waypoints(placement, points, at)], placement
        return [], placement

    def _start(self):
        """The job's work scene (motion_workspace) with a copy of the rig, then two things at once: the model starts
        (``_begin``) and, in time slices, the copy is checked for controllers (``_rig_steps``: a control rig's
        controls are worked out there, about 3 s of evaluations for a generated Rigify rig), so a rig it can't drive
        is refused while the model runs, and the probe adds no wait."""
        from . import motion_workspace
        from .motion_steps import Slices
        self.plan, self.rig_done = None, False
        self.work = motion_workspace.Workspace(self.scene)
        from . import motion_revision
        from .job_motion_apply import measured_basis
        self.copy_values, self.basis, self.ready = self._copy_values(), measured_basis(self), None
        self.pose_basis = motion_revision.pose_values(self.target)
        with self.work.override():
            self.copy = self.work.copy_rig(self.target, self.copy_values)
        self.rig_slices = Slices(self._rig_steps(), context=self.work.override)
        self._begin()
        self.rig_slices.start()

    def _copy_values(self):
        """The copy's starting values: every transform channel the person's action keys at rest (motion_workspace
        .rest_values), so the new action starts from the rig itself, not from wherever the old one is now."""
        from . import motion_workspace
        return motion_workspace.rest_values(self.target)

    def _basis(self):
        """Compared at the hand-over (job_motion_apply.stale): the rig's record (what the old action leaves set
        counts by value: it is replaced) and the channels the new action rests."""
        from . import motion_revision
        return self._copy_values(), motion_revision.rig_print(self.target, scene=self.scene)

    def _hand_over(self, ready):
        """The new action onto the person's rig (``job_motion_apply.hand_over``); its note in the receipt."""
        from .job_motion_apply import hand_over
        note = hand_over(self.target, ready["action"], ready["slot"])
        if note is not None:
            self.apply_slices.result["notes"] = ([note] + list(self.apply_slices.result.get("notes") or []))[:6]

    def reader(self):
        """A second copy in the work scene with the person's own action, to read its poses without evaluating the
        person's scene (created on first use)."""
        if getattr(self, "_reader", None) is None:
            with self.work.override():
                self._reader = self.work.copy_reader_rig(self.target)
        return self._reader

    def _rig_steps(self):
        """None for a rig whose body bones follow their own keys; else the control rig's ``Plan``. Raises a refusal
        (on-the-root travel on a control rig) or ``motion_control_rig.Unsupported``."""
        from . import motion_control_rig as control
        driven, _ = yield from control.keys_not_shown_steps(self.copy)
        if not driven:
            return None
        if self.request.get("root_motion") == "ROOT":
            raise refusal(CONTROL_ROOT, "UNSUPPORTED", name=self.name)
        plan = yield from control.probe_steps(self.copy, driven)
        from .job_motion_apply import runner_frames
        replacing = getattr(self, "replaces_action", not getattr(self, "pinned", False))
        refuse_scaling(self.target, plan, replacing=replacing, frames=runner_frames(self), scene=self.scene)
        return plan

    def _rig_probed(self):
        """The rig stage's result once its slices are done; a rig it couldn't work out: ``JobStartError`` with the
        translatable refusal kept for the receipt."""
        from . import motion_control_rig
        slices = self.rig_slices
        error = slices.error
        if isinstance(error, motion_control_rig.Unsupported):
            error = control_refusal(self.target, error)
        if error is not None and hasattr(error, "template"):
            self.start_refusal = {"template": error.template, "fields": error.fields}
            raise JobStartError(str(error))
        if error is not None:
            raise JobStartError("The rig's controls couldn't be worked out: %s: %s" % (type(error).__name__, error))
        return slices.result

    def _rig_check(self):
        """Once the rig stage is done: its plan taken, or the job failed (the model stopped). True when it failed."""
        from . import motion_runtime
        slices = getattr(self, "rig_slices", None)
        if slices is None or not slices.done or self.rig_done:
            return False
        self.rig_done = True
        try:
            self.plan = self._rig_probed()
        except JobStartError as error:
            if getattr(self, "pending", None) is not None and self.pending.answer is None:
                motion_runtime.stop_all()   # Nothing to wait for: the result couldn't go on this rig.
            self.stage, self.start_error = "failed", safety.path_free(error, self.base)
            return True
        return False

    def _begin(self):
        """The machine's facts from the last probe (the card's), else probed off the main thread (nvidia-smi can take
        seconds): the model starts from ``poll`` once they are in."""
        import threading
        from . import motion_capability
        safety.sweep_clips(self.base)   # Clips a crash or a quit left behind (they hold someone's words).
        facts = motion_capability.recent(str(self.base))
        if facts is not None:
            self._launch(facts)
            return
        self.stage, self.probed = "probe", {}

        def run():
            try:
                self.probed["facts"] = motion_capability.probe(str(self.base))
            except Exception as error:   # noqa: BLE001 - said as the job's failure.
                self.probed["error"] = "%s: %s" % (type(error).__name__, error)
        threading.Thread(target=run, daemon=True, name="angelo-motion-probe").start()

    def _launch(self, facts):
        import os
        import time
        from . import motion_capability, motion_models, motion_runtime
        verdict = motion_capability.assess(ENGINE, facts, {PACK: motion_models.pack_size(PACK) / 1e9})
        self.encoder_on, self.facts, self.gpu_index = verdict.encoder_on, facts, verdict.gpu_index
        if not verdict.ok:
            raise JobStartError("This computer can't run the motion model: " + ", ".join(verdict.codes()))
        constraints, self.placement = self._constraints()
        stem = self.base / "clips" / ("%s-%s" % (self.identity or "job", int(time.time())))
        os.makedirs(owned_paths.require_writable(stem.parent), exist_ok=True)
        # Kimodo's own clean-up is a C++ extension (MotionCorrection) that would need a compiler on the person's
        # machine; retargeting plants the feet from the model's contact labels instead (plant_feet), measured by the
        # checks.
        self.generate_fields = dict(segments=self.request["segments"], constraints=constraints,
                                    seed=self.request["seed"], steps=100, out=str(stem), postprocess=False,
                                    units="hips")
        try:
            self.worker = motion_runtime.engine(self.base, ENGINE, verdict.encoder_on, verdict.gpu_index)
            if self.request.get("poses"):   # The skeleton first: the poses are measured on it (poll).
                self.stage, self.pending = "skeleton", self.worker.request("skeleton")
            else:
                self.last_fields = self.generate_fields
                self.pending = self.worker.request("generate", **self.generate_fields)
        except Exception as error:   # noqa: BLE001 - the worker couldn't start: said, nothing changed.
            raise JobStartError(safety.path_free("The motion model couldn't start: %s" % error, self.base)) from None
        self.clip_stem, self.started_at = stem, time.monotonic()

    def _retry_on_cpu(self, answer):
        """The text encoder ran the graphics card out of memory (other programs use it too; the choice counted the
        whole card): once, the same request again with the encoder on the processor, when there's memory for it."""
        from . import motion_capability, motion_runtime
        if (answer.get("error") != "out_of_memory" or getattr(self, "encoder_on", "") != "gpu"
                or getattr(self, "retried", False) or self.facts.ram_gb < motion_capability.KIMODO_ENCODER_RAM_GB):
            return False
        self.retried, self.encoder_on = True, "cpu"
        motion_runtime.stop_all()   # Frees the card for the denoiser.
        try:
            self.worker = motion_runtime.engine(self.base, ENGINE, "cpu", getattr(self, "gpu_index", -1))
            self.pending = self.worker.request("generate", **self.last_fields)
        except Exception:   # noqa: BLE001 - the first failure stands.
            return False
        return True

    def _pose_constraints(self, skeleton):
        """Kimodo constraints for the request's poses: one set per kind (the whole body, or a hand or foot), each
        with the character's own pose at its frames, on the model's skeleton and in its start frame
        (motion_poses)."""
        from . import motion_poses
        kinds = {"body": "fullbody", "left_hand": "left-hand", "right_hand": "right-hand",
                 "left_foot": "left-foot", "right_foot": "right-foot"}
        out = []
        refuse_rest_position(self.target, self.target.name)   # Where the poses are read too (r8 MUST 5).
        reader = self.reader()   # Read in the work scene: the person's meshes never evaluate for it.
        with self.work.override():
            for keep, kind in kinds.items():
                frames = [p["frame"] for p in self.request["poses"] if p["keep"] == keep]
                if frames:
                    out += motion_poses.constraints_from_poses(reader, skeleton, frames, [kind], self.work.scene,
                                                               self.pose_start)
        return out

    def poll(self):
        if self.stage == "failed" or getattr(self, "stopping", False):
            return None   # Stopped: nothing more starts (a result arriving now is never applied); finish says so.
        if self._rig_check():
            return None
        if self.stage == "apply":
            slices = self.apply_slices
            if slices.done and getattr(self, "ready", None) is not None:
                from .job_motion_apply import hand_over_waits   # Made: handed over once an Undo step can record it.
                return {"progress": 0.99} if hand_over_waits(slices) else None
            start = .96 if self.uses_worker else .02
            return None if slices.done else {"progress": start + (1 - start) * slices.progress}
        if self.stage == "probe":
            if not self.probed:
                return {"progress": 0.01}
            self.stage = "generate"
            try:
                if "error" in self.probed:
                    raise JobStartError("This computer couldn't be checked: " + self.probed["error"])
                self._launch(self.probed["facts"])
            except JobStartError as error:
                self.stage, self.start_error = "failed", safety.path_free(error, self.base)
                return None
            return {"progress": 0.02}
        if self.pending is None:
            return None
        answer = self.pending.poll()
        if answer is not None and self.stage == "skeleton" and answer.get("ok"):
            try:   # Main thread: the poses are read from the character's animation here, then the motion asked for.
                poses = self._pose_constraints(answer)
                fields = dict(self.generate_fields, constraints=list(self.generate_fields["constraints"]) + poses)
                self.last_fields = fields
                self.stage, self.pending = "generate", self.worker.request("generate", **fields)
            except Exception as error:   # noqa: BLE001 - said in the receipt; nothing changed on the rig.
                self.stage, self.pose_error, self.pose_refusal = "failed", str(error)[:300], refusal_of(error)
                return None
            return {"progress": 0.03}
        if answer is not None and not answer.get("ok") and self.stage == "generate" and self._retry_on_cpu(answer):
            return {"progress": 0.02}
        if answer is not None and answer.get("ok") and self.stage == "generate":
            if not self.rig_done:   # The rig is still being worked out (rare: the model was faster).
                return {"progress": 0.95}
            self._start_apply(answer)   # On the character in time slices; the manager polls until they're done.
            return {"progress": 0.96}
        if answer is not None:
            return None   # Failed: the manager calls finish.
        done, total = self.pending.progress
        return {"progress": min(0.95, done / total) if total else 0.02}

    def _start_apply(self, answer):
        import time
        from .motion_steps import Slices
        self.stage, self.applied_from, self.applying = "apply", time.monotonic(), answer
        self.apply_slices = Slices(self._apply_steps(answer), context=self.work.override).start()

    def _apply_steps(self, answer):
        from .job_motion_apply import motion_apply_steps
        return motion_apply_steps(self, answer)

    def stop(self):
        from . import motion_runtime
        self.stopping = True
        try:
            for name in ("rig_slices", "apply_slices"):   # Work in time slices stops at once; finish rolls back.
                slices = getattr(self, name, None)
                if slices is not None and not slices.done:
                    slices.cancel()
                    self.cancelled_in = name
            if getattr(self, "ready", None) is not None:   # Made, not yet handed over: never handed over now.
                self.cancelled_in = "apply_slices"
        finally:
            if getattr(self, "uses_worker", True):
                motion_runtime.stop_all()

    def abandon(self):
        """File load, snapshot restore, or quit ends this job at load_pre/exit_pre: slices stop, worker stops, clip
        and workspace go, and the person's rig stays untouched (hand-over happens only in finish)."""
        from . import motion_runtime
        from .job_runners import Runner
        Runner.abandon(self)   # Its staging, as every job's (named: the job's own harness drives it too).
        self.stopping = True
        try:   # Nothing was handed over (the finish does that): cancel slices and drop the job's own new actions.
            for name in ("rig_slices", "apply_slices"):
                slices = getattr(self, name, None)
                if slices is not None and not slices.done:
                    slices.cancel()
                    self.cancelled_in = name
            if getattr(self, "stage", "") == "apply" and getattr(self, "rollback", None) is not None:
                self.rollback.undo()
        finally:
            if getattr(self, "uses_worker", True):
                motion_runtime.stop_all()
            if getattr(self, "clip_stem", None) is not None:
                safety.remove_clip(self.clip_stem)
                self.clip_stem = None
            if getattr(self, "work", None) is not None:
                self.work.close()
                self.work = None

    def quit_cleanup(self):
        """At quit, before the session file is written (job_ui._exit_pre): as a load ends it (``abandon``)."""
        self.abandon()

    def _finish(self, stopped):
        answer = self.pending.answer if self.pending is not None else None
        if getattr(self, "start_error", ""):
            receipt = {"note": FAILED, "error": "start", "scene_changed": False}
            if not getattr(self, "uses_worker", True):
                receipt.update(note=APPLY_FAILED, error="apply_failed")
            if getattr(self, "start_refusal", None):   # The card says it in the person's language.
                receipt.update(error="control_rig", refusal=self.start_refusal)
            return "failed", self.start_error[:300], receipt
        from .job_motion_apply import finish_apply
        applied = finish_apply(self, stopped)   # Reached its apply: put on the character, or nothing changed.
        if applied is not None:
            return applied
        if stopped or answer is None:
            return "cancelled", "", {"note": CANCELLED_NOTHING}
        if getattr(self, "pose_error", ""):
            return "failed", "poses: " + safety.path_free(self.pose_error, self.base), {
                "note": FAILED, "error": "poses", "scene_changed": False, **getattr(self, "pose_refusal", {})}
        return self._worker_failed(answer)

    def _apply_failed(self, error):
        detail = "%s: %s" % (type(error.cause).__name__, error.cause)
        safety.log_failure(self.UNDO_STEP, "apply_failed", detail)
        receipt = {"note": APPLY_FAILED, "error": "apply_failed"}
        if getattr(error.cause, "template", None):   # A refusal (motion_conditions): the card says it translated.
            receipt["refusal"] = {"template": error.cause.template, "fields": dict(error.cause.fields)}
        if error.unrestored:
            receipt.update(partial_changes_possible=True, unrestored=[safety.path_free(u, self.base) for u in error.unrestored])
        else:
            receipt["scene_changed"] = False
        return "failed", safety.path_free(detail, self.base)[:300], receipt

    def _worker_failed(self, answer):
        code = answer.get("error", "failed")
        if "No space left on device" in str(answer.get("detail", "")) or "Errno 28" in str(answer.get("detail", "")):
            code = "disk_full"
        safety.log_failure(self.UNDO_STEP, code, answer.get("detail", ""), answer.get("log") or ())
        return "failed", ("%s: %s" % (code, safety.path_free(answer.get("detail", ""), self.base)))[:300], {
            "note": FAILED, "error": code, "scene_changed": False}

    def finish(self, stopped):
        try:
            return super().finish(stopped)
        finally:
            if getattr(self, "clip_stem", None) is not None:   # It holds the person's words: never kept.
                safety.remove_clip(self.clip_stem)
            if getattr(self, "work", None) is not None:   # The work scene and its copies, whatever the outcome.
                self.work.close()
                self.work = None
