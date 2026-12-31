# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""BMesh Voronoi 3D Fracture, Motion Tracer curves, and live Geometry Nodes 3D Motion Text."""

import math
import random

import bmesh
import bpy
from mathutils import Vector

from .action_budget import _update_stage
from .action_context import _mesh, _readback

MOTION_TEXT_MOD = "Angelo_Motion_Text_3D"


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


def _voronoi_sites(pts, count, dist_mode, seed):
    rng = random.Random(int(seed))
    mn = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    mx = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    ctr = (mn + mx) * 0.5
    span = Vector((max(0.02, mx.x - mn.x), max(0.02, mx.y - mn.y), max(0.02, mx.z - mn.z)))
    sites = []
    for i in range(int(count)):
        if dist_mode == "CLUSTER_CENTER":
            u = rng.gauss(0.0, 0.25)
            v = rng.gauss(0.0, 0.25)
            w = rng.gauss(0.0, 0.25)
            p = Vector((ctr.x + u * span.x, ctr.y + v * span.y, ctr.z + w * span.z))
        elif dist_mode == "RADIAL":
            ang = 2.0 * math.pi * (i / max(1, count)) + rng.uniform(-0.15, 0.15)
            rad = rng.uniform(0.12, 0.45)
            p = Vector((ctr.x + math.cos(ang) * rad * span.x, ctr.y + math.sin(ang) * rad * span.y,
                        rng.uniform(mn.z + 0.1 * span.z, mx.z - 0.1 * span.z)))
        else:
            p = Vector((rng.uniform(mn.x, mx.x), rng.uniform(mn.y, mx.y), rng.uniform(mn.z, mx.z)))
        sites.append(p)
    return sites, ctr


def apply_voronoi_fracture(context, obj, operation):
    """Fracture ``obj`` via exact 3D Voronoi half-space bisection into watertight manifold shards."""
    _mesh(context, obj)
    p = operation["parameters"]
    count = int(p["cell_count"])
    gap = float(p.get("explode_gap", 0.03))
    int_mat = bpy.data.materials.get(p["interior_material"]) if p.get("interior_material") else None

    src_bm = bmesh.new()
    src_bm.from_mesh(obj.data)
    src_bm.verts.ensure_lookup_table()
    if len(src_bm.verts) < 4:
        src_bm.free()
        return _readback(obj, operation, fracture={"shard_count": 0})
    sites, mesh_ctr = _voronoi_sites([v.co for v in src_bm.verts], count, p["distribution"], p["seed"])
    src_bm.free()

    interior_slot = 0
    if int_mat is not None:
        mats = list(obj.data.materials)
        if int_mat in mats:
            interior_slot = mats.index(int_mat)
        else:
            obj.data.materials.append(int_mat)
            interior_slot = len(obj.data.materials) - 1

    out_bm = bmesh.new()
    uv_lay_out = out_bm.loops.layers.uv.verify()
    shard_payloads = []
    emitted_shards = 0
    watertight_shards = 0

    for idx, si in enumerate(sites):
        sbm = bmesh.new()
        sbm.from_mesh(obj.data)
        for j, sj in enumerate(sites):
            if j == idx:
                continue
            diff = sj - si
            if diff.length < 1e-6:
                continue
            mid = (si + sj) * 0.5
            nrm = diff.normalized()
            geom = list(sbm.verts) + list(sbm.edges) + list(sbm.faces)
            ret = bmesh.ops.bisect_plane(sbm, geom=geom, dist=1e-5, plane_co=mid, plane_no=nrm, clear_outer=True)
            cut_edges = [g for g in ret.get("geom_cut", []) if isinstance(g, bmesh.types.BMEdge) and g.is_valid]
            bnd_edges = [e for e in sbm.edges if e.is_boundary]
            fill_edges = list({e for e in (cut_edges + bnd_edges) if e.is_valid and e.is_boundary})
            if fill_edges:
                filled = bmesh.ops.holes_fill(sbm, edges=fill_edges, sides=0)
                for f in filled.get("faces", []):
                    f.material_index = interior_slot
            if not sbm.verts:
                break

        if len(sbm.faces) < 4:
            sbm.free()
            continue

        emitted_shards += 1
        bmesh.ops.recalc_face_normals(sbm, faces=list(sbm.faces))
        is_closed = all(not e.is_boundary for e in sbm.edges)
        if is_closed:
            watertight_shards += 1

        # Explode shard outward from mesh center by explode_gap
        c = sum((v.co for v in sbm.verts), Vector((0.0, 0.0, 0.0))) / max(1, len(sbm.verts))
        dir_v = (c - mesh_ctr).normalized() if (c - mesh_ctr).length > 1e-6 else Vector((0.0, 0.0, 1.0))
        shift = dir_v * gap
        for v in sbm.verts:
            v.co += shift

        if p.get("separate_shards"):
            shard_verts = [tuple(v.co) for v in sbm.verts]
            v_map = {v: k for k, v in enumerate(sbm.verts)}
            shard_faces = [[v_map[v] for v in f.verts] for f in sbm.faces]
            shard_payloads.append((f"{obj.name}_Shard_{len(shard_payloads):02d}", shard_verts, shard_faces))

        # Merge into out_bm
        vmap = {}
        for v in sbm.verts:
            vmap[v] = out_bm.verts.new(v.co)
        for f in sbm.faces:
            try:
                nf = out_bm.faces.new([vmap[v] for v in f.verts])
                nf.material_index = f.material_index
                for lp in nf.loops:
                    lp[uv_lay_out].uv = (lp.vert.co.x * 0.5 + 0.5, lp.vert.co.z * 0.5 + 0.5)
            except ValueError:
                pass
        sbm.free()

    bmesh.ops.recalc_face_normals(out_bm, faces=list(out_bm.faces))
    out_bm.to_mesh(obj.data)
    out_bm.free()
    obj.data.update()

    if shard_payloads:
        if hasattr(context, "track_id") and hasattr(context, "extras"):
            context.extras.setdefault("v260_voronoi_shards", []).append({
                "source_handle": operation.get("target"),
                "add_rigid_body": bool(p.get("add_rigid_body")),
                "shards": shard_payloads,
            })
        else:
            vl = context.scene.view_layers[0]
            prev_act = vl.objects.active
            for sname, sverts, sfaces in shard_payloads:
                m = bpy.data.meshes.new(sname)
                m.from_pydata(sverts, [], sfaces)
                m.update()
                so = bpy.data.objects.new(sname, m)
                so.matrix_world = obj.matrix_world.copy()
                context.scene.collection.objects.link(so)
                if p.get("add_rigid_body"):
                    with bpy.context.temp_override(scene=context.scene, view_layer=vl, active_object=so, object=so):
                        vl.objects.active = so
                        bpy.ops.rigidbody.object_add(type="ACTIVE")
            if prev_act is not None and prev_act.name in vl.objects:
                vl.objects.active = prev_act
    _update_stage(context)
    return _readback(obj, operation, fracture={
        "shard_count": emitted_shards,
        "watertight_shards": watertight_shards,
        "result_verts": len(obj.data.vertices),
        "result_faces": len(obj.data.polygons),
    })


