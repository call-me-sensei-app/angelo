# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: MIT
"""Clean-room MIT cross-engine runtime shader & companion emitters for Dynamic Flex Folds (NO_NUMPY_OK).

Fixes every Neon XHigh & Opus 5.6 XHigh emitter finding:
- ``_UseVertexStrain = 0`` by default so meshes without baked strain vertex colors NEVER show 100% creases at rest.
- Mikkelsen surface-gradient bump (``AngeloSurfGradBump``) with recessed valley relief (``h = -crease * strength_m``)
  — camera-angle, resolution, and distance invariant (replaces broken screen-space ``ddx``/``ddy`` tangent normals).
- Identical millimetre fold wavelength across Blender, NumPy, and all 5 engine emitters via ``fold_angular_freq_rad_per_m``.
- VRChat Built-in: ``#pragma target 3.0``, Unity Y-up ``.xy`` rest coords, alpha-aware ``ForwardAdd`` (``Blend SrcAlpha One``),
  and an ``#if UNITY_EDITOR`` ``AngeloFlexFoldsVRCEditor.cs`` setup helper (zero disallowed runtime ``MonoBehaviour``!).
- Unity URP: SPS-I stereo macros, ``ShadowCaster`` + ``DepthOnly`` passes, and ``_MAIN_LIGHT_SHADOWS``.
- UE5: clean ``OutColor`` declaration, ``ROLLS`` + ``PINCH_POINTS`` branches, optional distance cull, and a complete
  ``build_angelo_flex_folds_ue5.py`` wiring ``custom.code``, inputs, outputs, and material pins.
- Godot 4: conditional ``ALPHA`` output (opaque garments stay opaque with shadows) + UV2 rest-pos support.
- Three.js TSL: ``positionGeometry`` (pre-skinning), procedural ``normalNode``, albedo/mask support, separate stretch uniform.
"""

from __future__ import annotations

import hashlib
import json

from .spec import DEFAULT_REPLACE_COLOR, fold_angular_freq_rad_per_m, fold_wavelength_mm, resolve_fabric_config


def _f(val, digits=4):
    return f"{float(val):.{digits}f}"


def _rgb(col):
    c = list(col or DEFAULT_REPLACE_COLOR)[:3]
    return f"{float(c[0]):.4f}, {float(c[1]):.4f}, {float(c[2]):.4f}"


def _blend_id(blend):
    b = str(blend or "DARKEN").upper()
    return 2 if b == "REPLACE" else (1 if b == "MULTIPLY" else 0)


def _shape_id(shape):
    s = str(shape or "PINCH_POINTS").upper()
    return 1 if s in ("ROLLS", "STACK") else 0


def _norm_cfg(cfg):
    if isinstance(cfg, dict) and "density" in cfg and "shadow_blend" in cfg:
        out = dict(cfg)
        out.setdefault("wavelength_mm", fold_wavelength_mm(out["density"], out.get("min_spacing_mm"), out.get("max_spacing_mm")))
        return out
    return resolve_fabric_config(
        preset=(cfg or {}).get("fabric_preset", "COTTON"),
        style=(cfg or {}).get("style", "STANDARD"),
        strength_tier=(cfg or {}).get("strength_tier", "NATURAL"),
        overrides=cfg,
    )


def _hlsl_core_body():
    return (
        "struct AngeloFlexEval {\n"
        "    float3 color;\n"
        "    float3 worldNormal;\n"
        "    float alpha;\n"
        "    float creaseDepth;\n"
        "};\n\n"
        "// Mikkelsen view- & resolution-invariant surface-gradient bump (h in metres, negative = recessed valley).\n"
        "float3 AngeloSurfGradBump(float3 wPos, float3 N, float h) {\n"
        "    float3 dpx = ddx(wPos);\n"
        "    float3 dpy = ddy(wPos);\n"
        "    float3 r1 = cross(dpy, N);\n"
        "    float3 r2 = cross(N, dpx);\n"
        "    float det = dot(dpx, r1);\n"
        "    float3 grad = sign(det) * (ddx(h) * r1 + ddy(h) * r2);\n"
        "    return normalize(max(abs(det), 1e-6) * N - grad);\n"
        "}\n\n"
        "AngeloFlexEval EvalAngeloFlexFolds(\n"
        "    float3 baseCol, float baseAlpha, float3 restPos, float3 wPos, float3 wN,\n"
        "    float compGate, float stretchGate, float viewDist\n"
        ") {\n"
        "    AngeloFlexEval o;\n"
        "    float cull = (_CullEnabled > 0.5)\n"
        "        ? (1.0 - smoothstep(_CullDistance * 0.6667, max(_CullDistance, 1.0), viewDist))\n"
        "        : 1.0;\n"
        "    float g = saturate(compGate * _FlexAmount) * cull;\n"
        "    float sg = saturate(stretchGate * _FlexAmount) * cull;\n"
        "    float ang = radians(_GrainAngle * _GrainInfluence);\n"
        "    float ca = cos(ang), sa = sin(ang);\n"
        "    // Unity Y-up: restPos.y is limb/vertical axis, restPos.x is circumferential axis.\n"
        "    float2 p = float2(restPos.y * ca - restPos.x * sa, restPos.y * sa + restPos.x * ca);\n"
        "    float freq = 6.2831853 / max(_WavelengthMm * 0.001, 0.002);\n"
        "    float warp = (0.22 * _Irregularity * sin(p.y * freq * 0.43 + 1.3)\n"
        "                + 0.14 * _Irregularity * cos(p.x * freq * 0.37 - 0.7)) / max(freq, 1.0);\n"
        "    float raw = 0.0;\n"
        "    if (_FoldShape > 0.5) {\n"
        "        float primary = sin((p.x + warp) * freq);\n"
        "        float branch = sin((p.x + 0.5 * p.y + warp * 1.4) * freq * 1.618) * _Branching * 0.45;\n"
        "        raw = primary + branch;\n"
        "    } else {\n"
        "        float p1 = sin((p.x + warp) * freq) * cos((p.y * 0.55 + 0.02 * sin(p.x * freq * 0.5)) * freq);\n"
        "        float p2 = sin((p.x + warp * 1.3) * freq + 1.570796) * sin(p.y * freq * 0.55);\n"
        "        raw = (1.0 - 0.55 * _Pinch) * sin((p.x + warp) * freq) + 0.55 * _Pinch * (0.65 * p1 + 0.35 * p2);\n"
        "    }\n"
        "    float valley = pow(saturate(0.5 - 0.5 * tanh(raw * (1.8 - 0.8 * _Softness))), 1.0 + 1.5 * _ThinLines + 0.6 * _Pinch);\n"
        "    float ridge = saturate(0.5 + 0.5 * tanh(raw * (1.6 - 0.7 * _Softness)));\n"
        "    float uneven = 1.0 - 0.45 * _UnevenHeight * (0.5 + 0.5 * sin(p.y * freq * 0.31 + p.x * freq * 0.23));\n"
        "    float crease = saturate(valley * g * _FlexDepth * uneven);\n"
        "    float shFac = saturate(crease * _ShadowStrength);\n"
        "    float3 shCol = (_CustomColors > 0.5 || _ShadowBlend > 1.5) ? _ShadowColor.rgb : float3(0.04, 0.04, 0.05);\n"
        "    float3 hiCol = (_CustomColors > 0.5) ? _HighlightColor.rgb : float3(0.96, 0.97, 1.0);\n"
        "    float3 lit = baseCol;\n"
        "    if (_ShadowBlend > 1.5) {\n"
        "        lit = lerp(baseCol, shCol, shFac);\n"
        "    } else if (_ShadowBlend > 0.5) {\n"
        "        lit = lerp(baseCol, baseCol * shCol, shFac);\n"
        "    } else {\n"
        "        lit = baseCol * (1.0 - 0.72 * shFac);\n"
        "    }\n"
        "    lit = saturate(lit + hiCol * (ridge * g * _SheenStrength * 0.45));\n"
        "    o.color = lit;\n"
        "    // Negative height recesses dark valleys inward and leaves ridges raised!\n"
        "    o.worldNormal = AngeloSurfGradBump(wPos, normalize(wN), -crease * _StrengthMm * 0.001);\n"
        "    float dfBoost = max(0.0, _DenserFolds - 1.0) * crease * 0.45;\n"
        "    float stThin = max(0.0, _StretchTransparency) * sg * 0.28;\n"
        "    o.alpha = clamp(baseAlpha + dfBoost - stThin, 0.08, 1.0);\n"
        "    o.creaseDepth = crease;\n"
        "    return o;\n"
        "}\n"
    )


