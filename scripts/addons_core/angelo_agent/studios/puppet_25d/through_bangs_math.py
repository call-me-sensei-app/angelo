# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python/NumPy math & MIT runtime shaders for Through-Bangs Eye/Lash/Brow Transparency (透過前髪).

Implements clean-room, perspective-exact camera-ray eye/lash/brow visibility through overhanging anime
bangs without custom engine patches (e.g., Goo Engine Set Depth):
- Only where bangs actually occlude an eye/lash/brow vertex along the active camera ray does the
  lightweight overlay pull strictly along that camera ray to ~1.5 mm in front of the bangs surface
  (0.0 px screen-space projection shift, zero perspective scaling, zero double-draw on unobstructed areas).
- Smooth view-angle profile fade attenuates the overlay cleanly as the character turns toward profile.
- Exports standalone MIT cross-engine stencil/depth-offset shaders for Unity URP, UE5, Godot 4, and Three.js.
"""

from __future__ import annotations

import json
import math
import re

import numpy as np

THROUGH_BANGS_MOD_NAME = "Angelo_ThroughBangs_GN"
THROUGH_BANGS_NG_NAME = "Angelo_ThroughBangs_GN"
THROUGH_BANGS_ALPHA_ATTR = "angelo_through_bangs_alpha"
THROUGH_BANGS_META_PROP = "angelo_through_bangs_v1"
THROUGH_BANGS_OVERLAY_PROP = "angelo_through_bangs_overlay_v1"
THROUGH_BANGS_UID_PROP = "angelo_through_bangs_uid"
THROUGH_BANGS_ROLE_PROP = "angelo_through_bangs_role"
THROUGH_BANGS_HAIR_COL_PROP = "angelo_through_bangs_hair_col"
THROUGH_BANGS_GN_VER_PROP = "angelo_through_bangs_gn_ver"
THROUGH_BANGS_GN_VERSION = 3

THROUGH_BANGS_PARTS = ("LASHES_BROWS", "LASHES_ONLY", "EYES_AND_BROWS")

_WORD_SPLIT_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z]|\d|\b)|[A-Z]?[a-z]+|\d+")

_HAIR_WORDS = frozenset({
    "hair", "bang", "bangs", "fringe", "ahoge", "locks", "lock", "strand", "strands",
    "hairwall", "haircard", "haircards", "fronthair", "sidehair", "wig", "mane",
    "ponytail", "twintail", "twintails", "pigtail", "pigtails", "bob", "bun",
    "braid", "braids", "tress", "tresses", "chignon", "curls",
})
_HAIR_CJK = ("髪", "前髪", "横髪", "後髪", "アホ毛", "ヘア")

_EYE_KIT_WORDS = frozenset({
    "eye", "eyes", "eyekit", "lash", "lashes", "eyelash", "eyelashes",
    "brow", "brows", "eyebrow", "eyebrows", "iris", "pupil", "sclera",
})
_EYE_KIT_CJK = ("目", "瞳", "眉", "眉毛", "まつ毛", "睫毛", "アイ")

_LASH_BROW_WORDS = frozenset({
    "lash", "lashes", "eyelash", "eyelashes", "eyeline", "eyeliner", "crease",
    "brow", "brows", "eyebrow", "eyebrows",
})
_LASH_ONLY_WORDS = frozenset({
    "lash", "lashes", "eyelash", "eyelashes", "eyeline", "eyeliner",
})
_EYE_CONTOUR_WORDS = frozenset({
    "eye", "eyes", "iris", "pupil", "sclera", "highlight",
})


def _sanitize_ident(name: str) -> str:
    """Keep only the first line and safe identifier characters to prevent comment/code injection."""
    first_line = re.split(r"[\r\n]", str(name or "AnimeCharacter"), maxsplit=1)[0]
    cleaned = re.sub(r"[^A-Za-z0-9_.\- ]+", "", first_line).strip()
    return cleaned[:64] or "AnimeCharacter"


def _token_words(name: str) -> set[str]:
    return {w.lower() for w in _WORD_SPLIT_RE.findall(str(name or ""))}


def is_bangs_hair_name(name: str) -> bool:
    """Word-boundary + camelCase + CJK detector for hair/bangs objects (avoids false positives)."""
    raw = str(name or "")
    if any(tok in raw for tok in _HAIR_CJK):
        return True
    return bool(_token_words(raw) & _HAIR_WORDS)


def is_eye_lash_brow_name(name: str) -> bool:
    """Word-boundary + camelCase + CJK detector for eye/lash/brow objects."""
    raw = str(name or "")
    if any(tok in raw for tok in _EYE_KIT_CJK):
        return True
    return bool(_token_words(raw) & _EYE_KIT_WORDS)


def match_overlay_part_name(name: str, parts: str = "LASHES_BROWS") -> bool:
    """Return True if a vertex group or material name belongs to ``parts``."""
    raw = str(name or "")
    mode = str(parts or "LASHES_BROWS").upper()
    words = _token_words(raw)
    if mode == "LASHES_ONLY":
        return bool(words & _LASH_ONLY_WORDS) or any(t in raw for t in ("まつ毛", "睫毛"))
    if mode == "EYES_AND_BROWS":
        return bool(words & (_LASH_BROW_WORDS | _EYE_CONTOUR_WORDS)) or any(t in raw for t in _EYE_KIT_CJK)
    return bool(words & _LASH_BROW_WORDS) or any(t in raw for t in ("まつ毛", "睫毛", "眉"))


def compute_profile_fade(
    head_forward_w: np.ndarray,
    view_to_cam_w: np.ndarray,
    *,
    fade_start_deg: float = 45.0,
    fade_end_deg: float = 78.0,
) -> np.ndarray:
    """Smoothstep view-angle fade: 1.0 within ``fade_start_deg`` of head front, 0.0 beyond ``fade_end_deg``."""
    fwd = np.asarray(head_forward_w, dtype=np.float64)
    fn = float(np.linalg.norm(fwd))
    if fn < 1e-8:
        return np.ones(np.shape(view_to_cam_w)[:-1], dtype=np.float64)
    fwd = fwd / fn
    v = np.asarray(view_to_cam_w, dtype=np.float64)
    vn = np.linalg.norm(v, axis=-1, keepdims=True)
    v_unit = np.where(vn > 1e-8, v / np.maximum(vn, 1e-8), fwd)
    facing = np.sum(v_unit * fwd, axis=-1)
    c_hi = math.cos(math.radians(float(min(fade_start_deg, fade_end_deg - 1.0))))
    c_lo = math.cos(math.radians(float(max(fade_end_deg, fade_start_deg + 1.0))))
    t = np.clip((facing - c_lo) / max(c_hi - c_lo, 1e-6), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def solve_camera_ray_through_bangs(
    points_w: np.ndarray,
    cam_pos_w: np.ndarray,
    hair_hit_mask: np.ndarray,
    hair_hit_dist: np.ndarray,
    *,
    head_forward_w: np.ndarray | None = None,
    opacity: float = 0.48,
    surface_offset_m: float = 0.0015,
    max_hair_depth_m: float = 0.14,
    fade_start_deg: float = 45.0,
    fade_end_deg: float = 78.0,
    enabled: bool = True,
    is_orthographic: bool = False,
    cam_forward_w: np.ndarray | None = None,
    is_panoramic: bool = False,
) -> tuple[np.ndarray, np.ndarray]:
    """Exact pure-NumPy mirror of ``Angelo_ThroughBangs_GN``.

    Pulls only bangs-occluded vertices strictly along their camera view ray (perspective pinhole
    ray ``cam_pos_w -> p_w`` or parallel orthographic camera-forward ray) to
    ``max(0.005, d_hit - surface_offset_m)``, guaranteeing **0.0 px screen-space shift** under
    perspective and orthographic cameras while cleanly disabling on panoramic cameras.
    """
    pts = np.asarray(points_w, dtype=np.float64)
    n = len(pts)
    if n == 0 or not enabled or is_panoramic:
        return pts.copy(), np.zeros((n,), dtype=np.float64)

    cam = np.asarray(cam_pos_w, dtype=np.float64).reshape(1, 3)
    if is_orthographic:
        if cam_forward_w is None:
            fwd = np.array([0.0, 1.0, 0.0], dtype=np.float64)
        else:
            fwd = np.asarray(cam_forward_w, dtype=np.float64).reshape(3)
            fn = float(np.linalg.norm(fwd))
            fwd = fwd / max(fn, 1e-8)
        ray_dir = np.tile(fwd[None, :], (n, 1))
        dist_v = np.sum((pts - cam) * ray_dir, axis=1)
        ray_origin = pts - ray_dir * dist_v[:, None]
    else:
        vec = pts - cam
        dist_v = np.linalg.norm(vec, axis=1)
        safe_dist = np.maximum(dist_v, 1e-8)
        ray_dir = vec / safe_dist[:, None]
        ray_origin = np.broadcast_to(cam, (n, 3))

    hit = np.asarray(hair_hit_mask, dtype=bool).reshape(n)
    d_hit = np.asarray(hair_hit_dist, dtype=np.float64).reshape(n)
    depth_gap = dist_v - d_hit

    occluded = (
        hit
        & (dist_v > 0.01)
        & (d_hit > 0.005)
        & (depth_gap > 0.0)
        & (depth_gap <= float(max(max_hair_depth_m, 1e-4)))
    )

    d_new = np.maximum(0.005, d_hit - float(max(surface_offset_m, 0.0)))
    pulled = ray_origin + ray_dir * d_new[:, None]
    out_pts = np.where(occluded[:, None], pulled, pts)

    if head_forward_w is not None:
        fade = compute_profile_fade(
            head_forward_w, -ray_dir,
            fade_start_deg=fade_start_deg, fade_end_deg=fade_end_deg,
        )
    else:
        fade = np.ones((n,), dtype=np.float64)

    alpha = np.where(occluded, float(np.clip(opacity, 0.0, 1.0)) * fade, 0.0)
    return out_pts, alpha


def generate_engine_through_bangs_shaders(
    rig_name: str = "AnimeCharacter",
    *,
    opacity: float = 0.48,
    fade_start_deg: float = 45.0,
    fade_end_deg: float = 78.0,
    stencil_ref: int = 7,
    max_hair_depth_m: float = 0.14,
    surface_offset_mm: float = 1.5,
    parts: str = "LASHES_BROWS",
    tint_color=None,
) -> dict[str, str]:
    """Generate clean-room MIT runtime through-bangs shaders for Unity URP, UE5, Godot 4 & Three.js."""
    safe_name = _sanitize_ident(rig_name)
    op = float(np.clip(opacity, 0.0, 1.0))
    c_hi = math.cos(math.radians(float(min(fade_start_deg, fade_end_deg - 1.0))))
    c_lo = math.cos(math.radians(float(max(fade_end_deg, fade_start_deg + 1.0))))
    sref = int(max(1, min(255, stencil_ref)))
    max_d = float(max(0.01, min(0.50, max_hair_depth_m)))
    max_d_cm = max_d * 100.0
    tc = [float(c) for c in tint_color[:3]] if (tint_color is not None and len(tint_color) >= 3) else [0.12, 0.10, 0.16]

    unity_hlsl = f"""// SPDX-License-Identifier: MIT
