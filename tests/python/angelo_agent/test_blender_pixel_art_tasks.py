# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The live eval's pixel-art set in Blender, without a provider (eval_pixel_art_tasks; doc/angelo/pixel_art.rst).

Run by ``run_native_suites.py --include test_blender_pixel_art_tasks`` (BACKGROUND). For every task of the set: the
fixture builds its prop through the harness's own registry (``survey_fixtures``); ``pixel_art_on`` (through
``survey_checks``) fails the prop as built; Angelo's Pixel Art set-up with the settings the prompt asks for makes it
pass (a held-out task only the first: it is never run through Pixel Art before the live trials). Also: a pixel-art texture whose texels are uneven, a remeshed prop and a wrong palette each fail. So the
grading can tell a done task from an undone one before any billed trial. Also exercises setup rollback, native bake
destination and UV guards, palette colour, agent receipts, and Make Undo/Redo. No provider, account or network.
Writes results.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import traceback
from pathlib import Path
from unittest.mock import patch

import bpy
import numpy as np
from mathutils import Color

assert bpy.app.background and "--factory-startup" in sys.argv
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ["ANGELO_QA_DIR"])
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import pixel_art  # noqa: E402
from angelo_agent import bake_maps_steps, pixel_art_bake, pixel_art_history, pixel_art_layout  # noqa: E402
from angelo_agent import pixel_art_paint, pixel_art_ui, uv_layout, uv_layout_refusals  # noqa: E402
import eval_pixel_art_tasks as tasks  # noqa: E402
import survey_checks  # noqa: E402
import survey_fixtures  # noqa: E402
from pixel_art_fixtures import mesh as _mesh, refused as _refused, state as _state  # noqa: E402

report = {"checks": {}, "observed": {}, "binary": bpy.app.binary_path, "success": False}
SCENE = bpy.context.scene


def check(name, condition, **observed):
    report["checks"][name] = bool(condition)
    if observed:
        report["observed"][name] = observed


def grade(task):
    result_check = task["result_checks"][0]
    return survey_checks.KINDS[result_check["kind"]](bpy, SCENE, None, result_check)


def spec_for(task):
    """The set-up a person would choose from the prompt's own words."""
    result_check = task["result_checks"][0]
    spec = {"colours": result_check["colours"] or 32}
    if result_check.get("density"):
        spec["density"] = result_check["density"]
    if result_check.get("palette"):
        spec["palette"] = " ".join(result_check["palette"])
    return spec


