# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A control rig's match held in the world at every key (motion_world, motion_control_bake.within; 2.2.0 v6 review
r3 M2), in Blender, on a one-bone rig whose pose is 6 mm (armature space) from the planted one, near the 1 cm limit:

* standing still: within at scale 1; refused at a uniform 2x (12 mm), at (2, 1, 1) when the 6 mm lies along X and
  within when it lies along Y (the exact world transform, not its largest axis), under a 2x parent;
* scale keyed 1 -> 2 across the motion: within at the first key, refused at the last (each key's own scale, never
  the one at the playhead), and a turn keyed on the parent alone changes nothing (a turn stretches nothing);
* a motion that replaces the rig's action (``replacing``): the outgoing action's scale keys no longer play, the rig
  holds the 2x it has at the playhead, so every key is measured at 2x (r4 MUST 7);
* what no curve bounds is named for the rig stage to refuse, which runs while the model does (``unbounded``): a
  driver on scale, any constraint on the rig or a parent (a Copy Scale whose influence is keyed from 0, a Copy
  Rotation, which can turn in a scaled space: r4 MUST 6), a bone parent on a moving armature, a vertex parent on a
  mesh that deforms (its shape keys played by an action or the NLA, while the NLA is on), a world-space bone limit on
  a rig that moves as an object (r5 MUST 9), a Limit Rotation with no axis on (it removes shear: r7 MUST 3); a still
  bone parent, a vertex parent on a still mesh and a local-space limit don't, nor a Limit Location that does nothing
  (none turned on, influence 0); a helper a chain bone copies, or a custom-space limit reads, is the chain's, a muted
  copy's isn't (r6 MUST 6, r7 MUST 4);
* what a job is made under holds to the hand-over (frame rate as a value, Time Stretching, Pose Position: r6 MUST
  2-4, r7 MUST 5); a work copy is always posed (r7 MUST 6); a slice owns only the actions nothing outside its work
  scene uses and nobody kept with a fake user (r6 MUST 5, r7 MUST 2); a keyed constraint target weight leaves the
  rig's record steady when scrubbing;
* the independent checks' turn is the short way round (+179.9 and -179.9 degrees are 0.2 apart).

Run: blender --background --factory-startup --python test_blender_motion_world.py (ANGELO_QA_DIR for the report).
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-motion-world-qa"))
OUT.mkdir(parents=True, exist_ok=True)
state = {"success": False, "checks": {}, "details": {}}
FRAMES = (1, 10)


def check(name, value, detail=None):
    state["checks"][name] = bool(value)
    if detail is not None:
        state["details"][name] = detail


class Plan:
    """What ``frame_errors`` reads of a control rig's plan: one handled role, nothing compared by direction."""

    def __init__(self, rig, world):
        self.rig, self.world, self.height = rig, world, 2.0   # 6 mm is 0.3% of the height: the share passes.
        self.handles, self.roles, self.swing_only, self.chains = {"Hips": "Hips"}, {"Hips": "Hips"}, set(), {}


def one_bone(name):
    data = bpy.data.armatures.new(name)
    rig = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    bone = data.edit_bones.new("Hips")
    bone.head, bone.tail = (0.0, 0.0, 1.0), (0.0, 0.0, 1.2)
    bpy.ops.object.mode_set(mode='OBJECT')
    return rig


def measured(rig, offset, frame):
    """``within`` and the world metres of a pose ``offset`` (armature space) from the rig's at ``frame``."""
    from angelo_agent import motion_world
    from angelo_agent.motion_control_bake import frame_errors, within
    scene = bpy.context.scene
    scene.frame_set(frame)
    world = motion_world.of(rig, FRAMES, scene.unit_settings.scale_length or 1.0)
    want = {"Hips": Matrix.Translation(offset) @ rig.data.bones["Hips"].matrix_local}
    result = frame_errors(Plan(rig, world), rig.evaluated_get(bpy.context.evaluated_depsgraph_get()), want, frame)
    return within(*result), round(result[2] * 1000.0, 3)


def standing_cases():
    along_x, along_y = Vector((0.006, 0.0, 0.0)), Vector((0.0, 0.006, 0.0))
    rig = one_bone("Still")
    ok, mm = measured(rig, along_x, 1)
    check("still_at_scale_1_within", ok and abs(mm - 6.0) < 1e-3, mm)
    rig.scale = (2.0, 2.0, 2.0)
    ok, mm = measured(rig, along_x, 1)
    check("still_at_uniform_2x_refused", not ok and abs(mm - 12.0) < 1e-3, mm)
    rig.scale = (2.0, 1.0, 1.0)
    ok_x, mm_x = measured(rig, along_x, 1)
    ok_y, mm_y = measured(rig, along_y, 1)
    check("still_nonuniform_exact_per_direction", not ok_x and ok_y and abs(mm_x - 12.0) < 1e-3 and
          abs(mm_y - 6.0) < 1e-3, [mm_x, mm_y])
    rig.scale = (1.0, 1.0, 1.0)
    parent = bpy.data.objects.new("StillParent", None)
    bpy.context.scene.collection.objects.link(parent)
    parent.scale = (2.0, 2.0, 2.0)
    rig.parent = parent
    ok, mm = measured(rig, along_x, 1)
    check("still_under_a_2x_parent_refused", not ok and abs(mm - 12.0) < 1e-3, mm)


def keyed_cases():
    offset = Vector((0.006, 0.0, 0.0))
    rig = one_bone("Keyed")
    for frame, value in zip(FRAMES, (1.0, 2.0)):
        rig.scale = (value,) * 3
        rig.keyframe_insert("scale", frame=frame)
    first_ok, first_mm = measured(rig, offset, FRAMES[0])
    last_ok, last_mm = measured(rig, offset, FRAMES[1])
    check("keyed_scale_measured_at_each_key", first_ok and not last_ok and abs(first_mm - 6.0) < 1e-3 and
          abs(last_mm - 12.0) < 1e-3, [first_mm, last_mm])
    # The playhead elsewhere: each key still gets its own scale (the bound is read per frame, not at the playhead).
    from angelo_agent import motion_world
    bpy.context.scene.frame_set(FRAMES[0])
    world = motion_world.of(rig, FRAMES, 1.0)
    check("keyed_scale_independent_of_the_playhead", abs(world.stretch(FRAMES[1]) - 2.0) < 1e-6 and
          abs(world.stretch(FRAMES[0]) - 1.0) < 1e-6, [world.stretch(f) for f in FRAMES])
    turning = one_bone("TurningChild")
    parent = bpy.data.objects.new("TurningParent", None)
    bpy.context.scene.collection.objects.link(parent)
    turning.parent = parent
    for frame, angle in zip(FRAMES, (0.0, 1.2)):
        parent.rotation_euler.z = angle
        parent.keyframe_insert("rotation_euler", frame=frame)
    ok, mm = measured(turning, offset, FRAMES[1])
    check("a_turn_stretches_nothing", ok and abs(mm - 6.0) < 1e-3, mm)


def unbounded_cases():
    from angelo_agent import motion_world
    driven = one_bone("Driven")
    driven.driver_add("scale", 0).driver.expression = "1.0"
    copied = one_bone("CopiesScale")
    parent = bpy.data.objects.new("KeyedInfluenceParent", None)
    bpy.context.scene.collection.objects.link(parent)
    copied.parent = parent
    scale = parent.constraints.new('COPY_SCALE')
    for frame, influence in zip(FRAMES, (0.0, 1.0)):   # Off at the playhead, on at a later key.
        scale.influence = influence
        scale.keyframe_insert("influence", frame=frame)
    bpy.context.scene.frame_set(FRAMES[0])
    turned = one_bone("CopiesRotation")
    turned.constraints.new('COPY_ROTATION')
    mover = one_bone("Mover")
    mover.pose.bones["Hips"].keyframe_insert("location", frame=1)
    riding = one_bone("Riding")
    riding.parent, riding.parent_type, riding.parent_bone = mover, 'BONE', "Hips"
    still = one_bone("StillHost")
    seated = one_bone("Seated")
    seated.parent, seated.parent_type, seated.parent_bone = still, 'BONE', "Hips"
    still_mesh = bpy.data.objects.new("StillGround", bpy.data.meshes.new("StillGround"))
    bpy.context.scene.collection.objects.link(still_mesh)
    resting = one_bone("OnAStillVertex")
    resting.parent, resting.parent_type = still_mesh, 'VERTEX'
    mesh = bpy.data.objects.new("Ground", bpy.data.meshes.new("Ground"))
    bpy.context.scene.collection.objects.link(mesh)
    mesh.shape_key_add(name="Basis")
    mesh.shape_key_add(name="Wave").keyframe_insert("value", frame=1)   # It deforms as it plays.
    pinned = one_bone("OnAVertex")
    pinned.parent, pinned.parent_type = mesh, 'VERTEX'
    limited = one_bone("LimitedWhileMoving")
    limit = limited.pose.bones["Hips"].constraints.new('LIMIT_LOCATION')
    limit.owner_space, limit.use_min_z = 'WORLD', True   # A floor: it acts on the bone.
    limited.keyframe_insert("location", frame=1)   # The rig moves as an object: its work copy stands still.
    inert = one_bone("InertLimitWhileMoving")
    inert.pose.bones["Hips"].constraints.new('LIMIT_LOCATION').owner_space = 'WORLD'   # No limit on: does nothing.
    inert.keyframe_insert("location", frame=1)
    unfelt = one_bone("ZeroInfluenceLimit")
    zero = unfelt.pose.bones["Hips"].constraints.new('LIMIT_ROTATION')
    zero.owner_space, zero.use_limit_x, zero.influence = 'WORLD', True, 0.0
    unfelt.keyframe_insert("location", frame=1)
    shear = one_bone("RotationLimitNoAxis")
    shear.pose.bones["Hips"].constraints.new('LIMIT_ROTATION').owner_space = 'WORLD'   # Removes shear (r7 M3).
    shear.keyframe_insert("location", frame=1)
    pushed_mesh = bpy.data.objects.new("PushedGround", bpy.data.meshes.new("PushedGround"))
    bpy.context.scene.collection.objects.link(pushed_mesh)
    pushed_mesh.shape_key_add(name="Basis")
    pushed_mesh.shape_key_add(name="Wave").keyframe_insert("value", frame=1)
    keys_ad = pushed_mesh.data.shape_keys.animation_data
    keys_ad.nla_tracks.new().strips.new("Wave", 1, keys_ad.action)   # Pushed down: played by the NLA (r6 M6).
    keys_ad.action = None
    on_pushed = one_bone("OnAPushedVertex")
    on_pushed.parent, on_pushed.parent_type = pushed_mesh, 'VERTEX'
    nla_off = bpy.data.objects.new("NlaOffGround", bpy.data.meshes.new("NlaOffGround"))
    bpy.context.scene.collection.objects.link(nla_off)
    nla_off.shape_key_add(name="Basis")
    nla_off.shape_key_add(name="Wave").keyframe_insert("value", frame=1)
    off_ad = nla_off.data.shape_keys.animation_data
    off_ad.nla_tracks.new().strips.new("Wave", 1, off_ad.action)
    off_ad.action, off_ad.use_nla = None, False   # The NLA turned off: nothing plays (r7 MUST 4).
    on_nla_off = one_bone("OnAVertexNlaOff")
    on_nla_off.parent, on_nla_off.parent_type = nla_off, 'VERTEX'
    local = one_bone("LimitedLocally")
    local.pose.bones["Hips"].constraints.new('LIMIT_LOCATION').owner_space = 'LOCAL'
    local.keyframe_insert("location", frame=1)
    found = {obj.name: motion_world.unbounded(obj) for obj in (driven, copied, turned, riding, seated, pinned,
                                                               resting, limited, local, inert, unfelt, on_pushed,
                                                               shear, on_nla_off)}
    # Only what really moves it: a vertex parent on a mesh that deforms, a world-space limit while the rig moves
    # (r5 MUST 9 as the coordinator scoped it); never one on a still mesh, nor a local-space limit.
    check("vertex_parents_and_world_limits_are_named_only_when_they_move", bool(found["OnAVertex"]) and
          found["OnAStillVertex"] is None and bool(found["LimitedWhileMoving"]) and found["LimitedLocally"] is None,
          found)
    check("what_no_curve_bounds_is_named", bool(found["Driven"]) and bool(found["CopiesScale"]) and
          bool(found["CopiesRotation"]) and bool(found["Riding"]), found)
    check("a_still_bone_parent_is_bounded", found["Seated"] is None, found)
    check("a_limit_that_does_nothing_is_never_refused", found["InertLimitWhileMoving"] is None and
          found["ZeroInfluenceLimit"] is None, found)
    check("a_shape_key_motion_played_by_the_nla_deforms", bool(found["OnAPushedVertex"]) and
          found["OnAVertexNlaOff"] is None, found)
    check("a_rotation_limit_with_no_axis_still_acts", bool(found["RotationLimitNoAxis"]), found)


def helper_chain_case():
    """The chain's bones include a helper a chain bone copies (Copy Transforms), not only its parents (r6 MUST 6): a
    world-space floor on that helper while the rig moves is refused; without the copy, the helper isn't the chain's."""
    from types import SimpleNamespace
    from angelo_agent import motion_world
    found, stored = {}, {}
    for label, copies in (("copied", True), ("apart", False), ("muted", "muted"), ("custom_space", "space"),
                          ("muted_keyed", "keyed"), ("index_keyed", "index"), ("dot_keyed", "dot")):
        rig = one_bone("Helper" + label)
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode='EDIT')
        helper = rig.data.edit_bones.new("Helper")
        helper.head, helper.tail = (0.5, 0.0, 1.0), (0.5, 0.0, 1.2)
        bpy.ops.object.mode_set(mode='OBJECT')
        floor = rig.pose.bones["Helper"].constraints.new('LIMIT_LOCATION')
        floor.owner_space, floor.use_min_z = 'WORLD', True
        if copies in (True, "muted", "keyed", "index", "dot"):
            copy = rig.pose.bones["Hips"].constraints.new('COPY_TRANSFORMS')
            copy.target, copy.subtarget = rig, "Helper"
            copy.enabled = copies is True   # Muted: Blender doesn't evaluate it (r7 MUST 4).
            if copies in ("keyed", "index", "dot"):   # Muted at the playhead, keyed on later: plays in a gap (r8-r11).
                path = 'pose.bones["Hips"].constraints%s[%s].enabled' % (
                    "." if copies == "dot" else "",   # ``constraints.[0]``: the same member (r11 MUST 2).
                    '"%s"' % copy.name if copies == "keyed" else len(rig.pose.bones["Hips"].constraints) - 1)
                from angelo_agent import anim_channels   # The path stored as written, by index (r10 MUST 2).
                rig.animation_data_create().action = bpy.data.actions.new("Enables" + label)
                rig.animation_data.action_slot = rig.animation_data.action.slots.new('OBJECT', rig.name)
                curve = anim_channels.channelbag(rig, ensure=True).fcurves.new(path)
                curve.keyframe_points.insert(1, 0.0)
                curve.keyframe_points.insert(10, 1.0)
                stored[label] = curve.data_path
                bpy.context.scene.frame_set(10)
                stored[label + "_plays"] = copy.enabled   # It does switch on while it plays.
                bpy.context.scene.frame_set(1)
        elif copies == "space":   # A custom-space limit reads the helper as its space (r7 MUST 4).
            limit = rig.pose.bones["Hips"].constraints.new('LIMIT_LOCATION')
            limit.owner_space, limit.space_object, limit.space_subtarget = 'CUSTOM', rig, "Helper"
            limit.use_min_z = True
        rig.keyframe_insert("location", frame=1)
        plan = SimpleNamespace(roles={"Hips": "Hips"}, handles={"Hips": "Hips"}, order=())
        found[label] = motion_world.unbounded(rig, motion_world.plan_bones(rig, plan))
    check("a_helper_the_chain_copies_counts", bool(found["copied"]) and found["apart"] is None and
          found["muted"] is None and bool(found["custom_space"]) and bool(found["muted_keyed"]) and
          bool(found["index_keyed"]) and bool(found["dot_keyed"]), found)
    check("an_index_path_that_switches_it_on_counts", stored.get("index_keyed", "").endswith("constraints[0].enabled")
          and stored.get("index_keyed_plays") is True and stored.get("muted_keyed_plays") is True and
          stored.get("dot_keyed_plays") is True, stored)
    from angelo_agent.ik_controls import IK_NAME
    from angelo_agent.motion_world import takes_over
    takes = {}
    for label, kind, name in (("keyed_influence", 'COPY_TRANSFORMS', "Copy Transforms"),
                              ("angelo_ik_name_on_no_limb", 'COPY_TRANSFORMS', IK_NAME),   # Only installed limbs
                              ("target_weight", 'ARMATURE', "Armature"), ("nla_influence", 'COPY_TRANSFORMS', "Copy"),
                              ("still", 'COPY_TRANSFORMS', "Copy")):   # are Angelo IK's (r11/r12 MUST 1).
        rig = one_bone("Takeover" + label)
        c = rig.pose.bones["Hips"].constraints.new(kind)
        c.name = name
        if kind == 'ARMATURE':
            c.targets.new()
            path = 'pose.bones["Hips"].constraints["%s"].targets[0].weight' % c.name
        else:
            path = 'pose.bones["Hips"].constraints["%s"].influence' % c.name
        if label != "still":
            rig.keyframe_insert(path, frame=1)
        if label == "nla_influence":   # Played only by the NLA: pushed down, no active action.
            ad = rig.animation_data
            ad.nla_tracks.new().strips.new("Influence", 1, ad.action)
            ad.action = None
        takes[label] = bool(takes_over(rig))   # It names what it found (truthy) or None.
    check("a_constraint_keyed_to_take_over_counts", takes == {
        "keyed_influence": True, "angelo_ik_name_on_no_limb": True, "target_weight": True, "nla_influence": True,
        "still": False}, takes)
    odd = 'pose.bones["hips.constraints["].constraints["Copies]Helper"].enabled'   # Quoted names hold anything.
    check("a_path_is_read_from_its_start", motion_world._subscripts(odd)[-1] == (len(odd) - len(".enabled") - 1,
                                                                                  "constraints"),
          motion_world._subscripts(odd))


