# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Director's 3D view says "Preparing the preview…" while EEVEE prepares, then the scene shows, and never over a
ready view (preview_preparing, doc/angelo/render_engines.rst, "While the engine prepares the preview").

From Angelo's default start (Director, which hides Blender's info text): the default cube gets a material no run has
compiled before (its roughness is a ``fresh_shader`` chain: code of this run's own, which no driver cache holds), and
the view switches from Solid to Material Preview, as the decals hand tool and a Library HDRI drop do. Frame by
frame, while the view's last draw showed a stand-in (``Region.angelo_engine_preparing``):

* the note is drawn on every such frame (where the driver compiles inside the draw, the first one is what the
  window shows while it waits);
* once the view is ready, a frame draws it only within ``preview_preparing.MIN_SHOWN`` of its first showing, for
  ``SETTLE`` seconds more: long enough for the shader work Blender goes on doing in the background after the picture
  is final (``bpy.app.is_job_running('SHADER_COMPILATION')`` true then): on Metal the optimized variants some seconds
  after a material (``GPU_pass_should_optimize``, 10 s) and Angelo's warm-up of them, on Vulkan any pipeline compiled
  in the last frame. The 2026-11-27 Windows T4 run (PN-1) caught the first version saying "Preparing the preview…"
  over the finished material then. The material samples four generated images, so it passes Metal's optimization
  heuristic (``GPUCodegen::should_optimize_heuristic`` needs texture samplers; a procedural graph never optimizes).
  ``observed["ready_frames_while_shaders_compile"]`` counts the ready frames that had such work going on and
  ``observed["late_compile_frames"]`` those at least ``OPTIMIZE_AFTER`` seconds after the view got ready. On Metal a
  late one is required: the optimized variant was really compiled over a ready view, and the flag stayed false
  through it, so a flag that counted it as "preparing" fails here (the break-its' S1). On Vulkan ready frames with
  pipelines are only observed (``background_compiles_seen``): whether any come depends on the shader cache, and
  those are compiled later in the same frame than EEVEE sets the flag anyway; the native form of PN-1 is caught by
  the host suite's ``NativeChainTests``. ``observed["gpu_backend"]`` says which backend ran; on OpenGL it is only observed;
* in Solid no note is drawn; in a view that shows Blender's info text, none either, while a material with a node
  graph no earlier phase compiled makes that view prepare (required, so the check is not vacuous).
* then Cycles Rendered in the same view, on the first GPU Cycles lists (else the CPU): paused at once, no note while paused (on a GPU device, where the kernels
  load first, the pause must land before the first result; on the CPU, where Cycles finishes the sample it started,
  that is observed and a fresh view render is measured); resumed, the note on every frame still preparing once
  ``SHOW_DELAY`` is up (its kernels on a first GPU run) with a capture of it over the empty view, or, when the first
  result comes within the delay (the CPU on a small scene), no note at all; none once the view is ready; skipped and
  observed (``cycles_device`` None) in a build without Cycles. A screenshot counts only if the view still waits
  after it.

The run fails if no frame showed the view preparing (nothing exercised: the case it exists for, a first Material
Preview, did not happen). Screenshots are checked by eye. Run through
``run_native_suites.py --gui --include test_blender_preview_preparing``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import time
import traceback
from pathlib import Path

import bpy

from angelo_agent import director, preview_preparing, product_env  # noqa: E402
import fresh_shader  # noqa: E402
import qa_boot  # noqa: E402

product_env.clear('DISABLE_DEFAULT_CHAT')   # Angelo's default start: Director.
OUT = Path(os.environ.get("ANGELO_QA_DIR", "/tmp/angelo-preview-preparing"))
OUT.mkdir(parents=True, exist_ok=True)
SETTLE = 14.0   # Seconds of frames after the view is ready: past Metal's optimized variants (gpu_pass.cc, 10 s).
OPTIMIZE_AFTER = 3.0   # Seconds after the view is ready that a compile counts as Metal's optimized variant.
CYCLES_WAIT = 600.0   # Seconds for Cycles' first result: a first Metal run compiles its kernels for minutes.
state = {"phase": "boot", "success": False, "checks": {}, "observed": {}, "screenshots": []}
started = time.monotonic()


def window():
    return bpy.context.window_manager.windows[0]


def view3d():
    return max((a for a in window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)


def main_region(area):
    return next(r for r in area.regions if r.type == 'WINDOW')


def redraw():
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=1)


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))


