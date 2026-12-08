# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A chat chooses its own destination when writing data another chat prepared.

Use run_native_suites.py. The receipt requires files from Blender's writers, since a
successful operator return can also mean a packed bake or a write refused after the job starts.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import time
import traceback
import uuid
from pathlib import Path

import addon_utils
import bpy
from _bpy import _angelo_guard

from confinement_attacks_admit import admit
from qa_waits import timeout_scale

OUT = Path(os.environ["ANGELO_QA_DIR"])
STATE = OUT / "state"
os.environ["ANGELO_STATE_DIR"] = str(STATE)
REPORT = {"success": False, "checks": {}, "details": {}, "skipped": {}}


def check(name, passed, detail=None):
    REPORT["checks"][name] = bool(passed)
    if detail is not None:
        REPORT["details"][name] = detail


def render_cases(script, workspace):
    scene = bpy.context.scene
    scene.render.engine = 'BLENDER_WORKBENCH'
    scene.render.resolution_x = scene.render.resolution_y = 16
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    made = script("a", "copy-scene", "bpy.context.scene.copy().name = 'Shared Render'")
    shared = bpy.data.scenes.get("Shared Render")
    check("a_made_the_render_scene", made.get("ran") and shared and _angelo_guard.script_originated(shared), made)
    rendered = script("b", "render-shared", """
scene = bpy.data.scenes['Shared Render']
scene.render.filepath = OWN + '/shared.png'
out = sorted(bpy.ops.render.render(write_still=True, scene=scene.name))
""")
    target = workspace / "shared.png"
    check("b_rendered_as_scene_with_only_a_filepath", rendered.get("out") == ["FINISHED"]
          and target.is_file() and target.read_bytes().startswith(b"\x89PNG"), rendered)

    # Copy's name is assigned by Blender, so this exercises maker fallback without an explicit rename.
    made = script("a", "make-template-scene", "out = bpy.context.scene.copy().name")
    name = made.get("out")
    check("a_made_the_template_scene", name and _angelo_guard.script_originated(bpy.data.scenes[name]), made)
    rendered = script("b", "template-render", """
scene = bpy.data.scenes[SCENE]
scene.render.filepath = OWN + '/templated-{scene_name}.png'
out = sorted(bpy.ops.render.render(write_still=True, scene=scene.name))
""", SCENE=name)
    target = workspace / f"templated-{name}.png"
    check("b_rendered_an_a_made_scene_through_its_name_template", rendered.get("out") == ["FINISHED"]
          and target.is_file() and target.read_bytes().startswith(b"\x89PNG"), rendered)

    reformatted = script("a", "person-format", "bpy.context.scene.render.image_settings.file_format = 'JPEG'")
    check("a_changed_only_the_persons_format", reformatted.get("ran")
          and not _angelo_guard.script_originated(scene) and scene.render.image_settings.file_format == 'JPEG',
          reformatted)
    rendered = script("b", "render-persons", """
bpy.context.scene.render.filepath = OWN + '/persons.jpg'
out = sorted(bpy.ops.render.render(write_still=True))
""")
    target = workspace / "persons.jpg"
    check("b_rendered_with_the_format_a_set", rendered.get("out") == ["FINISHED"]
          and target.is_file() and target.read_bytes().startswith(b"\xff\xd8"), rendered)


