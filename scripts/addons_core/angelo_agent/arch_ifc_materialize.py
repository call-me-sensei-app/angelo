# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender scene materializer for OpenBIM IFC imports (local origins, instancing, opening cuts, materials & hierarchy)."""

from __future__ import annotations

import hashlib
import uuid

import bmesh
import bpy
from mathutils import Matrix, Vector


def ensure_ifc_collection(scene, storey_name, ifc_class):
    """Organize imported BIM elements cleanly into Storey -> Category sub-collections."""
    st_label = str(storey_name or "BIM_Site").strip() or "BIM_Site"
    cat = str(ifc_class or "IFC").replace("IFC", "").replace("STANDARDCASE", "").title() or "Elements"
    st_col = bpy.data.collections.get(st_label)
    if st_col is None:
        st_col = bpy.data.collections.new(st_label)
        scene.collection.children.link(st_col)
    sub_name = f"{st_label}_{cat}"
    sub_col = bpy.data.collections.get(sub_name)
    if sub_col is None:
        sub_col = bpy.data.collections.new(sub_name)
        st_col.children.link(sub_col)
    return sub_col


def ensure_ifc_material(mat_name):
    """Return or create a clean Principled BSDF material for an imported IFC material name."""
    if not mat_name:
        return None
    mat = bpy.data.materials.get(mat_name)
    if mat is None:
        mat = bpy.data.materials.new(mat_name)
        mat.use_nodes = True
        bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is not None:
            low = mat_name.lower()
            if "glass" in low or "glaz" in low:
                bsdf.inputs["Base Color"].default_value = (0.78, 0.88, 0.92, 1.0)
                bsdf.inputs["Roughness"].default_value = 0.05
                if "Transmission Weight" in bsdf.inputs:
                    bsdf.inputs["Transmission Weight"].default_value = 0.92
            elif "wood" in low or "oak" in low or "timber" in low:
                bsdf.inputs["Base Color"].default_value = (0.38, 0.24, 0.14, 1.0)
                bsdf.inputs["Roughness"].default_value = 0.45
            elif "metal" in low or "alum" in low or "steel" in low:
                bsdf.inputs["Base Color"].default_value = (0.62, 0.64, 0.67, 1.0)
                bsdf.inputs["Metallic"].default_value = 0.9
                bsdf.inputs["Roughness"].default_value = 0.28
            elif "concrete" in low or "plaster" in low or "gypsum" in low:
                bsdf.inputs["Base Color"].default_value = (0.76, 0.75, 0.72, 1.0)
                bsdf.inputs["Roughness"].default_value = 0.72
    return mat


def cut_wall_openings_bmesh(scene, wall_obj, openings):
    """Cut IFCRELVOIDSELEMENT opening solids out of host wall mesh cleanly via Blender Exact Boolean."""
    if not openings or wall_obj.type != "MESH" or wall_obj.data is None:
        return 0
    inv_w = wall_obj.matrix_world.inverted_safe()
    cut_cnt = 0
    for op_info in openings:
        wg = op_info.get("world_geom")
        if not wg or not wg[0] or not wg[1]:
            continue
        op_pts, op_tris = wg
        local_pts = [tuple(inv_w @ Vector(pt)) for pt in op_pts]
        cname = f"__Angelo_IFCVoid_{op_info.get('id', cut_cnt)}"
        c_me = bpy.data.meshes.new(cname)
        c_me.from_pydata(local_pts, [], op_tris)
        c_me.update()
        c_ob = bpy.data.objects.new(cname, c_me)
        c_ob.matrix_world = wall_obj.matrix_world.copy()
        scene.collection.objects.link(c_ob)
        mod = wall_obj.modifiers.new(cname, "BOOLEAN")
        mod.operation = "DIFFERENCE"
        mod.solver = "EXACT"
        mod.object = c_ob
        ev_me = None
        try:
            dg = bpy.context.evaluated_depsgraph_get()
            dg.update()
            ev_ob = wall_obj.evaluated_get(dg)
            ev_me = bpy.data.meshes.new_from_object(ev_ob)
            if len(ev_me.polygons) > 0:
                bm = bmesh.new()
                try:
                    bm.from_mesh(ev_me)
                    bm.to_mesh(wall_obj.data)
                finally:
                    bm.free()
                wall_obj.data.update()
                cut_cnt += 1
        except Exception as exc:
            wall_obj["angelo_ifc_opening_cut_error"] = str(exc)[:200]
        finally:
            if ev_me is not None:
                try:
                    bpy.data.meshes.remove(ev_me)
                except Exception:
                    pass
            if mod.name in wall_obj.modifiers:
                wall_obj.modifiers.remove(mod)
            bpy.data.objects.remove(c_ob, do_unlink=True)
            bpy.data.meshes.remove(c_me)
    return cut_cnt


