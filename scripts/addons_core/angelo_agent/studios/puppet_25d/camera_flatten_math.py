# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python/NumPy math & MIT runtime vertex shaders for dynamic 360° Camera-Axis Perspective Flattening.

Implements the Guilty Gear / wide-angle anime facial-distortion correction technique cleanly in-house:
compressing a character's head+hair (with smooth neck-to-collar masking) or whole body along the active
camera's viewing axis so close-up wide-angle lenses (e.g. 16–28 mm) project facial features with exact
telephoto/portrait proportions (e.g. 85–135 mm) while preserving true-3D shading normals and depth order.
"""

from __future__ import annotations

import json
import re

import numpy as np

CAMERA_FLATTEN_MOD_NAME = "Angelo_CameraFlatten_GN"
CAMERA_FLATTEN_NG_NAME = "Angelo_CameraFlatten_GN"
CAMERA_FLATTEN_MASK_VG = "Angelo_CamFlatten_Mask"
CAMERA_FLATTEN_MASK_ATTR = "angelo_cam_flatten_mask"
CAMERA_FLATTEN_META_PROP = "angelo_camera_flatten_v1"
CAMERA_FLATTEN_LINK_PROP = "angelo_camera_flatten_link_v1"
CAMERA_FLATTEN_UID_PROP = "angelo_camera_flatten_uid"
CAMERA_FLATTEN_GN_VER_PROP = "angelo_camera_flatten_gn_ver"
CAMERA_FLATTEN_GN_VERSION = 2
FLATTEN_MAX_SAFE = 0.95

FLATTEN_MODES = ("AUTO_FOV", "MANUAL")
FLATTEN_AXIS_MODES = ("CAMERA_Z", "TO_CAMERA")
FLATTEN_REGION_MODES = ("HEAD", "WHOLE", "CUSTOM_VGROUP")


def _sanitize_ident(name: str) -> str:
    """Keep only the first line and safe identifier characters to prevent comment/code injection."""
    first_line = re.split(r"[\r\n]", str(name or "AnimeCharacter"), maxsplit=1)[0]
    cleaned = re.sub(r"[^A-Za-z0-9_.\- ]+", "", first_line).strip()
    return cleaned[:64] or "AnimeCharacter"


def _smoothstep(edge0: float, edge1: float, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - edge0) / max(edge1 - edge0, 1e-6), 0.0, 1.0)
    return (t * t * (3.0 - 2.0 * t)).astype(np.float32)


def compute_blender_sensor_long_mm(
    *,
    sensor_fit: str = "AUTO",
    sensor_width_mm: float = 36.0,
    sensor_height_mm: float = 24.0,
    aspect: float = 16.0 / 9.0,
) -> float:
    """Replicate Blender ``node_geo_camera_info.cc:compute_sensor_size()`` and return ``max(Sensor.x, Sensor.y)``.

    Using the long edge (``max(sx, sy)``) matches ``36 mm`` full-frame focal equivalence identically across
    landscape (16:9, 3:2, 2.39:1), square (1:1), and portrait (9:16) frames and matches ``18 * min(|P00|, |P11|)``.
    """
    asp = max(float(aspect), 1e-4)
    fit = str(sensor_fit or "AUTO").upper()
    sw = max(float(sensor_width_mm), 1e-4)
    sh = max(float(sensor_height_mm), 1e-4)
    if fit == "HORIZONTAL" or (fit == "AUTO" and asp >= 1.0):
        sx, sy = sw, sw / asp
    elif fit == "VERTICAL":
        sx, sy = sh * asp, sh
    else:
        # AUTO with portrait aspect (< 1.0): Blender fits sensor_width along the vertical (longer) axis.
        sx, sy = sw * asp, sw
    return float(max(sx, sy))


def compute_effective_flatten(
    *,
    flatten_mode: str = "AUTO_FOV",
    flatten_amount: float = 0.80,
    target_focal_mm: float = 85.0,
    strength: float = 1.0,
    camera_focal_mm: float = 24.0,
    camera_sensor_width_mm: float = 36.0,
    camera_sensor_long_mm: float | None = None,
    camera_is_ortho: bool = False,
    camera_is_pano: bool = False,
    has_camera: bool = True,
    has_pivot: bool = True,
    enabled: bool = True,
    distance_falloff_m: float = 0.0,
    camera_pivot_dist_m: float | None = None,
    max_flatten: float = FLATTEN_MAX_SAFE,
) -> float:
    """Compute effective camera-axis depth compression ``k in [0, max_flatten]`` matching ``Angelo_CameraFlatten_GN``.

    Optical telephoto identity (for ``axis_mode='CAMERA_Z'`` and ``distance_falloff_m=0``):
    A perspective camera with 35mm-equivalent long-edge focal length ``F_eq`` flattens depth by
    ``1 - F_eq / F_target``, making a wide-angle shot project facial coordinates pixel-for-pixel identically
    to a telephoto lens of focal length ``F_target`` at the same framing size, while automatically returning
    ``0`` for telephoto lenses (``F_eq >= F_target``), orthographic/panoramic cameras, or missing camera/pivot.

    When ``distance_falloff_m > 0`` and ``camera_pivot_dist_m`` is given, ``AUTO_FOV`` smoothly attenuates
    flattening as the camera pulls farther away than ``distance_falloff_m``:
    ``att = 1 / (1 + max(0, dist / falloff - 1)^2)``.
    """
    cap = float(np.clip(max_flatten, 0.0, FLATTEN_MAX_SAFE))
    if not enabled or not has_camera or not has_pivot:
        return 0.0
    mode = str(flatten_mode or "AUTO_FOV").upper()
    s = float(np.clip(strength, 0.0, 2.0))
    if mode == "AUTO_FOV":
        if camera_is_ortho or camera_is_pano:
            raw = 0.0
        else:
            sensor_long = float(camera_sensor_long_mm) if camera_sensor_long_mm is not None else float(camera_sensor_width_mm)
            sl = max(sensor_long, 1e-4)
            f_eq = max(float(camera_focal_mm), 0.0) * (36.0 / sl)
            f_tgt = max(float(target_focal_mm), 1.0)
            raw = float(np.clip(1.0 - (f_eq / f_tgt), 0.0, cap))
            falloff = max(float(distance_falloff_m or 0.0), 0.0)
            if falloff > 1e-4 and camera_pivot_dist_m is not None:
                excess = max(0.0, float(camera_pivot_dist_m) / falloff - 1.0)
                raw *= 1.0 / (1.0 + excess * excess)
    else:
        raw = float(np.clip(flatten_amount, 0.0, cap))
    return float(np.clip(raw * s, 0.0, cap))


def compute_camera_flatten_mask(
    verts_frame: np.ndarray,
    frame: dict,
    *,
    region_mode: str = "HEAD",
    neck_feather: float = 0.38,
    head_weights: np.ndarray | None = None,
    is_linked_part: bool = False,
) -> np.ndarray:
    """Compute smooth per-vertex camera-flatten weights in ``[0, 1]`` in the shared metric head frame.

    Both primary AND linked meshes are evaluated in the exact same head frame with the exact same neck
    transition ``[neck_z, neck_z + feather_h]`` so hair/face/neck never separate at the neck seam.
    - ``WHOLE``: uniform ``1.0`` (classic Guilty Gear full-character flattening).
    - ``HEAD``: smooth ``0 -> 1`` transition above ``neck_z`` so jacket collars and torsos remain 3D;
      when ``head_weights`` (Head bone + ALL recursive descendant bones: jaw, eyes, teeth, tongue, hair
      spring bones) are present, high collars weighted to Spine/Chest stay strictly ``0.0`` even above ``neck_z``.
    """
    v = np.asarray(verts_frame, dtype=np.float32)
    n_v = len(v)
    if n_v == 0:
        return np.zeros((0,), dtype=np.float32)

    rmode = str(region_mode or "HEAD").upper()
    if rmode == "WHOLE":
        return np.ones((n_v,), dtype=np.float32)

    cx, cy, _cz = frame["center"]
    rx, ry, rz = frame["radii"]
    neck_z = float(frame["neck_z"])
    feather_h = max(float(np.clip(neck_feather, 0.05, 1.5)) * max(float(rz), 0.05), 0.015)

    # Identical smooth neck ramp for primary & linked meshes -> zero seam separation at neck_z!
    z_mask = _smoothstep(neck_z, neck_z + feather_h, v[:, 2])

    if not is_linked_part and frame.get("is_full_body"):
        nx = (v[:, 0] - cx) / max(float(rx), 1e-4)
        ny = (v[:, 1] - cy) / max(float(ry), 1e-4)
        radial_xy = np.sqrt(nx * nx + ny * ny)
        lat_mask = 1.0 - _smoothstep(1.35, 1.85, radial_xy)
        geo_mask = (z_mask * lat_mask).astype(np.float32)
    else:
        geo_mask = z_mask

    if head_weights is not None and len(head_weights) == n_v:
        hw = np.clip(np.asarray(head_weights, dtype=np.float32), 0.0, 1.0)
        if float(hw.max()) > 0.25:
            # High collars/hoodies weighted to Spine/Chest have hw == 0 -> stay full 3D!
            # Head + all child bones (eyes/jaw/teeth/hair chains) have hw == 1 -> stay 1.0 in lockstep!
            bone_gate = np.clip(hw * 1.25, 0.0, 1.0)
            return (geo_mask * bone_gate).astype(np.float32)

    return geo_mask.astype(np.float32)


def flatten_points_world(
    points_world: np.ndarray,
    pivot_world: np.ndarray | tuple[float, float, float],
    camera_pos_world: np.ndarray | tuple[float, float, float],
    camera_forward_world: np.ndarray | tuple[float, float, float],
    mask: np.ndarray,
    *,
    effective_flatten: float,
    axis_mode: str = "CAMERA_Z",
) -> np.ndarray:
    """Analytical world-space camera-axis flattening matching ``Angelo_CameraFlatten_GN`` bit-for-bit."""
    pts = np.asarray(points_world, dtype=np.float64)
    piv = np.asarray(pivot_world, dtype=np.float64).reshape(3)
    cpos = np.asarray(camera_pos_world, dtype=np.float64).reshape(3)
    cfwd = np.asarray(camera_forward_world, dtype=np.float64).reshape(3)
    m = np.clip(np.asarray(mask, dtype=np.float64).reshape(-1), 0.0, 1.0)
    k = float(np.clip(effective_flatten, 0.0, FLATTEN_MAX_SAFE))
    if len(pts) == 0 or k <= 0.0:
        return pts.copy()

    fwd_len = float(np.linalg.norm(cfwd))
    fwd_u = (cfwd / fwd_len) if fwd_len > 1e-8 else np.array([0.0, 1.0, 0.0], dtype=np.float64)
    if str(axis_mode or "CAMERA_Z").upper() == "TO_CAMERA":
        to_piv = piv - cpos
        tp_len = float(np.linalg.norm(to_piv))
        axis = (to_piv / tp_len) if tp_len > 1e-5 else fwd_u
    else:
        axis = fwd_u

    rel = pts - piv[None, :]
    depth = rel @ axis
    shift = (k * m * depth)[:, None] * axis[None, :]
    return pts - shift


def auto_fov_focal_from_projection(p00: float, p11: float) -> float:
    """Unified 35mm-equivalent long-edge focal length (mm) from perspective projection entries ``P[0][0]``, ``P[1][1]``.

    ``18.0 * min(|P[0][0]|, |P[1][1]|)`` agrees with Blender ``FocalLength * 36 / max(Sensor.x, Sensor.y)``
    across ALL aspect ratios: 16:9, 3:2, 1:1, 9:16 portrait, and 2.39:1 Cinemascope.
    """
    return 18.0 * min(abs(float(p00)), abs(float(p11)))


def generate_engine_camera_flatten_shaders(
    rig_name: str = "AnimeCharacter",
    *,
    flatten_mode: str = "AUTO_FOV",
    flatten_amount: float = 0.80,
    target_focal_mm: float = 85.0,
    strength: float = 1.0,
    axis_mode: str = "CAMERA_Z",
    distance_falloff_m: float = 0.0,
) -> dict[str, str]:
    """Generate clean-room MIT cross-engine runtime vertex shaders + pivot drivers for Unity, UE5, Godot 4 & Three.js.

    All four engines share the exact same long-edge 35mm-equivalent Auto-FOV formula
    (``18.0 * min(|P[0][0]|, |P[1][1]|)``), guard shadow passes from light-space flattening, and leave vertex
    shading normals untouched so 3D cel/toon lighting & rim highlights stay crisp.
    """
    safe_rig = _sanitize_ident(rig_name)
    auto_fov_flag = 1 if str(flatten_mode or "AUTO_FOV").upper() == "AUTO_FOV" else 0
    radial_flag = 1 if str(axis_mode or "CAMERA_Z").upper() == "TO_CAMERA" else 0
    f_amt = float(np.clip(flatten_amount, 0.0, FLATTEN_MAX_SAFE))
    f_tgt = float(np.clip(target_focal_mm, 35.0, 300.0))
    f_str = float(np.clip(strength, 0.0, 2.0))
    f_dist = float(np.clip(distance_falloff_m or 0.0, 0.0, 50.0))

    unity_hlsl = f"""// SPDX-License-Identifier: MIT
