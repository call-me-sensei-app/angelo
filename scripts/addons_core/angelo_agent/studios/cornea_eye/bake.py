# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cycles portable PBR fallback baker for glTF 2.0, VRM, and VRChat Quest avatars."""

from __future__ import annotations

import os
from pathlib import Path
import secrets

from .._shared.fingerprint import sanitize_identifier
from .._shared.validation import make_error_receipt, make_measured_receipt
from ...v300_path_guard import require_write_path
from .node_groups import UV_MAP_EYE
from .nodes import read_cornea_material_params
from .spec import resolve_eye_params


def _save_image_atomic(img, out_path: Path) -> None:
    """Save a Blender image atomically while refusing symlinks on destination and parent path."""
    safe = Path(require_write_path(str(out_path), forbid_symlinks=True))
    safe.parent.mkdir(parents=True, exist_ok=True)
    if safe.is_symlink():
        raise ValueError(f"Refusing to overwrite symlink '{safe}'")
    tmp = safe.with_name(f".{safe.stem}.{os.getpid()}.{secrets.token_hex(4)}.png")
    try:
        img.filepath_raw = str(tmp)
        img.file_format = "PNG"
        img.save()
        os.replace(tmp, safe)
        img.filepath_raw = str(safe)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def bake_portable_fallback(context, obj, cornea_mat, p: dict, t0: float):
    """Bake front-view refracted Albedo, true ``N_eff`` Tangent Normal & per-region ORM via Cycles.

    Uses an isolated single-material temporary mesh copy so multi-material heads (GNM/VRoid)
    never fail or overwrite skin/hair material slots, and restores every scene/bake/node property.
    """
    import bpy

    scene = context.scene
    size = int(p.get("bake_size", 1024))
    out_dir = None
    if p.get("output_dir"):
        try:
            out_dir = Path(require_write_path(str(p["output_dir"]), forbid_symlinks=True))
        except Exception as exc:  # noqa: BLE001
            return make_error_receipt("cornea_eye_ops", "PATH_REFUSED", str(exc), field="output_dir")

    safe_stem = sanitize_identifier(obj.name, prefix="Eye_")
    img_albedo = bpy.data.images.new(f"{safe_stem}_EyeAlbedo", width=size, height=size, alpha=False)
    img_normal = bpy.data.images.new(f"{safe_stem}_EyeNormal", width=size, height=size, alpha=False)
    img_orm = bpy.data.images.new(f"{safe_stem}_EyeORM", width=size, height=size, alpha=False)
    img_albedo.colorspace_settings.name = "sRGB"
    img_normal.colorspace_settings.name = "Non-Color"
    img_orm.colorspace_settings.name = "Non-Color"
    if hasattr(context, "track_id"):
        for im in (img_albedo, img_normal, img_orm):
            context.track_id(im)

    # Save complete render, bake, selection, active object, mode & shader state
    prev_engine = scene.render.engine
    prev_samples = getattr(scene.cycles, "samples", 16)
    prev_device = getattr(scene.cycles, "device", "CPU")
    bake_cfg = scene.render.bake
    prev_margin = bake_cfg.margin
    prev_s2a = bake_cfg.use_selected_to_active
    prev_nspace = bake_cfg.normal_space
    prev_clear = bake_cfg.use_clear
    prev_active = context.view_layer.objects.active
    prev_sel = [o for o in scene.objects if o.select_get()]
    prev_mode = getattr(prev_active, "mode", "OBJECT") if prev_active is not None else "OBJECT"

    nt = cornea_mat.node_tree
    val_bake = nt.nodes.get("BakeView")
    prev_bake_val = float(val_bake.outputs["Value"].default_value) if val_bake is not None else 0.0
    out_cycles = next((n for n in nt.nodes if n.bl_idname == "ShaderNodeOutputMaterial" and n.target == "CYCLES"), None)
    g_ref = nt.nodes.get("CorneaRefract")
    g_shade = nt.nodes.get("CorneaShade")

    temp_nodes = []
    prev_cycles_link = None
    bake_ob = None
    bake_me = None
    try:
        if prev_active is not None and prev_mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")

        # Isolated single-material mesh copy avoids touching foreign/linked slots on multi-material heads
        bake_me = obj.data.copy()
        bake_me.materials.clear()
        bake_me.materials.append(cornea_mat)
        for poly in bake_me.polygons:
            poly.material_index = 0
        if UV_MAP_EYE in bake_me.uv_layers:
            bake_me.uv_layers.active = bake_me.uv_layers[UV_MAP_EYE]
            bake_me.uv_layers[UV_MAP_EYE].active_render = True
        bake_ob = bpy.data.objects.new(f"_{safe_stem}_BakeProxy", bake_me)
        bake_ob.matrix_world = obj.matrix_world.copy()
        scene.collection.objects.link(bake_ob)

        if val_bake is not None:
            val_bake.outputs["Value"].default_value = 1.0
        for o in prev_sel:
            o.select_set(False)
        bake_ob.select_set(True)
        context.view_layer.objects.active = bake_ob

        scene.render.engine = "CYCLES"
        scene.cycles.device = "CPU"
        scene.cycles.samples = 4
        bake_cfg.margin = 4
        bake_cfg.use_selected_to_active = False
        bake_cfg.normal_space = "TANGENT"
        bake_cfg.use_clear = True

        temp_tex = nt.nodes.new("ShaderNodeTexImage")
        temp_tex.name = "_AngeloEyeBakeTarget"
        temp_tex.location = (1800, -900)
        temp_nodes.append(temp_tex)
        for n in nt.nodes:
            n.select = False
        temp_tex.select = True
        nt.nodes.active = temp_tex

        if out_cycles is not None and out_cycles.inputs["Surface"].is_linked:
            prev_cycles_link = out_cycles.inputs["Surface"].links[0].from_socket

        # 1. Bake front-view refracted Albedo via Emit
        if out_cycles is not None and g_shade is not None:
            temp_emit = nt.nodes.new("ShaderNodeEmission")
            temp_emit.location = (1500, -900)
            temp_nodes.append(temp_emit)
            nt.links.new(g_shade.outputs["Base Color"], temp_emit.inputs["Color"])
            nt.links.new(temp_emit.outputs["Emission"], out_cycles.inputs["Surface"])
        temp_tex.image = img_albedo
        bpy.ops.object.bake(type="EMIT")
        img_albedo.pack()

        # 2. Bake true concave N_eff Shading Normal using pure Diffuse BSDF (unbiased by 100% weight Coat!)
        if out_cycles is not None and g_ref is not None:
            temp_diff = nt.nodes.new("ShaderNodeBsdfDiffuse")
            temp_diff.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
            temp_diff.location = (1500, -1060)
            temp_nodes.append(temp_diff)
            nt.links.new(g_ref.outputs["Shading Normal"], temp_diff.inputs["Normal"])
            nt.links.new(temp_diff.outputs["BSDF"], out_cycles.inputs["Surface"])
        temp_tex.image = img_normal
        bpy.ops.object.bake(type="NORMAL")
        img_normal.pack()

        # 3. Bake per-region ORM (R=AO 1.0, G=Roughness 0.14 iris / 0.07 sclera, B=Metallic 0.0)
        if out_cycles is not None and g_ref is not None:
            orm_mix = nt.nodes.new("ShaderNodeMix")
            orm_mix.data_type = "FLOAT"
            orm_mix.clamp_factor = True
            _by_id = lambda socks, ident: next(s for s in socks if s.identifier == ident)
            _by_id(orm_mix.inputs, "A_Float").default_value = 0.14
            _by_id(orm_mix.inputs, "B_Float").default_value = 0.07
            nt.links.new(g_ref.outputs["Sclera Mask"], _by_id(orm_mix.inputs, "Factor_Float"))
            orm_rgb = nt.nodes.new("ShaderNodeCombineColor")
            orm_rgb.inputs["Red"].default_value = 1.0
            orm_rgb.inputs["Blue"].default_value = 0.0
            nt.links.new(_by_id(orm_mix.outputs, "Result_Float"), orm_rgb.inputs["Green"])
            orm_emit = nt.nodes.new("ShaderNodeEmission")
            nt.links.new(orm_rgb.outputs["Color"], orm_emit.inputs["Color"])
            nt.links.new(orm_emit.outputs["Emission"], out_cycles.inputs["Surface"])
            temp_nodes.extend([orm_mix, orm_rgb, orm_emit])
        temp_tex.image = img_orm
        bpy.ops.object.bake(type="EMIT")
        img_orm.pack()
    finally:
        if out_cycles is not None and prev_cycles_link is not None:
            nt.links.new(prev_cycles_link, out_cycles.inputs["Surface"])
        for nd in reversed(temp_nodes):
            if nd.name in nt.nodes:
                nt.nodes.remove(nd)
        if val_bake is not None:
            val_bake.outputs["Value"].default_value = prev_bake_val
        if bake_ob is not None and bake_ob.name in bpy.data.objects:
            bpy.data.objects.remove(bake_ob, do_unlink=True)
        if bake_me is not None and bake_me.users == 0:
            bpy.data.meshes.remove(bake_me)
        scene.render.engine = prev_engine
        if hasattr(scene, "cycles"):
            scene.cycles.samples = prev_samples
            scene.cycles.device = prev_device
        bake_cfg.margin = prev_margin
        bake_cfg.use_selected_to_active = prev_s2a
        bake_cfg.normal_space = prev_nspace
        bake_cfg.use_clear = prev_clear
        for o in scene.objects:
            if o.select_get():
                o.select_set(False)
        for o in prev_sel:
            if o.name in scene.objects:
                o.select_set(True)
        if prev_active is not None and prev_active.name in scene.objects:
            context.view_layer.objects.active = prev_active
            if prev_mode != "OBJECT":
                try:
                    bpy.ops.object.mode_set(mode=prev_mode)
                except Exception:
                    pass

    # Build portable glTF 2.0 / VRM / Quest fallback material with Albedo + N_eff Normal + wired ORM!
    resolved = resolve_eye_params(p, base_params=read_cornea_material_params(cornea_mat))
    fb_mat = bpy.data.materials.new(f"{safe_stem}_EyeFallback")
    fb_mat.use_fake_user = False
    if hasattr(context, "track_id"):
        context.track_id(fb_mat)
    if fb_mat.node_tree is None:
        fb_mat.use_nodes = True
    fnt = fb_mat.node_tree
    fnt.nodes.clear()
    fout = fnt.nodes.new("ShaderNodeOutputMaterial")
    fout.location = (560, 0)
    fbsdf = fnt.nodes.new("ShaderNodeBsdfPrincipled")
    fbsdf.location = (180, 0)
    if "IOR" in fbsdf.inputs:
        fbsdf.inputs["IOR"].default_value = float(resolved["ior"])
    if "Coat Weight" in fbsdf.inputs:
        fbsdf.inputs["Coat Weight"].default_value = 1.0
    if "Coat Roughness" in fbsdf.inputs:
        fbsdf.inputs["Coat Roughness"].default_value = float(resolved["cornea_roughness"])

    uv_node = fnt.nodes.new("ShaderNodeUVMap")
    uv_node.uv_map = UV_MAP_EYE if UV_MAP_EYE in obj.data.uv_layers else (obj.data.uv_layers[0].name if obj.data.uv_layers else "")
    uv_node.location = (-740, 0)

    ta = fnt.nodes.new("ShaderNodeTexImage")
    ta.image = img_albedo
    ta.location = (-440, 220)
    t_orm = fnt.nodes.new("ShaderNodeTexImage")
    t_orm.image = img_orm
    t_orm.location = (-440, 0)
    sep_orm = fnt.nodes.new("ShaderNodeSeparateColor")
    sep_orm.location = (-140, 0)
    tn = fnt.nodes.new("ShaderNodeTexImage")
    tn.image = img_normal
    tn.location = (-440, -240)
    nmap = fnt.nodes.new("ShaderNodeNormalMap")
    nmap.uv_map = uv_node.uv_map
    nmap.location = (-140, -240)

    for tx in (ta, t_orm, tn):
        fnt.links.new(uv_node.outputs["UV"], tx.inputs["Vector"])
    fnt.links.new(ta.outputs["Color"], fbsdf.inputs["Base Color"])
    fnt.links.new(t_orm.outputs["Color"], sep_orm.inputs["Color"])
    fnt.links.new(sep_orm.outputs["Green"], fbsdf.inputs["Roughness"])
    fnt.links.new(sep_orm.outputs["Blue"], fbsdf.inputs["Metallic"])
    fnt.links.new(tn.outputs["Color"], nmap.inputs["Color"])
    fnt.links.new(nmap.outputs["Normal"], fbsdf.inputs["Normal"])
    fnt.links.new(fbsdf.outputs["BSDF"], fout.inputs["Surface"])

    saved_files = []
    ext_effects = []
    if out_dir is not None:
        try:
            for im, fname in (
                (img_albedo, f"{safe_stem}_albedo.png"),
                (img_normal, f"{safe_stem}_normal.png"),
                (img_orm, f"{safe_stem}_orm.png"),
            ):
                fp = out_dir / fname
                _save_image_atomic(im, fp)
                saved_files.append(str(fp))
                ext_effects.append(f"write:{fp}")
        except Exception as exc:  # noqa: BLE001
            return make_error_receipt("cornea_eye_ops", "PATH_REFUSED", str(exc), field="output_dir")

    import time
    return make_measured_receipt(
        "cornea_eye_ops",
        "BAKE_FALLBACK",
        measured={
            "object": obj.name,
            "fallback_material": fb_mat.name,
            "images": [img_albedo.name, img_normal.name, img_orm.name],
            "bake_size": size,
            "saved_files": saved_files,
            "gltf_extensions": ["KHR_materials_clearcoat", "KHR_materials_ior"],
            "next": "Assign fallback_material before glTF 2.0 / VRM / VRChat Quest export, or run EXPORT_RUNTIME for PC/desktop custom shaders.",
        },
        changed=[{"name": fb_mat.name, "type": "MATERIAL"}],
        artifacts=[{"path": f, "kind": "image"} for f in saved_files],
        external_effects=ext_effects,
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
    )


__all__ = ("bake_portable_fallback",)