// Angelo Through-Bangs (透過前髪) Eye/Lash/Brow Overlay — Unity URP Stencil + Depth Shader
// Target Rig: {safe_name}
//
// Pass order:
//   1. Render Opaque Body/Face/Eyes normally (Queue = Geometry).
//   2. Render Hair/Bangs with the companion Stencil Writer pass (or add
//      `Stencil {{ Ref {sref}; Comp Always; Pass Replace; ZFail Keep; }}` to your Hair URP pass
//      at Queue = Geometry+10 so only visible bangs closer than the face stamp stencil {sref}).
//   3. Render this Eye/Lash/Brow overlay at Queue = Transparent+10 with ZTest Greater & Stencil Equal {sref}
//      plus bounded _MaxHairDepth depth-gap gating against _CameraDepthTexture so distant objects never X-ray.

Shader "Angelo/ThroughBangsEyeOverlay"
{{
    Properties
    {{
        _BaseMap ("Base Map", 2D) = "white" {{}}
        _BaseColor ("Overlay Tint", Color) = ({tc[0]:.4f}, {tc[1]:.4f}, {tc[2]:.4f}, 1.0)
        _Opacity ("Through-Bangs Opacity", Range(0.0, 1.0)) = {op:.4f}
        _MaxHairDepth ("Max Hair Depth Gap (m)", Range(0.01, 0.50)) = {max_d:.4f}
        _HeadForwardWS ("Head Forward WS", Vector) = (0, 0, 1, 0)
        _FadeStartCos ("Profile Fade Start Cos", Float) = {c_hi:.5f}
        _FadeEndCos ("Profile Fade End Cos", Float) = {c_lo:.5f}
    }}
    SubShader
    {{
        Tags {{ "RenderPipeline"="UniversalPipeline" "Queue"="Transparent+10" "RenderType"="Transparent" }}
        Pass
        {{
            Name "ThroughBangsOverlay"
            Cull Off
            ZWrite Off
            ZTest Greater
            Blend SrcAlpha OneMinusSrcAlpha
            Stencil
            {{
                Ref {sref}
                Comp Equal
                Pass Keep
            }}
            HLSLPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/DeclareDepthTexture.hlsl"

            struct Attributes {{ float4 positionOS : POSITION; float2 uv : TEXCOORD0; }};
            struct Varyings {{ float4 positionCS : SV_POSITION; float2 uv : TEXCOORD0; float3 posWS : TEXCOORD1; float eyeDepth : TEXCOORD2; }};

            TEXTURE2D(_BaseMap); SAMPLER(sampler_BaseMap);
            CBUFFER_START(UnityPerMaterial)
                float4 _BaseColor;
                float _Opacity;
                float _MaxHairDepth;
                float4 _HeadForwardWS;
                float _FadeStartCos;
                float _FadeEndCos;
            CBUFFER_END

            Varyings vert(Attributes IN)
            {{
                Varyings OUT;
                float3 posWS = TransformObjectToWorld(IN.positionOS.xyz);
                float3 posVS = TransformWorldToView(posWS);
                OUT.posWS = posWS;
                OUT.eyeDepth = -posVS.z;
                OUT.positionCS = TransformWorldToHClip(posWS);
                OUT.uv = IN.uv;
                return OUT;
            }}

            half4 frag(Varyings IN) : SV_Target
            {{
                float2 screenUV = GetNormalizedScreenSpaceUV(IN.positionCS);
                float rawDepth = SampleSceneDepth(screenUV);
                float sceneEyeDepth = LinearEyeDepth(rawDepth, _ZBufferParams);
                float gap = IN.eyeDepth - sceneEyeDepth;
                float depthGate = (gap > 0.0005 && gap <= _MaxHairDepth) ? 1.0 : 0.0;

                float3 viewDir = normalize(GetWorldSpaceViewDir(IN.posWS));
                float3 headFwd = normalize(_HeadForwardWS.xyz);
                float facing = dot(headFwd, viewDir);
                float profileFade = smoothstep(_FadeEndCos, _FadeStartCos, facing);

                half4 tex = SAMPLE_TEXTURE2D(_BaseMap, sampler_BaseMap, IN.uv) * (half4)_BaseColor;
                half alpha = tex.a * (half)(_Opacity * profileFade * depthGate);
                return half4(tex.rgb, alpha);
            }}
            ENDHLSL
        }}
    }}
}}

