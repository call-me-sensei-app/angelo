# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What a background job changes for itself is put back exactly: when it ends and from a file saved meanwhile.

``job_settings`` on real Blender data, without running a job. Checked: settings
that constrain each other come back whatever the order (an image format takes
its colour depth and view format with it; a video output takes its media
type), a setting found by name (a compositor node) is restored by its RNA
path, a setting that can no longer be reached is reported and never silently
skipped, and a file saved while a job's changes were applied (its settings,
the material node a bake made active, an image the bake created, the render
path and every File Output node's directory and file name, a simulation's
bake target and directory) opens as the person left it. Run only in a disposable instance with the exact Angelo
binary: ``--background --factory-startup --disable-autoexec
--python-exit-code 1``. No provider, account, network request or paid call.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import os
import sys
import tempfile
import traceback
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import bmesh
import bpy

assert "--factory-startup" in sys.argv and bpy.app.background, "Use a disposable headless factory-startup instance"
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-job-restore-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from angelo_agent import bake_maps_held, job_bake_caches, job_bake_targets, job_bakes, job_render_scene, job_settings  # noqa: E402
import long_jobs_fixtures as fx  # noqa: E402
import production_jobs_fixtures as pfx  # noqa: E402

report = {"checks": {}, "paid_requests": 0, "binary_path": bpy.app.binary_path, "version": bpy.app.version_string}
FORMAT = "render.image_settings."
FORMAT_PATHS = tuple(FORMAT + name for name in ("views_format", "color_depth", "color_mode", "media_type", "file_format"))


def check(name, condition):
    report["checks"][name] = bool(condition)
    assert condition, name


def image_format(scene):
    return {path: job_settings.get(scene, path) for path in FORMAT_PATHS}


def a_job_format(scene, identity="j1"):
    """A render job's own image format, applied as ``RenderRunner`` applies it."""
    overrides = job_settings.Overrides(scene, identity)
    overrides.apply({FORMAT + "media_type": "IMAGE", FORMAT + "file_format": "PNG"},
                    also_record=(FORMAT + "views_format", FORMAT + "color_depth", FORMAT + "color_mode"))
    return overrides


def constrained_settings():
    scene, settings = bpy.context.scene, bpy.context.scene.render.image_settings
    scene.render.use_multiview = True
    settings.media_type, settings.file_format = "IMAGE", "OPEN_EXR"
    settings.color_depth, settings.color_mode, settings.views_format = "32", "RGBA", "MULTIVIEW"
    before = image_format(scene)
    overrides = a_job_format(scene)
    check("a_png_job_changes_the_depth_and_view_format_too",
          (settings.file_format, settings.color_depth, settings.views_format) == ("PNG", "16", "INDIVIDUAL"))
    check("request_admitted_meanwhile_reads_the_persons_format",
          job_settings.scene_value(scene, FORMAT + "color_depth") == "32")
    check("constrained_settings_all_come_back", overrides.restore() == [] and image_format(scene) == before
          and job_settings.TAG not in scene)
    settings.media_type = "VIDEO"  # Blender then offers only its video format: a still job sets the media type first.
    before = image_format(scene)
    overrides = a_job_format(scene)
    check("a_video_output_renders_stills_for_the_job", (settings.media_type, settings.file_format) == ("IMAGE", "PNG"))
    check("a_video_output_comes_back", overrides.restore() == [] and image_format(scene) == before)
    settings.media_type = "IMAGE"
    scene.render.use_multiview = False


def named_settings():
    scene = bpy.context.scene
    tree = bpy.data.node_groups.new("Compositing", "CompositorNodeTree")
    scene.compositing_node_group = tree
    node = tree.nodes.new("CompositorNodeOutputFile")
    node.name, node.directory, node.file_name = 'Passes "A".001', "//renders/passes", "{blend_name}_"
    path = 'compositing_node_group.nodes["%s"].' % bpy.utils.escape_identifier(node.name)
    overrides = job_settings.Overrides(scene, "j2")
    overrides.apply({path + "directory": str(OUT / "staging"), path + "file_name": ""})
    check("a_named_setting_is_applied_by_its_rna_path", node.directory == str(OUT / "staging") and node.file_name == "")
    check("a_named_setting_comes_back", overrides.restore() == []
          and (node.directory, node.file_name) == ("//renders/passes", "{blend_name}_"))
    overrides = job_settings.Overrides(scene, "j3")
    overrides.apply({path + "directory": str(OUT / "staging"), "render.resolution_x": 320})
    node.name = "Renamed by the person"
    unrestored = overrides.restore()
    check("an_unreachable_setting_is_reported_and_the_rest_restored",
          unrestored == [path + "directory"] and scene.render.resolution_x != 320 and job_settings.TAG not in scene)
    node.directory = "//renders/passes"


