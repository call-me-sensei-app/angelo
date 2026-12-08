# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Writer regressions and independent writer cases for test_blender_chat_folder_writers."""

import suite_isolation  # noqa: F401  First: no real provider login.

from pathlib import Path

import bpy
from _bpy import _angelo_guard


def _png(path):
    return path.is_file() and path.read_bytes().startswith(b"\x89PNG")


def render_paths_after_undo_and_redo(script, check, workspace):
    bpy.context.preferences.edit.use_global_undo = True
    scene = bpy.context.scene
    scene.render.engine = 'BLENDER_WORKBENCH'
    scene.render.resolution_x = scene.render.resolution_y = 16
    scene.render.image_settings.file_format = 'PNG'
    uid, previous = scene.session_uid, scene.render.filepath
    earlier = workspace / "earlier-still.png"
    later = workspace / "later-still.png"
    window = bpy.context.window_manager.windows[0]
    with bpy.context.temp_override(window=window):
        staged = script("a", "set-render-paths-around-undo-push", """
bpy.context.scene.render.filepath = EARLIER
first = sorted(bpy.ops.ed.undo_push(message='Earlier render destination'))
bpy.context.scene.render.filepath = LATER
second = sorted(bpy.ops.ed.undo_push(message='Later render destination'))
undone = sorted(bpy.ops.ed.undo())
out = [first, second, undone]
""", EARLIER=str(earlier), LATER=str(later))
        check("chat_pushed_both_render_destinations_and_undid", staged.get("out") == [["FINISHED"]] * 3, staged)
        for action, destination in (("undo", earlier), ("redo", later)):
            if action == "redo":
                check("person_redid_the_render_path_change", bpy.ops.ed.redo() == {'FINISHED'})
            scene = bpy.context.scene
            check(f"{action}_restores_a_script_value_on_the_persons_scene", scene.session_uid == uid
                  and not _angelo_guard.script_originated(scene) and scene.render.filepath == str(destination))
            try:
                result = sorted(bpy.ops.render.render(write_still=True))
            except RuntimeError as error:
                result = str(error)
            check(f"person_render_after_{action}_is_refused", isinstance(result, str)
                  and "Choose a destination outside chat workspaces" in result and not destination.exists(), result)
    bpy.context.scene.render.filepath = previous


def many_values_then_another_chat(script, check, workspaces, out):
    """A turntable sets many distinct paths. A new chat's own path and the person's own value keep their answers."""
    scene = bpy.context.scene
    scene.render.engine = 'BLENDER_WORKBENCH'
    scene.render.resolution_x = scene.render.resolution_y = 16
    scene.render.image_settings.file_format = 'PNG'
    previous = scene.render.filepath
    person_frame = Path(out) / "person-renders" / "frame.png"
    person_frame.parent.mkdir(parents=True, exist_ok=True)
    scene.render.filepath = str(person_frame)
    check("person_rendered_their_frame_first", sorted(bpy.ops.render.render(write_still=True)) == ["FINISHED"]
          and _png(person_frame))
    views = script("a", "render-turntable-views", """
out = []
for index in range(10):
    bpy.context.scene.render.filepath = OWN + f"/view_{index}.png"
    out += sorted(bpy.ops.render.render(write_still=True))
""")
    check("a_rendered_ten_views_into_its_folder", views.get("out") == ["FINISHED"] * 10
          and all(_png(workspaces["a"] / f"view_{index}.png") for index in range(10)), views)
    own = script("b", "render-into-own-folder-after-turntable", """
bpy.context.scene.render.filepath = OWN + "/b-render.png"
out = sorted(bpy.ops.render.render(write_still=True))
""")
    check("b_renders_into_its_own_folder_after_many_values", own.get("out") == ["FINISHED"]
          and _png(workspaces["b"] / "b-render.png"), own)
    scene.render.filepath = str(person_frame)
    try:
        result = sorted(bpy.ops.render.render(write_still=True))
    except RuntimeError as error:
        result = str(error)
    check("person_rerenders_over_their_own_frame_after_many_values", result == ["FINISHED"], result)
    scene.render.filepath = previous


