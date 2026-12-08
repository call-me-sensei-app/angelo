# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The decals background suite's helpers (test_blender_decals.py; decals_suite_bake.py): the report and its checks,
a clean file, meshes built with bmesh, placement through ``decal.place`` and the measured facts. Imported after the
suite has set its environment and registered the decal properties. Split from the suite for the repo's 500 lines."""

import bmesh
import bpy
import numpy as np
from mathutils import Matrix

from angelo_agent import decal, decal_props, decal_spec

report = {"checks": {}, "observed": {}, "binary": bpy.app.binary_path, "success": False}


def check(name, condition, **observed):
    report["checks"][name] = bool(condition)
    if observed:
        report["observed"][name] = observed


def fresh():
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for data in (bpy.data.meshes, bpy.data.materials, bpy.data.images):
        for block in list(data):
            if block.users == 0:
                data.remove(block)
    decal.forget()
    decal_props.stale()


def mesh_object(name, build, matrix=None, smooth=False):
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    build(bm)
    bm.to_mesh(mesh)
    bm.free()
    if smooth:
        mesh.shade_smooth()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    if matrix is not None:
        obj.matrix_world = matrix
    bpy.context.view_layer.objects.active = obj
    bpy.context.view_layer.update()
    return obj


def place(host, **parameters):
    spec = decal_spec.validate(parameters)
    made = [obj for obj, _ in decal.place(host, spec)]
    bpy.context.view_layer.update()
    return made


def facts_ok(name, obj, coverage=0.9):
    from angelo_agent import decal_verify
    facts = decal_verify.decal_facts(obj)
    good = (facts["faces"] > 0 and 0.25 <= facts["lift_min"] and facts["lift_max"] <= 2.5
            and facts["normal_error_deg"] <= 2.0 and facts["coverage"] >= coverage)
    check(name, good, **{k: facts[k] for k in ("faces", "lift_min", "lift_max", "normal_error_deg", "coverage")})
    return facts


def host_state(host):
    from angelo_agent import decal_verify
    state = decal_verify.host_facts(host)
    co = np.empty(len(host.data.vertices) * 3)
    host.data.vertices.foreach_get("co", co)
    state["co"] = round(float(np.abs(co).sum()), 9)
    return state


def follows_after_file_open(out):
    """Live refitting survives File > Open: the watch handlers are persistent (Blender drops the others on load), so a
    decal moved in a file just opened is flagged by the depsgraph watch itself and projected again there."""
    fresh()
    plane = mesh_object("Reopened", lambda bm: bmesh.ops.create_grid(bm, x_segments=8, y_segments=8, size=2.0))
    place(plane, decal="arrow", size=[0.6, 0.3])
    path = str(out / "follows_after_open.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True)
    opened = bpy.ops.wm.open_mainfile(filepath=path) == {'FINISHED'}
    installed = {name: function in handlers for name, function, handlers in (
        ("depsgraph_update_post", decal_props._flag, bpy.app.handlers.depsgraph_update_post),
        ("load_post", decal_props._loaded, bpy.app.handlers.load_post),
        ("undo_post", decal_props._undone, bpy.app.handlers.undo_post),
        ("redo_post", decal_props._undone, bpy.app.handlers.redo_post))}
    made = next(o for o in bpy.data.objects if o.angelo_decal.is_decal)
    decal_props._dirty_decals.clear()
    # Across the plane and a little off it: only a projection brings its vertices back down onto the surface.
    made.matrix_world = Matrix.Translation((0.9, 0.2, 0.05)) @ made.matrix_world
    bpy.context.view_layer.update()   # The depsgraph watch flags the moved decal (never the test by hand).
    flagged = made.session_uid in decal_props._dirty_decals
    decal_props._run()
    centre = np.array(made.matrix_world)[:3, 3]
    local = np.empty(len(made.data.vertices) * 3)
    made.data.vertices.foreach_get("co", local)
    world = local.reshape(-1, 3) @ np.array(made.matrix_world)[:3, :3].T + centre
    check("decals_follow_after_file_open", opened and all(installed.values()) and flagged
          and np.allclose(world[:, :2].mean(axis=0), (0.9, 0.2), atol=0.05) and float(np.abs(world[:, 2]).max()) < 0.01,
          installed=installed, flagged=flagged, mean=world[:, :2].mean(axis=0).tolist(),
          height=float(np.abs(world[:, 2]).max()))
