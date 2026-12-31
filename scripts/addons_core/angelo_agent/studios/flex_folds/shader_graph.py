# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Non-destructive EEVEE Next = Cycles shader splice for Dynamic Flex Folds & Stretch Shading.

Addresses every Neon XHigh & Opus 5.6 XHigh shader finding:
- Unlinked ``Base Normal`` guarded via ``dot(N, N) > 1e-4`` fallback to ``Geometry.Normal`` (zero EEVEE NaN).
- Recessed crease bump relief (``height = 1.0 - crease_depth``) with linear millimetre ``Distance`` (``Strength=1``).
- Rest-space bone-aligned metric ``angelo_ff_coord`` (zero crease swimming, zero Z-axis singularity).
- Exact ``socket.identifier`` link backup/restore captured BEFORE mutating any node (100% ``ShaderNodeMix`` safe).
- Upstream graph walking from active ``OUTPUT_MATERIAL`` supporting Principled BSDF, Matsynth Cloth,
  ``AngeloNPRStylized`` (with Transparent BSDF sheer wrap), and ``EEVEE_CEL`` / ``CYCLES_TOON``; refuses
  unknown custom graphs cleanly without overwriting.
- UUID-scoped node group names (zero 24-char collision) & owner-ref-counted shared material safety.
- Per-material Albedo image tracing for Resting Wrinkles with feathered Alpha patch mask, raw non-culled gate,
  and full ``hide_when_straight`` + ``show_when_bent`` support.
"""

from __future__ import annotations

import json
import math
import uuid

import bpy

from ... import material_display_sync
from .spec import (
    ATTR_COMPRESS,
    ATTR_FOLD_COORD,
    ATTR_STRETCH,
    ATTR_STRETCH_ZONE,
    ATTR_ZONE_MASK,
    DEFAULT_REPLACE_COLOR,
    FLEX_MAT_OWNERS_PROP,
    FLEX_MAT_UUID_PROP,
    FLEX_ORIG_LINKS_PROP,
    FLEX_SHADER_GROUP_PREFIX,
    blender_wave_scale_for_wavelength,
    fold_wavelength_mm,
)

SPLICE_NODE_NAME = "Angelo_FlexFolds_Eval"
SPLICE_MASK_TEX_NAME = "Angelo_FlexFolds_MaskTex"
SPLICE_DRAWN_TEX_NAME = "Angelo_FlexFolds_DrawnTex"
SPLICE_RESTING_TEX_NAME = "Angelo_FlexFolds_RestingTex"
SPLICE_DEBUG_EMIT_NAME = "Angelo_FlexFolds_DebugEmit"
SPLICE_SHEER_MIX_NAME = "Angelo_FlexFolds_SheerMix"
SPLICE_SHEER_TRANS_NAME = "Angelo_FlexFolds_SheerTrans"

_HELPER_NAMES = (
    SPLICE_NODE_NAME,
    SPLICE_MASK_TEX_NAME,
    SPLICE_DRAWN_TEX_NAME,
    SPLICE_RESTING_TEX_NAME,
    SPLICE_DEBUG_EMIT_NAME,
    SPLICE_SHEER_MIX_NAME,
    SPLICE_SHEER_TRANS_NAME,
)


def _socket_by_id(sockets, identifier, fallback_name=None):
    for s in sockets:
        if s.identifier == identifier:
            return s
    if fallback_name:
        s = sockets.get(fallback_name)
        if s is not None:
            return s
    return None


def _mix_sockets(mix_node, dtype="RGBA"):
    ins = [s for s in mix_node.inputs if s.type == dtype]
    outs = [s for s in mix_node.outputs if s.type == dtype]
    return mix_node.inputs[0], ins[0], ins[1], outs[0]


def _walk_upstream_surface_node(out_node):
    """Walk upstream from ``out_node.inputs['Surface']`` to find the live Principled, NPR Group, Toon, or Emission shader."""
    surf = out_node.inputs.get("Surface")
    if surf is None or not surf.is_linked:
        return None, None
    visited = set()
    queue = [surf.links[0].from_node]
    while queue:
        nd = queue.pop(0)
        if nd is None or nd.name in visited:
            continue
        visited.add(nd.name)
        if nd.name in _HELPER_NAMES:
            for inp in nd.inputs:
                if inp.is_linked:
                    queue.append(inp.links[0].from_node)
            continue
        if nd.type == "BSDF_PRINCIPLED":
            return nd, "PRINCIPLED"
        if nd.type == "GROUP" and nd.node_tree is not None and "Base Color" in nd.inputs:
            return nd, "NPR_GROUP"
        if nd.type in ("BSDF_TOON", "BSDF_DIFFUSE"):
            return nd, "TOON_OR_DIFFUSE"
        if nd.type == "EMISSION":
            return nd, "EMISSION"
        if nd.type in ("MIX_SHADER", "ADD_SHADER"):
            for inp in nd.inputs:
                if inp.type == "SHADER" and inp.is_linked:
                    queue.append(inp.links[0].from_node)
    return None, None


def _find_target_shader_node(nt):
    """Locate active Material Output and its live upstream shader node (NEVER clobbering custom graphs)."""
    out = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None)
    if out is None:
        out = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None)
    if out is None:
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
        return bsdf, out, "PRINCIPLED"

    surf = out.inputs.get("Surface")
    if surf is None or not surf.is_linked:
        bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is None:
            bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
        return bsdf, out, "PRINCIPLED"

    target, kind = _walk_upstream_surface_node(out)
    if target is None:
        raise ValueError(
            f"Unsupported custom shader graph upstream of {out.name!r}; Flex Folds supports Principled BSDF, "
            "Matsynth Cloth, Anime NPR, Toon, and Cel/Emission materials without overwriting unknown shaders."
        )
    return target, out, kind


def _color_socket_name(shader_node, kind):
    if "Base Color" in shader_node.inputs:
        return "Base Color"
    if "Color" in shader_node.inputs:
        return "Color"
    return None


def _capture_original_links(mat, nt, target, out, kind):
    """Snapshot original incoming links by ``socket.identifier`` BEFORE any Flex Folds node is added."""
    if FLEX_ORIG_LINKS_PROP in mat:
        return
    c_name = _color_socket_name(target, kind)
    watched = tuple(s for s in (c_name, "Normal", "Alpha") if s and s in target.inputs)
    snap = {
        "target_name": target.name,
        "shader_kind": kind,
        "color_socket": c_name,
        "output_name": out.name,
        "surface_render_method": getattr(mat, "surface_render_method", "DITHERED"),
        "inputs": {},
        "output_surface": None,
    }
    for sname in watched:
        sock = target.inputs.get(sname)
        if sock is None:
            continue
        if sock.is_linked:
            lk = sock.links[0]
            snap["inputs"][sname] = {
                "node": lk.from_node.name,
                "socket": lk.from_socket.name,
                "identifier": lk.from_socket.identifier,
            }
        else:
            dv = getattr(sock, "default_value", None)
            if dv is not None:
                snap["inputs"][sname] = {"default": list(dv) if hasattr(dv, "__len__") else float(dv)}
    surf = out.inputs.get("Surface")
    if surf is not None and surf.is_linked:
        lk = surf.links[0]
        snap["output_surface"] = {
            "node": lk.from_node.name,
            "socket": lk.from_socket.name,
            "identifier": lk.from_socket.identifier,
        }
    mat[FLEX_ORIG_LINKS_PROP] = json.dumps(snap, sort_keys=True)


def trace_albedo_image_node(mat):
    """Walk upstream specifically from the material's Base Color / Color input to find its Albedo TEX_IMAGE."""
    if mat is None or mat.node_tree is None:
        return None
    nt = mat.node_tree
    start_nodes = []
    raw = mat.get(FLEX_ORIG_LINKS_PROP)
    if raw:
        try:
            snap = json.loads(str(raw))
            c_key = snap.get("color_socket") or "Base Color"
            entry = (snap.get("inputs") or {}).get(c_key)
            if isinstance(entry, dict) and entry.get("node"):
                nd = nt.nodes.get(entry["node"])
                if nd is not None:
                    start_nodes.append(nd)
        except (ValueError, TypeError):
            pass
    if not start_nodes:
        try:
            tgt, _out, kind = _find_target_shader_node(nt)
            ck = _color_socket_name(tgt, kind)
            if ck and tgt.inputs[ck].is_linked:
                start_nodes.append(tgt.inputs[ck].links[0].from_node)
        except ValueError:
            return None

    visited = set()
    queue = list(start_nodes)
    while queue:
        nd = queue.pop(0)
        if nd is None or nd.name in visited:
            continue
        visited.add(nd.name)
        if nd.name in _HELPER_NAMES:
            continue
        if nd.type == "TEX_IMAGE" and nd.image is not None:
            return nd
        for inp in nd.inputs:
            if inp.is_linked and inp.type in ("RGBA", "VALUE"):
                queue.append(inp.links[0].from_node)
    return None