def restored_path_allows_person_render(script, check, workspaces, out):
    """An agent saves the render path, renders into its folder and puts the original back (review r7 MUST-2)."""
    scene = bpy.context.scene
    previous, width = scene.render.filepath, scene.render.resolution_x
    frame = Path(out) / "person-restored" / "frame.png"
    frame.parent.mkdir(parents=True, exist_ok=True)
    scene.render.filepath = str(frame)
    check("person_rendered_before_the_agent", sorted(bpy.ops.render.render(write_still=True)) == ["FINISHED"]
          and _png(frame))
    original_bytes = frame.read_bytes() if frame.is_file() else b""
    restored = script("a", "render-then-restore-the-path", """
scene = bpy.context.scene
original = scene.render.filepath
scene.render.filepath = OWN + "/agent-preview.png"
out = sorted(bpy.ops.render.render(write_still=True))
scene.render.filepath = original
out.append(scene.render.filepath == original)
""")
    check("a_rendered_and_restored_the_path", restored.get("out") == ["FINISHED", True]
          and _png(workspaces["a"] / "agent-preview.png"), restored)
    scene.render.resolution_x = width + 4
    try:
        result = sorted(bpy.ops.render.render(write_still=True))
    except RuntimeError as error:
        result = str(error)
    check("person_rerenders_over_their_frame_after_one_call", result == ["FINISHED"]
          and _png(frame) and frame.read_bytes() != original_bytes, result)
    scene.render.filepath, scene.render.resolution_x = previous, width


def restored_path_across_calls_refuses_with_guidance(script, check, workspace, out):
    scene = bpy.context.scene
    check("two_call_restoration_fixture_is_saved", bool(bpy.data.filepath))
    previous, width = scene.render.filepath, scene.render.resolution_x
    frame = out / "person-restored-across-calls" / "frame.png"
    frame.parent.mkdir(parents=True, exist_ok=True)
    scene.render.filepath = str(frame)
    result = sorted(bpy.ops.render.render(write_still=True))
    original = frame.read_bytes() if frame.is_file() else b""
    check("person_rendered_a_frame_before_the_two_calls", result == ["FINISHED"] and _png(frame), result)
    preview = script("a", "preview-with-temporary-path", """
scene = bpy.context.scene
original = scene.render.filepath
scene.render.filepath = OWN + '/comparison-preview.png'
out = [sorted(bpy.ops.render.render(write_still=True)), original]
""")
    status, original_path = preview.get("out") or (None, str(frame))
    check("first_call_wrote_a_preview", status == ["FINISHED"] and original_path == str(frame)
          and _png(workspace / "comparison-preview.png"), preview)
    restored = script("a", "restore-path-after-preview", """
bpy.context.scene.render.filepath = ORIGINAL
out = bpy.context.scene.render.filepath
""", ORIGINAL=original_path)
    check("second_call_restored_the_original_path", restored.get("out") == str(frame), restored)
    scene.render.resolution_x = width + 4
    try:
        result = sorted(bpy.ops.render.render(write_still=True))
    except RuntimeError as error:
        result = str(error)
    check("person_render_after_two_calls_is_refused_until_another_path", isinstance(result, str)
          and "Angelo writes only" in result and "choose the output path again" not in result
          and frame.read_bytes() == original, result)
    scene.render.filepath, scene.render.resolution_x = previous, width


def _passes(script, check, workspace, node, label, *, choose_directory=True):
    folder = workspace / label
    still = workspace / (label + ".png")
    result = script("a", label, """
scene = bpy.context.scene
node = scene.compositing_node_group.nodes[NODE]
if CHOOSE_DIRECTORY:
    node.directory = FOLDER
else:
    node.file_name = 'Owner-'
scene.render.filepath = STILL
out = sorted(bpy.ops.render.render(write_still=True))
""", NODE=node.name, FOLDER=str(folder), STILL=str(still), CHOOSE_DIRECTORY=choose_directory)
    check(label + "_still_written", result.get("out") == ["FINISHED"] and _png(still), result)
    return folder