def conditions_case():
    """What a job is made under holds to the hand-over (motion_conditions.hold; r6 MUST 2, 3, 4): the frame rate the
    work scene started with, no Time Stretching, the rig in Pose Position; each change refused with its translated
    template, nothing changed: all held passes."""
    from types import SimpleNamespace
    from angelo_agent import motion_conditions
    scene = bpy.context.scene
    rig = one_bone("Conditions")
    runner = SimpleNamespace(scene=scene, target=rig, work=SimpleNamespace(fps=motion_conditions.fps(scene)))
    outcomes = {}

    def outcome(label):
        try:
            motion_conditions.hold(runner)
            outcomes[label] = None
        except Exception as error:   # noqa: BLE001 - a refusal is the expected outcome.
            outcomes[label] = getattr(error, "template", None) and str(error)
    outcome("held")
    start = scene.render.fps
    scene.render.fps = start * 2   # Also what a project-wide edit does: the start rate is a value (r7 MUST 5).
    outcome("frame_rate")
    scene.render.fps = start
    scene.render.frame_map_old, scene.render.frame_map_new = 100, 200
    outcome("stretched")
    scene.render.frame_map_old = scene.render.frame_map_new = 100
    rig.data.pose_position = 'REST'
    outcome("rest")
    rig.data.pose_position = 'POSE'
    outcome("held_again")
    rig.data.driver_add("pose_position")   # Animation could switch it to Rest where a pose is read (r8 MUST 5).
    outcome("animated")
    rig.data.driver_remove("pose_position")
    meta = SimpleNamespace(action=None, strips=[SimpleNamespace(action=None, strips=[
        SimpleNamespace(action="deep", strips=[])])])   # A meta strip's children, however deep (r9 MUST 4).
    outcomes["meta_strips"] = list(motion_conditions._strip_actions([meta])) == ["deep"] or "missed"
    from angelo_agent import anim_channels   # ``pose_position.`` sets the same property (r11 MUST 4).
    data_ad = rig.data.animation_data_create()
    data_ad.action = bpy.data.actions.new("PosePositionDotted")
    data_ad.action_slot = data_ad.action.slots.new('ARMATURE', rig.data.name)
    anim_channels.channelbag(rig.data, ensure=True).fcurves.new("pose_position.")
    outcome("dotted")
    rig.data.animation_data_clear()
    rig.keyframe_insert("location", frame=1)   # The object's own channel into its armature (r12 MUST 3).
    anim_channels.channelbag(rig).fcurves.new("data.pose_position")
    outcome("object_owned")
    anim_channels.channelbag(rig).fcurves.remove(anim_channels.channelbag(rig).fcurves.find("data.pose_position"))
    check("each_changed_condition_is_refused_translated", outcomes["held"] is None and outcomes["held_again"] is None
          and all(outcomes[k] is True or outcomes[k] and outcomes[k] != "missed"
                  for k in ("frame_rate", "stretched", "rest", "animated", "meta_strips", "dotted", "object_owned")),
          outcomes)


def ownership_case():
    """Of the actions made during a job's slice, the job owns only those nothing outside its work scene uses: a frame
    handler keying the person's prop makes the prop's own action (r6 MUST 5); an action the job makes and hasn't
    attached yet is the job's. Closing the work scene removes the job's and keeps the person's."""
    from angelo_agent import motion_workspace
    prop = bpy.data.objects.new("PersonsProp", None)
    bpy.context.scene.collection.objects.link(prop)
    work = motion_workspace.Workspace(bpy.context.scene)
    with work.override():
        prop.keyframe_insert("location", frame=1)   # What a person's frame handler may do during a slice.
        loose = work.adopt(bpy.data.actions.new("JobsLooseAction"))   # Registered where the job makes it.
        clip = bpy.data.actions.new("PersonsKeptClip")   # A handler keeping a clip (r7 MUST 2).
        clip.use_fake_user = True
        held = bpy.data.actions.new("HandlerHeldAction")   # A handler holding one for later (r8 MUST 2).
        later = work.adopt(bpy.data.actions.new("JobsAdoptedLater"))
    later.use_fake_user = True   # Someone kept the job's action between slices: theirs now, whatever cleans up.
    theirs = prop.animation_data.action
    owned = {"prop": work.mine(theirs), "loose": work.mine(loose), "clip": work.mine(clip), "held": work.mine(held),
             "removable": sorted(a.name for a in work.removable_actions())}
    work.scene.render.fps = 99   # An edit to every scene: the next slice works at the job's own rate (r8 MUST 4).
    with work.override():
        rate = work.scene.render.fps
        start = (work.scene.render.fps, work.scene.render.fps_base)
        work.scene.render.fps, work.scene.render.fps_base = start[0] * 2, 2.0   # Same ratio, another pair (r12 MUST 2).
        timed = motion_workspace.scene_fps(work.scene)   # (r10 MUST 3: anchors, staged keys, measures read this.)
    disturbed = (work.rate_disturbed, (work.scene.render.fps, work.scene.render.fps_base) == start)
    with work.override():   # Retained action references a job's: neither goes (r10 MUST 1).
        source = work.adopt(bpy.data.actions.new("JobsReferenced"))
        keeper = work.adopt(bpy.data.actions.new("JobsKeptByAHandler"))
    keeper.use_fake_user = True
    keeper["source"] = source   # A handler keeps one and stores the other in its custom property.
    rest = one_bone("ShownAtRest")
    rest.data.pose_position = 'REST'
    rest.data["blend"] = 0.0   # Its armature's own animation plays on the copy (r12 MUST 5), reading the copy (MUST 4).
    blend = rest.data.driver_add('["blend"]').driver
    reads = blend.variables.new()
    reads.name, blend.expression = "x", "x"
    reads.targets[0].id = rest
    reads.targets[0].data_path = "location.x"
    rest.location.x = 1.5
    from angelo_agent.rig_pose_write import PlainPoses
    made = work.copy_rig(rest)
    drivers = made.data.animation_data.drivers if made.data.animation_data else ()
    made.location.x = 4.0   # Different inputs: each driver plays its own object's (r13 SHOULD).
    played = round(work.evaluated(made).data["blend"], 4)
    bpy.context.view_layer.update()
    theirs_played = round(rest.evaluated_get(bpy.context.evaluated_depsgraph_get()).data["blend"], 4)
    probe = one_bone("PlainProbe")   # An animated armature is evaluated, never computed (r12 MUST 4).
    probe.pose.bones["Hips"].keyframe_insert("location", frame=1)
    plain_before = PlainPoses.plain(probe)
    probe.data["blend"] = 0.0
    probe.data.keyframe_insert('["blend"]', frame=1)
    posed = (made.data.pose_position, bool(drivers) and drivers[0].driver.variables[0].targets[0].id == made,
             plain_before, PlainPoses.plain(probe), played, theirs_played)
    work.close()
    kept = all(n in bpy.data.actions for n in (theirs.name, "PersonsKeptClip", "HandlerHeldAction",
                                               "JobsAdoptedLater", "JobsReferenced", "JobsKeptByAHandler")) and \
        "JobsLooseAction" not in bpy.data.actions and bpy.data.actions["JobsKeptByAHandler"].get("source") is not None
    check("only_the_jobs_own_actions_are_its", owned == {"prop": False, "loose": True, "clip": False, "held": False,
                                                          "removable": ["JobsLooseAction"]} and kept,
          dict(owned, kept=kept))
    check("a_slice_works_at_the_jobs_own_rate", rate == round(work.fps) and abs(timed - work.fps) < 1e-9 and
          disturbed == ((start[0] * 2, 2.0), True), (rate, timed, disturbed))
    check("a_work_copy_is_always_posed", posed == ('POSE', True, True, False, 4.0, 1.5) and
          rest.data.pose_position == 'REST', posed)


def revision_scrub_case():
    """A keyed Armature constraint target weight is the action's, not the rig's record: the record is the same at
    every frame (r6 SHOULD), and a target change still shows."""
    from angelo_agent import motion_revision
    rig = one_bone("ScrubbedWeight")
    other = one_bone("ScrubTarget")
    arm = rig.pose.bones["Hips"].constraints.new('ARMATURE')
    target = arm.targets.new()
    target.target, target.subtarget = other, "Hips"
    for frame, weight in zip(FRAMES, (0.2, 0.9)):
        target.weight = weight
        rig.keyframe_insert('pose.bones["Hips"].constraints["%s"].targets[0].weight' % arm.name, frame=frame)
    prints = []
    for frame in FRAMES:
        bpy.context.scene.frame_set(frame)
        prints.append(motion_revision.rig_print(rig, skip_action=True, scene=bpy.context.scene))
    target.subtarget = ""
    changed = motion_revision.rig_print(rig, skip_action=True, scene=bpy.context.scene)
    check("a_keyed_target_weight_is_steady_when_scrubbing", prints[0] == prints[1] and changed != prints[0], None)


def replacing_cases():
    """The outgoing action keys the rig's scale 1 -> 2; with the playhead at the 2x key, the new action (no object
    keys) leaves the rig at 2x: replacing measures every key at 2x, keeping measures the curve."""
    from angelo_agent import motion_world
    rig = one_bone("Replaced")
    for frame, value in zip(FRAMES, (1.0, 2.0)):
        rig.scale = (value,) * 3
        rig.keyframe_insert("scale", frame=frame)
    bpy.context.scene.frame_set(FRAMES[1])
    kept = motion_world.of(rig, FRAMES, 1.0)
    replaced = motion_world.of(rig, FRAMES, 1.0, replacing=True)
    stretches = {"kept": [kept.stretch(f) for f in FRAMES], "replaced": [replaced.stretch(f) for f in FRAMES]}
    check("replacing_measures_the_scale_the_rig_holds", abs(stretches["kept"][0] - 1.0) < 1e-6 and
          all(abs(v - 2.0) < 1e-6 for v in stretches["replaced"]), stretches)
    check("a_changed_size_reads_as_another_world", kept != replaced and replaced == motion_world.of(
        rig, FRAMES, 1.0, replacing=True), None)
    # The swap itself, as Blender plays it: an action keying no object scale replaces the outgoing one at the 2x key;
    # every frame then plays the scale the rig holds, the one the bound measured.
    swapped = bpy.data.actions.new("ReplacementMotion")
    rig.animation_data.action = swapped
    played = []
    for frame in FRAMES:
        bpy.context.scene.frame_set(frame)
        played.append(max(abs(v) for v in rig.matrix_world.to_scale()))
    check("the_swap_plays_the_held_scale_the_bound_measured", all(abs(v - replaced.stretch(f)) < 1e-5
                                                                   for v, f in zip(played, FRAMES)), played)


def layered_scale_case():
    """A control rig under a parent whose base layer (index 0) is muted or empty while a playing Add layer (index 1)
    keys uniform scale 0.75 at full influence: action_layers.cc reserves raw evaluation for layer index 0 only, so
    Blender blends the upper layer over unit scale and plays 1.75 (stretching a 6 mm armature offset to 10.5 mm, past
    1 cm), and motion_world refuses raw-curve bounds rather than undercounting it at 0.75."""
    from angelo_agent import motion_world
    rig = one_bone("LayeredChild")
    parent = bpy.data.objects.new("LayeredParent", None)
    bpy.context.scene.collection.objects.link(parent)
    rig.parent = parent
    ad = parent.animation_data_create()
    action = bpy.data.actions.new("LayeredParentScale")
    slot = action.slots.new('OBJECT', parent.name)
    ad.action, ad.action_slot = action, slot
    base_layer = action.layers.new("Base")
    base_bag = base_layer.strips.new(type='KEYFRAME').channelbag(slot, ensure=True)
    for i in range(3):
        c = base_bag.fcurves.new("scale", index=i)
        for frame in FRAMES:
            c.keyframe_points.insert(frame, 1.0)
    base_layer.mute = True
    add_layer = action.layers.new("AddScale")
    add_layer.mix_mode = 'ADD'
    add_layer.influence = 1.0
    add_bag = add_layer.strips.new(type='KEYFRAME').channelbag(slot, ensure=True)
    for i in range(3):
        c = add_bag.fcurves.new("scale", index=i)
        for frame in FRAMES:
            c.keyframe_points.insert(frame, 0.75)

    def _eval_and_check():
        bpy.context.scene.frame_set(FRAMES[1])
        bpy.context.scene.frame_set(FRAMES[0])
        deps = bpy.context.evaluated_depsgraph_get()
        played = tuple(round(v, 5) for v in parent.evaluated_get(deps).matrix_world.to_scale())
        why = motion_world.unbounded(rig)
        refused = False
        try:
            motion_world.of(rig, FRAMES, 1.0)
        except ValueError:
            refused = True
        return played, why, refused

    muted_played, muted_why, muted_refused = _eval_and_check()
    # Unmute layer 0 and empty its curves: empty index 0 + playing index 1 Add scale 0.75 still plays 1.75.
    base_layer.mute = False
    for c in list(base_bag.fcurves):
        base_bag.fcurves.remove(c)
    empty_played, empty_why, empty_refused = _eval_and_check()
    # Muting the upper layer and keying layer 0 alone is admitted and follows layer 0's scale.
    add_layer.mute = True
    for i in range(3):
        c = base_bag.fcurves.new("scale", index=i)
        for frame in FRAMES:
            c.keyframe_points.insert(frame, 1.5)
    bpy.context.scene.frame_set(FRAMES[1])
    bpy.context.scene.frame_set(FRAMES[0])
    base_why = motion_world.unbounded(rig)
    base_stretch = motion_world.of(rig, FRAMES, 1.0).stretch(FRAMES[0])
    # Soloing the upper Add layer still blends over defaults (1.75) and is refused; soloing layer 0 alone is admitted.
    add_layer.mute = False
    add_layer.solo = True
    solo_upper_played, solo_upper_why, solo_upper_refused = _eval_and_check()
    add_layer.solo = False
    base_layer.solo = True
    bpy.context.scene.frame_set(FRAMES[1])
    bpy.context.scene.frame_set(FRAMES[0])
    solo_base_why = motion_world.unbounded(rig)
    solo_base_stretch = motion_world.of(rig, FRAMES, 1.0).stretch(FRAMES[0])
    check("upper_add_scale_over_muted_or_empty_base_plays_1_75_and_is_refused",
          all(abs(v - 1.75) < 1e-4 for v in muted_played) and bool(muted_why) and muted_refused
          and all(abs(v - 1.75) < 1e-4 for v in empty_played) and bool(empty_why) and empty_refused
          and base_why is None and abs(base_stretch - 1.5) < 1e-6
          and all(abs(v - 1.75) < 1e-4 for v in solo_upper_played) and bool(solo_upper_why) and solo_upper_refused
          and solo_base_why is None and abs(solo_base_stretch - 1.5) < 1e-6,
          {"muted": [muted_played, muted_why, muted_refused],
           "empty": [empty_played, empty_why, empty_refused],
           "base_only": [base_why, base_stretch],
           "solo_upper": [solo_upper_played, solo_upper_why, solo_upper_refused],
           "solo_base": [solo_base_why, solo_base_stretch]})


def wrap_case():
    import math
    from mathutils import Quaternion
    import motion_control_qa as qa
    a = Quaternion((0.0, 0.0, 1.0), math.radians(179.9))
    b = Quaternion((0.0, 0.0, 1.0), math.radians(-179.9))
    check("the_independent_turn_is_the_short_way_round", abs(qa.shortest_deg(a, b) - 0.2) < 0.01,
          qa.shortest_deg(a, b))