def _relink_or_set_input(nt, src_entry, dst_socket):
    if src_entry is None or dst_socket is None:
        return False
    if "node" in src_entry:
        fn = nt.nodes.get(src_entry["node"])
        if fn is not None:
            sock = _socket_by_id(fn.outputs, src_entry.get("identifier", ""), src_entry.get("socket"))
            if sock is not None:
                nt.links.new(sock, dst_socket)
                return True
    if "default" in src_entry:
        dv = src_entry["default"]
        if isinstance(dv, list) and hasattr(dst_socket, "default_value"):
            dst_socket.default_value = tuple(dv[: len(dst_socket.default_value)])
            return True
        if hasattr(dst_socket, "default_value"):
            dst_socket.default_value = float(dv)
            return True
    return False


def _ensure_mat_uid(mat):
    uid = str(mat.get(FLEX_MAT_UUID_PROP) or "").strip()
    if not uid:
        uid = uuid.uuid4().hex[:8]
        mat[FLEX_MAT_UUID_PROP] = uid
    return uid


def _register_mat_owner(mat, owner_name):
    owners = []
    raw = mat.get(FLEX_MAT_OWNERS_PROP)
    if raw:
        try:
            owners = list(json.loads(str(raw)))
        except (ValueError, TypeError):
            owners = []
    if owner_name and owner_name not in owners:
        owners.append(owner_name)
    mat[FLEX_MAT_OWNERS_PROP] = json.dumps(owners)
    return owners


def _unregister_mat_owner(mat, owner_name):
    owners = []
    raw = mat.get(FLEX_MAT_OWNERS_PROP)
    if raw:
        try:
            owners = list(json.loads(str(raw)))
        except (ValueError, TypeError):
            owners = []
    owners = [o for o in owners if o != owner_name and bpy.data.objects.get(o) is not None]
    if owners:
        mat[FLEX_MAT_OWNERS_PROP] = json.dumps(owners)
    elif FLEX_MAT_OWNERS_PROP in mat:
        del mat[FLEX_MAT_OWNERS_PROP]
    return owners