def transactional_setup():
    obj = _mesh("Rollback fixture")
    mesh = obj.data
    unrelated = _mesh("Other selection")
    unrelated.select_set(True)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    for name in ("Paint UV", "PixelArt.new", "Detail UV"):
        uv = mesh.uv_layers.new(name=name)
        for index, corner in enumerate(uv.uv):
            corner.vector = (index / 10, (index * 2 % 9) / 9)
        uv.pin_ensure().data[1].value = True
    mesh.uv_layers.active = mesh.uv_layers["Detail UV"]
    mesh.uv_layers["Paint UV"].active_render = True
    marker = mesh.attributes.new("PixelArt", "FLOAT", "POINT")
    marker.data[0].value = 0.375
    for sequence in (mesh.vertices, mesh.edges, mesh.polygons):
        for element in sequence:
            element.select = element.index % 2 == 0
    slot_count = 37
    for index in range(slot_count):
        mesh.materials.append(bpy.data.materials.new(f"Ceramic {index}"))
    mesh.polygons.foreach_set("material_index", [7, slot_count - 1])
    index_pointer = mesh.attributes["material_index"].as_pointer()
    mesh.attributes.active = mesh.attributes.new("Wear", "FLOAT", "FACE")   # After material_index, and active.
    for index, name in ((0, "Override"), (slot_count - 1, "Dormant override")):
        slot = obj.material_slots[index]
        slot.link = "OBJECT"
        slot.material = bpy.data.materials.new(name)
    obj.material_slots[slot_count - 1].link = "DATA"
    obj.active_material_index = slot_count - 1
    prior = bpy.data.palettes.new("My only paint palette")
    prior.use_fake_user = False
    canvas = bpy.data.images.new("My old canvas", 8, 8)
    pixel_art_history.apply(SCENE, ("MATERIAL", "LINEAR", canvas, prior))
    before = _state(obj)
    reached = []

    def late_readback(target, **kwargs):
        reached.append(target == obj and len(mesh.materials) == 1 and target.active_material.name.startswith(obj.name)
                       and SCENE.tool_settings.image_paint.canvas != canvas and prior.users > 0)
        raise pixel_art.Refusal(pixel_art_bake.BAKE_RESULT)

    with patch.object(pixel_art, "facts", late_readback):
        refused = _refused(obj, {"source": "BLANK", "density": 16}, pixel_art_bake.BAKE_RESULT)
    check("late_refusal_restores_uvs_selection_slots_paint_and_ids",
          refused and reached == [True] and _state(obj) == before and marker.data[0].value == 0.375)
    held_uv = tuple(tuple(c.vector) for c in mesh.uv_layers["PixelArt.new"].uv)
    receipt = pixel_art.setup(obj, {"source": "BLANK", "density": 16})
    check("many_slots_collapse_in_place", len(mesh.materials) == len(obj.material_slots) == 1
          and mesh.attributes["material_index"].as_pointer() == index_pointer
          and tuple(item.value for item in mesh.attributes["material_index"].data) == (0, 0)
          and obj.material_slots[0].link == "DATA" and mesh.attributes.active == mesh.attributes["Wear"])
    check("existing_uv_and_non_uv_names_preserved",
          receipt["uv_map"] != "PixelArt" and mesh.attributes["PixelArt"].data[0].value == 0.375
          and tuple(tuple(c.vector) for c in mesh.uv_layers["PixelArt.new"].uv) == held_uv
          and prior.users > 0)

    linked = bpy.data.objects.new("Shared data", mesh)
    SCENE.collection.objects.link(linked)
    linked.material_slots[0].link = "OBJECT"
    linked.material_slots[0].material = bpy.data.materials.new("Linked instance only")
    before = _state(obj)
    kept_material = linked.material_slots[0].material
    check("shared_mesh_refuses_before_edits",
          _refused(obj, {"source": "BLANK"}, pixel_art.SHARED) and before == _state(obj)
          and linked.material_slots[0].material == kept_material)

    source = _mesh("Library mesh")
    path = str(OUT / "pixel-override.blend")
    bpy.data.libraries.write(path, {source.data})
    with bpy.data.libraries.load(path, link=True) as (_, transfer):
        transfer.meshes = [source.data.name]
    holder = bpy.data.objects.new("Override target", transfer.meshes[0])
    SCENE.collection.objects.link(holder)
    override = transfer.meshes[0].override_create(remap_local_usages=True)
    check("library_override_refuses", holder.data == override
          and _refused(holder, {"source": "BLANK"}, pixel_art.NOT_EDITABLE))


def _geometry_node(obj, kind, socket, value):
    tree = bpy.data.node_groups.new(kind, "GeometryNodeTree")
    tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    node = tree.nodes.new(kind)
    node.inputs[socket].default_value = value
    tree.links.new(tree.nodes.new("NodeGroupInput").outputs[0], node.inputs["Geometry"])
    tree.links.new(node.outputs["Geometry"], tree.nodes.new("NodeGroupOutput").inputs[0])
    obj.modifiers.new(kind, "NODES").node_group = tree


def _image_pixels(image):
    values = np.empty(len(image.pixels), dtype=np.float32)
    image.pixels.foreach_get(values)
    return values


