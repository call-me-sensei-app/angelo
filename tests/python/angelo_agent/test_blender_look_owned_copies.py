# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Camera Look's Take Off through Blender's copies, effects and edits (doc/angelo/camera_look.rst, "What the look
owns"; the companion of test_blender_look_owned_only).

Background, no render. Each case first proves the look took effect, then that Take Off undid exactly the look's
writes and left everything else (raw node identifiers, links, curves and settings):

* camera data duplicated and the original deleted: Take Off writes to no camera;
* a scene made with Copy Settings carries the record: Take Off there leaves the original scene's look on;
* another compositor effect made active holding a copy of the look's compositing group: Take Off reaches only the
  active group, where the copy is the person's: both are left;
* the compositing group and effect a look made on a scene with none stay, passing the picture (a stated limit);
* an edit inside the look's own node group keeps that node on Take Off and refuses a reapply;
* a muted link into the compositing output comes back muted, the output where it was;
* a compositing output with no real input refuses before any change;
* with every camera deleted, the card's Take Off changes nothing (as before this fix: Take Off is a camera's);
* wiring into the look's node keeps it; a breathing driver retargeted to a new focus object is the person's; after a
  reload a surviving copy that is not the camera given is not written; a node too long for the removal prefix stays;
* after a reload, a duplicate of the look's camera data with the original's name: neither is written;
* a 2.2.0 record copied by Copy Settings: Take Off in the copy touches no camera;
* angelo.camera_look with Clean and stage arguments and no camera: refused, as on the base;
* a renamed focus object, a reapply through another object sharing the camera data, and a link the person added
  from the look's node (kept).

Negative control: 6434e7ca097 fails the cases it can run (it has none of the records). Writes
look-owned-copies.json under ANGELO_QA_DIR.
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

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-look-copies"))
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


def duplicated_camera_data():
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_system.apply(scene_, camera, "ANAMORPHIC")
    applied = bokeh(camera.data)
    copy = camera.data.copy()   # Blender copies the look's custom properties with it.
    other = bpy.data.objects.new("Other", copy)
    scene_.collection.objects.link(other)
    bpy.data.objects.remove(camera)
    bpy.data.cameras.remove(bpy.data.cameras["Camera"])
    copy.name = "Camera"   # Even with the original's name.
    look_system.clear(scene_, other)
    check("a_duplicate_of_the_looks_camera_is_not_written", applied != (7, 1.3) and bokeh(copy) == applied
          and look_system.STATE not in scene_, {"applied": applied, "copy": bokeh(copy)})


def copy_settings_scene():
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_system.apply(scene_, camera, "ANAMORPHIC", breathing=0.15)
    record = scene_[look_system.STATE]
    drivers = len(camera.data.animation_data.drivers)
    bpy.ops.scene.new(type="EMPTY")   # Copy Settings: Blender copies the scene's properties, the record too.
    copied = bpy.context.scene
    other = add_camera(copied, "Other", (5, 1.1))
    carried = look_system.STATE in copied
    look_system.clear(copied, other)
    check("take_off_in_a_copy_settings_scene_leaves_the_original", carried and scene_.get(look_system.STATE) == record
          and len(camera.data.animation_data.drivers) == drivers == 1 and bokeh(other.data) == (5, 1.1)
          and bokeh(camera.data) != (7, 1.3) and look_system.STATE not in copied,
          {"carried": carried, "original": look_system.STATE in scene_, "other": bokeh(other.data)})


