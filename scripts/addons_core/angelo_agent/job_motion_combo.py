# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pose Connector through the shared MOTION queue, work copy, action revision check and single Undo step."""

from . import motion_combo_spec as spec, motion_conditions, motion_job_safety as safety
from .job_motion import MotionRunner, NO_POSES, admit_rig, refusal
from .ui_text import n_

EMPTY = n_("Select a rig with pose controls.")
SHOT = n_("The optional effects need a humanoid with hands, feet and a head. Turn them off to connect these poses.")
LONG = n_("The effects need to sample more than 3,600 frames. Switch them off to keep this timing.")
CHANGED = n_("The rig changed while you were editing. Capture the poses again on the same controls.")
NO_CHANGE = n_("Change a control before capturing the next pose.")


class ComboRunner(MotionRunner):
    UNDO_STEP = "Pose Connector"
    uses_worker = False
    pinned = True
    allow_nla_tracks = (spec.NLA_TRACK_NAME,)
    base = captured = insertion = None

    def admit(self):
        self.name = admit_rig(self.target, humanoid=False, allow_nla_tracks=self.allow_nla_tracks)
        if not self.target.pose or not self.target.pose.bones:
            raise refusal(EMPTY, "VALIDATION")
        motion_conditions.refuse_stretched_time(self.scene)
        self.combo = self.request["combo"]
        self.start_frame = self.combo["start"]
        self.times = list(spec.timing(self.combo["poses"], self.start_frame))
        self.frames = range(self.start_frame, self.times[-1][1] + 1)
        if self.combo["effects"]:
            from .game_rig import role_map
            from .motion_clip import MAX_FRAMES
            from .skeleton_facts import FactsError
            if len(self.frames) > MAX_FRAMES:
                raise refusal(LONG, "VALIDATION")
            try:
                roles = role_map(self.target)[0]
            except FactsError:
                roles = {}
            limbs = ("UpperArm", "LowerArm", "Hand", "UpperLeg", "LowerLeg", "Foot")
            if "Head" not in roles or "Hips" not in roles or any(
                    side + part not in roles for side in ("Left", "Right") for part in limbs):
                raise refusal(SHOT, "VALIDATION")
            self.roles = roles

    def describe(self):
        return {"objects": [self.name], "poses": len(self.times), "start": self.start_frame,
                "last": self.frames[-1], "effects": self.combo["effects"]}

    def _start(self):
        # A scripted submission can follow a driver edit in the same tick. Compare against its evaluated value.
        if self.layer is not None:
            self.layer.update()
        super()._start()

    def _copy_values(self):
        return {}   # Keep unkeyed controls, including custom IK switches, as they are on the rig.

    def _basis(self):
        from . import motion_revision
        metadata = None
        if self.insertion is not None:
            action = self.target.animation_data.action if self.target.animation_data else None
            if action:
                metadata = (action.get(spec.PROPERTY), tuple((m.name, m.frame) for m in action.pose_markers))
        return (motion_revision.rig_print(self.target, skip_action=True, scene=self.scene),
                motion_revision.action_print(self.target), tuple(self.target.location), metadata)

    def _rig_steps(self):
        # Already on this rig. Use its control inputs in place of a retarget or an IK/FK conversion.
        yield

    def _begin(self):
        self.stage = "poses"

    def poll(self):
        if self.stage != "poses":
            return super().poll()
        if getattr(self, "stopping", False) or self._rig_check():
            return None
        if not self.rig_done:
            return {"progress": .01}
        self._start_apply({})
        return {"progress": .02}

    def _apply_steps(self, answer):
        from . import job_motion_apply, motion_combo as poses, motion_layers
        from .motion_steps import scaled
        self.rollback = safety.Rollback(self.target, pose=False, assign=False, owned=self.work.removable_actions)
        try:
            yield from job_motion_apply.refresh_copy(self)
            snapshots = self.captured
            if snapshots is None:
                if not self.target.animation_data or not self.target.animation_data.action:
                    raise refusal(NO_POSES, "VALIDATION", name=self.name)
                reader = self.reader()
                snapshots = []
                for entry in self.combo["poses"]:
                    self.work.scene.frame_set(entry["frame"])
                    snapshots.append(poses.capture(reader, False, source=self.target))
                    yield .2 * len(snapshots) / len(self.times)
            space = poses.parent_space(self.target)
            if len(snapshots) != len(self.times) or any(
                    s.layout != snapshots[0].layout or s.space != space for s in snapshots):
                raise refusal(CHANGED, "VALIDATION")
            if all(s.channels == snapshots[0].channels for s in snapshots[1:]):
                raise refusal(NO_CHANGE, "VALIDATION")
            if self.insertion is None:
                previous = {(c.data_path, c.array_index) for c in motion_layers.playing_curves(self.target)}
                steps = poses.write(self.copy, self.combo, snapshots, previous, self.name)
            else:
                from . import motion_combo_insert
                steps = motion_combo_insert.write(self, snapshots)
            action, count = yield from scaled(steps, .2, .8, len(snapshots[0].channels))
            if self.insertion is None:
                from .motion_ik_contacts import short_steps
                yield from short_steps(self.copy, self.combo, self.times, self.work.fps)
                count = len(motion_layers.base_bag(self.copy).fcurves)
                for i, (frame, _) in enumerate(self.times):
                    action.pose_markers.new("Pose %02d" % (i + 1)).frame = frame
            marks = {m.name: m.frame for m in action.pose_markers}
            action[spec.PROPERTY] = spec.stored(self.combo)
            if self.combo["effects"]:
                from . import motion_combo_fx
                shot = motion_combo_fx.sample(self.copy, self.roles, self.frames, self.work.fps, self.combo,
                                              self.target.matrix_basis.to_3x3().inverted_safe())
                self.shot = yield from scaled(shot, .8, 1., len(self.frames))
            self.ready = {"action": action, "slot": self.copy.animation_data.action_slot, "frames": self.frames,
                          "replacing": True}
            receipt = dict(action=action.name, action_uid=action.session_uid, frames=len(self.frames),
                           sample_count=len(self.frames), strip_duration=max(0, len(self.frames) - 1),
                           seconds=round((len(self.frames) - 1) / self.work.fps, 4), channels=count,
                           markers=marks, start=self.start_frame, last=self.frames[-1], notes=[])
            if self.insertion is not None:
                receipt["inserted"] = self.times[self.insertion[2]][0]
            return receipt
        except Exception as error:
            raise safety.ApplyFailed(error, self.rollback.undo()) from error
