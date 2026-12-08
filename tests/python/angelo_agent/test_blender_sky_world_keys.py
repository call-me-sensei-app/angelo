# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which keys on a sky World are Sky and Sun's own, in the running app (doc/angelo/sky_atmosphere.rst, "Keys";
``sky_world_keys``). Background, nothing rendered.

A keyed sky keys the World's node tree in an Action of its own, which the next Apply removes, and never a slot of the
World's Action; a person's other take in a NODETREE slot of the World's Action survives every Apply. The sky's World
curves (its shadow's angular size, the wind's drift) are in its own channel group and only those are removed; a
person's key or driver on one of those channels refuses Apply before anything changes, as NLA tweak mode does. A keyed
sky after a still one with the World's slot unassigned writes its keys whole. Codex r8 of the sky star merge
(27860b63ab8, MUST 1 to 3). Writes sky-world-keys.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import datetime
import json
import traceback

import bpy

import sky_light_scenes as sl  # noqa: E402
from angelo_agent import sky_preview, sky_spec, sky_system, sky_world_keys  # noqa: E402

REPORT = sl.Report("sky-world-keys.json")
TODAY = datetime.date(2026, 12, 1)
KEYED = {"place": {"city": "Cape Town"}, "date": "2026-12-01", "keys": [
    {"frame": 1, "time": "07:00", "clouds": "CLEAR", "wind": 2.0},
    {"frame": 101, "time": "17:00", "look": "OVERCAST", "star": "ORANGE_DWARF", "wind": 12.0}]}
STILL = {"sun": {"elevation": 32.0, "azimuth": 140.0}}


def tagged():
    return [a.name for a in bpy.data.actions if a.get(sky_world_keys.TREE_TAG)]


def curves(action, slot):
    return [(c.data_path, c.group.name if c.group else None, len(c.keyframe_points))
            for layer in action.layers for strip in layer.strips
            for bag in [strip.channelbag(slot)] if bag is not None for c in bag.fcurves]


def refused(scene, request):
    """Whether Apply refused ``request``, leaving sky state and World curves unchanged (negative cases only)."""
    world = scene.world
    before = (json.dumps(sky_system.state(scene), sort_keys=True), world.name,
              curves(world.animation_data.action, world.animation_data.action_slot)
              if world.animation_data and world.animation_data.action and world.animation_data.action_slot else [])
    try:
        sky_system.apply(scene, request, today=TODAY)
    except sky_spec.SkyError:
        world = scene.world
        after = (json.dumps(sky_system.state(scene), sort_keys=True), world.name,
                 curves(world.animation_data.action, world.animation_data.action_slot)
                 if world.animation_data and world.animation_data.action and world.animation_data.action_slot else [])
        return before == after
    return False


def accepted(scene, request):
    """Call Apply directly on ``scene``; return ``""`` only if it succeeds on the same World, else a failure note."""
    world = scene.world
    try:
        sky_system.apply(scene, request, today=TODAY)
    except sky_spec.SkyError as error:
        return str(error)
    if world is None or scene.world != world:
        return "replaced world %r with %r" % (world and world.name, scene.world and scene.world.name)
    return ""


def tree_phase():
    """The tree's keys are in the sky's own Action; a person's NODETREE take in the World's Action stays."""
    scene = sl.pole_scene(size=(32, 32), samples=4)
    sky_system.apply(scene, KEYED, today=TODAY)
    world = scene.world
    tree_action = world.node_tree.animation_data.action if world.node_tree.animation_data else None
    world_action = world.animation_data.action
    tree_slots = [s.identifier for s in world_action.slots if s.target_id_type == 'NODETREE']
    REPORT.check("tree_keys_in_the_skys_own_action", tree_action is not None and
                 bool(tree_action.get(sky_world_keys.TREE_TAG)) and tree_action != world_action and not tree_slots,
                 "%s %s" % (tree_action and tree_action.name, tree_slots))
    take = world_action.slots.new(id_type='NODETREE', name="Person's take")
    bag = world_action.layers[0].strips[0].channelbag(take, ensure=True)
    curve = bag.fcurves.new('nodes["Background"].inputs[1].default_value')
    curve.keyframe_points.insert(1.0, 2.0)
    curve.keyframe_points.insert(50.0, 4.0)
    sky_system.apply(scene, STILL)
    REPORT.check("still_apply_removes_the_skys_tree_action", not tagged(), str(tagged()))
    sky_system.apply(scene, KEYED, today=TODAY)
    sky_system.apply(scene, STILL)
    kept = curves(world_action, take) if take in list(world_action.slots) else []
    REPORT.check("persons_nodetree_take_survives_every_apply", kept == [
        ('nodes["Background"].inputs[1].default_value', None, 2)], str(kept))
    sky_system.clear(scene)