// Generated by Angelo v4.1.0 — Dynamic Camera-Axis Perspective Flattening ({safe_rig})
// Unity URP / Built-in HLSL & Shader Graph Custom Function (preserves pre-flatten normals!).
//
// Shader Graph wiring:
//   - Feed OutPositionOS -> Vertex Master Stack "Position" (Object Space!).
//   - Leave Normal untouched so cel/toon shading stays 3D-accurate.
//   - Attach AngeloCameraFlattenDriver.cs to push _AngeloFlattenPivotWS, _AngeloFlattenCamPosWS,
//     and _AngeloFlattenCamFwdWS from the Head bone & main camera every LateUpdate.
#ifndef ANGELO_CAMERA_FLATTEN_INCLUDED
#define ANGELO_CAMERA_FLATTEN_INCLUDED

void AngeloCameraFlatten_float(
    float3 PositionWS,
    float3 PivotWS,
    float3 CameraPosWS,
    float3 CameraFwdWS,
    float Mask,
    float Strength,
    float ManualFlatten,
    float TargetFocalMm,
    float AutoFov,
    float RadialToCamera,
    float DistanceFalloffM,
    out float3 OutPositionOS,
    out float3 OutPositionWS)
{{
    // Defaults: Strength={f_str:.3f}, ManualFlatten={f_amt:.3f}, TargetFocalMm={f_tgt:.1f}, AutoFov={auto_fov_flag}, RadialToCamera={radial_flag}, DistanceFalloffM={f_dist:.2f}
#if defined(SHADERPASS_SHADOWCASTER) || defined(UNITY_PASS_SHADOWCASTER)
    OutPositionWS = PositionWS;
    OutPositionOS = TransformWorldToObject(PositionWS);
    return;
#endif

    float fwdLenSq = dot(CameraFwdWS, CameraFwdWS);
    float3 camFwd = (fwdLenSq > 1e-8) ? (CameraFwdWS * rsqrt(fwdLenSq)) : normalize(-UNITY_MATRIX_V[2].xyz);
    float3 camPos = (fwdLenSq > 1e-8) ? CameraPosWS : _WorldSpaceCameraPos.xyz;

    float3 axis = camFwd;
    float3 toPiv = PivotWS - camPos;
    float distSq = dot(toPiv, toPiv);
    if (RadialToCamera > 0.5)
    {{
        axis = (distSq > 1e-10) ? (toPiv * rsqrt(distSq)) : camFwd;
    }}

    float kRaw = clamp(ManualFlatten, 0.0, 0.95);
    if (AutoFov > 0.5)
    {{
        bool isOrtho = (unity_OrthoParams.w > 0.5);
        if (isOrtho)
        {{
            kRaw = 0.0;
        }}
        else
        {{
            // Unified 35mm full-frame long-edge equivalence (matches 16:9, 3:2, 1:1, 9:16 & 2.39:1!)
            float fEqMm = 18.0 * min(abs(UNITY_MATRIX_P[0][0]), abs(UNITY_MATRIX_P[1][1]));
            kRaw = clamp(1.0 - (fEqMm / max(TargetFocalMm, 1.0)), 0.0, 0.95);
            if (DistanceFalloffM > 1e-4)
            {{
                float excess = max(0.0, sqrt(distSq) / DistanceFalloffM - 1.0);
                kRaw *= 1.0 / (1.0 + excess * excess);
            }}
        }}
    }}

    float kEff = clamp(kRaw * clamp(Strength, 0.0, 2.0), 0.0, 0.95) * saturate(Mask);
    float depth = dot(PositionWS - PivotWS, axis);
    OutPositionWS = PositionWS - axis * (depth * kEff);
    OutPositionOS = TransformWorldToObject(OutPositionWS);
}}

