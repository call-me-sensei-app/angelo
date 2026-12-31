# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared-material-safe, lossless reversible Anisotropic Scratches shader splice & inspector.

Architecturally independent from ``Angelo_Weathering_Shader`` (v1 aging group):
- Never overwrites ``angelo_weathering_group_v1`` in place.
- Never applies ``RUSTED_CORRUGATED`` rust defaults when adding scratches.
- Reads per-object ``Object.angelo_weathering.scratch_*`` knobs via OBJECT Attribute nodes so multiple
  objects share one compiled shader (unscratched objects have ``scratch_amount = 0.0`` -> exact passthrough).
- Enforces honest Cycles vs EEVEE and Base vs Clearcoat/Glass reporting & refusal semantics.
- Supports validated external RGB EXR (with double-angle preconversion eliminating scalar wrap halos)
  and glTF ``KHR_materials_anisotropy`` RG+B maps.
- Restores exact pre-splice links, defaults, and ``Material Output`` wiring on ``remove_scratches_shader``.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from ... import v300_path_guard
from .scratches_math import (
    SCRATCH_PRESETS,
    preconvert_scalar_rotation_rgb_to_double_angle,
    principled_to_glossy_anisotropy,
    resolve_scratch_config,
)
from .spec import REST_ATTR_NAME

SCRATCH_GROUP_PREFIX = "Angelo_Scratches_Shader_v1"
SCRATCH_NODE_NAME = "Angelo_Scratches_Splice"
SCRATCH_SPLICE_PROP = "angelo_scratches_splice_v1"
SCRATCH_META_PROP = "angelo_scratches_meta_v1"
SCRATCH_COAT_MIX_NAME = "Angelo_Scratches_CoatMix"
SCRATCH_COAT_GLOSSY_NAME = "Angelo_Scratches_CoatGlossy"
SCRATCH_COAT_FRESNEL_NAME = "Angelo_Scratches_CoatFresnel"
SCRATCH_COAT_FAC_NAME = "Angelo_Scratches_CoatFac"
SCRATCH_COAT_ATTEN_NAME = "Angelo_Scratches_CoatAtten"

_SPLICED_BSDF_SOCKETS = ("Roughness", "Anisotropic", "Anisotropic Rotation", "Tangent", "Normal")


def _n(tree, idname, x=0.0, y=0.0, **props):
    node = tree.nodes.new(idname)
    node.location = (float(x), float(y))
    for k, v in props.items():
        if hasattr(node, k):
            setattr(node, k, v)
    return node


def _attr(tree, name, attr_type="OBJECT", x=0.0, y=0.0):
    return _n(tree, "ShaderNodeAttribute", x, y, attribute_type=attr_type, attribute_name=name)


def _math(tree, op, a, b=0.0, clamp=True, x=0.0, y=0.0):
    m = _n(tree, "ShaderNodeMath", x, y, operation=op, use_clamp=clamp)
    if hasattr(a, "is_output"):
        tree.links.new(a, m.inputs[0])
    else:
        m.inputs[0].default_value = float(a)
    if len(m.inputs) > 1:
        if hasattr(b, "is_output"):
            tree.links.new(b, m.inputs[1])
        else:
            m.inputs[1].default_value = float(b)
    return m.outputs[0]


def _mix_float(tree, fac, a, b, x=0.0, y=0.0):
    m = _n(tree, "ShaderNodeMix", x, y, data_type="FLOAT", clamp_factor=True, clamp_result=True)
    if hasattr(fac, "is_output"):
        tree.links.new(fac, m.inputs["Factor"])
    else:
        m.inputs["Factor"].default_value = float(fac)
    if hasattr(a, "is_output"):
        tree.links.new(a, m.inputs[2])
    else:
        m.inputs[2].default_value = float(a)
    if hasattr(b, "is_output"):
        tree.links.new(b, m.inputs[3])
    else:
        m.inputs[3].default_value = float(b)
    return m.outputs[0]


def _mix_vec(tree, fac, a, b, x=0.0, y=0.0):
    m = _n(tree, "ShaderNodeMix", x, y, data_type="VECTOR", clamp_factor=True)
    if hasattr(fac, "is_output"):
        tree.links.new(fac, m.inputs["Factor"])
    else:
        m.inputs["Factor"].default_value = float(fac)
    if hasattr(a, "is_output"):
        tree.links.new(a, m.inputs[4])
    else:
        m.inputs[4].default_value = tuple(a)
    if hasattr(b, "is_output"):
        tree.links.new(b, m.inputs[5])
    else:
        m.inputs[5].default_value = tuple(b)
    return m.outputs[1]


def native_scratches_node_available() -> bool:
    """Return True when compiled Blender RNA exposes ``ShaderNodeTexAngeloScratches``."""
    try:
        import bpy
        return hasattr(getattr(bpy, "types", None), "ShaderNodeTexAngeloScratches")
    except Exception:
        return False


def _find_active_output_and_principled(nt):
    """Locate active ``Material Output`` and its upstream ``Principled BSDF`` without picking unrelated nodes."""
    if nt is None:
        return None, None
    outs = [n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"]
    outs.sort(key=lambda n: not bool(getattr(n, "is_active_output", False)))
    active_out = outs[0] if outs else None
    if active_out is None:
        return None, next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)

    surf = active_out.inputs.get("Surface")
    if surf is None or not surf.is_linked:
        return active_out, next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)

    # Bounded BFS upstream through Mix/Add shader wrappers to find the active Principled BSDF.
    queue = [surf.links[0].from_node]
    visited = set()
    while queue:
        cur = queue.pop(0)
        if cur is None or cur.name in visited:
            continue
        visited.add(cur.name)
        if cur.type == "BSDF_PRINCIPLED":
            return active_out, cur
        if cur.type in {"MIX_SHADER", "ADD_SHADER"}:
            for inp in cur.inputs:
                if inp.type == "SHADER" and inp.is_linked:
                    queue.append(inp.links[0].from_node)
    return active_out, None


def _material_surface_facts(mat) -> dict:
    """Inspect material coat, transmission, thin-wall, and base roughness characteristics."""
    nt = getattr(mat, "node_tree", None) if getattr(mat, "use_nodes", False) else None
    out_nd, bsdf = _find_active_output_and_principled(nt)
    if bsdf is None:
        return {
            "has_principled": False, "coat_weight": 0.0, "transmission_weight": 0.0,
            "thin_wall": False, "base_roughness": 0.5, "has_output": out_nd is not None,
        }
    cw = bsdf.inputs.get("Coat Weight")
    tw = bsdf.inputs.get("Transmission Weight")
    rg = bsdf.inputs.get("Roughness")
    thin = bsdf.inputs.get("Thin Wall")
    return {
        "has_principled": True,
        "has_output": out_nd is not None,
        "coat_weight": float(getattr(cw, "default_value", 0.0)) if (cw and not cw.is_linked) else (1.0 if (cw and cw.is_linked) else 0.0),
        "transmission_weight": float(getattr(tw, "default_value", 0.0)) if (tw and not tw.is_linked) else (1.0 if (tw and tw.is_linked) else 0.0),
        "thin_wall": bool(getattr(thin, "default_value", False)) if (thin and not thin.is_linked) else False,
        "base_roughness": float(getattr(rg, "default_value", 0.5)) if (rg and not rg.is_linked) else 0.35,
    }


