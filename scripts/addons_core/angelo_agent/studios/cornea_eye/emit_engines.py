# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: MIT
"""Clean-room MIT runtime cornea eye emitters for Godot 4, Unreal Engine 5 & Three.js TSL (NO_NUMPY_OK)."""

from __future__ import annotations

import json

from .emitters import _f, _rgb, _rgb_srgb, _shader_constants


def emit_godot4(params: dict, tier: str = "DESKTOP") -> dict:
    """Emit MIT Godot 4 ``.gdshader`` (glTF V-flip safe, exact vesica SDF, Cook-Torrance GGX, custom ``light()``)."""
    c = _shader_constants(params)
    mobile = str(tier).upper() == "MOBILE"
    bowl_glsl = (
        "    float tau = clamp(h / max(-ta, 1e-4), 0.0, tau_max);\n"
        if mobile
        else (
            "    float inv_r2 = 1.0 / max(limbus_radius * limbus_radius, 1e-8);\n"
            "    float A = bowl_depth * dot(ts, ts) * inv_r2;\n"
            "    float Bq = -ta + 2.0 * bowl_depth * dot(s, ts) * inv_r2;\n"
            "    float Cp = max(0.0, h + bowl_depth * max(0.0, 1.0 - dot(s, s) * inv_r2));\n"
            "    float disc = sqrt(max(0.0, Bq * Bq + 4.0 * A * Cp));\n"
            "    float tau_pos = 2.0 * Cp / max(Bq + disc, 1e-5);\n"
            "    float tau_neg = (A > 1e-9) ? ((-Bq + disc) / (2.0 * A)) : ((Cp > 1e-9) ? tau_max : 0.0);\n"
            "    float tau = clamp((Bq >= 0.0) ? tau_pos : tau_neg, 0.0, tau_max);\n"
        )
    )
    stroma_glsl = (
        "    float fib = 0.5 + 0.5 * sin(24.0 * (dir.x * 0.866 - dir.y * 0.5) + 18.0 * (dir.x * 0.5 + dir.y * 0.866));\n"
        "    float coll = 0.0;\n"
        if mobile
        else (
            "    float f1 = sin(19.0 * dir.x + 23.0 * dir.y + q * 3.0);\n"
            "    float f2 = sin(41.0 * (dir.x * 0.8 - dir.y * 0.6) - 37.0 * (dir.x * 0.6 + dir.y * 0.8) + q * 5.0);\n"
            "    float f3 = sin(67.0 * dir.x * dir.y + 31.0 * (dir.x * dir.x - dir.y * dir.y));\n"
            "    float fib = clamp(0.5 + 0.24 * f1 + 0.16 * f2 + 0.12 * f3, 0.0, 1.0);\n"
            "    float qc = 0.32 + 0.05 * sin(7.0 * dir.x - 5.0 * dir.y);\n"
            "    float coll = 1.0 - smoothstep(0.0, 0.12, abs(q - qc));\n"
        )
    )
    code = (
        "// SPDX-License-Identifier: MIT\n"
        f"// Angelo v4.0.0 Cornea Eye Shader — Godot 4 ({tier}, view-space fragment + custom light())\n"
        "// Requires UV = AngeloEye planar-polar UV, UV2 = packed [0,1] AngeloEyeGaze, exported MikkTSpace tangents.\n"
        "shader_type spatial;\n"
        "render_mode cull_back, depth_draw_opaque;\n\n"
        "uniform sampler2D iris_tex : source_color, hint_default_white;\n"
        "uniform float iris_tex_weight : hint_range(0.0, 1.0) = 0.0;\n"
        "uniform bool flip_gltf_v = true;\n"
        f"uniform float cornea_ior : hint_range(1.0, 1.6) = {_f(c['ior'])};\n"
        f"uniform float limbus_radius = {_f(c['r_l'])};\n"
        f"uniform float cornea_radius = {_f(c['r_c'])};\n"
        f"uniform float cornea_center_a = {_f(c['a_cc'])};\n"
        f"uniform float iris_plane_a = {_f(c['a_i'])};\n"
        f"uniform float bowl_depth = {_f(c['bowl_depth'])};\n"
        f"uniform float bowl_curvature : hint_range(0.0, 1.5) = {_f(c['bowl_curvature'])};\n"
        f"uniform float tau_max = {_f(c['tau_max'])};\n"
        f"uniform float pupil_a : hint_range(0.01, 0.92) = {_f(c['pupil_a'])};\n"
        f"uniform float pupil_b : hint_range(0.01, 0.92) = {_f(c['pupil_b'])};\n"
        f"uniform int pupil_shape = {c['pupil_shape_id']};\n"
        f"uniform float pupil_softness : hint_range(0.002, 0.12) = {_f(c['pupil_softness'])};\n"
        f"uniform float pupil_ref : hint_range(0.05, 0.75) = {_f(c['pupil_ref'])};\n"
        f"uniform float caustic_strength : hint_range(0.0, 4.0) = {_f(c['caustic_strength'])};\n"
        f"uniform float eyeshine_strength : hint_range(0.0, 4.0) = {_f(c['eyeshine_strength'])};\n"
        f"uniform float eyeshine_roughness : hint_range(0.04, 0.65) = {_f(c['eyeshine_roughness'])};\n"
        f"uniform float cornea_roughness : hint_range(0.005, 0.25) = {_f(c['cornea_roughness'])};\n"
        f"uniform float sclera_redness : hint_range(0.0, 1.0) = {_f(c['sclera_redness'])};\n"
        f"uniform vec3 iris_inner : source_color = vec3({_rgb_srgb(c['iris_inner'])});\n"
        f"uniform vec3 iris_outer : source_color = vec3({_rgb_srgb(c['iris_outer'])});\n"
        f"uniform vec3 limbal_color : source_color = vec3({_rgb_srgb(c['limbal_color'])});\n"
        f"uniform vec3 tapetum_color : source_color = vec3({_rgb_srgb(c['tapetum_color'])});\n"
        f"uniform vec3 sclera_color : source_color = vec3({_rgb_srgb(c['sclera_color'])});\n\n"
        "varying vec3 v_n_eff;\n"
        "varying vec3 v_base_col;\n"
        "varying vec4 v_eye_masks;\n\n"
        "float angelo_pupil_radius(vec2 dir, float a, float b, int sh) {\n"
        "    if (sh == 0 || abs(b - a) < 1e-5) { return b; }\n"
        "    vec2 d = (sh == 2) ? vec2(abs(dir.y), abs(dir.x)) : abs(dir);\n"
        "    float aa = clamp(a, max(1e-3 * b, 1e-5), b);\n"
        "    float cc = (b * b - aa * aa) / (2.0 * aa);\n"
        "    float rp = cc + aa;\n"
        "    float rad = sqrt(max(0.0, rp * rp - (cc * d.y) * (cc * d.y)));\n"
        "    return (2.0 * cc * aa + aa * aa) / max(rad + cc * d.x, 1e-5);\n"
        "}\n"
        "float angelo_vesica_sdf(vec2 sn, float a, float b, int sh) {\n"
        "    float rho = length(sn);\n"
        "    if (sh == 0 || abs(b - a) < 1e-5) { return rho - b; }\n"
        "    vec2 p = (sh == 2) ? vec2(abs(sn.y), abs(sn.x)) : abs(sn);\n"
        "    float aa = clamp(a, max(1e-3 * b, 1e-5), b);\n"
        "    float cc = (b * b - aa * aa) / (2.0 * aa);\n"
        "    float rp = cc + aa;\n"
        "    float dist = length(vec2(p.x + cc, p.y));\n"
        "    return (p.x * p.x + p.y * p.y + 2.0 * cc * p.x - b * b) / max(dist + rp, 1e-5);\n"
        "}\n\n"
        "void fragment() {\n"
        "    vec3 N = normalize(NORMAL);\n"
        "    vec3 T = normalize(TANGENT);\n"
        "    vec3 B = normalize(BINORMAL);\n"
        "    vec3 V = normalize(VIEW);\n"
        "    vec3 Np = normalize(N + V * max(0.0, 0.02 - dot(N, V)));\n"
        "    vec3 t = refract(-V, Np, 1.0 / clamp(cornea_ior, 1.0, 1.6));\n"
        "    vec2 gxy = clamp(vec2(UV2.x * 2.0 - 1.0, flip_gltf_v ? (1.0 - UV2.y * 2.0) : (UV2.y * 2.0 - 1.0)), -0.998, 0.998);\n"
        "    float g2 = min(dot(gxy, gxy), 0.998);\n"
        "    vec3 F = normalize(gxy.x * T + gxy.y * B + sqrt(max(0.0, 1.0 - g2)) * N);\n"
        "    vec3 Eu = normalize(T - F * dot(F, T));\n"
        "    vec3 fxe = cross(F, Eu);\n"
        "    vec3 Ev = normalize((dot(B, fxe) < 0.0 ? -1.0 : 1.0) * fxe);\n"
        f"    vec2 uv_gl = vec2(UV.x, flip_gltf_v ? (1.0 - UV.y) : UV.y);\n"
        f"    vec2 s = (uv_gl - 0.5) * (limbus_radius / {_f(c['uv_limbus_r'])});\n"
        "    float front_m = step(-0.05, dot(N, F)) * step(length(s), limbus_radius * 1.16);\n"
        "    float h = max(0.0, cornea_center_a + sqrt(max(0.0, cornea_radius * cornea_radius - dot(s, s))) - iris_plane_a);\n"
        "    float ta = dot(t, F);\n"
        "    vec2 ts = vec2(dot(t, Eu), dot(t, Ev));\n"
        + bowl_glsl +
        "    vec2 s_hit = s + tau * ts;\n"
        "    float hit_len = length(s_hit);\n"
        "    float rho = mix(2.0, hit_len / max(limbus_radius, 1e-5), front_m);\n"
        "    vec2 dir = (hit_len > 1e-6) ? (s_hit / hit_len) : vec2(1.0, 0.0);\n"
        "    float r_p = angelo_pupil_radius(dir, pupil_a, pupil_b, pupil_shape);\n"
        "    float q = clamp((rho - r_p) / max(1.0 - r_p, 1e-4), 0.0, 1.0);\n"
        "    float rho_tex = pupil_ref + q * (1.0 - pupil_ref);\n"
        "    vec2 iris_uv = vec2(0.5 + 0.5 * dir.x * rho_tex, flip_gltf_v ? (0.5 - 0.5 * dir.y * rho_tex) : (0.5 + 0.5 * dir.y * rho_tex));\n"
        "    float sdf = mix(1.0, angelo_vesica_sdf(s_hit / max(limbus_radius, 1e-5), pupil_a, pupil_b, pupil_shape), front_m);\n"
        "    float p_soft = min(max(pupil_softness, 0.002), max(pupil_a * 0.32, 0.002));\n"
        "    float pupil_m = 1.0 - smoothstep(-p_soft, p_soft, sdf);\n"
        "    float sclera_m = smoothstep(0.96, 1.06, rho);\n"
        "    float f0 = pow((cornea_ior - 1.0) / (cornea_ior + 1.0), 2.0);\n"
        "    float fresnel = f0 + (1.0 - f0) * pow(1.0 - clamp(dot(Np, V), 0.0, 1.0), 5.0);\n"
        "    float k_scale = (bowl_curvature / max(cornea_ior, 1.0)) / max(limbus_radius, 1e-5);\n"
        "    vec3 n_eff = normalize(F - (k_scale * s_hit.x) * Eu - (k_scale * s_hit.y) * Ev);\n"
        + stroma_glsl +
        "    vec3 proc_iris = mix(iris_inner, iris_outer, clamp(q * 0.72 + (fib - 0.5) * 0.55, 0.0, 1.0));\n"
        "    proc_iris = mix(proc_iris, iris_inner, coll * 0.38);\n"
        "    float limbal = smoothstep(0.76, 0.99, rho) * (1.0 - sclera_m) * (1.0 - iris_tex_weight);\n"
        "    proc_iris = mix(proc_iris, limbal_color, limbal * 0.88);\n"
        "    vec3 tex_col = texture(iris_tex, iris_uv).rgb;\n"
        "    vec3 iris_col = mix(proc_iris, tex_col, iris_tex_weight) * mix(1.0, 0.004, pupil_m * mix(0.996, 0.92, iris_tex_weight));\n"
        "    vec3 sclera = mix(sclera_color, vec3(0.75, 0.20, 0.18), sclera_redness * smoothstep(1.15, 2.0, rho));\n"
        "    vec3 base_col = mix(iris_col, sclera, sclera_m);\n"
        "    v_n_eff = n_eff; v_base_col = base_col; v_eye_masks = vec4(pupil_m, sclera_m, fresnel, rho);\n"
        "    ALBEDO = base_col;\n"
        "    ROUGHNESS = cornea_roughness;\n"
        "    SPECULAR = 0.5;\n"
        "    CLEARCOAT = 1.0;\n"
        "    CLEARCOAT_ROUGHNESS = cornea_roughness;\n"
        "}\n\n"
        "void light() {\n"
        "    vec3 n_eff = normalize(v_n_eff);\n"
        "    float pupil_m = v_eye_masks.x, sclera_m = v_eye_masks.y, fresnel = v_eye_masks.z;\n"
        "    vec3 Nd = normalize(mix(n_eff, NORMAL, sclera_m));\n"
        "    float ndl = max(dot(Nd, LIGHT), 0.0);\n"
        "    float caustic = pow(max(dot(n_eff, LIGHT), 0.0), 4.0) * caustic_strength * (1.0 - pupil_m) * (1.0 - sclera_m);\n"
        "    float retro_p = mix(48.0, 6.0, clamp(eyeshine_roughness, 0.0, 1.0));\n"
        "    float retro_norm = (retro_p + 2.0) * 0.5;\n"
        "    float retro = pow(max(dot(LIGHT, VIEW), 0.0), retro_p) * retro_norm * eyeshine_strength * pupil_m * (1.0 - fresnel) * (1.0 - fresnel);\n"
        "    vec3 H = normalize(LIGHT + VIEW);\n"
        "    float a = max(cornea_roughness * cornea_roughness, 1e-4);\n"
        "    float a2 = a * a;\n"
        "    float ndh = max(dot(NORMAL, H), 0.0);\n"
        "    float nl_c = max(dot(NORMAL, LIGHT), 0.0);\n"
        "    float nv_c = max(dot(NORMAL, VIEW), 1e-4);\n"
        "    float d_den = ndh * ndh * (a2 - 1.0) + 1.0;\n"
        "    float D = a2 / max(PI * d_den * d_den, 1e-5);\n"
        "    float k_g = (a + 1.0) * (a + 1.0) * 0.125;\n"
        "    float G = (nv_c / (nv_c * (1.0 - k_g) + k_g)) * (nl_c / (nl_c * (1.0 - k_g) + k_g));\n"
        "    float coat_spec = (D * G * fresnel) / max(4.0 * nv_c, 1e-4);\n"
        "    vec3 lc = LIGHT_COLOR * ATTENUATION;\n"
        "    DIFFUSE_LIGHT += (lc / PI) * (v_base_col * (ndl + caustic) * (1.0 - fresnel));\n"
        "    SPECULAR_LIGHT += (lc / PI) * (tapetum_color * retro) + lc * vec3(coat_spec);\n"
        "}\n"
    )
    return {
        "target": "GODOT_4",
        "files": {"godot4/AngeloCorneaEye.gdshader": code},
        "notes": "Godot 4 spatial shader (glTF V-flip safe, exact vesica SDF, Cook-Torrance GGX, native clearcoat IBL & custom light()).",
    }