void AngeloCameraFlatten_half(
    half3 PositionWS,
    half3 PivotWS,
    half3 CameraPosWS,
    half3 CameraFwdWS,
    half Mask,
    half Strength,
    half ManualFlatten,
    half TargetFocalMm,
    half AutoFov,
    half RadialToCamera,
    half DistanceFalloffM,
    out half3 OutPositionOS,
    out half3 OutPositionWS)
{{
    float3 posOS, posWS;
    AngeloCameraFlatten_float(
        (float3)PositionWS, (float3)PivotWS, (float3)CameraPosWS, (float3)CameraFwdWS,
        (float)Mask, (float)Strength, (float)ManualFlatten, (float)TargetFocalMm,
        (float)AutoFov, (float)RadialToCamera, (float)DistanceFalloffM,
        posOS, posWS);
    OutPositionOS = (half3)posOS;
    OutPositionWS = (half3)posWS;
}}

#endif
"""

    unity_cs = f"""// SPDX-License-Identifier: MIT
// Generated by Angelo v4.1.0 — Camera-Axis Flatten Pivot & Main-Camera Driver ({safe_rig})
// Attach to your character root; pushes Head pivot & main camera vectors into MaterialPropertyBlock.
using UnityEngine;

[ExecuteAlways]
public class AngeloCameraFlattenDriver : MonoBehaviour
{{
    public Transform pivotTransform;
    public Renderer[] targetRenderers;
    public Camera targetCamera;

    static readonly int PivotId = Shader.PropertyToID("_AngeloFlattenPivotWS");
    static readonly int CamPosId = Shader.PropertyToID("_AngeloFlattenCamPosWS");
    static readonly int CamFwdId = Shader.PropertyToID("_AngeloFlattenCamFwdWS");

    MaterialPropertyBlock _mpb;

    void LateUpdate()
    {{
        var cam = targetCamera != null ? targetCamera : Camera.main;
        if (cam == null || pivotTransform == null || targetRenderers == null) return;
        if (_mpb == null) _mpb = new MaterialPropertyBlock();

        Vector3 piv = pivotTransform.position;
        Vector3 cpos = cam.transform.position;
        Vector3 cfwd = cam.transform.forward;

        for (int i = 0; i < targetRenderers.Length; i++)
        {{
            var r = targetRenderers[i];
            if (r == null) continue;
            r.GetPropertyBlock(_mpb);
            _mpb.SetVector(PivotId, piv);
            _mpb.SetVector(CamPosId, cpos);
            _mpb.SetVector(CamFwdId, cfwd);
            r.SetPropertyBlock(_mpb);
        }}
    }}
}}
"""

    ue5_hlsl = f"""// SPDX-License-Identifier: MIT