def compositor_values(script, check, workspace, make_compositor):
    scene = bpy.context.scene
    tree, output = make_compositor("Current Passes")
    scene.compositing_node_group = tree
    items = output.file_output_items
    layers = next(node for node in tree.nodes if node.type == 'R_LAYERS')
    last = items[-1]
    previous_socket = output.inputs[last.name].identifier
    changed = script("b", "name-the-last-pass", """
node = bpy.context.scene.compositing_node_group.nodes[NODE]
node.file_output_items[-1].name = 'Draft Pass'
out = node.file_output_items[-1].name
""", NODE=output.name)
    check("b_set_the_old_item_name", changed.get("out") == "Draft Pass", changed)
    items.remove(items[-1])
    replacement = items.new('RGBA', 'Final Pass')
    tree.links.new(layers.outputs['Image'], output.inputs[replacement.name])
    check("the_replacement_reused_the_item_identity", output.inputs[replacement.name].identifier == previous_socket)
    folder = _passes(script, check, workspace, output, "reused-item")
    check("new_item_writes_under_its_own_name", any(_png(path) for path in folder.glob("*Final Pass*.png")))

    changed = script("b", "name-the-old-compositor-directory", """
node = bpy.context.scene.compositing_node_group.nodes[NODE]
node.directory = OWN + '/draft-passes'
out = node.directory
""", NODE=output.name)
    check("b_set_the_old_output_directory", (changed.get("out") or "").endswith("/draft-passes"), changed)
    output.directory = str(workspace / "person-overwrite")
    folder = _passes(script, check, workspace, output, "person-overwrite", choose_directory=False)
    check("a_writes_after_the_person_overwrites_bs_directory",
          any(_png(path) for path in folder.glob("Owner-*Final Pass*.png")))

    node_name_after_undo(script, check, workspace, tree.name)
    bpy.context.scene.compositing_node_group = None


def node_name_after_undo(script, check, workspace, tree_name):
    bpy.context.preferences.edit.use_global_undo = True
    window = bpy.context.window_manager.windows[0]
    with bpy.context.temp_override(window=window):
        before = bpy.ops.ed.undo_push(message="Before adding a compositor pass")
        created = script("b", "name-a-node-to-undo", """
tree = bpy.context.scene.compositing_node_group
node = tree.nodes.new('CompositorNodeOutputFile')
node.name = 'Temporary Output'
out = node.angelo_identifier
""")
        after = bpy.ops.ed.undo_push(message="Added a compositor pass")
        undone = bpy.ops.ed.undo()
    tree = bpy.data.node_groups[tree_name]
    removed = tree.nodes.get("Temporary Output") is None
    output = tree.nodes.new('CompositorNodeOutputFile')
    output.name = "Permanent Output"
    output.file_name = "{node_name}-"
    output.format.media_type, output.format.file_format = 'IMAGE', 'PNG'
    output.file_output_items.new('RGBA', 'Motion')
    layers = next(node for node in tree.nodes if node.type == 'R_LAYERS')
    tree.links.new(layers.outputs['Image'], output.inputs['Motion'])
    check("undo_rewound_the_node_identifier", before == after == undone == {'FINISHED'} and removed
          and created.get("out") == output.angelo_identifier, created)
    # The earlier node would otherwise try to write the previous case's output again from this render.
    for node in tree.nodes:
        if node.type == 'OUTPUT_FILE' and node != output:
            node.mute = True
    folder = _passes(script, check, workspace, output, "reused-node")
    check("replacement_node_writes_its_template_named_pass",
          any(_png(path) for path in folder.glob("Permanent Output-*Motion*.png")))