def animation_layer_read_cases():
    """Real-Blender checks for W-12 Q0 fixes: empty F-Curve scale bound, ValidationReader empty/muted curves,
    replacement policy and per-axis 100% REPLACE parent scale, and muted/muted-solo In-between playback."""
    from types import SimpleNamespace as NS
    from angelo_agent import (
        motion_control_rig, motion_layers, motion_revision, motion_workspace, motion_world,
        validation_checks, validation_reader,
    )
    scene = bpy.context.scene

    def _empty_curve(obj, path, index):
        ad = obj.animation_data_create()
        if ad.action is None:
            ad.action = bpy.data.actions.new(obj.name + "Action")
            ad.action_slot = ad.action.slots.new('OBJECT', obj.name)
        layer = ad.action.layers[0] if len(ad.action.layers) else ad.action.layers.new("Base")
        strip = layer.strips[0] if len(layer.strips) else layer.strips.new(type='KEYFRAME')
        bag = strip.channelbag(ad.action_slot, ensure=True)
        fcu = bag.fcurves.new(path, index=index)
        fcu.keyframe_points.insert(1, 1.0)
        mod = fcu.modifiers.new('GENERATOR')
        fcu.keyframe_points.remove(fcu.keyframe_points[0])
        fcu.modifiers.remove(mod)
        return ad.action, fcu

    # MUST 1 + SHOULD 1: Empty scale F-Curve on rig parent's Base + static X scale = 3, verified with BOTH
    # Base active (which triggers the release-base bug!) and empty upper layer active.
    parent = bpy.data.objects.new("EmptyScaleParent", None)
    scene.collection.objects.link(parent)
    parent.scale = (3.0, 1.0, 1.0)
    action, empty_fcu = _empty_curve(parent, "scale", 0)
    upper = action.layers.new("UpperEmpty")
    rig = one_bone("EmptyScaleRig")
    rig.parent = parent
    base_bag = action.layers[0].strips[0].channelbag(parent.animation_data.action_slot)
    loc_fcu = base_bag.fcurves.new("location", index=0)
    loc_fcu.keyframe_points.insert(1, 0.0)
    loc_fcu.keyframe_points.insert(10, 2.0)
    # Base active: release base read the empty scale curve as 0.0 and reported 1.0 (6 mm) instead of 3.0 (18 mm)!
    action.layers.active = action.layers[0]
    scene.frame_set(1)
    eval_rig = rig.evaluated_get(bpy.context.evaluated_depsgraph_get())
    actual_x_stretch = (eval_rig.matrix_world.to_3x3() @ Vector((1.0, 0.0, 0.0))).length
    actual_mm = (eval_rig.matrix_world.to_3x3() @ Vector((0.006, 0.0, 0.0))).length * 1000.0
    world_base_active = motion_world.of(rig, FRAMES, 1.0)
    base_active_mm = world_base_active.metres(Vector((0.006, 0.0, 0.0)), 1) * 1000.0
    # Upper empty layer active: must match Base active and Blender's evaluated matrix_world.
    action.layers.active = upper
    world_upper_active = motion_world.of(rig, FRAMES, 1.0)
    upper_active_mm = world_upper_active.metres(Vector((0.006, 0.0, 0.0)), 1) * 1000.0
    check("empty_scale_fcurve_matches_evaluated_world_matrix",
          empty_fcu.is_empty is True and abs(actual_x_stretch - 3.0) < 1e-5
          and abs(world_base_active.stretch(1) - actual_x_stretch) < 1e-5
          and abs(world_base_active.stretch(10) - actual_x_stretch) < 1e-5
          and abs(base_active_mm - actual_mm) < 1e-4
          and abs(world_upper_active.stretch(1) - actual_x_stretch) < 1e-5
          and abs(world_upper_active.stretch(10) - actual_x_stretch) < 1e-5
          and abs(upper_active_mm - actual_mm) < 1e-4,
          {"is_empty": empty_fcu.is_empty, "actual_x": actual_x_stretch,
           "base_active": [world_base_active.stretch(1), world_base_active.stretch(10)],
           "upper_active": [world_upper_active.stretch(1), world_upper_active.stretch(10)],
           "mm": [base_active_mm, upper_active_mm, actual_mm]})

    # MUST 2: Direct animation verification skips empty and muted F-Curves in real Blender.
    val_empty = bpy.data.objects.new("ValEmptyLoc", None)
    scene.collection.objects.link(val_empty)
    val_empty.location = (2.0, 0.0, 0.0)
    val_act, val_x_fcu = _empty_curve(val_empty, "location", 0)
    val_bag = val_act.layers[0].strips[0].channelbag(val_empty.animation_data.action_slot)
    for axis, end_val in ((1, 5.0), (2, 6.0)):
        c = val_bag.fcurves.new("location", index=axis)
        c.keyframe_points.insert(1, 0.0)
        c.keyframe_points.insert(10, end_val)
    val_act.layers.active = val_act.layers.new("UpperEmpty")
    scene.frame_set(10)
    eval_loc_x = val_empty.evaluated_get(bpy.context.evaluated_depsgraph_get()).location.x
    tid = "scn:" + "b" * 32 + ":1"
    reader = validation_reader.ValidationReader(NS(objects={tid: val_empty}))
    ok_empty, det_empty = validation_checks.evaluate_check(reader, {
        "kind": "animation", "target": tid, "property": "location", "require_keyframes": False,
        "samples": [{"frame": 10, "expected": [0.0, 5.0, 6.0]}], "tolerance": 1e-4,
    })
    val_muted = bpy.data.objects.new("ValMutedUpper", None)
    scene.collection.objects.link(val_muted)
    for frame, vec in ((1, (0.0, 0.0, 0.0)), (10, (1.0, 2.0, 3.0))):
        val_muted.location = vec
        val_muted.keyframe_insert("location", frame=frame)
    vm_act, vm_slot = val_muted.animation_data.action, val_muted.animation_data.action_slot
    vm_upper = vm_act.layers.new("MutedCurvesUpper")
    vm_act.layers.active = vm_upper
    vm_strip = vm_upper.strips.new(type='KEYFRAME')
    vm_ubag = vm_strip.channelbag(vm_slot, ensure=True)
    for axis in range(3):
        mc = vm_ubag.fcurves.new("location", index=axis)
        mc.keyframe_points.insert(10, 99.0)
        mc.mute = True
    scene.frame_set(10)
    eval_vm = tuple(round(v, 5) for v in val_muted.evaluated_get(bpy.context.evaluated_depsgraph_get()).location)
    reader_vm = validation_reader.ValidationReader(NS(objects={tid: val_muted}))
    ok_muted, det_muted = validation_checks.evaluate_check(reader_vm, {
        "kind": "animation", "target": tid, "property": "location", "require_keyframes": True,
        "samples": [{"frame": 10, "expected": [1.0, 2.0, 3.0]}], "tolerance": 1e-4,
    })
    check("validation_reader_skips_empty_and_muted_curves_matching_blender",
          val_x_fcu.is_empty is True and abs(eval_loc_x - 2.0) < 1e-5 and not ok_empty
          and eval_vm == (1.0, 2.0, 3.0) and ok_muted,
          {"eval_loc_x": eval_loc_x, "ok_empty": ok_empty, "det_empty": det_empty,
           "eval_vm": eval_vm, "ok_muted": ok_muted, "det_muted": det_muted})

    # MUST 3: Own layered scale allowed when replacing=True; parent 100% REPLACE scale supported vs blend refused.
    own_layered = one_bone("OwnLayeredScale")
    for frame, s in ((1, 1.0), (10, 2.0)):
        own_layered.scale = (s, s, s)
        own_layered.keyframe_insert("scale", frame=frame)
    ol_act, ol_slot = own_layered.animation_data.action, own_layered.animation_data.action_slot
    ol_upper = ol_act.layers.new("OffsetScale")
    ol_upper.mix_mode, ol_upper.influence = 'OFFSET', 0.5
    ol_bag = ol_upper.strips.new(type='KEYFRAME').channelbag(ol_slot, ensure=True)
    for axis in range(3):
        c = ol_bag.fcurves.new("scale", index=axis)
        c.keyframe_points.insert(1, 1.0)
        c.keyframe_points.insert(10, 3.0)
    scene.frame_set(10)
    held_scale = max(abs(v) for v in own_layered.evaluated_get(bpy.context.evaluated_depsgraph_get()).matrix_world.to_scale())
    refused_retained = motion_world.unbounded(own_layered, replacing=False)
    allowed_replaced = motion_world.unbounded(own_layered, replacing=True)
    replaced_world = motion_world.of(own_layered, FRAMES, 1.0, replacing=True)
    rep_parent = bpy.data.objects.new("ReplaceScaleParent", None)
    scene.collection.objects.link(rep_parent)
    for frame, s in ((1, 1.0), (10, 2.0)):
        rep_parent.scale = (s, s, s)
        rep_parent.keyframe_insert("scale", frame=frame)
    rp_act, rp_slot = rep_parent.animation_data.action, rep_parent.animation_data.action_slot
    rp_top = rp_act.layers.new("FullReplace")
    rp_top.mix_mode, rp_top.influence = 'REPLACE', 1.0
    rp_act.layers.active = rp_top
    rp_bag = rp_top.strips.new(type='KEYFRAME').channelbag(rp_slot, ensure=True)
    for axis in range(3):
        c = rp_bag.fcurves.new("scale", index=axis)
        c.keyframe_points.insert(1, 1.5)
        c.keyframe_points.insert(10, 4.0)
    rep_child = one_bone("ReplaceScaleChild")
    rep_child.parent = rep_parent
    rp_unbounded = motion_world.unbounded(rep_child, replacing=True)
    rp_world = motion_world.of(rep_child, FRAMES, 1.0, replacing=True)
    rp_eval = []
    for f in FRAMES:
        scene.frame_set(f)
        rp_eval.append(max(abs(v) for v in rep_child.evaluated_get(bpy.context.evaluated_depsgraph_get()).matrix_world.to_scale()))
    rp_top.mix_mode, rp_top.influence = 'OFFSET', 0.5
    rp_blend_refused = motion_world.unbounded(rep_child, replacing=True)
    check("scale_guard_allows_replaced_own_stack_and_parent_full_replace",
          bool(refused_retained) and allowed_replaced is None
          and abs(replaced_world.stretch(1) - held_scale) < 1e-4
          and rp_unbounded is None
          and abs(rp_world.stretch(1) - rp_eval[0]) < 1e-5
          and abs(rp_world.stretch(10) - rp_eval[1]) < 1e-5
          and bool(rp_blend_refused),
          {"refused_retained": refused_retained, "allowed_replaced": allowed_replaced,
           "held_scale": held_scale, "replaced": replaced_world.stretch(1),
           "rp_world": [rp_world.stretch(1), rp_world.stretch(10)], "rp_eval": rp_eval,
           "rp_blend_refused": rp_blend_refused})

    # MUST 4: Muted upper layer with keyed Copy Transforms (influence 1.0, live 0.0) & muted+solo layer.
    fk = one_bone("MutedConstraintRig")
    target = bpy.data.objects.new("MutedConstraintTarget", None)
    scene.collection.objects.link(target)
    con = fk.pose.bones["Hips"].constraints.new('COPY_TRANSFORMS')
    con.target, con.influence = target, 0.0
    for f, y in ((1, 0.0), (20, 0.5)):
        fk.pose.bones["Hips"].location = (0.0, y, 0.0)
        fk.pose.bones["Hips"].keyframe_insert("location", frame=f)
    fk_act, fk_slot = fk.animation_data.action, fk.animation_data.action_slot
    fk_upper = fk_act.layers.new("MutedCopy")
    fk_upper.mute = True
    fk_act.layers.active = fk_upper
    fk_ubag = fk_upper.strips.new(type='KEYFRAME').channelbag(fk_slot, ensure=True)
    c_path = 'pose.bones["Hips"].constraints["%s"].influence' % con.name
    cfcu = fk_ubag.fcurves.new(c_path, index=0)
    cfcu.keyframe_points.insert(1, 1.0)
    cfcu.keyframe_points.insert(20, 1.0)
    admitted_muted = not motion_layers.absolute_refused(fk)
    fk_upper.solo = True   # Muted + solo must NOT falsely refuse admission!
    admitted_muted_solo = not motion_layers.absolute_refused(fk)
    snap = motion_workspace.values_at(fk, 1)
    work = motion_workspace.Workspace(scene)
    try:
        with work.override():
            copy = work.copy_rig(fk, snap)
            copy_inf = copy.pose.bones["Hips"].constraints[con.name].influence
            copy_driven = motion_control_rig._own_driven(copy, "Hips")
    finally:
        work.close()
    rev_paths = motion_revision.animated_paths(fk, action=True)
    rp_before = motion_revision.rig_print(fk, skip_action=True, scene=scene)
    con.influence = 0.5
    rp_after = motion_revision.rig_print(fk, skip_action=True, scene=scene)
    con.influence = 0.0
    ap_before = motion_revision.action_print(fk)
    cfcu.keyframe_points[0].co.y = 0.75
    ap_after = motion_revision.action_print(fk)
    check("muted_and_muted_solo_constraint_layer_skipped_in_playback_but_fingerprinted",
          admitted_muted and admitted_muted_solo and (c_path, 0) not in snap
          and abs(copy_inf) < 1e-6 and not copy_driven and c_path not in rev_paths
          and rp_before != rp_after and ap_before != ap_after,
          {"admitted_muted": admitted_muted, "admitted_muted_solo": admitted_muted_solo,
           "c_in_snap": (c_path, 0) in snap, "copy_inf": copy_inf, "copy_driven": copy_driven,
           "c_in_rev": c_path in rev_paths, "rig_print_tracks_live": rp_before != rp_after,
           "action_print_tracks_muted": ap_before != ap_after})