def person_keys_phase():
    """A hand-keyed sun_angle (no group) or a driver on it refuses Apply, keyed or still, before any change."""
    scene = sl.pole_scene(size=(32, 32), samples=4)
    sky_system.apply(scene, STILL)
    world = scene.world
    world.keyframe_insert("sun_angle", frame=1)
    REPORT.check("hand_keyed_sun_angle_refuses_a_keyed_apply", refused(scene, KEYED))
    REPORT.check("hand_keyed_sun_angle_refuses_a_still_apply", refused(scene, STILL))
    world.animation_data.action = None
    world.driver_add("sun_angle").driver.expression = "0.01"
    REPORT.check("a_driver_on_sun_angle_refuses_apply", refused(scene, STILL))
    world.driver_remove("sun_angle")
    sky_system.apply(scene, STILL)
    REPORT.check("apply_again_once_they_are_gone", scene.world == world)
    sky_system.clear(scene)


def tweak_phase():
    """NLA tweak mode (the World's Action read-only) refuses Apply before any change."""
    scene = sl.pole_scene(size=(32, 32), samples=4)
    sky_system.apply(scene, KEYED, today=TODAY)
    world = scene.world
    data = world.animation_data
    action, slot = data.action, data.action_slot
    track = data.nla_tracks.new()
    strip = track.strips.new("Day", 1, action)
    strip.action_slot = slot
    data.action = None
    data.nla_tracks.active = track
    strip.select = True
    data.use_tweak_mode = True
    REPORT.check("tweak_mode_entered", bool(data.use_tweak_mode))
    REPORT.check("tweak_mode_refuses_apply", refused(scene, STILL))
    data.use_tweak_mode = False
    sky_system.clear(scene)


def unassigned_slot_phase():
    """Keyed, the World's slot unassigned with its Action kept, still, keyed: the last writes its keys whole."""
    scene = sl.pole_scene(size=(32, 32), samples=4)
    sky_system.apply(scene, KEYED, today=TODAY)
    world = scene.world

    def tree_curves():
        data = world.node_tree.animation_data
        return sorted(curves(data.action, data.action_slot))
    fresh = tree_curves()
    try:
        world.animation_data.action_slot = None
        unassigned = world.animation_data.action_slot is None
    except (AttributeError, TypeError, RuntimeError) as error:
        unassigned = str(error)
    REPORT.fact("slot_unassigned", unassigned)
    # Unassigning the slot changes the sky's own animation (its keys no longer play): Apply refuses before any change
    # (sky_world_keys' record), or, the slot assigned again, a keyed sky after a still one writes its keys whole.
    REPORT.check("an_unassigned_sky_slot_refuses_apply", unassigned is True and refused(scene, STILL)
                 and world.animation_data.action_slot is None, str(unassigned))
    world.animation_data.action_slot = world.animation_data.action.slots[0]
    error = ""
    try:
        sky_system.apply(scene, STILL)
        sky_system.apply(scene, KEYED, today=TODAY)
    except Exception as failure:   # noqa: BLE001 - the defect raised from the bulk writer.
        error = repr(failure)
    again = [] if error else tree_curves()
    REPORT.check("keyed_after_still_writes_whole_keys", not error and fresh and again == fresh,
                 "%s %d %d" % (error, len(fresh), len(again)))
    sky_system.clear(scene)