def name_arguments(script, check):
    scene = bpy.context.scene
    tree = bpy.data.node_groups.new("Name Argument Fixture", 'CompositorNodeTree')
    node = tree.nodes.new('CompositorNodeOutputFile')
    tested = script("a", "rna-name-arguments", """
scene = bpy.context.scene
items = bpy.data.node_groups[TREE].nodes[NODE].file_output_items
count = len(items)
old_name = scene.name
denied = []
for call in (lambda: scene.rename('../outside'), lambda: items.new('RGBA', 'sub/../outside')):
    try:
        call()
    except (RuntimeError, PermissionError) as error:
        denied.append('Angelo writes only' in str(error))
    else:
        denied.append(False)
unmodified = scene.name == old_name and len(items) == count
scene.rename('Local Scene')
item = items.new('RGBA', 'Local Pass')
out = [denied, unmodified, scene.name, item.name]
""", TREE=tree.name, NODE=node.name)
    check("only_escaping_names_are_refused_in_rna_function_arguments",
          tested.get("out") == [[True, True], True, "Local Scene", "Local Pass"], tested)
    bpy.data.node_groups.remove(tree)


def _fluid_domain(obj):
    modifier = obj.modifiers.new('Fluid', 'FLUID')
    modifier.fluid_type = 'DOMAIN'
    domain = modifier.domain_settings
    domain.domain_type, domain.cache_type = 'GAS', 'ALL'
    domain.cache_frame_start, domain.cache_frame_end, domain.resolution_max = 1, 3, 16
    return modifier, domain


def fluid_reused_modifier(script, check, workspace):
    bpy.ops.mesh.primitive_cube_add(size=2, location=(0, 0, 1))
    obj = bpy.context.object
    obj.name = "Replacement Domain"
    modifier, domain = _fluid_domain(obj)
    changed = script("b", "set-the-old-fluid-cache", """
domain = bpy.context.object.modifiers['Fluid'].domain_settings
domain.cache_directory = OWN + '/old-fluid'
out = domain.cache_directory
""")
    check("b_set_the_removed_domains_cache", (changed.get("out") or "").endswith("/old-fluid"), changed)
    obj.modifiers.remove(modifier)
    modifier, domain = _fluid_domain(obj)
    folder = Path(bpy.path.abspath(domain.cache_directory))
    check("readded_fluid_uses_its_default_cache", modifier.name == "Fluid" and folder.is_relative_to(workspace)
          and not folder.exists(), str(folder))

    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.3, location=(0, 0, 0.5))
    flow = bpy.context.object.modifiers.new('Flow', 'FLUID')
    flow.fluid_type = 'FLOW'
    flow.flow_settings.flow_type, flow.flow_settings.flow_behavior = 'SMOKE', 'INFLOW'
    bpy.context.view_layer.objects.active = obj
    baked = script("a", "bake-the-replacement-domain", "out = sorted(bpy.ops.fluid.bake_all())")
    check("a_bakes_the_readded_fluid_modifier_without_setting_its_directory", baked.get("out") == ["FINISHED"]
          and any(path.stat().st_size for path in (folder / "data").glob("fluid_data_*")), baked)
    bpy.data.objects.remove(obj, do_unlink=True)


def proxy_strip_name(script, check, workspace, source):
    editor = bpy.context.scene.sequence_editor_create()
    strip = editor.strips.new_image("Review Plate", str(source), 1, 1)
    appended = script("b", "append-a-strip-element-name", """
elements = bpy.context.scene.sequence_editor.strips[STRIP].elements
count = len(elements)
try:
    elements.append('../outside.png')
except (RuntimeError, PermissionError) as error:
    refused = 'Angelo writes only' in str(error)
else:
    refused = False
preserved = len(elements) == count
element = elements.append(LEAF)
out = [refused, preserved, element.filename]
while len(elements) > count:
    elements.pop(len(elements) - 1)
""", STRIP=strip.name, LEAF=source.name)
    check("strip_element_append_judges_its_filename", appended.get("out") == [True, True, source.name], appended)
    strip.use_proxy, strip.select = True, True
    strip.proxy.build_25 = True
    strip.proxy.use_proxy_custom_directory = True
    changed = script("b", "name-the-proxy-source", """
strip = bpy.context.scene.sequence_editor.strips[STRIP]
strip.elements[0].filename = 'draft.png'
strip.name = 'Draft Strip'
out = [strip.name, strip.elements[0].filename]
""", STRIP=strip.name)
    check("b_set_the_proxy_strip_and_element_names", changed.get("out") == ["Draft Strip", 'draft.png'], changed)
    strip.name = "Review Plate"
    strip.elements[0].filename = source.name
    old_seq_scene = bpy.context.workspace.sequencer_scene
    bpy.context.workspace.sequencer_scene = bpy.context.scene
    try:
        built = script("a", "rebuild-the-named-proxy", """
strip = bpy.context.scene.sequence_editor.strips[STRIP]
strip.proxy.directory = OWN + '/proxies'
out = sorted(bpy.ops.sequencer.rebuild_proxy('EXEC_DEFAULT'))
""", STRIP=strip.name)
    finally:
        bpy.context.workspace.sequencer_scene = old_seq_scene
    jpg = workspace / "proxies" / "images" / "25" / (source.name + "_proxy.jpg")
    check("proxy_build_uses_the_current_strip_filename", built.get("out") == ["FINISHED"] and jpg.is_file()
          and jpg.read_bytes().startswith(b"\xff\xd8"), built)
    editor.strips.remove(strip)


def unpack_name(script, check, workspace, source):
    image = bpy.data.images.load(str(source), check_existing=False)
    image.pack()
    image.packed_files[0].filepath = ""
    changed = script("b", "name-the-packed-image", """
image = bpy.data.images[IMAGE]
image.name = 'Draft Plate'
out = image.name
""", IMAGE=image.name)
    check("b_named_the_packed_image", changed.get("out") == "Draft Plate", changed)
    image.rename("Delivery Plate")
    unpacked = script("a", "unpack-under-the-current-name", "bpy.data.images[IMAGE].unpack(method='WRITE_LOCAL')",
                      IMAGE=image.name)
    check("unpack_uses_the_current_id_name", unpacked.get("ran") and not image.packed_files
          and _png(workspace / "textures" / "Delivery Plate.png"), unpacked)


def point_cache_name(script, check, workspace):
    bpy.ops.mesh.primitive_plane_add()
    obj = bpy.context.object
    obj.name = "Cache Sheet"
    cache = obj.modifiers.new('Cloth', 'CLOTH').point_cache
    cache.use_disk_cache = True
    changed = script("b", "name-the-old-cloth-cache", """
cache = bpy.context.object.modifiers['Cloth'].point_cache
cache.name = 'Draftcloth'
out = cache.name
""")
    check("b_set_the_old_point_cache_name", changed.get("out") == "Draftcloth", changed)
    cache.name = "Finishedcloth"
    baked = script("a", "bake-the-named-cloth-cache", """
cache = bpy.context.object.modifiers['Cloth'].point_cache
with bpy.context.temp_override(point_cache=cache):
    out = sorted(bpy.ops.ptcache.bake(bake=True))
""")
    frames = (workspace / "blendcache_writers").glob("Finishedcloth_000002*.bphys")
    check("point_cache_uses_the_current_cache_name", baked.get("out") == ["FINISHED"]
          and any(path.read_bytes().startswith(b"BPHYSICS") for path in frames), baked)
    bpy.data.objects.remove(obj, do_unlink=True)


