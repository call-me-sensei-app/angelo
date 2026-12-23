# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""property_set through real staged programs: RNA checks, read-back, commit, Undo and revisions.

Covers object settings, camera and text data, and the bound scene's settings
(render, colour management, frame range, active camera) with the scene handle
and settings revision of ``angelo_scene_settings``. Every program is normalized
by ``tool_specs.validate_call`` as a model's plan is; its public
``expected_checks`` stay authored-only and the job's private obligations carry
the derived ``property`` checks (``program_checks``). Run only in a disposable
instance with the exact Angelo binary: ``--background --factory-startup
--disable-autoexec --python-exit-code 1``.
No provider, account, network request or paid call is involved.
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
from unittest.mock import patch

import bpy

assert "--factory-startup" in sys.argv and bpy.app.background, "Use a disposable headless factory-startup instance"
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-property-set-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from angelo_agent import native_programs as native, scene_queries as queries, scene_validation  # noqa: E402
from angelo_agent import scene_settings as settings_module  # noqa: E402
from angelo_agent.scene_settings import settings_revision  # noqa: E402
from angelo_agent.tool_specs import validate_call  # noqa: E402
from program_qa_helpers import no_stages, commit_operator, commit_qa_job, checked_settings_commit  # noqa: E402

report = {"checks": {}, "paid_requests": 0, "binary_path": bpy.app.binary_path, "version": bpy.app.version_string}
window = bpy.context.window_manager.windows[0]


def check(name, condition):
    report["checks"][name] = bool(condition)
    assert condition, name


def settle(job):
    for _ in range(200):
        result = job.poll()
        if result.get("final") or result.get("ready_to_commit"):
            return result
    raise AssertionError("cooperative native program did not settle")


def commit(job):
    result = commit_qa_job(job)
    return "FINISHED" in result and job.result.get("status") == "committed"


def objects():
    return window.scene.objects


def handle(obj):
    return queries.object_handle(obj)


def binding(obj):
    return {"handle": handle(obj), "revision": queries.object_revision(window, obj)}


def scene_binding():
    settings = settings_module.execute(window, {})
    return {"handle": settings["handle"], "revision": settings["revision"]}, settings


def program(operations, writes=(), reads=(), mode="APPLY"):
    """A model-style program, normalized by validate_call; the job derives its host checks."""
    return validate_call("angelo_scene_program", {"mode": mode, "read_set": list(reads), "write_set": list(writes),
                                                  "operations": operations})


def property_set(target, **values):
    return {"kind": "property_set", "target": target, "parameters": {"values": values}}


def values_of(target, paths):
    result = {}
    for path in paths:
        holder = target
        *parents, name = path.split(".")
        for parent in parents:
            holder = getattr(holder, parent)
        value = getattr(holder, name)
        result[path] = list(value) if hasattr(value, "__len__") and not isinstance(value, str) else value
    return result


def derived_property_checks(job):
    """The job's host-derived property obligations (never in the public arguments)."""
    return [item for item, derived in zip(job.obligations.checks(), job.obligations.derived_flags)
            if derived and item["kind"] == "property"]


def derived_property_checks_passed(job, arguments):
    rows = [row for row in job.result.get("checks", []) if row.get("kind") == "property"]
    required = [item for item in job.obligations.checks() if item["kind"] == "property"]
    return (arguments["expected_checks"] == [] and bool(derived_property_checks(job)) and len(rows) == len(required)
            and all(row.get("passed") for row in rows))


def object_settings():
    cube = objects()["Cube"]
    paths = ("hide_render", "color", "pass_index", "display_type", "visible_shadow")
    before = values_of(cube, paths)
    bpy.ops.ed.undo_push(message="property_set QA object baseline")
    arguments = program([property_set(handle(cube), hide_render=True, color=[1, .25, 0, 1], pass_index=7,
                                      display_type="WIRE", visible_shadow=False)], writes=[binding(cube)])
    job = native.begin(window, "angelo_scene_program", arguments)
    check("object_program_derives_property_check", arguments["expected_checks"] == []
          and any(item["target"] == handle(cube) and item["values"].get("pass_index") == 7
                  for item in derived_property_checks(job)))
    staged = settle(job)
    check("object_ready_without_live_edit", staged.get("ready_to_commit") and values_of(cube, paths) == before)
    details = job.delta["details"][0]["changes"]["properties"]
    check("object_delta_reports_before_and_after", details["pass_index"] == {"before": before["pass_index"], "after": 7})
    changes = {row["path"]: row for row in job.operation_results[0]["changes"]}
    check("object_receipt_old_and_new_values", changes["hide_render"]["before"] is False and changes["hide_render"]["after"] is True)
    check("object_commits", commit(job) and cube.hide_render and cube.pass_index == 7 and cube.display_type == "WIRE"
          and not cube.visible_shadow and abs(cube.color[1] - .25) < 1e-6)
    check("object_derived_check_passed", derived_property_checks_passed(job, arguments))
    check("object_data_identity_kept", "properties" in job.result["changes"]["modified"][0]["fields"]
          and job.result["changes"]["modified"][0]["properties"] == ["hide_render", "display_type", "color", "pass_index",
                                                                     "visible_shadow"])
    bpy.ops.ed.undo()
    queries.invalidate()
    cube = objects()["Cube"]
    check("object_one_undo_restores", values_of(cube, paths) == before and no_stages())
    bpy.ops.ed.redo()
    queries.invalidate()
    cube = objects()["Cube"]
    check("object_redo_reapplies", cube.hide_render and cube.pass_index == 7)
    bpy.ops.ed.undo()
    queries.invalidate()


