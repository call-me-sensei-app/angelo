# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A final render never replays the interactive compositor's frame cache (source/blender/render/intern/compositor.cc,
``uses_frame_cache``).

With Compositor Cache > Frames on, the interactive compositor stores each frame of a time-dependent tree. The final
render's evaluation used to start by looking that frame up and, on a hit, return before compositing: the render's
Composite output and its File Output nodes were never written for that frame. Here, in a window as a person works:

1. A new scene (Scene > New, where Cache > Frames is on by default). Its compositor tree mixes a keyframed colour
   half over the render (time-dependent) and is shown on the Node Editor's backdrop, so the interactive compositor
   runs and caches frame 1. The tree is changed (the mix relinked to a second keyframed colour) and frame 1 is cached
   again; then frame 2 is shown and cached.
2. The render is changed (the World's colour) without touching the tree, so a cached frame is not what a final
   render of the current scene produces.
3. A still render of frame 2, an animation render of frame 1 alone, and an animation render of frames 1 to 2, all
   blocking (the paths F12 and Render Animation take) and written to disk. Every frame's Composite output and File
   Output file must be the current tree over the current render, and must not be the cached frame.

The frame cache can't be read from Python, so the fixture can't show a frame is cached directly. The evidence is the
parent ae77a14009e: every Composite and File Output check fails there (the Composite is the raw render, no File
Output is written), and the Viewer right after the frame-1 animation holds cached frame 1. The Viewer is recorded,
not checked: after a final render it does not reliably keep the interactive result on any build.

A window is required: ``run_native_suites.py --gui --include test_blender_compositor_final_render_cache.py``.
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import shutil
import tempfile
import time
import traceback
from pathlib import Path

import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-compositor-final-render-cache"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"success": False, "phase": "boot", "checks": {}, "facts": {}}
FIRST = {1: (0.2, 0.6, 0.9, 1.0), 2: (0.5, 0.5, 0.5, 1.0)}    # The tree's first colour, keyed per frame.
SECOND = {1: (0.9, 0.3, 0.1, 1.0), 2: (0.1, 0.1, 0.1, 1.0)}   # The colour the tree is changed to.
FACTOR = 0.5   # The colour's share; the render's is the rest.
WORLD = (0.6, 0.6, 0.6)   # The render after the change: Workbench renders the World's colour.
TOLERANCE = 4e-3   # Half-precision interactive results and File Output; Workbench renders the World a hair dark.
WAIT_S = 60.0
CACHED = {}   # Frame -> the Viewer's interactive result for the changed tree (what the cache holds).


def check(name, value, stop=True):
    """Record a check; ``stop=False`` keeps going so every render's outcome is reported (success needs them all)."""
    REPORT["checks"][name] = bool(value)
    assert value or not stop, name


def near(found, wanted):
    """The first three channels within TOLERANCE; a missing or short pixel is never near."""
    return (found is not None and wanted is not None and len(found) >= 3 and len(wanted) >= 3
            and all(abs(found[i] - wanted[i]) <= TOLERANCE for i in range(3)))


def expected(frame):
    """The current tree over the current render: what a final render of ``frame`` must write."""
    return tuple((1.0 - FACTOR) * WORLD[i] + FACTOR * SECOND[frame][i] for i in range(3))


def keyed_colour(tree, name, colours):
    node = tree.nodes.new("CompositorNodeRGB")
    node.name = name
    for frame, colour in colours.items():
        node.outputs[0].default_value = colour
        node.outputs[0].keyframe_insert("default_value", frame=frame)
    return node


def build():
    REPORT["phase"] = "build"
    window = bpy.context.window_manager.windows[0]
    with bpy.context.temp_override(window=window):
        bpy.ops.scene.new(type='NEW')   # Scene > New, as a person starts one: its settings are the defaults.
    scene = window.scene
    REPORT["facts"]["new_scene"] = scene.name
    # Cache > Frames is on in a new scene; were it off, nothing here would reach the cache.
    check("new_scene_caches_frames_by_default", scene.render.use_compositor_frames_cache)
    camera = bpy.data.objects.new("Cache Camera", bpy.data.cameras.new("Cache Camera"))
    scene.collection.objects.link(camera)
    scene.camera = camera
    scene.world = bpy.data.worlds.new("Cache World")
    scene.world.color = (0.0, 0.0, 0.0)
    scene.render.engine = 'BLENDER_WORKBENCH'
    scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = 32, 32, 100
    scene.render.use_compositing = True
    scene.render.image_settings.file_format = 'OPEN_EXR'
    scene.view_settings.view_transform = 'Standard'
    scene.frame_start = scene.frame_end = 1

    tree = bpy.data.node_groups.new("Cache Compositor", "CompositorNodeTree")
    tree.interface.new_socket("Image", in_out='OUTPUT', socket_type='NodeSocketColor')
    first = keyed_colour(tree, "First", FIRST)
    keyed_colour(tree, "Second", SECOND)
    output = tree.nodes.new("NodeGroupOutput")
    viewer = tree.nodes.new("CompositorNodeViewer")
    files = tree.nodes.new("CompositorNodeOutputFile")
    files.name = "Cache Files"
    files.directory = str(OUT / "file_output") + os.sep
    files.file_name = "cache_"
    files.format.media_type = 'IMAGE'   # Blender 5: a single-layer image, not the default multilayer EXR.
    files.format.file_format = 'OPEN_EXR'
    if not files.inputs or not files.inputs[0].name:
        files.file_output_items.new('RGBA', "Image")
    # The keyed colour half over the render: the render contributes, so a frame cached from an earlier render differs
    # from the current one, and the result is image-sized, which a File Output node writes.
    render_layers = tree.nodes.new("CompositorNodeRLayers")
    mix = tree.nodes.new("ShaderNodeMix")
    mix.name = "Cache Mix"
    mix.data_type = 'RGBA'
    mix.inputs[0].default_value = FACTOR
    tree.links.new(render_layers.outputs["Image"], mix.inputs["A"])
    tree.links.new(first.outputs[0], mix.inputs["B"])
    for target in (output.inputs[0], viewer.inputs[0], files.inputs[0]):
        tree.links.new(mix.outputs["Result"], target)
    scene.compositing_node_group = tree
    scene.frame_set(1)

    area = max(window.screen.areas, key=lambda a: a.width * a.height)
    area.type = 'NODE_EDITOR'
    area.ui_type = 'CompositorNodeTree'
    space = area.spaces.active
    space.node_tree = tree
    space.show_backdrop = True   # The backdrop needs the Viewer: the interactive compositor runs for it.
    return tree


def viewer_colour():
    image = bpy.data.images.get("Viewer Node")
    if image is None or image.size[0] == 0:
        return None
    pixels = image.pixels[:]
    return tuple(pixels[:4]) if pixels else None


def render_part(found, colour):
    """The render's share of an interactive result, given the colour mixed over it."""
    return tuple((found[i] - FACTOR * colour[i]) / (1.0 - FACTOR) for i in range(3))


def wait_for_viewer(label, before=None):
    """Run the event loop (a timer generator) until the interactive compositor has settled on a Viewer result unlike
    ``before`` (the same value over three polls with no compositor job running); return it."""
    deadline, last, steady = time.monotonic() + WAIT_S, None, 0
    while time.monotonic() < deadline:
        found = viewer_colour()
        settled = not bpy.app.is_job_running('COMPOSITE') and found is not None and not near(found, before)
        steady = steady + 1 if settled and near(found, last) else 0
        if steady >= 3:
            break
        last = found
        yield 0.2
    found = viewer_colour()
    REPORT["facts"][label] = found
    check(label, found is not None and steady >= 3, stop=False)
    return found


def read_pixel(path):
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        return tuple(image.pixels[:4])
    finally:
        bpy.data.images.remove(image)


def final_render(label, frames, animation):
    """A blocking final render of ``frames`` written as EXR: per frame, the Composite output and the File Output file
    must be the current tree over the current render, and not the cached frame. Nothing in the tree changes here (an
    edit to the tree empties the cache, and the cached frames must stay)."""
    REPORT["phase"] = "final render " + label
    window = bpy.context.window_manager.windows[0]
    scene = window.scene
    folder = OUT / ("final_" + label)
    shutil.rmtree(folder, ignore_errors=True)
    shutil.rmtree(OUT / "file_output", ignore_errors=True)
    scene.render.filepath = str(folder / "composite_####")
    if animation:
        scene.frame_start, scene.frame_end = frames[0], frames[-1]
    try:
        with bpy.context.temp_override(window=window):   # The new scene's window.
            bpy.ops.render.render(animation=animation, write_still=not animation)
    except RuntimeError as error:   # No Composite output to write is a failed check, not a crash.
        REPORT["facts"][label + "_render_error"] = str(error)
    viewer = viewer_colour()   # Recorded only (see the module docstring).
    files = sorted((OUT / "file_output").glob("*")) if (OUT / "file_output").exists() else []
    composites = sorted(folder.glob("composite_*.exr"))
    facts = REPORT["facts"].setdefault(label, {"viewer_after": viewer, "file_output": [p.name for p in files],
                                               "composite": [p.name for p in composites]})
    for frame in frames:
        tag = "%04d" % frame
        composite_paths = [p for p in composites if p.stem.endswith(tag)] if animation else composites
        file_paths = [p for p in files if p.stem.endswith(tag)] if animation else files
        composite = read_pixel(composite_paths[0]) if composite_paths else None
        file_pixel = read_pixel(file_paths[0]) if file_paths else None
        facts["frame_%d" % frame] = {"composite": composite, "file_output_pixel": file_pixel,
                                     "expected": expected(frame), "cached": CACHED.get(frame)}
        name = "%s_frame_%d_" % (label, frame)
        check(name + "composite_is_the_current_tree", near(composite, expected(frame)), stop=False)
        check(name + "composite_is_not_the_cached_frame",
              composite is not None and not near(composite, CACHED.get(frame)), stop=False)
        check(name + "file_output_is_the_current_tree", near(file_pixel, expected(frame)), stop=False)


def steps():
    tree = build()
    REPORT["phase"] = "interactive first"
    first = yield from wait_for_viewer("interactive_first_tree_frame_1")

    REPORT["phase"] = "tree changed"
    tree.links.new(tree.nodes["Second"].outputs[0], tree.nodes["Cache Mix"].inputs["B"])
    CACHED[1] = yield from wait_for_viewer("interactive_changed_tree_frame_1", before=first)
    # Both results are their colour over the same render: the compositor really ran the mix each time.
    check("interactive_results_mix_the_same_render",
          first is not None and CACHED[1] is not None
          and near(render_part(first, FIRST[1]), render_part(CACHED[1], SECOND[1])), stop=False)

    REPORT["phase"] = "frame 2"
    window = bpy.context.window_manager.windows[0]
    window.scene.frame_set(2)   # Frame 1 stays cached; the Viewer now holds frame 2.
    CACHED[2] = yield from wait_for_viewer("interactive_changed_tree_frame_2", before=CACHED[1])
    check("interactive_frame_2_mixes_the_same_render",
          CACHED[2] is not None and CACHED[1] is not None
          and near(render_part(CACHED[2], SECOND[2]), render_part(CACHED[1], SECOND[1])), stop=False)

    REPORT["phase"] = "render changed"
    window.scene.world.color = WORLD   # Not a tree edit: the cached frames stay, but no longer match a render.
    REPORT["facts"]["expected"] = {frame: expected(frame) for frame in (1, 2)}
    check("cached_frames_differ_from_the_current_render",
          all(not near(CACHED[frame], expected(frame)) for frame in (1, 2)), stop=False)
    yield 0.5

    final_render("still", (2,), animation=False)   # F12's path on the current frame.
    final_render("animation_1", (1,), animation=True)   # Frame 1 alone, while the window shows frame 2.
    final_render("animation_1_2", (1, 2), animation=True)


def run(stepper=steps()):
    try:
        bpy.context.preferences.view.show_splash = False
        bpy.context.preferences.use_preferences_save = False
        delay = next(stepper)
        return delay
    except StopIteration:
        REPORT["phase"] = "complete"
        REPORT["success"] = all(REPORT["checks"].values())
    except Exception:   # noqa: BLE001
        REPORT["error"] = traceback.format_exc()
        print(REPORT["error"], flush=True)
    (OUT / "compositor-final-render-cache.json").write_text(json.dumps(REPORT, indent=2, default=str))
    print("COMPOSITOR_FINAL_RENDER_CACHE_DONE", REPORT["success"], REPORT["phase"], flush=True)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(run, first_interval=1.0)