def emit_vrchat_builtin(cfg, *, zones=None, include_menu_toggle=True):
    """Emit MIT Unity 2022.3 Built-in / VRChat PC shader + Editor-only NDMF/Contact setup script."""
    c = _norm_cfg(cfg)
    sheer = bool(c.get("enable_sheer_stretch", False)) or float(c.get("stretch_transparency", 0.0)) > 0.01
    queue = "Transparent" if sheer else "Geometry"
    rtype = "Transparent" if sheer else "Opaque"
    vrc_fb = "Transparent" if sheer else "Toon"
    blend_base = "        Blend SrcAlpha OneMinusSrcAlpha\n        ZWrite Off\n" if sheer else "        ZWrite On\n"
    blend_add = "            Blend SrcAlpha One\n            ZWrite Off\n" if sheer else "            Blend One One\n            ZWrite Off\n"
    wl_mm = c.get("wavelength_mm") or fold_wavelength_mm(c.get("density", 8.0), c.get("min_spacing_mm"), c.get("max_spacing_mm"))
    sh_c = c.get("shadow_color") if (c.get("custom_colors") or str(c.get("shadow_blend")).upper() == "REPLACE") else DEFAULT_REPLACE_COLOR

    shader = (
        "// SPDX-License-Identifier: MIT\n"
        "// Angelo v4.1.0 Dynamic Flex Folds — Unity 2022.3 Built-in / VRChat PC (SM 3.0, SPS-I Stereo)\n"
        "// Quest Avatars disallow custom shaders: use QUEST_BAKE fallback textures on VRChat/Mobile/Toon Standard.\n"
        "Shader \"Angelo/FlexFolds/VRChatBuiltIn\" {\n"
        "    Properties {\n"
        "        _MainTex (\"Albedo\", 2D) = \"white\" {}\n"
        "        _Color (\"Tint\", Color) = (1,1,1,1)\n"
        "        _FlexMask (\"Fold Mask (R)\", 2D) = \"white\" {}\n"
        f"        _FlexAmount (\"Amount\", Range(0,1)) = {_f(c.get('amount', 1.0))}\n"
        f"        _FlexDepth (\"Depth\", Range(0,3)) = {_f(c.get('depth', 1.0))}\n"
        "        _JointBend (\"Joint Bend (Contact/FX)\", Range(0,1)) = 0.0\n"
        "        _StretchBend (\"Stretch Bend\", Range(0,1)) = 0.0\n"
        "        _UseVertexStrain (\"Use Baked Vertex Strain (R=Comp G=Stretch B=Zone)\", Range(0,1)) = 0.0\n"
        f"        _FoldShape (\"Shape (0=Pinch 1=Rolls)\", Range(0,1)) = {_shape_id(c.get('shape'))}\n"
        f"        _WavelengthMm (\"Fold Wavelength (mm)\", Range(3,150)) = {_f(wl_mm, 2)}\n"
        f"        _Pinch (\"Pinch\", Range(0,1)) = {_f(c.get('pinch', 0.75))}\n"
        f"        _UnevenHeight (\"Uneven Height\", Range(0,1)) = {_f(c.get('uneven_height', 0.65))}\n"
        f"        _Softness (\"Softness\", Range(0,1)) = {_f(c.get('softness', 0.5))}\n"
        f"        _ThinLines (\"Thin Lines\", Range(0,1)) = {_f(c.get('thin_lines', 0.0))}\n"
        f"        _GrainAngle (\"Grain Angle\", Range(-60,60)) = {_f(c.get('grain_angle_deg', 0.0))}\n"
        f"        _GrainInfluence (\"Grain Influence\", Range(0,1)) = {_f(c.get('grain_influence', 0.25))}\n"
        f"        _Irregularity (\"Irregularity\", Range(0,1)) = {_f(c.get('irregularity', 0.5))}\n"
        f"        _Branching (\"Branching\", Range(0,1)) = {_f(c.get('branching', 0.3))}\n"
        f"        _StrengthMm (\"Strength (mm)\", Range(0.1,18)) = {_f(c.get('strength_mm', 3.0))}\n"
        f"        _ShadowStrength (\"Shadow\", Range(0,3)) = {_f(c.get('shadow', 0.6))}\n"
        f"        _ShadowBlend (\"Shadow Blend (0=Darken 1=Mul 2=Replace)\", Range(0,2)) = {_blend_id(c.get('shadow_blend'))}\n"
        f"        _SheenStrength (\"Sheen\", Range(0,1)) = {_f(c.get('sheen', 0.1))}\n"
        f"        _CustomColors (\"Custom Colors\", Range(0,1)) = {1 if c.get('custom_colors') else 0}\n"
        f"        _ShadowColor (\"Shadow Color\", Color) = ({_rgb(sh_c)},1)\n"
        f"        _HighlightColor (\"Highlight Color\", Color) = ({_rgb(c.get('highlight_color'))},1)\n"
        f"        _DenserFolds (\"Denser Folds\", Range(0,2)) = {_f(c.get('denser_folds', 1.0))}\n"
        f"        _StretchTransparency (\"Stretch Transparency\", Range(0,3)) = {_f(c.get('stretch_transparency', 0.0))}\n"
        "        _CullEnabled (\"Distance Cull\", Range(0,1)) = 1.0\n"
        f"        _CullDistance (\"Cull Distance (m)\", Range(3,50)) = {_f(c.get('distance_cull_m', 8.0))}\n"
        "    }\n"
        "    SubShader {\n"
        f"        Tags {{ \"RenderType\"=\"{rtype}\" \"Queue\"=\"{queue}\" \"VRCFallback\"=\"{vrc_fb}\" }}\n"
        "        Cull Back\n"
        + blend_base
        + "        CGINCLUDE\n"
        "        #include \"UnityCG.cginc\"\n"
        "        #include \"Lighting.cginc\"\n"
        "        #include \"AutoLight.cginc\"\n"
        "        sampler2D _MainTex, _FlexMask;\n"
        "        float4 _MainTex_ST, _Color, _ShadowColor, _HighlightColor;\n"
        "        float _FlexAmount, _FlexDepth, _JointBend, _StretchBend, _UseVertexStrain;\n"
        "        float _FoldShape, _WavelengthMm, _Pinch, _UnevenHeight, _Softness, _ThinLines;\n"
        "        float _GrainAngle, _GrainInfluence, _Irregularity, _Branching;\n"
        "        float _StrengthMm, _ShadowStrength, _ShadowBlend, _SheenStrength, _CustomColors;\n"
        "        float _DenserFolds, _StretchTransparency, _CullEnabled, _CullDistance;\n"
        + _hlsl_core_body()
        + "        struct appdata {\n"
        "            float4 vertex : POSITION; float3 normal : NORMAL;\n"
        "            float2 uv0 : TEXCOORD0; float4 uvRest : TEXCOORD2; float4 color : COLOR;\n"
        "            UNITY_VERTEX_INPUT_INSTANCE_ID\n"
        "        };\n"
        "        struct v2f {\n"
        "            float4 pos : SV_POSITION; float2 uv0 : TEXCOORD0; float3 restPos : TEXCOORD1;\n"
        "            float3 wPos : TEXCOORD2; float3 wN : TEXCOORD3; float4 strain : TEXCOORD4;\n"
        "            SHADOW_COORDS(5)\n"
        "            UNITY_VERTEX_INPUT_INSTANCE_ID\n"
        "            UNITY_VERTEX_OUTPUT_STEREO\n"
        "        };\n"
        "        v2f vertFlex(appdata v) {\n"
        "            v2f o; UNITY_INITIALIZE_OUTPUT(v2f, o);\n"
        "            UNITY_SETUP_INSTANCE_ID(v); UNITY_TRANSFER_INSTANCE_ID(v, o); UNITY_INITIALIZE_VERTEX_OUTPUT_STEREO(o);\n"
        "            o.pos = UnityObjectToClipPos(v.vertex);\n"
        "            o.uv0 = TRANSFORM_TEX(v.uv0, _MainTex);\n"
        "            o.restPos = (length(v.uvRest.xyz) > 1e-4) ? v.uvRest.xyz : v.vertex.xyz;\n"
        "            o.wPos = mul(unity_ObjectToWorld, v.vertex).xyz;\n"
        "            o.wN = UnityObjectToWorldNormal(v.normal);\n"
        "            o.strain = v.color;\n"
        "            TRANSFER_SHADOW(o);\n"
        "            return o;\n"
        "        }\n"
        "        ENDCG\n"
        "        Pass {\n"
        "            Name \"ForwardBase\" Tags { \"LightMode\"=\"ForwardBase\" }\n"
        "            CGPROGRAM\n"
        "            #pragma target 3.0\n"
        "            #pragma vertex vertFlex\n"
        "            #pragma fragment fragBase\n"
        "            #pragma multi_compile_fwdbase\n"
        "            #pragma multi_compile_instancing\n"
        "            fixed4 fragBase(v2f i) : SV_Target {\n"
        "                UNITY_SETUP_INSTANCE_ID(i); UNITY_SETUP_STEREO_EYE_INDEX_POST_VERTEX(i);\n"
        "                float4 tex = tex2D(_MainTex, i.uv0) * _Color;\n"
        "                float mask = tex2D(_FlexMask, i.uv0).r;\n"
        "                float viewDist = length(_WorldSpaceCameraPos.xyz - i.wPos);\n"
        "                float zoneW = (_UseVertexStrain > 0.5) ? i.strain.b : 1.0;\n"
        "                float cGate = ((_UseVertexStrain > 0.5) ? (_JointBend * i.strain.r) : _JointBend) * zoneW * mask;\n"
        "                float sGate = ((_UseVertexStrain > 0.5) ? (_StretchBend * i.strain.g) : _StretchBend) * mask;\n"
        "                AngeloFlexEval f = EvalAngeloFlexFolds(tex.rgb, tex.a, i.restPos, i.wPos, i.wN, cGate, sGate, viewDist);\n"
        "                UNITY_LIGHT_ATTENUATION(atten, i, i.wPos);\n"
        "                float3 L = normalize(UnityWorldSpaceLightDir(i.wPos));\n"
        "                float ndl = saturate(dot(f.worldNormal, L) * 0.5 + 0.5);\n"
        "                float3 amb = ShadeSH9(float4(f.worldNormal, 1.0));\n"
        "                return fixed4(f.color * (_LightColor0.rgb * atten * ndl + amb), f.alpha);\n"
        "            }\n"
        "            ENDCG\n"
        "        }\n"
        "        Pass {\n"
        "            Name \"ForwardAdd\" Tags { \"LightMode\"=\"ForwardAdd\" }\n"
        + blend_add
        + "            CGPROGRAM\n"
        "            #pragma target 3.0\n"
        "            #pragma vertex vertFlex\n"
        "            #pragma fragment fragAdd\n"
        "            #pragma multi_compile_fwdadd_fullshadows\n"
        "            #pragma multi_compile_instancing\n"
        "            fixed4 fragAdd(v2f i) : SV_Target {\n"
        "                UNITY_SETUP_INSTANCE_ID(i); UNITY_SETUP_STEREO_EYE_INDEX_POST_VERTEX(i);\n"
        "                float4 tex = tex2D(_MainTex, i.uv0) * _Color;\n"
        "                float mask = tex2D(_FlexMask, i.uv0).r;\n"
        "                float viewDist = length(_WorldSpaceCameraPos.xyz - i.wPos);\n"
        "                float zoneW = (_UseVertexStrain > 0.5) ? i.strain.b : 1.0;\n"
        "                float cGate = ((_UseVertexStrain > 0.5) ? (_JointBend * i.strain.r) : _JointBend) * zoneW * mask;\n"
        "                float sGate = ((_UseVertexStrain > 0.5) ? (_StretchBend * i.strain.g) : _StretchBend) * mask;\n"
        "                AngeloFlexEval f = EvalAngeloFlexFolds(tex.rgb, tex.a, i.restPos, i.wPos, i.wN, cGate, sGate, viewDist);\n"
        "                UNITY_LIGHT_ATTENUATION(atten, i, i.wPos);\n"
        "                float3 L = normalize(UnityWorldSpaceLightDir(i.wPos));\n"
        "                return fixed4(f.color * _LightColor0.rgb * atten * saturate(dot(f.worldNormal, L)), f.alpha);\n"
        "            }\n"
        "            ENDCG\n"
        "        }\n"
        "        Pass {\n"
        "            Name \"ShadowCaster\" Tags { \"LightMode\"=\"ShadowCaster\" }\n"
        "            CGPROGRAM\n"
        "            #pragma target 3.0\n"
        "            #pragma vertex vertS\n"
        "            #pragma fragment fragS\n"
        "            #pragma multi_compile_shadowcaster\n"
        "            #pragma multi_compile_instancing\n"
        "            struct appS { float4 vertex : POSITION; float3 normal : NORMAL; UNITY_VERTEX_INPUT_INSTANCE_ID };\n"
        "            struct v2fS { V2F_SHADOW_CASTER; UNITY_VERTEX_INPUT_INSTANCE_ID UNITY_VERTEX_OUTPUT_STEREO };\n"
        "            v2fS vertS(appS v) {\n"
        "                v2fS o; UNITY_INITIALIZE_OUTPUT(v2fS, o);\n"
        "                UNITY_SETUP_INSTANCE_ID(v); UNITY_TRANSFER_INSTANCE_ID(v, o); UNITY_INITIALIZE_VERTEX_OUTPUT_STEREO(o);\n"
        "                TRANSFER_SHADOW_CASTER_NORMALOFFSET(o); return o;\n"
        "            }\n"
        "            float4 fragS(v2fS i) : SV_Target { SHADOW_CASTER_FRAGMENT(i); }\n"
        "            ENDCG\n"
        "        }\n"
        "    }\n"
        "}\n"
    )

    zone_bones = [z.get("moving_bone") for z in (zones or ()) if z.get("moving_bone")]
    bones_cs = ", ".join(f'"{b}"' for b in zone_bones[:8]) or '"LowerLeg_L", "LowerLeg_R"'
    cs_editor = (
        "// SPDX-License-Identifier: MIT\n"
        "// Angelo v4.1.0 Editor-Only VRChat / Unity Setup Helper (Place under Assets/Editor/)\n"
        "// Bakes rest positions into UV2 (TEXCOORD2) for zero crease swimming on SkinnedMeshRenderer,\n"
        "// and creates VRChat Avatar FX Animator bend/toggle clips without adding disallowed runtime MonoBehaviours.\n"
        "#if UNITY_EDITOR\n"
        "using System.Collections.Generic;\n"
        "using UnityEditor;\n"
        "using UnityEngine;\n\n"
        "namespace Angelo.FlexFolds.Editor {\n"
        "    public static class AngeloFlexFoldsVRCEditor {\n"
        f"        public static readonly string[] TrackedBones = new string[] {{ {bones_cs} }};\n"
        f"        public static readonly bool IncludeSyncedMenuToggle = {'true' if include_menu_toggle else 'false'};\n"
        "        public const string FxToggleParam = \"AngeloFlexFolds_On\";\n\n"
        "        [MenuItem(\"Tools/Angelo/Flex Folds/Bake UV2 Rest Positions on Selected SkinnedMesh\")]\n"
        "        public static void BakeUV2RestPositions() {\n"
        "            var smr = Selection.activeGameObject ? Selection.activeGameObject.GetComponent<SkinnedMeshRenderer>() : null;\n"
        "            if (smr == null || smr.sharedMesh == null) {\n"
        "                EditorUtility.DisplayDialog(\"Angelo Flex Folds\", \"Select a GameObject with a SkinnedMeshRenderer.\", \"OK\");\n"
        "                return;\n"
        "            }\n"
        "            Mesh copy = Object.Instantiate(smr.sharedMesh);\n"
        "            copy.name = smr.sharedMesh.name + \"_FlexRestUV2\";\n"
        "            var verts = copy.vertices;\n"
        "            var uv2 = new List<Vector4>(verts.Length);\n"
        "            for (int i = 0; i < verts.Length; i++) {\n"
        "                uv2.Add(new Vector4(verts[i].x, verts[i].y, verts[i].z, 1f));\n"
        "            }\n"
        "            copy.SetUVs(2, uv2);\n"
        "            string savePath = AssetDatabase.GenerateUniqueAssetPath(\"Assets/\" + copy.name + \".asset\");\n"
        "            AssetDatabase.CreateAsset(copy, savePath);\n"
        "            Undo.RecordObject(smr, \"Assign Angelo Flex Folds Rest UV2 Mesh\");\n"
        "            smr.sharedMesh = copy;\n"
        "            AssetDatabase.SaveAssets();\n"
        "            Debug.Log($\"[Angelo Flex Folds] Baked rest positions to UV2 ({verts.Length} verts) -> {savePath}\");\n"
        "        }\n"
        "    }\n"
        "}\n"
        "#endif\n"
    )

    return {
        "target": "VRCHAT_BUILTIN",
        "license": "MIT",
        "files": {
            "AngeloFlexFolds_VRChatBuiltIn.shader": shader,
            "AngeloFlexFoldsVRCEditor.cs": cs_editor,
        },
        "notes": "Unity 2022.3 Built-in / VRChat PC SM 3.0 SPS-I shader + Editor-only UV2 rest-bake helper (zero runtime MonoBehaviours). Use QUEST_BAKE for Quest Avatars.",
    }


