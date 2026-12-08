# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Settings commits on owners whose stored state the evaluation also writes, and on objects a program creates.

The stored-settings seal digests Object and data owners as an ID copy without caches holds them,
without the active depsgraph's write-backs and the simulation caches' bookkeeping
(bpy_angelo_settings_write_backs.hh). Plain settings edits must therefore commit on a cloth object
with cached frames and a soft body, also when only their caches changed at the bound frame between
preview and Accept, on a hair-particle object, a driven object and an armature in Pose Mode, also
after timeline playback. A Studio camera a program creates without an alias keeps one identity
through a retained (file-backed) preview to Accept, and a camera-only Studio setup commits beside
sequencer data its setter cannot reach, while a frame-range write there is still refused. In a saved
project an owner with relative paths commits through a retained preview, and after a Save As that
rebases those paths without an Undo step, Undo of a settings commit returns to that commit's Before.
Run only in a disposable instance with the exact Angelo binary: ``--background --factory-startup
--disable-autoexec --python-exit-code 1``. No provider, account, network request or paid call.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import re
import tempfile
import traceback
from pathlib import Path

import bpy

assert "--factory-startup" in sys.argv and bpy.app.background, "Use a disposable headless factory-startup instance"
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-settings-owners-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import native_programs as native, scene_queries as queries  # noqa: E402
from angelo_agent import scene_settings as settings_module  # noqa: E402
from angelo_agent.tool_specs import validate_call  # noqa: E402
from program_qa_helpers import no_stages, commit_operator, commit_qa_job  # noqa: E402

report = {"checks": {}, "paid_requests": 0, "binary_path": bpy.app.binary_path, "version": bpy.app.version_string}
window = bpy.context.window_manager.windows[0]


def check(name, condition, detail=None):
    report["checks"][name] = bool(condition)
    if detail is not None:
        report.setdefault("details", {})[name] = detail
    assert condition, (name, detail)


def settle(job):
    for _ in range(200):
        result = job.poll()
        if result.get("final") or result.get("ready_to_commit"):
            return result
    raise AssertionError("cooperative native program did not settle")


def binding(obj):
    return {"handle": queries.object_handle(obj), "revision": queries.object_revision(window, obj)}


def scene_binding():
    settings = settings_module.execute(window, {})
    return {"handle": settings["handle"], "revision": settings["revision"]}


def property_set(target, **values):
    return {"kind": "property_set", "target": target, "parameters": {"values": values}}


def apply(obj, between=None, **values):
    """Stage a plain setting on ``obj``, run ``between`` (playback), then Accept. Returns the job."""
    queries.invalidate()
    arguments = validate_call("angelo_scene_program", {
        "mode": "APPLY", "read_set": [], "write_set": [binding(obj)],
        "operations": [property_set(queries.object_handle(obj), **values)]})
    job = native.begin(window, "angelo_scene_program", arguments)
    staged = settle(job)
    if between is not None:
        between()
    committed = staged.get("ready_to_commit") and "FINISHED" in commit_qa_job(job)
    return job, committed


def play(frames):
    def run():
        for frame in frames:
            window.scene.frame_set(frame)
    return run


def mesh_object(name, location):
    bpy.ops.mesh.primitive_plane_add(size=1.0, location=location)
    obj = bpy.context.active_object
    obj.name = name
    return obj


def cached_frames(cache):
    """The frames a simulation cache holds, read as the Cache panel reads them (its info refresh)."""
    match = re.search(r"(\d+) frames", cache.info)
    return int(match.group(1)) if match else 0


def cache_only_change(cache):
    """Between preview and Accept: the simulation steps on and back to the bound frame and the Cache panel refreshes
    its info, so no setting, frame or document edit differs, only the cache's own bookkeeping (its frames, last exact
    frame and info)."""
    def run():
        bound, before = window.scene.frame_current, cache.info
        play((bound + 1, bound + 2, bound))()
        report.setdefault("details", {}).setdefault("cache_change", []).append([before, cache.info])
        assert window.scene.frame_current == bound, window.scene.frame_current
    return run


