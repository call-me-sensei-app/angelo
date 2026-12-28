# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Universal Fields Stack evaluator + live Geometry Nodes Cloner & Effectors compiler."""

import json
import math

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

from .action_budget import _update_stage
from .action_context import _mesh, _readback
from .mograph_fields_audio import (  # noqa: F401
    _AUDIO_BAND_RANGES,
    _AUDIO_WAV_CACHE,
    _DELAY_STATE,
    _compute_audio_energy,
    _ensure_fields_load_handler,
    _eval_audio_field,
    _field_scene_uid,
    _load_wav_samples,
    _on_fields_load_post,
    _scene_fps,
    _step_delay_field,
    reset_delay_state,
)
from .mograph_fields_gizmo import (
    apply_effector_chain,
    compute_stack_or_pack_points,
    ensure_field_gizmo_handler,
    ensure_live_field_frame_handler,
)
from .v300_path_guard import require_read_path
from . import mesh_buffers

FIELDS_PROP = "angelo_mograph_fields_v1"
CLONER_MOD = "Angelo_Motion_Cloner"


def _track(context, block):
    if context is not None and hasattr(context, "track_id") and block is not None:
        context.track_id(block)
    return block


def _resolve_obj(context, scene, ref):
    if not ref:
        return None
    objs = getattr(context, "objects", {})
    aliases = getattr(context, "aliases", {})
    return objs.get(ref) or aliases.get(ref) or scene.objects.get(ref)


def _eval_single_field(pts_n3, field, frame=1, context=None, scene=None, upstream_w=None, target_name="", meta_out=None):
    ftype = str(field.get("field_type") or "SPHERICAL").upper()
    ctr = np.array(field.get("center", [0.0, 0.0, 0.0]), dtype=np.float32)
    axis = np.array(field.get("axis", [0.0, 0.0, 1.0]), dtype=np.float32)
    alen = float(np.linalg.norm(axis))
    axis = axis / max(1e-6, alen)
    r_in = float(field.get("inner_radius", 0.25))
    r_out = max(r_in + 1e-4, float(field.get("outer_radius", 2.5)))
    n = pts_n3.shape[0]

    if ftype == "LINEAR":
        proj = (pts_n3 - ctr) @ axis
        w = 1.0 - np.clip((proj - (-r_out)) / max(1e-4, 2.0 * r_out), 0.0, 1.0)
    elif ftype == "BOX":
        ext = np.max(np.abs(pts_n3 - ctr), axis=1)
        w = 1.0 - np.clip((ext - r_in) / (r_out - r_in), 0.0, 1.0)
    elif ftype == "NOISE":
        sc = float(field.get("noise_scale", 2.0))
        w = 0.5 + 0.5 * np.sin(pts_n3[:, 0] * sc + 0.7) * np.cos(pts_n3[:, 1] * sc * 1.13) * np.cos(pts_n3[:, 2] * sc * 0.89)
    elif ftype == "AUDIO":
        w, audio_meta = _eval_audio_field(
            pts_n3, field, frame, scene, ctr, r_in, r_out, read_path_fn=require_read_path,
        )
        if meta_out is not None:
            meta_out.setdefault("audio_sources", []).append({
                "field": str(field.get("name") or "Audio"), **audio_meta,
            })
            meta_out["audio_source"] = audio_meta
            if audio_meta.get("warning"):
                meta_out.setdefault("warnings", []).append(audio_meta["warning"])
    elif ftype == "DECAY":
        rate = float(field.get("decay_rate", 0.15))
        w = np.full(n, math.exp(-rate * max(0, int(frame) - 1)), dtype=np.float32)
    elif ftype == "DELAY":
        if upstream_w is not None:
            in_w = upstream_w
        elif field.get("input_weight") is not None:
            in_w = np.full(n, float(field["input_weight"]), dtype=np.float32)
        else:
            d = np.linalg.norm(pts_n3 - ctr, axis=1)
            in_w = 1.0 - np.clip((d - r_in) / (r_out - r_in), 0.0, 1.0)
        w = _step_delay_field(in_w, field, frame=frame, scene=scene, target_name=target_name)
    elif ftype == "FREEZE":
        frz = int(field.get("freeze_frame", 12))
        d = np.linalg.norm(pts_n3 - ctr, axis=1)
        gate = 1.0 if int(frame) >= frz else float(max(0, int(frame))) / max(1.0, float(frz))
        w = (1.0 - np.clip((d - r_in) / (r_out - r_in), 0.0, 1.0)) * gate
    elif ftype == "OBJECT" and field.get("target_object"):
        tgt = _resolve_obj(context, scene, field["target_object"]) if scene else None
        ref_ctr = np.array(tgt.matrix_world.translation, dtype=np.float32) if tgt is not None else ctr
        d = np.linalg.norm(pts_n3 - ref_ctr, axis=1)
        w = 1.0 - np.clip((d - r_in) / (r_out - r_in), 0.0, 1.0)
    elif ftype in {"SPLINE", "SURFACE"} and field.get("target_object"):
        tgt = _resolve_obj(context, scene, field["target_object"]) if scene else None
        if tgt is not None and tgt.type == "MESH":
            # Build world-space BVH so SURFACE field distance honors target object's matrix_world!
            bm = bmesh.new()
            bm.from_mesh(tgt.data)
            bmesh.ops.transform(bm, matrix=tgt.matrix_world, verts=bm.verts)
            bvh = BVHTree.FromBMesh(bm)
            bm.free()
            dists = np.empty(n, dtype=np.float32)
            for idx, p in enumerate(pts_n3):
                _loc, _no, _i, dist = bvh.find_nearest(Vector((float(p[0]), float(p[1]), float(p[2]))))
                dists[idx] = dist if _loc is not None else r_out
            w = 1.0 - np.clip((dists - r_in) / (r_out - r_in), 0.0, 1.0)
        elif tgt is not None and tgt.type == "CURVE" and tgt.data.splines:
            pts = np.array([tuple(tgt.matrix_world @ bp.co.xyz) for sp in tgt.data.splines
                            for bp in (sp.bezier_points if sp.type == "BEZIER" else [p for p in sp.points])], dtype=np.float32)
            if len(pts):
                dmin = np.min(np.linalg.norm(pts_n3[:, None, :] - pts[None, :, :], axis=2), axis=1)
                w = 1.0 - np.clip((dmin - r_in) / (r_out - r_in), 0.0, 1.0)
            else:
                w = np.zeros(n, dtype=np.float32)
        else:
            d = np.linalg.norm(pts_n3 - ctr, axis=1)
            w = 1.0 - np.clip((d - r_in) / (r_out - r_in), 0.0, 1.0)
    else:  # SPHERICAL or fallback
        d = np.linalg.norm(pts_n3 - ctr, axis=1)
        w = 1.0 - np.clip((d - r_in) / (r_out - r_in), 0.0, 1.0)

    if field.get("invert"):
        w = 1.0 - w
    return np.clip(w * float(field.get("strength", 1.0)), 0.0, 1.0)


