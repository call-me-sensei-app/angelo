# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pose blending and pose-slide take a curve by what it writes, never by its name or a stored index
(release-after-2.2.0 backlog, "Malformed F-Curve indices: behaviour follow-ups" (c) and (d)):

* Blending a pose (Pose.blend_pose_from_action) takes the rotation path only for Blender's own rotation of a pose bone:
  an add-on's same-size property whose name looks like a rotation (``rotation_custom_euler``) blends as itself and never
  writes the bone's rotation.
* Pose-slide counts a curve only when it writes a component of its property: a curve at an array index the rotation
  doesn't have neither marks the rotation as animated nor slides it.
* Pose Library Auto Key never resolves a path on a bone the blend skipped (resolving allocates an add-on's group).
  Cancel's exact restore of nested add-on groups is pinned by the PoseTest GTests.

Known 2.3.0 limits:
* Breakdown doesn't slide add-on scalar/vector properties; key them directly.
* RNA probe stale-schema repair: ``animrig::rna_path_writes_component_write_free`` uses
  ``RNA_property_pointer_get_never_create`` -> ``rna_idproperty_check`` (``rna_access.cc``), which still frees an
  incompatible stored IDProperty if a stored scalar was re-registered as a ``PointerProperty`` and probed before
  evaluation repaired its backing.
* RNA probe temporary ancestor allocation: traversing three or more instantiated nested ``PointerProperty`` groups
  exceeds ``PointerRNA::ancestors``' two inline slots (``RNA_types.hh``) and allocates a temporary heap buffer (freed
  on return; unset groups take the schema-only branch and stay unmaterialized).
* Modal pose-slide previous/next selection: ``pose.propagate`` uses ``pose_propagate_subjects_get`` (``PROPAGATE``
  mode), whereas modal pose-slide invoke (``pose_slide_invoke_common``) uses ``slide_subjects_get`` (``SLIDE`` mode).
  Modal previous/next frame selection via ``pose_slide_invoke_common`` is not covered by these background fixtures.
* Inherited Propagate 0.01-frame tolerance: ``find_next_key`` and ``insert_vert_fcurve`` use
  ``BEZT_BINARYSEARCH_THRESH`` (0.01 frames, ``BKE_fcurve.hh``). With target-source keys at 0, 5.005, and 10,
  ``NEXT_KEY`` at frame 5 can treat 5.005 as the current key and jump to 10; if 5.005 is the chosen target,
  insertion can overwrite a receiver key at 4.999.

Run from the repository root (the runner gives an isolated profile, receipt and log checks):
python3 tests/python/angelo_agent/run_native_suites.py --binary <Angelo executable> \
    --include test_blender_pose_fcurve_dispatch
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-pose-fcurve-dispatch-qa"))
OUT.mkdir(parents=True, exist_ok=True)
checks, details = {}, {}
BONE = "bone"


def case(function):
    try:
        checks[function.__name__] = bool(function())
    except Exception:   # noqa: BLE001 - a crashed case is a failed case, with its traceback in the report.
        checks[function.__name__] = False
        details[function.__name__] = traceback.format_exc()[-1500:]
    return function


def posed_rig(rotation_mode, others=()):
    bpy.ops.wm.read_homefile(use_factory_startup=True)
    armature = bpy.data.armatures.new("Rig")
    rig = bpy.data.objects.new("Rig", armature)
    bpy.context.scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    for name in (BONE, *others):
        armature.edit_bones.new(name).tail = (0, 0, 1)
    bpy.ops.object.mode_set(mode='POSE')
    for other in others:
        rig.pose.bones[other].select = False
    bone = rig.pose.bones[BONE]
    bone.rotation_mode = rotation_mode
    bone.select = True
    return rig, bone


def curve(action, slot, path, index, keys):
    bag = action.layers[0].strips[0].channelbag(slot, ensure=True)
    fcurve = bag.fcurves.new(path, index=index)
    for frame, value in keys:
        fcurve.keyframe_points.insert(frame, value)
    return fcurve


def view3d():
    context = bpy.context.copy()
    for area in bpy.context.window.screen.areas:
        if area.type == 'VIEW_3D':
            context["area"], context["space"] = area, area.spaces.active
            break
    return context


@case
def an_addon_property_named_like_a_rotation_blends_as_itself():
    """(c): rotation_custom_euler (float[3] on PoseBone) used to take the rotation path; on a quaternion bone the
    conversion branch then wrote the bone's own rotation from the add-on property's curves."""
    bpy.types.PoseBone.rotation_custom_euler = bpy.props.FloatVectorProperty(size=3)
    try:
        rig, bone = posed_rig('QUATERNION')
        pose = bpy.data.actions.new("Pose")
        layer = pose.layers.new("Layer")
        layer.strips.new(type='KEYFRAME')
        slot = pose.slots.new('OBJECT', rig.name)
        path = 'pose.bones["%s"].rotation_custom_euler' % BONE
        for index, value in enumerate((1.0, 0.5, 0.25)):
            curve(pose, slot, path, index, ((1, value),))
        bone.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        rig.pose.blend_pose_from_action(pose, blend_factor=1.0, evaluation_time=1.0)
        details["addon_property"] = {"rotation": tuple(bone.rotation_quaternion),
                                     "custom": tuple(bone.rotation_custom_euler)}
        return (tuple(round(v, 5) for v in bone.rotation_quaternion) == (1.0, 0.0, 0.0, 0.0)
                and tuple(round(v, 5) for v in bone.rotation_custom_euler) == (1.0, 0.5, 0.25))
    finally:
        del bpy.types.PoseBone.rotation_custom_euler


@case
def the_bones_own_rotation_still_blends_as_a_rotation():
    """Held-out control: a real rotation_euler curve on a quaternion bone still converts and blends."""
    rig, bone = posed_rig('QUATERNION')
    pose = bpy.data.actions.new("Turn")
    pose.layers.new("Layer").strips.new(type='KEYFRAME')
    slot = pose.slots.new('OBJECT', rig.name)
    for index, value in enumerate((0.0, 0.0, 1.0)):
        curve(pose, slot, 'pose.bones["%s"].rotation_euler' % BONE, index, ((1, value),))
    rig.pose.blend_pose_from_action(pose, blend_factor=1.0, evaluation_time=1.0)
    details["own_rotation"] = tuple(bone.rotation_quaternion)
    return abs(bone.rotation_quaternion[0] - 0.87758) < 1e-3 and abs(bone.rotation_quaternion[3] - 0.47943) < 1e-3


@case
def a_curve_at_an_index_the_rotation_lacks_does_not_mark_it_animated():
    """(d): a quaternion curve at index 7 set the rotation flag, so Breakdown wrote the bone's unkeyed rotation
    (normalised) although nothing animates it."""
    rig, bone = posed_rig('QUATERNION')
    scene = bpy.context.scene
    for frame, value in ((0, 1.0), (10, 2.0)):
        scene.frame_set(frame)
        bone.location = (value, value, value)
        bone.keyframe_insert("location")
    data = rig.animation_data
    curve(data.action, data.action_slot, 'pose.bones["%s"].rotation_quaternion' % BONE, 7, ((4, 1.0), (6, 0.5)))
    scene.frame_set(5)
    bone.rotation_quaternion = (2.0, 0.0, 0.0, 0.0)   # Unkeyed and not of unit length: only a write normalises it.
    with bpy.context.temp_override(**view3d()):
        bpy.ops.pose.breakdown(factor=0.5, prev_frame=0, next_frame=10)
    details["malformed_index"] = {"rotation": tuple(bone.rotation_quaternion), "location": tuple(bone.location)}
    return (tuple(round(v, 5) for v in bone.rotation_quaternion) == (2.0, 0.0, 0.0, 0.0)
            and abs(bone.location[0] - 1.5) < 1e-3)


@case
def a_valid_rotation_curve_still_slides():
    """Held-out control for (d): the same breakdown with a quaternion curve at a real index slides the rotation."""
    rig, bone = posed_rig('QUATERNION')
    scene = bpy.context.scene
    for frame, angle in ((0, 0.0), (10, 1.0)):
        scene.frame_set(frame)
        bone.rotation_quaternion = (1.0, 0.0, 0.0, angle)
        bone.keyframe_insert("rotation_quaternion")
    scene.frame_set(5)
    bone.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
    with bpy.context.temp_override(**view3d()):
        bpy.ops.pose.breakdown(factor=1.0, prev_frame=0, next_frame=10)
    details["valid_slide"] = tuple(bone.rotation_quaternion)
    return abs(bone.rotation_quaternion[3]) > 0.1


@case
def a_selection_with_only_malformed_curves_keeps_its_selection():
    """r1 MUST 1: the selected bone's only curve is malformed, so it has no subject; pose-slide then fell back to every
    visible bone and Breakdown moved an unselected bone with valid keys."""
    rig, bone = posed_rig('QUATERNION', others=("other",))
    other = rig.pose.bones["other"]
    scene = bpy.context.scene
    for frame, value in ((0, 1.0), (10, 2.0)):
        scene.frame_set(frame)
        other.location = (value, value, value)
        other.keyframe_insert("location")
    data = rig.animation_data
    curve(data.action, data.action_slot, 'pose.bones["%s"].rotation_quaternion' % BONE, 7, ((4, 1.0),))
    scene.frame_set(5)
    other.location = (7.0, 7.0, 7.0)   # Unkeyed: a breakdown of this bone would overwrite it.
    with bpy.context.temp_override(**view3d()):
        bpy.ops.pose.breakdown(factor=0.5, prev_frame=0, next_frame=10)
    details["selection_kept"] = {"other": tuple(other.location), "selected": [b.name for b in rig.pose.bones if b.select]}
    return tuple(round(v, 5) for v in other.location) == (7.0, 7.0, 7.0)


@case
def a_scalar_custom_property_at_a_nonzero_index_still_slides():
    """Held-out control for (d): a single value takes its curve whatever the stored index (the evaluation rule)."""
    rig, bone = posed_rig('XYZ')
    bone["weight"] = 0.0
    scene = bpy.context.scene
    data = rig.animation_data_create()
    data.action = bpy.data.actions.new("Weights")
    layer = data.action.layers.new("Layer")
    layer.strips.new(type='KEYFRAME')
    data.action_slot = data.action.slots.new('OBJECT', rig.name)
    curve(data.action, data.action_slot, 'pose.bones["%s"]["weight"]' % BONE, 3, ((0, 0.0), (10, 1.0)))
    scene.frame_set(5)
    bone["weight"] = 0.9   # Unkeyed: Breakdown at 1.0 writes the next key's value.
    with bpy.context.temp_override(**view3d()):
        bpy.ops.pose.breakdown(factor=1.0, prev_frame=0, next_frame=10)
    details["scalar_index"] = bone["weight"]
    return abs(bone["weight"] - 1.0) < 1e-4


@case
def pose_library_auto_key_creates_nothing_on_an_unselected_bone():
    """r2 MUST 2: Pose Library Auto Key resolved every curve's path before its selection check, and resolving
    ``other.qa_settings.gain`` allocates the add-on's group: an unselected bone the blend skipped gained stored data.
    Control: the selected bone is blended and keyed."""
    class QASettings(bpy.types.PropertyGroup):
        gain: bpy.props.FloatProperty()
    bpy.utils.register_class(QASettings)
    bpy.types.PoseBone.qa_settings = bpy.props.PointerProperty(type=QASettings)
    prev_available = bpy.context.preferences.edit.use_keyframe_insert_available
    try:
        rig, bone = posed_rig('QUATERNION', others=("other",))
        other = rig.pose.bones["other"]
        pose = bpy.data.actions.new("QA Pose")
        pose.layers.new("Layer").strips.new(type='KEYFRAME')
        slot = pose.slots.new('OBJECT', rig.name)
        for name in (BONE, "other"):
            for index in range(3):
                curve(pose, slot, 'pose.bones["%s"].location' % name, index, ((1, 1.0),))
            curve(pose, slot, 'pose.bones["%s"].qa_settings.gain' % name, 0, ((1, 0.5),))
        pose.asset_mark()
        scene = bpy.context.scene
        scene.tool_settings.use_keyframe_insert_auto = True
        # Factory preferences enable "Only Insert Available" (AUTOKEY_FLAG_INSERTAVAILABLE), which skips creating
        # new F-Curves on an unkeyed rig; disable it so Auto Key permits new keys on the selected bone.
        bpy.context.preferences.edit.use_keyframe_insert_available = False

        def stored(pose_bone):
            group = pose_bone.bl_system_properties_get()
            return group is not None and "qa_settings" in group.keys()
        before = stored(other)
        with bpy.context.temp_override(**view3d()):
            result = bpy.ops.poselib.apply_pose_asset(
                asset_library_type='LOCAL', asset_library_identifier="",
                relative_asset_identifier="Action/QA Pose", blend_factor=1.0)
        data = rig.animation_data
        bag = data.action.layers[0].strips[0].channelbag(data.action_slot) if data and data.action else None
        keyed = sorted({c.data_path for c in bag.fcurves}) if bag else []
        details["autokey_unselected"] = {"result": sorted(result), "before": before, "after": stored(other),
                                         "location": tuple(bone.location), "gain": bone.qa_settings.gain,
                                         "keyed": keyed}
        return (result == {'FINISHED'} and not before and not stored(other)
                and tuple(round(v, 5) for v in bone.location) == (1.0, 1.0, 1.0)
                and abs(bone.qa_settings.gain - 0.5) < 1e-4
                and any(path.startswith('pose.bones["%s"]' % BONE) for path in keyed)
                and not any(path.startswith('pose.bones["other"]') for path in keyed))
    finally:
        bpy.context.preferences.edit.use_keyframe_insert_available = prev_available
        del bpy.types.PoseBone.qa_settings
        bpy.utils.unregister_class(QASettings)