def cloth_with_cached_frames():
    cloth = mesh_object("ClothPlane", (4, 0, 2))
    bpy.ops.object.modifier_add(type='CLOTH')
    play(range(1, 6))()
    cache = cloth.modifiers["Cloth"].point_cache
    check("cloth_fixture_has_cached_frames", cached_frames(cache) >= 5, cache.info)
    bpy.ops.ed.undo_push(message="settings owners QA cloth baseline")
    job, committed = apply(cloth, hide_render=True, display_type="WIRE")
    check("cloth_plain_setting_commits", committed and cloth.hide_render and cloth.display_type == "WIRE",
          job.result.get("error"))
    job, committed = apply(cloth, between=cache_only_change(cache), pass_index=2)
    check("cloth_setting_commits_after_a_cache_only_change_at_the_bound_frame",
          committed and cloth.pass_index == 2 and window.scene.frame_current == 5, job.result.get("error"))
    # Playback past the bound frame and back to it (a binding at another frame is refused by the frame check first,
    # whatever the caches hold: program_context.ProgramFrameChanged).
    job, committed = apply(cloth, between=play((6, 7, 8, 5)), pass_index=3)
    check("cloth_setting_commits_after_playback",
          committed and cloth.pass_index == 3 and window.scene.frame_current == 5, job.result.get("error"))
    bpy.ops.ed.undo()
    queries.invalidate()
    check("cloth_undo_restores", objects()["ClothPlane"].pass_index == 2 and no_stages())


def soft_body_with_cached_frames():
    window.scene.frame_set(1)
    soft = mesh_object("SoftPlane", (8, 0, 2))
    bpy.ops.object.modifier_add(type='SOFT_BODY')
    play(range(1, 6))()
    cache = soft.modifiers["Softbody"].point_cache
    check("soft_body_fixture_has_cached_frames", cached_frames(cache) >= 5, cache.info)
    job, committed = apply(soft, between=cache_only_change(cache), hide_render=True)
    check("soft_body_setting_commits_after_a_cache_only_change_at_the_bound_frame",
          committed and soft.hide_render and window.scene.frame_current == 5, job.result.get("error"))


def hair_particle_object():
    hair = mesh_object("HairPlane", (-4, 0, 0))
    bpy.ops.object.particle_system_add()
    hair.particle_systems[0].settings.type = 'HAIR'
    hair.particle_systems[0].settings.count = 50
    play((1, 2, 3))()
    job, committed = apply(hair, pass_index=5, hide_render=True)
    check("hair_plain_setting_commits", committed and hair.pass_index == 5 and hair.hide_render,
          job.result.get("error"))


def driven_object():
    driven = mesh_object("DrivenPlane", (0, 4, 0))
    # A native driver (a scripted one makes its object unbindable: driver_rules), reading the object's own X so it
    # reaches only the stage's own IDs; its evaluation writes the driver's read-outs back into the original.
    curve = driven.driver_add("location", 2)
    curve.driver.type = 'AVERAGE'
    variable = curve.driver.variables.new()
    variable.type = 'TRANSFORMS'
    variable.targets[0].id = driven
    variable.targets[0].transform_type = 'LOC_X'
    driven.animation_data_create()
    driven.keyframe_insert("location", index=0, frame=1)
    driven.location.x = 2.0
    driven.keyframe_insert("location", index=0, frame=10)
    play((2, 4))()
    job, committed = apply(driven, display_type="BOUNDS")
    check("driven_plain_setting_commits", committed and driven.display_type == "BOUNDS", job.result.get("error"))