def geometry_nodes_cases(script, a_workspace, b_workspace):
    made = script("a", "make-geometry-bakes", """
tree = bpy.data.node_groups.new('Shared Bake', 'GeometryNodeTree')
tree.interface.new_socket('Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
tree.interface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
enter = tree.nodes.new('NodeGroupInput')
leave = tree.nodes.new('NodeGroupOutput')
sim_in = tree.nodes.new('GeometryNodeSimulationInput')
sim_out = tree.nodes.new('GeometryNodeSimulationOutput')
sim_in.pair_with_output(sim_out)
node = tree.nodes.new('GeometryNodeBake')
node.bake_items.new('GEOMETRY', 'Geometry')
tree.links.new(enter.outputs['Geometry'], sim_in.inputs['Geometry'])
tree.links.new(sim_in.outputs['Geometry'], sim_out.inputs['Geometry'])
tree.links.new(sim_out.outputs['Geometry'], node.inputs[0])
tree.links.new(node.outputs[0], leave.inputs['Geometry'])
bpy.ops.mesh.primitive_cube_add()
obj = bpy.context.object
obj.name = 'Shared Bake'
mod = obj.modifiers.new('Bake', 'NODES')
mod.node_group = tree
mod.bake_target = 'DISK'
bpy.context.view_layer.update()
next(bake for bake in mod.bakes if bake.node == node).bake_mode = 'STILL'
""")
    obj = bpy.data.objects.get("Shared Bake")
    check("a_made_the_geometry_nodes_object", made.get("ran") and obj and _angelo_guard.script_originated(obj), made)
    baked = script("b", "bake-modifier-folder", """
bpy.context.object.modifiers['Bake'].bake_directory = OWN + '/modifier-bakes'
out = sorted(bpy.ops.object.simulation_nodes_cache_bake())
""")
    check("b_baked_with_only_a_modifier_directory", baked.get("out") == ["FINISHED"]
          and any((b_workspace / "modifier-bakes").glob("*/meta/*.json")), baked)

    reset = script("a", "set-unused-modifier-directory",
                   "bpy.context.object.modifiers['Bake'].bake_directory = OWN + '/unused-bakes'")
    check("a_chose_the_unused_modifier_directory", reset.get("ran"), reset)
    baked = script("b", "bake-custom-folder", """
obj = bpy.context.object
mod = obj.modifiers['Bake']
bake = next(bake for bake in mod.bakes if bake.node.bl_idname == 'GeometryNodeBake')
bake.use_custom_path = True
bake.directory = OWN + '/custom-bake'
out = sorted(bpy.ops.object.geometry_node_bake_single(
    session_uid=obj.session_uid, modifier_name=mod.name, bake_id=bake.bake_id))
""")
    check("b_baked_with_only_a_custom_directory_and_switch", baked.get("out") == ["FINISHED"]
          and any((b_workspace / "custom-bake" / "meta").glob("*.json")), baked)
    check("custom_bake_left_the_unused_modifier_directory_alone", not (a_workspace / "unused-bakes").exists())

    baked = script("b", "bake-after-interface-edit", """
obj = bpy.context.object
mod = obj.modifiers['Bake']
bake = next(bake for bake in mod.bakes if bake.node.bl_idname == 'GeometryNodeBake')
bake.use_custom_path = True
bake.directory = OWN + '/interface-bake'
previous_address, bake_id = bake.as_pointer(), bake.bake_id
mod.node_group.interface.new_socket('Speed', in_out='INPUT', socket_type='NodeSocketFloat')
bpy.context.view_layer.update()
bake = next(bake for bake in mod.bakes if bake.bake_id == bake_id)
out = {'moved': bake.as_pointer() != previous_address, 'directory': bake.directory,
       'status': sorted(bpy.ops.object.geometry_node_bake_single(
           session_uid=obj.session_uid, modifier_name=mod.name, bake_id=bake_id))}
""")
    result = baked.get("out") or {}
    target = b_workspace / "interface-bake"
    check("interface_socket_edit_relocated_the_bake_and_preserved_its_directory",
          result.get("moved") and Path(result.get("directory") or "") == target, baked)
    check("b_baked_to_its_custom_directory_after_interface_reallocation", result.get("status") == ["FINISHED"]
          and any((target / "meta").glob("*.json")), baked)


