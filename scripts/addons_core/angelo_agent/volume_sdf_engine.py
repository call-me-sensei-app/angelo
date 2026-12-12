# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Volume Builder SDF engine: live multi-operand Geometry Nodes CSG + Volume + Dilate + Smooth."""

import json

try:
    import bmesh
    import bpy
    from mathutils import Vector
except ImportError:
    bmesh = None
    bpy = None
    Vector = None

from .volume_array_spec import SDF_OPERATIONS

PENDING_SDF_PROP = "_angelo_pending_sdf_mod"
SDF_MOD_NAME = "Angelo_VolumeSDF"


def has_openvdb_nodes():
    """Return True when this Blender build includes OpenVDB and Volume Geometry Nodes."""
    if bpy is None:
        return False
    if not bool(getattr(bpy.app.build_options, "openvdb", False)):
        return False
    return (
        hasattr(bpy.types, "GeometryNodeMeshToVolume")
        and hasattr(bpy.types, "GeometryNodeVolumeToMesh")
    )


def _taubin_smooth_and_dilate_bmesh(bm, smooth_iters=2, dilate_m=0.0):
    """Apply volume-preserving Taubin smoothing and normal-offset Dilate/Erode on a BMesh."""
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.normal_update()

    if abs(dilate_m) > 1e-7:
        offsets = [v.normal.copy() * float(dilate_m) for v in bm.verts]
        for v, off in zip(bm.verts, offsets):
            v.co += off
        bm.normal_update()

    lam, mu = 0.45, -0.47
    for _ in range(max(0, int(smooth_iters))):
        for factor in (lam, mu):
            deltas = []
            for v in bm.verts:
                nbrs = [e.other_vert(v).co for e in v.link_edges]
                if not nbrs:
                    deltas.append(Vector((0.0, 0.0, 0.0)))
                else:
                    avg = sum(nbrs, Vector((0.0, 0.0, 0.0))) / len(nbrs)
                    deltas.append((avg - v.co) * factor)
            for v, d in zip(bm.verts, deltas):
                v.co += d
    bm.normal_update()


def _install_volume_geonodes_modifier(
    obj,
    voxel_size=0.025,
    dilate_m=0.0,
    smooth_iters=2,
    operands=(),
    operation="UNION",
    track_id=None,
):
    """Attach a live multi-operand SDF GeoNodes modifier (ObjectInfo + Boolean + Volume + Dilate + Blur)."""
    ng = bpy.data.node_groups.new(f"Angelo_VolumeSDF_{obj.name}", "GeometryNodeTree")
    if callable(track_id):
        track_id(ng)
    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    n_in = ng.nodes.new("NodeGroupInput")
    n_in.location = (-780, 0)
    cur_geo = n_in.outputs["Geometry"]

    valid_ops = [op for op in (operands or ()) if op is not None and op.type == "MESH" and op != obj]
    if valid_ops:
        n_bool = ng.nodes.new("GeometryNodeMeshBoolean")
        n_bool.location = (-440, 0)
        n_bool.operation = operation if operation in SDF_OPERATIONS else "UNION"
        for solver in ("EXACT", "MANIFOLD", "FLOAT"):
            try:
                n_bool.solver = solver
                break
            except TypeError:
                continue
        if n_bool.operation == "DIFFERENCE":
            ng.links.new(cur_geo, n_bool.inputs[0])
            target_in = n_bool.inputs[1]
        else:
            target_in = n_bool.inputs[1]
            ng.links.new(cur_geo, target_in)
        for idx, op_obj in enumerate(valid_ops):
            n_oi = ng.nodes.new("GeometryNodeObjectInfo")
            n_oi.location = (-660, -180 * (idx + 1))
            n_oi.transform_space = "RELATIVE"
            n_oi.inputs["Object"].default_value = op_obj
            ng.links.new(n_oi.outputs["Geometry"], target_in)
        cur_geo = n_bool.outputs["Mesh"]

    n_m2v = ng.nodes.new("GeometryNodeMeshToVolume")
    n_m2v.location = (-200, 0)
    if "Resolution Mode" in n_m2v.inputs:
        try:
            n_m2v.inputs["Resolution Mode"].default_value = "Size"
        except TypeError:
            pass
    elif hasattr(n_m2v, "resolution_mode"):
        n_m2v.resolution_mode = "VOXEL_SIZE"
    if "Density" in n_m2v.inputs:
        n_m2v.inputs["Density"].default_value = 1.0
    if "Voxel Size" in n_m2v.inputs:
        n_m2v.inputs["Voxel Size"].default_value = float(voxel_size)
    if "Interior Band Width" in n_m2v.inputs:
        n_m2v.inputs["Interior Band Width"].default_value = max(
            float(voxel_size) * 3.0, abs(float(dilate_m)) + float(voxel_size) * 2.0,
        )
    ng.links.new(cur_geo, n_m2v.inputs["Mesh"])

    n_v2m = ng.nodes.new("GeometryNodeVolumeToMesh")
    n_v2m.location = (40, 0)
    if "Threshold" in n_v2m.inputs:
        n_v2m.inputs["Threshold"].default_value = 0.1
    ng.links.new(n_m2v.outputs["Volume"], n_v2m.inputs["Volume"])
    cur_geo = n_v2m.outputs["Mesh"]

    # Live Dilate / Erode offset along mesh surface normal via SetPosition
    n_nrm = ng.nodes.new("GeometryNodeInputNormal")
    n_nrm.location = (100, -200)
    n_scl = ng.nodes.new("ShaderNodeVectorMath")
    n_scl.operation = "SCALE"
    n_scl.location = (260, -200)
    n_scl.inputs["Scale"].default_value = float(dilate_m)
    ng.links.new(n_nrm.outputs["Normal"], n_scl.inputs[0])

    n_sp_dil = ng.nodes.new("GeometryNodeSetPosition")
    n_sp_dil.location = (300, 0)
    ng.links.new(cur_geo, n_sp_dil.inputs["Geometry"])
    ng.links.new(n_scl.outputs["Vector"], n_sp_dil.inputs["Offset"])
    cur_geo = n_sp_dil.outputs["Geometry"]

    # Live position smoothing via BlurAttribute (FLOAT_VECTOR) + SetPosition
    n_pos = ng.nodes.new("GeometryNodeInputPosition")
    n_pos.location = (360, -200)
    n_blur = ng.nodes.new("GeometryNodeBlurAttribute")
    n_blur.data_type = "FLOAT_VECTOR"
    n_blur.location = (520, -200)
    n_blur.inputs["Iterations"].default_value = max(0, int(smooth_iters))
    n_blur.inputs["Weight"].default_value = 0.5
    ng.links.new(n_pos.outputs["Position"], n_blur.inputs["Value"])

    n_sp_sm = ng.nodes.new("GeometryNodeSetPosition")
    n_sp_sm.location = (580, 0)
    ng.links.new(cur_geo, n_sp_sm.inputs["Geometry"])
    ng.links.new(n_blur.outputs["Value"], n_sp_sm.inputs["Position"])

    n_out = ng.nodes.new("NodeGroupOutput")
    n_out.location = (820, 0)
    ng.links.new(n_sp_sm.outputs["Geometry"], n_out.inputs["Geometry"])

    mod = obj.modifiers.get(SDF_MOD_NAME)
    if mod is not None and mod.type != "NODES":
        obj.modifiers.remove(mod)
        mod = None
    if mod is None:
        mod = obj.modifiers.new(SDF_MOD_NAME, "NODES")
    mod.node_group = ng
    return mod, ng


def _is_linked(datablock):
    return (
        datablock is not None
        and (getattr(datablock, "library", None) is not None or getattr(datablock, "override_library", None) is not None)
    )


def _write_mesh_from_bmesh(obj, bm):
    """Write ``bm`` back to ``obj.data`` safely in both Object Mode and Edit Mode."""
    if getattr(obj.data, "is_editmode", False):
        tmp = bpy.data.meshes.new("_angelo_sdf_tmp")
        try:
            bm.to_mesh(tmp)
            ebm = bmesh.from_edit_mesh(obj.data)
            ebm.clear()
            ebm.from_mesh(tmp)
            bmesh.update_edit_mesh(obj.data, loop_triangles=True, destructive=True)
        finally:
            bpy.data.meshes.remove(tmp)
    else:
        bm.to_mesh(obj.data)
        obj.data.update()


def _apply_exact_boolean(scene, obj, operand_obj, operation, view_layer=None):
    """Apply an exact Boolean CSG operation onto ``obj`` cleanly and bake result into ``obj.data``."""
    if getattr(obj.data, "is_editmode", False):
        obj.update_from_editmode()
    mod = obj.modifiers.new("Angelo_SDF_Bool", "BOOLEAN")
    mod.operation = operation
    mod.object = operand_obj
    for solver in ("EXACT", "MANIFOLD", "FLOAT"):
        try:
            mod.solver = solver
            break
        except TypeError:
            continue

    vl = view_layer or scene.view_layers[0]
    vl.update()
    depsgraph = vl.depsgraph or bpy.context.evaluated_depsgraph_get()
    eval_obj = obj.evaluated_get(depsgraph)
    eval_mesh = eval_obj.to_mesh()
    try:
        bm = bmesh.new()
        bm.from_mesh(eval_mesh)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        _write_mesh_from_bmesh(obj, bm)
        bm.free()
    finally:
        eval_obj.to_mesh_clear()
        obj.modifiers.remove(mod)


def _measure_evaluated_mesh(scene, obj, view_layer=None):
    vl = view_layer or scene.view_layers[0]
    vl.update()
    depsgraph = vl.depsgraph or bpy.context.evaluated_depsgraph_get()
    eval_obj = obj.evaluated_get(depsgraph)
    eval_mesh = eval_obj.to_mesh()
    try:
        bm = bmesh.new()
        bm.from_mesh(eval_mesh)
        nm = sum(1 for e in bm.edges if not e.is_manifold)
        v_cnt, f_cnt = len(bm.verts), len(bm.faces)
        bm.free()
        return v_cnt, f_cnt, nm
    finally:
        eval_obj.to_mesh_clear()


def build_volume_sdf(
    scene,
    obj,
    operand_obj=None,
    operation="UNION",
    voxel_size=0.025,
    smooth_iters=2,
    dilate_mm=0.0,
    use_geometry_nodes=True,
    bake_mesh=True,
    view_layer=None,
    track_id=None,
    operands=None,
    defer_modifier=False,
    operand_live_names=None,
):
    """Execute Volume Builder SDF CSG + Smooth + Dilate/Erode on ``obj``."""
    if obj is None or obj.type != "MESH" or obj.data is None:
        raise ValueError("Volume Builder SDF requires a MESH target")
    if _is_linked(obj) or _is_linked(obj.data):
        raise ValueError(f"Volume Builder SDF cannot modify linked mesh {obj.name!r}")
    if operation not in SDF_OPERATIONS:
        raise ValueError(f"Unsupported SDF operation: {operation!r}")
    if getattr(obj.data, "is_editmode", False):
        obj.update_from_editmode()

    all_operands = []
    for op in ([operand_obj] if operand_obj is not None else []) + list(operands or ()):
        if op is None:
            continue
        if op.type != "MESH":
            raise ValueError("Volume Builder SDF operand must be a MESH object")
        if op not in all_operands and op != obj:
            all_operands.append(op)

    vl = view_layer or scene.view_layers[0]
    created_ng = None
    backend = "bmesh_sdf"
    dilate_m = float(dilate_mm) * 0.001
    deferred = False

    if not bake_mesh and not (use_geometry_nodes and has_openvdb_nodes()):
        if not use_geometry_nodes:
            raise ValueError(
                "Live (non-destructive) Volume SDF requires Geometry Nodes (use_geometry_nodes=True); "
                "set bake_mesh=True to bake with the BMesh fallback"
            )
        raise ValueError(
            "Live (non-destructive) Volume SDF requires OpenVDB Geometry Nodes which are unavailable in this build; "
            "set bake_mesh=True to bake with the BMesh fallback"
        )

    if use_geometry_nodes and has_openvdb_nodes():
        backend = "openvdb_geonodes"
        mod, created_ng = _install_volume_geonodes_modifier(
            obj,
            voxel_size=voxel_size,
            dilate_m=dilate_m,
            smooth_iters=smooth_iters,
            operands=all_operands,
            operation=operation,
            track_id=track_id,
        )
        if bake_mesh:
            vl.update()
            depsgraph = vl.depsgraph or bpy.context.evaluated_depsgraph_get()
            eval_obj = obj.evaluated_get(depsgraph)
            eval_mesh = eval_obj.to_mesh()
            try:
                if len(eval_mesh.polygons) > 0:
                    bm = bmesh.new()
                    bm.from_mesh(eval_mesh)
                    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
                    _write_mesh_from_bmesh(obj, bm)
                    bm.free()
            finally:
                eval_obj.to_mesh_clear()
                obj.modifiers.remove(mod)
                if not callable(track_id) and created_ng is not None and created_ng.users == 0:
                    bpy.data.node_groups.remove(created_ng)
                created_ng = None
            v_cnt, f_cnt, non_manifold = _measure_evaluated_mesh(scene, obj, view_layer=vl)
        elif defer_modifier:
            deferred = True
            v_cnt, f_cnt, non_manifold = _measure_evaluated_mesh(scene, obj, view_layer=vl)
            obj.modifiers.remove(mod)
            if not callable(track_id) and created_ng is not None and created_ng.users == 0:
                bpy.data.node_groups.remove(created_ng)
            created_ng = None
            op_names = list(operand_live_names) if operand_live_names is not None else [o.name for o in all_operands]
            obj.data[PENDING_SDF_PROP] = json.dumps({
                "operation": operation,
                "operand_names": op_names,
                "voxel_size": float(voxel_size),
                "smooth_iters": int(smooth_iters),
                "dilate_mm": float(dilate_mm),
            }, sort_keys=True)
        else:
            v_cnt, f_cnt, non_manifold = _measure_evaluated_mesh(scene, obj, view_layer=vl)
    else:
        for op in all_operands:
            _apply_exact_boolean(scene, obj, op, operation, view_layer=vl)
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        if smooth_iters > 0 and len(bm.faces) < 1200:
            bmesh.ops.subdivide_edges(bm, edges=list(bm.edges), cuts=1, use_grid_fill=True)
        _taubin_smooth_and_dilate_bmesh(bm, smooth_iters=smooth_iters, dilate_m=dilate_m)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        _write_mesh_from_bmesh(obj, bm)
        bm.free()
        v_cnt, f_cnt, non_manifold = _measure_evaluated_mesh(scene, obj, view_layer=vl)

    return {
        "object": obj.name,
        "operation": operation,
        "backend": backend,
        "bake_mesh": bool(bake_mesh),
        "deferred_modifier": bool(deferred),
        "voxel_size": float(voxel_size),
        "smooth_iters": int(smooth_iters),
        "dilate_mm": float(dilate_mm),
        "vertices": v_cnt,
        "faces": f_cnt,
        "non_manifold_edges": non_manifold,
        "created_node_group": created_ng,
    }


def install_pending_volume_sdf_modifiers(live_scene, undo_journal=None, *, target_objects=None):
    """Install deferred non-destructive Volume SDF GeoNodes modifiers onto stage-owned committed live objects."""
    if bpy is None or live_scene is None or not has_openvdb_nodes():
        return []
    candidates = list(target_objects) if target_objects is not None else list(live_scene.objects)
    installed = []
    for obj in candidates:
        if obj is None or obj.type != "MESH" or obj.data is None or PENDING_SDF_PROP not in obj.data:
            continue
        raw = obj.data[PENDING_SDF_PROP]
        del obj.data[PENDING_SDF_PROP]
        try:
            spec = json.loads(str(raw))
        except (ValueError, TypeError):
            continue
        operands = [
            live_scene.objects.get(n)
            for n in (spec.get("operand_names") or ())
            if live_scene.objects.get(n) is not None
        ]
        prev_mod = obj.modifiers.get(SDF_MOD_NAME)
        prev_ng = prev_mod.node_group if (prev_mod and prev_mod.type == "NODES") else None
        mod, new_ng = _install_volume_geonodes_modifier(
            obj,
            voxel_size=float(spec.get("voxel_size", 0.025)),
            dilate_m=float(spec.get("dilate_mm", 0.0)) * 0.001,
            smooth_iters=int(spec.get("smooth_iters", 2)),
            operands=operands,
            operation=str(spec.get("operation", "UNION")),
        )
        installed_mod_name = mod.name
        if undo_journal is not None:
            def _rollback(target=obj, mod_name=installed_mod_name, old_ng=prev_ng, created_ng=new_ng):
                m = target.modifiers.get(mod_name)
                if old_ng is not None:
                    if m is None:
                        m = target.modifiers.new(mod_name, "NODES")
                    m.node_group = old_ng
                elif m is not None:
                    target.modifiers.remove(m)
                if created_ng is not None and created_ng.users == 0:
                    bpy.data.node_groups.remove(created_ng)
            undo_journal.append(_rollback)
        installed.append({"object": obj.name, "modifier": mod.name, "node_group": new_ng.name})
    return installed