def r2_review_layer_cases():
    """Real-Blender checks for r2 review MUST-1..MUST-7 and SHOULD-1 (against evaluated Blender output and actual
    rig-probe, refresh, merge, and handover entrypoints)."""
    import math
    from types import SimpleNamespace as NS
    from angelo_agent import (
        job_motion, job_motion_apply, job_motion_between, motion_layers, motion_revision,
        motion_steps, motion_workspace, motion_world, validation_checks, validation_reader,
    )
    from qa_humanoid import humanoid
    scene = bpy.context.scene

    def _multi_bone(name, extra_bones):
        rig = one_bone(name)
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode='EDIT')
        for bname, head, tail in extra_bones:
            b = rig.data.edit_bones.new(bname)
            b.head, b.tail = head, tail
            b.parent = rig.data.edit_bones["Hips"]
        bpy.ops.object.mode_set(mode='OBJECT')
        return rig

    def _make_empty_fcurve(obj, path, index):
        ad = obj.animation_data_create()
        if ad.action is None:
            ad.action = bpy.data.actions.new(obj.name + "Action")
            ad.action_slot = ad.action.slots.new('OBJECT', obj.name)
        layer = ad.action.layers[0] if len(ad.action.layers) else ad.action.layers.new("Base")
        strip = layer.strips[0] if len(layer.strips) else layer.strips.new(type='KEYFRAME')
        bag = strip.channelbag(ad.action_slot, ensure=True)
        fcu = bag.fcurves.new(path, index=index)
        fcu.keyframe_points.insert(1, 1.0)
        mod = fcu.modifiers.new('GENERATOR')
        fcu.keyframe_points.remove(fcu.keyframe_points[0])
        fcu.modifiers.remove(mod)
        return fcu

    # MUST-1: Muted Base-layer curve preserved & refused before merging; empty Base-layer curve plays inside & holds outside.
    muted_rig = _multi_bone("BetweenMutedBase", [
        ("Forearm", (0.2, 0.0, 1.2), (0.4, 0.0, 1.2)),
        ("Finger", (0.4, 0.0, 1.2), (0.5, 0.0, 1.2)),
    ])
    for bname, val in (("Forearm", 0.5), ("Finger", 0.3)):
        pb = muted_rig.pose.bones[bname]
        pb.rotation_mode = 'XYZ'
        pb.rotation_euler.x = val
        pb.keyframe_insert("rotation_euler", index=0, frame=1)
        pb.keyframe_insert("rotation_euler", index=0, frame=20)
    base_bag = motion_layers.base_bag(muted_rig)
    forearm_path = 'pose.bones["Forearm"].rotation_euler'
    finger_path = 'pose.bones["Finger"].rotation_euler'
    hips_path = 'pose.bones["Hips"].location'
    forearm_fcu = next(c for c in base_bag.fcurves if c.data_path == forearm_path and c.array_index == 0)
    finger_fcu = next(c for c in base_bag.fcurves if c.data_path == finger_path and c.array_index == 0)
    forearm_fcu.mute = True
    finger_fcu.mute = True
    muted_rig.pose.bones["Forearm"].rotation_euler.x = 0.0
    muted_err = None
    try:
        job_motion_between._replace_inside(
            muted_rig, {(forearm_path, 0): ("", [(10, 0.25)], 0.0, 0.0)}, 1, 20, {},
        )
    except ValueError as err:
        muted_err = str(err)
    forearm_keys_after = [(round(k.co.x, 3), round(k.co.y, 3)) for k in forearm_fcu.keyframe_points]
    eval_muted = []
    for f in (-5, 1, 10, 20, 30):
        scene.frame_set(f)
        eval_muted.append(round(muted_rig.evaluated_get(bpy.context.evaluated_depsgraph_get()).pose.bones["Forearm"].rotation_euler.x, 4))
    # Filling an unrelated channel (Hips) succeeds and leaves muted Forearm/Finger keys intact.
    filled_count, _ = job_motion_between._replace_inside(
        muted_rig, {(hips_path, 0): ("", [(10, 0.4)], 0.0, 0.0)}, 1, 20, {},
    )
    finger_keys_after = [(round(k.co.x, 3), round(k.co.y, 3)) for k in finger_fcu.keyframe_points]
    # Empty unmuted Base-layer curve (explicitly LINEAR so removing the CONSTANT reset fails exterior checks!)
    empty_rig = _multi_bone("BetweenEmptyBase", [("Forearm", (0.2, 0.0, 1.2), (0.4, 0.0, 1.2))])
    empty_rig.pose.bones["Forearm"].rotation_mode = 'XYZ'
    empty_rig.pose.bones["Forearm"].rotation_euler.x = 0.2
    empty_fcu = _make_empty_fcurve(empty_rig, forearm_path, 0)
    empty_fcu.extrapolation = 'LINEAR'
    was_empty = empty_fcu.is_empty
    job_motion_between._replace_inside(
        empty_rig, {(forearm_path, 0): ("", [(10, 0.6)], 0.0, 0.0)}, 1, 20, {},
    )
    eval_empty = {}
    for f in (-5, 1, 10, 20, 30):
        scene.frame_set(f)
        eval_empty[f] = round(empty_rig.evaluated_get(bpy.context.evaluated_depsgraph_get()).pose.bones["Forearm"].rotation_euler.x, 4)
    check("between_muted_and_empty_base_curves_in_real_blender",
          bool(muted_err) and "muted" in muted_err and forearm_fcu.mute is True
          and forearm_keys_after == [(1.0, 0.5), (20.0, 0.5)]
          and all(abs(v) < 1e-4 for v in eval_muted)
          and filled_count == 1 and finger_keys_after == [(1.0, 0.3), (20.0, 0.3)]
          and was_empty is True
          and all(abs(eval_empty[f] - 0.2) < 1e-4 for f in (-5, 1, 20, 30))
          and abs(eval_empty[10] - 0.8) < 1e-4,
          {"muted_err": muted_err, "forearm_keys": forearm_keys_after, "eval_muted": eval_muted,
           "finger_keys": finger_keys_after, "eval_empty": eval_empty})

    # MUST-2: Live edit at handover when channel is keyed only on a muted upper layer.
    ho_rig = _multi_bone("HandoverMutedUpper", [("Foot", (0.1, 0.0, 0.1), (0.1, -0.1, 0.0))])
    for f, y in ((1, 0.0), (10, 0.4)):
        ho_rig.pose.bones["Hips"].location = (0.0, y, 0.0)
        ho_rig.pose.bones["Hips"].keyframe_insert("location", frame=f)
    ho_act, ho_slot = ho_rig.animation_data.action, ho_rig.animation_data.action_slot
    ho_upper = ho_act.layers.new("MutedFootScale")
    ho_upper.mute = True
    ho_ubag = ho_upper.strips.new(type='KEYFRAME').channelbag(ho_slot, ensure=True)
    foot_scale_path = 'pose.bones["Foot"].scale'
    foot_fcu = None
    for axis in range(3):
        fc = ho_ubag.fcurves.new(foot_scale_path, index=axis)
        fc.keyframe_points.insert(1, 1.0)
        fc.keyframe_points.insert(10, 1.0)
        if axis == 0:
            foot_fcu = fc
    scene.frame_set(1)
    pose_basis = motion_revision.pose_values(ho_rig)
    act_fp = motion_revision.action_print(ho_rig)
    rig_fp = motion_revision.rig_print(ho_rig, skip_action=True, scene=scene)
    merged = ho_act.copy()
    ho_rig.pose.bones["Foot"].scale = (1.5, 1.5, 1.5)
    act_fp_unchanged = motion_revision.action_print(ho_rig) == act_fp
    unkeyed_moved = motion_revision.unkeyed_changed(pose_basis, ho_rig, merged, ho_slot.identifier)
    ho_work = motion_workspace.Workspace(scene)
    ho_err = None
    try:
        ho_runner = NS(
            target=ho_rig, scene=scene, name=ho_rig.name, pinned=True, replaces_action=False,
            basis=(act_fp, rig_fp), pose_basis=pose_basis, plan=None, work=ho_work,
            _basis=lambda: (motion_revision.action_print(ho_rig),
                            motion_revision.rig_print(ho_rig, skip_action=True, scene=scene)),
            ready={"action": merged, "slot": ho_slot.identifier, "frames": list(FRAMES), "replacing": False},
        )
        try:
            job_motion_apply._check_ready(ho_runner)
        except ValueError as err:
            ho_err = str(err)
    finally:
        ho_work.close()
        bpy.data.actions.remove(merged)
    foot_fcu.keyframe_points[0].co.y = 2.0
    act_fp_tracks_muted = motion_revision.action_print(ho_rig) != act_fp
    check("handover_refuses_live_edit_when_only_muted_upper_layer_keys_channel",
          act_fp_unchanged and foot_scale_path in unkeyed_moved
          and bool(ho_err) and "Foot" in ho_err and act_fp_tracks_muted,
          {"act_fp_unchanged": act_fp_unchanged, "unkeyed_moved": unkeyed_moved,
           "ho_err": ho_err, "act_fp_tracks_muted": act_fp_tracks_muted})

    # MUST-3: Sheared world transform (45 deg under nonuniform Empty) refused; uniform scale matches staged & published solves.
    shear_empty = bpy.data.objects.new("ShearEmpty", None)
    scene.collection.objects.link(shear_empty)
    shear_empty.scale = (2.0, 1.0, 1.0)
    shear_rig = one_bone("ShearRig")
    shear_rig.parent = shear_empty
    shear_rig.rotation_euler.z = math.radians(45.0)
    for f, ang in ((1, math.radians(45.0)), (10, math.radians(90.0))):
        shear_rig.rotation_euler.z = ang
        shear_rig.keyframe_insert("rotation_euler", index=2, frame=f)
    scene.frame_set(1)
    shear_lim = shear_rig.pose.bones["Hips"].constraints.new('LIMIT_LOCATION')
    shear_lim.owner_space, shear_lim.use_max_x, shear_lim.max_x = 'WORLD', True, 0.5
    bpy.context.view_layer.update()
    shear_refused = motion_world.unbounded(shear_rig, replacing=True)
    # Compare unparented copy vs published rig under shear (proving why shear must be refused).
    shear_work = motion_workspace.Workspace(scene)
    try:
        with shear_work.override():
            s_copy = shear_work.copy_rig(shear_rig)
            s_copy.pose.bones["Hips"].location = (0.40, 0.0, 0.0)
            s_copy_eval = shear_work.evaluated(s_copy)
            s_copy_world_x = (s_copy_eval.matrix_world @ s_copy_eval.pose.bones["Hips"].head).x
            s_matrix_diff = max(abs(s_copy.matrix_world[r][c] - shear_rig.matrix_world[r][c])
                                for r in range(4) for c in range(4))
    finally:
        shear_work.close()
    shear_rig.animation_data.action = bpy.data.actions.new("ShearPublishedEmpty")
    shear_rig.pose.bones["Hips"].location = (0.40, 0.0, 0.0)
    bpy.context.view_layer.update()
    s_pub_eval = shear_rig.evaluated_get(bpy.context.evaluated_depsgraph_get())
    s_pub_world_x = (s_pub_eval.matrix_world @ s_pub_eval.pose.bones["Hips"].head).x

    # Non-sheared uniform scale (2, 2, 2) + 45 deg rotation: admitted, and staged copy matches published solve!
    uni_empty = bpy.data.objects.new("UniformEmpty", None)
    scene.collection.objects.link(uni_empty)
    uni_empty.scale = (2.0, 2.0, 2.0)
    uni_rig = one_bone("UniformRotRig")
    uni_rig.parent = uni_empty
    for f, ang in ((1, math.radians(45.0)), (10, math.radians(90.0))):
        uni_rig.rotation_euler.z = ang
        uni_rig.keyframe_insert("rotation_euler", index=2, frame=f)
    scene.frame_set(1)
    uni_lim = uni_rig.pose.bones["Hips"].constraints.new('LIMIT_LOCATION')
    uni_lim.owner_space, uni_lim.use_max_x, uni_lim.max_x = 'WORLD', True, 0.5
    bpy.context.view_layer.update()
    uni_admitted = motion_world.unbounded(uni_rig, replacing=True)
    uni_work = motion_workspace.Workspace(scene)
    try:
        with uni_work.override():
            u_copy = uni_work.copy_rig(uni_rig)
            u_copy.pose.bones["Hips"].location = (0.5, 0.0, 0.0)
            u_copy_eval = uni_work.evaluated(u_copy)
            u_copy_mat = (u_copy_eval.matrix_world @ u_copy_eval.pose.bones["Hips"].matrix).copy()
    finally:
        uni_work.close()
    uni_rig.animation_data.action = bpy.data.actions.new("UniPublishedEmpty")
    uni_rig.pose.bones["Hips"].location = (0.5, 0.0, 0.0)
    bpy.context.view_layer.update()
    u_pub_eval = uni_rig.evaluated_get(bpy.context.evaluated_depsgraph_get())
    u_pub_mat = u_pub_eval.matrix_world @ u_pub_eval.pose.bones["Hips"].matrix
    uni_solve_diff = max(abs(u_copy_mat[r][c] - u_pub_mat[r][c]) for r in range(4) for c in range(4))
    check("sheared_world_transform_refused_and_uniform_copy_matches_published_solve",
          bool(shear_refused) and "sheared" in shear_refused and s_matrix_diff > 0.1
          and s_copy_world_x < 0.49 and abs(s_pub_world_x - 0.5) < 1e-4
          and uni_admitted is None and uni_solve_diff < 1e-5
          and abs((u_pub_eval.matrix_world @ u_pub_eval.pose.bones["Hips"].head).x - 0.5) < 1e-5,
          {"shear_refused": shear_refused, "s_matrix_diff": round(s_matrix_diff, 4),
           "s_copy_world_x": round(s_copy_world_x, 4), "s_pub_world_x": round(s_pub_world_x, 4),
           "uni_admitted": uni_admitted, "uni_solve_diff": uni_solve_diff})

    # MUST-4 + SHOULD-1 + r3 SHOULD-2: Isolated replacement policy through ACTUAL MotionRunner._rig_steps,
    # job_motion_apply.refresh_copy, job_motion_apply._clip_steps, and job_motion_apply._check_ready.
    from angelo_agent import motion_clip
    from angelo_agent.job_spec import JobRequestError
    from motion_clip_fixtures import real_walk
    header, arrays = real_walk()
    short_clip = motion_clip.from_data(header, {k: v[:10] for k, v in arrays.items()})

    def _make_probe_ctrl(name, parent_obj=None):
        r = humanoid(name, {}, 1.8, 0.0, True, False)
        r.parent = parent_obj
        bpy.context.view_layer.objects.active = r
        bpy.ops.object.mode_set(mode='EDIT')
        cb = r.data.edit_bones.new("CTRL_Hips")
        cb.head = r.data.edit_bones["Hips"].head.copy()
        cb.tail = r.data.edit_bones["Hips"].tail.copy()
        cb.use_deform = False
        bpy.ops.object.mode_set(mode='OBJECT')
        shp = bpy.data.objects.new(name + "Shape", bpy.data.meshes.new(name + "Shape"))
        r.pose.bones["CTRL_Hips"].custom_shape = shp
        cc = r.pose.bones["Hips"].constraints.new('COPY_TRANSFORMS')
        cc.target, cc.subtarget = r, "CTRL_Hips"
        return r

    def _run_probe_refusal(runner_obj, work_obj, expect_sub):
        try:
            with work_obj.override():
                motion_steps.drain(runner_obj._rig_steps())
        except JobRequestError as err:
            return expect_sub in str(err), str(err)
        return False, "unexpectedly admitted"

    # Isolated Case A: moving parent + outgoing-Action-only keyed world-space Limit Location (NO layered scale!).
    moving_parent = bpy.data.objects.new("ProbeMovingParent", None)
    scene.collection.objects.link(moving_parent)
    for f, x in ((1, 0.0), (10, 2.0)):
        moving_parent.location.x = x
        moving_parent.keyframe_insert("location", index=0, frame=f)
    ctrl_rig = _make_probe_ctrl("ProbeCtrlRig", moving_parent)
    wlim = ctrl_rig.pose.bones["Hips"].constraints.new('LIMIT_LOCATION')
    wlim.owner_space, wlim.use_min_z, wlim.influence = 'WORLD', True, 0.0
    wlim_path = 'pose.bones["Hips"].constraints["%s"].influence' % wlim.name
    ctrl_rig.keyframe_insert(wlim_path, frame=1)
    wlim.influence = 1.0
    ctrl_rig.keyframe_insert(wlim_path, frame=10)
    cr_act = ctrl_rig.animation_data.action
    cr_act.layers.active = cr_act.layers.new("EmptyActiveTop")
    scene.frame_set(1)
    probe_work = motion_workspace.Workspace(scene)
    a_ok = {}
    try:
        runner = object.__new__(job_motion.MotionRunner)
        runner.target, runner.scene, runner.name = ctrl_rig, scene, ctrl_rig.name
        runner.request = {"root_motion": "KEEP", "segments": [{"text": "walk", "seconds": 0.4}], "seed": 1, "reach": []}
        runner.path_object, runner.reach_objects, runner.start_frame = None, [], 1
        runner.work = probe_work
        runner.replaces_action, runner.pinned = True, False
        runner.copy_values = runner._copy_values()
        runner.basis = runner._basis()
        runner.pose_basis = motion_revision.pose_values(ctrl_rig)
        with probe_work.override():
            runner.copy = probe_work.copy_rig(ctrl_rig, runner.copy_values)
            plan = motion_steps.drain(runner._rig_steps())
        a_ok["probe"] = plan is not None and plan.handles.get("Hips") == "CTRL_Hips"
        runner.plan = plan
        ctrl_rig["probe_marker"] = 1.0
        with probe_work.override():
            motion_steps.drain(job_motion_apply.refresh_copy(runner))
        a_ok["refresh"] = runner.plan is not None and runner.plan.handles.get("Hips") == "CTRL_Hips"
        # Exercise the REAL _clip_steps() staging path (builds plan.world + runner.ready) before _check_ready()!
        with probe_work.override():
            motion_steps.drain(job_motion_apply._clip_steps(runner, short_clip, 0.0, 0.0))
        a_ok["clip_world"] = getattr(runner.plan, "world", None) is not None and runner.ready is not None
        job_motion_apply._check_ready(runner)
        a_ok["handover"] = True
        runner.replaces_action = False
        a_ok["retained_refused"], a_ok["retained_msg"] = _run_probe_refusal(runner, probe_work, "Limit Location")
        runner.replaces_action = True
        wlim.influence = 1.0
        a_ok["live_refused"], a_ok["live_msg"] = _run_probe_refusal(runner, probe_work, "Limit Location")
        wlim.influence = 0.0
        drv = ctrl_rig.driver_add(wlim_path)
        drv.driver.expression = "1.0"
        a_ok["driver_refused"], a_ok["driver_msg"] = _run_probe_refusal(runner, probe_work, "Limit Location")
        ctrl_rig.driver_remove(wlim_path)
    finally:
        probe_work.close()

    # Isolated Case B: own blended layered scale ONLY (NO world-space Limit Location!).
    scale_rig = _make_probe_ctrl("ProbeScaleRig")
    for f, s in ((1, 1.0), (10, 2.0)):
        scale_rig.scale = (s, s, s)
        scale_rig.keyframe_insert("scale", frame=f)
    sr_act, sr_slot = scale_rig.animation_data.action, scale_rig.animation_data.action_slot
    sr_blend = sr_act.layers.new("OwnBlendScale")
    sr_blend.mix_mode, sr_blend.influence = 'OFFSET', 0.5
    sr_bbag = sr_blend.strips.new(type='KEYFRAME').channelbag(sr_slot, ensure=True)
    for axis in range(3):
        sc = sr_bbag.fcurves.new("scale", index=axis)
        sc.keyframe_points.insert(1, 1.0)
        sc.keyframe_points.insert(10, 2.5)
    sr_act.layers.active = sr_act.layers.new("EmptyTopScale")
    scene.frame_set(1)
    scale_work = motion_workspace.Workspace(scene)
    b_ok = {}
    try:
        s_runner = object.__new__(job_motion.MotionRunner)
        s_runner.target, s_runner.scene, s_runner.name = scale_rig, scene, scale_rig.name
        s_runner.request = {"root_motion": "KEEP", "segments": [{"text": "walk", "seconds": 0.4}], "seed": 1, "reach": []}
        s_runner.path_object, s_runner.reach_objects, s_runner.start_frame = None, [], 1
        s_runner.work = scale_work
        s_runner.replaces_action, s_runner.pinned = True, False
        s_runner.copy_values = s_runner._copy_values()
        s_runner.basis = s_runner._basis()
        s_runner.pose_basis = motion_revision.pose_values(scale_rig)
        with scale_work.override():
            s_runner.copy = scale_work.copy_rig(scale_rig, s_runner.copy_values)
            s_runner.plan = motion_steps.drain(s_runner._rig_steps())
        b_ok["probe"] = s_runner.plan is not None
        scale_rig["scale_marker"] = 1.0
        with scale_work.override():
            motion_steps.drain(job_motion_apply.refresh_copy(s_runner))
            motion_steps.drain(job_motion_apply._clip_steps(s_runner, short_clip, 0.0, 0.0))
        b_ok["refresh_and_clip"] = getattr(s_runner.plan, "world", None) is not None and s_runner.ready is not None
        job_motion_apply._check_ready(s_runner)
        b_ok["handover"] = True
        s_runner.replaces_action = False
        b_ok["retained_refused"], b_ok["retained_msg"] = _run_probe_refusal(s_runner, scale_work, "layered animation")
    finally:
        scale_work.close()
    check("replacement_policy_propagates_through_rig_probe_refresh_and_handover",
          all(a_ok.get(k) for k in ("probe", "refresh", "clip_world", "handover",
                                    "retained_refused", "live_refused", "driver_refused"))
          and all(b_ok.get(k) for k in ("probe", "refresh_and_clip", "handover", "retained_refused")),
          {"case_a_constraint": a_ok, "case_b_layered_scale": b_ok})

    # MUST-5: Removed custom property & out-of-range array index on upper layer skipped by playback & validation, kept in fingerprint.
    unres_rig = one_bone("UnresolvedPropRig")
    unres_rig["temp_prop"] = 1.0
    unres_rig["arr_prop"] = [1.0, 2.0]
    for f, x in ((1, 0.0), (10, 4.0)):
        unres_rig.location = (x, 0.0, 0.0)
        unres_rig.keyframe_insert("location", frame=f)
    ur_act, ur_slot = unres_rig.animation_data.action, unres_rig.animation_data.action_slot
    ur_upper = ur_act.layers.new("RemovedCustomPropUpper")
    ur_act.layers.active = ur_upper
    ur_ubag = ur_upper.strips.new(type='KEYFRAME').channelbag(ur_slot, ensure=True)
    del_fcu = ur_ubag.fcurves.new('["temp_prop"]', index=0)
    del_fcu.keyframe_points.insert(1, 5.0)
    del_fcu.keyframe_points.insert(10, 9.0)
    oob_fcu = ur_ubag.fcurves.new('["arr_prop"]', index=5)
    oob_fcu.keyframe_points.insert(1, 7.0)
    idx_fcu = ur_ubag.fcurves.new("location[0]", index=0)
    idx_fcu.keyframe_points.insert(1, 99.0)
    col_fcu = ur_ubag.fcurves.new("pose.bones", index=0)
    col_fcu.keyframe_points.insert(1, 99.0)
    del unres_rig["temp_prop"]
    scene.frame_set(10)
    ur_eval_x = unres_rig.evaluated_get(bpy.context.evaluated_depsgraph_get()).location.x
    ur_admitted = not motion_layers.absolute_refused(unres_rig)
    tid = "scn:" + "c" * 32 + ":1"
    ur_reader = validation_reader.ValidationReader(NS(objects={tid: unres_rig}))
    ur_val_ok, ur_val_det = validation_checks.evaluate_check(ur_reader, {
        "kind": "animation", "target": tid, "property": "location", "require_keyframes": True,
        "samples": [{"frame": 10, "expected": [4.0, 0.0, 0.0]}], "tolerance": 1e-4,
    })
    ur_fp_before = motion_revision.action_print(unres_rig)
    del_fcu.keyframe_points[0].co.y = 12.0
    ur_fp_after = motion_revision.action_print(unres_rig)
    check("unresolved_custom_property_on_upper_layer_skipped_in_blender_and_fingerprinted",
          abs(ur_eval_x - 4.0) < 1e-5 and ur_admitted and ur_val_ok and ur_fp_before != ur_fp_after,
          {"eval_x": ur_eval_x, "admitted": ur_admitted, "val_ok": ur_val_ok, "val_det": ur_val_det,
           "fp_changed": ur_fp_before != ur_fp_after})

    # MUST-6: Soloed empty NLA track after deleting its last strip suppresses active Action in Blender.
    nla_rig = one_bone("SoloEmptyNlaRig")
    for f, x, s in ((1, 1.0, 1.0), (10, 7.0, 2.5)):
        nla_rig.location = (x, 0.0, 0.0)
        nla_rig.scale = (s, s, s)
        nla_rig.keyframe_insert("location", frame=f)
        nla_rig.keyframe_insert("scale", frame=f)
    nla_act = nla_rig.animation_data.action
    nla_act.layers.active = nla_act.layers.new("EmptyUpper")
    nla_ad = nla_rig.animation_data
    track = nla_ad.nla_tracks.new()
    strip = track.strips.new("TempStrip", 1, nla_act)
    track.is_solo = True
    track.strips.remove(strip)   # Delete last strip while track remains soloed!
    nla_rig.location = (0.0, 0.0, 0.0)   # Reset static base values so frame_set(10) proves Action is suppressed.
    nla_rig.scale = (1.0, 1.0, 1.0)
    scene.frame_set(1)
    scene.frame_set(10)
    eval_suppressed = nla_rig.evaluated_get(bpy.context.evaluated_depsgraph_get())
    suppressed_loc_x = round(eval_suppressed.location.x, 4)
    suppressed_scale_x = round(eval_suppressed.scale.x, 4)
    val_inconclusive = False
    try:
        validation_reader.ValidationReader(NS(objects={tid: nla_rig})).curves(nla_rig)
    except validation_reader.Inconclusive:
        val_inconclusive = True
    world_refused = motion_world.unbounded(nla_rig)
    # Turning use_nla off restores direct Action evaluation in Blender and in both readers.
    nla_ad.use_nla = False
    scene.frame_set(10)
    eval_nla_off = nla_rig.evaluated_get(bpy.context.evaluated_depsgraph_get())
    off_loc_x = round(eval_nla_off.location.x, 4)
    off_scale_x = round(eval_nla_off.scale.x, 4)
    off_val_ok, _ = validation_checks.evaluate_check(
        validation_reader.ValidationReader(NS(objects={tid: nla_rig})),
        {"kind": "animation", "target": tid, "property": "location", "require_keyframes": True,
         "samples": [{"frame": 10, "expected": [7.0, 0.0, 0.0]}], "tolerance": 1e-4},
    )
    off_world_stretch = motion_world.of(nla_rig, FRAMES, 1.0).stretch(10)
    check("soloed_empty_nla_track_after_deleting_last_strip_matches_blender",
          len(track.strips) == 0 and track.is_solo is True
          and abs(suppressed_loc_x - 0.0) < 1e-4 and abs(suppressed_scale_x - 1.0) < 1e-4
          and val_inconclusive and bool(world_refused) and "NLA" in world_refused
          and abs(off_loc_x - 7.0) < 1e-4 and abs(off_scale_x - 2.5) < 1e-4
          and off_val_ok and abs(off_world_stretch - 2.5) < 1e-4,
          {"suppressed": [suppressed_loc_x, suppressed_scale_x], "val_inconclusive": val_inconclusive,
           "world_refused": world_refused, "nla_off": [off_loc_x, off_scale_x],
           "off_val_ok": off_val_ok, "off_world_stretch": off_world_stretch})

    # MUST-7: Muted outgoing finger-curl curve is kept in rest_values() (replacement reset) and skipped by values_at().
    finger_rig = _multi_bone("MutedFingerCurlRig", [("Finger", (0.3, 0.0, 1.2), (0.4, 0.0, 1.2))])
    fpb = finger_rig.pose.bones["Finger"]
    fpb.rotation_mode = 'XYZ'
    fpb.rotation_euler.x = 0.7
    fpb.keyframe_insert("rotation_euler", index=0, frame=1)
    fpb.keyframe_insert("rotation_euler", index=0, frame=10)
    f_bag = motion_layers.base_bag(finger_rig)
    f_fcu = next(c for c in f_bag.fcurves if c.data_path == finger_path and c.array_index == 0)
    f_fcu.mute = True
    fpb.rotation_euler.x = 0.7
    rest = motion_workspace.rest_values(finger_rig)
    snap = motion_workspace.values_at(finger_rig, 1)
    check("muted_outgoing_finger_curl_reset_by_rest_values_only",
          rest.get((finger_path, 0)) == 0.0 and (finger_path, 0) not in snap,
          {"rest_finger": rest.get((finger_path, 0)), "snap_has_finger": (finger_path, 0) in snap})


