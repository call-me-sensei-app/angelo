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
    state["success"] = bool(state["checks"]) and all(state["checks"].values())


try:
    main()
except Exception as error:   # noqa: BLE001 - reported, the suite fails.
    state["error"] = "".join(traceback.format_exception(error))
finally:
    state["failed"] = [name for name, ok in state["checks"].items() if not ok]
    (OUT / "motion-world.json").write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_MOTION_WORLD", json.dumps({"success": state["success"], "failed": state["failed"]}), flush=True)
