# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Camera Look's Take Off, round-6 review cases (doc/angelo/camera_look.rst, "What the look owns"; the companion of
test_blender_look_owned_only and test_blender_look_owned_copies).

Background, no render. Bare Clean without a camera in a reopened scene copy touches nothing (as before this fix: it
was refused); a look node whose group the person replaced refuses a reapply (no second node, the output not moved);
a driver on another channel reading the look's lens mark keeps it; an indexed node path keeps the look's node; after
a reload with the look's camera present but another given, Take Off changes nothing and keeps the record, and then
with its camera finishes. Negative control: 6434e7ca097. Writes look-owned-review.json under ANGELO_QA_DIR.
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

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-look-review"))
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


def r6_cases():
    """Codex round 6: bare Clean without a camera in a reopened scene copy touches nothing (as before: refused); a look
    node whose group the person replaced refuses a reapply (no second node, the output not moved); a driver on another
    channel reading the look's lens mark keeps it; an indexed node path keeps the look's node; after a reload with the
    look's camera present but another given, Take Off changes nothing and keeps the record."""
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    scene_.view_settings.use_white_balance = False
    look_system.apply(scene_, camera, "WARM_PORTRAIT")
    bpy.ops.scene.new(type="EMPTY")   # Copy Settings, then the original goes.
    copy = bpy.context.scene
    bpy.data.scenes.remove(scene_)
    path = str(OUT / "look-owned-r6.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True)
    bpy.ops.wm.open_mainfile(filepath=path)
    copy = bpy.context.scene
    on = copy.view_settings.use_white_balance
    look_system.clear(copy)
    check("bare_clean_in_a_reopened_copy_touches_nothing", on and copy.view_settings.use_white_balance,
          {"on": on, "after": copy.view_settings.use_white_balance})
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    group, _made = look_nodes.compositing_group(scene_)
    look_system.apply(scene_, camera, "VINTAGE")
    output = look_nodes.output_of(group)
    place = output.location.x
    node = next(n for n in group.nodes if n.get(look_nodes.MARK))
    theirs = bpy.data.node_groups.new("Their Swap", "CompositorNodeTree")
    for kind, side in (("NodeSocketColor", "INPUT"), ("NodeSocketColor", "OUTPUT")):
        theirs.interface.new_socket("Image", in_out=side, socket_type=kind)
    node.node_tree = theirs   # The person's own group in the look's node.
    said = refused(lambda: look_system.apply(scene_, camera, "NOIR"))
    check("a_replaced_group_refuses_a_reapply", said and output.location.x == place
          and len([n for n in group.nodes if n.bl_idname == "CompositorNodeGroup"]) == 1, said)
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_system.apply(scene_, camera, "VINTAGE", breathing=0.15)
    reader = camera.data.driver_add("clip_end")   # The person's driver on another channel reads the look's mark.
    var = reader.driver.variables.new()
    var.name, var.type = "base", "SINGLE_PROP"
    var.targets[0].id_type, var.targets[0].id = "CAMERA", camera.data
    var.targets[0].data_path = '["%s"]' % look_system.BASE_LENS
    reader.driver.expression = "base * 10"
    look_system.clear(scene_, camera)
    check("a_mark_another_driver_reads_stays", look_system.BASE_LENS in camera.data
          and camera.data.animation_data.drivers.find("clip_end") is not None, list(camera.data.keys()))
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    group, _made = look_nodes.compositing_group(scene_)
    look_system.apply(scene_, camera, "VINTAGE")
    value = group.nodes.new("ShaderNodeValue")
    index = list(group.nodes).index(value)
    value.outputs[0].default_value = 0.0
    group.driver_add('nodes[%d].outputs[0].default_value' % index).driver.expression = "frame"   # By index.
    paths = [c.data_path for c in group.animation_data.drivers]
    receipt = look_system.clear(scene_, camera)
    check("an_indexed_node_path_keeps_the_looks_node", receipt.get("kept") and look_nodes.NODE_NAME in group.nodes,
          {"receipt": receipt, "paths": paths})
    scene_ = scene()
    first = add_camera(scene_, "First")
    look_system.apply(scene_, first, "ANAMORPHIC")
    applied = bokeh(first.data)
    add_camera(scene_, "Second", (5, 1.1))
    path = str(OUT / "look-owned-r6b.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True)
    bpy.ops.wm.open_mainfile(filepath=path)
    scene_ = bpy.context.scene
    receipt = look_system.clear(scene_, bpy.data.objects["Second"])
    check("its_camera_present_but_not_given_changes_nothing", look_system.STATE in scene_
          and bokeh(bpy.data.objects["First"].data) == applied and receipt.get("cleared") is False, receipt)
    look_system.clear(scene_, bpy.data.objects["First"])
    check("then_with_its_camera_take_off_finishes", look_system.STATE not in scene_
          and bokeh(bpy.data.objects["First"].data) == (7, 1.3), bokeh(bpy.data.objects["First"].data))


def r7_cases():
    """Codex round 7: a copied compositor's links are left by Clean with an override; a linked copy of the scene
    refuses an apply over the look it carries; a custom property on the look's group keeps it; a driver on another
    datablock reading the lens mark keeps it; Blender's other index spellings, and a driver variable reading a node
    by index, keep the look's node; a camera switch whose earlier look needs its own camera refuses."""
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    group, _made = look_nodes.compositing_group(scene_)
    look_nodes.output_of(group).inputs[0].links[0].is_muted = True
    look_system.apply(scene_, camera, "VINTAGE")
    copy = group.copy()
    scene_.compositing_node_group = copy
    bpy.data.node_groups.remove(group)
    before = sorted((l.from_node.name, l.to_node.name, l.is_muted) for l in copy.links)
    said = refused(lambda: look_system.apply(scene_, camera, "CLEAN", camera_values={"aperture_blades": 3}))
    check("a_copied_compositor_is_left_by_clean_with_an_override",   # Refused, or applied: the copy is left.
          sorted((l.from_node.name, l.to_node.name, l.is_muted) for l in copy.links) == before,
          {"before": before, "said": said})
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_nodes.compositing_group(scene_)
    look_system.apply(scene_, camera, "VINTAGE")
    bpy.ops.scene.new(type="LINK_COPY")
    linked = bpy.context.scene
    shared = linked.compositing_node_group == scene_.compositing_node_group
    said = refused(lambda: look_system.apply(linked, linked.camera or camera, "NOIR"))
    check("a_linked_copy_refuses_an_apply_over_the_look_it_carries", (said or not shared)
          and len([n for n in scene_.compositing_node_group.nodes if n.bl_idname == "CompositorNodeGroup"]) == 1,
          {"said": said, "shared": shared})
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_nodes.compositing_group(scene_)
    look_system.apply(scene_, camera, "VINTAGE")
    node = next(n for n in scene_.compositing_node_group.nodes if n.get(look_nodes.MARK))
    inner = node.node_tree
    inner["their_note"] = "keep"   # The person's own property on the look's group.
    receipt = look_system.clear(scene_, camera)
    check("a_custom_property_keeps_the_looks_group", receipt.get("kept") and inner.get("their_note") == "keep",
          receipt)
    scene_ = scene()
    first = add_camera(scene_, "First")
    look_system.apply(scene_, first, "VINTAGE", breathing=0.15)
    empty = bpy.data.objects.new("Reader", None)
    scene_.collection.objects.link(empty)
    reader = empty.driver_add("location", 0)
    var = reader.driver.variables.new()
    var.name, var.type = "base", "SINGLE_PROP"
    var.targets[0].id_type, var.targets[0].id = "CAMERA", first.data
    var.targets[0].data_path = '["%s"]' % look_system.BASE_LENS
    reader.driver.expression = "base"
    second = add_camera(scene_, "Second")
    look_system.clear(scene_, second)
    check("a_reader_on_another_datablock_keeps_the_mark", look_system.BASE_LENS in first.data,
          list(first.data.keys()))
    for spelling in ("nodes[+%d].outputs[0].default_value", "nodes[ %d].outputs[0].default_value"):
        scene_ = scene()
        camera = add_camera(scene_, "Camera")
        group, _made = look_nodes.compositing_group(scene_)
        look_system.apply(scene_, camera, "VINTAGE")
        value = group.nodes.new("ShaderNodeValue")
        index = list(group.nodes).index(value)
        group.driver_add(spelling % index).driver.expression = "frame"
        receipt = look_system.clear(scene_, camera)
        check("an_index_spelled_%s_keeps_the_node" % spelling.split("[")[1][:1].replace(" ", "space"),
              receipt.get("kept") and look_nodes.NODE_NAME in group.nodes, receipt)
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    group, _made = look_nodes.compositing_group(scene_)
    look_system.apply(scene_, camera, "VINTAGE")
    value = group.nodes.new("ShaderNodeValue")
    index = list(group.nodes).index(value)
    empty = bpy.data.objects.new("Reader", None)
    scene_.collection.objects.link(empty)
    var = empty.driver_add("location", 1).driver.variables.new()
    var.type = "SINGLE_PROP"
    var.targets[0].id_type, var.targets[0].id = "NODETREE", group
    var.targets[0].data_path = "nodes[%d].outputs[0].default_value" % index
    receipt = look_system.clear(scene_, camera)
    check("a_variable_reading_a_node_by_index_keeps_the_node", receipt.get("kept"), receipt)
    scene_ = scene()
    first = add_camera(scene_, "First")
    look_system.apply(scene_, first, "CLEAN", camera_values={"aperture_blades": 3})
    add_camera(scene_, "Second", (5, 1.1))
    path = str(OUT / "look-owned-r7.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True)
    bpy.ops.wm.open_mainfile(filepath=path)
    scene_ = bpy.context.scene
    said = refused(lambda: look_system.apply(scene_, bpy.data.objects["Second"], "CLEAN",
                                             camera_values={"aperture_blades": 5}))
    check("a_switch_whose_earlier_look_needs_its_camera_refuses", said
          and bpy.data.objects["First"].data.dof.aperture_blades == 3 and look_system.STATE in scene_, said)


def r8_cases():
    """Codex round 8: an apply over a node of the person's already named as the look's refuses (the output not moved);
    the look's node's own custom property keeps it; drivers reading the lens mark through the camera object, or from a
    material's node tree, keep the mark; an edited mark with the breathing curve removed stays; a reader through the
    scene's compositor path keeps the node; a group a driver reads is not deleted; after a reload a sole surviving
    copy of the camera data, the one holding the look's token, is taken off as the camera given, as before this fix
    (a stated limit: a renamed look camera must be found after a reload)."""
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    group, _made = look_nodes.compositing_group(scene_)
    theirs = group.nodes.new("CompositorNodeGroup")
    theirs.name = look_nodes.NODE_NAME   # The person's own node, already holding the name.
    output = look_nodes.output_of(group)
    place = output.location.x
    said = refused(lambda: look_system.apply(scene_, camera, "VINTAGE"))
    check("an_apply_over_their_node_of_the_name_refuses", said and output.location.x == place
          and look_system.STATE not in scene_, said)
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_nodes.compositing_group(scene_)
    look_system.apply(scene_, camera, "VINTAGE")
    node = next(n for n in scene_.compositing_node_group.nodes if n.get(look_nodes.MARK))
    node["their_note"] = "keep"
    receipt = look_system.clear(scene_, camera)
    check("the_nodes_own_custom_property_keeps_it", receipt.get("kept") and node.get("their_note") == "keep", receipt)
    for through in ("object", "material"):
        scene_ = scene()
        first = add_camera(scene_, "First")
        look_system.apply(scene_, first, "VINTAGE", breathing=0.15)
        if through == "object":
            owner = bpy.data.objects.new("Reader", None)
            scene_.collection.objects.link(owner)
            reader = owner.driver_add("location", 0)
            target, path = first, 'data["%s"]' % look_system.BASE_LENS
        else:
            owner = bpy.data.materials.new("Reader")
            owner.use_nodes = True
            value = owner.node_tree.nodes.new("ShaderNodeValue")
            reader = value.outputs[0].driver_add("default_value")
            target, path = first.data, '["%s"]' % look_system.BASE_LENS
        var = reader.driver.variables.new()
        var.name, var.type = "base", "SINGLE_PROP"
        var.targets[0].id_type = "OBJECT" if through == "object" else "CAMERA"
        var.targets[0].id, var.targets[0].data_path = target, path
        reader.driver.expression = "base"
        look_system.clear(scene_, add_camera(scene_, "Second"))
        check("a_reader_through_the_%s_keeps_the_mark" % through, look_system.BASE_LENS in first.data,
              list(first.data.keys()))
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_system.apply(scene_, camera, "VINTAGE", breathing=0.15)
    camera.data.animation_data.drivers.remove(camera.data.animation_data.drivers.find("lens"))
    camera.data[look_system.BASE_LENS] = 55.0   # The person removed the curve and changed the mark.
    look_system.clear(scene_, camera)
    check("an_edited_mark_stays", camera.data.get(look_system.BASE_LENS) == 55.0, list(camera.data.keys()))
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    group, _made = look_nodes.compositing_group(scene_)
    look_system.apply(scene_, camera, "VINTAGE")
    value = group.nodes.new("ShaderNodeValue")
    index = list(group.nodes).index(value)
    owner = bpy.data.objects.new("Reader", None)
    scene_.collection.objects.link(owner)
    var = owner.driver_add("location", 2).driver.variables.new()
    var.type = "SINGLE_PROP"
    var.targets[0].id_type, var.targets[0].id = "SCENE", scene_
    var.targets[0].data_path = "compositing_node_group.nodes[%d].outputs[0].default_value" % index
    receipt = look_system.clear(scene_, camera)
    check("a_reader_through_the_scene_keeps_the_node", receipt.get("kept"), receipt)
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_system.apply(scene_, camera, "ANAMORPHIC")
    applied = bokeh(camera.data)
    holder = bpy.data.objects.new("Holder", camera.data.copy())
    scene_.collection.objects.link(holder)
    scene_.camera = holder
    bpy.data.objects.remove(camera)
    bpy.data.cameras.remove(bpy.data.cameras["Camera"])
    path = str(OUT / "look-owned-r8.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True)
    bpy.ops.wm.open_mainfile(filepath=path)
    holder = bpy.data.objects["Holder"]
    look_system.clear(bpy.context.scene, holder)
    check("a_sole_surviving_copy_is_taken_off_as_before_after_a_reload", bokeh(holder.data) == (7, 1.3) != applied,
          bokeh(holder.data))


def _reader(target, id_type, path):
    owner = bpy.data.objects.new("Reader", None)
    bpy.context.scene.collection.objects.link(owner)
    var = owner.driver_add("location", 0).driver.variables.new()
    var.type = "SINGLE_PROP"
    var.targets[0].id_type, var.targets[0].id, var.targets[0].data_path = id_type, target, path
    return owner


def r9_cases():
    """Codex round 9: a driver reading the compositor through ``nodes.active``, or reading the look's own group,
    keeps the node; a reapply with breathing over an edited lens mark refuses; a look node in a frame of the person's
    is kept; a driver reading the look's ownership token keeps it."""
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    group, _made = look_nodes.compositing_group(scene_)
    look_system.apply(scene_, camera, "VINTAGE")
    node = next(n for n in group.nodes if n.get(look_nodes.MARK))
    group.nodes.active = node
    _reader(group, "NODETREE", "nodes.active.width")
    receipt = look_system.clear(scene_, camera)
    check("a_reader_of_nodes_active_keeps_the_node", receipt.get("kept") and node.name in group.nodes, receipt)
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    group, _made = look_nodes.compositing_group(scene_)
    look_system.apply(scene_, camera, "VINTAGE")
    node = next(n for n in group.nodes if n.get(look_nodes.MARK))
    inner = node.node_tree
    _reader(inner, "NODETREE", 'nodes["%s"].width' % inner.nodes[0].name)
    receipt = look_system.clear(scene_, camera)
    check("a_reader_of_the_looks_group_keeps_the_node", receipt.get("kept") and inner.users > 0, receipt)
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_system.apply(scene_, camera, "VINTAGE", breathing=0.15)
    camera.data.animation_data.drivers.remove(camera.data.animation_data.drivers.find("lens"))
    camera.data[look_system.BASE_LENS] = 70.0   # Their edit, with the curve gone.
    said = refused(lambda: look_system.apply(scene_, camera, "VINTAGE", breathing=0.15))
    check("breathing_over_an_edited_mark_refuses", said and camera.data[look_system.BASE_LENS] == 70.0, said)
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    group, _made = look_nodes.compositing_group(scene_)
    look_system.apply(scene_, camera, "VINTAGE")
    node = next(n for n in group.nodes if n.get(look_nodes.MARK))
    frame = group.nodes.new("NodeFrame")
    node.parent = frame   # The person's frame.
    receipt = look_system.clear(scene_, camera)
    check("a_look_node_in_their_frame_is_kept", receipt.get("kept") and node.name in group.nodes
          and node.parent == frame, receipt)
    scene_ = scene()
    first = add_camera(scene_, "First")
    look_system.apply(scene_, first, "ANAMORPHIC")
    token = json.loads(scene_[look_system.STATE])["camera_token"]   # The camera's own entry.
    _reader(first.data, "CAMERA", '["%s"]["%s"]' % (look_system.OWNER, token))
    look_system.clear(scene_, add_camera(scene_, "Second"))
    check("a_reader_of_the_token_keeps_it", token in (first.data.get(look_system.OWNER) or {}),
          list(first.data.keys()))


def r10_cases():
    """Codex round 10: a value of the person's at the look's lens-record key is left by an apply without breathing; a
    keyed lens mark, and one a scripted driver reads through ``self``, stay on Take Off from another camera."""
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    note = json.dumps({"note": "lens calibration"})
    camera.data[look_system.LENS_DRIVER] = note
    look_system.apply(scene_, camera, "VINTAGE")
    look_system.clear(scene_, camera)
    check("their_value_at_the_record_key_stays", camera.data.get(look_system.LENS_DRIVER) == note,
          list(camera.data.keys()))
    for how in ("keyed", "self"):
        scene_ = scene()
        first = add_camera(scene_, "First")
        look_system.apply(scene_, first, "VINTAGE", breathing=0.15)
        if how == "keyed":
            first.data.keyframe_insert('["%s"]' % look_system.BASE_LENS, frame=1)
        else:
            reader = first.data.driver_add("clip_end")
            reader.driver.use_self = True
            reader.driver.expression = "self.clip_start * 1000"
        look_system.clear(scene_, add_camera(scene_, "Second"))
        check("a_%s_mark_stays" % how, look_system.BASE_LENS in first.data, list(first.data.keys()))


def r11_cases():
    """Codex round 11: breathing over a value of the person's at the record key refuses; a self driver elsewhere keeps
    the lens mark; a compositing group another scene uses keeps the look's node (its output link is not re-muted);
    an edited ownership entry stays."""
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    note = json.dumps({"note": "lens calibration"})
    camera.data[look_system.LENS_DRIVER] = note
    said = refused(lambda: look_system.apply(scene_, camera, "VINTAGE", breathing=0.15))
    check("breathing_over_their_record_key_refuses", said and camera.data.get(look_system.LENS_DRIVER) == note, said)
    scene_ = scene()
    first = add_camera(scene_, "First")
    look_system.apply(scene_, first, "VINTAGE", breathing=0.15)
    reader = bpy.data.objects.new("Reader", None)
    scene_.collection.objects.link(reader)
    reader.parent = first
    driver = reader.driver_add("location", 0).driver
    driver.use_self, driver.expression = True, "self.location[1]"
    look_system.clear(scene_, add_camera(scene_, "Second"))
    check("a_self_driver_elsewhere_keeps_the_mark", look_system.BASE_LENS in first.data, list(first.data.keys()))
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    group, _made = look_nodes.compositing_group(scene_)
    look_nodes.output_of(group).inputs[0].links[0].is_muted = True
    look_system.apply(scene_, camera, "VINTAGE")
    other = bpy.data.scenes.new("Other")
    other.compositing_node_group = group   # The person's other scene uses the same group.
    receipt = look_system.clear(scene_, camera)
    check("a_group_another_scene_uses_keeps_the_node", receipt.get("kept") and look_nodes.NODE_NAME in group.nodes,
          receipt)
    scene_ = scene()
    camera = add_camera(scene_, "Camera")
    look_system.apply(scene_, camera, "ANAMORPHIC")
    token = json.loads(scene_[look_system.STATE])["camera_token"]
    camera.data[look_system.OWNER][token] = "their note"
    look_system.clear(scene_, camera)
    check("an_edited_ownership_entry_stays", (camera.data.get(look_system.OWNER) or {}).get(token) == "their note",
          list(camera.data.keys()))


def main():
    try:
        for phase in (r6_cases, r7_cases, r8_cases, r9_cases, r10_cases, r11_cases):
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
    (OUT / "look-owned-review.json").write_text(json.dumps(REPORT, indent=1, default=str), encoding="utf-8")
    print("ANGELO_LOOK_REVIEW", "PASS" if REPORT["success"] else "FAIL", REPORT.get("failed_checks"))
    sys.exit(0 if REPORT["success"] else 1)


main()