def emit_ue5(params: dict, tier: str = "DESKTOP") -> dict:
    """Emit MIT UE5 Eye Shading Model Custom HLSL + complete JSON-safe Editor Python Material builder."""
    c = _shader_constants(params)
    mobile = str(tier).upper() == "MOBILE"
    bowl_ue = (
        "float tau = clamp(h / max(-ta, 1e-4), 0.0, TauMaxM);\n"
        if mobile
        else (
            "float invR2 = 1.0 / max(LimbusRadiusM * LimbusRadiusM, 1e-8);\n"
            "float A = BowlDepthM * dot(ts, ts) * invR2;\n"
            "float Bq = -ta + 2.0 * BowlDepthM * dot(s, ts) * invR2;\n"
            "float Cp = max(0.0, h + BowlDepthM * max(0.0, 1.0 - dot(s, s) * invR2));\n"
            "float disc = sqrt(max(0.0, Bq * Bq + 4.0 * A * Cp));\n"
            "float tauPos = 2.0 * Cp / max(Bq + disc, 1e-5);\n"
            "float tauNeg = (A > 1e-9) ? ((-Bq + disc) / (2.0 * A)) : ((Cp > 1e-9) ? TauMaxM : 0.0);\n"
            "float tau = clamp((Bq >= 0.0) ? tauPos : tauNeg, 0.0, TauMaxM);\n"
        )
    )
    hlsl = (
        "// SPDX-License-Identifier: MIT\n"
        f"// Angelo v4.0.0 Cornea Eye Custom HLSL — Unreal Engine 5 Eye Shading Model ({tier})\n"
        "// DirectX top-down UV convention (V-flipped vs Blender); OutIrisNormal returned in Tangent Space.\n"
        "// Disable 'Generate Lightmap UVs' on static eye meshes so UV1 preserves AngeloEyeGaze.\n"
        "float3 N = normalize(WorldNormal);\n"
        "float3 T = normalize(WorldTangent);\n"
        "float3 B = normalize(WorldBitangent);\n"
        "float3 V = normalize(CameraVectorWS);\n"
        "float3 Np = normalize(N + V * max(0.0, 0.02 - dot(N, V)));\n"
        "float eta = 1.0 / clamp(CorneaIOR, 1.0, 1.6);\n"
        "float3 t = refract(-V, Np, eta);\n"
        "float2 gazeXY = clamp(float2(GazeUV1.x * 2.0 - 1.0, 1.0 - GazeUV1.y * 2.0), -0.998, 0.998);\n"
        "float g2 = min(dot(gazeXY, gazeXY), 0.998);\n"
        "float3 F = normalize(gazeXY.x * T + gazeXY.y * B + sqrt(max(0.0, 1.0 - g2)) * N);\n"
        "float3 Eu = normalize(T - F * dot(F, T));\n"
        "float3 fxe = cross(F, Eu);\n"
        "float3 Ev = normalize(((dot(B, fxe) < 0.0) ? -1.0 : 1.0) * fxe);\n"
        f"float2 s = float2(UV0.x - 0.5, 0.5 - UV0.y) * (LimbusRadiusM / {_f(c['uv_limbus_r'])});\n"
        "float frontMask = step(-0.05, dot(N, F)) * step(length(s), LimbusRadiusM * 1.16);\n"
        "float h = max(0.0, CorneaCenterAM + sqrt(max(0.0, CorneaRadiusM * CorneaRadiusM - dot(s, s))) - IrisPlaneAM);\n"
        "float ta = dot(t, F);\n"
        "float2 ts = float2(dot(t, Eu), dot(t, Ev));\n"
        + bowl_ue +
        "float2 sHit = s + tau * ts;\n"
        "float hitLen = length(sHit);\n"
        "float rho = lerp(2.0, hitLen / max(LimbusRadiusM, 1e-5), frontMask);\n"
        "float2 dir = (hitLen > 1e-6) ? (sHit / hitLen) : float2(1.0, 0.0);\n"
        "float aa = clamp(PupilA, max(1e-3 * PupilB, 1e-5), PupilB);\n"
        "float cc = (PupilB * PupilB - aa * aa) / (2.0 * aa);\n"
        "float rp = cc + aa;\n"
        "float2 dAbs = (PupilShape > 1.5) ? float2(abs(dir.y), abs(dir.x)) : abs(dir);\n"
        "float rPSlit = (2.0 * cc * aa + aa * aa) / max(sqrt(max(0.0, rp * rp - (cc * dAbs.y) * (cc * dAbs.y))) + cc * dAbs.x, 1e-5);\n"
        "float rP = (PupilShape < 0.5 || abs(PupilB - aa) < 1e-5) ? PupilB : rPSlit;\n"
        "float2 sNorm = sHit / max(LimbusRadiusM, 1e-5);\n"
        "float2 pAbs = (PupilShape > 1.5) ? float2(abs(sNorm.y), abs(sNorm.x)) : abs(sNorm);\n"
        "float sdfSlit = (pAbs.x * pAbs.x + pAbs.y * pAbs.y + 2.0 * cc * pAbs.x - PupilB * PupilB) / max(length(float2(pAbs.x + cc, pAbs.y)) + rp, 1e-5);\n"
        "float sdf = lerp(1.0, (PupilShape < 0.5 || abs(PupilB - aa) < 1e-5) ? (rho - PupilB) : sdfSlit, frontMask);\n"
        "float pSoft = min(max(PupilSoftness, 0.002), max(aa * 0.32, 0.002));\n"
        "OutPupilMask = 1.0 - smoothstep(-pSoft, pSoft, sdf);\n"
        "float q = saturate((rho - rP) / max(1.0 - rP, 1e-4));\n"
        "float rhoTex = PupilRef + q * (1.0 - PupilRef);\n"
        "float kScale = (BowlCurvature / max(CorneaIOR, 1.0)) / max(LimbusRadiusM, 1e-5);\n"
        "float3 nEffWS = normalize(F - (kScale * sHit.x) * Eu - (kScale * sHit.y) * Ev);\n"
        "OutIrisNormal = normalize(float3(dot(nEffWS, T), dot(nEffWS, B), dot(nEffWS, N)));\n"
        "OutIrisMask = 1.0 - smoothstep(0.96, 1.06, rho);\n"
        "OutIrisDistance = saturate(rho);\n"
        "float2 OutIrisUV = float2(0.5 + 0.5 * dir.x * rhoTex, 0.5 - 0.5 * dir.y * rhoTex);\n"
        "float retroP = lerp(48.0, 6.0, saturate(EyeshineRoughness));\n"
        "float retroNorm = (retroP + 2.0) * 0.15915494;\n"
        "float f0 = pow((CorneaIOR - 1.0) / (CorneaIOR + 1.0), 2.0);\n"
        "float fres = f0 + (1.0 - f0) * pow(1.0 - saturate(dot(Np, V)), 5.0);\n"
        "OutKeyLightRetro = pow(saturate(dot(normalize(KeyLightDirWS), V)), retroP) * retroNorm * EyeshineStrength * OutPupilMask * (1.0 - fres) * (1.0 - fres);\n"
        "return OutIrisUV;\n"
    )
    recipe = {
        "shading_model": "MSM_Eye",
        "tier": tier,
        "scalar_parameters": {
            "CorneaIOR": c["ior"],
            "LimbusRadiusM": c["r_l"],
            "CorneaRadiusM": c["r_c"],
            "CorneaCenterAM": c["a_cc"],
            "IrisPlaneAM": c["a_i"],
            "BowlDepthM": c["bowl_depth"],
            "BowlCurvature": c["bowl_curvature"],
            "TauMaxM": c["tau_max"],
            "PupilA": c["pupil_a"],
            "PupilB": c["pupil_b"],
            "PupilShape": float(c["pupil_shape_id"]),
            "PupilSoftness": c["pupil_softness"],
            "PupilRef": c["pupil_ref"],
            "EyeshineStrength": c["eyeshine_strength"],
            "EyeshineRoughness": c["eyeshine_roughness"],
            "CorneaRoughness": c["cornea_roughness"],
        },
        "vector_parameters": {
            "KeyLightDirWS": [0.0, -1.0, 0.0, 1.0],
            "TapetumColor": [*c["tapetum_color"], 1.0],
        },
        "custom_hlsl": hlsl,
        "notes": (
            "UE5 Eye Shading Model evaluates per-light iris caustics natively from tangent-space OutIrisNormal = N_eff. "
            "OutKeyLightRetro is gated by OutPupilMask and driven by KeyLightDirWS (MPC key-light approximation)."
        ),
    }
    py_script = (
        "# SPDX-License-Identifier: MIT\n"
        "\"\"\"UE5 Editor Python recipe to construct & wire a compilable Angelo Cornea Eye Material (JSON-safe, zero eval).\"\"\"\n"
        "import json\n"
        f"RECIPE = json.loads({json.dumps(json.dumps(recipe, sort_keys=True))})\n\n"
        "def build_angelo_eye_material(package_path='/Game/Angelo/Materials', asset_name='M_AngeloCorneaEye'):\n"
        "    import unreal\n"
        "    mel = unreal.MaterialEditingLibrary\n"
        "    tools = unreal.AssetToolsHelpers.get_asset_tools()\n"
        "    mat = tools.create_asset(asset_name, package_path, unreal.Material, unreal.MaterialFactoryNew())\n"
        "    mat.set_editor_property('shading_model', unreal.MaterialShadingModel.MSM_EYE)\n"
        "    mat.set_editor_property('tangent_space_normal', True)\n"
        "    custom = mel.create_material_expression(mat, unreal.MaterialExpressionCustom, -400, 0)\n"
        "    custom.set_editor_property('code', RECIPE['custom_hlsl'])\n"
        "    custom.set_editor_property('description', 'AngeloCorneaRefract')\n"
        "    custom.set_editor_property('output_type', unreal.CustomMaterialOutputType.CMOT_FLOAT2)\n\n"
        "    # Declare all Custom HLSL inputs & additional outputs before wiring\n"
        "    input_names = [\n"
        "        'WorldNormal', 'WorldTangent', 'WorldBitangent', 'CameraVectorWS', 'UV0', 'GazeUV1',\n"
        "        'KeyLightDirWS', *RECIPE['scalar_parameters'].keys(),\n"
        "    ]\n"
        "    c_inputs = []\n"
        "    for nm in input_names:\n"
        "        ci = unreal.CustomInput()\n"
        "        ci.input_name = nm\n"
        "        c_inputs.append(ci)\n"
        "    custom.set_editor_property('inputs', c_inputs)\n"
        "    c_outputs = []\n"
        "    for nm, otype in (\n"
        "        ('OutIrisNormal', unreal.CustomMaterialOutputType.CMOT_FLOAT3),\n"
        "        ('OutIrisMask', unreal.CustomMaterialOutputType.CMOT_FLOAT1),\n"
        "        ('OutIrisDistance', unreal.CustomMaterialOutputType.CMOT_FLOAT1),\n"
        "        ('OutPupilMask', unreal.CustomMaterialOutputType.CMOT_FLOAT1),\n"
        "        ('OutKeyLightRetro', unreal.CustomMaterialOutputType.CMOT_FLOAT1),\n"
        "    ):\n"
        "        co = unreal.CustomOutput()\n"
        "        co.output_name = nm\n"
        "        co.output_type = otype\n"
        "        c_outputs.append(co)\n"
        "    custom.set_editor_property('additional_outputs', c_outputs)\n\n"
        "    # Wire geometric vectors & UV0/UV1\n"
        "    vn = mel.create_material_expression(mat, unreal.MaterialExpressionVertexNormalWS, -900, -400)\n"
        "    vt = mel.create_material_expression(mat, unreal.MaterialExpressionVectorParameter, -900, -280)\n"
        "    vt.set_editor_property('parameter_name', 'WorldTangentFallback')\n"
        "    vt.set_editor_property('default_value', unreal.LinearColor(1.0, 0.0, 0.0, 1.0))\n"
        "    vb = mel.create_material_expression(mat, unreal.MaterialExpressionVectorParameter, -900, -160)\n"
        "    vb.set_editor_property('parameter_name', 'WorldBitangentFallback')\n"
        "    vb.set_editor_property('default_value', unreal.LinearColor(0.0, 0.0, 1.0, 1.0))\n"
        "    cam = mel.create_material_expression(mat, unreal.MaterialExpressionCameraVectorWS, -900, -40)\n"
        "    uv0 = mel.create_material_expression(mat, unreal.MaterialExpressionTextureCoordinate, -900, 80)\n"
        "    uv0.set_editor_property('coordinate_index', 0)\n"
        "    uv1 = mel.create_material_expression(mat, unreal.MaterialExpressionTextureCoordinate, -900, 180)\n"
        "    uv1.set_editor_property('coordinate_index', 1)\n"
        "    kl = mel.create_material_expression(mat, unreal.MaterialExpressionVectorParameter, -900, 300)\n"
        "    kl.set_editor_property('parameter_name', 'KeyLightDirWS')\n"
        "    kl.set_editor_property('default_value', unreal.LinearColor(*RECIPE['vector_parameters']['KeyLightDirWS']))\n"
        "    for src, dst_name in ((vn, 'WorldNormal'), (vt, 'WorldTangent'), (vb, 'WorldBitangent'), (cam, 'CameraVectorWS'), (uv0, 'UV0'), (uv1, 'GazeUV1'), (kl, 'KeyLightDirWS')):\n"
        "        mel.connect_material_expressions(src, '', custom, dst_name)\n"
        "    for idx, (pname, pval) in enumerate(RECIPE['scalar_parameters'].items()):\n"
        "        sp = mel.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -900, 420 + idx * 70)\n"
        "        sp.set_editor_property('parameter_name', pname)\n"
        "        sp.set_editor_property('default_value', float(pval))\n"
        "        mel.connect_material_expressions(sp, '', custom, pname)\n\n"
        "    # Wire Iris texture, Eye Shading Model pins & pupil-gated Emissive retro-reflection\n"
        "    iris_tex = mel.create_material_expression(mat, unreal.MaterialExpressionTextureSampleParameter2D, -120, -200)\n"
        "    iris_tex.set_editor_property('parameter_name', 'IrisTexture')\n"
        "    mel.connect_material_expressions(custom, '', iris_tex, 'UVs')\n"
        "    mel.connect_material_property(iris_tex, 'RGB', unreal.MaterialProperty.MP_BASE_COLOR)\n"
        "    mel.connect_material_property(custom, 'OutIrisNormal', unreal.MaterialProperty.MP_NORMAL)\n"
        "    rgh = mel.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -120, 80)\n"
        "    rgh.set_editor_property('parameter_name', 'CorneaRoughness')\n"
        "    rgh.set_editor_property('default_value', float(RECIPE['scalar_parameters']['CorneaRoughness']))\n"
        "    mel.connect_material_property(rgh, '', unreal.MaterialProperty.MP_ROUGHNESS)\n"
        "    tap = mel.create_material_expression(mat, unreal.MaterialExpressionVectorParameter, -120, 220)\n"
        "    tap.set_editor_property('parameter_name', 'TapetumColor')\n"
        "    tap.set_editor_property('default_value', unreal.LinearColor(*RECIPE['vector_parameters']['TapetumColor']))\n"
        "    mul_ret = mel.create_material_expression(mat, unreal.MaterialExpressionMultiply, 120, 220)\n"
        "    mel.connect_material_expressions(tap, '', mul_ret, 'A')\n"
        "    mel.connect_material_expressions(custom, 'OutKeyLightRetro', mul_ret, 'B')\n"
        "    mel.connect_material_property(mul_ret, '', unreal.MaterialProperty.MP_EMISSIVE_COLOR)\n"
        "    mel.recompile_material(mat)\n"
        "    return mat\n"
    )
    return {
        "target": "UE5",
        "files": {
            "ue5/AngeloCorneaEye_UE5.hlsl": hlsl,
            "ue5/build_angelo_cornea_eye_ue5.py": py_script,
        },
        "notes": "UE5 Eye Shading Model Custom HLSL (tangent-space OutIrisNormal, full vesica SDF, pupil-gated retro) + fully wired Editor Python builder.",
    }


from .emit_three import emit_three_tsl  # noqa: E402, F401

__all__ = ("emit_godot4", "emit_three_tsl", "emit_ue5")