def effects_and_copies():
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    group, _made = look_nodes.compositing_group(scene_)   # The person's compositor and effect.
    look_system.apply(scene_, camera, "VINTAGE")
    ours = look_nodes_in(group)
    copy = group.copy()   # A copy of the look's compositing group: the person's.
    effect = scene_.compositor_effects.new("Other")   # Another effect, made active, holding the copy.
    scene_.compositor_effects.active = effect
    scene_.compositing_node_group = copy
    copied = look_nodes_in(copy)
    look_system.clear(scene_, camera)
    # Take Off reaches only the active group, as before this fix: the look's node stays in its own (inactive) group,
    # and the person's copy of it, now active, is not the look's: both are left (a stray look node, never a loss).
    check("take_off_leaves_an_inactive_group_and_the_persons_copy", len(ours) == 1 and look_nodes_in(group) == ours
          and look_nodes_in(copy) == copied and len(copied) == 1,
          {"ours": ours, "left_in_ours": look_nodes_in(group), "copy": look_nodes_in(copy)})
    fresh = scene()
    camera = add_camera(fresh, "Camera")
    effects = len(fresh.compositor_effects)
    look_system.apply(fresh, camera, "VINTAGE")
    made = (len(fresh.compositor_effects), fresh.compositing_node_group is not None)
    look_system.clear(fresh, camera)
    effect = fresh.compositor_effects[0] if len(fresh.compositor_effects) else None
    check("take_off_leaves_the_effect_and_group_it_made", effects == 0 and made == (1, True)   # A stated limit.
          and len(fresh.compositor_effects) == 1 and effect.node_group is not None
          and not look_nodes_in(effect.node_group), {"before": effects, "made": made})


def edits_inside_the_looks_group():
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_nodes.compositing_group(scene_)
    look_system.apply(scene_, camera, "VINTAGE")
    node = next(n for n in scene_.compositing_node_group.nodes if n.get(look_nodes.MARK))
    their = node.node_tree.nodes.new("CompositorNodeBlur")   # The person's grade inside the look's group.
    their.name = "Their Grade"
    said = refused(lambda: look_system.apply(scene_, camera, "NOIR"))
    receipt = look_system.clear(scene_, camera)
    check("an_edited_look_group_is_kept", said and receipt.get("kept") and node.name in scene_.compositing_node_group.nodes
          and "Their Grade" in node.node_tree.nodes, {"said": said, "receipt": receipt})


def output_link_restored():
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    group, _made = look_nodes.compositing_group(scene_)
    output = look_nodes.output_of(group)
    output.inputs[0].links[0].is_muted = True   # The person's muted link.
    before, place = links_of(group), output.location.x
    look_system.apply(scene_, camera, "VINTAGE")
    during = links_of(group)
    look_system.clear(scene_, camera)
    after = [(a, b_, False) for a, b_, _m in before]   # Reconnected live, as before this fix (a stated limit).
    check("the_output_link_comes_back_live", during != before and links_of(group) == after,
          {"before": before, "during": during, "after": links_of(group), "moved": output.location.x - place})


def output_without_input_refused():
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    group = bpy.data.node_groups.new("Bare", "CompositorNodeTree")   # An output with only Blender's extend socket.
    group.nodes.new("NodeGroupOutput")
    scene_.compositing_node_group = group
    before = (bokeh(camera.data), len(group.nodes), scene_.view_settings.use_white_balance)
    said = refused(lambda: look_system.apply(scene_, camera, "WARM_PORTRAIT", breathing=0.15))
    after = (bokeh(camera.data), len(group.nodes), scene_.view_settings.use_white_balance)
    check("an_output_without_an_input_refuses_before_any_change", said and before == after
          and not (camera.data.animation_data and camera.data.animation_data.drivers)
          and look_system.STATE not in scene_, {"said": said, "before": before, "after": after})


def take_off_with_every_camera_deleted():
    """With every camera deleted, Take Off is refused as before this fix (it is a camera's): nothing changes, and the
    look stays for a Take Off with a camera."""
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_nodes.compositing_group(scene_)
    look_system.apply(scene_, camera, "WARM_PORTRAIT")
    on = (scene_.view_settings.use_white_balance, len(look_nodes_in(scene_.compositing_node_group)))
    bpy.data.objects.remove(camera)
    card = look_card.LookCard(None, applied="WARM_PORTRAIT")   # As the card opens with no camera left.
    try:
        card.act("take_off", None, Host())
    except Exception:   # undo_push without a window.
        pass
    check("take_off_without_a_camera_changes_nothing", on == (True, 1) and scene_.view_settings.use_white_balance
          and len(look_nodes_in(scene_.compositing_node_group)) == 1 and look_system.STATE in scene_,
          {"on": on, "receipt": card.receipt, "error": card.error})


