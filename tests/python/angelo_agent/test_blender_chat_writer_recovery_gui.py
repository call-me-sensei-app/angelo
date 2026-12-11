# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Refused outputs and retries through actual Blender path fields and the file browser."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
import time
import traceback
import uuid
from pathlib import Path

import addon_utils
import bpy
from _bpy import _angelo_jobs

import qa_boot
import qa_input
import qa_waits
from confinement_attacks_admit import admit
from qa_person import as_person

OUT = Path(os.environ["ANGELO_QA_DIR"]).resolve()
CASE = os.environ.get("ANGELO_WRITER_RECOVERY_CASE", "render")
REPORT = {"success": False, "phase": "boot", "case": CASE, "checks": {}}
GUIDANCE = "choose the output path again"
PLAIN = "Angelo writes only"
ARTIST = b"Artist's previous output"
PNG = b"\x89PNG\r\n\x1a\n"
PANEL_ID = "SCENE_PT_chat_writer_recovery_fixture"
FIELD = None
DELETE_BAKE = None

addon_utils.enable("angelo_agent", default_set=False, persistent=False)
from angelo_agent import chat_workspace, grant_authority, grant_guard, live_windows, script_confinement, ui  # noqa: E402
from angelo_agent.controller import Controller  # noqa: E402

CHAT = str(uuid.uuid4())
bpy.context.preferences.edit.use_global_undo = True
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
bpy.context.preferences.view.render_display_type = 'NONE'


class SCENE_PT_chat_writer_recovery_fixture(bpy.types.Panel):
    bl_idname = PANEL_ID
    bl_label = "Writer recovery fixture"
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = "scene"
    bl_order = 0

    def draw(self, _context):
        if FIELD is not None:
            owner, identifier = FIELD
            self.layout.prop(owner, identifier, text="")
        if DELETE_BAKE is not None:
            op = self.layout.operator("object.geometry_node_bake_delete_single")
            op.session_uid, op.modifier_name, op.bake_id = DELETE_BAKE


def check(name, passed, detail=None):
    REPORT["checks"][name] = bool(passed)
    assert passed, (name, detail)


def wait_for(predicate, description):
    deadline = time.monotonic() + 30 * qa_waits.timeout_scale()
    while not (result := predicate()):
        assert time.monotonic() < deadline, description
        yield 0.15
    return result


def window():
    return ui.main_window()


def buttons():
    return [(label, operator, x, y, w, h)
            for pointer, block, label, operator, x, y, w, h in _angelo_jobs.region_buttons()
            if pointer == window().as_pointer() and block.startswith(PANEL_ID) and w > 1 and h > 1]


def button(operator=None):
    return next(((x, y, w, h) for label, kind, x, y, w, h in buttons()
                 if (kind == operator if operator else not kind and not label and w > 60)), None)


def browse_button():
    return button("BUTTONS_OT_file_browse") or button("BUTTONS_OT_directory_browse")


def center(rect):
    x, y, w, h = rect
    return int(x + w / 2), int(y + h / 2)


def layout():
    area = next((a for a in live_windows.areas(window()) if a.type == 'PROPERTIES'), None)
    if area is None:
        area = live_windows.largest_area(window())
        area.type = 'PROPERTIES'
    area.spaces.active.context = 'SCENE'
    area.tag_redraw()


def retype(owner, identifier, value=None):
    """Type `value` (by default the current one again) into the property's field, as the person does."""
    global FIELD
    FIELD = owner, identifier
    layout()
    rect = yield from wait_for(button, "draw the path value")
    value = getattr(owner, identifier) if value is None else value
    x, y = center(rect)
    qa_input.press(window(), x, y)
    yield 0.8
    # Click-to-edit selects the whole string, including a relative path's last separator.
    for char in value:
        window().event_simulate(type='A', value='PRESS', x=x, y=y, unicode=char)
        window().event_simulate(type='A', value='RELEASE', x=x, y=y)
    for event in ('PRESS', 'RELEASE'):
        window().event_simulate(type='RET', value=event, x=x, y=y)
    yield 0.8
    check(identifier + "_kept_the_typed_value", getattr(owner, identifier) == value,
          getattr(owner, identifier))
    FIELD = None


def file_browser():
    return next(((win, area) for win, area in live_windows.window_areas(bpy.context.window_manager)
                 if area.type == 'FILE_BROWSER' and area.spaces.active.params is not None), None)