def _build_flex_folds_node_group(group_name, cfg, *, hide_when_straight=1.0, show_when_bent=0.65):
    """Build or rebuild ``Angelo_FlexFolds_Shd_*`` pure-native EEVEE=Cycles shader node group."""
    old = bpy.data.node_groups.get(group_name)
    if old is not None:
        ng = old
        ng.nodes.clear()
        ng.links.clear()
        ng.interface.clear()
    else:
        ng = bpy.data.node_groups.new(group_name, "ShaderNodeTree")

    ng.interface.new_socket("Base Color", in_out="INPUT", socket_type="NodeSocketColor")
    s_nrm = ng.interface.new_socket("Base Normal", in_out="INPUT", socket_type="NodeSocketVector")
    s_nrm.default_value = (0.0, 0.0, 0.0)
    s_alpha = ng.interface.new_socket("Base Alpha", in_out="INPUT", socket_type="NodeSocketFloat")
    s_alpha.default_value = 1.0
    s_mask = ng.interface.new_socket("Mask", in_out="INPUT", socket_type="NodeSocketFloat")
    s_mask.default_value = 1.0
    s_drawn = ng.interface.new_socket("Drawn Crease", in_out="INPUT", socket_type="NodeSocketFloat")
    s_drawn.default_value = 0.0
    s_rest_col = ng.interface.new_socket("Resting Color", in_out="INPUT", socket_type="NodeSocketColor")
    s_rest_col.default_value = (0.5, 0.5, 0.5, 1.0)
    s_rest_mask = ng.interface.new_socket("Resting Mask", in_out="INPUT", socket_type="NodeSocketFloat")
    s_rest_mask.default_value = 0.0

    ng.interface.new_socket("Color", in_out="OUTPUT", socket_type="NodeSocketColor")
    ng.interface.new_socket("Normal", in_out="OUTPUT", socket_type="NodeSocketVector")
    ng.interface.new_socket("Alpha", in_out="OUTPUT", socket_type="NodeSocketFloat")
    ng.interface.new_socket("Crease Depth", in_out="OUTPUT", socket_type="NodeSocketFloat")
    ng.interface.new_socket("Debug Color", in_out="OUTPUT", socket_type="NodeSocketColor")

    nodes, links = ng.nodes, ng.links
    gin = nodes.new("NodeGroupInput")
    gout = nodes.new("NodeGroupOutput")

    # 1. Guarded Effective Normal (prevents (0,0,0) NaN in EEVEE Next when Base Normal is unlinked!).
    geom = nodes.new("ShaderNodeNewGeometry")
    n_len2 = nodes.new("ShaderNodeVectorMath")
    n_len2.operation = "DOT_PRODUCT"
    links.new(gin.outputs["Base Normal"], n_len2.inputs[0])
    links.new(gin.outputs["Base Normal"], n_len2.inputs[1])

    has_n = nodes.new("ShaderNodeMath")
    has_n.operation = "GREATER_THAN"
    links.new(n_len2.outputs["Value"], has_n.inputs[0])
    has_n.inputs[1].default_value = 1e-4

    n_mix = nodes.new("ShaderNodeMix")
    n_mix.data_type = "VECTOR"
    n_mix.clamp_factor = True
    nf, na, nb, no = _mix_sockets(n_mix, "VECTOR")
    links.new(has_n.outputs[0], nf)
    links.new(geom.outputs["Normal"], na)
    links.new(gin.outputs["Base Normal"], nb)

    eff_n = nodes.new("ShaderNodeVectorMath")
    eff_n.operation = "NORMALIZE"
    links.new(no, eff_n.inputs[0])

    # 2. Read live GN attributes (compression, stretch, zone/stretch masks, metric bone-aligned rest coord).
    a_comp = nodes.new("ShaderNodeAttribute")
    a_comp.attribute_name = ATTR_COMPRESS
    a_str = nodes.new("ShaderNodeAttribute")
    a_str.attribute_name = ATTR_STRETCH
    a_coord = nodes.new("ShaderNodeAttribute")
    a_coord.attribute_name = ATTR_FOLD_COORD
    a_zm = nodes.new("ShaderNodeAttribute")
    a_zm.attribute_name = ATTR_ZONE_MASK
    a_sz = nodes.new("ShaderNodeAttribute")
    a_sz.attribute_name = ATTR_STRETCH_ZONE

    # 3. Raw fold gate (drives Resting Wrinkles without disappearing at distance) & Distance-Culled gate.
    amt = max(0.0, min(1.0, float(cfg.get("amount", 1.0))))
    g1 = nodes.new("ShaderNodeMath")
    g1.operation = "MULTIPLY"
    links.new(a_comp.outputs["Fac"], g1.inputs[0])
    links.new(a_zm.outputs["Fac"], g1.inputs[1])

    g2 = nodes.new("ShaderNodeMath")
    g2.operation = "MULTIPLY"
    links.new(g1.outputs[0], g2.inputs[0])
    links.new(gin.outputs["Mask"], g2.inputs[1])

    raw_gate = nodes.new("ShaderNodeMath")
    raw_gate.operation = "MULTIPLY"
    raw_gate.use_clamp = True
    links.new(g2.outputs[0], raw_gate.inputs[0])
    raw_gate.inputs[1].default_value = amt

    cull_on = bool(cfg.get("distance_cull_enabled", False))
    cull_m = max(1.0, float(cfg.get("distance_cull_m", 8.0)))
    cam_data = nodes.new("ShaderNodeCameraData")
    cull_map = nodes.new("ShaderNodeMapRange")
    cull_map.clamp = True
    cull_map.interpolation_type = "SMOOTHSTEP"
    cull_map.inputs["From Min"].default_value = (2.0 / 3.0) * cull_m
    cull_map.inputs["From Max"].default_value = cull_m
    cull_map.inputs["To Min"].default_value = 1.0
    cull_map.inputs["To Max"].default_value = 0.0 if cull_on else 1.0
    links.new(cam_data.outputs["View Z Depth"], cull_map.inputs["Value"])

    gate_n = nodes.new("ShaderNodeMath")
    gate_n.operation = "MULTIPLY"
    gate_n.use_clamp = True
    links.new(raw_gate.outputs[0], gate_n.inputs[0])
    links.new(cull_map.outputs["Result"], gate_n.inputs[1])

    # Stretch gate respects Mask, Amount, AND Distance Cull!
    sg1 = nodes.new("ShaderNodeMath")
    sg1.operation = "MULTIPLY"
    links.new(a_str.outputs["Fac"], sg1.inputs[0])
    links.new(a_sz.outputs["Fac"], sg1.inputs[1])

    sg2 = nodes.new("ShaderNodeMath")
    sg2.operation = "MULTIPLY"
    links.new(sg1.outputs[0], sg2.inputs[0])
    links.new(gin.outputs["Mask"], sg2.inputs[1])

    sg3 = nodes.new("ShaderNodeMath")
    sg3.operation = "MULTIPLY"
    links.new(sg2.outputs[0], sg3.inputs[0])
    sg3.inputs[1].default_value = amt

    sg_n = nodes.new("ShaderNodeMath")
    sg_n.operation = "MULTIPLY"
    sg_n.use_clamp = True
    links.new(sg3.outputs[0], sg_n.inputs[0])
    links.new(cull_map.outputs["Result"], sg_n.inputs[1])

    # 4. Rest-space metric fold coords rotated in the (X=compression, Y=ridge) fold plane by grain angle.
    grain_rad = math.radians(float(cfg.get("grain_angle_deg", 0.0)) * float(cfg.get("grain_influence", 0.25)))
    vec_rot = nodes.new("ShaderNodeVectorRotate")
    vec_rot.rotation_type = "Z_AXIS"
    vec_rot.inputs["Angle"].default_value = grain_rad
    links.new(a_coord.outputs["Vector"], vec_rot.inputs["Vector"])

    # 5. Wavelength-calibrated Procedural Crease Height (matches math_core.py & emitters.py identically!).
    shape = str(cfg.get("shape", "PINCH_POINTS")).upper()
    wl_mm = fold_wavelength_mm(cfg.get("density", 8.0), cfg.get("min_spacing_mm"), cfg.get("max_spacing_mm"))
    wave_scale = blender_wave_scale_for_wavelength(wl_mm)
    irreg = float(cfg.get("irregularity", 0.50))
    softness = float(cfg.get("softness", 0.50))
    pinch = float(cfg.get("pinch", 0.75))
    thin = float(cfg.get("thin_lines", 0.0))
    branch = float(cfg.get("branching", 0.30))
    uneven = float(cfg.get("uneven_height", 0.65))

    if shape == "DRAWN":
        # Drawn-only mode uses the hand-drawn crease texture directly without overlaying TexWave!
        raw_valley = gin.outputs["Drawn Crease"]
        raw_crest = nodes.new("ShaderNodeMath")
        raw_crest.operation = "SUBTRACT"
        raw_crest.use_clamp = True
        raw_crest.inputs[0].default_value = 1.0
        links.new(gin.outputs["Drawn Crease"], raw_crest.inputs[1])
        crest_out = raw_crest.outputs[0]
    else:
        wave = nodes.new("ShaderNodeTexWave")
        wave.wave_type = "RINGS" if shape == "ARCS" else "BANDS"
        wave.bands_direction = "X"
        if shape == "ARCS":
            wave.rings_direction = "Z"
        wave.wave_profile = "SAW" if shape == "ZIGZAG" else "SIN"
        wave.inputs["Scale"].default_value = wave_scale
        wave.inputs["Distortion"].default_value = (0.8 + 4.0 * irreg + 1.8 * branch) if shape != "STACK" else (0.3 + 1.2 * irreg)
        wave.inputs["Detail"].default_value = 1.2 + 2.2 * branch
        wave.inputs["Detail Roughness"].default_value = 0.35 + 0.40 * irreg
        links.new(vec_rot.outputs["Vector"], wave.inputs["Vector"])

        if shape == "PINCH_POINTS":
            # Normalized blend (0..1, zero flat-clipping!) combining waves & smooth F1 pinch pockets.
            voro = nodes.new("ShaderNodeTexVoronoi")
            voro.feature = "SMOOTH_F1"
            voro.inputs["Scale"].default_value = (1.0 / max(0.004, wl_mm * 0.001)) * 0.9
            voro.inputs["Smoothness"].default_value = max(0.05, softness * 0.65)
            voro.inputs["Randomness"].default_value = 0.45 + 0.45 * irreg
            links.new(vec_rot.outputs["Vector"], voro.inputs["Vector"])

            pmix = nodes.new("ShaderNodeMix")
            pmix.data_type = "FLOAT"
            pmix.clamp_result = True
            pmix.inputs[0].default_value = 0.55 * pinch
            links.new(wave.outputs["Fac"], pmix.inputs[2])
            links.new(voro.outputs["Distance"], pmix.inputs[3])
            pat_out = pmix.outputs[0]
        else:
            pat_out = wave.outputs["Fac"]

        # Valley depth = (1 - pat)^sharpness, normalized in [0..1].
        inv_pat = nodes.new("ShaderNodeMath")
        inv_pat.operation = "SUBTRACT"
        inv_pat.use_clamp = True
        inv_pat.inputs[0].default_value = 1.0
        links.new(pat_out, inv_pat.inputs[1])

        v_pow = nodes.new("ShaderNodeMath")
        v_pow.operation = "POWER"
        links.new(inv_pat.outputs[0], v_pow.inputs[0])
        v_pow.inputs[1].default_value = 1.0 + 1.6 * thin + 0.65 * pinch * (1.0 - 0.5 * softness)

        comb_v = nodes.new("ShaderNodeMath")
        comb_v.operation = "MAXIMUM"
        links.new(v_pow.outputs[0], comb_v.inputs[0])
        links.new(gin.outputs["Drawn Crease"], comb_v.inputs[1])
        raw_valley = comb_v.outputs[0]
        crest_out = pat_out

    # Low-frequency uneven ridge amplitude modulation (wires ``uneven_height`` cleanly into shader!).
    uneven_n = nodes.new("ShaderNodeTexNoise")
    uneven_n.inputs["Scale"].default_value = max(2.0, (1.0 / max(0.01, wl_mm * 0.001)) * 0.22)
    uneven_n.inputs["Detail"].default_value = 1.5
    links.new(vec_rot.outputs["Vector"], uneven_n.inputs["Vector"])

    uneven_map = nodes.new("ShaderNodeMapRange")
    uneven_map.clamp = True
    uneven_map.inputs["From Min"].default_value = 0.2
    uneven_map.inputs["From Max"].default_value = 0.8
    uneven_map.inputs["To Min"].default_value = max(0.35, 1.0 - 0.55 * uneven)
    uneven_map.inputs["To Max"].default_value = 1.0
    links.new(uneven_n.outputs["Fac"], uneven_map.inputs["Value"])

    # Final crease_depth = raw_valley * uneven_mod * gate * depth_mult in [0..1].
    depth_mult = max(0.0, min(3.0, float(cfg.get("depth", 1.0))))
    cd1 = nodes.new("ShaderNodeMath")
    cd1.operation = "MULTIPLY"
    links.new(raw_valley, cd1.inputs[0])
    links.new(uneven_map.outputs["Result"], cd1.inputs[1])

    cd2 = nodes.new("ShaderNodeMath")
    cd2.operation = "MULTIPLY"
    links.new(cd1.outputs[0], cd2.inputs[0])
    links.new(gate_n.outputs[0], cd2.inputs[1])

    crease_depth = nodes.new("ShaderNodeMath")
    crease_depth.operation = "MULTIPLY"
    crease_depth.use_clamp = True
    links.new(cd2.outputs[0], crease_depth.inputs[0])
    crease_depth.inputs[1].default_value = depth_mult

    # 6. Resting-Wrinkle Suppression (raw non-culled gate + feathered patch mask + hide_when_straight + show_when_bent!).
    h_str = max(0.0, min(1.0, float(hide_when_straight)))
    s_bent = max(0.0, min(1.0, float(show_when_bent)))
    rest_curve = nodes.new("ShaderNodeMapRange")
    rest_curve.clamp = True
    rest_curve.inputs["From Min"].default_value = 0.0
    rest_curve.inputs["From Max"].default_value = 1.0
    rest_curve.inputs["To Min"].default_value = h_str
    rest_curve.inputs["To Max"].default_value = max(0.0, 1.0 - s_bent)
    links.new(raw_gate.outputs[0], rest_curve.inputs["Value"])

    rest_fac = nodes.new("ShaderNodeMath")
    rest_fac.operation = "MULTIPLY"
    rest_fac.use_clamp = True
    links.new(rest_curve.outputs["Result"], rest_fac.inputs[0])
    links.new(gin.outputs["Resting Mask"], rest_fac.inputs[1])

    rest_mix = nodes.new("ShaderNodeMix")
    rest_mix.data_type = "RGBA"
    rest_mix.blend_type = "MIX"
    rm_f, rm_a, rm_b, rm_o = _mix_sockets(rest_mix)
    links.new(rest_fac.outputs[0], rm_f)
    links.new(gin.outputs["Base Color"], rm_a)
    links.new(gin.outputs["Resting Color"], rm_b)

    # 7. Crease Lighting: DARKEN (multiplicative, dark-cloth safe!) | MULTIPLY | REPLACE (high-contrast default!).
    shadow_str = max(0.0, min(3.0, float(cfg.get("shadow", 0.60))))
    shadow_blend = str(cfg.get("shadow_blend", "DARKEN")).upper()
    custom_cols = bool(cfg.get("custom_colors", False))
    sh_rgb = cfg.get("shadow_color") or DEFAULT_REPLACE_COLOR
    hi_rgb = cfg.get("highlight_color") or [0.95, 0.96, 1.0]
    sheen_str = max(0.0, min(1.0, float(cfg.get("sheen", 0.10))))

    sh_fac = nodes.new("ShaderNodeMath")
    sh_fac.operation = "MULTIPLY"
    sh_fac.use_clamp = True
    links.new(crease_depth.outputs[0], sh_fac.inputs[0])
    sh_fac.inputs[1].default_value = shadow_str

    sh_mix = nodes.new("ShaderNodeMix")
    sh_mix.data_type = "RGBA"
    sh_mix.clamp_result = True
    sm_f, sm_a, sm_b, sm_o = _mix_sockets(sh_mix)
    links.new(rm_o, sm_a)

    if shadow_blend == "REPLACE":
        sh_mix.blend_type = "MIX"
        links.new(sh_fac.outputs[0], sm_f)
        # If user didn't pick a custom color (or left near-black default), use visible contrasting slate!
        use_c = sh_rgb if custom_cols else (
            sh_rgb if max(float(sh_rgb[0]), float(sh_rgb[1]), float(sh_rgb[2])) > 0.12 else DEFAULT_REPLACE_COLOR
        )
        sm_b.default_value = (float(use_c[0]), float(use_c[1]), float(use_c[2]), 1.0)
    elif shadow_blend == "MULTIPLY":
        sh_mix.blend_type = "MULTIPLY"
        links.new(sh_fac.outputs[0], sm_f)
        c_m = sh_rgb if custom_cols else [0.28, 0.28, 0.30]
        sm_b.default_value = (float(c_m[0]), float(c_m[1]), float(c_m[2]), 1.0)
    else:  # DARKEN: base * (1 - 0.72 * sh_fac) works cleanly on dark navy/charcoal/denim!
        sh_mix.blend_type = "MULTIPLY"
        dk_fac = nodes.new("ShaderNodeMath")
        dk_fac.operation = "MULTIPLY"
        dk_fac.use_clamp = True
        links.new(sh_fac.outputs[0], dk_fac.inputs[0])
        dk_fac.inputs[1].default_value = 0.72
        links.new(dk_fac.outputs[0], sm_f)
        sm_b.default_value = (0.0, 0.0, 0.0, 1.0)

    # Clamped Ridge Sheen Highlight on crests opposite valleys.
    ridge_m = nodes.new("ShaderNodeMath")
    ridge_m.operation = "MULTIPLY"
    ridge_m.use_clamp = True
    links.new(crest_out, ridge_m.inputs[0])
    links.new(gate_n.outputs[0], ridge_m.inputs[1])

    sheen_fac = nodes.new("ShaderNodeMath")
    sheen_fac.operation = "MULTIPLY"
    sheen_fac.use_clamp = True
    links.new(ridge_m.outputs[0], sheen_fac.inputs[0])
    sheen_fac.inputs[1].default_value = sheen_str * 0.45

    hi_mix = nodes.new("ShaderNodeMix")
    hi_mix.data_type = "RGBA"
    hi_mix.blend_type = "ADD"
    hi_mix.clamp_result = True
    hm_f, hm_a, hm_b, hm_o = _mix_sockets(hi_mix)
    links.new(sheen_fac.outputs[0], hm_f)
    links.new(sm_o, hm_a)
    hm_b.default_value = (float(hi_rgb[0]), float(hi_rgb[1]), float(hi_rgb[2]), 1.0) if custom_cols else (0.96, 0.97, 1.0, 1.0)

    # 8. RECESSED Valley Bump Relief: height = 1.0 - crease_depth, Strength=1.0, linear Distance in metres!
    recess_h = nodes.new("ShaderNodeMath")
    recess_h.operation = "SUBTRACT"
    recess_h.inputs[0].default_value = 1.0
    links.new(crease_depth.outputs[0], recess_h.inputs[1])

    bump = nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 1.0
    bump.inputs["Distance"].default_value = max(0.0001, float(cfg.get("strength_mm", 3.0)) * 0.001)
    links.new(recess_h.outputs[0], bump.inputs["Height"])
    links.new(eff_n.outputs["Vector"], bump.inputs["Normal"])

    # 9. Sheer Stretch Translucency & Denser Bunched Folds Alpha.
    denser = max(0.0, float(cfg.get("denser_folds", 1.0)) - 1.0) * 0.45
    st_trans = max(0.0, float(cfg.get("stretch_transparency", 0.0))) * 0.28

    a_boost = nodes.new("ShaderNodeMath")
    a_boost.operation = "MULTIPLY"
    links.new(crease_depth.outputs[0], a_boost.inputs[0])
    a_boost.inputs[1].default_value = denser

    a_thin = nodes.new("ShaderNodeMath")
    a_thin.operation = "MULTIPLY"
    links.new(sg_n.outputs[0], a_thin.inputs[0])
    a_thin.inputs[1].default_value = st_trans

    a_plus = nodes.new("ShaderNodeMath")
    a_plus.operation = "ADD"
    links.new(gin.outputs["Base Alpha"], a_plus.inputs[0])
    links.new(a_boost.outputs[0], a_plus.inputs[1])

    a_sub = nodes.new("ShaderNodeMath")
    a_sub.operation = "SUBTRACT"
    links.new(a_plus.outputs[0], a_sub.inputs[0])
    links.new(a_thin.outputs[0], a_sub.inputs[1])

    a_clamp = nodes.new("ShaderNodeMapRange")
    a_clamp.clamp = True
    a_clamp.inputs["From Min"].default_value = 0.08
    a_clamp.inputs["From Max"].default_value = 1.0
    a_clamp.inputs["To Min"].default_value = 0.08
    a_clamp.inputs["To Max"].default_value = 1.0
    links.new(a_sub.outputs[0], a_clamp.inputs["Value"])

    # 10. Orange/Blue Compression & Stretch Viewport Debug Color.
    dbg1 = nodes.new("ShaderNodeMix")
    dbg1.data_type = "RGBA"
    d1_f, d1_a, d1_b, d1_o = _mix_sockets(dbg1)
    links.new(a_comp.outputs["Fac"], d1_f)
    d1_a.default_value = (0.18, 0.19, 0.22, 1.0)
    d1_b.default_value = (1.0, 0.42, 0.04, 1.0)

    dbg2 = nodes.new("ShaderNodeMix")
    dbg2.data_type = "RGBA"
    d2_f, d2_a, d2_b, d2_o = _mix_sockets(dbg2)
    links.new(a_str.outputs["Fac"], d2_f)
    links.new(d1_o, d2_a)
    d2_b.default_value = (0.08, 0.52, 1.0, 1.0)

    links.new(hm_o, gout.inputs["Color"])
    links.new(bump.outputs["Normal"], gout.inputs["Normal"])
    links.new(a_clamp.outputs["Result"], gout.inputs["Alpha"])
    links.new(crease_depth.outputs[0], gout.inputs["Crease Depth"])
    links.new(d2_o, gout.inputs["Debug Color"])
    return ng