def evaluate_field_stack(pts_n3, fields, frame=1, context=None, scene=None, target_name="", meta_out=None):
    """Blend an arbitrary sequence of 3D Universal Fields over point array ``pts_n3``."""
    acc = np.zeros(pts_n3.shape[0], dtype=np.float32)
    for idx, field in enumerate(fields):
        ftype = str(field.get("field_type") or "SPHERICAL").upper()
        upstream = acc if (ftype == "DELAY" and idx > 0) else None
        fw = _eval_single_field(
            pts_n3, field, frame=frame, context=context, scene=scene,
            upstream_w=upstream, target_name=target_name, meta_out=meta_out,
        )
        default_mode = "NORMAL" if (idx == 0 or ftype == "DELAY") else "ADD"
        mode = str(field.get("mix_mode") or default_mode).upper()
        if mode == "NORMAL" and idx == 0:
            acc = fw
        elif mode == "SUBTRACT":
            acc = np.clip(acc - fw, 0.0, 1.0)
        elif mode == "MULTIPLY":
            acc = np.clip(acc * fw, 0.0, 1.0)
        elif mode == "SCREEN":
            acc = np.clip(1.0 - (1.0 - acc) * (1.0 - fw), 0.0, 1.0)
        elif mode == "OVERLAY":
            acc = np.where(acc < 0.5, 2.0 * acc * fw, 1.0 - 2.0 * (1.0 - acc) * (1.0 - fw))
        elif mode == "MIN":
            acc = np.minimum(acc, fw)
        elif mode == "MAX":
            acc = np.maximum(acc, fw)
        elif mode == "NORMAL":
            acc = fw
        else:  # ADD
            acc = np.clip(acc + fw, 0.0, 1.0)
    return np.clip(acc, 0.0, 1.0)