def pose_mode_edits_are_admitted():
    bpy.ops.object.armature_add(location=(0, -4, 0))
    rig = bpy.context.active_object
    rig.name = "PoseRig"
    bpy.ops.object.mode_set(mode='POSE')
    check("rig_in_pose_mode", rig.mode == 'POSE')
    fps = window.scene.render.fps
    queries.invalidate()
    arguments = validate_call("angelo_scene_program", {
        "mode": "APPLY", "read_set": [], "write_set": [scene_binding()],
        "operations": [property_set(scene_binding()["handle"], **{"render.fps": fps + 6})]})
    job = native.begin(window, "angelo_scene_program", arguments)
    staged = settle(job)
    committed = staged.get("ready_to_commit") and "FINISHED" in commit_qa_job(job)
    check("pose_mode_scene_setting_commits", committed and window.scene.render.fps == fps + 6,
          job.result.get("error"))
    check("pose_mode_kept", bpy.data.objects["PoseRig"].mode == 'POSE')
    job, committed = apply(rig, show_in_front=True)
    check("pose_mode_rig_setting_commits", committed and rig.show_in_front, job.result.get("error"))
    bpy.ops.object.mode_set(mode='OBJECT')


def objects():
    return window.scene.objects


def studio(name, **extra):
    """A camera-only Studio setup without an alias; ``studio_program`` fills in its scene and subject."""
    return dict(preset="CAMERA_ONLY", camera_name=name, **extra)


def studio_program(subject, *setups, mode="APPLY"):
    queries.invalidate()
    scene = scene_binding()
    operations = [{"kind": "scene_studio_setup", "target": scene["handle"],
                   "parameters": dict(subjects=[queries.object_handle(subject)], **setup)} for setup in setups]
    return validate_call("angelo_scene_program", {"mode": mode, "read_set": [binding(subject)],
                                                  "write_set": [scene], "operations": operations})


def accept_retained_preview(arguments):
    """Stage as a retained preview (written to its private bundle and loaded again), then Accept and commit it."""
    job = native.begin(window, "angelo_scene_program", arguments)
    preview = settle(job)
    record = native.PREVIEWS.get(preview["preview_id"], job.owner)
    on_file = bool(getattr(record["stage"], "bundle", "")) and record["stage"].native_owner is None
    native.precondition(window, "angelo_accept_preview", {"preview_id": preview["preview_id"]})
    job = native.begin(window, "angelo_accept_preview", {"preview_id": preview["preview_id"]})
    staged = settle(job)
    return job, on_file, bool(staged.get("ready_to_commit")) and "FINISHED" in commit_qa_job(job)


def studio_cameras_without_aliases():
    """MUST: an unaliased created camera keeps one stage-local identity in the log, the replay and the seal."""
    window.scene.frame_set(1)
    subject = mesh_object("StudioSubject", (0, 0, 1))
    before = window.scene.camera.name if window.scene.camera else None
    bpy.ops.ed.undo_push(message="settings owners QA studio baseline")
    job, on_file, committed = accept_retained_preview(
        studio_program(subject, studio("IdentityCamA"), mode="PREVIEW"))
    check("studio_preview_is_file_backed", on_file)
    check("studio_unaliased_camera_commits_through_a_retained_preview",
          committed and window.scene.camera is not None and window.scene.camera.name == "IdentityCamA",
          job.result.get("error"))
    bpy.ops.ed.undo()
    queries.invalidate()
    check("studio_undo_restores_the_camera", (window.scene.camera.name if window.scene.camera else None) == before and "IdentityCamA" not in bpy.data.objects)
    subject = objects()["StudioSubject"]
    job, _on_file, committed = accept_retained_preview(studio_program(
        subject, studio("IdentityCamB"), studio("IdentityCamC", prefix="Later"), mode="PREVIEW"))
    check("studio_later_camera_replaces_the_first_through_a_retained_preview",
          committed and window.scene.camera.name == "IdentityCamC" and "IdentityCamB" in bpy.data.objects,
          job.result.get("error"))


