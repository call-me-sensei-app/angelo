# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""MikuMikuDance PMX 2.0 (.pmx) Blender scene exporter."""

import os
import time

from .extra_exports_common import atomic_write_and_verify, resolve_export_path, safe_texture_basename
from .extra_exports_pmx_bin import VRM_TO_MMD_BONE, build_pmx_bytes, verify_pmx_file  # noqa: F401
from .vrm_mapping import auto_map_humanoid_bones
from .vrm_spec import linear_to_srgb


def _srgb4(rgba):
    return (linear_to_srgb(rgba[0]), linear_to_srgb(rgba[1]), linear_to_srgb(rgba[2]),
            max(0.0, min(1.0, float(rgba[3] if len(rgba) > 3 else 1.0))))


def export_pmx(window, filepath, *, selection_only=False, mmd_scale=12.5, export_morphs=True, map_japanese_bones=True):
    """Export rigged character meshes, standard MMD skeleton, sRGB materials, and morphs to PMX 2.0 (.pmx)."""
    from . import skeleton_facts, skeleton_roles
    from .engine_export_state import preserve
    from .vrm_gather import _read_user_humanoid, find_target_armature

    filepath = resolve_export_path(filepath)
    started = time.perf_counter()

    def to_mmd(pt):
        return (float(pt[0]) * mmd_scale, float(pt[2]) * mmd_scale, float(pt[1]) * mmd_scale)

    def to_mmd_nrm(n):
        return (float(n[0]), float(n[2]), float(n[1]))

    with preserve(window, object_mode=True) as context:
        scene, layer = context.scene, context.view_layer
        selected = set(getattr(context, "selected_objects", None) or ())
        arm = find_target_armature(context, selection_only=selection_only)
        meshes = [o for o in scene.objects if o.type == "MESH" and o.visible_get(view_layer=layer)
                  and (not selection_only or o in selected)]
        if not meshes:
            raise ValueError("No visible meshes to export as PMX.")

        bones, bone_idx_by_name = [], {}
        if arm is not None and arm.data.bones:
            bnames = [b.name for b in arm.data.bones]
            pmap = {b.name: (b.parent.name if b.parent else None) for b in arm.data.bones}
            geo_roles = {}
            try:
                rig = skeleton_facts.gather(scene, arm)["rig"]
                mp = skeleton_roles.map_roles(rig)
                geo_roles = {r: rig.names[i] for r, i in mp.roles.items()}
            except Exception:
                pass
            existing_hb = _read_user_humanoid(arm)
            hb_map = auto_map_humanoid_bones(bnames, pmap, geo_roles, existing_hb) if map_japanese_bones else {}
            inv_hb = {bn: role for role, bn in hb_map.items()}
            ordered, visited = [], set()

            def visit(b):
                if b.name in visited:
                    return
                if b.parent:
                    visit(b.parent)
                visited.add(b.name)
                ordered.append(b)

            for b in arm.data.bones:
                visit(b)

            # Standard MMD root hierarchy: 全ての親 (0) -> センター (1) -> siblings 下半身 (hips) & 上半身 (spine).
            bones.append({"name": "全ての親", "name_en": "root", "pos": (0.0, 0.0, 0.0), "parent": -1, "tail": (0.0, 1.0, 0.0)})
            hips_bname = hb_map.get("hips")
            spine_bname = hb_map.get("spine")
            hips_pos = (0.0, 0.0, 0.0)
            if hips_bname and hips_bname in arm.data.bones:
                hp = to_mmd(arm.matrix_world @ arm.data.bones[hips_bname].head_local)
                hips_pos = (0.0, hp[1], 0.0)
            has_center_bone = any(b.name == "センター" for b in ordered)
            center_idx = 0
            if not has_center_bone:
                center_idx = len(bones)
                bones.append({"name": "センター", "name_en": "center", "pos": hips_pos, "parent": 0, "tail": (0.0, 1.0, 0.0)})

            for b in ordered:
                bone_idx_by_name[b.name] = len(bones)
                role = inv_hb.get(b.name)
                jp, en = VRM_TO_MMD_BONE.get(role, (b.name, b.name))
                h, t = to_mmd(arm.matrix_world @ b.head_local), to_mmd(arm.matrix_world @ b.tail_local)
                if b.name == spine_bname and not has_center_bone:
                    parent_idx = center_idx
                elif b.parent is None:
                    parent_idx = center_idx if (b.name == hips_bname and not has_center_bone) else 0
                else:
                    parent_idx = bone_idx_by_name.get(b.parent.name, center_idx)
                bones.append({
                    "name": jp, "name_en": en, "pos": h, "parent": parent_idx,
                    "tail": (t[0] - h[0], t[1] - h[1], t[2] - h[2]),
                })
        else:
            bones.append({"name": "センター", "name_en": "center", "pos": (0.0, 0.0, 0.0), "parent": -1, "tail": (0.0, 1.0, 0.0)})

        verts, faces, textures, tex_map, materials, morph_offsets = [], [], [], {}, [], {}
        for obj in meshes:
            mesh = obj.data
            mesh.calc_loop_triangles()
            if not mesh.loop_triangles:
                continue
            wmat = obj.matrix_world
            nmat = wmat.to_3x3().inverted_safe().transposed()
            uv_lay = mesh.uv_layers.active
            c_norms = getattr(mesh, "corner_normals", None)
            has_cnorm = bool(c_norms is not None and len(c_norms) == len(mesh.loops))
            vg_to_b = {vg.index: bone_idx_by_name[vg.name] for vg in obj.vertex_groups if vg.name in bone_idx_by_name}
            v_weights = []
            for v in mesh.vertices:
                pairs = sorted([(vg_to_b[g.group], float(g.weight)) for g in v.groups if g.group in vg_to_b and g.weight > 1e-6], key=lambda x: -x[1])[:4]
                s = sum(w for _, w in pairs)
                v_weights.append([(bi, w / s) for bi, w in pairs] if s > 1e-6 else [(0, 1.0)])

            vert_split_map, orig_to_pmx_verts = {}, [[] for _ in range(len(mesh.vertices))]
            slot_mats = [s.material for s in obj.material_slots] if obj.material_slots else list(mesh.materials)
            by_mat = {}
            for lt in mesh.loop_triangles:
                by_mat.setdefault(lt.material_index, []).append(lt)

            for mi, lts in by_mat.items():
                mat = slot_mats[mi] if 0 <= mi < len(slot_mats) else None
                mname = mat.name if mat else f"{obj.name}_Mat"
                diff, t_idx = (0.85, 0.85, 0.85, 1.0), -1
                if mat is not None:
                    diff = _srgb4(mat.diffuse_color[:4])
                    tree = getattr(mat, "node_tree", None)
                    if tree is not None:
                        for nd in tree.nodes:
                            if nd.type == "BSDF_PRINCIPLED":
                                bc = nd.inputs["Base Color"]
                                alp = float(nd.inputs["Alpha"].default_value) if "Alpha" in nd.inputs else 1.0
                                diff = _srgb4((bc.default_value[0], bc.default_value[1], bc.default_value[2], alp))
                                if bc.is_linked and bc.links[0].from_node.type == "TEX_IMAGE" and bc.links[0].from_node.image:
                                    im = bc.links[0].from_node.image
                                    tname = safe_texture_basename(im.filepath, im.name)
                                    if tname not in tex_map:
                                        tex_map[tname] = len(textures)
                                        textures.append(tname)
                                    t_idx = tex_map[tname]
                                    diff = (1.0, 1.0, 1.0, alp)
                                break
                            if nd.type == "BSDF_TOON":
                                diff = _srgb4(nd.inputs["Color"].default_value[:4])

                start_f = len(faces)
                flip_order = (0, 1, 2) if wmat.determinant() < 0.0 else (0, 2, 1)
                for lt in lts:
                    for k in flip_order:
                        vi, li = int(lt.vertices[k]), int(lt.loops[k])
                        uv = (float(uv_lay.data[li].uv[0]), 1.0 - float(uv_lay.data[li].uv[1])) if uv_lay else (0.0, 0.0)
                        raw_n = c_norms[li].vector if has_cnorm else mesh.vertices[vi].normal
                        nrm = to_mmd_nrm((nmat @ raw_n).normalized())
                        key = (vi, round(uv[0], 5), round(uv[1], 5), round(nrm[0], 4), round(nrm[1], 4), round(nrm[2], 4))
                        pvi = vert_split_map.get(key)
                        if pvi is None:
                            pvi = len(verts)
                            vert_split_map[key] = pvi
                            orig_to_pmx_verts[vi].append(pvi)
                            verts.append({
                                "pos": to_mmd(wmat @ mesh.vertices[vi].co),
                                "normal": nrm, "uv": uv, "weights": v_weights[vi],
                            })
                        faces.append(pvi)
                materials.append({"name": mname, "diffuse": diff, "texture_index": t_idx, "face_index_count": len(faces) - start_f})

            if export_morphs and mesh.shape_keys and len(mesh.shape_keys.key_blocks) > 1:
                lin = wmat.to_3x3()
                basis_default = mesh.shape_keys.key_blocks[0].data
                for kb in mesh.shape_keys.key_blocks[1:]:
                    rel = kb.relative_key.data if getattr(kb, "relative_key", None) is not None else basis_default
                    off_list = morph_offsets.setdefault(kb.name, [])
                    for vi, pvis in enumerate(orig_to_pmx_verts):
                        if not pvis:
                            continue
                        delta_b = kb.data[vi].co - rel[vi].co
                        if delta_b.length_squared < 1e-10:
                            continue
                        d_mmd = to_mmd(lin @ delta_b)
                        for pvi in pvis:
                            off_list.append((pvi, d_mmd[0], d_mmd[1], d_mmd[2]))

        if not verts or not faces:
            raise ValueError("No visible triangle geometry to export as PMX.")
        morphs = [{"name": k, "name_en": k, "offsets": v} for k, v in morph_offsets.items() if v]
        model_name = os.path.splitext(os.path.basename(filepath))[0] or (arm.name if arm else scene.name)
        pmx_bytes = build_pmx_bytes({
            "name": model_name, "name_en": model_name, "vertices": verts, "faces": faces,
            "textures": textures, "materials": materials, "bones": bones, "morphs": morphs,
        })

        def _write(path):
            with open(path, "wb") as fh:
                fh.write(pmx_bytes)

        readback, size = atomic_write_and_verify(filepath, _write, verify_pmx_file, label="PMX")

    return {
        "format": "PMX", "verified": readback["verified"], "verdict": readback["verdict"],
        "bytes": size, "export_ms": round((time.perf_counter() - started) * 1000.0, 1),
        "readback": readback, "stats": readback["stats"],
    }