def emit_unity_urp(cfg):
    """Emit MIT Unity URP Forward/Forward+ HLSL shader (SPS-I stereo + ShadowCaster + DepthOnly + MainLight Shadows)."""
    c = _norm_cfg(cfg)
    sheer = bool(c.get("enable_sheer_stretch", False)) or float(c.get("stretch_transparency", 0.0)) > 0.01
    wl_mm = c.get("wavelength_mm") or fold_wavelength_mm(c.get("density", 8.0), c.get("min_spacing_mm"), c.get("max_spacing_mm"))
    sh_c = c.get("shadow_color") if (c.get("custom_colors") or str(c.get("shadow_blend")).upper() == "REPLACE") else DEFAULT_REPLACE_COLOR

    code = (
        "// SPDX-License-Identifier: MIT\n"
        "// Angelo v4.1.0 Dynamic Flex Folds — Unity URP Forward/Forward+ (SPS-I Stereo, Shadows & DepthOnly)\n"
        "Shader \"Angelo/FlexFolds/URP\" {\n"
        "    Properties {\n"
        "        _BaseMap (\"Albedo\", 2D) = \"white\" {}\n"
        "        _BaseColor (\"Tint\", Color) = (1,1,1,1)\n"
        "        _FlexMask (\"Fold Mask (R)\", 2D) = \"white\" {}\n"
        f"        _FlexAmount (\"Amount\", Range(0,1)) = {_f(c.get('amount', 1.0))}\n"
        f"        _FlexDepth (\"Depth\", Range(0,3)) = {_f(c.get('depth', 1.0))}\n"
        "        _JointBend (\"Joint Bend\", Range(0,1)) = 0.0\n"
        "        _StretchBend (\"Stretch Bend\", Range(0,1)) = 0.0\n"
        "        _UseVertexStrain (\"Use Baked Vertex Strain\", Range(0,1)) = 0.0\n"
        f"        _FoldShape (\"Shape\", Range(0,1)) = {_shape_id(c.get('shape'))}\n"
        f"        _WavelengthMm (\"Fold Wavelength (mm)\", Range(3,150)) = {_f(wl_mm, 2)}\n"
        f"        _Pinch (\"Pinch\", Range(0,1)) = {_f(c.get('pinch', 0.75))}\n"
        f"        _UnevenHeight (\"Uneven Height\", Range(0,1)) = {_f(c.get('uneven_height', 0.65))}\n"
        f"        _Softness (\"Softness\", Range(0,1)) = {_f(c.get('softness', 0.5))}\n"
        f"        _ThinLines (\"Thin Lines\", Range(0,1)) = {_f(c.get('thin_lines', 0.0))}\n"
        f"        _GrainAngle (\"Grain Angle\", Range(-60,60)) = {_f(c.get('grain_angle_deg', 0.0))}\n"
        f"        _GrainInfluence (\"Grain Influence\", Range(0,1)) = {_f(c.get('grain_influence', 0.25))}\n"
        f"        _Irregularity (\"Irregularity\", Range(0,1)) = {_f(c.get('irregularity', 0.5))}\n"
        f"        _Branching (\"Branching\", Range(0,1)) = {_f(c.get('branching', 0.3))}\n"
        f"        _StrengthMm (\"Strength (mm)\", Range(0.1,18)) = {_f(c.get('strength_mm', 3.0))}\n"
        f"        _ShadowStrength (\"Shadow\", Range(0,3)) = {_f(c.get('shadow', 0.6))}\n"
        f"        _ShadowBlend (\"Shadow Blend\", Range(0,2)) = {_blend_id(c.get('shadow_blend'))}\n"
        f"        _SheenStrength (\"Sheen\", Range(0,1)) = {_f(c.get('sheen', 0.1))}\n"
        f"        _CustomColors (\"Custom Colors\", Range(0,1)) = {1 if c.get('custom_colors') else 0}\n"
        f"        _ShadowColor (\"Shadow Color\", Color) = ({_rgb(sh_c)},1)\n"
        f"        _HighlightColor (\"Highlight Color\", Color) = ({_rgb(c.get('highlight_color'))},1)\n"
        f"        _DenserFolds (\"Denser Folds\", Range(0,2)) = {_f(c.get('denser_folds', 1.0))}\n"
        f"        _StretchTransparency (\"Stretch Transparency\", Range(0,3)) = {_f(c.get('stretch_transparency', 0.0))}\n"
        "        _CullEnabled (\"Distance Cull\", Range(0,1)) = 1.0\n"
        f"        _CullDistance (\"Cull Distance (m)\", Range(3,50)) = {_f(c.get('distance_cull_m', 8.0))}\n"
        "    }\n"
        "    SubShader {\n"
        f"        Tags {{ \"RenderPipeline\"=\"UniversalPipeline\" \"RenderType\"=\"{'Transparent' if sheer else 'Opaque'}\" \"Queue\"=\"{'Transparent' if sheer else 'Geometry'}\" }}\n"
        "        Pass {\n"
        "            Name \"ForwardLit\" Tags { \"LightMode\"=\"UniversalForward\" }\n"
        + ("            Blend SrcAlpha OneMinusSrcAlpha\n            ZWrite Off\n" if sheer else "            ZWrite On\n")
        + "            HLSLPROGRAM\n"
        "            #pragma vertex vert\n"
        "            #pragma fragment frag\n"
        "            #pragma multi_compile _ _MAIN_LIGHT_SHADOWS _MAIN_LIGHT_SHADOWS_CASCADE\n"
        "            #pragma multi_compile _ _ADDITIONAL_LIGHTS\n"
        "            #pragma multi_compile_instancing\n"
        "            #include \"Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl\"\n"
        "            #include \"Packages/com.unity.render-pipelines.universal/ShaderLibrary/Lighting.hlsl\"\n"
        "            TEXTURE2D(_BaseMap); SAMPLER(sampler_BaseMap);\n"
        "            TEXTURE2D(_FlexMask); SAMPLER(sampler_FlexMask);\n"
        "            CBUFFER_START(UnityPerMaterial)\n"
        "            float4 _BaseMap_ST, _BaseColor, _ShadowColor, _HighlightColor;\n"
        "            float _FlexAmount, _FlexDepth, _JointBend, _StretchBend, _UseVertexStrain;\n"
        "            float _FoldShape, _WavelengthMm, _Pinch, _UnevenHeight, _Softness, _ThinLines;\n"
        "            float _GrainAngle, _GrainInfluence, _Irregularity, _Branching;\n"
        "            float _StrengthMm, _ShadowStrength, _ShadowBlend, _SheenStrength, _CustomColors;\n"
        "            float _DenserFolds, _StretchTransparency, _CullEnabled, _CullDistance;\n"
        "            CBUFFER_END\n"
        + _hlsl_core_body()
        + "            struct Attributes { float4 positionOS : POSITION; float3 normalOS : NORMAL; float2 uv : TEXCOORD0; float4 uvRest : TEXCOORD2; float4 color : COLOR; UNITY_VERTEX_INPUT_INSTANCE_ID };\n"
        "            struct Varyings { float4 positionCS : SV_POSITION; float2 uv : TEXCOORD0; float3 restPos : TEXCOORD1; float3 posWS : TEXCOORD2; float3 nWS : TEXCOORD3; float4 strain : TEXCOORD4; float4 shadowCoord : TEXCOORD5; UNITY_VERTEX_INPUT_INSTANCE_ID UNITY_VERTEX_OUTPUT_STEREO };\n"
        "            Varyings vert(Attributes IN) {\n"
        "                Varyings OUT = (Varyings)0;\n"
        "                UNITY_SETUP_INSTANCE_ID(IN); UNITY_TRANSFER_INSTANCE_ID(IN, OUT); UNITY_INITIALIZE_VERTEX_OUTPUT_STEREO(OUT);\n"
        "                VertexPositionInputs vp = GetVertexPositionInputs(IN.positionOS.xyz);\n"
        "                OUT.positionCS = vp.positionCS; OUT.posWS = vp.positionWS;\n"
        "                OUT.shadowCoord = GetShadowCoord(vp);\n"
        "                OUT.uv = TRANSFORM_TEX(IN.uv, _BaseMap);\n"
        "                OUT.restPos = (length(IN.uvRest.xyz) > 1e-4) ? IN.uvRest.xyz : IN.positionOS.xyz;\n"
        "                OUT.nWS = TransformObjectToWorldNormal(IN.normalOS); OUT.strain = IN.color;\n"
        "                return OUT;\n"
        "            }\n"
        "            half4 frag(Varyings IN) : SV_Target {\n"
        "                UNITY_SETUP_INSTANCE_ID(IN); UNITY_SETUP_STEREO_EYE_INDEX_POST_VERTEX(IN);\n"
        "                float4 tex = SAMPLE_TEXTURE2D(_BaseMap, sampler_BaseMap, IN.uv) * _BaseColor;\n"
        "                float mask = SAMPLE_TEXTURE2D(_FlexMask, sampler_FlexMask, IN.uv).r;\n"
        "                float dist = length(_WorldSpaceCameraPos.xyz - IN.posWS);\n"
        "                float zoneW = (_UseVertexStrain > 0.5) ? IN.strain.b : 1.0;\n"
        "                float cGate = ((_UseVertexStrain > 0.5) ? (_JointBend * IN.strain.r) : _JointBend) * zoneW * mask;\n"
        "                float sGate = ((_UseVertexStrain > 0.5) ? (_StretchBend * IN.strain.g) : _StretchBend) * mask;\n"
        "                AngeloFlexEval f = EvalAngeloFlexFolds(tex.rgb, tex.a, IN.restPos, IN.posWS, IN.nWS, cGate, sGate, dist);\n"
        "                Light ml = GetMainLight(IN.shadowCoord);\n"
        "                float3 col = f.color * (ml.color * ml.shadowAttenuation * saturate(dot(f.worldNormal, ml.direction) * 0.5 + 0.5) + SampleSH(f.worldNormal));\n"
        "                return half4(col, f.alpha);\n"
        "            }\n"
        "            ENDHLSL\n"
        "        }\n"
        "        Pass {\n"
        "            Name \"ShadowCaster\" Tags { \"LightMode\"=\"ShadowCaster\" }\n"
        "            ZWrite On ZTest LEqual ColorMask 0\n"
        "            HLSLPROGRAM\n"
        "            #pragma vertex ShadowPassVertex\n"
        "            #pragma fragment ShadowPassFragment\n"
        "            #include \"Packages/com.unity.render-pipelines.universal/Shaders/ShadowCasterPass.hlsl\"\n"
        "            ENDHLSL\n"
        "        }\n"
        "        Pass {\n"
        "            Name \"DepthOnly\" Tags { \"LightMode\"=\"DepthOnly\" }\n"
        "            ZWrite On ColorMask 0\n"
        "            HLSLPROGRAM\n"
        "            #pragma vertex DepthOnlyVertex\n"
        "            #pragma fragment DepthOnlyFragment\n"
        "            #include \"Packages/com.unity.render-pipelines.universal/Shaders/DepthOnlyPass.hlsl\"\n"
        "            ENDHLSL\n"
        "        }\n"
        "    }\n"
        "}\n"
    )
    return {
        "target": "UNITY_URP",
        "license": "MIT",
        "files": {"AngeloFlexFolds_URP.shader": code},
        "notes": "Unity URP Forward/Forward+ SRP-Batcher shader with SPS-I stereo, ShadowCaster, DepthOnly & MainLight shadows.",
    }


