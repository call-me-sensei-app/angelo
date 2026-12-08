# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A job's time budget is enforced by the job's own break check, on a GPU render and a bake, and by nothing else.

Found on 2026-10-22 (island 1.0.3 Sol trial 3): a GPU render held its budget for hours because only the main thread
checked it, and the main thread was held up. The budget is now also a deadline that belongs to one job (its kind and
scene) and that the job's own break check reads (``BKE_angelo_job_deadline.hh``, ``job_deadline``):

* a GPU still whose budget runs out while the main thread is held up (this suite blocks it) is stopped by its own break
  check: ``deadline_fired`` reads true before the main thread runs again, the job is cancelled with reason
  ``time_budget``, nothing is published and the person's settings come back;
* the deadline goes with its job: the person's own render of the same scene afterwards runs to its end;
* another scene's deadline, already past, never stops this scene's render, and is not recorded as fired;
* a texture bake whose budget runs out while the main thread is held up is stopped by its own break check, and its
  image is put back.

Renders run on the GPU the app chose (Metal on macOS, OptiX or CUDA on Windows and Linux); the suite fails when no GPU
is listed. A window is required: run through ``run_native_suites.py --gui --include test_blender_render_deadline.py``;
check ``render-deadline.json`` for ``success`` and ``phase == "complete"``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import subprocess
import sys
import time
from pathlib import Path

# This suite proves the deadline of a render inside the application; a heavy still would otherwise run in a child
# Angelo (job_render_route), whose own watchdog keeps its budget (test_blender_render_child).
os.environ["ANGELO_RENDER_PROCESS"] = "app"

import addon_utils
import bpy

from angelo_agent import ui  # noqa: E402  (bundled add-on path)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False

sys.path.insert(0, str(Path(__file__).resolve().parent))
import long_jobs_fixtures as fx  # noqa: E402
from production_jobs_harness import MAX_STOP_SECONDS, Harness, ended, job_seconds  # noqa: E402
from _bpy import _angelo_jobs  # noqa: E402
from angelo_agent import job_spec  # noqa: E402
from angelo_agent.scene_queries import object_handle  # noqa: E402

harness = Harness("ANGELO_RENDER_DEADLINE", "render-deadline.json", "/tmp/angelo-render-deadline-qa", timeout=600)
ctx = harness.ctx
# The job's budget and deadline: the shortest one angelo_job_start accepts, read from its schema (a shorter one is refused
# before the job starts, as 0.05 minutes was on the suite's first GUI run).
MIN_MINUTES = next(tool for tool in job_spec.JOB_TOOLS if tool["name"] == "angelo_job_start")[
    "inputSchema"]["properties"]["minutes"]["minimum"]
BUDGET_S = 60.0 * MIN_MINUTES
HOLD_S = BUDGET_S + 4   # The main thread is held at least this long from the job's start: past the deadline, so only
                        # the job's own break check can stop it while the manager's timer cannot run.
FIRE_CAP_S = BUDGET_S + 120   # Safety cap: a hold that never sees the deadline fire ends and the check fails.
GPU_WAIT_S = 90         # The app lists GPUs as it starts; a fresh profile's first listing.
# The person's own render: seconds long on a GPU once warm, so a render stopped at its first break check (a fraction of a
# second) is far shorter than a whole one. Measured warm: the first render of a session also loads kernels and builds
# the scene (6.7 s, then 1.1 s, then 0.45 s for 256 samples on the suite's runs of 2026-10-24), so it is not the reference.
PERSON = {"resolution": (320, 180), "samples": 2048}


def gpu_device(scene):
    from angelo_agent import render_device
    found = render_device.facts(scene) or {}
    return found.get("device", ""), found.get("device_why", "")


def heavy(scene):
    """A GPU still that lasts far past its budget: glass and a rough metal, no adaptive stop, no denoising."""
    for index, (kind, location) in enumerate((("glass", (-1.5, 0, 1)), ("metal", (1.5, 0, 1)))):
        bpy.ops.mesh.primitive_uv_sphere_add(segments=64, ring_count=32, location=location)
        sphere = bpy.context.active_object
        material = bpy.data.materials.new("Deadline%d" % index)
        bsdf = material.node_tree.nodes.get("Principled BSDF")
        if kind == "glass":
            bsdf.inputs["Transmission Weight"].default_value = 1.0
            bsdf.inputs["Roughness"].default_value = 0.05
        else:
            bsdf.inputs["Metallic"].default_value = 1.0
            bsdf.inputs["Roughness"].default_value = 0.4
        sphere.data.materials.append(material)
    scene.cycles.max_bounces = 32
    scene.cycles.transmission_bounces = 32


def person_render(scene):
    """The person's own F12 of this scene (Blender's render job, not an Angelo job); its start time."""
    scene.render.resolution_x, scene.render.resolution_y = PERSON["resolution"]
    scene.cycles.samples = PERSON["samples"]
    with bpy.context.temp_override(window=harness.window()):
        bpy.ops.render.render("INVOKE_DEFAULT")
    return time.monotonic()