@case
def pose_backup_restore_clears_nested_addon_properties_across_previews():
    """r2 MUST 1 (live RNA): repeated partial blends into unset properties inside existing nested PropertyGroups
    must not leak preview values into subsequent previews or survive Cancel (backup_restore)."""
    class QAInner(bpy.types.PropertyGroup):
        keep: bpy.props.FloatProperty(default=0.0)
        val: bpy.props.FloatProperty(default=0.0)

    class QANestedSettings(bpy.types.PropertyGroup):
        bias: bpy.props.FloatProperty(default=0.0)
        gain: bpy.props.FloatProperty(default=0.0)
        inner: bpy.props.PointerProperty(type=QAInner)

    bpy.utils.register_class(QAInner)
    bpy.utils.register_class(QANestedSettings)
    bpy.types.PoseBone.qa_nested = bpy.props.PointerProperty(type=QANestedSettings)
    try:
        rig, bone = posed_rig('QUATERNION')
        # Pre-populate one sibling in each level so both groups already exist while gain/val remain unset.
        bone.qa_nested.bias = 1.0
        bone.qa_nested.inner.keep = 2.0
        pose = bpy.data.actions.new("Nested Pose")
        pose.layers.new("Layer").strips.new(type='KEYFRAME')
        slot = pose.slots.new('OBJECT', rig.name)
        curve(pose, slot, 'pose.bones["%s"].qa_nested.gain' % BONE, 0, ((1, 10.0),))
        curve(pose, slot, 'pose.bones["%s"].qa_nested.inner.val' % BONE, 0, ((1, 8.0),))

        rig.pose.backup_create(pose)
        # Preview 1 at 50%: materializes gain=5.0, inner.val=4.0.
        rig.pose.blend_pose_from_action(pose, blend_factor=0.5, evaluation_time=1.0)
        preview1 = (bone.qa_nested.gain, bone.qa_nested.inner.val)
        # Restore before Preview 2 at 25%: must blend from unset defaults (0.0), giving 2.5 & 2.0 (not 6.25 & 5.0).
        rig.pose.backup_restore()
        rig.pose.blend_pose_from_action(pose, blend_factor=0.25, evaluation_time=1.0)
        preview2 = (bone.qa_nested.gain, bone.qa_nested.inner.val)
        # Cancel: restore again and verify gain/val are unset while bias/keep remain intact.
        rig.pose.backup_restore()
        rig.pose.backup_clear()
        after_cancel = {
            "gain_set": bone.qa_nested.is_property_set("gain"),
            "val_set": bone.qa_nested.inner.is_property_set("val"),
            "bias": bone.qa_nested.bias,
            "keep": bone.qa_nested.inner.keep,
        }
        details["nested_restore"] = {"preview1": preview1, "preview2": preview2, "after_cancel": after_cancel}
        return (abs(preview1[0] - 5.0) < 1e-4 and abs(preview1[1] - 4.0) < 1e-4
                and abs(preview2[0] - 2.5) < 1e-4 and abs(preview2[1] - 2.0) < 1e-4
                and not after_cancel["gain_set"] and not after_cancel["val_set"]
                and abs(after_cancel["bias"] - 1.0) < 1e-4 and abs(after_cancel["keep"] - 2.0) < 1e-4)
    finally:
        del bpy.types.PoseBone.qa_nested
        bpy.utils.unregister_class(QANestedSettings)
        bpy.utils.unregister_class(QAInner)


@case
def unrelated_constraint_curves_keep_slide_fallback_consistent():
    """r2 SHOULD 1: a selected bone whose sole curve targets a constraint influence (not a pose-slide candidate)
    behaves identically whether the constraint exists or is missing — falling back to visible bones as in R3."""
    results = {}
    for variant, create_constraint in (("existing", True), ("missing", False)):
        rig, bone = posed_rig('QUATERNION', others=("other",))
        other = rig.pose.bones["other"]
        if create_constraint:
            con = bone.constraints.new('COPY_LOCATION')
            con.name = "TargetCon"
        scene = bpy.context.scene
        for frame, value in ((0, 1.0), (10, 2.0)):
            scene.frame_set(frame)
            other.location = (value, value, value)
            other.keyframe_insert("location")
        data = rig.animation_data
        curve(data.action, data.action_slot,
              'pose.bones["%s"].constraints["TargetCon"].influence' % BONE, 0, ((0, 0.0), (10, 1.0)))
        scene.frame_set(5)
        other.location = (7.0, 7.0, 7.0)
        with bpy.context.temp_override(**view3d()):
            bpy.ops.pose.breakdown(factor=0.5, prev_frame=0, next_frame=10)
        results[variant] = tuple(round(v, 5) for v in other.location)
    details["constraint_fallback"] = results
    return results["existing"] == (1.5, 1.5, 1.5) and results["missing"] == (1.5, 1.5, 1.5)


@case
def in_range_custom_property_array_still_slides():
    """r2 SHOULD 2 control: an in-range custom-property array component still slides without disturbing siblings."""
    rig, bone = posed_rig('XYZ')
    bone["weights"] = [0.2, 0.0, 0.8]
    scene = bpy.context.scene
    data = rig.animation_data_create()
    data.action = bpy.data.actions.new("ArrayWeights")
    data.action.layers.new("Layer").strips.new(type='KEYFRAME')
    data.action_slot = data.action.slots.new('OBJECT', rig.name)
    curve(data.action, data.action_slot, 'pose.bones["%s"]["weights"]' % BONE, 1, ((0, 0.0), (10, 1.0)))
    scene.frame_set(5)
    bone["weights"][1] = 0.9
    with bpy.context.temp_override(**view3d()):
        bpy.ops.pose.breakdown(factor=1.0, prev_frame=0, next_frame=10)
    values = [round(v, 4) for v in bone["weights"]]
    details["array_control"] = values
    return values == [0.2, 1.0, 0.8]


@case
def malformed_curve_keys_do_not_hijack_neighbor_search():
    """r2 SHOULD 2: with valid location keys at 0 (1.0) and 10 (2.0) and malformed rotation_quaternion[7] keys at
    4 and 6, ``pose.propagate(mode='NEXT_KEY')`` at frame 5 (which reads ``pose_propagate_subjects_get``'s
    ``PROPAGATE``-mode ``slide_subject.fcurves``) must choose frame 10 (writing frame 5's evaluated 1.5 there)
    and never insert a key at frame 6. Coverage limit: modal pose-slide previous/next selection
    (``pose_slide_invoke_common``) uses ``slide_subjects_get`` (``SLIDE`` mode) and is not covered here."""
    rig, bone = posed_rig('QUATERNION')
    scene = bpy.context.scene
    for frame, value in ((0, 1.0), (10, 2.0)):
        scene.frame_set(frame)
        bone.location = (value, value, value)
        bone.keyframe_insert("location")
    data = rig.animation_data
    curve(data.action, data.action_slot, 'pose.bones["%s"].rotation_quaternion' % BONE, 7, ((4, 1.0), (6, 0.5)))
    scene.frame_set(5)
    with bpy.context.temp_override(**view3d()):
        result = bpy.ops.pose.propagate(mode='NEXT_KEY')
    bag = data.action.layers[0].strips[0].channelbag(data.action_slot)
    loc_x = next(c for c in bag.fcurves if c.data_path == 'pose.bones["%s"].location' % BONE and c.array_index == 0)
    frames_values = {round(kp.co.x, 3): round(kp.co.y, 3) for kp in loc_x.keyframe_points}
    details["neighbor_search"] = {"result": sorted(result), "loc_x": frames_values}
    return result == {'FINISHED'} and 6.0 not in frames_values and frames_values.get(10.0) == 1.5


@case
def pose_library_auto_key_skips_hidden_collection_bone_even_when_all_selected():
    """r2 MUST 1 (re-review): selecting every bone then hiding a bone collection preserves the hidden bone's raw
    POSE_SELECTED flag. Blending checks visibility and skips the hidden bone; Auto Key must match that effective
    per-rig selection so it neither allocates the hidden bone's unset PointerProperty group nor keys it."""
    class QAHiddenSettings(bpy.types.PropertyGroup):
        gain: bpy.props.FloatProperty()
    bpy.utils.register_class(QAHiddenSettings)
    bpy.types.PoseBone.qa_hidden_settings = bpy.props.PointerProperty(type=QAHiddenSettings)
    prev_available = bpy.context.preferences.edit.use_keyframe_insert_available
    try:
        rig, bone = posed_rig('QUATERNION', others=("other",))
        other = rig.pose.bones["other"]
        # Select every bone, place `other` exclusively in a hidden collection (preserving raw select flag).
        hidden_col = rig.data.collections.new("HiddenCol")
        hidden_col.assign(other)
        for existing in list(other.bone.collections):
            if existing != hidden_col:
                existing.unassign(other)
        bone.select = True
        other.select = True
        hidden_col.is_visible = False

        pose = bpy.data.actions.new("Hidden Col Pose")
        pose.layers.new("Layer").strips.new(type='KEYFRAME')
        slot = pose.slots.new('OBJECT', rig.name)
        for name in (BONE, "other"):
            for index in range(3):
                curve(pose, slot, 'pose.bones["%s"].location' % name, index, ((1, 1.0),))
            curve(pose, slot, 'pose.bones["%s"].qa_hidden_settings.gain' % name, 0, ((1, 0.5),))
        pose.asset_mark()
        scene = bpy.context.scene
        scene.tool_settings.use_keyframe_insert_auto = True
        bpy.context.preferences.edit.use_keyframe_insert_available = False

        def stored(pose_bone):
            group = pose_bone.bl_system_properties_get()
            return group is not None and "qa_hidden_settings" in group.keys()

        before = stored(other)
        raw_selected_both = bool(bone.select and other.select)
        with bpy.context.temp_override(**view3d()):
            result = bpy.ops.poselib.apply_pose_asset(
                asset_library_type='LOCAL', asset_library_identifier="",
                relative_asset_identifier="Action/Hidden Col Pose", blend_factor=1.0)
        data = rig.animation_data
        bag = data.action.layers[0].strips[0].channelbag(data.action_slot) if data and data.action else None
        keyed = sorted({c.data_path for c in bag.fcurves}) if bag else []
        details["autokey_hidden_collection"] = {
            "result": sorted(result),
            "raw_selected_both": raw_selected_both,
            "before": before,
            "after": stored(other),
            "other_location": tuple(other.location),
            "bone_location": tuple(bone.location),
            "keyed": keyed,
        }
        return (result == {'FINISHED'} and raw_selected_both and not before and not stored(other)
                and tuple(round(v, 5) for v in other.location) == (0.0, 0.0, 0.0)
                and tuple(round(v, 5) for v in bone.location) == (1.0, 1.0, 1.0)
                and abs(bone.qa_hidden_settings.gain - 0.5) < 1e-4
                and any(path.startswith('pose.bones["%s"]' % BONE) for path in keyed)
                and not any(path.startswith('pose.bones["other"]') for path in keyed))
    finally:
        bpy.context.preferences.edit.use_keyframe_insert_available = prev_available
        del bpy.types.PoseBone.qa_hidden_settings
        bpy.utils.unregister_class(QAHiddenSettings)