def r4_review_layer_cases():
    """Real-Blender checks for Round 4 MUST-1..MUST-4 and SHOULD-1 against evaluated Blender behavior."""
    import math
    from types import SimpleNamespace as NS
    from angelo_agent import (
        anim_channels, hand_grab_keys, job_motion, job_motion_apply, job_motion_between,
        motion_between_card, motion_layers, motion_revision, motion_workspace, motion_world,
        validation_checks, validation_reader,
    )
    from angelo_agent.job_spec import JobRequestError
    from angelo_agent.refusal_codes import RefusalError
    from qa_humanoid import humanoid
    scene = bpy.context.scene
    tid = "scn:" + "d" * 32 + ":1"

    # MUST-1: Display As (EnumProperty without is_array) keyed alongside location + removed custom prop on Upper.
    enum_obj = bpy.data.objects.new("EnumDisplayObj", None)
    scene.collection.objects.link(enum_obj)
    enum_obj["gone_prop"] = 1.0
    for f, x, disp in ((1, 0.0, 'PLAIN_AXES'), (10, 6.0, 'ARROWS')):
        enum_obj.location = (x, 0.0, 0.0)
        enum_obj.empty_display_type = disp
        enum_obj.keyframe_insert("location", frame=f)
        enum_obj.keyframe_insert("empty_display_type", frame=f)
    enum_obj.display_type = 'WIRE'
    enum_obj.keyframe_insert("display_type", frame=1)
    enum_obj.display_type = 'SOLID'
    enum_obj.keyframe_insert("display_type", frame=10)
    eo_act, eo_slot = enum_obj.animation_data.action, enum_obj.animation_data.action_slot
    eo_upper = eo_act.layers.new("UnresolvedUpper")
    eo_ubag = eo_upper.strips.new(type='KEYFRAME').channelbag(eo_slot, ensure=True)
    eo_ubag.fcurves.new('["gone_prop"]', index=0).keyframe_points.insert(1, 5.0)
    del enum_obj["gone_prop"]
    scene.frame_set(10)
    eo_ok, eo_det = validation_checks.evaluate_check(
        validation_reader.ValidationReader(NS(objects={tid: enum_obj})),
        {"kind": "animation", "target": tid, "property": "location", "require_keyframes": True,
         "samples": [{"frame": 10, "expected": [6.0, 0.0, 0.0]}], "tolerance": 1e-4},
    )
    enum_rig = one_bone("EnumBetweenRig")
    enum_rig.display_type = 'WIRE'
    enum_rig.keyframe_insert("display_type", frame=1)
    enum_rig.display_type = 'SOLID'
    enum_rig.keyframe_insert("display_type", frame=10)
    enum_rig.pose.bones["Hips"].rotation_mode = 'XYZ'
    enum_rig.pose.bones["Hips"].keyframe_insert("rotation_mode", frame=25)   # Distinct frame from display_type!
    card_frames = motion_between_card.key_frames(enum_rig)
    enum_admitted = not motion_layers.absolute_refused(enum_rig)
    check("enum_property_and_unresolved_prop_match_blender_playback",
          eo_ok and card_frames == [1, 10, 25] and enum_admitted,
          {"eo_ok": eo_ok, "eo_det": eo_det, "card_frames": card_frames, "admitted": enum_admitted})

    # MUST-2 + SHOULD-1: FK rig at rest pose with NLA empty track soloed at admission and AFTER staging handover,
    # carrying a refusal template so the card displays actionable guidance (not generic apply_failed).
    from angelo_agent import motion_card_actions, motion_job_safety
    fk_nla = humanoid("FkRestNlaRig", {}, 1.8, 0.0, True, False)
    fk_ad = fk_nla.animation_data_create()
    fk_track = fk_ad.nla_tracks.new()
    fk_track.is_solo = True
    admit_err = None
    try:
        job_motion.admit_rig(fk_nla)
    except JobRequestError as err:
        admit_err = (err.code, getattr(err, "template", None), str(err))
    # Clear solo -> admission passes; stage FK handover (plan=None), THEN solo empty NLA track while rig stays at rest!
    fk_track.is_solo = False
    admit_ok = job_motion.admit_rig(fk_nla) == fk_nla.name
    fk_work = motion_workspace.Workspace(scene)
    handover_nla_err = card_reason = None
    try:
        fk_runner = object.__new__(job_motion.MotionRunner)
        fk_runner.target, fk_runner.scene, fk_runner.name, fk_runner.base = fk_nla, scene, fk_nla.name, OUT
        fk_runner.work, fk_runner.plan, fk_runner.replaces_action, fk_runner.pinned = fk_work, None, True, False
        fk_runner.copy_values = fk_runner._copy_values()
        fk_runner.basis = fk_runner._basis()
        fk_runner.pose_basis = motion_revision.pose_values(fk_nla)
        staged_act = fk_work.adopt(bpy.data.actions.new("FkStagedMotion"))
        fk_runner.ready = {"action": staged_act, "slot": None, "frames": list(FRAMES), "replacing": True}
        # Solo empty NLA track AFTER staging with unchanged rest pose!
        fk_track.is_solo = True
        try:
            job_motion_apply._check_ready(fk_runner)
        except JobRequestError as err:
            handover_nla_err = (err.code, getattr(err, "template", None), str(err))
            _, _, rec = fk_runner._apply_failed(motion_job_safety.ApplyFailed(err, []))
            card_reason = motion_card_actions.refusal_text(rec.get("refusal")) if rec.get("refusal") else None
    finally:
        fk_work.close()
    check("fk_nla_solo_refused_at_admission_and_after_staging_handover",
          admit_err is not None and admit_err[0] == "VALIDATION" and bool(admit_err[1]) and "NLA" in admit_err[2]
          and admit_ok
          and handover_nla_err is not None and handover_nla_err[0] == "VALIDATION"
          and bool(handover_nla_err[1]) and "NLA" in handover_nla_err[2]
          and bool(card_reason) and "solo" in card_reason.lower(),
          {"admit_err": admit_err, "admit_ok": admit_ok, "handover_nla_err": handover_nla_err,
           "card_reason": card_reason})

    # MUST-3 (r4) + MUST-1 (r5): Same-rig Transform AND Copy Location constraints with LOCAL owner space and WORLD
    # target space under a sheared parent must be refused (and diverge on copy vs published), while uniform matches.
    def _make_mixed_world_rig(name, parent_scale, kind):
        emp = bpy.data.objects.new(name + "Parent", None)
        scene.collection.objects.link(emp)
        emp.scale = parent_scale
        r = one_bone(name)
        bpy.context.view_layer.objects.active = r
        bpy.ops.object.mode_set(mode='EDIT')
        hb = r.data.edit_bones.new("Helper")
        hb.head, hb.tail = (0.0, 0.0, 0.0), (0.0, 0.0, 0.2)
        bpy.ops.object.mode_set(mode='OBJECT')
        r.parent = emp
        for f, ang in ((1, math.radians(45.0)), (10, math.radians(90.0))):
            r.rotation_euler.z = ang
            r.keyframe_insert("rotation_euler", index=2, frame=f)
        scene.frame_set(1)
        c = r.pose.bones["Hips"].constraints.new(kind)
        c.owner_space, c.target, c.subtarget, c.target_space = 'LOCAL', r, "Helper", 'WORLD'
        if kind == 'TRANSFORM':
            c.map_from, c.map_to = 'LOCATION', 'LOCATION'
            c.from_min_x, c.from_max_x, c.to_min_x, c.to_max_x = 0.0, 1.0, 0.0, 1.0
        bpy.context.view_layer.update()
        return r

    def _solve_div(r, pub_name):
        w = motion_workspace.Workspace(scene)
        try:
            with w.override():
                cp = w.copy_rig(r)
                cp.pose.bones["Helper"].location = (0.4, 0.0, 0.0)
                cp_loc = w.evaluated(cp).pose.bones["Hips"].matrix.translation.copy()
        finally:
            w.close()
        r.animation_data.action = bpy.data.actions.new(pub_name)
        r.pose.bones["Helper"].location = (0.4, 0.0, 0.0)
        bpy.context.view_layer.update()
        pub_loc = r.evaluated_get(bpy.context.evaluated_depsgraph_get()).pose.bones["Hips"].matrix.translation.copy()
        return (cp_loc - pub_loc).length

    sh_tr_rig = _make_mixed_world_rig("ShearedTransformRig", (2.0, 1.0, 1.0), 'TRANSFORM')
    sh_tr_refused = motion_world.unbounded(sh_tr_rig, replacing=True)
    sh_tr_div = _solve_div(sh_tr_rig, "ShearedTrPub")
    uni_tr_rig = _make_mixed_world_rig("UniformTransformRig", (2.0, 2.0, 2.0), 'TRANSFORM')
    uni_tr_admitted = motion_world.unbounded(uni_tr_rig, replacing=True)
    uni_tr_div = _solve_div(uni_tr_rig, "UniformTrPub")

    sh_cl_rig = _make_mixed_world_rig("ShearedCopyLocRig", (2.0, 1.0, 1.0), 'COPY_LOCATION')
    sh_cl_refused = motion_world.unbounded(sh_cl_rig, replacing=True)
    sh_cl_div = _solve_div(sh_cl_rig, "ShearedClPub")
    uni_cl_rig = _make_mixed_world_rig("UniformCopyLocRig", (2.0, 2.0, 2.0), 'COPY_LOCATION')
    uni_cl_admitted = motion_world.unbounded(uni_cl_rig, replacing=True)
    uni_cl_div = _solve_div(uni_cl_rig, "UniformClPub")
    check("sheared_same_rig_world_target_space_transform_refused_and_uniform_matches",
          bool(sh_tr_refused) and "sheared" in sh_tr_refused and sh_tr_div > 0.05
          and uni_tr_admitted is None and uni_tr_div < 1e-5
          and bool(sh_cl_refused) and "sheared" in sh_cl_refused and sh_cl_div > 0.05
          and uni_cl_admitted is None and uni_cl_div < 1e-5,
          {"sh_tr_refused": sh_tr_refused, "sh_tr_div": round(sh_tr_div, 5),
           "uni_tr_admitted": uni_tr_admitted, "uni_tr_div": uni_tr_div,
           "sh_cl_refused": sh_cl_refused, "sh_cl_div": round(sh_cl_div, 5),
           "uni_cl_admitted": uni_cl_admitted, "uni_cl_div": uni_cl_div})

    # MUST-4: Hand Grab routes writes to Base (not active empty Offset) & enforces cross-layer slot key/channel caps.
    hg_rig = one_bone("HandGrabLayeredRig")
    bpy.context.view_layer.objects.active = hg_rig
    bpy.ops.object.mode_set(mode='EDIT')
    fb = hg_rig.data.edit_bones.new("LeftHandIndex1")
    fb.head, fb.tail = (0.3, 0.0, 1.2), (0.35, 0.0, 1.2)
    fb.parent = hg_rig.data.edit_bones["Hips"]
    bpy.ops.object.mode_set(mode='OBJECT')
    fpb = hg_rig.pose.bones["LeftHandIndex1"]
    fpb.rotation_mode = 'XYZ'
    fpb.rotation_euler = (0.5, 0.0, 0.0)
    fpb.keyframe_insert("rotation_euler", frame=1)
    hg_act, hg_slot = hg_rig.animation_data.action, hg_rig.animation_data.action_slot
    hg_base_bag = hg_act.layers[0].strips[0].channelbag(hg_slot)
    hg_offset = hg_act.layers.new("Offset")
    hg_offset.mix_mode = 'OFFSET'
    hg_act.layers.active = hg_offset
    f_path = 'pose.bones["LeftHandIndex1"].rotation_euler'
    # Flush grab keys at frame 5 while empty Offset is active -> MUST write to Base (no compounding)!
    hand_grab_keys.check_keying_preflight(hg_rig, ["LeftHandIndex1"])
    hand_grab_keys.flush_rotation_keys(hg_rig, {
        (f_path, 0, "LeftHandIndex1"): [(5.0, 1.0)],
        (f_path, 1, "LeftHandIndex1"): [(5.0, 0.0)],
        (f_path, 2, "LeftHandIndex1"): [(5.0, 0.0)],
    })
    offset_still_empty = not len(hg_offset.strips) or hg_offset.strips[0].channelbag(hg_slot) is None
    scene.frame_set(5)
    eval_rx = round(hg_rig.evaluated_get(bpy.context.evaluated_depsgraph_get()).pose.bones["LeftHandIndex1"].rotation_euler.x, 4)
    # Lock Base curve while empty Offset is active -> preflight refuses!
    base_rx = hg_base_bag.fcurves.find(f_path, index=0)
    base_rx.lock = True
    lock_refused = False
    try:
        hand_grab_keys.check_keying_preflight(hg_rig, ["LeftHandIndex1"])
    except RefusalError as err:
        lock_refused = err.code == "VALIDATION"
    base_rx.lock = False
    # Add playing curve on Offset -> refused with VALIDATION / ACTION_LAYERED!
    hg_obag = hg_offset.strips.new(type='KEYFRAME').channelbag(hg_slot, ensure=True)
    oc = hg_obag.fcurves.new(f_path, index=0)
    oc.keyframe_points.insert(1, 0.2)
    layered_refused = False
    try:
        hand_grab_keys.check_keying_preflight(hg_rig, ["LeftHandIndex1"])
    except RefusalError as err:
        layered_refused = err.code == "VALIDATION" and "ACTION_LAYERED" in str(err)
    # SHOULD-4: Start strictly BELOW MAX_KEYS (7,998 < 8,000) and cross it with the proposed 6-key write!
    hg_offset.mute = True
    hg_obag.fcurves.remove(oc)
    pts_flat = [v for i in range(1, 1999) for v in (float(i), 0.0)]
    for i in range(4):
        mc = hg_obag.fcurves.new('["muted_k_%d"]' % i, index=0)
        mc.keyframe_points.add(1998)
        mc.keyframe_points.foreach_set("co", pts_flat)
    total_keys_before = sum(len(c.keyframe_points) for b in (hg_base_bag, hg_obag) for c in b.fcurves)
    base_keys_before = len(base_rx.keyframe_points)
    muted_keys_cap_refused = False
    try:
        hand_grab_keys.flush_rotation_keys(hg_rig, {
            (f_path, 0, "LeftHandIndex1"): [(10.0, 0.2), (11.0, 0.3), (12.0, 0.4), (13.0, 0.5), (14.0, 0.6), (15.0, 0.7)],
        })
    except RefusalError as err:
        muted_keys_cap_refused = err.code == "LIMIT_EXCEEDED" and "TOO_MANY_KEYS" in str(err)
    base_unmutated = len(base_rx.keyframe_points) == base_keys_before
    # Start strictly BELOW MAX_CHANNELS (1,023 < 1,024) and cross it with the proposed 3-channel write!
    for c in list(hg_obag.fcurves):
        hg_obag.fcurves.remove(c)
    for i in range(1020):
        hg_obag.fcurves.new('["muted_c_%d"]' % i, index=0).keyframe_points.insert(1, 0.0)
    total_ch_before = len(hg_base_bag.fcurves) + len(hg_obag.fcurves)
    muted_ch_cap_refused = False
    try:
        hand_grab_keys.flush_rotation_keys(hg_rig, {
            ('pose.bones["Hips"].rotation_euler', i, "Hips"): [(10.0, 0.1)] for i in range(3)
        })
    except RefusalError as err:
        muted_ch_cap_refused = err.code == "LIMIT_EXCEEDED" and "TOO_MANY_CHANNELS" in str(err)
    # Round 5 MUST-2 & MUST-3: 50% OFFSET moved to bottom + muted other layer, use_nla=False with saved ADD/0.25,
    # and unrelated driver on another bone (Rigify compatibility) -> all admitted and play at full grab strength!
    hg_native = one_bone("HandGrabNativePlaybackRig")
    bpy.context.view_layer.objects.active = hg_native
    bpy.ops.object.mode_set(mode='EDIT')
    fb2 = hg_native.data.edit_bones.new("LeftHandIndex1")
    fb2.head, fb2.tail = (0.3, 0.0, 1.2), (0.35, 0.0, 1.2)
    fb2.parent = hg_native.data.edit_bones["Hips"]
    bpy.ops.object.mode_set(mode='OBJECT')
    fpb2 = hg_native.pose.bones["LeftHandIndex1"]
    fpb2.rotation_mode = 'XYZ'
    fpb2.rotation_euler = (0.4, 0.0, 0.0)
    fpb2.keyframe_insert("rotation_euler", frame=1)
    hn_act = hg_native.animation_data.action
    off50 = hn_act.layers.new("Offset50Bottom")
    off50.mix_mode, off50.influence = 'OFFSET', 0.5
    hn_act.layers.move(off50, 0)
    hn_act.layers[1].mute = True
    # Unrelated driver (like Rigify IK/FK switch) + use_nla=False with saved ADD/0.25 blend settings!
    hg_native.driver_add("location", 0).driver.expression = "0.0"
    hn_ad = hg_native.animation_data
    hn_ad.use_nla = False
    hn_ad.action_blend_type = 'ADD'
    hn_ad.action_influence = 0.25
    hand_grab_keys.check_keying_preflight(hg_native, ["LeftHandIndex1"])
    hand_grab_keys.flush_rotation_keys(hg_native, {
        (f_path, 0, "LeftHandIndex1"): [(5.0, 1.15)],
        (f_path, 1, "LeftHandIndex1"): [(5.0, 0.0)],
        (f_path, 2, "LeftHandIndex1"): [(5.0, 0.0)],
    })
    fpb2.rotation_euler = (0.0, 0.0, 0.0)
    scene.frame_set(5)
    eval_native_rx = round(hg_native.evaluated_get(bpy.context.evaluated_depsgraph_get()).pose.bones["LeftHandIndex1"].rotation_euler.x, 4)
    # Also verify check_time_map & loc/scale rollback on real Blender armature.
    snap = hand_grab_keys.snapshot_live_armature(hg_native)
    fpb2.location = (1.0, 2.0, 3.0)
    fpb2.scale = (2.0, 2.0, 2.0)
    hand_grab_keys.restore_live_armature(hg_native, snap)
    rollback_loc_scale_ok = (tuple(round(v, 4) for v in fpb2.location) == (0.0, 0.0, 0.0)
                             and tuple(round(v, 4) for v in fpb2.scale) == (1.0, 1.0, 1.0))
    check("hand_grab_routes_to_absolute_base_and_enforces_cross_layer_slot_budgets",
          offset_still_empty and abs(eval_rx - 1.0) < 1e-4 and lock_refused and layered_refused
          and total_keys_before == 7998 and total_keys_before < anim_channels.MAX_KEYS
          and muted_keys_cap_refused and base_unmutated
          and total_ch_before == 1023 and total_ch_before < anim_channels.MAX_CHANNELS
          and muted_ch_cap_refused
          and abs(eval_native_rx - 1.15) < 1e-4 and rollback_loc_scale_ok,
          {"offset_empty": offset_still_empty, "eval_rx": eval_rx, "lock_refused": lock_refused,
           "layered_refused": layered_refused, "total_keys_before": total_keys_before,
           "muted_keys_cap_refused": muted_keys_cap_refused, "base_unmutated": base_unmutated,
           "total_ch_before": total_ch_before, "muted_ch_cap_refused": muted_ch_cap_refused,
           "eval_native_rx": eval_native_rx, "rollback_loc_scale_ok": rollback_loc_scale_ok})

    # SHOULD-1: Slot rename during staging preserves stable handle identity and _hand_over binds exact staged slot.
    hero = one_bone("Hero")
    act = bpy.data.actions.new("MultiSlotHeroAct")
    hero_slot = act.slots.new('OBJECT', "Hero")
    walk_slot = act.slots.new('OBJECT', "Walk")
    ad = hero.animation_data_create()
    ad.action = act
    ad.action_slot = walk_slot
    hero.pose.bones["Hips"].keyframe_insert("location", frame=1)
    fp_before_rename = motion_revision.action_print(hero)
    merged_act = act.copy()
    walk_handle = walk_slot.handle
    walk_slot.name_display = "WalkRenamed"
    fp_after_rename = motion_revision.action_print(hero)
    bt_runner = object.__new__(job_motion_between.BetweenRunner)
    bt_runner.target, bt_runner.name, bt_runner.plan = hero, hero.name, None
    bt_runner.request = {"between": [1, 10]}
    bt_runner._hand_over({"action": merged_act, "slot": walk_handle})
    bound_handle = hero.animation_data.action_slot.handle if hero.animation_data.action_slot else None
    check("between_handover_binds_exact_staged_slot_after_rename",
          fp_before_rename == fp_after_rename and bound_handle == walk_handle and bound_handle != hero_slot.handle,
          {"fp_stable": fp_before_rename == fp_after_rename, "bound_handle": bound_handle,
           "walk_handle": walk_handle})