def data_settings():
    bpy.ops.object.text_add(location=(4, 0, 0))
    text = bpy.context.object
    text.name = "QA Text"
    bpy.ops.ed.undo_push(message="property_set QA text baseline")
    queries.invalidate()
    arguments = program([property_set(handle(text), **{"data.body": "Angelo", "data.size": 2.5, "data.extrude": .1,
                                                       "data.align_x": "CENTER", "data.offset": .025})], writes=[binding(text)])
    job = native.begin(window, "angelo_scene_program", arguments)
    settle(job)
    check("text_data_commits", commit(job) and text.data.body == "Angelo" and abs(text.data.size - 2.5) < 1e-6
          and text.data.align_x == "CENTER" and abs(text.data.extrude - .1) < 1e-6
          and abs(text.data.offset - .025) < 1e-6)
    check("text_derived_check_passed", derived_property_checks_passed(job, arguments))
    camera = objects()["Camera"]
    lens = camera.data.lens
    arguments = program([property_set(handle(camera), **{"data.dof.use_dof": True, "data.dof.focus_distance": 4.5,
                                                         "data.dof.aperture_fstop": 1.8}),
                         {"kind": "camera_configure", "target": handle(camera), "parameters": {"settings": {"lens": 35}}}],
                        writes=[binding(camera)])
    job = native.begin(window, "angelo_scene_program", arguments)
    settle(job)
    check("camera_dof_and_lens_commit_together", commit(job) and camera.data.dof.use_dof
          and abs(camera.data.dof.focus_distance - 4.5) < 1e-5 and abs(camera.data.lens - 35) < 1e-5)
    bpy.ops.ed.undo()
    queries.invalidate()
    camera = objects()["Camera"]
    check("camera_one_undo_restores", not camera.data.dof.use_dof and camera.data.lens == lens)


def scene_settings():
    bpy.ops.object.camera_add(location=(0, -8, 2))
    second = bpy.context.object
    second.name = "QA Second Camera"
    bpy.ops.ed.undo_push(message="property_set QA scene baseline")
    queries.invalidate()
    scene = window.scene
    paths = ("render.engine", "render.resolution_x", "render.resolution_y", "render.resolution_percentage",
             "render.film_transparent", "view_settings.view_transform", "view_settings.exposure", "frame_start",
             "frame_end", "render.fps", "eevee.taa_render_samples")
    before = values_of(scene, paths)
    original_camera = scene.camera
    camera_name = original_camera.name
    scene_entry, settings = scene_binding()
    check("settings_read_reports_scene_values", settings["values"]["render.resolution_x"] == before["render.resolution_x"]
          and settings["values"]["camera"] == handle(original_camera) and len(settings["revision"]) == 64)
    values = {"render.engine": "BLENDER_WORKBENCH", "render.resolution_x": 1280, "render.resolution_y": 720,
              "render.resolution_percentage": 50, "render.film_transparent": True,
              "view_settings.view_transform": "Standard", "view_settings.exposure": .5, "frame_start": 10,
              "frame_end": 120, "render.fps": 30, "eevee.taa_render_samples": 32, "camera": handle(second)}
    arguments = program([property_set(scene_entry["handle"], **values)], writes=[scene_entry], reads=[binding(second)])
    job = native.begin(window, "angelo_scene_program", arguments)
    staged = settle(job)
    check("scene_ready_without_live_edit", staged.get("ready_to_commit") and values_of(scene, paths) == before
          and scene.camera == original_camera)
    details = next(item for item in job.delta["details"] if item["handle"] == scene_entry["handle"])["changes"]["properties"]
    check("scene_delta_before_after", details["render.resolution_x"] == {"before": before["render.resolution_x"], "after": 1280}
          and details["camera"]["before"] == handle(original_camera) and details["camera"]["after"] == handle(second))
    check("scene_commits", commit(job))
    after = values_of(scene, paths)
    check("scene_values_live", after["render.engine"] == "BLENDER_WORKBENCH" and after["render.resolution_x"] == 1280
          and after["render.resolution_percentage"] == 50 and after["render.film_transparent"]
          and after["view_settings.view_transform"] == "Standard" and abs(after["view_settings.exposure"] - .5) < 1e-6
          and (after["frame_start"], after["frame_end"]) == (10, 120) and after["render.fps"] == 30
          and after["eevee.taa_render_samples"] == 32 and scene.camera == second)
    check("scene_derived_check_passed", derived_property_checks_passed(job, arguments))
    row = next(item for item in job.result["live_revisions"]["objects"] if item.get("type") == "SCENE")
    check("scene_live_revision_is_fresh", row["object_revision"] == settings_revision(scene) and row["handle"] == scene_entry["handle"])
    # Chain on the post-commit revision without another read.
    chained = program([property_set(row["handle"], **{"render.resolution_percentage": 75})],
                      writes=[{"handle": row["handle"], "revision": row["object_revision"]}])
    job = native.begin(window, "angelo_scene_program", chained)
    settle(job)
    check("scene_chained_commit", commit(job) and scene.render.resolution_percentage == 75)
    verify = scene_validation.execute(window, "angelo_scene_verify", {
        "read_set": [scene_binding()[0], binding(second)],
        "checks": [{"kind": "property", "target": scene_entry["handle"],
                    "values": {"render.resolution_percentage": 75, "camera": handle(second), "frame_end": 120}}]})
    check("verify_tool_binds_scene_settings", verify["passed"])
    try:
        scene_validation.execute(window, "angelo_scene_verify", {"read_set": [scene_entry],
                                 "checks": [{"kind": "property", "target": scene_entry["handle"], "values": {"frame_end": 120}}]})
    except ValueError as error:
        check("verify_tool_refuses_stale_scene_revision", "changed" in str(error))
    else:
        check("verify_tool_refuses_stale_scene_revision", False)
    bpy.ops.ed.undo()
    bpy.ops.ed.undo()
    queries.invalidate()
    scene = window.scene
    report["scene_after_undo"] = {"values": values_of(scene, paths), "before": before,
                                  "camera": scene.camera.name if scene.camera else None}
    check("scene_two_undos_restore", values_of(scene, paths) == before and scene.camera.name == camera_name and no_stages())


def unit_system_round_trip():
    scene = window.scene
    units = scene.unit_settings
    original = (units.system, units.length_unit, units.mass_unit)
    units.system = "METRIC"
    units.length_unit, units.mass_unit = "CENTIMETERS", "GRAMS"
    bpy.ops.ed.undo_push(message="property_set QA unit effect baseline")
    queries.invalidate()
    entry, _ = scene_binding()
    path = "unit_settings.system"
    arguments = program([property_set(entry["handle"], **{path: system})
                         for system in ("IMPERIAL", "METRIC")], writes=[entry])
    job = native.begin(window, "angelo_scene_program", arguments)
    staged = settle(job)
    check("unit_effects_ready", staged.get("ready_to_commit") and units.length_unit == "CENTIMETERS"
          and units.mass_unit == "GRAMS")
    details = next(row for row in job.delta["details"] if row["handle"] == entry["handle"])
    effects = details["changes"]["properties"]
    length = effects["unit_settings.length_unit"]["after"]
    mass = effects["unit_settings.mass_unit"]["after"]
    check("unit_effects_committed", commit(job)
          and (units.system, units.length_unit, units.mass_unit) == ("METRIC", length, mass))
    bpy.ops.ed.undo()
    units = window.scene.unit_settings
    check("unit_effects_undo", (units.system, units.length_unit, units.mass_unit) == ("METRIC", "CENTIMETERS", "GRAMS"))
    units.system, units.length_unit, units.mass_unit = original
    queries.invalidate()