// Generated by Angelo v4.1.0 — Dynamic Camera-Axis Perspective Flattening ({safe_rig})
// Unreal Engine 5 Material Custom Node (LWC-safe across UE 5.0–5.9!) -> plug into World Position Offset.
// Leave Normal untouched so cel/toon lighting stays 3D-accurate.
//
// Inputs (wire from standard Material Graph nodes so UE5 handles Large World Coordinates cleanly):
//   PositionWS       (float3) -> Absolute World Position (Excluding Material Shader Offsets)
//   PivotWS          (float3) -> Head Bone / Socket World Position (via Material Parameter Collection or Dynamic Instance)
//   CameraPosWS      (float3) -> Material Graph "CameraPositionWS" node (LWC-safe float3)
//   Mask             (float)  -> VertexColor.r (or 1.0 if flattening whole mesh/head)
//   Strength         (float = {f_str:.3f})
//   ManualFlatten    (float = {f_amt:.3f})
//   TargetFocalMm    (float = {f_tgt:.1f})
//   AutoFov          (float = {auto_fov_flag:.1f})
//   RadialToCamera   (float = {radial_flag:.1f})
//   DistanceFalloffM (float = {f_dist:.2f})  // in meters (converted to cm internally for UE5)
//
// TSR / TAA note: for moving cameras, wrap the WPO output in a PreviousFrameSwitch node if motion blur smears.
#if SHADOW_DEPTH_SHADER
return float3(0.0, 0.0, 0.0);
#endif