def fresh_material(extra=None):
    """A Principled material whose shader no earlier run compiled, on the default cube: its roughness is a
    ``fresh_shader`` chain of this run's own (a value is only a uniform, so the clock alone repeats the code a driver
    keeps across runs); ``extra``: one more node type at the head of that chain, with a role of its own, so its graph
    (and so its shader) is also one no earlier phase compiled."""
    cube = bpy.data.objects.get("Cube")
    assert cube is not None and cube.type == 'MESH', "the default cube is missing"
    material = bpy.data.materials.new("Preview Preparing %d" % time.time_ns())
    material.use_nodes = True
    bsdf = material.node_tree.nodes.get("Principled BSDF")
    seed = (time.time_ns() // 1000) % 997 / 997.0
    bsdf.inputs["Base Color"].default_value = (0.2 + 0.6 * seed, 0.35, 0.8 - 0.5 * seed, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.1 + 0.8 * seed
    nodes, links = material.node_tree.nodes, material.node_tree.links
    noise = nodes.new("ShaderNodeTexNoise")   # A node graph of its own: a shader to compile.
    noise.inputs["Scale"].default_value = 3.0 + 20.0 * seed
    links.new(noise.outputs["Fac"], bsdf.inputs["Metallic"])
    # Four image samplers, mixed into the base colour so none is pruned: Metal optimizes a material only with
    # texture samplers (GPUCodegen::should_optimize_heuristic), the background work this suite watches for there.
    colour = None
    for index, kind in enumerate(('UV_GRID', 'COLOR_GRID', 'BLANK', 'UV_GRID')):
        image = bpy.data.images.new("Preview Preparing %d %d" % (index, time.time_ns()), 64, 64)
        image.generated_type = kind
        texture = nodes.new("ShaderNodeTexImage")
        texture.image = image
        if colour is None:
            colour = texture.outputs["Color"]
            continue
        mix = nodes.new("ShaderNodeMix")
        mix.data_type = 'RGBA'
        mix.inputs["Factor"].default_value = 0.3
        links.new(colour, mix.inputs[6])
        links.new(texture.outputs["Color"], mix.inputs[7])
        colour = mix.outputs[2]
    links.new(colour, bsdf.inputs["Base Color"])
    head = noise.outputs["Fac"]
    if extra:
        head = nodes.new(extra).outputs[0]
    links.new(fresh_shader.chain(material.node_tree, head, 9, "preview %s" % (extra or "first")),
              bsdf.inputs["Roughness"])
    cube.data.materials.clear()
    cube.data.materials.append(material)


def finish(error=None):
    if error:
        state.update(success=False, error=str(error), traceback=traceback.format_exc())
    else:
        state.update(phase="complete", success=bool(state["checks"]) and all(state["checks"].values()))
        state["failed_checks"] = [k for k, v in state["checks"].items() if not v]
    state["elapsed_seconds"] = round(time.monotonic() - started, 1)
    state.pop("scenario", None)
    (OUT / "preview-preparing.json").write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_PREVIEW_PREPARING", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def scenario():
    checks, observed = state["checks"], state["observed"]
    began = time.monotonic()
    while not (director.is_director(window()) and qa_boot.started()):
        assert time.monotonic() - began < 90, "Director never settled: %s" % qa_boot.waiting_on()
        yield
    import gpu
    observed["gpu_backend"] = gpu.platform.backend_type_get()
    area = view3d()
    region = main_region(area)
    space, pointer = area.spaces.active, region.session_uid   # The note's state is per region.
    checks["director_hides_blenders_info_text"] = preview_preparing.hides_info_text(space)
    space.shading.type = 'SOLID'
    fresh_material()
    for _ in range(3):
        redraw()
        yield
    checks["solid_draws_no_note"] = not preview_preparing.shown.get(pointer, False)
    capture("preparing-0-solid.png")

    space.shading.type = 'MATERIAL'
    frames, first_pending, first_shown, missed, proof, ready_at = [], None, None, [], False, None
    stale, busy_ready, late = [], 0, 0
    began = time.monotonic()
    while time.monotonic() - began < 240:
        redraw()
        now = time.monotonic()
        at = round(now - began, 2)
        preparing = bool(region.angelo_engine_preparing)
        compiling = bpy.app.is_job_running('SHADER_COMPILATION')
        drawn = bool(preview_preparing.shown.get(pointer, False))
        frames.append((at, preparing, compiling, drawn))
        if preparing and first_pending is None:
            first_pending = at
        if drawn and first_shown is None:
            first_shown = at
        if drawn and preparing and not proof:
            # The screenshot draws the window again; it shows the note only if that draw drew it too (where the
            # driver compiles inside the draw, the frame left on screen during the wait is not the one captured).
            capture("preparing-1-note.png")
            # Counted only while the view still waits after the capture's own draw: a capture of the note's minimum
            # tail over a finished picture proves nothing (the break-it of the Cycles note, S2); a later frame tries again.
            proof = bool(preview_preparing.shown.get(pointer, False)) and bool(region.angelo_engine_preparing)
        if preparing and not drawn:
            missed.append(at)
        if not preparing and first_pending is not None:
            ready_at = at if ready_at is None else ready_at
            busy_ready += compiling
            late += compiling and at - ready_at >= OPTIMIZE_AFTER
            since = preview_preparing._since.get(pointer)
            if drawn and (since is None or now - since >= preview_preparing.MIN_SHOWN):
                stale.append(at)      # A ready view still saying "Preparing the preview…" (PN-1).
            if at - ready_at >= SETTLE:
                break
        elif preparing:
            ready_at = None           # Preparing again (another shader it needs): the settle starts over.
        yield
    observed["frames"] = frames if len(frames) <= 80 else frames[:40] + ["…"] + frames[-40:]
    observed["preparing_seconds"] = round((ready_at - first_pending) if None not in (ready_at, first_pending) else 0, 2)
    observed["first_shown_after_seconds"] = None if first_shown is None else round(first_shown - first_pending, 2)
    observed["preparing_frames_without_the_note"] = missed[:20]
    observed["ready_frames_with_the_note_after_its_minimum"] = stale[:20]
    observed["ready_frames_while_shaders_compile"] = busy_ready
    observed["late_compile_frames"] = late
    checks["a_frame_showed_the_view_preparing"] = first_pending is not None
    checks["every_preparing_frame_draws_the_note"] = first_shown is not None and not missed
    checks["a_screenshot_shows_the_note"] = proof   # preparing-1-note.png, checked by eye.
    checks["the_view_gets_ready"] = ready_at is not None
    checks["a_ready_view_draws_no_note_after_its_minimum"] = ready_at is not None and not stale
    # Whether background work ran over the ready view depends on the shader cache (a fresh install's first run
    # finished it before the view was ready: the T4's de, 2026-11-27): observed, never a pass or fail. Metal's
    # optimized variant, compiled for every fresh material, is required below; Vulkan's native form of PN-1 is the
    # host suite's NativeChainTests.
    observed["background_compiles_seen"] = busy_ready > 0
    if observed["gpu_backend"] == 'METAL':
        checks["metal_compiled_an_optimized_variant_over_the_ready_view"] = late > 0
    checks["no_note_once_ready"] = not preview_preparing.shown.get(pointer, False)
    capture("preparing-2-ready.png")

    space.overlay.show_text = True    # Blender's own "Compiling …" line is there: Angelo adds nothing.
    fresh_material("ShaderNodeTexWave")   # A node type the first phase never used: a new shader to prepare.
    seen, prepared = False, False
    began = time.monotonic()
    while time.monotonic() - began < 60:
        redraw()
        prepared = prepared or bool(region.angelo_engine_preparing)
        seen = seen or bool(preview_preparing.shown.get(pointer, False))
        if prepared and not region.angelo_engine_preparing:
            break
        yield
    checks["the_info_text_view_prepared"] = prepared
    checks["a_view_showing_info_text_draws_no_note"] = not seen
    space.overlay.show_text = False
    yield from cycles_phase(area, region, space, pointer)


def cycles_device():
    """The first GPU backend Cycles lists a device for (its kernels load or compile on a first run), else CPU."""
    addon = bpy.context.preferences.addons.get("cycles")
    if addon is None:
        return None
    prefs = addon.preferences
    for kind in ('OPTIX', 'CUDA', 'METAL', 'HIP', 'ONEAPI'):
        try:
            prefs.compute_device_type = kind
        except TypeError:
            continue
        prefs.refresh_devices()
        devices = [d for d in prefs.devices if d.type == kind]
        if devices:
            for device in prefs.devices:
                device.use = device.type == kind
            return kind
    prefs.compute_device_type = 'NONE'
    return 'CPU'


def cycles_phase(area, region, space, pointer):
    """Cycles Rendered in the same Director view: the note while nothing of the scene shows (its kernels, its sync,
    its BVH), after ``preview_preparing.SHOW_DELAY``; none while the view is paused before its first result (the break-
    it of the Cycles note, S1); none once its first result is drawn. Skipped (observed) in a build without Cycles."""
    checks, observed = state["checks"], state["observed"]
    device = cycles_device()
    observed["cycles_device"] = device
    if device is None:
        return
    scene = bpy.context.scene
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU' if device == 'CPU' else 'GPU'
    space.shading.type = 'RENDERED'
    began = time.monotonic()
    redraw()                                  # The view render exists from this frame on: it can be paused.
    observed["cycles_first_frame"] = {"seconds": round(time.monotonic() - began, 2),
                                      "preparing": bool(region.angelo_engine_preparing),
                                      "can_pause": bool(region.data.support_pause_render)}
    region.data.pause_render = True
    observed["cycles_paused"] = bool(region.data.pause_render)
    paused, paused_frames, pause_log = [], 0, []
    began = time.monotonic()
    while time.monotonic() - began < 2.0:
        redraw()
        paused_frames += 1
        at = round(time.monotonic() - began, 2)
        pause_log.append((at, bool(region.angelo_engine_preparing), bool(preview_preparing.shown.get(pointer, False))))
        if region.angelo_engine_preparing or preview_preparing.shown.get(pointer, False):
            paused.append(at)
        yield
    observed["cycles_pause_frames"] = pause_log[:40]
    checks["cycles_a_paused_view_draws_no_note"] = paused_frames > 0 and not paused
    region.data.pause_render = False
    redraw()
    # Cycles finishes a sample it started even when paused, so on the CPU (no kernels to load) the first result can
    # land during the pause: then this is only observed, and a fresh view render is measured below. On a GPU device
    # the kernels load first, so the pause lands before the first result and this is required.
    before_first = bool(region.angelo_engine_preparing)
    observed["cycles_paused_before_its_first_result"] = before_first
    if device != 'CPU':
        checks["cycles_paused_before_its_first_result"] = before_first
    if not before_first:
        space.shading.type = 'SOLID'          # Leaving Rendered frees the view render: the next one starts afresh.
        redraw()
        space.shading.type = 'RENDERED'
    first, missed, proof, ready_at, stale, frames = None, [], False, None, [], []
    began = time.monotonic()
    while time.monotonic() - began < CYCLES_WAIT:
        redraw()
        now = time.monotonic()
        at = round(now - began, 2)
        preparing = bool(region.angelo_engine_preparing)
        drawn = bool(preview_preparing.shown.get(pointer, False))
        frames.append((at, preparing, drawn))
        if first is None and not preparing and at >= 20.0:
            break                             # Not preparing at all since it resumed: nothing to wait for.
        if preparing:
            first = at if first is None else first
            ready_at = None
            if not drawn and at - first >= preview_preparing.SHOW_DELAY + 0.1:   # A frame's slack past the wait.
                missed.append(at)
            elif drawn and not proof:
                capture("preparing-3-cycles-note.png")
                proof = bool(preview_preparing.shown.get(pointer, False)) and bool(region.angelo_engine_preparing)
        elif first is not None:
            ready_at = at if ready_at is None else ready_at
            since = preview_preparing._since.get(pointer)
            if drawn and (since is None or now - since >= preview_preparing.MIN_SHOWN):
                stale.append(at)
            if at - ready_at >= 3.0:
                break
        yield
    observed["cycles_frames"] = frames if len(frames) <= 60 else frames[:30] + ["…"] + frames[-30:]
    observed["cycles_preparing_seconds"] = round(ready_at - first, 2) if None not in (ready_at, first) else None
    checks["cycles_showed_the_view_preparing"] = first is not None
    # Preparing past the note's delay (a GPU's kernels; a slow machine): the note on every such frame, and a capture
    # of it over a view still waiting. A first result within the delay (the CPU on a small scene): no note at all, so
    # a quick result never flashes it (the break-it's N2).
    late = [f for f in frames if first is not None and f[1] and f[0] - first >= preview_preparing.SHOW_DELAY + 0.1]
    observed["cycles_frames_preparing_past_the_delay"] = len(late)
    if late:
        checks["cycles_every_preparing_frame_after_the_delay_draws_the_note"] = not missed
        checks["cycles_a_screenshot_shows_the_note_over_a_view_still_preparing"] = proof
    else:
        checks["cycles_a_result_within_the_delay_shows_no_note"] = first is not None and not any(f[2] for f in frames)
    checks["cycles_the_view_gets_ready"] = ready_at is not None
    checks["cycles_a_ready_view_draws_no_note_after_its_minimum"] = ready_at is not None and not stale
    capture("preparing-4-cycles-ready.png")


def tick():
    try:
        assert time.monotonic() - started < 1020, "The fixture timed out in " + state["phase"]
        if state["phase"] == "boot":
            state["phase"], state["scenario"] = "run", scenario()
            return 1.0
        try:
            next(state["scenario"])
        except StopIteration:
            finish()
            return None
        return 0.05
    except Exception as error:
        finish(error)
        return None


if __name__ == "__main__":
    bpy.app.timers.register(tick, first_interval=2.0)
