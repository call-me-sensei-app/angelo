# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: MIT
"""Clean-room Unreal Engine 5 Material Graph / HLSL Custom Expression & Python Recipe Emitter (NO_NUMPY_OK).

Avoids unsafe f-string interpolation: all identifiers pass ``sanitize_identifier`` and all string literals
pass ``json.dumps``. Applies UE5 left-handed centimeter coordinate transform (``* 0.01`` frequency, Y flip),
DirectX ``-Y`` green-channel normal convention, ORM channel packing metadata, and sRGB OFF for data maps.
"""

from __future__ import annotations

import json
import math

from .studios._shared.fingerprint import sanitize_identifier


def _finite_float(val, default: float = 0.0) -> float:
    try:
        f = float(val)
        return f if math.isfinite(f) else float(default)
    except (TypeError, ValueError):
        return float(default)


def _finite_rgb(val, default=(0.8, 0.8, 0.8)):
    if isinstance(val, (list, tuple)) and len(val) >= 3:
        return [
            _finite_float(val[0], default[0]),
            _finite_float(val[1], default[1]),
            _finite_float(val[2], default[2]),
        ]
    return [float(default[0]), float(default[1]), float(default[2])]


_UE5_HLSL_NOISE = """// SPDX-License-Identifier: MIT
float3 AngeloUE_Hash3(float3 p) {
    p = frac(p * float3(0.1031, 0.1030, 0.0973));
    p += dot(p, p.yxz + 33.33);
    return frac((p.xxy + p.yxx) * p.zyx);
}
float AngeloUE_Noise3(float3 p_cm) {
    // Convert Unreal cm left-handed -> Blender meter right-handed
    float3 p = float3(p_cm.x, -p_cm.y, p_cm.z) * 0.01;
    float3 i = floor(p);
    float3 f = frac(p);
    float3 u = f * f * (3.0 - 2.0 * f);
    float n000 = AngeloUE_Hash3(i + float3(0,0,0)).x;
    float n100 = AngeloUE_Hash3(i + float3(1,0,0)).x;
    float n010 = AngeloUE_Hash3(i + float3(0,1,0)).x;
    float n110 = AngeloUE_Hash3(i + float3(1,1,0)).x;
    float n001 = AngeloUE_Hash3(i + float3(0,0,1)).x;
    float n101 = AngeloUE_Hash3(i + float3(1,0,1)).x;
    float n011 = AngeloUE_Hash3(i + float3(0,1,1)).x;
    float n111 = AngeloUE_Hash3(i + float3(1,1,1)).x;
    return lerp(
        lerp(lerp(n000, n100, u.x), lerp(n010, n110, u.x), u.y),
        lerp(lerp(n001, n101, u.x), lerp(n011, n111, u.x), u.y),
        u.z);
}
"""

_TARGET_FRAMES = {
    "UE5": {"coordinate_space": "LEFT_HANDED_CM", "handedness": "LEFT", "up_axis": "Z", "unit": "cm", "normal_convention": "DIRECTX_NEG_Y", "channel_packing": "ORM"},
    "UNITY_URP": {"coordinate_space": "LEFT_HANDED_M", "handedness": "LEFT", "up_axis": "Y", "unit": "m", "normal_convention": "OPENGL_POS_Y", "channel_packing": "METALLIC_SMOOTHNESS"},
    "UNITY_HDRP": {"coordinate_space": "LEFT_HANDED_M", "handedness": "LEFT", "up_axis": "Y", "unit": "m", "normal_convention": "OPENGL_POS_Y", "channel_packing": "MASKMAP"},
    "GODOT": {"coordinate_space": "RIGHT_HANDED_M", "handedness": "RIGHT", "up_axis": "Y", "unit": "m", "normal_convention": "OPENGL_POS_Y", "channel_packing": "ORM"},
    "THREE_TSL": {"coordinate_space": "RIGHT_HANDED_M", "handedness": "RIGHT", "up_axis": "Y", "unit": "m", "normal_convention": "OPENGL_POS_Y", "channel_packing": "ORM"},
}