def r6_review_cases():
    """Round 6 review proofs in live Blender 5.3:
    - MUST-1: World-to-World Copy Location under animated parent along X (Offset=True refused & diverges; Offset=False
      admitted & matches staged vs live playback).
    - MUST-2: World-to-World Copy Transforms REPLACE (remove_target_shear=False, influence=1.0) on a sheared control
      rig admitted & matches staged vs live playback; remove_target_shear/AFTER_FULL/influence=0.5/mixed-space refused.
    - MUST-3: Keyed Hand Grab through shared entry point ``hand_grab_ops.execute_grab`` refuses Time Stretching
      100 -> 200 (both live and staged paths) before writing wrong-time keys, and succeeds cleanly at 100 -> 100."""
    import math
    from types import SimpleNamespace
    from angelo_agent import hand_grab_ops, motion_world, motion_workspace
    from angelo_agent.refusal_codes import RefusalError
    import hand_fixture_scenes as hand_scenes

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene

    def _two_bone_rig(name):
        r = one_bone(name)
        bpy.context.view_layer.objects.active = r
        bpy.ops.object.mode_set(mode='EDIT')
        hb = r.data.edit_bones.new("Helper")
        hb.head, hb.tail = (1.0, 0.0, 0.0), (1.0, 0.0, 1.0)
        bpy.ops.object.mode_set(mode='OBJECT')
        for pb in r.pose.bones:
            pb.rotation_mode = 'XYZ'
        r.pose.bones["Hips"].location = (0.2, -0.3, 0.1)
        r.pose.bones["Hips"].rotation_euler = (0.3, -0.2, 0.4)
        r.pose.bones["Helper"].location = (0.5, 0.4, -0.2)
        r.pose.bones["Helper"].rotation_euler = (0.5, 0.3, -0.6)
        return r

    def _pose_diff(r, eval_frame):
        scene.frame_set(1)
        bpy.context.view_layer.update()
        w = motion_workspace.Workspace(scene)
        try:
            cp = w.copy_rig(r)
            w.scene.frame_set(eval_frame)
            w.view_layer.update()
            staged = cp.pose.bones["Hips"].matrix.copy()
        finally:
            w.close()
        scene.frame_set(eval_frame)
        bpy.context.view_layer.update()
        live = r.pose.bones["Hips"].matrix.copy()
        return max(abs(staged[i][j] - live[i][j]) for i in range(4) for j in range(4))

    # MUST-1: Animated parent along X + World-to-World Copy Location (Offset=True vs Offset=False).
    carrier = bpy.data.objects.new("R6MovingCarrier", None)
    scene.collection.objects.link(carrier)
    for f, x in ((1, 0.0), (10, 3.0)):
        carrier.location.x = x
        carrier.keyframe_insert("location", index=0, frame=f)
    m1_rig = _two_bone_rig("R6CopyLocRig")
    m1_rig.parent = carrier
    cl = m1_rig.pose.bones["Hips"].constraints.new('COPY_LOCATION')
    cl.target, cl.subtarget = m1_rig, "Helper"
    cl.owner_space, cl.target_space = 'WORLD', 'WORLD'
    cl.use_offset = True
    scene.frame_set(1)
    bpy.context.view_layer.update()
    m1_off_refused = motion_world.unbounded(m1_rig, replacing=True)
    m1_off_diff = _pose_diff(m1_rig, 10)
    cl.use_offset = False
    scene.frame_set(1)
    bpy.context.view_layer.update()
    m1_plain_admitted = motion_world.unbounded(m1_rig, replacing=True)
    m1_plain_diff = _pose_diff(m1_rig, 10)
    cl.invert_x = True
    m1_inv_refused = motion_world.unbounded(m1_rig, replacing=True)
    cl.invert_x, cl.use_y = False, False
    m1_part_trans_admitted = motion_world.unbounded(m1_rig, replacing=True)
    m1_part_trans_diff = _pose_diff(m1_rig, 10)
    check("moving_parent_world_copy_location_offset_refused_and_plain_matches",
          bool(m1_off_refused) and "moves" in m1_off_refused and m1_off_diff > 2.5
          and m1_plain_admitted is None and m1_plain_diff < 1e-5
          and bool(m1_inv_refused)
          and m1_part_trans_admitted is None and m1_part_trans_diff < 1e-5,
          {"off_refused": m1_off_refused, "off_diff": round(m1_off_diff, 5),
           "plain_admitted": m1_plain_admitted, "plain_diff": m1_plain_diff,
           "inv_refused": m1_inv_refused,
           "part_trans_admitted": m1_part_trans_admitted, "part_trans_diff": m1_part_trans_diff})

    # MUST-2: Sheared parent + World-to-World Copy Transforms REPLACE admitted & matches; non-equivariant refused.
    sh_emp = bpy.data.objects.new("R6ShearParent", None)
    scene.collection.objects.link(sh_emp)
    sh_emp.location = (2.0, -1.0, 0.5)
    sh_emp.scale = (2.0, 1.0, 1.0)
    m2_rig = _two_bone_rig("R6CopyTransRig")
    m2_rig.parent = sh_emp
    m2_rig.rotation_euler = (0.0, 0.0, math.radians(45.0))
    ct = m2_rig.pose.bones["Hips"].constraints.new('COPY_TRANSFORMS')
    ct.target, ct.subtarget = m2_rig, "Helper"
    ct.owner_space, ct.target_space = 'WORLD', 'WORLD'
    ct.mix_mode, ct.remove_target_shear, ct.influence = 'REPLACE', False, 1.0
    scene.frame_set(1)
    bpy.context.view_layer.update()
    m2_rep_admitted = motion_world.unbounded(m2_rig, replacing=True)
    m2_rep_diff = _pose_diff(m2_rig, 1)
    ct.remove_target_shear = True
    m2_rs_refused = motion_world.unbounded(m2_rig, replacing=True)
    m2_rs_diff = _pose_diff(m2_rig, 1)
    ct.remove_target_shear, ct.mix_mode = False, 'AFTER_FULL'
    m2_af_refused = motion_world.unbounded(m2_rig, replacing=True)
    m2_af_diff = _pose_diff(m2_rig, 1)
    ct.mix_mode, ct.influence = 'REPLACE', 0.5
    m2_half_refused = motion_world.unbounded(m2_rig, replacing=True)
    m2_half_diff = _pose_diff(m2_rig, 1)
    ct.owner_space, ct.target_space, ct.influence = 'LOCAL', 'WORLD', 1.0
    m2_mix_refused = motion_world.unbounded(m2_rig, replacing=True)
    ct.owner_space, ct.target_space, ct.influence = 'LOCAL', 'LOCAL', 0.5
    m2_loc_half_refused = motion_world.unbounded(m2_rig, replacing=True)
    m2_loc_half_diff = _pose_diff(m2_rig, 1)
    check("sheared_same_rig_copy_transforms_replace_admitted_and_non_equivariant_refused",
          m2_rep_admitted is None and m2_rep_diff < 1e-5
          and bool(m2_rs_refused) and m2_rs_diff > 0.1
          and bool(m2_af_refused) and m2_af_diff > 0.1
          and bool(m2_half_refused) and m2_half_diff > 0.05
          and bool(m2_mix_refused)
          and bool(m2_loc_half_refused) and m2_loc_half_diff > 0.05,
          {"rep_admitted": m2_rep_admitted, "rep_diff": m2_rep_diff,
           "rs_refused": m2_rs_refused, "rs_diff": round(m2_rs_diff, 5),
           "af_refused": m2_af_refused, "af_diff": round(m2_af_diff, 5),
           "half_refused": m2_half_refused, "half_diff": round(m2_half_diff, 5),
           "mix_refused": m2_mix_refused,
           "loc_half_refused": m2_loc_half_refused, "loc_half_diff": round(m2_loc_half_diff, 5)})

    # MUST-3: Keyed Hand Grab through shared execute_grab refuses Time Stretching 100 -> 200 (live + staged).
    bpy.ops.wm.read_factory_settings(use_empty=True)
    made = hand_scenes.build("HANGING")
    hg_arm, hg_mesh = made["armature"], made["mesh"]
    mid_k = hg_arm.data.bones["LeftHandMiddle1"].head_local
    bpy.ops.mesh.primitive_cylinder_add(
        vertices=24, radius=0.020, depth=0.14,
        location=(mid_k[0] - 0.036, mid_k[1], mid_k[2] - 0.014),
    )
    prop = bpy.context.view_layer.objects.active
    prop.rotation_euler = (math.pi / 2.0, 0.0, 0.0)
    sc = bpy.context.scene
    sc.render.frame_map_old, sc.render.frame_map_new = 100, 200
    sc.frame_set(20)
    bpy.context.view_layer.update()
    live_tm_refused = False
    try:
        hand_grab_ops.execute_grab(
            sc, bpy.context.view_layer, hg_arm, hg_mesh, [prop],
            {"mode": "WRAP", "side": "LEFT", "keyframe": True},
        )
    except RefusalError as err:
        live_tm_refused = err.code == "UNSUPPORTED" and "stretches time" in str(err)
    no_live_action = hg_arm.animation_data is None or hg_arm.animation_data.action is None
    # Staged call through native angelo_scene_program on a fresh rig while live scene stretches 100 -> 200 must refuse!
    from angelo_agent import native_programs, scene_queries
    win = bpy.context.window
    pose_before = {pb.name: tuple(pb.rotation_quaternion) for pb in hg_arm.pose.bones if "LeftHand" in pb.name}
    arm_h, mesh_h, prop_h = (
        scene_queries.object_handle(hg_arm), scene_queries.object_handle(hg_mesh), scene_queries.object_handle(prop),
    )
    st_job = native_programs.begin(win, "angelo_scene_program", {
        "mode": "PREVIEW",
        "read_set": [
            {"handle": mesh_h, "revision": scene_queries.object_revision(win, hg_mesh)},
            {"handle": prop_h, "revision": scene_queries.object_revision(win, prop)},
        ],
        "write_set": [{"handle": arm_h, "revision": scene_queries.object_revision(win, hg_arm)}],
        "operations": [{"kind": "hand_grab_prop", "target": arm_h, "parameters": {
            "mode": "WRAP", "side": "LEFT", "props": [prop_h], "mesh": mesh_h, "keyframe": True,
        }}],
        "expected_checks": [],
    })
    st_res = st_job.poll()
    while not st_res.get("final"):
        st_res = st_job.poll()
    staged_tm_refused = (
        st_res.get("status") == "failed" and st_res.get("error_code") == "UNSUPPORTED"
        and "stretches time" in str(st_res.get("error", ""))
        and st_res.get("scene_changed") is False
    )
    pose_after = {pb.name: tuple(pb.rotation_quaternion) for pb in hg_arm.pose.bones if "LeftHand" in pb.name}
    no_live_action = no_live_action and (hg_arm.animation_data is None or hg_arm.animation_data.action is None) and pose_after == pose_before
    # Restoring equal 100 -> 100 frame maps succeeds and keys frame 20.0 cleanly.
    sc.render.frame_map_old, sc.render.frame_map_new = 100, 100
    sc.frame_set(20)
    bpy.context.view_layer.update()
    ok_res = hand_grab_ops.execute_grab(
        sc, bpy.context.view_layer, hg_arm, hg_mesh, [prop],
        {"mode": "WRAP", "side": "LEFT", "keyframe": True},
    )
    act = hg_arm.animation_data.action if hg_arm.animation_data else None
    key_frames = sorted({
        round(kp.co.x, 3)
        for layer in act.layers for strip in layer.strips
        for bag in strip.channelbags for fcu in bag.fcurves for kp in fcu.keyframe_points
    }) if act is not None else []
    check("hand_grab_execute_refuses_time_stretching_live_and_staged_and_keys_equal_map",
          live_tm_refused and no_live_action and staged_tm_refused
          and ok_res.get("keyframed") is True and key_frames == [20.0],
          {"live_tm_refused": live_tm_refused, "no_live_action": no_live_action,
           "staged_tm_refused": staged_tm_refused, "key_frames": key_frames})


