# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""COLLADA 1.4.1 (.dae) Blender scene exporter (restores Collada export removed in Blender 5.0)."""

import time

from .extra_exports_common import IdAllocator, atomic_write_and_verify, resolve_export_path, safe_texture_basename
from .extra_exports_dae_xml import build_dae_xml, sid, verify_dae_file  # noqa: F401
from .vrm_verify import default_forbidden_paths


def export_dae(window, filepath, *, selection_only=False, apply_modifiers=True, export_armatures=True,
               export_animations=False, up_axis="Z_UP"):
    """Export Blender scene to COLLADA 1.4.1 (.dae) with meshes, materials, hierarchy, skinning, and animations."""
    import bpy
    from mathutils import Matrix
    from .engine_export_state import preserve

    filepath = resolve_export_path(filepath)
    started = time.perf_counter()

    with preserve(window, object_mode=True, animation=True) as context:
        scene, layer = context.scene, context.view_layer
        selected = set(getattr(context, "selected_objects", None) or ())
        unit_scale = float(scene.unit_settings.scale_length if scene.unit_settings.system != "NONE" else 1.0)
        axis_conv = Matrix(((1, 0, 0, 0), (0, 0, 1, 0), (0, -1, 0, 0), (0, 0, 0, 1))) if up_axis == "Y_UP" else Matrix.Identity(4)
        axis_inv = axis_conv.inverted()
        ids = IdAllocator(allow_hyphen=True)

        images, img_by_name = [], {}
        materials, mat_by_name = [], {}

        def reg_material(mat):
            if mat is None:
                return None
            if mat.name in mat_by_name:
                return mat_by_name[mat.name]
            mid = ids.alloc(mat.name, "mat")
            eid = ids.alloc(mid, "eff", suffix="-effect")
            diffuse = list(mat.diffuse_color[:4])
            img_id = None
            tree = getattr(mat, "node_tree", None)
            if tree is not None:
                for nd in tree.nodes:
                    if nd.type == "BSDF_PRINCIPLED":
                        bc = nd.inputs["Base Color"]
                        alp = float(nd.inputs["Alpha"].default_value) if "Alpha" in nd.inputs else 1.0
                        diffuse = [float(bc.default_value[0]), float(bc.default_value[1]), float(bc.default_value[2]), alp]
                        if bc.is_linked and bc.links[0].from_node.type == "TEX_IMAGE" and bc.links[0].from_node.image:
                            im = bc.links[0].from_node.image
                            if im.name not in img_by_name:
                                iid = ids.alloc(im.name, "img")
                                img_by_name[im.name] = iid
                                fname = safe_texture_basename(im.filepath, im.name)
                                images.append({"id": iid, "name": im.name, "filename": fname})
                            img_id = img_by_name[im.name]
                        break
            materials.append({"id": mid, "effect_id": eid, "name": mat.name, "diffuse": diffuse, "image_id": img_id})
            mat_by_name[mat.name] = mid
            return mid

        arm_nodes, arm_joint_sids, arm_root_ids, anim_targets, arm_objs = {}, {}, {}, [], []
        for obj in scene.objects:
            if obj.type != "ARMATURE" or not obj.visible_get(view_layer=layer) or not export_armatures:
                continue
            if selection_only and obj not in selected:
                continue
            if not obj.data.bones:
                continue
            arm_objs.append(obj)
            aid = ids.alloc(obj.name, "arm")
            joint_sids_alloc = IdAllocator(allow_hyphen=False)
            sids = {}

            def build_joint(bone):
                jsid = joint_sids_alloc.alloc(bone.name, "joint")
                jid = ids.alloc(f"{aid}_{jsid}", "joint")
                sids[bone.name] = jsid
                lm = bone.parent.matrix_local.inverted() @ bone.matrix_local if bone.parent else bone.matrix_local
                lm = (axis_conv @ obj.matrix_world @ lm @ axis_inv) if bone.parent is None else (axis_conv @ lm @ axis_inv)
                anim_targets.append(("BONE", obj, bone.name, jid))
                return {"id": jid, "sid": jsid, "name": bone.name, "type": "JOINT",
                        "matrix": [list(row) for row in lm], "children": [build_joint(c) for c in bone.children]}

            roots = [build_joint(b) for b in obj.data.bones if b.parent is None]
            arm_nodes[obj.name] = {"id": aid, "name": obj.name, "type": "NODE",
                                   "matrix": [list(row) for row in Matrix.Identity(4)], "children": roots}
            arm_joint_sids[obj.name] = sids
            arm_root_ids[obj.name] = [r["id"] for r in roots]

        geometries, controllers = [], []
        rigid_nodes, rigid_objs, skinned_nodes = {}, {}, []
        for obj in scene.objects:
            if obj.type != "MESH" or not obj.visible_get(view_layer=layer) or (selection_only and obj not in selected):
                continue
            arm_mod = next((m for m in obj.modifiers if m.type == "ARMATURE" and m.object and m.object.name in arm_nodes), None)
            disabled_arms = []
            use_eval = bool(apply_modifiers)
            if use_eval and arm_mod is not None:
                for m in obj.modifiers:
                    if m.type == "ARMATURE" and m.show_viewport:
                        m.show_viewport = False
                        disabled_arms.append(m)
                if disabled_arms:
                    layer.update()
            try:
                depsgraph = context.evaluated_depsgraph_get() if use_eval else None
                eval_obj = obj.evaluated_get(depsgraph) if use_eval else obj
                mesh = eval_obj.to_mesh() if use_eval else obj.data
                try:
                    mesh.calc_loop_triangles()
                    if not mesh.loop_triangles:
                        continue
                    gid = ids.alloc(obj.name, "geo", suffix="-mesh")
                    positions = [tuple((axis_conv @ v.co)[:3]) for v in mesh.vertices]
                    c_norms = getattr(mesh, "corner_normals", None)
                    a3 = axis_conv.to_3x3()
                    if c_norms is not None and len(c_norms) == len(mesh.loops):
                        normals = [tuple((a3 @ c_norms[li].vector).normalized()[:3]) for li in range(len(mesh.loops))]
                        per_corner_norm = True
                    else:
                        normals = [tuple((a3 @ lt.normal).normalized()[:3]) for lt in mesh.loop_triangles]
                        per_corner_norm = False
                    uv_layer = mesh.uv_layers.active
                    uvs = [(float(uv_layer.data[li].uv[0]), float(uv_layer.data[li].uv[1])) for li in range(len(mesh.loops))] if uv_layer else []
                    ca = (mesh.color_attributes.active_color or mesh.color_attributes[0]) if mesh.color_attributes else None
                    col_domain = ca.domain if ca is not None else None
                    if col_domain == "CORNER" and len(ca.data) == len(mesh.loops):
                        cols = [tuple(float(c) for c in d.color[:4]) for d in ca.data]
                    elif col_domain == "POINT" and len(ca.data) == len(mesh.vertices):
                        cols = [tuple(float(c) for c in d.color[:4]) for d in ca.data]
                    else:
                        cols, col_domain = [], None

                    obj_mats = [s.material for s in obj.material_slots] if obj.material_slots else list(mesh.materials)
                    slot_mats = [reg_material(m) for m in obj_mats]
                    groups = {}
                    for ti, lt in enumerate(mesh.loop_triangles):
                        mid = slot_mats[lt.material_index] if 0 <= lt.material_index < len(slot_mats) else ""
                        g_list = groups.setdefault(mid or "", [])
                        for k in range(3):
                            vi, li = int(lt.vertices[k]), int(lt.loops[k])
                            rec = [vi, li if per_corner_norm else ti]
                            if uvs:
                                rec.append(li)
                            if cols:
                                rec.append(li if col_domain == "CORNER" else vi)
                            g_list.append(rec)

                    geometries.append({
                        "id": gid, "name": obj.name, "positions": positions, "normals": normals,
                        "uvs": uvs, "colors": cols,
                        "triangle_groups": [{"material_symbol": m, "indices": i} for m, i in groups.items()],
                    })
                    mat_binds = [(m, m) for m in groups if m]
                    nid = ids.alloc(obj.name, "node")
                    m_world = axis_conv @ obj.matrix_world @ axis_inv

                    if arm_mod is not None:
                        arm_obj = arm_mod.object
                        cid = ids.alloc(obj.name, "ctrl", suffix="-skin")
                        sids = arm_joint_sids[arm_obj.name]
                        bones_list = [b for b in arm_obj.data.bones if b.name in sids]
                        j_index = {b.name: i for i, b in enumerate(bones_list)}
                        ibms = [[list(r) for r in (axis_conv @ (arm_obj.matrix_world @ b.matrix_local) @ axis_inv).inverted()] for b in bones_list]
                        vg_to_j = {vg.index: j_index[vg.name] for vg in obj.vertex_groups if vg.name in j_index}
                        weights_arr, vcounts, vpairs = [], [], []
                        for v in mesh.vertices:
                            pairs = sorted([(vg_to_j[g.group], float(g.weight)) for g in v.groups if g.group in vg_to_j and g.weight > 1e-6], key=lambda x: -x[1])[:4]
                            s = sum(w for _, w in pairs)
                            if not pairs or s <= 1e-6:
                                vcounts.append(0)
                            else:
                                vcounts.append(len(pairs))
                                for ji, w in pairs:
                                    weights_arr.append(w / s)
                                    vpairs.extend((ji, len(weights_arr) - 1))
                        if not weights_arr:
                            weights_arr = [1.0]
                        controllers.append({
                            "id": cid, "name": f"{obj.name}_skin", "geometry_id": gid,
                            "bind_shape_matrix": [list(r) for r in m_world],
                            "joints": [sids[b.name] for b in bones_list], "inv_bind_matrices": ibms,
                            "weights": weights_arr, "vcounts": vcounts, "vpairs": vpairs,
                        })
                        skinned_nodes.append({
                            "id": nid, "name": obj.name, "type": "NODE",
                            "matrix": [list(r) for r in Matrix.Identity(4)], "controller_id": cid,
                            "skeletons": arm_root_ids[arm_obj.name], "material_binds": mat_binds, "children": [],
                        })
                    else:
                        rigid_objs[obj.name] = obj
                        rigid_nodes[obj.name] = {
                            "id": nid, "name": obj.name, "type": "NODE", "matrix": [list(r) for r in m_world],
                            "geometry_id": gid, "material_binds": mat_binds, "children": [],
                        }
                finally:
                    if use_eval:
                        eval_obj.to_mesh_clear()
            finally:
                for m in disabled_arms:
                    m.show_viewport = True
                if disabled_arms:
                    layer.update()

        # Reconstruct parent-child hierarchy among exported rigid mesh nodes.
        scene_nodes = list(arm_nodes.values()) + skinned_nodes
        for oname, nd in rigid_nodes.items():
            obj = rigid_objs[oname]
            p = obj.parent
            if p is not None and p.name in rigid_nodes:
                lm = axis_conv @ (p.matrix_world.inverted_safe() @ obj.matrix_world) @ axis_inv
                nd["matrix"] = [list(r) for r in lm]
                rigid_nodes[p.name]["children"].append(nd)
                anim_targets.append(("OBJ_LOCAL", obj, p, nd["id"]))
            else:
                scene_nodes.append(nd)
                anim_targets.append(("OBJ", obj, None, nd["id"]))

        animations = []
        if export_animations and anim_targets and scene.frame_end >= scene.frame_start:
            old_pose_states = [(a, a.data.pose_position) for a in arm_objs]
            try:
                for a, _ in old_pose_states:
                    a.data.pose_position = "POSE"
                fps = scene.render.fps / scene.render.fps_base
                frames = list(range(scene.frame_start, scene.frame_end + 1))
                times = [(fr - scene.frame_start) / fps for fr in frames]
                samples = {tid: [] for _, _, _, tid in anim_targets}
                for fr in frames:
                    scene.frame_set(fr)
                    for kind, obj, ref, tid in anim_targets:
                        if kind == "OBJ":
                            mat = axis_conv @ obj.matrix_world @ axis_inv
                        elif kind == "OBJ_LOCAL":
                            mat = axis_conv @ (ref.matrix_world.inverted_safe() @ obj.matrix_world) @ axis_inv
                        else:
                            pb = obj.pose.bones[ref]
                            lm = pb.parent.matrix.inverted() @ pb.matrix if pb.parent else obj.matrix_world @ pb.matrix
                            mat = axis_conv @ lm @ axis_inv
                        samples[tid].append([list(r) for r in mat])
                for _, _, _, tid in anim_targets:
                    mats = samples[tid]
                    if len(mats) >= 2 and any(mats[k] != mats[0] for k in range(1, len(mats))):
                        animations.append({"id": ids.alloc(f"anim_{tid}", "anim"), "target_node_id": tid, "times": times, "matrices": mats})
            finally:
                for a, old_pos in old_pose_states:
                    a.data.pose_position = old_pos

        if not geometries and not arm_nodes:
            raise ValueError("No visible meshes or armatures to export as COLLADA.")
        xml_bytes = build_dae_xml({
            "up_axis": up_axis, "unit_scale": unit_scale, "images": images, "materials": materials,
            "geometries": geometries, "controllers": controllers, "nodes": scene_nodes, "animations": animations,
        })
        forbidden = default_forbidden_paths(bpy.data.filepath)

        def _write(path):
            with open(path, "wb") as fh:
                fh.write(xml_bytes)

        readback, size = atomic_write_and_verify(
            filepath, _write, lambda p: verify_dae_file(p, forbidden_paths=forbidden), label="COLLADA",
        )

    return {
        "format": "DAE", "verified": readback["verified"], "verdict": readback["verdict"],
        "bytes": size, "export_ms": round((time.perf_counter() - started) * 1000.0, 1),
        "readback": readback, "stats": readback["stats"],
    }