def classify_ir_for_target(ir: dict, target: str = "UE5") -> dict:
    """Classify every material socket into ``NATIVE | APPROX | BAKED | UNSUPPORTED`` with coordinate-space audit."""
    tgt = str(target or "UE5").upper()
    nodes = ir.get("nodes") or {}
    links = ir.get("links") or ()
    sock_fid = ir.get("socket_fidelity") or {}
    classes = {}
    bake_needed = []
    # Only flag uses_generated if a TEX_COORD node feeds a non-UV output (Generated/Object/Normal/Window/Reflection)
    tex_coord_ids = {nid for nid, n in nodes.items() if isinstance(n, dict) and n.get("type") == "TEX_COORD"}
    if tex_coord_ids and links:
        uses_generated = any(
            isinstance(lk, dict) and lk.get("from_node") in tex_coord_ids and str(lk.get("from_socket", "")).upper() != "UV"
            for lk in links
        )
    else:
        uses_generated = bool(tex_coord_ids)
    uses_proc_noise = any(
        isinstance(n, dict) and n.get("type") in {"TEX_NOISE", "TEX_VORONOI", "TEX_WAVE", "TEX_MUSGRAVE"}
        for n in nodes.values()
    )

    uses_weathering_group = any(
        isinstance(n, dict)
        and n.get("type") == "GROUP"
        and str((n.get("props") or {}).get("group_name") or "").startswith("Angelo_Weathering_Shader")
        for n in nodes.values()
    )

    for sock, raw_cls in sorted(sock_fid.items()):
        rc = str(raw_cls or "native").lower()
        if uses_weathering_group and sock in {"base_color", "roughness", "metallic", "normal", "alpha"}:
            classes[sock] = "BAKED"
            bake_needed.append(sock)
            continue
        if rc == "native":
            classes[sock] = "NATIVE"
        elif rc == "compiled":
            if uses_generated:
                classes[sock] = "BAKED"
                bake_needed.append(sock)
            elif uses_proc_noise:
                classes[sock] = "APPROX"
            else:
                classes[sock] = "NATIVE"
        elif rc == "baked":
            classes[sock] = "BAKED"
            bake_needed.append(sock)
        elif rc == "approx":
            classes[sock] = "APPROX"
        else:
            classes[sock] = "UNSUPPORTED"
            bake_needed.append(sock)

    frame = _TARGET_FRAMES.get(tgt, _TARGET_FRAMES["GODOT"])
    return {
        "target": tgt,
        **frame,
        "socket_classes": classes,
        "bake_needed": sorted(set(bake_needed)),
        "uses_generated_coords": uses_generated,
        "grey_risk": 0 if not bake_needed else len(set(bake_needed)),
    }


