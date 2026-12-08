# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Camera Look removes and replaces only what it made (doc/angelo/camera_look.rst, "What the look owns").

Background, no render. A person's own pieces sit where the look writes: a scripted driver on the camera's focal
length (one variable reading a custom property, so it is unlike the look's breathing driver), a compositor group node
of theirs named exactly as the look names its node (``look_nodes.NODE_NAME``) with their own node group, and their
own bokeh. Each case compares the person's pieces before and after:

* Take Off with no look on (the card's button and ``look_system.apply("CLEAN")``) changes nothing at all;
* a look applied and taken off, with Focus Breathing off and then on, removes the look's node, group and breathing
  driver and keeps the person's driver, node and group;
* breathing over the person's driver refuses before any change;
* a breathing driver the person edited is theirs; one from a file saved before the look marked its pieces (no
  ``LENS_DRIVER``, no ``look_nodes.MARK``) is still recognised and taken off;
* a look moved to another camera puts the first camera's bokeh back, and once its camera is deleted Take Off
  leaves every other camera's bokeh alone;
* the look's camera is found by identity: renamed (object and data), or with another camera now the scene's and the
  card reopened on it, Take Off puts the look's camera back and leaves the other alone;
* Show in the camera view: Take Off leaves every 3D view as it is (a stated limit: a view has no identity Blender
  keeps).
* the person's edits of the look's own pieces are theirs: a retargeted breathing driver, a setting changed since the
  look wrote it (or one it never wrote), a duplicate of its node (Blender copies the mark), keys on its node;
* refused before any change: a look on camera data another scene's look holds, and a compositor with no output;
* the compositing group a look made stays, passing the picture (a stated limit), and the marks survive saving and
  reopening the file.

Negative control: on 6434e7ca097 (before the fix) the first case fails, since Take Off removed every focal-length
driver by its data path; phases reading the new marks cannot run there. Writes look-owned-only.json
under ANGELO_QA_DIR.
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

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-look-owned"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"phase": "start", "success": False, "checks": {}, "details": {}}
ARTIST_EXPRESSION = "zoom * 2 + 10"   # The person's driver: Focal Length from a custom property, nothing like breathing.


def check(name, passed, detail=""):
    REPORT["checks"][name] = bool(passed)
    REPORT["details"][name] = detail


def scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene_ = bpy.context.scene
    scene_.render.resolution_x, scene_.render.resolution_y = 64, 36
    return scene_


def add_camera(scene_, name):
    camera = bpy.data.objects.new(name, bpy.data.cameras.new(name))
    scene_.collection.objects.link(camera)
    scene_.camera = camera
    camera.data.lens = 40.0
    camera.data.dof.focus_distance = 3.0
    camera.data.dof.aperture_blades, camera.data.dof.aperture_ratio = 7, 1.3
    return camera


def artist_driver(camera):
    """The person's focal-length driver: Focal Length = zoom * 2 + 10, zoom a custom property of the camera object."""
    camera["zoom"] = 20.0
    curve = camera.data.driver_add("lens")
    driver = curve.driver
    driver.type = "SCRIPTED"
    var = driver.variables.new()
    var.name, var.type = "zoom", "SINGLE_PROP"
    var.targets[0].id_type, var.targets[0].id, var.targets[0].data_path = "OBJECT", camera, '["zoom"]'
    driver.expression = ARTIST_EXPRESSION
    return curve


def artist_node(scene_, name=look_nodes.NODE_NAME):
    """The person's own group node (by default named as the look names its node), before the compositing output."""
    group, _made = look_nodes.compositing_group(scene_)
    tree = bpy.data.node_groups.new("Their Grade", "CompositorNodeTree")
    tree.interface.new_socket("Image", in_out="INPUT", socket_type="NodeSocketColor")
    tree.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    inner_in, inner_out = tree.nodes.new("NodeGroupInput"), tree.nodes.new("NodeGroupOutput")
    tree.links.new(inner_in.outputs[0], inner_out.inputs[0])
    node = group.nodes.new("CompositorNodeGroup")
    node.node_tree, node.name = tree, name
    output = next(n for n in group.nodes if n.bl_idname == "NodeGroupOutput")
    source = output.inputs[0].links[0].from_socket
    group.links.new(source, node.inputs[0])
    group.links.new(node.outputs[0], output.inputs[0])
    return node


def lens_drivers(camera):
    animation = camera.data.animation_data
    return [(d.data_path, d.driver.expression, [v.name for v in d.driver.variables])
            for d in (animation.drivers if animation else ())]


def persons(scene_, camera, bokeh=False):
    """What is the person's: their driver, their node (by its group) and its group; with ``bokeh``, their bokeh (a
    look sets its own while it is on)."""
    group = scene_.compositing_node_group
    nodes = sorted((n.name, n.node_tree.name) for n in group.nodes
                   if n.bl_idname == "CompositorNodeGroup" and n.node_tree and n.node_tree.name == "Their Grade") \
        if group else []
    dof = camera.data.dof
    found = {"drivers": [d for d in lens_drivers(camera) if d[1] == ARTIST_EXPRESSION], "nodes": nodes,
             "group": "Their Grade" in bpy.data.node_groups}
    if bokeh:
        found["bokeh"] = (dof.aperture_blades, round(dof.aperture_ratio, 4))
    return found


def everything(scene_, camera):
    """The whole of what the look could touch, for "changes nothing"."""
    group = scene_.compositing_node_group
    return {"persons": persons(scene_, camera, True), "drivers": lens_drivers(camera),
            "nodes": sorted(n.name for n in group.nodes) if group else [],
            "groups": sorted(g.name for g in bpy.data.node_groups), "state": scene_.get(look_system.STATE),
            "camera_props": sorted(camera.data.keys()), "white_balance": scene_.view_settings.use_white_balance}


def look_pieces(scene_, camera):
    group = scene_.compositing_node_group
    marked = [n.name for n in group.nodes if n.get(look_nodes.MARK)] if group else []
    return {"nodes": marked, "groups": [g.name for g in bpy.data.node_groups if g.get(look_nodes.MARK)],
            "breathing": [d for d in lens_drivers(camera) if d[1] != ARTIST_EXPRESSION],   # Raw curves.
            "state": look_system.STATE in scene_}


class Host:
    def window(self):
        return None

    def redraw(self):
        pass

    def close(self, why):
        pass


def take_off_with_no_look():
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    artist_driver(camera)
    artist_node(scene_)
    bpy.context.view_layer.update()
    before = everything(scene_, camera)
    card = look_card.LookCard(camera.name, applied="VINTAGE", camera_uid=camera.session_uid)
    try:
        card.act("take_off", None, Host())
        said = card.error
    except Exception as error:   # undo_push without a window: the look's own write already ran.
        said = "%s: %s" % (type(error).__name__, error)
    after_card = everything(scene_, camera)
    check("card_take_off_with_no_look_changes_nothing", before == after_card and card.receipt is not None
          and card.receipt.get("cleared") is False, {"before": before, "after": after_card, "card": said,
                                                     "receipt": card.receipt})
    scene_ = scene()   # A fixture of its own for CLEAN, so it cannot inherit the card's result.
    camera = add_camera(scene_, "Camera")
    artist_driver(camera)
    artist_node(scene_)
    before = everything(scene_, camera)
    receipt = look_system.apply(scene_, camera, "CLEAN")
    after = everything(scene_, camera)
    check("clean_with_no_look_changes_nothing", before == after and receipt.get("cleared") is False,
          {"before": before, "after": after, "receipt": receipt})


def look_then_take_off(breathing):
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    artist_node(scene_, "Their Node")   # A look node that took "Angelo Look.001" is left (a stated limit).
    if not breathing:
        artist_driver(camera)
    before, kept = persons(scene_, camera), persons(scene_, camera, True)
    lens_before = camera.data.lens
    tag = "breathing_on" if breathing else "breathing_off"
    look_system.apply(scene_, camera, "VINTAGE", breathing=0.15 if breathing else 0.0)
    applied = look_pieces(scene_, camera)
    check("look_applied_%s" % tag, applied["state"] and len(applied["nodes"]) == 1 and
          bool(applied["breathing"]) == breathing and persons(scene_, camera) == before,
          {"applied": applied, "persons": persons(scene_, camera)})
    look_system.apply(scene_, camera, "NOIR", breathing=0.15 if breathing else 0.0)   # Reapply: one look still.
    again = look_pieces(scene_, camera)
    check("reapply_replaces_only_the_look_%s" % tag, len(again["nodes"]) == 1 and len(again["groups"]) == 1
          and again["groups"] != applied["groups"] and persons(scene_, camera) == before,
          {"again": again, "persons": persons(scene_, camera)})
    look_system.apply(scene_, camera, "CLEAN")
    after, left = persons(scene_, camera, True), look_pieces(scene_, camera)
    check("take_off_removes_only_the_look_%s" % tag,
          after == kept and not left["nodes"] and not left["groups"] and not left["breathing"]
          and not left["state"] and (not breathing or abs(camera.data.lens - lens_before) < 1e-6)
          and look_system.BASE_LENS not in camera.data and look_system.LENS_DRIVER not in camera.data,
          {"before": kept, "after": after, "left": left, "lens": camera.data.lens})


def breathing_over_their_driver():
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    artist_driver(camera)
    before = everything(scene_, camera)
    try:
        look_system.apply(scene_, camera, "VINTAGE", breathing=0.15)
        said = ""
    except look_spec.LookError as error:
        said = str(error)
    after = everything(scene_, camera)
    check("breathing_refuses_over_their_driver_changing_nothing", said and before == after,
          {"said": said, "before": before, "after": after})


def edited_breathing_is_theirs():
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_system.apply(scene_, camera, "VINTAGE", breathing=0.15)
    curve = camera.data.animation_data.drivers.find("lens")
    curve.driver.expression = curve.driver.expression + " + 1"   # The person changed the look's driver.
    edited = lens_drivers(camera)
    look_system.apply(scene_, camera, "CLEAN")
    check("edited_breathing_driver_is_kept", lens_drivers(camera) == edited and not look_pieces(scene_, camera)["state"],
          {"edited": edited, "after": lens_drivers(camera)})


def legacy_pieces_taken_off():
    """A look as 2.2.0 saved it: no token, marks or fingerprints, the node named NODE_NAME, the record's bokeh and
    white balance snapshots. Take Off still finds and removes its pieces and leaves the person's node."""
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    artist_node(scene_, "Their Node")   # A node of theirs beside the legacy node, told apart by its group's form.
    look_system.apply(scene_, camera, "VINTAGE", breathing=0.15)
    state = json.loads(scene_[look_system.STATE])
    camera.data.pop(look_system.LENS_DRIVER)
    camera.data.pop(look_system.OWNER)
    group = scene_.compositing_node_group
    ours = next(n for n in group.nodes if n.get(look_nodes.MARK))
    ours.pop(look_nodes.MARK), ours.node_tree.pop(look_nodes.MARK)   # As 2.2.0 left it: the look's node by name.
    was = {key: item["was"] for key, item in state["writes"].items()}
    scene_[look_system.STATE] = json.dumps({
        "preset": "VINTAGE", "stages": state["stages"], "camera": camera.name, "breathing": 0.15,
        "aperture": [was.get("dof.aperture_blades", 7), 0.0, was.get("dof.aperture_ratio", 1.3)]})
    look_system.apply(scene_, camera, "CLEAN")
    # A 2.2.0 group cannot be proven the look's own: with no user left it is Blender's to drop (it is not saved).
    looks = [g.name for g in bpy.data.node_groups if g.name.startswith(look_nodes.GROUP_NAME) and g.users > 0]
    check("legacy_look_taken_off", not lens_drivers(camera) and abs(camera.data.lens - 40.0) < 1e-6 and not looks
          and "Their Node" in group.nodes and "Their Grade" in bpy.data.node_groups and bokeh(camera) == (7, 1.3),
          {"drivers": lens_drivers(camera), "lens": camera.data.lens, "groups": looks, "bokeh": bokeh(camera),
           "nodes": [n.name for n in group.nodes]})


def persons_edits():
    """Codex's cases: what the person changed on the look's own pieces is theirs."""
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    target = bpy.data.objects.new("Their Target", None)
    scene_.collection.objects.link(target)
    look_system.apply(scene_, camera, "VINTAGE", breathing=0.15)
    var = camera.data.animation_data.drivers.find("lens").driver.variables[0]
    var.targets[0].data_path = "dof.aperture_fstop"   # Retargeted, same name and expression.
    retargeted = lens_drivers(camera)
    look_system.apply(scene_, camera, "CLEAN")
    check("retargeted_breathing_driver_is_kept", lens_drivers(camera) == retargeted
          and camera.data.animation_data.drivers.find("lens").driver.variables[0].targets[0].data_path
          == "dof.aperture_fstop", lens_drivers(camera))
    camera.data.animation_data_clear()
    camera.data.lens = 40.0
    look_system.apply(scene_, camera, "ANAMORPHIC")   # Writes the bokeh's blades and ratio.
    written = (camera.data.dof.aperture_blades, camera.data.dof.aperture_ratio)
    camera.data.dof.aperture_rotation = 0.5   # The look never wrote it: the person's change stays.
    camera.data.dof.aperture_ratio = written[1] + 0.00005   # The look wrote it; the person changed it, a hair.
    edited = camera.data.dof.aperture_ratio
    look_system.apply(scene_, camera, "CLEAN")
    check("take_off_keeps_settings_the_person_changed", written != (7, 1.3) and edited != written[1]
          and camera.data.dof.aperture_rotation == 0.5 and camera.data.dof.aperture_ratio == edited
          and camera.data.dof.aperture_blades == 7,
          {"written": written, "rotation": camera.data.dof.aperture_rotation, "ratio": camera.data.dof.aperture_ratio,
           "blades": camera.data.dof.aperture_blades})
    look_system.apply(scene_, camera, "VINTAGE")
    group = scene_.compositing_node_group
    node = next(n for n in group.nodes if n.get(look_nodes.MARK))
    copy = group.nodes.new("CompositorNodeGroup")   # The person's duplicate: Blender copies the mark too.
    copy.node_tree, copy[look_nodes.MARK], copy.name = node.node_tree, node[look_nodes.MARK], "Their Copy"
    node.name, copy.name = "Renamed Look", look_nodes.NODE_NAME
    look_system.apply(scene_, camera, "CLEAN")
    # The person's duplicate (now named as the look's) is not the look's; the look's node, renamed, is left too.
    check("take_off_leaves_the_persons_duplicate_and_a_renamed_look", "Renamed Look" in group.nodes
          and look_nodes.NODE_NAME in group.nodes and group.nodes[look_nodes.NODE_NAME].node_tree is not None,
          [n.name for n in group.nodes])
    group.nodes.remove(group.nodes[look_nodes.NODE_NAME])
    group.nodes.remove(group.nodes["Renamed Look"])
    look_system.apply(scene_, camera, "VINTAGE")
    node = next(n for n in group.nodes if n.get(look_nodes.MARK))
    node.inputs["Frame"].driver_remove("default_value")
    node.inputs["Frame"].keyframe_insert("default_value", frame=1)   # The person's own keys on the look's node.
    try:
        look_system.apply(scene_, camera, "NOIR")
        said = ""
    except look_spec.LookError as error:
        said = str(error)
    receipt = look_system.apply(scene_, camera, "CLEAN")
    check("a_look_node_with_the_persons_animation_is_kept", said and node.name in group.nodes
          and receipt.get("kept") and group.animation_data.action is not None, {"said": said, "receipt": receipt})


def refusals_change_nothing():
    """Another scene's look on the same camera data, and a compositor without an output: refused before any change."""
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_system.apply(scene_, camera, "ANAMORPHIC", breathing=0.15)
    other = bpy.data.scenes.new("Other")
    other.collection.objects.link(camera)
    before = (bokeh(camera), lens_drivers(camera), scene_[look_system.STATE])
    try:
        look_system.apply(other, camera, "NOIR")
        said = ""
    except look_spec.LookError as error:
        said = str(error)
    check("another_scenes_camera_is_refused", said and look_system.STATE not in other
          and (bokeh(camera), lens_drivers(camera), scene_[look_system.STATE]) == before, said)
    look_system.apply(scene_, camera, "CLEAN")
    group, _made = look_nodes.compositing_group(scene_)
    group.nodes.remove(look_nodes.output_of(group))
    before = everything(scene_, camera)
    try:
        look_system.apply(scene_, camera, "VINTAGE", breathing=0.15)
        said = ""
    except look_spec.LookError as error:
        said = str(error)
    check("no_compositor_output_is_refused_changing_nothing", said and everything(scene_, camera) == before,
          {"said": said, "after": everything(scene_, camera)})
    fresh = scene()
    camera = add_camera(fresh, "Camera")
    look_system.apply(fresh, camera, "VINTAGE")
    made = fresh.compositing_node_group
    had = bool(made and [n for n in made.nodes if n.get(look_nodes.MARK)])
    look_system.apply(fresh, camera, "CLEAN")
    group = fresh.compositing_node_group   # The group the look made stays, as before this fix (a stated limit).
    check("take_off_leaves_the_compositor_it_made_passing_the_picture", had and group == made
          and not [n for n in group.nodes if n.get(look_nodes.MARK)]
          and sorted(n.bl_idname for n in group.nodes) == ["CompositorNodeRLayers", "NodeGroupOutput"]
          and len(group.links) == 1, [n.name for n in group.nodes] if group else None)


def look_moves_camera():
    scene_ = scene()
    first, second = add_camera(scene_, "First"), add_camera(scene_, "Second")
    second.data.dof.aperture_blades, second.data.dof.aperture_ratio = 5, 1.1
    look_system.apply(scene_, first, "ANAMORPHIC")
    look_system.apply(scene_, second, "ANAMORPHIC")
    moved = (first.data.dof.aperture_blades, round(first.data.dof.aperture_ratio, 4))
    look_system.apply(scene_, second, "CLEAN")
    back = (second.data.dof.aperture_blades, round(second.data.dof.aperture_ratio, 4))
    check("moving_the_look_puts_the_first_camera_back", moved == (7, 1.3) and back == (5, 1.1),
          {"first": moved, "second": back})
    look_system.apply(scene_, first, "ANAMORPHIC")   # The look's camera deleted: no other camera gets its bokeh.
    bpy.data.objects.remove(first)
    bpy.data.cameras.remove(bpy.data.cameras["First"])
    look_system.apply(scene_, second, "CLEAN")
    kept = (second.data.dof.aperture_blades, round(second.data.dof.aperture_ratio, 4))
    check("take_off_after_the_camera_is_gone_leaves_others", kept == (5, 1.1) and look_system.STATE not in scene_
          and not [g for g in bpy.data.node_groups if g.get(look_nodes.MARK) and g.users > 0], {"second": kept})


def take_off_from_a_card(camera, name=None):
    """Take Off from a card reopened for ``camera`` (by identity, as card_host opens it), as the person would."""
    card = look_card.LookCard(name or camera.name, applied="ANAMORPHIC", camera_uid=camera.session_uid)
    try:
        card.act("take_off", None, Host())
    except Exception as error:   # undo_push without a window: the look's own write already ran.
        return "%s: %s" % (type(error).__name__, error)
    return card.error


def bokeh(camera):
    return (camera.data.dof.aperture_blades, round(camera.data.dof.aperture_ratio, 4))


def camera_by_identity():
    """The look's camera is found by identity: renamed (object and data) and replaced as the scene's camera, with
    Take Off from a card reopened for the camera now shown."""
    scene_ = scene()
    first = add_camera(scene_, "First")
    look_system.apply(scene_, first, "ANAMORPHIC")
    first.name, first.data.name = "First Renamed", "First Data Renamed"
    decoy = add_camera(scene_, "Decoy")   # Takes the look camera's old data name.
    decoy.data.name, decoy.data.dof.aperture_blades, decoy.data.dof.aperture_ratio = "First", 5, 1.1
    said = take_off_from_a_card(first)
    check("renamed_camera_gets_its_bokeh_back", bokeh(first) == (7, 1.3) and bokeh(decoy) == (5, 1.1)
          and look_system.STATE not in scene_ and not (first.data.get(look_system.OWNER) or {}).keys()
          and not [g for g in bpy.data.node_groups if g.get(look_nodes.MARK) and g.users > 0],
          {"first": bokeh(first), "decoy": bokeh(decoy), "card": said})
    bpy.data.objects.remove(decoy)
    look_system.apply(scene_, first, "ANAMORPHIC")
    second = add_camera(scene_, "Second")   # Now the scene's camera; the card reopens on it.
    second.data.dof.aperture_blades, second.data.dof.aperture_ratio = 9, 1.1
    said = take_off_from_a_card(second)
    check("take_off_from_another_camera_restores_the_looks_camera", bokeh(first) == (7, 1.3)
          and bokeh(second) == (9, 1.1) and look_system.STATE not in scene_,
          {"first": bokeh(first), "second": bokeh(second), "card": said})


def view3d_spaces(screen):
    return [space for area in screen.areas for space in area.spaces if space.type == "VIEW_3D"]


def viewport_switch():
    """Show in the camera view switches the 3D views; Take Off leaves every view as it is (a view has no identity
    Blender keeps, so a restore could reach the person's: as before this fix, a stated limit)."""
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    screen = bpy.data.screens.get("Layout") or next(s for s in bpy.data.screens if view3d_spaces(s))
    spaces = view3d_spaces(screen)
    for space in spaces:
        space.shading.use_compositor = "DISABLED"
    look_system.apply(scene_, camera, "VINTAGE", show_in_viewport=True, screens=[screen])
    on = [s.shading.use_compositor for s in spaces]
    spaces[0].shading.use_compositor = "ALWAYS"   # The person's own setting since.
    look_system.apply(scene_, camera, "CLEAN")
    after = [s.shading.use_compositor for s in spaces]
    check("take_off_leaves_every_view_as_it_is", spaces and set(on) == {"CAMERA"}
          and after == ["ALWAYS"] + ["CAMERA"] * (len(spaces) - 1), {"on": on, "after": after})


def survives_save_and_reopen():
    """The marks and records are file data: a look saved, reopened and taken off leaves the person's driver and node."""
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    artist_node(scene_, "Their Node")
    look_system.apply(scene_, camera, "VINTAGE", breathing=0.15)
    path = str(OUT / "look-owned-only.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True)
    bpy.ops.wm.open_mainfile(filepath=path)
    scene_, camera = bpy.context.scene, bpy.data.objects["Camera"]
    marked = look_pieces(scene_, camera)
    look_system.apply(scene_, camera, "CLEAN")
    left = look_pieces(scene_, camera)
    used = [g.name for g in bpy.data.node_groups if g.get(look_nodes.MARK) and g.users > 0]
    check("marks_survive_save_and_reopen", len(marked["nodes"]) == 1 and marked["breathing"] and marked["state"]
          and not left["nodes"] and not used and not left["breathing"] and not left["state"]
          and persons(scene_, camera)["nodes"] and abs(camera.data.lens - 40.0) < 1e-6,
          {"marked": marked, "left": left, "persons": persons(scene_, camera)})


def main():
    try:
        for phase in (take_off_with_no_look, lambda: look_then_take_off(False), lambda: look_then_take_off(True),
                      breathing_over_their_driver, edited_breathing_is_theirs, legacy_pieces_taken_off,
                      look_moves_camera, camera_by_identity, viewport_switch, persons_edits,
                      refusals_change_nothing, survives_save_and_reopen):
            REPORT["phase"] = getattr(phase, "__name__", "phase")
            try:
                phase()
            except Exception:
                check("phase_%d_ran" % len(REPORT["checks"]), False, traceback.format_exc())
        REPORT["phase"] = "complete"
        REPORT["failed_checks"] = [name for name, passed in REPORT["checks"].items() if not passed]
        REPORT["success"] = bool(REPORT["checks"]) and not REPORT["failed_checks"]
    except Exception:
        REPORT["error"] = traceback.format_exc()
    (OUT / "look-owned-only.json").write_text(json.dumps(REPORT, indent=1, default=str), encoding="utf-8")
    print("ANGELO_LOOK_OWNED", "PASS" if REPORT["success"] else "FAIL", REPORT.get("failed_checks"))
    sys.exit(0 if REPORT["success"] else 1)


main()