def detect_active_viewport_engine(context=None) -> tuple[str, str]:
    """Return ``(scene_engine, effective_viewport_engine)`` honestly accounting for Material Preview = EEVEE."""
    import bpy

    scene = getattr(context, "scene", None) or getattr(bpy.context, "scene", None)
    scene_eng = str(getattr(getattr(scene, "render", None), "engine", "BLENDER_EEVEE") or "BLENDER_EEVEE")
    is_cycles = "CYCLES" in scene_eng.upper()
    scene_norm = "CYCLES" if is_cycles else "EEVEE"

    # Check active 3D viewport shading mode: Material Preview always runs EEVEE!
    try:
        wm = getattr(bpy.context, "window_manager", None)
        if wm is not None:
            for win in wm.windows:
                scr = getattr(win, "screen", None)
                if scr is None:
                    continue
                for area in scr.areas:
                    if area.type == "VIEW_3D":
                        space = area.spaces.active
                        shading = getattr(space, "shading", None)
                        stype = str(getattr(shading, "type", "")).upper()
                        if stype == "MATERIAL":
                            return (scene_norm, "EEVEE")
                        if stype == "RENDERED":
                            return (scene_norm, scene_norm)
    except Exception:
        pass
    return (scene_norm, scene_norm)


def _resolve_or_load_scratch_image(image_ref: str, *, source: str, rotate_90: bool, preconvert: bool):
    """Resolve loaded Blender image or safe filesystem path, enforcing Non-Color & optional double-angle EXR preconversion."""
    import bpy

    img = bpy.data.images.get(image_ref)
    if img is None:
        resolved = v300_path_guard.require_read_path(image_ref, forbid_symlinks=True)
        p = Path(resolved)
        if not p.is_file():
            raise ValueError(f"WT_MISSING_SCRATCH_IMAGE: image '{image_ref}' not found")
        img = bpy.data.images.load(str(p), check_existing=True)

    # Always enforce Non-Color data space without mutating unrelated image users if possible.
    try:
        img.colorspace_settings.name = "Non-Color"
    except Exception:
        pass

    width, height = int(img.size[0]), int(img.size[1])
    if width <= 0 or height <= 0:
        raise ValueError(f"WT_INVALID_SCRATCH_IMAGE: image '{img.name}' has invalid dimensions {width}x{height}")

    info = {
        "source_image": img.name,
        "resolved_image": img.name,
        "width": width,
        "height": height,
        "colorspace": str(getattr(getattr(img, "colorspace_settings", None), "name", "Non-Color")),
        "preconverted_double_angle": False,
        "interpolation": "Closest" if (source == "SCRATCH_RGB" and not preconvert) else "Linear",
        "wrap_hazard": bool(source == "SCRATCH_RGB" and not preconvert),
    }

    if source == "SCRATCH_RGB" and preconvert:
        target_name = f"{img.name}_AngeloDoubleAngle{'_R90' if rotate_90 else ''}"
        conv = bpy.data.images.get(target_name)
        if conv is None or conv.size[0] != width or conv.size[1] != height:
            import numpy as np
            buf = np.empty(width * height * 4, dtype=np.float32)
            img.pixels.foreach_get(buf)
            da = preconvert_scalar_rotation_rgb_to_double_angle(buf, width, height, rotate_90=rotate_90)
            if conv is not None:
                bpy.data.images.remove(conv)
            conv = bpy.data.images.new(target_name, width=width, height=height, alpha=True, float_buffer=True, is_data=True)
            conv.pixels.foreach_set(da)
            try:
                conv.colorspace_settings.name = "Non-Color"
            except Exception:
                pass
            try:
                conv.pack()
            except Exception:
                pass
            conv["angelo_scratches_double_angle_v1"] = True
        info["resolved_image"] = conv.name
        info["preconverted_double_angle"] = True
        info["interpolation"] = "Linear"
        info["wrap_hazard"] = False
        return conv, info

    return img, info