def apply_mograph_field_stack(context, obj, operation):
    """Configure Universal Field Stack on ``obj``, writing both point attribute & vertex group weights."""
    _mesh(context, obj)
    p = operation["parameters"]
    op = p["operation"]
    raw = obj.data.get(FIELDS_PROP) or obj.get(FIELDS_PROP)
    fields = json.loads(raw) if isinstance(raw, str) and raw.startswith("[") else []

    if op == "SET_STACK":
        fields = [dict(f) for f in p.get("fields", [])]
    elif op == "ADD_FIELD":
        for f in p.get("fields", []):
            fields.append(dict(f))
    elif op == "REMOVE_FIELD":
        target_name = p.get("field_name")
        fields = [f for f in fields if f.get("name") != target_name]

    serialized = json.dumps(fields)
    obj[FIELDS_PROP] = serialized
    obj.data[FIELDS_PROP] = serialized
    live_upd = bool(p.get("live_update", False))
    show_giz = bool(p.get("show_gizmos", True))
    obj["angelo_field_live_update"] = live_upd
    obj["angelo_field_gizmo_visible"] = show_giz
    aname = str(p.get("attribute_name") or "angelo_field_weight")
    obj["angelo_field_attr"] = aname
    is_staged = hasattr(context, "track_id") and hasattr(context, "extras")
    if not is_staged:
        if show_giz:
            ensure_field_gizmo_handler()
        if live_upd:
            ensure_live_field_frame_handler()
    elif operation.get("target"):
        context.extras.setdefault("v260_field_handlers", []).append((operation["target"], show_giz, live_upd, aname))

    n_v = len(obj.data.vertices)
    eval_meta = {}
    if n_v:
        local_co = np.empty(n_v * 3, dtype=np.float32)
        mesh_buffers.read_positions(obj.data, local_co)
        local_co = local_co.reshape((n_v, 3))
        mw = np.array(obj.matrix_world, dtype=np.float32)
        world_co = local_co @ mw[:3, :3].T + mw[:3, 3]
        weights = evaluate_field_stack(
            world_co, fields, frame=int(p.get("frame", 1)),
            context=context, scene=context.scene, target_name=obj.name, meta_out=eval_meta,
        )
    else:
        weights = np.zeros(0, dtype=np.float32)

    attr = obj.data.attributes.get(aname) or obj.data.attributes.new(name=aname, type="FLOAT", domain="POINT")
    if n_v:
        attr.data.foreach_set("value", weights)

    vg_name = str(p.get("vertex_group") or "AngeloFieldMask")
    vg = obj.vertex_groups.get(vg_name) or obj.vertex_groups.new(name=vg_name)
    for vid in range(n_v):
        vg.add([vid], float(weights[vid]), "REPLACE")

    if hasattr(context, "extras") and operation.get("target"):
        context.extras.setdefault("v260_field_targets", []).append((operation["target"], FIELDS_PROP, serialized))
    _update_stage(context)
    stack_info = {
        "field_count": len(fields),
        "attribute": aname,
        "vertex_group": vg.name,
        "min_weight": round(float(weights.min()), 4) if n_v else 0.0,
        "max_weight": round(float(weights.max()), 4) if n_v else 0.0,
        "mean_weight": round(float(weights.mean()), 4) if n_v else 0.0,
    }
    if "audio_source" in eval_meta:
        stack_info["audio_source"] = eval_meta["audio_source"]
    if eval_meta.get("audio_sources"):
        stack_info["audio_sources"] = eval_meta["audio_sources"]
    if eval_meta.get("warnings"):
        stack_info["warnings"] = list(eval_meta["warnings"])
    return _readback(obj, operation, field_stack=stack_info)