@case
def pose_library_auto_key_skips_muted_disabled_and_empty_curves():
    """r2 MUST 2 (re-review): Pose Library Auto Key shares pose blending's curve eligibility check, so muted curves,
    muted channel groups, disabled curves, and empty curves on selected bones neither allocate unset PointerProperty
    groups nor insert transform keys."""
    class QAMutedSettings(bpy.types.PropertyGroup):
        gain: bpy.props.FloatProperty()
    bpy.utils.register_class(QAMutedSettings)
    bpy.types.PoseBone.qa_muted_settings = bpy.props.PointerProperty(type=QAMutedSettings)
    prev_available = bpy.context.preferences.edit.use_keyframe_insert_available
    skipped_names = ("muted_curve", "muted_group", "disabled_curve", "empty_curve")
    try:
        rig, bone = posed_rig('QUATERNION', others=skipped_names)
        for name in skipped_names:
            rig.pose.bones[name].select = True

        pose = bpy.data.actions.new("Skipped Curves Pose")
        pose.layers.new("Layer").strips.new(type='KEYFRAME')
        slot = pose.slots.new('OBJECT', rig.name)
        bag = pose.layers[0].strips[0].channelbag(slot, ensure=True)

        # Control bone: valid location + settings curves.
        for index in range(3):
            curve(pose, slot, 'pose.bones["%s"].location' % BONE, index, ((1, 1.0),))
        curve(pose, slot, 'pose.bones["%s"].qa_muted_settings.gain' % BONE, 0, ((1, 0.5),))

        # 1. Muted curve.
        fc_muted = curve(pose, slot, 'pose.bones["muted_curve"].qa_muted_settings.gain', 0, ((1, 0.5),))
        fc_muted.mute = True
        # 2. Curve in a muted channel group.
        fc_grp = curve(pose, slot, 'pose.bones["muted_group"].qa_muted_settings.gain', 0, ((1, 0.5),))
        muted_group = bag.groups.new("MutedGrp")
        fc_grp.group = muted_group
        muted_group.mute = True
        # 3. Disabled curve (FCURVE_DISABLED via is_valid = False).
        fc_disabled = curve(pose, slot, 'pose.bones["disabled_curve"].qa_muted_settings.gain', 0, ((1, 0.5),))
        fc_disabled.is_valid = False
        # 4. Empty curve (0 keyframes).
        curve(pose, slot, 'pose.bones["empty_curve"].qa_muted_settings.gain', 0, ())

        pose.asset_mark()
        scene = bpy.context.scene
        scene.tool_settings.use_keyframe_insert_auto = True
        bpy.context.preferences.edit.use_keyframe_insert_available = False

        def stored(pose_bone):
            group = pose_bone.bl_system_properties_get()
            return group is not None and "qa_muted_settings" in group.keys()

        with bpy.context.temp_override(**view3d()):
            result = bpy.ops.poselib.apply_pose_asset(
                asset_library_type='LOCAL', asset_library_identifier="",
                relative_asset_identifier="Action/Skipped Curves Pose", blend_factor=1.0)

        data = rig.animation_data
        out_bag = data.action.layers[0].strips[0].channelbag(data.action_slot) if data and data.action else None
        keyed = sorted({c.data_path for c in out_bag.fcurves}) if out_bag else []
        stored_after = {name: stored(rig.pose.bones[name]) for name in skipped_names}
        keyed_skipped = {name: any(p.startswith('pose.bones["%s"]' % name) for p in keyed) for name in skipped_names}
        details["autokey_skipped_curves"] = {
            "result": sorted(result),
            "stored_after": stored_after,
            "keyed_skipped": keyed_skipped,
            "keyed": keyed,
        }
        return (result == {'FINISHED'}
                and not any(stored_after.values())
                and not any(keyed_skipped.values())
                and any(path.startswith('pose.bones["%s"]' % BONE) for path in keyed))
    finally:
        bpy.context.preferences.edit.use_keyframe_insert_available = prev_available
        del bpy.types.PoseBone.qa_muted_settings
        bpy.utils.unregister_class(QAMutedSettings)


@case
def pose_library_auto_key_skips_bone_with_only_malformed_curve():
    """r2 SHOULD 1 (re-review): a selected bone whose sole pose-asset curve has an out-of-range array index gains no
    Auto Key keyframes even when new keys are permitted, while a valid control bone does."""
    prev_available = bpy.context.preferences.edit.use_keyframe_insert_available
    try:
        rig, bone = posed_rig('QUATERNION', others=("malformed",))
        malformed = rig.pose.bones["malformed"]
        malformed.rotation_mode = 'QUATERNION'
        malformed.select = True

        pose = bpy.data.actions.new("Malformed Only Pose")
        pose.layers.new("Layer").strips.new(type='KEYFRAME')
        slot = pose.slots.new('OBJECT', rig.name)
        for index in range(3):
            curve(pose, slot, 'pose.bones["%s"].location' % BONE, index, ((1, 1.0),))
        curve(pose, slot, 'pose.bones["malformed"].rotation_quaternion', 7, ((1, 1.0),))
        pose.asset_mark()

        scene = bpy.context.scene
        scene.tool_settings.use_keyframe_insert_auto = True
        bpy.context.preferences.edit.use_keyframe_insert_available = False

        with bpy.context.temp_override(**view3d()):
            result = bpy.ops.poselib.apply_pose_asset(
                asset_library_type='LOCAL', asset_library_identifier="",
                relative_asset_identifier="Action/Malformed Only Pose", blend_factor=1.0)
        data = rig.animation_data
        bag = data.action.layers[0].strips[0].channelbag(data.action_slot) if data and data.action else None
        keyed = sorted({c.data_path for c in bag.fcurves}) if bag else []
        details["autokey_malformed_only"] = {"result": sorted(result), "keyed": keyed}
        return (result == {'FINISHED'}
                and any(path.startswith('pose.bones["%s"]' % BONE) for path in keyed)
                and not any(path.startswith('pose.bones["malformed"]') for path in keyed))
    finally:
        bpy.context.preferences.edit.use_keyframe_insert_available = prev_available


@case
def breakdown_ignores_addon_bbone_settings_and_nested_custom_paths():
    """r2 MUST 3 (re-review): pose-slide must only classify the exact 10 B-Bone properties it snapshots (never an
    add-on's ``bbone_settings`` group) and must validate direct custom properties write-free without resolving nested
    ``["target"].*`` paths into another ID's PointerProperty. Positive control: real ``bbone_easein`` still slides."""
    class QABBoneSettings(bpy.types.PropertyGroup):
        gain: bpy.props.FloatProperty()

    class QAObjSettings(bpy.types.PropertyGroup):
        gain: bpy.props.FloatProperty()

    bpy.utils.register_class(QABBoneSettings)
    bpy.utils.register_class(QAObjSettings)
    bpy.types.PoseBone.bbone_settings = bpy.props.PointerProperty(type=QABBoneSettings)
    bpy.types.Object.qa_obj_settings = bpy.props.PointerProperty(type=QAObjSettings)
    try:
        rig, bone = posed_rig('QUATERNION')
        helper = bpy.data.objects.new("QAHelper", None)
        bpy.context.scene.collection.objects.link(helper)
        bone["target"] = helper

        scene = bpy.context.scene
        for frame, val in ((0, 1.0), (10, 2.0)):
            scene.frame_set(frame)
            bone.location = (val, val, val)
            bone.keyframe_insert("location")
        data = rig.animation_data
        # Muted curves prevent timeline evaluation from allocating the groups before Breakdown runs.
        fc_bbone = curve(data.action, data.action_slot,
                         'pose.bones["%s"].bbone_settings.gain' % BONE, 0, ((0, 0.0), (10, 1.0)))
        fc_bbone.mute = True
        fc_nested = curve(data.action, data.action_slot,
                          'pose.bones["%s"]["target"].qa_obj_settings.gain' % BONE, 0, ((0, 0.0), (10, 1.0)))
        fc_nested.mute = True
        # Positive control: a real snapshotted B-Bone property still slides.
        curve(data.action, data.action_slot, 'pose.bones["%s"].bbone_easein' % BONE, 0, ((0, 0.0), (10, 2.0)))

        def stored(owner, prop_name):
            group = owner.bl_system_properties_get()
            return group is not None and prop_name in group.keys()

        scene.frame_set(5)
        # Adding F-Curves above dirties depsgraph relations, so scene.frame_set(5) runs
        # AnimatedPropertyStorage::initializeFromID, which resolves every curve on the ID (even muted ones)
        # to tag animated properties. Clear those depsgraph-build allocations while keeping the built
        # depsgraph intact so Breakdown's own lookup starts from unset groups.
        for owner, prop_name in ((bone, "bbone_settings"), (helper, "qa_obj_settings")):
            group = owner.bl_system_properties_get()
            if group is not None and prop_name in group:
                del group[prop_name]
        bone.location = (9.0, 9.0, 9.0)
        bone.bbone_easein = 0.0
        bbone_before = stored(bone, "bbone_settings")
        target_before = stored(helper, "qa_obj_settings")
        with bpy.context.temp_override(**view3d()):
            result = bpy.ops.pose.breakdown(factor=0.5, prev_frame=0, next_frame=10)
        bbone_after = stored(bone, "bbone_settings")
        target_after = stored(helper, "qa_obj_settings")
        details["breakdown_bbone_writefree"] = {
            "result": sorted(result),
            "bbone_before": bbone_before,
            "bbone_after": bbone_after,
            "target_before": target_before,
            "target_after": target_after,
            "location": tuple(bone.location),
            "bbone_easein": bone.bbone_easein,
        }
        return (result == {'FINISHED'}
                and not bbone_before and not bbone_after
                and not target_before and not target_after
                and tuple(round(v, 5) for v in bone.location) == (1.5, 1.5, 1.5)
                and abs(bone.bbone_easein - 1.0) < 1e-4)
    finally:
        del bpy.types.PoseBone.bbone_settings
        del bpy.types.Object.qa_obj_settings
        bpy.utils.unregister_class(QAObjSettings)
        bpy.utils.unregister_class(QABBoneSettings)


@case
def pose_propagate_ignores_addon_bbone_settings_and_nested_custom_paths():
    """Held-out check for exact, write-free pose-slide filtering: with valid location keys at 0 and 10 and unrelated
    ``bbone_settings.gain`` / nested ``["target"].qa_obj_settings.gain`` keys at 4 and 6, ``pose.propagate``
    (NEXT_KEY) at frame 5 neither allocates either unset PointerProperty group nor hijacks neighbor key lookup to
    frame 6."""
    class QAPropBBoneSettings(bpy.types.PropertyGroup):
        gain: bpy.props.FloatProperty()

    class QAPropObjSettings(bpy.types.PropertyGroup):
        gain: bpy.props.FloatProperty()

    bpy.utils.register_class(QAPropBBoneSettings)
    bpy.utils.register_class(QAPropObjSettings)
    bpy.types.PoseBone.bbone_settings = bpy.props.PointerProperty(type=QAPropBBoneSettings)
    bpy.types.Object.qa_obj_settings = bpy.props.PointerProperty(type=QAPropObjSettings)
    try:
        rig, bone = posed_rig('QUATERNION')
        helper = bpy.data.objects.new("QAPropHelper", None)
        bpy.context.scene.collection.objects.link(helper)
        bone["target"] = helper

        scene = bpy.context.scene
        for frame, val in ((0, 1.0), (10, 2.0)):
            scene.frame_set(frame)
            bone.location = (val, val, val)
            bone.keyframe_insert("location")
        data = rig.animation_data
        fc_bbone = curve(data.action, data.action_slot,
                         'pose.bones["%s"].bbone_settings.gain' % BONE, 0, ((4, 0.0), (6, 1.0)))
        fc_bbone.mute = True
        fc_nested = curve(data.action, data.action_slot,
                          'pose.bones["%s"]["target"].qa_obj_settings.gain' % BONE, 0, ((4, 0.0), (6, 1.0)))
        fc_nested.mute = True

        def stored(owner, prop_name):
            group = owner.bl_system_properties_get()
            return group is not None and prop_name in group.keys()

        scene.frame_set(5)
        for owner, prop_name in ((bone, "bbone_settings"), (helper, "qa_obj_settings")):
            group = owner.bl_system_properties_get()
            if group is not None and prop_name in group:
                del group[prop_name]
        bbone_before = stored(bone, "bbone_settings")
        target_before = stored(helper, "qa_obj_settings")
        with bpy.context.temp_override(**view3d()):
            result = bpy.ops.pose.propagate(mode='NEXT_KEY')
        bbone_after = stored(bone, "bbone_settings")
        target_after = stored(helper, "qa_obj_settings")
        bag = data.action.layers[0].strips[0].channelbag(data.action_slot)
        loc_x = next(c for c in bag.fcurves if c.data_path == 'pose.bones["%s"].location' % BONE and c.array_index == 0)
        frames_values = {round(kp.co.x, 3): round(kp.co.y, 3) for kp in loc_x.keyframe_points}
        details["propagate_bbone_writefree"] = {
            "result": sorted(result),
            "bbone_before": bbone_before,
            "bbone_after": bbone_after,
            "target_before": target_before,
            "target_after": target_after,
            "loc_x": frames_values,
        }
        return (result == {'FINISHED'}
                and not bbone_before and not bbone_after
                and not target_before and not target_after
                and 6.0 not in frames_values
                and frames_values.get(10.0) == 1.5)
    finally:
        del bpy.types.PoseBone.bbone_settings
        del bpy.types.Object.qa_obj_settings
        bpy.utils.unregister_class(QAPropObjSettings)
        bpy.utils.unregister_class(QAPropBBoneSettings)