def edited_phase():
    """r9 MUST-1/4: a key a person adds to the sky's own sun_angle curve (Blender reuses the curve and its group) is
    an edit: Apply refuses, keyed or still, before any change, and a preview's Cancel keeps the sky it shows rather
    than taking the World off."""
    scene = sl.pole_scene(size=(32, 32), samples=4)
    sky_system.apply(scene, KEYED, today=TODAY)
    world = scene.world
    world.sun_angle = 0.2
    world.keyframe_insert("sun_angle", frame=50)
    REPORT.check("an_edited_sky_key_refuses_a_still_apply", refused(scene, STILL))
    REPORT.check("an_edited_sky_key_refuses_a_keyed_apply", refused(scene, KEYED))
    reason = sky_preview.put_back(scene, STILL, TODAY)
    REPORT.check("cancel_keeps_the_previewed_sky_it_cannot_put_back", bool(reason) and scene.world == world
                 and world.animation_data is not None, str(reason))
    sky_system.clear(scene)


def shared_first_write_phase():
    """r9 MUST-2: a still sky World sharing its Action (only mist keys) with another World: the keyed Apply's first
    write goes into this World's own copy, never the shared one."""
    scene = sl.pole_scene(size=(32, 32), samples=4)
    sky_system.apply(scene, STILL)
    world = scene.world
    world.mist_settings.keyframe_insert("depth", frame=1)
    other = bpy.data.worlds.new("Shares the Action")
    other.animation_data_create()
    other.animation_data.action = world.animation_data.action
    other.animation_data.action_slot = world.animation_data.action_slot
    shared = world.animation_data.action
    sky_system.apply(scene, KEYED, today=TODAY)
    paths = {c[0] for c in curves(shared, other.animation_data.action_slot)}
    REPORT.check("a_shared_action_takes_no_sky_key", "sun_angle" not in paths
                 and scene.world.animation_data.action != shared, str(sorted(paths)))
    bpy.data.worlds.remove(other)
    sky_system.clear(scene)


def tree_tweak_and_layers_phase():
    """r9 MUST-3/5: Through the Day keys only the tree; NLA tweak mode on the tree refuses Apply. A World Action with
    two animation layers refuses a keyed Apply (absolute keys would add to the other layer)."""
    scene = sl.pole_scene(size=(32, 32), samples=4)
    sky_system.apply(scene, {"place": {"city": "Cape Town"}, "date": "2026-12-01", "time": "07:00",
                             "animate": {"to": "17:00", "frames": [1, 48]}}, today=TODAY)
    tree = scene.world.node_tree.animation_data
    action, slot = tree.action, tree.action_slot
    track = tree.nla_tracks.new()
    strip = track.strips.new("Day", 1, action)
    strip.action_slot = slot
    tree.action = None
    tree.nla_tracks.active = track
    strip.select = True
    tree.use_tweak_mode = True
    REPORT.check("tree_tweak_mode_refuses_apply", bool(tree.use_tweak_mode) and refused(scene, STILL))
    tree.use_tweak_mode = False
    sky_system.clear(scene)
    scene = sl.pole_scene(size=(32, 32), samples=4)
    sky_system.apply(scene, STILL)
    world = scene.world
    world.mist_settings.keyframe_insert("depth", frame=1)
    try:
        world.animation_data.action.layers.new("Upper")
        layered = len(world.animation_data.action.layers) > 1
    except (AttributeError, RuntimeError, TypeError) as error:
        layered = str(error)
    REPORT.fact("second_layer", layered)
    REPORT.check("a_layered_world_action_refuses_a_keyed_apply", layered is True and refused(scene, KEYED))
    sky_system.clear(scene)


def linked_copy_phase():
    """r9 MUST-3: a linked scene copy builds a World of its own, so a person's key on the source's World never refuses
    the copy's Apply."""
    scene = sl.pole_scene(size=(32, 32), samples=4)
    sky_system.apply(scene, STILL)
    scene.world.keyframe_insert("sun_angle", frame=1)   # The person's, on the source's World.
    copy = scene.copy()
    try:
        sky_system.apply(copy, STILL)
        applied = copy.world is not None and copy.world != scene.world
    except sky_spec.SkyError as error:
        applied = str(error)
    REPORT.check("a_linked_copy_applies_on_a_world_of_its_own", applied is True, str(applied))