def staged_scene_values(path, *values):
    entry, _ = scene_binding()
    arguments = program([property_set(entry["handle"], **{path: value}) for value in values], writes=[entry])
    job = native.begin(window, "angelo_scene_program", arguments)
    result = settle(job)
    assert result.get("ready_to_commit"), result
    details = next(row for row in job.delta["details"] if row["handle"] == entry["handle"])
    return job, details["changes"]["properties"]


def display_device_effects():
    from angelo_agent import live_checks
    from angelo_agent.program_jobs import ProgramError

    def colors():
        scene = window.scene
        return scene.display_settings.display_device, scene.view_settings.view_transform, scene.view_settings.look

    original = colors()
    scene = window.scene
    scene.display_settings.display_device = "sRGB"
    scene.view_settings.view_transform = "Filmic"
    baseline = colors()
    bpy.ops.ed.undo_push(message="property_set QA display effect baseline")
    queries.invalidate()
    path = "display_settings.display_device"
    job, effects = staged_scene_values(path, "Display P3", "sRGB")
    view = effects["view_settings.view_transform"]["after"]
    look = effects.get("view_settings.look", {}).get("after", baseline[2])
    check("display_round_trip_keeps_live_during_staging", colors() == baseline and view != baseline[1])
    check("display_round_trip_commits_the_staged_view", commit(job) and colors() == ("sRGB", view, look))
    bpy.ops.ed.undo()
    queries.invalidate()
    check("display_round_trip_undo", colors() == baseline)

    job, effects = staged_scene_values(path, "Display P3")
    changed_view = effects["view_settings.view_transform"]["after"]
    reached = []

    def fail_after_live_update(*_args):
        reached.append(colors())
        raise ProgramError("Injected failure after updating the live display device", code="CHECK_FAILED")

    with patch.object(live_checks, "verify_live", side_effect=fail_after_live_update):
        result = checked_settings_commit(job)
    check("display_late_failure_restores_both_holders", len(reached) == 1 and reached[0][:2] == ("Display P3", changed_view)
          and result.get("rollback_verified") and not result.get("success") and colors() == baseline and no_stages())
    scene = window.scene
    scene.display_settings.display_device, scene.view_settings.view_transform, scene.view_settings.look = original
    queries.invalidate()


def stored_thread_count():
    render = window.scene.render
    original_mode = render.threads_mode
    render.threads_mode = "FIXED"
    original_count = render.threads
    render.threads_mode = "AUTO"
    auto_threads = render.threads
    fixed_threads = 7 if auto_threads != 7 else 6
    render.threads_mode = "FIXED"
    render.threads = fixed_threads
    render.threads_mode = "AUTO"
    bpy.ops.ed.undo_push(message="property_set QA thread count baseline")
    queries.invalidate()
    job, effects = staged_scene_values("render.threads_mode", "FIXED")
    check("automatic_thread_count_is_not_an_effect", "render.threads" not in effects and render.threads_mode == "AUTO")
    check("fixed_mode_keeps_the_saved_thread_count",
          commit(job) and render.threads_mode == "FIXED" and render.threads == fixed_threads)
    bpy.ops.ed.undo()
    queries.invalidate()
    render = window.scene.render
    check("fixed_mode_undo", render.threads_mode == "AUTO")
    entry, _ = scene_binding()
    arguments = program([property_set(entry["handle"], **{"render.threads_mode": "FIXED", "render.threads": 9})],
                        writes=[entry])
    job = native.begin(window, "angelo_scene_program", arguments)
    check("fixed_thread_write_replays_after_its_mode", settle(job).get("ready_to_commit") and commit(job)
          and render.threads_mode == "FIXED" and render.threads == 9 and no_stages())
    render.threads, render.threads_mode = original_count, original_mode
    queries.invalidate()


def stage_keeps_fractional_frame_and_render_views():
    from angelo_agent import live_checks
    from angelo_agent.program_jobs import ProgramError

    scene = window.scene
    render = scene.render
    frame, subframe, show = scene.frame_current, scene.frame_subframe, scene.show_subframe
    view_format, multiview, active = render.views_format, render.use_multiview, render.views.active_index
    baseline = render.resolution_percentage
    changed = 63 if baseline != 63 else 64
    extra = None
    try:
        scene.show_subframe = True
        scene.frame_set(frame, subframe=.375)
        render.use_multiview = True
        render.views_format = "MULTIVIEW"
        extra = render.views.new("Side camera")
        extra.camera_suffix = "_side"
        render.views.active_index = len(render.views) - 1
        entry, _ = scene_binding()
        operations = [property_set(entry["handle"], **{"render.resolution_percentage": changed})]
        job = native.begin(window, "angelo_scene_program", program(operations, writes=[entry], mode="PREVIEW"))
        result = settle(job)
        check("fractional_frame_preview_retained", result.get("status") == "preview")
        with native.preview_context(result["preview_id"], window=window) as stage:
            private = stage.scene
            check("unrelated_setting_keeps_staged_subframe",
                  private.show_subframe and (private.frame_current, private.frame_subframe) == (frame, .375))
            check("stage_copies_saved_render_view_list_and_selection",
                  [(view.name, view.camera_suffix) for view in private.render.views]
                  == [(view.name, view.camera_suffix) for view in render.views]
                  and private.render.views.active_index == render.views.active_index)
        native.begin(window, "angelo_discard_preview", {"preview_id": result["preview_id"]})
        check("fractional_frame_stays_live", scene.frame_subframe == .375 and no_stages())

        def late_refusal(*_args):
            check("object_mode_failure_sees_live_write_and_fractional_frame",
                  render.resolution_percentage == changed and scene.frame_subframe == .375)
            raise ProgramError("Injected failure after evaluating the Object Mode settings commit", code="CHECK_FAILED")

        job = native.begin(window, "angelo_scene_program", program(operations, writes=[entry]))
        check("fractional_frame_apply_ready", settle(job).get("ready_to_commit"))
        with patch.object(live_checks, "verify_live", side_effect=late_refusal):
            result = checked_settings_commit(job)
        scene, render = window.scene, window.scene.render
        check("object_mode_failure_restores_settings_and_keeps_fractional_frame",
              result.get("rollback_verified") and render.resolution_percentage == baseline
              and scene.frame_subframe == .375 and no_stages())
    finally:
        scene, render = window.scene, window.scene.render
        if extra is not None and (kept := render.views.get("Side camera")) is not None:
            render.views.remove(kept)
        render.views_format, render.use_multiview, render.views.active_index = view_format, multiview, active
        scene.show_subframe = show
        scene.frame_set(frame, subframe=subframe)
        queries.invalidate()