float3 camFwd = normalize(ResolvedView.ViewForward);
float3 toPiv = PivotWS - CameraPosWS;
float distSq = dot(toPiv, toPiv);
float3 axis = camFwd;
if (RadialToCamera > 0.5)
{{
    axis = (distSq > 1e-6) ? (toPiv * rsqrt(distSq)) : camFwd;
}}

float kRaw = clamp(ManualFlatten, 0.0, 0.95);
if (AutoFov > 0.5)
{{
    bool isOrtho = (ResolvedView.ViewToClip[3][3] > 0.5);
    if (isOrtho)
    {{
        kRaw = 0.0;
    }}
    else
    {{
        // Unified 35mm full-frame long-edge equivalence (matches landscape & portrait frames identically!)
        float fEqMm = 18.0 * min(abs(ResolvedView.ViewToClip[0][0]), abs(ResolvedView.ViewToClip[1][1]));
        kRaw = clamp(1.0 - (fEqMm / max(TargetFocalMm, 1.0)), 0.0, 0.95);
        if (DistanceFalloffM > 1e-4)
        {{
            float distM = sqrt(distSq) * 0.01; // UE5 world units are centimeters
            float excess = max(0.0, distM / DistanceFalloffM - 1.0);
            kRaw *= 1.0 / (1.0 + excess * excess);
        }}
    }}
}}

float kEff = clamp(kRaw * clamp(Strength, 0.0, 2.0), 0.0, 0.95) * saturate(Mask);
float depth = dot(PositionWS - PivotWS, axis);
return -axis * (depth * kEff);
"""

    godot_gdshader = f"""// SPDX-License-Identifier: MIT
// Generated by Angelo v4.1.0 — Dynamic Camera-Axis Perspective Flattening ({safe_rig})
// Godot 4.3+ Spatial Shader: uses MAIN_CAM_INV_VIEW_MATRIX so shadow passes never corrupt flattening,
// preserves NORMAL for 3D cel/toon lighting, and guards singular MODEL_MATRIX scales.
// Pair with angelo_camera_flatten_driver.gd to update pivot_world from your Head BoneAttachment3D.
shader_type spatial;

