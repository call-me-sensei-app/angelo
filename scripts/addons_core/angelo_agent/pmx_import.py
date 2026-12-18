# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""PMX import: Blender data from ``pmx_format``'s reading of a MikuMikuDance model. Main thread.

Contract: doc/angelo/pmx_import.rst. One mesh object (a material slot per PMX material, in file order, covering its
faces), an armature (bones with their parents and tails, IK constraints with angle limits, and 付与 inherited
rotation/translation constraints), vertex groups with the file's weights, vertex morphs as shape keys (memoized
group morphs expanded into them), the main UV map and custom normals.

Axes: MMD is left-handed and Y up; Blender is right-handed and Z up. A point (x, y, z) becomes (x, z, y) times the
scale (default 0.08: one MMD unit is about 8 cm). That swap is a reflection, so it reverses every triangle's winding;
faces are written as (a, c, b) so front faces stay front. A UV's V is flipped (the format's V runs down the image).

What doesn't carry over is counted in the result (``not_carried``) and never half-made: bone, UV, material, flip and
impulse morphs, rigid bodies, joints, soft bodies, SDEF and QDEF skinning (made as linear weights), toon and sphere
textures (named in custom properties). Results carry names and texture paths as the file writes them, never a path
on this computer.
"""

import json
import math
import os

import bpy
from mathutils import Matrix
import numpy as np

from . import material_display_sync, pmx_format

DEFAULT_SCALE = 0.08
MAX_GROUP_DEPTH = 8
MAX_GROUP_LEAVES = 256
MIN_BONE_LENGTH = 0.01   # In MMD units, for a bone whose tail sits on its head.
MIN_BLENDER_BONE_LENGTH = 1e-3  # Minimum post-scale bone length in Blender metres.
# MMD rotation axes (X, Y, Z) map to Blender armature axes (-X, -Z, -Y).
_MMD_ROT_AXES_TO_BLENDER = Matrix(((-1.0, 0.0, 0.0), (0.0, 0.0, -1.0), (0.0, -1.0, 0.0)))
_ALPHA_FORMATS = frozenset({"PNG", "TARGA", "TARGA_RAW", "TIFF", "WEBP", "OPEN_EXR", "OPEN_EXR_MULTILAYER", "DDS"})


class PmxImportError(RuntimeError):
    """The file couldn't be imported; nothing was added to the file."""


def _axes(vector, scale):
    x, y, z = vector
    return (x * scale, z * scale, y * scale)


def _srgb_to_linear(value):
    c = max(0.0, float(value))
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _unique(names):
    """Names made unique in Blender's way of limiting length (63 bytes), in order."""
    out, seen = [], set()
    for index, name in enumerate(names):
        base = (name or "item_%d" % index).encode("utf-8")[:56].decode("utf-8", "ignore")
        candidate, number = base, 1
        while candidate in seen:
            candidate = "%s.%03d" % (base, number)
            number += 1
        seen.add(candidate)
        out.append(candidate)
    return out


def _image_may_have_alpha(image):
    if image is None:
        return False
    if getattr(image, "file_format", "") in _ALPHA_FORMATS:
        return True
    return os.path.splitext(getattr(image, "filepath", "") or "")[1].lower() in (
        ".png", ".tga", ".tif", ".tiff", ".webp", ".dds", ".exr")