def r4_cases():
    """Codex round 4: wiring into the node's other inputs keeps it; a breathing driver retargeted to a new focus object
    is the person's; after a reload a surviving copy that is not the camera given is not written; a node whose name
    is too long for Blender's removal prefix is left."""
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    group, _made = look_nodes.compositing_group(scene_)
    look_system.apply(scene_, camera, "VINTAGE")
    node = next(n for n in group.nodes if n.get(look_nodes.MARK))
    node.inputs["Frame"].driver_remove("default_value")
    value = group.nodes.new("ShaderNodeValue")
    group.links.new(value.outputs[0], node.inputs["Frame"])   # The person's own link into the look's node.
    receipt = look_system.clear(scene_, camera)
    check("a_link_into_the_looks_node_keeps_it", receipt.get("kept") and node.name in group.nodes
          and node.inputs["Frame"].is_linked, receipt)
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    first, second = (bpy.data.objects.new(n, None) for n in ("First Focus", "Second Focus"))
    for focus in (first, second):
        scene_.collection.objects.link(focus)
    camera.data.dof.focus_object = first
    look_system.apply(scene_, camera, "VINTAGE", breathing=0.15)
    camera.data.dof.focus_object = second
    camera.data.animation_data.drivers.find("lens").driver.variables[0].targets[1].id = second   # Retargeted.
    look_system.clear(scene_, camera)
    check("a_breathing_driver_retargeted_to_a_new_focus_is_kept", len(camera.data.animation_data.drivers) == 1,
          len(camera.data.animation_data.drivers))
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_system.apply(scene_, camera, "ANAMORPHIC")
    applied = bokeh(camera.data)
    holder = bpy.data.objects.new("Holder", camera.data.copy())   # The copy survives; the original goes.
    scene_.collection.objects.link(holder)
    bpy.data.objects.remove(camera)
    bpy.data.cameras.remove(bpy.data.cameras["Camera"])
    add_camera(scene_, "Other", (5, 1.1))
    path = str(OUT / "look-owned-r4.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True)
    bpy.ops.wm.open_mainfile(filepath=path)
    scene_ = bpy.context.scene
    look_system.clear(scene_, bpy.data.objects["Other"])
    check("after_a_reload_only_the_camera_given_is_written", applied != (7, 1.3)
          and bokeh(bpy.data.objects["Holder"].data) == applied and bokeh(bpy.data.objects["Other"].data) == (5, 1.1),
          bokeh(bpy.data.objects["Holder"].data))
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    group, _made = look_nodes.compositing_group(scene_)
    look_system.apply(scene_, camera, "VINTAGE")
    node = next(n for n in group.nodes if n.get(look_nodes.MARK))
    node.name = '"' * 60   # Escaped, each quote takes two bytes: its removal prefix would not fit Blender's buffer.
    look_system.clear(scene_, camera)
    check("a_node_too_long_for_the_removal_prefix_is_left", node.name in group.nodes, [n.name for n in group.nodes])


def r5_cases():
    """Codex round 5: a camera switch reuses the look's node (the output stays where it is); a driver of the person's
    reading the look's focal-length mark keeps the mark; white balance goes back whole or not at all; a camera-only
    look after a compositor look in another effect is taken off after a reload."""
    scene_ = scene()
    first = add_camera(scene_, "First")
    group, _made = look_nodes.compositing_group(scene_)
    look_system.apply(scene_, first, "VINTAGE")
    output = look_nodes.output_of(group)
    place, nodes = output.location.x, look_nodes_in(group)
    second = add_camera(scene_, "Second")
    look_system.apply(scene_, second, "NOIR")
    check("a_camera_switch_reuses_the_looks_node", output.location.x == place and look_nodes_in(group) == nodes,
          {"moved": output.location.x - place, "before": nodes, "after": look_nodes_in(group)})
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_system.apply(scene_, camera, "VINTAGE", breathing=0.15)
    curve = camera.data.animation_data.drivers.find("lens")
    var = curve.driver.variables.new()   # The person's edit: their driver now also reads the look's mark.
    var.name, var.type = "base", "SINGLE_PROP"
    var.targets[0].id_type, var.targets[0].id, var.targets[0].data_path = "CAMERA", camera.data, \
        '["%s"]' % look_system.BASE_LENS
    look_system.clear(scene_, camera)
    check("a_persons_driver_keeps_the_mark_it_reads", len(camera.data.animation_data.drivers) == 1
          and look_system.BASE_LENS in camera.data, list(camera.data.keys()))
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    scene_.view_settings.use_white_balance = False
    look_system.apply(scene_, camera, "WARM_PORTRAIT")
    on = scene_.view_settings.use_white_balance
    scene_.view_settings.white_balance_temperature += 250.0   # The person's correction on the look's balance.
    look_system.clear(scene_, camera)
    check("white_balance_goes_back_whole_or_not_at_all", on and scene_.view_settings.use_white_balance,
          "switched off")
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_nodes.compositing_group(scene_)
    look_system.apply(scene_, camera, "VINTAGE")
    other = scene_.compositor_effects.new("Other")
    scene_.compositor_effects.active = other
    scene_.compositing_node_group = bpy.data.node_groups.new("Theirs", "CompositorNodeTree")
    look_system.apply(scene_, camera, "CLEAN", camera_values={"aperture_blades": 3})
    path = str(OUT / "look-owned-r5.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True)
    bpy.ops.wm.open_mainfile(filepath=path)
    scene_ = bpy.context.scene
    camera = bpy.data.objects["Camera"]
    look_system.clear(scene_, camera)
    check("a_camera_only_look_comes_off_after_a_reload", bokeh(camera.data) == (7, 1.3)
          and look_system.STATE not in scene_, bokeh(camera.data))


def reloaded_copies_are_ambiguous():
    """After a reload, a duplicate of the look's camera data given the original's name cannot be told from it:
    Take Off writes neither."""
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_system.apply(scene_, camera, "ANAMORPHIC")
    applied = bokeh(camera.data)
    copy = camera.data.copy()
    camera.data.name, copy.name = "Original", "Camera"
    holder = bpy.data.objects.new("Holder", copy)
    scene_.collection.objects.link(holder)
    path = str(OUT / "look-owned-copies.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True)
    bpy.ops.wm.open_mainfile(filepath=path)
    scene_ = bpy.context.scene
    look_system.clear(scene_, bpy.data.objects["Camera"])
    check("after_a_reload_two_holders_are_both_left", applied != (7, 1.3)
          and bokeh(bpy.data.cameras["Original"]) == applied and bokeh(bpy.data.cameras["Camera"]) == applied,
          {"original": bokeh(bpy.data.cameras["Original"]), "copy": bokeh(bpy.data.cameras["Camera"])})


def legacy_copy_settings():
    """A 2.2.0 record copied by Copy Settings: Take Off in the copy leaves the original scene's camera and record."""
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_system.apply(scene_, camera, "ANAMORPHIC")
    camera.data.pop(look_system.OWNER)
    legacy = json.dumps({"preset": "ANAMORPHIC", "stages": json.loads(scene_[look_system.STATE])["stages"],
                         "camera": "Camera", "breathing": 0.0, "aperture": [7, 0.0, 1.3]})
    scene_[look_system.STATE] = legacy
    applied = bokeh(camera.data)
    bpy.ops.scene.new(type="EMPTY")
    copied = bpy.context.scene
    other = add_camera(copied, "Other", (5, 1.1))
    look_system.clear(copied, other)
    check("a_copied_legacy_record_touches_no_camera", bokeh(camera.data) == applied != (7, 1.3)
          and bokeh(other.data) == (5, 1.1) and scene_.get(look_system.STATE) == legacy,
          {"original": bokeh(camera.data), "other": bokeh(other.data)})


def operator_clean_with_arguments():
    """angelo.camera_look with Clean and stage arguments, with no camera: refused as before, the look stays."""
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_system.apply(scene_, camera, "VINTAGE")
    record = scene_[look_system.STATE]
    bpy.data.objects.remove(camera)
    if not hasattr(bpy.types, "ANGELO_OT_camera_look"):
        from angelo_agent import look_ui
        look_ui.register()   # The add-on is not enabled in a factory-startup background run.
    try:
        result = bpy.ops.angelo.camera_look("EXEC_DEFAULT", preset="CLEAN", stages=json.dumps({"grain": {"amount": 0.1}}))
    except RuntimeError as error:
        result = str(error)
    check("clean_with_arguments_and_no_camera_refuses", result != {"FINISHED"}
          and scene_.get(look_system.STATE) == record, str(result)[:200])


def focus_and_wiring():
    """Breathing through a focus object: renamed, still the look's. A link the person added from the look's node:
    the node is kept. Reapplied through another object sharing the camera data: the look's driver is still its."""
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    focus = bpy.data.objects.new("Focus", None)
    scene_.collection.objects.link(focus)
    camera.data.dof.focus_object = focus
    look_system.apply(scene_, camera, "VINTAGE", breathing=0.15)
    had = bool(camera.data.animation_data and camera.data.animation_data.drivers)
    focus.name = "Focus Renamed"
    look_system.clear(scene_, camera)
    check("a_renamed_focus_object_keeps_the_driver_the_looks", had and not camera.data.animation_data.drivers
          and camera.data.lens == 40.0, {"had": had, "left": len(camera.data.animation_data.drivers)})
    twin = bpy.data.objects.new("Twin", camera.data)   # Another object sharing the camera data.
    scene_.collection.objects.link(twin)
    look_system.apply(scene_, camera, "VINTAGE", breathing=0.15)
    look_system.apply(scene_, twin, "VINTAGE")   # Breathing off, through the twin.
    check("breathing_off_through_a_shared_data_object_removes_the_looks_driver",
          not camera.data.animation_data.drivers and look_system.BASE_LENS not in camera.data,
          len(camera.data.animation_data.drivers))
    look_system.clear(scene_, twin)
    group, _made = look_nodes.compositing_group(scene_)
    look_system.apply(scene_, camera, "NOIR")
    node = next(n for n in group.nodes if n.get(look_nodes.MARK))
    viewer = group.nodes.new("CompositorNodeViewer")
    group.links.new(node.outputs["Image"], viewer.inputs[0])   # The person's own link from the look's node.
    receipt = look_system.clear(scene_, camera)
    check("a_look_node_the_person_wired_is_kept", receipt.get("kept") and node.name in group.nodes
          and viewer.inputs[0].links and viewer.inputs[0].links[0].from_node == node, receipt)


def main():
    try:
        for phase in (duplicated_camera_data, copy_settings_scene, effects_and_copies, edits_inside_the_looks_group,
                      output_link_restored, output_without_input_refused, take_off_with_every_camera_deleted,
                      r4_cases, r5_cases, reloaded_copies_are_ambiguous, legacy_copy_settings,
                      operator_clean_with_arguments, focus_and_wiring):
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
    (OUT / "look-owned-copies.json").write_text(json.dumps(REPORT, indent=1, default=str), encoding="utf-8")
    print("ANGELO_LOOK_COPIES", "PASS" if REPORT["success"] else "FAIL", REPORT.get("failed_checks"))
    sys.exit(0 if REPORT["success"] else 1)


main()