uniform vec3 pivot_world = vec3(0.0, 1.55, 0.0);
uniform float strength : hint_range(0.0, 2.0) = {f_str:.3f};
uniform float manual_flatten : hint_range(0.0, 0.95) = {f_amt:.3f};
uniform float target_focal_mm : hint_range(35.0, 300.0) = {f_tgt:.1f};
uniform float distance_falloff_m : hint_range(0.0, 50.0) = {f_dist:.2f};
uniform bool auto_fov = {"true" if auto_fov_flag else "false"};
uniform bool radial_to_camera = {"true" if radial_flag else "false"};
// Default false so flattening works immediately on unmasked meshes; enable after baking mask into Vertex Color (COLOR.r).
uniform bool use_vertex_color_mask = false;
uniform vec4 albedo_color : source_color = vec4(1.0);

void vertex() {{
    float det_m = determinant(mat3(MODEL_MATRIX));
    if (abs(det_m) > 1e-8) {{
        vec3 pos_ws = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
        // MAIN_CAM_INV_VIEW_MATRIX stays pinned to the player camera even during shadow-caster passes!
        vec3 cam_pos_ws = MAIN_CAM_INV_VIEW_MATRIX[3].xyz;
        vec3 cam_fwd_ws = normalize(-MAIN_CAM_INV_VIEW_MATRIX[2].xyz);
        vec3 to_piv = pivot_world - cam_pos_ws;
        float dist_sq = dot(to_piv, to_piv);
        vec3 axis = cam_fwd_ws;
        if (radial_to_camera) {{
            axis = (dist_sq > 1e-10) ? (to_piv * inversesqrt(dist_sq)) : cam_fwd_ws;
        }}

        float k_raw = clamp(manual_flatten, 0.0, 0.95);
        if (auto_fov) {{
            bool is_ortho = (PROJECTION_MATRIX[3][3] > 0.5);
            if (is_ortho) {{
                k_raw = 0.0;
            }} else {{
                // Unified 35mm full-frame long-edge equivalence (matches landscape & portrait frames!)
                float f_eq_mm = 18.0 * min(abs(PROJECTION_MATRIX[0][0]), abs(PROJECTION_MATRIX[1][1]));
                k_raw = clamp(1.0 - (f_eq_mm / max(target_focal_mm, 1.0)), 0.0, 0.95);
                if (distance_falloff_m > 1e-4) {{
                    float excess = max(0.0, sqrt(dist_sq) / distance_falloff_m - 1.0);
                    k_raw *= 1.0 / (1.0 + excess * excess);
                }}
            }}
        }}

        float mask = use_vertex_color_mask ? clamp(COLOR.r, 0.0, 1.0) : 1.0;
        float k_eff = clamp(k_raw * clamp(strength, 0.0, 2.0), 0.0, 0.95) * mask;
        float depth = dot(pos_ws - pivot_world, axis);
        vec3 flat_ws = pos_ws - axis * (depth * k_eff);
        // Write back to local space; NORMAL is intentionally left untouched for 3D cel/toon lighting!
        VERTEX = (inverse(MODEL_MATRIX) * vec4(flat_ws, 1.0)).xyz;
    }}
}}

void fragment() {{
    ALBEDO = albedo_color.rgb;
}}
"""

    godot_gd = f"""# SPDX-License-Identifier: MIT
# Generated by Angelo v4.1.0 — Camera-Axis Flatten Pivot Driver ({safe_rig})
# Attach to your character root or MeshInstance3D; updates pivot_world from a Head BoneAttachment3D every frame.
extends Node3D

@export var pivot_node: Node3D
@export var target_meshes: Array[MeshInstance3D] = []

func _process(_delta: float) -> void:
\tif pivot_node == null:
\t\treturn
\tvar piv_ws := pivot_node.global_position
\tfor mesh_inst in target_meshes:
\t\tif mesh_inst == null:
\t\t\tcontinue
\t\tvar ov := mesh_inst.material_override
\t\tif ov is ShaderMaterial:
\t\t\tov.set_shader_parameter("pivot_world", piv_ws)
\t\tfor surf_idx in range(mesh_inst.get_surface_override_material_count()):
\t\t\tvar mat := mesh_inst.get_active_material(surf_idx)
\t\t\tif mat is ShaderMaterial:
\t\t\t\tmat.set_shader_parameter("pivot_world", piv_ws)
"""

    three_js = f"""// SPDX-License-Identifier: MIT
// Generated by Angelo v4.1.0 — Dynamic Camera-Axis Perspective Flattening ({safe_rig})
// Three.js zero-allocation onBeforeCompile vertex hook (preserves pre-flatten shading normals!).
// Supports auto-detected mask attributes (aAngeloFlattenMask / _angelo_cam_flatten_mask / color.r),
// defaults safely to full-mesh flattening when no mask attribute exists, and chains prior onBeforeCompile hooks.
import * as THREE from 'three';