def _material(entry, name, textures, folder, missing, created_images):
    material = bpy.data.materials.new(name)
    material.use_backface_culling = not entry["double_sided"]
    tree = material.node_tree
    if tree is None:   # Blender 5 materials always have nodes; older needs use_nodes.
        material.use_nodes = True
        tree = material.node_tree
    principled = next((node for node in tree.nodes if node.type == 'BSDF_PRINCIPLED'), None)
    r, g, b, a = entry["diffuse"]
    lr, lg, lb = _srgb_to_linear(r), _srgb_to_linear(g), _srgb_to_linear(b)
    a = max(0.0, min(1.0, float(a)))
    if principled is not None:
        principled.inputs["Base Color"].default_value = (lr, lg, lb, 1.0)
        principled.inputs["Alpha"].default_value = a
        principled.inputs["Roughness"].default_value = 0.6
    if 0 <= entry["texture"] < len(textures) and principled is not None:
        relative = textures[entry["texture"]]
        path = pmx_format.texture_path(folder, relative)   # Windows separators, case, and containment.
        if path is not None:
            try:
                from .v300_path_guard import current_server_scope, require_read_path
                if current_server_scope() is not None:
                    require_read_path(path)
            except Exception:
                path = None
        if path is not None:
            before_imgs = set(bpy.data.images)
            try:
                img = bpy.data.images.load(path, check_existing=True)
            except (RuntimeError, OSError):
                img = None
            if img is None:
                if relative not in missing:
                    missing.append(relative)
            else:
                if img not in before_imgs:
                    created_images.append(img)
                node = tree.nodes.new("ShaderNodeTexImage")
                node.location = (-520, 300)
                node.image = img
                if abs(lr - 1.0) > 1e-3 or abs(lg - 1.0) > 1e-3 or abs(lb - 1.0) > 1e-3:
                    mix = tree.nodes.new("ShaderNodeMix")
                    mix.data_type, mix.blend_type, mix.location = 'RGBA', 'MULTIPLY', (-240, 300)
                    mix.inputs["Factor"].default_value, mix.inputs["B"].default_value = 1.0, (lr, lg, lb, 1.0)
                    tree.links.new(node.outputs["Color"], mix.inputs["A"])
                    tree.links.new(mix.outputs["Result"], principled.inputs["Base Color"])
                else:
                    tree.links.new(node.outputs["Color"], principled.inputs["Base Color"])
                tex_alpha = _image_may_have_alpha(img)
                if tex_alpha and a < 0.999:
                    amul = tree.nodes.new("ShaderNodeMath")
                    amul.operation, amul.location, amul.inputs[1].default_value = 'MULTIPLY', (-240, 80), a
                    tree.links.new(node.outputs["Alpha"], amul.inputs[0])
                    tree.links.new(amul.outputs["Value"], principled.inputs["Alpha"])
                elif tex_alpha:
                    tree.links.new(node.outputs["Alpha"], principled.inputs["Alpha"])
        elif relative not in missing:
            missing.append(relative)
    material["pmx"] = json.dumps({key: entry[key] for key in ("specular", "specular_power", "ambient", "edge",
                                                              "edge_colour", "edge_size", "sphere", "sphere_mode",
                                                              "toon")})
    if 0 <= entry["sphere"] < len(textures):
        material["pmx_sphere_texture"] = textures[entry["sphere"]]
    if not entry["toon"]["shared"] and 0 <= entry["toon"]["index"] < len(textures):
        material["pmx_toon_texture"] = textures[entry["toon"]["index"]]
    return material


def _expand_group(morphs, index, *, _memo=None, _visiting=None, depth=0):
    """Return memoized ``{vertex_morph_index: total_influence}`` for a group morph (cycle-safe, O(N))."""
    if _memo is None:
        _memo = {}
    if _visiting is None:
        _visiting = set()
    if depth > MAX_GROUP_DEPTH or index in _visiting or not (0 <= index < len(morphs)):
        return {}
    if index in _memo:
        return _memo[index]
    morph = morphs[index]
    if morph["kind"] == "vertex":
        res = {index: 1.0}
        _memo[index] = res
        return res
    if morph["kind"] != "group":
        return {}
    _visiting.add(index)
    total = {}
    try:
        for offset in morph["offsets"]:
            child = _expand_group(morphs, offset["morph"], _memo=_memo, _visiting=_visiting, depth=depth + 1)
            inf = float(offset["influence"])
            for found, value in child.items():
                if found not in total and len(total) >= MAX_GROUP_LEAVES:
                    continue
                total[found] = total.get(found, 0.0) + value * inf
    finally:
        _visiting.discard(index)
    _memo[index] = total
    return total