def bake_safety_and_colour():
    obj = _mesh("Mixed shader surfaces")
    material = bpy.data.materials.new("Metal")
    bsdf = material.node_tree.nodes.get("Principled BSDF")
    bsdf.inputs["Metallic"].default_value = 1.0
    bsdf.inputs["Base Color"].default_value = (0.1, 0.25, 0.7, 1)
    source = bpy.data.images.new("Artist image", 16, 16, alpha=True)
    source.generated_color = (1.0, 0.0, 1.0, 1.0)
    nodes = material.node_tree.nodes
    for image in (source, bpy.data.images.new("Other source image", 8, 8)):
        texture = nodes.new("ShaderNodeTexImage")
        texture.image = image
        nodes.active = texture
    nodes.active = bsdf
    node_state = tuple((node.name, node.select, node.show_texture) for node in nodes)
    original_pixels = _image_pixels(source)
    obj.data.materials.append(material)

    group = bpy.data.node_groups.new("Grouped light", "ShaderNodeTree")
    group.interface.new_socket("Shader", in_out="OUTPUT", socket_type="NodeSocketShader")
    emitter = group.nodes.new("ShaderNodeEmission")
    emitter.inputs["Color"].default_value = (0.65, 0.075, 0.2, 1)
    group.links.new(emitter.outputs[0], group.nodes.new("NodeGroupOutput").inputs["Shader"])
    glow = bpy.data.materials.new("Lamp")
    tree = glow.node_tree
    instance = tree.nodes.new("ShaderNodeGroup")
    instance.node_tree = group
    tree.links.new(instance.outputs[0], tree.get_output_node("CYCLES").inputs["Surface"])
    obj.data.materials.append(glow)
    obj.data.polygons[1].material_index = 1
    SCENE.cycles.use_sample_subset = True
    SCENE.cycles.sample_offset = 23
    SCENE[pixel_art_bake.STALE] = [411, 419]
    before = _state(obj)

    # Simulate an image-table change after the shared Python preparation, once for each native pass.
    prepare = bake_maps_steps.StepRun.operator_properties
    for channel in ("BASE_COLOR", "EMISSION"):
        def redirect(step, *args, **kwargs):
            props = prepare(step, *args, **kwargs)
            if step.step.emits == channel:
                step.plan.target.material_slots[0].material.node_tree.nodes.active.image = source
            return props
        with patch.object(bake_maps_steps.StepRun, "operator_properties", redirect):
            refused = _refused(obj, {"density": 12})
        check("native_destination_guard_" + channel, refused and _state(obj) == before
              and np.array_equal(_image_pixels(source), original_pixels))

    def zero_pass(plan, channel, side, uv_map):
        return np.zeros((side * side, 4), dtype=np.float32)

    with patch.object(pixel_art_bake, "_pass", zero_pass):
        check("empty_pass_never_publishes", _refused(obj, {"density": 12}, pixel_art_bake.BAKE_NO_COVERAGE)
              and _state(obj) == before)
    with patch.object(bake_maps_steps.StepRun, "wrote", return_value=False):
        check("unwritten_pass_never_publishes", _refused(obj, {"density": 12}, pixel_art_bake.BAKE_NO_COVERAGE)
              and _state(obj) == before)
    result = pixel_art.setup(obj, {"density": 12})
    expected = {pixel_art.pam.to_hex(Color(rgb).from_scene_linear_to_srgb())
                for rgb in ((0.1, 0.25, 0.7), (0.65, 0.075, 0.2))}
    check("metal_and_grouped_emission", expected <= set(result["palette"]), palette=result["palette"])
    check("bake_restores_artist_state", list(SCENE[pixel_art_bake.STALE]) == [411, 419]
          and SCENE.cycles.use_sample_subset and SCENE.cycles.sample_offset == 23 and nodes.active == bsdf
          and tuple((node.name, node.select, node.show_texture) for node in nodes) == node_state
          and np.array_equal(_image_pixels(source), original_pixels))
    SCENE.pop(pixel_art_bake.STALE)
    SCENE.cycles.use_sample_subset = False
    SCENE.cycles.sample_offset = 0

    obj = _mesh("Evaluated material")
    _geometry_node(obj, "GeometryNodeSetMaterial", "Material", material)
    before = _state(obj)
    refused = _refused(obj, {"density": 12}, pixel_art_bake.BAKE_RESULT)
    after = _state(obj)
    unchanged = np.array_equal(_image_pixels(source), original_pixels)
    check("set_material_keeps_the_artists_image", refused and after == before and unchanged, refused_as_expected=refused,
          state_fields_changed={i: (repr(was)[:300], repr(now)[:300])
                                for i, (was, now) in enumerate(zip(before, after)) if was != now},
          image_unchanged=unchanged)
    obj = _mesh("Lost UV")
    obj.data.uv_layers.new(name="Surviving map")
    obj.data.materials.append(material)
    _geometry_node(obj, "GeometryNodeRemoveAttribute", "Name", pixel_art.UV_MAP)
    before = _state(obj)
    check("evaluated_mesh_loses_only_the_named_uv",
          _refused(obj, {"density": 12}, pixel_art_bake.BAKE_UV) and _state(obj) == before)