def camera_only_beside_sequencer_data():
    """MUST: the camera link's setter reaches no sequencer data, so strips do not refuse it; a frame range still is."""
    subject = objects()["StudioSubject"]
    editor = window.scene.sequence_editor_create()
    strip = editor.strips.new_effect(name="QAColor", type='COLOR', channel=1, frame_start=1, length=10)
    job = native.begin(window, "angelo_scene_program", studio_program(subject, studio("BesideStrips")))
    staged = settle(job)
    committed = staged.get("ready_to_commit") and "FINISHED" in commit_qa_job(job)
    check("camera_only_commits_beside_a_strip", committed and window.scene.camera.name == "BesideStrips",
          (job.result or staged).get("error"))
    job = native.begin(window, "angelo_scene_program", studio_program(
        subject, studio("TurntableCam", prefix="Spin", turntable_frames=24)))
    refused = settle(job)
    check("frame_range_write_beside_a_strip_is_still_refused",
          not refused.get("ready_to_commit") and "sequencer or compositor" in str(refused.get("error")),
          refused.get("error"))
    editor.strips.remove(strip)


def settings_program(obj, mode, **values):
    queries.invalidate()
    return validate_call("angelo_scene_program", {"mode": mode, "read_set": [], "write_set": [binding(obj)],
                                                  "operations": [property_set(queries.object_handle(obj), **values)]})


def resolved(path):
    return Path(bpy.path.abspath(path)).resolve()


def saved_project_retained_preview():
    """MUST-3 (r14 review): in a saved project a retained preview seals a relative path as the file it names (its
    bundle stores paths absolute) while preserving the artist's ``//`` spelling on the live owner."""
    first = OUT / "paths-preview"
    (first / "caches").mkdir(parents=True, exist_ok=True)
    holder = mesh_object("PreviewPathHolder", (0, 6, 1))
    holder.modifiers.new("Cloth", 'CLOTH')
    bpy.ops.wm.save_as_mainfile(filepath=str(first / "preview.blend"))
    disk_cache = holder.modifiers["Cloth"].point_cache   # A disk cache stores its folder as written ("//").
    disk_cache.use_disk_cache, disk_cache.use_external, disk_cache.filepath = True, True, "//caches"
    play((window.scene.frame_current,))()   # The cache's first evaluation numbers it, as in any saved project.
    job, on_file, committed = accept_retained_preview(settings_program(holder, "PREVIEW", hide_render=True))
    check("relative_path_preview_is_file_backed", on_file)
    check("relative_path_owner_commits_through_a_retained_preview", committed and holder.hide_render,
          job.result.get("error"))
    check("relative_path_is_kept_as_written", holder.modifiers["Cloth"].point_cache.filepath == "//caches")


