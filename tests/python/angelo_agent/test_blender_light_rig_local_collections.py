# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Light Rig's rollback keeps each view layer's state with Local Collections on (doc/angelo/light_tools.rst,
"Light Rig"; reviews 25 to 29 of the 2.2.0 ownership audit, on 21f66f24c58 to 0d2d14241ec).

With a 3D View's Local Collections on, taking a light out of its last collection syncs the view layer at once and
drops its Base; putting the link back makes a new one, with the eye, the selection, the Local View membership and the
layer's active object lost; turning a light off in viewports drops its selection the same way, in every scene that
holds it. Here a key and a fill are rigged in a scene with two view layers, the 3D View isolating the subject in Local
View: in the window's layer the key's eye is off, it is the active object and the fill and a practical lamp are
selected; in the second, the key is selected and the fill is not. The lamp is also in a second scene, selected there,
and a scene and lamp linked from another file are in the rig's scene too, that lamp selected in its own scene; a Solo
record whose solo light has left the scene still holds both lamps as off. A Spot rig fails making its second light,
after the second layer was read (synced) mid-rig, as a handler or another editor would: every scene's layers (eye,
selection, active object), the Local View and the lamps are as they were before the rig, and a copy saved then has
them too (read back by a background Blender; a linked scene's layers are the library's there). Background builds can't turn Local
Collections or Local View on (3D View settings), so this needs a window.

Factory-startup GUI, isolated state; no provider, account, network or paid call. Run through
``run_native_suites.py --gui --include test_blender_light_rig_local_collections``;
``light-rig-local-collections.json`` has ``success`` and ``phase == "complete"``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import subprocess
import tempfile
import traceback
from pathlib import Path

import addon_utils
import bpy

import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-light-rig-local-collections-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("ANGELO_STATE_DIR", str(OUT / "state"))
REPORT = OUT / "light-rig-local-collections.json"
state = {"phase": "startup", "checks": {}, "details": {}}


def finish():
    state["success"] = state["phase"] == "complete" and bool(state["checks"]) and all(state["checks"].values())
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_LIGHT_RIG_LOCAL_COLLECTIONS", json.dumps(state, default=str), flush=True)
    bpy.ops.wm.quit_blender()


def _view3d():
    window = bpy.context.window_manager.windows[0]
    area = next((area for area in window.screen.areas if area.type == "VIEW_3D"), None)
    return window, area


def _isolate(window, area, layer, obj):
    """The 3D View in Local View with ``obj`` alone, as View > Local View > Toggle Local View does."""
    for other in layer.objects:
        other.select_set(other == obj, view_layer=layer)
    region = next(region for region in area.regions if region.type == "WINDOW")
    with bpy.context.temp_override(window=window, area=area, region=region):
        bpy.ops.view3d.localview(frame_selected=False)


SNAPSHOT = """
import bpy


def snapshot(names):
    \"\"\"Every scene's view layers (active object; which of ``names`` are selected, hidden), which of ``names`` are
    off in viewports, and which are in each 3D View's Local View; read after an evaluation, which syncs the bases.\"\"\"
    bpy.context.evaluated_depsgraph_get()
    objects = [bpy.data.objects[n] for n in names]
    views = [space for screen in bpy.data.screens for area in screen.areas for space in area.spaces
             if space.type == "VIEW_3D" and space.local_view is not None]
    layers = {"%s/%s" % (scene.name, layer.name): {
                  "active": layer.objects.active.name if layer.objects.active else None,
                  "selected": sorted(o.name for o in objects if o.select_get(view_layer=layer)),
                  "hidden": sorted(o.name for o in objects if o.hide_get(view_layer=layer))}
              for scene in bpy.data.scenes for layer in scene.view_layers}
    linked = {"%s/%s" % (scene.name, layer.name) for scene in bpy.data.scenes if scene.library
              for layer in scene.view_layers}   # Kept in memory only: a saved file reads the library's own.
    return {"layers": {key: value for key, value in layers.items() if key not in linked},
            "linked_layers": {key: value for key, value in layers.items() if key in linked},
            "off": sorted(o.name for o in objects if o.hide_viewport),
            "local_view": [sorted(o.name for o in objects if o.local_view_get(space)) for space in views]}
"""
READ_BACK = SNAPSHOT + """
import json, sys
print("ANGELO_READ_BACK " + json.dumps(snapshot(sys.argv[sys.argv.index("--") + 1:])))
"""
_shared = {}
exec(SNAPSHOT, _shared)   # The live checks read with the very code the saved copy is read with.
snapshot = _shared["snapshot"]


