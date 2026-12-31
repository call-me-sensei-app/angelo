# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""IK controls and the IK/FK switch on any humanoid, by role (doc/angelo/rigging.rst, "IK controls").

``add_ik_controls`` finds the limbs by role (``skeleton_roles.map_roles``), never by name, and adds, per arm and leg:

* an **effector**: a non-deforming bone at the hand's or foot's joint, oriented like it, hanging from the bone above
  the hips (or from nothing), never from the hips, so moving the hips leaves planted feet where they are;
* a **pole**: a non-deforming bone off the elbow or knee on the side the limb bends to, or, for a straight limb, by
  the rig's facing (knees forward, elbows back). It hangs from the hips, so knees and elbows follow the body;
* an **IK mechanism**: hidden, non-deforming exact rest copies of the upper and lower bone and of the hand or foot,
  with an IK on the copied hand or foot reaching its head (joints, not tails: an imported rig's tails point
  anywhere) for the effector over the two copies above it, the pole angle measured (``_calibrate_poles``) so a bent limb
  points its elbow or knee at its pole. The copied forearm or shin starts bent by a degree in its own pose: Blender's
  IK can't shorten a perfectly straight chain, and an imported T-pose limb often is one. The deforming upper and lower
  bones follow their copies (Copy Transforms); the hand or foot turns with the effector (Copy Rotation). These three
  are what the switch sets.

A limb whose bones are already driven (constraints or drivers of the rig's own, as in a generated Rigify rig, whose
deforming bones follow its control bones) is refused by name: that rig has its own IK/FK switch.