def save_as_remap_relative_undo():
    """MUST-1 (r14 + r15 reviews): Save As with Remap Relative pushes no Undo step; Undo of a following settings commit
    must stop on the commit's Before (keeping rebased paths) and preserve editor state such as the 3D cursor across
    Undo and Redo."""
    first, second = OUT / "paths-first", OUT / "paths-second" / "deeper"
    for folder in (first / "textures", first / "caches", second):
        folder.mkdir(parents=True, exist_ok=True)
    image = bpy.data.images.new("PathsTexture", 4, 4)
    image.filepath_raw, image.file_format = str(first / "textures" / "paths.png"), "PNG"
    image.save()
    image.source = "FILE"
    textured = mesh_object("PathsTextured", (2, 6, 1))   # Not bound: only its texture path matters.
    material = bpy.data.materials.new("PathsMaterial")
    material.use_nodes = True
    material.node_tree.nodes.new("ShaderNodeTexImage").image = image
    textured.data.materials.append(material)
    holder = mesh_object("PathsHolder", (0, 8, 1))
    holder.modifiers.new("Cloth", 'CLOTH')
    bpy.ops.wm.save_as_mainfile(filepath=str(first / "paths.blend"))
    image.filepath = "//textures/paths.png"
    disk_cache = holder.modifiers["Cloth"].point_cache
    disk_cache.use_disk_cache, disk_cache.use_external, disk_cache.filepath = True, True, "//caches"
    texture, cache_file = resolved(image.filepath), resolved(disk_cache.filepath)
    original_fps = window.scene.render.fps
    changed_fps = 30 if original_fps != 30 else 25
    bpy.ops.ed.undo_push(message="settings owners QA paths baseline")
    cursor_target = (3.0, -4.5, 2.25)
    window.scene.cursor.location = cursor_target
    bpy.ops.wm.save_as_mainfile(filepath=str(second / "paths.blend"), relative_remap=True)
    check("save_as_rebases_the_relative_paths", image.filepath != "//textures/paths.png"
          and resolved(image.filepath) == texture, image.filepath)
    queries.invalidate()
    scene_entry = scene_binding()
    arguments = validate_call("angelo_scene_program", {
        "mode": "APPLY", "read_set": [], "write_set": [scene_entry, binding(holder)],
        "operations": [
            property_set(scene_entry["handle"], **{"render.fps": changed_fps}),
            property_set(queries.object_handle(holder), pass_index=9),
        ]})
    job = native.begin(window, "angelo_scene_program", arguments)
    staged = settle(job)
    committed = staged.get("ready_to_commit") and "FINISHED" in commit_qa_job(job)
    check("settings_commit_after_save_as_commits",
          committed and holder.pass_index == 9 and window.scene.render.fps == changed_fps,
          job.result.get("error"))

    def cursor_matches():
        return tuple(round(v, 4) for v in window.scene.cursor.location) == cursor_target

    bpy.ops.ed.undo()
    queries.invalidate()
    image, holder = bpy.data.images["PathsTexture"], objects()["PathsHolder"]
    check("undo_after_save_as_keeps_each_path_on_its_file", resolved(image.filepath) == texture
          and resolved(holder.modifiers["Cloth"].point_cache.filepath) == cache_file,
          [image.filepath, holder.modifiers["Cloth"].point_cache.filepath])
    check("undo_after_save_as_returns_to_the_commits_before",
          holder.pass_index == 0 and window.scene.render.fps == original_fps and no_stages())
    check("undo_after_save_as_preserves_3d_cursor", cursor_matches(),
          list(window.scene.cursor.location))

    bpy.ops.ed.redo()
    queries.invalidate()
    image, holder = bpy.data.images["PathsTexture"], objects()["PathsHolder"]
    check("redo_after_save_as_reapplies_settings_and_keeps_paths",
          holder.pass_index == 9 and window.scene.render.fps == changed_fps
          and resolved(image.filepath) == texture
          and resolved(holder.modifiers["Cloth"].point_cache.filepath) == cache_file)
    check("redo_after_save_as_preserves_3d_cursor", cursor_matches(),
          list(window.scene.cursor.location))

    bpy.ops.ed.undo()
    queries.invalidate()
    holder = objects()["PathsHolder"]
    check("second_undo_after_redo_restores_before_and_cursor",
          holder.pass_index == 0 and window.scene.render.fps == original_fps and cursor_matches(),
          list(window.scene.cursor.location))