def pick_existing(owner, identifier, folder, allow_template_expansion=False):
    global FIELD
    FIELD = owner, identifier
    layout()
    value = getattr(owner, identifier)
    qa_input.press(window(), *center((yield from wait_for(browse_button, "draw the browse button"))))
    win, area = yield from wait_for(file_browser, "open the path property's file browser")
    directory = Path(os.fsdecode(area.spaces.active.params.directory)).resolve()
    check("browser_opened_the_existing_directory", directory == folder.resolve(), str(directory))
    accept = yield from wait_for(
        lambda: (rect if (rect := qa_input.region_button(win, "file.execute")) and rect[1] >= 0 else None),
        "draw file confirmation")
    qa_input.press(win, lambda: center(qa_input.region_button(win, "file.execute") or accept))
    yield from wait_for(lambda: file_browser() is None, "finish the file browser confirmation")
    actual = getattr(owner, identifier)
    if allow_template_expansion:
        check("browser_stored_the_expanded_directory",
              "{" not in actual and Path(bpy.path.abspath(actual)).resolve() == folder.resolve(),
              actual)
    else:
        check("browser_kept_the_directory_only_setting", actual == value, actual)
    FIELD = None


def run_script(call_id, code):
    key = grant_authority.call_key(CHAT, call_id)
    admit(key, code)
    script_confinement.run_confined(code, {"__name__": "__angelo_script__", "bpy": bpy}, None, key)


def steer(call_id, expression, preview, original):
    """Establish agent steering across two confined calls so WriterRestoreScope keeps the vote."""
    run_script(call_id + "-preview", f"{expression} = {preview!r}")
    run_script(call_id + "-put-back", f"{expression} = {original!r}")


def approved_script(controller, call_id, source):
    replies = []
    controller.set_document(ui.document_key())
    controller.busy = True
    controller.request_tool(call_id, "angelo_execute_python", {
        "description": "Exercise the approved render output setter", "code": source}, replies.append)
    call = next(c for c in controller.pending.values() if c.id.endswith("/" + call_id))
    yield from wait_for(lambda: call.approval or replies, "ask for approval of " + call_id)
    check(call_id + "_asked_for_approval", bool(call.approval) and not replies)
    as_person(controller.review_script, call)
    with bpy.context.temp_override(window=window()):
        result = grant_guard.stand_in().approve('EXEC_DEFAULT', True, call_id=call.id,
                                                session_id=controller.state["id"])
    check(call_id + "_approved", result == {'FINISHED'}, result)
    yield from wait_for(lambda: replies, "receive the approved script's result")
    check(call_id + "_executed_through_the_controller", len(replies) == 1 and replies[0].get("success"), replies)


def save(name):
    blend = OUT / name / "project.blend"
    blend.parent.mkdir(exist_ok=True)
    check(name + "_saved", bpy.ops.wm.save_as_mainfile(filepath=str(blend), check_existing=False,
                                                      relative_remap=False) == {'FINISHED'})
    return blend.parent


def refused(action, name, guidance=GUIDANCE):
    try:
        result = action()
    except RuntimeError as error:
        result = str(error)
    check(name, isinstance(result, str) and guidance in result, result)
    return result


def refused_plain(action, name):
    """An agent-chosen render, File Output or bake path: refused with no reselect guidance (the person sets another)."""
    result = refused(action, name, PLAIN)
    check(name + "_withholds_reselect_guidance", GUIDANCE not in result, result)
    return result


def render_settings():
    scene = bpy.context.scene
    scene.frame_start = scene.frame_end = 1
    scene.frame_set(1)
    scene.render.engine = 'BLENDER_WORKBENCH'
    scene.render.resolution_x = scene.render.resolution_y = 16
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    scene.render.use_file_extension = True
    scene.render.use_overwrite = True
    return scene