def point_cache_case(script, a_workspace, b_workspace):
    # Loading external frames enables the disk flag even on an unsaved file. Free Bake then lets the cache
    # simulate again. Only real frames written to B's new directory can satisfy the test.
    seed = a_workspace / "point-source"
    seed.mkdir()
    for frame in (1, 3):
        (seed / f"_{frame:06d}.bphys").touch()
    made = script("a", "make-external-cache", """
bpy.ops.mesh.primitive_plane_add()
obj = bpy.context.object
obj.name = 'Shared Cloth'
cache = obj.modifiers.new('Cloth', 'CLOTH').point_cache
cache.filepath = OWN + '/point-source'
cache.use_external = True
with bpy.context.temp_override(point_cache=cache):
    bpy.ops.ptcache.free_bake()
""")
    obj = bpy.data.objects.get("Shared Cloth")
    cache = obj.modifiers["Cloth"].point_cache if obj else None
    check("a_prepared_an_external_disk_cache", made.get("ran") and obj and _angelo_guard.script_originated(obj)
          and cache and cache.use_external and cache.use_disk_cache and not cache.is_baked, made)
    (b_workspace / "point-cache").mkdir()
    baked = script("b", "bake-external-cache", """
cache = bpy.data.objects['Shared Cloth'].modifiers['Cloth'].point_cache
cache.filepath = OWN + '/point-cache'
with bpy.context.temp_override(point_cache=cache):
    out = sorted(bpy.ops.ptcache.bake(bake=True))
""")
    frames = list((b_workspace / "point-cache").glob("*_000002*.bphys"))
    check("b_baked_the_external_cache_with_only_a_filepath", baked.get("out") == ["FINISHED"]
          and any(frame.read_bytes().startswith(b"BPHYSICS") for frame in frames), baked)
    if obj:
        bpy.data.objects.remove(obj, do_unlink=True)


def udim_case(script, workspace):
    made = script("a", "make-tiled-image", """
image = bpy.data.images.new('Shared Tiles', 8, 8, tiled=True)
image.tiles.new(tile_number=1002)
with bpy.context.temp_override(edit_image=image):
    for tile in image.tiles:
        image.tiles.active = tile
        bpy.ops.image.tile_fill(width=8, height=8)
""")
    image = bpy.data.images.get("Shared Tiles")
    check("a_made_the_tiled_image", made.get("ran") and image and _angelo_guard.script_originated(image), made)
    saved = script("b", "save-tiled-image",
                   "bpy.data.images['Shared Tiles'].save(filepath=OWN + '/texture.<UDIM>.png')")
    check("b_saved_both_udim_tiles_to_an_argument_path", saved.get("ran") and all(
        (workspace / f"texture.{tile}.png").is_file() for tile in (1001, 1002)), saved)


def fluid_case(script, workspace):
    if not bpy.app.build_options.fluid:
        REPORT["skipped"]["fluid"] = "Mantaflow is unavailable in this build"
        return
    made = script("a", "make-fluid-domain", """
bpy.ops.mesh.primitive_cube_add(size=2, location=(0, 0, 1))
domain = bpy.context.object
domain.name = 'Shared Fluid'
mod = domain.modifiers.new('Fluid', 'FLUID')
mod.fluid_type = 'DOMAIN'
settings = mod.domain_settings
settings.domain_type = 'GAS'
settings.cache_type = 'ALL'
settings.cache_frame_start, settings.cache_frame_end = 1, 3
settings.resolution_max = 16
bpy.ops.mesh.primitive_uv_sphere_add(radius=0.3, location=(0, 0, 0.5))
flow = bpy.context.object.modifiers.new('Flow', 'FLUID')
flow.fluid_type = 'FLOW'
flow.flow_settings.flow_type = 'SMOKE'
flow.flow_settings.flow_behavior = 'INFLOW'
bpy.context.view_layer.objects.active = domain
""")
    obj = bpy.data.objects.get("Shared Fluid")
    check("a_made_the_fluid_domain", made.get("ran") and obj and _angelo_guard.script_originated(obj), made)
    baked = script("b", "bake-fluid-domain", """
bpy.context.object.modifiers['Fluid'].domain_settings.cache_directory = OWN + '/fluid-cache'
out = sorted(bpy.ops.fluid.bake_all())
""")
    frames = (workspace / "fluid-cache" / "data").glob("fluid_data_*")
    check("b_baked_fluid_with_only_a_cache_directory", baked.get("out") == ["FINISHED"]
          and any(frame.stat().st_size for frame in frames), baked)

    chosen = script("b", "choose-fluid-folder-before-undo", """
obj = bpy.data.objects['Shared Fluid']
bpy.context.view_layer.objects.active = obj
out = sorted(bpy.ops.fluid.free_all())
obj.modifiers['Fluid'].domain_settings.cache_directory = OWN + '/fluid-after-undo'
""")
    obj = bpy.data.objects['Shared Fluid']
    domain = obj.modifiers['Fluid'].domain_settings
    previous_address, uid, x = domain.as_pointer(), obj.session_uid, obj.location.x
    target = workspace / "fluid-after-undo"
    check("b_chose_a_fresh_fluid_folder_before_undo", chosen.get("out") == ["FINISHED"]
          and Path(domain.cache_directory) == target, chosen)
    bpy.context.preferences.edit.use_global_undo = True
    win = bpy.context.window_manager.windows[0]
    with bpy.context.temp_override(window=win):
        before = bpy.ops.ed.undo_push(message="Fluid cache choice")
        obj.location.x = x + 1
        after = bpy.ops.ed.undo_push(message="Later domain edit")
        undone = bpy.ops.ed.undo()
    obj = bpy.data.objects['Shared Fluid']
    restored = obj.modifiers['Fluid'].domain_settings
    check("undo_restored_the_domain_and_reallocated_its_settings",
          before == after == undone == {'FINISHED'} and obj.session_uid == uid and obj.location.x == x
          and Path(restored.cache_directory) == target and restored.as_pointer() != previous_address)
    baked = script("b", "bake-fluid-after-undo", """
bpy.context.view_layer.objects.active = bpy.data.objects['Shared Fluid']
out = sorted(bpy.ops.fluid.bake_all())
""")
    check("b_baked_fluid_to_its_pre_undo_directory", baked.get("out") == ["FINISHED"]
          and any(frame.stat().st_size for frame in (target / "data").glob("fluid_data_*")), baked)