@case
def filtering_addon_curve_on_selected_bone_keeps_unselected_bone_intact_in_breakdown():
    """E5 r2 MUST 1 (Breakdown): selecting only bone A whose sole channel is a filtered add-on path
    (``bbone_settings.gain`` active or muted/unset, or nested ``["target"].qa_obj_settings.gain``) must preserve the
    selection boundary so Breakdown neither moves nor Auto-Keys visible unselected bone B."""
    class QASelBBoneSettings(bpy.types.PropertyGroup):
        gain: bpy.props.FloatProperty()

    class QASelObjSettings(bpy.types.PropertyGroup):
        gain: bpy.props.FloatProperty()

    bpy.utils.register_class(QASelBBoneSettings)
    bpy.utils.register_class(QASelObjSettings)
    bpy.types.PoseBone.bbone_settings = bpy.props.PointerProperty(type=QASelBBoneSettings)
    bpy.types.Object.qa_obj_settings = bpy.props.PointerProperty(type=QASelObjSettings)
    prev_available = bpy.context.preferences.edit.use_keyframe_insert_available
    prev_needed = bpy.context.preferences.edit.use_auto_keyframe_insert_needed
    try:
        def stored(owner, prop_name):
            group = owner.bl_system_properties_get()
            return group is not None and prop_name in group.keys()

        variant_results = {}
        for variant in ("active_bbone_settings", "muted_unset_bbone_settings", "active_nested_custom"):
            rig, bone = posed_rig('QUATERNION', others=("other",))
            other = rig.pose.bones["other"]
            helper = bpy.data.objects.new("QASelHelper", None)
            bpy.context.scene.collection.objects.link(helper)
            bone["target"] = helper

            scene = bpy.context.scene
            for frame, val in ((0, 1.0), (10, 2.0)):
                scene.frame_set(frame)
                other.location = (val, val, val)
                other.keyframe_insert("location")
            data = rig.animation_data
            if variant == "active_nested_custom":
                fc = curve(data.action, data.action_slot,
                           'pose.bones["%s"]["target"].qa_obj_settings.gain' % BONE, 0, ((0, 0.0), (10, 1.0)))
            else:
                fc = curve(data.action, data.action_slot,
                           'pose.bones["%s"].bbone_settings.gain' % BONE, 0, ((0, 0.0), (10, 1.0)))
                if variant == "muted_unset_bbone_settings":
                    fc.mute = True

            scene.frame_set(5)
            if variant == "muted_unset_bbone_settings":
                group = bone.bl_system_properties_get()
                if group is not None and "bbone_settings" in group:
                    del group["bbone_settings"]
            bbone_before = stored(bone, "bbone_settings")

            other.location = (7.0, 7.0, 7.0)
            scene.tool_settings.use_keyframe_insert_auto = True
            bpy.context.preferences.edit.use_keyframe_insert_available = False
            bpy.context.preferences.edit.use_auto_keyframe_insert_needed = False
            with bpy.context.temp_override(**view3d()):
                result = bpy.ops.pose.breakdown(factor=0.8, prev_frame=0, next_frame=10)

            bag = data.action.layers[0].strips[0].channelbag(data.action_slot)
            other_loc_curves = [c for c in bag.fcurves if c.data_path == 'pose.bones["other"].location']
            other_keys = [
                {round(kp.co.x, 3): round(kp.co.y, 3) for kp in c.keyframe_points}
                for c in other_loc_curves
            ]
            bbone_after = stored(bone, "bbone_settings")
            ok = (result == {'FINISHED'}
                  and tuple(round(v, 5) for v in other.location) == (7.0, 7.0, 7.0)
                  and len(other_keys) == 3
                  and all(kv == {0.0: 1.0, 10.0: 2.0} for kv in other_keys)
                  and (variant != "muted_unset_bbone_settings" or (not bbone_before and not bbone_after)))
            variant_results[variant] = {
                "ok": ok,
                "result": sorted(result),
                "other_location": tuple(round(v, 5) for v in other.location),
                "other_keys": other_keys,
                "bbone_before": bbone_before,
                "bbone_after": bbone_after,
            }
        details["selection_addon_breakdown"] = variant_results
        return all(v["ok"] for v in variant_results.values())
    finally:
        bpy.context.preferences.edit.use_keyframe_insert_available = prev_available
        bpy.context.preferences.edit.use_auto_keyframe_insert_needed = prev_needed
        del bpy.types.PoseBone.bbone_settings
        del bpy.types.Object.qa_obj_settings
        bpy.utils.unregister_class(QASelObjSettings)
        bpy.utils.unregister_class(QASelBBoneSettings)


@case
def filtering_addon_curve_on_selected_bone_keeps_unselected_bone_intact_in_propagate():
    """E5 r2 MUST 1 (Propagate): selecting only bone A whose sole channel is an add-on property must never fall back
    to visible unselected bone B. Active ``bbone_settings.gain`` propagates A only; muted/unset add-on channels cancel
    without allocating groups or touching B's values or keys."""
    class QAPropSelBBoneSettings(bpy.types.PropertyGroup):
        gain: bpy.props.FloatProperty()

    class QAPropSelObjSettings(bpy.types.PropertyGroup):
        gain: bpy.props.FloatProperty()

    bpy.utils.register_class(QAPropSelBBoneSettings)
    bpy.utils.register_class(QAPropSelObjSettings)
    bpy.types.PoseBone.bbone_settings = bpy.props.PointerProperty(type=QAPropSelBBoneSettings)
    bpy.types.Object.qa_obj_settings = bpy.props.PointerProperty(type=QAPropSelObjSettings)
    try:
        def stored(owner, prop_name):
            group = owner.bl_system_properties_get()
            return group is not None and prop_name in group.keys()

        variant_results = {}
        for variant in ("active_bbone_settings", "muted_unset_bbone_settings", "muted_unset_nested_custom"):
            rig, bone = posed_rig('QUATERNION', others=("other",))
            other = rig.pose.bones["other"]
            helper = bpy.data.objects.new("QAPropSelHelper", None)
            bpy.context.scene.collection.objects.link(helper)
            bone["target"] = helper

            scene = bpy.context.scene
            for frame, val in ((0, 1.0), (10, 2.0)):
                scene.frame_set(frame)
                other.location = (val, val, val)
                other.keyframe_insert("location")
            data = rig.animation_data
            if variant == "muted_unset_nested_custom":
                addon_path = 'pose.bones["%s"]["target"].qa_obj_settings.gain' % BONE
                fc = curve(data.action, data.action_slot, addon_path, 0, ((0, 0.0), (10, 1.0)))
                fc.mute = True
            else:
                addon_path = 'pose.bones["%s"].bbone_settings.gain' % BONE
                fc = curve(data.action, data.action_slot, addon_path, 0, ((0, 0.0), (10, 1.0)))
                if variant == "muted_unset_bbone_settings":
                    fc.mute = True

            scene.frame_set(5)
            if variant != "active_bbone_settings":
                for owner, prop_name in ((bone, "bbone_settings"), (helper, "qa_obj_settings")):
                    group = owner.bl_system_properties_get()
                    if group is not None and prop_name in group:
                        del group[prop_name]
            bbone_before = stored(bone, "bbone_settings")
            target_before = stored(helper, "qa_obj_settings")

            other.location = (7.0, 7.0, 7.0)
            error = None
            result = None
            with bpy.context.temp_override(**view3d()):
                try:
                    result = bpy.ops.pose.propagate(mode='NEXT_KEY')
                except RuntimeError as exc:
                    error = str(exc)

            bag = data.action.layers[0].strips[0].channelbag(data.action_slot)
            other_loc_curves = [c for c in bag.fcurves if c.data_path == 'pose.bones["other"].location']
            other_keys = [
                {round(kp.co.x, 3): round(kp.co.y, 3) for kp in c.keyframe_points}
                for c in other_loc_curves
            ]
            addon_fc = next(c for c in bag.fcurves if c.data_path == addon_path)
            addon_keys = {round(kp.co.x, 3): round(kp.co.y, 3) for kp in addon_fc.keyframe_points}
            bbone_after = stored(bone, "bbone_settings")
            target_after = stored(helper, "qa_obj_settings")

            b_intact = (tuple(round(v, 5) for v in other.location) == (7.0, 7.0, 7.0)
                        and len(other_keys) == 3
                        and all(kv == {0.0: 1.0, 10.0: 2.0} for kv in other_keys))
            cancelled = (result == {'CANCELLED'}
                         or (error is not None and "No keyframed poses to propagate to" in error))
            if variant == "active_bbone_settings":
                ok = error is None and result == {'FINISHED'} and b_intact and addon_keys == {0.0: 0.0, 10.0: 0.5}
            elif variant == "muted_unset_bbone_settings":
                ok = (cancelled and b_intact and addon_keys == {0.0: 0.0, 10.0: 1.0}
                      and not bbone_before and not bbone_after)
            else:
                ok = (cancelled and b_intact and addon_keys == {0.0: 0.0, 10.0: 1.0}
                      and not target_before and not target_after)
            variant_results[variant] = {
                "ok": ok,
                "result": sorted(result) if result is not None else None,
                "error": error,
                "other_location": tuple(round(v, 5) for v in other.location),
                "other_keys": other_keys,
                "addon_keys": addon_keys,
                "bbone_before": bbone_before,
                "bbone_after": bbone_after,
                "target_before": target_before,
                "target_after": target_after,
            }
        details["selection_addon_propagate"] = variant_results
        return all(v["ok"] for v in variant_results.values())
    finally:
        del bpy.types.PoseBone.bbone_settings
        del bpy.types.Object.qa_obj_settings
        bpy.utils.unregister_class(QAPropSelObjSettings)
        bpy.utils.unregister_class(QAPropSelBBoneSettings)


@case
def pose_propagate_copies_active_addon_channels_and_rejects_malformed():
    """E5 r2 MUST 2: Propagate writes F-Curves directly, so active unmuted add-on channels (``bbone_settings.gain``
    and nested ``["target"].qa_obj_settings.gain`` with their groups present) must propagate alongside ``location`` at
    frame 10, while muted, disabled, and malformed add-on curves at frame 6 are rejected without hijacking NEXT_KEY."""
    class QAActiveBBoneSettings(bpy.types.PropertyGroup):
        gain: bpy.props.FloatProperty()
        gain_muted: bpy.props.FloatProperty()
        gain_disabled: bpy.props.FloatProperty()
        vec: bpy.props.FloatVectorProperty(size=3)

    class QAActiveObjSettings(bpy.types.PropertyGroup):
        gain: bpy.props.FloatProperty()

    bpy.utils.register_class(QAActiveBBoneSettings)
    bpy.utils.register_class(QAActiveObjSettings)
    bpy.types.PoseBone.bbone_settings = bpy.props.PointerProperty(type=QAActiveBBoneSettings)
    bpy.types.Object.qa_obj_settings = bpy.props.PointerProperty(type=QAActiveObjSettings)
    try:
        rig, bone = posed_rig('QUATERNION')
        helper = bpy.data.objects.new("QAActiveHelper", None)
        bpy.context.scene.collection.objects.link(helper)
        bone["target"] = helper

        scene = bpy.context.scene
        for frame, val in ((0, 1.0), (10, 2.0)):
            scene.frame_set(frame)
            bone.location = (val, val, val)
            bone.keyframe_insert("location")
        data = rig.animation_data
        # Active add-on curves at 0 and 10.
        bbone_gain_path = 'pose.bones["%s"].bbone_settings.gain' % BONE
        nested_gain_path = 'pose.bones["%s"]["target"].qa_obj_settings.gain' % BONE
        curve(data.action, data.action_slot, bbone_gain_path, 0, ((0, 0.0), (10, 1.0)))
        curve(data.action, data.action_slot, nested_gain_path, 0, ((0, 2.0), (10, 4.0)))
        # Rejected curves at 4 and 6: must NOT hijack NEXT_KEY to frame 6.
        muted_path = 'pose.bones["%s"].bbone_settings.gain_muted' % BONE
        fc_muted = curve(data.action, data.action_slot, muted_path, 0, ((4, 0.0), (6, 1.0)))
        fc_muted.mute = True
        disabled_path = 'pose.bones["%s"].bbone_settings.gain_disabled' % BONE
        fc_disabled = curve(data.action, data.action_slot, disabled_path, 0, ((4, 0.0), (6, 1.0)))
        fc_disabled.is_valid = False
        malformed_path = 'pose.bones["%s"].bbone_settings.missing_prop' % BONE
        curve(data.action, data.action_slot, malformed_path, 0, ((4, 0.0), (6, 1.0)))
        oob_vec_path = 'pose.bones["%s"].bbone_settings.vec' % BONE
        curve(data.action, data.action_slot, oob_vec_path, 7, ((4, 0.0), (6, 1.0)))

        # Frame 5 evaluates active curves, ensuring both groups exist before Propagate.
        scene.frame_set(5)
        bbone_present = (bone.bl_system_properties_get() is not None
                         and "bbone_settings" in bone.bl_system_properties_get().keys())
        target_present = (helper.bl_system_properties_get() is not None
                          and "qa_obj_settings" in helper.bl_system_properties_get().keys())

        with bpy.context.temp_override(**view3d()):
            result = bpy.ops.pose.propagate(mode='NEXT_KEY')

        bag = data.action.layers[0].strips[0].channelbag(data.action_slot)

        def keys_of(path, idx=0):
            fc = next(c for c in bag.fcurves if c.data_path == path and c.array_index == idx)
            return {round(kp.co.x, 3): round(kp.co.y, 3) for kp in fc.keyframe_points}

        loc_keys = keys_of('pose.bones["%s"].location' % BONE, 0)
        bbone_keys = keys_of(bbone_gain_path)
        nested_keys = keys_of(nested_gain_path)
        muted_keys = keys_of(muted_path)
        disabled_keys = keys_of(disabled_path)
        malformed_keys = keys_of(malformed_path)
        oob_vec_keys = keys_of(oob_vec_path, 7)
        details["propagate_active_addon"] = {
            "result": sorted(result),
            "bbone_present": bbone_present,
            "target_present": target_present,
            "loc_x": loc_keys,
            "bbone_gain": bbone_keys,
            "nested_gain": nested_keys,
            "muted": muted_keys,
            "disabled": disabled_keys,
            "malformed": malformed_keys,
            "oob_vec": oob_vec_keys,
        }
        return (result == {'FINISHED'}
                and bbone_present and target_present
                and loc_keys == {0.0: 1.0, 10.0: 1.5}
                and bbone_keys == {0.0: 0.0, 10.0: 0.5}
                and nested_keys == {0.0: 2.0, 10.0: 3.0}
                and muted_keys == {4.0: 0.0, 6.0: 1.0}
                and disabled_keys == {4.0: 0.0, 6.0: 1.0}
                and malformed_keys == {4.0: 0.0, 6.0: 1.0}
                and oob_vec_keys == {4.0: 0.0, 6.0: 1.0})
    finally:
        del bpy.types.PoseBone.bbone_settings
        del bpy.types.Object.qa_obj_settings
        bpy.utils.unregister_class(QAActiveObjSettings)
        bpy.utils.unregister_class(QAActiveBBoneSettings)