def render_case():
    scene = render_settings()
    render = scene.render
    render.use_multiview = True
    render.views_format = 'STEREO_3D'
    render.image_settings.views_format = 'INDIVIDUAL'
    folder = OUT / "artist-frames"
    render.filepath = str(folder) + "/"
    save("artist-original")
    controller = Controller(ui.state_directory(), session_id=CHAT)
    controller.set_options(approval="ASK")
    ui._controllers[CHAT] = controller
    try:
        scratch = chat_workspace.ensure(ui.state_directory(), CHAT)
        preview = str(scratch / "preview.png")
        yield from approved_script(controller, "choose-preview", "scene.render.filepath = " + repr(preview))
        save("artist-save-as")
        check("save_as_left_the_preview_setting", render.filepath == preview)
        yield from approved_script(controller, "put-back-sequence",
                                   "scene.render.filepath = " + repr(str(folder) + "/"))
    finally:
        ui._controllers.pop(CHAT, None)
        controller.close()

    folder.mkdir()
    frames = [folder / f"0001{view.file_suffix}.png" for view in render.views if view.use]
    check("fixture_has_individual_stereo_views", len(frames) == 2, frames)
    for path in frames:
        path.write_bytes(ARTIST)
    output = lambda: bpy.ops.render.render(animation=True)
    refused_plain(output, "two_approved_calls_leave_the_existing_frames_refused")
    check("the_refusal_preserved_both_views", all(p.read_bytes() == ARTIST for p in frames))
    yield from retype(render, "filepath")
    refused_plain(output, "retyping_the_agents_path_does_not_confirm_it")
    yield from pick_existing(render, "filepath", folder)
    refused_plain(output, "picking_the_agents_folder_does_not_confirm_it")
    check("frames_stay_old_after_both_refused_retries", all(p.read_bytes() == ARTIST for p in frames))
    takes_dir = OUT / "artist-takes"
    yield from retype(render, "filepath", str(takes_dir) + "/")
    taken = [takes_dir / p.name for p in frames]
    check("another_typed_path_writes_both_views", output() == {'FINISHED'}
          and all(p.read_bytes().startswith(PNG) for p in taken)
          and all(p.read_bytes() == ARTIST for p in frames), taken)

    # Agent-copied scene moving animation output from filename prefix (`artist-shots/take`) into folder
    # (`artist-shots/take/`): frame 1 moves from `artist-shots/take0001.png` to `artist-shots/take/0001.png`
    # and replaces an existing frame at the new destination.
    prefix_base = bpy.data.scenes.new("ArtistPrefixBase")
    if scene.camera is not None:
        prefix_base.collection.objects.link(scene.camera)
        prefix_base.camera = scene.camera
    prefix_base.frame_start = prefix_base.frame_end = 1
    prefix_base.frame_set(1)
    prefix_base.render.engine = 'BLENDER_WORKBENCH'
    prefix_base.render.resolution_x = prefix_base.render.resolution_y = 16
    prefix_base.render.resolution_percentage = 100
    prefix_base.render.image_settings.file_format = 'PNG'
    prefix_base.render.use_file_extension = True
    prefix_base.render.use_overwrite = True
    shots_dir = OUT / "artist-shots"
    take_dir = shots_dir / "take"
    prefix_base.render.filepath = str(take_dir)
    run_script("copy-prefix-scene", "bpy.data.scenes['ArtistPrefixBase'].copy().name = 'AgentCopiedPrefix'")
    copied_scene = bpy.data.scenes["AgentCopiedPrefix"]
    take_dir.mkdir(parents=True)
    prefix_frame = shots_dir / "take0001.png"
    folder_frame = take_dir / "0001.png"
    prefix_frame.write_bytes(ARTIST)
    folder_frame.write_bytes(ARTIST)
    copied_output = lambda: bpy.ops.render.render(animation=True, scene=copied_scene.name)
    prev_scene = window().scene
    window().scene = copied_scene
    try:
        refused_plain(copied_output, "copied_prefix_scene_refuses_inherited_frame")
        check("copied_prefix_refusal_preserves_both_frames",
              prefix_frame.read_bytes() == ARTIST and folder_frame.read_bytes() == ARTIST)
        yield from retype(copied_scene.render, "filepath", str(take_dir) + "/")
        check("prefix_to_folder_animation_overwrites_existing_frame",
              copied_output() == {'FINISHED'} and folder_frame.read_bytes().startswith(PNG)
              and prefix_frame.read_bytes() == ARTIST)

        # Save As with `{blend_name}`: confirmation from `Shot-v1.blend` must not carry to
        # `Shot-v2.blend` via an equivalent text edit (`artist-renders/{blend_name}//`).
        shot_dir = OUT / "save-as-template"
        shot_dir.mkdir(exist_ok=True)
        renders_dir = OUT / "artist-renders"
        check("save_as_v1_saved",
              bpy.ops.wm.save_as_mainfile(filepath=str(shot_dir / "Shot-v1.blend"),
                                          check_existing=False, relative_remap=False) == {'FINISHED'})
        yield from retype(copied_scene.render, "filepath", str(renders_dir) + "/{blend_name}/")
        check("save_as_v1_render_writes_v1_frame",
              copied_output() == {'FINISHED'}
              and (renders_dir / "Shot-v1" / "0001.png").read_bytes().startswith(PNG))
        v2_frame = renders_dir / "Shot-v2" / "0001.png"
        v2_frame.parent.mkdir(parents=True, exist_ok=True)
        v2_frame.write_bytes(ARTIST)
        check("save_as_v2_saved",
              bpy.ops.wm.save_as_mainfile(filepath=str(shot_dir / "Shot-v2.blend"),
                                          check_existing=False, relative_remap=False) == {'FINISHED'})
        yield from retype(copied_scene.render, "filepath", str(renders_dir) + "/{blend_name}//")
        refused_plain(copied_output, "save_as_equivalent_edit_does_not_carry_confirmation")
        check("save_as_refusal_preserves_v2_frame", v2_frame.read_bytes() == ARTIST)
    finally:
        window().scene = prev_scene