def video_codec_round_trip():
    if not bpy.app.build_options.codec_ffmpeg:   # Blender names the option codec_ffmpeg.
        report["ffmpeg_codec_round_trip"] = "FFmpeg unavailable in this build"
        return
    render = window.scene.render
    image, video = render.image_settings, render.ffmpeg
    original = image.media_type, image.file_format, video.codec, image.color_depth
    image.media_type, image.file_format, video.codec, image.color_depth = "VIDEO", "FFMPEG", "H264", "10"
    bpy.ops.ed.undo_push(message="property_set QA video codec baseline")
    queries.invalidate()
    job, effects = staged_scene_values("render.ffmpeg.codec", "MPEG4", "H264")
    check("codec_preview_tracks_the_image_depth", effects["render.image_settings.color_depth"] == {"before": "10", "after": "8"}
          and image.color_depth == "10")
    check("codec_round_trip_commits_the_image_depth", commit(job) and video.codec == "H264" and image.color_depth == "8")
    bpy.ops.ed.undo()
    queries.invalidate()
    render = window.scene.render
    check("codec_round_trip_undo", render.ffmpeg.codec == "H264" and render.image_settings.color_depth == "10")
    image = render.image_settings
    image.media_type, image.file_format, render.ffmpeg.codec, image.color_depth = original
    queries.invalidate()


def reject_late(job, observe):
    from angelo_agent import live_checks
    from angelo_agent.program_jobs import ProgramError

    seen = []

    def fail(*_args):
        seen.append(observe(window.scene))
        raise ProgramError("Injected failure after the live settings evaluation", code="CHECK_FAILED")

    with patch.object(live_checks, "verify_live", side_effect=fail):
        result = checked_settings_commit(job)
    queries.invalidate()
    assert result.get("rollback_verified") and not result.get("success") and no_stages(), result
    assert len(seen) == 1, seen
    return seen[0]


def media_type_round_trip():
    if not bpy.app.build_options.codec_ffmpeg:   # Blender names the option codec_ffmpeg.
        report["ffmpeg_media_type_round_trip"] = "FFmpeg unavailable in this build"
        return
    render = window.scene.render
    render.image_settings.media_type = "IMAGE"
    render.ffmpeg.video_bitrate = 0  # Entering VIDEO repairs an unset video preset.

    def state(scene):
        render = scene.render
        video = render.ffmpeg
        return render.image_settings.media_type, video.codec, video.format, video.video_bitrate

    bpy.ops.ed.undo_push(message="Settings media type baseline")
    queries.invalidate()
    before = state(window.scene)
    path = "render.image_settings.media_type"
    job, _ = staged_scene_values(path, "VIDEO", "IMAGE")
    after = reject_late(job, state)
    check("media_type_round_trip_resets_ffmpeg_in_live_replay", after[0] == "IMAGE" and after[-1] > before[-1])
    check("media_type_undo_restores_the_entire_preset", state(window.scene) == before)
    job, _ = staged_scene_values(path, "VIDEO", "IMAGE")
    check("media_type_round_trip_commits_implicit_video_settings", commit(job) and state(window.scene) == after)
    bpy.ops.ed.undo()
    queries.invalidate()


def multiview_and_authored_subframe():
    scene = window.scene
    render = scene.render
    render.use_multiview, render.views_format = True, "MULTIVIEW"
    extra = render.views.new("Auxiliary view")
    render.views.active_index = render.views.find(extra.name)
    initial_index = render.views.active_index
    scene.show_subframe = True
    scene.frame_set(scene.frame_current, subframe=.625)
    bpy.ops.ed.undo_push(message="Multiview and fractional frame baseline")
    queries.invalidate()
    job, _ = staged_scene_values("render.views_format", "STEREO_3D", "MULTIVIEW")
    check("multiview_round_trip_replays_the_active_index_reset", commit(job)
          and window.scene.render.views.active_index == 1)
    bpy.ops.ed.undo()
    queries.invalidate()
    check("multiview_undo_restores_the_active_index", window.scene.render.views.active_index == initial_index)
    job, _ = staged_scene_values("show_subframe", False)
    check("authored_show_subframes_clears_fraction_during_replay",
          reject_late(job, lambda live: (live.show_subframe, live.frame_subframe)) == (False, 0.0))
    check("authored_subframe_failure_restores_the_fraction",
          window.scene.show_subframe and window.scene.frame_subframe == .625)
    scene = window.scene
    scene.render.views.remove(scene.render.views["Auxiliary view"])
    scene.render.views_format, scene.render.use_multiview = "STEREO_3D", False
    scene.show_subframe = False
    queries.invalidate()


def curve_override_late_failure():
    scene = window.scene
    scene.view_settings.use_curve_mapping = True
    scene.view_settings.curve_mapping.curves[3].points.new(.3, .7)
    image = scene.render.image_settings
    image.color_management = "OVERRIDE"
    image.view_settings.curve_mapping.curves[3].points.new(.6, .2)
    image.color_management = "FOLLOW_SCENE"

    def state(scene):
        image = scene.render.image_settings
        curve = image.view_settings.curve_mapping
        return image.color_management, curve.tone, tuple(tuple(point.location) for point in curve.curves[3].points)

    bpy.ops.ed.undo_push(message="Output curve baseline")
    queries.invalidate()
    before = state(scene)
    entry, _ = scene_binding()
    operations = [property_set(entry["handle"], **{"render.image_settings.color_management": "OVERRIDE"}),
                  property_set(entry["handle"], **{"render.image_settings.view_settings.curve_mapping.tone": "FILMLIKE"})]
    job = native.begin(window, "angelo_scene_program", program(operations, writes=[entry]))
    check("curve_override_is_staged", settle(job).get("ready_to_commit"))
    after = reject_late(job, state)
    check("later_curve_tone_resolves_the_replaced_curve", after[:2] == ("OVERRIDE", "FILMLIKE") and after[2] != before[2])
    check("curve_override_undo_restores_original_allocation_contents", state(window.scene) == before)
    window.scene.view_settings.use_curve_mapping = False
    queries.invalidate()


