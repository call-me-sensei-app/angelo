# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""In the real app, a draw callback's scissor is Blender's again after the add-on draws (``scissor_rect.host``).

The add-on clips its UI with scoped clips (``scissor_rect``). A draw callback takes Blender's scissor as it finds it
and puts back the rectangle, the test and the write masks exactly. ``gpu.state.scissor_test_get`` and
``color_mask_get`` report them. Without the getters, the region's kind decides the test (``_contract_test``).
2.2.0 empty-clip review r2: a host that reset to the whole view with the test off overwrote the test Blender turns on
for a region drawn into its own frame-buffer (``wm_draw_region_bind``).

Real default startup (the chat's Console beside the 3D view); no input, CLI, account, network or inference. In a
POST_PIXEL callback in each of the two regions, several frames each:
1. The getters report what the setters set: the test both ways, and a colour mask with two channels off.
2. Blender's region contract (``_contract_test``, used only without the getters) agrees with the getter there.
3. Inside a host, an empty clip writes neither colour nor depth, a visible clip writes Blender's colour mask, and
   after the host the rectangle, the test, the colour mask and the depth mask are exactly as Blender left them.
4. A handler before the probe leaks a 2x2 scissor, colour writes off, face culling (FRONT, then BACK), a depth test,
   depth writes off, additive blending and a wide line: the probe finds Blender's state as an earlier handler saw it,
   and its quad and an Angelo surface's ring (``ui_kit.outline``) draw every pixel they drew before any leak. The
   Python API has no stencil state to leak. With bpy_rna_callback.cc's restore removed, this fails.

Run through ``run_native_suites.py --gui --include test_blender_scissor_host``; check ``scissor-host.json`` for
``success`` and ``phase == "complete"``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import time
import traceback
from pathlib import Path

import bpy

from angelo_agent import product_env  # noqa: E402  (bundled add-on path)

product_env.clear('DISABLE_DEFAULT_CHAT')
from angelo_agent import console, scissor_rect  # noqa: E402
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_waits  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-scissor-host-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "scissor-host.json"
FRAMES = 4   # Callbacks each region must have drawn through before a verdict (the first before any leak).
state = {"phase": "boot", "success": False, "checks": {}, "frames": {}}
checks = state["checks"]
started = time.monotonic()
handlers = []


def snapshot():
    import gpu
    return (tuple(gpu.state.scissor_get()), bool(gpu.state.scissor_test_get()),
            tuple(bool(v) for v in gpu.state.color_mask_get()), bool(gpu.state.depth_mask_get()))


LEAK = (1, 1, 2, 2)   # The scissor a leaking handler leaves on, with every colour write off and more (``leak``).


def full_state():
    """Everything of the GPU state ``gpu.state`` can read back (face culling cannot be read: ``pixels`` draws to see
    it; the Python API has no stencil to leak or read)."""
    import gpu
    return (tuple(gpu.state.scissor_get()), bool(gpu.state.scissor_test_get()),
            tuple(bool(v) for v in gpu.state.color_mask_get()), bool(gpu.state.depth_mask_get()),
            gpu.state.depth_test_get(), gpu.state.blend_get(), round(gpu.state.line_width_get(), 3))


def before(kind):
    """Registered first: Blender's state as this region's callbacks start, the probe's oracle (each frame)."""
    state["frames"].setdefault(kind, {"draws": 0, "faults": []})["blender"] = full_state()


def leak(kind):
    """A POST_PIXEL handler that leaves its state behind (a third-party add-on or a confined script can): a 2x2
    scissor on, every colour write off, face culling (FRONT and BACK on alternate frames, so one of them culls
    whichever way a backend winds the probe's shapes), a depth test on with depth writes off, additive blending and a
    wide line. Blender puts all of it back after the callback (bpy_rna_callback.cc, GPU_draw_state_restore), so
    nothing after it draws hidden or changed. Its region's first frame leaks nothing: the probe's reference."""
    import gpu
    record = state["frames"].setdefault(kind, {"draws": 0, "faults": []})
    if not record.get("pixels_checked"):
        return
    record["leaks"] = record.get("leaks", 0) + 1
    gpu.state.scissor_test_set(True)
    gpu.state.scissor_set(*LEAK)
    gpu.state.color_mask_set(False, False, False, False)
    gpu.state.face_culling_set(('FRONT', 'BACK')[record["leaks"] % 2])
    gpu.state.depth_test_set('LESS')
    gpu.state.depth_mask_set(False)
    gpu.state.blend_set('ADDITIVE')
    gpu.state.line_width_set(5.0)
    record["leaked"] = True


def probe(kind):
    """One callback in a region of ``kind``: the getters, the contract, and a host's exact restore."""
    import gpu
    if kind == "CONSOLE" and (bpy.context.area is None or not console.is_chat(bpy.context.area)):
        return
    record = state["frames"].setdefault(kind, {"draws": 0, "faults": []})
    faults = record["faults"]
    try:
        before = snapshot()
        record.update(incoming=before, contract=scissor_rect._contract_test(), draws=record["draws"] + 1)
        found = full_state()
        if record.get("leaked") and record.get("blender") is not None and found != record["blender"]:
            faults.append("the handler before this one leaked its state into it: %r, Blender's %r"
                          % (found, record["blender"]))
        if record["contract"] != before[1]:
            faults.append("contract %s, getter %s" % (record["contract"], before[1]))
        for on in (not before[1], before[1]):   # The test both ways, ending as Blender set it.
            gpu.state.scissor_test_set(on)
            if gpu.state.scissor_test_get() != on:
                faults.append("scissor_test_get after scissor_test_set(%s)" % on)
        for channel in range(4):   # One channel at a time: a swapped channel shows.
            mask = tuple(index == channel for index in range(4))
            gpu.state.color_mask_set(*mask)
            if tuple(gpu.state.color_mask_get()) != mask:
                faults.append("color_mask_get %r after %r" % (tuple(gpu.state.color_mask_get()), mask))
        gpu.state.color_mask_set(*before[2])
        if snapshot() != before:
            faults.append("setters did not put Blender's state back: %r" % (snapshot(),))
        width, height = bpy.context.region.width, bpy.context.region.height
        with scissor_rect.host():
            with scissor_rect.clip(width + 50, height + 50, 10, 10):   # Wholly outside the region: empty.
                inside = snapshot()
                if inside[2] != (False,) * 4 or inside[3]:
                    faults.append("an empty clip writes colour or depth: %r" % (inside,))
            with scissor_rect.clip(0, 0, max(1, width // 2), max(1, height // 2)) as clipping:
                inside = snapshot()
                if inside[2] != before[2] or not inside[1] or inside[0] != clipping.rect:
                    faults.append("a visible clip: %r for %r" % (inside, clipping.rect))
            # Left behind on purpose: only the host's own exit can put Blender's state back after this.
            gpu.state.scissor_set(1, 2, 3, 4)
            gpu.state.scissor_test_set(not before[1])
            gpu.state.color_mask_set(False, True, False, False)
            gpu.state.depth_mask_set(not before[3])
        after = snapshot()
        if after != before:
            faults.append("after the host %r, Blender's %r" % (after, before))
        if "pixels" not in record or record.get("leaked"):   # Each frame after a leak: a leaked cull shows here.
            region_framebuffer = gpu.state.active_framebuffer_get()
            with scissor_rect.host():   # A rebind may reset the region's scissor (Vulkan): its host puts it back.
                found = pixels(kind)
            if found[:2] != [(0, 0), (16, 16)]:
                faults.append("drawn: empty clip %r, visible 4x4 clip %r (expected (0, 0), (16, 16))" % tuple(found[:2]))
            record.setdefault("ring_reference", found[2])   # The first frame's, drawn before any leak.
            if not record["ring_reference"][0] or found[2] != record["ring_reference"]:
                faults.append("an Angelo ring drew %r pixels, %r before any leak" % (found[2], record["ring_reference"]))
            if not region_framebuffer.is_bound:
                faults.append("the pixel probe left another frame-buffer bound")
            if snapshot() != before:
                faults.append("after the pixel probe %r, Blender's %r" % (snapshot(), before))
            record["pixels_checked"] = True   # Last: binding the offscreen rebinds the region's.
    except Exception as error:   # noqa: BLE001  Reported, never raised into Blender's draw.
        faults.append("".join(traceback.format_exception(error)))


def pixels(kind):
    """Drawn on the GPU (each frame after a leak), in an 8x8 offscreen with depth: a full quad inside an empty clip
    leaves every colour and depth value as cleared; inside a visible 4x4 clip it paints exactly those 16 pixels and
    their depth; then an Angelo surface's own primitive (``ui_kit.outline``, every card's and popup's ring) drawn in a
    host as a surface draws it, with nothing set for it. ``(painted colour, written depth)`` for each, in that order."""
    import gpu
    from gpu_extras.batch import batch_for_shader
    from mathutils import Matrix
    from angelo_agent import ui_kit
    from angelo_agent.marble_frames import _created_in_region
    # Created with the region's frame-buffer bound again after (a bare GPUOffScreen leaves the window's bound), and
    # the depth state put back in ``finally``: the probe must leave the region as it found it too.
    depth_test, depth_mask = gpu.state.depth_test_get(), gpu.state.depth_mask_get()
    offscreen = _created_in_region(gpu, (8, 8))
    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    batch = batch_for_shader(shader, "TRIS", {"pos": [(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)]},
                             indices=[(0, 1, 2), (0, 2, 3)])
    found = []
    try:
        with offscreen.bind():
            framebuffer = gpu.state.active_framebuffer_get()
            for rect in ((20, 20, 4, 4), (0, 0, 4, 4)):   # Wholly outside the 8x8 target, then inside it.
                framebuffer.clear(color=(0.0, 0.0, 0.0, 0.0), depth=1.0)
                with gpu.matrix.push_pop(), gpu.matrix.push_pop_projection():
                    gpu.matrix.load_identity()
                    gpu.matrix.load_projection_matrix(Matrix.Identity(4))
                    gpu.state.depth_test_set('ALWAYS')
                    gpu.state.depth_mask_set(True)
                    with scissor_rect.host(), scissor_rect.clip(*rect):
                        shader.bind()
                        shader.uniform_float("color", (1.0, 1.0, 1.0, 1.0))
                        batch.draw(shader)
                    gpu.state.depth_test_set('NONE')
                colour = framebuffer.read_color(0, 0, 8, 8, 4, 0, 'FLOAT').to_list()
                depth = framebuffer.read_depth(0, 0, 8, 8).to_list()
                found.append((sum(1 for row in colour for pixel in row if pixel[0] > 0.5),
                              sum(1 for row in depth for value in row if value < 0.99)))
            framebuffer.clear(color=(0.0, 0.0, 0.0, 0.0), depth=1.0)
            with gpu.matrix.push_pop(), gpu.matrix.push_pop_projection():
                gpu.matrix.load_identity()   # Region pixels 0..8 onto the 8x8 target, as a surface's canvas.
                gpu.matrix.load_projection_matrix(Matrix(((.25, 0, 0, -1), (0, .25, 0, -1), (0, 0, 1, 0), (0, 0, 0, 1))))
                with scissor_rect.host():
                    ui_kit.outline((0, 0, 8, 8), 2, 2, (1.0, 1.0, 1.0, 1.0))
            colour = framebuffer.read_color(0, 0, 8, 8, 4, 0, 'FLOAT').to_list()
            found.append((sum(1 for row in colour for pixel in row if pixel[0] > 0.5), 0))
    finally:
        offscreen.free()
        gpu.state.depth_test_set(depth_test)
        gpu.state.depth_mask_set(depth_mask)
    state["frames"][kind]["pixels"] = found
    return found


def finish(error=None):
    for space, handle in handlers:
        space.draw_handler_remove(handle, 'WINDOW')
    if error:
        state["error"] = "".join(traceback.format_exception(error)).replace("Traceback (most recent", "Trace (most recent")
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_SCISSOR_HOST", json.dumps({"success": state["success"], "phase": state["phase"],
                                             "failed": state["failed_checks"]}), flush=True)
    bpy.ops.wm.quit_blender()