def _build_scratches_group_tree(
    *,
    pattern: str,
    source: str,
    coordinates: str,
    uv_map: str | None,
    image_obj=None,
    image_info: dict | None = None,
    rotate_90: bool = False,
):
    """Create or reuse a versioned ``Angelo_Scratches_Shader_v1`` ShaderNodeTree for the requested mode."""
    import bpy

    img_key = image_obj.name if image_obj is not None else "proc"
    uv_key = uv_map or "active"
    r90_key = "r90" if rotate_90 else "r0"
    group_name = f"{SCRATCH_GROUP_PREFIX}_{source}_{pattern}_{coordinates}_{uv_key}_{img_key}_{r90_key}"[:60]

    existing = bpy.data.node_groups.get(group_name)
    if existing is not None and existing.bl_idname == "ShaderNodeTree" and existing.get("angelo_scratches_group_v1"):
        return existing

    tree = bpy.data.node_groups.new(group_name, "ShaderNodeTree")
    tree["angelo_scratches_group_v1"] = True
    tree["angelo_scratches_pattern"] = pattern
    tree["angelo_scratches_source"] = source

    in_defs = (
        ("Roughness", "NodeSocketFloat", 0.25),
        ("Anisotropic", "NodeSocketFloat", 0.0),
        ("Anisotropic Rotation", "NodeSocketFloat", 0.0),
        ("Tangent", "NodeSocketVector", (0.0, 0.0, 0.0)),
        ("Normal", "NodeSocketVector", (0.0, 0.0, 0.0)),
        ("Has Normal", "NodeSocketFloat", 0.0),
        ("Has Tangent", "NodeSocketFloat", 0.0),
    )
    for nm, st, dv in in_defs:
        s = tree.interface.new_socket(nm, in_out="INPUT", socket_type=st)
        s.default_value = dv
    for nm, st in (
        ("Roughness", "NodeSocketFloat"),
        ("Anisotropic", "NodeSocketFloat"),
        ("Anisotropic Rotation", "NodeSocketFloat"),
        ("Tangent", "NodeSocketVector"),
        ("Normal", "NodeSocketVector"),
        ("Mask", "NodeSocketFloat"),
        ("Scratch Roughness", "NodeSocketFloat"),
    ):
        tree.interface.new_socket(nm, in_out="OUTPUT", socket_type=st)

    gi = _n(tree, "NodeGroupInput", -1500, 0)
    go = _n(tree, "NodeGroupOutput", 1300, 0)

    geom_nd = _n(tree, "ShaderNodeNewGeometry", -1500, -480)
    tc = _n(tree, "ShaderNodeTexCoord", -1500, -720)

    # Safe base normal (zero black-normal bug when Principled Normal was unlinked).
    base_nrm = _mix_vec(tree, gi.outputs["Has Normal"], geom_nd.outputs["Normal"], gi.outputs["Normal"], x=-1120, y=-440)

    # Per-object live knobs (OBJECT attributes; unscratched objects have scratch_amount = 0 -> exact passthrough!).
    k_amt = _attr(tree, "angelo_weathering.scratch_amount", "OBJECT", -1260, 620).outputs["Fac"]
    k_dens = _attr(tree, "angelo_weathering.scratch_density", "OBJECT", -1260, 520).outputs["Fac"]
    k_wid = _attr(tree, "angelo_weathering.scratch_width_m", "OBJECT", -1260, 420).outputs["Fac"]
    k_len = _attr(tree, "angelo_weathering.scratch_length_m", "OBJECT", -1260, 320).outputs["Fac"]
    k_dir = _attr(tree, "angelo_weathering.scratch_direction_rad", "OBJECT", -1260, 220).outputs["Fac"]
    k_spr = _attr(tree, "angelo_weathering.scratch_spread", "OBJECT", -1260, 120).outputs["Fac"]
    k_curv = _attr(tree, "angelo_weathering.scratch_curvature", "OBJECT", -1260, 20).outputs["Fac"]
    k_aniso = _attr(tree, "angelo_weathering.scratch_anisotropy", "OBJECT", -1260, -80).outputs["Fac"]
    k_rgh = _attr(tree, "angelo_weathering.scratch_roughness", "OBJECT", -1260, -180).outputs["Fac"]
    k_rel = _attr(tree, "angelo_weathering.scratch_relief", "OBJECT", -1260, -280).outputs["Fac"]
    k_scale = _attr(tree, "angelo_weathering.scratch_scale", "OBJECT", -1260, -380).outputs["Fac"]
    k_seed = _attr(tree, "angelo_weathering.scratch_seed", "OBJECT", -1260, -480).outputs["Fac"]

    # Coordinate source (UV / REST / OBJECT / RADIAL).
    use_uv = coordinates == "UV" or source in {"SCRATCH_RGB", "GLTF_ANISOTROPY"}
    tan_nd = _n(tree, "ShaderNodeTangent", -1260, -760)
    if use_uv:
        tan_nd.direction_type = "UV_MAP"
        if uv_map:
            tan_nd.uv_map = uv_map
        uv_nd = _n(tree, "ShaderNodeUVMap", -1260, -900)
        if uv_map:
            uv_nd.uv_map = uv_map
        coord_vec = uv_nd.outputs["UV"]
        ref_tan = tan_nd.outputs["Tangent"]
    elif coordinates == "REST":
        rest_attr = _attr(tree, REST_ATTR_NAME, "GEOMETRY", -1260, -900)
        rest_len = _n(tree, "ShaderNodeVectorMath", -1040, -900, operation="LENGTH")
        tree.links.new(rest_attr.outputs["Vector"], rest_len.inputs[0])
        has_rest = _math(tree, "GREATER_THAN", rest_len.outputs["Value"], 1e-5, clamp=True, x=-860, y=-900)
        coord_vec = _mix_vec(tree, has_rest, tc.outputs["Object"], rest_attr.outputs["Vector"], x=-680, y=-840)
        ref_tan = None
    else:
        coord_vec = tc.outputs["Object"]
        ref_tan = None

    # Default fallback tangent when Principled Tangent was unlinked.
    default_tan = tan_nd.outputs["Tangent"] if use_uv else geom_nd.outputs["Tangent"]
    base_tan = _mix_vec(tree, gi.outputs["Has Tangent"], default_tan, gi.outputs["Tangent"], x=-820, y=-620)

    if source == "PROCEDURAL" and native_scratches_node_available():
        sc_node = _n(tree, "ShaderNodeTexAngeloScratches", -420, 120)
        sc_node.pattern = pattern
        tree.links.new(coord_vec, sc_node.inputs["Vector"])
        tree.links.new(base_nrm, sc_node.inputs["Normal"])
        if ref_tan is not None:
            tree.links.new(ref_tan, sc_node.inputs["Reference Tangent"])
        # Guard scale > 0 even when OBJECT attribute defaults to 0 on unscratched objects.
        safe_scale = _math(tree, "MAXIMUM", k_scale, 0.001, clamp=False, x=-860, y=-380)
        safe_wid = _math(tree, "MAXIMUM", k_wid, 0.00001, clamp=False, x=-860, y=420)
        safe_len = _math(tree, "MAXIMUM", k_len, 0.0005, clamp=False, x=-860, y=320)
        safe_rgh = _math(tree, "MAXIMUM", k_rgh, 0.01, clamp=False, x=-860, y=-180)
        tree.links.new(safe_scale, sc_node.inputs["Scale"])
        tree.links.new(k_dens, sc_node.inputs["Density"])
        tree.links.new(safe_wid, sc_node.inputs["Width"])
        tree.links.new(safe_len, sc_node.inputs["Length"])
        tree.links.new(k_dir, sc_node.inputs["Direction"])
        tree.links.new(k_spr, sc_node.inputs["Spread"])
        tree.links.new(k_curv, sc_node.inputs["Curvature"])
        tree.links.new(safe_rgh, sc_node.inputs["Roughness"])
        tree.links.new(k_aniso, sc_node.inputs["Anisotropy"])
        tree.links.new(k_rel, sc_node.inputs["Relief"])
        tree.links.new(k_seed, sc_node.inputs["Seed"])

        sc_mask = _math(tree, "MULTIPLY", sc_node.outputs["Mask"], k_amt, clamp=True, x=40, y=340)
        sc_aniso = _math(tree, "MULTIPLY", sc_node.outputs["Anisotropic"], k_amt, clamp=True, x=40, y=180)
        sc_rgh = sc_node.outputs["Roughness"]
        # Canonical highlight-spread Tangent H directly drives Principled BSDF with Rotation = 0!
        sc_tan = sc_node.outputs["Tangent"]
        sc_rot = 0.0
        sc_nrm = sc_node.outputs["Normal"]
    elif source in {"SCRATCH_RGB", "GLTF_ANISOTROPY"} and image_obj is not None:
        tex = _n(tree, "ShaderNodeTexImage", -560, 120)
        tex.image = image_obj
        tex.interpolation = (image_info or {}).get("interpolation", "Linear")
        tex.extension = "REPEAT"
        tree.links.new(coord_vec, tex.inputs["Vector"])
        sep = _n(tree, "ShaderNodeSeparateColor", -300, 120)
        tree.links.new(tex.outputs["Color"], sep.inputs["Color"])

        if source == "SCRATCH_RGB" and (image_info or {}).get("preconverted_double_angle"):
            # Preconverted linear RGBA: R=0.5+0.5*cos(2t), G=0.5+0.5*sin(2t), B=roughness, A=mask.
            dx = _math(tree, "MULTIPLY", sep.outputs["Red"], 2.0, clamp=False, x=-100, y=260)
            dx_n = _math(tree, "SUBTRACT", dx, 1.0, clamp=False, x=40, y=260)
            dy = _math(tree, "MULTIPLY", sep.outputs["Green"], 2.0, clamp=False, x=-100, y=140)
            dy_n = _math(tree, "SUBTRACT", dy, 1.0, clamp=False, x=40, y=140)
            a2 = _math(tree, "ARCTAN2", dy_n, dx_n, clamp=False, x=180, y=200)
            rot_turn = _math(tree, "WRAP", _math(tree, "DIVIDE", a2, 4.0 * math.pi, clamp=False, x=320, y=200), 1.0, clamp=False, x=460, y=200)
            coh = _math(
                tree, "SQRT",
                _math(tree, "ADD", _math(tree, "MULTIPLY", dx_n, dx_n, clamp=False, x=180, y=60),
                      _math(tree, "MULTIPLY", dy_n, dy_n, clamp=False, x=180, y=-40), clamp=False, x=320, y=20),
                clamp=True, x=460, y=20,
            )
            sc_mask = _math(tree, "MULTIPLY", tex.outputs["Alpha"], k_amt, clamp=True, x=180, y=380)
            sc_aniso = _math(tree, "MULTIPLY", _math(tree, "MULTIPLY", sc_mask, k_aniso, clamp=True, x=460, y=340),
                             coh, clamp=True, x=600, y=300)
            sc_rgh = _math(tree, "MAXIMUM", sep.outputs["Blue"], 0.01, clamp=True, x=180, y=-140)
            sc_tan = ref_tan if ref_tan is not None else default_tan
            sc_rot = rot_turn
            sc_nrm = base_nrm
        elif source == "SCRATCH_RGB":
            # Raw Closest-sampled RGB EXR: R=turn, G=roughness, B=mask/depth.
            r_in_turn = sep.outputs["Red"]
            if rotate_90:
                r_in_turn = _math(tree, "WRAP", _math(tree, "ADD", r_in_turn, 0.25, clamp=False, x=-60, y=220), 1.0, clamp=False, x=100, y=220)
            sc_mask = _math(tree, "MULTIPLY", sep.outputs["Blue"], k_amt, clamp=True, x=120, y=340)
            sc_aniso = _math(tree, "MULTIPLY", sc_mask, k_aniso, clamp=True, x=300, y=280)
            sc_rgh = _math(tree, "MAXIMUM", sep.outputs["Green"], 0.01, clamp=True, x=120, y=-40)
            sc_tan = ref_tan if ref_tan is not None else default_tan
            sc_rot = r_in_turn
            sc_nrm = base_nrm
        else:
            # glTF KHR_materials_anisotropy: RG = (cos theta, sin theta)*0.5+0.5, B = strength.
            dx_n = _math(tree, "SUBTRACT", _math(tree, "MULTIPLY", sep.outputs["Red"], 2.0, clamp=False, x=-100, y=240), 1.0, clamp=False, x=40, y=240)
            dy_n = _math(tree, "SUBTRACT", _math(tree, "MULTIPLY", sep.outputs["Green"], 2.0, clamp=False, x=-100, y=120), 1.0, clamp=False, x=40, y=120)
            ang = _math(tree, "ARCTAN2", dy_n, dx_n, clamp=False, x=180, y=180)
            rot_turn = _math(tree, "DIVIDE", ang, 2.0 * math.pi, clamp=False, x=320, y=180)
            if rotate_90:
                rot_turn = _math(tree, "ADD", rot_turn, 0.25, clamp=False, x=460, y=180)
            sc_mask = _math(tree, "MULTIPLY", sep.outputs["Blue"], k_amt, clamp=True, x=180, y=360)
            sc_aniso = _math(tree, "MULTIPLY", sc_mask, k_aniso, clamp=True, x=340, y=320)
            sc_rgh = _math(tree, "MAXIMUM", k_rgh, 0.01, clamp=True, x=180, y=-120)
            sc_tan = ref_tan if ref_tan is not None else default_tan
            sc_rot = rot_turn
            sc_nrm = base_nrm
    else:
        # Pure-node emergency fallback if native C++ node is unavailable.
        sc_mask = _math(tree, "MULTIPLY", 0.0, k_amt, clamp=True, x=40, y=240)
        sc_aniso = sc_mask
        sc_rgh = gi.outputs["Roughness"]
        sc_tan = base_tan
        sc_rot = gi.outputs["Anisotropic Rotation"]
        sc_nrm = base_nrm

    # Active gate: when k_amt == 0 (unscratched object sharing the material), exact bit-for-bit passthrough!
    is_active = _math(tree, "GREATER_THAN", k_amt, 1e-5, clamp=True, x=440, y=540)
    eff_mask = _math(tree, "MULTIPLY", sc_mask, is_active, clamp=True, x=620, y=420)

    # Weight tangent/rotation toward scratch tangent whenever base material is isotropic (zero Geometry.Tangent contamination).
    base_aniso_keep = _math(
        tree, "MULTIPLY", gi.outputs["Anisotropic"],
        _math(tree, "SUBTRACT", 1.0, eff_mask, clamp=True, x=560, y=-20),
        clamp=True, x=680, y=-20,
    )
    tan_denom = _math(tree, "MAXIMUM", _math(tree, "ADD", eff_mask, base_aniso_keep, clamp=False, x=720, y=-80), 1e-5, clamp=False, x=760, y=-80)
    tan_fac = _math(tree, "DIVIDE", eff_mask, tan_denom, clamp=True, x=800, y=-80)

    rgh_blend = _mix_float(tree, eff_mask, gi.outputs["Roughness"], sc_rgh, x=840, y=260)
    aniso_blend = _math(tree, "MAXIMUM", gi.outputs["Anisotropic"], _math(tree, "MULTIPLY", sc_aniso, is_active, clamp=True, x=620, y=140), clamp=True, x=840, y=140)
    rot_blend = _mix_float(tree, tan_fac, gi.outputs["Anisotropic Rotation"], sc_rot, x=840, y=20)
    tan_raw = _mix_vec(tree, tan_fac, base_tan, sc_tan, x=840, y=-120)
    tan_norm_nd = _n(tree, "ShaderNodeVectorMath", 950, -120, operation="NORMALIZE")
    tree.links.new(tan_raw, tan_norm_nd.inputs[0])
    tan_blend = tan_norm_nd.outputs["Vector"]
    nrm_blend = _mix_vec(tree, eff_mask, base_nrm, sc_nrm, x=840, y=-280)

    # Guarantee exact passthrough when k_amt == 0 (preserving base Normal/Tangent identically).
    rgh_out = _mix_float(tree, is_active, gi.outputs["Roughness"], rgh_blend, x=1060, y=260)
    aniso_out = _mix_float(tree, is_active, gi.outputs["Anisotropic"], aniso_blend, x=1060, y=140)
    rot_out = _mix_float(tree, is_active, gi.outputs["Anisotropic Rotation"], rot_blend, x=1060, y=20)
    tan_out = _mix_vec(tree, is_active, base_tan, tan_blend, x=1060, y=-120)
    nrm_out = _mix_vec(tree, is_active, base_nrm, nrm_blend, x=1060, y=-280)

    tree.links.new(rgh_out, go.inputs["Roughness"])
    tree.links.new(aniso_out, go.inputs["Anisotropic"])
    tree.links.new(rot_out, go.inputs["Anisotropic Rotation"])
    tree.links.new(tan_out, go.inputs["Tangent"])
    tree.links.new(nrm_out, go.inputs["Normal"])
    tree.links.new(eff_mask, go.inputs["Mask"])
    tree.links.new(sc_rgh, go.inputs["Scratch Roughness"])
    return tree