def emit_unreal_material_payload(ir: dict, *, baked_maps: dict | None = None, classification: dict | None = None) -> dict:
    """Emit MIT-licensed UE5 `.ush`/Custom-node HLSL expression + executable UE5 Editor Python import recipe."""
    mat_name = str(ir.get("name") or "Material")
    safe_name = sanitize_identifier(mat_name, prefix="M_")
    params = ir.get("parameters") or {}
    bc = _finite_rgb(params.get("base_color"), (0.8, 0.8, 0.8))
    rough = _finite_float(params.get("roughness"), 0.5)
    metal = _finite_float(params.get("metallic"), 0.0)
    spec = _finite_float(params.get("specular_ior_level"), 0.5)
    em_col = _finite_rgb(params.get("emission_color"), (0.0, 0.0, 0.0))
    em_str = _finite_float(params.get("emission_strength"), 0.0)
    coat = _finite_float(params.get("coat_weight"), 0.0)
    cls_info = classification if classification is not None else classify_ir_for_target(ir, "UE5")

    node_types = {str(nd.get("type", "")).upper() for nd in (ir.get("nodes") or {}).values() if isinstance(nd, dict)}
    has_proc_noise = bool(node_types & {"TEX_NOISE", "TEX_VORONOI", "TEX_MUSGRAVE", "TEX_WAVE"})
    # AngeloUE_Noise3 already scales cm -> m (* 0.01) internally; pass raw WorldPosCm!
    noise_line = "    float procN = AngeloUE_Noise3(WorldPosCm);\n" if has_proc_noise else ""
    rgh_expr = f"saturate({rough:.5f} * (0.65 + 0.7 * procN))" if has_proc_noise else f"{rough:.5f}"

    hlsl = (
        f"{_UE5_HLSL_NOISE}\n"
        f"// Material: {safe_name} (UE5 Left-Handed cm, DirectX -Y Normals)\n"
        f"void AngeloEval_{safe_name}(\n"
        f"    float3 WorldPosCm, float2 UV0,\n"
        f"    out float3 OutBaseColor, out float OutMetallic, out float OutRoughness, out float3 OutEmissive)\n"
        f"{{\n"
        f"{noise_line}"
        f"    OutBaseColor = float3({bc[0]:.5f}, {bc[1]:.5f}, {bc[2]:.5f});\n"
        f"    OutMetallic = {metal:.5f};\n"
        f"    OutRoughness = {rgh_expr};\n"
        f"    OutEmissive = float3({em_col[0] * em_str:.5f}, {em_col[1] * em_str:.5f}, {em_col[2] * em_str:.5f});\n"
        f"}}\n"
    )
    # Direct UE5 Custom Material Expression node body (inputs: WorldPosCm, UV0; additional outputs: OutMetallic, OutRoughness, OutEmissive)
    custom_body = (
        f"// Include {safe_name}_UE5.ush in Custom node Include File Paths\n"
        f"float3 OutBaseColor = float3({bc[0]:.5f}, {bc[1]:.5f}, {bc[2]:.5f});\n"
        f"AngeloEval_{safe_name}(WorldPosCm, UV0, OutBaseColor, OutMetallic, OutRoughness, OutEmissive);\n"
        f"return OutBaseColor;\n"
    )

    recipe_data = {
        "material_name": safe_name,
        "source_name": mat_name,
        "uid": ir.get("uid", ""),
        "topology_hash": ir.get("topology_hash", ""),
        "base_color_linear": [round(c, 5) for c in bc[:3]],
        "metallic": round(metal, 5),
        "roughness": round(rough, 5),
        "specular": round(spec, 5),
        "coat_weight": round(coat, 5),
        "emission_linear": [round(c * em_str, 5) for c in em_col[:3]],
        "normal_flip_green": True,
        "textures": {k: {"path": str(v), "srgb": k == "base_color"} for k, v in (baked_maps or {}).items()},
    }

    # Strictly JSON-serialized data + set_editor_property() + idempotent load/create + save + __main__ entrypoint!
    ue_py = (
        "# SPDX-License-Identifier: MIT\n"
        "# Auto-generated by Angelo v4.0.0 Unreal Material Translator (never executed inside Angelo).\n"
        "import json\n"
        "import unreal\n\n"
        f"RECIPE = json.loads({json.dumps(json.dumps(recipe_data, sort_keys=True))})\n\n"
        "def build_material(package_path='/Game/AngeloMaterials'):\n"
        "    eal = unreal.EditorAssetLibrary\n"
        "    asset_path = f\"{package_path.rstrip('/')}/{RECIPE['material_name']}\"\n"
        "    if eal.does_asset_exist(asset_path):\n"
        "        mat = eal.load_asset(asset_path)\n"
        "    else:\n"
        "        asset_tools = unreal.AssetToolsHelpers.get_asset_tools()\n"
        "        mat = asset_tools.create_asset(RECIPE['material_name'], package_path, unreal.Material, unreal.MaterialFactoryNew())\n"
        "    if mat is None:\n"
        "        raise RuntimeError(f'Failed to load or create Unreal Material at {asset_path}')\n"
        "    mel = unreal.MaterialEditingLibrary\n"
        "    mel.delete_all_material_expressions(mat)\n"
        "    bc = mel.create_material_expression(mat, unreal.MaterialExpressionConstant3Vector, -360, -120)\n"
        "    r, g, b = RECIPE['base_color_linear']\n"
        "    bc.set_editor_property('constant', unreal.LinearColor(float(r), float(g), float(b), 1.0))\n"
        "    mel.connect_material_property(bc, '', unreal.MaterialProperty.MP_BASE_COLOR)\n"
        "    met = mel.create_material_expression(mat, unreal.MaterialExpressionConstant, -360, 40)\n"
        "    met.set_editor_property('r', float(RECIPE['metallic']))\n"
        "    mel.connect_material_property(met, '', unreal.MaterialProperty.MP_METALLIC)\n"
        "    rgh = mel.create_material_expression(mat, unreal.MaterialExpressionConstant, -360, 140)\n"
        "    rgh.set_editor_property('r', float(RECIPE['roughness']))\n"
        "    mel.connect_material_property(rgh, '', unreal.MaterialProperty.MP_ROUGHNESS)\n"
        "    spec = mel.create_material_expression(mat, unreal.MaterialExpressionConstant, -360, 220)\n"
        "    spec.set_editor_property('r', float(RECIPE.get('specular', 0.5)))\n"
        "    mel.connect_material_property(spec, '', unreal.MaterialProperty.MP_SPECULAR)\n"
        "    coat_w = float(RECIPE.get('coat_weight', 0.0))\n"
        "    if coat_w > 1e-5:\n"
        "        mat.set_editor_property('shading_model', unreal.MaterialShadingModel.MSM_CLEAR_COAT)\n"
        "        cc = mel.create_material_expression(mat, unreal.MaterialExpressionConstant, -360, 380)\n"
        "        cc.set_editor_property('r', coat_w)\n"
        "        mel.connect_material_property(cc, '', unreal.MaterialProperty.MP_CUSTOM_DATA_0)\n"
        "    em_rgb = RECIPE.get('emission_linear') or [0.0, 0.0, 0.0]\n"
        "    if max(em_rgb) > 1e-5:\n"
        "        em = mel.create_material_expression(mat, unreal.MaterialExpressionConstant3Vector, -360, 300)\n"
        "        em.set_editor_property('constant', unreal.LinearColor(float(em_rgb[0]), float(em_rgb[1]), float(em_rgb[2]), 1.0))\n"
        "        mel.connect_material_property(em, '', unreal.MaterialProperty.MP_EMISSIVE_COLOR)\n"
        "    y_off = -120\n"
        "    for sock_k, tex_info in sorted((RECIPE.get('textures') or {}).items()):\n"
        "        tx = mel.create_material_expression(mat, unreal.MaterialExpressionTextureSampleParameter2D, -680, y_off)\n"
        "        y_off += 180\n"
        "        tx.set_editor_property('parameter_name', f'Angelo_{sock_k}')\n"
        "        if sock_k == 'normal':\n"
        "            tx.set_editor_property('sampler_type', unreal.MaterialSamplerType.SAMPLERTYPE_NORMAL)\n"
        "            mel.connect_material_property(tx, 'RGB', unreal.MaterialProperty.MP_NORMAL)\n"
        "        elif sock_k == 'base_color':\n"
        "            tx.set_editor_property('sampler_type', unreal.MaterialSamplerType.SAMPLERTYPE_COLOR)\n"
        "            mel.connect_material_property(tx, 'RGB', unreal.MaterialProperty.MP_BASE_COLOR)\n"
        "        elif sock_k == 'roughness':\n"
        "            tx.set_editor_property('sampler_type', unreal.MaterialSamplerType.SAMPLERTYPE_LINEAR_COLOR)\n"
        "            mel.connect_material_property(tx, 'R', unreal.MaterialProperty.MP_ROUGHNESS)\n"
        "        elif sock_k == 'metallic':\n"
        "            tx.set_editor_property('sampler_type', unreal.MaterialSamplerType.SAMPLERTYPE_LINEAR_COLOR)\n"
        "            mel.connect_material_property(tx, 'R', unreal.MaterialProperty.MP_METALLIC)\n"
        "        elif sock_k == 'emission_color':\n"
        "            tx.set_editor_property('sampler_type', unreal.MaterialSamplerType.SAMPLERTYPE_LINEAR_COLOR)\n"
        "            mel.connect_material_property(tx, 'RGB', unreal.MaterialProperty.MP_EMISSIVE_COLOR)\n"
        "    mel.recompile_material(mat)\n"
        "    eal.save_loaded_asset(mat)\n"
        "    return mat\n\n"
        "if __name__ == '__main__':\n"
        "    build_material()\n"
    )

    return {
        "language": "ue5_hlsl_py",
        "material_uid": ir.get("uid", ""),
        "material_name": mat_name,
        "safe_name": safe_name,
        "topology_hash": ir.get("topology_hash", ""),
        "code": hlsl,
        "custom_node_body": custom_body,
        "ue5_python_recipe": ue_py,
        "recipe_json": recipe_data,
        "classification": cls_info,
    }


__all__ = (
    "classify_ir_for_target",
    "emit_unreal_material_payload",
)
