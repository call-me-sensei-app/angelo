# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""VRM material MToon extraction, image byte encoding, and transactional glTF shader bridging."""

from contextlib import contextmanager
import os

import bpy

from . import owned_paths, private_roots
from .vrm_spec import DEFAULT_MTOON, default_shade_linear


def _detect_image_mime(raw):
    if raw[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if raw[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    return None


def image_to_png_bytes(img):
    """Encode a Blender Image datablock into PNG/JPEG bytes without mutating or leaking scene datablocks."""
    if img is None:
        return None
    is_dirty = bool(getattr(img, "is_dirty", False))
    if not is_dirty and img.packed_file is not None and img.packed_file.data:
        raw = bytes(img.packed_file.data)
        mime = _detect_image_mime(raw)
        if mime is not None:
            return raw, mime
    if not is_dirty and getattr(img, "source", "") == "FILE" and getattr(img, "filepath", ""):
        abs_path = bpy.path.abspath(img.filepath)
        if abs_path and os.path.isfile(abs_path):
            with open(abs_path, "rb") as fh:
                raw = fh.read()
            mime = _detect_image_mime(raw)
            if mime is not None:
                return raw, mime
    if img.size[0] <= 0 or img.size[1] <= 0:
        return None

    with private_roots.TemporaryDirectory("angelo-vrm-img-") as tmp:
        out_path = os.path.join(tmp, "image.png")
        scene = getattr(bpy.context, "scene", None)
        if scene is not None and hasattr(img, "save_render"):
            img_set = scene.render.image_settings
            old_fmt = img_set.file_format
            try:
                img_set.file_format = "PNG"
                with owned_paths.angelo_writes(tmp):
                    img.save_render(out_path, scene=scene)
                if os.path.isfile(out_path) and os.path.getsize(out_path) > 0:
                    with open(out_path, "rb") as fh:
                        return fh.read(), "image/png"
            except Exception:
                pass
            finally:
                img_set.file_format = old_fmt

        copy_img = bpy.data.images.new(name="__angelo_vrm_tmp__", width=img.size[0], height=img.size[1], alpha=True)
        try:
            copy_img.pixels.foreach_set(list(img.pixels))
            copy_img.filepath_raw = out_path
            copy_img.file_format = "PNG"
            copy_img.save()
            with open(out_path, "rb") as fh:
                return fh.read(), "image/png"
        finally:
            bpy.data.images.remove(copy_img, do_unlink=True)


def _active_output_node(tree):
    outputs = [n for n in tree.nodes if n.type == "OUTPUT_MATERIAL" and not getattr(n, "mute", False)]
    for target, active in (("EEVEE", True), ("ALL", True), ("EEVEE", False), ("ALL", False), ("CYCLES", True)):
        for node in outputs:
            if getattr(node, "target", "ALL") == target and (not active or getattr(node, "is_active_output", True)):
                return node
    return outputs[0] if outputs else None


def _all_active_outputs(tree):
    """Return the effective Material Output node for each distinct target (EEVEE, ALL, CYCLES).

    Blender clears ``is_active_output`` on all other OUTPUT_MATERIAL nodes when any one is
    marked active, yet ``ntreeShaderOutputNode`` still resolves EEVEE and CYCLES targets
    independently. Bridging every per-target effective output keeps glTF export consistent.
    """
    outputs = [n for n in tree.nodes if n.type == "OUTPUT_MATERIAL" and not getattr(n, "mute", False)]
    chosen = []
    for target in ("EEVEE", "ALL", "CYCLES"):
        matching = [n for n in outputs if getattr(n, "target", "ALL") == target]
        if not matching:
            continue
        act = next((n for n in matching if getattr(n, "is_active_output", False)), matching[0])
        chosen.append(act)
    return chosen or outputs[:1]


def _find_npr_group(nodes):
    for nd in nodes:
        if nd.type != "GROUP":
            continue
        if nd.get("angelo_npr_stylized_group"):
            return nd
        if "Base Color" in nd.inputs and "Shadow Color" in nd.inputs:
            nt = getattr(nd, "node_tree", None)
            if nt is not None and any(sn.type == "LIGHT_ACCUMULATION" for sn in nt.nodes):
                return nd
    return None


def _walk_upstream(start_node):
    """Return upstream nodes reachable from ``start_node`` in BFS order."""
    if start_node is None:
        return []
    ordered, seen, queue = [], {start_node}, [start_node]
    while queue:
        cur = queue.pop(0)
        ordered.append(cur)
        for inp in getattr(cur, "inputs", ()):
            if inp.is_linked:
                for lk in inp.links:
                    fn = lk.from_node
                    if fn is not None and fn not in seen:
                        seen.add(fn)
                        queue.append(fn)
    return ordered


def _find_upstream_image(socket, max_depth=8):
    """Trace a color/normal input socket upstream to find a linked ``TEX_IMAGE`` datablock."""
    if socket is None or not socket.is_linked:
        return None
    queue = [(lk.from_node, 0) for lk in socket.links if lk.from_node is not None]
    seen = set()
    while queue:
        nd, depth = queue.pop(0)
        if nd in seen or depth > max_depth:
            continue
        seen.add(nd)
        if nd.type == "TEX_IMAGE" and nd.image is not None:
            return nd.image
        if nd.type in ("NORMAL_MAP", "BUMP"):
            continue
        for inp in getattr(nd, "inputs", ()):
            if inp.is_linked:
                for lk in inp.links:
                    if lk.from_node is not None:
                        queue.append((lk.from_node, depth + 1))
    return None


def _find_normal_image(nodes):
    for nd in nodes:
        if nd.type == "NORMAL_MAP":
            ci = nd.inputs.get("Color")
            img = _find_upstream_image(ci, max_depth=4)
            if img is not None:
                return img
    return None


def _luminance(rgb):
    return 0.2126 * float(rgb[0]) + 0.7152 * float(rgb[1]) + 0.0722 * float(rgb[2])


def extract_material_mtoon(mat, extra_textures, export_mtoon=True):
    """Extract MToon / PBR / Anime Toon properties from a Blender material without touching deprecated APIs."""
    cfg = getattr(mat, "angelo_vrm_mtoon", None)
    base_rgba = [float(c) for c in getattr(mat, "diffuse_color", (1.0, 1.0, 1.0, 1.0))[:4]]
    shade_rgb, rim_rgb, emissive_rgb = None, [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
    is_unlit = has_toon = bridge_needed = False
    base_image = normal_image = None
    alpha_mode = None
    alpha_cutoff = float(getattr(mat, "alpha_threshold", 0.5))
    explicit_base_color = False

    tree = mat.node_tree if getattr(mat, "node_tree", None) is not None else None
    out_node = _active_output_node(tree) if tree is not None else None
    surf_in = out_node.inputs.get("Surface") if out_node is not None else None
    surf_node = surf_in.links[0].from_node if (surf_in is not None and surf_in.is_linked) else None

    if surf_node is not None:
        upstream = _walk_upstream(surf_node)
        normal_image = _find_normal_image(upstream)
        npr_group = _find_npr_group(upstream)
        light_acc = next((n for n in upstream if n.type == "LIGHT_ACCUMULATION"), None)
        s2rgb = next((n for n in upstream if n.type == "SHADERTORGB"), None)
        ramps = [n for n in upstream if n.type == "VALTORGB"]
        toon = next((n for n in upstream if n.type == "BSDF_TOON"), None)
        principled = next((n for n in upstream if n.type == "BSDF_PRINCIPLED"), None)
        emissions = [n for n in upstream if n.type == "EMISSION"]
        layer_w = next((n for n in upstream if n.type == "LAYER_WEIGHT"), None)

        if npr_group is not None:
            # Blender 5.3 AngeloNPRStylized node group (per-light LightAccumulation + Shadow/Rim sockets).
            has_toon = True
            bridge_needed = True
            bc = npr_group.inputs.get("Base Color")
            sc = npr_group.inputs.get("Shadow Color")
            rc = npr_group.inputs.get("Rim Color")
            rs = npr_group.inputs.get("Rim Strength")
            nrm_in = npr_group.inputs.get("Normal")
            if bc is not None:
                base_image = _find_upstream_image(bc, max_depth=8)
                if base_image is not None:
                    base_rgba = [1.0, 1.0, 1.0, 1.0]
                else:
                    base_rgba = [float(c) for c in bc.default_value[:4]]
                    explicit_base_color = True
            if sc is not None and not sc.is_linked:
                shade_rgb = [float(c) for c in sc.default_value[:3]]
            if rc is not None and not rc.is_linked:
                r_str = float(rs.default_value) if (rs is not None and not rs.is_linked) else 0.25
                if r_str > 1e-4:
                    rim_rgb = [min(1.0, float(c) * min(1.0, r_str)) for c in rc.default_value[:3]]
            if normal_image is None and nrm_in is not None and nrm_in.is_linked:
                normal_image = _find_upstream_image(nrm_in, max_depth=4)
        elif light_acc is not None:
            # Standalone Blender 5.3 LightAccumulation NPR graph.
            has_toon = True
            bridge_needed = True
            dc = light_acc.inputs.get("Diffuse Color")
            base_image = _find_upstream_image(dc, max_depth=8) if dc is not None else None
            if base_image is not None:
                base_rgba = [1.0, 1.0, 1.0, 1.0]
            elif dc is not None:
                base_rgba = [float(c) for c in dc.default_value[:4]]
                explicit_base_color = True
            if emissions:
                sh_col = [float(c) for c in emissions[0].inputs["Color"].default_value[:3]]
                sh_st = float(emissions[0].inputs["Strength"].default_value)
                shade_rgb = [min(1.0, c * max(0.35, sh_st)) for c in sh_col]
        elif s2rgb is not None:
            # EEVEE Cel / ShaderToRGB -> ColorRamp toon pipelines (including Angelo EEVEE_CEL).
            has_toon = True
            bridge_needed = True
            explicit_base_color = True
            # Prefer upstream image on shader feeding ShaderToRGB, else anywhere upstream of Output.
            s_in = s2rgb.inputs.get("Shader")
            if s_in is not None and s_in.is_linked:
                base_image = _find_upstream_image(s_in, max_depth=8)
            if base_image is None:
                base_image = _find_upstream_image(surf_in, max_depth=8)
            if ramps:
                elems = list(ramps[0].color_ramp.elements)
                if len(elems) >= 2:
                    ordered = sorted(elems, key=lambda e: (_luminance(e.color), e.position))
                    shade_rgb = [float(c) for c in ordered[0].color[:3]]
                    lit = [float(c) for c in ordered[-1].color[:4]]
                    base_rgba = [1.0, 1.0, 1.0, lit[3]] if base_image is not None else lit
                elif len(elems) == 1:
                    base_rgba = [float(c) for c in elems[0].color[:4]]
                    shade_rgb = default_shade_linear(base_rgba[:3])
            elif principled is not None:
                bc = principled.inputs.get("Base Color")
                if bc is not None:
                    base_rgba = [float(c) for c in bc.default_value[:4]]
            if layer_w is not None:
                # Check if a Mix/Emission uses Layer Weight for rim color.
                rim_em = next((e for e in emissions if e is not surf_node), None)
                if rim_em is not None:
                    rim_rgb = [float(c) * 0.35 for c in rim_em.inputs["Color"].default_value[:3]]
        elif toon is not None:
            # Cycles Toon BSDF (including Angelo CYCLES_TOON: AddShader(BSDF_TOON, Emission) + rim).
            has_toon = True
            bridge_needed = True
            explicit_base_color = True
            tc = toon.inputs.get("Color")
            delta = [float(c) for c in tc.default_value[:4]] if tc is not None else [1.0, 1.0, 1.0, 1.0]
            base_image = _find_upstream_image(tc, max_depth=6) if tc is not None else None
            if emissions:
                sh_col = [float(c) for c in emissions[0].inputs["Color"].default_value[:3]]
                sh_st = float(emissions[0].inputs["Strength"].default_value)
                shade_rgb = [min(1.0, c * max(0.35, sh_st)) for c in sh_col]
                if base_image is None:
                    base_rgba = [min(1.0, delta[i] + sh_col[i] * sh_st) for i in range(3)] + [delta[3]]
                else:
                    base_rgba = [1.0, 1.0, 1.0, delta[3]]
            else:
                base_rgba = [1.0, 1.0, 1.0, delta[3]] if base_image is not None else delta
                shade_rgb = default_shade_linear(base_rgba[:3])
            if layer_w is not None and len(emissions) >= 2:
                rim_rgb = [float(c) * 0.35 for c in emissions[-1].inputs["Color"].default_value[:3]]
        elif surf_node.type == "BSDF_PRINCIPLED":
            bc = surf_node.inputs.get("Base Color")
            alp = surf_node.inputs.get("Alpha")
            alpha_val = float(alp.default_value) if (alp is not None and not alp.is_linked) else 1.0
            if bc is not None:
                base_rgba = [float(bc.default_value[0]), float(bc.default_value[1]),
                             float(bc.default_value[2]), alpha_val]
                if bc.is_linked:
                    base_image = _find_upstream_image(bc, max_depth=6)
                else:
                    explicit_base_color = True
            em, ems = surf_node.inputs.get("Emission Color"), surf_node.inputs.get("Emission Strength")
            if em is not None and ems is not None and float(ems.default_value) > 1e-4:
                st = float(ems.default_value)
                emissive_rgb = [min(1.0, float(em.default_value[i]) * st) for i in range(3)]
            if alp is not None and not alp.is_linked and alpha_val < 0.999:
                alpha_mode = "BLEND"
        elif surf_node.type == "EMISSION" and not any(
            n.type in ("BSDF_PRINCIPLED", "BSDF_DIFFUSE", "BSDF_TOON", "SHADERTORGB", "LIGHT_ACCUMULATION")
            for n in upstream
        ):
            is_unlit = True
            ec = surf_node.inputs.get("Color")
            base_rgba = [float(c) for c in ec.default_value[:4]] if ec is not None else [1.0, 1.0, 1.0, 1.0]
            base_image = _find_upstream_image(ec, max_depth=6) if ec is not None else None
            explicit_base_color = base_image is None
            # Direct Emission->Output exports cleanly via glTF KHR_materials_unlit unless complex nodes sit upstream.
            bridge_needed = bool(ec is not None and ec.is_linked and ec.links[0].from_node.type != "TEX_IMAGE")
        else:
            # Other custom/diffuse/mix surface trees: bridge to Principled for glTF texture/color survival.
            bridge_needed = True
            base_image = _find_upstream_image(surf_in, max_depth=8)
            if principled is not None:
                bc = principled.inputs.get("Base Color")
                if bc is not None:
                    base_rgba = [float(c) for c in bc.default_value[:4]]
                    explicit_base_color = base_image is None
            else:
                explicit_base_color = base_image is None

    res = dict(DEFAULT_MTOON)
    res.update({
        "enabled": bool(export_mtoon),
        "unlit": is_unlit,
        "baseColorFactor": base_rgba,
        "shadeColorFactor": shade_rgb if shade_rgb is not None else default_shade_linear(base_rgba[:3]),
        "parametricRimColorFactor": rim_rgb,
        "emissiveFactor": emissive_rgb,
        "doubleSided": not getattr(mat, "use_backface_culling", False),
        "alphaMode": alpha_mode,
        "alphaCutoff": alpha_cutoff,
        "_explicit_base_color": explicit_base_color,
        "_explicit_alpha": alpha_mode is not None,
        "_bridge_needed": bridge_needed,
        "_base_image": base_image,
        "_normal_image": normal_image,
    })
    if has_toon:
        res["shadingToonyFactor"], res["shadingShiftFactor"] = 0.9, -0.08

    if cfg is not None and cfg.use_custom:
        res.update({
            "enabled": bool(cfg.enabled),
            "unlit": bool(cfg.unlit),
            "shadeColorFactor": [float(c) for c in cfg.shade_color[:3]],
            "shadingShiftFactor": float(cfg.shading_shift),
            "shadingToonyFactor": float(cfg.shading_toony),
            "giEqualizationFactor": float(cfg.gi_equalization),
            "parametricRimColorFactor": [float(c) for c in cfg.rim_color[:3]],
            "parametricRimFresnelPowerFactor": float(cfg.rim_fresnel_power),
            "parametricRimLiftFactor": float(cfg.rim_lift),
            "rimLightingMixFactor": float(cfg.rim_lighting_mix),
            "matcapFactor": [float(c) for c in cfg.matcap_color[:3]],
            "outlineWidthMode": cfg.outline_mode,
            "outlineWidthFactor": float(cfg.outline_width),
            "outlineColorFactor": [float(c) for c in cfg.outline_color[:3]],
            "outlineLightingMixFactor": float(cfg.outline_lighting_mix),
            "transparentWithZWrite": bool(cfg.transparent_with_z_write),
            "renderQueueOffsetNumber": int(cfg.render_queue_offset),
        })
        if cfg.transparent_with_z_write:
            res["alphaMode"] = "BLEND"
            res["_explicit_alpha"] = True
        for prop_attr, key_field in (
            ("shade_texture", "shadeTextureKey"),
            ("matcap_texture", "matcapTextureKey"),
            ("rim_texture", "rimTextureKey"),
            ("outline_texture", "outlineTextureKey"),
        ):
            blob = image_to_png_bytes(getattr(cfg, prop_attr, None))
            if blob is not None:
                tkey = f"{mat.name}_{prop_attr}"
                extra_textures[tkey] = blob
                res[key_field] = tkey
    return res


def _restore_one_bridge(tree, surf_in, old_from, added):
    try:
        for lk in list(surf_in.links):
            tree.links.remove(lk)
        if old_from is not None:
            tree.links.new(old_from, surf_in)
    finally:
        for nd in added:
            try:
                tree.nodes.remove(nd)
            except Exception:
                pass


@contextmanager
def bridged_toon_materials(meshes, mat_configs):
    """Transactionally wire temporary Principled BSDF fallbacks on non-PBR toon shaders during glTF export."""
    restores, seen = [], set()
    try:
        for m in meshes:
            for slot in m.material_slots:
                mat = slot.material
                if mat is None or mat.name in seen or getattr(mat, "library", None) is not None:
                    continue
                seen.add(mat.name)
                tree = getattr(mat, "node_tree", None)
                cfg = mat_configs.get(mat.name)
                if tree is None or not cfg or not cfg.get("_bridge_needed"):
                    continue
                out_nodes = _all_active_outputs(tree)
                surf_ins = [o.inputs.get("Surface") for o in out_nodes if o.inputs.get("Surface") is not None]
                if not surf_ins:
                    continue
                added = []
                bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
                added.append(bsdf)
                bc = cfg["baseColorFactor"]
                bsdf.inputs["Base Color"].default_value = (bc[0], bc[1], bc[2], 1.0)
                if "Alpha" in bsdf.inputs and len(bc) > 3:
                    bsdf.inputs["Alpha"].default_value = float(bc[3])
                bsdf.inputs["Metallic"].default_value = 0.0
                bsdf.inputs["Roughness"].default_value = 1.0
                if cfg.get("_base_image") is not None:
                    tex = tree.nodes.new("ShaderNodeTexImage")
                    added.append(tex)
                    tex.image = cfg["_base_image"]
                    tree.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
                if cfg.get("_normal_image") is not None and "Normal" in bsdf.inputs:
                    ntex = tree.nodes.new("ShaderNodeTexImage")
                    added.append(ntex)
                    ntex.image = cfg["_normal_image"]
                    nmap = tree.nodes.new("ShaderNodeNormalMap")
                    added.append(nmap)
                    tree.links.new(ntex.outputs["Color"], nmap.inputs["Color"])
                    tree.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
                for idx_s, surf_in in enumerate(surf_ins):
                    old_from = surf_in.links[0].from_socket if surf_in.is_linked else None
                    # Only free the shared temp nodes once (on the first restored output).
                    restores.append((tree, surf_in, old_from, added if idx_s == 0 else []))
                    for lk in list(surf_in.links):
                        tree.links.remove(lk)
                    tree.links.new(bsdf.outputs["BSDF"], surf_in)
        yield
    finally:
        for tree, surf_in, old_from, added in reversed(restores):
            _restore_one_bridge(tree, surf_in, old_from, added)