def _copy_tex_mapping(nt, src_tex, dst_tex):
    if src_tex is None or dst_tex is None:
        return
    dst_tex.extension = src_tex.extension
    dst_tex.interpolation = src_tex.interpolation
    v_in = src_tex.inputs.get("Vector")
    if v_in is not None and v_in.is_linked:
        lk = v_in.links[0]
        nt.links.new(lk.from_socket, dst_tex.inputs["Vector"])


def splice_flex_folds_into_material(
    mat,
    cfg,
    *,
    owner_name=None,
    mask_image_name=None,
    drawn_image_name=None,
    resting_image_name=None,
    hide_when_straight=1.0,
    show_when_bent=0.65,
    resting_active=False,
    show_compression=False,
):
    """Non-destructively splice ``Angelo_FlexFolds_Eval`` into ``mat`` (idempotent, socket-ID exact)."""
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    target, out, kind = _find_target_shader_node(nt)
    _capture_original_links(mat, nt, target, out, kind)
    orig = json.loads(str(mat[FLEX_ORIG_LINKS_PROP]))
    if owner_name:
        _register_mat_owner(mat, owner_name)

    uid = _ensure_mat_uid(mat)
    gname = f"{FLEX_SHADER_GROUP_PREFIX}{mat.name[:16]}_{uid}"
    ng = _build_flex_folds_node_group(
        gname, cfg, hide_when_straight=hide_when_straight, show_when_bent=show_when_bent,
    )

    # Remove old splice helpers cleanly (user's original nodes stay untouched!).
    for nname in _HELPER_NAMES:
        old_n = nt.nodes.get(nname)
        if old_n is not None:
            nt.nodes.remove(old_n)

    eval_n = nt.nodes.new("ShaderNodeGroup")
    eval_n.name = SPLICE_NODE_NAME
    eval_n.label = "Angelo Flex Folds"
    eval_n.node_tree = ng
    eval_n.location = (target.location.x - 280, target.location.y + 40)

    c_sock_name = orig.get("color_socket") or _color_socket_name(target, kind) or "Base Color"
    orig_in = orig.get("inputs", {})
    _relink_or_set_input(nt, orig_in.get(c_sock_name), eval_n.inputs["Base Color"])
    if orig_in.get("Normal") and "node" in orig_in["Normal"]:
        _relink_or_set_input(nt, orig_in["Normal"], eval_n.inputs["Base Normal"])
    _relink_or_set_input(nt, orig_in.get("Alpha"), eval_n.inputs["Base Alpha"])

    albedo_tex = trace_albedo_image_node(mat)
    warnings = []

    # Optional B&W Mask image (marked Non-Color; warn if missing instead of silently ignoring!).
    m_name = mask_image_name or cfg.get("mask_image") or ""
    if m_name:
        m_img = bpy.data.images.get(m_name)
        if m_img is None:
            warnings.append({"code": "MISSING_MASK_IMAGE", "image": m_name})
            eval_n.inputs["Mask"].default_value = 1.0
        else:
            from ... import color_spaces
            try:
                color_spaces.mark_stored(m_img.colorspace_settings)
            except (AttributeError, TypeError):
                pass
            m_tex = nt.nodes.new("ShaderNodeTexImage")
            m_tex.name = SPLICE_MASK_TEX_NAME
            m_tex.image = m_img
            m_tex.location = (eval_n.location.x - 280, eval_n.location.y - 60)
            _copy_tex_mapping(nt, albedo_tex, m_tex)
            nt.links.new(m_tex.outputs["Color"], eval_n.inputs["Mask"])
    else:
        eval_n.inputs["Mask"].default_value = 1.0

    # Optional Drawn Crease texture (Alpha stores crease depth).
    if drawn_image_name and bpy.data.images.get(drawn_image_name) is not None:
        d_tex = nt.nodes.new("ShaderNodeTexImage")
        d_tex.name = SPLICE_DRAWN_TEX_NAME
        d_tex.image = bpy.data.images[drawn_image_name]
        d_tex.location = (eval_n.location.x - 280, eval_n.location.y - 320)
        _copy_tex_mapping(nt, albedo_tex, d_tex)
        nt.links.new(d_tex.outputs["Alpha"], eval_n.inputs["Drawn Crease"])
    else:
        eval_n.inputs["Drawn Crease"].default_value = 0.0

    # Optional Resting-Wrinkle relaxed smooth texture (Alpha carries exact feathered patch mask!).
    if resting_active and resting_image_name and bpy.data.images.get(resting_image_name) is not None:
        r_tex = nt.nodes.new("ShaderNodeTexImage")
        r_tex.name = SPLICE_RESTING_TEX_NAME
        r_tex.image = bpy.data.images[resting_image_name]
        r_tex.location = (eval_n.location.x - 280, eval_n.location.y + 220)
        _copy_tex_mapping(nt, albedo_tex, r_tex)
        nt.links.new(r_tex.outputs["Color"], eval_n.inputs["Resting Color"])
        nt.links.new(r_tex.outputs["Alpha"], eval_n.inputs["Resting Mask"])
    else:
        eval_n.inputs["Resting Mask"].default_value = 0.0

    # Wire outputs back into target shader cleanly.
    if c_sock_name in target.inputs:
        nt.links.new(eval_n.outputs["Color"], target.inputs[c_sock_name])
    if "Normal" in target.inputs:
        nt.links.new(eval_n.outputs["Normal"], target.inputs["Normal"])

    sheer_active = bool(cfg.get("enable_sheer_stretch", False)) or float(cfg.get("stretch_transparency", 0.0)) > 0.01
    if "Alpha" in target.inputs:
        if sheer_active or float(cfg.get("denser_folds", 1.0)) != 1.0:
            nt.links.new(eval_n.outputs["Alpha"], target.inputs["Alpha"])
        else:
            for lk in list(target.inputs["Alpha"].links):
                nt.links.remove(lk)
            _relink_or_set_input(nt, orig_in.get("Alpha"), target.inputs["Alpha"])

    # Always keep surface_render_method in exact sync (restoring original when switching back to opaque!).
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "BLENDED" if sheer_active else orig.get("surface_render_method", "DITHERED")

    # Output Surface routing: Debug View vs NPR-Group Sheer Wrapper vs Original Surface link.
    if show_compression:
        emit = nt.nodes.new("ShaderNodeEmission")
        emit.name = SPLICE_DEBUG_EMIT_NAME
        emit.location = (out.location.x - 200, out.location.y + 180)
        nt.links.new(eval_n.outputs["Debug Color"], emit.inputs["Color"])
        nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])
    elif sheer_active and "Alpha" not in target.inputs:
        # Support sheer stretch on Anime NPR / Toon / Emission shaders lacking a native Alpha socket!
        trans = nt.nodes.new("ShaderNodeBsdfTransparent")
        trans.name = SPLICE_SHEER_TRANS_NAME
        trans.location = (out.location.x - 320, out.location.y - 160)
        smix = nt.nodes.new("ShaderNodeMixShader")
        smix.name = SPLICE_SHEER_MIX_NAME
        smix.location = (out.location.x - 160, out.location.y)
        nt.links.new(eval_n.outputs["Alpha"], smix.inputs["Fac"])
        nt.links.new(trans.outputs["BSDF"], smix.inputs[1])
        _relink_or_set_input(nt, orig.get("output_surface"), smix.inputs[2])
        nt.links.new(smix.outputs["Shader"], out.inputs["Surface"])
    else:
        _relink_or_set_input(nt, orig.get("output_surface"), out.inputs["Surface"])

    material_display_sync.sync(mat, material_display_sync.EDITED)
    return {
        "material": mat.name,
        "shader_kind": kind,
        "group_name": ng.name,
        "sheer_active": sheer_active,
        "show_compression": bool(show_compression),
        "warnings": warnings,
    }


