# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""VRM MToon & Anime Toon material extraction, lossless PNG encoding, transactional bridge, and reactive viewport shaders.

Supports Blender 5.3's ``AngeloNPRStylized`` group (``ShaderNodeLightAccumulation``) for EEVEE Next and
``ShaderNodeBsdfToon`` for Cycles, preserving alpha cutout/blend, base color tinting, emission, and auxiliary
textures losslessly across VRM 1.0 / 0.x round-trips without AgX view-transform corruption.
"""

from contextlib import contextmanager
import json
import os
import struct
import zlib

try:
    import bpy
except ImportError:  # Host unit tests without Blender (e.g. encode_rgba_png).
    bpy = None

from .vrm_spec import DEFAULT_MTOON, MTOON1_SPEC_DEFAULTS, default_shade_linear, mtoon_to_npr_params

_HYDRATING_MTOON = False


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    body = tag + data
    return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)


def encode_rgba_png(width: int, height: int, rgba_floats) -> bytes:
    """Losslessly encode flat bottom-to-top Blender RGBA float pixels ``[0..1]`` into an 8-bit RGBA PNG (no AgX)."""
    w, h = int(width), int(height)
    if w <= 0 or h <= 0:
        raise ValueError("PNG dimensions must be positive.")
    row_floats = w * 4
    raw = bytearray()
    # Blender Image.pixels stores rows bottom-to-top; PNG stores top-to-bottom.
    for y in range(h - 1, -1, -1):
        raw.append(0)  # filter type 0 (None)
        base = y * row_floats
        row = rgba_floats[base:base + row_floats]
        raw.extend(
            0 if v <= 0.0 else (255 if v >= 1.0 else int(v * 255.0 + 0.5))
            for v in row
        )
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=6)
    return b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")


def image_to_png_bytes(img):
    """Return ``(bytes, mime_type)`` for a Blender ``Image`` without ever running AgX View Transform."""
    if img is None:
        return None
    packed = getattr(img, "packed_file", None)
    if packed is not None and not getattr(img, "is_dirty", False):
        data = bytes(packed.data)
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            return data, "image/png"
        if data[:3] == b"\xff\xd8\xff":
            return data, "image/jpeg"
    fp = getattr(img, "filepath", "")
    if fp and not getattr(img, "is_dirty", False):
        abs_fp = bpy.path.abspath(fp)
        if os.path.isfile(abs_fp):
            with open(abs_fp, "rb") as fh:
                data = fh.read()
            if data[:8] == b"\x89PNG\r\n\x1a\n":
                return data, "image/png"
            if data[:3] == b"\xff\xd8\xff":
                return data, "image/jpeg"
    w, h = int(img.size[0]), int(img.size[1])
    if w <= 0 or h <= 0:
        return None
    # Direct raw pixel serialization: bypasses AgX view transform completely and writes zero temp files!
    buf = [0.0] * (w * h * 4)
    img.pixels.foreach_get(buf)
    return encode_rgba_png(w, h, buf), "image/png"


def _active_output_node(tree):
    outputs = [n for n in tree.nodes if n.type == "OUTPUT_MATERIAL" and not getattr(n, "mute", False)]
    for target, active in (("EEVEE", True), ("ALL", True), ("EEVEE", False), ("ALL", False), ("CYCLES", True)):
        for node in outputs:
            if getattr(node, "target", "ALL") == target and (not active or getattr(node, "is_active_output", True)):
                return node
    return outputs[0] if outputs else None


def _all_active_outputs(tree):
    """Return the effective Material Output node for each distinct target (EEVEE, ALL, CYCLES)."""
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


def _mix_sock(node, identifier, *, output=False):
    col = node.outputs if output else node.inputs
    return next((s for s in col if s.identifier == identifier), None)


def _find_base_tint_factor(bc_socket):
    """If ``bc_socket`` is fed by a MULTIPLY Mix node with an image on A and tint color on B, return that RGB."""
    if bc_socket is None or not bc_socket.is_linked:
        return None
    fn = bc_socket.links[0].from_node
    if fn is not None and fn.type == "MIX" and getattr(fn, "blend_type", "") == "MULTIPLY":
        b_col = _mix_sock(fn, "B_Color")
        if b_col is not None and not b_col.is_linked:
            return [float(c) for c in b_col.default_value[:3]]
    return None


def _dedupe_extra_texture(img, extra_textures, fallback_key):
    """Pack ``img`` into ``extra_textures`` once per Blender Image datablock (prevents duplicate GLB blobs)."""
    if img is None:
        return None
    tkey = f"__vrm_img_{img.as_pointer()}" if hasattr(img, "as_pointer") else fallback_key
    if tkey in extra_textures:
        return tkey
    blob = image_to_png_bytes(img)
    if blob is None:
        return None
    extra_textures[tkey] = blob
    return tkey


def extract_material_mtoon(mat, extra_textures, export_mtoon=True):
    """Extract MToon / PBR / Anime Toon properties from a Blender material cleanly and losslessly."""
    cfg = getattr(mat, "angelo_vrm_mtoon", None)
    base_rgba = [float(c) for c in getattr(mat, "diffuse_color", (1.0, 1.0, 1.0, 1.0))[:4]]
    shade_rgb, rim_rgb, emissive_rgb = None, [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
    emissive_strength = 1.0
    is_unlit = has_toon = bridge_needed = False
    base_image = normal_image = emissive_image = None
    alpha_mode = None
    alpha_cutoff = float(getattr(mat, "alpha_threshold", 0.5))
    explicit_base_color = False
    has_alpha_link = False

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
        has_transp = any(n.type == "BSDF_TRANSPARENT" for n in upstream)
        cutout_node = next((n for n in upstream if n.name == "MToonAlphaCutout" and n.type == "MATH"), None)
        em_node = next((n for n in upstream if n.name == "MToonEmissive" and n.type == "EMISSION"), None)

        if has_transp:
            has_alpha_link = True
            if cutout_node is not None:
                alpha_mode = "MASK"
                alpha_cutoff = float(cutout_node.inputs[1].default_value)
            elif getattr(mat, "surface_render_method", "DITHERED") == "BLENDED":
                alpha_mode = "BLEND"
            else:
                alpha_mode = "BLEND"

        if em_node is not None:
            ec = em_node.inputs.get("Color")
            es = em_node.inputs.get("Strength")
            em_st = float(es.default_value) if es is not None else 1.0
            emissive_image = _find_upstream_image(ec, max_depth=4) if ec is not None else None
            if ec is not None and not ec.is_linked:
                emissive_rgb = [float(c) for c in ec.default_value[:3]]
            elif emissive_image is not None:
                emissive_rgb = [1.0, 1.0, 1.0]
            emissive_strength = max(0.0, em_st)

        if npr_group is not None:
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
                    tint = _find_base_tint_factor(bc)
                    base_rgba = [tint[0], tint[1], tint[2], 1.0] if tint is not None else [1.0, 1.0, 1.0, 1.0]
                    explicit_base_color = tint is not None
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
            has_toon = True
            bridge_needed = True
            explicit_base_color = True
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
                rim_em = next((e for e in emissions if e is not surf_node), None)
                if rim_em is not None:
                    rim_rgb = [float(c) * 0.35 for c in rim_em.inputs["Color"].default_value[:3]]
        elif toon is not None:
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
            if alp is not None and alp.is_linked:
                has_alpha_link = True
            if bc is not None:
                base_rgba = [float(bc.default_value[0]), float(bc.default_value[1]),
                             float(bc.default_value[2]), alpha_val]
                if bc.is_linked:
                    base_image = _find_upstream_image(bc, max_depth=6)
                    tint = _find_base_tint_factor(bc)
                    if tint is not None:
                        base_rgba = [tint[0], tint[1], tint[2], alpha_val]
                        explicit_base_color = True
                else:
                    explicit_base_color = True
            em, ems = surf_node.inputs.get("Emission Color"), surf_node.inputs.get("Emission Strength")
            if em is not None and ems is not None and float(ems.default_value) > 1e-4:
                st = float(ems.default_value)
                emissive_image = _find_upstream_image(em, max_depth=4) if em.is_linked else None
                emissive_rgb = [1.0, 1.0, 1.0] if emissive_image is not None else [float(em.default_value[i]) for i in range(3)]
                emissive_strength = st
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
            tint = _find_base_tint_factor(ec) if base_image is not None else None
            if tint is not None:
                base_rgba = [tint[0], tint[1], tint[2], base_rgba[3]]
                explicit_base_color = True
            else:
                explicit_base_color = base_image is None
            bridge_needed = bool(has_transp or (ec is not None and ec.is_linked and ec.links[0].from_node.type != "TEX_IMAGE"))
        else:
            bridge_needed = True
            base_image = _find_upstream_image(surf_in, max_depth=8)
            if principled is not None:
                bc = principled.inputs.get("Base Color")
                if bc is not None:
                    base_rgba = [float(bc.default_value[0]), float(bc.default_value[1]),
                                 float(bc.default_value[2]), float(bc.default_value[3])]
                    explicit_base_color = base_image is None
            else:
                explicit_base_color = base_image is None

    res = dict(DEFAULT_MTOON)
    res.update({
        "enabled": bool(export_mtoon),
        "unlit": is_unlit,
        "baseColorFactor": base_rgba,
        "shadeColorFactor": shade_rgb if shade_rgb is not None else default_shade_linear(base_rgba[:3]),
        "shadeUsesBaseTexture": True,
        "parametricRimColorFactor": rim_rgb,
        "emissiveFactor": emissive_rgb,
        "emissiveStrength": emissive_strength,
        "doubleSided": not getattr(mat, "use_backface_culling", False),
        "alphaMode": alpha_mode,
        "alphaCutoff": alpha_cutoff,
        "_explicit_base_color": explicit_base_color,
        "_explicit_alpha": alpha_mode is not None,
        "_has_alpha_link": has_alpha_link,
        "_bridge_needed": bridge_needed,
        "_base_image": base_image,
        "_normal_image": normal_image,
        "_emissive_image": emissive_image,
    })
    if has_toon:
        res["shadingToonyFactor"], res["shadingShiftFactor"] = 0.9, -0.08

    if cfg is not None and cfg.use_custom:
        bcf = [float(c) for c in getattr(cfg, "base_color_factor", (1.0, 1.0, 1.0, 1.0))[:4]]
        # Authoritative custom baseColorFactor whenever non-default or no base image.
        has_custom_tint = any(abs(bcf[i] - 1.0) > 1e-5 for i in range(4))
        if has_custom_tint or base_image is None:
            res["baseColorFactor"] = bcf
            res["_explicit_base_color"] = True
        cfg_am = str(getattr(cfg, "alpha_mode", "AUTO") or "AUTO")
        if cfg_am in ("OPAQUE", "MASK", "BLEND"):
            res["alphaMode"] = cfg_am
            res["_explicit_alpha"] = True
            res["alphaCutoff"] = float(getattr(cfg, "alpha_cutoff", 0.5))
            if cfg_am in ("MASK", "BLEND"):
                res["_has_alpha_link"] = True
        cfg_ds = str(getattr(cfg, "double_sided", "AUTO") or "AUTO")
        if cfg_ds == "TRUE":
            res["doubleSided"] = True
        elif cfg_ds == "FALSE":
            res["doubleSided"] = False

        em_c = [float(c) for c in getattr(cfg, "emissive_color", (0.0, 0.0, 0.0))[:3]]
        em_s = float(getattr(cfg, "emissive_strength", 1.0))
        em_img = getattr(cfg, "emissive_texture", None) or emissive_image
        if any(c > 1e-5 for c in em_c) or em_img is not None:
            res["emissiveFactor"] = em_c if any(c > 1e-5 for c in em_c) else ([1.0, 1.0, 1.0] if em_img else [0.0, 0.0, 0.0])
            res["emissiveStrength"] = em_s
            res["_emissive_image"] = em_img

        # Global export_mtoon=False is authoritative over per-material cfg.enabled.
        res.update({
            "enabled": bool(export_mtoon) and bool(cfg.enabled),
            "unlit": bool(cfg.unlit),
            "shadeColorFactor": [float(c) for c in cfg.shade_color[:3]],
            "shadeUsesBaseTexture": bool(getattr(cfg, "shade_uses_base_tex", True)),
            "shadingShiftFactor": float(cfg.shading_shift),
            "shadingShiftTextureScale": float(getattr(cfg, "shading_shift_texture_scale", 1.0)),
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
            "uvAnimationScrollXSpeedFactor": float(getattr(cfg, "uv_anim_scroll_x", 0.0)),
            "uvAnimationScrollYSpeedFactor": float(getattr(cfg, "uv_anim_scroll_y", 0.0)),
            "uvAnimationRotationSpeedFactor": float(getattr(cfg, "uv_anim_rotation", 0.0)),
        })
        if cfg.transparent_with_z_write:
            res["alphaMode"] = "BLEND"
            res["_explicit_alpha"] = True
            res["_has_alpha_link"] = True

        # Preserve imported sampler metadata & non-invertible VRM 0.x raw parameters if present.
        raw_smp = mat.get("angelo_vrm_tex_samplers")
        if isinstance(raw_smp, str):
            try:
                res["texture_samplers"] = json.loads(raw_smp)
            except Exception:
                pass
        raw_v0 = mat.get("angelo_vrm_vrm0_raw")
        if isinstance(raw_v0, str):
            try:
                res["vrm0_raw"] = json.loads(raw_v0)
            except Exception:
                pass

        for prop_attr, key_field in (
            ("shade_texture", "shadeTextureKey"),
            ("shading_shift_texture", "shadingShiftTextureKey"),
            ("matcap_texture", "matcapTextureKey"),
            ("rim_texture", "rimTextureKey"),
            ("outline_texture", "outlineTextureKey"),
            ("uv_anim_mask_texture", "uvAnimMaskTextureKey"),
            ("emissive_texture", "emissiveTextureKey"),
        ):
            tkey = _dedupe_extra_texture(getattr(cfg, prop_attr, None), extra_textures, f"{mat.name}_{prop_attr}")
            if tkey is not None:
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
    """Transactionally wire temporary Principled BSDF fallbacks on non-PBR toon shaders during glTF export.

    Preserves base texture + baseColorFactor tint, texture alpha link (cutout/blend), normal map, and emission.
    """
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
                    if any(abs(float(bc[i]) - 1.0) > 1e-5 for i in range(3)):
                        mul = tree.nodes.new("ShaderNodeMix")
                        added.append(mul)
                        mul.data_type = "RGBA"
                        mul.blend_type = "MULTIPLY"
                        mul.clamp_factor = True
                        _mix_sock(mul, "Factor_Float").default_value = 1.0
                        tree.links.new(tex.outputs["Color"], _mix_sock(mul, "A_Color"))
                        _mix_sock(mul, "B_Color").default_value = (bc[0], bc[1], bc[2], 1.0)
                        tree.links.new(_mix_sock(mul, "Result_Color", output=True), bsdf.inputs["Base Color"])
                    else:
                        tree.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
                    # Link texture alpha whenever cutout/blend alpha is used so eyelashes/brows/hair tips survive export!
                    want_alpha = bool(cfg.get("_has_alpha_link")) or cfg.get("alphaMode") in ("MASK", "BLEND")
                    if want_alpha and "Alpha" in bsdf.inputs:
                        if len(bc) > 3 and float(bc[3]) < 0.999:
                            amul = tree.nodes.new("ShaderNodeMath")
                            added.append(amul)
                            amul.operation = "MULTIPLY"
                            tree.links.new(tex.outputs["Alpha"], amul.inputs[0])
                            amul.inputs[1].default_value = float(bc[3])
                            tree.links.new(amul.outputs["Value"], bsdf.inputs["Alpha"])
                        else:
                            tree.links.new(tex.outputs["Alpha"], bsdf.inputs["Alpha"])
                if cfg.get("_normal_image") is not None and "Normal" in bsdf.inputs:
                    ntex = tree.nodes.new("ShaderNodeTexImage")
                    added.append(ntex)
                    ntex.image = cfg["_normal_image"]
                    nmap = tree.nodes.new("ShaderNodeNormalMap")
                    added.append(nmap)
                    tree.links.new(ntex.outputs["Color"], nmap.inputs["Color"])
                    tree.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
                em_rgb = cfg.get("emissiveFactor") or [0.0, 0.0, 0.0]
                em_str = float(cfg.get("emissiveStrength", 1.0))
                em_img = cfg.get("_emissive_image")
                if "Emission Color" in bsdf.inputs and "Emission Strength" in bsdf.inputs:
                    if em_img is not None:
                        etex = tree.nodes.new("ShaderNodeTexImage")
                        added.append(etex)
                        etex.image = em_img
                        tree.links.new(etex.outputs["Color"], bsdf.inputs["Emission Color"])
                        bsdf.inputs["Emission Strength"].default_value = em_str
                    elif any(abs(float(c)) > 1e-5 for c in em_rgb):
                        bsdf.inputs["Emission Color"].default_value = (em_rgb[0], em_rgb[1], em_rgb[2], 1.0)
                        bsdf.inputs["Emission Strength"].default_value = em_str

                for idx_s, surf_in in enumerate(surf_ins):
                    old_from = surf_in.links[0].from_socket if surf_in.is_linked else None
                    restores.append((tree, surf_in, old_from, added if idx_s == 0 else []))
                    for lk in list(surf_in.links):
                        tree.links.remove(lk)
                    tree.links.new(bsdf.outputs["BSDF"], surf_in)
        yield
    finally:
        for tree, surf_in, old_from, added in reversed(restores):
            _restore_one_bridge(tree, surf_in, old_from, added)


def _snapshot_material_inputs(mat):
    """Capture existing base image, normal image, emissive image, base RGBA, and alpha mode before building shader."""
    base_rgba = [float(c) for c in getattr(mat, "diffuse_color", (1.0, 1.0, 1.0, 1.0))[:4]]
    base_image = normal_image = emissive_image = None
    alpha_mode = "OPAQUE"
    alpha_cutoff = float(getattr(mat, "alpha_threshold", 0.5))
    tree = mat.node_tree if getattr(mat, "node_tree", None) is not None else None
    out_node = _active_output_node(tree) if tree is not None else None
    surf_in = out_node.inputs.get("Surface") if out_node is not None else None
    surf_node = surf_in.links[0].from_node if (surf_in is not None and surf_in.is_linked) else None

    if surf_node is not None:
        upstream = _walk_upstream(surf_node)
        normal_image = _find_normal_image(upstream)
        npr = _find_npr_group(upstream)
        principled = next((n for n in upstream if n.type == "BSDF_PRINCIPLED"), None)
        emission = next((n for n in upstream if n.type == "EMISSION"), None)
        if any(n.type == "BSDF_TRANSPARENT" for n in upstream):
            cutout = next((n for n in upstream if n.name == "MToonAlphaCutout" and n.type == "MATH"), None)
            if cutout is not None:
                alpha_mode = "MASK"
                alpha_cutoff = float(cutout.inputs[1].default_value)
            else:
                alpha_mode = "BLEND"
        if npr is not None and "Base Color" in npr.inputs:
            bc = npr.inputs["Base Color"]
            base_image = _find_upstream_image(bc, max_depth=8)
            if base_image is not None:
                tint = _find_base_tint_factor(bc)
                if tint is not None:
                    base_rgba = [tint[0], tint[1], tint[2], base_rgba[3]]
            elif not bc.is_linked:
                base_rgba = [float(c) for c in bc.default_value[:4]]
        elif principled is not None:
            bc = principled.inputs.get("Base Color")
            alp = principled.inputs.get("Alpha")
            em = principled.inputs.get("Emission Color")
            if bc is not None:
                base_image = _find_upstream_image(bc, max_depth=8)
                if base_image is not None:
                    tint = _find_base_tint_factor(bc)
                    if tint is not None:
                        base_rgba = [tint[0], tint[1], tint[2], base_rgba[3]]
                elif not bc.is_linked:
                    base_rgba = [float(c) for c in bc.default_value[:4]]
            if alp is not None:
                if alp.is_linked:
                    alpha_mode = "BLEND"
                elif float(alp.default_value) < 0.999:
                    base_rgba[3] = float(alp.default_value)
                    alpha_mode = "BLEND"
            if em is not None and em.is_linked:
                emissive_image = _find_upstream_image(em, max_depth=4)
        elif emission is not None:
            ec = emission.inputs.get("Color")
            if ec is not None:
                base_image = _find_upstream_image(ec, max_depth=8)
                if not ec.is_linked:
                    base_rgba = [float(c) for c in ec.default_value[:4]]
        else:
            base_image = _find_upstream_image(surf_in, max_depth=8)

    if getattr(mat, "surface_render_method", "DITHERED") == "BLENDED" and alpha_mode == "OPAQUE":
        alpha_mode = "BLEND"
    return base_rgba, base_image, normal_image, emissive_image, alpha_mode, alpha_cutoff


def _wrap_alpha_if_needed(tree, shader_sock, base_tex_node, base_alpha, alpha_mode, alpha_cutoff, *, loc=(460, 0)):
    if alpha_mode == "OPAQUE" and base_alpha >= 0.999:
        return shader_sock
    transp = tree.nodes.new("ShaderNodeBsdfTransparent")
    transp.name = transp.label = "MToonTransparent"
    transp.location = (loc[0] - 240, loc[1] - 140)
    mix = tree.nodes.new("ShaderNodeMixShader")
    mix.name = mix.label = "MToonAlphaMix"
    mix.location = loc
    fac_sock = None
    if base_tex_node is not None:
        fac_sock = base_tex_node.outputs["Alpha"]
        if alpha_mode == "MASK":
            cut = tree.nodes.new("ShaderNodeMath")
            cut.name = cut.label = "MToonAlphaCutout"
            cut.operation = "GREATER_THAN"
            cut.location = (loc[0] - 240, loc[1] + 60)
            tree.links.new(fac_sock, cut.inputs[0])
            cut.inputs[1].default_value = float(alpha_cutoff)
            fac_sock = cut.outputs["Value"]
        tree.links.new(fac_sock, mix.inputs["Fac"])
    else:
        a_val = max(0.0, min(1.0, float(base_alpha)))
        if alpha_mode == "MASK":
            a_val = 1.0 if a_val >= float(alpha_cutoff) else 0.0
        mix.inputs["Fac"].default_value = a_val
    tree.links.new(transp.outputs["BSDF"], mix.inputs[1])
    tree.links.new(shader_sock, mix.inputs[2])
    return mix.outputs["Shader"]


def sync_mtoon_viewport_material(mat):
    """Reactively update live viewport shader sockets when ``mat.angelo_vrm_mtoon`` properties change."""
    if _HYDRATING_MTOON or mat is None or getattr(mat, "library", None) is not None:
        return False
    if not mat.get("angelo_vrm_mtoon_built"):
        return False
    cfg = getattr(mat, "angelo_vrm_mtoon", None)
    tree = getattr(mat, "node_tree", None)
    if cfg is None or tree is None or not cfg.use_custom:
        return False

    nodes = tree.nodes
    has_unlit_node = "MToonUnlit" in nodes
    has_npr_node = _find_npr_group(nodes) is not None
    # Structural topology changes (unlit toggle or adding/removing a texture slot) rebuild cleanly.
    if bool(cfg.unlit) != has_unlit_node or (not cfg.unlit and not has_npr_node):
        build_mtoon_viewport_material(mat)
        return True
    if not cfg.unlit:
        has_shade_tex = "MToonShadeTex" in nodes
        has_rim_tex = "MToonRimTex" in nodes
        has_em_tex = "MToonEmissiveTex" in nodes
        if (bool(cfg.shade_texture) != has_shade_tex or bool(cfg.rim_texture) != has_rim_tex
                or bool(cfg.emissive_texture) != has_em_tex):
            build_mtoon_viewport_material(mat)
            return True

    bcf = tuple(float(c) for c in cfg.base_color_factor[:4])
    shade_rgb = (float(cfg.shade_color[0]), float(cfg.shade_color[1]), float(cfg.shade_color[2]), 1.0)
    npr_p = mtoon_to_npr_params({
        "shadingShiftFactor": cfg.shading_shift,
        "shadingToonyFactor": cfg.shading_toony,
        "giEqualizationFactor": cfg.gi_equalization,
        "parametricRimColorFactor": tuple(cfg.rim_color[:3]),
        "parametricRimFresnelPowerFactor": cfg.rim_fresnel_power,
        "parametricRimLiftFactor": cfg.rim_lift,
        "rimLightingMixFactor": cfg.rim_lighting_mix,
    })

    if has_unlit_node:
        em = nodes.get("MToonUnlit")
        if em is not None and not em.inputs["Color"].is_linked:
            em.inputs["Color"].default_value = bcf
    else:
        tint = nodes.get("MToonBaseTint")
        if tint is not None:
            bc_s = _mix_sock(tint, "B_Color")
            if bc_s is not None:
                bc_s.default_value = (bcf[0], bcf[1], bcf[2], 1.0)
        sh_mul = nodes.get("MToonShadeMultiply")
        if sh_mul is not None:
            sb_s = _mix_sock(sh_mul, "B_Color")
            if sb_s is not None:
                sb_s.default_value = shade_rgb
        if (stex := nodes.get("MToonShadeTex")) is not None and cfg.shade_texture is not None:
            stex.image = cfg.shade_texture
        if (rtex := nodes.get("MToonRimTex")) is not None and cfg.rim_texture is not None:
            rtex.image = cfg.rim_texture
        rmul = nodes.get("MToonRimMultiply")
        if rmul is not None:
            rb_s = _mix_sock(rmul, "B_Color")
            if rb_s is not None:
                rb_s.default_value = npr_p["rim_color"]
        npr_node = _find_npr_group(nodes)
        if npr_node is not None:
            for sname, sval in (
                ("Base Color", bcf),
                ("Shadow Color", shade_rgb),
                ("Shadow Floor", npr_p["shadow_floor"]),
                ("Shadow Threshold", npr_p["shadow_threshold"]),
                ("Shadow Softness", npr_p["shadow_softness"]),
                ("Rim Color", npr_p["rim_color"]),
                ("Rim Strength", npr_p["rim_strength"]),
                ("Rim Threshold", npr_p["rim_threshold"]),
                ("Rim Softness", npr_p["rim_softness"]),
                ("Rim Light Gating", npr_p["rim_light_gating"]),
            ):
                sock = npr_node.inputs.get(sname)
                if sock is not None and not sock.is_linked:
                    sock.default_value = sval
        toon = nodes.get("MToonCyclesBsdf")
        if toon is not None:
            toon.inputs["Size"].default_value = max(0.05, min(1.0, 0.55 + 0.35 * float(cfg.shading_shift)))
            toon.inputs["Smooth"].default_value = max(0.005, min(1.0, (1.0 - float(cfg.shading_toony)) * 0.5))
            if not toon.inputs["Color"].is_linked:
                toon.inputs["Color"].default_value = bcf
        sh_em = nodes.get("MToonCyclesShadow")
        if sh_em is not None:
            sh_em.inputs["Strength"].default_value = max(0.1, min(0.85, npr_p["shadow_floor"] * 0.55))
            if not sh_em.inputs["Color"].is_linked:
                sh_em.inputs["Color"].default_value = shade_rgb
        rim_em = nodes.get("MToonCyclesRim")
        if rim_em is not None and not rim_em.inputs["Color"].is_linked:
            rim_em.inputs["Color"].default_value = npr_p["rim_color"]

    cutout = nodes.get("MToonAlphaCutout")
    if cutout is not None:
        cutout.inputs[1].default_value = float(cfg.alpha_cutoff)
    em_add = nodes.get("MToonEmissive")
    if em_add is not None:
        if not em_add.inputs["Color"].is_linked:
            em_add.inputs["Color"].default_value = (cfg.emissive_color[0], cfg.emissive_color[1], cfg.emissive_color[2], 1.0)
        em_add.inputs["Strength"].default_value = float(cfg.emissive_strength)
    return True


def build_mtoon_viewport_material(mat):
    """Build a live dual EEVEE Next (``AngeloNPRStylized``) + Cycles (Toon BSDF) MToon preview shader.

    Validates editability before touching nodes, preserves base/normal/emissive textures, baseColorFactor
    tinting, and MASK/BLEND alpha, and marks the material reactive so panel sliders update sockets live.
    """
    global _HYDRATING_MTOON
    if mat is None:
        raise ValueError("No material supplied.")
    if getattr(mat, "library", None) is not None:
        raise ValueError(f"Material '{mat.name}' is linked from an external library; make it local first.")

    from . import anime_npr_shader_group as npr_grp

    cfg = mat.angelo_vrm_mtoon
    prev_hyd = _HYDRATING_MTOON
    _HYDRATING_MTOON = True
    try:
        base_rgba, base_image, normal_image, emissive_image, snap_alpha_mode, snap_cutoff = _snapshot_material_inputs(mat)
        if not cfg.use_custom:
            cfg.base_color_factor = tuple(base_rgba[:4])
            if snap_alpha_mode != "OPAQUE":
                cfg.alpha_mode = snap_alpha_mode
                cfg.alpha_cutoff = snap_cutoff
        cfg.use_custom = True
        if not cfg.enabled and not cfg.unlit:
            cfg.enabled = True

        eff_rgba = list(cfg.base_color_factor[:4])
        eff_alpha_mode = cfg.alpha_mode if cfg.alpha_mode != "AUTO" else snap_alpha_mode
        eff_cutoff = float(cfg.alpha_cutoff if cfg.alpha_mode == "MASK" else snap_cutoff)
        eff_em_img = getattr(cfg, "emissive_texture", None) or emissive_image
        eff_em_rgb = tuple(float(c) for c in getattr(cfg, "emissive_color", (0.0, 0.0, 0.0))[:3])
        eff_em_str = float(getattr(cfg, "emissive_strength", 1.0))

        # Validate node_tree exists (Blender 5.3 materials always have node_tree; avoid deprecated no-op).
        if getattr(mat, "node_tree", None) is None:
            mat.use_nodes = True
        tree = mat.node_tree
        if eff_alpha_mode == "BLEND" and hasattr(mat, "surface_render_method"):
            mat.surface_render_method = "BLENDED"
        elif eff_alpha_mode in ("OPAQUE", "MASK") and hasattr(mat, "surface_render_method"):
            mat.surface_render_method = "DITHERED"

        tree.nodes.clear()

        base_tex = None
        base_color_sock = None
        if base_image is not None:
            base_tex = tree.nodes.new("ShaderNodeTexImage")
            base_tex.name = base_tex.label = "MToonBaseTex"
            base_tex.image = base_image
            base_tex.location = (-640, 220)
            tint = tree.nodes.new("ShaderNodeMix")
            tint.data_type = "RGBA"
            tint.blend_type = "MULTIPLY"
            tint.clamp_factor = True
            tint.name = tint.label = "MToonBaseTint"
            tint.location = (-360, 220)
            _mix_sock(tint, "Factor_Float").default_value = 1.0
            tree.links.new(base_tex.outputs["Color"], _mix_sock(tint, "A_Color"))
            _mix_sock(tint, "B_Color").default_value = (eff_rgba[0], eff_rgba[1], eff_rgba[2], 1.0)
            base_color_sock = _mix_sock(tint, "Result_Color", output=True)

        if cfg.unlit:
            em = tree.nodes.new("ShaderNodeEmission")
            em.name = em.label = "MToonUnlit"
            em.location = (120, 140)
            em.inputs["Strength"].default_value = 1.0
            if base_color_sock is not None:
                tree.links.new(base_color_sock, em.inputs["Color"])
            else:
                em.inputs["Color"].default_value = tuple(eff_rgba[:4])
            surf_sock = _wrap_alpha_if_needed(
                tree, em.outputs["Emission"], base_tex, eff_rgba[3], eff_alpha_mode, eff_cutoff, loc=(360, 140),
            )
            out = tree.nodes.new("ShaderNodeOutputMaterial")
            out.name = out.label = "Material Output"
            out.is_active_output = True
            out.location = (600, 140)
            tree.links.new(surf_sock, out.inputs["Surface"])
            mat["angelo_vrm_mtoon_built"] = True
            return mat

        shade_rgb = (float(cfg.shade_color[0]), float(cfg.shade_color[1]), float(cfg.shade_color[2]), 1.0)
        shade_img = getattr(cfg, "shade_texture", None)
        shade_tex = None
        if shade_img is not None:
            shade_tex = tree.nodes.new("ShaderNodeTexImage")
            shade_tex.name = shade_tex.label = "MToonShadeTex"
            shade_tex.image = shade_img
            shade_tex.location = (-640, -60)

        shade_src_tex = shade_tex or (base_tex if getattr(cfg, "shade_uses_base_tex", True) else None)
        shade_sock = None
        if shade_src_tex is not None:
            sh_mul = tree.nodes.new("ShaderNodeMix")
            sh_mul.data_type = "RGBA"
            sh_mul.blend_type = "MULTIPLY"
            sh_mul.clamp_factor = True
            sh_mul.name = sh_mul.label = "MToonShadeMultiply"
            sh_mul.location = (-260, -20)
            _mix_sock(sh_mul, "Factor_Float").default_value = 1.0
            tree.links.new(shade_src_tex.outputs["Color"], _mix_sock(sh_mul, "A_Color"))
            _mix_sock(sh_mul, "B_Color").default_value = shade_rgb
            shade_sock = _mix_sock(sh_mul, "Result_Color", output=True)

        norm_sock = None
        if normal_image is not None:
            ntex = tree.nodes.new("ShaderNodeTexImage")
            ntex.name = ntex.label = "MToonNormalTex"
            ntex.image = normal_image
            ntex.location = (-640, -340)
            nmap = tree.nodes.new("ShaderNodeNormalMap")
            nmap.name = nmap.label = "MToonNormalMap"
            nmap.location = (-260, -340)
            tree.links.new(ntex.outputs["Color"], nmap.inputs["Color"])
            norm_sock = nmap.outputs["Normal"]

        npr_p = mtoon_to_npr_params({
            "shadingShiftFactor": cfg.shading_shift,
            "shadingToonyFactor": cfg.shading_toony,
            "giEqualizationFactor": cfg.gi_equalization,
            "parametricRimColorFactor": tuple(cfg.rim_color[:3]),
            "parametricRimFresnelPowerFactor": cfg.rim_fresnel_power,
            "parametricRimLiftFactor": cfg.rim_lift,
            "rimLightingMixFactor": cfg.rim_lighting_mix,
        })

        rim_img = getattr(cfg, "rim_texture", None)
        rim_sock = None
        if rim_img is not None:
            rtex = tree.nodes.new("ShaderNodeTexImage")
            rtex.name = rtex.label = "MToonRimTex"
            rtex.image = rim_img
            rtex.location = (-640, -600)
            rmul = tree.nodes.new("ShaderNodeMix")
            rmul.data_type = "RGBA"
            rmul.blend_type = "MULTIPLY"
            rmul.clamp_factor = True
            rmul.name = rmul.label = "MToonRimMultiply"
            rmul.location = (-260, -600)
            _mix_sock(rmul, "Factor_Float").default_value = 1.0
            tree.links.new(rtex.outputs["Color"], _mix_sock(rmul, "A_Color"))
            _mix_sock(rmul, "B_Color").default_value = npr_p["rim_color"]
            rim_sock = _mix_sock(rmul, "Result_Color", output=True)

        npr_values = {
            "Base Color": tuple(eff_rgba[:4]),
            "Shadow Color": shade_rgb,
            "Shadow Floor": npr_p["shadow_floor"],
            "Shadow Threshold": npr_p["shadow_threshold"],
            "Shadow Softness": npr_p["shadow_softness"],
            "Midtone Strength": 0.0,
            "Terminator Strength": 0.0,
            "Specular Strength": 0.0,
            "Rim Color": npr_p["rim_color"],
            "Rim Strength": npr_p["rim_strength"],
            "Rim Threshold": npr_p["rim_threshold"],
            "Rim Softness": npr_p["rim_softness"],
            "Rim Light Gating": npr_p["rim_light_gating"],
            "Backlit Strength": 0.0,
        }
        npr_links = {}
        if base_color_sock is not None:
            npr_links["Base Color"] = base_color_sock
        if shade_sock is not None:
            npr_links["Shadow Color"] = shade_sock
        if rim_sock is not None:
            npr_links["Rim Color"] = rim_sock
        if norm_sock is not None:
            npr_links["Normal"] = norm_sock

        npr_node = npr_grp.instantiate_npr_group(
            tree, values=npr_values, links=npr_links, location=(100, 160), name="AngeloVRM_MToon",
        )
        eevee_sock = npr_node.outputs["Shader"]

        # Optional Emissive additive term (shared by EEVEE + Cycles).
        em_sock = None
        if eff_em_img is not None or any(c > 1e-5 for c in eff_em_rgb):
            em_nd = tree.nodes.new("ShaderNodeEmission")
            em_nd.name = em_nd.label = "MToonEmissive"
            em_nd.location = (100, 380)
            em_nd.inputs["Strength"].default_value = eff_em_str
            if eff_em_img is not None:
                etex = tree.nodes.new("ShaderNodeTexImage")
                etex.name = etex.label = "MToonEmissiveTex"
                etex.image = eff_em_img
                etex.location = (-360, 420)
                tree.links.new(etex.outputs["Color"], em_nd.inputs["Color"])
            else:
                em_nd.inputs["Color"].default_value = (eff_em_rgb[0], eff_em_rgb[1], eff_em_rgb[2], 1.0)
            em_sock = em_nd.outputs["Emission"]
            e_add = tree.nodes.new("ShaderNodeAddShader")
            e_add.name = e_add.label = "MToonEeveeEmissiveAdd"
            e_add.location = (320, 220)
            tree.links.new(eevee_sock, e_add.inputs[0])
            tree.links.new(em_sock, e_add.inputs[1])
            eevee_sock = e_add.outputs["Shader"]

        eevee_sock = _wrap_alpha_if_needed(
            tree, eevee_sock, base_tex, eff_rgba[3], eff_alpha_mode, eff_cutoff, loc=(520, 160),
        )

        # Cycles parity fallback: Toon BSDF + calibrated Shadow Fill Emission (+ optional Fresnel rim & emission).
        toon = tree.nodes.new("ShaderNodeBsdfToon")
        toon.name = toon.label = "MToonCyclesBsdf"
        toon.component = "DIFFUSE"
        toon.location = (40, -200)
        toon.inputs["Size"].default_value = max(0.05, min(1.0, 0.55 + 0.35 * float(cfg.shading_shift)))
        toon.inputs["Smooth"].default_value = max(0.005, min(1.0, (1.0 - float(cfg.shading_toony)) * 0.5))
        if base_color_sock is not None:
            tree.links.new(base_color_sock, toon.inputs["Color"])
        else:
            toon.inputs["Color"].default_value = tuple(eff_rgba[:4])
        if norm_sock is not None:
            tree.links.new(norm_sock, toon.inputs["Normal"])

        sh_em = tree.nodes.new("ShaderNodeEmission")
        sh_em.name = sh_em.label = "MToonCyclesShadow"
        sh_em.location = (40, -400)
        sh_em.inputs["Strength"].default_value = max(0.1, min(0.85, npr_p["shadow_floor"] * 0.55))
        if shade_sock is not None:
            tree.links.new(shade_sock, sh_em.inputs["Color"])
        else:
            sh_em.inputs["Color"].default_value = shade_rgb

        cyc_add = tree.nodes.new("ShaderNodeAddShader")
        cyc_add.name = cyc_add.label = "MToonCyclesCombine"
        cyc_add.location = (260, -260)
        tree.links.new(toon.outputs["BSDF"], cyc_add.inputs[0])
        tree.links.new(sh_em.outputs["Emission"], cyc_add.inputs[1])
        cyc_sock = cyc_add.outputs["Shader"]

        if npr_p["rim_strength"] > 0.0:
            lw = tree.nodes.new("ShaderNodeLayerWeight")
            lw.name = lw.label = "MToonCyclesRimWeight"
            lw.inputs["Blend"].default_value = max(0.05, min(0.95, 1.0 - npr_p["rim_threshold"]))
            lw.location = (40, -580)
            if norm_sock is not None:
                tree.links.new(norm_sock, lw.inputs["Normal"])
            rim_em = tree.nodes.new("ShaderNodeEmission")
            rim_em.name = rim_em.label = "MToonCyclesRim"
            rim_em.location = (240, -540)
            if rim_sock is not None:
                tree.links.new(rim_sock, rim_em.inputs["Color"])
            else:
                rim_em.inputs["Color"].default_value = npr_p["rim_color"]
            tree.links.new(lw.outputs["Facing"], rim_em.inputs["Strength"])
            rim_add = tree.nodes.new("ShaderNodeAddShader")
            rim_add.name = rim_add.label = "MToonCyclesRimAdd"
            rim_add.location = (380, -340)
            tree.links.new(cyc_sock, rim_add.inputs[0])
            tree.links.new(rim_em.outputs["Emission"], rim_add.inputs[1])
            cyc_sock = rim_add.outputs["Shader"]

        if em_sock is not None:
            c_em_add = tree.nodes.new("ShaderNodeAddShader")
            c_em_add.name = c_em_add.label = "MToonCyclesEmissiveAdd"
            c_em_add.location = (420, -220)
            tree.links.new(cyc_sock, c_em_add.inputs[0])
            tree.links.new(em_sock, c_em_add.inputs[1])
            cyc_sock = c_em_add.outputs["Shader"]

        cyc_sock = _wrap_alpha_if_needed(
            tree, cyc_sock, base_tex, eff_rgba[3], eff_alpha_mode, eff_cutoff, loc=(520, -260),
        )
        npr_grp.wire_dual_outputs(tree, eevee_sock, cyc_sock, x=740, y=0)
        mat["angelo_vrm_mtoon_built"] = True
        return mat
    finally:
        _HYDRATING_MTOON = prev_hyd


_NON_COLOR_SLOTS = frozenset({"outline_texture", "shading_shift_texture", "uv_anim_mask_texture"})


def hydrate_material_mtoon(mat, mtoon_dict, *, image_resolver=None, build_viewport_shader=True):
    """Hydrate ``mat.angelo_vrm_mtoon`` from a parsed VRM 1.0 / 0.x MToon dict and optionally build viewport shader."""
    global _HYDRATING_MTOON
    if mat is None or not isinstance(mtoon_dict, dict) or not hasattr(mat, "angelo_vrm_mtoon"):
        return False
    cfg = mat.angelo_vrm_mtoon
    prev_hyd = _HYDRATING_MTOON
    _HYDRATING_MTOON = True
    try:
        m = {**MTOON1_SPEC_DEFAULTS, **mtoon_dict}
        cfg.use_custom = True
        cfg.enabled = bool(mtoon_dict.get("enabled", True))
        cfg.unlit = bool(mtoon_dict.get("unlit", False))
        cfg.base_color_factor = tuple(float(c) for c in (m["baseColorFactor"][:4]))
        if m.get("alphaMode") in ("OPAQUE", "MASK", "BLEND"):
            cfg.alpha_mode = m["alphaMode"]
        cfg.alpha_cutoff = float(m["alphaCutoff"])
        if "doubleSided" in mtoon_dict:
            cfg.double_sided = "TRUE" if bool(mtoon_dict["doubleSided"]) else "FALSE"
            if hasattr(mat, "use_backface_culling"):
                mat.use_backface_culling = not bool(mtoon_dict["doubleSided"])
        cfg.emissive_color = tuple(float(c) for c in m["emissiveFactor"][:3])
        cfg.emissive_strength = float(m.get("emissiveStrength", 1.0))

        if cfg.enabled and not cfg.unlit:
            cfg.shade_color = tuple(float(c) for c in m["shadeColorFactor"][:3])
            cfg.shade_uses_base_tex = bool(mtoon_dict.get("shadeUsesBaseTexture", True))
            cfg.shading_shift = float(m["shadingShiftFactor"])
            cfg.shading_shift_texture_scale = float(m.get("shadingShiftTextureScale", 1.0))
            cfg.shading_toony = float(m["shadingToonyFactor"])
            cfg.gi_equalization = float(m["giEqualizationFactor"])
            cfg.rim_color = tuple(float(c) for c in m["parametricRimColorFactor"][:3])
            cfg.rim_fresnel_power = float(m["parametricRimFresnelPowerFactor"])
            cfg.rim_lift = float(m["parametricRimLiftFactor"])
            cfg.rim_lighting_mix = float(m["rimLightingMixFactor"])
            cfg.matcap_color = tuple(float(c) for c in m["matcapFactor"][:3])
            cfg.outline_mode = str(m["outlineWidthMode"])
            cfg.outline_width = float(m["outlineWidthFactor"])
            cfg.outline_color = tuple(float(c) for c in m["outlineColorFactor"][:3])
            cfg.outline_lighting_mix = float(m["outlineLightingMixFactor"])
            cfg.transparent_with_z_write = bool(m["transparentWithZWrite"])
            cfg.render_queue_offset = int(m["renderQueueOffsetNumber"])
            cfg.uv_anim_scroll_x = float(m.get("uvAnimationScrollXSpeedFactor", 0.0))
            cfg.uv_anim_scroll_y = float(m.get("uvAnimationScrollYSpeedFactor", 0.0))
            cfg.uv_anim_rotation = float(m.get("uvAnimationRotationSpeedFactor", 0.0))

        if mtoon_dict.get("texture_samplers"):
            mat["angelo_vrm_tex_samplers"] = json.dumps(mtoon_dict["texture_samplers"], ensure_ascii=False)
        if mtoon_dict.get("vrm0_raw"):
            mat["angelo_vrm_vrm0_raw"] = json.dumps(mtoon_dict["vrm0_raw"], ensure_ascii=False)

        tex_map = mtoon_dict.get("textures") or {}
        if callable(image_resolver):
            for attr in (
                "shade_texture", "shading_shift_texture", "matcap_texture", "rim_texture",
                "outline_texture", "uv_anim_mask_texture", "emissive_texture",
            ):
                ti = tex_map.get(attr)
                if ti is not None and hasattr(cfg, attr):
                    img = image_resolver(ti)
                    if img is not None:
                        if attr in _NON_COLOR_SLOTS and hasattr(img, "colorspace_settings"):
                            try:
                                img.colorspace_settings.name = "Non-Color"
                            except Exception:
                                pass
                        setattr(cfg, attr, img)
    finally:
        _HYDRATING_MTOON = prev_hyd

    if build_viewport_shader and (cfg.enabled or cfg.unlit):
        build_mtoon_viewport_material(mat)
    return True