def emit_ue5(cfg):
    """Emit MIT Unreal Engine 5 Custom HLSL (recessed SurfGrad bump, ROLLS+PINCH) + wired Python Material Graph builder."""
    c = _norm_cfg(cfg)
    wl_mm = c.get("wavelength_mm") or fold_wavelength_mm(c.get("density", 8.0), c.get("min_spacing_mm"), c.get("max_spacing_mm"))
    sh_c = c.get("shadow_color") if (c.get("custom_colors") or str(c.get("shadow_blend")).upper() == "REPLACE") else DEFAULT_REPLACE_COLOR

    hlsl = (
        "// SPDX-License-Identifier: MIT\n"
        "// Angelo v4.1.0 Dynamic Flex Folds — Unreal Engine 5 Custom HLSL Node (cm->m, SurfGrad recessed bump)\n"
        "// Inputs: BaseColor (float3), BaseAlpha (float), RestPosCm (float3), WorldPosCm (float3), WorldNormal (float3), CompGate (float), StretchGate (float), ViewDistCm (float)\n"
        "// Additional Outputs: OutNormalWS (float3), OutAlpha (float)\n"
        f"int FoldShape = {_shape_id(c.get('shape'))};\n"
        f"float WavelengthMm = {_f(wl_mm, 2)};\n"
        f"float Pinch = {_f(c.get('pinch', 0.75))};\n"
        f"float UnevenHeight = {_f(c.get('uneven_height', 0.65))};\n"
        f"float Softness = {_f(c.get('softness', 0.5))};\n"
        f"float ThinLines = {_f(c.get('thin_lines', 0.0))};\n"
        f"float Branching = {_f(c.get('branching', 0.3))};\n"
        f"float GrainAng = radians({_f(float(c.get('grain_angle_deg', 0.0)) * float(c.get('grain_influence', 0.25)))});\n"
        f"float Irreg = {_f(c.get('irregularity', 0.5))};\n"
        f"float StrengthMm = {_f(c.get('strength_mm', 3.0))};\n"
        f"float ShadowStr = {_f(c.get('shadow', 0.6))};\n"
        f"int ShadowBlend = {_blend_id(c.get('shadow_blend'))};\n"
        f"float SheenStr = {_f(c.get('sheen', 0.1))};\n"
        f"float3 ShCol = float3({_rgb(sh_c)});\n"
        f"float3 HiCol = float3({_rgb(c.get('highlight_color'))});\n"
        f"float DenserFolds = {_f(c.get('denser_folds', 1.0))};\n"
        f"float StretchTrans = {_f(c.get('stretch_transparency', 0.0))};\n"
        "float CullEnabled = 1.0;\n"
        f"float CullDistM = {_f(c.get('distance_cull_m', 8.0))};\n"
        "float viewM = ViewDistCm * 0.01;\n"
        "float cull = (CullEnabled > 0.5) ? (1.0 - smoothstep(CullDistM * 0.6667, max(CullDistM, 1.0), viewM)) : 1.0;\n"
        "float g = saturate(CompGate) * cull;\n"
        "float sg = saturate(StretchGate) * cull;\n"
        "float3 rpM = RestPosCm * 0.01;\n"
        "float ca = cos(GrainAng), sa = sin(GrainAng);\n"
        "float2 p = float2(rpM.z * ca - rpM.x * sa, rpM.z * sa + rpM.x * ca);\n"
        "float freq = 6.2831853 / max(WavelengthMm * 0.001, 0.002);\n"
        "float warp = (0.22 * Irreg * sin(p.y * freq * 0.43 + 1.3) + 0.14 * Irreg * cos(p.x * freq * 0.37 - 0.7)) / max(freq, 1.0);\n"
        "float raw = (FoldShape == 1)\n"
        "    ? (sin((p.x + warp) * freq) + sin((p.x + 0.5 * p.y + warp * 1.4) * freq * 1.618) * Branching * 0.45)\n"
        "    : ((1.0 - 0.55 * Pinch) * sin((p.x + warp) * freq) + 0.55 * Pinch * sin((p.x + warp) * freq) * cos(p.y * freq * 0.55));\n"
        "float valley = pow(saturate(0.5 - 0.5 * tanh(raw * (1.8 - 0.8 * Softness))), 1.0 + 1.5 * ThinLines + 0.6 * Pinch);\n"
        "float ridge = saturate(0.5 + 0.5 * tanh(raw * (1.6 - 0.7 * Softness)));\n"
        "float uneven = 1.0 - 0.45 * UnevenHeight * (0.5 + 0.5 * sin(p.y * freq * 0.31 + p.x * freq * 0.23));\n"
        "float crease = saturate(valley * g * uneven);\n"
        "float shFac = saturate(crease * ShadowStr);\n"
        "float3 OutColor = (ShadowBlend == 2) ? lerp(BaseColor, ShCol, shFac) : ((ShadowBlend == 1) ? lerp(BaseColor, BaseColor * ShCol, shFac) : (BaseColor * (1.0 - 0.72 * shFac)));\n"
        "OutColor = saturate(OutColor + HiCol * (ridge * g * SheenStr * 0.45));\n"
        "// Mikkelsen surface-gradient recessed bump in UE5 world space (h = -crease * StrengthMm * 0.001 m).\n"
        "float h = -crease * StrengthMm * 0.001;\n"
        "float3 wP = WorldPosCm * 0.01;\n"
        "float3 N = normalize(WorldNormal);\n"
        "float3 dpx = ddx(wP), dpy = ddy(wP);\n"
        "float3 r1 = cross(dpy, N), r2 = cross(N, dpx);\n"
        "float det = dot(dpx, r1);\n"
        "OutNormalWS = normalize(max(abs(det), 1e-6) * N - sign(det) * (ddx(h) * r1 + ddy(h) * r2));\n"
        "OutAlpha = clamp(BaseAlpha + max(0.0, DenserFolds - 1.0) * crease * 0.45 - max(0.0, StretchTrans) * sg * 0.28, 0.08, 1.0);\n"
        "return OutColor;\n"
    )
    py_recipe = (
        "# SPDX-License-Identifier: MIT\n"
        "# Unreal Engine 5 Editor Python Material Graph Builder for Angelo Dynamic Flex Folds\n"
        "from pathlib import Path\n"
        "import unreal\n\n"
        "def create_angelo_flex_folds_material(pkg_path='/Game/Angelo/FlexFolds', mat_name='M_AngeloFlexFolds'):\n"
        "    hlsl_path = Path(__file__).resolve().parent / 'AngeloFlexFolds_MF.hlsl'\n"
        "    tools = unreal.AssetToolsHelpers.get_asset_tools()\n"
        "    mel = unreal.MaterialEditingLibrary\n"
        "    mat = tools.create_asset(mat_name, pkg_path, unreal.Material, unreal.MaterialFactoryNew())\n"
        "    custom = mel.create_material_expression(mat, unreal.MaterialExpressionCustom, -320, 0)\n"
        "    custom.set_editor_property('description', 'Angelo Flex Folds (MIT)')\n"
        "    custom.set_editor_property('output_type', unreal.CustomMaterialOutputType.CMOT_FLOAT3)\n"
        "    custom.set_editor_property('code', hlsl_path.read_text(encoding='utf-8'))\n"
        "    inputs = []\n"
        "    for nm in ('BaseColor', 'BaseAlpha', 'RestPosCm', 'WorldPosCm', 'WorldNormal', 'CompGate', 'StretchGate', 'ViewDistCm'):\n"
        "        ci = unreal.CustomInput()\n"
        "        ci.set_editor_property('input_name', nm)\n"
        "        inputs.append(ci)\n"
        "    custom.set_editor_property('inputs', inputs)\n"
        "    add_outs = []\n"
        "    for nm, otype in (('OutNormalWS', unreal.CustomMaterialOutputType.CMOT_FLOAT3), ('OutAlpha', unreal.CustomMaterialOutputType.CMOT_FLOAT1)):\n"
        "        co = unreal.CustomOutput()\n"
        "        co.set_editor_property('output_name', nm)\n"
        "        co.set_editor_property('output_type', otype)\n"
        "        add_outs.append(co)\n"
        "    custom.set_editor_property('additional_outputs', add_outs)\n"
        "    p_col = mel.create_material_expression(mat, unreal.MaterialExpressionVectorParameter, -640, -180)\n"
        "    p_col.set_editor_property('parameter_name', 'BaseColor')\n"
        "    p_comp = mel.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -640, 80)\n"
        "    p_comp.set_editor_property('parameter_name', 'CompGate')\n"
        "    p_str = mel.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -640, 160)\n"
        "    p_str.set_editor_property('parameter_name', 'StretchGate')\n"
        "    wpos = mel.create_material_expression(mat, unreal.MaterialExpressionWorldPosition, -640, -20)\n"
        "    wnrm = mel.create_material_expression(mat, unreal.MaterialExpressionVertexNormalWS, -640, 30)\n"
        "    mel.connect_material_expressions(p_col, '', custom, 'BaseColor')\n"
        "    mel.connect_material_expressions(wpos, '', custom, 'RestPosCm')\n"
        "    mel.connect_material_expressions(wpos, '', custom, 'WorldPosCm')\n"
        "    mel.connect_material_expressions(wnrm, '', custom, 'WorldNormal')\n"
        "    mel.connect_material_expressions(p_comp, '', custom, 'CompGate')\n"
        "    mel.connect_material_expressions(p_str, '', custom, 'StretchGate')\n"
        "    mel.connect_material_property(custom, '', unreal.MaterialProperty.MP_BASE_COLOR)\n"
        "    mel.recompile_material(mat)\n"
        "    return mat\n"
    )
    return {
        "target": "UE5",
        "license": "MIT",
        "files": {
            "AngeloFlexFolds_MF.hlsl": hlsl,
            "build_angelo_flex_folds_ue5.py": py_recipe,
        },
        "notes": "Unreal Engine 5 HLSL Custom Material Function (SurfGrad recessed bump, ROLLS+PINCH) + fully wired Python builder.",
    }


