# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender image loading, layer-stack resolution, and dynamic-clipping 2.5D card materials."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from ...v300_path_guard import require_read_path
from .._shared.image_io import probe_image_header, read_bpy_image_rgba
from .decompose import decompose_portrait_rgba, synthesize_anime_preset_layers
from .layers_math import (
    LAYER_SPEC_BY_ROLE,
    dilate_rgb_into_transparent,
    infer_layer_role,
)
from .psd_codec import MAX_PSD_LAYERS, read_psd

MAX_MANIFEST_BYTES = 2 * 1024 * 1024


def _strip_outer_quotes(raw: str | Path) -> str:
    s = str(raw or "").strip()
    if len(s) >= 2 and ((s[0] == s[-1] == '"') or (s[0] == s[-1] == "'")):
        return s[1:-1].strip()
    return s


def _load_image_rgba_u8(path: str | Path) -> np.ndarray:
    """Safely load an image file via Blender into top-down ``(H, W, 4)`` uint8 RGBA."""
    import bpy

    p = require_read_path(_strip_outer_quotes(path), forbid_symlinks=True)
    probe_image_header(p)
    img = bpy.data.images.load(str(p), check_existing=False)
    try:
        rgba_f = read_bpy_image_rgba(img, max_dim=2048)
        rgba_top = np.ascontiguousarray(rgba_f[::-1], dtype=np.float32)
        return np.clip(np.round(rgba_top * 255.0), 0, 255).astype(np.uint8)
    finally:
        if img.users == 0:
            bpy.data.images.remove(img)