def _write_object_scratch_props(obj, cfg: dict):
    """Write live per-object scratch parameters onto ``obj.angelo_weathering``."""
    w = getattr(obj, "angelo_weathering", None)
    if w is None:
        return
    w.scratch_preset = cfg["preset"]
    w.scratch_amount = float(cfg["amount"])
    w.scratch_density = float(cfg["density"])
    w.scratch_width_m = float(cfg["width_m"])
    w.scratch_length_m = float(cfg["length_m"])
    w.scratch_direction_deg = float(cfg["direction_deg"])
    w.scratch_direction_rad = math.radians(float(cfg["direction_deg"]))
    w.scratch_spread = float(cfg["spread"])
    w.scratch_curvature = float(cfg["curvature"])
    w.scratch_anisotropy = float(cfg["anisotropy"])
    w.scratch_roughness = float(cfg["roughness"])
    w.scratch_relief = float(cfg["relief"])
    w.scratch_scale = float(cfg["scale"])
    w.scratch_seed = float(cfg["seed"])


def _record_socket_state(nt, sock, sname: str, record: dict):
    if sock.is_linked:
        lk = sock.links[0]
        record["links"][sname] = {
            "from_node": lk.from_node.name,
            "from_socket": lk.from_socket.identifier or lk.from_socket.name,
            "from_socket_name": lk.from_socket.name,
        }
        return lk
    dv = getattr(sock, "default_value", None)
    if dv is not None:
        record["defaults"][sname] = [float(x) for x in dv] if hasattr(dv, "__len__") else float(dv)
    return None