// Companion pass to include in your URP Hair/Bangs material (or via URP RenderObjects override):
// Pass {{
//     Name "AngeloHairStencilWrite"
//     Tags {{ "Queue"="Geometry+10" }}
//     ZTest LEqual
//     ZWrite On
//     ColorMask 0
//     Stencil {{ Ref {sref}; Comp Always; Pass Replace; ZFail Keep; }}
// }}
"""

    ue5_hlsl = f"""// SPDX-License-Identifier: MIT
// Angelo Through-Bangs (透過前髪) Eye/Lash/Brow Overlay — Unreal Engine 5 Custom HLSL (LWC-Safe)
// Target Rig: {safe_name}
//
// Setup:
//   1. Enable Render CustomDepth Pass on the Hair/Bangs mesh with CustomDepth Stencil Value = {sref}.
//   2. On the Eye/Lash/Brow Translucent overlay material (Disable Depth Test = true), wire:
//      - CustomStencil   <- SceneTexture:CustomStencil (R)
//      - CustomDepthCm   <- SceneTexture:CustomDepth (R, linear cm)
//      - SceneDepthCm    <- SceneTexture:SceneDepth (R, linear cm)
//      - PixelDepthCm    <- PixelDepth node (linear cm)
//      - CameraVectorWS  <- CameraVector node (LWC-safe unit float3 from pixel to camera)
//      - HeadForwardWS   <- Material Parameter (unit float3 world-space Head forward)
//      - Opacity         <- {op:.4f}
//      - HairStencilRef  <- {float(sref):.1f}
//      - MaxHairDepthCm  <- {max_d_cm:.2f}

float isHairStencil = (abs(CustomStencil - HairStencilRef) < 0.5) ? 1.0 : 0.0;
// Confirm the hair in CustomDepth is actually the nearest visible surface (blocks foreground non-hair X-ray)
// and lies strictly in front of the eye within MaxHairDepthCm (blocks back-hair bleed).
float hairIsVisible = (abs(CustomDepthCm - SceneDepthCm) < 1.5) ? 1.0 : 0.0;
float gapCm = PixelDepthCm - CustomDepthCm;
float isOccluded = (gapCm > 0.1 && gapCm <= MaxHairDepthCm) ? 1.0 : 0.0;

float3 viewDir = normalize(CameraVectorWS);
float3 headFwd = normalize(HeadForwardWS);
float facing = dot(headFwd, viewDir);
float profileFade = smoothstep({c_lo:.5f}, {c_hi:.5f}, facing);
return saturate(Opacity * isHairStencil * hairIsVisible * isOccluded * profileFade);
"""

    godot_shader = f"""// SPDX-License-Identifier: MIT
// Angelo Through-Bangs (透過前髪) Eye/Lash/Brow Overlay — Godot 4 Spatial Shader
// Target Rig: {safe_name}
// Render on a lash/brow overlay mesh with render_priority = 12 (after opaque bangs).
// Supply an optional SubViewport hair_mask_tex (white where front hair is visible) so non-hair
// foreground surfaces (nose bridge, hands) never trigger X-ray visibility.

shader_type spatial;
render_mode unshaded, depth_test_disabled, depth_draw_never, cull_disabled, blend_mix;

uniform sampler2D albedo_tex : source_color, hint_default_white;
uniform sampler2D hair_mask_tex : hint_default_white, filter_nearest;
uniform vec4 tint_color : source_color = vec4({tc[0]:.4f}, {tc[1]:.4f}, {tc[2]:.4f}, 1.0);
uniform float opacity : hint_range(0.0, 1.0) = {op:.4f};
uniform vec3 head_forward_ws = vec3(0.0, 0.0, 1.0);
uniform float fade_start_cos = {c_hi:.5f};
uniform float fade_end_cos = {c_lo:.5f};
uniform float max_hair_depth = {max_d:.4f};
uniform sampler2D depth_tex : hint_depth_texture, filter_nearest;

varying vec3 v_world_pos;

void vertex() {{
    v_world_pos = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
}}

void fragment() {{
    float scene_depth = texture(depth_tex, SCREEN_UV).r;
#if CURRENT_RENDERER == RENDERER_COMPATIBILITY
    vec4 ndc = vec4(SCREEN_UV * 2.0 - 1.0, scene_depth * 2.0 - 1.0, 1.0);
#else
    vec4 ndc = vec4(SCREEN_UV * 2.0 - 1.0, scene_depth, 1.0);
#endif
    vec4 view_scene = INV_PROJECTION_MATRIX * ndc;
    view_scene.xyz /= max(abs(view_scene.w), 1e-6);
    float eye_z = -VERTEX.z;
    float occluder_z = -view_scene.z;
    float gap = eye_z - occluder_z;
    float hair_cov = texture(hair_mask_tex, SCREEN_UV).r;
    float occluded = (gap > 0.001 && gap <= max_hair_depth && hair_cov > 0.5) ? 1.0 : 0.0;

    vec3 cam_ws = INV_VIEW_MATRIX[3].xyz;
    vec3 view_dir = normalize(cam_ws - v_world_pos);
    float facing = dot(normalize(head_forward_ws), view_dir);
    float profile_fade = smoothstep(fade_end_cos, fade_start_cos, facing);

    vec4 col = texture(albedo_tex, UV) * tint_color;
    ALBEDO = col.rgb;
    ALPHA = col.a * opacity * occluded * profile_fade;
}}
"""

    three_js = f"""// SPDX-License-Identifier: MIT
// Angelo Through-Bangs (透過前髪) Eye/Lash/Brow Overlay — Three.js Stencil + Depth Helper (Zero-Alloc)
// Target Rig: {safe_name}
// Requires WebGLRenderer({{ stencil: true }}).

import * as THREE from 'three';

const _tmpView = new THREE.Vector3();
const _tmpObjPos = new THREE.Vector3();
const _tmpFwd = new THREE.Vector3();

/**
 * Configure a Three.js hair/bangs material to write stencil ref {sref} only where hair passes depth,
 * and an eye/lash/brow overlay material to blend strictly where hair is closer than the eye
 * (depthTest = true, depthFunc = THREE.GreaterDepth, stencil == {sref}, renderOrder = 20).
 */
