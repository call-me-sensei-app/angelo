# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender asset construction for Photo-to-Foliage: secure image I/O, cutout shader, LODs, volumetric buds."""

import json
import math
from pathlib import Path

import bmesh
import bpy
import numpy as np

from . import color_spaces, foliage_library, gltf_morph, scatter_spec, studio_generation, v300_path_guard
from .ui_text import n_

ASSET_META_KEY = "angelo_foliage_asset"
WIND_MASK_ATTR = "wind_mask"
FLUTTER_MODIFIER = "Angelo Foliage Wind Flutter"  # i18n: Geometry Nodes modifier name
MAX_PHOTO_BYTES = 32 * 1024 * 1024


def load_image_rgba(filepath, max_side=1024):
    """Securely load an image into a float32 ``(H, W, 4)`` NumPy array (bottom-to-top UV order)."""
    raw_str = bpy.path.abspath(str(filepath or ""))
    resolved = v300_path_guard.require_read_path(raw_str)
    if resolved.is_symlink() or not resolved.is_file():
        raise scatter_spec.refusal(n_("Photo not found: {path}"), code="VALIDATION", path=str(filepath))
    size = resolved.stat().st_size
    if size <= 0 or size > MAX_PHOTO_BYTES:
        raise scatter_spec.refusal(n_("Photo must be a non-empty file at most 32 MiB"), code="VALIDATION")
    data = resolved.read_bytes()
    # Bound decoded dimensions before handing untrusted PNG/JPEG/WebP files to Blender.
    if data[:8] == b"\x89PNG\r\n\x1a\n" or data[:2] == b"\xff\xd8" or (data[:4] == b"RIFF" and data[8:12] == b"WEBP"):
        try:
            studio_generation.validated_image(data)
        except studio_generation.GenerationError as err:
            raise scatter_spec.ScatterError(str(err), code="VALIDATION") from None
    img = bpy.data.images.load(str(resolved), check_existing=False)
    try:
        w, h = img.size[0], img.size[1]
        if w <= 0 or h <= 0 or max(w, h) > 8192:
            raise scatter_spec.refusal(n_("Could not read valid image dimensions"), code="VALIDATION")
        if max(w, h) > max_side:
            scale = max_side / float(max(w, h))
            img.scale(max(16, int(round(w * scale))), max(16, int(round(h * scale))))
            w, h = img.size[0], img.size[1]
        flat = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(flat)
        return flat.reshape(h, w, 4)
    finally:
        bpy.data.images.remove(img)


def _pack_np_image(name, rgba, is_data=False):
    h, w = rgba.shape[:2]
    img = bpy.data.images.new(name=name, width=w, height=h, alpha=True, float_buffer=False)
    if is_data:
        color_spaces.mark_stored(img.colorspace_settings)
    else:
        color_spaces.mark_srgb(img.colorspace_settings)
    img.alpha_mode = "STRAIGHT"
    img.pixels.foreach_set(np.clip(rgba, 0.0, 1.0).astype(np.float32).reshape(-1))
    img.pack()
    return img