def _sample_trajectories(context, scene, targets, mode, f_start, f_end, step):
    orig_frame = scene.frame_current
    polylines = {t.name: [] for t in targets}
    conn_frames = []
    try:
        for f in range(int(f_start), int(f_end) + 1, max(1, int(step))):
            scene.frame_set(f)
            if mode == "MOTION_PATHS":
                for t in targets:
                    polylines[t.name].append(tuple(t.matrix_world.translation))
            else:
                conn_frames.append([tuple(t.matrix_world.translation) for t in targets])
    finally:
        scene.frame_set(orig_frame)
    return [pts for pts in polylines.values() if len(pts) >= 2] if mode == "MOTION_PATHS" else conn_frames


def _materialize_tracer_curve(scene, name, splines_pts, bevel_depth, reuse_obj=None):
    cu = bpy.data.curves.new(name, "CURVE")
    cu.dimensions = "3D"
    cu.bevel_depth = float(bevel_depth)
    for pts in splines_pts:
        sp = cu.splines.new("POLY")
        sp.points.add(len(pts) - 1)
        for i, co in enumerate(pts):
            sp.points[i].co = (float(co[0]), float(co[1]), float(co[2]), 1.0)
    if reuse_obj is not None:
        reuse_obj.data = cu
        return reuse_obj
    obj = bpy.data.objects.new(name, cu)
    scene.collection.objects.link(obj)
    return obj


def apply_mograph_tracer(context, operation):
    """Trace animated object world positions or pairwise object links across frames into 3D Curve."""
    p = operation["parameters"]
    scene = context.scene
    targets = [o for h in p["target_objects"] if (o := _resolve_obj(context, scene, h)) is not None]
    if not targets:
        return {"traced": False, "spline_count": 0, "point_count": 0}
    splines_pts = _sample_trajectories(
        context, scene, targets, p["mode"], p["frame_start"], p["frame_end"], p["step"]
    )
    total_pts = sum(len(s) for s in splines_pts)
    tname = p.get("tracer_name") or "Angelo_Tracer"
    if hasattr(context, "extras"):
        context.extras.setdefault("v260_tracer_builds", []).append({
            "tracer_name": tname,
            "bevel_depth": float(p.get("bevel_depth", 0.03)),
            "splines": splines_pts,
        })
    else:
        _materialize_tracer_curve(scene, tname, splines_pts, float(p.get("bevel_depth", 0.03)))
    _update_stage(context)
    return {"traced": True, "tracer_name": tname, "spline_count": len(splines_pts), "point_count": total_pts}