def graph_edits_phase():
    """r10 MUST-1/3/4: a Graph Editor edit to the sky's own curve (interpolation, a modifier) refuses Apply; a driver a
    person adds to a still sky's tree refuses Apply and Cancel keeps it; a still sky over a shared Action leaves it
    shared; NLA strips under the World's Action refuse a keyed Apply."""
    scene = sl.pole_scene(size=(32, 32), samples=4)
    sky_system.apply(scene, KEYED, today=TODAY)
    world = scene.world
    curve = next(c for c in curves_of(world) if c.data_path == "sun_angle")
    curve.keyframe_points[0].interpolation = "CONSTANT"
    REPORT.check("an_interpolation_edit_refuses_apply", refused(scene, STILL))
    curve.keyframe_points[0].interpolation = "LINEAR"
    curve.modifiers.new("NOISE")
    REPORT.check("a_modifier_refuses_apply", refused(scene, STILL))
    sky_system.clear(scene)
    scene = sl.pole_scene(size=(32, 32), samples=4)
    sky_system.apply(scene, STILL)
    world = scene.world
    socket = next(n for n in world.node_tree.nodes if n.type == "BACKGROUND").inputs["Strength"]
    socket.driver_add("default_value").driver.expression = "2.0"
    REPORT.check("a_driver_on_a_still_skys_tree_refuses_apply", refused(scene, STILL))
    reason = sky_preview.put_back(scene, None, TODAY)
    REPORT.check("cancel_keeps_an_edited_first_preview", bool(reason) and scene.world == world, str(reason))
    scene = sl.pole_scene(size=(32, 32), samples=4)
    sky_system.apply(scene, STILL)
    world = scene.world
    world.mist_settings.keyframe_insert("depth", frame=1)
    other = bpy.data.worlds.new("Shares the Action")
    other.animation_data_create()
    other.animation_data.action = shared = world.animation_data.action
    sky_system.apply(scene, STILL)
    REPORT.check("a_still_sky_leaves_a_shared_action_shared", world.animation_data.action == shared)
    track = world.animation_data.nla_tracks.new()
    track.strips.new("Mist", 1, shared)
    REPORT.check("nla_strips_refuse_a_keyed_apply", refused(scene, KEYED))
    bpy.data.worlds.remove(other)