def file_accept_detects_an_alias_hidden_by_rna():
    import ctypes

    scene = window.scene
    scene.view_settings.view_transform, scene.view_settings.look = "AgX", "AgX - Punchy"
    scene.sequencer_colorspace_settings.name = "Linear Rec.709"
    bpy.ops.ed.undo_push(message="Stored colour baseline")
    queries.invalidate()
    entry, _ = scene_binding()
    arguments = program([property_set(entry["handle"], **{"view_settings.view_transform": "Standard"})],
                        writes=[entry], mode="PREVIEW")
    preview = settle(native.begin(window, "angelo_scene_program", arguments))
    check("colour_preview_is_retained", preview.get("status") == "preview")
    accepted = native.begin(window, "angelo_accept_preview", {"preview_id": preview["preview_id"]})
    check("colour_preview_is_file_backed", accepted.stage.native_owner is None and bool(accepted.stage.bundle))
    validate_stage = accepted.backend.validate_stage

    def replace_with_alias(stage):
        validate_stage(stage)
        settings = stage.scene.sequencer_colorspace_settings
        name = settings.name
        # The first char[64] in ColorManagedColorspaceSettings is the name stored in the file.
        # This simulates a retained bundle with an equivalent OCIO alias and exactly the same getter value.
        alias = b"lin_rec709_scene"
        ctypes.memmove(settings.as_pointer(), alias.ljust(64, b"\0"), 64)
        check("the_colour_alias_has_the_same_rna_value", settings.name == name)

    with patch.object(accepted.backend, "validate_stage", side_effect=replace_with_alias):
        result = settle(accepted)
    check("file_accept_refuses_the_stored_alias_drift", result.get("error_code") == "CHECK_FAILED"
          and "stored settings" in result.get("error", "") and scene.view_settings.look == "AgX - Punchy"
          and no_stages())


def admitted_scene_paths(scene):
    """Every scene path rna_rules.resolve admits on this scene, found by walking the instance (not the plan)."""
    from angelo_agent import rna_rules
    from angelo_agent.scene_settings import UNREVISIONED_ROOTS
    found, pending = set(), [(scene, ())]
    while pending:
        holder, segments = pending.pop()
        for prop in holder.bl_rna.properties:
            if prop.identifier == "rna_type":
                continue
            path = segments + (prop.identifier,)
            if not segments and (prop.identifier not in rna_rules.SCENE_ROOTS or prop.identifier in UNREVISIONED_ROOTS):
                continue  # The World is digested whole (world_state); the current frame binds as the program's frame.
            if prop.type == "POINTER" and getattr(prop.fixed_type, "identifier", None) != "Object":
                child = getattr(holder, prop.identifier, None)
                if child is not None and len(path) < rna_rules.MAX_SEGMENTS and not hasattr(child, "session_uid"):
                    pending.append((child, path))
                continue
            try:
                rna_rules.resolve(scene, ".".join(path))
            except rna_rules.PropertyPathError:
                continue
            found.add(".".join(path))
    return found


def generic_scene_paths_are_bound():
    """The settings revision covers every scene path property_set can write.

    It used to digest only the common paths, so a manual change to, say,
    render.border_min_x after observation was silently overwritten.
    """
    from angelo_agent.rna_rules import ADMITTED_RUNTIME_BY_OWNER, PROVEN_RUNTIME
    bpy.ops.ed.undo_push(message="property_set QA generic baseline")
    queries.invalidate()
    scene = window.scene
    admitted = admitted_scene_paths(scene)
    generic = settings_module.generic_values(scene)
    covered = set(settings_module.SCENE_PATHS) | set(PROVEN_RUNTIME) | set(ADMITTED_RUNTIME_BY_OWNER.get("Scene", ())) | set(generic)
    report["generic_scene_paths"] = {"admitted": len(admitted), "generic": len(generic),
                                     "uncovered": sorted(admitted - covered)[:40],
                                     "not_admitted": sorted(set(generic) - admitted)[:40]}
    check("every_admitted_scene_path_is_in_the_revision", admitted and not admitted - covered)

    def absent_struct(path):  # A settings struct this scene does not have is digested as None, not by its paths.
        holder = scene
        for segment in path.split("."):
            holder = getattr(holder, segment, None)
        return holder is None and generic[path] is None

    check("the_revision_covers_nothing_else_by_path", all(absent_struct(path) for path in set(generic) - admitted))
    # Two candidate values each: the first that differs from the current one is written.
    samples = {"render.border_min_x": (.25, .5), "eevee.gi_diffuse_bounces": (5, 6), "safe_areas.title": ([.2, .2], [.3, .3]),
               "sync_mode": ("AUDIO_SYNC", "NONE"), "use_audio": (False, True), "render.compositor_device": ("CPU", "GPU"),
               "render.line_thickness": (2.0, 3.0), "render.hair_type": ("STRIP", "STRAND")}
    changed = {}
    for path, candidates in samples.items():
        holder = scene
        *parents, name = path.split(".")
        for parent in parents:
            holder = getattr(holder, parent)
        old = getattr(holder, name)
        old = list(old) if hasattr(old, "__len__") and not isinstance(old, str) else old
        value = next(item for item in candidates if not (item == old or isinstance(item, list) and
                                                         all(abs(a - b) < 1e-6 for a, b in zip(item, old))))
        before = settings_revision(scene)
        setattr(holder, name, value)
        changed[path] = settings_revision(scene) != before
        setattr(holder, name, old)
        changed[path] = changed[path] and settings_revision(scene) == before
    report["generic_revision_changes"] = changed
    check("a_generic_setting_changes_the_revision", all(changed.values()))
    # A manual edit after observation: the plan is refused, the edit survives.
    entry, _ = scene_binding()
    scene.render.border_min_x = .3
    job = native.begin(window, "angelo_scene_program", program(
        [property_set(entry["handle"], **{"render.border_min_x": .1})], writes=[entry]))
    result = settle(job)
    check("a_stale_generic_binding_is_refused", result.get("status") == "failed"
          and result.get("error_code") == "STALE_SETTING" and abs(scene.render.border_min_x - .3) < 1e-6 and no_stages())
    entry, _ = scene_binding()
    scene.eevee.gi_diffuse_bounces = 7  # A setting the program does not write still makes it stale.
    job = native.begin(window, "angelo_scene_program", program(
        [property_set(entry["handle"], **{"render.resolution_percentage": 40})], writes=[entry]))
    result = settle(job)
    check("an_untouched_generic_change_is_refused", result.get("status") == "failed"
          and result.get("error_code") == "STALE_SETTING" and scene.render.resolution_percentage != 40)
    import time
    timings = []
    for _ in range(5):
        started = time.perf_counter()
        for _ in range(20):
            settings_module.generic_values(scene)
        timings.append((time.perf_counter() - started) / 20)
    revisions = []
    for _ in range(5):
        started = time.perf_counter()
        for _ in range(20):
            settings_revision(scene)
        revisions.append((time.perf_counter() - started) / 20)
    report["revision_cost_ms"] = {"generic_values_min": min(timings) * 1000, "settings_revision_min": min(revisions) * 1000}
    bpy.ops.ed.undo()
    queries.invalidate()