def resolve_puppet_layer_stack(params: dict) -> dict:
    """Resolve input source (PSD, layers list, layers_dir, single image, or preset) into canonical RGBA layers."""
    if params.get("psd_path"):
        psd_p = require_read_path(_strip_outer_quotes(params["psd_path"]), forbid_symlinks=True)
        parsed = read_psd(psd_p)
        layers = []
        for idx, item in enumerate(parsed["layers"]):
            role = infer_layer_role(item["name"])
            spec = LAYER_SPEC_BY_ROLE.get(role, (role, idx - 3, 0.2, 1.0, "Head", None))
            layers.append({
                "name": item["name"],
                "role": role,
                "z_index": idx - max(1, len(parsed["layers"]) // 3),
                "parallax": spec[2],
                "curvature_mult": 1.0,
                "parent_bone": spec[4],
                "clip_to": spec[5],
                "opacity": item.get("opacity", 1.0),
                "visible": item.get("visible", True),
                "rgba_u8": dilate_rgb_into_transparent(item["rgba_u8"], iterations=2),
            })
        return {
            "width": parsed["width"], "height": parsed["height"], "layers": layers,
            "source": "PSD", "warnings": list(parsed.get("warnings", ())),
        }

    if params.get("layers"):
        raw_items = list(params["layers"])
        if len(raw_items) > MAX_PSD_LAYERS:
            raise ValueError(f"Too many layers ({len(raw_items)} > {MAX_PSD_LAYERS})")
        layers = []
        w = h = 0
        for idx, item in enumerate(raw_items):
            u8 = _load_image_rgba_u8(item["image_path"])
            if w == 0:
                h, w = u8.shape[:2]
            elif u8.shape[:2] != (h, w):
                raise ValueError(f"Layer {item['name']!r} size {u8.shape[1]}x{u8.shape[0]} differs from canvas {w}x{h}")
            role = str(item.get("role") or infer_layer_role(item["name"]))
            spec = LAYER_SPEC_BY_ROLE.get(role, (role, idx, 0.2, 1.0, "Head", None))
            layers.append({
                "name": str(item["name"]),
                "role": role,
                "z_index": int(item["z_index"]) if item.get("z_index") is not None else spec[1],
                "parallax": float(item["parallax"]) if item.get("parallax") is not None else spec[2],
                "curvature_mult": float(item["curvature"]) if item.get("curvature") is not None else 1.0,
                "parent_bone": spec[4],
                "clip_to": item.get("clip_to") if item.get("clip_to") is not None else spec[5],
                "opacity": float(item.get("opacity", 1.0)),
                "visible": bool(item.get("visible", True)),
                "rgba_u8": dilate_rgb_into_transparent(u8, iterations=2),
            })
        layers.sort(key=lambda l: l["z_index"])
        return {"width": w, "height": h, "layers": layers, "source": "LAYER_LIST", "warnings": []}

    if params.get("layers_dir"):
        ldir = require_read_path(_strip_outer_quotes(params["layers_dir"]), forbid_symlinks=True)
        if not ldir.is_dir():
            raise ValueError(f"layers_dir not found or not a directory: {ldir}")
        manifest_p = ldir / "puppet_layers.json"
        if manifest_p.is_file() and not manifest_p.is_symlink():
            if manifest_p.stat().st_size > MAX_MANIFEST_BYTES:
                raise ValueError(f"puppet_layers.json exceeds {MAX_MANIFEST_BYTES} byte limit")
            mf = json.loads(manifest_p.read_text(encoding="utf-8"))
            entries = list(mf.get("layers", []))
            if len(entries) > MAX_PSD_LAYERS:
                raise ValueError(f"puppet_layers.json declares {len(entries)} layers (cap {MAX_PSD_LAYERS})")
            items = [{**entry, "image_path": str(ldir / Path(str(entry["file"])).name)} for entry in entries]
            return resolve_puppet_layer_stack({"layers": items})
        pngs = sorted(p for p in ldir.iterdir() if p.is_file() and not p.is_symlink() and p.suffix.lower() == ".png")
        if not pngs:
            raise ValueError(f"No PNG layer files found in layers_dir: {ldir}")
        if len(pngs) > MAX_PSD_LAYERS:
            raise ValueError(f"layers_dir contains {len(pngs)} PNG files (cap {MAX_PSD_LAYERS})")
        return resolve_puppet_layer_stack({"layers": [{"name": p.stem, "image_path": str(p)} for p in pngs]})

    if params.get("image_path"):
        u8 = _load_image_rgba_u8(params["image_path"])
        head_only = str(params.get("preset", "")).upper() == "HYBRID_HEAD_ONLY"
        dec = decompose_portrait_rgba(u8, head_only=head_only)
        dec["source"] = "DECOMPOSED_IMAGE"
        return dec

    preset = str(params.get("preset") or "ANIME_PORTRAIT").upper()
    res = int(params.get("resolution", 512))
    syn = synthesize_anime_preset_layers(preset=preset, resolution=res)
    syn["source"] = f"PRESET:{preset}"
    return syn


def _make_bpy_image(name: str, rgba_u8: np.ndarray):
    """Create a packed Blender RGBA image from top-down uint8 ``(H, W, 4)``."""
    import bpy

    h, w, _ = rgba_u8.shape
    img = bpy.data.images.new(name=name[:60], width=w, height=h, alpha=True, float_buffer=False)
    img.colorspace_settings.name = "sRGB"
    if hasattr(img, "alpha_mode"):
        img.alpha_mode = "STRAIGHT"
    pix = np.ascontiguousarray(rgba_u8[::-1], dtype=np.float32) / 255.0
    img.pixels.foreach_set(pix.ravel())
    try:
        img.pack()
    except Exception:
        pass
    return img


def _wire_dynamic_clip_coords(nt, clip_tex, clip_obj, clip_geo: dict):
    """Map world-space point into ``clip_obj`` local X/Z -> sclera UV so eye clipping stays locked while iris moves."""
    x0, z0, x1, z1 = clip_geo["world_xz_bounds"]
    u0, v0, u1, v1 = clip_geo["uv_bounds"]
    tc = nt.nodes.new("ShaderNodeTexCoord")
    tc.object = clip_obj
    tc.location = (-860, -240)
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    sep.location = (-680, -240)
    nt.links.new(tc.outputs["Object"], sep.inputs["Vector"])

    mx = nt.nodes.new("ShaderNodeMapRange")
    mx.clamp = False
    mx.location = (-500, -160)
    mx.inputs["From Min"].default_value = float(x0)
    mx.inputs["From Max"].default_value = float(x1) if abs(x1 - x0) > 1e-5 else float(x0 + 1e-5)
    mx.inputs["To Min"].default_value = float(u0)
    mx.inputs["To Max"].default_value = float(u1)
    nt.links.new(sep.outputs["X"], mx.inputs["Value"])

    mz = nt.nodes.new("ShaderNodeMapRange")
    mz.clamp = False
    mz.location = (-500, -360)
    mz.inputs["From Min"].default_value = float(z0)
    mz.inputs["From Max"].default_value = float(z1) if abs(z1 - z0) > 1e-5 else float(z0 + 1e-5)
    mz.inputs["To Min"].default_value = float(v0)
    mz.inputs["To Max"].default_value = float(v1)
    nt.links.new(sep.outputs["Z"], mz.inputs["Value"])

    comb = nt.nodes.new("ShaderNodeCombineXYZ")
    comb.location = (-320, -240)
    nt.links.new(mx.outputs["Result"], comb.inputs["X"])
    nt.links.new(mz.outputs["Result"], comb.inputs["Y"])
    nt.links.new(comb.outputs["Vector"], clip_tex.inputs["Vector"])


def _build_layer_material(
    mat_name: str,
    img,
    *,
    shading_mode: str = "CEL_LIT",
    alpha_mode: str = "DITHERED",
    clip_img=None,
    clip_obj=None,
    clip_geo: dict | None = None,
    opacity: float = 1.0,
):
    """Build a 2.5D card material with dynamic sclera-space eye clipping & true unlit / cel-lit / PBR modes."""
    import bpy

    mat = bpy.data.materials.new(name=mat_name[:60])
    if mat.node_tree is None:
        mat.use_nodes = True
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "BLENDED" if alpha_mode == "BLENDED" else "DITHERED"
    if hasattr(mat, "use_backface_culling"):
        mat.use_backface_culling = False

    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (520, 0)

    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = img
    tex.extension = "CLIP"
    tex.location = (-160, 140)

    alpha_socket = tex.outputs["Alpha"]
    if clip_img is not None:
        clip_tex = nt.nodes.new("ShaderNodeTexImage")
        clip_tex.image = clip_img
        clip_tex.extension = "CLIP"
        clip_tex.location = (-140, -220)
        if clip_obj is not None and clip_geo is not None:
            _wire_dynamic_clip_coords(nt, clip_tex, clip_obj, clip_geo)
        mul = nt.nodes.new("ShaderNodeMath")
        mul.operation = "MULTIPLY"
        mul.location = (60, -140)
        nt.links.new(alpha_socket, mul.inputs[0])
        nt.links.new(clip_tex.outputs["Alpha"], mul.inputs[1])
        alpha_socket = mul.outputs["Value"]

    if opacity < 0.999:
        op_m = nt.nodes.new("ShaderNodeMath")
        op_m.operation = "MULTIPLY"
        op_m.location = (160, -140)
        op_m.inputs[1].default_value = float(opacity)
        nt.links.new(alpha_socket, op_m.inputs[0])
        alpha_socket = op_m.outputs["Value"]

    if alpha_mode == "CUTOUT":
        gt = nt.nodes.new("ShaderNodeMath")
        gt.operation = "GREATER_THAN"
        gt.location = (160, -260)
        gt.inputs[1].default_value = 0.45
        nt.links.new(alpha_socket, gt.inputs[0])
        alpha_socket = gt.outputs["Value"]

    if shading_mode == "UNLIT_2D":
        # True reflection-free unlit graph (KHR_materials_unlit compatible when no clip math is present)
        trans = nt.nodes.new("ShaderNodeBsdfTransparent")
        trans.location = (240, 120)
        emit = nt.nodes.new("ShaderNodeEmission")
        emit.location = (240, -20)
        nt.links.new(tex.outputs["Color"], emit.inputs["Color"])
        emit.inputs["Strength"].default_value = 1.0
        mix = nt.nodes.new("ShaderNodeMixShader")
        mix.location = (400, 40)
        nt.links.new(alpha_socket, mix.inputs["Fac"])
        nt.links.new(trans.outputs["BSDF"], mix.inputs[1])
        nt.links.new(emit.outputs["Emission"], mix.inputs[2])
        nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])
        return mat

    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (260, 40)
    bsdf.inputs["Roughness"].default_value = 0.85 if shading_mode == "CEL_LIT" else 0.65
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.12 if shading_mode == "CEL_LIT" else 0.35
    nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    if shading_mode == "CEL_LIT" and "Emission Color" in bsdf.inputs:
        nt.links.new(tex.outputs["Color"], bsdf.inputs["Emission Color"])
        bsdf.inputs["Emission Strength"].default_value = 0.35
    nt.links.new(alpha_socket, bsdf.inputs["Alpha"])
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat
