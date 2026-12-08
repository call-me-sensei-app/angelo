# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Detail Kit evidence suites' helpers (test_blender_detail_evidence.py, test_blender_detail_evidence_cases.py):
the report and its checks, a clean file, primitives, selection overrides and world-shape comparison. Imported after
the suite has set its environment. Split from the suites for the repo's 500 lines."""

import json

import bpy
import numpy as np

from angelo_agent import detail_frame, detail_frame_life, detail_system, program_undo, scene_changes

REPORT = {"phase": "start", "success": False, "checks": {}, "details": {}}
RAISED = {"raise_chance": 1.0, "recess_chance": 0.0, "panel_size": 0.5, "greeble_chance": 0.0}


def check(name, passed, detail=""):
    REPORT["checks"][name] = bool(passed)
    REPORT["details"][name] = str(detail)


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    program_undo.keep_background_document()
    bpy.context.preferences.edit.use_global_undo = True


def world_points(obj):
    source = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = source.to_mesh()
    try:
        return detail_system._world_points(mesh, obj.matrix_world), len(mesh.polygons)
    finally:
        source.to_mesh_clear()


def same_world(before, after, tolerance=1e-5):
    """The same evaluated faces at the same world points, within ``tolerance`` of the shape's own extent (never of
    its distance from the origin)."""
    if before[1] != after[1] or before[0].shape != after[0].shape:
        return False
    extent = float(np.ptp(before[0], axis=0).max()) if len(before[0]) else 0.0
    return float(np.abs(before[0] - after[0]).max()) <= tolerance * max(extent, 1e-3)


def described(before, after):
    if before[0].shape != after[0].shape:
        return "%d -> %d faces" % (before[1], after[1])
    return "%d -> %d faces, max move %.6g" % (before[1], after[1], float(np.abs(before[0] - after[0]).max()))


def selected(*objects):
    return bpy.context.temp_override(active_object=objects[0], object=objects[0], selected_objects=list(objects),
                                     selected_editable_objects=list(objects))


def window():
    return bpy.context.temp_override(window=bpy.context.window_manager.windows[0])


def step(action):
    with window():
        result = action()
    bpy.context.view_layer.update()
    return result


def axes_are(obj, mods):
    world = np.array(obj.matrix_world)[:3, :3]
    return bool(mods) and all(np.allclose(detail_frame._axes(mod), world, atol=1e-6) for mod in mods)


def acknowledged(obj):
    """Read raw, not through the production reader: a version-2 record whose observation is the live object (its
    mesh, count and every sampled position exactly, and the kept matrix its own) holding exactly the live panels
    modifiers, each with its live axes (as floats), none pending and none with an observation of its own."""
    raw = obj.get(detail_frame.SEEN)
    try:
        seen = json.loads(raw) if isinstance(raw, str) else None
    except ValueError:
        return False
    mods = detail_frame.frame_mods(obj)
    if not isinstance(seen, dict) or seen.get("r") != 2 or not mods:
        return False
    mesh = obj.data
    indices = detail_frame.sample_indices(len(mesh.vertices))
    kept = obj.get(detail_frame.BASIS)   # The observation's matrix as moves keep it (the record's own may be older).
    if (seen.get("m") != mesh.name_full or seen.get("n") != len(mesh.vertices)
            or seen.get("v") != [list(mesh.vertices[i].co) for i in indices] or not hasattr(kept, "to_list")
            or not np.allclose(kept.to_list(), np.array(obj.matrix_basis)[:3].ravel(), rtol=0.0, atol=1e-6)):
        return False
    if set(seen.get("mods", {})) != {str(mod.persistent_uid) for mod in mods}:
        return False
    entries = [seen["mods"][str(mod.persistent_uid)] for mod in mods]
    return all(set(entry) == {"a"} and np.array_equal(np.float32(entry["a"]), np.float32(detail_frame._axes(mod)))
               for entry, mod in zip(entries, mods))


def height(obj):
    """The world z extent of the evaluated mesh (on a flat XY holder: the panels' height)."""
    points = world_points(obj)[0]
    return float(np.ptp(points[:, 2])) if len(points) else 0.0


def plane(rotation=(0.0, 0.0, 0.0), location=(0.0, 0.0, 0.0), scale=(1.0, 1.0, 1.0), size=2.0):
    bpy.ops.mesh.primitive_plane_add(size=size, location=location, rotation=rotation)
    obj = bpy.context.active_object
    obj.scale = scale
    bpy.context.view_layer.update()
    return obj


def cube(location=(0.0, 0.0, 0.0), scale=(1.0, 1.0, 1.0), rotation=(0.0, 0.0, 0.0)):
    bpy.ops.mesh.primitive_cube_add(size=2.0, location=location)
    obj = bpy.context.active_object
    obj.scale, obj.rotation_euler = scale, rotation
    bpy.context.view_layer.update()
    return obj


def handler_away(*actions):
    """Run ``actions`` with the frame handler away (each evaluated), then let it check the object once: the evidence
    of every action arrives together, as when a person's modal operation held the check."""
    scene_changes.unwatch(detail_frame_life.on_update)
    try:
        for action in actions:
            action()
            bpy.context.view_layer.update()
    finally:
        scene_changes.watch(detail_frame_life.on_update)


def check_now(*objects):
    for obj in objects:
        obj.update_tag(refresh={"OBJECT", "DATA"})
    bpy.context.view_layer.update()


def apply(obj, **parts):
    with selected(obj):
        bpy.ops.object.transform_apply(**{"location": False, "rotation": False, "scale": False, **parts})