def preview_accept():
    bpy.ops.ed.undo_push(message="property_set QA preview baseline")
    scene = window.scene
    exposure = scene.view_settings.exposure
    scene_entry, _ = scene_binding()
    arguments = program([property_set(scene_entry["handle"], **{"view_settings.exposure": -1.25, "render.fps": 25})],
                        writes=[scene_entry], mode="PREVIEW")
    result = settle(native.begin(window, "angelo_scene_program", arguments))
    check("scene_preview_keeps_live", result.get("status") == "preview" and scene.view_settings.exposure == exposure and no_stages())
    accepted = native.begin(window, "angelo_accept_preview", {"preview_id": result["preview_id"]})
    check("scene_preview_accept_ready", settle(accepted).get("ready_to_commit"))
    check("scene_preview_accept_commits", commit(accepted) and abs(scene.view_settings.exposure + 1.25) < 1e-6
          and scene.render.fps == 25)
    bpy.ops.ed.undo()
    queries.invalidate()
    check("scene_preview_one_undo", window.scene.view_settings.exposure == exposure)


def runtime_pointer_preimages():
    class PropertySetFixture(bpy.types.PropertyGroup):
        gain: bpy.props.FloatProperty(default=1.0)

    def stored_settings(owner):
        storage = owner.bl_system_properties_get()
        return storage.to_dict() if storage is not None else None

    obj = bpy.data.objects.new("Untouched settings owner", objects()["Cube"].data)
    window.scene.collection.objects.link(obj)
    bpy.utils.register_class(PropertySetFixture)
    bpy.types.Object.property_set_fixture = bpy.props.PointerProperty(type=PropertySetFixture)
    try:
        queries.invalidate()
        target = handle(obj)
        before = stored_settings(obj)
        check("refused_runtime_group_starts_unset", "property_set_fixture" not in (before or {}))
        refused = program([property_set(target, **{"property_set_fixture.gain": 2.0})], writes=[binding(obj)])
        result = settle(native.begin(window, "angelo_scene_program", refused))
        check("refused_runtime_group_does_not_allocate", result.get("status") == "failed"
              and "RUNTIME_PROPERTY" in result.get("error", "") and stored_settings(obj) == before)

        check("admitted_runtime_group_starts_unset", "angelo_physics" not in (before or {}))
        preview = program([property_set(target, **{"angelo_physics.body": "RIGID"})],
                          writes=[binding(obj)], mode="PREVIEW")
        result = settle(native.begin(window, "angelo_scene_program", preview))
        check("admitted_runtime_group_preview_does_not_allocate", result.get("status") == "preview"
              and stored_settings(obj) == before and no_stages())
    finally:
        del bpy.types.Object.property_set_fixture
        bpy.utils.unregister_class(PropertySetFixture)
        bpy.data.objects.remove(obj, do_unlink=True)


def unset_scene_settings_stay_unset():
    cycles = bpy.types.Scene.bl_rna.properties.get("cycles")
    if cycles is None:
        report["cycles_storage"] = "Cycles RNA unavailable in this build"
        return
    original_scene = window.scene
    scene = bpy.data.scenes.new("Unobserved settings")
    window.scene = scene

    def storage():
        group = scene.bl_system_properties_get()
        return group.to_dict() if group is not None else None

    try:
        before = storage()
        check("cycles_starts_unset_before_observation", "cycles" not in (before or {}))
        entry, observation = scene_binding()
        path = "cycles.samples"
        expected = cycles.fixed_type.properties["samples"].default
        check("scene_observation_reads_unset_defaults", observation["values"][path] == expected and storage() == before)
        verification = scene_validation.execute(window, "angelo_scene_verify", {
            "read_set": [entry], "checks": [{"kind": "property", "target": entry["handle"], "values": {path: expected}}],
        })
        check("scene_verification_does_not_allocate_cycles", verification["passed"] and storage() == before)
        job = native.begin(window, "angelo_scene_program", program(
            [property_set(entry["handle"], **{path: expected + 1})], writes=[entry], mode="PREVIEW"))
        check("scene_binding_does_not_allocate_cycles", settle(job).get("status") == "preview" and storage() == before)
        native.begin(window, "angelo_discard_preview", {"preview_id": job.result["preview_id"]})
    finally:
        window.scene = original_scene
        bpy.data.scenes.remove(scene)
        queries.invalidate()


def image_data_settings_are_refused():
    from angelo_agent import rna_rules

    image = bpy.data.images.new("Image for settings refusal", width=1, height=1)
    obj = bpy.data.objects.new("Image Empty for settings refusal", None)
    try:
        obj.empty_display_type = "IMAGE"
        obj.data = image
        for path in ("data.pixels", "data.alpha_mode"):
            try:
                rna_rules.resolve(obj, path, allocate=False)
            except rna_rules.PropertyPathError as error:
                check(path + "_image_storage_is_outside_settings_undo", error.code == "NOT_ALLOWED")
            else:
                check(path + "_image_storage_is_outside_settings_undo", False)
    finally:
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.images.remove(image)