def build_cloner_geonodes(obj, p, context=None, scene=None):
    """Build or update a live procedural Geometry Nodes Cloner & Effector modifier on ``obj``."""
    mode = p.get("mode", "GRID")
    cx, cy, cz = int(p.get("count_x", 3)), int(p.get("count_y", 3)), int(p.get("count_z", 1))
    sx, sy, sz = (float(v) for v in p.get("spacing", (1.5, 1.5, 1.5)))
    req_total = int(p.get("total_clones") or 0)
    if req_total > 0 and mode in {"LINEAR", "RADIAL", "SPLINE", "SPLINE_BEAD", "SURFACE", "PARTITION"}:
        total_target = min(100000, req_total)
    else:
        total_target = min(100000, cx * cy * cz if mode in {"GRID", "HONEYCOMB", "PARTITION"} else cx)
    active_scene = scene or bpy.context.scene

    ng_name = f"Angelo_Cloner_{obj.name[:16]}"
    ng = bpy.data.node_groups.new(ng_name, "GeometryNodeTree")
    ng.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    n_in, n_out = ng.nodes.new("NodeGroupInput"), ng.nodes.new("NodeGroupOutput")

    src_obj = _resolve_obj(context, active_scene, p.get("source_mesh"))
    if src_obj is not None:
        n_info = ng.nodes.new("GeometryNodeObjectInfo")
        n_info.inputs["Object"].default_value = src_obj
        inst_geo = n_info.outputs["Geometry"]
    else:
        inst_geo = n_in.outputs["Geometry"]

    spl_obj = _resolve_obj(context, active_scene, p.get("spline_object"))
    if mode == "RADIAL":
        rad_n = max(3, total_target)
        circ = ng.nodes.new("GeometryNodeCurvePrimitiveCircle")
        circ.inputs["Resolution"].default_value = rad_n
        circ.inputs["Radius"].default_value = float(p.get("radius", 2.0))
        pts_node = ng.nodes.new("GeometryNodeCurveToPoints")
        pts_node.mode = "COUNT"
        pts_node.inputs["Count"].default_value = max(2, total_target)
        ng.links.new(circ.outputs["Curve"], pts_node.inputs["Curve"])
        pts_out = pts_node.outputs["Points"]
    elif mode == "SPLINE" and spl_obj is not None:
        s_info = ng.nodes.new("GeometryNodeObjectInfo")
        s_info.inputs["Object"].default_value = spl_obj
        pts_node = ng.nodes.new("GeometryNodeCurveToPoints")
        pts_node.mode = "COUNT"
        pts_node.inputs["Count"].default_value = max(2, total_target)
        ng.links.new(s_info.outputs["Geometry"], pts_node.inputs["Curve"])
        pts_out = pts_node.outputs["Points"]
    elif mode == "SPLINE_BEAD":
        if spl_obj is not None:
            s_info = ng.nodes.new("GeometryNodeObjectInfo")
            s_info.inputs["Object"].default_value = spl_obj
            curve_out = s_info.outputs["Geometry"]
        else:
            circ = ng.nodes.new("GeometryNodeCurvePrimitiveCircle")
            circ.inputs["Resolution"].default_value = max(16, min(256, total_target))
            circ.inputs["Radius"].default_value = float(p.get("radius", 2.0))
            curve_out = circ.outputs["Curve"]
        pts_node = ng.nodes.new("GeometryNodeCurveToPoints")
        pts_node.mode = "LENGTH"
        pts_node.inputs["Length"].default_value = max(0.01, float(p.get("bead_length", 0.35)))
        ng.links.new(curve_out, pts_node.inputs["Curve"])
        pts_out = pts_node.outputs["Points"]
    elif mode == "SURFACE":
        surf_src = spl_obj or src_obj
        if surf_src is not None and surf_src != obj:
            s_info = ng.nodes.new("GeometryNodeObjectInfo")
            s_info.inputs["Object"].default_value = surf_src
            surf_geo = s_info.outputs["Geometry"]
        else:
            surf_grid = ng.nodes.new("GeometryNodeMeshGrid")
            surf_grid.inputs["Size X"].default_value = max(2.0, float(p["radius"]) * 2.0)
            surf_grid.inputs["Size Y"].default_value = max(2.0, float(p["radius"]) * 2.0)
            surf_grid.inputs["Vertices X"].default_value = 32
            surf_grid.inputs["Vertices Y"].default_value = 32
            surf_geo = surf_grid.outputs["Mesh"]
        dist_p = ng.nodes.new("GeometryNodeDistributePointsOnFaces")
        dist_p.distribute_method = "RANDOM"
        area_est = max(1.0, (float(p["radius"]) * 2.0) ** 2)
        dens = max(0.1, float(total_target) / area_est) if req_total > 0 else float(p.get("surface_density", 12.0))
        dist_p.inputs["Density"].default_value = min(5000.0, dens)
        dist_p.inputs["Seed"].default_value = int(p.get("seed", 42))
        ng.links.new(surf_geo, dist_p.inputs["Mesh"])
        pts_out = dist_p.outputs["Points"]
    elif mode == "PARTITION":
        grid = ng.nodes.new("GeometryNodeMeshGrid")
        px_n = max(2, min(512, cx))
        py_n = max(2, min(512, cy if cy > 1 else px_n))
        grid.inputs["Size X"].default_value = sx * max(1, px_n - 1)
        grid.inputs["Size Y"].default_value = sy * max(1, py_n - 1)
        grid.inputs["Vertices X"].default_value = px_n
        grid.inputs["Vertices Y"].default_value = py_n
        rnd_j = ng.nodes.new("FunctionNodeRandomValue")
        rnd_j.data_type = "FLOAT_VECTOR"
        rnd_j.inputs["Min"].default_value = (-sx * 0.35, -sy * 0.35, 0.0)
        rnd_j.inputs["Max"].default_value = (sx * 0.35, sy * 0.35, 0.0)
        rnd_j.inputs["Seed"].default_value = int(p.get("seed", 42))
        setp = ng.nodes.new("GeometryNodeSetPosition")
        ng.links.new(grid.outputs["Mesh"], setp.inputs["Geometry"])
        ng.links.new(rnd_j.outputs["Value"], setp.inputs["Offset"])
        pts_out = setp.outputs["Geometry"]
    elif mode in {"STACK", "PACKING"}:
        # Build exact non-overlapping STACK or PACKING point cloud mesh fed cleanly into Geometry Nodes
        pts_list = compute_stack_or_pack_points(
            mode, src_obj or obj, cx, (sx, sy, sz),
            p.get("stack_axis", "Z"), p.get("pack_bounds", [4.0, 4.0, 0.0]),
            p.get("pack_padding", 0.08), p.get("seed", 42),
        )
        total_target = len(pts_list)
        pt_me = bpy.data.meshes.new(f"Angelo_ClonerPts_{obj.name[:14]}")
        pt_me.from_pydata(pts_list, [], [])
        pt_me.update()
        pt_ob = bpy.data.objects.new(pt_me.name, pt_me)
        active_scene.collection.objects.link(pt_ob)
        pt_ob.hide_viewport = True
        pt_ob.hide_render = True
        _track(context, pt_me)
        _track(context, pt_ob)
        p_inf = ng.nodes.new("GeometryNodeObjectInfo")
        p_inf.inputs["Object"].default_value = pt_ob
        pts_out = p_inf.outputs["Geometry"]
    elif mode == "LINEAR":
        line = ng.nodes.new("GeometryNodeMeshLine")
        line.inputs["Count"].default_value = max(2, total_target)
        line.inputs["Offset"].default_value = (sx, 0.0, 0.0)
        pts_out = line.outputs["Mesh"]
    else:
        grid = ng.nodes.new("GeometryNodeMeshGrid")
        grid.inputs["Size X"].default_value = sx * max(1, cx - 1)
        grid.inputs["Size Y"].default_value = sy * max(1, cy - 1)
        grid.inputs["Vertices X"].default_value = max(1, cx)
        grid.inputs["Vertices Y"].default_value = max(1, cy)
        base_pts = grid.outputs["Mesh"]
        if mode == "HONEYCOMB":
            # Exact integer row parity: (Index // cx) % 2 * (sx * 0.5)
            n_idx = ng.nodes.new("GeometryNodeInputIndex")
            div_r = ng.nodes.new("ShaderNodeMath")
            div_r.operation = "DIVIDE"
            ng.links.new(n_idx.outputs["Index"], div_r.inputs[0])
            div_r.inputs[1].default_value = float(max(1, cx))
            flr = ng.nodes.new("ShaderNodeMath")
            flr.operation = "FLOOR"
            ng.links.new(div_r.outputs["Value"], flr.inputs[0])
            mod2 = ng.nodes.new("ShaderNodeMath")
            mod2.operation = "FLOORED_MODULO"
            ng.links.new(flr.outputs["Value"], mod2.inputs[0])
            mod2.inputs[1].default_value = 2.0
            xoff = ng.nodes.new("ShaderNodeMath")
            xoff.operation = "MULTIPLY"
            ng.links.new(mod2.outputs["Value"], xoff.inputs[0])
            xoff.inputs[1].default_value = sx * 0.5
            comb = ng.nodes.new("ShaderNodeCombineXYZ")
            ng.links.new(xoff.outputs["Value"], comb.inputs["X"])
            setp = ng.nodes.new("GeometryNodeSetPosition")
            ng.links.new(base_pts, setp.inputs["Geometry"])
            ng.links.new(comb.outputs["Vector"], setp.inputs["Offset"])
            base_pts = setp.outputs["Geometry"]
        if cz > 1:
            zline = ng.nodes.new("GeometryNodeMeshLine")
            zline.inputs["Count"].default_value = cz
            zline.inputs["Offset"].default_value = (0.0, 0.0, sz)
            zinst = ng.nodes.new("GeometryNodeInstanceOnPoints")
            ng.links.new(zline.outputs["Mesh"], zinst.inputs["Points"])
            ng.links.new(base_pts, zinst.inputs["Instance"])
            zreal = ng.nodes.new("GeometryNodeRealizeInstances")
            ng.links.new(zinst.outputs["Instances"], zreal.inputs["Geometry"])
            pts_out = zreal.outputs["Geometry"]
        else:
            pts_out = base_pts

    inst = ng.nodes.new("GeometryNodeInstanceOnPoints")
    ng.links.new(pts_out, inst.inputs["Points"])
    ng.links.new(inst_geo, inst.inputs["Instance"])

    n_pos = ng.nodes.new("GeometryNodeInputPosition")
    v_dist = ng.nodes.new("ShaderNodeVectorMath")
    v_dist.operation = "DISTANCE"
    ng.links.new(n_pos.outputs["Position"], v_dist.inputs[0])
    field_ctr = tuple(float(v) for v in p.get("field_center", (0.0, 0.0, 0.0)))
    v_dist.inputs[1].default_value = field_ctr
    m_map = ng.nodes.new("ShaderNodeMapRange")
    m_map.clamp = True
    ng.links.new(v_dist.outputs["Value"], m_map.inputs["Value"])
    m_map.inputs["From Min"].default_value = 0.0
    m_map.inputs["From Max"].default_value = float(p.get("field_radius", 5.0))
    m_map.inputs["To Min"].default_value = 1.0
    m_map.inputs["To Max"].default_value = 0.0
    weight_out = m_map.outputs["Result"]

    # Build stackable multi-effector chain (uses `effectors` list when provided, else single effector fields)
    seed_val = int(p.get("seed", 42))
    eff_list = list(p.get("effectors") or [])
    if not eff_list:
        eff_list = [{
            "effector": p.get("effector", "PLAIN"),
            "strength": 1.0,
            "offset": p.get("effector_offset", (0.0, 0.0, 0.0)),
            "rotation_deg": p.get("effector_rotation_deg", (0.0, 0.0, 0.0)),
            "scale": p.get("effector_scale", (1.0, 1.0, 1.0)),
            "push_apart_radius": float(p.get("push_apart_radius", 0.5)),
            "formula_freq": float(p.get("formula_freq", 1.5)),
            "seed": seed_val,
        }]
    final_geo = apply_effector_chain(
        ng, inst.outputs["Instances"], weight_out, eff_list,
        total_target, spl_obj, field_ctr, seed_val,
    )
    if p.get("realize_instances"):
        rz = ng.nodes.new("GeometryNodeRealizeInstances")
        ng.links.new(final_geo, rz.inputs["Geometry"])
        final_geo = rz.outputs["Geometry"]
    ng.links.new(final_geo, n_out.inputs["Geometry"])

    mod = obj.modifiers.get(CLONER_MOD) or obj.modifiers.new(CLONER_MOD, "NODES")
    mod.node_group = ng
    return mod, ng, total_target


