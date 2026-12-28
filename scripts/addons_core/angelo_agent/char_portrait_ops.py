# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3 runtime & staged kernel for Relightable Portrait Skin & Polar Iris PBR Projection."""

import os

import bpy
import numpy as np

from .action_budget import _update_stage
from .action_context import _mesh, _readback
from .char_portrait_align_math import (
    default_portrait_landmarks_2d,
    infer_head_landmarks_3d,
    solve_portrait_pnp,
)
from .char_portrait_project_math import extract_polar_deglared_iris, project_portrait_to_uv
from .refusal_codes import RefusalError
from .v300_path_guard import require_read_path


def _load_image_rgb(filepath):
    """Load an image file into ``(H, W, 3)`` top-origin float32 sRGB array via Blender Image I/O."""
    raw_fp = str(filepath or "").strip()
    if raw_fp.startswith("//"):
        raw_fp = bpy.path.abspath(raw_fp)
    path = str(require_read_path(raw_fp, forbid_symlinks=True))
    if not path or not os.path.isfile(path):
        raise RefusalError(f"char_portrait_skin_bake: photo not found: {path!r}", code="IO_ERROR")
    img = bpy.data.images.load(path, check_existing=False)
    try:
        w, h = int(img.size[0]), int(img.size[1])
        if w < 16 or h < 16:
            raise RefusalError(f"char_portrait_skin_bake: image too small ({w}x{h})", code="VALIDATION")
        raw = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(raw)
        # Blender images are bottom-origin -> flip vertically to top-origin for standard PnP image coords!
        arr = raw.reshape(h, w, 4)[::-1, :, :3].copy()
        return arr
    finally:
        bpy.data.images.remove(img)


def _create_packed_image(name, rgb_or_gray, *, colorspace="sRGB", flip_vertical=False):
    """Create a packed Blender Image datablock from ``(H, W, 3)`` or ``(H, W)`` float32 array."""
    arr = np.asarray(rgb_or_gray, dtype=np.float32)
    if arr.ndim == 2:
        h, w = arr.shape
        rgba = np.ones((h, w, 4), dtype=np.float32)
        rgba[..., 0] = arr
        rgba[..., 1] = arr
        rgba[..., 2] = arr
    else:
        h, w = arr.shape[:2]
        rgba = np.ones((h, w, 4), dtype=np.float32)
        rgba[..., :3] = np.clip(arr[..., :3], 0.0, 1.0)
    if flip_vertical:
        rgba = rgba[::-1, :, :].copy()

    img = bpy.data.images.new(name=name, width=w, height=h, alpha=False, float_buffer=False)
    img.pixels.foreach_set(rgba.ravel())
    img.update()
    img.pack()
    try:
        img.colorspace_settings.name = colorspace
    except Exception:
        pass
    return img