def frame_rebind():
    """A frame step after approval rebinds an unchanged object-and-scene program once; real edits fail closed.

    Regression: the precondition gained the scene-settings binding while
    ``rebind`` and ``program_context`` still expected five fields, so no frame
    move was ever rebound (test_blender_program_stress: "The target changed
    after approval" for every frame_step and playback program).
    """
    from angelo_agent.program_context import precondition_change
    from angelo_agent.program_jobs import ProgramError
    name = "angelo_scene_program"
    scene, cube = window.scene, objects()["Cube"]
    start, percentage, pass_index = scene.frame_current, scene.render.resolution_percentage, cube.pass_index
    bpy.ops.ed.undo_push(message="property_set QA frame rebind baseline")

    def approve():
        scene_entry, _ = scene_binding()
        arguments = program([property_set(handle(cube), pass_index=pass_index + 3),
                             property_set(scene_entry["handle"], **{"render.resolution_percentage": 40})],
                            writes=[binding(cube), scene_entry])
        return arguments, native.precondition(window, name, arguments)

    arguments, approved = approve()
    scene.frame_set(start + 1)
    try:
        native.precondition(window, name, arguments)
    except ProgramError:
        pass  # Object revisions carry the frame; the controller then asks for a rebind.
    rebound = native.rebind(window, name, arguments, approved)
    check("frame_step_rebinds_object_and_scene_program", isinstance(rebound, dict) and "arguments" in rebound)
    rebound_scene = next(entry for entry in rebound["arguments"]["write_set"] if entry["handle"] == scene_binding()[0]["handle"])
    check("rebind_keeps_the_frame_free_scene_revision", rebound_scene["revision"] == scene_binding()[0]["revision"]
          and rebound["precondition"] == native.precondition(window, name, rebound["arguments"]))
    job = native.begin(window, name, rebound["arguments"])
    settle(job)
    check("rebound_program_commits", commit(job) and cube.pass_index == pass_index + 3
          and scene.render.resolution_percentage == 40)
    bpy.ops.ed.undo()
    queries.invalidate()
    scene, cube = window.scene, objects()["Cube"]
    check("rebound_commit_one_undo", cube.pass_index == pass_index and scene.render.resolution_percentage == percentage)
    # A creation program (no object inputs, as the stress suite's cube) is a frame-only change.
    create = program([{"kind": "create_primitive", "target": None, "parameters": {
        "primitive": "CUBE", "name": "QA Frame Cube", "size": 2, "location": [0, 0, 0], "alias": "framecube"}}])
    approved = native.precondition(window, name, create)
    scene.frame_set(scene.frame_current + 1)
    change = precondition_change(approved, native.precondition(window, name, create))
    rebound = native.rebind(window, name, create, approved)
    check("frame_step_classified_and_rebound_for_creation", change is not None and change["kind"] == "frame"
          and change["rebindable"] and isinstance(rebound, dict) and "arguments" in rebound)
    # A manual edit between approval and the frame step is never rebound.
    for label, edit, undo in (
            ("scene", lambda: setattr(scene.render, "resolution_x", scene.render.resolution_x + 2),
             lambda: setattr(scene.render, "resolution_x", scene.render.resolution_x - 2)),
            ("object", lambda: setattr(cube.location, "x", cube.location.x + 1),
             lambda: setattr(cube.location, "x", cube.location.x - 1))):
        arguments, approved = approve()
        edit()
        scene.frame_set(scene.frame_current + 1)
        refused = native.rebind(window, name, arguments, approved)
        check("frame_step_after_%s_edit_fails_closed" % label, isinstance(refused, dict) and "refused" in refused
              and "changed too" in refused["refused"])
        undo()
    scene.frame_set(start)
    queries.invalidate()


def cycles_compiled_in():
    """Cycles is an optional build feature: ``blender_lite.cmake`` omits it, ``blender_release.cmake`` has it."""
    return bpy.app.build_options.cycles and hasattr(window.scene, "cycles")


def cycles_engine():
    """Where Cycles is compiled in, its engine and typed settings apply, read back and undo (the refusal is the lite twin)."""
    if not cycles_compiled_in():
        return
    scene = window.scene
    bpy.ops.ed.undo_push(message="property_set QA cycles baseline")
    queries.invalidate()
    before = {"render.engine": scene.render.engine, "cycles.samples": scene.cycles.samples,
              "cycles.use_denoising": scene.cycles.use_denoising}
    scene_entry, _ = scene_binding()
    arguments = program([property_set(scene_entry["handle"], **{"render.engine": "CYCLES", "cycles.samples": 48,
                                                               "cycles.use_denoising": False})], writes=[scene_entry])
    job = native.begin(window, "angelo_scene_program", arguments)
    staged = settle(job)
    check("cycles_ready_without_live_edit", staged.get("ready_to_commit")
          and values_of(scene, tuple(before)) == before)
    check("cycles_commits", commit(job) and scene.render.engine == "CYCLES" and scene.cycles.samples == 48
          and not scene.cycles.use_denoising)
    check("cycles_derived_check_passed", derived_property_checks_passed(job, arguments))
    bpy.ops.ed.undo()
    queries.invalidate()
    check("cycles_one_undo_restores", values_of(window.scene, tuple(before)) == before and no_stages())


def failure(arguments, code, name):
    scene = window.scene
    before = settings_revision(scene)
    cube_before = queries.object_revision(window, objects()["Cube"])
    result = settle(native.begin(window, "angelo_scene_program", arguments))
    check(name, result.get("status") == "failed" and code in result.get("error", "") and no_stages()
          and settings_revision(scene) == before and queries.object_revision(window, objects()["Cube"]) == cube_before)


