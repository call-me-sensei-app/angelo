# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Camera Look's Take Off and the look's own marks, round-12 review cases (doc/angelo/camera_look.rst, "What the
look owns"; the companion of test_blender_look_owned_only, _copies and _review).

Background, no render. An edited lens record stays; a mark keyed through another datablock's Action stays; a
compositing group a duplicated effect shares keeps the look's node; an ownership entry of another type, and a group
property that was there before the look, stay; a ledger entry for a setting Camera Look never writes is not
restored. Negative control: 6434e7ca097. Writes look-owned-marks.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import bpy

from angelo_agent import look_card, look_nodes, look_spec, look_system  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-look-marks"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"phase": "start", "success": False, "checks": {}, "details": {}}


def check(name, passed, detail=""):
    REPORT["checks"][name] = bool(passed)
    REPORT["details"][name] = detail


def scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene_ = bpy.context.scene
    scene_.render.resolution_x, scene_.render.resolution_y = 64, 36
    return scene_


def add_camera(scene_, name, bokeh=(7, 1.3)):
    camera = bpy.data.objects.new(name, bpy.data.cameras.new(name))
    scene_.collection.objects.link(camera)
    scene_.camera = camera
    camera.data.lens, camera.data.dof.focus_distance = 40.0, 3.0
    camera.data.dof.aperture_blades, camera.data.dof.aperture_ratio = bokeh
    return camera


def bokeh(data):
    return (data.dof.aperture_blades, round(data.dof.aperture_ratio, 4))


def look_nodes_in(tree):
    return sorted((n.name, n.angelo_identifier) for n in tree.nodes if n.get(look_nodes.MARK)) if tree else []


def links_of(tree):
    return sorted((l.from_node.name, l.to_node.name, l.is_muted) for l in tree.links) if tree else []


def refused(call):
    try:
        call()
    except look_spec.LookError as error:
        return str(error)
    return ""


class Host:
    def window(self):
        return None

    def redraw(self):
        pass

    def close(self, why):
        pass


def r12_cases():
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_system.apply(scene_, camera, "VINTAGE", breathing=0.15)
    record = json.loads(camera.data[look_system.LENS_DRIVER])
    record["note"] = "theirs"   # The person's edit inside the record, its fields kept.
    edited = json.dumps(record)
    camera.data[look_system.LENS_DRIVER] = edited
    look_system.clear(scene_, camera)
    check("an_edited_lens_record_stays", camera.data.get(look_system.LENS_DRIVER) == edited, list(camera.data.keys()))
    scene_ = scene()
    first = add_camera(scene_, "First")
    look_system.apply(scene_, first, "VINTAGE", breathing=0.15)
    scene_.animation_data_create()   # Keyed through the scene's own Action, on a path into the camera.
    scene_.animation_data.action = bpy.data.actions.new("Scene Keys")
    curve = scene_.animation_data.action.fcurve_ensure_for_datablock(
        scene_, 'camera.data["%s"]' % look_system.BASE_LENS)
    curve.keyframe_points.insert(1.0, float(first.data[look_system.BASE_LENS]))
    look_system.clear(scene_, add_camera(scene_, "Second"))
    check("a_mark_keyed_through_another_datablock_stays", look_system.BASE_LENS in first.data,
          list(first.data.keys()))
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    group, _made = look_nodes.compositing_group(scene_)
    look_system.apply(scene_, camera, "VINTAGE")
    twin = scene_.compositor_effects.new("Twin")   # As Duplicate Scene Effect leaves it: the same group.
    twin.node_group = group
    receipt = look_system.clear(scene_, camera)
    check("a_group_a_duplicated_effect_shares_keeps_the_node", receipt.get("kept")
          and look_nodes.NODE_NAME in group.nodes, receipt)
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_system.apply(scene_, camera, "ANAMORPHIC")
    token = json.loads(scene_[look_system.STATE])["camera_token"]
    camera.data[look_system.OWNER][token] = 1   # The person's integer in place of the look's True.
    look_system.clear(scene_, camera)
    check("an_integer_ownership_entry_stays", type((camera.data.get(look_system.OWNER) or {}).get(token)) is int,
          list(camera.data.keys()))
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    camera.data[look_system.OWNER] = {}   # A group property that was there before the look.
    look_system.apply(scene_, camera, "ANAMORPHIC")
    look_system.clear(scene_, camera)
    check("a_group_property_that_was_there_stays", look_system.OWNER in camera.data, list(camera.data.keys()))
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_system.apply(scene_, camera, "ANAMORPHIC")
    record = json.loads(scene_[look_system.STATE])
    exposure = scene_.view_settings.exposure
    record["writes"]["view.exposure"] = {"was": exposure + 1.0, "wrote": exposure}   # Not a setting the look writes.
    scene_[look_system.STATE] = json.dumps(record)
    look_system.clear(scene_, camera)
    check("a_setting_the_look_never_writes_is_not_restored", scene_.view_settings.exposure == exposure,
          scene_.view_settings.exposure)