def fluid_case():
    if not bpy.app.build_options.fluid:
        REPORT["skipped"] = "Mantaflow is unavailable"
        check("fluid_build_option_checked", True)
        return
    save("fluid-project")
    folder = OUT / "artist-gas-cache"
    folder.mkdir()
    marker = folder / "previous-cache.txt"
    marker.write_bytes(ARTIST)
    bpy.ops.mesh.primitive_cube_add(size=2, location=(0, 0, 1))
    domain = bpy.context.object
    domain.modifiers.new("Smoke Container", 'FLUID').fluid_type = 'DOMAIN'
    settings = domain.modifiers[0].domain_settings
    settings.cache_type = 'ALL'
    settings.domain_type = 'GAS'
    settings.resolution_max = 16
    settings.cache_frame_start, settings.cache_frame_end = 1, 2
    settings.cache_directory = str(folder)
    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.3, location=(0, 0, 0.5))
    flow = bpy.context.object.modifiers.new("Smoke Source", 'FLUID')
    flow.fluid_type = 'FLOW'
    flow.flow_settings.flow_type = 'SMOKE'
    flow.flow_settings.flow_behavior = 'INFLOW'
    bpy.context.view_layer.objects.active = domain
    scratch = chat_workspace.ensure(ui.state_directory(), CHAT)
    steer("put-back-fluid", "bpy.context.object.modifiers[0].domain_settings.cache_directory",
          str(scratch / "preview-fluid"), str(folder))
    before = _angelo_jobs.fluid_state(domain)
    refused(bpy.ops.fluid.bake_all, "sync_prestart_refusal_reports_the_full_guidance")
    check("sync_refusal_preserved_the_domain_and_cache", _angelo_jobs.fluid_state(domain) == before
          and marker.read_bytes() == ARTIST and sorted(folder.iterdir()) == [marker])
    check("async_fluid_refusal_started", bpy.ops.fluid.bake_all('INVOKE_DEFAULT') == {'RUNNING_MODAL'})
    reports = yield from wait_for(lambda: _angelo_jobs.job_reports(bpy.context.scene, 'FLUID'),
                                  "receive the refused fluid job's report")
    check("async_prestart_refusal_reported_and_preserved_state", any(GUIDANCE in row[1] for row in reports)
          and _angelo_jobs.fluid_state(domain) == before and sorted(folder.iterdir()) == [marker], reports)
    yield from retype(settings, "cache_directory")
    result = bpy.ops.fluid.bake_all()
    frames = sorted((folder / "data").glob("fluid_data_*"))
    check("reselected_fluid_directory_bakes_real_data", result == {'FINISHED'} and settings.has_cache_baked_data
          and len(frames) == 2 and all(p.stat().st_size for p in frames), (result, frames))