def size_and_retry():
    obj = _mesh("Long translation")
    obj.location = (1e12, -1e11, 1e12)
    receipt = pixel_art.setup(obj, {"density": 20, "source": "BLANK"})
    check("density_survives_world_translation", abs(receipt["density_px_per_m"]["mean"] - 20) < 0.01)
    receipt = pixel_art.setup(obj, {"density": 24, "source": "BLANK", "unwrap": "KEEP"})
    check("keep_existing_charts", receipt["uv_map"] != "PixelArt" and len(obj.data.uv_layers) == 2)
    obj = _mesh("Oversize surface")
    obj.scale = (1e10, 1e10, 1e10)
    before = _state(obj)
    check("oversize_scale_refused", _refused(obj, {"source": "BLANK"}, pixel_art_layout.TOO_DENSE)
          and _state(obj) == before)
    real_layout = uv_layout.run
    for method in ("SMART", "SEAMS"):
        obj = _mesh("Rolled back unwrap")
        attempts = []

        def rolled_back(objects, spec):
            attempts.append(spec["unwrap"])
            if len(attempts) == 1:
                raise uv_layout_refusals.Refusal(uv_layout_refusals.TOO_WIDE, count=1, density="16", span="1.2")
            return real_layout(objects, spec)

        with patch.object(uv_layout, "run", rolled_back):
            pixel_art.setup(obj, {"source": "BLANK", "unwrap": method, "density": 16})
        check("retry_uses_" + method, attempts[:2] == [method, method])
    obj = _mesh("Collapsed snap")
    with patch.object(pixel_art.pam, "snap_corners", lambda coords, *_: np.zeros_like(coords)):
        check("collapsed_snap_refused_before_bake", _refused(obj, {"snap": "CORNERS"}, pixel_art_layout.BAD_UVS)
              and not obj.data.uv_layers)
    # Review r2bc M4: one triangle of a quad collapsed (its middle corner on the line of the other two), or folded
    # across it, while the face keeps UV area.
    for name, across in (("collapsed", 0.0), ("folded", 0.5)):
        obj = _mesh("Triangle " + name)
        a, b, c = obj.data.loop_triangles[0].loops

        def snap(coords, *_size, a=a, b=b, c=c, across=across):
            coords = coords.copy()
            middle = (coords[a] + coords[c]) * 0.5
            coords[b] = middle + (middle - coords[b]) * across   # On the line, or mirrored half way past it.
            return coords
        with patch.object(pixel_art.pam, "snap_corners", snap):
            check("triangle_%s_refused_before_bake" % name,
                  _refused(obj, {"snap": "CORNERS", "source": "BLANK"}, pixel_art_layout.BAD_UVS) and not obj.data.uv_layers)


def _operators():
    for cls in (pixel_art_ui.ANGELO_OT_pixel_art, pixel_art_ui.ANGELO_OT_pixel_art_check):
        if not hasattr(bpy.types, cls.__name__):
            bpy.utils.register_class(cls)
    if not hasattr(bpy.types.WindowManager, "angelo_pixel_art_receipt"):
        bpy.types.WindowManager.angelo_pixel_art_receipt = bpy.props.StringProperty(options={"SKIP_SAVE", "HIDDEN"})