def materialize_ifc_elements(scene, parsed, *, cut_openings=True, organize_collections=True, instance_types=True, source_path=""):
    """Create Blender mesh objects with local origins, Type instancing, opening cuts, materials & Storey hierarchy."""
    created = []
    shared_meshes = {}
    batch_id = uuid.uuid4().hex[:12]
    src_str = str(source_path or parsed.get("source_path") or "")
    for el in parsed["elements"]:
        local_geom = el.get("local_geom")
        geom = local_geom or el.get("geom")
        if not geom:
            continue
        pts, tris = geom
        if not pts or not tris:
            continue

        mesh_key = None
        if instance_types and local_geom and not el.get("openings"):
            h = hashlib.blake2b(digest_size=12)
            for p in pts:
                h.update(f"{round(p[0], 4)},{round(p[1], 4)},{round(p[2], 4)};".encode("ascii"))
            h.update(f"|{len(tris)}|{el.get('material_name', '')}".encode("ascii"))
            mesh_key = (el.get("type_id") or el.get("ifc_class"), h.hexdigest())

        me = shared_meshes.get(mesh_key) if mesh_key is not None else None
        if me is None:
            me = bpy.data.meshes.new(f"{el['name']}_IFCMesh")
            me.from_pydata(pts, [], tris)
            me.update()
            mat = ensure_ifc_material(el.get("material_name"))
            if mat is not None:
                me.materials.append(mat)
            if mesh_key is not None:
                shared_meshes[mesh_key] = me

        ob = bpy.data.objects.new(el["name"], me)
        if local_geom and el.get("world_matrix"):
            ob.matrix_world = Matrix(el["world_matrix"])
        ob["angelo_cad_imported"] = True
        ob["angelo_import_batch_id"] = batch_id
        if src_str:
            ob["angelo_import_source_path"] = src_str
        ob["angelo_ifc_class"] = el["ifc_class"]
        if el.get("global_id"):
            ob["angelo_ifc_guid"] = str(el["global_id"])
        if el.get("revit_element_id"):
            ob["angelo_revit_element_id"] = str(el["revit_element_id"])
        if el.get("family_type"):
            ob["angelo_bim_family_type"] = str(el["family_type"])
        if el.get("host_wall_name"):
            ob["angelo_bim_host_wall"] = str(el["host_wall_name"])
        if el.get("opening_global_id"):
            ob["angelo_ifc_opening_guid"] = str(el["opening_global_id"])
        if el.get("storey"):
            ob["angelo_bim_storey"] = str(el["storey"])
        if el.get("openings"):
            ob["angelo_ifc_opening_count"] = len(el["openings"])
        for k, v in el.get("props", {}).items():
            ob[f"ifc_{k}"] = v
        target_col = ensure_ifc_collection(scene, el.get("storey"), el.get("ifc_class")) if organize_collections else scene.collection
        target_col.objects.link(ob)
        if cut_openings and el.get("openings"):
            cut_wall_openings_bmesh(scene, ob, el["openings"])
        created.append(ob)
    return created