def _apply_pmx_ik_limits(pose_bone, data_bone, limits):
    """Map PMX Euler IK limits ``(min_mmd, max_mmd)`` into PoseBone local IK limits and axis locks."""
    if not limits or pose_bone is None or data_bone is None:
        return False
    lo_m, hi_m = limits
    # Ensure lo <= hi per MMD axis.
    lo = [min(float(lo_m[k]), float(hi_m[k])) for k in range(3)]
    hi = [max(float(lo_m[k]), float(hi_m[k])) for k in range(3)]
    b_inv = data_bone.matrix_local.to_3x3().inverted_safe()
    m = b_inv @ _MMD_ROT_AXES_TO_BLENDER
    axes = ("x", "y", "z")
    for j, ax in enumerate(axes):
        a, b = 0.0, 0.0
        for k in range(3):
            c = float(m[j][k])
            v1, v2 = c * lo[k], c * hi[k]
            a += min(v1, v2)
            b += max(v1, v2)
        if abs(a) < 1e-4 and abs(b) < 1e-4:
            setattr(pose_bone, f"lock_ik_{ax}", True)
            setattr(pose_bone, f"use_ik_limit_{ax}", False)
        else:
            setattr(pose_bone, f"lock_ik_{ax}", False)
            setattr(pose_bone, f"use_ik_limit_{ax}", True)
            setattr(pose_bone, f"ik_min_{ax}", max(-math.pi, a))
            setattr(pose_bone, f"ik_max_{ax}", min(math.pi, b))
    return True


def _apply_pmx_inherit(arm_obj, pose_bone, bone_names, inherit, self_index):
    """Apply PMX 付与 (inherited rotation and/or translation) as local-space Blender constraints."""
    parent_idx = inherit.get("parent", -1)
    inf = float(inherit.get("influence", 0.0))
    if not (0 <= parent_idx < len(bone_names)) or parent_idx == self_index or abs(inf) <= 1e-6:
        return False, False
    subtarget = bone_names[parent_idx]
    clamped = min(1.0, abs(inf))
    neg = inf < 0.0
    over_one = abs(inf) > 1.0 + 1e-4
    applied = False
    if inherit.get("rotation"):
        con = pose_bone.constraints.new('COPY_ROTATION')
        con.name = "PMX Inherit Rot"
        con.target = arm_obj
        con.subtarget = subtarget
        con.target_space = 'LOCAL'
        con.owner_space = 'LOCAL'
        if hasattr(con, "mix_mode"):
            con.mix_mode = 'AFTER'
        con.invert_x = neg
        con.invert_y = neg
        con.invert_z = neg
        con.influence = clamped
        applied = True
    if inherit.get("translation"):
        con = pose_bone.constraints.new('COPY_LOCATION')
        con.name = "PMX Inherit Loc"
        con.target = arm_obj
        con.subtarget = subtarget
        con.target_space = 'LOCAL'
        con.owner_space = 'LOCAL'
        con.use_offset = True
        con.invert_x = neg
        con.invert_y = neg
        con.invert_z = neg
        con.influence = clamped
        applied = True
    return applied, over_one