export function setupAngeloThroughBangs(hairMaterial, overlayMaterial, {{
  opacity = {op:.4f},
  stencilRef = {sref},
  fadeStartCos = {c_hi:.5f},
  fadeEndCos = {c_lo:.5f},
  renderer = null,
  hairMesh = null,
  overlayMesh = null,
}} = {{}}) {{
  if (renderer && renderer.getContextAttributes && renderer.getContextAttributes()?.stencil === false) {{
    console.warn('[AngeloThroughBangs] WebGLRenderer was created without stencil:true; stencil masking will not run.');
  }}
  hairMaterial.stencilWrite = true;
  hairMaterial.stencilRef = stencilRef;
  hairMaterial.stencilFunc = THREE.AlwaysStencilFunc;
  hairMaterial.stencilZPass = THREE.ReplaceStencilOp;
  hairMaterial.stencilZFail = THREE.KeepStencilOp;

  overlayMaterial.transparent = true;
  overlayMaterial.depthWrite = false;
  overlayMaterial.depthTest = true;
  overlayMaterial.depthFunc = THREE.GreaterDepth;
  overlayMaterial.stencilWrite = true;
  overlayMaterial.stencilRef = stencilRef;
  overlayMaterial.stencilFunc = THREE.EqualStencilFunc;
  overlayMaterial.stencilZPass = THREE.KeepStencilOp;

  if (hairMesh) hairMesh.renderOrder = 10;
  if (overlayMesh) overlayMesh.renderOrder = 20;

  const uniforms = {{
    uAngeloBaseOpacity: {{ value: opacity }},
    uAngeloThroughBangsOpacity: {{ value: opacity }},
    uAngeloHeadForwardWS: {{ value: new THREE.Vector3(0, 0, 1) }},
    uAngeloFadeStartCos: {{ value: fadeStartCos }},
    uAngeloFadeEndCos: {{ value: fadeEndCos }},
  }};
  overlayMaterial.userData.angeloThroughBangsUniforms = uniforms;
  overlayMaterial.opacity = opacity;
  return uniforms;
}}

/** Update profile fade opacity per frame with zero heap allocations. */
export function updateAngeloThroughBangs(overlayMesh, camera, headForwardWS, baseOpacity = null) {{
  const mat = overlayMesh?.material;
  const u = mat?.userData?.angeloThroughBangsUniforms;
  if (!u || !camera || !headForwardWS) return;
  overlayMesh.getWorldPosition(_tmpObjPos);
  if (camera.isOrthographicCamera) {{
    camera.getWorldDirection(_tmpView).negate().normalize();
  }} else {{
    camera.getWorldPosition(_tmpView).sub(_tmpObjPos).normalize();
  }}
  _tmpFwd.copy(headForwardWS).normalize();
  const facing = _tmpFwd.dot(_tmpView);
  const lo = u.uAngeloFadeEndCos.value;
  const hi = u.uAngeloFadeStartCos.value;
  const t = Math.min(1, Math.max(0, (facing - lo) / Math.max(hi - lo, 1e-6)));
  const fade = t * t * (3 - 2 * t);
  const effectiveBase = baseOpacity !== null ? baseOpacity : u.uAngeloBaseOpacity.value;
  mat.opacity = effectiveBase * fade;
  u.uAngeloThroughBangsOpacity.value = mat.opacity;
}}
"""

    manifest = json.dumps({
        "schema": "angelo_through_bangs_shaders_v1",
        "license": "MIT",
        "rig_name": safe_name,
        "defaults": {
            "opacity": round(op, 4),
            "surface_offset_mm": round(float(surface_offset_mm), 3),
            "max_hair_depth_m": round(max_d, 4),
            "fade_start_deg": float(fade_start_deg),
            "fade_end_deg": float(fade_end_deg),
            "stencil_ref": sref,
            "parts": str(parts or "LASHES_BROWS").upper(),
            "tint_color": [round(v, 4) for v in tc],
        },
        "files": [
            "AngeloThroughBangs_UnityURP.shader",
            "AngeloThroughBangs_UE5.hlsl",
            "angelo_through_bangs.gdshader",
            "angeloThroughBangs.js",
        ],
    }, indent=2)

    return {
        "AngeloThroughBangs_UnityURP.shader": unity_hlsl,
        "AngeloThroughBangs_UE5.hlsl": ue5_hlsl,
        "angelo_through_bangs.gdshader": godot_shader,
        "angeloThroughBangs.js": three_js,
        "angelo_through_bangs_manifest.json": manifest,
    }