``set_ik_fk(obj, mode, ends, snap, frame)`` switches limbs between IK and FK through the constraints' influence. With
``snap`` the limb keeps its pose: to FK, the bones take the pose IK gave them; to IK, the effector moves to the hand or
foot and the pole to the side the limb bends. ``bake_ik_fk_range`` samples in a single evaluated pass, writes boundary
guards with ``CONSTANT`` switch keys so frames outside ``[frame_start, frame_end]`` never drift, and flushes all
keyframes in bulk through ``rig_pose_write.Keys``.
"""

import bpy
from bpy.props import BoolProperty, EnumProperty, IntProperty, StringProperty

from . import anim_channels, rig_pose_write
from .game_rig import role_map
from .ik_controls_setup import (  # noqa: F401  (re-exported for callers/tests)
    FOR,
    KIND,
    LIMBS,
    LOWER,
    MARK,
    MAX_BAKE_FRAMES,
    MECHANISM,
    OURS,
    SEED_DEGREES,
    UPPER,
    _about,
    _calibrate_poles,
    _driven,
    _limb_bend_dir,
    _limb_chains,
    _remove,
    _signed_angle,
    _wrap,
    add_ik_controls,
    can_add,
    driven,
    driven_limbs,
    is_bone_hidden,
    limb_states,
    limbs,
    mechanism,
    own_constraints,
    pole_place,
    set_bone_visible,
    switches,
)
from .rig_edit import RigError, explain
from .ui_text import n_, plural_, rpt_

IK_NAME, ROT_NAME, FOLLOW_NAME = "Angelo IK", "Angelo IK Rotation", "Angelo IK Follow"  # i18n: constraint names


def set_ik_control_visibility(obj, ends=None, visible=None):
    """Show or hide Angelo IK effectors and poles in Pose & Edit Mode (or auto-match active IK influence)."""
    chosen = [limb for limb in limbs(obj) if ends is None or limb["end"] in ends]
    updated = 0
    for limb in chosen:
        if visible is None:
            show = any(c.influence > 1e-4 for c in switches(obj, limb))
        else:
            show = bool(visible)
        for name in (limb["effector"], limb["pole"]):
            if name and set_bone_visible(obj, name, show):
                updated += 1
        mech = mechanism(obj, limb) or ()
        for name in mech:
            set_bone_visible(obj, name, False)
    return updated


def _validate_bake_limbs(obj, chosen, mode):
    """Ensure every chosen limb has its switch constraints and required effector/pole controls before writing."""
    for limb in chosen:
        if len(switches(obj, limb)) < 3:
            raise RigError("no_ik")
        if mode == 'IK':
            if not limb.get("effector") or limb["effector"] not in obj.pose.bones:
                raise RigError("no_ik")
            if limb.get("pole") and limb["pole"] not in obj.pose.bones:
                raise RigError("no_ik")


def _write_constant_curves(obj, points_by_path, clear_range=None):
    """Flush ``{(data_path, group): [(frame, value), ...]}`` as ``CONSTANT`` keys into the active channelbag."""
    if not points_by_path:
        return
    bag = anim_channels.absolute_channelbag(obj, ensure=True)
    for (data_path, group), pts in points_by_path.items():
        if not pts:
            continue
        curve = bag.fcurves.find(data_path, index=0)
        if curve is None:
            curve = bag.fcurves.new(data_path, index=0)
            if group and hasattr(bag, "groups"):
                found = bag.groups.get(group) if hasattr(bag.groups, "get") else None
                curve.group = found or bag.groups.new(group)
        if clear_range is not None:
            c0, c1 = clear_range
            to_del = [kp for kp in curve.keyframe_points if c0 < kp.co.x < c1]
            for kp in reversed(to_del):
                curve.keyframe_points.remove(kp, fast=True)
        dedup = {}
        for fr, val in pts:
            dedup[float(fr)] = float(val)
        ordered = sorted(dedup.items())
        kps = curve.keyframe_points
        if not len(kps):
            kps.add(len(ordered))
            co_flat = [v for pair in ordered for v in pair]
            kps.foreach_set("co", co_flat)
            for kp in kps:
                kp.interpolation = 'CONSTANT'
        else:
            for fr, val in ordered:
                kp = kps.insert(fr, val, options={'FAST'})
                kp.interpolation = 'CONSTANT'
        curve.update()


def _clear_interior_bone_keys(obj, bone_names, f0, f1):
    """Remove stale interior keys strictly inside ``(f0, f1)`` when baking with ``step > 1``."""
    bag = anim_channels.absolute_channelbag(obj, ensure=False)
    if bag is None:
        return
    prefixes = tuple('pose.bones["%s"].' % bpy.utils.escape_identifier(n) for n in bone_names)
    for curve in bag.fcurves:
        if curve.data_path.startswith(prefixes):
            to_del = [kp for kp in curve.keyframe_points if f0 < kp.co.x < f1]
            if to_del:
                for kp in reversed(to_del):
                    curve.keyframe_points.remove(kp, fast=True)
                curve.update()


def _action_bounds(obj):
    bag = anim_channels.channelbag(obj, ensure=False)
    if bag is None:
        return None, None
    xs = [kp.co.x for fc in bag.fcurves for kp in fc.keyframe_points]
    if not xs:
        return None, None
    return min(xs), max(xs)


def set_ik_fk(obj, mode, ends=None, snap=True, frame=None, hide_inactive=False):
    """Switch the limbs ending in ``ends`` (default all) to ``mode`` 'IK' or 'FK'; returns the limbs switched."""
    chosen = [limb for limb in limbs(obj) if ends is None or limb["end"] in ends]
    if not chosen:
        raise RigError("no_ik")
    _validate_bake_limbs(obj, chosen, mode)
    bpy.context.view_layer.update()
    visual = {pb.name: pb.matrix.copy() for pb in obj.pose.bones}
    influence = 1.0 if mode == 'IK' else 0.0
    for limb in chosen:
        constraints = switches(obj, limb)
        if snap and mode == 'FK':
            names = (limb["upper"], limb["lower"], limb["end"])
            parent = obj.data.bones[limb["upper"]].parent
            desired = {n: visual[n] for n in names}
            if parent:
                desired[parent.name] = visual[parent.name]
            rig_pose_write.write(obj, desired, frame, keyed=names)
        elif snap:
            from . import ik_soft
            eff_mat, soft_st = ik_soft.inverse_effector_matrix_armature(
                obj, limb, visual[limb["end"]], pose_map=visual,
            )
            if soft_st == "CLAMPED_ASYMPTOTE":
                # Straight FK pose exceeds Soft-IK asymptote: place effector at exact visual end and bypass Soft-IK cleanly.
                eff_mat = visual[limb["end"]].copy()
                eff_pb = obj.pose.bones[limb["effector"]]
                orig_w = float(eff_pb.get(ik_soft.PROP_STRENGTH, 1.0))
                if frame is not None:
                    esc_e = bpy.utils.escape_identifier(limb["effector"])
                    dp_w = f'pose.bones["{esc_e}"]["{ik_soft.PROP_STRENGTH}"]'  # i18n: Blender RNA data_path
                    bag = anim_channels.channelbag(obj, ensure=False)
                    fc_existing = bag.fcurves.find(dp_w, index=0) if bag is not None else None
                    existing_xs = {round(kp.co.x, 3) for kp in fc_existing.keyframe_points} if fc_existing is not None else set()
                    # Guard previous and next frames when unkeyed so CONSTANT 0.0 never retroactively zeroes earlier/later frames.
                    for guard_fr in (int(frame) - 1, int(frame) + 1):
                        if float(guard_fr) not in existing_xs:
                            eff_pb[ik_soft.PROP_STRENGTH] = orig_w
                            eff_pb.keyframe_insert(data_path=f'["{ik_soft.PROP_STRENGTH}"]', frame=guard_fr)
                    eff_pb[ik_soft.PROP_STRENGTH] = 0.0
                    eff_pb.keyframe_insert(data_path=f'["{ik_soft.PROP_STRENGTH}"]', frame=frame)
                    bag = anim_channels.channelbag(obj, ensure=False)
                    if bag is not None:
                        fc = bag.fcurves.find(dp_w, index=0)
                        if fc is not None:
                            touched = {float(int(frame) - 1), float(frame), float(int(frame) + 1)}
                            for kp in fc.keyframe_points:
                                if any(abs(kp.co.x - tx) < 1e-4 for tx in touched):
                                    kp.interpolation = 'CONSTANT'
                            fc.update()
                else:
                    eff_pb[ik_soft.PROP_STRENGTH] = 0.0
            keyed = [limb["effector"]]
            desired = {limb["effector"]: eff_mat}
            if limb.get("pole") and limb["pole"] in obj.pose.bones:
                pole = pole_place(limb, visual, obj.pose.bones[limb["pole"]].matrix)
                desired[limb["pole"]] = pole
                keyed.append(limb["pole"])
            for name in keyed:
                parent = obj.data.bones[name].parent
                if parent:
                    desired[parent.name] = visual[parent.name]
            rig_pose_write.write(obj, desired, frame, keyed=tuple(keyed))
        for constraint in constraints:
            constraint.influence = influence
            if frame is not None:
                constraint.keyframe_insert("influence", frame=frame)
                bag = anim_channels.channelbag(obj, ensure=False)
                if bag is not None:
                    fc = bag.fcurves.find(constraint.path_from_id("influence"), index=0)
                    if fc is not None:
                        for kp in fc.keyframe_points:
                            if abs(kp.co.x - float(frame)) < 1e-4:
                                kp.interpolation = 'CONSTANT'
                        fc.update()
    if hide_inactive:
        set_ik_control_visibility(obj, ends={limb["end"] for limb in chosen}, visible=(mode == 'IK'))
    return [limb["end"] for limb in chosen]


def bake_ik_fk_range(
    obj, mode, frame_start, frame_end, ends=None, scene=None, step=1,
    hide_inactive=False, guard_boundaries=True,
):
    """Bake arms and/or legs between IK and FK across ``frame_start..frame_end`` without drift.

    Uses a single evaluated sample pass (``scene.frame_set``), preserves exterior frames outside
    ``[frame_start, frame_end]`` via ``CONSTANT`` boundary guard keys at ``f0 - 1`` and ``f1 + 1``,
    maintains temporal pole continuity across straight-limb frames, and bulk-flushes all keyframes
    through ``rig_pose_write.Keys``.
    """
    chosen = [limb for limb in limbs(obj) if ends is None or limb["end"] in ends]
    if not chosen:
        raise RigError("no_ik")
    _validate_bake_limbs(obj, chosen, mode)
    scn = scene or bpy.context.scene
    f0, f1 = int(frame_start), int(frame_end)
    if f1 < f0:
        f0, f1 = f1, f0
    st = max(1, int(step))
    frames = list(range(f0, f1 + 1, st))
    if not frames or frames[-1] != f1:
        frames.append(f1)
    if len(frames) > MAX_BAKE_FRAMES:
        raise RigError("range_too_large")

    act_min, act_max = _action_bounds(obj)
    need_left_guard = bool(guard_boundaries) and (
        f0 > int(scn.frame_start) or (act_min is not None and act_min < float(f0))
    )
    need_right_guard = bool(guard_boundaries) and (
        f1 < int(scn.frame_end) or (act_max is not None and act_max > float(f1))
    )

    # Gather only the bones we need to inspect for matrices and boundary recording.
    needed_bones = set()
    target_keyed_bones = set()
    limb_specs = []
    for limb in chosen:
        con_list = [(c, c.path_from_id("influence"), c.id_data.pose.bones[limb["end"]].name) for c in switches(obj, limb)]
        if mode == 'FK':
            keyed = (limb["upper"], limb["lower"], limb["end"])
            parent = obj.data.bones[limb["upper"]].parent
            parents = (parent.name,) if parent else ()
        else:
            keyed_list = [limb["effector"]]
            if limb.get("pole") and limb["pole"] in obj.pose.bones:
                keyed_list.append(limb["pole"])
            keyed = tuple(keyed_list)
            parents = tuple(
                obj.data.bones[n].parent.name
                for n in keyed
                if obj.data.bones[n].parent is not None
            )
        needed_bones.update((limb["upper"], limb["lower"], limb["end"]))
        needed_bones.update(keyed)
        needed_bones.update(parents)
        from . import ik_soft
        s_info = ik_soft.resolve_soft_ik(obj, limb)
        if s_info is not None:
            needed_bones.update((s_info["root"], s_info["gauge"]))
        target_keyed_bones.update(keyed)
        limb_specs.append((limb, keyed, parents, con_list))

    saved_frame = int(scn.frame_current)
    saved_subframe = float(scn.frame_subframe)
    influence = 1.0 if mode == 'IK' else 0.0
    recorder = rig_pose_write.Keys(obj, scale=True)
    infl_points = {}
    soft_strength_trace = {}
    soft_clamped_keys = set()
    soft_bypass_frames = []
    prev_bend = {}
    soft_limbs_by_end = {}
    for limb, _keyed, _parents, _con_list in limb_specs:
        from . import ik_soft
        if ik_soft.resolve_soft_ik(obj, limb) is not None:
            esc_e = bpy.utils.escape_identifier(limb["effector"])
            soft_limbs_by_end[limb["end"]] = (f'pose.bones["{esc_e}"]["{ik_soft.PROP_STRENGTH}"]', limb["effector"])  # i18n: Blender RNA data_path

    # Always sample boundary guards if any limb has Soft-IK installed so bypass keys never leak outside [f0, f1].
    has_any_soft = bool(soft_limbs_by_end) and mode == 'IK'
    need_soft_left = has_any_soft and bool(guard_boundaries) and not need_left_guard
    need_soft_right = has_any_soft and bool(guard_boundaries) and not need_right_guard

    sample_schedule = []
    if need_left_guard or need_soft_left:
        sample_schedule.append((f0 - 1, "GUARD" if need_left_guard else "SOFT_GUARD"))
    for fr in frames:
        sample_schedule.append((fr, "BAKE"))
    if need_right_guard or need_soft_right:
        sample_schedule.append((f1 + 1, "GUARD" if need_right_guard else "SOFT_GUARD"))

    try:
        for fr, kind_step in sample_schedule:
            scn.frame_set(fr)
            pb_map = obj.pose.bones
            if kind_step in ("GUARD", "SOFT_GUARD"):
                if kind_step == "GUARD":
                    # Preserve exact pre-bake local bone channels & switch influences outside [f0, f1].
                    for bname in target_keyed_bones:
                        recorder.record(pb_map[bname], fr)
                    for _limb, _keyed, _parents, con_list in limb_specs:
                        for con, dp, grp in con_list:
                            infl_points.setdefault((dp, grp), []).append((fr, float(con.influence)))
                if has_any_soft:
                    from . import ik_soft
                    for _end_n, (dp_w, eff_n) in soft_limbs_by_end.items():
                        epb = pb_map.get(eff_n)
                        if epb is not None:
                            soft_strength_trace.setdefault((dp_w, eff_n), []).append(
                                (fr, float(epb.get(ik_soft.PROP_STRENGTH, 0.0)))
                            )
                continue

            visual = {bn: pb_map[bn].matrix.copy() for bn in needed_bones if bn in pb_map}
            for limb, keyed, parents, con_list in limb_specs:
                if mode == 'FK':
                    desired = {n: visual[n] for n in keyed}
                    for pn in parents:
                        desired[pn] = visual[pn]
                else:
                    bend_now = _limb_bend_dir(limb, visual)
                    if bend_now is not None:
                        prev_bend[limb["end"]] = bend_now
                    from . import ik_soft
                    eff_mat, soft_st = ik_soft.inverse_effector_matrix_armature(
                        obj, limb, visual[limb["end"]], pose_map=visual,
                    )
                    soft_key = soft_limbs_by_end.get(limb["end"])
                    if soft_st == "CLAMPED_ASYMPTOTE":
                        eff_mat = visual[limb["end"]].copy()
                        if soft_key is None:
                            esc_e = bpy.utils.escape_identifier(limb["effector"])
                            soft_key = (f'pose.bones["{esc_e}"]["{ik_soft.PROP_STRENGTH}"]', limb["effector"])  # i18n: Blender RNA data_path
                        soft_strength_trace.setdefault(soft_key, []).append((fr, 0.0))
                        soft_clamped_keys.add(soft_key)
                        soft_bypass_frames.append(int(fr))
                    elif soft_key is not None:
                        epb = pb_map.get(limb["effector"])
                        cur_w = float(epb.get(ik_soft.PROP_STRENGTH, 0.0)) if epb is not None else 0.0
                        soft_strength_trace.setdefault(soft_key, []).append((fr, cur_w))
                    desired = {limb["effector"]: eff_mat}
                    if limb.get("pole") and limb["pole"] in visual:
                        desired[limb["pole"]] = pole_place(
                            limb, visual, visual[limb["pole"]],
                            fallback_dir=prev_bend.get(limb["end"]),
                        )
                    for pn in parents:
                        desired[pn] = visual[pn]
                rig_pose_write.write(obj, desired, frame=fr, keyed=keyed, keys=recorder)
                for _con, dp, grp in con_list:
                    infl_points.setdefault((dp, grp), []).append((fr, influence))

        if st > 1:
            _clear_interior_bone_keys(obj, target_keyed_bones, f0, f1)
        recorder.flush()
        _write_constant_curves(obj, infl_points, clear_range=(f0, f1) if st > 1 else None)
        soft_bypass_points = {k: pts for k, pts in soft_strength_trace.items() if k in soft_clamped_keys}
        if soft_bypass_points:
            _write_constant_curves(obj, soft_bypass_points, clear_range=None)
    finally:
        scn.frame_set(saved_frame, subframe=saved_subframe)

    if hide_inactive:
        if mode == 'IK':
            set_ik_control_visibility(obj, ends={limb["end"] for limb in chosen}, visible=True)
        elif f0 <= saved_frame <= f1:
            set_ik_control_visibility(obj, ends={limb["end"] for limb in chosen}, visible=False)
        else:
            set_ik_control_visibility(obj, ends={limb["end"] for limb in chosen}, visible=None)
    return {
        "mode": mode,
        "limbs": [limb["end"] for limb in chosen],
        "frames_baked": len(frames),
        "frame_start": f0,
        "frame_end": f1,
        "step": st,
        "guarded_left": need_left_guard,
        "guarded_right": need_right_guard,
        "soft_ik_bypass_frames": sorted(set(soft_bypass_frames)),
    }


class ANGELO_OT_add_ik_controls(bpy.types.Operator):
    bl_idname = "angelo.add_ik_controls"
    bl_label = "Add IK Controls"
    bl_description = "Add hand and foot effectors with elbow and knee poles to a humanoid, found by role"
    bl_options = {'REGISTER', 'UNDO'}

    armature: StringProperty(name="Armature", options={'SKIP_SAVE'})   # Empty: the active object.
    limb: EnumProperty(
        name="Limbs",
        items=(
            ('ALL', "All", "Add IK to arms and legs"),
            ('ARMS', "Arms", "Add IK to arms only (preserves existing PMX leg IK)"),
            ('LEGS', "Legs", "Add IK to legs only"),
            ('AUTO', "Auto (Unconstrained)", "Add IK to all unconstrained limbs automatically"),
        ),
        default='ALL',
    )

    def execute(self, context):
        obj = bpy.data.objects.get(self.armature) or context.active_object
        if not (obj and obj.type == 'ARMATURE'):
            self.report({'ERROR'}, rpt_("Choose an armature"))
            return {'CANCELLED'}
        try:
            count = add_ik_controls(obj, limb=self.limb)
        except RigError as error:
            self.report({'ERROR'}, explain(error))
            return {'CANCELLED'}
        self.report({'INFO'}, plural_(count, "IK controls on {count} limb", "IK controls on {count} limbs"))
        return {'FINISHED'}


class ANGELO_OT_set_ik_fk(bpy.types.Operator):
    bl_idname = "angelo.set_ik_fk"
    bl_label = "Switch IK/FK"
    bl_description = "Switch or range-bake a humanoid's arms and legs between IK and FK, keeping their pose"
    bl_options = {'REGISTER', 'UNDO'}

    armature: StringProperty(name="Armature", options={'SKIP_SAVE'})   # Empty: the active object.
    mode: EnumProperty(name="Mode", items=(('IK', "IK", "Hands and feet follow their effectors"),
                                           ('FK', "FK", "The arm and leg bones are posed directly")), default='IK')
    limb: EnumProperty(name="Limbs", items=(('ALL', "All", ""), ('ARMS', "Arms", ""), ('LEGS', "Legs", "")),
                       default='ALL')
    snap: BoolProperty(name="Keep Pose", default=True)
    key: BoolProperty(name="Key", description="Key the switch at the current frame", default=False)
    bake_range: BoolProperty(name="Bake Frame Range", default=False,
                             description="Bake IK/FK across Start Frame to End Frame while preserving the animation")
    frame_start: IntProperty(name="Start Frame", default=1)
    frame_end: IntProperty(name="End Frame", default=24)
    step: IntProperty(name="Frame Step", default=1, min=1, max=60)
    hide_inactive_ik: BoolProperty(name="Hide Inactive IK Controls", default=False,
                                   description="Hide IK effector and pole controls while limbs are in FK")

    def invoke(self, context, event):
        obj = bpy.data.objects.get(self.armature) or context.active_object
        if not self.properties.is_property_set("frame_start") or not self.properties.is_property_set("frame_end"):
            a0, a1 = _action_bounds(obj) if (obj and obj.type == 'ARMATURE') else (None, None)
            if not self.properties.is_property_set("frame_start"):
                self.frame_start = int(round(a0)) if a0 is not None else int(context.scene.frame_start)
            if not self.properties.is_property_set("frame_end"):
                self.frame_end = int(round(a1)) if a1 is not None else int(context.scene.frame_end)
        return self.execute(context)

    def execute(self, context):
        obj = bpy.data.objects.get(self.armature) or context.active_object
        if not (obj and obj.type == 'ARMATURE'):
            self.report({'ERROR'}, rpt_("Choose an armature"))
            return {'CANCELLED'}
        try:
            ends = None
            if self.limb != 'ALL':
                roles, _, _ = role_map(obj)
                part = "Hand" if self.limb == 'ARMS' else "Foot"
                ends = {roles.get(side + part) for side in ("Left", "Right")} - {None}
            if self.bake_range:
                res = bake_ik_fk_range(
                    obj, self.mode, self.frame_start, self.frame_end, ends=ends,
                    scene=context.scene, step=self.step, hide_inactive=self.hide_inactive_ik,
                )
                n_limbs = len(res["limbs"])
                self.report({'INFO'}, plural_(
                    res["frames_baked"],
                    "Baked {limbs} to {mode} across {count} frame",
                    "Baked {limbs} to {mode} across {count} frames",
                    limbs=plural_(n_limbs, "{count} limb", "{count} limbs"),
                    mode=self.mode,
                ))
                return {'FINISHED'}
            switched = set_ik_fk(
                obj, self.mode, ends, self.snap,
                context.scene.frame_current if self.key else None,
                hide_inactive=self.hide_inactive_ik,
            )
        except RigError as error:
            self.report({'ERROR'}, explain(error))
            return {'CANCELLED'}
        self.report({'INFO'}, plural_(len(switched), "{count} limb in {mode}", "{count} limbs in {mode}",
                                      mode=self.mode))
        return {'FINISHED'}


CLASSES = (ANGELO_OT_add_ik_controls, ANGELO_OT_set_ik_fk)


MENU_IDS = ("rig_ik_controls", "rig_ik_fk")   # The Rig group's rows (chat_destinations.RIG_GROUP).


def register():
    from . import chat_destinations
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    menu = (   # The chat bar's + menu (chat_destinations.RIG_GROUP).
        chat_destinations.Feature(
            "rig_ik_controls", n_("IK controls"), n_("Hand and foot effectors with elbow and knee poles, by role"),
            glyph="rig_ik", order=51, operator="angelo.add_ik_controls", owner="ik_controls", opens="done"),
        chat_destinations.Feature(
            "rig_ik_fk", n_("Switch IK/FK"), n_("Arms and legs between IK and FK, keeping their pose"),
            glyph="rig_ik_fk", order=52, operator="angelo.set_ik_fk", owner="ik_controls", opens="done"))
    for item in menu:
        chat_destinations.register(item)


def unregister():
    from . import chat_destinations
    for feature_id in MENU_IDS:
        chat_destinations.unregister(feature_id)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