def apply_mograph_cloner_effector(context, obj, operation):
    """Validate and queue (or apply directly) a Geometry Nodes Cloner & Effector modifier on ``obj``."""
    _mesh(context, obj)
    p = operation["parameters"]
    mode = p.get("mode", "GRID")
    cx, cy, cz = int(p.get("count_x", 3)), int(p.get("count_y", 3)), int(p.get("count_z", 1))
    req_total = int(p.get("total_clones") or 0)
    if req_total > 0 and mode in {"LINEAR", "RADIAL", "SPLINE", "SPLINE_BEAD", "SURFACE", "PARTITION"}:
        total_target = min(100000, req_total)
    else:
        total_target = min(100000, cx * cy * cz if mode in {"GRID", "HONEYCOMB", "PARTITION"} else cx)
    if hasattr(context, "track_id") and hasattr(context, "extras"):
        context.extras.setdefault("v260_geonodes_ops", []).append({
            "kind": "CLONER", "target": operation["target"], "params": dict(p),
        })
        mod_name = CLONER_MOD
    else:
        mod, _ng, total_target = build_cloner_geonodes(obj, p, context=context, scene=context.scene)
        mod_name = mod.name
    _update_stage(context)
    return _readback(obj, operation, cloner={
        "modifier": mod_name, "mode": mode, "effector": p.get("effector", "PLAIN"),
        "effector_count": max(1, len(p.get("effectors") or [])),
        "estimated_clones": total_target, "realized": bool(p.get("realize_instances")),
    })