def r11_phase():
    """r11 of a935108dbce. MUST-2: a key a person inserts on a still sky's node (an Action Blender makes, not the sky's)
    or an Action of their own on the tree refuses Apply, the Action kept; an edit to a key's easing amplitude (a field
    the old record skipped) refuses. MUST-3: a first preview whose World a person keyed (its Mist Depth) is kept by
    Cancel, the key with it. MUST-4: keyed Apply over a shared World Action with its slot left unassigned keeps the
    slot unassigned in the copy and leaves the person's curve untouched in both. SHOULD: a record of an earlier format
    refuses. Held out: selecting keys is no edit; a fresh still sky Cancels cleanly."""
    scene = sl.pole_scene(size=(32, 32), samples=4)
    sky_system.apply(scene, STILL)
    world = scene.world
    socket = next(n for n in world.node_tree.nodes if n.type == "BACKGROUND").inputs["Strength"]
    socket.keyframe_insert("default_value", frame=1)
    made = world.node_tree.animation_data.action
    REPORT.check("a_key_on_a_still_skys_node_refuses_apply", made is not None and not made.get(
        sky_world_keys.TREE_TAG) and refused(scene, STILL) and world.node_tree.animation_data.action == made)
    world.node_tree.animation_data.action = None
    own = bpy.data.actions.new("The person's node take")
    world.node_tree.animation_data.action = own
    REPORT.check("a_persons_action_on_the_tree_refuses_apply", refused(scene, STILL)
                 and world.node_tree.animation_data.action == own)
    world.node_tree.animation_data_clear()
    err = accepted(scene, STILL)
    REPORT.check("cleared_it_applies_again", not err, err)
    sky_system.clear(scene)

    scene = sl.pole_scene(size=(32, 32), samples=4)
    sky_system.apply(scene, KEYED, today=TODAY)
    world = scene.world
    curve = next(c for c in curves_of(world) if c.data_path == "sun_angle")
    for point in curve.keyframe_points:   # Held out: selection is no edit.
        point.select_control_point = not point.select_control_point
    err = accepted(scene, KEYED)
    REPORT.check("selecting_keys_is_no_edit", not err, err)
    curve = next(c for c in curves_of(scene.world) if c.data_path == "sun_angle")
    curve.keyframe_points[0].amplitude = curve.keyframe_points[0].amplitude + 0.5
    REPORT.check("an_easing_amplitude_edit_refuses_apply", refused(scene, STILL))
    scene.world[sky_world_keys.RECORD] = "0123456789abcdef"   # An earlier format's record.
    REPORT.check("a_record_of_an_earlier_format_refuses_apply", refused(scene, STILL))
    sky_system.clear(scene)

    scene = sl.pole_scene(size=(32, 32), samples=4)
    sky_system.apply(scene, STILL)
    world = scene.world
    world.mist_settings.keyframe_insert("depth", frame=1)
    reason = sky_preview.put_back(scene, None, TODAY)
    kept = scene.world == world and world.animation_data is not None and world.animation_data.action is not None
    REPORT.check("cancel_keeps_a_first_preview_whose_world_a_person_keyed", bool(reason) and kept, str(reason))
    scene = sl.pole_scene(size=(32, 32), samples=4)
    sky_system.apply(scene, STILL)
    REPORT.check("a_fresh_still_sky_cancels_cleanly", sky_preview.put_back(scene, None, TODAY) is None
                 and not sky_system.state(scene))

    scene = sl.pole_scene(size=(32, 32), samples=4)
    sky_system.apply(scene, STILL)
    world = scene.world
    world.keyframe_insert("sun_angle", frame=1)   # The person's curve, ungrouped, in a slot of their Action.
    shared = world.animation_data.action
    slot = world.animation_data.action_slot
    other = bpy.data.worlds.new("Shares the take")
    other.animation_data_create()
    other.animation_data.action = shared
    world.animation_data.action_slot = None   # Left unassigned on purpose.
    REPORT.check("the_take_is_left_unassigned", world.animation_data.action_slot is None)
    person_values = [tuple(k.co) for c in curves_of_slot(shared, slot) for k in c.keyframe_points]
    error = ""
    try:
        sky_system.apply(scene, KEYED, today=TODAY)
    except sky_spec.SkyError as failure:
        error = str(failure)
    data = world.animation_data
    original = [(c.data_path, len(c.keyframe_points)) for c in curves_of_slot(shared, slot)]
    copied = data.action
    in_copy = [(c.data_path, len(c.keyframe_points)) for c in curves_of_slot(copied, copied.slots[slot.identifier])] \
        if copied is not None and copied != shared and slot.identifier in [s.identifier for s in copied.slots] else None
    REPORT.fact("unassigned_shared_take", {"error": error, "original": original, "copy": in_copy,
                                           "slot": getattr(data.action_slot, "identifier", None)})
    copy_values = [tuple(k.co) for c in curves_of_slot(copied, copied.slots[slot.identifier])
                   for k in c.keyframe_points] if in_copy is not None else None
    REPORT.check("an_unassigned_slot_stays_the_persons_across_the_copy", not error and original == [("sun_angle", 1)]
                 and copied != shared and in_copy == [("sun_angle", 1)] and copy_values == person_values
                 and [tuple(k.co) for c in curves_of_slot(shared, slot) for k in c.keyframe_points] == person_values
                 and getattr(data.action_slot, "identifier", None) != slot.identifier, error)
    bpy.data.worlds.remove(other)


def curves_of_slot(action, slot):
    return [c for layer in action.layers for strip in layer.strips
            for bag in [strip.channelbag(slot)] if bag is not None for c in bag.fcurves]