def build_motion_text_geonodes(obj, p):
    """Build or update live extruded Geometry Nodes 3D Motion Text modifier on ``obj``."""
    ng = bpy.data.node_groups.new(f"Angelo_Text_{obj.name[:16]}", "GeometryNodeTree")
    ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    n_out = ng.nodes.new("NodeGroupOutput")

    stc = ng.nodes.new("GeometryNodeStringToCurves")
    stc.inputs["String"].default_value = p["text"]
    stc.inputs["Size"].default_value = float(p["font_size"])
    stc.inputs["Character Spacing"].default_value = float(p["character_spacing"])
    align_map = {"LEFT": "Left", "CENTER": "Center", "RIGHT": "Right", "JUSTIFY": "Justify"}
    stc.inputs["Align X"].default_value = align_map.get(str(p.get("align_x", "CENTER")).upper(), "Center")

    pos = ng.nodes.new("GeometryNodeInputPosition")
    dist = ng.nodes.new("ShaderNodeVectorMath")
    dist.operation = "DISTANCE"
    ng.links.new(pos.outputs["Position"], dist.inputs[0])
    dist.inputs[1].default_value = tuple(float(v) for v in p["field_center"])
    mr = ng.nodes.new("ShaderNodeMapRange")
    mr.clamp = True
    ng.links.new(dist.outputs["Value"], mr.inputs["Value"])
    mr.inputs["From Max"].default_value = float(p["field_radius"])
    mr.inputs["To Min"].default_value = float(p["effector_offset_z"])
    mr.inputs["To Max"].default_value = 0.0
    comb = ng.nodes.new("ShaderNodeCombineXYZ")
    ng.links.new(mr.outputs["Result"], comb.inputs["Z"])

    tr = ng.nodes.new("GeometryNodeTranslateInstances")
    ng.links.new(stc.outputs["Curve Instances"], tr.inputs["Instances"])
    ng.links.new(comb.outputs["Vector"], tr.inputs["Translation"])

    rz = ng.nodes.new("GeometryNodeRealizeInstances")
    ng.links.new(tr.outputs["Instances"], rz.inputs["Geometry"])

    fill = ng.nodes.new("GeometryNodeFillCurve")
    fill.inputs["Mode"].default_value = "N-gons"
    ng.links.new(rz.outputs["Geometry"], fill.inputs["Curve"])

    ext = ng.nodes.new("GeometryNodeExtrudeMesh")
    ext.inputs["Offset Scale"].default_value = float(p["extrude_depth"])
    ng.links.new(fill.outputs["Mesh"], ext.inputs["Mesh"])

    final_geo = ext.outputs["Mesh"]
    mat = (bpy.data.materials.get(p["material_name"]) if p.get("material_name") else None) or obj.active_material
    if mat is not None:
        sm = ng.nodes.new("GeometryNodeSetMaterial")
        sm.inputs["Material"].default_value = mat
        ng.links.new(final_geo, sm.inputs["Geometry"])
        final_geo = sm.outputs["Geometry"]
    ng.links.new(final_geo, n_out.inputs["Geometry"])

    mod = obj.modifiers.get(MOTION_TEXT_MOD) or obj.modifiers.new(MOTION_TEXT_MOD, "NODES")
    mod.node_group = ng
    return mod, ng


def apply_motion_text_3d(context, obj, operation):
    """Validate and queue (or apply directly) live extruded Geometry Nodes 3D Motion Text on ``obj``."""
    _mesh(context, obj)
    p = operation["parameters"]
    if hasattr(context, "track_id") and hasattr(context, "extras"):
        context.extras.setdefault("v260_geonodes_ops", []).append({
            "kind": "MOTION_TEXT", "target": operation["target"], "params": dict(p),
        })
        mod_name = MOTION_TEXT_MOD
    else:
        mod, _ng = build_motion_text_geonodes(obj, p)
        mod_name = mod.name
    _update_stage(context)
    return _readback(obj, operation, motion_text={"modifier": mod_name, "text": p["text"], "extrude_depth": float(p["extrude_depth"])})