def operator_receipts_and_undo():
    _operators()
    pixel_art_history.register()
    obj = _mesh("Make and Undo")
    canvas = bpy.data.images.new("My canvas", 16, 16)
    palette = bpy.data.palettes.new("My midtone")
    palette.use_fake_user = False
    swatch = palette.colors.new()
    swatch.color = Color((128 / 255,) * 3).from_srgb_to_scene_linear()
    palette.colors.active = swatch
    pixel_art_history.apply(SCENE, ("MATERIAL", "LINEAR", canvas, palette))
    before = ("MATERIAL", "LINEAR", canvas.name, palette.name)
    bpy.context.preferences.edit.use_global_undo = True
    bpy.ops.ed.undo_push(message="Before Make Pixel Art")
    receipt = pixel_art_ui.CardActions(obj).run({"density": 16, "source": "BLANK", "from_palette": palette.name})
    after = ("IMAGE", "CLOSEST", receipt["image"], receipt["palette_name"])
    image, _ = pixel_art.pixel_image(obj)
    new_palette = SCENE.tool_settings.image_paint.palette
    painted = np.rint(_image_pixels(image).reshape(-1, 4)[0, :3] * 255).astype(int)
    pixel_art_paint.take(bpy.context, (128 / 255,) * 3)
    check("blender_midtone_matches_bytes_and_pencil", receipt["palette"] == ["#808080"]
          and np.all(painted == 128) and np.allclose(new_palette.colors.active.color, swatch.color)
          and np.allclose(pixel_art_paint.ink(bpy.context), painted / 255)
          and len(new_palette.colors) == 1 and palette.users > 0)

    def paint_state():
        mode, interpolation, image, block = pixel_art_history.settings(bpy.context.scene)
        return mode, interpolation, image.name if image else None, block.name if block else None

    name = obj.name
    undo = bpy.ops.ed.undo()
    check("one_undo_of_make", undo == {"FINISHED"} and paint_state() == before
          and not bpy.data.objects[name].data.uv_layers and bpy.data.images.get(after[2]) is None)
    redo = bpy.ops.ed.redo()
    check("one_redo_of_make", redo == {"FINISHED"} and paint_state() == after
          and pixel_art.pixel_image(bpy.data.objects[name])[0].name == after[2])
    bpy.ops.angelo.pixel_art_check()
    manager = bpy.context.window_manager
    previous = json.loads(manager.angelo_pixel_art_receipt)
    for invalid in ({"colours": 1}, {"colours": 257}, {"spec_json": '{"density": 4096.00001}'},
                    {"spec_json": '{"colours": true}'}):
        try:
            result = bpy.ops.angelo.pixel_art(**invalid)
        except RuntimeError:
            result = {"CANCELLED"}
        refused = json.loads(manager.angelo_pixel_art_receipt)
        check("invalid_agent_" + str(invalid), result == {"CANCELLED"} and refused["status"] == "REFUSED"
              and refused["operation"] == "pixel_art" and refused["run_id"] != previous["run_id"]
              and refused["object_uid"] == previous["object_uid"] and "checks" not in refused)
        previous = refused
    result = bpy.ops.angelo.pixel_art(spec_json='{"density": 16, "colours": 2, "source": "BLANK"}')
    finished = json.loads(manager.angelo_pixel_art_receipt)
    check("raw_agent_spec_succeeds", result == {"FINISHED"} and finished["status"] == "FINISHED"
          and finished["run_id"] != previous["run_id"] and finished["object_uid"] == previous["object_uid"])
    obj = _mesh("Make, paint and Undo")   # Review r2bc M2: the card's Start Painting is part of Make's Undo step.
    bpy.ops.ed.undo_push(message="Before painting Make")
    pixel_art_ui.CardActions(obj).run({"density": 16, "source": "BLANK", "start_painting": True})
    name, modes = obj.name, [obj.mode]
    for step in (bpy.ops.ed.undo, bpy.ops.ed.redo):
        step()
        modes.append((bpy.data.objects[name].mode, len(bpy.data.objects[name].data.uv_layers)))
    check("card_start_painting_is_in_makes_undo_step",
          modes == ["TEXTURE_PAINT", ("OBJECT", 0), ("TEXTURE_PAINT", 1)], modes=modes)


