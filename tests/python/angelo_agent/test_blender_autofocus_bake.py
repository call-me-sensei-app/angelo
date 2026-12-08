# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bake Autofocus in the running app (doc/angelo/camera_look.rst, "Bake Autofocus" and "Validation").

Background, Cycles on the CPU only to read depths (no render compared here). Every expectation is computed apart from
Angelo: depths by Blender's own ``Scene.ray_cast`` through ``Camera.view_frame`` at frames set by ``frame_set`` (what
playback shows), the rack's progression by its own formula here. Bake keys the rack on the named camera only, as one
Undo step; a late failure or a key that would not play rolls everything back; each refusal names its reason and
changes nothing; unkeyed edits elsewhere survive; time-dependent geometry, animated rack time, Time Remapping and a
fractional playhead sample as playback shows them; a linked and a local camera of one name stay apart. The review
r10 cases: a fractional sample reads a baked simulation at its sub-frame; frame-change handlers that do not ship are
refused (the sampler runs none); an unbaked simulation reached only through a collection instance, a rigid body world,
and a render in progress are refused natively, also when the sampler is called directly; a baked cache keeps its state;
keys or drivers that name autofocus or the focus distance anywhere else (any array index, any spelling, the camera
object's own animation) are refused; frames outside the scene's limits are refused, never clamped.
Writes autofocus-bake.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import math  # noqa: E402
from pathlib import Path  # noqa: E402

import bpy  # noqa: E402
from mathutils import Euler  # noqa: E402

import test_blender_autofocus as autofocus  # noqa: E402  Its fixtures and runner; its own run is only under __main__.
from test_blender_autofocus import (  # noqa: E402
    add_mesh, check, close, expected_depth, fcurve, focus, scene_plane, walking_subject)


def rack_keys(targets, seconds, rack_time):
    """The rack's progression, computed here (not by Angelo): dioptres approach the target's, 95% per rack time."""
    keys, previous = [], None
    for target in targets:
        if previous is None or rack_time <= 0.0:
            previous = target
        else:
            remaining = math.exp(-3.0 * seconds / rack_time)
            previous = 1.0 / (1.0 / target + (1.0 / previous - 1.0 / target) * remaining)
        keys.append(previous)
    return keys


def bake_keys_the_rack():
    """Bake keys the rack on the named camera only, as one Undo step; a late failure rolls back; each refusal names
    its reason and changes nothing."""
    scene, camera = _walking()
    scene.frame_start, scene.frame_end, scene.frame_step = 1, 24, 1
    camera.data.dof.use_autofocus = True

    # A second camera with its own focus; the scene's camera stays the first. Bake keys only the one named.
    other = bpy.data.objects.new("Other", bpy.data.cameras.new("Other"))
    scene.collection.objects.link(other)
    other.location, other.rotation_euler = (0.6, -10, 1), Euler((math.radians(90), 0, 0))   # Sees the card too.
    other.data.dof.use_dof, other.data.dof.use_autofocus = True, True
    other.data.dof.autofocus_rack_time = 0.5
    targets = []
    for frame in range(1, 25):
        scene.frame_set(frame)
        targets.append(expected_depth(scene, other, (0, 0)))
    check("the_second_camera_sees_the_walker", None not in targets and max(targets) - min(targets) > 5.0, targets[:3])
    want = rack_keys(targets, 1.0 / 24.0, 0.5)
    # A key already on the curve, with easing parameters, outside the range; a fractional playhead.
    other.data.dof.focus_distance = 9.5
    other.data.dof.keyframe_insert("focus_distance", frame=40)
    old = fcurve(other.data, "dof.focus_distance").keyframe_points[0]
    old.interpolation, old.easing, old.back, old.type = "BACK", "EASE_OUT", 2.5, "BREAKDOWN"
    old_key = key_fields(old)
    scene.frame_set(13, subframe=0.4)
    bpy.ops.ed.undo_push(message="before bake")
    result = bpy.ops.angelo.camera_autofocus_bake("EXEC_DEFAULT", camera="Other")
    # A background run pushes no step for an operator called from Python; the window does after each operator
    # (the GUI suite proves that one with Ctrl+Z). Push it here as the window would, then Undo it.
    bpy.ops.ed.undo_push(message="Bake Autofocus")
    other = bpy.data.objects["Other"]
    camera = bpy.data.objects["Camera"]
    curve = fcurve(other.data, "dof.focus_distance")
    keyed = [curve.evaluate(frame) for frame in range(1, 25)]
    check("bake_keys_the_rack_on_the_named_camera",
          result == {"FINISHED"} and not other.data.dof.use_autofocus and camera.data.dof.use_autofocus
          and fcurve(camera.data, "dof.focus_distance") is None and scene.frame_current == 13
          and abs(scene.frame_subframe - 0.4) < 1e-6 and all(close(a, b, 1e-4) for a, b in zip(keyed, want)),
          "first keys %s want %s" % ([round(v, 4) for v in keyed[:4]], [round(v, 4) for v in want[:4]]))
    bpy.ops.ed.undo()
    other = bpy.data.objects["Other"]
    curve = fcurve(other.data, "dof.focus_distance")
    check("one_undo_puts_the_bake_back", other.data.dof.use_autofocus and len(curve.keyframe_points) == 1
          and key_fields(curve.keyframe_points[0]) == old_key and bpy.context.scene.frame_current == 13
          and abs(bpy.context.scene.frame_subframe - 0.4) < 1e-6)
    late_failure_rolls_back(other)
    failures_after_verification_roll_back(other)

    # Refusals, each with its own reason, each target compared before and after its own refusal.
    curve = fcurve(other.data, "dof.focus_distance")
    refusals = {}

    def refusal(name, camera, expected):
        before = state_of(camera)
        said = refused_bake(camera)
        refusals[name] = {"said": said, "reason": expected in said, "unchanged": state_of(camera) == before}

    shared = bpy.data.objects.new("Shared", other.data)
    bpy.context.scene.collection.objects.link(shared)
    refusal("shared", other, "shares its camera data")
    bpy.data.objects.remove(shared)
    driver = other.data.driver_add("dof.focus_distance")
    driver.driver.type, driver.driver.expression = "SCRIPTED", "4.0"
    refusal("driven", other, "A driver sets")
    other.data.driver_remove("dof.focus_distance")
    curve.lock = True
    refusal("locked", other, "is locked")
    curve.lock, curve.mute = False, True
    refusal("muted", other, "is muted")
    curve.mute = False
    # Animation Layers (r40 MUST 1): the Focus Distance keys on the bottom layer, an empty layer added on top and left
    # active: refused by name before anything is staged; the bottom curve keeps every key (looked up afresh on its own
    # layer after the refusal: an RNA reference would not survive a curve freed by a regression), and the empty layer
    # gets no strip. A muted or zero-influence layer: layers_that_do_not_play_are_refused (a stationary target).
    def bottom_keys():
        animation = other.data.animation_data
        bag = animation.action.layers[0].strips[0].channelbag(animation.action_slot)
        found = bag.fcurves.find("dof.focus_distance") if bag is not None else None
        return [key_fields(key) for key in found.keyframe_points] if found is not None else None

    action = other.data.animation_data.action
    layer = action.layers[0]
    keys_before = bottom_keys()
    top = action.layers.new("Top")
    action.layers.active = top
    refusal("layered", other, "a single animation layer that plays")
    refusals["layered"]["unchanged"] = refusals["layered"]["unchanged"] and bottom_keys() == keys_before \
        and len(action.layers["Top"].strips) == 0
    action.layers.remove(action.layers["Top"])
    loose = bpy.data.objects.new("Loose", bpy.data.cameras.new("Loose"))   # In no scene: not in the sampled graph.
    loose.data.dof.use_autofocus = True
    _give_action(loose)
    refusal("outside_graph", loose, "is not in this view layer")
    check("bake_refuses_each_case_by_name_without_changing",
          all(item["reason"] and item["unchanged"] for item in refusals.values()), refusals)
    mismatch_after_keys_rolls_back(other)
    unassigned_slot_stays_unassigned()
    unkeyed_edits_do_not_block_the_bake()
    bake_changes_nothing_outside_its_keys()
    sampled_curve_is_refused()
    linked_and_local_cameras_stay_apart()


# The key fields a rollback must give back, named here (not taken from Angelo's code): rna_fcurve.cc's Keyframe.
KEY_FIELDS = ("co", "interpolation", "easing", "back", "amplitude", "period", "type", "handle_left_type",
              "handle_right_type", "handle_left", "handle_right", "select_control_point", "select_left_handle",
              "select_right_handle")


def key_fields(key):
    return {name: (tuple(round(v, 5) for v in getattr(key, name)) if name in {"co", "handle_left", "handle_right"}
                   else getattr(key, name)) for name in KEY_FIELDS}


def state_of(camera, settle=True):
    """Everything a refused or failed bake must leave as it was, as Blender has settled it: a change just made (a
    driver added or removed, a key inserted) is evaluated first, since that evaluation writes animation back to the
    original whoever triggers it (otherwise the bake's own evaluation would seem to change it). ``settle=False`` reads
    the data as it is, for a check whose unkeyed values that evaluation would replace."""
    if settle:
        bpy.context.view_layer.update()
    data = camera.data
    animation = data.animation_data
    curve = fcurve(data, "dof.focus_distance") if animation and animation.action else None
    return {"settings": (data.dof.use_autofocus, data.dof.focus_object, round(data.dof.focus_distance, 5)),
            "action": animation.action.session_uid if animation and animation.action else None,
            "slot": animation.action_slot.identifier if animation and animation.action_slot else None,
            "last_slot": animation.last_slot_identifier if animation else None,
            "keys": [key_fields(key) for key in curve.keyframe_points] if curve else None,
            "samples": [tuple(round(v, 5) for v in point.co) for point in curve.sampled_points] if curve else None,
            "actions": sorted(action.name for action in bpy.data.actions),
            "playhead": (bpy.context.scene.frame_current, round(bpy.context.scene.frame_subframe, 4))}


def refused_bake(camera):
    """The bake's refusal message (an ERROR report raises in bpy.ops), or "" when it did not refuse."""
    try:
        result = bpy.ops.angelo.camera_autofocus_bake("EXEC_DEFAULT", camera_session_uid=camera.session_uid)
    except RuntimeError as error:
        said = str(error).strip()
        # A report's text from its start; an exception's traceback by its end, where the error is.
        return (said[-300:] if "Traceback" in said else said[:200]) or "refused"
    return "" if result == {"FINISHED"} else "cancelled"


def interface_key_and_bake(camera, **extra):
    """Key Focus Distance and Bake as the card's button runs it: one operator call recording Blender's own Undo step
    (a popup's button runs it as ``execute``). The refusal's text, or ""."""
    window = bpy.context.window_manager.windows[0]
    try:
        with bpy.context.temp_override(window=window):
            bpy.ops.angelo.camera_autofocus_key_and_bake("EXEC_DEFAULT", True, camera_session_uid=camera.session_uid,
                                                         **extra)
    except RuntimeError as error:
        return str(error)
    return ""


def _with_patch(owner, name, replacement, run):
    real = getattr(owner, name)
    setattr(owner, name, replacement(real))
    try:
        return run()
    finally:
        setattr(owner, name, real)


def late_failure_rolls_back(camera):
    """The keys refused (an injected refusal, after staging) while Bake stages them: the action, its slot, every key
    field, the settings, the actions in the file and the playhead are all as they were."""
    from angelo_agent import look_autofocus_bake as look
    before = state_of(camera)

    def refused_staging(real):
        def stage(data, times, values):
            handle, _failed, _time = real(data, times, values)
            return handle, True, times[0]
        return stage
    said = _with_patch(look, "_stage", refused_staging, lambda: refused_bake(camera))
    check("a_late_failure_rolls_back_everything", "could not be written" in said and state_of(camera) == before,
          {"said": said})


def mismatch_after_keys_rolls_back(camera):
    """Every key written, then one frame plays another distance (the 7th sampled frame's key staged wrong on purpose):
    the check of the staged curve catches it and everything comes back."""
    from angelo_agent import look_autofocus_bake as look
    before = state_of(camera)

    def one_wrong(real):
        def stage(data, times, values):   # The 7th sampled frame's key, wrong.
            return real(data, times, [value + 1.0 if index == 6 else value for index, value in enumerate(values)])
        return stage
    said = _with_patch(look, "_stage", one_wrong, lambda: refused_bake(camera))
    check("a_playback_mismatch_after_keys_rolls_back", "could not be written" in said and "frame 7" in said
          and state_of(camera) == before, {"said": said})


def failures_after_verification_roll_back(camera):
    """Review r11/r12: the camera sampled with the copy bound (natively, nothing published) following again; the
    publication's write into the camera's own action refused, or raising, part way: the action, its slot, the focus
    settings and every key are as they were, each failure reported as a refusal (never a traceback)."""
    from angelo_agent import look_autofocus_bake as look
    results = {}
    before = state_of(camera)

    def follows_again(real):
        calls = [0]

        def sample(scene, view_layer, camera, frames, *args, **kwargs):
            calls[0] += 1
            distances, following, racks, times = real(scene, view_layer, camera, frames, *args, **kwargs)
            return distances, ([True] + following[1:]) if calls[0] == 2 else following, racks, times
        return sample
    said = _with_patch(look, "_sample", follows_again, lambda: refused_bake(camera))
    results["bound_camera_follows"] = {"said": said, "ok": "sets its focus at frame" in said
                                       and state_of(camera) == before}

    def published_then(outcome):
        def wrap(real):
            def publish(data, handle):   # The publication's last step fails before it publishes anything.
                if outcome == "refused":
                    raise look.AutofocusError(look.KEY_FAILED, code="FAILED", frame=1, camera=camera.name)
                raise RuntimeError("publication broke")
            return publish
        return wrap
    said = _with_patch(look, "_publish_keys", published_then("refused"), lambda: refused_bake(camera))
    results["publication_refused"] = {"said": said, "ok": "could not be written" in said
                                      and state_of(camera) == before}
    said = _with_patch(look, "_publish_keys", published_then("raised"), lambda: refused_bake(camera))
    results["publication_raised"] = {"said": said, "ok": "could not finish (RuntimeError)" in said
                                     and "keys and focus settings are as they were" in said
                                     and camera.name in said and state_of(camera) == before}

    def declined(real):   # The real native publication refuses a handle no longer staged (changing nothing):
        def publish(data, handle):   # reported, everything put back.
            data.angelo_autofocus_discard(handle)
            return real(data, handle)
        return publish
    said = _with_patch(look, "_publish_keys", declined, lambda: refused_bake(camera))
    results["publication_declined"] = {"said": said, "ok": "could not finish (RuntimeError)" in said
                                       and state_of(camera) == before}
    failed = {name: item["said"] for name, item in results.items() if not item["ok"]}
    check("failures_after_verification_roll_back", not failed, failed or sorted(results))


def structure_of(action):
    """The action's layers, their strips, each strip's channelbags and their curves (paths), and its users."""
    if action is None:
        return None
    return {"users": action.users, "layers": [[[sorted(curve.data_path for curve in bag.fcurves)
                                                for bag in strip.channelbags] for strip in layer.strips]
                                              for layer in action.layers]}


def publication_into_a_bare_slot_leaves_nothing():
    """Review r13/r14 MUST, r24 SHOULD: a publication refused leaves the camera's own action exactly as it was: with
    its slot but no keys yet (also with a layer that had no strip), the real native publication refusing a handle no
    longer staged leaves no layer, strip, channelbag or curve, and the action's and the camera data's users as they
    were; with two keys under 0.01 frames apart inside the range (made without an update, so Blender never merged
    them), they are put back as they were, never merged by the restoration."""
    from angelo_agent import look_autofocus_bake as look
    results = {}

    def refuse_publication(real):
        def publish(data, handle):   # The last step refused before publishing: the restoration runs.
            raise look.AutofocusError(look.KEY_FAILED, code="FAILED", frame=1, camera="Published")
        return publish

    def native_refusal(real):   # The real native publication, of a handle no longer staged.
        def publish(data, handle):
            data.angelo_autofocus_discard(handle)
            return real(data, handle)
        return publish
    for name, layered in (("bare_slot", False), ("layer_without_strip", True)):
        _scene, bare = _following_camera()
        action = bpy.data.actions.new("Bare")
        slot = action.slots.new(id_type="CAMERA", name="Bare")
        if layered:
            action.layers.new("Layer")
        bare.data.animation_data_create()
        bare.data.animation_data.action, bare.data.animation_data.action_slot = action, slot
        before, shape, data_users = state_of(bare), structure_of(action), bare.data.users
        said = _with_patch(look, "_publish_keys", native_refusal, lambda: refused_bake(bare))
        results[name] = {"said": said, "ok": "could not finish" in said and state_of(bare) == before
                         and structure_of(action) == shape and bare.data.users == data_users,
                         "shape": (shape, structure_of(action))}
    _scene, close = _following_camera()
    data = close.data
    data.dof.use_autofocus = False
    data.dof.keyframe_insert("focus_distance", frame=2)
    curve = fcurve(data, "dof.focus_distance")
    curve.keyframe_points.add(1)   # No update: two keys 0.005 frames apart, as an add-on can leave them.
    curve.keyframe_points[1].co = curve.keyframe_points[1].handle_left = curve.keyframe_points[1].handle_right = \
        (2.005, 3.0)
    data.dof.use_autofocus = True
    before = [tuple(round(v, 4) for v in point.co) for point in curve.keyframe_points]
    before_fields = [key_fields(point) for point in curve.keyframe_points]
    said = _with_patch(look, "_publish_keys", refuse_publication, lambda: refused_bake(close))
    after = [tuple(round(v, 4) for v in point.co) for point in fcurve(data, "dof.focus_distance").keyframe_points]
    after_fields = [key_fields(point) for point in fcurve(data, "dof.focus_distance").keyframe_points]
    results["close_keys_restored"] = {"said": said, "ok": "could not be written" in said and after == before
                                      and after_fields == before_fields, "keys": after}
    # Keys already at the bake's times and values, marked as Breakdowns: a refusal keeps them as they were (nothing
    # can tell them from the staged keys by their coordinates).
    _scene, again = _following_camera()
    said = refused_bake(again)
    for point in fcurve(again.data, "dof.focus_distance").keyframe_points:
        point.type = "BREAKDOWN"
    again.data.dof.use_autofocus = True
    marked = [key_fields(point) for point in fcurve(again.data, "dof.focus_distance").keyframe_points]
    said_again = _with_patch(look, "_publish_keys", refuse_publication, lambda: refused_bake(again))
    kept = [key_fields(point) for point in fcurve(again.data, "dof.focus_distance").keyframe_points]
    results["identical_keys_keep_their_kind"] = {"said": said_again, "ok": said == "" and "could not be written"
                                                 in said_again and kept == marked}
    failed = {name: (item["said"], item.get("shape"), item.get("keys")) for name, item in results.items()
              if not item["ok"]}
    check("publication_refused_part_way_leaves_the_action_as_it_was", not failed, failed or sorted(results))


def image_sequence_reads_leave_the_file_as_it_was():
    """Review r13 MUST 5 / r15 MUST 1 (coordinator 2026-12-02: put back, not stated): a Displace texture reading a
    two-frame EXR sequence whose second frame is multilayer, and a still PNG not read yet under Automatically Pack
    Resources. Playback reaching that frame turns the image into a multilayer one, and playback's first read of the
    still packs it (the controls); sampling leaves the sequence's saved description as it was and packs nothing."""
    import tempfile
    scene, camera = _following_camera()
    folder = Path(tempfile.mkdtemp())
    plain = bpy.data.images.new("Plain", 4, 4, float_buffer=True)
    plain.filepath_raw, plain.file_format = str(folder / "seq_0001.exr"), "OPEN_EXR"
    plain.save()
    scene.render.resolution_x = scene.render.resolution_y = 4
    scene.cycles.samples = 1
    scene.render.image_settings.media_type = "MULTI_LAYER_IMAGE"   # Multilayer EXR (5.x: a media type).
    bpy.ops.render.render()
    bpy.data.images["Render Result"].save_render(str(folder / "seq_0002.exr"))
    sequence = bpy.data.images.load(str(folder / "seq_0001.exr"))
    sequence.source = "SEQUENCE"
    texture = bpy.data.textures.new("Sequence", "IMAGE")
    texture.image = sequence
    texture.image_user.frame_start, texture.image_user.frame_duration = 1, 2
    texture.image_user.use_auto_refresh = True
    card = bpy.data.objects["Card"]
    card.modifiers.new("Relief", "DISPLACE").texture = texture
    # A still PNG not read yet, under Automatically Pack Resources: its first read would pack it into the file.
    pixels = bpy.data.images.new("Pixels", 4, 4)
    pixels.filepath_raw, pixels.file_format = str(folder / "still.png"), "PNG"
    pixels.save()
    still = bpy.data.images.load(str(folder / "still.png"))
    grain = bpy.data.textures.new("Still", "IMAGE")
    grain.image = still
    second = card.modifiers.new("Grain", "DISPLACE")
    second.texture, second.strength = grain, 0.01
    scene.frame_set(1)
    still.buffers_free()   # Not read yet, as when a file has just opened.
    bpy.data.use_autopack = True
    packed_before = still.packed_file is not None
    def saved(image):
        return (image.type, image.is_multiview, image.is_stereo_3d, image.use_multiview, image.views_format)
    before = saved(sequence)
    scene.angelo_autofocus_sample(bpy.context.view_layer, camera, [1.0, 2.0])
    after_sampling = saved(sequence)
    packed_by_sampling = still.packed_file is not None
    scene.frame_set(2)   # The controls: playback's own reads of the multilayer frame and of the still (no cache
    # cleared by hand: sampling leaves the still as unread as it found it).
    played = sequence.type
    packed_by_playback = still.packed_file is not None
    scene.frame_set(1)
    bpy.data.use_autopack = False
    # Review r16 MUST 1: unsaved pixels in an image the graph reads are refused before anything evaluates (a read
    # shares the original's buffers, which another frame's read can evict), named; packed, the image bakes.
    painted = bpy.data.images.new("Painted", 4, 4)
    painted.pixels[0] = 0.5   # Unsaved.
    paint = bpy.data.textures.new("Painted", "IMAGE")
    paint.image = painted
    third = card.modifiers.new("Paint", "DISPLACE")
    third.texture, third.strength = paint, 0.01
    card.modifiers.remove(card.modifiers["Relief"])   # Leave the sequence out of the bakes below.
    dirty = painted.is_dirty
    refused_dirty = refused_bake(camera)
    painted.pack()
    baked_after = refused_bake(camera)
    # Packed files that do not match what loading expects: a packed two-tile UDIM switched to Single Image keeps both
    # packed files for its one tile, and a load would free them all.
    import shutil
    for tile in (1001, 1002):
        shutil.copy(folder / "still.png", folder / ("udim.%d.png" % tile))
    mismatched = bpy.data.images.load(str(folder / "udim.1001.png"), check_existing=False)
    mismatched.name = "Mismatched"
    mismatched.source = "TILED"
    mismatched.filepath = str(folder / "udim.<UDIM>.png")
    mismatched.reload()
    if len(mismatched.tiles) < 2:
        mismatched.tiles.new(tile_number=1002)
    mismatched.pack()
    mismatched.source = "FILE"
    packs_before = len(mismatched.packed_files)
    paint.image = mismatched
    camera.data.animation_data_clear()
    camera.data.dof.use_autofocus = True
    # Bake's own entries, with no refresh of the person's graph between (any evaluation of that graph, Blender's
    # own, frees such packed files when it reads the image: the refusal keeps Bake from being one that does).
    code, names = scene.angelo_autofocus_admission(bpy.context.view_layer, camera)
    direct = _sample_error(scene, camera, [1.0, 2.0])
    refused_mismatch = "%s %s | %s" % (code, names.strip(), direct)
    packed_kept = len(mismatched.packed_files) == packs_before
    paint.image = painted
    check("mismatched_packed_files_are_refused", packs_before == 2 and code == "IMAGE" and "Mismatched" in names
          and "Mismatched" in direct and packed_kept,
          {"refused": refused_mismatch, "packs": (packs_before, len(mismatched.packed_files))})
    check("unsaved_pixels_are_refused_until_saved", dirty and "Painted" in refused_dirty
          and "unsaved pixels" in refused_dirty and baked_after == "", {"dirty": dirty, "refused": refused_dirty,
                                                                      "after_pack": baked_after})
    check("image_sequence_reads_leave_the_file_as_it_was", after_sampling == before and played == "MULTILAYER"
          and not packed_before and not packed_by_sampling and packed_by_playback,
          {"before": before, "after_sampling": after_sampling, "played": played, "packed": (
              packed_before, packed_by_sampling, packed_by_playback)})


def a_writer_reading_the_cameras_action_is_checked():
    """Review r18 MUST 2 / r19 MUST 1: a Scene driver turns the camera's autofocus on once its own action's frame range
    ends after frame 3. The control proves the driver runs in the sampler's evaluation (a key at frame 6 turns
    following on); the check of the keys runs under the camera's own action holding them (its Focus Distance curve,
    or one made for the check when the action has none yet), so a bake of frames 1 to 6 (which extends that range) is
    refused, nothing changed, the action's curves as they were."""
    from bpy_extras import anim_utils
    results = {}
    for name, path in (("focus_curve", "focus_distance"), ("lens_only", "lens")):
        scene, camera = _following_camera()
        data = camera.data
        data.dof.use_autofocus, data.dof.focus_object = False, bpy.data.objects["Card"]
        for frame in (1, 3):
            data.keyframe_insert(path, frame=frame) if path == "lens" else data.dof.keyframe_insert(path, frame=frame)
        action = data.animation_data.action
        scene.camera = camera
        scene.animation_data_create()
        driver = scene.animation_data.drivers.new("camera.data.dof.use_autofocus").driver
        variable = driver.variables.new()
        variable.targets[0].id_type, variable.targets[0].id = "ACTION", action
        variable.targets[0].data_path = "curve_frame_range[1]"
        driver.type, driver.expression = "SCRIPTED", "var > 3"   # Scripted (drivers.new makes an Average one).
        data.keyframe_insert("lens", frame=6)   # The control: the range now ends at 6.
        control = scene.angelo_autofocus_sample(bpy.context.view_layer, camera, [1.0])[1][0]
        bag = anim_utils.animdata_get_channelbag_for_assigned_slot(data.animation_data)
        lens = bag.fcurves.find("lens")
        lens.keyframe_points.remove(lens.keyframe_points[len(lens.keyframe_points) - 1])
        lens.update()
        if path == "focus_distance" and len(lens.keyframe_points) == 0:
            bag.fcurves.remove(lens)
        curves = sorted(curve.data_path for curve in bag.fcurves)
        before = state_of(camera)
        said = refused_bake(camera)
        after = sorted(curve.data_path for curve in anim_utils.animdata_get_channelbag_for_assigned_slot(
            data.animation_data).fcurves)
        results[name] = {"said": said, "ok": control == 1 and "sets its focus at frame" in said
                         and state_of(camera) == before and after == curves, "control": control,
                         "curves": (curves, after)}
        scene.animation_data_clear()
    failed = {name: item for name, item in results.items() if not item["ok"]}
    check("a_writer_reading_the_cameras_action_is_checked", not failed, failed or sorted(results))


def a_refused_bake_tags_nothing():
    """Review r21 MUST 3 (coordinator 2026-12-02: the scratch action's whole lifecycle native): a bake refused after
    its keys were staged and checked (the check fails), into the camera's Focus Distance curve and into a bare slot of
    its action (no such curve yet), leaves no tag on the person's graph: the next refresh evaluates nothing (no
    depsgraph_update_post). The control: a key edited by hand on that graph is seen by the same refresh."""
    from angelo_agent import look_autofocus_bake as look
    seen = []

    def heard(_scene, depsgraph):
        seen.append(sorted({update.id.name for update in depsgraph.updates}))

    def follows_again(real):
        calls = [0]

        def sample(scene, view_layer, camera, frames, *args, **kwargs):   # The check of the keys: following again.
            calls[0] += 1
            distances, following, racks, times = real(scene, view_layer, camera, frames, *args, **kwargs)
            return distances, ([True] * len(following)) if calls[0] == 2 else following, racks, times
        return sample
    results = {}
    for name, keyed in (("into_its_focus_curve", True), ("into_a_bare_slot", False)):
        scene, camera = _following_camera()
        if keyed:
            camera.data.dof.keyframe_insert("focus_distance", frame=1)
        bpy.context.view_layer.update()   # Settled: nothing pending before the bake.
        bpy.app.handlers.depsgraph_update_post.append(heard)
        try:
            seen.clear()
            said = _with_patch(look, "_sample", follows_again, lambda: refused_bake(camera))
            bpy.context.view_layer.update()
            after_refusal = list(seen)
            seen.clear()
            camera.data.lens = camera.data.lens + 1.0   # The control: an edit the refresh does see.
            bpy.context.view_layer.update()
            control = list(seen)
        finally:
            bpy.app.handlers.depsgraph_update_post.remove(heard)
        results[name] = {"said": said, "after_refusal": after_refusal, "control": control,
                         "ok": "sets its focus at frame" in said and not after_refusal and bool(control)}
    failed = {name: item for name, item in results.items() if not item["ok"]}
    check("a_refused_bake_tags_nothing", not failed, failed or sorted(results))


def staged_keys_stay_private():
    """Review r22 MUST 3-6, r23 MUST 1-4: staged keys are a number, never data: no action enters the file and no other
    data-block gains a user while they are staged (an ID the camera's action references keeps its users). Another
    camera can neither use nor discard the handle. A camera changed since staging retires it, refused from then on
    without a crash: another action assigned, a key outside the staged range edited, its slot shared with another
    camera, or its slot deleted. A discarded handle is refused by the sampler and the staged evaluation; an evaluated
    copy of the camera data and a curve baked to samples are refused before anything is staged."""
    results = {}
    scene, camera = _following_camera()
    data = camera.data
    data.dof.keyframe_insert("focus_distance", frame=1)
    action = data.animation_data.action
    held = bpy.data.objects["Card"]
    action["held"] = held   # An ID the action references: a copy of the action would count a user of it.
    users = held.users
    actions = sorted(a.name for a in bpy.data.actions)
    keys = [key_fields(point) for point in fcurve(data, "dof.focus_distance").keyframe_points]
    handle, failed, _time = data.angelo_autofocus_stage([1.0, 2.0], [3.0, 4.0])
    results["a_number_not_data"] = {"ok": isinstance(handle, int) and handle > 0 and not failed
                                    and sorted(a.name for a in bpy.data.actions) == actions and held.users == users,
                                    "users": (users, held.users)}
    results["it_plays_its_keys"] = {"ok": [round(v, 4) for v in data.angelo_autofocus_evaluate(handle, [1.0, 2.0])]
                                    == [3.0, 4.0]}
    other = bpy.data.objects.new("Other Camera", bpy.data.cameras.new("Other Camera"))   # Beside it (a new scene
    scene.collection.objects.link(other)   # would clear this one's camera).

    def refused(call):
        try:
            call()
        except RuntimeError as error:
            return str(error)
        return ""
    said = refused(lambda: scene.angelo_autofocus_sample(bpy.context.view_layer, other, [1.0], staged=handle))
    results["another_cameras_handle"] = {"said": said, "ok": "No keys of this camera" in said
                                         and not other.data.angelo_autofocus_discard(handle)}

    def retired(change, undo):
        """A fresh handle, the camera changed, the sampler and publication refusing it (no crash), the change put
        back, the handle still refused (retired)."""
        staged, _failed, _time = data.angelo_autofocus_stage([1.0, 2.0], [3.0, 4.0])
        change()
        said = refused(lambda: scene.angelo_autofocus_sample(bpy.context.view_layer, camera, [1.0], staged=staged))
        published = data.angelo_autofocus_publish(staged)
        undo()
        again = refused(lambda: scene.angelo_autofocus_sample(bpy.context.view_layer, camera, [1.0], staged=staged))
        return {"said": said, "ok": "camera changed" in said and not published and "camera changed" in again}
    lens_action = bpy.data.actions.new("Lens")
    lens_slot = lens_action.slots.new(id_type="CAMERA", name="Lens")
    slot = data.animation_data.action_slot

    def assign(new_action, new_slot):
        data.animation_data.action, data.animation_data.action_slot = new_action, new_slot
    results["its_action_changed"] = retired(lambda: assign(lens_action, lens_slot), lambda: assign(action, slot))
    data.dof.keyframe_insert("focus_distance", frame=100)   # A key outside the staged range: edited after staging.
    far = fcurve(data, "dof.focus_distance").keyframe_points[-1]
    keys = [key_fields(point) for point in fcurve(data, "dof.focus_distance").keyframe_points]

    def move(by):
        far.co.y += by
    results["a_key_edited_outside_the_range"] = retired(lambda: move(1.0), lambda: move(-1.0))
    other.data.animation_data_create()

    def share(on):
        other.data.animation_data.action = action if on else None
        if on:
            other.data.animation_data.action_slot = slot
    results["its_slot_shared"] = retired(lambda: share(True), lambda: share(False))
    discarded = data.angelo_autofocus_discard(handle)
    again = data.angelo_autofocus_discard(handle)
    said = refused(lambda: scene.angelo_autofocus_sample(bpy.context.view_layer, camera, [1.0], staged=handle))
    said_evaluate = refused(lambda: data.angelo_autofocus_evaluate(handle, [1.0]))
    results["discarded_once"] = {"said": (said, said_evaluate), "ok": discarded and not again
                                 and "No keys of this camera" in said and "No keys of this camera" in said_evaluate
                                 and held.users == users}
    results["keys_kept"] = {"ok": [key_fields(point) for point in fcurve(data, "dof.focus_distance").keyframe_points]
                            == keys}
    evaluated = camera.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
    said = refused(lambda: evaluated.angelo_autofocus_stage([1.0, 2.0], [3.0, 4.0]))
    results["an_evaluated_copy"] = {"said": said, "ok": "Only the file's own" in said}
    staged, _failed, _time = data.angelo_autofocus_stage([1.0, 2.0], [3.0, 4.0])
    action.slots.remove(slot)   # Its slot deleted while staged: refused, no crash.
    said = refused(lambda: scene.angelo_autofocus_sample(bpy.context.view_layer, camera, [1.0], staged=staged))
    results["its_slot_deleted"] = {"said": said, "ok": "camera changed" in said
                                   and not data.angelo_autofocus_publish(staged)}
    data.animation_data.action = None
    data.dof.keyframe_insert("focus_distance", frame=1)
    fcurve(data, "dof.focus_distance").convert_to_samples(1, 2)
    said = refused(lambda: data.angelo_autofocus_stage([1.0, 2.0], [3.0, 4.0]))
    results["sampled_curve"] = {"said": said, "ok": "baked to samples" in said}
    del action["held"]
    failed = {name: item for name, item in results.items() if not item["ok"]}
    check("staged_keys_stay_private", not failed, failed or sorted(results))


def first_bakes_need_a_key():
    """Coordinator ruling 2026-12-03 (review r28: whether a driver observes a new action entering the file cannot be
    bounded statically): camera data without an action is refused, nothing changed, the message naming the camera and
    Key Focus Distance and Bake. That operator keys Focus Distance at the current frame and bakes, as one Undo step
    (coordinator ruling B, 2026-12-03: one click is one action): one Undo takes both back, Redo brings both. From a
    script it keys and bakes inside the script's one step. A refusal of the bake after the key keeps the key in the
    step and says so; one Undo removes it. A refusal it can tell before
    keying keys nothing; a refusal of the bake after the key keeps the key and says so."""
    results = {}
    scene, camera = _following_camera()
    camera.data.animation_data_clear()   # No action at all.
    before = state_of(camera)
    said = refused_bake(camera)
    results["refused_unchanged"] = {"said": said, "ok": "has no action yet" in said and camera.name in said
                                    and "Key Focus Distance and Bake" in said and state_of(camera) == before}
    scene.frame_set(3)
    bpy.ops.ed.undo_push(message="before Key Focus Distance and Bake")
    said = interface_key_and_bake(camera)

    def times():
        curve = fcurve(bpy.data.objects["Camera"].data, "dof.focus_distance")
        return [point.co.x for point in curve.keyframe_points] if curve else None
    baked = times()
    steps = [step.name for step in bpy.context.window_manager.undo_stack.steps][-2:]
    results["keys_and_bakes"] = {"said": said, "steps": steps, "times": baked,
                                 "ok": not said and baked == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
                                 and steps == ["before Key Focus Distance and Bake", "Key Focus Distance and Bake"]
                                 and not bpy.data.objects["Camera"].data.dof.use_autofocus}
    def stack():
        undo = bpy.context.window_manager.undo_stack
        return {"steps": [step.name for step in undo.steps][-3:], "active": undo.active.name if undo.active else None,
                "can_undo": bpy.ops.ed.undo.poll()}
    bpy.ops.ed.undo()   # The key and the bake, one step.
    animation = bpy.data.objects["Camera"].data.animation_data
    results["one_undo_takes_both"] = {"stack": stack(), "times": times(),
                                      "ok": times() is None and (animation is None or animation.action is None)
                                      and bpy.data.objects["Camera"].data.dof.use_autofocus}
    redone = bpy.ops.ed.redo.poll() and bpy.ops.ed.redo() == {"FINISHED"}
    results["redo_brings_both"] = {"times": times(), "ok": redone and times() == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
                                   and not bpy.data.objects["Camera"].data.dof.use_autofocus}
    # From a script (the agent's route): one call inside the script's one step.
    scene, camera = _following_camera()
    camera.data.animation_data_clear()
    scene.frame_set(3)
    bpy.ops.ed.undo_push(message="before a scripted Key Focus Distance and Bake")
    result = bpy.ops.angelo.camera_autofocus_key_and_bake("EXEC_DEFAULT", camera_session_uid=camera.session_uid)
    scripted = times()
    bpy.ops.ed.undo_push(message="Apply Approved Angelo Change")   # The script's own step, as the approved runner's.
    bpy.ops.ed.undo()
    animation = bpy.data.objects["Camera"].data.animation_data
    results["a_script_keys_and_bakes_in_its_one_step"] = {
        "times": scripted, "ok": result == {"FINISHED"} and scripted == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
        and times() is None and (animation is None or animation.action is None)}
    # Refused before keying (nothing to bake): no key.
    scene, camera = _following_camera()
    camera.data.animation_data_clear()
    camera.data.dof.use_autofocus = False
    try:
        bpy.ops.angelo.camera_autofocus_key_and_bake("EXEC_DEFAULT", camera_session_uid=camera.session_uid)
        said = ""
    except RuntimeError as error:
        said = str(error)
    results["refused_before_the_key"] = {"said": said, "ok": "Nothing to bake" in said
                                         and camera.data.animation_data is None}
    # Review r29 MUST 3: every refusal Bake tells before sampling is told before the key, which keys nothing.
    for name, setup, words in (("a_frame_change_handler", "handler", "frame-change handlers"),
                               ("a_reversed_range", "range", "comes before its first")):
        scene, camera = _following_camera()
        camera.data.animation_data_clear()
        scene.frame_set(2)

        def handler(_scene, *_args):
            pass
        if setup == "handler":
            bpy.app.handlers.frame_change_post.append(handler)
        extra = {"use_scene_range": False, "frame_start": 20, "frame_end": 10} if setup == "range" else {}
        try:
            try:
                bpy.ops.angelo.camera_autofocus_key_and_bake("EXEC_DEFAULT", camera_session_uid=camera.session_uid,
                                                             **extra)
                said = ""
            except RuntimeError as error:
                said = str(error)
        finally:
            if handler in bpy.app.handlers.frame_change_post:
                bpy.app.handlers.frame_change_post.remove(handler)
        results["refused_before_the_key_" + name] = {"said": said, "ok": words in said and "stays at" not in said
                                                     and camera.data.animation_data is None}
    # The bake refused after the key (a key just past the range's last frame, within Blender's merge distance): the
    # key stays, at the playhead's own time and the message gives that playhead.
    scene, camera = _following_camera()
    camera.data.animation_data_clear()
    scene.frame_set(6, subframe=0.0004)   # Reported as 6.0004, never rounded onto the range's last frame.
    try:
        bpy.ops.angelo.camera_autofocus_key_and_bake("EXEC_DEFAULT", camera_session_uid=camera.session_uid)
        said = ""
    except RuntimeError as error:
        said = str(error)
    kept = times()
    follows = camera.data.dof.use_autofocus   # Read now: an Undo below replaces the objects.
    scene.frame_set(1)
    scene, camera = _following_camera()
    camera.data.animation_data_clear()
    scene.frame_set(6, subframe=0.0004)
    bpy.ops.ed.undo_push(message="before a refused Key Focus Distance and Bake")
    said_interface = interface_key_and_bake(camera)
    kept_interface = times()
    bpy.ops.ed.undo()
    after_undo = times()
    scene = bpy.context.scene
    scene.frame_set(1)
    results["the_interface_refusal_keeps_the_key"] = {
        "said": said_interface, "times": kept_interface, "after_undo": after_undo,
        "ok": "stays at frame 6.0004" in said_interface and kept_interface is not None and len(kept_interface) == 1
        and after_undo is None}
    results["refusal_keeps_the_key"] = {"said": said, "times": kept,
                                        "ok": "stays at frame 6.0004" in said and "within 0.01" in said
                                        and kept is not None and len(kept) == 1 and abs(kept[0] - 6.0004) < 1e-5
                                        and follows}
    failed = {name: item for name, item in results.items() if not item["ok"]}
    check("first_bakes_need_a_key", not failed, failed or sorted(results))


def key_and_bake_keys_where_playback_reads():
    """Review r29 MUST 1-5 on Key Focus Distance and Bake: the key goes at the playhead's animation time (Time
    Remapping; the sub-frame case is ``first_bakes_need_a_key``'s), where the bake's own key for that frame replaces
    it; a key Blender does not write is refused (``first_keys_are_owned_and_undoable``); camera data that has an
    action is Bake's alone; Bake's card or its refusal, from the interface, only for a first bake whose request is
    otherwise sound; a depsgraph handler that reacts to the key acts before the bake samples (the key is evaluated
    first, as the person's own key is); and that handler's change goes back with the key at one Undo after a refused
    bake."""

    def times():
        curve = fcurve(bpy.data.objects["Camera"].data, "dof.focus_distance")
        return [round(point.co.x, 4) for point in curve.keyframe_points] if curve else None

    def run(operator, mode="EXEC_DEFAULT", **extra):
        try:
            result = operator(mode, camera_session_uid=bpy.data.objects["Camera"].session_uid, **extra)
            return "" if result == {"FINISHED"} else "cancelled"
        except RuntimeError as error:
            return str(error)
    results = {}
    scene, camera = _following_camera()
    camera.data.animation_data_clear()
    scene.render.frame_map_old, scene.render.frame_map_new = 100, 200   # Animation time is half the scene frame.
    scene.frame_set(5)
    bpy.ops.ed.undo_push(message="before a remapped Key Focus Distance and Bake")
    said = interface_key_and_bake(camera)
    baked = times()
    bpy.ops.ed.undo()
    kept = times()
    results["remapped_key_at_the_playheads_time"] = {"said": said, "baked": baked, "kept": kept,
                                                     "ok": not said and baked == [0.5, 1.0, 1.5, 2.0, 2.5, 3.0]
                                                     and kept is None}
    # A handler reacting to the key (moving the focused card when the camera gains an action) acts before the bake
    # samples, as before a Bake pressed after the person's own key (review r32 MUST 4): the keys hold the moved depth.
    scene, camera = _following_camera()
    camera.data.animation_data_clear()
    card = bpy.data.objects["Card"]
    start_y = card.location.y

    def mover(_scene, _depsgraph):
        animation = bpy.data.objects["Camera"].data.animation_data
        if animation is not None and animation.action is not None and card.location.y == start_y:
            card.location.y = start_y + 5.0
    bpy.app.handlers.depsgraph_update_post.append(mover)
    try:
        said = run(bpy.ops.angelo.camera_autofocus_key_and_bake)
    finally:
        bpy.app.handlers.depsgraph_update_post.remove(mover)
    curve = fcurve(bpy.data.objects["Camera"].data, "dof.focus_distance")
    distances = [point.co.y for point in curve.keyframe_points] if curve else []
    moved = card.location.y != start_y
    card.location.y = start_y
    results["a_reacting_handler_acts_before_the_bake"] = {
        "said": said, "moved": moved, "distances": [round(d, 3) for d in distances],
        "ok": not said and moved and len(distances) == 6 and min(distances) > 9.0}
    # Camera data with an action: Bake's, not the shortcut's.
    scene, camera = _following_camera()
    before = state_of(camera)
    said = run(bpy.ops.angelo.camera_autofocus_key_and_bake)
    results["an_action_is_bakes"] = {"said": said, "ok": "already has an action" in said
                                     and state_of(camera) == before}
    # Bake from the interface: its own refusal when the request is unsound, not the first bake's card.
    for name, follow, extra, words in (("nothing_to_bake", False, {}, "Nothing to bake"),
                                       ("a_reversed_range", True, {"use_scene_range": False, "frame_start": 20,
                                                                   "frame_end": 10}, "comes before its first")):
        scene, camera = _following_camera()
        camera.data.animation_data_clear()
        camera.data.dof.use_autofocus = follow
        said = run(bpy.ops.angelo.camera_autofocus_bake, "INVOKE_DEFAULT", **extra)
        results["the_card_only_for_a_first_bake_" + name] = {"said": said, "ok": words in said
                                                             and camera.data.animation_data is None}
    # A handler reacting to the key, then a refused bake: one Undo takes the key and the handler's change back.
    scene, camera = _following_camera()
    camera.data.animation_data_clear()
    scene.frame_set(6, subframe=0.005)   # The bake then refuses after the key (a key just past the range).
    bpy.context.view_layer.update()
    bpy.ops.ed.undo_push(message="before an observed Key Focus Distance and Bake")

    def observer(scene, _depsgraph):
        animation = bpy.data.objects["Camera"].data.animation_data
        if animation is not None and animation.action is not None and "observed_key" not in scene:
            scene["observed_key"] = 1
    bpy.app.handlers.depsgraph_update_post.append(observer)
    try:
        said = interface_key_and_bake(camera)
        observed = "observed_key" in bpy.context.scene
        bpy.ops.ed.undo()
    finally:
        bpy.app.handlers.depsgraph_update_post.remove(observer)
    scene = bpy.context.scene
    animation = bpy.data.objects["Camera"].data.animation_data
    results["a_reacting_handler_goes_back_with_the_key"] = {
        "said": said, "observed": observed, "ok": "stays at frame 6.005" in said and observed
        and "observed_key" not in scene and (animation is None or animation.action is None)}
    scene.frame_set(1)
    # Review r33 MUST 1: a handler that swaps the camera's action as the first key appears, or retires the camera,
    # leaves nothing baked anywhere (never into the swapped-in action) and the report says so, without a traceback.
    from bpy_extras import anim_utils
    from angelo_agent import look_autofocus_first_key as first_key
    entered = []   # Calls into bake() (r36: a failed check returns before it; nothing samples or publishes).

    def recording(real):
        def call(*args, **kwargs):
            entered.append(True)
            return real(*args, **kwargs)
        return call

    def other_keys():   # Looked up afresh: an RNA reference does not survive the scene's refreshes.
        action = bpy.data.actions.get("Swapped In")
        bag = anim_utils.action_get_channelbag_for_slot(action, action.slots[0]) if action else None
        curve = bag.fcurves.find("dof.focus_distance") if bag else None
        return [tuple(round(v, 3) for v in point.co) for point in curve.keyframe_points] if curve else None
    # Review r34: one that deletes the key's slot and assigns a new one (the key is gone: no "stays"), and one that
    # switches the window to another view layer (the key stays; nothing baked against either layer).
    for name, change, stays in (("swaps_the_action", "swap", False), ("retires_the_camera", "retire", False),
                                ("replaces_the_slot", "slot", False), ("switches_the_view_layer", "layer", True)):
        scene, camera = _following_camera()
        camera.data.animation_data_clear()
        window = bpy.context.window_manager.windows[0]
        layer = window.view_layer
        other_layer = scene.view_layers.new("Other Layer") if change == "layer" else None
        if bpy.data.actions.get("Swapped In") is None:
            other = bpy.data.actions.new("Swapped In")
            other_slot = other.slots.new(id_type="CAMERA", name="Swapped")
            curve = anim_utils.action_ensure_channelbag_for_slot(other, other_slot).fcurves.new("dof.focus_distance")
            curve.keyframe_points.insert(1.0, 99.0)
            other.use_fake_user = True   # Kept for the check whoever unassigns it.
        data = camera.data
        done = []

        def reacting(_scene, _depsgraph):
            animation = data.animation_data
            swapped = bpy.data.actions.get("Swapped In")
            if done or animation is None or animation.action is None or animation.action == swapped:
                return
            done.append(True)
            if change == "swap":
                animation.action = swapped
                animation.action_slot = swapped.slots[0]
            elif change == "slot":
                action = animation.action
                action.slots.remove(animation.action_slot)
                animation.action_slot = action.slots.new(id_type="CAMERA", name="Replacement")
            elif change == "layer":
                window.view_layer = other_layer
            else:
                bpy.data.objects.remove(bpy.data.objects["Camera"])
        bpy.app.handlers.depsgraph_update_post.append(reacting)
        entered.clear()
        try:
            said = _with_patch(first_key, "bake", recording,
                               lambda: interface_key_and_bake(camera) if change == "retire"
                               else run(bpy.ops.angelo.camera_autofocus_key_and_bake))
        finally:
            bpy.app.handlers.depsgraph_update_post.remove(reacting)
            window.view_layer = layer
        kept = other_keys()
        curve = fcurve(data, "dof.focus_distance") if change == "layer" else None
        results["a_handler_that_" + name] = {
            "said": said, "other_keys": kept, "entered_bake": bool(entered),
            "ok": bool(done) and not entered and "nothing was baked" in said and "Traceback" not in said
            and kept == [(1.0, 99.0)]
            and ("stays at frame" in said) == stays
            and (change != "layer" or (curve is not None and len(curve.keyframe_points) == 1))}
    # Review r35 MUST 2: a handler that nudges the key as it appears (6.0004 to 6.00045): the bake still refuses the key
    # at the range's edge, and the message never says a key stays that is not the one Blender stored.
    scene, camera = _following_camera()
    camera.data.animation_data_clear()
    scene.frame_set(6, subframe=0.0004)
    data, nudged = camera.data, []

    def nudging(_scene, _depsgraph):
        curve = fcurve(data, "dof.focus_distance") if data.animation_data and data.animation_data.action else None
        if nudged or curve is None or len(curve.keyframe_points) != 1:
            return
        nudged.append(True)
        point = curve.keyframe_points[0]
        for vector in (point.co, point.handle_left, point.handle_right):
            vector.x += 0.00005
    bpy.app.handlers.depsgraph_update_post.append(nudging)
    try:
        said = run(bpy.ops.angelo.camera_autofocus_key_and_bake)
    finally:
        bpy.app.handlers.depsgraph_update_post.remove(nudging)
    scene.frame_set(1)
    results["a_nudged_key_is_never_said_to_stay"] = {"said": said, "ok": bool(nudged) and "within 0.01" in said
                                                     and "stays at frame" not in said}
    # Review r41 MUST 2 / r42-r43 MUST 1: a handler adds a layer as the first key appears (Bake then refuses the
    # layered action) and changes the key: not at all; deletes it; deletes it and keys 77 at the same time on the new
    # layer; deletes it and keys it again identically on its own curve; moves it, the same time and value, to a curve
    # on the new layer (r44: only the observable rule says this stays, a curve-identity rule would not); or gives it a
    # value 0.001 away (a fuzzy comparison would say it stays). "The key stays" is
    # said exactly when a Focus Distance key with the stored time and the value keyed is in the key's action and slot,
    # on any layer (doc/angelo/camera_look.rst, "The first bake"). The handler is detached and the layers and keys read
    # before Undo (a scripted Undo refreshes the scene, which would call it with a stale reference); after one Undo
    # the camera, looked up afresh, has no action.
    for name, change, stays in (("adds_a_layer", "add", True), ("adds_a_layer_and_deletes_the_key", "delete", False),
                                ("replaces_the_key_on_another_layer", "replace", False),
                                ("keys_it_again_identically", "rekey", True),
                                ("moves_the_key_to_another_layer", "move", True),
                                ("gives_the_key_another_value", "value", False)):
        scene, camera = _following_camera()
        camera.data.animation_data_clear()
        scene.frame_set(6)
        bpy.context.view_layer.update()
        bpy.ops.ed.undo_push(message="before a layered Key Focus Distance and Bake")
        data, layered = camera.data, []

        def layering(_scene, _depsgraph):
            if layered:
                return
            animation = data.animation_data
            action = animation.action if animation is not None else None
            if action is None or len(action.layers) != 1:
                return
            slot = animation.action_slot
            bottom = action.layers[0]
            found = bottom.strips[0].channelbag(slot).fcurves.find("dof.focus_distance")
            time, value = tuple(found.keyframe_points[0].co)
            layered.append((time, value))
            added = action.layers.new("Added")
            if change in {"delete", "replace", "rekey", "move"}:
                found.keyframe_points.remove(found.keyframe_points[0])
            if change == "rekey":
                found.keyframe_points.insert(time, value)
            if change == "value":
                found.keyframe_points[0].co.y = value + 0.001
            if change in {"replace", "move"}:
                strip = added.strips.new(type='KEYFRAME')
                other_curve = strip.channelbag(slot, ensure=True).fcurves.new("dof.focus_distance")
                other_curve.keyframe_points.insert(time, 77.0 if change == "replace" else value)
                action.layers.active = bottom
            else:
                action.layers.active = added
        bpy.app.handlers.depsgraph_update_post.append(layering)
        try:
            said = interface_key_and_bake(camera)
        finally:
            bpy.app.handlers.depsgraph_update_post.remove(layering)
        # What the handler left, read before Undo: the layers and every Focus Distance key on each.
        action = bpy.data.objects["Camera"].data.animation_data.action
        slot = bpy.data.objects["Camera"].data.animation_data.action_slot
        left = {layer.name: [tuple(key.co) for strip in layer.strips
                             for curve in (strip.channelbag(slot).fcurves if strip.channelbag(slot) else ())
                             if curve.data_path == "dof.focus_distance" for key in curve.keyframe_points]
                for layer in action.layers}
        time, value = layered[0] if layered else (None, None)
        import struct
        as_stored = (lambda v: struct.unpack("f", struct.pack("f", v))[0])   # A key's fields are floats.
        bottom_expected = {"add": [(time, value)], "delete": [], "replace": [], "rekey": [(time, value)], "move": [],
                           "value": [(time, as_stored(value + 0.001))] if value is not None else None}[change]
        added_expected = {"replace": [(time, 77.0)], "move": [(time, value)]}.get(change, [])
        bottom_keys = next(iter(left.values()), None)
        before_undo = len(left) == 2 and "Added" in left and bottom_keys == bottom_expected \
            and left["Added"] == added_expected
        bpy.ops.ed.undo()
        animation = bpy.data.objects["Camera"].data.animation_data
        results["a_handler_that_" + name] = {
            "said": said, "left": left, "ok": bool(layered) and before_undo
            and "a single animation layer that plays" in said
            and ("stays at frame 6" in said) == stays and "Traceback" not in said
            and (animation is None or animation.action is None)}
        bpy.context.scene.frame_set(1)
    # Review r36: a remapped, sub-frame playhead past the range (animation time 3.0002 against the range's 3.0): the
    # bake refuses at the edge and the key stays, at the stored remapped time.
    scene, camera = _following_camera()
    camera.data.animation_data_clear()
    scene.render.frame_map_old, scene.render.frame_map_new = 100, 200
    scene.frame_set(6, subframe=0.0004)
    # Read before the call: the animation time the key must hold (float, as Blender stores a key's time) and the
    # playhead the report must give whole, to six places and followed by its delimiter (never a prefix of another).
    wanted = scene.frame_current_final
    playhead = ("%.6f" % (scene.frame_current + scene.frame_subframe)).rstrip("0")
    said = run(bpy.ops.angelo.camera_autofocus_key_and_bake)
    curve = fcurve(bpy.data.objects["Camera"].data, "dof.focus_distance")
    stored = [point.co.x for point in curve.keyframe_points] if curve else None
    scene.frame_set(1)
    scene.render.frame_map_old = scene.render.frame_map_new = 100
    import struct
    as_stored = struct.unpack("f", struct.pack("f", wanted))[0]   # A key's time is a float.
    results["a_remapped_late_refusal_keeps_its_key"] = {"said": said, "stored": stored, "wanted": wanted,
                                                        "ok": "within 0.01" in said
                                                        and "stays at frame %s:" % playhead in said
                                                        and abs(wanted - 3.0002) < 1e-6 and stored == [as_stored]}
    # Review r35 / ruling A: the bound view layer is known by its lifetime marker, never its address: a handler that
    # only renames it leaves it the same layer, and the bake goes on.
    scene, camera = _following_camera()
    camera.data.animation_data_clear()
    renamed = []

    def renaming(_scene, _depsgraph):
        animation = camera.data.animation_data
        if renamed or animation is None or animation.action is None:
            return
        renamed.append(True)
        bpy.context.window_manager.windows[0].view_layer.name = "Renamed Layer"
    bpy.app.handlers.depsgraph_update_post.append(renaming)
    try:
        said = run(bpy.ops.angelo.camera_autofocus_key_and_bake)
    finally:
        bpy.app.handlers.depsgraph_update_post.remove(renaming)
    curve = fcurve(bpy.data.objects["Camera"].data, "dof.focus_distance")
    results["a_renamed_view_layer_still_bakes"] = {"said": said, "ok": bool(renamed) and not said and curve is not None
                                                   and len(curve.keyframe_points) == 6}
    failed = {name: item for name, item in results.items() if not item["ok"]}
    check("key_and_bake_keys_where_playback_reads", not failed, failed or sorted(results))


def first_keys_are_owned_and_undoable():
    """Review r30 MUST 1 and 3 on Key Focus Distance and Bake. The first key goes into an action and camera slot made
    for that camera data alone: camera B whose object's action holds camera A's data slot, and whose data last used
    that slot, keys into its own (Blender's keying would adopt the object's action and that slot, replacing A's key)
    and A's keys and the shared action are untouched. A key Blender does not write (it raises, says False, or says True
    with no key), with empty animation data or with remembered state, leaves the camera data as it was: no new action,
    the remembered slot back. At the smallest Undo Steps the step is Blender's own operator step (review r31: never
    pushed from Python), and one Undo takes the key and the bake back."""
    from angelo_agent import look_autofocus_first_key as first_key
    from bpy_extras import anim_utils

    def run(camera, **extra):
        try:
            result = bpy.ops.angelo.camera_autofocus_key_and_bake("EXEC_DEFAULT", camera_session_uid=camera.session_uid,
                                                                  **extra)
            return "" if result == {"FINISHED"} else "cancelled"
        except RuntimeError as error:
            return str(error)

    def keys_of(curve):
        return [tuple(round(value, 4) for value in point.co) for point in curve.keyframe_points]
    results = {}
    scene, camera_a = _following_camera()   # A: its data's own action, a key at frame 3.
    shared = camera_a.data.animation_data.action
    slot_a = camera_a.data.animation_data.action_slot
    camera_a.data.dof.keyframe_insert("focus_distance", frame=3)
    curve_a = anim_utils.action_get_channelbag_for_slot(shared, slot_a).fcurves.find("dof.focus_distance")
    a_before = keys_of(curve_a)
    camera_b = bpy.data.objects.new("Camera B", bpy.data.cameras.new("Camera B"))
    scene.collection.objects.link(camera_b)
    camera_b.matrix_world = camera_a.matrix_world
    camera_b.data.dof.use_dof, camera_b.data.dof.use_autofocus = True, True
    camera_b.data.dof.focus_distance = 42.0
    object_slot = shared.slots.new(id_type="OBJECT", name="Camera B")
    camera_b.animation_data_create().action = shared   # B's object animates through the same action.
    camera_b.animation_data.action_slot = object_slot
    camera_b.keyframe_insert("location", frame=1)
    remembered = camera_b.data.animation_data_create()
    remembered.action = shared   # B's data last used A's slot.
    remembered.action_slot = slot_a
    remembered.action = None
    bpy.context.view_layer.update()
    slots = [slot.identifier for slot in shared.slots]
    scene.frame_set(3)
    said = run(camera_b)
    data_b = camera_b.data.animation_data
    baked_b = fcurve(camera_b.data, "dof.focus_distance")
    results["an_inherited_shared_slot_is_never_keyed"] = {
        "said": said, "a": (a_before, keys_of(curve_a)),
        "ok": not said and keys_of(curve_a) == a_before and [slot.identifier for slot in shared.slots] == slots
        and data_b is not None and data_b.action is not None and data_b.action != shared
        and [user.name for user in data_b.action_slot.users()] == ["Camera B"]
        and data_b.action_slot.identifier == slot_a.identifier   # Named after the slot it remembered, as Blender.
        and baked_b is not None and len(baked_b.keyframe_points) == 6}
    # A key Blender does not write, three ways, from empty animation data and from remembered state.

    def making(outcome):
        def patch(real):
            def insert(data, time):
                real(data, time)
                fcurve(data, "dof.focus_distance").keyframe_points.clear()
                if outcome == "raises":
                    raise RuntimeError("keying refused")
                return outcome == "true_without_a_key"
            return insert
        return patch
    for state in ("empty", "remembered"):
        for outcome in ("raises", "false", "true_without_a_key"):
            scene, camera = _following_camera()
            camera.data.animation_data_clear()
            if state == "remembered":
                camera.data.animation_data_create().last_slot_identifier = "CAElsewhere"
            scene.frame_set(3)
            actions = {action.session_uid for action in bpy.data.actions}
            said = _with_patch(first_key, "_insert_key", making(outcome), lambda: run(camera))
            animation = camera.data.animation_data
            kept = (animation is None if state == "empty" else
                    animation is not None and animation.action is None
                    and animation.last_slot_identifier == "CAElsewhere")
            results["a_refused_key_%s_%s" % (state, outcome)] = {
                "said": said, "ok": "could not be written at frame 3" in said and kept
                and {action.session_uid for action in bpy.data.actions} == actions}
    edit = bpy.context.preferences.edit
    # At the smallest Undo Steps: Blender's own step, named by the operator (never cut, never a translated label).
    old = edit.undo_steps
    edit.undo_steps = 1
    try:
        scene, camera = _following_camera()
        camera.data.animation_data_clear()
        scene.frame_set(3)
        bpy.ops.ed.undo_push(message="known baseline")
        said = interface_key_and_bake(camera)
        steps = [step.name for step in bpy.context.window_manager.undo_stack.steps][-1:]
        bpy.ops.ed.undo()
        undo = bpy.context.window_manager.undo_stack
        back_at = undo.active.name if undo.active else None
        curve = fcurve(bpy.data.objects["Camera"].data, "dof.focus_distance")
        after = [round(point.co.x, 4) for point in curve.keyframe_points] if curve else None
    finally:
        edit.undo_steps = old
    results["the_step_is_blenders_own"] = {"said": said, "steps": steps, "after_one_undo": after, "back_at": back_at,
                                           "ok": not said and steps == ["Key Focus Distance and Bake"]
                                           and after is None and back_at == "known baseline"}
    # Review r33 MUST 2: the card's click needs an Undo that can record its one step, before anything is keyed; a
    # script's call does not (its own runner keeps or restores the file).
    for name, setting, value in (("undo_steps_zero", "undo_steps", 0), ("global_undo_off", "use_global_undo", False)):
        old = getattr(edit, setting)
        setattr(edit, setting, value)
        try:
            scene, camera = _following_camera()
            camera.data.animation_data_clear()
            said = interface_key_and_bake(camera, from_card=True)
            card_keyed = camera.data.animation_data is not None
            scripted = interface_key_and_bake(camera)
        finally:
            setattr(edit, setting, old)
        curve = fcurve(bpy.data.objects["Camera"].data, "dof.focus_distance")
        results["the_card_refuses_without_undo_" + name] = {
            "said": said, "scripted": scripted,
            "ok": "nothing was keyed" in said and not card_keyed and not scripted and curve is not None
            and len(curve.keyframe_points) == 6}
    failed = {name: item for name, item in results.items() if not item["ok"]}
    check("first_keys_are_owned_and_undoable", not failed, failed or sorted(results))


def destinations_that_change_or_hide_a_user():
    """Review r24 MUST 1-3: a slot whose other assignment NLA Tweak Mode parked is shared (refused, nothing changed);
    a modifier of the camera's own Focus Distance curve edited, or a Focus Distance curve with a Generator made where
    there was none, between the check and the publication: the real native publication refuses, everything put
    back."""
    from angelo_agent import look_autofocus_bake as look
    results = {}
    # (1) Tweak Mode parks another camera's assignment of the same slot.
    scene, camera = _following_camera()
    data = camera.data
    data.dof.keyframe_insert("focus_distance", frame=1)
    action, slot = data.animation_data.action, data.animation_data.action_slot
    other = bpy.data.objects.new("Parked Camera", bpy.data.cameras.new("Parked Camera"))
    scene.collection.objects.link(other)
    other_animation = other.data.animation_data_create()
    other_animation.action, other_animation.action_slot = action, slot
    strip_action = bpy.data.actions.new("Strip")
    strip_slot = strip_action.slots.new(id_type="CAMERA", name="Strip")
    track = other_animation.nla_tracks.new()
    strip = track.strips.new("Strip", 1, strip_action)
    strip.action_slot = strip_slot
    other_animation.nla_tracks.active = track
    strip.select = True
    other_animation.use_tweak_mode = True
    parked = other_animation.action_tweak_storage == action
    before = state_of(camera)
    said = refused_bake(camera)
    results["parked_in_tweak_mode"] = {"said": said, "parked": parked,
                                       "ok": parked and "slot is shared" in said and state_of(camera) == before}
    other_animation.use_tweak_mode = False

    # (2) The curve's modifier edited, or a curve made where there was none, after the check.
    def edits_then(change):
        def wrap(real):
            def publish(data, handle):
                change(data)
                return real(data, handle)
            return publish
        return wrap
    scene, camera = _following_camera()
    data = camera.data
    data.dof.keyframe_insert("focus_distance", frame=1)
    noise = fcurve(data, "dof.focus_distance").modifiers.new("NOISE")
    noise.strength = 0.0

    def stronger(data):
        noise.strength = 2.0
    keys = [key_fields(point) for point in fcurve(data, "dof.focus_distance").keyframe_points]
    said = _with_patch(look, "_publish_keys", edits_then(stronger), lambda: refused_bake(camera))
    results["modifier_edited"] = {"said": said, "ok": "could not finish" in said and data.dof.use_autofocus
                                  and noise.strength == 2.0   # The person's edit kept.
                                  and [key_fields(point) for point in fcurve(data, "dof.focus_distance")
                                       .keyframe_points] == keys}
    scene, camera = _following_camera()
    data = camera.data
    data.keyframe_insert("lens", frame=1)   # Its action animates the lens only: the check made Focus Distance's.

    def generator(data):
        from bpy_extras import anim_utils
        bag = anim_utils.animdata_get_channelbag_for_assigned_slot(data.animation_data)
        bag.fcurves.new("dof.focus_distance").modifiers.new("GENERATOR")
    said = _with_patch(look, "_publish_keys", edits_then(generator), lambda: refused_bake(camera))
    made = fcurve(data, "dof.focus_distance")
    results["curve_made_since"] = {"said": said, "ok": "could not finish" in said and made is not None
                                   and len(made.keyframe_points) == 0 and data.dof.use_autofocus
                                   and [modifier.type for modifier in made.modifiers] == ["GENERATOR"]}
    # (2b) The camera data shared with a linked duplicate after the check: its keys would play in both shots.
    scene, camera = _following_camera()
    data = camera.data
    data.dof.keyframe_insert("focus_distance", frame=1)
    keys = [key_fields(point) for point in fcurve(data, "dof.focus_distance").keyframe_points]
    duplicate = []

    def linked_duplicate(data):
        duplicate.append(bpy.data.objects.new("Duplicate", data))
        scene.collection.objects.link(duplicate[0])
    said = _with_patch(look, "_publish_keys", edits_then(linked_duplicate), lambda: refused_bake(camera))
    results["shared_after_the_check"] = {"said": said, "ok": "could not finish" in said and data.dof.use_autofocus
                                         and [key_fields(point) for point in fcurve(data, "dof.focus_distance")
                                              .keyframe_points] == keys}
    bpy.data.objects.remove(duplicate[0])
    failed = {name: item for name, item in results.items() if not item["ok"]}
    check("destinations_that_change_or_hide_a_user", not failed, failed or sorted(results))


def published_into_the_cameras_own_action():
    """Review r12 MUST 2 and 9: Bake publishes into the camera's own action, which stays assigned (a driver on another
    object reading a property of that action keeps its target, also after a save and reload); and a check that fails
    binds nothing, so a hand-set focal length (keyed elsewhere) survives the next refresh."""
    import tempfile
    from angelo_agent import look_autofocus_bake as look
    scene, camera = _following_camera()
    data = camera.data
    data.dof.keyframe_insert("focus_distance", frame=40)
    action = data.animation_data.action
    action["shot"] = 2.5
    reader = bpy.data.objects.new("Reader", None)
    scene.collection.objects.link(reader)
    variable = reader.driver_add("location", 0).driver.variables.new()
    variable.targets[0].id_type, variable.targets[0].id = "ACTION", action
    variable.targets[0].data_path = '["shot"]'
    uid, action_name = action.session_uid, action.name
    said = refused_bake(camera)
    kept = data.animation_data.action is not None and data.animation_data.action.session_uid == uid
    target = reader.animation_data.drivers[0].driver.variables[0].targets[0].id
    target_uid = getattr(target, "session_uid", None)
    path = str(Path(tempfile.mkdtemp()) / "published.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True)
    bpy.ops.wm.open_mainfile(filepath=path)
    reopened = bpy.data.objects["Reader"].animation_data.drivers[0].driver.variables[0].targets[0].id
    check("bake_publishes_into_the_cameras_own_action", said == "" and kept and target_uid == uid
          and reopened is not None and reopened.name == action_name,
          {"said": said, "kept": kept, "target": target_uid, "reopened": getattr(reopened, "name", None)})

    scene, camera = _following_camera()
    data = camera.data
    data.lens = 50.0
    data.keyframe_insert("lens", frame=1)
    data.lens = 35.0   # By hand, unkeyed: the next refresh keeps it unless something tags the camera's animation.
    bpy.context.view_layer.update()

    def follows_again(real):
        calls = [0]

        def sample(scene, view_layer, camera, frames, *args, **kwargs):   # The second sampling: the check.
            calls[0] += 1
            distances, following, racks, times = real(scene, view_layer, camera, frames, *args, **kwargs)
            return distances, ([True] * len(following)) if calls[0] == 2 else following, racks, times
        return sample
    said = _with_patch(look, "_sample", follows_again, lambda: refused_bake(camera))
    bpy.context.view_layer.update()
    check("a_failed_check_keeps_an_unkeyed_edit", "sets its focus at frame" in said and data.lens == 35.0,
          {"said": said, "lens": data.lens})


def keys_beside_the_range_are_never_merged():
    """Review r12 MUST 1: a kept key under 0.01 frames before the range's first frame, or after its last, would be
    merged with Bake's key there by Blender's next update of the curve: refused, nothing changed; 0.02 frames away it
    is kept exactly."""
    results = {}
    for name, frame in (("before_first", 0.995), ("after_last", 6.005)):
        scene, camera = _following_camera()
        data = camera.data
        data.dof.use_autofocus = False
        data.dof.keyframe_insert("focus_distance", frame=frame)
        data.dof.use_autofocus = True
        before = state_of(camera)
        said = refused_bake(camera)
        results[name] = {"said": said, "ok": "within 0.01 frames of the bake's key" in said
                         and state_of(camera) == before}
    scene, camera = _following_camera()
    data = camera.data
    data.dof.use_autofocus = False
    data.dof.keyframe_insert("focus_distance", frame=0.98)
    data.dof.use_autofocus = True
    kept = key_fields(fcurve(data, "dof.focus_distance").keyframe_points[0])
    said = refused_bake(camera)
    curve = fcurve(data, "dof.focus_distance")
    results["clear_of_it"] = {"said": said, "ok": said == "" and len(curve.keyframe_points) == 7
                              and key_fields(curve.keyframe_points[0])["co"] == kept["co"]}
    failed = {name: item["said"] for name, item in results.items() if not item["ok"]}
    check("keys_beside_the_range_are_never_merged", not failed, failed or sorted(results))


def unkeyed_edits_do_not_block_the_bake():
    """Bake samples in a graph of its own (no frame change of the scene), so an unkeyed edit is never at risk from its
    sampling and never blocks it: a keyed focal length changed by hand, and a camera object whose height plays from an
    NLA strip with a hand edit, both bake. Committing the keys re-evaluates the camera data's animation at the
    playhead, as keying any of its properties does in Blender, so the hand-set focal length shows its key there; the
    camera object's hand edit stays."""
    camera = bpy.data.objects.new("Tweaked", bpy.data.cameras.new("Tweaked"))
    bpy.context.scene.collection.objects.link(camera)
    camera.location, camera.rotation_euler = (0.2, -10, 1), Euler((math.radians(90), 0, 0))
    data = camera.data
    for frame, lens in ((1, 35.0), (24, 85.0)):
        data.lens = lens
        data.keyframe_insert("lens", frame=frame)
    bpy.context.scene.frame_set(1)
    data.lens = 50.0   # By hand, no key: what frame 1's curve does not give.
    data.dof.use_dof, data.dof.use_autofocus = True, True
    said = refused_bake(camera)
    bpy.context.view_layer.update()
    check("an_unkeyed_lens_edit_does_not_block_the_bake", said == "" and fcurve(data, "dof.focus_distance") is not None
          and abs(data.lens - 35.0) < 1e-4 and not data.dof.use_autofocus, f"{said} lens={data.lens}")
    moved = bpy.data.objects.new("Craned", bpy.data.cameras.new("Craned"))
    bpy.context.scene.collection.objects.link(moved)
    moved.rotation_euler = Euler((math.radians(90), 0, 0))
    _give_action(moved)
    moved.animation_data_create().action = bpy.data.actions.new("Crane")
    for frame, height in ((1, 1.0), (24, 3.0)):
        moved.location = (0.2, -10, height)
        moved.keyframe_insert("location", index=2, frame=frame)
    crane = moved.animation_data.action
    moved.animation_data.action = None
    moved.animation_data.nla_tracks.new().strips.new("Crane", 1, crane)
    bpy.context.scene.frame_set(1)
    moved.location.z = 2.0   # By hand, no key.
    moved.data.dof.use_dof, moved.data.dof.use_autofocus = True, True
    said = refused_bake(moved)
    bpy.context.view_layer.update()
    check("an_nla_camera_bakes_and_keeps_its_unkeyed_edit", said == "" and moved.location.z == 2.0
          and fcurve(moved.data, "dof.focus_distance") is not None, f"{said} z={moved.location.z}")


def _keyed(owner, path, keys, index=-1):
    """Keys ``path`` on ``owner`` at ``keys`` ((frame, value) pairs) in its active action."""
    head, _, attribute = path.rpartition(".")
    for frame, value in keys:
        if path.startswith('["'):
            owner[path[2:-2]] = value
        else:
            parent = owner.path_resolve(head) if head else owner
            if index >= 0:
                getattr(parent, attribute)[index] = value
            else:
                setattr(parent, attribute, value)
        owner.keyframe_insert(path, index=index, frame=frame)


def bake_changes_nothing_outside_its_keys():
    """Bake samples in a temporary graph (Scene.angelo_autofocus_sample), so nothing outside the camera's keys changes,
    whether it succeeds, refuses or fails late (reviews r7/r8): another object's unkeyed edit, the camera's own unkeyed
    Focus Distance on a refusal or failure, and the playhead (a negative fractional one included) stay as the person
    left them."""
    def setup():
        scene, camera, _point = _plane()
        data = camera.data
        subject = bpy.data.objects["Card"]
        _keyed(subject, "location", ((1, 0.2), (24, 1.2)), index=0)
        _keyed(data, "lens", ((1, 35.0), (24, 85.0)))
        _keyed(data, "dof.focus_distance", ((1, 2.0), (24, 6.0)))
        scene.frame_set(1)
        data.dof.use_dof, data.dof.use_autofocus = True, True
        subject.location.x = 0.7   # Unkeyed edits by hand: another object, the lens and Focus Distance.
        data.lens = 50.0
        data.dof.focus_distance = 7.25
        return scene, camera, data, subject

    # A refusal (the range ends before it starts): nothing anywhere changes.
    scene, camera, data, subject = setup()
    try:
        result = bpy.ops.angelo.camera_autofocus_bake("EXEC_DEFAULT", camera_session_uid=camera.session_uid,
                                                      use_scene_range=False, frame_start=10, frame_end=5)
        said = "" if result == {"FINISHED"} else "cancelled"
    except RuntimeError as error:
        said = str(error).strip()
    bpy.context.view_layer.update()
    check("a_refused_bake_changes_nothing", "comes before its first" in said and data.lens == 50.0
          and data.dof.focus_distance == 7.25 and subject.location.x == _f32(0.7) and scene.frame_current == 1,
          f"{said} lens={data.lens} focus={data.dof.focus_distance} subject={subject.location.x}")
    # A success: the other object's unkeyed edit and the playhead stay.
    scene, camera, data, subject = setup()
    said = refused_bake(camera)
    bpy.context.view_layer.update()
    check("a_bake_keeps_another_objects_unkeyed_edit", said == "" and subject.location.x == _f32(0.7)
          and scene.frame_current == 1 and not data.dof.use_autofocus, f"{said} subject={subject.location.x}")
    # A late failure (a real Limits modifier on Focus Distance clamps the baked keys): everything stays, the camera's
    # unkeyed Focus Distance and lens included, and its action is the one it had.
    scene, camera, data, subject = setup()
    limits = fcurve(data, "dof.focus_distance").modifiers.new("LIMITS")
    limits.use_max_y, limits.max_y = True, expected_depth(scene, camera, (0.0, 0.0)) / 2
    # Adding the modifier re-evaluated the camera's animation, which wrote its keyed values back (Blender's own
    # evaluation, not Bake's): make the unkeyed edits again, after it.
    data.lens, data.dof.focus_distance, subject.location.x = 50.0, 7.25, 0.7
    before = state_of(camera, settle=False)
    actions = len(bpy.data.actions)
    # Bake's own work, as its guarantee is stated (doc: the operator's execute): a bpy.ops call first refreshes the
    # active graph, which would itself write the keyed values back over these unkeyed edits (stock Blender, any
    # operator), before Bake runs.
    from angelo_agent import look_autofocus_bake
    try:
        look_autofocus_bake.bake(scene, bpy.context.view_layer, camera, scene.frame_start, scene.frame_end)
        said = ""
    except look_autofocus_bake.AutofocusError as error:
        said = str(error)
    after = state_of(camera, settle=False)
    check("a_late_failure_changes_nothing", "could not be written" in said and data.dof.focus_distance == 7.25
          and data.lens == 50.0 and subject.location.x == _f32(0.7) and after == before
          and len(bpy.data.actions) == actions,
          {"said": said, "focus": data.dof.focus_distance, "lens": data.lens, "subject": subject.location.x,
           "actions": (len(bpy.data.actions), actions),
           "changed": {k: (before[k], after[k]) for k in before if before[k] != after[k]}})
    # A negative fractional playhead (time -0.5) is never moved, the keys go where each frame's animation is read, and
    # the key outside the baked range (frame 24) stays.
    scene, camera, data, _subject = setup()
    bpy.context.preferences.edit.use_negative_frames = True   # Blender's own setting for a playhead below 0.
    scene.frame_current, scene.frame_subframe = -1, 0.5
    try:   # Frames -2 to 3 (the scene range cannot start below 0; the operator's own range can).
        result = bpy.ops.angelo.camera_autofocus_bake("EXEC_DEFAULT", camera_session_uid=camera.session_uid,
                                                      use_scene_range=False, frame_start=-2, frame_end=3)
        said = "" if result == {"FINISHED"} else "cancelled"
    except RuntimeError as error:
        said = str(error).strip()
    keys = sorted(round(point.co.x, 3) for point in fcurve(data, "dof.focus_distance").keyframe_points)
    check("a_negative_fractional_playhead_stays", said == "" and (scene.frame_current, round(scene.frame_subframe, 3))
          == (-1, 0.5) and keys == [-2.0, -1.0, 0.0, 1.0, 2.0, 3.0, 24.0], f"{said} {scene.frame_current} "
          f"{scene.frame_subframe} {keys}")



def _bake_range(camera, start, end):
    """Bake over an explicit range through the operator; the refusal's text, or "" when it baked."""
    try:
        result = bpy.ops.angelo.camera_autofocus_bake("EXEC_DEFAULT", camera_session_uid=camera.session_uid,
                                                      use_scene_range=False, frame_start=start, frame_end=end)
        return "" if result == {"FINISHED"} else "cancelled"
    except RuntimeError as error:
        return str(error).strip()


def bake_samples_as_playback_shows():
    """Each sampled frame is the frame playback shows (review r9): its own time whatever the playhead's sub-frame,
    time-dependent geometry (a Build modifier) at that frame, the rack time animated per frame; a simulation (baked
    or not) refused before any sampling, and a second Focus Distance curve refused."""
    # A card that a Build modifier shows from frame 5, in front of a far wall; rack time 1 s until frame 5, then 0.
    scene, camera, _point = _plane()
    card, data = bpy.data.objects["Card"], camera.data
    build = card.modifiers.new("Appear", "BUILD")
    build.frame_start, build.frame_duration = 4, 1   # No face at frame 4, all from frame 5.
    data.dof.use_dof, data.dof.use_autofocus = True, True
    for frame, rack in ((1, 1.0), (4, 1.0), (5, 0.0)):
        data.dof.autofocus_rack_time = rack
        data.dof.keyframe_insert("autofocus_rack_time", frame=frame)
    for point in fcurve(data, "dof.autofocus_rack_time").keyframe_points:
        point.interpolation = "CONSTANT"
    want = {}
    for frame in range(1, 9):   # What playback shows, frame by frame (the playhead is put back below).
        scene.frame_set(frame)
        want[frame] = expected_depth(scene, camera, (0.0, 0.0))
    scene.frame_set(3, subframe=0.4)   # A fractional playhead where the rack time is 1 s.
    before = (scene.frame_current, round(scene.frame_subframe, 4))
    said = _bake_range(camera, 1, 8)
    curve = fcurve(data, "dof.focus_distance")
    keys = {round(point.co.x, 4): point.co.y for point in curve.keyframe_points} if curve else {}
    check("bake_keys_each_frame_at_its_own_time", said == "" and sorted(keys) == [float(f) for f in range(1, 9)]
          and (scene.frame_current, round(scene.frame_subframe, 4)) == before, f"{said} {sorted(keys)}")
    check("bake_sees_time_dependent_geometry_per_frame", not close(want[4], want[5])
          and close(keys.get(1.0), want[1], 1e-3) and close(keys.get(5.0), want[5], 1e-3),
          f"wall {want[4]:.3f} card {want[5]:.3f} keys {keys.get(1.0)} {keys.get(5.0)}")
    check("bake_racks_with_each_frames_rack_time", keys.get(2.0) is not None and close(keys[2.0], want[2], 1e-3)
          and close(keys.get(5.0), want[5], 1e-3), "a zero rack time follows at once at frame 5")
    # Sampling sets the scene's frame per sample as a render does, but runs no frame-change handler and leaves the
    # scene exactly as it was, whether Bake succeeds or fails late (coordinator, 2026-12-01).
    # A frame-change handler that does not ship with the application (this test's): playback runs it on every frame
    # and the sampler cannot, so Bake refuses naming it; the sampler itself runs none.
    calls = []

    def count(*_args):
        calls.append(1)
    handlers = (bpy.app.handlers.frame_change_pre, bpy.app.handlers.frame_change_post)
    for handler in handlers:
        handler.append(count)
    try:
        scene, camera, _point = _plane()
        camera.data.dof.use_dof, camera.data.dof.use_autofocus = True, True
        before = state_of(camera)
        said = _bake_range(camera, 1, 4)
        check("bake_refuses_a_frame_change_handler_it_cannot_run", "frame-change handlers" in said
              and "count" in said and state_of(camera) == before, said)
        scene.frame_set(7, subframe=0.25)   # Playback's own frame change runs the handler; the sampler's must not.
        calls.clear()
        distances, *_rest = scene.angelo_autofocus_sample(bpy.context.view_layer, camera, [1.0, 2.5, 4.0])
        check("the_sampler_runs_no_frame_handler", not calls and len(distances) == 3
              and (scene.frame_current, round(scene.frame_subframe, 4)) == (7, 0.25), len(calls))
    finally:
        for handler in handlers:
            handler.remove(count)
    # Sampling sets the scene's frame per sample as a render does, and leaves the scene exactly as it was, whether
    # Bake succeeds or fails late.
    for late_failure in (False, True):
        scene, camera, _point = _plane()
        data = camera.data
        data.dof.use_dof, data.dof.use_autofocus = True, True
        if late_failure:   # A real Limits modifier on a keyed Focus Distance clamps the baked keys: refused late.
            _keyed(data, "dof.focus_distance", ((1, 2.0), (24, 6.0)))
            limits = fcurve(data, "dof.focus_distance").modifiers.new("LIMITS")
            limits.use_max_y, limits.max_y = True, expected_depth(scene, camera, (0.0, 0.0)) / 2
            data.dof.use_autofocus = True
        scene.frame_set(7, subframe=0.25)
        before = (scene.frame_current, round(scene.frame_subframe, 4), scene.camera)
        said = _bake_range(camera, 1, 12)
        after = (scene.frame_current, round(scene.frame_subframe, 4), scene.camera)
        label = "late_failure" if late_failure else "success"
        check("sampling_restores_the_scene_" + label,
              before == after and (("could not be written" in said) if late_failure else said == ""),
              f"{said} before={before[:2]} after={after[:2]}")

    # A cloth on another object, never baked: refused before any sampling, its cache untouched, nothing keyed.
    scene, camera, _point = _plane()
    data = camera.data
    data.dof.use_dof, data.dof.use_autofocus = True, True
    sheet = add_mesh("Sheet", bpy.ops.mesh.primitive_plane_add, None, size=1, location=(4, 4, 4))
    cloth = sheet.modifiers.new("Cloth", "CLOTH")
    said = _bake_range(camera, 1, 4)
    check("unbaked_simulation_is_refused_by_name", "Sheet (simulations" in said
          and not cloth.point_cache.is_baked and fcurve(data, "dof.focus_distance") is None, said)
    # A second Focus Distance curve (array index 1, which Blender also plays): refused, nothing changed.
    scene, camera, _point = _plane()
    data = camera.data
    data.dof.use_dof, data.dof.use_autofocus = True, True
    data.dof.keyframe_insert("focus_distance", frame=1)
    from bpy_extras import anim_utils
    bag = anim_utils.animdata_get_channelbag_for_assigned_slot(data.animation_data)
    bag.fcurves.new("dof.focus_distance", index=1).keyframe_points.insert(1, 9.0)
    before = state_of(camera)
    said = _bake_range(camera, 1, 4)
    check("a_second_focus_distance_curve_is_refused", "more than one curve" in said and state_of(camera) == before,
          said)


def _f32(value):
    import struct
    return struct.unpack("f", struct.pack("f", value))[0]


def unassigned_slot_stays_unassigned():
    """A camera whose action has a slot named for it holding lens keys, with no slot assigned: Bake refuses before any
    change (rebinding such an action on a failure would let Blender pick and retype one of its slots)."""
    camera = bpy.data.objects.new("Unbound", bpy.data.cameras.new("Unbound"))
    bpy.context.scene.collection.objects.link(camera)
    camera.location, camera.rotation_euler = (0.3, -10, 1), Euler((math.radians(90), 0, 0))
    data = camera.data
    data.lens = 50.0
    data.keyframe_insert("lens", frame=1)
    data.lens = 18.0
    data.keyframe_insert("lens", frame=24)
    data.animation_data.action_slot = None   # The action stays; no slot assigned: the lens is the manual 50 mm.
    data.lens = 50.0
    data.dof.use_dof, data.dof.use_autofocus = True, True
    before = state_of(camera)
    slots = [(slot.identifier, slot.target_id_type) for slot in data.animation_data.action.slots]
    said = refused_bake(camera)
    check("an_unassigned_slot_is_refused_and_kept", "no slot assigned" in said and state_of(camera) == before
          and data.animation_data.action_slot is None
          and slots == [(slot.identifier, slot.target_id_type) for slot in data.animation_data.action.slots], said)


def remapped_shot_bake():
    """Time Remapping at 2x and a fractional playhead: every baked frame plays its sampled focus, and the focus at
    the restored playhead is right at once, with no frame change after the bake."""
    scene, camera = _walking()
    walker = bpy.data.objects["Walker"]   # Still walking at the remapped playhead's time (6.5 x 100 / 200).
    walker.animation_data_clear()
    for frame, y in ((1, 4.0), (20, -7.0)):
        walker.location = (0, y, 1)
        walker.keyframe_insert("location", frame=frame)
    scene.frame_start, scene.frame_end, scene.frame_step = 1, 9, 1
    scene.render.frame_map_old, scene.render.frame_map_new = 100, 200
    camera.data.dof.use_autofocus = True
    sampled = {}
    for frame in range(1, 10):
        scene.frame_set(frame)
        sampled[frame] = expected_depth(scene, camera, (0, 0))
    scene.frame_set(6, subframe=0.5)
    at_playhead = focus(camera)   # Autofocus at the playhead before the bake.
    said = refused_bake(camera)
    immediate = camera.evaluated_get(bpy.context.evaluated_depsgraph_get()).angelo_focus_distance
    playhead = (scene.frame_current, round(scene.frame_subframe, 4))
    played = {}
    for frame in range(1, 10):
        scene.frame_set(frame)
        played[frame] = focus(camera)
    check("a_remapped_bake_plays_each_sampled_focus", said == "" and all(close(played[f], sampled[f], 1e-4)
                                                                         for f in sampled), (played, sampled))
    # Right after the bake, the restored playhead (between keys 6 and 7) must already read the keys: the same distance
    # a frame change away and back gives there (review r11: no threshold fitted to this scene).
    scene.frame_set(1)
    scene.frame_set(6, subframe=0.5)
    returned = focus(camera)
    following = camera.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.dof.use_autofocus
    check("the_restored_playhead_reads_the_keys_at_once", playhead == (6, 0.5) and close(immediate, returned, 1e-5)
          and not following,
          {"immediate": immediate, "returned": returned, "before_bake": at_playhead, "playhead": playhead})


def two_rack_times_bake_their_own_rack():
    """Review r11 SHOULD: two positive rack times on a moving subject bake two different racks, each the rack this
    test computes from the depths playback shows."""
    baked = {}
    for rack_time in (0.25, 1.5):
        scene, camera = _walking()
        scene.frame_start, scene.frame_end = 1, 9
        scene.render.frame_map_old = scene.render.frame_map_new = 100   # No Time Remapping: keys at whole frames.
        camera.data.dof.use_autofocus, camera.data.dof.autofocus_rack_time = True, rack_time
        targets = []
        for frame in range(1, 10):
            scene.frame_set(frame)
            targets.append(expected_depth(scene, camera, (0, 0)))
        said = refused_bake(camera)
        curve = fcurve(camera.data, "dof.focus_distance")
        keys = [point.co.y for point in curve.keyframe_points] if curve else []
        want = rack_keys(targets, 1.0 / 24.0, rack_time)
        baked[rack_time] = {"said": said, "keys": keys, "want": want, "ok": said == "" and len(keys) == 9
                            and all(close(a, b, 1e-4) for a, b in zip(keys, want))}
    check("two_rack_times_bake_their_own_rack", all(item["ok"] for item in baked.values())
          and not close(baked[0.25]["keys"][4], baked[1.5]["keys"][4], 1e-2), baked)


def sampled_curve_is_refused():
    """A Focus Distance curve baked to samples: refused, the samples kept. Its own scene (an earlier step resets the
    scene)."""
    _scene, camera, _point = _plane()
    data = camera.data
    data.dof.use_dof, data.dof.use_autofocus = True, True
    data.dof.focus_distance = 2.0
    data.keyframe_insert("dof.focus_distance", frame=60)
    curve = fcurve(data, "dof.focus_distance")
    curve.convert_to_samples(1, 70)
    before = state_of(camera)
    said = refused_bake(camera)
    check("a_sampled_curve_is_refused_and_kept", "baked to samples" in said and state_of(camera) == before
          and len(curve.sampled_points) > 0, said)
    curve.convert_to_keyframes(1, 70)


def linked_and_local_cameras_stay_apart():
    """A linked camera and a local one of the same name: the bake keys the one named by its session id."""
    import tempfile as _tempfile
    library = Path(_tempfile.mkdtemp()) / "cameras.blend"
    source = bpy.data.objects.new("Twin", bpy.data.cameras.new("Twin"))
    source.data.dof.use_autofocus = True
    bpy.data.libraries.write(str(library), {source})
    bpy.data.objects.remove(source)
    with bpy.data.libraries.load(str(library), link=True) as (data_from, data_to):
        data_to.objects = ["Twin"]
    linked = data_to.objects[0]
    bpy.context.scene.collection.objects.link(linked)
    local = bpy.data.objects.new("Twin", bpy.data.cameras.new("Twin"))
    bpy.context.scene.collection.objects.link(local)
    local.location, local.rotation_euler = (0, -10, 1), Euler((math.radians(90), 0, 0))
    local.data.dof.use_dof, local.data.dof.use_autofocus = True, True
    before = state_of(local)
    said = refused_bake(linked)   # The linked camera's data cannot be edited here: refused, the local one untouched.
    check("bake_names_the_linked_camera_not_the_local_one", "cannot be edited" in said and state_of(local) == before
          and linked.library is not None and local.library is None, said)


def _sample_error(scene, camera, frames):
    """The native sampler's refusal text, or "" when it sampled."""
    try:
        scene.angelo_autofocus_sample(bpy.context.view_layer, camera, frames)
    except RuntimeError as error:
        return str(error).strip() or "refused"
    return ""


def bake_refuses_what_it_cannot_reproduce():
    """Review r10: each case refused by Bake with its own reason and nothing changed; the simulation, render and frame
    cases also by the sampler called directly (its own admission)."""
    from bpy_extras import anim_utils
    results = {}

    def refused(name, camera, expected):
        before = state_of(camera)
        said = refused_bake(camera)
        results[name] = {"said": said, "ok": expected in said and state_of(camera) == before}

    # An unbaked cloth seen only through a collection instance (the view layer holds the instancer, not the cloth).
    scene, camera, _point = _plane()
    camera.data.dof.use_dof, camera.data.dof.use_autofocus = True, True
    hidden = bpy.data.collections.new("Hidden")
    sheet = bpy.data.objects.new("Sheet", bpy.data.meshes.new("Sheet"))
    sheet.data.from_pydata([(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)], [], [(0, 1, 2, 3)])
    hidden.objects.link(sheet)
    cloth = sheet.modifiers.new("Cloth", "CLOTH")
    instancer = bpy.data.objects.new("Instancer", None)
    instancer.instance_type, instancer.instance_collection = "COLLECTION", hidden
    scene.collection.objects.link(instancer)
    refused("instanced_unbaked_cloth", camera, "Sheet")
    direct = _sample_error(scene, camera, [1.0, 2.0])
    results["instanced_unbaked_cloth_direct"] = {"said": direct, "ok": "Sheet" in direct
                                                 and not cloth.point_cache.is_baked}
    bpy.data.objects.remove(instancer)
    # A rigid body world: not sampled (its world is shared with the scene).
    scene, camera, _point = _plane()
    camera.data.dof.use_dof, camera.data.dof.use_autofocus = True, True
    box = add_mesh("Box", bpy.ops.mesh.primitive_cube_add, None, size=0.5, location=(3, 3, 3))
    bpy.context.view_layer.objects.active = box
    bpy.ops.rigidbody.object_add()
    refused("rigid_body", camera, "Scene (simulations")   # The world with its collection, by its scene.
    # A render in progress holds the scene: the admission says BUSY from inside it.
    scene, camera, _point = _plane()
    camera.data.dof.use_dof, camera.data.dof.use_autofocus = True, True
    scene.render.resolution_x, scene.render.resolution_y, scene.cycles.samples = 8, 8, 1
    seen = []

    def during(render_scene, *_args):
        seen.append(render_scene.angelo_autofocus_admission(bpy.context.view_layer, camera)[0])
        seen.append(_sample_error(render_scene, camera, [1.0]))
    bpy.app.handlers.render_pre.append(during)
    try:
        bpy.ops.render.render()
    finally:
        bpy.app.handlers.render_pre.remove(during)
    results["render_in_progress"] = {"said": seen, "ok": len(seen) == 2 and seen[0] == "BUSY"
                                     and "render" in seen[1]}
    results["after_the_render"] = {"said": scene.angelo_autofocus_admission(bpy.context.view_layer, camera)[0],
                                   "ok": scene.angelo_autofocus_admission(bpy.context.view_layer, camera)[0] == "OK"}
    # Frames outside the scene's limits are refused as given, never clamped to the limit.
    for label, frame in (("infinite", float("inf")), ("beyond", 2.0e6), ("nan", float("nan"))):
        said = _sample_error(scene, camera, [1.0, frame])
        results["frame_" + label] = {"said": said, "ok": "finite scene frames" in said}
    # A driver on autofocus at array index 1: Blender writes the toggle from it, so it would switch following back on.
    scene, camera, _point = _plane()
    data = camera.data
    data.dof.use_dof, data.dof.use_autofocus = True, True
    data.dof.focus_object = bpy.data.objects["Card"]   # Something to bake whatever the toggle reads.
    data.animation_data_create()
    index_one = data.animation_data.drivers.new("dof.use_autofocus", index=1).driver
    index_one.type, index_one.expression = "SCRIPTED", "1"
    refused("autofocus_driver_index_1", camera, "autofocus is animated")
    data.animation_data.drivers.remove(data.animation_data.drivers[0])
    # The camera object's own keys on its data's Focus Distance would play over the baked ones.
    own = bpy.data.actions.new("Object Focus")   # A path from the object into its data cannot be keyed by name.
    slot = own.slots.new(id_type="OBJECT", name=camera.name)
    camera.animation_data_create()
    camera.animation_data.action, camera.animation_data.action_slot = own, slot
    anim_utils.action_ensure_channelbag_for_slot(own, slot).fcurves.new(
        "data.dof.focus_distance").keyframe_points.insert(1, 3.0)
    refused("object_focus_curve", camera, "object animates its Focus Distance")
    camera.animation_data_clear()
    # A second spelling of the same property in the camera data's action (the path parser accepts a trailing dot).
    data.dof.keyframe_insert("focus_distance", frame=1)
    bag = anim_utils.animdata_get_channelbag_for_assigned_slot(data.animation_data)
    bag.fcurves.new("dof.focus_distance.", index=0).keyframe_points.insert(1, 9.0)
    refused("focus_distance_alias", camera, "more than one curve")
    failed = {name: item["said"] for name, item in results.items() if not item["ok"]}
    check("bake_refuses_what_it_cannot_reproduce", not failed, failed or sorted(results))


def _give_action(camera):
    """The camera's data given a fresh action with a camera slot and no curves (Bake keys into an existing action; a
    first bake is refused, ``first_bakes_need_a_key`` covers it), settled: an assignment's pending update would
    otherwise replace an unkeyed edit made before the next refresh, as Blender does with or without Bake."""
    data = camera.data
    if data.animation_data is not None:
        data.animation_data_clear()
    action = bpy.data.actions.new(data.name + " Action")
    slot = action.slots.new(id_type="CAMERA", name=data.name)
    animation = data.animation_data_create()
    animation.action, animation.action_slot = action, slot
    bpy.context.view_layer.update()


def _plane():
    """``scene_plane``'s scene, its camera's data given an action (``_give_action``)."""
    scene, camera, point = scene_plane("CYCLES")
    _give_action(camera)
    return scene, camera, point


def _walking():
    """``walking_subject``'s scene, its camera's data given an action (``_give_action``)."""
    scene, camera = walking_subject("CYCLES")
    _give_action(camera)
    return scene, camera


def _following_camera():
    scene, camera, _point = _plane()
    scene.frame_start, scene.frame_end = 1, 6
    scene.render.frame_map_old = scene.render.frame_map_new = 100   # The scene is reused: no remapping left over.
    camera.data.dof.use_dof, camera.data.dof.use_autofocus = True, True
    return scene, camera


def _shipped_callback(name, source):
    """A callback whose code file lies in the add-on's folder, as shipped code's does (never written to disk)."""
    import angelo_agent
    namespace = {}
    exec(compile(source, str(Path(angelo_agent.__file__).parent / (name + ".py")), "exec"), namespace)
    return namespace[name]


def bake_refuses_what_r11_found():
    """Review r11: each case refused with its own reason and nothing changed (also by the sampler called directly where
    the refusal is native): a baked cloth (reading a bake writes the shared cache), an emitter and dynamic hair (static
    hair bakes), hair dynamics keyed on later, a set scene that is an agent's stage, a Scene's driver reaching the
    camera's focus or autofocus through ``scene.camera`` (caught by sampling the bound camera), a shipped-path
    frame-change callback without a contract, a declared one saying playback would differ now, the Detail Kit with a
    panels frame waiting, and a Bake outside Object Mode."""
    from angelo_agent import detail_frame, look_autofocus_bake as look, render_extensions
    results = {}

    def refused(name, camera, expected, **extra):
        before = state_of(camera)
        said = refused_bake(camera)
        results[name] = {"said": said, "ok": expected in said and state_of(camera) == before
                         and all(extra.values()), "extra": extra}

    # A baked cloth on the Card, in the sampled graph: refused by name, the bake and its info as they were.
    scene, camera = _following_camera()
    scene.frame_start, scene.frame_end = 1, 6
    card = bpy.data.objects["Card"]
    cloth = card.modifiers.new("Cloth", "CLOTH")
    cloth.point_cache.frame_start, cloth.point_cache.frame_end = 1, 6
    with bpy.context.temp_override(scene=scene, active_object=card, point_cache=cloth.point_cache):
        bpy.ops.ptcache.bake(bake=True)
    info = (cloth.point_cache.is_baked, cloth.point_cache.info, cloth.point_cache.is_outdated)
    direct = _sample_error(scene, camera, [1.0, 2.5])
    refused("baked_cloth", camera, "Card (simulations", baked=info[0],
            kept=(cloth.point_cache.is_baked, cloth.point_cache.info, cloth.point_cache.is_outdated) == info,
            direct="'Card' simulates" in direct)
    # Particles: an emitter refused; static hair bakes; hair dynamics on, or keyed on later, refused.
    scene, camera = _following_camera()
    head = add_mesh("Head", bpy.ops.mesh.primitive_cube_add, None, size=0.5, location=(3, 3, 3))
    head.modifiers.new("Hair", "PARTICLE_SYSTEM")
    system = head.particle_systems[0]
    refused("emitter", camera, "Head (simulations")
    system.settings.type = "HAIR"
    before = state_of(camera)
    said = refused_bake(camera)
    results["static_hair_bakes"] = {"said": said, "ok": said == "" and not camera.data.dof.use_autofocus}
    _give_action(camera)
    camera.data.dof.use_autofocus = True
    system.use_hair_dynamics = True
    refused("dynamic_hair", camera, "Head (simulations")
    system.use_hair_dynamics = False
    head.keyframe_insert('particle_systems["%s"].use_hair_dynamics' % system.name, frame=1)
    system.use_hair_dynamics = True
    head.keyframe_insert('particle_systems["%s"].use_hair_dynamics' % system.name, frame=9)
    system.use_hair_dynamics = False
    refused("hair_dynamics_keyed_on_later", camera, "Head (simulations")
    # A set scene that is an agent's stage.
    scene, camera = _following_camera()
    stage = bpy.data.scenes.new("Stage")
    stage["_angelo_program_stage"] = True
    scene.background_set = stage
    refused("stage_set_scene", camera, "agent's stage scene")
    scene.background_set = None
    # A Scene's driver naming the camera's focus or autofocus through scene.camera. Whether Blender applies it depends
    # on the graph (a graph built fresh, as for a render or a reopened file, applies the focus driver; the session's
    # graph did not here), so Bake's guarantee is either outcome: refused by the check of the bound camera with nothing
    # changed, or baked and played back as its keys with the following off.
    for name, path, expression in (("scene_driver_on_focus", "camera.data.dof.focus_distance", "3.0"),
                                   ("scene_driver_on_autofocus", "camera.data.dof.use_autofocus", "1")):
        scene, camera = _following_camera()
        scene.camera = camera
        camera.data.dof.focus_object = bpy.data.objects["Card"]
        scene.animation_data_create()   # A path through scene.camera: driver_add refuses to span IDs.
        scene_driver = scene.animation_data.drivers.new(path).driver
        scene_driver.type, scene_driver.expression = "SCRIPTED", expression
        before = state_of(camera)
        said = refused_bake(camera)
        if said:
            results[name] = {"said": said, "ok": "sets its focus at frame" in said and state_of(camera) == before,
                             "extra": {}}
        else:
            curve = fcurve(camera.data, "dof.focus_distance")
            played = []
            for frame in range(scene.frame_start, scene.frame_end + 1):
                scene.frame_set(frame)
                evaluated = camera.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.dof
                played.append((evaluated.use_autofocus, round(evaluated.focus_distance, 4),
                               round(curve.evaluate(frame), 4) if curve else None))
            results[name] = {"said": said, "ok": curve is not None
                             and all(not follows and focus == key for follows, focus, key in played),
                             "extra": {"played": played[:3]}}
        scene.animation_data_clear()
    # Frame-change callbacks: shipped code without a contract, and a declared one whose check refuses now.
    scene, camera = _following_camera()
    undeclared = _shipped_callback("undeclared_watch", "def undeclared_watch(*args):\n    pass\n")
    bpy.app.handlers.frame_change_post.append(undeclared)
    try:
        refused("shipped_without_contract", camera, "undeclared_watch")
    finally:
        bpy.app.handlers.frame_change_post.remove(undeclared)
    declared = render_extensions.frame_change_contract(
        lambda _scene: (look.ADMISSION["BUSY"], {}))(_shipped_callback("declared_watch",
                                                                         "def declared_watch(*args):\n    pass\n"))
    bpy.app.handlers.frame_change_post.append(declared)
    try:
        refused("declared_contract_refuses_now", camera, "bake once it ends")
    finally:
        bpy.app.handlers.frame_change_post.remove(declared)
    # The Detail Kit: Detail Kit's panels group assigned raw to a flattened object (no usable pose: its frame waits),
    # which a frame change reaching a usable pose would place, moving the panels.
    from angelo_agent import detail_ui
    source = add_mesh("Panelled", bpy.ops.mesh.primitive_cube_add, None, size=2.0, location=(-6, 6, 3))
    detail_ui.apply_panels(bpy.context, source, {"raise_chance": 1.0, "recess_chance": 0.0, "panel_size": 0.5,
                                                 "greeble_chance": 0.0})
    holder = add_mesh("Flat", bpy.ops.mesh.primitive_cube_add, None, size=2.0, location=(-9, 6, 3))
    holder.scale = (1.0, 1.0, 0.0)
    holder.modifiers.new("Raw panels", "NODES").node_group = detail_frame.frame_mods(source)[0].node_group
    bpy.context.view_layer.update()
    seen = detail_frame._parsed(holder.get(detail_frame.SEEN))
    waiting = seen is not None and any(entry["p"] for entry in seen["mods"].values())
    from angelo_agent import detail_frame_life, scene_changes
    # The watcher as the enabled add-on registers it (an earlier fixture's file reload can leave it off here).
    added = detail_frame_life.on_update not in bpy.app.handlers.frame_change_post
    if added:
        scene_changes.watch(detail_frame_life.on_update)
    try:
        refused("panels_frame_waiting", camera, "Panels on Flat", waiting=waiting,
                refusals=render_extensions.frame_change_refusals(scene)[1] is not None)
    finally:
        if added:
            scene_changes.unwatch(detail_frame_life.on_update)
    bpy.data.objects.remove(source)
    # Outside Object Mode the bake could not be one Undo step.
    bpy.context.view_layer.objects.active = holder
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        refused("edit_mode", camera, "Object Mode")
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")
    bpy.data.objects.remove(holder)
    failed = {name: (item["said"], item.get("extra")) for name, item in results.items() if not item["ok"]}
    check("bake_refuses_what_r11_found", not failed, failed or sorted(results))


def keys_stay_apart_and_scripted_bake_undoes():
    """Review r11: Time Remapping that packs frames under the 0.01 frames at which Blender merges keys on any update of
    a curve (Old 1, New 200: frames 1 and 2 at 0.005 and 0.010) is refused before anything changes; under remapping
    that keeps them apart (Old 1, New 50: 0.02), every frame gets one key at exactly its time and a key just outside
    the range stays exactly as it was. A scripted Bake asking for its Undo step (``undo=True``, as the feature guide
    calls it) is undone by one Undo."""
    scene, camera = _following_camera()
    scene.render.frame_map_old, scene.render.frame_map_new = 1, 200
    before = state_of(camera)
    said = _bake_range(camera, 1, 4)
    check("frames_remapped_too_close_are_refused", "within 0.01 frames of each other" in said and "frames 1 and 2" in said
          and state_of(camera) == before, said)
    scene.render.frame_map_old, scene.render.frame_map_new = 1, 50
    data = camera.data
    data.dof.use_autofocus = False
    data.dof.focus_distance = 4.0
    data.dof.keyframe_insert("focus_distance", frame=0.1)   # 0.02 after the range's last time (0.08).
    kept = ("co", "interpolation", "easing", "type", "handle_left_type", "handle_right_type")   # Auto handles follow
    outside = {k: v for k, v in key_fields(fcurve(data, "dof.focus_distance").keyframe_points[0]).items()  # neighbours.
               if k in kept}
    data.dof.use_autofocus = True
    want = list(scene.angelo_autofocus_sample(bpy.context.view_layer, camera, [1.0, 2.0, 3.0, 4.0])[3])
    said = _bake_range(camera, 1, 4)
    curve = fcurve(data, "dof.focus_distance")
    times = [point.co.x for point in curve.keyframe_points] if curve else []
    check("remapped_keys_stay_apart", said == "" and times[:4] == want and len(times) == 5
          and {k: v for k, v in key_fields(curve.keyframe_points[4]).items() if k in kept} == outside,
          {"said": said, "times": times, "want": want})

    scene, camera = _following_camera()
    bpy.ops.ed.undo_push(message="before scripted bake")
    result = bpy.ops.angelo.camera_autofocus_bake("EXEC_DEFAULT", True, camera_session_uid=camera.session_uid)
    baked = fcurve(bpy.data.objects["Camera"].data, "dof.focus_distance") is not None
    bpy.ops.ed.undo()
    camera = bpy.data.objects["Camera"]
    check("a_scripted_bake_with_undo_is_one_step", result == {"FINISHED"} and baked
          and camera.data.dof.use_autofocus and fcurve(camera.data, "dof.focus_distance") is None, result)


RUNNER = {}


def _runner_operator():
    """The add-on's apply operators in what matters here (as test_blender_script_rollback's stand-ins): their Undo
    step, grouped where a script gets a restore point, running the call through the real executor as one the person
    approved (qa_person). The name of the one the approval would choose now (``script_errors.apply_operator``)."""
    from angelo_agent import script_errors
    from angelo_agent.blender_tools import BlenderExecutor
    from qa_person import reviewing
    names = {script_errors.APPLY: "qa_autofocus_script", script_errors.APPLY_SCRIPT: "qa_autofocus_script_grouped"}
    if not hasattr(bpy.types, "ANGELO_OT_qa_autofocus_script"):
        class ANGELO_OT_qa_autofocus_script(bpy.types.Operator):
            bl_idname = "angelo.qa_autofocus_script"
            bl_label = script_errors.STEP
            bl_options = {"UNDO"}
            code: bpy.props.StringProperty()

            def execute(self, context):
                RUNNER.update(reviewing(BlenderExecutor)(context.window_manager.windows[0]).execute(
                    "angelo_execute_python", {"description": "Key Focus Distance and Bake", "code": self.code}))
                return {"CANCELLED"} if RUNNER.get("main_data_restored") else {"FINISHED"}
        bpy.utils.register_class(ANGELO_OT_qa_autofocus_script)
        bpy.utils.register_class(script_errors.grouped(ANGELO_OT_qa_autofocus_script,
                                                       names[script_errors.APPLY_SCRIPT]))
    window = bpy.context.window_manager.windows[0]
    return names[script_errors.apply_operator(bpy, window, "angelo_execute_python")], window


def _approved(code):
    """One approved ``angelo_execute_python`` call, through the operator the approval chooses: its tool result, with the
    operator and what the operator returned (CANCELLED after a restore: no Undo step of its own)."""
    name, window = _runner_operator()
    RUNNER.clear()
    with bpy.context.temp_override(window=window):
        returned = getattr(bpy.ops.angelo, name)("EXEC_DEFAULT", True, code=code)
    assert RUNNER, "The approved runner did not run"
    return dict(RUNNER, operator=name, returned=sorted(returned))


def approved_runner_keys_or_restores():
    """Review r33-r36 SHOULD: Key Focus Distance and Bake through the agent's real route, the approved runner (the
    reviewed executor under the apply operator, with its restore point), as the feature guide tells the agent to call
    it. Success: the key and the bake in the script's one step, one Undo takes both. An uncaught late refusal (the key
    at 6.0004 beside a range ending at frame 6): the script raises with the refusal's text, the runner's receipt says
    Main was restored (``main_data_restored``, ``rollback``) and the camera is as it was before the script."""
    from angelo_agent import script_errors
    results = {}
    code = ("import bpy\n"
            "bpy.ops.angelo.camera_autofocus_key_and_bake(camera='Camera')\n"
            "result = {'keyed': True}\n")

    def times():
        curve = fcurve(bpy.data.objects["Camera"].data, "dof.focus_distance")
        return [point.co.x for point in curve.keyframe_points] if curve else None

    def stack():
        undo = bpy.context.window_manager.undo_stack
        return [step.name for step in undo.steps][-3:], undo.active.name if undo.active else None
    baseline = "before an approved Key Focus Distance and Bake"
    scene, camera = _following_camera()
    camera.data.animation_data_clear()
    scene.frame_set(3)
    bpy.ops.ed.undo_push(message=baseline)
    result = _approved(code)
    baked, follows, steps = times(), bpy.data.objects["Camera"].data.dof.use_autofocus, stack()
    bpy.ops.ed.undo()
    undone = stack()
    animation = bpy.data.objects["Camera"].data.animation_data
    # The script's one step right after the baseline (the grouped push replaced its restore point: never two steps
    # of that name), and one Undo lands on the baseline itself.
    results["an_approved_script_keys_and_bakes_in_its_step"] = {
        "result": {k: result.get(k) for k in ("operator", "returned", "success", "result", "script_error", "error")},
        "times": baked, "steps": steps, "after_undo": times(), "undone": undone,
        "ok": result.get("success") is True and not result.get("script_error") and result.get("result") == {"keyed": True}
        and result["operator"] == "qa_autofocus_script_grouped" and result["returned"] == ["FINISHED"]
        and baked == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0] and not follows
        and steps[0][-2:] == [baseline, script_errors.STEP] and steps[1] == script_errors.STEP
        and undone[1] == baseline and times() is None and (animation is None or animation.action is None)
        and bpy.data.objects["Camera"].data.dof.use_autofocus}
    # The uncaught late refusal: the starter written, then the bake refused; the runner's own recovery.
    scene, camera = _following_camera()
    camera.data.animation_data_clear()
    scene.frame_set(6, subframe=0.0004)
    playhead = ("%.6f" % (scene.frame_current + scene.frame_subframe)).rstrip("0")   # As stored: a float sub-frame.
    bpy.ops.ed.undo_push(message="before a refused approved Key Focus Distance and Bake")
    # An edit no Undo step holds: only the runner's own restore point (made just before the script) keeps it, so a
    # recovery that reached any earlier step reads back differently.
    camera.data.dof.focus_distance = 12.5
    before = state_of(camera)
    result = _approved(code)
    camera = bpy.data.objects["Camera"]   # Undo reloaded Main: the objects are new.
    after = state_of(camera)
    error = result.get("error") or ""
    results["an_uncaught_late_refusal_is_restored_by_the_runner"] = {
        "result": {k: result.get(k) for k in ("operator", "returned", "script_error", "error", "main_data_restored",
                                              "rollback_scope", "rollback")},
        "before": before, "after": after,
        "ok": result.get("script_error") is True and "stays at frame %s:" % playhead in error and "within 0.01" in error
        and result.get("main_data_restored") is True and result.get("rollback_scope") == "MAIN_DATA"
        and str(result.get("rollback", "")).startswith(script_errors.RESTORED)
        and result["returned"] == ["CANCELLED"] and after == before and before["action"] is None
        and before["settings"][2] == 12.5 and camera.data.dof.use_autofocus}
    bpy.context.scene.frame_set(1)
    failed = {name: item for name, item in results.items() if not item["ok"]}
    check("approved_runner_keys_or_restores", not failed, failed or sorted(results))


def layers_that_do_not_play_are_refused():
    """Review r41 MUST 1 / r42-r43 SHOULD: a muted layer and a zero-influence layer, each on its own fresh camera (one
    case's outcome never feeds the next), with a stationary target at the camera's stored Focus Distance: every
    sampled distance equals the static value over the whole range with that case's layer disabled (checked), so no
    comparison of values could catch a bake into a layer that does not play. Each is refused by name before anything
    is staged; the key on that layer is as it was and autofocus still follows."""
    for name, mute, influence in (("muted_layer", True, 1.0), ("zero_influence_layer", False, 0.0)):
        scene, camera = _following_camera()
        data = camera.data
        followed = camera.evaluated_get(bpy.context.evaluated_depsgraph_get()).angelo_focus_distance
        data.dof.focus_distance = followed
        data.keyframe_insert("dof.focus_distance", frame=scene.frame_start)
        layer = data.animation_data.action.layers[0]
        layer.mute, layer.influence = mute, influence
        distances = []
        for frame in range(scene.frame_start, scene.frame_end + 1):
            scene.frame_set(frame)
            distances.append(camera.evaluated_get(bpy.context.evaluated_depsgraph_get()).angelo_focus_distance)
        scene.frame_set(scene.frame_start)
        check("stationary_target_samples_the_static_distance_" + name,
              all(close(distance, followed, 1e-5) for distance in distances), str(distances))

        def keys():   # Looked up afresh on the layer each time.
            animation = data.animation_data
            bag = animation.action.layers[0].strips[0].channelbag(animation.action_slot)
            found = bag.fcurves.find("dof.focus_distance") if bag is not None else None
            return [tuple(round(v, 6) for v in key.co) for key in found.keyframe_points] if found is not None else None
        before = keys()
        said = refused_bake(camera)
        check("refused_" + name, "a single animation layer that plays" in said and keys() == before
              and data.dof.use_autofocus, said)


if __name__ == "__main__":   # Blender's --python runs this file as __main__.
    autofocus.REPORT_NAME = "autofocus-bake.json"
    autofocus.run((bake_keys_the_rack, bake_samples_as_playback_shows, remapped_shot_bake,
                   two_rack_times_bake_their_own_rack, bake_refuses_what_it_cannot_reproduce,
                   bake_refuses_what_r11_found, published_into_the_cameras_own_action,
                   publication_into_a_bare_slot_leaves_nothing, image_sequence_reads_leave_the_file_as_it_was,
                   a_writer_reading_the_cameras_action_is_checked, staged_keys_stay_private,
                   destinations_that_change_or_hide_a_user, first_bakes_need_a_key,
                   key_and_bake_keys_where_playback_reads, first_keys_are_owned_and_undoable,
                   a_refused_bake_tags_nothing,
                   keys_beside_the_range_are_never_merged,
                   keys_stay_apart_and_scripted_bake_undoes, approved_runner_keys_or_restores,
                   layers_that_do_not_play_are_refused))