def r13_cases():
    """Codex round 13: a lens mark replaced by an integer of the same value stays; a mark an Action Constraint's
    channel names stays; a compositing group nested in another keeps the look's node; a library-overridable lens mark
    stays; a white-balance entry added to a 2.2.0 record is not restored."""
    scene_ = scene()
    first = add_camera(scene_, "First")
    look_system.apply(scene_, first, "VINTAGE", breathing=0.15)
    first.data[look_system.BASE_LENS] = int(first.data[look_system.BASE_LENS])   # Same value, the person's integer.
    look_system.clear(scene_, add_camera(scene_, "Second"))
    check("an_integer_lens_mark_stays", type(first.data.get(look_system.BASE_LENS)) is int, list(first.data.keys()))
    scene_ = scene()
    first = add_camera(scene_, "First")
    look_system.apply(scene_, first, "VINTAGE", breathing=0.15)
    action = bpy.data.actions.new("Constraint Keys")   # Used only by an Action Constraint, not assigned anywhere.
    slot = action.slots.new("OBJECT", "Reader")
    layer = action.layers.new("Layer")
    strip = layer.strips.new(type="KEYFRAME")
    bag = strip.channelbag(slot, ensure=True)
    bag.fcurves.new('parent.data["%s"]' % look_system.BASE_LENS).keyframe_points.insert(1.0, 40.0)
    look_system.clear(scene_, add_camera(scene_, "Second"))
    check("a_mark_an_action_channel_names_stays", look_system.BASE_LENS in first.data, list(first.data.keys()))
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    group, _made = look_nodes.compositing_group(scene_)
    look_system.apply(scene_, camera, "VINTAGE")
    holder = bpy.data.node_groups.new("Their Holder", "CompositorNodeTree")
    holder.nodes.new("CompositorNodeGroup").node_tree = group   # Nested in another group of theirs.
    receipt = look_system.clear(scene_, camera)
    check("a_nested_group_keeps_the_looks_node", receipt.get("kept") and look_nodes.NODE_NAME in group.nodes, receipt)
    scene_ = scene()
    first = add_camera(scene_, "First")
    look_system.apply(scene_, first, "VINTAGE", breathing=0.15)
    first.data.property_overridable_library_set('["%s"]' % look_system.BASE_LENS, True)
    look_system.clear(scene_, first)
    check("an_overridable_lens_mark_stays", look_system.BASE_LENS in first.data, list(first.data.keys()))
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_system.apply(scene_, camera, "NOIR")
    record = json.loads(scene_[look_system.STATE])
    temperature = scene_.view_settings.white_balance_temperature
    legacy = {"preset": "NOIR", "stages": record["stages"], "camera": "Camera", "breathing": 0.0,
              "aperture": [7, 0.0, 1.3], "white_balance": [False, 6500.0, 10.0],
              "writes": {"view.white_balance_temperature": {"was": temperature + 900.0, "wrote": temperature}}}
    scene_[look_system.STATE] = json.dumps(legacy)
    look_system.clear(scene_, camera)
    check("a_white_balance_entry_added_to_a_legacy_record_is_not_restored",
          scene_.view_settings.white_balance_temperature == temperature,
          scene_.view_settings.white_balance_temperature)