def verifier_controls(rock):
    _operators()
    survey_fixtures.apply(bpy, SCENE, rock["fixtures"][0])
    obj = SCENE.objects[tasks.EVAL_PROP]
    original = pixel_art.setup(obj, spec_for(rock))
    image = bpy.data.images[original["image"]]
    uv = obj.data.uv_layers[original["uv_map"]]
    uv.name, uv.active_render = "Artist Atlas", True
    custom = bpy.data.materials.new("A hand-built graph")
    tree = custom.node_tree
    output = tree.get_output_node("CYCLES")
    pixel_node = tree.nodes.new("ShaderNodeTexImage")
    pixel_node.image = image
    pixel_node.interpolation = "Closest"
    reroute = tree.nodes.new("NodeReroute")
    emission = tree.nodes.new("ShaderNodeEmission")
    tree.links.new(pixel_node.outputs["Color"], reroute.inputs[0])
    tree.links.new(reroute.outputs[0], emission.inputs["Color"])
    tree.links.new(emission.outputs[0], output.inputs["Surface"])
    obj.data.materials[0] = custom
    passed, found = grade(rock)
    check("alternate_visible_graph_and_implicit_uv_pass", passed and found["uv_map"] == "Artist Atlas", found=found)

    width, height = image.size
    cover = pixel_art_layout.coverage(obj.data, pixel_art_layout.uv_coords(uv), width, height).ravel()
    pixels = _image_pixels(image).reshape(-1, 4)
    pixels[np.flatnonzero(cover == 0)[0]] = (1.0, 0.0, 1.0, 1.0)
    image.pixels.foreach_set(pixels.ravel())
    check("unused_off_palette_texel_does_not_count", grade(rock)[0])
    index = np.flatnonzero(cover)[0]
    kept = pixels[index].copy()
    pixels[index] = (1.0, 0.0, 1.0, 1.0)
    image.pixels.foreach_set(pixels.ravel())
    check("sampled_off_palette_texel_fails", not grade(rock)[0])
    pixels[index] = kept
    image.pixels.foreach_set(pixels.ravel())

    bsdf = tree.nodes.get("Principled BSDF")
    tree.links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])
    fail, found = grade(rock)
    bpy.ops.angelo.pixel_art_check()
    receipt = json.loads(bpy.context.window_manager.angelo_pixel_art_receipt)
    check("unused_closest_texture_fails_both_verifiers", not fail and not found["image"]
          and not any(item["passed"] for item in receipt["checks"]))
    tree.links.new(emission.outputs[0], output.inputs["Surface"])
    obj.data.vertices[0].co.x += 0.01
    obj.data.update()
    check("same_counts_changed_geometry_fails", not grade(rock)[0])