def _restore_socket_state(nt, sock, sname: str, record: dict, owned_nodes: set):
    for lk in list(sock.links):
        if lk.from_node.name in owned_nodes:
            nt.links.remove(lk)
    if sock.is_linked:
        return
    link_info = (record.get("links") or {}).get(sname)
    if link_info:
        src_node = nt.nodes.get(link_info.get("from_node", ""))
        if src_node is not None:
            src_sock = next(
                (s for s in src_node.outputs if s.identifier == link_info.get("from_socket")),
                None,
            ) or src_node.outputs.get(link_info.get("from_socket_name", ""))
            if src_sock is not None:
                nt.links.new(src_sock, sock)
                return
    if sname in (record.get("defaults") or {}):
        try:
            sock.default_value = record["defaults"][sname]
        except Exception:
            pass


def remove_scratches_shader(mat) -> bool:
    """Losslessly unsplice ``Angelo_Scratches_Splice`` (and any Coat approximation wrapper) from ``mat``."""
    if mat is None or getattr(mat, "library", None) is not None or mat.node_tree is None:
        return False
    raw = mat.get(SCRATCH_SPLICE_PROP)
    nt = mat.node_tree
    gnode = nt.nodes.get(SCRATCH_NODE_NAME)
    if gnode is None and raw is None:
        return False

    record = json.loads(raw) if isinstance(raw, str) else {}
    owned_names = set(record.get("owned_nodes") or [SCRATCH_NODE_NAME])
    if gnode is not None:
        owned_names.add(gnode.name)

    out_nd = nt.nodes.get(record.get("output_name", ""))
    bsdf = nt.nodes.get(record.get("bsdf_name", ""))
    if bsdf is None or out_nd is None:
        f_out, f_bsdf = _find_active_output_and_principled(nt)
        out_nd = out_nd or f_out
        bsdf = bsdf or f_bsdf

    # Restore Material Output Surface first if a coat-approx wrapper was spliced.
    if out_nd is not None and record.get("coat_approx"):
        surf = out_nd.inputs.get("Surface")
        if surf is not None:
            _restore_socket_state(nt, surf, "__OUTPUT_SURFACE__", record, owned_names)

    # Restore Principled BSDF sockets.
    if bsdf is not None:
        for sname in (*_SPLICED_BSDF_SOCKETS, "Coat Weight"):
            sock = bsdf.inputs.get(sname)
            if sock is not None:
                _restore_socket_state(nt, sock, sname, record, owned_names)

    for nm in list(owned_names):
        nd = nt.nodes.get(nm)
        if nd is not None:
            nt.nodes.remove(nd)

    if SCRATCH_SPLICE_PROP in mat:
        del mat[SCRATCH_SPLICE_PROP]
    return True