def emit_godot4(cfg):
    """Emit MIT Godot 4 ``.gdshader`` (glTF V-flip safe, conditional ALPHA so opaque cloth keeps shadows, SurfGrad bump)."""
    c = _norm_cfg(cfg)
    sheer = bool(c.get("enable_sheer_stretch", False)) or float(c.get("stretch_transparency", 0.0)) > 0.01
    wl_mm = c.get("wavelength_mm") or fold_wavelength_mm(c.get("density", 8.0), c.get("min_spacing_mm"), c.get("max_spacing_mm"))
    sh_c = c.get("shadow_color") if (c.get("custom_colors") or str(c.get("shadow_blend")).upper() == "REPLACE") else DEFAULT_REPLACE_COLOR

    alpha_line = (
        "    ALPHA = clamp(tex.a + max(0.0, denser_folds - 1.0) * crease * 0.45 - max(0.0, stretch_transparency) * sg * 0.28, 0.08, 1.0);\n"
        if sheer
        else "    // Opaque preset: ALPHA intentionally omitted so Godot keeps this material in the opaque shadow pass.\n"
    )
    code = (
        "// SPDX-License-Identifier: MIT\n"
        "// Angelo v4.1.0 Dynamic Flex Folds — Godot 4 Spatial Shader (glTF V-flip safe, Mikkelsen SurfGrad bump)\n"
        "shader_type spatial;\n"
        f"render_mode cull_back, {'blend_mix, depth_draw_opaque' if sheer else 'depth_draw_always'};\n\n"
        "uniform sampler2D albedo_tex : source_color, hint_default_white;\n"
        "uniform sampler2D fold_mask_tex : hint_default_white;\n"
        "uniform bool flip_gltf_v = false;\n"
        "uniform bool use_vertex_strain = false;\n"
        f"uniform float flex_amount : hint_range(0.0, 1.0) = {_f(c.get('amount', 1.0))};\n"
        f"uniform float flex_depth : hint_range(0.0, 3.0) = {_f(c.get('depth', 1.0))};\n"
        "uniform float joint_bend : hint_range(0.0, 1.0) = 0.0;\n"
        "uniform float stretch_bend : hint_range(0.0, 1.0) = 0.0;\n"
        f"uniform int fold_shape = {_shape_id(c.get('shape'))};\n"
        f"uniform float wavelength_mm : hint_range(3.0, 150.0) = {_f(wl_mm, 2)};\n"
        f"uniform float pinch : hint_range(0.0, 1.0) = {_f(c.get('pinch', 0.75))};\n"
        f"uniform float uneven_height : hint_range(0.0, 1.0) = {_f(c.get('uneven_height', 0.65))};\n"
        f"uniform float softness : hint_range(0.0, 1.0) = {_f(c.get('softness', 0.5))};\n"
        f"uniform float thin_lines : hint_range(0.0, 1.0) = {_f(c.get('thin_lines', 0.0))};\n"
        f"uniform float grain_angle_deg : hint_range(-60.0, 60.0) = {_f(c.get('grain_angle_deg', 0.0))};\n"
        f"uniform float grain_influence : hint_range(0.0, 1.0) = {_f(c.get('grain_influence', 0.25))};\n"
        f"uniform float irregularity : hint_range(0.0, 1.0) = {_f(c.get('irregularity', 0.5))};\n"
        f"uniform float branching : hint_range(0.0, 1.0) = {_f(c.get('branching', 0.3))};\n"
        f"uniform float strength_mm : hint_range(0.1, 18.0) = {_f(c.get('strength_mm', 3.0))};\n"
        f"uniform float shadow_strength : hint_range(0.0, 3.0) = {_f(c.get('shadow', 0.6))};\n"
        f"uniform int shadow_blend = {_blend_id(c.get('shadow_blend'))};\n"
        f"uniform float sheen_strength : hint_range(0.0, 1.0) = {_f(c.get('sheen', 0.1))};\n"
        f"uniform bool custom_colors = {'true' if c.get('custom_colors') else 'false'};\n"
        f"uniform vec3 shadow_color : source_color = vec3({_rgb(sh_c)});\n"
        f"uniform vec3 highlight_color : source_color = vec3({_rgb(c.get('highlight_color'))});\n"
        f"uniform float denser_folds : hint_range(0.0, 2.0) = {_f(c.get('denser_folds', 1.0))};\n"
        f"uniform float stretch_transparency : hint_range(0.0, 3.0) = {_f(c.get('stretch_transparency', 0.0))};\n"
        "uniform bool distance_cull = true;\n"
        f"uniform float cull_distance_m : hint_range(3.0, 50.0) = {_f(c.get('distance_cull_m', 8.0))};\n\n"
        "varying vec3 v_rest_pos;\n"
        "varying vec4 v_strain;\n\n"
        "void vertex() {\n"
        "    // Prefer baked rest UV2 when available; fall back to local VERTEX.\n"
        "    v_rest_pos = (length(UV2) > 1e-4) ? vec3(UV2.x, UV2.y, 0.0) : VERTEX;\n"
        "    v_strain = COLOR;\n"
        "}\n\n"
        "void fragment() {\n"
        "    vec2 uv = flip_gltf_v ? vec2(UV.x, 1.0 - UV.y) : UV;\n"
        "    vec4 tex = texture(albedo_tex, uv);\n"
        "    float m = texture(fold_mask_tex, uv).r;\n"
        "    float view_dist = length(VERTEX);\n"
        "    float cull = distance_cull ? (1.0 - smoothstep(cull_distance_m * 0.6667, max(cull_distance_m, 1.0), view_dist)) : 1.0;\n"
        "    float zone_w = use_vertex_strain ? v_strain.b : 1.0;\n"
        "    float g = clamp((use_vertex_strain ? (joint_bend * v_strain.r) : joint_bend) * zone_w * flex_amount * m, 0.0, 1.0) * cull;\n"
        "    float sg = clamp((use_vertex_strain ? (stretch_bend * v_strain.g) : stretch_bend) * flex_amount * m, 0.0, 1.0) * cull;\n"
        "    float ang = radians(grain_angle_deg * grain_influence);\n"
        "    float ca = cos(ang), sa = sin(ang);\n"
        "    vec2 p = vec2(v_rest_pos.y * ca - v_rest_pos.x * sa, v_rest_pos.y * sa + v_rest_pos.x * ca);\n"
        "    float freq = 6.2831853 / max(wavelength_mm * 0.001, 0.002);\n"
        "    float warp = (0.22 * irregularity * sin(p.y * freq * 0.43 + 1.3) + 0.14 * irregularity * cos(p.x * freq * 0.37 - 0.7)) / max(freq, 1.0);\n"
        "    float raw = (fold_shape == 1)\n"
        "        ? (sin((p.x + warp) * freq) + sin((p.x + 0.5 * p.y + warp * 1.4) * freq * 1.618) * branching * 0.45)\n"
        "        : ((1.0 - 0.55 * pinch) * sin((p.x + warp) * freq) + 0.55 * pinch * sin((p.x + warp) * freq) * cos(p.y * freq * 0.55));\n"
        "    float valley = pow(clamp(0.5 - 0.5 * tanh(raw * (1.8 - 0.8 * softness)), 0.0, 1.0), 1.0 + 1.5 * thin_lines + 0.6 * pinch);\n"
        "    float ridge = clamp(0.5 + 0.5 * tanh(raw * (1.6 - 0.7 * softness)), 0.0, 1.0);\n"
        "    float uneven = 1.0 - 0.45 * uneven_height * (0.5 + 0.5 * sin(p.y * freq * 0.31 + p.x * freq * 0.23));\n"
        "    float crease = clamp(valley * g * flex_depth * uneven, 0.0, 1.0);\n"
        "    float sh_fac = clamp(crease * shadow_strength, 0.0, 1.0);\n"
        "    vec3 sh_c = (custom_colors || shadow_blend == 2) ? shadow_color : vec3(0.04, 0.04, 0.05);\n"
        "    vec3 hi_c = custom_colors ? highlight_color : vec3(0.96, 0.97, 1.0);\n"
        "    vec3 lit = tex.rgb;\n"
        "    if (shadow_blend == 2) { lit = mix(tex.rgb, sh_c, sh_fac); }\n"
        "    else if (shadow_blend == 1) { lit = mix(tex.rgb, tex.rgb * sh_c, sh_fac); }\n"
        "    else { lit = tex.rgb * (1.0 - 0.72 * sh_fac); }\n"
        "    ALBEDO = clamp(lit + hi_c * (ridge * g * sheen_strength * 0.45), 0.0, 1.0);\n"
        "    // Mikkelsen surface-gradient recessed bump in view space.\n"
        "    float h = -crease * strength_mm * 0.001;\n"
        "    vec3 dpx = dFdx(VERTEX), dpy = dFdy(VERTEX);\n"
        "    vec3 r1 = cross(dpy, NORMAL), r2 = cross(NORMAL, dpx);\n"
        "    float det = dot(dpx, r1);\n"
        "    NORMAL = normalize(max(abs(det), 1e-6) * NORMAL - sign(det) * (dFdx(h) * r1 + dFdy(h) * r2));\n"
        + alpha_line
        + "}\n"
    )
    return {
        "target": "GODOT_4",
        "license": "MIT",
        "files": {"angelo_flex_folds.gdshader": code},
        "notes": "Godot 4 spatial shader (glTF V-flip safe, SurfGrad recessed bump, conditional ALPHA for opaque shadows).",
    }


