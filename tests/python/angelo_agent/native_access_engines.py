# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""test_blender_native_access's render-engine lifecycle cases (bpy_angelo_guard_confine_render.cc, the backends'
session and engine records):

* A Hydra engine whose Python class has no weak-reference slot renders (its engine record never needs one).
* A class registered outside any script and unregistered again is freed: the confinement keeps nothing of it.
* Cycles' standalone merge, run by its own operator, still writes its file outside a script, and is refused (nothing
  written) from a confined one.
"""

import gc
import sys
import weakref

import addon_utils
import bpy


def slotted_hydra(check, skip, built, printed, forget_render):
    """A Hydra render engine class with slots and no ``__weakref__`` (``WITH_PYTHON_SAFETY`` off: the RNA base has
    none either) renders, outside any script; its engine is destroyed once, when Blender frees the render engine."""
    if not (built("usd") and "_bpy_hydra" in sys.builtin_module_names):
        skip("slotted_hydra_render", "built without Hydra")
        return
    if addon_utils.enable("hydra_storm", default_set=False, persistent=False) is None:
        check("slotted_hydra_storm_enabled", False)
        return
    import _bpy_hydra
    from hydra_storm.engine import StormHydraRenderEngine
    slotted = type("AngeloSlottedHydra", (bpy.types.HydraRenderEngine,), {
        "__slots__": ("engine_ptr",),
        "bl_idname": "ANGELO_SLOTTED_HYDRA", "bl_label": "Slotted Hydra",
        "bl_use_gpu_context": True, "bl_delegate_id": "HdStormRendererPlugin",
        "get_render_settings": StormHydraRenderEngine.get_render_settings,
        "update_render_passes": StormHydraRenderEngine.update_render_passes})
    scene = bpy.context.scene
    engine_before = scene.render.engine
    bpy.utils.register_class(slotted)
    try:
        scene.render.engine = slotted.bl_idname
        scene.render.resolution_x = scene.render.resolution_y = 16
        forget_render()
        before = _bpy_hydra.engines_destroyed()
        with printed() as text:
            done = bpy.ops.render.render()
        check("slotted_hydra_render", "FINISHED" in done and "Traceback" not in text["text"],
              (done, text["text"][-600:]))
        check("slotted_hydra_one_destruction", _bpy_hydra.engines_destroyed() - before == 1,
              _bpy_hydra.engines_destroyed() - before)
    finally:
        scene.render.engine = engine_before
        bpy.utils.unregister_class(slotted)


def unregistered_class_freed(check):
    """A render engine class registered outside any script, its callback defined in its body with zero-argument
    ``super()`` (a ``__class__`` cell: the function holds its class), is freed once its registration goes: unregistered
    (after registering it twice), or replaced by another class registered under the same id (it renders nothing here:
    only the registrations)."""
    def make(label):
        class AngeloFreedEngine(bpy.types.RenderEngine):
            bl_idname = "ANGELO_FREED_ENGINE"
            bl_label = label

            def render(self, depsgraph):
                return super().render   # Zero-argument super(): this function holds its class.
        return AngeloFreedEngine

    engine = make("Freed")
    bpy.utils.register_class(engine)
    bpy.utils.unregister_class(engine)
    bpy.utils.register_class(engine)   # Again: a second registration of the same class.
    bpy.utils.unregister_class(engine)
    gone = weakref.ref(engine)
    del engine
    gc.collect()
    check("unregistered_engine_class_freed", gone() is None, gone())

    replaced = make("Replaced")
    bpy.utils.register_class(replaced)
    successor = make("Successor")
    bpy.utils.register_class(successor)   # The same id: RNA drops the first class's registration natively.
    gone = weakref.ref(replaced)
    del replaced
    gc.collect()
    check("replaced_engine_class_freed", gone() is None, gone())
    bpy.utils.unregister_class(successor)


MERGE_SETUP = ("scene = bpy.context.scene\n"
               "scene.render.engine = 'CYCLES'\n"
               "scene.render.resolution_x = scene.render.resolution_y = 16\n"
               "scene.cycles.samples = 2\n"
               "scene.cycles.device = 'CPU'\n"
               "scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'\n")   # OpenEXR multilayer.


def cycles_merge(check, skip, built, run, plain):
    """Cycles' merge of two multilayer renders, run by its own operator: outside a script it still writes its file;
    from a confined script Cycles' merge is refused and nothing is written."""
    import _bpy
    if not built("cycles"):
        skip("cycles_merge", "cycles")
        return
    guard = _bpy._angelo_guard
    scene = bpy.context.scene
    settings = scene.render.image_settings
    saved = (scene.render.engine, scene.render.filepath, settings.media_type, settings.file_format)
    inputs = [plain / "merge-a.exr", plain / "merge-b.exr"]
    try:
        exec(MERGE_SETUP, {"bpy": bpy})
        for seed, path in enumerate(inputs):
            scene.cycles.seed = seed
            scene.render.filepath = str(path)
            guard.vouch_path(str(path), False, False)
            try:
                bpy.ops.render.render(write_still=True)
            finally:
                guard.unvouch_path(str(path), True)
        check("cycles_merge_inputs", all(path.is_file() for path in inputs), inputs)
        plain_out = plain / "merged-unconfined.exr"
        guard.vouch_path(str(plain_out), False, False)
        try:
            bpy.ops.cycles.merge_images(input_filepath1=str(inputs[0]), input_filepath2=str(inputs[1]),
                                        output_filepath=str(plain_out))
        finally:
            guard.unvouch_path(str(plain_out), True)
        check("cycles_merge_unconfined", plain_out.is_file() and plain_out.stat().st_size > 0, plain_out)
        # The same operator from a confined script: Cycles' merge itself is refused (it writes through a temporary
        # file beside the path it is given); the operator reports it, and nothing is written.
        confined_out = plain / "merged-confined.exr"
        before = guard.render_internals_refused()
        outcome = run(f"bpy.ops.cycles.merge_images(input_filepath1={str(inputs[0])!r}, "
                      f"input_filepath2={str(inputs[1])!r}, output_filepath={str(confined_out)!r})\n"
                      "result = 'ran'", "cycles merge")
        check("confined_cycles_merge_refused", guard.render_internals_refused() == before + 1 and
              not confined_out.exists() and not any(plain.glob("merged-confined*")),
              (outcome, before, guard.render_internals_refused(), sorted(path.name for path in plain.iterdir())))
    finally:
        scene.render.engine, scene.render.filepath, settings.media_type, settings.file_format = saved