def splice_scratches_shader(
    mat,
    cfg: dict,
    *,
    resolved_surface: str,
    image_obj=None,
    image_info: dict | None = None,
) -> tuple[bool, str]:
    """Splice ``Angelo_Scratches_Splice`` losslessly onto ``mat`` (BASE/GLASS or explicit COAT_APPROX)."""
    if mat is None or getattr(mat, "library", None) is not None:
        return False, "WT_LINKED_DATA"
    if not getattr(mat, "use_nodes", False) or mat.node_tree is None:
        return False, "WT_NO_PRINCIPLED"

    nt = mat.node_tree
    out_nd, bsdf = _find_active_output_and_principled(nt)
    if bsdf is None:
        return False, "WT_NO_PRINCIPLED"

    # Re-splicing cleanly: restore original links first so structural changes (e.g. BASE <-> COAT_APPROX or pattern)
    # never stack duplicate nodes or corrupt saved restoration metadata.
    if SCRATCH_SPLICE_PROP in mat or nt.nodes.get(SCRATCH_NODE_NAME) is not None:
        remove_scratches_shader(mat)
        out_nd, bsdf = _find_active_output_and_principled(nt)
        if bsdf is None:
            return False, "WT_NO_PRINCIPLED"

    group_tree = _build_scratches_group_tree(
        pattern=cfg["pattern"],
        source=cfg["source"],
        coordinates=cfg["coordinates"],
        uv_map=cfg.get("uv_map"),
        image_obj=image_obj,
        image_info=image_info,
        rotate_90=bool(cfg.get("rotate_90", False)),
    )

    coat_approx = resolved_surface == "COAT"
    record = {
        "version": 1,
        "bsdf_name": bsdf.name,
        "output_name": out_nd.name if out_nd is not None else "",
        "surface": resolved_surface,
        "coat_approx": coat_approx,
        "signature": f"{cfg['source']}:{cfg['pattern']}:{cfg['coordinates']}:{resolved_surface}:{cfg.get('image') or ''}:{cfg.get('uv_map') or ''}:{bool(cfg.get('rotate_90', False))}",
        "links": {},
        "defaults": {},
        "owned_nodes": [SCRATCH_NODE_NAME],
    }

    gnode = nt.nodes.new("ShaderNodeGroup")
    gnode.name = SCRATCH_NODE_NAME
    gnode.label = "Angelo Scratches"
    gnode.node_tree = group_tree
    gnode.location = (bsdf.location.x - 280.0, bsdf.location.y - 340.0)

    if not coat_approx:
        # Native BASE / GLASS Principled splice.
        for sname in _SPLICED_BSDF_SOCKETS:
            sock = bsdf.inputs.get(sname)
            gin = gnode.inputs.get(sname)
            gout = gnode.outputs.get(sname)
            if sock is None or gin is None or gout is None:
                continue
            lk = _record_socket_state(nt, sock, sname, record)
            if lk is not None:
                from_sock = lk.from_socket
                nt.links.remove(lk)
                nt.links.new(from_sock, gin)
                if sname == "Normal" and "Has Normal" in gnode.inputs:
                    gnode.inputs["Has Normal"].default_value = 1.0
                if sname == "Tangent" and "Has Tangent" in gnode.inputs:
                    gnode.inputs["Has Tangent"].default_value = 1.0
            else:
                dv = getattr(sock, "default_value", None)
                if dv is not None:
                    gin.default_value = [float(x) for x in dv] if hasattr(dv, "__len__") else float(dv)
                if sname == "Normal" and "Has Normal" in gnode.inputs:
                    gnode.inputs["Has Normal"].default_value = 0.0
                if sname == "Tangent" and "Has Tangent" in gnode.inputs:
                    gnode.inputs["Has Tangent"].default_value = 0.0
            nt.links.new(gout, sock)
    else:
        # Explicit Fresnel-aware anisotropic dielectric Coat approximation (energy-conserving):
        # 1. Wire Normal/Tangent inputs into scratch group without modifying base Principled anisotropy under the coat.
        # 2. Attenuate Principled Coat Weight by (1 - Mask) so we never double-reflect clean coat + scratched coat.
        # 3. Mix base shader with Glossy BSDF using EXACT negative Principled->Glossy anisotropy conversion!
        if out_nd is None or out_nd.inputs.get("Surface") is None or not out_nd.inputs["Surface"].is_linked:
            nt.nodes.remove(gnode)
            return False, "WT_NO_PRINCIPLED"

        # Feed base normal to scratch group for coherent coat scratches.
        coat_nrm_sock = bsdf.inputs.get("Coat Normal") or bsdf.inputs.get("Normal")
        if coat_nrm_sock is not None and coat_nrm_sock.is_linked:
            nt.links.new(coat_nrm_sock.links[0].from_socket, gnode.inputs["Normal"])
            gnode.inputs["Has Normal"].default_value = 1.0
        else:
            gnode.inputs["Has Normal"].default_value = 0.0

        # Attenuate existing Principled Coat Weight on scratched areas so clean & scratched coat partition cleanly.
        cw_sock = bsdf.inputs.get("Coat Weight")
        if cw_sock is not None:
            cw_lk = _record_socket_state(nt, cw_sock, "Coat Weight", record)
            inv_m = _n(tree=nt, idname="ShaderNodeMath", x=bsdf.location.x - 120.0, y=bsdf.location.y - 420.0, operation="SUBTRACT", use_clamp=True)
            inv_m.name = f"{SCRATCH_COAT_ATTEN_NAME}_Inv"
            inv_m.inputs[0].default_value = 1.0
            nt.links.new(gnode.outputs["Mask"], inv_m.inputs[1])
            atten = _n(tree=nt, idname="ShaderNodeMath", x=bsdf.location.x - 40.0, y=bsdf.location.y - 420.0, operation="MULTIPLY", use_clamp=True)
            atten.name = SCRATCH_COAT_ATTEN_NAME
            if cw_lk is not None:
                from_cw = cw_lk.from_socket
                nt.links.remove(cw_lk)
                nt.links.new(from_cw, atten.inputs[0])
            else:
                atten.inputs[0].default_value = float(cw_sock.default_value)
            nt.links.new(inv_m.outputs[0], atten.inputs[1])
            nt.links.new(atten.outputs[0], cw_sock)
            record["owned_nodes"].extend([inv_m.name, atten.name])

        # Glossy BSDF using EXACT signed anisotropy conversion A_glossy = sqrt(1 - 0.9 * A_principled) - 1!
        glossy = _n(nt, "ShaderNodeBsdfGlossy", bsdf.location.x + 180.0, bsdf.location.y - 260.0)
        glossy.name = SCRATCH_COAT_GLOSSY_NAME
        glossy.distribution = "MULTI_GGX"
        coat_tint_sock = bsdf.inputs.get("Coat Tint")
        if coat_tint_sock is not None and not coat_tint_sock.is_linked:
            glossy.inputs["Color"].default_value = tuple(coat_tint_sock.default_value)
        else:
            glossy.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
        nt.links.new(gnode.outputs["Scratch Roughness"], glossy.inputs["Roughness"])
        # Convert Principled anisotropy A -> Glossy anisotropy sqrt(1 - 0.9*A) - 1 in shader nodes:
        a_mul = _n(nt, "ShaderNodeMath", bsdf.location.x - 40.0, bsdf.location.y - 540.0, operation="MULTIPLY", use_clamp=True)
        a_mul.name = f"{SCRATCH_COAT_GLOSSY_NAME}_AMul"
        nt.links.new(gnode.outputs["Anisotropic"], a_mul.inputs[0])
        a_mul.inputs[1].default_value = 0.9
        a_sub = _n(nt, "ShaderNodeMath", bsdf.location.x + 20.0, bsdf.location.y - 540.0, operation="SUBTRACT", use_clamp=True)
        a_sub.name = f"{SCRATCH_COAT_GLOSSY_NAME}_ASub"
        a_sub.inputs[0].default_value = 1.0
        nt.links.new(a_mul.outputs[0], a_sub.inputs[1])
        a_sq = _n(nt, "ShaderNodeMath", bsdf.location.x + 80.0, bsdf.location.y - 540.0, operation="SQRT", use_clamp=False)
        a_sq.name = f"{SCRATCH_COAT_GLOSSY_NAME}_ASqrt"
        nt.links.new(a_sub.outputs[0], a_sq.inputs[0])
        a_gl = _n(nt, "ShaderNodeMath", bsdf.location.x + 140.0, bsdf.location.y - 540.0, operation="SUBTRACT", use_clamp=False)
        a_gl.name = f"{SCRATCH_COAT_GLOSSY_NAME}_AGlossy"
        nt.links.new(a_sq.outputs[0], a_gl.inputs[0])
        a_gl.inputs[1].default_value = 1.0
        if "Anisotropy" in glossy.inputs:
            nt.links.new(a_gl.outputs[0], glossy.inputs["Anisotropy"])
        if "Rotation" in glossy.inputs:
            nt.links.new(gnode.outputs["Anisotropic Rotation"], glossy.inputs["Rotation"])
        if "Tangent" in glossy.inputs:
            nt.links.new(gnode.outputs["Tangent"], glossy.inputs["Tangent"])
        nt.links.new(gnode.outputs["Normal"], glossy.inputs["Normal"])

        # Fresnel-weighted coat blend factor = Mask * Fresnel(Coat IOR).
        fres = _n(nt, "ShaderNodeFresnel", bsdf.location.x + 180.0, bsdf.location.y - 420.0)
        fres.name = SCRATCH_COAT_FRESNEL_NAME
        coat_ior_sock = bsdf.inputs.get("Coat IOR")
        fres.inputs["IOR"].default_value = float(coat_ior_sock.default_value) if (coat_ior_sock and not coat_ior_sock.is_linked) else 1.5
        nt.links.new(gnode.outputs["Normal"], fres.inputs["Normal"])

        mix_fac = _n(nt, "ShaderNodeMath", bsdf.location.x + 320.0, bsdf.location.y - 340.0, operation="MULTIPLY", use_clamp=True)
        mix_fac.name = SCRATCH_COAT_FAC_NAME
        nt.links.new(gnode.outputs["Mask"], mix_fac.inputs[0])
        nt.links.new(fres.outputs["Fac"], mix_fac.inputs[1])

        mix_sh = _n(nt, "ShaderNodeMixShader", out_nd.location.x - 160.0, out_nd.location.y)
        mix_sh.name = SCRATCH_COAT_MIX_NAME

        surf_in = out_nd.inputs["Surface"]
        surf_lk = _record_socket_state(nt, surf_in, "__OUTPUT_SURFACE__", record)
        prev_surf_sock = surf_lk.from_socket
        nt.links.remove(surf_lk)
        nt.links.new(mix_fac.outputs[0], mix_sh.inputs["Fac"])
        nt.links.new(prev_surf_sock, mix_sh.inputs[1])
        nt.links.new(glossy.outputs["BSDF"], mix_sh.inputs[2])
        nt.links.new(mix_sh.outputs["Shader"], surf_in)

        record["owned_nodes"].extend([
            glossy.name, a_mul.name, a_sub.name, a_sq.name, a_gl.name,
            fres.name, mix_fac.name, mix_sh.name,
        ])

    mat[SCRATCH_SPLICE_PROP] = json.dumps(record, sort_keys=True)
    return True, "spliced"