def r14_cases():
    """Codex round 14: each camera application has its own evidence (a later camera never makes an earlier one look
    like its own after a reload); a copied entry on the next camera is not rewritten; a lens mark with a description,
    and an overridable record, stay (breathing refuses over the record); a write entry the look could not have made is
    not restored."""
    scene_ = scene()
    first = add_camera(scene_, "First", )
    first.data.dof.aperture_blades = 6
    second = add_camera(scene_, "Second")
    second.data.dof.aperture_blades = 9
    reader = bpy.data.objects.new("Reader", None)
    scene_.collection.objects.link(reader)
    driver = reader.driver_add("location", 0).driver
    driver.use_self, driver.expression = True, "self.location[1]"   # Keeps the look's marks (a possible reader).
    look_system.apply(scene_, first, "VINTAGE")
    look_system.apply(scene_, second, "VINTAGE")
    bpy.data.objects.remove(second)
    bpy.data.cameras.remove(bpy.data.cameras["Second"])
    first.data.name = "Second"
    path = str(OUT / "look-owned-r14.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True)
    bpy.ops.wm.open_mainfile(filepath=path)
    first = bpy.data.objects["First"]
    look_system.clear(bpy.context.scene, first)
    check("a_later_cameras_evidence_never_names_an_earlier_one", first.data.dof.aperture_blades == 6,
          first.data.dof.aperture_blades)
    scene_ = scene()
    first = add_camera(scene_, "First")
    look_system.apply(scene_, first, "VINTAGE")
    second = bpy.data.objects.new("Second", first.data.copy())   # Its copied entry, edited by the person.
    scene_.collection.objects.link(second)
    copied = list(second.data[look_system.OWNER].keys())[0]
    second.data[look_system.OWNER][copied] = "their note"
    refused(lambda: look_system.apply(scene_, second, "VINTAGE"))   # Refused (its copied ledger), or applied.
    check("a_copied_entry_on_the_next_camera_is_not_rewritten",
          second.data[look_system.OWNER][copied] == "their note", copied)
    scene_ = scene()
    first = add_camera(scene_, "First")
    look_system.apply(scene_, first, "VINTAGE", breathing=0.15)
    first.data.id_properties_ui(look_system.BASE_LENS).update(description="their calibration")
    look_system.clear(scene_, add_camera(scene_, "Second"))
    check("a_lens_mark_with_a_description_stays", look_system.BASE_LENS in first.data, list(first.data.keys()))
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_system.apply(scene_, camera, "VINTAGE", breathing=0.15)
    camera.data.property_overridable_library_set('["%s"]' % look_system.LENS_DRIVER, True)
    record = camera.data[look_system.LENS_DRIVER]
    said = refused(lambda: look_system.apply(scene_, camera, "VINTAGE", breathing=0.3))
    check("breathing_refuses_over_an_overridable_record", said and camera.data[look_system.LENS_DRIVER] == record,
          said)
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_system.apply(scene_, camera, "CLEAN", camera_values={"aperture_blades": 3})
    camera.data.dof.aperture_rotation = 0.4   # The person's rotation, then an entry the look never wrote.
    rotation = camera.data.dof.aperture_rotation
    record = json.loads(scene_[look_system.STATE])
    record["writes"]["dof.aperture_rotation"] = {"was": 0.0, "wrote": rotation}
    scene_[look_system.STATE] = json.dumps(record)
    look_system.clear(scene_, camera)
    check("a_write_the_look_could_not_have_made_is_not_restored", camera.data.dof.aperture_rotation == rotation,
          camera.data.dof.aperture_rotation)   # An edited ledger no longer matches its copy: nothing is put back.


def r15_cases():
    """Codex round 15: a lens mark whose Default the person set stays; an edited ledger restores nothing (its copy on
    the camera no longer matches); breathing refuses to rewrite marks a driver may read; a link the person rebuilt
    is not re-muted."""
    scene_ = scene()
    first = add_camera(scene_, "First")
    look_system.apply(scene_, first, "VINTAGE", breathing=0.15)
    first.data.id_properties_ui(look_system.BASE_LENS).update(default=35.0)
    look_system.clear(scene_, add_camera(scene_, "Second"))
    check("a_lens_mark_with_their_default_stays", look_system.BASE_LENS in first.data
          and first.data.id_properties_ui(look_system.BASE_LENS).as_dict().get("default") == 35.0,
          list(first.data.keys()))
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_system.apply(scene_, camera, "CLEAN", camera_values={"aperture_blades": 7})
    record = json.loads(scene_[look_system.STATE])
    record["writes"]["dof.aperture_blades"]["was"] = 8   # The ledger edited; its copy on the camera is not.
    scene_[look_system.STATE] = json.dumps(record)
    look_system.clear(scene_, camera)
    check("an_edited_ledger_restores_nothing", camera.data.dof.aperture_blades == 7, camera.data.dof.aperture_blades)
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_system.apply(scene_, camera, "VINTAGE", breathing=0.15)
    reader = camera.data.driver_add("clip_end")
    reader.driver.use_self, reader.driver.expression = True, "self.clip_start * 1000"
    text = camera.data[look_system.LENS_DRIVER]
    said = refused(lambda: look_system.apply(scene_, camera, "VINTAGE", breathing=0.3))
    check("breathing_refuses_to_rewrite_marks_a_driver_may_read", said
          and camera.data[look_system.LENS_DRIVER] == text, said)
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    group, _made = look_nodes.compositing_group(scene_)
    look_nodes.output_of(group).inputs[0].links[0].is_muted = True
    look_system.apply(scene_, camera, "VINTAGE")
    node = next(n for n in group.nodes if n.get(look_nodes.MARK))
    output = look_nodes.output_of(group)
    group.links.remove(node.outputs["Image"].links[0])
    group.links.new(node.outputs["Image"], output.inputs[0])   # The person rebuilt the link.
    look_system.clear(scene_, camera)
    live = output.inputs[0].links and not output.inputs[0].links[0].is_muted
    check("a_rebuilt_link_is_reconnected_live", live, [l.is_muted for l in output.inputs[0].links])


def r16_cases():
    """Codex round 16: a ledger copy a driver reads is not rewritten by a reapply; a key holding the person's empty
    pointer is not replaced; Take Off from another camera leaves the look camera's lens driver (a copy of the look's
    is indistinguishable from it)."""
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_system.apply(scene_, camera, "CLEAN", camera_values={"aperture_blades": 5})
    reader = camera.data.driver_add("clip_end")
    var = reader.driver.variables.new()
    var.type = "SINGLE_PROP"
    var.targets[0].id_type, var.targets[0].id = "CAMERA", camera.data
    var.targets[0].data_path = '["angelo_look_writes"]'
    text = camera.data["angelo_look_writes"]
    said = refused(lambda: look_system.apply(scene_, camera, "CLEAN", camera_values={"aperture_blades": 9}))
    check("a_ledger_copy_a_driver_reads_is_not_rewritten", said and camera.data["angelo_look_writes"] == text, said)
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    camera.data["angelo_look_writes"] = None   # The person's empty datablock pointer.
    said = refused(lambda: look_system.apply(scene_, camera, "VINTAGE"))
    check("a_key_holding_their_empty_pointer_is_not_replaced", said and "angelo_look_writes" in camera.data
          and camera.data["angelo_look_writes"] is None, said)
    scene_ = scene()
    first = add_camera(scene_, "First")
    look_system.apply(scene_, first, "VINTAGE", breathing=0.15)
    curve = first.data.animation_data.drivers.find("lens")
    copy = first.data.animation_data.drivers.from_existing(src_driver=curve)   # The person's copy of the driver,
    first.data.animation_data.drivers.remove(curve)                              # then the original goes.
    copy_path = copy.data_path
    look_system.clear(scene_, add_camera(scene_, "Second"))
    check("take_off_from_another_camera_leaves_its_lens_driver", first.data.animation_data.drivers.find(copy_path)
          is not None, [c.data_path for c in first.data.animation_data.drivers])


def r17_scene_key():
    """Codex round 17: the scene's record key holding the person's empty pointer is not replaced."""
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    scene_[look_system.STATE] = None   # The person's empty datablock pointer, at the look's record key.
    said = refused(lambda: look_system.apply(scene_, camera, "VINTAGE"))
    check("a_scene_key_holding_their_empty_pointer_is_not_replaced", said and look_system.STATE in scene_
          and scene_[look_system.STATE] is None, said)


def r17_copied_record():
    """Codex round 17: a copied record the person gave a description stays."""
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_system.apply(scene_, camera, "VINTAGE")
    other = bpy.data.scenes.new("Copy")
    other[look_system.STATE] = scene_[look_system.STATE]   # A copied record, which they then described.
    other.id_properties_ui(look_system.STATE).update(description="their note")
    other_camera = add_camera(other, "Other")
    refused(lambda: look_system.apply(other, other_camera, "NOIR"))
    kept = look_system.STATE in other and other.id_properties_ui(look_system.STATE).as_dict().get("description")
    check("a_copied_record_they_described_stays", kept == "their note", kept)


def r17_muted_keys():
    """Codex round 17: a setting with the person's muted keys keeps its value at Take Off."""
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_system.apply(scene_, camera, "CLEAN", camera_values={"aperture_ratio": 1.8})
    wrote = camera.data.dof.aperture_ratio
    camera.data.dof.keyframe_insert("aperture_ratio")   # Their channel on that setting, then muted.
    from bpy_extras import anim_utils
    animation = camera.data.animation_data
    bag = anim_utils.action_get_channelbag_for_slot(animation.action, animation.action_slot)
    for curve in bag.fcurves:
        curve.mute = True
    look_system.clear(scene_, camera)
    check("a_setting_with_their_muted_keys_keeps_its_value", camera.data.dof.aperture_ratio == wrote,
          (camera.data.dof.aperture_ratio, wrote))


def r17_owner_group():
    """Codex round 17: an ownership group a driver reads is never written into."""
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    camera.data[look_system.OWNER] = {"theirs": 1}   # Their own group at the look's key, which a driver reads.
    reader = camera.data.driver_add("clip_end")
    var = reader.driver.variables.new()
    var.type = "SINGLE_PROP"
    var.targets[0].id_type, var.targets[0].id = "CAMERA", camera.data
    var.targets[0].data_path = '["%s"]["theirs"]' % look_system.OWNER
    said = refused(lambda: look_system.apply(scene_, camera, "VINTAGE"))
    keys = sorted(camera.data[look_system.OWNER].keys())
    check("an_ownership_group_a_driver_reads_is_not_written_into", said and keys == ["theirs"], {"said": said,
                                                                                               "keys": keys})


def r19_renamed_data_after_reload():
    """Codex round 19: the look camera's data renamed, the file saved and reopened: Take Off with that camera takes the
    look off (the one camera data holding the look's token is its camera, whatever its name)."""
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_system.apply(scene_, camera, "VINTAGE")
    camera.data.name = "Shot Camera"
    path = str(OUT / "renamed-data.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path)
    scene_ = bpy.context.scene
    camera = scene_.camera
    receipt = look_system.clear(scene_, camera)
    left = look_nodes_in(scene_.compositing_node_group)
    check("take_off_after_renaming_the_camera_data_and_reopening", receipt.get("cleared") and not left
          and look_system.STATE not in scene_ and bokeh(camera.data) == (7, 1.3),
          {"receipt": receipt, "nodes": left, "bokeh": bokeh(camera.data)})


def _card_says(receipt):
    """The text the card's result shows for a Take Off ``receipt`` (its heading, as drawn), and the operator's
    report line."""
    card = look_card.LookCard("Camera", 5.6, "VINTAGE")
    card.phase, card.receipt = "done", receipt
    from angelo_agent import chat_view   # The card view's measuring and wrapping (blf), as drawn.
    built = card._result(chat_view, 1.0, 1200, None)
    return " ".join(" ".join(item[1] for item in built.items if item[0] == "text").split())


def r20_take_off_says_what_it_kept():
    """Orchestrator, after Codex round 19: whenever Take Off keeps something, the card and the operator say what and
    why, never "No look on" while the look is still there. Two cameras holding the look after a reload: the reason
    shows and nothing changes."""
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_system.apply(scene_, camera, "VINTAGE")
    copy = bpy.data.objects.new("Copy", camera.data.copy())   # A duplicate of the camera data: two token holders.
    scene_.collection.objects.link(copy)
    path = str(OUT / "two-holders.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path)
    scene_ = bpy.context.scene
    camera = bpy.data.objects["Camera"]
    before = (bokeh(camera.data), bokeh(bpy.data.objects["Copy"].data), scene_[look_system.STATE],
              look_nodes_in(scene_.compositing_node_group))
    receipt = look_system.clear(scene_, camera)
    after = (bokeh(camera.data), bokeh(bpy.data.objects["Copy"].data), scene_.get(look_system.STATE),
             look_nodes_in(scene_.compositing_node_group))
    said, line = _card_says(receipt), look_card.kept_line(receipt)
    check("two_holders_after_a_reload_say_why_and_change_nothing", receipt.get("cleared") is False
          and before == after and line and "more than one camera" in said and "No look" not in said,
          {"receipt": receipt, "said": said, "changed": before != after})
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_system.apply(scene_, camera, "VINTAGE")
    receipt = look_system.clear(scene_, None)
    said = _card_says(receipt)
    check("take_off_without_a_camera_says_it_needs_one", "needs a camera" in said and "No look" not in said,
          {"receipt": receipt, "said": said})
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_system.apply(scene_, camera, "VINTAGE")
    node = next(n for n in scene_.compositing_node_group.nodes if n.get(look_nodes.MARK))
    node["their_note"] = "keep"   # The person's own property on the look's node: Take Off keeps the node.
    receipt = look_system.clear(scene_, camera)
    said = _card_says(receipt)
    check("a_kept_node_is_named_with_the_reason", node.name in said and "your edits" in said
          and "No look" not in said, {"receipt": receipt, "said": said})
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_system.apply(scene_, camera, "VINTAGE")
    receipt = look_system.clear(scene_, camera)
    said = _card_says(receipt)
    check("a_whole_take_off_still_says_no_look", look_card.kept_line(receipt) is None and said.startswith("No look on"),
          {"receipt": receipt, "said": said})


def reapply_in_a_rigged_file():
    """A file with an unrelated Python-expression driver (common in rigs): Apply, Take Off and Apply again succeed,
    with and without breathing. The look takes back its own marks that Take Off kept for a possible reader."""
    for breathing in (0.0, 0.15):
        scene_ = scene()
        camera = add_camera(scene_, "Camera")
        rig = bpy.data.objects.new("Rig", None)
        scene_.collection.objects.link(rig)
        driver = rig.driver_add("location", 0).driver
        driver.expression = "len(str(frame)) * 0"   # Not a simple expression: a Python driver, reading nothing of the look.
        look_system.apply(scene_, camera, "VINTAGE", breathing=breathing)
        look_system.apply(scene_, camera, "CLEAN")
        kept = sorted(k for k in camera.data.keys() if k.startswith("angelo_look"))
        said = refused(lambda: look_system.apply(scene_, camera, "NOIR", breathing=breathing))
        again = look_system.STATE in scene_ and json.loads(scene_[look_system.STATE]).get("preset") == "NOIR"
        check("apply_take_off_apply_in_a_rigged_file_%s" % ("breathing" if breathing else "plain"),
              not said and again, {"said": said, "kept_after_take_off": kept, "python": not driver.is_simple_expression})


def main():
    try:
        for phase in (r12_cases, r13_cases, r14_cases, r15_cases, r16_cases, r17_scene_key, r17_copied_record,
                      r17_muted_keys, r17_owner_group, r19_renamed_data_after_reload,
                      r20_take_off_says_what_it_kept, reapply_in_a_rigged_file):
            REPORT["phase"] = phase.__name__
            try:
                phase()
            except Exception:
                check("%s_ran" % phase.__name__, False, traceback.format_exc())
        REPORT["phase"] = "complete"
        REPORT["failed_checks"] = [name for name, passed in REPORT["checks"].items() if not passed]
        REPORT["success"] = bool(REPORT["checks"]) and not REPORT["failed_checks"]
    except Exception:
        REPORT["error"] = traceback.format_exc()
    (OUT / "look-owned-marks.json").write_text(json.dumps(REPORT, indent=1, default=str), encoding="utf-8")
    print("ANGELO_LOOK_MARKS", "PASS" if REPORT["success"] else "FAIL", REPORT.get("failed_checks"))
    sys.exit(0 if REPORT["success"] else 1)


main()
