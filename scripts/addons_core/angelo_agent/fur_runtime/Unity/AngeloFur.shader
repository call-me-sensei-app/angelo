// SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
// SPDX-License-Identifier: MIT
Shader "Angelo/Fur Shell URP"
{
    Properties
    {
        [MainTexture] _BaseMap("Coat", 2D) = "white" {}
        _Depth("Depth", Float) = 0.087
        _Sweep("Sweep", Vector) = (0,0.48,0,0)
        _Density("Density", Float) = 28
        _Fraction("Fraction", Float) = 0.5
    }
    SubShader
    {
        Tags { "RenderPipeline"="UniversalPipeline" "RenderType"="TransparentCutout" "Queue"="AlphaTest" }
        Pass
        {
            Tags { "LightMode"="UniversalForwardOnly" }
            ZWrite On
            Cull Back
            HLSLPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Lighting.hlsl"
            TEXTURE2D(_BaseMap);
            SAMPLER(sampler_BaseMap);
            CBUFFER_START(UnityPerMaterial)
                float4 _BaseMap_ST;
                float4 _Sweep;
                float _Depth, _Density, _Fraction;
            CBUFFER_END
            struct Input {
                float4 positionOS : POSITION;
                float3 normalOS : NORMAL;
                float4 tangentOS : TANGENT;
                float2 uv : TEXCOORD0;
            };
            struct Output {
                float4 positionCS : SV_POSITION;
                float2 uv : TEXCOORD0;
                half3 normalWS : TEXCOORD1;
                half3 toCamera : TEXCOORD2;
                half3 axisWS : TEXCOORD3;
            };
            Output vert(Input v) {
                Output o;
                float3 b = cross(v.normalOS, v.tangentOS.xyz) * v.tangentOS.w;
                float3 lean = v.tangentOS.xyz * _Sweep.x + b * _Sweep.y;
                float t = frac(abs(_Sweep.x) > abs(_Sweep.y) ? v.uv.x : v.uv.y);
                float weight = smoothstep(0.0, 0.16, min(t, 1.0 - t));
                float3 offset = _Depth * _Fraction * (v.normalOS * lerp(0.55, 1.0, weight) + lean * weight * _Fraction);
                o.positionCS = TransformObjectToHClip(v.positionOS.xyz + offset);
                o.uv = TRANSFORM_TEX(v.uv, _BaseMap);
                o.normalWS = TransformObjectToWorldNormal(v.normalOS);
                float3 axis = abs(_Sweep.x) > abs(_Sweep.y) ? v.tangentOS.xyz : b;
                o.axisWS = TransformObjectToWorldDir(axis);
                o.toCamera = GetWorldSpaceNormalizeViewDir(TransformObjectToWorld(v.positionOS.xyz + offset));
                return o;
            }
            float tuftHash(float x) {
                float p = frac(x * 0.1031);
                p *= p + 33.33;
                return frac(p * (p + p));
            }
            half4 frag(Output i) : SV_Target {
                half3 n = normalize(i.normalWS);
                float2 st = abs(_Sweep.x) > abs(_Sweep.y) ? i.uv.yx : i.uv;
                float flow = abs(_Sweep.x) > abs(_Sweep.y) ? _Sweep.x : _Sweep.y;
                half3 viewDir = normalize(i.toCamera);
                float facing = abs(dot(n, viewDir));
                // Only shape the rim. Each shell fills the interior of the one above it.
                float progress = _Fraction - facing * facing * 3.15;
                half3 coat = SAMPLE_TEXTURE2D(_BaseMap, sampler_BaseMap, i.uv).rgb;
                if (progress > 0.0) {
                    float t = frac(st.y);
                    // When looking down a lock the length axis is foreshortened. Fan out across it.
                    float side = 1.0 - smoothstep(0.48, 0.88, abs(dot(i.axisWS, viewDir)));
                    float cap = side * smoothstep(0.05, 0.17, min(t, 1.0 - t));
                    // Lean broad tufts along the flow and split each into finer points.
                    float y = st.y * _Density - clamp(flow * 3.0, -1.8, 1.8) * progress;
                    y += 0.41 * sin(y * 1.45);
                    float peak = 0.55 + tuftHash(floor(y)) * 0.58;
                    float tooth = 1.0 - abs(frac(y) * 2.0 - 1.0);
                    float split = abs(frac(y * 5.0) * 2.0 - 1.0);
                    float height = 0.32 + (peak - 0.32) * tooth - 0.20 * split;
                    // Rotate the pattern at UV poles to avoid detached concentric rings.
                    float fan = abs(frac(st.x * 38.0) * 2.0 - 1.0);
                    height = lerp(1.04 - fan * 0.59, height, cap);
                    clip(height - progress);
                }
                Light sun = GetMainLight();
                half band = smoothstep(0.38h, 0.49h, dot(n, sun.direction));
                half3 lighting = half3(0.31h, 0.23h, 0.51h)
                    + sun.color * sun.distanceAttenuation * (0.04h + band * 0.92h);
                #if defined(UNITY_COLORSPACE_GAMMA)
                    lighting = LinearToSRGB(lighting);
                #endif
                return half4(coat * lighting * (0.94 + 0.08 * _Fraction), 1);
            }
            ENDHLSL
        }
    }
}