def r12_phase():
    """r12 of b525de15c2b. MUST-1: muting the sky's tree Action layer, or its World curves' channel group, is an edit:
    Apply refuses. MUST-2: a clean keyed first preview Cancels (the World goes). MUST-3: an Action with an empty
    assigned slot beside a filled take keeps the World on Cancel; a take added to the sky's tree Action refuses
    Apply. SHOULD: an earlier-format record names itself."""
    scene = sl.pole_scene(size=(32, 32), samples=4)
    sky_system.apply(scene, KEYED, today=TODAY)
    world = scene.world
    layer = world.node_tree.animation_data.action.layers[0]
    muted = hasattr(layer, "mute")
    if muted:
        layer.mute = True
    REPORT.check("a_muted_tree_layer_refuses_apply", muted and refused(scene, STILL), str(muted))
    if muted:
        layer.mute = False
    group = next(c.group for c in curves_of(world) if c.group is not None and c.group.name == sky_world_keys.GROUP)
    group.mute = True
    REPORT.check("a_muted_channel_group_refuses_apply", refused(scene, STILL))
    group.mute = False
    tree_action = world.node_tree.animation_data.action
    take = tree_action.slots.new(id_type='NODETREE', name="Another take")
    REPORT.check("a_take_added_to_the_skys_tree_action_refuses_apply", take is not None and refused(scene, STILL))
    tree_action.slots.remove(take)
    world[sky_world_keys.RECORD] = "abc"
    try:
        sky_system.apply(scene, STILL)
        named = ""
    except sky_spec.SkyError as error:
        named = str(error)
    REPORT.check("an_earlier_format_says_so", "earlier Angelo build" in named, named)
    sky_system.clear(scene)

    scene = sl.pole_scene(size=(32, 32), samples=4)
    sky_system.apply(scene, KEYED, today=TODAY)
    world_name = scene.world.name
    REPORT.check("a_clean_keyed_first_preview_cancels", sky_preview.put_back(scene, None, TODAY) is None
                 and world_name not in bpy.data.worlds and not sky_system.state(scene))

    scene = sl.pole_scene(size=(32, 32), samples=4)
    sky_system.apply(scene, STILL)
    world = scene.world
    action = bpy.data.actions.new("The person's World takes")
    world.animation_data_create()
    world.animation_data.action = action
    filled = action.slots.new(id_type='WORLD', name="Filled take")
    empty = action.slots.new(id_type='WORLD', name="Empty take")
    action.layers.new("Layer").strips.new(type='KEYFRAME').channelbags.new(filled).fcurves.new(
        "mist_settings.depth").keyframe_points.insert(1, 3.0)
    world.animation_data.action_slot = empty
    reason = sky_preview.put_back(scene, None, TODAY)
    REPORT.check("an_empty_assigned_slot_beside_a_take_keeps_the_world", bool(reason) and scene.world == world
                 and action.users >= 1, str(reason))


