# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""MIT-licensed VAT vertex shaders for Unreal/Unity HLSL, Godot 4 GDShader, and Three.js/WebGPU GLSL (NO_NUMPY_OK)."""

UNREAL_UNITY_VAT_HLSL = """// SPDX-License-Identifier: MIT
// Angelo v4.0.0 Vertex Animation Texture (VAT) Decoder — Unreal Engine 5 / Unity HLSL
float3 AngeloDecodeVATPosition(Texture2D vatPosTex, SamplerState samp, float2 vatUV, float frameNorm, float3 boundsMin, float3 boundsMax) {
    float2 uv = float2(vatUV.x, frac(frameNorm));
    float3 enc = vatPosTex.SampleLevel(samp, uv, 0).xyz;
    return lerp(boundsMin, boundsMax, enc);
}
float3 AngeloApplyVATPosition(float3 restPos, float3 decodedPos, bool isAbsoluteMode) {
    return isAbsoluteMode ? decodedPos : (restPos + decodedPos);
}
float3 AngeloDecodeVATNormal(Texture2D vatNrmTex, SamplerState samp, float2 vatUV, float frameNorm) {
    float2 uv = float2(vatUV.x, frac(frameNorm));
    return normalize(vatNrmTex.SampleLevel(samp, uv, 0).xyz * 2.0 - 1.0);
}
"""

GODOT4_VAT_GDSHADER = """// SPDX-License-Identifier: MIT
// Angelo v4.0.0 Vertex Animation Texture (VAT) Shader — Godot 4
shader_type spatial;
uniform sampler2D vat_pos_tex : filter_nearest, repeat_disable;
uniform sampler2D vat_nrm_tex : filter_nearest, repeat_disable;
uniform vec3 bounds_min = vec3(-1.0);
uniform vec3 bounds_max = vec3(1.0);
uniform float fps = 24.0;
uniform float frame_count = 24.0;
uniform bool vat_absolute = false;
void vertex() {
    float t = fract((TIME * fps) / max(1.0, frame_count));
    vec2 uv = vec2(UV2.x, t);
    vec3 enc = textureLod(vat_pos_tex, uv, 0.0).rgb;
    vec3 decoded = mix(bounds_min, bounds_max, enc);
    VERTEX = vat_absolute ? decoded : (VERTEX + decoded);
    NORMAL = normalize(textureLod(vat_nrm_tex, uv, 0.0).rgb * 2.0 - 1.0);
}
"""

THREEJS_VAT_GLSL = """// SPDX-License-Identifier: MIT
// Angelo v4.0.0 Vertex Animation Texture (VAT) Vertex Snippet — Three.js / WebGPU GLSL
uniform sampler2D uVatPos;
uniform sampler2D uVatNrm;
uniform vec3 uBoundsMin;
uniform vec3 uBoundsMax;
uniform float uFrameNorm;
uniform bool uVatAbsolute;
attribute vec2 uv2;
vec3 angeloVatDecoded() {
    vec3 enc = texture2D(uVatPos, vec2(uv2.x, fract(uFrameNorm))).rgb;
    return mix(uBoundsMin, uBoundsMax, enc);
}
vec3 angeloVatPosition(vec3 restPos) {
    vec3 d = angeloVatDecoded();
    return uVatAbsolute ? d : (restPos + d);
}
vec3 angeloVatOffset() {
    return angeloVatDecoded();
}
vec3 angeloVatNormal() {
    return normalize(texture2D(uVatNrm, vec2(uv2.x, fract(uFrameNorm))).rgb * 2.0 - 1.0);
}
"""


def build_engine_import_descriptors(asset_name, vat_manifest, flipbook_manifest=None):
    """Auto-configured engine import descriptors (point-filtered linear non-sRGB VAT settings)."""
    return {
        "UNREAL": {
            "schema": "angelo_livelink_v2_unreal",
            "asset": asset_name,
            "mesh_import": {"bGenerateLightmapUVs": False, "bRecomputeNormals": False, "bUseFullPrecisionUVs": True},
            "vat_textures": {"CompressionSettings": "TC_VectorDisplacementmap", "SRGB": False, "Filter": "TF_Nearest", "MipGenSettings": "TMGS_NoMipmaps"},
            "shader_file": "angelo_vat_decode.hlsl",
            "vat": vat_manifest,
            "flipbook": flipbook_manifest,
        },
        "UNITY": {
            "schema": "angelo_livelink_v2_unity",
            "asset": asset_name,
            "mesh_import": {"importNormals": "Import", "keepQuads": False, "meshCompression": "Off"},
            "vat_textures": {"sRGBTexture": False, "mipmapEnabled": False, "filterMode": "Point", "textureCompression": "Uncompressed", "npotScale": "None"},
            "shader_file": "angelo_vat_decode.hlsl",
            "vat": vat_manifest,
            "flipbook": flipbook_manifest,
        },
        "GODOT": {
            "schema": "angelo_livelink_v2_godot4",
            "asset": asset_name,
            "vat_textures": {"compress/mode": 0, "mipmaps/generate": False, "roughness/mode": 0, "process/hdr_as_srgb": False},
            "shader_file": "angelo_vat.gdshader",
            "vat": vat_manifest,
            "flipbook": flipbook_manifest,
        },
        "THREEJS": {
            "schema": "angelo_livelink_v2_threejs",
            "asset": asset_name,
            "vat_textures": {"colorSpace": "NoColorSpace", "minFilter": "NearestFilter", "magFilter": "NearestFilter", "generateMipmaps": False},
            "shader_file": "angelo_vat.glsl",
            "vat": vat_manifest,
            "flipbook": flipbook_manifest,
        },
    }