COMPOSITOR = """
def make_compositor(name, items=('ColorPass', 'SecondPass')):
    tree = bpy.data.node_groups.new(name, 'CompositorNodeTree')
    tree.interface.new_socket('Image', in_out='OUTPUT', socket_type='NodeSocketColor')
    layers, result = tree.nodes.new('CompositorNodeRLayers'), tree.nodes.new('NodeGroupOutput')
    output = tree.nodes.new('CompositorNodeOutputFile')
    output.format.media_type, output.format.file_format = 'IMAGE', 'PNG'
    tree.links.new(layers.outputs['Image'], result.inputs[0])
    for name in items:
        output.file_output_items.new('RGBA', name)
        tree.links.new(layers.outputs['Image'], output.inputs[name])
    return tree, output
"""


def compositor_cases(script, a_workspace, b_workspace):
    scene = bpy.context.scene
    scene.render.image_settings.file_format = 'PNG'
    scene.render.use_compositing = True
    made = script("a", "make-file-output", COMPOSITOR + """
tree, node = make_compositor('Shared Compositor')
bpy.context.scene.compositing_node_group = tree
out = node.name
""")
    tree = scene.compositing_node_group
    check("a_made_the_compositor_with_default_file_name", made.get("ran") and tree is not None
          and _angelo_guard.script_originated(tree), made)
    rendered = script("b", "render-file-output", """
scene = bpy.context.scene
scene.compositing_node_group.nodes[NODE].directory = OWN + '/shared-passes'
scene.render.filepath = OWN + '/composite.png'
out = sorted(bpy.ops.render.render(write_still=True))
""", NODE=made.get("out"))
    passes = list((b_workspace / "shared-passes").rglob("*.png"))
    check("b_wrote_both_file_output_items_with_only_a_directory", rendered.get("out") == ["FINISHED"]
          and all(any(name in path.name and path.read_bytes().startswith(b"\x89PNG") for path in passes)
                  for name in ("ColorPass", "SecondPass")), rendered)

    changed = script("a", "set-escaping-file-name", """
bpy.context.scene.compositing_node_group.nodes[NODE].file_name = '../from-set-'
""", NODE=made.get("out"))
    check("a_set_an_escaping_file_name", changed.get("ran") and tree.nodes[made.get("out")].file_name == "../from-set-",
          changed)
    rendered = script("b", "refuse-escaping-set", """
scene = bpy.context.scene
scene.render.filepath = OWN + '/set-still.png'
out = sorted(bpy.ops.render.render(write_still=True))
""")
    check("b_reported_the_escape_set_by_a_while_its_still_wrote", "Angelo writes only" in rendered.get("error", "")
          and (b_workspace / "set-still.png").is_file() and not any(b_workspace.rglob("*from-set-*.png")), rendered)

    # Store a raw escaping name in a test library. A supplies it by appending it, without a set record.
    fixture = {"bpy": bpy}
    exec(COMPOSITOR, fixture)
    crafted, node = fixture["make_compositor"]("Appended Compositor")
    node.file_name = "../escaped-"
    node_name = node.name
    library = a_workspace / "compositor-fixture.blend"
    bpy.data.libraries.write(str(library), {crafted}, path_remap='NONE')
    bpy.data.node_groups.remove(crafted)
    appended = script("a", "append-file-output", """
with bpy.data.libraries.load(LIB) as (_, dst):
    dst.node_groups = ['Appended Compositor']
bpy.context.scene.compositing_node_group = dst.node_groups[0]
""", LIB=str(library))
    crafted = scene.compositing_node_group
    check("appended_compositor_kept_its_maker_and_escaping_name", appended.get("ran") and crafted is not None
          and _angelo_guard.script_originated(crafted) and crafted.nodes[node_name].file_name == "../escaped-",
          appended)
    rendered = script("b", "refuse-escaping-file-output", """
scene = bpy.context.scene
node = next(node for node in scene.compositing_node_group.nodes if node.type == 'OUTPUT_FILE')
node.directory = OWN + '/craft-passes'
scene.render.filepath = OWN + '/craft-still.png'
out = sorted(bpy.ops.render.render(write_still=True))
""")
    check("b_reported_the_appended_escape_while_its_still_wrote", "Angelo writes only" in rendered.get("error", "")
          and (b_workspace / "craft-still.png").is_file() and not any(b_workspace.rglob("*escaped-*.png")), rendered)
    rendered = script("b", "replace-appended-file-name", """
scene = bpy.context.scene
node = next(node for node in scene.compositing_node_group.nodes if node.type == 'OUTPUT_FILE')
node.file_name = 'allowed-{node_name}-'
out = sorted(bpy.ops.render.render(write_still=True))
""")
    check("b_wrote_the_appended_passes_after_replacing_the_escaping_name", rendered.get("out") == ["FINISHED"]
          and len(list((b_workspace / "craft-passes").rglob("allowed-*.png"))) == 2, rendered)
    next(node for node in crafted.nodes if node.type == 'R_LAYERS').name = 'NameFromA'
    renamed = script("a", "rename-a-node-used-in-a-template", """
tree = bpy.context.scene.compositing_node_group
node = next(node for node in tree.nodes if node.type == 'OUTPUT_FILE')
node.name = 'NameFromA'
out = node.name
""")
    rendered = script("b", "render-node-name-template", "out = sorted(bpy.ops.render.render(write_still=True))")
    check("a_uniquified_node_name_steers_the_file_output_template", (renamed.get("out") or "").startswith("NameFromA.")
          and "Angelo writes only" in rendered.get("error", "")
          and not any(b_workspace.rglob("*NameFromA*.png")), rendered)
    scene.compositing_node_group = None