def _shared_material_users(mat) -> list:
    import bpy
    return [o for o in bpy.data.objects if o.type == "MESH" and any(sl.material == mat for sl in o.material_slots)]


def inspect_object_scratches(obj, context=None) -> dict:
    """Return structured, honest scratch telemetry, capability badge, warnings & recommended fixes."""
    meta = {}
    raw = obj.get(SCRATCH_META_PROP)
    if isinstance(raw, str):
        try:
            meta = json.loads(raw)
        except Exception:
            meta = {}

    w = getattr(obj, "angelo_weathering", None)
    amount = float(getattr(w, "scratch_amount", 0.0)) if w is not None else 0.0
    spliced_mats = [sl.material for sl in obj.material_slots if sl.material and SCRATCH_SPLICE_PROP in sl.material]
    installed = bool(meta or spliced_mats or amount > 1e-5)

    scene_eng, viewport_eng = detect_active_viewport_engine(context)
    mesh = getattr(obj, "data", None)
    uv_layers = list(getattr(mesh, "uv_layers", ())) if mesh is not None else []
    has_uv = len(uv_layers) > 0
    active_uv = uv_layers[0].name if has_uv else None

    primary_mat = next((sl.material for sl in obj.material_slots if sl.material is not None), None)
    mat_facts = _material_surface_facts(primary_mat) if primary_mat is not None else {}
    shared_users = len(_shared_material_users(primary_mat)) if primary_mat is not None else 0

    source = str(meta.get("source") or "PROCEDURAL")
    coords = str(meta.get("coordinates") or "OBJECT")
    uv_required = bool(coords == "UV" or source in {"SCRATCH_RGB", "GLTF_ANISOTROPY"})
    uv_map = meta.get("uv_map") or active_uv
    uv_valid = (not uv_required) or (uv_map is not None and any(u.name == uv_map for u in uv_layers))
    tangent_valid = bool(uv_valid)

    surface_req = str(meta.get("surface_requested") or "AUTO")
    surface_res = str(meta.get("surface_resolved") or "BASE")
    relief = float(getattr(w, "scratch_relief", 0.0)) if w is not None else 0.0

    warnings = []
    fixes = []

    if installed:
        if not tangent_valid:
            fidelity = "DIRECTION_UNAVAILABLE"
            badge = "Direction unavailable"
            warnings.append("WT_MISSING_UV_TANGENT")
            fixes.append({"operation": "APPLY_SHADER", "target_objects": [obj.name], "scratches": {"coordinates": "OBJECT"}})
        elif viewport_eng == "EEVEE":
            if relief > 0.01:
                fidelity = "GLINT_PREVIEW"
                badge = "EEVEE · Glint preview"
                warnings.append("WT_EEVEE_GLINT_PREVIEW")
            else:
                fidelity = "ROUGHNESS_ONLY"
                badge = "EEVEE · Roughness only"
                warnings.append("WT_EEVEE_ROUGHNESS_ONLY")
            fixes.append({"hint": "Switch viewport or final render to Cycles for true directional anisotropic GGX highlights."})
        elif surface_res == "COAT":
            fidelity = "COAT_APPROX"
            badge = "Cycles · Coat approx"
            warnings.append("WT_COAT_ANISOTROPY_APPROX")
        elif surface_res == "BASE" and float(mat_facts.get("coat_weight", 0.0)) > 0.05:
            fidelity = "UNDER_CLEARCOAT"
            badge = "Cycles · Under clearcoat"
            warnings.append("WT_SCRATCHES_UNDER_CLEARCOAT")
        elif surface_res == "GLASS" and bool(mat_facts.get("thin_wall", False)):
            fidelity = "APPROX"
            badge = "Cycles · Thin glass (isotropic trans.)"
            warnings.append("WT_THIN_GLASS_ISOTROPIC")
        else:
            fidelity = "DIRECTIONAL_GGX"
            badge = "Cycles · Directional GGX"

        if bool(meta.get("wrap_hazard")):
            warnings.append("WT_SCALAR_ROTATION_WRAP_HAZARD")
            fixes.append({"operation": "APPLY_SHADER", "target_objects": [obj.name], "scratches": {"preconvert_double_angle": True}})
    else:
        fidelity = "NOT_APPLIED"
        badge = "Cycles · Directional GGX" if viewport_eng == "CYCLES" else "EEVEE · Glint preview"

    return {
        "installed": installed,
        "preset": str(getattr(w, "scratch_preset", "") or meta.get("preset") or "") if w is not None else "",
        "pattern": str(meta.get("pattern") or ""),
        "source": source,
        "surface_requested": surface_req,
        "surface_resolved": surface_res,
        "scene_engine": scene_eng,
        "viewport_engine": viewport_eng,
        "fidelity": fidelity,
        "capability_badge": badge,
        "true_coat_anisotropy": False,
        "coordinates": coords,
        "tangent_source": "UV_MAP" if uv_required else "PROCEDURAL",
        "tangent_valid": tangent_valid,
        "uv_required": uv_required,
        "uv_map": uv_map,
        "shared_material_users": shared_users,
        "splice_version": 1 if spliced_mats else 0,
        "restore_safe": all(SCRATCH_SPLICE_PROP in m for m in spliced_mats),
        "native_node_available": native_scratches_node_available(),
        "image_info": meta.get("image_info"),
        "knobs": {
            "amount": round(amount, 4),
            "density": round(float(getattr(w, "scratch_density", 0.0)), 4) if w else 0.0,
            "width_m": round(float(getattr(w, "scratch_width_m", 0.0)), 6) if w else 0.0,
            "length_m": round(float(getattr(w, "scratch_length_m", 0.0)), 5) if w else 0.0,
            "direction_deg": round(float(getattr(w, "scratch_direction_deg", 0.0)), 2) if w else 0.0,
            "spread": round(float(getattr(w, "scratch_spread", 0.0)), 4) if w else 0.0,
            "curvature": round(float(getattr(w, "scratch_curvature", 0.0)), 4) if w else 0.0,
            "anisotropy": round(float(getattr(w, "scratch_anisotropy", 0.0)), 4) if w else 0.0,
            "roughness": round(float(getattr(w, "scratch_roughness", 0.0)), 4) if w else 0.0,
            "relief": round(relief, 4),
            "scale": round(float(getattr(w, "scratch_scale", 1.0)), 4) if w else 1.0,
            "seed": int(round(float(getattr(w, "scratch_seed", 7.0)))) if w else 7,
        },
        "warnings": warnings,
        "recommended_fixes": fixes,
    }