def commit_v260_mograph_effects(stage, live_scene, undo_journal=None):
    """Materialize live GeoNodes Cloner/Text modifiers, Tracer curves, Voronoi shards, and Field props."""
    from .mograph_fields_ops import CLONER_MOD, build_cloner_geonodes

    originals, aliases = getattr(stage, "originals", {}), getattr(stage.context, "aliases", {})
    for item in stage.extras.get("v260_geonodes_ops") or ():
        live = originals.get(item["target"]) or aliases.get(item["target"])
        if live is None or live.type != "MESH":
            continue
        mname = CLONER_MOD if item["kind"] == "CLONER" else MOTION_TEXT_MOD
        prev_ng_nm = live.modifiers[mname].node_group.name if (mname in live.modifiers and live.modifiers[mname].node_group) else None
        before_objs = set(bpy.data.objects)
        if item["kind"] == "CLONER":
            _m, new_ng, _c = build_cloner_geonodes(live, item["params"], context=stage.context, scene=live_scene)
        else:
            _m, new_ng = build_motion_text_geonodes(live, item["params"])
        new_ng_nm = new_ng.name if new_ng is not None else None
        helper_objs = [(o.name, o.data.name if o.data else None) for o in bpy.data.objects if o not in before_objs]
        if undo_journal is not None:
            oname = live.name
            def _rb_g(nm=oname, mn=mname, old_gn=prev_ng_nm, created_gn=new_ng_nm, helpers=helper_objs):
                o = bpy.data.objects.get(nm)
                if o is not None:
                    m = o.modifiers.get(mn)
                    old_ng = bpy.data.node_groups.get(old_gn) if old_gn else None
                    if old_ng is not None:
                        if m is None:
                            m = o.modifiers.new(mn, "NODES")
                        m.node_group = old_ng
                    elif m is not None:
                        o.modifiers.remove(m)
                for hon, hmn in helpers:
                    ho = bpy.data.objects.get(hon)
                    if ho is not None:
                        bpy.data.objects.remove(ho, do_unlink=True)
                    hm = bpy.data.meshes.get(hmn) if hmn else None
                    if hm is not None and hm.users == 0:
                        bpy.data.meshes.remove(hm)
                if created_gn:
                    cng = bpy.data.node_groups.get(created_gn)
                    if cng is not None and cng.users == 0:
                        bpy.data.node_groups.remove(cng)
            undo_journal.append(_rb_g)
    for handle, prop_name, raw_val in stage.extras.get("v260_field_targets") or ():
        live = originals.get(handle) or aliases.get(handle)
        if live is not None:
            had, prev, oname = prop_name in live, live.get(prop_name), live.name
            live[prop_name] = raw_val
            if undo_journal is not None:
                def _rb_f(nm=oname, pn=prop_name, h=had, old=prev):
                    o = bpy.data.objects.get(nm)
                    if o is not None:
                        if h:
                            o[pn] = old
                        else:
                            o.pop(pn, None)
                undo_journal.append(_rb_f)
    for handle, show_giz, live_upd, aname in stage.extras.get("v260_field_handlers") or ():
        live = originals.get(handle) or aliases.get(handle)
        if live is not None:
            props_new = (("angelo_field_gizmo_visible", show_giz), ("angelo_field_live_update", live_upd), ("angelo_field_attr", aname))
            prev_vals = [(k, k in live, live.get(k)) for k, _ in props_new]
            for k, v in props_new:
                live[k] = v
            if undo_journal is not None:
                oname = live.name
                def _rb_fh(nm=oname, pv=prev_vals):
                    o = bpy.data.objects.get(nm)
                    if o is not None:
                        for k, had, old in pv:
                            if had:
                                o[k] = old
                            else:
                                o.pop(k, None)
                undo_journal.append(_rb_fh)
        from .mograph_fields_gizmo import ensure_field_gizmo_handler, ensure_live_field_frame_handler
        if show_giz:
            ensure_field_gizmo_handler()
        if live_upd:
            ensure_live_field_frame_handler()

    for entry in stage.extras.get("v260_tracer_builds") or ():
        prev_obj = live_scene.objects.get(entry["tracer_name"])
        prev_data_nm = prev_obj.data.name if (prev_obj and prev_obj.data) else None
        created = _materialize_tracer_curve(live_scene, entry["tracer_name"], entry["splines"],
                                            entry["bevel_depth"], reuse_obj=prev_obj)
        created_nm, new_cu_nm = created.name, created.data.name if created.data else None
        if undo_journal is not None:
            def _rb_t(nm=created_nm, had=prev_obj is not None, old_dn=prev_data_nm, new_dn=new_cu_nm):
                o = bpy.data.objects.get(nm)
                if o is not None:
                    if had:
                        od = bpy.data.curves.get(old_dn) if old_dn else None
                        if od is not None:
                            o.data = od
                    else:
                        bpy.data.objects.remove(o, do_unlink=True)
                if new_dn and new_dn != old_dn:
                    ncu = bpy.data.curves.get(new_dn)
                    if ncu is not None and ncu.users == 0:
                        bpy.data.curves.remove(ncu)
            undo_journal.append(_rb_t)

    vl = live_scene.view_layers[0]
    for grp in stage.extras.get("v260_voronoi_shards") or ():
        src = originals.get(grp["source_handle"]) or aliases.get(grp["source_handle"])
        src_mats = [s.material for s in getattr(src, "material_slots", ()) if getattr(s, "material", None)] if src else []
        prev_act = vl.objects.active
        c_objs, c_meshes, c_acts = [], [], []
        h_prev = (src.name, bool(src.hide_viewport), bool(src.hide_render)) if (src is not None and grp.get("hide_source")) else None
        if undo_journal is not None:
            def _rb_shards(objs=c_objs, meshes=c_meshes, acts=c_acts, hp=h_prev):
                for nm in reversed(objs):
                    ob = bpy.data.objects.get(nm)
                    if ob is not None:
                        act = ob.animation_data.action if ob.animation_data else None
                        bpy.data.objects.remove(ob, do_unlink=True)
                        if act is not None and act.users == 0:
                            bpy.data.actions.remove(act)
                for an in reversed(acts):
                    a = bpy.data.actions.get(an)
                    if a is not None and a.users == 0:
                        bpy.data.actions.remove(a)
                for mn in reversed(meshes):
                    me = bpy.data.meshes.get(mn)
                    if me is not None and me.users == 0:
                        bpy.data.meshes.remove(me)
                if hp is not None and (so0 := bpy.data.objects.get(hp[0])) is not None:
                    so0.hide_viewport, so0.hide_render = hp[1], hp[2]
            undo_journal.append(_rb_shards)
        try:
            sf_0 = int(grp.get("frame_start", getattr(live_scene, "frame_start", 1)))
            from .material_fracture_ops import build_shard_mesh
            for rec in grp["shards"]:
                if isinstance(rec, dict):
                    sname, sverts, sfaces = rec["name"], rec["verts"], rec["faces"]
                    faces_int, flip_w = rec.get("faces_interior"), bool(rec.get("flip_winding", False))
                    traj_pos, traj_rot = rec.get("traj_pos"), rec.get("traj_rot")
                else:
                    sname, sverts, sfaces = rec[0], rec[1], rec[2]
                    faces_int, flip_w = None, False
                    traj_pos, traj_rot = (rec[3] if len(rec) > 3 else None), (rec[4] if len(rec) > 4 else None)
                if src is not None and "_Shard_" in sname:
                    sname = f"{src.name}_Shard_{sname.rsplit('_Shard_', 1)[1]}"
                if faces_int is not None or src_mats or flip_w:
                    m = build_shard_mesh(sname, sverts, sfaces, faces_int, materials=src_mats, flip_winding=flip_w)
                else:
                    m = bpy.data.meshes.new(sname)
                    m.from_pydata(sverts, [], sfaces)
                    m.update()
                c_meshes.append(m.name)
                so = bpy.data.objects.new(sname, m)
                live_scene.collection.objects.link(so)
                c_objs.append(so.name)
                if traj_pos and traj_rot and len(traj_pos) == len(traj_rot):
                    so.rotation_mode = "QUATERNION"
                    for fi, (pt, rq) in enumerate(zip(traj_pos, traj_rot)):
                        so.location, so.rotation_quaternion = pt, rq
                        so.keyframe_insert("location", frame=sf_0 + fi)
                        so.keyframe_insert("rotation_quaternion", frame=sf_0 + fi)
                    if so.animation_data and so.animation_data.action:
                        c_acts.append(so.animation_data.action.name)
                elif src is not None:
                    so.matrix_world = src.matrix_world.copy()
                if grp.get("add_rigid_body"):
                    with bpy.context.temp_override(scene=live_scene, view_layer=vl, active_object=so, object=so):
                        vl.objects.active = so
                        bpy.ops.rigidbody.object_add(type="ACTIVE")
            if h_prev is not None and src is not None:
                src.hide_viewport = src.hide_render = True
        finally:
            if prev_act is not None and prev_act.name in vl.objects:
                vl.objects.active = prev_act