def _saved(names):
    """``snapshot``, read from a copy of the file saved now, by a background Blender."""
    path = OUT / "light-rig-local-collections.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(path), copy=True)
    done = subprocess.run([bpy.app.binary_path, "--background", "--factory-startup", str(path), "--python-expr",
                           READ_BACK, "--", *names], capture_output=True, text=True, timeout=120)
    line = next((ln for ln in done.stdout.splitlines() if ln.startswith("ANGELO_READ_BACK ")), None)
    return json.loads(line.split(" ", 1)[1]) if line else {"error": done.stderr[-400:]}


def _linked_lamp(scene):
    """A scene and a practical lamp from another file (linked, as a set dresser's library would be), the lamp's
    collection also in ``scene``. Returns (linked scene, linked lamp)."""
    path = OUT / "light-rig-lamp-library.blend"
    lib_scene = bpy.data.scenes.new("Library Stage")
    lib_collection = bpy.data.collections.new("Library Lamp")
    lib_scene.collection.children.link(lib_collection)
    lib_light = bpy.data.lights.new("Library Practical", "POINT")
    lib_lamp = bpy.data.objects.new("Library Practical", lib_light)
    lib_collection.objects.link(lib_lamp)
    bpy.data.libraries.write(str(path), {lib_scene}, fake_user=True)
    bpy.data.scenes.remove(lib_scene)
    bpy.data.collections.remove(lib_collection)
    bpy.data.objects.remove(lib_lamp)
    bpy.data.lights.remove(lib_light)
    with bpy.data.libraries.load(str(path), link=True) as (_source, target):
        target.scenes = ["Library Stage"]
    linked_scene = next(s for s in bpy.data.scenes if s.library is not None)
    linked_collection = next(c for c in bpy.data.collections if c.library is not None and c.name == "Library Lamp")
    scene.collection.children.link(linked_collection)
    return linked_scene, next(o for o in bpy.data.objects if o.library is not None)