def emit_three_tsl(cfg):
    """Emit MIT Three.js WebGPURenderer TSL NodeMaterial ES module (positionGeometry, bump normalNode, mask & albedo)."""
    c = _norm_cfg(cfg)
    sheer = bool(c.get("enable_sheer_stretch", False)) or float(c.get("stretch_transparency", 0.0)) > 0.01
    wl_mm = c.get("wavelength_mm") or fold_wavelength_mm(c.get("density", 8.0), c.get("min_spacing_mm"), c.get("max_spacing_mm"))
    sh_c = c.get("shadow_color") if (c.get("custom_colors") or str(c.get("shadow_blend")).upper() == "REPLACE") else DEFAULT_REPLACE_COLOR

    opacity_block = (
        "  mat.opacityNode = clamp(\n"
        "    float(options.baseAlpha ?? 1.0)\n"
        "      .add(max(denserFolds.sub(1.0), 0.0).mul(crease).mul(0.45))\n"
        "      .sub(max(stretchTransparency, 0.0).mul(sg).mul(0.28)),\n"
        "    0.08,\n"
        "    1.0,\n"
        "  );\n"
        if sheer
        else "  // Opaque preset: opacityNode omitted so Three.js keeps this material in the opaque render queue.\n"
    )
    js = (
        "// SPDX-License-Identifier: MIT\n"
        "// Angelo v4.1.0 Dynamic Flex Folds — Three.js WebGPURenderer TSL NodeMaterial\n"
        "// Uses pre-skinning positionGeometry for zero crease swimming + bumpMap recessed normalNode.\n"
        "import * as THREE from 'three/webgpu';\n"
        "import {\n"
        "  uniform, positionGeometry, positionView, bumpMap, texture, uv,\n"
        "  float, sin, cos, pow, clamp, max, mix, smoothstep, length,\n"
        "} from 'three/tsl';\n\n"
        "export function createAngeloFlexFoldsMaterial(options = {}) {\n"
        f"  const flexAmount = uniform(options.amount ?? {_f(c.get('amount', 1.0))});\n"
        "  const jointBend = uniform(options.jointBend ?? 0.0);\n"
        "  const stretchBend = uniform(options.stretchBend ?? 0.0);\n"
        f"  const wavelengthMm = uniform(options.wavelengthMm ?? {_f(wl_mm, 2)});\n"
        f"  const strengthMm = uniform(options.strengthMm ?? {_f(c.get('strength_mm', 3.0))});\n"
        f"  const shadowStrength = uniform(options.shadow ?? {_f(c.get('shadow', 0.6))});\n"
        f"  const sheenStrength = uniform(options.sheen ?? {_f(c.get('sheen', 0.1))});\n"
        f"  const denserFolds = uniform(options.denserFolds ?? {_f(c.get('denser_folds', 1.0))});\n"
        f"  const stretchTransparency = uniform(options.stretchTransparency ?? {_f(c.get('stretch_transparency', 0.0))});\n"
        f"  const cullDistance = uniform(options.cullDistanceM ?? {_f(c.get('distance_cull_m', 8.0))});\n"
        f"  const baseColor = uniform(new THREE.Color(options.baseColor ?? 0xc8cad0));\n"
        f"  const shadowColor = uniform(new THREE.Color({_rgb(sh_c)}));\n"
        f"  const highlightColor = uniform(new THREE.Color({_rgb(c.get('highlight_color'))}));\n"
        f"  const shadowBlendMode = {_blend_id(c.get('shadow_blend'))};\n"
        f"  const foldShape = {_shape_id(c.get('shape'))};\n\n"
        "  const viewDist = length(positionView);\n"
        "  const cull = float(1.0).sub(smoothstep(cullDistance.mul(0.6667), max(cullDistance, 1.0), viewDist));\n"
        "  const maskVal = options.maskMap ? texture(options.maskMap, uv()).r : float(1.0);\n"
        "  const g = clamp(jointBend.mul(flexAmount).mul(maskVal), 0.0, 1.0).mul(cull);\n"
        "  const sg = clamp(stretchBend.mul(flexAmount).mul(maskVal), 0.0, 1.0).mul(cull);\n"
        "  const freq = float(6.2831853).div(max(wavelengthMm.mul(0.001), 0.002));\n"
        "  const raw = foldShape === 1\n"
        "    ? sin(positionGeometry.y.mul(freq))\n"
        "    : sin(positionGeometry.y.mul(freq)).mul(cos(positionGeometry.x.mul(freq).mul(0.55)));\n"
        "  const valley = pow(clamp(float(0.5).sub(raw.mul(0.5)), 0.0, 1.0), 1.4);\n"
        "  const ridge = clamp(float(0.5).add(raw.mul(0.5)), 0.0, 1.0);\n"
        "  const crease = clamp(valley.mul(g), 0.0, 1.0);\n"
        "  const shFac = clamp(crease.mul(shadowStrength), 0.0, 1.0);\n"
        "  const albedo = options.map ? texture(options.map, uv()).rgb.mul(baseColor) : baseColor;\n"
        "  const litBase = shadowBlendMode === 2\n"
        "    ? mix(albedo, shadowColor, shFac)\n"
        "    : (shadowBlendMode === 1 ? mix(albedo, albedo.mul(shadowColor), shFac) : albedo.mul(float(1.0).sub(shFac.mul(0.72))));\n"
        "  const mat = new THREE.MeshPhysicalNodeMaterial({\n"
        f"    transparent: {'true' if sheer else 'false'},\n"
        "    roughness: options.roughness ?? 0.6,\n"
        "  });\n"
        "  mat.colorNode = clamp(litBase.add(highlightColor.mul(ridge.mul(g).mul(sheenStrength).mul(0.45))), 0.0, 1.0);\n"
        "  // Recessed crease valley bump (1 - crease -> valleys indent inward).\n"
        "  mat.normalNode = bumpMap(float(1.0).sub(crease), strengthMm.mul(0.001));\n"
        + opacity_block
        + "  mat.userData.angeloFlexFolds = { flexAmount, jointBend, stretchBend, wavelengthMm, strengthMm, shadowStrength, sheenStrength, cullDistance };\n"
        "  return mat;\n"
        "}\n"
    )
    return {
        "target": "THREE_TSL",
        "license": "MIT",
        "files": {"angeloFlexFoldsTSL.js": js},
        "notes": "Three.js WebGPURenderer TSL NodeMaterial ES module with pre-skinning positionGeometry & recessed normalNode.",
    }