def r7_review_cases():
    """Round 7 live Blender proofs for all 4 MUSTs:
    1. Keyed Hand Grab PREVIEW -> playhead kept, Time Stretching changed -> Accept refused (STALE_SETTING);
       equal Time Stretching change (200/200) commits cleanly with keys playing at the previewed frame.
    2. Armature Preserve Volume (two equally weighted helpers) refused under shear & nonuniform warp while
       linear blend (Preserve Volume off) and static unsheared Preserve Volume stay admitted.
    3. Matching scale keys with edited X Bezier handles (bump + antisymmetric S-curve) refused via evaluated
       values, while matching uniform curves stay admitted.
    4. Translation-only carrier admits valid partial-axis Copy Location (and off-axis invert), while rotating
       carrier refuses partial-axis Copy Location and offset/active-invert stay refused."""
    import math
    import hand_fixture_scenes as hand_scenes
    from angelo_agent import motion_world, motion_workspace, native_programs, scene_queries

    def _poll_until(job):
        res = job.poll()
        while not res.get("final") and not res.get("ready_to_commit"):
            res = job.poll()
        return res

    # MUST-1: Keyed Hand Grab PREVIEW -> playhead kept -> Time Stretching changed -> Accept refused.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.render.frame_map_old, sc.render.frame_map_new = 100, 100
    made = hand_scenes.build("HANGING")
    hg_arm, hg_mesh = made["armature"], made["mesh"]
    mid_k = hg_arm.data.bones["LeftHandMiddle1"].head_local
    bpy.ops.mesh.primitive_cylinder_add(
        vertices=24, radius=0.020, depth=0.14,
        location=(mid_k[0] - 0.036, mid_k[1], mid_k[2] - 0.014),
    )
    prop = bpy.context.view_layer.objects.active
    prop.rotation_euler = (math.pi / 2.0, 0.0, 0.0)
    sc.frame_set(20)
    bpy.context.view_layer.update()
    win = bpy.context.window
    arm_h, mesh_h, prop_h = (
        scene_queries.object_handle(hg_arm),
        scene_queries.object_handle(hg_mesh),
        scene_queries.object_handle(prop),
    )

    def _grab_preview():
        prog = {
            "mode": "PREVIEW",
            "read_set": [
                {"handle": mesh_h, "revision": scene_queries.object_revision(win, hg_mesh)},
                {"handle": prop_h, "revision": scene_queries.object_revision(win, prop)},
            ],
            "write_set": [{"handle": arm_h, "revision": scene_queries.object_revision(win, hg_arm)}],
            "operations": [{"kind": "hand_grab_prop", "target": arm_h, "parameters": {
                "mode": "WRAP", "side": "LEFT", "props": [prop_h], "mesh": mesh_h, "keyframe": True,
            }}],
            "expected_checks": [],
        }
        return _poll_until(native_programs.begin(win, "angelo_scene_program", prog))

    prev1 = _grab_preview()
    sc.render.frame_map_old, sc.render.frame_map_new = 100, 200   # Playhead kept at 20, Time Stretching changed!
    bpy.context.view_layer.update()
    acc1_job = native_programs.begin(win, "angelo_accept_preview", {"preview_id": prev1["preview_id"]})
    acc1 = _poll_until(acc1_job)
    if acc1.get("ready_to_commit"):
        acc1 = acc1_job.commit()
    live_action_after_refusal = hg_arm.animation_data.action if hg_arm.animation_data else None

    # Held-out positive control: equal Time Stretching (100/100 -> 200/200) keeps 1:1 mapping and commits cleanly.
    sc.render.frame_map_old, sc.render.frame_map_new = 100, 100
    bpy.context.view_layer.update()
    prev2 = _grab_preview()
    sc.render.frame_map_old, sc.render.frame_map_new = 200, 200
    bpy.context.view_layer.update()
    acc2_job = native_programs.begin(win, "angelo_accept_preview", {"preview_id": prev2["preview_id"]})
    acc2 = _poll_until(acc2_job)
    if acc2.get("ready_to_commit"):
        acc2 = acc2_job.commit()
    act2 = hg_arm.animation_data.action if hg_arm.animation_data else None
    key_frames2 = sorted({
        round(kp.co.x, 3)
        for layer in act2.layers for strip in layer.strips
        for bag in strip.channelbags for fcu in bag.fcurves for kp in fcu.keyframe_points
    }) if act2 is not None else []
    check("hand_grab_preview_commit_refuses_time_stretch_change_and_allows_equal_map",
          prev1.get("status") == "preview"
          and acc1.get("status") == "failed" and acc1.get("error_code") == "STALE_SETTING"
          and acc1.get("scene_changed") is False and live_action_after_refusal is None
          and prev2.get("status") == "preview"
          and acc2.get("status") == "committed" and key_frames2 == [20.0],
          {"prev1": prev1.get("status"), "acc1": (acc1.get("status"), acc1.get("error_code"), acc1.get("scene_changed")),
           "live_action_after_refusal": getattr(live_action_after_refusal, "name", None),
           "acc2": acc2.get("status"), "key_frames2": key_frames2})

    def _three_bone_rig(name):
        ad = bpy.data.armatures.new(name + "Data")
        r = bpy.data.objects.new(name, ad)
        bpy.context.scene.collection.objects.link(r)
        bpy.context.view_layer.objects.active = r
        bpy.ops.object.mode_set(mode="EDIT")
        for bn, h, t in (
            ("H1", (0.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
            ("H2", (1.0, 0.0, 0.0), (1.0, 0.0, 1.0)),
            ("Hips", (0.5, 0.2, 0.0), (0.5, 0.2, 1.0)),
        ):
            eb = ad.edit_bones.new(bn)
            eb.head, eb.tail = h, t
        bpy.ops.object.mode_set(mode="OBJECT")
        for bn, loc, rot in (
            ("H1", (0.1, 0.0, 0.0), (0.0, 0.0, 0.8)),
            ("H2", (0.0, 0.1, 0.0), (0.0, 0.0, -0.5)),
            ("Hips", (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)),
        ):
            pb = r.pose.bones[bn]
            pb.rotation_mode = "XYZ"
            pb.location, pb.rotation_euler = loc, rot
        return r

    def _pose_diff(r, eval_frame):
        sc_cur = bpy.context.scene
        sc_cur.frame_set(1)
        bpy.context.view_layer.update()
        w = motion_workspace.Workspace(sc_cur)
        try:
            cp = w.copy_rig(r)
            w.scene.frame_set(eval_frame)
            w.view_layer.update()
            staged = cp.pose.bones["Hips"].matrix.copy()
        finally:
            w.close()
        sc_cur.frame_set(eval_frame)
        bpy.context.view_layer.update()
        live = r.pose.bones["Hips"].matrix.copy()
        return max(abs(staged[i][j] - live[i][j]) for i in range(4) for j in range(4))

    # MUST-2: Armature Preserve Volume (two equally weighted helpers) under shear and animated nonuniform scale.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sh_p = bpy.data.objects.new("R7ShearP", None)
    sc.collection.objects.link(sh_p)
    sh_p.scale = (2.0, 1.0, 1.0)
    pv_rig = _three_bone_rig("R7ArmPVRig")
    pv_rig.parent = sh_p
    pv_rig.rotation_euler = (0.0, 0.0, math.radians(45.0))
    ac = pv_rig.pose.bones["Hips"].constraints.new("ARMATURE")
    ac.use_deform_preserve_volume = True
    for hn in ("H1", "H2"):
        tgt = ac.targets.new()
        tgt.target, tgt.subtarget, tgt.weight = pv_rig, hn, 0.5
    sc.frame_set(1)
    bpy.context.view_layer.update()
    pv_sh_refused = motion_world.unbounded(pv_rig, replacing=True)
    pv_sh_diff = _pose_diff(pv_rig, 1)
    ac.use_deform_preserve_volume = False
    lbe_sh_admitted = motion_world.unbounded(pv_rig, replacing=True)
    lbe_sh_diff = _pose_diff(pv_rig, 1)
    # Static unsheared rig with Preserve Volume stays admitted & exact.
    still_pv = _three_bone_rig("R7StillPVRig")
    ac_s = still_pv.pose.bones["Hips"].constraints.new("ARMATURE")
    ac_s.use_deform_preserve_volume = True
    for hn in ("H1", "H2"):
        tgt = ac_s.targets.new()
        tgt.target, tgt.subtarget, tgt.weight = still_pv, hn, 0.5
    still_pv_admitted = motion_world.unbounded(still_pv, replacing=True)
    still_pv_diff = _pose_diff(still_pv, 1)
    # Animated nonuniform parent scale (1,1,1) -> (2,1,1) with one helper rotated 90 deg around Z:
    # Preserve Volume refused & drifts; LBE admitted & matches; rigid translation-only carrier with PV stays admitted!
    anim_p = bpy.data.objects.new("R7AnimScaleP", None)
    sc.collection.objects.link(anim_p)
    for f, sv in ((1, (1.0, 1.0, 1.0)), (10, (2.0, 1.0, 1.0))):
        anim_p.scale = sv
        anim_p.keyframe_insert("scale", frame=f)
    pv_anim_rig = _three_bone_rig("R7AnimPVRig")
    pv_anim_rig.parent = anim_p
    pv_anim_rig.pose.bones["H1"].rotation_euler = (0.0, 0.0, math.radians(90.0))
    pv_anim_rig.pose.bones["H2"].rotation_euler = (0.0, 0.0, 0.0)
    ac_a = pv_anim_rig.pose.bones["Hips"].constraints.new("ARMATURE")
    ac_a.use_deform_preserve_volume = True
    for hn in ("H1", "H2"):
        tgt = ac_a.targets.new()
        tgt.target, tgt.subtarget, tgt.weight = pv_anim_rig, hn, 0.5
    sc.frame_set(1)
    bpy.context.view_layer.update()
    pv_anim_refused = motion_world.unbounded(pv_anim_rig, replacing=True)
    pv_anim_diff = _pose_diff(pv_anim_rig, 10)
    ac_a.use_deform_preserve_volume = False
    lbe_anim_admitted = motion_world.unbounded(pv_anim_rig, replacing=True)
    lbe_anim_diff = _pose_diff(pv_anim_rig, 10)
    # Rigid translation-only carrier with Rigify-style Preserve Volume -> admitted & exact!
    rigify_p = bpy.data.objects.new("R7RigifyTransP", None)
    sc.collection.objects.link(rigify_p)
    for f, loc in ((1, (0.0, 0.0, 0.0)), (10, (3.0, 0.0, 0.0))):
        rigify_p.location = loc
        rigify_p.keyframe_insert("location", frame=f)
    rigify_pv = _three_bone_rig("R7RigifyPVRig")
    rigify_pv.parent = rigify_p
    rigify_pv.pose.bones["H1"].rotation_euler = (0.0, 0.0, math.radians(90.0))
    ac_r = rigify_pv.pose.bones["Hips"].constraints.new("ARMATURE")
    ac_r.use_deform_preserve_volume = True
    for hn in ("H1", "H2"):
        tgt = ac_r.targets.new()
        tgt.target, tgt.subtarget, tgt.weight = rigify_pv, hn, 0.5
    sc.frame_set(1)
    bpy.context.view_layer.update()
    rigify_pv_admitted = motion_world.unbounded(rigify_pv, replacing=True)
    rigify_pv_diff = _pose_diff(rigify_pv, 10)
    check("armature_preserve_volume_two_helpers_refused_under_shear_and_warp_lbe_admitted",
          bool(pv_sh_refused) and pv_sh_diff > 0.1
          and lbe_sh_admitted is None and lbe_sh_diff < 1e-5
          and still_pv_admitted is None and still_pv_diff < 1e-5
          and bool(pv_anim_refused) and pv_anim_diff > 0.1
          and lbe_anim_admitted is None and lbe_anim_diff < 1e-5
          and rigify_pv_admitted is None and rigify_pv_diff < 1e-5,
          {"pv_sh_refused": pv_sh_refused, "pv_sh_diff": round(pv_sh_diff, 5),
           "lbe_sh_admitted": lbe_sh_admitted, "lbe_sh_diff": lbe_sh_diff,
           "still_pv_admitted": still_pv_admitted, "still_pv_diff": still_pv_diff,
           "pv_anim_refused": pv_anim_refused, "pv_anim_diff": round(pv_anim_diff, 5),
           "lbe_anim_admitted": lbe_anim_admitted, "lbe_anim_diff": lbe_anim_diff,
           "rigify_pv_admitted": rigify_pv_admitted, "rigify_pv_diff": rigify_pv_diff})

    # MUST-3 (updated for 0108 narrow carrier scope): scale-keyed carriers on COPY_ROTATION are refused cleanly,
    # including matching scale keys with edited X Bezier handles (bump & S-curve) which diverge > 0.05 live.
    h_car = bpy.data.objects.new("R7HandleCar", None)
    sc.collection.objects.link(h_car)
    for f in (1, 10):
        h_car.scale = (1.0, 1.0, 1.0)
        h_car.keyframe_insert("scale", frame=f)
    h_rig = _three_bone_rig("R7HandleRig")
    h_rig.parent = h_car
    h_rig.rotation_euler = (0.0, 0.0, math.radians(30.0))
    cr = h_rig.pose.bones["Hips"].constraints.new("COPY_ROTATION")
    cr.target, cr.subtarget = h_rig, "H1"
    cr.owner_space = cr.target_space = "WORLD"
    sc.frame_set(1)
    bpy.context.view_layer.update()
    h_keyed_refused = motion_world.unbounded(h_rig, replacing=True)
    bag = h_car.animation_data.action.layers[0].strips[0].channelbag(h_car.animation_data.action_slot)
    cx = bag.fcurves.find("scale", index=0)
    cx.keyframe_points[0].handle_right_type = "FREE"
    cx.keyframe_points[0].handle_right = (4.0, 3.0)
    sc.frame_set(1)
    bpy.context.view_layer.update()
    h_bump_refused = motion_world.unbounded(h_rig, replacing=True)
    h_bump_diff = _pose_diff(h_rig, 5)
    # Antisymmetric S-curve on X: matches Y/Z at f1, f5.5, and f10, yet nonuniform at f3!
    cx.keyframe_points[1].handle_left_type = "FREE"
    cx.keyframe_points[1].handle_left = (7.0, -1.0)
    sc.frame_set(1)
    bpy.context.view_layer.update()
    h_scurve_refused = motion_world.unbounded(h_rig, replacing=True)
    h_scurve_diff = _pose_diff(h_rig, 3)
    check("matching_scale_keys_with_edited_x_handles_refused_between_keys",
          bool(h_keyed_refused) and "rotation or scale" in h_keyed_refused
          and bool(h_bump_refused) and h_bump_diff > 0.05
          and bool(h_scurve_refused) and h_scurve_diff > 0.05,
          {"keyed_refused": h_keyed_refused,
           "bump_refused": h_bump_refused, "bump_diff": round(h_bump_diff, 5),
           "scurve_refused": h_scurve_refused, "scurve_diff": round(h_scurve_diff, 5)})

    # MUST-4: Translation-only carrier admits valid Copy Location rigs (partial axes & off-axis invert),
    # while rotating carrier refuses partial axes and offset/active invert stay refused.
    t_car = bpy.data.objects.new("R7TransCar", None)
    sc.collection.objects.link(t_car)
    for f, loc in ((1, (0.0, 0.0, 0.0)), (10, (3.0, -2.0, 1.5))):
        t_car.location = loc
        t_car.keyframe_insert("location", frame=f)
    cl_rig = _three_bone_rig("R7CopyLocRig")
    cl_rig.parent = t_car
    cl_rig.rotation_euler = (0.2, 0.3, 0.5)
    cl = cl_rig.pose.bones["Hips"].constraints.new("COPY_LOCATION")
    cl.target, cl.subtarget = cl_rig, "H1"
    cl.owner_space = cl.target_space = "WORLD"
    cl.use_x, cl.use_y, cl.use_z = False, False, True
    cl.invert_x, cl.influence = True, 0.5
    sc.frame_set(1)
    bpy.context.view_layer.update()
    cl_trans_admitted = motion_world.unbounded(cl_rig, replacing=True)
    cl_trans_diff = _pose_diff(cl_rig, 10)
    cl.invert_z = True
    cl_inv_refused = motion_world.unbounded(cl_rig, replacing=True)
    cl.invert_z, cl.use_offset = False, True
    cl_off_refused = motion_world.unbounded(cl_rig, replacing=True)
    # Adding carrier rotation makes partial-axis Copy Location diverge -> refused.
    cl.use_offset, cl.invert_x, cl.influence = False, False, 1.0
    cl_rig.pose.bones["Hips"].location = (0.0, 0.0, 0.4)
    for f, rot in ((1, (0.0, 0.0, 0.0)), (10, (0.3, 0.5, 0.9))):
        t_car.rotation_euler = rot
        t_car.keyframe_insert("rotation_euler", frame=f)
    sc.frame_set(1)
    bpy.context.view_layer.update()
    cl_rot_refused = motion_world.unbounded(cl_rig, replacing=True)
    cl_rot_diff = _pose_diff(cl_rig, 10)
    check("translation_only_carrier_admits_valid_copy_location_and_rotation_refuses_partial",
          cl_trans_admitted is None and cl_trans_diff < 1e-5
          and bool(cl_inv_refused) and bool(cl_off_refused)
          and bool(cl_rot_refused) and cl_rot_diff > 0.1,
          {"trans_admitted": cl_trans_admitted, "trans_diff": cl_trans_diff,
           "inv_refused": cl_inv_refused, "off_refused": cl_off_refused,
           "rot_refused": cl_rot_refused, "rot_diff": round(cl_rot_diff, 5)})

    # SHOULD-1: Same-rig Damped Track with RNA mixed POSE/WORLD spaces under translating carrier -> refused & drifts.
    dt_rig = _three_bone_rig("R7DampedTrackRig")
    dt_rig.parent = rigify_p
    dt = dt_rig.pose.bones["Hips"].constraints.new("DAMPED_TRACK")
    dt.target, dt.subtarget = dt_rig, "H1"
    dt.owner_space, dt.target_space = "POSE", "WORLD"
    sc.frame_set(1)
    bpy.context.view_layer.update()
    dt_mix_refused = motion_world.unbounded(dt_rig, replacing=True)
    dt_mix_diff = _pose_diff(dt_rig, 10)
    dt.owner_space = "WORLD"
    dt_world_admitted = motion_world.unbounded(dt_rig, replacing=True)
    dt_world_diff = _pose_diff(dt_rig, 10)
    check("damped_track_mixed_pose_world_refused_and_world_world_admitted",
          bool(dt_mix_refused) and dt_mix_diff > 0.1
          and dt_world_admitted is None and dt_world_diff < 1e-5,
          {"mix_refused": dt_mix_refused, "mix_diff": round(dt_mix_diff, 5),
           "world_admitted": dt_world_admitted, "world_diff": dt_world_diff})


def r9_narrow_carrier_cases():
    """Round 9 live Blender proofs (0108 Option c-narrow: provably static 3x3 linear carrier, no motion_world_carrier):
    1. MUST 1 (refused as stale): mid-job edits to a parent's keys/transform/drivers change motion_revision.rig_print
       immediately so stale() / _check_ready() refuses before publishing a stale work copy.
    2. MUST 2 (refused with reason): VERTEX_3 (and VERTEX) parent on a static mesh under an animated grandparent is
       refused by _deforms walking _chain(mesh) (live playback diverges > 0.3 m), while static grandparent is admitted.
    3. MUST 3 (admitted): fully overridden Offset scale layer (Base + OFFSET + top 100% REPLACE) is admitted via
       motion_world._scale_channels and matches Blender's evaluated world stretch, while un-overridden Offset refuses.
    4. MUST 4 (admitted + sound mirror): static unsheared mirrored (-1, 1, 1) / (-2, 1, 1) Preserve Volume,
       replacing=True mirrored Preserve Volume with flat outgoing keys, and translating positive-det (2, 1, 1)
       Preserve Volume are admitted with < 1e-5 live diff; translating negative-det Preserve Volume with scaled bones
       is refused (diverges > 2.0 m live).
    5. 2.3.0 narrow limit & 3,600-frame timing: rotation/scale-keyed or driven carriers on constrained control rigs
       refuse cleanly with actionable remedy, and guard + ancestor rig_print stay well under 50 ms on 3,600 frames."""
    import math
    import time
    from angelo_agent import job_motion_apply, motion_revision, motion_world, motion_workspace

    def _three_bone_rig(name):
        ad = bpy.data.armatures.new(name + "Data")
        r = bpy.data.objects.new(name, ad)
        bpy.context.scene.collection.objects.link(r)
        bpy.context.view_layer.objects.active = r
        bpy.ops.object.mode_set(mode="EDIT")
        for bn, h, t in (
            ("H1", (0.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
            ("H2", (1.0, 0.3, 0.2), (1.0, 0.3, 1.2)),
            ("Hips", (0.5, 0.2, 0.1), (0.5, 0.2, 1.1)),
        ):
            eb = ad.edit_bones.new(bn)
            eb.head, eb.tail = h, t
        bpy.ops.object.mode_set(mode="OBJECT")
        for bn, loc, rot, bscl in (
            ("H1", (0.2, -0.1, 0.3), (0.3, 0.2, 0.8), (1.3, 0.8, 1.1)),
            ("H2", (-0.1, 0.2, 0.1), (-0.2, 0.4, -0.5), (0.9, 1.2, 1.0)),
            ("Hips", (0.1, -0.2, 0.15), (0.1, 0.2, -0.3), (1.0, 1.0, 1.0)),
        ):
            pb = r.pose.bones[bn]
            pb.rotation_mode = "XYZ"
            pb.location, pb.rotation_euler, pb.scale = loc, rot, bscl
        return r

    def _pose_diff(r, eval_frame):
        sc_cur = bpy.context.scene
        sc_cur.frame_set(1)
        bpy.context.view_layer.update()
        w = motion_workspace.Workspace(sc_cur)
        try:
            cp = w.copy_rig(r)
            w.scene.frame_set(eval_frame)
            w.view_layer.update()
            staged = cp.pose.bones["Hips"].matrix.copy()
        finally:
            w.close()
        sc_cur.frame_set(eval_frame)
        bpy.context.view_layer.update()
        live = r.pose.bones["Hips"].matrix.copy()
        return max(abs(staged[i][j] - live[i][j]) for i in range(4) for j in range(4))

    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene

    # MUST 1: Mid-job parent key edits (even same max-stretch (2,1,1)->(1,2,1) or location edit without scrubbing)
    # invalidate motion_revision.rig_print so stale() / _check_ready() refuses before hand-over.
    p1 = bpy.data.objects.new("R9MidJobP", None)
    sc.collection.objects.link(p1)
    for f, loc in ((1, (0.0, 0.0, 0.0)), (10, (3.0, 0.0, 0.0))):
        p1.location = loc
        p1.scale = (2.0, 1.0, 1.0)
        p1.keyframe_insert("location", frame=f)
    r1 = _three_bone_rig("R9MidJobRig")
    r1.parent = p1
    sc.frame_set(1)
    bpy.context.view_layer.update()
    rp_start = motion_revision.rig_print(r1, skip_action=False, scene=sc)
    # Edit parent's key at frame 10 (without moving playhead from frame 1!).
    p1_bag = p1.animation_data.action.layers[0].strips[0].channelbag(p1.animation_data.action_slot)
    p1_loc_x = p1_bag.fcurves.find("location", index=0)
    p1_loc_x.keyframe_points[1].co.y = 7.0
    p1_loc_x.update()
    rp_after_key_edit = motion_revision.rig_print(r1, skip_action=False, scene=sc)
    # Restore key and mutate static scale (2,1,1) -> (1,2,1) (same max stretch 2.0!).
    p1_loc_x.keyframe_points[1].co.y = 3.0
    p1_loc_x.update()
    p1.scale = (1.0, 2.0, 1.0)
    bpy.context.view_layer.update()
    rp_after_scale_swap = motion_revision.rig_print(r1, skip_action=False, scene=sc)
    # Verify job_motion_apply._check_ready refuses stale parent edit cleanly.
    from types import SimpleNamespace
    staged_act = bpy.data.actions.new("R9StagedAct")
    fake_runner = SimpleNamespace(
        target=r1, scene=sc, plan=None, basis=((), rp_start),
        _basis=lambda: ((), motion_revision.rig_print(r1, skip_action=False, scene=sc)),
        pose_basis=motion_revision.pose_values(r1),
        ready={"action": staged_act, "slot": None, "frames": [1, 10], "replacing": True},
        rate=(sc.render.fps, sc.render.fps_base),
        work=SimpleNamespace(rate_disturbed=None),
    )
    midjob_refused = None
    try:
        job_motion_apply._check_ready(fake_runner)
    except ValueError as exc:
        midjob_refused = str(exc)
    check("r9_must1_midjob_parent_key_and_transform_edit_caught_stale",
          rp_after_key_edit != rp_start and rp_after_scale_swap != rp_start
          and bool(midjob_refused) and "changed" in midjob_refused,
          {"key_changed": rp_after_key_edit != rp_start, "scale_swap_changed": rp_after_scale_swap != rp_start,
           "midjob_refused": midjob_refused})

    # MUST 2: VERTEX_3 (and VERTEX) parent on a static mesh under an animated X-rotating grandparent -> refused!
    gp2 = bpy.data.objects.new("R9V3AnimGP", None)
    sc.collection.objects.link(gp2)
    for f, rx in ((1, 0.0), (10, math.radians(60.0))):
        gp2.rotation_euler = (rx, 0.0, 0.0)
        gp2.keyframe_insert("rotation_euler", frame=f)
    bpy.ops.mesh.primitive_plane_add()
    m2 = bpy.context.active_object
    m2.name = "R9V3StaticPlane"
    m2.parent = gp2
    r2 = _three_bone_rig("R9V3Rig")
    cl2 = r2.pose.bones["Hips"].constraints.new("COPY_LOCATION")
    cl2.target, cl2.subtarget = r2, "H1"
    cl2.owner_space = cl2.target_space = "WORLD"
    cl2.use_x = cl2.use_y = False
    cl2.use_z = True
    r2.parent = m2
    r2.parent_type = "VERTEX_3"
    r2.parent_vertices = (0, 1, 2)
    sc.frame_set(1)
    bpy.context.view_layer.update()
    v3_anim_refused = motion_world.unbounded(r2, replacing=True)
    v3_anim_diff = _pose_diff(r2, 10)
    r2.parent_type = "VERTEX"
    v1_anim_refused = motion_world.unbounded(r2, replacing=True)
    # Under a static grandparent, VERTEX_3 stays admitted & exact!
    gp2_still = bpy.data.objects.new("R9V3StillGP", None)
    sc.collection.objects.link(gp2_still)
    m2.parent = gp2_still
    r2.parent_type = "VERTEX_3"
    sc.frame_set(1)
    bpy.context.view_layer.update()
    v3_still_admitted = motion_world.unbounded(r2, replacing=True)
    v3_still_diff = _pose_diff(r2, 10)
    check("r9_must2_vertex3_under_animated_ancestor_refused_and_static_admitted",
          bool(v3_anim_refused) and "vertex parent" in v3_anim_refused and v3_anim_diff > 0.2
          and bool(v1_anim_refused) and "vertex parent" in v1_anim_refused
          and v3_still_admitted is None and v3_still_diff < 1e-5,
          {"v3_refused": v3_anim_refused, "v3_diff": round(v3_anim_diff, 5),
           "v1_refused": v1_anim_refused, "v3_still_admitted": v3_still_admitted, "v3_still_diff": v3_still_diff})

    # MUST 3: Fully overridden Offset scale layer (Base + OFFSET + top 100% REPLACE) -> admitted via single
    # motion_world._scale_channels rule (sticky scale_unknown gone), matching evaluated world stretch!
    p3 = bpy.data.objects.new("R9OverriddenScaleP", None)
    sc.collection.objects.link(p3)
    ad3 = p3.animation_data_create()
    act3 = bpy.data.actions.new("R9OverriddenScaleAct")
    slot3 = act3.slots.new("OBJECT", p3.name)
    ad3.action, ad3.action_slot = act3, slot3
    for lname, mix, inf, val in (("Base", "REPLACE", 1.0, 1.0), ("Off", "OFFSET", 1.0, 0.5),
                                 ("TopRep", "REPLACE", 1.0, 3.0)):
        lay = act3.layers.new(lname)
        lay.mix_mode, lay.influence = mix, inf
        bag = lay.strips.new(type="KEYFRAME").channelbag(slot3, ensure=True)
        for ax in range(3):
            fc = bag.fcurves.new("scale", index=ax)
            fc.keyframe_points.insert(1, val if ax == 0 else 1.0)
            fc.keyframe_points.insert(10, val if ax == 0 else 1.0)
            fc.update()
    r3 = _three_bone_rig("R9OverriddenScaleRig")
    r3.parent = p3
    ct3 = r3.pose.bones["Hips"].constraints.new("COPY_TRANSFORMS")
    ct3.target, ct3.subtarget = r3, "H1"
    ct3.owner_space = ct3.target_space = "WORLD"
    ct3.mix_mode, ct3.remove_target_shear, ct3.influence = "REPLACE", False, 1.0
    sc.frame_set(10)
    bpy.context.view_layer.update()
    eval_stretch3 = (r3.evaluated_get(bpy.context.evaluated_depsgraph_get()).matrix_world.to_3x3()
                     @ Vector((1.0, 0.0, 0.0))).length
    m3_admitted = motion_world.unbounded(r3, replacing=True)
    m3_stretch = motion_world.of(r3, (1, 10), sc, replacing=True).stretch(10)
    # Mute top Replace -> Offset layer exposed -> refused by _layered_scale!
    act3.layers[2].mute = True
    m3_exposed_refused = motion_world.unbounded(r3, replacing=True)
    check("r9_must3_overridden_offset_scale_layer_admitted_and_exposed_refused",
          m3_admitted is None and abs(m3_stretch - 3.0) < 1e-5 and abs(eval_stretch3 - 3.0) < 1e-5
          and bool(m3_exposed_refused) and "layered animation" in m3_exposed_refused,
          {"admitted": m3_admitted, "stretch": m3_stretch, "eval": eval_stretch3,
           "exposed_refused": m3_exposed_refused})

    # MUST 4: Static unsheared mirrored (-1, 1, 1) & (-2, 1, 1) Preserve Volume (and replacing=True with outgoing
    # flat keys on rig itself) AND translating positive-det (2, 1, 1) Preserve Volume -> admitted & exact (< 1e-5);
    # translating mirrored (-1, 1, 1) Preserve Volume with scaled bones -> refused & diverges > 2.0 m!
    p4_m = bpy.data.objects.new("R9MirrorStaticP", None)
    sc.collection.objects.link(p4_m)
    p4_m.scale = (-1.0, 1.0, 1.0)
    r4_m = _three_bone_rig("R9MirrorStaticPV")
    r4_m.parent = p4_m
    ac4 = r4_m.pose.bones["Hips"].constraints.new("ARMATURE")
    ac4.use_deform_preserve_volume = True
    for hn in ("H1", "H2"):
        t = ac4.targets.new()
        t.target, t.subtarget, t.weight = r4_m, hn, 0.5
    sc.frame_set(1)
    bpy.context.view_layer.update()
    m4_static_admitted = motion_world.unbounded(r4_m, replacing=False)
    m4_static_diff = _pose_diff(r4_m, 10)
    # Outgoing flat keys on mirrored rig itself with replacing=True -> admitted & exact!
    for f in (1, 10):
        r4_m.location = (0.0, 0.0, 0.0)
        r4_m.keyframe_insert("location", frame=f)
    sc.frame_set(1)
    bpy.context.view_layer.update()
    m4_rep_admitted = motion_world.unbounded(r4_m, replacing=True)
    # Translating positive-det (2, 1, 1) Preserve Volume -> admitted & exact!
    p4_pos = bpy.data.objects.new("R9TransPos211P", None)
    sc.collection.objects.link(p4_pos)
    p4_pos.scale = (2.0, 1.0, 1.0)
    for f, loc in ((1, (0.0, 0.0, 0.0)), (10, (3.0, -1.0, 0.5))):
        p4_pos.location = loc
        p4_pos.keyframe_insert("location", frame=f)
    r4_pos = _three_bone_rig("R9TransPos211PV")
    r4_pos.parent = p4_pos
    ac4p = r4_pos.pose.bones["Hips"].constraints.new("ARMATURE")
    ac4p.use_deform_preserve_volume = True
    for hn in ("H1", "H2"):
        t = ac4p.targets.new()
        t.target, t.subtarget, t.weight = r4_pos, hn, 0.5
    sc.frame_set(1)
    bpy.context.view_layer.update()
    m4_pos_admitted = motion_world.unbounded(r4_pos, replacing=True)
    m4_pos_diff = _pose_diff(r4_pos, 10)
    # Translating negative-det (-1, 1, 1) Preserve Volume with scaled bones -> refused & diverges > 2.0 m!
    for f, loc in ((1, (0.0, 0.0, 0.0)), (10, (3.0, 0.0, 0.0))):
        p4_m.location = loc
        p4_m.keyframe_insert("location", frame=f)
    sc.frame_set(1)
    bpy.context.view_layer.update()
    m4_neg_trans_refused = motion_world.unbounded(r4_m, replacing=True)
    m4_neg_trans_diff = _pose_diff(r4_m, 10)
    check("r9_must4_static_mirror_and_translating_pos_pv_admitted_moving_mirror_refused",
          m4_static_admitted is None and m4_static_diff < 1e-5
          and m4_rep_admitted is None
          and m4_pos_admitted is None and m4_pos_diff < 1e-5
          and bool(m4_neg_trans_refused) and m4_neg_trans_diff > 2.0,
          {"static_admitted": m4_static_admitted, "static_diff": m4_static_diff,
           "rep_admitted": m4_rep_admitted, "pos_admitted": m4_pos_admitted, "pos_diff": m4_pos_diff,
           "neg_trans_refused": m4_neg_trans_refused, "neg_trans_diff": round(m4_neg_trans_diff, 5)})

    # 2.3.0 narrow limit: rotation/scale-keyed or driven carriers on constrained control rigs refused with clear
    # actionable reason, AND 3,600-frame guard + ancestor rig_print timing stays fast (< 50 ms).
    p5 = bpy.data.objects.new("R9RotScaleKeyedP", None)
    sc.collection.objects.link(p5)
    for f, sx in ((1, 0.01), (10, 0.010005)):
        p5.scale = (sx, 0.01, 0.01)
        p5.keyframe_insert("scale", frame=f)
    r5 = _three_bone_rig("R9NarrowLimitRig")
    r5.parent = p5
    cr5 = r5.pose.bones["Hips"].constraints.new("COPY_ROTATION")
    cr5.target, cr5.subtarget = r5, "H1"
    cr5.owner_space = cr5.target_space = "WORLD"
    sc.frame_set(1)
    bpy.context.view_layer.update()
    lim_scale_why = motion_world.unbounded(r5, replacing=True) or ""
    p5_rot = bpy.data.objects.new("R9FlatRotKeyedP", None)
    sc.collection.objects.link(p5_rot)
    for f in (1, 10):
        p5_rot.rotation_euler = (0.2, 0.3, 0.5)
        p5_rot.keyframe_insert("rotation_euler", frame=f)
    r5.parent = p5_rot
    sc.frame_set(1)
    bpy.context.view_layer.update()
    lim_rot_why = motion_world.unbounded(r5, replacing=True) or ""
    p5_drv = bpy.data.objects.new("R9RotDrivenP", None)
    sc.collection.objects.link(p5_drv)
    p5_drv.driver_add("rotation_euler", 2).driver.expression = "0.5"
    r5.parent = p5_drv
    sc.frame_set(1)
    bpy.context.view_layer.update()
    lim_drv_why = motion_world.unbounded(r5, replacing=True) or ""
    # 3,600-frame parent timing check (location-animated parent + constrained rig).
    p_3600 = bpy.data.objects.new("R9Bench3600P", None)
    sc.collection.objects.link(p_3600)
    ad_b = p_3600.animation_data_create()
    act_b = bpy.data.actions.new("R9Bench3600Act")
    slot_b = act_b.slots.new("OBJECT", p_3600.name)
    ad_b.action, ad_b.action_slot = act_b, slot_b
    bag_b = act_b.layers.new("Base").strips.new(type="KEYFRAME").channelbag(slot_b, ensure=True)
    for ax in range(3):
        fc_b = bag_b.fcurves.new("location", index=ax)
        fc_b.keyframe_points.add(3600)
        coords = [0.0] * 7200
        for fi in range(3600):
            coords[2 * fi] = float(fi + 1)
            coords[2 * fi + 1] = math.sin(fi * 0.01 + ax)
        fc_b.keyframe_points.foreach_set("co", coords)
        fc_b.update()
    r5.parent = p_3600
    sc.frame_set(1)
    bpy.context.view_layer.update()
    t0 = time.perf_counter()
    b3600_admitted = motion_world.unbounded(r5, replacing=True, frames=(1, 3600), scene=sc)
    t1 = time.perf_counter()
    _ = motion_revision.rig_print(r5, skip_action=False, scene=sc)
    t2 = time.perf_counter()
    unbounded_ms = round((t1 - t0) * 1000.0, 3)
    rig_print_ms = round((t2 - t1) * 1000.0, 3)
    check("r9_narrow_limit_refusal_reasons_and_3600f_timing",
          "rotation or scale animation on R9RotScaleKeyedP" in lim_scale_why
          and "keep rotation and scale unkeyed" in lim_scale_why
          and "rotation or scale animation on R9FlatRotKeyedP" in lim_rot_why
          and "driven rotation or scale on R9RotDrivenP" in lim_drv_why
          and b3600_admitted is None and (unbounded_ms + rig_print_ms) < 50.0,
          {"scale_why": lim_scale_why, "rot_why": lim_rot_why, "drv_why": lim_drv_why,
           "b3600_admitted": b3600_admitted, "unbounded_ms": unbounded_ms, "rig_print_ms": rig_print_ms})


def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    standing_cases()
    keyed_cases()
    unbounded_cases()
    layered_scale_case()
    replacing_cases()
    helper_chain_case()
    conditions_case()
    ownership_case()
    revision_scrub_case()
    wrap_case()
    animation_layer_read_cases()
    r2_review_layer_cases()
    r4_review_layer_cases()
    r6_review_cases()
    r7_review_cases()
    r9_narrow_carrier_cases()
    state["success"] = bool(state["checks"]) and all(state["checks"].values())


try:
    main()
except Exception as error:   # noqa: BLE001 - reported, the suite fails.
    state["error"] = "".join(traceback.format_exception(error))
finally:
    state["failed"] = [name for name, ok in state["checks"].items() if not ok]
    (OUT / "motion-world.json").write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_MOTION_WORLD", json.dumps({"success": state["success"], "failed": state["failed"]}), flush=True)
