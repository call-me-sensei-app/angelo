# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Replay with run_native_suites.py --include test_blender_surface_effects [--gui]."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
from pathlib import Path
import time

import bpy
from mathutils import Vector

from angelo_agent import live_windows, surface_effects, surface_effects_ui

OUT = Path(os.environ["ANGELO_QA_DIR"])
report = {"success": False, "measurements": {}}


def window():
    return live_windows.first(bpy.context.window_manager, temporary=False)


def evaluated(obj):
    return obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data


def apply(obj, preset):
    before = len(evaluated(obj).polygons)
    start = time.perf_counter()
    assert bpy.ops.angelo.surface_effect(preset=preset) == {'FINISHED'}
    mesh = evaluated(obj)
    report["measurements"][preset] = {"faces": len(mesh.polygons), "seconds": time.perf_counter() - start}
    mod = surface_effects.effect_for(obj)
    assert mod is not None and not bpy.ops.angelo.surface_effect.poll()
    assert all(link.is_valid for link in mod.node_group.links)
    shader = getattr(mod.properties.inputs, mod.node_group.interface.items_tree["Material"].identifier).value
    assert shader and shader in [mat.original for mat in mesh.materials if mat], (shader, list(mesh.materials))
    assert all(link.is_valid for link in shader.node_tree.links)
    if preset not in surface_effects.COATS:
        assert shader.node_tree.nodes["Surface texture"].inputs["Scale"].default_value > 0
    faces = len(mesh.polygons) - before
    if preset in surface_effects.COATS:
        assert 0 < faces <= surface_effects.MAX_TUFTS * 6, faces
    else:
        assert faces == 0
    return mod


def check_slots():
    bpy.ops.mesh.primitive_cube_add()
    obj = bpy.context.object
    obj.name = "Panel"
    other = obj.copy()
    bpy.context.collection.objects.link(other)
    for name in ("Outside", "Inside"):
        obj.data.materials.append(bpy.data.materials.new(name))
    obj.data.polygons[0].material_index = 1
    obj.data.materials.append(bpy.data.materials.new("Unused"))
    obj.active_material_index = 2
    try:
        bpy.ops.angelo.surface_effect(preset="VELVET")
    except RuntimeError as error:
        assert "material slot" in str(error)
    else:
        raise AssertionError("An unused slot should be refused")
    assert not obj.modifiers
    obj.active_material_index = 1
    bpy.ops.ed.undo_push(message="Original")
    mod = apply(obj, "PLUSH")
    assert len(obj.data.polygons) == 6 and other.data == obj.data and not other.modifiers
    assert obj.active_material.name == "Inside"
    mesh = evaluated(obj)
    assert mesh.materials[0].name == "Outside"
    assert sum(f.material_index == 0 for f in mesh.polygons) == 5
    getattr(mod.properties.inputs, mod.node_group.interface.items_tree["Tufts"].identifier).value = 150
    obj.update_tag()
    assert 6 < len(evaluated(obj).polygons) < 1000
    obj.active_material_index = 0
    apply(obj, "OPAL")
    assert len(obj.modifiers) == 2
    mesh = evaluated(obj)
    assert sum(mesh.materials[f.material_index].name == "Opal" for f in mesh.polygons) == 5
    assert all(m.name in {"Outside", "Inside", "Unused"} for m in other.data.materials)
    bpy.ops.ed.undo_push(message="Coat")
    bpy.ops.ed.undo()
    assert not bpy.data.objects["Panel"].modifiers
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete()