const _pivotPos = new THREE.Vector3();
const _camPos = new THREE.Vector3();
const _camFwd = new THREE.Vector3();
const _axis = new THREE.Vector3();

export function createAngeloCameraFlattenUniforms(options = {{}}) {{
  const hasExplicitMask = options.useMask === true;
  return {{
    uAngeloFlattenPivotWS: {{ value: new THREE.Vector3() }},
    uAngeloFlattenAxisWS: {{ value: new THREE.Vector3(0, 0, -1) }},
    uAngeloFlattenK: {{ value: {f_amt:.3f} }},
    uAngeloFlattenUseMask: {{ value: hasExplicitMask ? 1.0 : 0.0 }},
    _config: {{
      autoFov: options.autoFov ?? {"true" if auto_fov_flag else "false"},
      radialToCamera: options.radialToCamera ?? {"true" if radial_flag else "false"},
      manualFlatten: options.manualFlatten ?? {f_amt:.3f},
      targetFocalMm: options.targetFocalMm ?? {f_tgt:.1f},
      distanceFalloffM: options.distanceFalloffM ?? {f_dist:.2f},
      strength: options.strength ?? {f_str:.3f},
      useVertexColor: options.useVertexColor ?? false,
      enabled: options.enabled ?? true,
    }},
  }};
}}

export function attachAngeloCameraFlatten(material, uniforms, geometry = null) {{
  let maskAttrName = null;
  if (geometry && geometry.attributes) {{
    if (geometry.attributes.aAngeloFlattenMask) maskAttrName = 'aAngeloFlattenMask';
    else if (geometry.attributes._angelo_cam_flatten_mask) maskAttrName = '_angelo_cam_flatten_mask';
  }}
  const useVColor = Boolean(uniforms._config?.useVertexColor && geometry?.attributes?.color);
  if (maskAttrName || useVColor) {{
    uniforms.uAngeloFlattenUseMask.value = 1.0;
  }} else if (uniforms.uAngeloFlattenUseMask.value > 0.5 && geometry) {{
    uniforms.uAngeloFlattenUseMask.value = 0.0;
  }}

  const prevCompile = material.onBeforeCompile;
  const prevCacheKey = material.customProgramCacheKey;
  const cacheTag = `angelo_cam_flatten_${{maskAttrName || (useVColor ? 'vcol' : 'nomask')}}`;
  material.customProgramCacheKey = () => `${{prevCacheKey ? prevCacheKey.call(material) : ''}}|${{cacheTag}}`;

  material.onBeforeCompile = (shader, renderer) => {{
    if (prevCompile) prevCompile.call(material, shader, renderer);
    shader.uniforms.uAngeloFlattenPivotWS = uniforms.uAngeloFlattenPivotWS;
    shader.uniforms.uAngeloFlattenAxisWS = uniforms.uAngeloFlattenAxisWS;
    shader.uniforms.uAngeloFlattenK = uniforms.uAngeloFlattenK;
    shader.uniforms.uAngeloFlattenUseMask = uniforms.uAngeloFlattenUseMask;

    const attrDecl = maskAttrName ? `attribute float ${{maskAttrName}};` : '';
    const maskExpr = maskAttrName
      ? `mix( 1.0, clamp( ${{maskAttrName}}, 0.0, 1.0 ), uAngeloFlattenUseMask )`
      : (useVColor
          ? `#ifdef USE_COLOR\\n          mix( 1.0, clamp( color.r, 0.0, 1.0 ), uAngeloFlattenUseMask )\\n        #else\\n          1.0\\n        #endif`
          : '1.0');

    shader.vertexShader = shader.vertexShader
      .replace(
        '#include <common>',
        `#include <common>
        ${{attrDecl}}
        uniform vec3 uAngeloFlattenPivotWS;
        uniform vec3 uAngeloFlattenAxisWS;
        uniform float uAngeloFlattenK;
        uniform float uAngeloFlattenUseMask;`
      )
      .replace(
        '#include <project_vertex>',
        `vec4 mvPosition = vec4( transformed, 1.0 );
        #ifdef USE_BATCHING
          mvPosition = batchingMatrix * mvPosition;
        #endif
        #ifdef USE_INSTANCING
          mvPosition = instanceMatrix * mvPosition;
        #endif
        vec4 angeloWorldPos = modelMatrix * mvPosition;
        float angeloMask = ${{maskExpr}};
        float angeloDepth = dot( angeloWorldPos.xyz - uAngeloFlattenPivotWS, uAngeloFlattenAxisWS );
        angeloWorldPos.xyz -= uAngeloFlattenAxisWS * ( angeloDepth * uAngeloFlattenK * angeloMask );
        mvPosition = viewMatrix * angeloWorldPos;
        gl_Position = projectionMatrix * mvPosition;`
      );
  }};
  material.needsUpdate = true;
  return uniforms;
}}