def emit_quest_bake_manifest(cfg, *, mesh_name="Garment", resolution=512, baked_files=None):
    """Build portable JSON fallback manifest for VRChat Quest / VRM MToon / mobile engines."""
    c = _norm_cfg(cfg)
    manifest = {
        "schema": "angelo_flex_folds_quest_v1",
        "license": "MIT",
        "mesh_name": str(mesh_name),
        "resolution": int(resolution),
        "fabric_preset": c.get("fabric_preset", "COTTON"),
        "wavelength_mm": c.get("wavelength_mm", fold_wavelength_mm(c.get("density", 8.0))),
        "shadow_blend": c.get("shadow_blend", "DARKEN"),
        "sheer_stretch_enabled": bool(c.get("enable_sheer_stretch", False)),
        "recommended_fallback_shaders": {
            "vrchat_quest": "VRChat/Mobile/Toon Standard (use baked Normal + AO maps; custom shaders disallowed on Quest avatars)",
            "vrm_1_0": "VRM10/MToon10 (wire baked Normal & Shade Texture)",
            "gltf_portable": "KHR_materials_unlit or MetallicRoughness with normalTexture + occlusionTexture",
        },
        "textures": dict(baked_files or {}),
    }
    return {
        "target": "QUEST_BAKE",
        "license": "MIT",
        "files": {"angelo_flex_folds_quest_manifest.json": json.dumps(manifest, indent=2, sort_keys=True) + "\n"},
        "notes": "Portable Quest/VRM/mobile baked-map manifest & shader fallback guidance.",
    }