def gallery():
    scene = bpy.context.scene
    for i, (key, label, _) in enumerate(surface_effects_ui.PRESETS):
        x, z = ((i - 0.5) * 2.8, 1.27) if i < 2 else ((i - 3) * 2.56, -1.28)
        bpy.ops.mesh.primitive_uv_sphere_add(segments=64, ring_count=32, location=(x, 0, z))
        obj = bpy.context.object
        obj.name = label
        if key == "SWEPT_FUR":
            for v in obj.data.vertices:
                a, b, c = v.co
                v.co = (a * 0.55 + c * 0.83, b * 0.63, c * 0.88 + 0.15 * math.sin(4 * c))
        bpy.ops.object.shade_smooth()
        mod = apply(obj, key)
        if key == "SWEPT_FUR":
            getattr(mod.properties.inputs, mod.node_group.interface.items_tree["Direction"].identifier).value = (
                0.7, 0.0, 0.71)
            obj.update_tag()
    bpy.ops.object.camera_add(location=(0, -12, 0), rotation=(math.pi / 2, 0, 0))
    scene.camera = bpy.context.object
    scene.camera.data.type = "ORTHO"
    scene.camera.data.ortho_scale = 8.1
    scene.world = bpy.data.worlds.new("Studio")
    scene.world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.034, 0.043, 0.073, 1.0)
    for location, watts, size, color in (
            ((-3, -4, 5), 690, 3.5, (1, 0.91, 0.79)), ((5, -2, 2), 380, 3.0, (0.62, 0.74, 1)),
            ((0, 2, 4), 900, 2, (1, 0.84, 0.77))):
        bpy.ops.object.light_add(type="AREA", location=location)
        lamp = bpy.context.object
        lamp.rotation_euler = (-Vector(location)).to_track_quat('-Z', 'Y').to_euler()
        lamp.data.energy, lamp.data.size, lamp.data.color = watts, size, color
    scene.render.engine = 'BLENDER_EEVEE'
    scene.render.resolution_x, scene.render.resolution_y = 1120, 752
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    scene.render.filepath = "//swatches.png"
    bpy.ops.object.select_all(action="DESELECT")
    bpy.context.view_layer.objects.active = bpy.data.objects["Swept Fur"]
    bpy.context.object.select_set(True)
    for area in live_windows.areas(window()):
        if area.type == 'VIEW_3D':
            area.spaces.active.region_3d.view_perspective = 'CAMERA'
            area.spaces.active.overlay.show_overlays = False
            area.spaces.active.region_3d.view_camera_zoom = 12.0
            shading = area.spaces.active.shading
            shading.type = 'MATERIAL'
            shading.use_scene_lights = True
            shading.use_scene_world = True
        elif area.type == 'PROPERTIES':
            area.spaces.active.context = 'MATERIAL'
    bpy.ops.wm.save_as_mainfile(filepath=str(OUT / "Surface Effects.blend"))
    bpy.ops.render.render(write_still=True)
    assert (OUT / "swatches.png").stat().st_size > 10000
    if bpy.app.background and hasattr(scene, "cycles"):
        scene.render.engine = 'CYCLES'
        scene.cycles.device = 'CPU'
        scene.cycles.samples = 4
        scene.render.resolution_percentage = 50
        scene.render.filepath = "//cycles.png"
        bpy.ops.render.render(write_still=True)
        assert (OUT / "cycles.png").stat().st_size > 10000
        report["cycles"] = True


def main():
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete()
    if not hasattr(bpy.types, "ANGELO_OT_surface_effect"):
        import addon_utils
        from angelo_agent import ensure_deferred_registered, ui
        ui._authentication.start = lambda *args, **kwargs: None
        ui.refresh_connected_models = lambda *args, **kwargs: None
        addon_utils.enable("angelo_agent", default_set=False, persistent=False)
        ensure_deferred_registered()
    assert hasattr(bpy.types, "ANGELO_OT_surface_effect")
    with bpy.context.temp_override(window=window()):
        check_slots()
    with bpy.context.temp_override(window=window()):
        gallery()
    bpy.ops.wm.open_mainfile(filepath=str(OUT / "Surface Effects.blend"))
    fur = bpy.data.objects["Swept Fur"]
    assert surface_effects.effect_for(fur).node_group[surface_effects.PRESET] == "SWEPT_FUR"
    assert len(evaluated(fur).polygons) == report["measurements"]["SWEPT_FUR"]["faces"]
    mod = surface_effects.effect_for(fur)
    direction = getattr(mod.properties.inputs, mod.node_group.interface.items_tree["Direction"].identifier).value
    assert direction[0] > 0.6 and direction[2] > 0.6

    if bpy.app.background:
        finish()
    else:
        bpy.app.timers.register(capture, first_interval=0.6)


def finish():
    report["success"] = True
    (OUT / "surface-effects.json").write_text(json.dumps(report, indent=2), encoding="utf-8")


def capture():
    try:
        with bpy.context.temp_override(window=window()):
            area = live_windows.largest_area(window(), 'PROPERTIES')
            if not area:
                area = live_windows.largest_area(window())
                area.type = 'PROPERTIES'
            bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
            area.spaces.active.context = 'MATERIAL'
            fur = bpy.data.objects["Swept Fur"]
            for name in ("controls", "choices", "realtime"):
                area.tag_redraw()
                bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=3)
                assert area.spaces.active.context == 'MATERIAL'
                bpy.ops.screen.screenshot(filepath=str(OUT / (name + ".png")))
                if name == "controls":
                    bpy.ops.object.modifier_remove(modifier=surface_effects.effect_for(fur).name)
                    assert not fur.modifiers
                elif name == "choices":
                    assert bpy.ops.angelo.realtime_fur() == {'FINISHED'}
                    assert bpy.ops.angelo.remove_realtime_fur.poll()
            assert (OUT / "controls.png").read_bytes() != (OUT / "choices.png").read_bytes()
            finish()
    finally:
        bpy.ops.wm.quit_blender()


main()