def internal_texture_bake_and_save_case(script, workspace):
    if not bpy.app.build_options.cycles:
        REPORT["skipped"]["internal_texture_bake_and_save"] = "Cycles is unavailable in this build"
        return
    # Windowed starts load angelo_render_device.session during cycles.register(); --background defers it until the
    # first Cycles session. Pre-import unconfined so the confined bake below does not execute device.py's module body
    # inside a confined region (where journal_undo can strip its module-level _listeners list before cycles.unregister).
    import angelo_render_device.session  # noqa: F401
    made = script("a", "make-texture-bake-source", """
bpy.ops.mesh.primitive_plane_add()
obj = bpy.context.object
scene = bpy.context.scene
scene.render.engine = 'CYCLES'
scene.cycles.device, scene.cycles.samples = 'CPU', 1
mat = bpy.data.materials.new('Bake Surface')
mat.use_nodes = True
nt = mat.node_tree
output = next(node for node in nt.nodes if node.type == 'OUTPUT_MATERIAL')
emit = nt.nodes.new('ShaderNodeEmission')
emit.inputs['Color'].default_value = (0.0, 1.0, 0.0, 1.0)
emit.inputs['Strength'].default_value = 1.0
nt.links.new(emit.outputs['Emission'], output.inputs['Surface'])
image = bpy.data.images.new('Bake Target', 8, 8)
tex = nt.nodes.new('ShaderNodeTexImage')
tex.image = image
tex.select = True
nt.nodes.active = tex
obj.data.materials.append(mat)
out = [obj.name, mat.name, list(image.pixels[:4])]
""")
    obj = bpy.context.object
    initial_pixel = (made.get("out") or [None, None, None])[2]
    check("a_made_the_texture_bake_object_and_material", made.get("ran") and _angelo_guard.script_originated(obj)
          and _angelo_guard.script_originated(obj.data.materials[0])
          and initial_pixel is not None and max(initial_pixel[:3]) < 0.05, made)
    # Upstream bake_init_api_data forces R_BAKE_SAVE_EXTERNAL to internal; bake into A's image then save to B's folder.
    baked = script("b", "internal-bake-and-save", """
status = sorted(bpy.ops.object.bake(type='EMIT'))
image = bpy.data.images['Bake Target']
mid = (4 * 8 + 4) * 4
baked_pixel = list(image.pixels[mid:mid + 4])
image.filepath_raw = OWN + '/internal_bake.png'
image.file_format = 'PNG'
image.save()
out = {"status": status, "baked_pixel": baked_pixel}
""")
    saved_path = workspace / "internal_bake.png"
    saved_pixel = None
    if saved_path.is_file():
        reloaded = bpy.data.images.load(str(saved_path), check_existing=False)
        try:
            mid = (4 * 8 + 4) * 4
            saved_pixel = list(reloaded.pixels[mid:mid + 4])
        finally:
            bpy.data.images.remove(reloaded)
    result = baked.get("out") or {}
    baked_pixel = result.get("baked_pixel")
    is_green = lambda px: px is not None and px[0] < 0.05 and px[1] > 0.9 and px[2] < 0.05
    check("b_baked_internal_texture_and_saved_to_its_folder",
          result.get("status") == ["FINISHED"]
          and saved_path.is_file() and saved_path.read_bytes().startswith(b"\x89PNG")
          and is_green(baked_pixel) and is_green(saved_pixel),
          {"baked": baked, "saved_pixel": saved_pixel})