def asset_import_cursor_undo():
    """r15 review MUST-4: hidden Before landing on a checked asset-import step preserves the 3D cursor."""
    import _bpy
    undo_api = _bpy._angelo_undo
    window = bpy.context.window_manager.windows[0]
    bpy.ops.ed.undo_push(message="settings owners QA asset import baseline")
    scope = undo_api.asset_begin(source_paths=())
    check("asset_import_scope_begun", scope is not None)
    try:
        mesh = bpy.data.meshes.new("ImportedAssetMesh")
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        mesh.update()
        imported = bpy.data.objects.new("ImportedAssetObj", mesh)
        window.scene.collection.objects.link(imported)
        finish_receipt = undo_api.asset_finish(scope, True)
    finally:
        undo_api.asset_close(scope)
    check("asset_import_scope_committed",
          bool(finish_receipt and finish_receipt.get("state") == "COMMITTED" and finish_receipt.get("published")),
          finish_receipt)

    cursor_target = (-2.5, 6.25, 1.5)
    window.scene.cursor.location = cursor_target
    original_fps = window.scene.render.fps
    changed_fps = 30 if original_fps != 30 else 25
    queries.invalidate()
    scene_entry = scene_binding()
    arguments = validate_call("angelo_scene_program", {
        "mode": "APPLY", "read_set": [], "write_set": [scene_entry],
        "operations": [property_set(scene_entry["handle"], **{"render.fps": changed_fps})]})
    job = native.begin(window, "angelo_scene_program", arguments)
    staged = settle(job)
    committed = staged.get("ready_to_commit") and "FINISHED" in commit_qa_job(job)
    check("settings_commit_after_asset_import_commits",
          committed and window.scene.render.fps == changed_fps, job.result.get("error"))

    def cursor_matches():
        return tuple(round(v, 4) for v in window.scene.cursor.location) == cursor_target

    # First Undo crosses hidden Before onto the asset-import After (which decodes with use_old_bmain_data=false).
    bpy.ops.ed.undo()
    queries.invalidate()
    check("undo_after_asset_import_reverses_settings_and_keeps_asset",
          window.scene.render.fps == original_fps and "ImportedAssetObj" in window.scene.objects and no_stages())
    check("undo_after_asset_import_preserves_3d_cursor", cursor_matches(), list(window.scene.cursor.location))

    # Second Undo directly reverses the asset import (no empty stop) and keeps the 3D cursor.
    bpy.ops.ed.undo()
    queries.invalidate()
    check("second_undo_reverses_asset_import_and_keeps_cursor",
          "ImportedAssetObj" not in window.scene.objects and cursor_matches(),
          [list(window.scene.cursor.location), "ImportedAssetObj" in window.scene.objects])

    bpy.ops.ed.redo()
    bpy.ops.ed.redo()
    queries.invalidate()
    check("redo_after_asset_import_restores_asset_settings_and_cursor",
          "ImportedAssetObj" in window.scene.objects and window.scene.render.fps == changed_fps and cursor_matches(),
          list(window.scene.cursor.location))


def read_only_attribute_parity():
    """r16 SHOULD-1: verify all 13 attribute_types, populated UV pin, polygon sizes, and Skin state parity."""
    from array import array
    from angelo_agent import attribute_types, native_fingerprint as nf, operator_state
    mesh = bpy.data.meshes.new("ReadOnlyParityMesh")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
    uv_layer = mesh.uv_layers.new(name="ParityUV")
    mesh.update()
    codes = attribute_types.codes({"float": "f", "int": "i", "int8": "b", "bool": "b"})
    for dtype, (prop, code, width) in codes.items():
        attr = mesh.attributes.new(name="p_" + dtype, type=dtype, domain="POINT")
        n = len(attr.data) * width
        nat_default = array(code, [0]) * n
        ok_default = nf.mesh_attribute_read(mesh, attr.name, "POINT", dtype, nat_default)
        rna_default = array(code, [0]) * n
        attr.data.foreach_get(prop, rna_default)
        check(f"parity_default_{dtype}", ok_default and list(nat_default) == list(rna_default), dtype)
        if code == "f":
            vals = array(code, [(i + 1) * 0.125 for i in range(n)])
        elif code == "b" and dtype == "BOOLEAN":
            vals = array(code, [i % 2 for i in range(n)])
        else:
            vals = array(code, [(i * 7 + 3) % 100 for i in range(n)])
        attr.data.foreach_set(prop, vals)
        rna_written = array(code, [0]) * n
        attr.data.foreach_get(prop, rna_written)
        nat_written = array(code, [0]) * n
        ok_written = nf.mesh_attribute_read(mesh, attr.name, "POINT", dtype, nat_written)
        check(f"parity_written_{dtype}", ok_written and list(nat_written) == list(rna_written), dtype)

    # Populated UV pin layer parity (mesh_uv_pin_read).
    pin_attr = uv_layer.pin_ensure()
    pin_attr.data[0].value = True
    pin_attr.data[2].value = True
    pin_nat = array("b", [0]) * len(mesh.loops)
    pin_rna = array("b", [0]) * len(mesh.loops)
    ok_pin = nf.mesh_uv_pin_read(mesh, uv_layer.name, pin_nat)
    uv_layer.pin.foreach_get("value", pin_rna)
    check("parity_populated_uv_pin", ok_pin and list(pin_nat) == list(pin_rna) and sum(pin_nat) == 2, list(pin_nat))

    # Polygon sizes parity (mesh_polygon_sizes_read).
    poly_nat = array("i", [0]) * len(mesh.polygons)
    poly_rna = array("i", [0]) * len(mesh.polygons)
    ok_poly = nf.mesh_polygon_sizes_read(mesh, poly_nat)
    mesh.polygons.foreach_get("loop_total", poly_rna)
    check("parity_polygon_sizes", ok_poly and list(poly_nat) == list(poly_rna) == [4], list(poly_nat))

    # Skin modifier SingleData preservation + parity (r16 MUST-1).
    skin_mesh = bpy.data.meshes.new("SkinParityMesh")
    skin_mesh.from_pydata([(0, 0, 0), (1, 0, 0)], [(0, 1)], [])
    skin_mesh.update()
    skin_obj = bpy.data.objects.new("SkinParityObj", skin_mesh)
    window.scene.collection.objects.link(skin_obj)
    skin_obj.modifiers.new("Skin", 'SKIN')
    skin_before = skin_mesh.attributes["skin_modifier_radius"].storage_type
    state_ro = operator_state.skin_state(skin_mesh)
    skin_after = skin_mesh.attributes["skin_modifier_radius"].storage_type
    check("skin_state_preserves_single_storage", skin_before == "SINGLE" and skin_after == "SINGLE",
          [skin_before, skin_after])
    # Compare read-only skin_state against RNA fallback (mutates skin_mesh after the preservation check).
    rna_radii = array("f", [0.0]) * (len(skin_mesh.vertices) * 2)
    rna_root = array("b", [0]) * len(skin_mesh.vertices)
    rna_loose = array("b", [0]) * len(skin_mesh.vertices)
    skin_mesh.skin_vertices[0].data.foreach_get("radius", rna_radii)
    skin_mesh.skin_vertices[0].data.foreach_get("use_root", rna_root)
    skin_mesh.skin_vertices[0].data.foreach_get("use_loose", rna_loose)
    check("skin_state_matches_rna",
          state_ro == [rna_radii.tobytes().hex(), rna_root.tobytes().hex(), rna_loose.tobytes().hex()])