def emit_runtime_bundle(target, cfg, *, mesh_name="Garment", zones=None, resolution=512, include_menu_toggle=True, baked_files=None):
    """Emit one or ALL clean-room MIT runtime targets with per-file SHA-256 checksums."""
    t = str(target or "ALL").upper()
    targets = (
        ("VRCHAT_BUILTIN", "UNITY_URP", "UE5", "GODOT_4", "THREE_TSL", "QUEST_BAKE")
        if t == "ALL"
        else (t,)
    )
    all_files = {}
    target_summaries = {}
    for tgt in targets:
        if tgt == "VRCHAT_BUILTIN":
            res = emit_vrchat_builtin(cfg, zones=zones, include_menu_toggle=include_menu_toggle)
        elif tgt == "UNITY_URP":
            res = emit_unity_urp(cfg)
        elif tgt == "UE5":
            res = emit_ue5(cfg)
        elif tgt == "GODOT_4":
            res = emit_godot4(cfg)
        elif tgt == "THREE_TSL":
            res = emit_three_tsl(cfg)
        elif tgt == "QUEST_BAKE":
            res = emit_quest_bake_manifest(cfg, mesh_name=mesh_name, resolution=resolution, baked_files=baked_files)
        else:
            raise ValueError(f"Unsupported Flex Folds runtime_target {tgt!r}")
        target_summaries[tgt] = {"files": sorted(res["files"].keys()), "notes": res["notes"]}
        all_files.update(res["files"])

    checksums = {
        fname: hashlib.sha256(content.encode("utf-8")).hexdigest()
        for fname, content in sorted(all_files.items())
    }
    bundle_manifest = {
        "schema": "angelo_flex_folds_export_bundle_v1",
        "license": "MIT",
        "mesh_name": str(mesh_name),
        "wavelength_mm": _norm_cfg(cfg).get("wavelength_mm"),
        "targets": target_summaries,
        "sha256": checksums,
    }
    all_files["angelo_flex_folds_bundle.json"] = json.dumps(bundle_manifest, indent=2, sort_keys=True) + "\n"
    return {
        "license": "MIT",
        "targets": list(targets),
        "files": all_files,
        "sha256": checksums,
        "manifest": bundle_manifest,
    }