@case
def breakdown_excludes_direct_addon_scalar_and_vector_properties_writefree():
    """E5 r4 Item 1: Breakdown doesn't slide add-on scalar/vector properties; key them directly.
    Direct registered add-on scalars (``PoseBone.bbone_gain``, ``PoseBone.qa_gain``) and vectors
    (``PoseBone.qa_vec`` with component 0 active, component 1 muted, component 2 unkeyed) stay excluded
    from Breakdown (neither slid nor Auto Keyed, and unkeyed component 2 gains no F-Curve), while a
    bracket custom property ``bone["weight"]`` still slides and unset ``bbone_settings`` stays unallocated."""
    class QADirectBBoneSettings(bpy.types.PropertyGroup):
        gain: bpy.props.FloatProperty()

    bpy.utils.register_class(QADirectBBoneSettings)
    bpy.types.PoseBone.bbone_gain = bpy.props.FloatProperty(default=0.0)
    bpy.types.PoseBone.qa_gain = bpy.props.FloatProperty(default=0.0)
    bpy.types.PoseBone.qa_vec = bpy.props.FloatVectorProperty(size=3, default=(0.0, 0.0, 0.0))
    bpy.types.PoseBone.bbone_settings = bpy.props.PointerProperty(type=QADirectBBoneSettings)
    prev_available = bpy.context.preferences.edit.use_keyframe_insert_available
    prev_needed = bpy.context.preferences.edit.use_auto_keyframe_insert_needed
    try:
        rig, bone = posed_rig('QUATERNION')
        bone["weight"] = 0.0
        bone.bbone_gain = 0.0
        bone.qa_gain = 0.0
        bone.qa_vec = (0.0, 0.0, 0.0)
        scene = bpy.context.scene
        data = rig.animation_data_create()
        data.action = bpy.data.actions.new("DirectAddonExcluded")
        data.action.layers.new("Layer").strips.new(type='KEYFRAME')
        data.action_slot = data.action.slots.new('OBJECT', rig.name)
        weight_path = 'pose.bones["%s"]["weight"]' % BONE
        bbone_gain_path = 'pose.bones["%s"].bbone_gain' % BONE
        qa_gain_path = 'pose.bones["%s"].qa_gain' % BONE
        qa_vec_path = 'pose.bones["%s"].qa_vec' % BONE
        curve(data.action, data.action_slot, weight_path, 0, ((0, 0.0), (10, 2.0)))
        curve(data.action, data.action_slot, bbone_gain_path, 0, ((0, 0.0), (10, 4.0)))
        curve(data.action, data.action_slot, qa_gain_path, 0, ((0, 0.0), (10, 6.0)))
        curve(data.action, data.action_slot, qa_vec_path, 0, ((0, 0.0), (10, 4.0)))
        fc_vec1 = curve(data.action, data.action_slot, qa_vec_path, 1, ((0, 0.0), (10, 8.0)))
        fc_vec1.mute = True
        fc_muted = curve(data.action, data.action_slot,
                         'pose.bones["%s"].bbone_settings.gain' % BONE, 0, ((0, 0.0), (10, 1.0)))
        fc_muted.mute = True

        def stored(prop_name):
            group = bone.bl_system_properties_get()
            return group is not None and prop_name in group.keys()

        scene.frame_set(5)
        group = bone.bl_system_properties_get()
        if group is not None and "bbone_settings" in group:
            del group["bbone_settings"]
        settings_before = stored("bbone_settings")
        bone["weight"] = 9.0
        bone.bbone_gain = 9.0
        bone.qa_gain = 9.0
        bone.qa_vec = (9.0, 9.0, 9.0)
        scene.tool_settings.use_keyframe_insert_auto = True
        bpy.context.preferences.edit.use_keyframe_insert_available = False
        bpy.context.preferences.edit.use_auto_keyframe_insert_needed = False
        with bpy.context.temp_override(**view3d()):
            result = bpy.ops.pose.breakdown(factor=0.5, prev_frame=0, next_frame=10)
        settings_after = stored("bbone_settings")

        bag = data.action.layers[0].strips[0].channelbag(data.action_slot)

        def keys_of(path, idx=0):
            fc = next(c for c in bag.fcurves if c.data_path == path and c.array_index == idx)
            return {round(kp.co.x, 3): round(kp.co.y, 3) for kp in fc.keyframe_points}

        vec_indices = sorted(c.array_index for c in bag.fcurves if c.data_path == qa_vec_path)
        weight_keys = keys_of(weight_path)
        bbone_gain_keys = keys_of(bbone_gain_path)
        qa_gain_keys = keys_of(qa_gain_path)
        vec0_keys = keys_of(qa_vec_path, 0)
        vec1_keys = keys_of(qa_vec_path, 1)
        details["breakdown_addon_excluded"] = {
            "result": sorted(result),
            "weight": round(bone["weight"], 5),
            "bbone_gain": round(bone.bbone_gain, 5),
            "qa_gain": round(bone.qa_gain, 5),
            "qa_vec": tuple(round(v, 5) for v in bone.qa_vec),
            "vec_indices": vec_indices,
            "weight_keys": weight_keys,
            "bbone_gain_keys": bbone_gain_keys,
            "qa_gain_keys": qa_gain_keys,
            "vec0_keys": vec0_keys,
            "vec1_keys": vec1_keys,
            "settings_before": settings_before,
            "settings_after": settings_after,
        }
        return (result == {'FINISHED'}
                and abs(bone["weight"] - 1.0) < 1e-4
                and weight_keys == {0.0: 0.0, 5.0: 1.0, 10.0: 2.0}
                and abs(bone.bbone_gain - 9.0) < 1e-4
                and abs(bone.qa_gain - 9.0) < 1e-4
                and tuple(round(v, 5) for v in bone.qa_vec) == (9.0, 9.0, 9.0)
                and vec_indices == [0, 1]
                and bbone_gain_keys == {0.0: 0.0, 10.0: 4.0}
                and qa_gain_keys == {0.0: 0.0, 10.0: 6.0}
                and vec0_keys == {0.0: 0.0, 10.0: 4.0}
                and vec1_keys == {0.0: 0.0, 10.0: 8.0}
                and not settings_before and not settings_after)
    finally:
        bpy.context.preferences.edit.use_keyframe_insert_available = prev_available
        bpy.context.preferences.edit.use_auto_keyframe_insert_needed = prev_needed
        del bpy.types.PoseBone.bbone_gain
        del bpy.types.PoseBone.qa_gain
        del bpy.types.PoseBone.qa_vec
        del bpy.types.PoseBone.bbone_settings
        bpy.utils.unregister_class(QADirectBBoneSettings)


@case
def breakdown_autokey_leaves_unkeyed_controls_and_addon_properties_unkeyed():
    """E5 r3/r4: keying ``location``, bracket custom property ``bone["weight"]``, and direct add-on
    ``PoseBone.bbone_gain`` while leaving ``bone["ik_fk"]`` and stored ``PoseBone.other_gain`` unkeyed
    must slide and Auto Key only ``location`` and ``bone["weight"]``, leaving ``bbone_gain`` untouched
    and creating no F-Curves for ``ik_fk`` or ``other_gain``."""
    bpy.types.PoseBone.bbone_gain = bpy.props.FloatProperty(default=0.0)
    bpy.types.PoseBone.other_gain = bpy.props.FloatProperty(default=0.0)
    prev_available = bpy.context.preferences.edit.use_keyframe_insert_available
    prev_needed = bpy.context.preferences.edit.use_auto_keyframe_insert_needed
    try:
        rig, bone = posed_rig('QUATERNION')
        bone["weight"] = 0.0
        bone["ik_fk"] = 0.25
        bone.other_gain = 3.0
        scene = bpy.context.scene
        for frame, loc_val, w_val, gain_val in ((0, 1.0, 0.0, 0.0), (10, 2.0, 2.0, 4.0)):
            scene.frame_set(frame)
            bone.location = (loc_val, loc_val, loc_val)
            bone["weight"] = w_val
            bone.bbone_gain = gain_val
            bone.keyframe_insert("location")
            bone.keyframe_insert('["weight"]')
            bone.keyframe_insert("bbone_gain")

        scene.frame_set(5)
        bone.location = (9.0, 9.0, 9.0)
        bone["weight"] = 9.0
        bone.bbone_gain = 9.0
        scene.tool_settings.use_keyframe_insert_auto = True
        bpy.context.preferences.edit.use_keyframe_insert_available = False
        bpy.context.preferences.edit.use_auto_keyframe_insert_needed = False

        with bpy.context.temp_override(**view3d()):
            result = bpy.ops.pose.breakdown(factor=0.5, prev_frame=0, next_frame=10)

        data = rig.animation_data
        bag = data.action.layers[0].strips[0].channelbag(data.action_slot)
        paths = sorted({c.data_path for c in bag.fcurves})
        weight_fc = next(c for c in bag.fcurves if c.data_path == 'pose.bones["%s"]["weight"]' % BONE)
        gain_fc = next(c for c in bag.fcurves if c.data_path == 'pose.bones["%s"].bbone_gain' % BONE)
        weight_keys = {round(kp.co.x, 3): round(kp.co.y, 3) for kp in weight_fc.keyframe_points}
        gain_keys = {round(kp.co.x, 3): round(kp.co.y, 3) for kp in gain_fc.keyframe_points}
        ik_fk_path = 'pose.bones["%s"]["ik_fk"]' % BONE
        other_gain_path = 'pose.bones["%s"].other_gain' % BONE
        details["breakdown_autokey_unkeyed"] = {
            "result": sorted(result),
            "location": tuple(round(v, 5) for v in bone.location),
            "weight": round(bone["weight"], 5),
            "weight_keys": weight_keys,
            "bbone_gain": round(bone.bbone_gain, 5),
            "gain_keys": gain_keys,
            "ik_fk": bone["ik_fk"],
            "other_gain": round(bone.other_gain, 5),
            "paths": paths,
        }
        return (result == {'FINISHED'}
                and tuple(round(v, 5) for v in bone.location) == (1.5, 1.5, 1.5)
                and abs(bone["weight"] - 1.0) < 1e-4
                and weight_keys == {0.0: 0.0, 5.0: 1.0, 10.0: 2.0}
                and abs(bone.bbone_gain - 9.0) < 1e-4
                and gain_keys == {0.0: 0.0, 10.0: 4.0}
                and abs(bone["ik_fk"] - 0.25) < 1e-4
                and abs(bone.other_gain - 3.0) < 1e-4
                and ik_fk_path not in paths
                and other_gain_path not in paths)
    finally:
        bpy.context.preferences.edit.use_keyframe_insert_available = prev_available
        bpy.context.preferences.edit.use_auto_keyframe_insert_needed = prev_needed
        del bpy.types.PoseBone.bbone_gain
        del bpy.types.PoseBone.other_gain