def dynamic_paint_case(script, workspace):
    made = script("a", "make-dynamic-paint-canvas", """
bpy.ops.mesh.primitive_plane_add()
obj = bpy.context.object
mod = obj.modifiers.new('Paint Canvas', 'DYNAMIC_PAINT')
bpy.ops.dpaint.type_toggle(type='CANVAS')
surface = mod.canvas_settings.canvas_surfaces.active
surface.surface_format = 'IMAGE'
surface.uv_layer = obj.data.uv_layers.active.name
surface.frame_start, surface.frame_end, surface.image_resolution = 1, 2, 16
surface.use_output_a = surface.use_output_b = True
out = [surface.output_name_a, surface.output_name_b]
""")
    names = made.get("out") or []
    check("a_made_the_canvas_with_distinct_default_output_names", len(set(names)) == 2
          and _angelo_guard.script_originated(bpy.context.object), made)
    with bpy.context.temp_override(window=bpy.context.window_manager.windows[0]):
        baked = script("b", "bake-dynamic-paint", """
surface = bpy.context.object.modifiers['Paint Canvas'].canvas_settings.canvas_surfaces.active
surface.image_output_path = OWN + '/paint'
out = sorted(bpy.ops.dpaint.bake())
""")
    targets = [workspace / "paint" / f"{name}{frame:04}.png" for name in names for frame in (1, 2)]
    # The background script has no UI timer to finish a WM job. Wait for its final files and leave this case last.
    deadline = time.monotonic() + 20 * timeout_scale()
    while baked.get("out") == ["FINISHED"] and time.monotonic() < deadline:
        if targets and all(path.is_file() and path.stat().st_size > 8 for path in targets):
            break
        time.sleep(0.05)
    check("b_wrote_both_dynamic_paint_sequences_to_its_directory", baked.get("out") == ["FINISHED"]
          and len(targets) == 4 and all(path.is_file() and path.read_bytes().startswith(b"\x89PNG")
                                        for path in targets), baked)