CASES = {
    "cloth": cloth_with_cached_frames,
    "soft_body": soft_body_with_cached_frames,
    "hair": hair_particle_object,
    "driven": driven_object,
    "pose": pose_mode_edits_are_admitted,
    "studio_cameras": studio_cameras_without_aliases,
    "camera_sequencer": camera_only_beside_sequencer_data,
    "retained_preview": saved_project_retained_preview,
    "read_only_parity": read_only_attribute_parity,
    "asset_import_cursor": asset_import_cursor_undo,
    "save_as_undo": save_as_remap_relative_undo,
}


def run_checks():
    bpy.context.preferences.edit.use_global_undo = True
    native.register()
    bpy.utils.register_class(commit_operator(report))
    queries.invalidate()
    raw = os.environ.get("ANGELO_SETTINGS_OWNERS_CASE")
    if raw is not None and raw != "":
        names = [name.strip() for name in raw.split(",") if name.strip()]
        if not names:
            raise ValueError(f"ANGELO_SETTINGS_OWNERS_CASE contains no case names: {raw!r}")
        for name in names:
            if name not in CASES:
                raise ValueError(f"Unknown ANGELO_SETTINGS_OWNERS_CASE: {name}")
    else:
        names = list(CASES)
    executed = []
    for name in names:
        CASES[name]()
        executed.append(name)
    report["executed_cases"] = executed
    check("no_stage_residue", no_stages() and not native.runtime_is_staging())
    report["success"] = True


try:
    run_checks()
except Exception:
    report.update(success=False, error=traceback.format_exc())
finally:
    native.cleanup_all()
(OUT / "settings-owners.json").write_text(json.dumps(report, indent=2, default=str))
print("ANGELO_SETTINGS_OWNERS", json.dumps({key: report.get(key) for key in ("success", "paid_requests")}), flush=True)
assert report.get("success"), report.get("error")