def build_foliage_material(name, rgba, pbr_maps):
    """Two-sided backlit cutout PBR shader: mixes Principled + Translucent FIRST, then applies Alpha cutout LAST."""
    mat = bpy.data.materials.new(name=f"{name}_FoliageMat")
    mat.use_nodes = True
    mat.use_backface_culling = False
    arr = np.asarray(rgba, dtype=np.float32)
    fg = arr[:, :, 3] > 0.4 if arr.shape[2] >= 4 else np.ones(arr.shape[:2], dtype=bool)
    mean_rgb = arr[:, :, :3][fg].mean(axis=0) if fg.any() else np.array((0.25, 0.48, 0.22), dtype=np.float32)
    mat.diffuse_color = (float(mean_rgb[0]), float(mean_rgb[1]), float(mean_rgb[2]), 1.0)
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (760, 0)
    mix_alpha = nt.nodes.new("ShaderNodeMixShader")
    mix_alpha.location = (520, 0)
    transparent = nt.nodes.new("ShaderNodeBsdfTransparent")
    transparent.location = (280, 220)
    mix_surf = nt.nodes.new("ShaderNodeMixShader")
    mix_surf.location = (280, -40)
    mix_surf.inputs["Fac"].default_value = 0.24

    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (-20, 120)
    bsdf.inputs["Alpha"].default_value = 1.0
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.35

    trans = nt.nodes.new("ShaderNodeBsdfTranslucent")
    trans.location = (-20, -280)

    tex_col = nt.nodes.new("ShaderNodeTexImage")
    tex_col.location = (-560, 220)
    tex_col.image = _pack_np_image(f"{name}_Color", rgba, is_data=False)

    tex_rough = nt.nodes.new("ShaderNodeTexImage")
    tex_rough.location = (-560, -40)
    tex_rough.image = _pack_np_image(f"{name}_Roughness", pbr_maps["roughness"], is_data=True)

    tex_nrm = nt.nodes.new("ShaderNodeTexImage")
    tex_nrm.location = (-560, -300)
    tex_nrm.image = _pack_np_image(f"{name}_Normal", pbr_maps["normal"], is_data=True)
    nrm_map = nt.nodes.new("ShaderNodeNormalMap")
    nrm_map.location = (-260, -260)
    nrm_map.inputs["Strength"].default_value = 0.65

    tex_trans = nt.nodes.new("ShaderNodeTexImage")
    tex_trans.location = (-560, -560)
    tex_trans.image = _pack_np_image(f"{name}_Transmission", pbr_maps["transmission"], is_data=False)

    nt.links.new(tex_col.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(tex_rough.outputs["Color"], bsdf.inputs["Roughness"])
    nt.links.new(tex_nrm.outputs["Color"], nrm_map.inputs["Color"])
    nt.links.new(nrm_map.outputs["Normal"], bsdf.inputs["Normal"])
    nt.links.new(nrm_map.outputs["Normal"], trans.inputs["Normal"])
    nt.links.new(tex_trans.outputs["Color"], trans.inputs["Color"])
    nt.links.new(bsdf.outputs["BSDF"], mix_surf.inputs[1])
    nt.links.new(trans.outputs["BSDF"], mix_surf.inputs[2])
    # Alpha = 0 -> pure Transparent BSDF (zero dark rectangle bleed); Alpha = 1 -> backlit surface shader.
    nt.links.new(tex_col.outputs["Alpha"], mix_alpha.inputs["Fac"])
    nt.links.new(transparent.outputs["BSDF"], mix_alpha.inputs[1])
    nt.links.new(mix_surf.outputs["Shader"], mix_alpha.inputs[2])
    nt.links.new(mix_alpha.outputs["Shader"], out.inputs["Surface"])
    return mat


def build_stem_material(name, stem_color=(0.22, 0.38, 0.16)):
    """Opaque matte botanical material for tubular stems and calyx centers (zero alpha-cutout holes)."""
    mat = bpy.data.materials.new(name=f"{name}_StemMat")
    mat.use_nodes = True
    r, g, b = [float(min(max(c, 0.02), 0.95)) for c in stem_color[:3]]
    mat.diffuse_color = (r, g, b, 1.0)
    bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = (r, g, b, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.58
        if "Specular IOR Level" in bsdf.inputs:
            bsdf.inputs["Specular IOR Level"].default_value = 0.25
    return mat


def attach_wind_flutter_modifier(obj, strength=0.03, speed=1.5):
    """Optional opt-in Geometry Nodes tip-flutter modifier driven by ``wind_mask`` (disabled by default)."""
    if obj.modifiers.get(FLUTTER_MODIFIER) is not None:
        return obj.modifiers[FLUTTER_MODIFIER]
    tree = bpy.data.node_groups.new(f"{obj.name}_WindFlutter", "GeometryNodeTree")
    tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    s_amp = tree.interface.new_socket("Flutter", in_out="INPUT", socket_type="NodeSocketFloat")
    s_amp.default_value = float(strength)
    s_spd = tree.interface.new_socket("Speed", in_out="INPUT", socket_type="NodeSocketFloat")
    s_spd.default_value = float(speed)
    n_in = tree.nodes.new("NodeGroupInput")
    n_out = tree.nodes.new("NodeGroupOutput")
    n_time = tree.nodes.new("GeometryNodeInputSceneTime")
    n_mask = tree.nodes.new("GeometryNodeInputNamedAttribute")
    n_mask.data_type = "FLOAT"
    n_mask.inputs["Name"].default_value = WIND_MASK_ATTR
    n_pos = tree.nodes.new("GeometryNodeInputPosition")
    n_sep = tree.nodes.new("ShaderNodeSeparateXYZ")
    tree.links.new(n_pos.outputs["Position"], n_sep.inputs["Vector"])
    n_mul_t = tree.nodes.new("ShaderNodeMath")
    n_mul_t.operation = "MULTIPLY"
    tree.links.new(n_time.outputs["Seconds"], n_mul_t.inputs[0])
    tree.links.new(n_in.outputs["Speed"], n_mul_t.inputs[1])
    n_tau = tree.nodes.new("ShaderNodeMath")
    n_tau.operation = "MULTIPLY"
    n_tau.inputs[1].default_value = 2.0 * math.pi
    tree.links.new(n_mul_t.outputs["Value"], n_tau.inputs[0])
    n_xy = tree.nodes.new("ShaderNodeMath")
    n_xy.operation = "ADD"
    tree.links.new(n_sep.outputs["X"], n_xy.inputs[0])
    tree.links.new(n_sep.outputs["Y"], n_xy.inputs[1])
    n_phase = tree.nodes.new("ShaderNodeMath")
    n_phase.operation = "MULTIPLY_ADD"
    n_phase.inputs[1].default_value = 6.0
    tree.links.new(n_xy.outputs["Value"], n_phase.inputs[0])
    tree.links.new(n_tau.outputs["Value"], n_phase.inputs[2])
    n_sin = tree.nodes.new("ShaderNodeMath")
    n_sin.operation = "SINE"
    tree.links.new(n_phase.outputs["Value"], n_sin.inputs[0])
    n_amp = tree.nodes.new("ShaderNodeMath")
    n_amp.operation = "MULTIPLY"
    tree.links.new(n_mask.outputs["Attribute"], n_amp.inputs[0])
    tree.links.new(n_in.outputs["Flutter"], n_amp.inputs[1])
    n_dx = tree.nodes.new("ShaderNodeMath")
    n_dx.operation = "MULTIPLY"
    tree.links.new(n_sin.outputs["Value"], n_dx.inputs[0])
    tree.links.new(n_amp.outputs["Value"], n_dx.inputs[1])
    n_comb = tree.nodes.new("ShaderNodeCombineXYZ")
    tree.links.new(n_dx.outputs["Value"], n_comb.inputs["X"])
    n_set = tree.nodes.new("GeometryNodeSetPosition")
    tree.links.new(n_in.outputs["Geometry"], n_set.inputs["Geometry"])
    tree.links.new(n_comb.outputs["Vector"], n_set.inputs["Offset"])
    tree.links.new(n_set.outputs["Geometry"], n_out.inputs["Geometry"])
    mod = obj.modifiers.new(FLUTTER_MODIFIER, "NODES")
    mod.node_group = tree
    return mod


def build_plant_object(context, name, assembled, material, stem_material=None,
                       add_wind_flutter=False, save_asset=False, hide_source=True, preview_rgba=None):
    """Construct the Blender mesh with UVMap, ``wind_mask``, dual cutout+stem materials, and metadata."""
    clean_name = (name or "Plant").strip()[:48] or "Plant"
    mesh = bpy.data.meshes.new(f"{clean_name}_Mesh")
    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")
    verts_np, uvs_np = assembled["verts"], assembled["uvs"]
    mat_indices = assembled.get("face_mat_indices") or []
    bm_verts = [bm.verts.new(tuple(v)) for v in verts_np]
    bm.verts.ensure_lookup_table()
    # Never call recalc_face_normals on open single-sided cards — keep consistent botanical winding.
    for fi, (a, b, c, d) in enumerate(assembled["faces"]):
        try:
            face = bm.faces.new((bm_verts[a], bm_verts[b], bm_verts[c], bm_verts[d]))
            face.smooth = True
            if stem_material is not None and fi < len(mat_indices) and mat_indices[fi] == 1:
                face.material_index = 1
            for loop, vi in zip(face.loops, (a, b, c, d)):
                loop[uv_layer].uv = (float(uvs_np[vi, 0]), float(uvs_np[vi, 1]))
        except ValueError:
            pass
    bm.to_mesh(mesh)
    bm.free()

    w_attr = mesh.attributes.new(name=WIND_MASK_ATTR, type="FLOAT", domain="POINT")
    w_vals = np.asarray(assembled["wind_mask"], dtype=np.float32)
    if len(w_vals) == len(mesh.vertices):
        w_attr.data.foreach_set("value", w_vals)
    mesh.materials.append(material)
    if stem_material is not None:
        mesh.materials.append(stem_material)
    mesh.update()

    obj = bpy.data.objects.new(clean_name, mesh)
    coll = bpy.data.collections.get("Angelo Foliage Assets")
    if coll is None:
        coll = bpy.data.collections.new("Angelo Foliage Assets")  # i18n: Blender collection name
        context.scene.collection.children.link(coll)
    coll.objects.link(obj)
    obj.hide_viewport = bool(hide_source)
    obj.hide_render = bool(hide_source)
    if add_wind_flutter:
        attach_wind_flutter_modifier(obj, strength=0.035, speed=1.6)

    meta = {
        "schema": "angelo-foliage-asset/1",
        "name": clean_name,
        "tris": int(assembled["tris"]),
        "height_m": round(float(assembled["height_m"]), 3),
        "width_m": round(float(assembled["width_m"]), 3),
        "default_density": 4.0 if assembled["width_m"] < 0.5 else 1.5,
        "default_spacing": 0.75,
        "default_wind": 0.85,
    }
    obj[ASSET_META_KEY] = json.dumps(meta, sort_keys=True)
    asset_path = ""
    if save_asset:
        saved = foliage_library.save_plant_asset(obj, meta, preview_rgba=preview_rgba)
        asset_path = saved.get("blend_path", "")
    return obj, meta, asset_path


def attach_volumetric_buds(plant_obj, bud_glb, anchors, height_m):
    """Validate & import a low-poly bud GLB, preserve materials & ``wind_mask = 1.0``, clean up temp objects."""
    if not bud_glb or not anchors:
        return 0
    glb_path = Path(bud_glb)
    if glb_path.is_symlink() or not glb_path.is_file():
        return 0
    try:
        studio_generation.checked_glb(glb_path.read_bytes())
    except Exception:
        return 0
    before = set(bpy.data.objects)
    try:
        bpy.ops.import_scene.gltf(filepath=str(glb_path), **gltf_morph.import_options(glb_path))
    except Exception:
        return 0
    created = [o for o in bpy.data.objects if o not in before]
    meshes = [o for o in created if o.type == "MESH" and len(o.data.vertices) > 0]
    if not meshes:
        for o in created:
            bpy.data.objects.remove(o, do_unlink=True)
        return 0
    try:
        # Bake world transforms of imported bud mesh(es), center XY and place base at Z=0.
        src_bm = bmesh.new()
        mat_offset = len(plant_obj.data.materials)
        mat_map = {}
        for m_obj in meshes:
            tmp_bm = bmesh.new()
            tmp_bm.from_mesh(m_obj.data)
            bmesh.ops.transform(tmp_bm, matrix=m_obj.matrix_world, verts=tmp_bm.verts)
            for slot_idx, mat in enumerate(m_obj.data.materials):
                if mat is not None and mat not in mat_map:
                    mat_map[mat] = len(plant_obj.data.materials)
                    plant_obj.data.materials.append(mat)
            for face in tmp_bm.faces:
                src_mat = (m_obj.data.materials[face.material_index]
                           if 0 <= face.material_index < len(m_obj.data.materials) else None)
                face.material_index = mat_map.get(src_mat, mat_offset if len(plant_obj.data.materials) > mat_offset else 0)
            tmp_m = bpy.data.meshes.new("_tmp_bud_src")
            tmp_bm.to_mesh(tmp_m)
            tmp_bm.free()
            src_bm.from_mesh(tmp_m)
            bpy.data.meshes.remove(tmp_m)
        if not len(src_bm.verts):
            src_bm.free()
            return 0
        xs = [v.co.x for v in src_bm.verts]
        ys = [v.co.y for v in src_bm.verts]
        zs = [v.co.z for v in src_bm.verts]
        cx, cy, zmin = 0.5 * (min(xs) + max(xs)), 0.5 * (min(ys) + max(ys)), min(zs)
        dim = max(max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs), 1e-4)
        scale = max(0.03, float(height_m) * 0.12) / dim
        for v in src_bm.verts:
            v.co.x = (v.co.x - cx) * scale
            v.co.y = (v.co.y - cy) * scale
            v.co.z = (v.co.z - zmin) * scale
        prev_vcount = len(plant_obj.data.vertices)
        prev_w = np.zeros(prev_vcount, dtype=np.float32)
        if WIND_MASK_ATTR in plant_obj.data.attributes:
            plant_obj.data.attributes[WIND_MASK_ATTR].data.foreach_get("value", prev_w)
        bm = bmesh.new()
        bm.from_mesh(plant_obj.data)
        placed = 0
        for anchor in anchors[:4]:
            dup = src_bm.copy()
            for v in dup.verts:
                v.co.x += float(anchor[0])
                v.co.y += float(anchor[1])
                v.co.z += float(anchor[2])
            tmp_mesh = bpy.data.meshes.new("_tmp_bud")
            dup.to_mesh(tmp_mesh)
            dup.free()
            bm.from_mesh(tmp_mesh)
            bpy.data.meshes.remove(tmp_mesh)
            placed += 1
        src_bm.free()
        bm.to_mesh(plant_obj.data)
        bm.free()
        new_count = len(plant_obj.data.vertices)
        w_attr = plant_obj.data.attributes.get(WIND_MASK_ATTR)
        if w_attr is None:
            w_attr = plant_obj.data.attributes.new(name=WIND_MASK_ATTR, type="FLOAT", domain="POINT")
        full_w = np.ones(new_count, dtype=np.float32)
        full_w[:min(prev_vcount, new_count)] = prev_w[:min(prev_vcount, new_count)]
        w_attr.data.foreach_set("value", full_w)
        plant_obj.data.update()
        return placed
    finally:
        for o in created:
            data = o.data
            bpy.data.objects.remove(o, do_unlink=True)
            if isinstance(data, bpy.types.Mesh) and data.users == 0:
                bpy.data.meshes.remove(data)


def build_foliage_lods(context, plant_obj, ratios=(0.5, 0.2)):
    """Create decimated LOD siblings (``_LOD1``, ``_LOD2``) preserving UVMap and ``wind_mask``."""
    if plant_obj is None or plant_obj.type != "MESH" or not len(plant_obj.data.polygons):
        return {"levels": []}
    coll = bpy.data.collections.get("Angelo Foliage Assets") or context.scene.collection
    levels = []
    depsgraph = context.evaluated_depsgraph_get()
    for idx, ratio in enumerate(ratios, start=1):
        lod_name = f"{plant_obj.name}_LOD{idx}"
        old = bpy.data.objects.get(lod_name)
        if old is not None:
            bpy.data.objects.remove(old, do_unlink=True)
        dup_mesh = plant_obj.data.copy()
        dup_mesh.name = f"{lod_name}_Mesh"
        lod_obj = bpy.data.objects.new(lod_name, dup_mesh)
        coll.objects.link(lod_obj)
        mod = lod_obj.modifiers.new("Decimate", "DECIMATE")
        mod.decimate_type = "COLLAPSE"
        mod.ratio = max(0.05, min(0.95, float(ratio)))
        depsgraph.update()
        eval_obj = lod_obj.evaluated_get(depsgraph)
        baked = bpy.data.meshes.new_from_object(eval_obj)
        baked.name = f"{lod_name}_MeshBaked"
        lod_obj.modifiers.clear()
        old_m = lod_obj.data
        lod_obj.data = baked
        if old_m.users == 0:
            bpy.data.meshes.remove(old_m)
        lod_obj.hide_viewport = True
        lod_obj.hide_render = True
        tris = sum(max(0, len(p.vertices) - 2) for p in baked.polygons)
        levels.append({"name": lod_obj.name, "ratio": float(ratio), "tris": int(tris)})
    return {"levels": levels}