def build(context, data, name, folder, scale=DEFAULT_SCALE, english=False, _owned=None):
    """Make the model's objects from ``data`` (``pmx_format.read_bytes``) in the active collection; the result."""
    collection = context.collection or context.scene.collection
    label = "name_en" if english else "name"
    missing, not_carried = [], {}
    created_images = _owned["images"] if _owned is not None else []

    def count(key, value=1):
        if value:
            not_carried[key] = not_carried.get(key, 0) + value

    vertices, faces = data["vertices"], data["faces"]
    mesh = bpy.data.meshes.new(name)
    if _owned is not None:
        _owned["meshes"].append(mesh)
    mesh.vertices.add(len(vertices))
    if vertices:
        pos_flat = np.fromiter(
            (c for v in vertices for c in _axes(v["position"], scale)),
            dtype=np.float32,
            count=len(vertices) * 3,
        )
        mesh.vertices.foreach_set("co", pos_flat)
    mesh.loops.add(len(faces) * 3)
    mesh.polygons.add(len(faces))
    corners = [i for a, b, c in faces for i in (a, c, b)]
    if corners:
        mesh.loops.foreach_set("vertex_index", corners)
        mesh.polygons.foreach_set("loop_start", list(range(0, len(faces) * 3, 3)))
    material_index, start = [0] * len(faces), 0
    material_names = _unique([m[label] or m["name"] for m in data["materials"]])
    for index, (entry, material_name) in enumerate(zip(data["materials"], material_names)):
        mat = _material(entry, material_name, data["textures"], folder, missing, created_images)
        if _owned is not None:
            _owned["materials"].append(mat)
        mesh.materials.append(mat)
        end_f = min(start + entry["face_count"], len(faces))
        for face in range(start, end_f):
            material_index[face] = index
        start += entry["face_count"]
    if faces:
        mesh.polygons.foreach_set("material_index", material_index)
    uv = mesh.uv_layers.new(name="UVMap")
    if corners:
        uv_flat = np.fromiter(
            (value for i in corners for value in (vertices[i]["uv"][0], 1.0 - vertices[i]["uv"][1])),
            dtype=np.float32,
            count=len(corners) * 2,
        )
        uv.data.foreach_set("uv", uv_flat)
    mesh.update()
    mesh.validate(clean_customdata=False)
    removed_faces = max(0, len(faces) - len(mesh.polygons))
    if removed_faces:
        count("invalid_faces_cleaned", removed_faces)
    if vertices:
        mesh.normals_split_custom_set_from_vertices([_axes(v["normal"], 1.0) for v in vertices])
    if data["header"]["extra_uvs"]:
        count("extra_uvs", data["header"]["extra_uvs"])
    mesh_obj = bpy.data.objects.new(name, mesh)
    if _owned is not None:
        _owned["objects"].append(mesh_obj)
    collection.objects.link(mesh_obj)

    bones = data["bones"]
    # Precompute weighted bones so unweighted IK/helper bones don't pollute deform/skeleton heuristics.
    weighted_bones = set()
    weight_batches = {}
    for v_idx, vertex in enumerate(vertices):
        if vertex["deform"] in ("SDEF", "QDEF"):
            count("sdef_qdef_vertices")
        for b_idx, w in vertex["weights"]:
            if 0 <= b_idx < len(bones) and w > 0.0:
                weighted_bones.add(b_idx)
                key = (b_idx, round(float(w), 6))
                weight_batches.setdefault(key, []).append(v_idx)

    armature = bpy.data.armatures.new(name + " Armature")
    if _owned is not None:
        _owned["armatures"].append(armature)
    arm_obj = bpy.data.objects.new(name + " Armature", armature)
    if _owned is not None:
        _owned["objects"].append(arm_obj)
    collection.objects.link(arm_obj)
    bone_names = _unique([b[label] or b["name"] for b in bones])
    min_mmd_len = max(MIN_BONE_LENGTH, MIN_BLENDER_BONE_LENGTH / max(abs(float(scale)), 1e-6))
    if bones:
        view_layer = context.view_layer
        prev_active = view_layer.objects.active
        prev_mode = prev_active.mode if prev_active is not None else 'OBJECT'
        prev_selected = [o for o in view_layer.objects if o.select_get()]
        view_layer.objects.active = arm_obj
        bpy.ops.object.mode_set(mode='EDIT')
        try:
            edit = []
            for bone, bone_name in zip(bones, bone_names):
                item = armature.edit_bones.new(bone_name)
                head = bone["position"]
                if "tail_bone" in bone and 0 <= bone["tail_bone"] < len(bones):
                    tail = bones[bone["tail_bone"]]["position"]
                else:
                    offset = bone.get("tail", (0.0, 0.0, 0.0))
                    tail = tuple(h + o for h, o in zip(head, offset))
                if sum((t - h) ** 2 for t, h in zip(tail, head)) < min_mmd_len ** 2:
                    tail = (head[0], head[1] + max(min_mmd_len * 2.0, MIN_BONE_LENGTH * 10.0), head[2])
                item.head, item.tail = _axes(head, scale), _axes(tail, scale)
                edit.append(item)
            for item, bone in zip(edit, bones):
                if 0 <= bone["parent"] < len(bones):
                    item.parent = edit[bone["parent"]]
        finally:
            bpy.ops.object.mode_set(mode='OBJECT')
            view_layer.objects.active = prev_active
            for o in view_layer.objects:
                try:
                    o.select_set(o in prev_selected)
                except RuntimeError:
                    pass
            if prev_active is not None and prev_mode != 'OBJECT' and bpy.ops.object.mode_set.poll():
                try:
                    bpy.ops.object.mode_set(mode=prev_mode)
                except RuntimeError:
                    pass

        for b_idx, (bone, bone_name) in enumerate(zip(bones, bone_names)):
            pose = arm_obj.pose.bones[bone_name]
            dbone = arm_obj.data.bones[bone_name]
            hidden = not bone["visible"]
            dbone.hide = hidden
            pose.hide = hidden
            if b_idx not in weighted_bones and ("ik" in bone or hidden):
                dbone.use_deform = False
            if bone.get("name"):
                dbone["pmx_name_jp"] = bone["name"]
            if bone.get("name_en"):
                dbone["pmx_name_en"] = bone["name_en"]
            if "inherit" in bone:
                pose["pmx_inherit"] = json.dumps(bone["inherit"])
                applied, over_one = _apply_pmx_inherit(arm_obj, pose, bone_names, bone["inherit"], b_idx)
                if not applied:
                    count("inherited_motion")
                elif over_one:
                    count("inherited_motion_clamped")
            if "ik" in bone and bone["ik"]["links"] and 0 <= bone["ik"]["target"] < len(bones):
                first = bone["ik"]["links"][0]["bone"]
                if 0 <= first < len(bones):
                    constraint = arm_obj.pose.bones[bone_names[first]].constraints.new('IK')
                    constraint.name = "PMX IK: " + bone_name
                    constraint.target, constraint.subtarget = arm_obj, bone_name
                    constraint.chain_count = len(bone["ik"]["links"])
                    constraint.use_tail = (first != bone["ik"]["target"])
                    constraint.iterations = max(1, min(bone["ik"]["loops"], 500))
                if any(link["limits"] for link in bone["ik"]["links"]):
                    pose["pmx_ik_limits"] = json.dumps([link["limits"] for link in bone["ik"]["links"]])
                    for link in bone["ik"]["links"]:
                        li = link["bone"]
                        if link["limits"] and 0 <= li < len(bones):
                            l_name = bone_names[li]
                            _apply_pmx_ik_limits(arm_obj.pose.bones[l_name], arm_obj.data.bones[l_name], link["limits"])

    groups = [mesh_obj.vertex_groups.new(name=bone_name) for bone_name in bone_names]
    for (b_idx, weight), v_indices in weight_batches.items():
        groups[b_idx].add(v_indices, weight, 'ADD')
    mesh_obj.parent = arm_obj
    modifier = mesh_obj.modifiers.new("Armature", 'ARMATURE')
    modifier.object = arm_obj

    morphs = data["morphs"]
    morph_names = _unique([m[label] or m["name"] for m in morphs])
    shape_morphs = [i for i, m in enumerate(morphs) if m["kind"] in ("vertex", "group")]
    morph_lookup = {}
    shape_keys_created = 0
    if shape_morphs and vertices:
        basis = mesh_obj.shape_key_add(name="Basis", from_mix=False)
        n_verts = len(vertices)
        base_np = np.empty(n_verts * 3, dtype=np.float32)
        basis.data.foreach_get("co", base_np)
        base_np = base_np.reshape((n_verts, 3))
        group_memo = {}
        # Pre-extract vertex morph arrays once so group morphs reuse them without rescanning dicts.
        vertex_morph_arrays = {}
        for idx, m in enumerate(morphs):
            if m["kind"] == "vertex" and m["offsets"]:
                pairs = [(off["vertex"], _axes(off["offset"], scale)) for off in m["offsets"] if 0 <= off["vertex"] < n_verts]
                if pairs:
                    vertex_morph_arrays[idx] = (
                        np.asarray([p[0] for p in pairs], dtype=np.int32),
                        np.asarray([p[1] for p in pairs], dtype=np.float32),
                    )
        for index in shape_morphs:
            parts = {index: 1.0} if morphs[index]["kind"] == "vertex" else _expand_group(morphs, index, _memo=group_memo)
            if not parts:
                count("empty_group_morphs")
                continue
            key = mesh_obj.shape_key_add(name=morph_names[index], from_mix=False)
            shape_keys_created += 1
            for alias in (morphs[index].get("name"), morphs[index].get("name_en")):
                if alias:
                    morph_lookup[alias] = key.name
            moved = base_np.copy()
            for part, weight in parts.items():
                arr = vertex_morph_arrays.get(part)
                if arr is not None and abs(weight) > 1e-9:
                    v_ids, deltas = arr
                    np.add.at(moved, v_ids, deltas * np.float32(weight))
            key.data.foreach_set("co", moved.ravel())
    for morph in morphs:
        if morph["kind"] not in ("vertex", "group"):
            count(morph["kind"].rstrip("1234") + "_morphs")
    count("rigid_bodies", len(data["rigid_bodies"]))
    count("joints", len(data["joints"]))
    count("soft_bodies", data["soft_bodies"])
    for obj in (arm_obj, mesh_obj):
        obj["pmx_source"] = json.dumps({"name": data["info"]["name"], "name_en": data["info"]["name_en"],
                                        "version": data["header"]["version"]}, ensure_ascii=False)
        obj["pmx_scale"] = float(scale)
    if morph_lookup:
        mesh_obj["pmx_morph_map"] = json.dumps(morph_lookup, ensure_ascii=False)
    return {"mesh": mesh_obj.name, "armature": arm_obj.name, "vertices": len(vertices), "faces": len(mesh.polygons),
            "materials": material_names, "bones": len(bones), "shape_keys": shape_keys_created,
            "missing_textures": missing, "not_carried": not_carried, "scale": scale}


def import_file(context, path, scale=DEFAULT_SCALE, english=False):
    """Read and build ``path``; PmxImportError (nothing added) when the file can't be read."""
    try:
        data = pmx_format.read(path)
    except (OSError, pmx_format.PmxError) as error:
        raise PmxImportError(str(error)) from None
    name = os.path.splitext(os.path.basename(path))[0][:56] or "PMX"
    owned = {"objects": [], "meshes": [], "armatures": [], "materials": [], "images": []}
    try:
        materials = material_display_sync.known()
        result = build(context, data, name, os.path.dirname(path), scale=scale, english=english, _owned=owned)
        material_display_sync.sync_added(materials)   # Solid view shows what each new material's graph shows.
        return result
    except Exception as error:
        # Never half a model: remove only IDs created by this import (objects first so data have 0 users).
        for kind in ("objects", "meshes", "armatures", "materials", "images"):
            collection = getattr(bpy.data, kind)
            for item in reversed(owned[kind]):
                try:
                    if item.name in collection:
                        collection.remove(item, do_unlink=True)
                except ReferenceError:
                    pass
        raise PmxImportError("The PMX file couldn't be built: %s" % (str(error)[:200] or type(error).__name__)) \
            from error