def rename_and_retarget_phase():
    """Task Q r2 (review of e5ef72543ee): renaming the owning Scene, World or tree Action accepts Apply on windy still,
    keyed and full-copy skies, while retargeting any driver target or editing a real key still refuses."""
    windy = {"place": {"city": "Lisbon"}, "date": "2026-06-21", "moment": "NOON", "clouds": "FEW", "wind": 10.0}
    scene = sl.pole_scene(size=(32, 32), samples=4)
    sky_system.apply(scene, windy, today=TODAY)
    scene.name = "Renamed Still"
    err = accepted(scene, windy)
    REPORT.check("still_windy_scene_rename_allows_apply", not err, err)
    other_scene = bpy.data.scenes.new("Other")
    scene.world.node_tree.animation_data.drivers[0].driver.variables[0].targets[0].id = other_scene
    REPORT.check("still_windy_retarget_scene_refuses_apply", refused(scene, STILL))
    bpy.data.scenes.remove(other_scene)
    sky_system.clear(scene)

    scene = sl.pole_scene(size=(32, 32), samples=4)
    sky_system.apply(scene, KEYED, today=TODAY)
    world = scene.world
    scene.name, world.name, world.node_tree.animation_data.action.name = "Renamed Keyed", "Renamed Sky", "Renamed Tree"
    path = str(sl.OUT / "sky-keyed-renamed.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path)
    scene = bpy.context.scene
    err = accepted(scene, KEYED)
    REPORT.check("keyed_windy_renames_allow_apply", not err, err)
    other_world = bpy.data.worlds.new("Other World")
    drift = next(v for v in scene.world.node_tree.animation_data.drivers[0].driver.variables if v.name == "drift")
    drift.targets[0].id = other_world
    REPORT.check("keyed_windy_retarget_world_refuses_apply", refused(scene, STILL))
    drift.targets[0].id = scene.world
    scene.world.sun_angle = 0.25
    scene.world.keyframe_insert("sun_angle", frame=50)
    REPORT.check("keyed_windy_real_key_edit_refuses_apply", refused(scene, STILL))
    bpy.data.worlds.remove(other_world)
    sky_system.clear(scene)

    scene = sl.pole_scene(size=(32, 32), samples=4)
    sky_system.apply(scene, KEYED, today=TODAY)
    source_world = scene.world
    source_state = json.dumps(sky_system.state(scene), sort_keys=True)
    source_record = source_world.get(sky_world_keys.RECORD)
    source_curves = curves(source_world.animation_data.action, source_world.animation_data.action_slot)
    source_tree_action = source_world.node_tree.animation_data.action
    source_tree_curves = sorted(curves(source_tree_action, source_world.node_tree.animation_data.action_slot))
    before = {s.name for s in bpy.data.scenes}
    with bpy.context.temp_override(scene=scene):
        bpy.ops.scene.new(type="FULL_COPY")
    copied = next(s for s in bpy.data.scenes if s.name not in before)
    copied_world = copied.world
    copied_record = copied_world.get(sky_world_keys.RECORD) if copied_world is not None else None
    copied_drivers = (len(copied_world.node_tree.animation_data.drivers)
                      if copied_world and copied_world.node_tree and copied_world.node_tree.animation_data else 0)
    err = accepted(copied, STILL)
    source_intact = (
        scene.world == source_world
        and json.dumps(sky_system.state(scene), sort_keys=True) == source_state
        and source_world.get(sky_world_keys.RECORD) == source_record
        and sky_world_keys._state(source_world) == "same"
        and source_world.animation_data is not None
        and curves(source_world.animation_data.action, source_world.animation_data.action_slot) == source_curves
        and source_world.node_tree.animation_data is not None
        and source_world.node_tree.animation_data.action == source_tree_action
        and sorted(curves(source_tree_action, source_world.node_tree.animation_data.action_slot)) == source_tree_curves
    )
    REPORT.check("full_copy_keyed_windy_allows_apply",
                 copied_world is not None and copied_world != source_world
                 and isinstance(copied_record, str) and copied_record.startswith(sky_world_keys.FORMAT)
                 and copied_drivers > 0 and not err and copied.world == copied_world and source_intact,
                 "%s drivers=%d intact=%s copied=%s source=%s" % (
                     err, copied_drivers, source_intact,
                     copied.world and copied.world.name, source_world and source_world.name))
    sky_system.clear(copied)
    bpy.data.scenes.remove(copied)
    sky_system.clear(scene)


def curves_of(world):
    data = world.animation_data
    return [c for layer in data.action.layers for strip in layer.strips
            for bag in [strip.channelbag(data.action_slot)] if bag is not None for c in bag.fcurves]


def main():
    try:
        for phase in (tree_phase, person_keys_phase, tweak_phase, unassigned_slot_phase, edited_phase,
                      shared_first_write_phase, tree_tweak_and_layers_phase, linked_copy_phase, graph_edits_phase,
                      r11_phase, r12_phase, rename_and_retarget_phase):
            REPORT.data["phase"] = phase.__name__
            phase()
        REPORT.data["phase"] = "complete"
    except Exception:
        REPORT.data["error"] = traceback.format_exc()
    success = REPORT.finish()
    print("ANGELO_SKY_WORLD_KEYS", "PASS" if success else "FAIL")
    sys.exit(0 if success else 1)


main()
