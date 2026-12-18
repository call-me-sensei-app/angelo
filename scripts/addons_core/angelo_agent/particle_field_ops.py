# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Universal-Field-Driven Particle System with gravity, drag, BVH collider bounce & instancing (v3.0.0)."""

import math
import random
import time

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

from .action_budget import _update_stage
from .mograph_fields_ops import evaluate_field_stack


def _resolve_obj(context, scene, ref):
    if not ref:
        return None
    objs = getattr(context, "objects", {})
    aliases = getattr(context, "aliases", {})
    return objs.get(ref) or aliases.get(ref) or scene.objects.get(ref)


def _sim_field_particles(p, emitter, colliders, context, scene):
    t0 = time.perf_counter()
    n_p = int(p["particle_count"])
    n_frames = int(p["frames"])
    life = max(2, int(p["lifetime_frames"]))
    speed0 = float(p["initial_speed"])
    grav = np.array([0.0, 0.0, float(p["gravity_z"])], dtype=np.float64)
    drag = float(p["drag"])
    fields = list(p.get("fields") or ())
    rng = np.random.default_rng(int(p["seed"]))

    if emitter is not None and emitter.type == "MESH" and len(emitter.data.vertices):
        ev = np.array([tuple(emitter.matrix_world @ v.co) for v in emitter.data.vertices], dtype=np.float64)
        idx = rng.integers(0, len(ev), size=n_p)
        pos = ev[idx] + rng.normal(0.0, 0.02, size=(n_p, 3))
    else:
        pos = rng.normal(0.0, 0.2, size=(n_p, 3))
        pos[:, 2] = np.abs(pos[:, 2]) + 0.5

    dirs = rng.normal(0.0, 1.0, size=(n_p, 3))
    dirs[:, 2] = np.abs(dirs[:, 2]) + 0.35
    dirs /= np.maximum(1e-6, np.linalg.norm(dirs, axis=1, keepdims=True))
    vel = dirs * speed0
    ages = np.zeros(n_p, dtype=np.float32)

    col_bvhs = []
    for co in colliders:
        bm = bmesh.new()
        bm.from_mesh(co.data)
        bmesh.ops.transform(bm, matrix=co.matrix_world, verts=bm.verts)
        col_bvhs.append(BVHTree.FromBMesh(bm))
        bm.free()

    dt = 1.0 / max(1.0, float(getattr(scene.render, "fps", 24)))
    drag_decay = math.exp(-max(0.0, drag) * dt)
    bounces = 0
    f_weights = np.zeros(n_p, dtype=np.float32)
    eps = 0.05

    for f in range(1, n_frames + 1):
        force = np.broadcast_to(grav, (n_p, 3)).copy()
        if fields:
            pos32 = pos.astype(np.float32)
            fw = evaluate_field_stack(pos32, fields, frame=f, context=context, scene=scene)
            f_weights = fw
            # True finite-difference Universal Field gradient force F = k * grad(fw)
            grad = np.zeros((n_p, 3), dtype=np.float64)
            for ax in range(3):
                off = np.zeros((1, 3), dtype=np.float32)
                off[0, ax] = eps
                fp = evaluate_field_stack(pos32 + off, fields, frame=f, context=context, scene=scene)
                fm = evaluate_field_stack(pos32 - off, fields, frame=f, context=context, scene=scene)
                grad[:, ax] = (fp.astype(np.float64) - fm.astype(np.float64)) / (2.0 * eps)
            force += grad * 12.0
        old_pos = pos.copy()
        vel = vel * drag_decay + force * dt
        pos += vel * dt
        ages = np.minimum(1.0, ages + (1.0 / float(life)))

        # Ground & swept segment-BVH collider bounce (prevents high-speed tunneling!)
        hit_g = pos[:, 2] < 0.0
        if np.any(hit_g):
            pos[hit_g, 2] = 0.0
            vel[hit_g, 2] = np.abs(vel[hit_g, 2]) * 0.45
            vel[hit_g, :2] *= 0.85
            bounces += int(np.sum(hit_g))
        for bvh in col_bvhs:
            for i in range(n_p):
                step_v = pos[i] - old_pos[i]
                step_len = float(np.linalg.norm(step_v))
                swept_hit = False
                if step_len > 1e-6:
                    rdir = Vector(step_v / step_len)
                    loc, nrm, _fi, dist = bvh.ray_cast(Vector(old_pos[i]), rdir, step_len + 0.06)
                    if loc is not None:
                        n_np = np.array(nrm, dtype=np.float64)
                        if float(np.dot(step_v, n_np)) > 0.0:
                            n_np = -n_np
                        vn = float(np.dot(vel[i], n_np))
                        if vn < 0.0:
                            vel[i] -= 1.45 * vn * n_np
                        pos[i] = np.array(loc, dtype=np.float64) + n_np * 0.065
                        bounces += 1
                        swept_hit = True
                if not swept_hit:
                    loc, nrm, _fi, dist = bvh.find_nearest(Vector(pos[i]))
                    if loc is not None and dist < 0.06:
                        n_np = np.array(nrm, dtype=np.float64)
                        vn = float(np.dot(vel[i], n_np))
                        if vn < 0.0:
                            vel[i] -= 1.45 * vn * n_np
                            pos[i] = np.array(loc, dtype=np.float64) + n_np * 0.065
                            bounces += 1

    return {
        "pts": pos.tolist(), "ages": ages.tolist(), "field_weights": f_weights.tolist(),
        "bounces": bounces, "mean_z": round(float(pos[:, 2].mean()), 4),
        "sim_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def materialize_field_particles(scene, name, res, inst_obj=None):
    mesh = bpy.data.meshes.new(f"{name}_Pts")
    mesh.from_pydata(res["pts"], [], [])
    mesh.update()
    if res["pts"]:
        a_age = mesh.attributes.new("age", "FLOAT", "POINT")
        a_age.data.foreach_set("value", np.array(res["ages"], dtype=np.float32))
        a_fw = mesh.attributes.new("angelo_field_weight", "FLOAT", "POINT")
        a_fw.data.foreach_set("value", np.array(res["field_weights"], dtype=np.float32))
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    if inst_obj is not None:
        ng = bpy.data.node_groups.new(f"{name}_InstGN", "GeometryNodeTree")
        ng.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        ni, no = ng.nodes.new("NodeGroupInput"), ng.nodes.new("NodeGroupOutput")
        oi = ng.nodes.new("GeometryNodeObjectInfo")
        oi.inputs["Object"].default_value = inst_obj
        iop = ng.nodes.new("GeometryNodeInstanceOnPoints")
        ng.links.new(ni.outputs["Geometry"], iop.inputs["Points"])
        ng.links.new(oi.outputs["Geometry"], iop.inputs["Instance"])
        ng.links.new(iop.outputs["Instances"], no.inputs["Geometry"])
        mod = obj.modifiers.new("Angelo_ParticleInstancer", "NODES")
        mod.node_group = ng
    return obj


def apply_field_particle_sim(context, operation):
    """Run Universal-Field-driven particle simulation and materialize point cloud / instanced object."""
    p = operation["parameters"]
    scene = context.scene
    em = _resolve_obj(context, scene, p.get("emitter_object"))
    inst = _resolve_obj(context, scene, p.get("instance_object"))
    cols = [o for h in p.get("collider_objects", ()) if (o := _resolve_obj(context, scene, h)) is not None and o.type == "MESH"]
    res = _sim_field_particles(p, em, cols, context, scene)
    if hasattr(context, "track_id") and hasattr(context, "extras"):
        context.extras.setdefault("v300_particle_builds", []).append({
            "name": p["system_name"], "res": res, "inst_ref": p.get("instance_object"),
        })
    else:
        materialize_field_particles(scene, p["system_name"], res, inst_obj=inst)
    _update_stage(context)
    return {
        "system_name": p["system_name"], "particle_count": len(res["pts"]),
        "bounces": res["bounces"], "mean_z": res["mean_z"], "sim_ms": res["sim_ms"],
    }
