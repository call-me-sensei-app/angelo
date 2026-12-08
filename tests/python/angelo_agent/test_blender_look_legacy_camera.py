# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Take Off of a look saved before the look marked its pieces (2.1.0's record: no token, the camera by name) finishes
wherever its camera went and removes exactly what that look added (doc/angelo/camera_look.rst, "The camera").

Background, no render. A file Angelo 2.1.0 saved (assets/camera_look_vintage_v2_1_0.blend, 2.1.0's own graph) taken
off through the card, Clean and the agent's operator, renamed, a reused name, another camera given, its camera
deleted, a look applied over it, and with the person's edits on it; legacy looks built from a current look stripped
to the 2.1.0 record (with breathing) and moved every way; the review rounds' ownership cases; this version's looks
as before. On df60630bfac the 2.1.0 file keeps its node as "edits" with its own camera and the moved cases fail.
Writes look-legacy-camera.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import bpy

from angelo_agent import look_card, look_nodes, look_system  # noqa: E402
from look_legacy_fixture import (THEIRS, VINTAGE_BLADES, Host, add_camera, alive, camera_state, data_state,  # noqa
                                 deleted, elsewhere, fresh, legacy_look, other_camera, other_state, renamed,
                                 scene_state)
import look_legacy_rows  # noqa: E402  The review rounds' cases, as rows (df60630's behaviour in each).

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-look-legacy-camera"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"phase": "start", "success": False, "checks": {}, "details": {}}
ASSET = Path(__file__).parent / "assets" / "camera_look_vintage_v2_1_0.blend"   # Saved by Angelo 2.1.0.


def check(name, passed, detail=""):
    REPORT["checks"][name] = bool(passed)
    REPORT["details"][name] = detail


def take_off(scene, camera, how):
    """Take Off with ``camera`` the way ``how`` names: the card (reopened for that camera), CLEAN, or the agent's
    operator (the scene's camera). Returns the receipt."""
    if how == "card":
        card = look_card.LookCard(camera.name, applied="VINTAGE", camera_uid=camera.session_uid)
        try:
            card.act("take_off", None, Host())
        except RuntimeError as error:   # undo_push without a window, after the look's own write ran.
            if "undo_push" not in str(error):
                raise
        return dict(card.receipt or {}, card=card.phase, error=card.error)
    if how == "agent":
        if not hasattr(bpy.types, "ANGELO_OT_camera_look"):
            from angelo_agent import look_ui
            look_ui.register()   # The add-on is not enabled in a factory-startup background run.
        scene.camera = camera
        return {"operator": sorted(bpy.ops.angelo.camera_look("EXEC_DEFAULT", preset="CLEAN"))}
    return look_system.apply(scene, camera, "CLEAN")


def completed(receipt, how):
    """The path reported success: the card done with no error, the operator FINISHED, Clean's receipt cleared."""
    if how == "card":
        return receipt.get("card") == "done" and not receipt.get("error") and receipt.get("cleared") is True
    if how == "agent":
        return receipt.get("operator") == ["FINISHED"]
    return receipt.get("cleared") is True


def finished(name, scene, look_data, other, receipt, how, white=(False, 6500.0, 10.0)):
    """The legacy look is all gone: its pieces and record, its camera data (whatever object holds it, or none) back to
    the person's, white balance back to ``white``, ``other`` untouched, and the path reported success."""
    look = data_state(look_data)
    pieces = scene_state(scene)
    ok = not pieces["look_nodes"] and not pieces["record"] and pieces["white"] == list(white) \
        and not [g for g in bpy.data.node_groups if g.name.startswith(look_nodes.GROUP_NAME) and g.users > 0] \
        and look_card.kept_line(receipt if how != "agent" else {}) is None and not (receipt or {}).get("kept") \
        and completed(receipt, how)
    if look is not None:
        ok = ok and look == {"lens": 40.0, "drivers": [], "bokeh": THEIRS, "marks": []}
    if other is not None:
        ok = ok and camera_state(other) == other_state()
    check(name, ok, {"look_data": look, "other": camera_state(other), "scene": pieces, "receipt": receipt})


def relocated(name, move, how="clean"):
    """A legacy look, its camera moved by ``move`` (returns the camera Take Off is given), then Take Off."""
    scene = fresh()
    look_camera = add_camera(scene, "Camera")
    legacy_look(scene, look_camera)
    look_data = look_camera.data
    given = move(scene, look_camera)
    away = name != "control_same_camera_finishes"   # Not the recorded camera: no camera is written, the rest goes.
    bpy.context.view_layer.update()   # Drivers evaluated (the card's and operator's Undo step evaluates them too).
    before = data_state(look_data)
    other_before = data_state(given.data) if given != look_camera else None
    named = given.name == "Camera" and scene.objects.get("Camera") == given   # df60630's rule: only this camera.
    receipt = take_off(scene, given, how)
    written = sorted(n for n, data, was in (("look", look_data, before), ("given", given.data if given != look_camera
                     else None, other_before)) if data is not None and alive(data) and data_state(data) != was)
    check(name + "_write_rule", written == (["look"] if named else []), {"written": written, "named": named})
    finished(name, scene, None if away else look_data, given if given != look_camera else None, receipt, how)
    if away:
        check(name + "_camera_untouched", data_state(look_data) == before, {"before": before,
                                                                          "after": data_state(look_data)})


def deleted_and_reopened():
    """The look's camera deleted and the file saved and reopened: its data is gone, the node's driver reads nothing."""
    scene = fresh()
    legacy_look(scene, add_camera(scene, "Camera"))
    other = add_camera(scene, "Camera.B", blades=VINTAGE_BLADES)
    bpy.data.objects.remove(bpy.data.objects["Camera"])
    path = str(OUT / "look-legacy-deleted.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True)
    bpy.ops.wm.open_mainfile(filepath=path)
    scene, other = bpy.context.scene, bpy.data.objects["Camera.B"]
    receipt = take_off(scene, other, "card")
    finished("deleted_and_reopened_finishes", scene, None, other, receipt, "card")


def reapply_on_another_camera():
    """A new look on another camera over a legacy look: refused before any change, as df60630 refused it (Take Off
    with the look's own camera first); the person's compositor layout is left as it is."""
    scene = fresh()
    look_camera = add_camera(scene, "Camera")
    legacy_look(scene, look_camera)
    other = add_camera(scene, "Camera.B", blades=VINTAGE_BLADES)
    group = scene.compositing_node_group
    before = (scene_state(scene), camera_state(look_camera), camera_state(other),
              sorted((n.name, tuple(n.location)) for n in group.nodes))
    try:
        look_system.apply(scene, other, "NOIR")
        said = ""
    except look_system.LookError as error:
        said = str(error)
    check("reapply_on_another_camera_refused", "belongs to Camera" in said and before == (
        scene_state(scene), camera_state(look_camera), camera_state(other),
        sorted((n.name, tuple(n.location)) for n in group.nodes)), {"said": said})


def node_deleted_name_reused():
    """No node left to prove the camera, the look's camera renamed and a new camera given its old name: Take Off from
    the renamed original writes no camera (a name alone proves nothing; the renamed camera keeps the look's pieces, a
    stated limit) and the new camera keeps its own bokeh."""
    scene = fresh()
    look_camera = add_camera(scene, "Camera")
    legacy_look(scene, look_camera)
    group = scene.compositing_node_group
    node = group.nodes[look_nodes.NODE_NAME]
    source, target = node.inputs[0].links[0].from_socket, node.outputs[0].links[0].to_socket
    group.nodes.remove(node)
    group.links.new(source, target)
    renamed(scene, look_camera)
    replacement = add_camera(scene, "Camera", blades=VINTAGE_BLADES)
    before = camera_state(look_camera)
    receipt = look_system.apply(scene, look_camera, "CLEAN")
    check("node_deleted_name_reused_writes_no_camera", camera_state(replacement) == other_state()
          and camera_state(look_camera) == before, {"look_camera": camera_state(look_camera), "before": before,
                                                    "replacement": camera_state(replacement), "receipt": receipt})


def aspect_changed():
    """A portrait legacy look of the current graph (Sensor Width fixed by the look at the time) with the frame's aspect
    changed since: taken off, as df60630 takes it off."""
    scene = fresh()
    scene.render.resolution_x, scene.render.resolution_y = 36, 64
    look_camera = add_camera(scene, "Camera")
    legacy_look(scene, look_camera)
    scene.render.resolution_x, scene.render.resolution_y = 36, 48
    before = camera_state(look_camera)
    receipt = look_system.apply(scene, look_camera, "CLEAN")
    finished("portrait_aspect_changed_finishes", scene, look_camera.data, None, receipt, "clean")


def edited_node_stays_theirs():
    """A legacy node the person edited is theirs (kept, "edits" truthfully); a Focal Length driver they retargeted to
    another camera proves nothing, so that camera is not written."""
    scene = fresh()
    look_camera = add_camera(scene, "Camera")
    legacy_look(scene, look_camera)
    renamed(scene, look_camera)
    other = add_camera(scene, "Camera.B", active=False, blades=VINTAGE_BLADES)
    group = scene.compositing_node_group
    node = group.nodes[look_nodes.NODE_NAME]
    curve = group.animation_data.drivers.find(node.inputs["Focal Length"].path_from_id("default_value"))
    curve.driver.variables[0].targets[0].id = other.data   # The person's edit of the look's node.
    receipt = look_system.apply(scene, look_camera, "CLEAN")
    check("edited_legacy_node_kept_as_edits", (receipt.get("kept") or {}).get("why") == "edits"
          and scene_state(scene)["look_nodes"] == [look_nodes.NODE_NAME] and camera_state(other) == other_state(),
          {"receipt": receipt, "other": camera_state(other)})


def ownership_edges():
    """Review cases: what the person changed on or around a legacy look stays theirs, and no other camera is written."""
    # A link of theirs into another input of the legacy node (vertical frame: Sensor Width is unlinked).
    scene = fresh()
    scene.render.resolution_x, scene.render.resolution_y = 36, 64
    look_camera = add_camera(scene, "Camera")
    legacy_look(scene, look_camera)
    group = scene.compositing_node_group
    node = group.nodes[look_nodes.NODE_NAME]
    value = group.nodes.new("ShaderNodeValue")
    group.links.new(value.outputs[0], node.inputs["Sensor Width"])
    receipt = look_system.apply(scene, look_camera, "CLEAN")
    check("legacy_link_on_another_socket_kept", node.name in group.nodes and node.inputs["Sensor Width"].is_linked
          and (receipt.get("kept") or {}).get("why") == "edits", {"receipt": receipt})
    # Their own float at the lens mark after removing the look's driver, the camera renamed, Take Off from another
    # camera and from that camera itself: the mark stays.
    for from_itself in (False, True):
        scene = fresh()
        look_camera = add_camera(scene, "Camera")
        legacy_look(scene, look_camera)
        look_camera.data.animation_data.drivers.remove(look_camera.data.animation_data.drivers.find("lens"))
        del look_camera.data[look_system.BASE_LENS]
        look_camera.data[look_system.BASE_LENS] = 35.0
        renamed(scene, look_camera)
        other = add_camera(scene, "Camera.B", blades=VINTAGE_BLADES)
        receipt = look_system.apply(scene, look_camera if from_itself else other, "CLEAN")
        check("repurposed_lens_mark_stays%s" % ("_itself" if from_itself else ""),
              look_camera.data.get(look_system.BASE_LENS) == 35.0 and camera_state(other) == other_state(),
              {"receipt": receipt, "marks": camera_state(look_camera)})
    # A legacy look whose node the person renamed, its camera linked into a second scene: a new look there refuses
    # to write the camera the first scene's look holds.
    scene = fresh()
    look_camera = add_camera(scene, "Camera")
    legacy_look(scene, look_camera)
    scene.compositing_node_group.nodes[look_nodes.NODE_NAME].name = "Their Look"
    second = bpy.data.scenes.new("Second")
    second.collection.objects.link(look_camera)
    second.camera = look_camera
    before = camera_state(look_camera)
    try:
        look_system.apply(second, look_camera, "ANAMORPHIC")
        refused = False
    except look_system.LookError:
        refused = True
    check("held_camera_refused_in_another_scene", refused and camera_state(look_camera) == before,
          {"before": before, "after": camera_state(look_camera)})


def saved_by_2_1():
    """The file Angelo 2.1.0 saved: its own graph, record and camera, taken off every way, wherever its camera went,
    and with a new look applied over it."""
    if not ASSET.exists() or ASSET.stat().st_size < 1024:
        REPORT["details"]["asset_2_1_0_skipped"] = "vintage 2.1.0 fixture omitted in public snapshot"
        return

    def load():
        bpy.ops.wm.open_mainfile(filepath=str(ASSET))
        scene = bpy.context.scene
        record = json.loads(scene[look_system.STATE])
        return scene, scene.camera, record

    def restored(scene, data, record, receipt, how, name, other=None):
        look = data_state(data)
        blades, rotation, ratio = record["aperture"]
        white = [record["white_balance"][0], round(record["white_balance"][1], 2), round(record["white_balance"][2], 2)]
        ok = not scene_state(scene)["look_nodes"] and not scene_state(scene)["record"] \
            and scene_state(scene)["white"] == white and completed(receipt, how) and not receipt.get("kept") \
            and look_card.kept_line(receipt if how != "agent" else {}) is None
        ok = ok and (data is None or (alive(data) and look["drivers"] == [] and look["bokeh"] == (
            blades, round(ratio, 4)) and abs(data.dof.aperture_rotation - rotation) < 1e-6))
        ok = ok and (other is None or camera_state(other) == other_state())
        check(name, ok, {"look_data": look, "scene": scene_state(scene), "receipt": receipt,
                         "other": camera_state(other) if other is not None else None})

    for how in ("card", "clean", "agent"):
        scene, camera, record = load()
        restored(scene, camera.data, record, take_off(scene, camera, how), how, "saved_by_2_1_%s" % how)
    for case in ("name_reused", "renamed", "other_camera"):   # Not the recorded camera given: no camera is written.
        scene, camera, record = load()
        other = None
        if case != "other_camera":
            renamed(scene, camera)
        if case != "renamed":
            other = add_camera(scene, "Camera" if case == "name_reused" else "Camera.B", active=case == "other_camera",
                               blades=VINTAGE_BLADES)
        before = data_state(camera.data)
        restored(scene, None, record, take_off(scene, other if case == "other_camera" else camera, "card"), "card",
                 "saved_by_2_1_" + case, other)
        check("saved_by_2_1_%s_camera_untouched" % case, data_state(camera.data) == before, data_state(camera.data))
    scene, camera, record = load()   # Its camera deleted (data kept): the look's node and white balance go.
    data = camera.data
    other = add_camera(scene, "Camera.B", blades=VINTAGE_BLADES)
    data.use_fake_user = True
    bpy.data.objects.remove(camera)
    restored(scene, None, record, take_off(scene, other, "clean"), "clean", "saved_by_2_1_deleted", other)
    scene, camera, record = load()
    try:
        look_system.apply(scene, camera, "NOIR")
        node = scene.compositing_node_group.nodes.get(look_nodes.NODE_NAME)
        now = json.loads(scene[look_system.STATE])
        reapplied = scene_state(scene)["look_nodes"] == [look_nodes.NODE_NAME] and now.get("preset") == "NOIR" \
            and node is not None and node.get(look_nodes.MARK) == now.get("owner") and now.get("owner")
        detail = {"scene": scene_state(scene), "preset": now.get("preset")}
    except Exception as error:   # noqa: BLE001
        reapplied, detail = False, repr(error)
    check("saved_by_2_1_reapply_replaces_it", reapplied, detail)
    for edit in ("label", "moved", "outer_label", "mute", "hidden", "renamed", "inner_renamed", "image_unplugged",
                 "copied", "outer_color", "sensor_undriven", "outer_hidden", "after_node",
                 "duplicated_effect", "outer_moved",
                 "duplicate_active", "options_off",
                 "sibling_renamed", "inner_options",
                 "sibling_socket_renamed"):   # Edits of theirs: df60630 kept the node; so does this.
        scene, camera, record = load()
        node = scene.compositing_node_group.nodes[look_nodes.NODE_NAME]
        inner = next(n for n in node.node_tree.nodes if n.bl_idname == "CompositorNodeColorCorrection")
        if edit == "label":
            inner.label = "Skin"
        elif edit == "moved":
            inner.location.x += 40.0
        elif edit == "outer_label":
            node.label = "My grade"
        elif edit == "hidden":
            next(s for s in inner.inputs if not s.is_linked).hide = True
        elif edit == "renamed":
            node.node_tree.name = "Angelo Look - Night"
        elif edit == "inner_renamed":
            inner.name = "Skin grade"
        elif edit == "image_unplugged":
            scene.compositing_node_group.links.remove(node.inputs["Image"].links[0])
            node.inputs["Image"].default_value = (0.2, 0.4, 0.6, 1.0)
        elif edit == "copied":
            scene.compositing_node_group.copy().use_fake_user = True
        elif edit == "outer_color":
            node.use_custom_color, node.color = True, (0.8, 0.2, 0.2)
        elif edit == "duplicate_active":   # A single-user duplicate made active, the original edited since.
            original = scene.compositing_node_group
            copy = original.copy()
            copy.nodes[look_nodes.NODE_NAME].node_tree = node.node_tree.copy()
            original.use_fake_user = True
            inner.label = "Edited"
            scene.compositing_node_group = copy
            node = copy.nodes[look_nodes.NODE_NAME]
        elif edit == "inner_options":
            inner.show_options = False
        elif edit == "sibling_socket_renamed":   # The original's interface socket renamed, a duplicate made active.
            original = scene.compositing_node_group
            copy = original.copy()
            copy.nodes[look_nodes.NODE_NAME].node_tree = node.node_tree.copy()
            original.use_fake_user = True
            next(i for i in node.node_tree.interface.items_tree if i.name == "Sensor Width").name = "Gate Width"
            scene.compositing_node_group = copy
            node = copy.nodes[look_nodes.NODE_NAME]
        elif edit == "options_off":
            node.show_options = False
        elif edit == "sibling_renamed":   # A single-user duplicate made active, the original's look group renamed.
            original = scene.compositing_node_group
            copy = original.copy()
            copy.nodes[look_nodes.NODE_NAME].node_tree = node.node_tree.copy()
            original.use_fake_user = True
            node.node_tree.name = "Vintage Master"
            scene.compositing_node_group = copy
            node = copy.nodes[look_nodes.NODE_NAME]
        elif edit == "outer_moved":
            node.location.y += 60.0
        elif edit == "outer_hidden":
            node.inputs["Frame"].hide = True
        elif edit == "after_node":
            group = scene.compositing_node_group
            target = node.outputs["Image"].links[0].to_socket
            exposure = group.nodes.new("CompositorNodeExposure")
            group.links.new(node.outputs["Image"], exposure.inputs[0])
            group.links.new(exposure.outputs[0], target)
        elif edit == "duplicated_effect":
            copy = scene.compositing_node_group.copy()
            copy.nodes[look_nodes.NODE_NAME].node_tree = node.node_tree.copy()
            copy.use_fake_user = True
        elif edit == "sensor_undriven":
            curves = scene.compositing_node_group.animation_data.drivers
            curves.remove(curves.find(node.inputs["Sensor Width"].path_from_id("default_value")))
        else:
            node.mute = True
        try:
            look_system.apply(scene, camera, "NOIR")
            refused = False
        except look_system.LookError:
            refused = True
        check("saved_by_2_1_%s_refuses_reapply" % edit, refused and node.name in scene.compositing_node_group.nodes
              and json.loads(scene[look_system.STATE]).get("preset") == "VINTAGE", {"scene": scene_state(scene)})
    scene, camera, record = load()   # A description the person gave the 2.1.0 group makes it theirs.
    node = scene.compositing_node_group.nodes[look_nodes.NODE_NAME]
    node.node_tree.description = "My grade"
    receipt = look_system.apply(scene, camera, "CLEAN")
    check("saved_by_2_1_described_group_kept", (receipt.get("kept") or {}).get("why") == "edits"
          and node.node_tree.description == "My grade" and node.name in scene.compositing_node_group.nodes,
          {"receipt": receipt})


def modern_unchanged():
    """A look this version made: renamed and deleted cameras take it off; another camera given leaves the look
    camera's breathing driver (a stated limit), as before this fix."""
    for name, move, breathing_left in (("renamed", renamed, False), ("other", other_camera, True),
                                       ("deleted", deleted, False)):
        scene = fresh()
        look_camera = add_camera(scene, "Camera")
        look_system.apply(scene, look_camera, "VINTAGE", breathing=0.15)
        given = move(scene, look_camera)
        receipt = look_system.apply(scene, given, "CLEAN")
        look = camera_state(look_camera)
        ok = not scene_state(scene)["look_nodes"] and not scene_state(scene)["record"] and not receipt.get("kept")
        if look is not None:
            ok = ok and look["bokeh"] == THEIRS and bool(look["drivers"]) == breathing_left
        check("modern_%s_as_before" % name, ok, {"look_camera": look, "receipt": receipt})


def main():
    try:
        phases = [saved_by_2_1, lambda: relocated("control_same_camera_finishes", lambda scene, camera: camera),
                  lambda: relocated("renamed_camera_finishes_card", renamed, "card"),
                  lambda: relocated("renamed_camera_finishes_agent", renamed, "agent"),
                  lambda: relocated("other_scene_camera_finishes_card", other_camera, "card"),
                  lambda: relocated("other_scene_camera_finishes_clean", other_camera),
                  lambda: relocated("deleted_camera_finishes", deleted, "card"),
                  lambda: relocated("camera_in_another_scene_finishes", elsewhere, "card"),
                  deleted_and_reopened, reapply_on_another_camera, node_deleted_name_reused,
                  edited_node_stays_theirs, aspect_changed, lambda: look_legacy_rows.run(check), ownership_edges,
                  modern_unchanged]
        for phase in phases:
            REPORT["phase"] = getattr(phase, "__name__", "phase")
            try:
                phase()
            except Exception:   # noqa: BLE001
                check("phase_%d_ran" % len(REPORT["checks"]), False, traceback.format_exc())
        REPORT["phase"] = "complete"
        REPORT["failed_checks"] = [name for name, passed in REPORT["checks"].items() if not passed]
        REPORT["success"] = bool(REPORT["checks"]) and not REPORT["failed_checks"]
    except Exception:   # noqa: BLE001
        REPORT["error"] = traceback.format_exc()
    (OUT / "look-legacy-camera.json").write_text(json.dumps(REPORT, indent=1, default=str), encoding="utf-8")
    print("ANGELO_LOOK_LEGACY_CAMERA", "PASS" if REPORT["success"] else "FAIL", REPORT.get("failed_checks"))
    sys.exit(0 if REPORT["success"] else 1)


main()