def regions():
    window = bpy.context.window_manager.windows[0]
    return [area for area in window.screen.areas if area.type == "VIEW_3D" or console.is_chat(area)]


def tick():
    try:
        assert time.monotonic() - started < 150 * qa_waits.timeout_scale(), "Suite timed out in " + state["phase"]
        if state["phase"] == "boot":
            if not (qa_boot.started() and any(console.is_chat(area) for area in regions())):
                return .3
            import gpu
            checks["the_build_reports_the_scissor_test_and_colour_mask"] = all(
                hasattr(gpu.state, name) for name in ("scissor_test_get", "color_mask_get"))
            if not checks["the_build_reports_the_scissor_test_and_colour_mask"]:
                state["phase"] = "complete"
                finish()
                return None
            for space, kind in ((bpy.types.SpaceConsole, "CONSOLE"), (bpy.types.SpaceView3D, "VIEW_3D")):
                handlers.append((space, space.draw_handler_add(before, (kind,), 'WINDOW', 'POST_PIXEL')))  # Oracle,
                handlers.append((space, space.draw_handler_add(leak, (kind,), 'WINDOW', 'POST_PIXEL')))    # a leak,
                handlers.append((space, space.draw_handler_add(probe, (kind,), 'WINDOW', 'POST_PIXEL')))   # then us.
            state["phase"] = "drawing"
        if state["phase"] == "drawing":
            for area in regions():
                area.tag_redraw()
            frames = state["frames"]
            if not all(frames.get(kind, {}).get("draws", 0) >= FRAMES for kind in ("CONSOLE", "VIEW_3D")):
                return .3
            for kind in ("CONSOLE", "VIEW_3D"):
                checks["%s_callbacks_leave_blenders_scissor_exactly" % kind.lower()] = not frames[kind]["faults"]
            # The chat's region is drawn into its own frame-buffer: Blender turns the test on (wm_draw_region_bind).
            checks["the_chats_region_arrives_with_the_test_on"] = frames["CONSOLE"]["incoming"][1] is True
            checks["a_leaking_handler_leaves_nothing_for_the_next"] = all(
                frames[kind].get("leaked") and not any("leaked its state" in f for f in frames[kind]["faults"])
                for kind in ("CONSOLE", "VIEW_3D"))
            # Face culling has no getter: after leaks of a FRONT and a BACK cull, the next callback's quad still paints
            # its 16 pixels (an empty clip none), and an Angelo surface's ring all the pixels it drew before any leak.
            checks["the_next_callback_and_an_angelo_surface_draw_whole_after_a_leaked_cull"] = all(
                frames[kind].get("leaks", 0) >= 2 and frames[kind].get("pixels", [])[:2] == [(0, 0), (16, 16)]
                and frames[kind]["pixels"][2] == frames[kind].get("ring_reference") for kind in ("CONSOLE", "VIEW_3D"))
            state["phase"] = "complete"
            finish()
            return None
    except Exception as error:   # noqa: BLE001
        finish(error)
        return None
    return .3


bpy.app.timers.register(qa_boot.gated(tick), first_interval=.5, persistent=True)