export function updateAngeloCameraFlattenUniforms(uniforms, pivotObject, camera) {{
  if (!uniforms || !pivotObject || !camera) return;
  const cfg = uniforms._config;
  if (!cfg.enabled) {{
    uniforms.uAngeloFlattenK.value = 0.0;
    return;
  }}
  pivotObject.getWorldPosition(_pivotPos);
  camera.getWorldPosition(_camPos);
  camera.getWorldDirection(_camFwd).normalize();
  _axis.copy(_pivotPos).sub(_camPos);
  const distSq = _axis.lengthSq();
  if (cfg.radialToCamera) {{
    if (distSq > 1e-10) _axis.normalize();
    else _axis.copy(_camFwd);
  }} else {{
    _axis.copy(_camFwd);
  }}
  let kRaw = Math.min(0.95, Math.max(0.0, cfg.manualFlatten));
  if (cfg.autoFov) {{
    if (camera.isOrthographicCamera) {{
      kRaw = 0.0;
    }} else {{
      // Unified 35mm full-frame long-edge equivalence (matches landscape & portrait frames!)
      const e = camera.projectionMatrix.elements;
      const fEqMm = 18.0 * Math.min(Math.abs(e[0]), Math.abs(e[5]));
      kRaw = Math.min(0.95, Math.max(0.0, 1.0 - fEqMm / Math.max(cfg.targetFocalMm, 1.0)));
      if (cfg.distanceFalloffM > 1e-4) {{
        const excess = Math.max(0.0, Math.sqrt(distSq) / cfg.distanceFalloffM - 1.0);
        kRaw *= 1.0 / (1.0 + excess * excess);
      }}
    }}
  }}
  uniforms.uAngeloFlattenPivotWS.value.copy(_pivotPos);
  uniforms.uAngeloFlattenAxisWS.value.copy(_axis);
  uniforms.uAngeloFlattenK.value = Math.min(0.95, Math.max(0.0, kRaw * Math.min(2.0, Math.max(0.0, cfg.strength))));
}}
"""

    manifest_json = json.dumps({
        "schema": "angelo_camera_flatten_v1",
        "license": "MIT",
        "rig_name": safe_rig,
        "defaults": {
            "flatten_mode": str(flatten_mode or "AUTO_FOV").upper(),
            "flatten_amount": round(f_amt, 4),
            "target_focal_mm": round(f_tgt, 2),
            "strength": round(f_str, 4),
            "axis_mode": str(axis_mode or "CAMERA_Z").upper(),
            "distance_falloff_m": round(f_dist, 3),
            "max_safe_flatten": FLATTEN_MAX_SAFE,
        },
        "optical_formula": "f_eq_mm = 18.0 * min(|P[0][0]|, |P[1][1]|); k_auto = clamp(1 - f_eq_mm / target_focal_mm, 0, 0.95)",
        "mask_attribute": {
            "blender_vertex_group": CAMERA_FLATTEN_MASK_VG,
            "blender_point_attribute": CAMERA_FLATTEN_MASK_ATTR,
            "gltf_custom_attribute": f"_{CAMERA_FLATTEN_MASK_ATTR.upper()}",
        },
        "files": {
            "unity_shader": "AngeloCameraFlatten.hlsl",
            "unity_driver": "AngeloCameraFlattenDriver.cs",
            "unreal_custom_node": "AngeloCameraFlatten_UE5.hlsl",
            "godot_shader": "angelo_camera_flatten.gdshader",
            "godot_driver": "angelo_camera_flatten_driver.gd",
            "threejs_hook": "angeloCameraFlatten.js",
        },
        "notes": (
            "All shaders compress vertex positions along the active camera view axis around PivotWS while leaving "
            "surface normals untouched, preserving 3D cel/toon lighting and rim highlights across wide-angle lenses. "
            "Exported GLB/FBX files automatically suppress Angelo_CameraFlatten_GN so characters never double-flatten."
        ),
    }, indent=2)

    return {
        "AngeloCameraFlatten.hlsl": unity_hlsl,
        "AngeloCameraFlattenDriver.cs": unity_cs,
        "AngeloCameraFlatten_UE5.hlsl": ue5_hlsl,
        "angelo_camera_flatten.gdshader": godot_gdshader,
        "angelo_camera_flatten_driver.gd": godot_gd,
        "angeloCameraFlatten.js": three_js,
        "angelo_camera_flatten_manifest.json": manifest_json,
    }
