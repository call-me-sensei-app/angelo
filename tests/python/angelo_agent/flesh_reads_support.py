# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared fixtures of the Flesh collider-input background suites (``test_blender_flesh_reads``,
``test_blender_flesh_inputs``): one report per suite process, a factory scene with a body and a collider collection,
typed programs through the native route, and a preview accepted and then committed after a mutation."""

import json
import os
import tempfile
import traceback
from contextlib import contextmanager
from functools import partial
from pathlib import Path

import bpy
import bmesh
import numpy as np

report = {"checks": {}, "observed": {}, "binary": bpy.app.binary_path, "success": False}
checks, observed = report["checks"], report["observed"]


def check(name, value, detail=None):
    checks[name] = bool(value)
    if detail is not None:
        observed[name] = detail


def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    import addon_utils
    addon_utils.enable("angelo_agent", default_set=True)


def mesh_object(collection, name, build):
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    build(bm)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    return obj


def sphere(collection, name, radius, segments=32, rings=16):
    return mesh_object(collection, name, lambda bm: bmesh.ops.create_uvsphere(
        bm, u_segments=segments, v_segments=rings, radius=radius))


def grid(collection, name, size=0.4, cuts=8):
    return mesh_object(collection, name, lambda bm: bmesh.ops.create_grid(
        bm, x_segments=cuts, y_segments=cuts, size=size))


def world_triangles(obj, depsgraph=None):
    depsgraph = depsgraph or bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    mesh.calc_loop_triangles()
    co = np.empty(len(mesh.vertices) * 3)
    mesh.vertices.foreach_get("co", co)
    tris = np.empty(len(mesh.loop_triangles) * 3, dtype=np.int64)
    mesh.loop_triangles.foreach_get("vertices", tris)
    matrix = np.array(evaluated.matrix_world)
    evaluated.to_mesh_clear()
    co = co.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]
    return co[tris.reshape(-1, 3)]


def settle(job):
    for _ in range(200):
        result = job.poll()
        if result.get("ready_to_commit") or result.get("final"):
            return result
    raise AssertionError("Native Flesh program did not settle")


def flesh_operation(target, kind="modifier_add", *, name="Flesh", **settings):
    key = "name" if kind == "modifier_add" else "modifier"
    return {"kind": kind, "target": target, "parameters": {"type": "FLESH", key: name, "settings": settings}}


@contextmanager
def typed_programs(window, body, reads=()):
    from angelo_agent import native_programs as native
    from program_qa_helpers import args_for, commit_operator

    def begin(*operations, mode="APPLY", write=None):
        program = args_for(window, list(operations), writes=[body] if write is None else [], reads=reads, mode=mode)
        if write is not None:
            program["write_set"] = [write]
        job = native.begin(window, "angelo_scene_program", program)
        return job, settle(job)

    def commit(job):
        status = bpy.ops.angelo.program_qa_commit("EXEC_DEFAULT", True, program_id=job.id)
        observed[job.id] = {key: job.result.get(key) for key in ("status", "error_code", "error")}
        return status

    commit_type = commit_operator(report)
    bpy.utils.register_class(commit_type)
    try:
        yield begin, commit
    finally:
        native.cleanup_all()
        bpy.utils.unregister_class(commit_type)


def scene_with_body():
    reset()
    from angelo_agent import scene_queries as queries
    window = bpy.context.window
    live = window.scene.collection
    body = sphere(live, "Body", 1.0, segments=48, rings=24)
    contact = bpy.data.collections.new("Contact")
    live.children.link(contact)
    return window, live, body, contact, partial(flesh_operation, queries.object_handle(body))


def stale_after(window, begin, commit, operation, mutate):
    """Preview ``operation``, accept it, ``mutate`` the scene, commit: the commit's status and error code."""
    from angelo_agent import native_programs as native
    _, preview = begin(operation, mode="PREVIEW")
    if preview.get("status") != "preview":
        return ["no preview", preview.get("error_code"), preview.get("error")]
    accept = native.begin(window, "angelo_accept_preview", {"preview_id": preview["preview_id"]})
    ready = settle(accept)
    if not ready.get("ready_to_commit"):
        return ["not ready", ready.get("error_code"), ready.get("error")]
    mutate()
    window.view_layer.update()
    return [sorted(commit(accept)), accept.result.get("error_code")]



def run(name, token, cases):
    """Run each case (a failure is its own check), write ``results.json`` and print ``token`` and the verdict."""
    out = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), name))
    out.mkdir(parents=True, exist_ok=True)
    try:
        for case in cases:
            try:
                case()
            except Exception:
                check(case.__name__ + "_ran", False, traceback.format_exc())
        report["success"] = bool(checks) and all(checks.values())
    except Exception:
        report["error"] = traceback.format_exc()
    (out / "results.json").write_text(json.dumps(report, indent=1))
    print(token, json.dumps({"success": report["success"], "failed": [k for k, v in checks.items() if not v],
                             "error": report.get("error")}), flush=True)