def compositor_case():
    scene = render_settings()
    save("passes-project")
    passes_root = OUT / "artist-passes"
    passes_person_root = OUT / "artist-passes-person"
    passes_copied_root = OUT / "artist-passes-copied"
    passes_copied_person = OUT / "artist-passes-copied-person"
    scene.render.compositor_device = 'CPU'
    scene.render.use_compositing = True
    tree = bpy.data.node_groups.new("Writer Passes", 'CompositorNodeTree')
    scene.compositing_node_group = tree
    tree.interface.new_socket("Image", in_out='OUTPUT', socket_type='NodeSocketColor')
    layers, result = tree.nodes.new('CompositorNodeRLayers'), tree.nodes.new('NodeGroupOutput')
    tree.links.new(layers.outputs["Image"], result.inputs[0])
    nodes = tuple(tree.nodes.new('CompositorNodeOutputFile') for _ in range(2))
    for node, name in zip(nodes, ("key-", "fill-")):
        node.format.media_type, node.format.file_format = 'IMAGE', 'PNG'
        node.file_output_items.new('RGBA', "Beauty")
        tree.links.new(layers.outputs["Image"], node.inputs["Beauty"])
        node.directory = str(passes_root) + "/{scene_name}/"
        node.file_name = "lights/" + name
    check("artist_wrote_the_nested_passes", bpy.ops.render.render() == {'FINISHED'})
    files = sorted((passes_root / scene.name / "lights").glob("*.png"))
    check("fixture_resolved_the_directory_and_both_filenames", len(files) == 2, files)
    retained, target = files
    scratch = chat_workspace.ensure(ui.state_directory(), CHAT)
    for index, (node, file) in enumerate(zip(nodes, (target, retained))):
        file.write_bytes(ARTIST)
        steer(f"put-back-node-directory-{index}",
              f"bpy.data.node_groups[{tree.name!r}].nodes[{node.name!r}].directory",
              str(scratch / f"preview-pass-{index}"), node.directory)
    message = refused_plain(bpy.ops.render.render, "file_output_refusal_reached_the_render_operator")
    check("the_report_names_the_file_and_preserves_it", target.name in message and target.read_bytes() == ARTIST)
    yield from retype(nodes[0], "directory")
    refused_plain(bpy.ops.render.render, "retyping_the_agents_directory_does_not_confirm_it")
    check("both_passes_stay_old_after_the_retype", all(p.read_bytes() == ARTIST for p in files))
    for node in nodes:
        yield from retype(node, "directory", str(passes_person_root) + "/{scene_name}/")
    written = [passes_person_root / scene.name / "lights" / p.name for p in files]
    check("another_typed_directory_writes_both_nodes", bpy.ops.render.render() == {'FINISHED'}
          and all(p.read_bytes().startswith(PNG) for p in written)
          and all(p.read_bytes() == ARTIST for p in files), written)

    # Agent-copied compositor group with a templated File Output directory (`artist-passes-copied/{scene_name}/`):
    # opening the file browser expands the folder and accepting it stores the literal path, which resolves
    # to the same destination and must stay refused without overwriting existing passes.
    copied_base = bpy.data.node_groups.new("Artist Templated Passes", 'CompositorNodeTree')
    copied_base.interface.new_socket("Image", in_out='OUTPUT', socket_type='NodeSocketColor')
    c_layers, c_out = copied_base.nodes.new('CompositorNodeRLayers'), copied_base.nodes.new('NodeGroupOutput')
    copied_base.links.new(c_layers.outputs["Image"], c_out.inputs[0])
    c_file = copied_base.nodes.new('CompositorNodeOutputFile')
    c_file.format.media_type, c_file.format.file_format = 'IMAGE', 'PNG'
    c_file.file_output_items.new('RGBA', "Beauty")
    copied_base.links.new(c_layers.outputs["Image"], c_file.inputs["Beauty"])
    c_file.directory = str(passes_copied_root) + "/{scene_name}/"
    c_file.file_name = "lights/key-"
    scene.compositing_node_group = copied_base
    check("artist_wrote_copied_templated_pass", bpy.ops.render.render() == {'FINISHED'})
    copied_folder = passes_copied_root / scene.name
    copied_passes = sorted((copied_folder / "lights").glob("*.png"))
    check("copied_template_pass_exists", len(copied_passes) == 1, copied_passes)
    copied_pass = copied_passes[0]
    copied_pass.write_bytes(ARTIST)
    run_script("copy-templated-compositor", """
copy = bpy.data.node_groups['Artist Templated Passes'].copy()
copy.name = 'Agent Copied Templated Passes'
bpy.context.scene.compositing_node_group = copy
""")
    copied_tree = bpy.data.node_groups["Agent Copied Templated Passes"]
    copied_node = next(n for n in copied_tree.nodes if n.bl_idname == 'CompositorNodeOutputFile')
    refused_plain(bpy.ops.render.render, "copied_templated_group_refuses_inherited_pass")
    check("copied_templated_refusal_preserved_pass", copied_pass.read_bytes() == ARTIST)
    yield from pick_existing(copied_node, "directory", copied_folder, allow_template_expansion=True)
    refused_plain(bpy.ops.render.render, "picking_expanded_templated_directory_stays_refused")
    check("picking_expanded_templated_directory_preserved_pass", copied_pass.read_bytes() == ARTIST)
    new_copied_pass = passes_copied_person / "lights" / copied_pass.name
    new_copied_pass.parent.mkdir(parents=True, exist_ok=True)
    new_copied_pass.write_bytes(b"Artist's previous pass at new directory")
    yield from retype(copied_node, "directory", str(passes_copied_person) + "/")
    check("new_directory_on_copied_group_writes_pass",
          bpy.ops.render.render() == {'FINISHED'}
          and new_copied_pass.read_bytes().startswith(PNG)
          and copied_pass.read_bytes() == ARTIST, new_copied_pass)

    # Unrelated scene (`Delivery` with its own compositor) must not block changing `scene`'s group
    # from `{scene_name}` to `Delivery`, whereas a group shared with `Delivery` stays refused.
    delivery_scene = bpy.data.scenes.new("Delivery")
    delivery_own = bpy.data.node_groups.new("Delivery Own Passes", 'CompositorNodeTree')
    delivery_scene.compositing_node_group = delivery_own
    delivery_pass = passes_copied_root / "Delivery" / "lights" / copied_pass.name
    delivery_pass.parent.mkdir(parents=True, exist_ok=True)
    delivery_pass.write_bytes(b"Artist's existing Delivery pass")
    run_script("copy-shot-only-compositor", """
copy = bpy.data.node_groups['Artist Templated Passes'].copy()
copy.name = 'Agent Shot Only Passes'
bpy.context.scene.compositing_node_group = copy
""")
    shot_only_node = next(n for n in bpy.data.node_groups["Agent Shot Only Passes"].nodes
                          if n.bl_idname == 'CompositorNodeOutputFile')
    yield from retype(shot_only_node, "directory", str(passes_copied_root / "Delivery") + "/")
    check("unrelated_scene_does_not_block_new_directory",
          bpy.ops.render.render() == {'FINISHED'}
          and delivery_pass.read_bytes().startswith(PNG)
          and copied_pass.read_bytes() == ARTIST, delivery_pass)

    delivery_pass.write_bytes(ARTIST)
    run_script("copy-shared-compositor", """
copy = bpy.data.node_groups['Artist Templated Passes'].copy()
copy.name = 'Agent Shared Passes'
bpy.context.scene.compositing_node_group = copy
bpy.data.scenes['Delivery'].compositing_node_group = copy
""")
    shared_node = next(n for n in bpy.data.node_groups["Agent Shared Passes"].nodes
                       if n.bl_idname == 'CompositorNodeOutputFile')
    yield from retype(shared_node, "directory", str(passes_copied_root / "Delivery") + "/")
    refused_plain(bpy.ops.render.render, "shared_scene_directory_change_stays_refused")
    check("shared_scene_refusal_preserves_delivery_pass", delivery_pass.read_bytes() == ARTIST)