def rejections():
    scene = window.scene
    cube = objects()["Cube"]
    scene_entry, _ = scene_binding()
    if not cycles_compiled_in():
        failure(program([property_set(scene_entry["handle"], **{"render.engine": "CYCLES"})], writes=[scene_entry]),
                "ENUM_ITEM_UNAVAILABLE", "unavailable_engine_refused")
    failure(program([property_set(scene_entry["handle"], **{"view_settings.look": "Not A Look"})], writes=[scene_entry]),
            "ENUM_ITEM_UNAVAILABLE", "unknown_dynamic_enum_refused")
    failure(program([property_set(handle(cube), **{"render.resolution_x": 640})], writes=[binding(cube)]),
            "OWNER_TYPE_MISMATCH", "scene_path_on_object_refused")
    failure(program([property_set(scene_entry["handle"], hide_render=True)], writes=[scene_entry]),
            "OWNER_TYPE_MISMATCH", "object_path_on_scene_refused")
    failure(program([property_set(handle(cube), **{"data.body": "x"})], writes=[binding(cube)]),
            "PROPERTY_MISSING_IN_BUILD", "text_path_on_mesh_refused")  # A mesh has no text body.
    failure(program([property_set(scene_entry["handle"], camera=handle(cube))], writes=[scene_entry], reads=[binding(cube)]),
            "OBJECT_TYPE_MISMATCH", "non_camera_active_camera_refused")
    for bad, code in (({"render.filepath": "/tmp/out"}, "FILE_PATH"), ({"animation_data.drivers": 1}, "SCRIPT_OR_DRIVER"),
                      ({'["custom"]': 1}, "CUSTOM_PROPERTY_OR_INDEX"), ({"parent": None}, "ID_POINTER")):
        try:
            program([property_set(handle(cube), **bad)], writes=[binding(cube)])
        except ValueError as error:
            check("typed_rejection_" + code.lower(), code in str(error))
        else:
            check("typed_rejection_" + code.lower(), False)
    # A manual change after the read invalidates the bound settings revision.
    stale, _ = scene_binding()
    resolution = scene.render.resolution_x
    scene.render.resolution_x = resolution + 2
    result = settle(native.begin(window, "angelo_scene_program",
                                 program([property_set(stale["handle"], **{"render.resolution_percentage": 30})], writes=[stale])))
    check("stale_scene_revision_fails_closed", result.get("status") == "failed" and "scene settings changed" in result["error"]
          and scene.render.resolution_percentage != 30 and no_stages())
    scene.render.resolution_x = resolution


def current_frame():
    """frame_current is the scene's (rna_rules.SCENE_ROOTS): it commits, moves the frame every revision includes and
    says so, and stays out of the settings revision, so a timeline move remains a frame-only change (program_context)."""
    bpy.ops.ed.undo_push(message="property_set QA current frame baseline")
    queries.invalidate()
    scene = window.scene
    frame = scene.frame_current
    before = settings_revision(scene)
    scene.frame_current = frame + 1
    check("current_frame_outside_the_settings_revision", settings_revision(scene) == before)
    scene.frame_current = frame
    queries.invalidate()
    scene_entry, _settings = scene_binding()
    job = native.begin(window, "angelo_scene_program",
                       program([property_set(scene_entry["handle"], frame_current=frame + 7)], writes=[scene_entry]))
    staged = settle(job)
    check("current_frame_stages_without_live_edit", staged.get("ready_to_commit") and scene.frame_current == frame)
    check("current_frame_commits", commit(job) and scene.frame_current == frame + 7)
    check("current_frame_result_says_earlier_revisions_moved", "frame_moved" in job.result)
    bpy.ops.ed.undo()
    scene = window.scene  # Undo replaced the scene's data.
    scene.frame_current = frame
    queries.invalidate()
    check("current_frame_leaves_no_stage", no_stages())
    # A timeline move after approving a frame write is a changed setting of this program, never a frame-only rebind.
    scene_entry, _settings = scene_binding()
    arguments = program([property_set(scene_entry["handle"], frame_current=frame + 7)], writes=[scene_entry])
    approved = native.precondition(window, "angelo_scene_program", arguments)
    scene.frame_current = frame + 2
    moved = native.rebind(window, "angelo_scene_program", arguments, approved)
    check("current_frame_program_not_rebound_after_a_timeline_move", isinstance(moved, dict)
          and moved.get("error_code") == "STALE_SETTING" and "sets the current frame" in moved.get("refused", ""))
    scene.frame_current = frame
    queries.invalidate()
    # A camera-bound marker would make its camera the scene's on the frame change, after the checks: refused at bind.
    marker = scene.timeline_markers.new("QA Cut", frame=frame + 7)
    marker.camera = scene.camera
    queries.invalidate()
    scene_entry, _settings = scene_binding()
    try:
        native.precondition(window, "angelo_scene_program",
                            program([property_set(scene_entry["handle"], frame_current=frame + 7)], writes=[scene_entry]))
        refused = ""
    except ValueError as error:
        refused = str(error)
    check("current_frame_refused_beside_camera_markers", "FRAME_CAMERA_MARKERS" in refused and "'QA Cut'" in refused
          and scene.frame_current == frame and no_stages())
    scene.timeline_markers.remove(marker)
    # An orbit beside the frame move, measured from a camera whose animation moves it: refused before approval.
    from angelo_agent import program_camera
    camera = scene.camera
    camera.keyframe_insert("location", frame=frame)
    camera.location.x += 3
    camera.keyframe_insert("location", frame=frame + 7)
    scene.frame_set(frame)
    queries.invalidate()
    scene_entry, _settings = scene_binding()
    rim = {"kind": "light_create", "target": None, "parameters": {
        "name": "QA Rim", "look_at": [0, 0, 0], "orbit": {"azimuth": 3.14159, "elevation": .5}}}
    try:
        program_camera.host_program(window, program([property_set(scene_entry["handle"], frame_current=frame + 7), rim],
                                                    writes=[scene_entry]))
        refused = ""
    except ValueError as error:
        refused = str(error)
    check("orbit_beside_a_frame_move_refused_for_an_animated_camera", "moves with time" in refused)
    camera.animation_data_clear()
    scene.frame_set(frame)
    queries.invalidate()


def run_checks():
    bpy.context.preferences.edit.use_global_undo = True
    native.register()
    bpy.utils.register_class(commit_operator(report))
    queries.invalidate()
    unset_scene_settings_stay_unset()
    object_settings()
    data_settings()
    scene_settings()
    unit_system_round_trip()
    display_device_effects()
    stored_thread_count()
    stage_keeps_fractional_frame_and_render_views()
    video_codec_round_trip()
    media_type_round_trip()
    multiview_and_authored_subframe()
    curve_override_late_failure()
    file_accept_detects_an_alias_hidden_by_rna()
    generic_scene_paths_are_bound()
    current_frame()
    preview_accept()
    runtime_pointer_preimages()
    image_data_settings_are_refused()
    frame_rebind()
    rejections()
    cycles_engine()
    check("no_stage_residue", no_stages() and not native.runtime_is_staging())
    report["success"] = True


try:
    run_checks()
except Exception:
    report.update(success=False, error=traceback.format_exc())
finally:
    native.cleanup_all()
(OUT / "property-set.json").write_text(json.dumps(report, indent=2, default=str))
print("ANGELO_PROPERTY_SET", json.dumps({key: report.get(key) for key in ("success", "paid_requests")}), flush=True)
assert report.get("success"), report.get("error")