def run():
    from angelo_agent import light_system
    scene = bpy.context.scene
    layer = bpy.context.view_layer
    window, area = _view3d()
    if area is None:
        raise AssertionError("no 3D View in the window")
    space = area.spaces.active
    space.use_local_collections = True
    mesh = bpy.data.meshes.new("Statue")
    mesh.from_pydata([(-0.5, -0.5, 0.0), (0.5, -0.5, 0.0), (0.5, 0.5, 0.0), (-0.5, 0.5, 0.0), (0.0, 0.0, 1.0)], [],
                     [(0, 1, 2, 3), (0, 1, 4), (1, 2, 4), (2, 3, 4), (3, 0, 4)])
    statue = bpy.data.objects.new("Statue", mesh)
    scene.collection.objects.link(statue)
    layer.update()
    light_system.rig(scene, [("KEY", "RIGHT"), ("FILL", "LEFT")], [statue], (0.0, -8.0, 1.0), light_type="AREA")
    key = next(o for o in scene.objects if o.get(light_system.ROLE) == "KEY/RIGHT")
    lights = bpy.data.collections.new("Lights")   # The key in a collection of its own: its only link.
    scene.collection.children.link(lights)
    scene.collection.objects.unlink(key)
    lights.objects.link(key)
    fill = next(o for o in scene.objects if o.get(light_system.ROLE) == "FILL/LEFT")
    lamp = bpy.data.objects.new("Practical", bpy.data.lights.new("Practical", "POINT"))   # Not one of the rig's.
    scene.collection.objects.link(lamp)
    gone = bpy.data.objects.new("Gone Solo", bpy.data.lights.new("Gone Solo", "SPOT"))   # Solo, then left the scene.
    stage = bpy.data.scenes.new("Stage")   # The lamp is in a second scene too, through a collection of its own.
    shared = bpy.data.collections.new("Shared Lamp")
    stage.collection.children.link(shared)
    shared.objects.link(lamp)
    linked_stage, linked_lamp = _linked_lamp(scene)
    scene[light_system.SOLO] = {"light": gone, "lights": [
        {"object": held, "hide_render": False, "hide_viewport": True} for held in (lamp, linked_lamp)]}
    second = scene.view_layers.new("Second")
    layer.update()
    second.update()
    _isolate(window, area, layer, statue)
    key.hide_set(True, view_layer=layer)
    layer.objects.active = key
    # A re-made Base takes its selection from one object-wide flag, which the last select_set sets: the key's is set
    # last in this layer and the fill's last in the second, so each layer has one light a re-made Base would get wrong.
    stage_layer = stage.view_layers[0]
    for obj, steps in ((key, ((second, True), (layer, False))), (fill, ((layer, True), (second, False))),
                       (statue, ((layer, False), (second, False))),
                       (lamp, ((second, False), (stage_layer, True), (layer, True))),
                       (linked_lamp, ((second, False), (linked_stage.view_layers[0], True), (layer, False)))):
        for view_layer, selected in steps:
            obj.select_set(selected, view_layer=view_layer)
    picked = lambda view_layer: sorted(o.name for o in (key, fill) if o.select_get(view_layer=view_layer))  # noqa: E731
    names = sorted((key.name, fill.name, statue.name, lamp.name, linked_lamp.name))
    before = snapshot(names)
    state["details"]["before"] = {"eye_hidden": key.hide_get(view_layer=layer), "active": layer.objects.active.name,
                                  "selected": picked(layer), "selected_second": picked(second), **before}
    made, calls = light_system.new_light, []

    def second_fails(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            second.objects.active   # noqa: B018  Synced mid-rig, as a handler's or another editor's read would.
            raise RuntimeError("test: no second light")
        return made(*args, **kwargs)

    light_system.new_light = second_fails
    try:
        light_system.rig(scene, [("KEY", "RIGHT"), ("FILL", "LEFT")], [statue], (0.0, -8.0, 1.0), light_type="SPOT")
        raised = False
    except RuntimeError:
        raised = True
    finally:
        light_system.new_light = made
    layer.update()
    active = layer.objects.active
    state["details"]["after"] = {"raised": raised, "calls": len(calls), "eye_hidden": key.hide_get(view_layer=layer),
                                 "active": active.name if active else None,
                                 "in_lights": any(o == key for o in lights.objects),
                                 "selected": picked(layer), "selected_second": picked(second)}
    state["checks"]["failed_rig_raised"] = raised and len(calls) == 2
    state["checks"]["key_back_in_its_collection"] = any(o == key for o in lights.objects)
    state["checks"]["key_eye_still_off"] = key.hide_get(view_layer=layer)
    state["checks"]["key_still_active"] = active == key
    state["checks"]["selection_kept"] = picked(layer) == state["details"]["before"]["selected"] == [fill.name]
    state["checks"]["second_layer_selection_kept"] = (
        picked(second) == state["details"]["before"]["selected_second"] == [key.name])
    after, saved = snapshot(names), _saved(names)
    state["details"]["after_full"], state["details"]["saved"] = after, saved
    state["checks"]["local_view_still_the_subject_alone"] = after["local_view"] == before["local_view"] == [
        [statue.name]]
    state["checks"]["lamp_on_and_selected_in_both_scenes"] = (
        not lamp.hide_viewport and lamp.select_get(view_layer=layer) and lamp.select_get(view_layer=stage_layer))
    state["checks"]["linked_scene_selection_kept"] = linked_lamp.select_get(view_layer=linked_stage.view_layers[0])
    state["checks"]["every_layer_as_before"] = after == before
    state["checks"]["saved_file_as_before"] = {k: v for k, v in saved.items() if k != "linked_layers"} == {
        k: v for k, v in before.items() if k != "linked_layers"}


def tick():
    try:
        run()
        state["phase"] = "complete"
    except Exception as error:   # noqa: BLE001 - the report says why.
        state.update(error=repr(error), traceback=traceback.format_exc())
    finish()
    return None


addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.app.timers.register(qa_boot.gated(tick), first_interval=0.5)