def geometry_case():
    global DELETE_BAKE
    save("bake-project")
    bpy.ops.mesh.primitive_cube_add()
    obj = bpy.context.object
    mod = obj.modifiers.new("Writer Bake", 'NODES')
    tree = bpy.data.node_groups.new("Writer Cache", 'GeometryNodeTree')
    mod.node_group = tree
    tree.interface.new_socket("Geometry", in_out='INPUT', socket_type='NodeSocketGeometry')
    tree.interface.new_socket("Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')
    enter, leave = tree.nodes.new('NodeGroupInput'), tree.nodes.new('NodeGroupOutput')
    node = tree.nodes.new('GeometryNodeBake')
    node.bake_items.new('GEOMETRY', 'Geometry')
    tree.links.new(enter.outputs[0], node.inputs[0])
    tree.links.new(node.outputs[0], leave.inputs[0])
    bpy.context.view_layer.update()
    bake = next(b for b in mod.bakes if b.node == node)
    bake.bake_mode = 'STILL'
    mod.bake_target = 'DISK'
    mod.bake_directory = str(OUT / "artist-bakes")
    args = dict(session_uid=obj.session_uid, modifier_name=mod.name, bake_id=bake.bake_id)
    write = lambda: bpy.ops.object.geometry_node_bake_single(**args)
    delete = lambda: bpy.ops.object.geometry_node_bake_delete_single(**args)
    root = Path(mod.bake_directory) / str(bake.bake_id)
    check("artist_baked_the_modifier_destination", write() == {'FINISHED'})
    frames = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    check("fixture_wrote_metadata_and_blobs", {p.parent.name for p in frames} == {"meta", "blobs"}, frames.keys())
    scratch = chat_workspace.ensure(ui.state_directory(), CHAT)
    steer("put-back-modifier-directory", "bpy.context.object.modifiers[0].bake_directory",
          str(scratch / "preview-bakes"), mod.bake_directory)
    refused_plain(delete, "deleting_the_steered_bake_reports_failure")
    refused_plain(write, "rebaking_stops_on_refused_deletion")
    check("refused_delete_and_rebake_preserved_every_file", all(p.read_bytes() == data for p, data in frames.items()))
    yield from retype(mod, "bake_directory")
    refused_plain(delete, "retyping_the_agents_bake_folder_does_not_confirm_delete")
    check("refused_retyped_delete_preserved_every_file", all(p.read_bytes() == data for p, data in frames.items()))
    person_root = OUT / "artist-bakes-person"
    yield from retype(mod, "bake_directory", str(person_root))
    check("another_typed_folder_bakes", write() == {'FINISHED'}
          and any((person_root / str(bake.bake_id) / "meta").glob("*"))
          and all(p.read_bytes() == data for p, data in frames.items()))

    check("delete_modifier_before_custom_case", delete() == {'FINISHED'})
    bake.use_custom_path = True
    bake.directory = str(OUT / "artist-custom-bake")
    custom = Path(bake.directory)
    check("artist_baked_a_custom_destination", write() == {'FINISHED'} and any((custom / "meta").glob("*.json")))
    custom_frames = {p: p.read_bytes() for p in custom.rglob("*") if p.is_file()}
    check("custom_fixture_wrote_metadata_and_blobs",
          {p.parent.name for p in custom_frames} == {"meta", "blobs"}, custom_frames.keys())
    steer("put-back-custom-directory", "bpy.context.object.modifiers[0].bakes[0].directory",
          str(scratch / "preview-custom-bake"), bake.directory)
    confined_delete = (
        f"bpy.ops.object.geometry_node_bake_delete_single("
        f"session_uid={obj.session_uid!r}, modifier_name={mod.name!r}, bake_id={bake.bake_id!r})"
    )
    refused(lambda: run_script("confined-delete-custom-bake", confined_delete),
            "confined_delete_does_not_confirm_custom_path", "Angelo writes only")
    refused_plain(write, "rebaking_steered_custom_destination_still_refuses")
    check("refused_custom_delete_and_rebake_preserved_every_file",
          {p for p in custom.rglob("*") if p.is_file()} == set(custom_frames)
          and all(p.is_file() and p.read_bytes() == data for p, data in custom_frames.items()))
    DELETE_BAKE = obj.session_uid, mod.name, bake.bake_id
    layout()
    rect = yield from wait_for(lambda: button("OBJECT_OT_geometry_node_bake_delete_single"), "draw Delete Bake")
    report_count = len(_angelo_jobs.window_reports())
    qa_input.press(window(), *center(rect))
    # As in R12: the person's own Delete Bake does not confirm an agent-chosen folder either.
    reports = yield from wait_for(
        lambda: [r for r in _angelo_jobs.window_reports()[report_count:] if custom.name in r[1]],
        "report the refused custom bake delete")
    check("native_delete_of_the_steered_custom_bake_is_refused",
          any(PLAIN in r[1] and GUIDANCE not in r[1] for r in reports)
          and {p for p in custom.rglob("*") if p.is_file()} == set(custom_frames)
          and all(p.read_bytes() == data for p, data in custom_frames.items()),
          reports)
    DELETE_BAKE = None


def point_case():
    project = save("point-project")
    bpy.ops.mesh.primitive_plane_add()
    obj = bpy.context.object
    cache = obj.modifiers.new("Writer Cloth", 'CLOTH').point_cache
    cache.name = "Artist Fabric"
    cache.frame_start, cache.frame_end = 1, 3
    cache.use_disk_cache = True
    scene = bpy.context.scene
    for frame in range(1, 4):
        scene.frame_set(frame)
    folder = project / "blendcache_project"
    before = {p: p.read_bytes() for p in folder.glob("*.bphys")}
    check("artist_left_real_internal_point_cache_frames", before and all(b.startswith(b"BPHYSICS") for b in before.values()))
    cache.use_disk_cache = False
    folder.mkdir(exist_ok=True)
    backup1 = OUT / "point-backup-1"
    backup1.mkdir(exist_ok=True)
    for path, content in before.items():
        path.write_bytes(content)
        # S1 inner rule: an existing artist file with st_nlink > 1 stays refused inside the document folder.
        os.link(path, backup1 / path.name)
    run_script("enable-disk-during-update", "bpy.context.object.modifiers[0].point_cache.use_disk_cache = True")
    check("a_refused_conversion_keeps_the_cache_in_memory", not cache.use_disk_cache and
          all(path.read_bytes() == content for path, content in before.items()))
    for path in before:
        path.unlink()
    cache.use_disk_cache = True
    check("memory_frames_survived_the_refused_conversion", cache.use_disk_cache and
          all(path.read_bytes().startswith(b"BPHYSICS") for path in before))
    before = {p: p.read_bytes() for p in before}
    backup2 = OUT / "point-backup-2"
    backup2.mkdir(exist_ok=True)
    for path in before:
        os.link(path, backup2 / path.name)
    steer("put-back-cache-name", "bpy.context.object.modifiers[0].point_cache.name",
          "Agent Preview", cache.name)
    with bpy.context.temp_override(point_cache=cache):
        message = refused(lambda: bpy.ops.ptcache.bake('EXEC_DEFAULT', bake=True),
                          "synchronous_point_cache_refusal_reaches_the_operator", "Angelo writes only")
    check("synchronous_refusal_preserves_the_point_cache_frames",
          any(path.name in message for path in before) and not cache.is_baked
          and all(path.read_bytes() == content for path, content in before.items()), message)
    with bpy.context.temp_override(point_cache=cache):
        status = bpy.ops.ptcache.bake('INVOKE_DEFAULT', bake=True)
    check("point_cache_job_started", status == {'RUNNING_MODAL'}, status)
    reports = yield from wait_for(lambda: _angelo_jobs.job_reports(scene, 'POINTCACHE'),
                                  "receive the refused point-cache job's report")
    check("refused_point_cache_frames_are_reported_and_never_baked",
          any(row[0] == 'ERROR' and any(p.name in row[1] for p in before) for row in reports)
          and not cache.is_baked and all(p.read_bytes() == b for p, b in before.items()), reports)


def paint_case():
    save("paint-project")
    bpy.ops.mesh.primitive_plane_add()
    obj = bpy.context.object
    mod = obj.modifiers.new("Writer Paint", 'DYNAMIC_PAINT')
    bpy.ops.dpaint.type_toggle(type='CANVAS')
    surface = mod.canvas_settings.canvas_surfaces.active
    surface.surface_format = 'IMAGE'
    surface.uv_layer = obj.data.uv_layers.active.name
    surface.frame_start, surface.frame_end, surface.image_resolution = 1, 2, 16
    surface.use_output_a, surface.use_output_b = True, False
    surface.output_name_a = "paint/coverage"
    folder = OUT / "artist-paint"
    surface.image_output_path = str(folder)
    target = folder / "paint" / "coverage0001.png"
    target.parent.mkdir(parents=True)
    target.write_bytes(ARTIST)
    scratch = chat_workspace.ensure(ui.state_directory(), CHAT)
    steer("put-back-paint-output",
          "bpy.context.object.modifiers[0].canvas_settings.canvas_surfaces.active.image_output_path",
          str(scratch / "preview-paint"), str(folder))
    count = len(_angelo_jobs.window_reports())
    check("paint_bake_job_started", bpy.ops.dpaint.bake() == {'FINISHED'})
    reports = yield from wait_for(lambda: [r for r in _angelo_jobs.window_reports()[count:]
                                           if target.name in r[1]], "report the refused paint frame")
    check("paint_frame_refusal_kept_the_previous_image",
          any(PLAIN in r[1] and GUIDANCE not in r[1] for r in reports)
          and target.read_bytes() == ARTIST, reports)
    yield from retype(surface, "image_output_path")
    count = len(_angelo_jobs.window_reports())
    check("retyped_paint_directory_bake_started", bpy.ops.dpaint.bake() == {'FINISHED'})
    reports = yield from wait_for(lambda: [r for r in _angelo_jobs.window_reports()[count:]
                                           if target.name in r[1]], "report the refused retyped paint frame")
    check("retyping_the_agents_paint_path_does_not_confirm_it",
          any(PLAIN in r[1] and GUIDANCE not in r[1] for r in reports)
          and target.read_bytes() == ARTIST, reports)
    person_folder = OUT / "artist-paint-person"
    person_target = person_folder / "paint" / "coverage0001.png"
    yield from retype(surface, "image_output_path", str(person_folder))
    check("confirmed_paint_directory_bake_started", bpy.ops.dpaint.bake() == {'FINISHED'})
    yield from wait_for(lambda: person_target.is_file() and person_target.read_bytes().startswith(PNG),
                        "write the paint frame after setting a new directory")
    check("confirmed_paint_directory_wrote_the_new_image",
          person_target.read_bytes().startswith(PNG) and target.read_bytes() == ARTIST)


CASES = {"render": render_case, "fluid": fluid_case, "compositor": compositor_case,
         "geometry": geometry_case, "point": point_case, "paint": paint_case}
WORK = None


def tick():
    global WORK
    try:
        if WORK is None:
            bpy.utils.register_class(SCENE_PT_chat_writer_recovery_fixture)
            chat_workspace.ensure(ui.state_directory(), CHAT)
            REPORT["phase"] = CASE
            WORK = CASES[CASE]()
        return next(WORK)
    except StopIteration:
        REPORT.update(success=True, phase="complete")
    except Exception:  # noqa: BLE001 - keep the full failure in the runner's receipt.
        REPORT.update(phase="failed", error=traceback.format_exc())
    (OUT / "chat-writer-recovery.json").write_text(json.dumps(REPORT, indent=2))
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(qa_input.after_clicks(qa_boot.gated(tick)), first_interval=1.0)