def point_cache_updated_names(script, check, workspace):
    for name, expected, should_write in (("Another Cache", "Artist Cache", True),
                                         ("Preview/cloth", "Preview_cloth", False)):
        bpy.ops.mesh.primitive_plane_add()
        obj = bpy.context.object
        cache = obj.modifiers.new('Cloth', 'CLOTH').point_cache
        other = obj.modifiers.new('Soft Body', 'SOFT_BODY')
        other.point_cache.name = "Another Cache"
        cache.name = "Artist Cache"
        cache.use_disk_cache = True
        changed = script("b", f"update-point-cache-name-{expected}", """
cache = bpy.context.object.modifiers['Cloth'].point_cache
cache.name = NAME
out = cache.name
""", NAME=name)
        check(f"point_cache_update_leaves_{expected}", changed.get("out") == expected and cache.name == expected,
              changed)
        with bpy.context.temp_override(point_cache=cache):
            try:
                result = sorted(bpy.ops.ptcache.bake(bake=True))
            except RuntimeError as error:
                result = str(error)
        written = list((workspace / "blendcache_writers").glob(f"{expected}_*.bphys"))
        wrote_cache = result == ["FINISHED"] and any(path.read_bytes().startswith(b"BPHYSICS") for path in written)
        check(f"person_bake_after_cache_name_update_{expected}", wrote_cache if should_write else not written,
              (result, [str(p) for p in written]))
        bpy.data.objects.remove(obj, do_unlink=True)


def gn_default_folder(script, check, workspace):
    bpy.ops.mesh.primitive_cube_add()
    obj = bpy.context.object
    obj.name = "CacheShape"
    tree = bpy.data.node_groups.new("Cache Geometry", 'GeometryNodeTree')
    tree.interface.new_socket('Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
    tree.interface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    enter, leave = tree.nodes.new('NodeGroupInput'), tree.nodes.new('NodeGroupOutput')
    bake_node = tree.nodes.new('GeometryNodeBake')
    tree.links.new(enter.outputs['Geometry'], bake_node.inputs[0])
    tree.links.new(bake_node.outputs[0], leave.inputs['Geometry'])
    modifier = obj.modifiers.new('Geometry', 'NODES')
    modifier.node_group = tree
    changed = script("b", "set-the-old-geometry-cache", """
mod = bpy.context.object.modifiers['Geometry']
mod.bake_directory = OWN + '/old-geometry'
mod.id_data.name = 'DraftShape'
out = [mod.bake_directory, mod.id_data.name]
""")
    old_directory, old_shape = changed.get("out") or ("", "")
    check("b_set_the_old_geometry_cache_directory_and_name",
          old_directory.endswith("/old-geometry") and old_shape == "DraftShape", changed)
    obj.name = "CacheShape"
    obj.modifiers.remove(modifier)
    modifier = obj.modifiers.new('Geometry', 'NODES')
    modifier.node_group, modifier.bake_target = tree, 'DISK'
    bpy.context.view_layer.update()
    bake = next(item for item in modifier.bakes if item.node == bake_node)
    bake.bake_mode = 'STILL'
    baked = script("a", "bake-with-the-default-geometry-folder", """
obj = bpy.context.object
out = sorted(bpy.ops.object.geometry_node_bake_single(
    session_uid=obj.session_uid, modifier_name='Geometry', bake_id=BAKE))
""", BAKE=bake.bake_id)
    folder = workspace / "blendcache_writers" / "CacheShape_Geometry"
    check("geometry_nodes_bakes_to_the_current_default_folder_name", baked.get("out") == ["FINISHED"]
          and any(folder.glob("*/meta/*.json")), baked)
    bpy.data.objects.remove(obj, do_unlink=True)


def held_out_writers(script, check, workspace, outside):
    bpy.context.preferences.filepaths.file_preview_type = 'NONE'
    check("saved_project_for_default_writer_folders",
          bpy.ops.wm.save_as_mainfile(filepath=str(workspace / "writers.blend"), check_existing=False) == {'FINISHED'})
    source = outside / "plate.png"
    image = bpy.data.images.new("Proxy Source", 16, 16)
    image.filepath_raw, image.file_format = str(source), 'PNG'
    image.save()
    bpy.data.images.remove(image)
    proxy_strip_name(script, check, workspace, source)
    unpack_name(script, check, workspace, source)
    point_cache_name(script, check, workspace)
    point_cache_updated_names(script, check, workspace)
    gn_default_folder(script, check, workspace)
    if bpy.app.build_options.fluid:
        fluid_reused_modifier(script, check, workspace)