def originals_kept_for_save():
    """AUD-PX-05: the person's materials (here one used by this mesh only, twice) would have no user after Make and
    vanish on save; they are kept in a scene property. The receipt names the view transform (FLAT is exact only under
    Standard). A Make refused after they were kept keeps nothing (review r2a N5)."""
    obj = _mesh("Kept materials")
    mine = bpy.data.materials.new("Only mine")
    obj.data.materials.append(mine)
    obj.data.materials.append(mine)
    bpy.context.view_layer.objects.active = obj
    receipt = pixel_art.setup(obj, {"density": 16.0, "colours": 8, "source": "BLANK", "shading": "FLAT"})
    kept = bpy.context.scene.get(pixel_art_history.KEPT_MATERIALS) or {}
    check("replaced_material_keeps_a_user", mine.users >= 1 and mine in list(kept.values()), users=mine.users)
    check("receipt_names_the_view_transform",
          receipt.get("view_transform") == bpy.context.scene.view_settings.view_transform)
    other = _mesh("Refused keeps nothing")
    theirs = bpy.data.materials.new("Theirs")
    other.data.materials.append(theirs)
    users = theirs.users
    before, held = len(bpy.context.scene.get(pixel_art_history.KEPT_MATERIALS) or {}), []

    def late_readback(*_args, **_kwargs):   # After the material swap kept "Theirs": the rollback must let it go.
        held.append(theirs in list((bpy.context.scene.get(pixel_art_history.KEPT_MATERIALS) or {}).values()))
        raise pixel_art.Refusal(pixel_art_bake.BAKE_RESULT)
    with patch.object(pixel_art, "facts", late_readback):
        refused = _refused(other, {"density": 16.0, "colours": 8, "source": "BLANK"}, pixel_art_bake.BAKE_RESULT)
    after = len(bpy.context.scene.get(pixel_art_history.KEPT_MATERIALS) or {})
    check("refused_make_keeps_nothing", refused and held == [True] and theirs.users == users and after == before,
          users=theirs.users, held=held, kept=(before, after))


def run():
    for task in tasks.build_pixel_art_tasks():
        survey_fixtures.apply(bpy, SCENE, task["fixtures"][0])
        before, found = grade(task)
        check(task["id"] + "_fails_as_built", not before, found=found)
        if task.get("held_out"):
            continue   # Held out: never run through Pixel Art before the live trials (eval_pixel_art_tasks).
        obj = SCENE.objects[tasks.EVAL_PROP]
        receipt = pixel_art.setup(obj, spec_for(task))
        after, found = grade(task)
        check(task["id"] + "_passes_after_pixel_art", after, found=found, ms=receipt["milliseconds"])
    # Each failure the grading must see, on the crate after a correct set-up.
    crate = tasks.build_pixel_art_tasks()[0]
    survey_fixtures.apply(bpy, SCENE, crate["fixtures"][0])
    obj = SCENE.objects[tasks.EVAL_PROP]
    pixel_art.setup(obj, {"colours": 32})
    layer = obj.data.uv_layers["PixelArt"]
    biggest = max(obj.data.polygons, key=lambda p: p.area)   # Its UVs shrunk: its texels five times the rest.
    for index in biggest.loop_indices:
        uv = layer.uv[index].vector
        layer.uv[index].vector = (uv[0] * 0.2, uv[1] * 0.2)
    uneven, found = grade(crate)
    check("uneven_texels_fail", not uneven, found=found)
    survey_fixtures.apply(bpy, SCENE, crate["fixtures"][0])
    obj = SCENE.objects[tasks.EVAL_PROP]
    pixel_art.setup(obj, {"colours": 32})
    obj.modifiers.new("Sub", "SUBSURF")
    with bpy.context.temp_override(object=obj, active_object=obj):
        bpy.ops.object.modifier_apply(modifier="Sub")
    remeshed, found = grade(crate)
    check("remeshed_fails", not remeshed, found=found)
    rock = tasks.build_pixel_art_tasks()[2]
    survey_fixtures.apply(bpy, SCENE, rock["fixtures"][0])
    pixel_art.setup(SCENE.objects[tasks.EVAL_PROP], {"colours": 8})   # Its own 8 colours, not the asked ones.
    wrong, found = grade(rock)
    check("wrong_palette_fails", not wrong, found=found)
    verifier_controls(rock)
    transactional_setup()
    bake_safety_and_colour()
    size_and_retry()
    originals_kept_for_save()   # Before the Undo/file-load checks, which replace the scene SCENE names.
    operator_receipts_and_undo()


try:
    run()
    report["success"] = all(report["checks"].values()) and bool(report["checks"])
except Exception:
    report["error"] = traceback.format_exc()
    traceback.print_exc()
finally:
    (OUT / "results.json").write_text(json.dumps(report, indent=2, default=str))
failed = sorted(name for name, passed in report["checks"].items() if not passed)
print("PIXEL_ART_TASKS failed checks:", json.dumps(failed))
assert report["success"], failed or report.get("error")