@case
def breakdown_excludes_direct_addon_in_layered_action_and_preserves_selection():
    """E5 r4 Item 1: direct add-on properties stay excluded from Breakdown even across layered Actions
    (e.g. ``PoseBone.qa_gain`` active on base layer and muted on active layer with Auto Key on -> neither
    slid nor keyed into the muted active layer), while still counting as rejected (``r_rejected``) so a
    selected bone whose only curve is an active or muted direct add-on scalar/vector preserves the selection
    boundary and never falls back to unselected visible bones."""
    bpy.types.PoseBone.qa_gain = bpy.props.FloatProperty(default=0.0)
    bpy.types.PoseBone.qa_vec = bpy.props.FloatVectorProperty(size=3, default=(0.0, 0.0, 0.0))
    prev_available = bpy.context.preferences.edit.use_keyframe_insert_available
    prev_needed = bpy.context.preferences.edit.use_auto_keyframe_insert_needed
    try:
        subresults = {}

        # (a) Layered Action (review MUST 2): qa_gain keyed on base layer and muted on active layer, Auto Key on.
        rig, bone = posed_rig('QUATERNION')
        scene = bpy.context.scene
        data = rig.animation_data_create()
        action = bpy.data.actions.new("LayeredBreakdownAddon")
        data.action = action
        slot = action.slots.new('OBJECT', rig.name)
        data.action_slot = slot
        base_layer = action.layers.new("Base")
        base_strip = base_layer.strips.new(type='KEYFRAME')
        base_bag = base_strip.channelbag(slot, ensure=True)
        for axis in range(3):
            fc = base_bag.fcurves.new('pose.bones["%s"].location' % BONE, index=axis)
            fc.keyframe_points.insert(0, 1.0)
            fc.keyframe_points.insert(10, 2.0)
        fc_base_qa = base_bag.fcurves.new('pose.bones["%s"].qa_gain' % BONE, index=0)
        fc_base_qa.keyframe_points.insert(0, 0.0)
        fc_base_qa.keyframe_points.insert(10, 4.0)

        top_layer = action.layers.new("Override")
        top_strip = top_layer.strips.new(type='KEYFRAME')
        top_bag = top_strip.channelbag(slot, ensure=True)
        fc_top_qa = top_bag.fcurves.new('pose.bones["%s"].qa_gain' % BONE, index=0)
        fc_top_qa.keyframe_points.insert(0, 10.0)
        fc_top_qa.keyframe_points.insert(10, 20.0)
        fc_top_qa.mute = True
        action.layers.active = top_layer

        scene.frame_set(5)
        bone.location = (9.0, 9.0, 9.0)
        bone.qa_gain = 9.0
        scene.tool_settings.use_keyframe_insert_auto = True
        bpy.context.preferences.edit.use_keyframe_insert_available = False
        bpy.context.preferences.edit.use_auto_keyframe_insert_needed = False
        with bpy.context.temp_override(**view3d()):
            res_a = bpy.ops.pose.breakdown(factor=0.5, prev_frame=0, next_frame=10)
        base_qa_keys = {round(kp.co.x, 3): round(kp.co.y, 3) for kp in fc_base_qa.keyframe_points}
        top_qa_keys = {round(kp.co.x, 3): round(kp.co.y, 3) for kp in fc_top_qa.keyframe_points}
        subresults["layered_active_muted_autokey"] = {
            "ok": (res_a == {'FINISHED'}
                   and tuple(round(v, 5) for v in bone.location) == (1.5, 1.5, 1.5)
                   and abs(bone.qa_gain - 9.0) < 1e-4
                   and base_qa_keys == {0.0: 0.0, 10.0: 4.0}
                   and top_qa_keys == {0.0: 10.0, 10.0: 20.0}),
            "location": tuple(round(v, 5) for v in bone.location),
            "qa_gain": round(bone.qa_gain, 5),
            "base_qa_keys": base_qa_keys,
            "top_qa_keys": top_qa_keys,
        }

        # (b) Selection boundary: selected bone with only active scalar, muted scalar, or active vector add-on
        # curve counts as rejected (r_rejected) so unselected visible bone B stays untouched and unkeyed.
        for variant in ("active_scalar", "muted_scalar", "active_vector"):
            rig, bone = posed_rig('QUATERNION', others=("other",))
            other = rig.pose.bones["other"]
            scene = bpy.context.scene
            for frame, val in ((0, 1.0), (10, 2.0)):
                scene.frame_set(frame)
                other.location = (val, val, val)
                other.keyframe_insert("location")
            data = rig.animation_data
            if variant == "active_vector":
                bone.qa_vec = (1.0, 2.0, 3.0)
                fc = curve(data.action, data.action_slot,
                           'pose.bones["%s"].qa_vec' % BONE, 0, ((0, 0.0), (10, 4.0)))
            else:
                bone.qa_gain = 1.0
                fc = curve(data.action, data.action_slot,
                           'pose.bones["%s"].qa_gain' % BONE, 0, ((0, 0.0), (10, 4.0)))
                if variant == "muted_scalar":
                    fc.mute = True
            scene.frame_set(5)
            other.location = (7.0, 7.0, 7.0)
            bone.qa_gain = 9.0
            bone.qa_vec = (9.0, 9.0, 9.0)
            scene.tool_settings.use_keyframe_insert_auto = True
            bpy.context.preferences.edit.use_keyframe_insert_available = False
            bpy.context.preferences.edit.use_auto_keyframe_insert_needed = False
            with bpy.context.temp_override(**view3d()):
                res_b = bpy.ops.pose.breakdown(factor=0.5, prev_frame=0, next_frame=10)
            bag = data.action.layers[0].strips[0].channelbag(data.action_slot)
            other_loc_curves = [c for c in bag.fcurves if c.data_path == 'pose.bones["other"].location']
            other_keys = [
                {round(kp.co.x, 3): round(kp.co.y, 3) for kp in c.keyframe_points}
                for c in other_loc_curves
            ]
            subresults["selection_" + variant] = {
                "ok": (res_b == {'FINISHED'}
                       and tuple(round(v, 5) for v in other.location) == (7.0, 7.0, 7.0)
                       and len(other_keys) == 3
                       and all(kv == {0.0: 1.0, 10.0: 2.0} for kv in other_keys)
                       and abs(bone.qa_gain - 9.0) < 1e-4
                       and tuple(round(v, 5) for v in bone.qa_vec) == (9.0, 9.0, 9.0)),
                "other_location": tuple(round(v, 5) for v in other.location),
                "other_keys": other_keys,
                "qa_gain": round(bone.qa_gain, 5),
                "qa_vec": tuple(round(v, 5) for v in bone.qa_vec),
            }

        details["breakdown_addon_layered_selection"] = subresults
        return all(v["ok"] for v in subresults.values())
    finally:
        bpy.context.preferences.edit.use_keyframe_insert_available = prev_available
        bpy.context.preferences.edit.use_auto_keyframe_insert_needed = prev_needed
        del bpy.types.PoseBone.qa_gain
        del bpy.types.PoseBone.qa_vec


@case
def pose_propagate_next_key_ignores_addon_for_target_frame_and_preserves_selection():
    """E5 r5 Item 2 (r2 case): with base ``location`` keys at 0 and 10 and active newly admitted
    ``qa_settings.gain`` keys at 0 and 4, ``pose.propagate(mode='NEXT_KEY')`` at frame 5 picks target
    frame 10 strictly from base curves and writes the propagated pose to BOTH ``location`` and
    ``qa_settings.gain`` at frame 10 (never earlier frame 4). When a selected bone has only newly
    admitted add-on curves (zero base target curves), ``NEXT_KEY`` / ``LAST_KEY`` cancels without
    writing at FLT_MAX/FLT_MIN or falling back to an unselected bone."""
    class QANextKeySettings(bpy.types.PropertyGroup):
        gain: bpy.props.FloatProperty()

    bpy.utils.register_class(QANextKeySettings)
    bpy.types.PoseBone.qa_settings = bpy.props.PointerProperty(type=QANextKeySettings)
    try:
        subresults = {}

        # (a) r2 case: location (0, 10) + exhausted qa_settings.gain (0, 4) at frame 5 -> writes frame 10, not 4.
        rig, bone = posed_rig('QUATERNION')
        scene = bpy.context.scene
        for frame, val in ((0, 1.0), (10, 2.0)):
            scene.frame_set(frame)
            bone.location = (val, val, val)
            bone.keyframe_insert("location")
        data = rig.animation_data
        gain_path = 'pose.bones["%s"].qa_settings.gain' % BONE
        curve(data.action, data.action_slot, gain_path, 0, ((0, 0.0), (4, 2.0)))
        scene.frame_set(5)
        with bpy.context.temp_override(**view3d()):
            res_a = bpy.ops.pose.propagate(mode='NEXT_KEY')
        bag = data.action.layers[0].strips[0].channelbag(data.action_slot)
        loc_x = next(c for c in bag.fcurves if c.data_path == 'pose.bones["%s"].location' % BONE and c.array_index == 0)
        gain_fc = next(c for c in bag.fcurves if c.data_path == gain_path)
        loc_keys = {round(kp.co.x, 3): round(kp.co.y, 3) for kp in loc_x.keyframe_points}
        gain_keys = {round(kp.co.x, 3): round(kp.co.y, 3) for kp in gain_fc.keyframe_points}
        subresults["writes_10_not_4"] = {
            "ok": (res_a == {'FINISHED'}
                   and 4.0 not in loc_keys
                   and loc_keys == {0.0: 1.0, 10.0: 1.5}
                   and gain_keys == {0.0: 0.0, 4.0: 2.0, 10.0: 2.0}),
            "result": sorted(res_a),
            "loc_x": loc_keys,
            "gain": gain_keys,
        }

        # (b) Selected bone with ONLY newly admitted qa_settings.gain (no base target curves):
        # NEXT_KEY and LAST_KEY cancel cleanly without writing FLT_MAX/FLT_MIN or touching unselected bone.
        for mode_name in ("NEXT_KEY", "LAST_KEY"):
            rig, bone = posed_rig('QUATERNION', others=("other",))
            other = rig.pose.bones["other"]
            scene = bpy.context.scene
            for frame, val in ((0, 1.0), (10, 2.0)):
                scene.frame_set(frame)
                other.location = (val, val, val)
                other.keyframe_insert("location")
            data = rig.animation_data
            curve(data.action, data.action_slot, gain_path, 0, ((0, 0.0), (10, 4.0)))
            scene.frame_set(5)
            res_b = None
            err_b = None
            with bpy.context.temp_override(**view3d()):
                try:
                    res_b = bpy.ops.pose.propagate(mode=mode_name)
                except RuntimeError as exc:
                    err_b = str(exc)
            bag = data.action.layers[0].strips[0].channelbag(data.action_slot)
            other_loc_x = next(c for c in bag.fcurves
                               if c.data_path == 'pose.bones["other"].location' and c.array_index == 0)
            gain_fc = next(c for c in bag.fcurves if c.data_path == gain_path)
            other_keys = {round(kp.co.x, 3): round(kp.co.y, 3) for kp in other_loc_x.keyframe_points}
            gain_keys = {round(kp.co.x, 3): round(kp.co.y, 3) for kp in gain_fc.keyframe_points}
            cancelled = (res_b == {'CANCELLED'}
                         or (err_b is not None and "No keyframed poses to propagate to" in err_b))
            subresults["addon_only_cancels_" + mode_name.lower()] = {
                "ok": (cancelled
                       and other_keys == {0.0: 1.0, 10.0: 2.0}
                       and gain_keys == {0.0: 0.0, 10.0: 4.0}),
                "result": sorted(res_b) if res_b is not None else None,
                "error": err_b,
                "other_keys": other_keys,
                "gain": gain_keys,
            }

        details["propagate_next_key_addon_target"] = subresults
        return all(v["ok"] for v in subresults.values())
    finally:
        del bpy.types.PoseBone.qa_settings
        bpy.utils.unregister_class(QANextKeySettings)