def bake_material():
    """A material whose active node is its shader and whose shown texture is another image's node."""
    scene = bpy.context.scene
    low = pfx.low_plane(scene)
    material = low.data.materials[0]
    nodes = material.node_tree.nodes
    albedo = nodes.new("ShaderNodeTexImage")
    albedo.name, albedo.image = "Albedo", pfx.data_image("Albedo", 8)
    nodes.active = albedo  # The shown texture.
    shader = next(node for node in nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
    nodes.active = shader
    for node in nodes:
        node.select = node == shader
    return low, material


def saved_while_a_bake_ran():
    scene = bpy.context.scene
    scene.render.engine, scene.cycles.samples = "BLENDER_EEVEE", 32
    low, material = bake_material()
    before, images = pfx.node_state(material), sorted(image.name for image in bpy.data.images)
    material_name = material.name
    check("fixture_shows_another_texture_than_the_active_node",
          before["active"] == "Principled BSDF" and before["textured"] == ["Albedo"])
    overrides = job_settings.Overrides(scene, "j4")
    overrides.apply({"render.engine": "CYCLES", "cycles.samples": 4})
    name = job_bake_targets.new_image_name(low, "NORMAL")
    created = job_bake_targets.create_image(name, (8, 8), "NORMAL")
    created_id = bake_maps_held.hold(created, scene)
    overrides.note(job_bake_targets.CREATED_KEY, created_id)
    nodes = job_bake_targets.TargetNodes(low, created)
    overrides.note(job_bake_targets.RESTORE_KEY, nodes.apply(scene))
    during = pfx.node_state(material)
    check("the_bake_image_is_the_active_selected_shown_texture", during["active"] == job_bake_targets.TEMPORARY_NODE
          and job_bake_targets.TEMPORARY_NODE in during["selected"]
          and during["textured"] == [job_bake_targets.TEMPORARY_NODE])
    saved = OUT / "saved-while-baking.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(saved), copy=True)
    created.name = "Renamed bake destination"
    other_image = bpy.data.images.new(name, 8, 8)
    tree = material.node_tree
    tree.nodes.active.name = "Renamed bake target node"
    other_node = tree.nodes.new("ShaderNodeValue")
    other_node.name = job_bake_targets.TEMPORARY_NODE
    nodes.restore(scene)
    job_bake_targets.remove_created(created_id, scene)
    check("live_cleanup_keeps_the_new_image_and_node_using_the_old_names",
          bpy.data.images.get(name) == other_image and tree.nodes.get(other_node.name) == other_node
          and "Renamed bake destination" not in bpy.data.images and "Renamed bake target node" not in tree.nodes)
    tree.nodes.remove(other_node)
    bpy.data.images.remove(other_image)
    check("the_job_puts_the_material_and_images_back", overrides.restore() == [] and pfx.node_state(material) == before
          and sorted(image.name for image in bpy.data.images) == images and scene.render.engine == "BLENDER_EEVEE")
    check("successful_live_restore_releases_the_bake_records", bake_maps_held.REFERENCES not in scene
          and bake_maps_held.OWNERSHIP not in scene and bake_maps_held.OWNERSHIP not in material)
    bpy.ops.wm.open_mainfile(filepath=str(saved))
    scene, material = bpy.context.scene, bpy.data.materials[material_name]  # Every earlier reference is gone.
    check("the_saved_file_holds_the_jobs_changes", job_settings.TAG in scene and scene.render.engine == "CYCLES"
          and pfx.node_state(material)["active"] == job_bake_targets.TEMPORARY_NODE and name in bpy.data.images)
    check("opening_it_restores_what_the_job_left", job_settings.restore_tags() == [scene.name]
          and pfx.node_state(material) == before and sorted(image.name for image in bpy.data.images) == images
          and (scene.render.engine, scene.cycles.samples) == ("BLENDER_EEVEE", 32) and job_settings.TAG not in scene)
    check("successful_file_recovery_releases_the_bake_records", bake_maps_held.REFERENCES not in scene
          and bake_maps_held.OWNERSHIP not in scene and bake_maps_held.OWNERSHIP not in material)
    scene[job_settings.TAG] = json.dumps({"job": "j9", "values": ["not", "a", "map"], "extras": {"unknown": 1}})
    check("an_unreadable_record_is_dropped_without_an_error", job_settings.restore_tags() == [scene.name]
          and job_settings.TAG not in scene)


def saved_while_a_render_ran():
    """A stereo scene with File Output nodes, one in a group: a job's plan redirects them all, and a file saved
    meanwhile opens with the person's own paths and formats."""
    scene = bpy.context.scene
    own = OUT / "the persons own folder"
    pfx.stereo_scene(scene)
    pfx.compositor(scene, own)
    scene.render.filepath = str(own / "{blend_name}_####")
    settings = scene.render.image_settings
    settings.media_type, settings.file_format = "IMAGE", "OPEN_EXR"
    settings.color_depth, settings.views_format = "32", "MULTIVIEW"
    before = pfx.output_settings(scene)
    staging = OUT / "work {space}" / ".angelo-job-j5"
    plan = job_render_scene.Plan(scene, "PNG")
    overrides = job_settings.Overrides(scene, "j5")
    values = {job_render_scene.FORMAT + "media_type": "IMAGE", job_render_scene.FORMAT + "file_format": "PNG"}
    values.update(plan.settings(staging))
    overrides.apply(values, also_record=job_render_scene.FORMAT_DEPENDENTS)
    nodes = pfx.file_output_nodes(scene)
    check("every_file_output_node_is_sent_into_the_jobs_folder", all(
        node.directory.replace("{{", "{").replace("}}", "}").startswith(str(staging)) and "{blend_name}" not in node.file_name
        for name, node in nodes.items() if name != "Muted") and nodes["Muted"].directory == str(own)
        and scene.render.filepath == job_render_scene.escape(staging / "frame_"))
    check("blender_names_the_views_as_planned", plan.check_paths(scene, 7) is None)
    saved = OUT / "saved-while-rendering.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(saved), copy=True)
    check("the_job_puts_every_path_and_format_back", overrides.restore() == [] and pfx.output_settings(scene) == before)
    bpy.ops.wm.open_mainfile(filepath=str(saved))
    scene = bpy.context.scene
    check("the_saved_file_holds_the_jobs_paths", str(staging.name) in scene.render.filepath and job_settings.TAG in scene)
    check("opening_it_restores_every_path_and_format", job_settings.restore_tags() == [scene.name]
          and pfx.output_settings(scene) == before and job_settings.TAG not in scene)


def saved_while_a_simulation_baked():
    """A simulation's bake settings point into a job's staging while it bakes to disk: a file saved then opens
    with the person's own target and directory."""
    scene = bpy.context.scene
    host = fx.simulation(scene, grid=4, frames=3)
    modifier = host.modifiers["Simulation"]
    modifier.bake_directory, modifier.bakes[0].use_custom_path = "//own cache", True
    modifier.bakes[0].directory = "//own cache/zone"
    before = pfx.bake_settings_of(host)
    ranges = lambda bake: (1, 3)  # noqa: E731
    plan = job_bake_caches.plan(host, [(modifier, modifier.bakes[0])], ranges)
    overrides = job_settings.Overrides(scene, "j6")
    overrides.apply(job_bake_caches.settings(host, plan, OUT / "caches" / ".angelo-job-j6"))
    during = pfx.bake_settings_of(host)["Simulation"]
    check("the_bake_is_sent_into_the_jobs_folder", during["target"] == "DISK" and ".angelo-job-j6" in during["directory"]
          and during["bakes"][0][:2] == ("INHERIT", False))
    saved = OUT / "saved-while-simulating.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(saved), copy=True)
    check("the_job_puts_the_bake_settings_back", overrides.restore() == [] and pfx.bake_settings_of(host) == before)
    bpy.ops.wm.open_mainfile(filepath=str(saved))
    scene, host = bpy.context.scene, bpy.data.objects["SimHost"]
    check("opening_the_saved_file_restores_the_bake_settings", ".angelo-job-j6" in pfx.bake_settings_of(host)[
        "Simulation"]["directory"] and job_settings.restore_tags() == [scene.name]
        and pfx.bake_settings_of(host) == before and job_settings.TAG not in scene)


def automatic_cage_by_identity():
    scene = bpy.context.scene
    mesh = bpy.data.meshes.new("Cage mesh")
    cage = bpy.data.objects.new("Cage", mesh)
    scene.collection.objects.link(cage)
    cage_id, mesh_id = cage.session_uid, mesh.session_uid
    record = bake_maps_held.cage_record(cage, scene)
    cage.name, mesh.name = "Renamed cage", "Renamed cage mesh"
    other_mesh = bpy.data.meshes.new("Cage mesh")
    other_object = bpy.data.objects.new("Cage", other_mesh)
    scene.collection.objects.link(other_object)
    cage.data = other_mesh
    bake_maps_held.remove_cage(record, scene, recover=False)
    check("automatic_cage_cleanup_uses_both_recorded_ids", all(obj.session_uid != cage_id for obj in bpy.data.objects)
          and all(item.session_uid != mesh_id for item in bpy.data.meshes)
          and bpy.data.objects.get("Cage") == other_object and bpy.data.meshes.get("Cage mesh") == other_mesh
          and bake_maps_held.REFERENCES not in scene)


def staged_scratch(identity):
    from angelo_agent import bake_maps_steps as steps

    scene = bpy.context.scene
    target, material = bake_material()
    before = pfx.node_state(material)
    scratch = steps.scratch_image((8, 8), [])
    notes = steps.new_notes()
    notes["images"].append(steps.scratch.scratch_record(scratch))
    notes["nodes"] = job_bake_targets.TargetNodes(target, scratch).apply(scene)
    steps.hold_scratch(scene, notes)
    overrides = job_settings.Overrides(scene, identity)
    overrides.apply({"cycles.samples": 1})
    overrides.note(steps.NOTES_KEY, notes)
    return overrides, notes, material, before, scratch


def temporary_bake_allocations_roll_back():
    from angelo_agent import bake_cage_host, bake_maps_steps as steps

    images = {image.session_uid for image in bpy.data.images}
    records, allocated = [], []

    def fail_tile(**_kwargs):
        allocated.extend(image.session_uid for image in bpy.data.images if image.session_uid not in images)
        raise RuntimeError("fixture tile setup failed")

    image_api = SimpleNamespace(data=bpy.data, context=bpy.context,
                                ops=SimpleNamespace(image=SimpleNamespace(tile_add=fail_tile)))
    with patch.object(steps, "bpy", image_api):
        try:
            steps.scratch_image((8, 8), [1002, 1003], records=records)
        except RuntimeError as error:
            check("udim_setup_raised_after_allocating_the_image", str(error) == "fixture tile setup failed"
                  and len(allocated) == 1)
        else:
            raise AssertionError("the fixture never reached tile setup")
    check("udim_constructor_rolls_back_before_handoff",
          not records and {image.session_uid for image in bpy.data.images} == images)

    target, _material = bake_material()
    scene = bpy.context.scene
    graph = bpy.context.evaluated_depsgraph_get()
    objects, meshes = ({item.session_uid for item in items} for items in (bpy.data.objects, bpy.data.meshes))
    count = len(target.data.vertices)
    np = bake_cage_host.np
    measurement = {"cage": True}, np.full(count, 0.05), np.tile((0, 0, 1), (count, 1))

    def fail_cage_handoff(cage, owner):
        check("cage_handoff_reached_after_object_and_mesh_allocation",
              owner == scene and bool(cage.users_collection)
              and cage.session_uid not in objects and cage.data.session_uid not in meshes)
        raise RuntimeError("fixture cage handoff failed")

    with patch.object(bake_cage_host, "_for_step", return_value=measurement), \
            patch.object(bake_maps_held, "cage_record", side_effect=fail_cage_handoff):
        try:
            bake_cage_host.make_cage(graph, target, [target], scene=scene, records=records)
        except RuntimeError as error:
            check("cage_handoff_raised", str(error) == "fixture cage handoff failed")
        else:
            raise AssertionError("the fixture never reached cage handoff")
    check("cage_constructor_rolls_back_both_ids_before_handoff",
          not records and {item.session_uid for item in bpy.data.objects} == objects
          and {item.session_uid for item in bpy.data.meshes} == meshes)


def saved_during_deferred_bake_cleanup():
    from angelo_agent import bake_maps_lifecycle, job_bake_maps

    scene = bpy.context.scene
    scene.cycles.samples = 27
    overrides, notes, material, before, scratch = staged_scratch("deferred-bake")
    material_name, scratch_name = material.name, scratch.name
    runner = job_bake_maps.TextureSetRunner.__new__(job_bake_maps.TextureSetRunner)
    runner.scene, runner.overrides, runner.notes, runner.run = scene, overrides, notes, object()
    runner.identity, runner.watching_inputs = overrides.identity, True
    runner.handlers, runner.checks, runner.chain = (), [], lambda: None
    runner.pool = runner.atlas = runner.staging = runner.writer = None
    running, timers = True, []

    def input_control(job, action):
        assert job == runner.identity
        return running if action == "RUNNING" else True

    timer_api = SimpleNamespace(register=lambda callback, **kwargs: timers.append(callback),
                                is_registered=lambda callback: False)
    with patch.object(bake_maps_lifecycle, "_input_control", side_effect=input_control):
        with patch.object(bake_maps_lifecycle, "bpy", SimpleNamespace(app=SimpleNamespace(timers=timer_api))), \
                patch.object(bake_maps_lifecycle.edit_tool_hold, "guarded", side_effect=lambda callback: callback):
            runner._undo_start()
        timer, = timers
        check("native_bake_keeps_the_live_tag_and_scratch_until_it_drains", timer() == 0.05
              and job_settings.TAG in scene and scene.cycles.samples == 1 and scratch_name in bpy.data.images)
        saved = OUT / "saved-during-bake-cleanup.blend"
        bpy.ops.wm.save_as_mainfile(filepath=str(saved), copy=True)
        running = False
        check("the_deferred_timer_restores_settings_and_drops_bake_ownership", timer() is None
              and scene.cycles.samples == 27 and pfx.node_state(material) == before
              and scratch_name not in bpy.data.images and job_settings.TAG not in scene
              and bake_maps_held.OWNERSHIP not in scene and bake_maps_held.OWNERSHIP not in material)
    bpy.ops.wm.open_mainfile(filepath=str(saved))
    scene = bpy.context.scene
    check("a_file_saved_during_the_drain_still_has_full_evidence", job_settings.TAG in scene
          and job_settings.restore_tags() == [scene.name] and scene.cycles.samples == 27
          and scratch_name not in bpy.data.images and pfx.node_state(bpy.data.materials[material_name]) == before)


def bake_recovery_belongs_to_the_original_scene():
    from angelo_agent import bake_maps_steps as steps

    scene = bpy.context.scene
    scene.render.engine, scene.cycles.samples, scene.cycles.film_exposure = "BLENDER_EEVEE", 31, 1.75
    overrides, notes, material, before, scratch = staged_scratch("scene-copy-bake")
    overrides.apply({"render.engine": "CYCLES", "cycles.film_exposure": 1.0})
    scratch_name, material_name = scratch.name, material.name
    group = bpy.data.node_groups.new("Recovery group reference", 'ShaderNodeTree')
    cage_mesh = bpy.data.meshes.new("Recovery cage mesh reference")
    cage = bpy.data.objects.new("Recovery cage object", cage_mesh)
    scene.collection.objects.link(cage)
    group_name, mesh_name, cage_name = group.name, cage_mesh.name, cage.name
    notes["graphs"].append({"material": None, "groups": [bake_maps_held.hold(group, scene)]})
    notes["objects"].append(bake_maps_held.cage_record(cage, scene))
    overrides.note(steps.NOTES_KEY, notes)
    scene["Copy fixture"] = 7
    original_evidence = json.dumps({"older": [{"values": {"cycles.samples": 12}}]})
    scene[job_settings.RECOVERY_EVIDENCE] = original_evidence
    keys = (job_settings.TAG, bake_maps_held.OWNERSHIP, bake_maps_held.REFERENCES, steps.SCRATCH_REFS)
    expected_settings = ("BLENDER_EEVEE", 31, 1.75)
    during = ("CYCLES", 1, 1.0)
    users = (group.users, cage_mesh.users, scratch.users)
    check("the_original_holds_the_temporary_resources", users[:2] == (1, 2) and users[2] > 0)

    def values(owner):
        return owner.render.engine, owner.cycles.samples, owner.cycles.film_exposure

    def verified_copy(mode, copied, *, has_evidence=False):
        copied.use_fake_user = True
        check(mode + "_restores_settings_without_inheriting_the_restore_ledger",
              copied["Copy fixture"] == 7 and values(copied) == expected_settings
              and all(key not in copied for key in keys)
              and (job_settings.RECOVERY_EVIDENCE in copied) == has_evidence)
        check(mode + "_keeps_the_original_settings_and_resource_users",
              all(key in scene for key in keys) and values(scene) == during
              and scene[job_settings.RECOVERY_EVIDENCE] == original_evidence
              and (group.users, cage_mesh.users, scratch.users) == users)
        return copied.name

    copies, full_copy_evidence = [], None
    for mode in ("EMPTY", "LINK_COPY", "FULL_COPY"):
        check(mode + "_scene_operator_finished", bpy.ops.scene.new(type=mode) == {'FINISHED'})
        duplicate = bpy.context.scene
        copies.append(verified_copy(mode, duplicate, has_evidence=mode == "FULL_COPY"))
        if mode == "FULL_COPY":
            full_copy_name = duplicate.name
            full_copy_evidence = duplicate[job_settings.RECOVERY_EVIDENCE]
            evidence, = json.loads(full_copy_evidence)["scene-copy-bake"]
            by_source = {entry["source"]: entry["copy"] for entry in evidence["copied_resources"]}
            check("full_copy_keeps_passive_evidence_for_the_cage_it_duplicated",
                  duplicate.objects[by_source[cage_name]].data.name == by_source[mesh_name]
                  and bake_maps_held.OWNERSHIP not in duplicate.objects[by_source[cage_name]])
        bpy.context.window.scene = scene

    copied = scene.copy()
    copies.append(verified_copy("rna_copy", copied))
    unowned = json.loads(json.dumps(notes))
    pending = steps.restore_notes(unowned, copied)
    check("same_session_scratch_recovery_requires_the_scenes_ownership", pending["images"] == notes["images"]
          and scratch_name in bpy.data.images and group.users == 1)

    # A linked scene user and a local user exercise the copy branch of Make Local.
    library_user = bpy.data.scenes.new("User of the library scene")
    library_user.use_fake_user = True
    library_user.background_set = scene
    library_user_name = library_user.name
    library = OUT / "bake-recovery-scene-library.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(library), copy=True)
    bpy.data.scenes.remove(library_user)
    with bpy.data.libraries.load(str(library), link=True) as (_, loaded):
        loaded.scenes = [scene.name, library_user_name]
    linked, library_user = loaded.scenes
    check("the_linked_fixture_has_the_original_recovery_record", linked.library is not None
          and all(key in linked for key in keys) and library_user.background_set == linked)
    copied.background_set = linked
    localized = linked.make_local()
    check("make_local_copies_when_a_linked_user_still_needs_the_scene",
          localized != linked and localized.library is None and copied.background_set == localized
          and library_user.background_set == linked and all(key in linked for key in keys))
    local_copy_name = verified_copy("make_local_copy", localized, has_evidence=True)
    copies.append(local_copy_name)

    bpy.data.scenes.remove(library_user)
    # A direct local user, then Make Local again. Blender localizes in place or copies, by its own usage scan
    # (data inside the library can still use the scene); either way the result is local, its local user follows
    # it, and verified_copy checks that it carries no restore ledger.
    copied.background_set = linked
    check("the_second_make_local_has_a_direct_local_user",
          copied.background_set == linked and linked.library is not None and not linked.is_library_indirect)
    localized = linked.make_local()
    check("the_second_make_local_leaves_no_library", localized.library is None)
    check("the_second_make_local_keeps_its_local_user", copied.background_set == localized)
    local_name = verified_copy("make_local", localized, has_evidence=True)
    copies.append(local_name)

    saved = OUT / "bake-recovery-scene-copies.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(saved), copy=True)
    bpy.ops.wm.open_mainfile(filepath=str(saved))
    scene = bpy.context.scene
    check("the_original_scene_can_recover_after_reopening_with_copies", job_settings.restore_tags() == [scene.name]
          and bpy.data.images.get((scratch_name, None)) is None and bpy.data.node_groups.get((group_name, None)) is None
          and bpy.data.objects.get((cage_name, None)) is None and bpy.data.meshes.get((mesh_name, None)) is None
          and pfx.node_state(bpy.data.materials[material_name, None]) == before and values(scene) == expected_settings
          and all(key not in bpy.data.scenes[name] for key in keys for name in copies)
          and all(values(bpy.data.scenes[name]) == expected_settings for name in copies)
          and bpy.data.scenes[full_copy_name][job_settings.RECOVERY_EVIDENCE] == full_copy_evidence)
    check("localized_scenes_keep_passive_evidence_for_staged_library_content",
          all(json.loads(bpy.data.scenes[name][job_settings.RECOVERY_EVIDENCE])
              == {"scene-copy-bake": [{steps.NOTES_KEY: notes}]} for name in (local_copy_name, local_name)))


def failed_settings_and_animation_survive_reopen():
    scene = bpy.context.scene
    missing = "compositing_node_group.nodes[\"Removed output\"].directory"
    channel = {"source": "drivers", "path": "cycles.samples", "index": 0}
    scene[job_settings.TAG] = json.dumps({"job": "partial-settings", "values": {"cycles.samples": 19, missing: "//old"},
                                         "extras": {job_settings.animated.HELD: [channel]}})
    copied = scene.copy()
    copied.use_fake_user = True
    copy_name = copied.name
    check("a_copy_restores_its_reachable_values_and_keeps_passive_evidence",
          copied.cycles.samples == 19 and job_settings.TAG not in copied
          and json.loads(copied[job_settings.RECOVERY_EVIDENCE]) == {"partial-settings": [{"values": {missing: "//old"}}]})
    saved = OUT / "partial-bake-settings.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(saved), copy=True)
    bpy.ops.wm.open_mainfile(filepath=str(saved))
    scene = bpy.context.scene
    check("a_partial_recovery_is_not_reported_as_restored", job_settings.restore_tags() == []
          and scene.cycles.samples == 19 and job_settings.TAG not in scene)
    pending, = json.loads(scene[job_settings.RECOVERY_EVIDENCE])["partial-settings"]
    check("only_unrestored_settings_and_animation_are_saved_as_evidence",
          pending == {"values": {missing: "//old"}, job_settings.animated.HELD: [channel]})
    copied = bpy.data.scenes[copy_name]
    check("copy_evidence_survives_reopen_without_recovery_authority", job_settings.TAG not in copied
          and copied.cycles.samples == 19
          and json.loads(copied[job_settings.RECOVERY_EVIDENCE]) == {"partial-settings": [{"values": {missing: "//old"}}]})


def legacy_bake_ownership_survives_as_evidence():
    scene = bpy.context.scene
    target, material = bake_material()
    image = job_bake_targets.create_image("Legacy bake destination", (8, 8), "NORMAL")
    records = job_bake_targets.TargetNodes(target, image).apply()
    token = uuid4().hex
    mark = bake_maps_held.OWNER_PREFIX + token
    scene[bake_maps_held.REFERENCES] = {token: material}
    material[mark] = scene.session_uid
    records[0]["material"].update(ref=token, scene_uid=scene.session_uid, process="an earlier Angelo")
    staged, name = pfx.node_state(material), material.name
    samples, identity = scene.cycles.samples, "legacy-bake"
    overrides = job_settings.Overrides(scene, identity)
    overrides.apply({"cycles.samples": 1})
    overrides.note(job_bake_targets.RESTORE_KEY, records)

    saved = OUT / "legacy-bake-ownership.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(saved), copy=True)
    bpy.ops.wm.open_mainfile(filepath=str(saved))
    scene, material = bpy.context.scene, bpy.data.materials[name]
    check("legacy_bake_restores_settings_and_preserves_the_referenced_material", job_settings.restore_tags() == []
          and job_settings.TAG not in scene and scene.cycles.samples == samples and pfx.node_state(material) == staged)
    evidence, = json.loads(scene[job_settings.RECOVERY_EVIDENCE])[identity]
    check("legacy_material_reference_and_record_are_retained_as_evidence",
          evidence == {job_bake_targets.RESTORE_KEY: records} and scene[bake_maps_held.REFERENCES][token] == material
          and material[mark] == records[0]["material"]["scene_uid"])


def _quad_mesh(scene, name):
    bm = bmesh.new()
    bm.faces.new([bm.verts.new((0.0, 0.0, 0.0)), bm.verts.new((0.8, 0.0, 0.0)),
                  bm.verts.new((0.8, 0.8, 0.0)), bm.verts.new((0.0, 0.8, 0.0))])
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    return obj


def _op_witness_bpy(real_bpy, group, op_name, log):
    real_group = getattr(real_bpy.ops, group)

    class _Group:
        def __getattr__(self, name):
            fn = getattr(real_group, name)
            if name == op_name:
                def wrapped(*args, **kwargs):
                    log.append((real_bpy.context.window, real_bpy.context.scene, real_bpy.context.view_layer))
                    return fn(*args, **kwargs)
                return wrapped
            return fn

    class _Ops:
        def __getattr__(self, name):
            return _Group() if name == group else getattr(real_bpy.ops, name)

    class _Proxy:
        ops = _Ops()

        def __getattr__(self, name):
            return getattr(real_bpy, name)

    return _Proxy()


def _add_sim_modifier(obj, name="SimMod"):
    mod = obj.modifiers.new(name, "NODES")
    group = bpy.data.node_groups.new(name + "Tree", "GeometryNodeTree")
    group.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    group.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    g_in = group.nodes.new("NodeGroupInput")
    g_out = group.nodes.new("NodeGroupOutput")
    sim_in = group.nodes.new("GeometryNodeSimulationInput")
    sim_out = group.nodes.new("GeometryNodeSimulationOutput")
    sim_in.pair_with_output(sim_out)
    set_pos = group.nodes.new("GeometryNodeSetPosition")
    set_pos.inputs["Offset"].default_value = (0.0, 0.0, 1.0)
    group.links.new(g_in.outputs["Geometry"], sim_in.inputs["Geometry"])
    group.links.new(sim_in.outputs["Geometry"], set_pos.inputs["Geometry"])
    group.links.new(set_pos.outputs["Geometry"], sim_out.inputs["Geometry"])
    group.links.new(sim_out.outputs["Geometry"], g_out.inputs["Geometry"])
    mod.node_group = group
    return mod, set_pos


def _eval_z_at_frame(scene, layer, obj, frame):
    for f in range(1, frame + 1):
        scene.frame_set(f)
    layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    return round(obj.evaluated_get(depsgraph).data.vertices[0].co.z, 3)


def closed_window_physics_and_simulation_cleanups():
    """Closed-window two-scene cleanup for physics, packed simulation, and disk simulation caches."""
    win = bpy.context.window_manager.windows[0]
    orig_scene, orig_layer = win.scene, win.view_layer
    job_scene = bpy.data.scenes.new("SibJobScene")
    other_scene = bpy.data.scenes.new("SibSurvivingScene")
    job_layer, other_layer = job_scene.view_layers[0], other_scene.view_layers[0]
    job_scene.frame_start, job_scene.frame_end = 1, 2
    other_scene.frame_start, other_scene.frame_end = 1, 2
    try:
        # 1) Physics point cache baked in job_scene; witness (None, job_scene, job_layer) at ptcache.free_bake.
        cloth_obj = _quad_mesh(job_scene, "ClothObj")
        cache = cloth_obj.modifiers.new("Cloth", "CLOTH").point_cache
        cache.frame_start, cache.frame_end = 1, 2
        win.scene, win.view_layer = job_scene, job_layer
        with bpy.context.temp_override(window=win, point_cache=cache):
            bpy.ops.ptcache.bake(bake=True)
        was_baked = cache.is_baked

        phys = job_bakes.PhysicsBakeRunner.__new__(job_bakes.PhysicsBakeRunner)
        phys.window, phys.scene, phys.layer = None, job_scene, job_layer
        phys.caches, phys.staging = [cache], None   # As Runner.__init__ leaves it before a staging exists.
        win.scene, win.view_layer = other_scene, other_layer
        phys_log = []
        # The free runs in job_bake_caches.free_point_caches (with the job's own write roots): witness it there.
        with patch.object(job_bakes.caches, "bpy", _op_witness_bpy(bpy, "ptcache", "free_bake", phys_log)):
            phys._free_own()
        check("physics_free_own_cleared_cache_on_owning_scene",
              was_baked and not cache.is_baked and phys_log == [(None, job_scene, job_layer)])

        # 2) Packed simulation bake in job_scene; prove bake locks frame-2 Z before delete and runs live after.
        sim_obj = _quad_mesh(job_scene, "PackedSimObj")
        sim_mod, set_pos = _add_sim_modifier(sim_obj, "PackedSim")
        sim_mod.bake_target = "PACKED"
        win.scene, win.view_layer = job_scene, job_layer
        with bpy.context.temp_override(window=win, active_object=sim_obj, object=sim_obj, selected_objects=[sim_obj]):
            bpy.ops.object.simulation_nodes_cache_bake(selected=True)
        set_pos.inputs["Offset"].default_value = (0.0, 0.0, 10.0)
        z_baked = _eval_z_at_frame(job_scene, job_layer, sim_obj, 2)

        sim = job_bakes.SimulationBakeRunner.__new__(job_bakes.SimulationBakeRunner)
        sim.window, sim.scene, sim.layer = None, job_scene, job_layer
        sim.disk, sim.target = False, sim_obj
        win.scene, win.view_layer = other_scene, other_layer
        sim_log = []
        with patch.object(job_bakes, "bpy",
                          _op_witness_bpy(bpy, "object", "simulation_nodes_cache_delete", sim_log)):
            sim_status, _sim_reason, _sim_receipt = sim._finish(True)
        win.scene, win.view_layer = job_scene, job_layer
        z_after = _eval_z_at_frame(job_scene, job_layer, sim_obj, 2)
        check("packed_sim_finish_deleted_bake_on_owning_scene",
              sim_status == "cancelled" and sim_log == [(None, job_scene, job_layer)]
              and abs(z_baked - 2.0) < 0.05 and abs(z_after - 20.0) < 0.05)

        # 3) Disk simulation bake in job_scene; forget_partial forgets it without deleting files on disk.
        disk_obj = _quad_mesh(job_scene, "DiskSimObj")
        disk_mod, disk_set_pos = _add_sim_modifier(disk_obj, "DiskSim")
        disk_mod.bake_target = "DISK"
        disk_dir = OUT / "disk-sim-staging"
        disk_mod.bake_directory = str(disk_dir)
        win.scene, win.view_layer = job_scene, job_layer
        with bpy.context.temp_override(window=win, active_object=disk_obj, object=disk_obj,
                                       selected_objects=[disk_obj]):
            bpy.ops.object.simulation_nodes_cache_bake(selected=True)
        files_before = sorted(p.name for p in disk_dir.rglob("*") if p.is_file()) if disk_dir.exists() else []
        disk_set_pos.inputs["Offset"].default_value = (0.0, 0.0, 10.0)
        disk_z_baked = _eval_z_at_frame(job_scene, job_layer, disk_obj, 2)
        entries = [{"modifier": disk_mod.name, "folder": "DiskSim",
                    "bakes": [{"index": 0, "id": disk_mod.bakes[0].bake_id, "frames": [1, 2]}]}]
        win.scene, win.view_layer = other_scene, other_layer
        disk_log = []
        with patch.object(job_bake_caches, "bpy",
                          _op_witness_bpy(bpy, "object", "geometry_node_bake_delete_single", disk_log)):
            job_bake_caches.forget_partial(None, disk_obj, entries, scene=job_scene, view_layer=job_layer)
        win.scene, win.view_layer = job_scene, job_layer
        disk_z_after = _eval_z_at_frame(job_scene, job_layer, disk_obj, 2)
        files_after = sorted(p.name for p in disk_dir.rglob("*") if p.is_file()) if disk_dir.exists() else []
        check("disk_sim_forget_partial_forgot_bake_on_owning_scene",
              bool(files_before) and files_after == files_before and disk_mod.bake_directory == ""
              and abs(disk_z_baked - 2.0) < 0.05 and abs(disk_z_after - 20.0) < 0.05
              and disk_log == [(None, job_scene, job_layer)])
    finally:
        win.scene, win.view_layer = orig_scene, orig_layer
        bpy.data.scenes.remove(job_scene)
        bpy.data.scenes.remove(other_scene)


def run_checks():
    constrained_settings()
    named_settings()
    saved_while_a_bake_ran()
    saved_while_a_render_ran()
    saved_while_a_simulation_baked()
    automatic_cage_by_identity()
    temporary_bake_allocations_roll_back()
    saved_during_deferred_bake_cleanup()
    bake_recovery_belongs_to_the_original_scene()
    failed_settings_and_animation_survive_reopen()
    legacy_bake_ownership_survives_as_evidence()
    closed_window_physics_and_simulation_cleanups()
    report["success"] = True


try:
    run_checks()
except Exception:
    report.update(success=False, error=traceback.format_exc())
(OUT / "job-restore.json").write_text(json.dumps(report, indent=2, default=str))
print("ANGELO_JOB_RESTORE", json.dumps({key: report.get(key) for key in ("success", "paid_requests")}), flush=True)
assert report.get("success"), report.get("error")