def _build_skin_material(name, img_albedo, img_normal, img_rough):
    """Build a relightable Principled BSDF skin shader wired with packed PBR maps."""
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (520, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (180, 0)
    if "Subsurface Weight" in bsdf.inputs:
        bsdf.inputs["Subsurface Weight"].default_value = 0.22
    if "Subsurface Scale" in bsdf.inputs:
        bsdf.inputs["Subsurface Scale"].default_value = 0.012
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.42
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    tex_c = nt.nodes.new("ShaderNodeTexImage")
    tex_c.image = img_albedo
    tex_c.location = (-280, 240)
    nt.links.new(tex_c.outputs["Color"], bsdf.inputs["Base Color"])

    tex_r = nt.nodes.new("ShaderNodeTexImage")
    tex_r.image = img_rough
    tex_r.location = (-280, 0)
    nt.links.new(tex_r.outputs["Color"], bsdf.inputs["Roughness"])

    tex_n = nt.nodes.new("ShaderNodeTexImage")
    tex_n.image = img_normal
    tex_n.location = (-440, -260)
    nmap = nt.nodes.new("ShaderNodeNormalMap")
    nmap.location = (-120, -260)
    nmap.inputs["Strength"].default_value = 0.45
    nt.links.new(tex_n.outputs["Color"], nmap.inputs["Color"])
    nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def _build_iris_material(name, img_iris):
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = 0.06
    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = 0.85
    if "Coat Roughness" in bsdf.inputs:
        bsdf.inputs["Coat Roughness"].default_value = 0.02
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = img_iris
    nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def _extract_local_tris_and_uvs(obj):
    me = obj.data
    uv_layer = me.uv_layers.active
    if uv_layer is None:
        raise RefusalError(f"char_portrait_skin_bake: mesh '{obj.name}' requires an active UV map", code="VALIDATION")
    nv = len(me.vertices)
    co = np.empty(nv * 3, dtype=np.float64)
    me.vertices.foreach_get("co", co)
    verts = co.reshape(nv, 3)
    mw = np.asarray(obj.matrix_world, dtype=np.float64)
    verts_w = verts @ mw[:3, :3].T + mw[:3, 3]

    me.calc_loop_triangles()
    nt = len(me.loop_triangles)
    if nt == 0:
        raise RefusalError(f"char_portrait_skin_bake: mesh '{obj.name}' has no triangles", code="VALIDATION")
    tv = np.empty(nt * 3, dtype=np.int32)
    tl = np.empty(nt * 3, dtype=np.int32)
    me.loop_triangles.foreach_get("vertices", tv)
    me.loop_triangles.foreach_get("loops", tl)
    tris = tv.reshape(nt, 3)
    loops = tl.reshape(nt, 3)

    all_uv = np.empty(len(me.loops) * 2, dtype=np.float32)
    uv_layer.data.foreach_get("uv", all_uv)
    all_uv = all_uv.reshape(-1, 2).astype(np.float64)
    tri_uvs = all_uv[loops]
    # Shift tiled UVs per triangle by integer tile floor (preserves u=1.0 boundary without wrapping to 0.0!).
    tile_shift = np.floor(np.min(tri_uvs, axis=1, keepdims=True))
    tri_uvs = np.clip(tri_uvs - tile_shift, 0.0, 1.0)
    return verts_w, tris, tri_uvs


def apply_char_portrait_skin_bake(context, obj, operation):
    """Staged / live kernel for ``char_portrait_skin_bake``."""
    _mesh(context, obj, readonly=False)
    p = operation["parameters"]
    if p.get("side_photo_path") is not None and str(p.get("side_photo_path") or "").strip():
        raise RefusalError(
            "char_portrait_skin_bake: side_photo_path multi-view fusion is not supported in v3.3.0; omit side_photo_path",
            code="UNSUPPORTED",
        )
    verts_w, tris, tri_uvs = _extract_local_tris_and_uvs(obj)

    photo_rgb = _load_image_rgb(p["photo_path"])
    h, w = photo_rgb.shape[:2]

    has_explicit_lm2 = p.get("landmarks_2d") is not None
    lm3 = (
        np.asarray(p["landmarks_3d"], dtype=np.float64)
        if p.get("landmarks_3d") is not None
        else infer_head_landmarks_3d(verts_w)
    )
    lm2 = (
        np.asarray(p["landmarks_2d"], dtype=np.float64)
        if has_explicit_lm2
        else default_portrait_landmarks_2d()
    )
    try:
        cam = solve_portrait_pnp(
            lm3, lm2, w, h,
            max_reproj_error_px=float(p.get("max_reproj_error_px", 28.0)),
        )
    except ValueError as exc:
        raise RefusalError(f"char_portrait_skin_bake: {exc}", code="VALIDATION") from exc

    res = int(p.get("resolution", 1024))
    proj = project_portrait_to_uv(
        verts_w, tris, tri_uvs, photo_rgb, cam,
        resolution=res,
        delight_strength=float(p.get("delight_strength", 0.80)),
        specular_removal=float(p.get("specular_removal", 0.85)),
        pore_strength=float(p.get("pore_strength", 0.65)),
        skin_roughness=float(p.get("skin_roughness", 0.48)),
        lip_roughness=float(p.get("lip_roughness", 0.34)),
        landmarks_3d=lm3,
        seed=int(p.get("seed", 19)),
    )

    mat_name = (p.get("material_name") or f"{obj.name[:40]}_PortraitSkin").strip()
    img_a = _create_packed_image(f"{mat_name}_Albedo", proj["albedo_srgb"], colorspace="sRGB")
    img_n = _create_packed_image(f"{mat_name}_Normal", proj["normal_gl"], colorspace="Non-Color")
    img_r = _create_packed_image(f"{mat_name}_Roughness", proj["roughness"], colorspace="Non-Color")
    mat = _build_skin_material(mat_name, img_a, img_n, img_r)

    created_imgs = [img_a, img_n, img_r]
    created_mats = [mat]
    if hasattr(context, "track_id"):
        for im in created_imgs:
            context.track_id(im)
        context.track_id(mat)
    if len(obj.data.materials) == 0:
        obj.data.materials.append(mat)
    else:
        obj.data.materials[0] = mat

    iris_info = None
    if bool(p.get("extract_iris", True)):
        eye_px = cam["projected_2d"][0]
        ipd_px = float(np.linalg.norm(cam["projected_2d"][0] - cam["projected_2d"][1]))
        iris_rad = max(8.0, 0.14 * ipd_px)
        iris_rgb, iris_meta = extract_polar_deglared_iris(photo_rgb, eye_px, iris_rad, out_size=256)
        img_i = _create_packed_image(f"{mat_name}_Iris", iris_rgb, colorspace="sRGB", flip_vertical=True)
        img_i["angelo_iris_pupil_r"] = 0.30
        img_i["angelo_iris_limbus_r"] = 1.0
        created_imgs.append(img_i)
        iris_mat = _build_iris_material(f"{mat_name}_IrisMat", img_i)
        created_mats.append(iris_mat)
        if hasattr(context, "track_id"):
            context.track_id(img_i)
            context.track_id(iris_mat)
        iris_ref = p.get("iris_mesh")
        iris_obj = (context.resolve(iris_ref) if (iris_ref and hasattr(context, "resolve")) else context.scene.objects.get(iris_ref or ""))
        if iris_obj is not None and iris_obj.type == "MESH":
            _mesh(context, iris_obj, readonly=False)
            if len(iris_obj.data.materials) == 0:
                iris_obj.data.materials.append(iris_mat)
            else:
                iris_obj.data.materials[0] = iris_mat
        iris_info = {
            "image": img_i.name,
            "material": iris_mat.name,
            "next_op": {"kind": "cornea_eye_ops", "parameters": {"operation": "SET_IRIS_IMAGE", "iris_image": img_i.name}},
            **iris_meta,
        }

    if hasattr(context, "extras"):
        context.extras.setdefault("v330_keep_images", []).extend(im.name for im in created_imgs)

    _update_stage(context)
    return _readback(obj, operation, char_portrait_skin_bake={
        "material": mat.name,
        "resolution": res,
        "images": [im.name for im in created_imgs],
        "packed": all(im.packed_file is not None for im in created_imgs),
        "landmarks_source": "explicit" if has_explicit_lm2 else "default_template_unverified",
        "alignment_verified": bool(has_explicit_lm2),
        "rms_reproj_px": cam["rms_reproj_px"],
        "max_reproj_px": cam["max_reproj_px"],
        "visible_uv_frac": proj["visible_uv_frac"],
        "iris": iris_info,
    })