@case
def pose_propagate_traverses_unset_runtime_group_without_materializing():
    """E5 r3 SHOULD 2 / r5: active (unmuted) traversal through an unset runtime ``PropertyGroup`` must admit a valid
    leaf (``qa_unset_settings.gain``) as a receiver, reject a missing leaf (``qa_unset_settings.missing_leaf``), and
    leave the backing group absent from ``system_properties``."""
    class QAUnsetSettings(bpy.types.PropertyGroup):
        gain: bpy.props.FloatProperty()

    bpy.utils.register_class(QAUnsetSettings)
    bpy.types.PoseBone.qa_unset_settings = bpy.props.PointerProperty(type=QAUnsetSettings)
    try:
        rig, bone = posed_rig('QUATERNION')
        scene = bpy.context.scene
        for frame, val in ((0, 1.0), (10, 2.0)):
            scene.frame_set(frame)
            bone.location = (val, val, val)
            bone.keyframe_insert("location")
        data = rig.animation_data
        valid_path = 'pose.bones["%s"].qa_unset_settings.gain' % BONE
        missing_path = 'pose.bones["%s"].qa_unset_settings.missing_leaf' % BONE
        # Both curves are active (unmuted) so eligibility actually traverses the unset runtime group.
        curve(data.action, data.action_slot, valid_path, 0, ((0, 0.0), (10, 4.0)))
        curve(data.action, data.action_slot, missing_path, 0, ((4, 0.0), (6, 1.0)))

        def stored():
            group = bone.bl_system_properties_get()
            return group is not None and "qa_unset_settings" in group.keys()

        scene.frame_set(5)
        # Clear depsgraph-build / evaluation allocation so Propagate starts from a genuinely unset group.
        group = bone.bl_system_properties_get()
        if group is not None and "qa_unset_settings" in group:
            del group["qa_unset_settings"]
        before = stored()
        with bpy.context.temp_override(**view3d()):
            result = bpy.ops.pose.propagate(mode='NEXT_KEY')
        after = stored()

        bag = data.action.layers[0].strips[0].channelbag(data.action_slot)
        valid_fc = next(c for c in bag.fcurves if c.data_path == valid_path)
        missing_fc = next(c for c in bag.fcurves if c.data_path == missing_path)
        valid_keys = {round(kp.co.x, 3): round(kp.co.y, 3) for kp in valid_fc.keyframe_points}
        missing_keys = {round(kp.co.x, 3): round(kp.co.y, 3) for kp in missing_fc.keyframe_points}
        details["unset_group_active_traverse"] = {
            "result": sorted(result),
            "before": before,
            "after": after,
            "valid_keys": valid_keys,
            "missing_keys": missing_keys,
        }
        return (result == {'FINISHED'}
                and not before and not after
                and valid_keys == {0.0: 0.0, 10.0: 2.0}
                and missing_keys == {4.0: 0.0, 6.0: 1.0})
    finally:
        del bpy.types.PoseBone.qa_unset_settings
        bpy.utils.unregister_class(QAUnsetSettings)


@case
def pose_propagate_nla_tweak_mode_matches_base_8625639d12b():
    """E5 r5 regressions matching base ``8625639d12b`` across the three r4-review MUST cases:
    (a) Scale-0.1 strip starting at scene 101, Action keys 1, 2, 11, all deselected, ``SELECTED_KEYS`` ->
        exact key and Bézier handle coordinates outside target (including frame 2) are bit-for-bit unchanged;
    (b) Two rigs sharing an Action slot (linear location 1->0, 11->10, tweak strips 101-111 & 103-113,
        ``NEXT_KEY`` at scene 106) -> matches base ``8625639d12b`` ({1.0: 0.0, 11.0: 10.0}, no frame-9 1.5 write);
    (c) Repeated NLA strip (Action keys 31->0, 41->10, strip scene 21-41, scale 1, Repeat 2, scene frame 36,
        ``LAST_KEY``) -> release-base parity for this setup: Propagate passes the numeric scene frame (36.0) straight
        to the F-Curve and writes {31.0: 0.0, 41.0: 5.0}, matching base ``8625639d12b``."""
    subresults = {}

    # (a) MUST 1: Scale-0.1 strip starting at 101, keys 1, 2, 11, all deselected, SELECTED_KEYS -> bit-exact unchanged.
    rig, bone = posed_rig('QUATERNION')
    scene = bpy.context.scene
    data = rig.animation_data_create()
    action = bpy.data.actions.new("NlaScale01Exact")
    action.layers.new("Layer").strips.new(type='KEYFRAME')
    slot = action.slots.new('OBJECT', rig.name)
    loc_path = 'pose.bones["%s"].location' % BONE
    fc = curve(action, slot, loc_path, 0, ((1.0, 0.0), (2.0, 1.0), (11.0, 10.0)))
    for kp in fc.keyframe_points:
        kp.select_control_point = False
        kp.select_left_handle = False
        kp.select_right_handle = False
    track = data.nla_tracks.new()
    strip = track.strips.new(action.name, 101, action)
    strip.action_slot = slot
    strip.action_frame_start = 1.0
    strip.action_frame_end = 11.0
    strip.frame_start = 101.0
    strip.scale = 0.1
    data.nla_tracks.active = track
    track.select = True
    strip.select = True
    data.use_tweak_mode = True

    def snapshot_bezt(fcurve):
        return [
            (kp.co.x, kp.co.y, kp.handle_left.x, kp.handle_left.y, kp.handle_right.x, kp.handle_right.y)
            for kp in fcurve.keyframe_points
        ]

    before_a = snapshot_bezt(fc)
    scene.frame_set(101)
    with bpy.context.temp_override(**view3d()):
        res_a = bpy.ops.pose.propagate(mode='SELECTED_KEYS')
    after_a = snapshot_bezt(fc)
    subresults["scale_01_selected_keys_bit_exact"] = {
        "ok": res_a == {'FINISHED'} and after_a == before_a,
        "result": sorted(res_a),
        "before_key1": before_a[1],
        "after_key1": after_a[1],
    }

    # (b) MUST 2: Two rigs sharing an Action slot (linear location 1->0, 11->10, strips 101-111 & 103-113,
    # NEXT_KEY at scene 106) -> matches base 8625639d12b ({1.0: 0.0, 11.0: 10.0}, no corrupted 1.5 at frame 9).
    bpy.ops.wm.read_homefile(use_factory_startup=True)
    scene = bpy.context.scene
    shared_action = bpy.data.actions.new("SharedSlotAction")
    shared_action.layers.new("Layer").strips.new(type='KEYFRAME')
    shared_slot = shared_action.slots.new('OBJECT', "SharedRigSlot")
    shared_fc = curve(shared_action, shared_slot, loc_path, 0, ((1.0, 0.0), (11.0, 10.0)))
    for kp in shared_fc.keyframe_points:
        kp.interpolation = 'LINEAR'
    rigs = []
    for idx, (strip_start, strip_end) in enumerate(((101, 111), (103, 113))):
        arm = bpy.data.armatures.new("SharedRig%d" % idx)
        ob = bpy.data.objects.new("SharedRig%d" % idx, arm)
        scene.collection.objects.link(ob)
        bpy.context.view_layer.objects.active = ob
        bpy.ops.object.mode_set(mode='EDIT')
        arm.edit_bones.new(BONE).tail = (0, 0, 1)
        bpy.ops.object.mode_set(mode='OBJECT')
        adt = ob.animation_data_create()
        tr = adt.nla_tracks.new()
        st = tr.strips.new(shared_action.name, strip_start, shared_action)
        st.action_slot = shared_slot
        st.action_frame_start = 1.0
        st.action_frame_end = 11.0
        st.frame_start = float(strip_start)
        st.frame_end = float(strip_end)
        adt.nla_tracks.active = tr
        tr.select = True
        st.select = True
        adt.use_tweak_mode = True
        rigs.append(ob)
    for ob in bpy.context.scene.objects:
        ob.select_set(ob in rigs)
    bpy.context.view_layer.objects.active = rigs[0]
    bpy.ops.object.mode_set(mode='POSE')
    for ob in rigs:
        ob.pose.bones[BONE].select = True
    scene.frame_set(106)
    with bpy.context.temp_override(**view3d()):
        res_b = bpy.ops.pose.propagate(mode='NEXT_KEY')
    shared_keys = {round(kp.co.x, 3): round(kp.co.y, 3) for kp in shared_fc.keyframe_points}
    subresults["shared_slot_two_rigs_matches_base"] = {
        "ok": res_b == {'FINISHED'} and shared_keys == {1.0: 0.0, 11.0: 10.0},
        "result": sorted(res_b),
        "keys": shared_keys,
    }

    # (c) MUST 3: Repeated NLA strip (Action keys 31->0, 41->10, strip scene 21-41, scale 1, Repeat 2,
    # scene frame 36, LAST_KEY) -> release-base parity for this setup (numeric scene frame 36.0 passed straight
    # to the F-Curve writes {31.0: 0.0, 41.0: 5.0}, matching base 8625639d12b).
    rig, bone = posed_rig('QUATERNION')
    scene = bpy.context.scene
    data = rig.animation_data_create()
    rep_action = bpy.data.actions.new("RepeatedStripAction")
    rep_action.layers.new("Layer").strips.new(type='KEYFRAME')
    rep_slot = rep_action.slots.new('OBJECT', rig.name)
    rep_fc = curve(rep_action, rep_slot, loc_path, 0, ((31.0, 0.0), (41.0, 10.0)))
    for kp in rep_fc.keyframe_points:
        kp.interpolation = 'LINEAR'
    track = data.nla_tracks.new()
    strip = track.strips.new(rep_action.name, 21, rep_action)
    strip.action_slot = rep_slot
    strip.action_frame_start = 31.0
    strip.action_frame_end = 41.0
    strip.frame_start = 21.0
    strip.scale = 1.0
    strip.repeat = 2.0
    data.nla_tracks.active = track
    track.select = True
    strip.select = True
    data.use_tweak_mode = True
    scene.frame_set(36)
    with bpy.context.temp_override(**view3d()):
        res_c = bpy.ops.pose.propagate(mode='LAST_KEY')
    rep_keys = {round(kp.co.x, 3): round(kp.co.y, 3) for kp in rep_fc.keyframe_points}
    subresults["repeated_strip_last_key_matches_base"] = {
        "ok": res_c == {'FINISHED'} and rep_keys == {31.0: 0.0, 41.0: 5.0},
        "result": sorted(res_c),
        "keys": rep_keys,
    }

    details["propagate_nla_matches_base"] = subresults
    return all(v["ok"] for v in subresults.values())


@case
def pose_propagate_addon_vector_respects_per_component_muting_and_selection():
    """E5 r4 Item 3(a) / r5: Propagate checks vector add-on properties per component: alongside base ``location``
    (0, 10), component 0 active propagates at frame 10, component 1 muted at frames 4 & 6 is never written, and
    unkeyed component 2 gains no F-Curve. Selecting a bone with only a muted vector component preserves selection."""
    class QAVecGroup(bpy.types.PropertyGroup):
        vec: bpy.props.FloatVectorProperty(size=3, default=(0.0, 0.0, 0.0))

    bpy.utils.register_class(QAVecGroup)
    bpy.types.PoseBone.qa_vec = bpy.props.FloatVectorProperty(size=3, default=(0.0, 0.0, 0.0))
    bpy.types.PoseBone.qa_vec_grp = bpy.props.PointerProperty(type=QAVecGroup)
    try:
        subresults = {}

        # (a) Base location (0, 10) + direct/nested vector add-on properties: comp 0 active, comp 1 muted, comp 2 unkeyed.
        rig, bone = posed_rig('QUATERNION')
        scene = bpy.context.scene
        for frame, val in ((0, 1.0), (10, 2.0)):
            scene.frame_set(frame)
            bone.location = (val, val, val)
            bone.keyframe_insert("location")
        data = rig.animation_data
        action = data.action
        slot = data.action_slot
        direct_path = 'pose.bones["%s"].qa_vec' % BONE
        nested_path = 'pose.bones["%s"].qa_vec_grp.vec' % BONE
        for path in (direct_path, nested_path):
            curve(action, slot, path, 0, ((0, 0.0), (10, 4.0)))
            fc_m = curve(action, slot, path, 1, ((4, 0.0), (6, 8.0)))
            fc_m.mute = True
        scene.frame_set(5)
        with bpy.context.temp_override(**view3d()):
            res_a = bpy.ops.pose.propagate(mode='NEXT_KEY')
        bag = action.layers[0].strips[0].channelbag(slot)

        def keys_of(path, idx):
            fc = next(c for c in bag.fcurves if c.data_path == path and c.array_index == idx)
            return {round(kp.co.x, 3): round(kp.co.y, 3) for kp in fc.keyframe_points}

        direct_indices = sorted(c.array_index for c in bag.fcurves if c.data_path == direct_path)
        nested_indices = sorted(c.array_index for c in bag.fcurves if c.data_path == nested_path)
        d0, d1 = keys_of(direct_path, 0), keys_of(direct_path, 1)
        n0, n1 = keys_of(nested_path, 0), keys_of(nested_path, 1)
        subresults["per_component_active_muted_unkeyed"] = {
            "ok": (res_a == {'FINISHED'}
                   and direct_indices == [0, 1] and nested_indices == [0, 1]
                   and d0 == {0.0: 0.0, 10.0: 2.0} and d1 == {4.0: 0.0, 6.0: 8.0}
                   and n0 == {0.0: 0.0, 10.0: 2.0} and n1 == {4.0: 0.0, 6.0: 8.0}),
            "direct_indices": direct_indices,
            "nested_indices": nested_indices,
            "d0": d0,
            "d1": d1,
            "n0": n0,
            "n1": n1,
        }

        # (b) Selection boundary: selected bone's sole curve is muted qa_vec[1] -> cancels, unselected bone intact.
        rig, bone = posed_rig('QUATERNION', others=("other",))
        other = rig.pose.bones["other"]
        scene = bpy.context.scene
        for frame, val in ((0, 1.0), (10, 2.0)):
            scene.frame_set(frame)
            other.location = (val, val, val)
            other.keyframe_insert("location")
        data = rig.animation_data
        fc_m = curve(data.action, data.action_slot, direct_path, 1, ((0, 0.0), (10, 4.0)))
        fc_m.mute = True
        scene.frame_set(5)
        res_b = None
        err_b = None
        with bpy.context.temp_override(**view3d()):
            try:
                res_b = bpy.ops.pose.propagate(mode='NEXT_KEY')
            except RuntimeError as exc:
                err_b = str(exc)
        bag = data.action.layers[0].strips[0].channelbag(data.action_slot)
        other_loc_x = next(c for c in bag.fcurves
                           if c.data_path == 'pose.bones["other"].location' and c.array_index == 0)
        other_keys = {round(kp.co.x, 3): round(kp.co.y, 3) for kp in other_loc_x.keyframe_points}
        cancelled_b = (res_b == {'CANCELLED'}
                       or (err_b is not None and "No keyframed poses to propagate to" in err_b))
        subresults["muted_vector_selection_preserved"] = {
            "ok": cancelled_b and other_keys == {0.0: 1.0, 10.0: 2.0},
            "result": sorted(res_b) if res_b is not None else None,
            "error": err_b,
            "other_keys": other_keys,
        }

        details["propagate_addon_vector"] = subresults
        return all(v["ok"] for v in subresults.values())
    finally:
        del bpy.types.PoseBone.qa_vec
        del bpy.types.PoseBone.qa_vec_grp
        bpy.utils.unregister_class(QAVecGroup)