def apply_scratches_to_object(obj, scratches_raw: dict, *, single_user: bool = False, context=None) -> tuple[dict | None, str | None]:
    """Apply Anisotropic Scratches cleanly to ``obj`` without touching aging rust/moss/grime settings."""
    import bpy

    cfg = resolve_scratch_config(scratches_raw)
    if obj.library is not None or (obj.data and obj.data.library is not None):
        return None, f"WT_LINKED_DATA: '{obj.name}' is library-linked"

    if not obj.material_slots or all(sl.material is None for sl in obj.material_slots):
        return None, f"WT_NO_PRINCIPLED: '{obj.name}' has no material with a Principled BSDF"

    mesh = obj.data
    uv_layers = list(getattr(mesh, "uv_layers", ())) if mesh is not None else []
    coords = cfg["coordinates"]
    if coords == "AUTO":
        if cfg["source"] in {"SCRATCH_RGB", "GLTF_ANISOTROPY"}:
            coords = "UV"
        elif cfg["pattern"] == "TURNED_METAL":
            coords = "RADIAL"
        elif mesh is not None and REST_ATTR_NAME in getattr(mesh, "attributes", ()):
            coords = "REST"
        else:
            coords = "OBJECT"
    cfg["coordinates"] = coords

    if coords == "UV" or cfg["source"] in {"SCRATCH_RGB", "GLTF_ANISOTROPY"}:
        if not uv_layers:
            return None, f"WT_MISSING_UV_TANGENT: '{obj.name}' has no UV map required for source='{cfg['source']}' / coordinates='{coords}'"
        uv_name = cfg.get("uv_map") or uv_layers[0].name
        if not any(u.name == uv_name for u in uv_layers):
            return None, f"WT_MISSING_UV_TANGENT: UV map '{uv_name}' not found on '{obj.name}'"
        cfg["uv_map"] = uv_name

    # Load/validate external image if requested.
    image_obj, image_info = None, None
    if cfg["source"] in {"SCRATCH_RGB", "GLTF_ANISOTROPY"}:
        try:
            image_obj, image_info = _resolve_or_load_scratch_image(
                cfg["image_source"],
                source=cfg["source"],
                rotate_90=cfg["rotate_90"],
                preconvert=cfg["preconvert_double_angle"],
            )
        except Exception as exc:
            msg = str(exc)
            code = msg.split(":", 1)[0].strip() if ":" in msg else "WT_INVALID_SCRATCH_IMAGE"
            return None, f"{code}: {msg}"

    # Determine resolved surface target and enforce honest Coat refusal policy.
    primary_mat = next((sl.material for sl in obj.material_slots if sl.material is not None), None)
    facts = _material_surface_facts(primary_mat)
    req_surface = cfg["surface"]
    if req_surface == "AUTO":
        if cfg["preset_surface"] == "COAT" or float(facts.get("coat_weight", 0.0)) > 0.25:
            resolved_surface = "COAT" if cfg["preset_surface"] == "COAT" else "BASE"
        elif cfg["preset_surface"] == "GLASS" or float(facts.get("transmission_weight", 0.0)) > 0.5:
            resolved_surface = "GLASS"
        else:
            resolved_surface = "BASE"
    else:
        resolved_surface = req_surface

    if resolved_surface == "COAT" and cfg["fallback"] == "REFUSE":
        return None, (
            "WT_COAT_ANISOTROPY_UNSUPPORTED: Cycles Principled BSDF Coat is isotropic; "
            "pass scratches.surface='BASE' for base specular scratches or scratches.fallback='ALLOW_APPROXIMATION' "
            "for the energy-conserving Fresnel Glossy coat approximation"
        )

    # Check shared-material structural compatibility across other scratched objects before mutating.
    sig = f"{cfg['source']}:{cfg['pattern']}:{cfg['coordinates']}:{resolved_surface}:{cfg.get('image') or ''}:{cfg.get('uv_map') or ''}:{bool(cfg.get('rotate_90', False))}"
    for sl in obj.material_slots:
        mat = sl.material
        if mat is None:
            continue
        if mat.library is not None:
            return None, f"WT_LINKED_DATA: material '{mat.name}' on '{obj.name}' is library-linked"
        if SCRATCH_SPLICE_PROP in mat and not single_user:
            prev_rec = json.loads(mat[SCRATCH_SPLICE_PROP])
            if prev_rec.get("signature") and prev_rec.get("signature") != sig:
                other_scratched = [
                    o for o in _shared_material_users(mat)
                    if o != obj and (SCRATCH_META_PROP in o or float(getattr(getattr(o, "angelo_weathering", None), "scratch_amount", 0.0)) > 1e-5)
                ]
                if other_scratched:
                    return None, (
                        f"WT_SHARED_MATERIAL_CONFLICT: material '{mat.name}' already has incompatible scratch topology "
                        f"used by {[o.name for o in other_scratched]}; pass single_user_materials=True to isolate"
                    )

    # Write per-object attributes & splice materials.
    _write_object_scratch_props(obj, cfg)
    spliced_names = []
    for idx, sl in enumerate(obj.material_slots):
        mat = sl.material
        if mat is None:
            continue
        if single_user and mat.users > 1:
            mat = mat.copy()
            obj.material_slots[idx].material = mat
        ok, detail = splice_scratches_shader(
            mat, cfg, resolved_surface=resolved_surface, image_obj=image_obj, image_info=image_info,
        )
        if not ok:
            return None, f"{detail}: material '{mat.name}' on '{obj.name}'"
        spliced_names.append(mat.name)

    meta = {
        "preset": cfg["preset"],
        "pattern": cfg["pattern"],
        "source": cfg["source"],
        "surface_requested": req_surface,
        "surface_resolved": resolved_surface,
        "coordinates": cfg["coordinates"],
        "uv_map": cfg.get("uv_map"),
        "rotate_90": cfg["rotate_90"],
        "wrap_hazard": bool((image_info or {}).get("wrap_hazard", False)),
        "image_info": image_info,
        "spliced_materials": spliced_names,
    }
    obj[SCRATCH_META_PROP] = json.dumps(meta, sort_keys=True)
    obj.update_tag(refresh={"OBJECT"})

    report = inspect_object_scratches(obj, context=context)
    return {
        "object": obj.name,
        "materials": spliced_names,
        "scratches": report,
        "warnings": report["warnings"],
        "recommended_fixes": report["recommended_fixes"],
    }, None


def remove_scratches_from_object(obj) -> dict:
    """Remove scratches independently from ``obj`` and unsplice materials no longer used by scratched objects."""
    w = getattr(obj, "angelo_weathering", None)
    if w is not None:
        w.scratch_amount = 0.0
        w.scratch_preset = ""
    if SCRATCH_META_PROP in obj:
        del obj[SCRATCH_META_PROP]

    unspliced = []
    for sl in obj.material_slots:
        mat = sl.material
        if mat is None or SCRATCH_SPLICE_PROP not in mat:
            continue
        other_active = any(
            o != obj and (SCRATCH_META_PROP in o or float(getattr(getattr(o, "angelo_weathering", None), "scratch_amount", 0.0)) > 1e-5)
            for o in _shared_material_users(mat)
        )
        if not other_active and remove_scratches_shader(mat):
            unspliced.append(mat.name)
    obj.update_tag(refresh={"OBJECT"})
    return {
        "object": obj.name,
        "unspliced_scratch_materials": unspliced,
    }


__all__ = (
    "SCRATCH_GROUP_PREFIX",
    "SCRATCH_META_PROP",
    "SCRATCH_NODE_NAME",
    "SCRATCH_SPLICE_PROP",
    "apply_scratches_to_object",
    "detect_active_viewport_engine",
    "inspect_object_scratches",
    "native_scratches_node_available",
    "remove_scratches_from_object",
    "remove_scratches_shader",
    "splice_scratches_shader",
)