def remove_flex_folds_from_material(mat, *, owner_name=None, force=False):
    """Restore ``mat`` verbatim using exact ``socket.identifier`` links (respecting shared-material owners)."""
    if mat is None or mat.node_tree is None:
        return {"material": getattr(mat, "name", ""), "restored": False, "kept_for_other_owners": []}
    if owner_name and not force:
        remaining = _unregister_mat_owner(mat, owner_name)
        if remaining:
            return {
                "material": mat.name,
                "restored": False,
                "kept_for_other_owners": remaining,
            }

    nt = mat.node_tree
    raw = mat.get(FLEX_ORIG_LINKS_PROP)
    orig = json.loads(str(raw)) if raw else None

    removed_nodes = 0
    g_ref = None
    for nname in _HELPER_NAMES:
        nd = nt.nodes.get(nname)
        if nd is not None:
            if nd.type == "GROUP" and nd.node_tree is not None:
                g_ref = nd.node_tree
            nt.nodes.remove(nd)
            removed_nodes += 1

    if g_ref is not None and g_ref.users == 0:
        bpy.data.node_groups.remove(g_ref)

    restored_links = 0
    if orig is not None:
        t_name = orig.get("target_name") or orig.get("bsdf_name") or ""
        target = nt.nodes.get(t_name)
        out = nt.nodes.get(orig.get("output_name", ""))
        if target is not None:
            for sname, entry in (orig.get("inputs") or {}).items():
                sock = target.inputs.get(sname)
                if sock is None:
                    continue
                for lk in list(sock.links):
                    nt.links.remove(lk)
                if _relink_or_set_input(nt, entry, sock):
                    restored_links += 1
        if out is not None and orig.get("output_surface"):
            surf = out.inputs.get("Surface")
            if surf is not None:
                for lk in list(surf.links):
                    nt.links.remove(lk)
                _relink_or_set_input(nt, orig["output_surface"], surf)
        if hasattr(mat, "surface_render_method") and orig.get("surface_render_method"):
            mat.surface_render_method = orig["surface_render_method"]
        del mat[FLEX_ORIG_LINKS_PROP]
    if FLEX_MAT_OWNERS_PROP in mat:
        del mat[FLEX_MAT_OWNERS_PROP]

    material_display_sync.sync(mat, material_display_sync.EDITED)
    return {
        "material": mat.name,
        "restored": orig is not None,
        "removed_nodes": removed_nodes,
        "restored_links": restored_links,
        "kept_for_other_owners": [],
    }