@case
def pose_propagate_layered_action_respects_active_curve_and_layer_eligibility():
    """E5 r4 Item 3(b) / r5: Propagate checks per-layer playback eligibility (muted, non-soloed, zero-influence layers
    rejected) and per-curve eligibility on each layer:
    (a) active layer muted qa_gain curve stays untouched while playing base layer's unmuted qa_gain propagates;
    (b) muted layer's unmuted qa_gain and location curves (keys 4 & 6) neither hijack NEXT_KEY nor are written;
    (c) non-soloed layer and zero-influence layer curves neither hijack NEXT_KEY nor are written;
    (d) selecting a bone whose sole curve is on a muted layer preserves selection and cancels."""
    bpy.types.PoseBone.qa_gain = bpy.props.FloatProperty(default=0.0)
    try:
        subresults = {}

        def make_two_layer_rig(others=()):
            rig, bone = posed_rig('QUATERNION', others=others)
            scene = bpy.context.scene
            data = rig.animation_data_create()
            action = bpy.data.actions.new("LayeredPropagate")
            data.action = action
            slot = action.slots.new('OBJECT', rig.name)
            data.action_slot = slot
            base_layer = action.layers.new("Base")
            base_strip = base_layer.strips.new(type='KEYFRAME')
            base_bag = base_strip.channelbag(slot, ensure=True)
            top_layer = action.layers.new("Override")
            top_strip = top_layer.strips.new(type='KEYFRAME')
            top_bag = top_strip.channelbag(slot, ensure=True)
            action.layers.active = top_layer
            return rig, bone, scene, action, base_layer, base_bag, top_layer, top_bag

        def add_keys(bag, path, idx, keys):
            fc = bag.fcurves.new(path, index=idx)
            for f, v in keys:
                fc.keyframe_points.insert(f, v)
            return fc

        def keys_dict(fc):
            return {round(kp.co.x, 3): round(kp.co.y, 3) for kp in fc.keyframe_points}

        gain_path = 'pose.bones["%s"].qa_gain' % BONE
        loc_path = 'pose.bones["%s"].location' % BONE

        # (a) Base layer playing with location & unmuted qa_gain (0, 10); active top layer with muted qa_gain (4, 6).
        rig, bone, scene, action, base_layer, base_bag, top_layer, top_bag = make_two_layer_rig()
        fc_base_loc = add_keys(base_bag, loc_path, 0, ((0, 1.0), (10, 2.0)))
        fc_base = add_keys(base_bag, gain_path, 0, ((0, 0.0), (10, 4.0)))
        fc_top = add_keys(top_bag, gain_path, 0, ((4, 10.0), (6, 20.0)))
        fc_top.mute = True
        scene.frame_set(5)
        with bpy.context.temp_override(**view3d()):
            res_a = bpy.ops.pose.propagate(mode='NEXT_KEY')
        subresults["active_layer_muted_curve"] = {
            "ok": (res_a == {'FINISHED'}
                   and keys_dict(fc_base_loc) == {0.0: 1.0, 10.0: 1.5}
                   and keys_dict(fc_base) == {0.0: 0.0, 10.0: 2.0}
                   and keys_dict(fc_top) == {4.0: 10.0, 6.0: 20.0}),
            "base_loc_keys": keys_dict(fc_base_loc),
            "base_keys": keys_dict(fc_base),
            "top_keys": keys_dict(fc_top),
        }

        # (b) Muted base layer with unmuted qa_gain & location (4, 6); active playing top layer with location (0, 10).
        rig, bone, scene, action, base_layer, base_bag, top_layer, top_bag = make_two_layer_rig()
        fc_base = add_keys(base_bag, gain_path, 0, ((4, 0.0), (6, 4.0)))
        fc_base_loc = add_keys(base_bag, loc_path, 1, ((4, 0.0), (6, 4.0)))
        base_layer.mute = True
        fc_loc = add_keys(top_bag, loc_path, 0, ((0, 1.0), (10, 2.0)))
        scene.frame_set(5)
        with bpy.context.temp_override(**view3d()):
            res_b = bpy.ops.pose.propagate(mode='NEXT_KEY')
        subresults["muted_layer_skipped"] = {
            "ok": (res_b == {'FINISHED'}
                   and keys_dict(fc_base) == {4.0: 0.0, 6.0: 4.0}
                   and keys_dict(fc_base_loc) == {4.0: 0.0, 6.0: 4.0}
                   and keys_dict(fc_loc) == {0.0: 1.0, 10.0: 1.5}),
            "base_keys": keys_dict(fc_base),
            "base_loc_keys": keys_dict(fc_base_loc),
            "loc_keys": keys_dict(fc_loc),
        }

        # (c) Non-soloed layer (top soloed) and zero-influence layer both skipped without hijacking NEXT_KEY.
        for variant in ("non_soloed", "zero_influence"):
            rig, bone, scene, action, base_layer, base_bag, top_layer, top_bag = make_two_layer_rig()
            fc_base = add_keys(base_bag, gain_path, 0, ((4, 0.0), (6, 4.0)))
            fc_base_loc = add_keys(base_bag, loc_path, 1, ((4, 0.0), (6, 4.0)))
            if variant == "non_soloed":
                top_layer.solo = True
            else:
                base_layer.influence = 0.0
            fc_loc = add_keys(top_bag, loc_path, 0, ((0, 1.0), (10, 2.0)))
            scene.frame_set(5)
            with bpy.context.temp_override(**view3d()):
                res_c = bpy.ops.pose.propagate(mode='NEXT_KEY')
            subresults[variant + "_layer_skipped"] = {
                "ok": (res_c == {'FINISHED'}
                       and keys_dict(fc_base) == {4.0: 0.0, 6.0: 4.0}
                       and keys_dict(fc_base_loc) == {4.0: 0.0, 6.0: 4.0}
                       and keys_dict(fc_loc) == {0.0: 1.0, 10.0: 1.5}),
                "base_keys": keys_dict(fc_base),
                "base_loc_keys": keys_dict(fc_base_loc),
                "loc_keys": keys_dict(fc_loc),
            }

        # (d) Selection boundary: selected bone's only curve is on a muted layer -> cancels, other bone intact.
        rig, bone, scene, action, base_layer, base_bag, top_layer, top_bag = make_two_layer_rig(others=("other",))
        fc_base = add_keys(base_bag, gain_path, 0, ((0, 0.0), (10, 4.0)))
        base_layer.mute = True
        fc_other = add_keys(top_bag, 'pose.bones["other"].location', 0, ((0, 1.0), (10, 2.0)))
        scene.frame_set(5)
        res_d = None
        err_d = None
        with bpy.context.temp_override(**view3d()):
            try:
                res_d = bpy.ops.pose.propagate(mode='NEXT_KEY')
            except RuntimeError as exc:
                err_d = str(exc)
        cancelled_d = (res_d == {'CANCELLED'}
                       or (err_d is not None and "No keyframed poses to propagate to" in err_d))
        subresults["muted_layer_selection_preserved"] = {
            "ok": (cancelled_d
                   and keys_dict(fc_base) == {0.0: 0.0, 10.0: 4.0}
                   and keys_dict(fc_other) == {0.0: 1.0, 10.0: 2.0}),
            "result": sorted(res_d) if res_d is not None else None,
            "error": err_d,
            "base_keys": keys_dict(fc_base),
            "other_keys": keys_dict(fc_other),
        }

        details["propagate_layered_action"] = subresults
        return all(v["ok"] for v in subresults.values())
    finally:
        del bpy.types.PoseBone.qa_gain


@case
def pose_propagate_shared_slot_writes_each_addon_receiver_once():
    """E5 r6 MUST: two selected rigs sharing the same Action slot and matching bones with constant ``location`` keys
    at 0 and 10 and linear ``qa_gain`` keys 0->0, 10->10, 20->20: at frame 5, ``LAST_KEY`` chooses frame 10 from
    ``location`` and must write each newly admitted receiver F-Curve once (10->5.0, never 2.5 from re-sampling after
    the first rig's write), leaving 0->0 and 20->20 intact."""
    bpy.types.PoseBone.qa_gain = bpy.props.FloatProperty(default=0.0)
    try:
        bpy.ops.wm.read_homefile(use_factory_startup=True)
        scene = bpy.context.scene
        shared_action = bpy.data.actions.new("SharedReceiverAction")
        shared_action.layers.new("Layer").strips.new(type='KEYFRAME')
        shared_slot = shared_action.slots.new('OBJECT', "SharedReceiverSlot")
        loc_path = 'pose.bones["%s"].location' % BONE
        gain_path = 'pose.bones["%s"].qa_gain' % BONE
        fc_loc = curve(shared_action, shared_slot, loc_path, 0, ((0.0, 1.0), (10.0, 1.0)))
        for kp in fc_loc.keyframe_points:
            kp.interpolation = 'CONSTANT'
        fc_gain = curve(shared_action, shared_slot, gain_path, 0, ((0.0, 0.0), (10.0, 10.0), (20.0, 20.0)))
        for kp in fc_gain.keyframe_points:
            kp.interpolation = 'LINEAR'

        rigs = []
        for idx in range(2):
            arm = bpy.data.armatures.new("SharedRecvRig%d" % idx)
            ob = bpy.data.objects.new("SharedRecvRig%d" % idx, arm)
            scene.collection.objects.link(ob)
            bpy.context.view_layer.objects.active = ob
            bpy.ops.object.mode_set(mode='EDIT')
            arm.edit_bones.new(BONE).tail = (0, 0, 1)
            bpy.ops.object.mode_set(mode='OBJECT')
            adt = ob.animation_data_create()
            adt.action = shared_action
            adt.action_slot = shared_slot
            rigs.append(ob)

        for ob in bpy.context.scene.objects:
            ob.select_set(ob in rigs)
        bpy.context.view_layer.objects.active = rigs[0]
        bpy.ops.object.mode_set(mode='POSE')
        for ob in rigs:
            ob.pose.bones[BONE].select = True

        scene.frame_set(5)
        with bpy.context.temp_override(**view3d()):
            result = bpy.ops.pose.propagate(mode='LAST_KEY')

        loc_keys = {round(kp.co.x, 3): round(kp.co.y, 3) for kp in fc_loc.keyframe_points}
        gain_keys = {round(kp.co.x, 3): round(kp.co.y, 3) for kp in fc_gain.keyframe_points}
        details["propagate_shared_slot_receiver_once"] = {
            "result": sorted(result),
            "loc_keys": loc_keys,
            "gain_keys": gain_keys,
        }
        return (result == {'FINISHED'}
                and loc_keys == {0.0: 1.0, 10.0: 1.0}
                and gain_keys == {0.0: 0.0, 10.0: 5.0, 20.0: 20.0})
    finally:
        del bpy.types.PoseBone.qa_gain


report = {"success": bool(checks) and all(checks.values()), "checks": checks, "details": details}
(OUT / "results.json").write_text(json.dumps(report, indent=2, default=str))
print("ANGELO_POSE_FCURVE_DISPATCH", json.dumps({"success": report["success"], "checks": checks}))