def main():
    addon_utils.enable("angelo_agent", default_set=False, persistent=False)
    from angelo_agent import chat_workspace, grant_authority, script_confinement

    identities = {role: str(uuid.uuid4()) for role in ("a", "b")}
    workspaces = {role: chat_workspace.ensure(STATE, identity) for role, identity in identities.items()}

    def script(role, call, source, **names):
        key = grant_authority.call_key(identities[role], call)
        namespace = {"__name__": "__angelo_script__", "bpy": bpy, "OWN": str(workspaces[role]), **names}
        admit(key, source)
        try:
            script_confinement.run_confined(source, namespace, None, key)
            return {"ran": True, "out": namespace.get("out")}
        except Exception as error:  # noqa: BLE001 - keep the failure in the receipt and check the other writers.
            return {"ran": False, "error": repr(error)}

    from chat_workspace_writer_cases import (
        compositor_values, held_out_writers, many_values_then_another_chat, name_arguments,
        render_paths_after_undo_and_redo, restored_path_across_calls_refuses_with_guidance,
        restored_path_allows_person_render,
    )
    from chat_workspace_writer_regressions import (
        executor_script, expanded_parent_file_output, file_output_restore_cases, inherited_file_output_templates,
        rejected_disk_cache_toggle, restored_path_after_save_as, restored_path_after_undo_inside_call,
        restore_scope_exit_cases,
    )
    from chat_workspace_writer_r12 import (
        file_output_linked_subfolder_guidance, geometry_nodes_batch_rebake_refusal,
        geometry_nodes_cwd_relative_bake, mantaflow_post_start_io_failure, point_cache_boundary_failures,
    )
    render_paths_after_undo_and_redo(script, check, workspaces["a"])
    restored_path_after_undo_inside_call(script, check, OUT)
    many_values_then_another_chat(script, check, workspaces, OUT)
    render_cases(script, workspaces["b"])
    compositor_cases(script, workspaces["a"], workspaces["b"])
    fixture = {"bpy": bpy}
    exec(COMPOSITOR, fixture)
    compositor_values(script, check, workspaces["a"], fixture["make_compositor"])
    name_arguments(script, check)
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 3
    geometry_nodes_cases(script, workspaces["a"], workspaces["b"])
    bpy.context.scene.frame_set(1)
    point_cache_case(script, workspaces["a"], workspaces["b"])
    udim_case(script, workspaces["b"])
    fluid_case(script, workspaces["b"])
    bpy.context.scene.frame_set(1)
    expanded_parent_file_output(script, check, fixture["make_compositor"], workspaces)
    rejected_disk_cache_toggle(script, check, workspaces["a"])
    held_out_writers(script, check, workspaces["a"], OUT)
    tool_script = executor_script(identities, workspaces)
    restored_path_allows_person_render(tool_script, check, workspaces, OUT)
    restored_path_across_calls_refuses_with_guidance(tool_script, check, workspaces["a"], OUT)
    inherited_file_output_templates(script, check, fixture["make_compositor"], workspaces, REPORT["skipped"])
    restore_scope_exit_cases(script, check, workspaces, OUT)
    file_output_restore_cases(script, check, fixture["make_compositor"], OUT)
    restored_path_after_save_as(script, check, workspaces["a"])
    file_output_linked_subfolder_guidance(script, check, fixture["make_compositor"], workspaces["a"], OUT,
                                          REPORT["skipped"])
    geometry_nodes_batch_rebake_refusal(script, check, workspaces["a"], OUT, REPORT["skipped"])
    geometry_nodes_cwd_relative_bake(check, OUT)
    mantaflow_post_start_io_failure(check, OUT, REPORT["skipped"])
    point_cache_boundary_failures(script, check, workspaces["a"], OUT, REPORT["skipped"])
    internal_texture_bake_and_save_case(script, workspaces["b"])
    dynamic_paint_case(script, workspaces["b"])


try:
    main()
    REPORT["success"] = bool(REPORT["checks"]) and all(REPORT["checks"].values())
except Exception:  # noqa: BLE001 - the receipt says why.
    REPORT["error"] = traceback.format_exc()
(OUT / "chat-folder-writers.json").write_text(json.dumps(REPORT, indent=2, default=str))
sys.exit(0 if REPORT["success"] else 1)