def restore_person(scene):
    scene.render.resolution_x = scene.render.resolution_y = 64
    scene.cycles.samples = 16


SAMPLE_SECONDS = 2   # How long /usr/bin/sample records; the hold goes on one second longer, so it records it held.


def start_sample(name):
    """macOS: starts ``/usr/bin/sample`` on this process for SAMPLE_SECONDS, detached: nothing waits on it, so a
    slow or stalled sampler never holds the suite (the 2.2.0 R2 bake, 12-04: held for the whole cap with warm kernels,
    its check never fired; the same code passed on the next runs). A cap-triggered sample of the whole process, taken
    while the main thread still holds: it shows where every thread was then, the job's own one included if it still
    runs. Returns (note, None) when none could start, else (None, (process, path)), its file named for this process.
    Known limits (no listed failure needs more; review r3): the launch, the earlier file's removal and the readback run
    in the suite's step without their own time bound, and the 3 s the hold goes on are not checked against the
    suite's remaining time."""
    if sys.platform != "darwin":
        return "no stack sample: not macOS", None
    path = harness.out / ("%s-sample-%d.txt" % (name, os.getpid()))
    try:
        path.unlink(missing_ok=True)   # Never report an earlier file as this run's.
        process = subprocess.Popen(["/usr/bin/sample", str(os.getpid()), str(SAMPLE_SECONDS), "-file", str(path)],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return "no stack sample: %s" % error, None
    return None, (process, path)


def sample_result(started):
    """The started sample's file name if it finished, exited 0 and its file reads back nonempty (a bounded read); a
    sample still running (attaching and writing its report take a moment past its recording) is left to finish,
    never waited for, and named as pending; else a note saying why there is none."""
    note, pending = started
    if pending is None:
        return note
    process, path = pending
    try:
        code = process.poll()
        if code is None:
            return "stack sample still being written: %s" % path.name
        if code != 0:
            return "no stack sample: sample exited %d" % code
        with open(path, "rb") as stacks:
            if not stacks.read(65536):
                return "no stack sample: sample wrote nothing"
    except (OSError, subprocess.SubprocessError) as error:
        return "no stack sample: %s" % error
    return path.name


def hold_main_thread(record, name):
    """Hold the main thread past the job's deadline until its own break check has stopped it (``deadline_fired``):
    the job's thread decides when, never a fixed 4 s past the budget that a loaded render or bake thread, still
    preparing, outlasted before its first break check (1.0.8). Returns (seconds held from the job's start, whether
    the check fired, the started sample or None). Whether it fired is read once per poll, and the cap's reading
    decides both the result and the sample, so they agree. Only a hold that reaches the cap unfired (the check then
    fails) starts a sample, and holds on while it records: a passing run never samples."""
    while True:
        held = time.time() - record["started"]
        fired = bool(_angelo_jobs.deadline_fired())
        if held >= HOLD_S and fired:
            return held, True, None
        if held >= FIRE_CAP_S:
            sample = None
            if not fired:
                sample = start_sample(name)
                if sample[1] is not None:
                    time.sleep(SAMPLE_SECONDS + 1)   # Still held: the stacks show the job's thread waiting.
            return time.time() - record["started"], fired, sample
        time.sleep(0.05)


def hold_and_check(record, name, check_name, state_key):
    """Both holds' report and check: the hold's own answer (never a second read of the deadline), the sample's
    outcome under ``<name>_sample`` when one was taken. Returns the seconds held (the job's stop bound counts from
    the main thread's release)."""
    held, fired, sample = hold_main_thread(record, name)
    harness.state[state_key] = fired
    if sample is not None:
        harness.state["%s_sample" % name] = sample_result(sample)
    harness.check(check_name, fired)
    return held


def step(harness):
    phase, scene, check = harness.state["phase"], bpy.context.scene, harness.check
    if phase == "boot":
        fx.cycles_scene(scene)
        scene.cycles.device = 'GPU'
        heavy(scene)
        ctx["gpu_wait_until"] = time.monotonic() + GPU_WAIT_S
        harness.go("gpu")
    elif phase == "gpu":
        device, why = gpu_device(scene)
        if not device.startswith("GPU") and time.monotonic() < ctx["gpu_wait_until"]:
            return 0.5
        harness.state["device"], harness.state["device_why"] = device, why
        check("a_gpu_is_listed", device.startswith("GPU"))
        if not device.startswith("GPU"):
            harness.finish()
            return None
        person_render(scene)   # Untimed: the session's first render also loads kernels and builds the scene.
        harness.go("warmup")
    elif phase == "warmup":
        if bpy.app.is_job_running("RENDER"):
            return 0.05
        ctx["reference_at"] = person_render(scene)   # The person's render, warm, with no deadline anywhere: its length.
        harness.go("reference")
    elif phase == "reference":
        if bpy.app.is_job_running("RENDER"):
            return 0.05
        ctx["reference_s"] = time.monotonic() - ctx["reference_at"]
        harness.state["person_render_s"] = {"reference": round(ctx["reference_s"], 3)}
        restore_person(scene)
        ctx["still"], _ = harness.start_job({"kind": "RENDER_STILL", "output": "renders/deadline.png",
                                             "resolution": [960, 540], "samples": 8192, "minutes": MIN_MINUTES})
        harness.go("hold")
    elif phase == "hold":
        record = ctx["still"]
        if record["status"] != "running":
            if ended(record):
                raise AssertionError("the still ended before its budget: %s %s" % (record["status"], record["reason"]))
            return 0.05
        # Past the deadline, until the job's own check stopped it.
        ctx["still_held_s"] = hold_and_check(record, "still",
                                             "the_jobs_own_break_check_stopped_it_while_the_main_thread_was_held",
                                             "fired_while_main_thread_held")
        harness.go("still_end")
    elif phase == "still_end" and ended(ctx["still"]):
        record = ctx["still"]
        harness.state["still"] = {"status": record["status"], "reason": record["reason"], "seconds": job_seconds(record),
                                  "device": record["detail"].get("device")}
        check("budget_stop_recorded", record["status"] == "cancelled" and record["reason"] == "time_budget")
        check("it_rendered_on_the_gpu", str(record["detail"].get("device", "")).startswith("GPU"))
        check("its_own_deadline_was_set", record["detail"].get("deadline_armed") is True)
        check("stopped_within_bound_of_its_budget", job_seconds(record) < ctx["still_held_s"] + MAX_STOP_SECONDS)
        check("a_stopped_still_publishes_nothing", not (harness.workspace / "renders/deadline.png").exists())
        check("settings_restored", scene.cycles.samples == 16 and scene.render.resolution_x == 64)
        check("no_hidden_staging_left", harness.hidden_left() == [])
        ctx["after_at"] = person_render(scene)   # The job ended: its deadline must have gone with it.
        harness.go("after")
    elif phase == "after":
        if bpy.app.is_job_running("RENDER"):
            return 0.05
        seconds = time.monotonic() - ctx["after_at"]
        harness.state["person_render_s"]["after_the_job"] = round(seconds, 3)
        check("the_persons_render_after_the_job_runs_to_its_end", seconds >= 0.6 * ctx["reference_s"])
        other = bpy.data.scenes.new("Other")
        _angelo_jobs.deadline(other, "RENDER", 0.001)   # Another scene's render deadline, already past:
        past = time.monotonic() + 0.001                 # set before this, so it ends by then (a wait on its own
        while time.monotonic() <= past:                 # time, not a fixed sleep).
            time.sleep(0.001)
        ctx["foreign_at"] = person_render(scene)
        harness.go("foreign")
    elif phase == "foreign":
        if bpy.app.is_job_running("RENDER"):
            return 0.05
        seconds = time.monotonic() - ctx["foreign_at"]
        harness.state["person_render_s"]["another_scenes_deadline_past"] = round(seconds, 3)
        check("another_scenes_deadline_never_stops_this_render", seconds >= 0.6 * ctx["reference_s"])
        check("another_scenes_deadline_is_not_fired_by_this_render", not _angelo_jobs.deadline_fired())
        _angelo_jobs.deadline(None)
        restore_person(scene)
        plane, _small = fx.bake_plane(scene)
        image = bpy.data.images.new("DeadlineBake", 2048, 2048)   # Long enough to outlast its budget on a GPU.
        plane.active_material.node_tree.nodes.active.image = image
        ctx["image"], ctx["pixels"] = image, fx.pixels(image)
        ctx["bake"], _ = harness.start_job({"kind": "BAKE_TEXTURE", "target": object_handle(plane), "samples": 4096,
                                            "minutes": MIN_MINUTES})
        harness.go("bake_hold")
    elif phase == "bake_hold":
        record = ctx["bake"]
        if record["status"] != "running":
            if ended(record):
                raise AssertionError("the bake ended before its budget: %s %s" % (record["status"], record["reason"]))
            return 0.05
        # Wait for Cycles to clear its main-thread setup locks before holding the main thread past the deadline.
        if ((_angelo_jobs.progress(scene, "OBJECT_BAKE") or 0.0) <= 0.0
                and time.time() - record["started"] < BUDGET_S - 1.0):
            return 0.05
        # Held as for the still: with the main thread free the manager's timer reaches the same budget at the same
        # moment and may stop the bake first (the suite's 2026-10-24 run), which says nothing about its break check.
        ctx["bake_held_s"] = hold_and_check(record, "bake", "bake_stopped_by_its_own_break_check",
                                            "bake_fired_while_main_thread_held")
        harness.go("bake")
    elif phase == "bake" and ended(ctx["bake"]):
        record = ctx["bake"]
        harness.state["bake"] = {"status": record["status"], "reason": record["reason"], "seconds": job_seconds(record)}
        check("bake_budget_stop_recorded", record["status"] == "cancelled" and record["reason"] == "time_budget")
        check("bake_stopped_within_bound_of_its_budget", job_seconds(record) < ctx["bake_held_s"] + MAX_STOP_SECONDS)
        check("bake_image_put_back", fx.pixels(ctx["image"]) == ctx["pixels"])
        harness.finish()
        return None
    return 0.1


bpy.app.timers.register(harness.run(step), first_interval=1.0)
