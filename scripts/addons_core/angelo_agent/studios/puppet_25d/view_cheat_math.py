# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Full-360° safe Camera-Driven 2D-Look Cheat math for real 3D anime heads + cross-engine runtime scripts."""

from __future__ import annotations

import json
import math
import re

import numpy as np

VIEW_CHEAT_KEYS = (
    "Angelo2D_YawLeft",
    "Angelo2D_YawRight",
    "Angelo2D_PitchUp",
    "Angelo2D_PitchDown",
    "Angelo2D_DepthFlatten",
    "Angelo2D_SilhouettePop",
)

STYLE_PROFILES = {
    "ANIME_2D": {
        "cheek_scale": 1.0, "nose_scale": 1.0, "mouth_bias": 1.0,
        "pitch_scale": 1.0, "flatten_scale": 1.0, "silhouette_scale": 1.0,
    },
    "SUBTLE_3Q": {
        "cheek_scale": 0.62, "nose_scale": 0.55, "mouth_bias": 0.50,
        "pitch_scale": 0.60, "flatten_scale": 0.45, "silhouette_scale": 0.65,
    },
    "EXPRESSIVE_CEL": {
        "cheek_scale": 1.32, "nose_scale": 1.25, "mouth_bias": 1.35,
        "pitch_scale": 1.25, "flatten_scale": 1.25, "silhouette_scale": 1.30,
    },
}


def _sanitize_script_ident(name: str) -> str:
    """Keep only the first line and safe identifier characters to prevent comment/code injection."""
    first_line = re.split(r"[\r\n]", str(name or "AnimeHead"), maxsplit=1)[0]
    cleaned = re.sub(r"[^A-Za-z0-9_.\- ]+", "", first_line).strip()
    return cleaned[:64] or "AnimeHead"


def _smoothstep(edge0: float, edge1: float, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - edge0) / max(edge1 - edge0, 1e-6), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _vec_z(lm: dict, key: str, default: float) -> float:
    val = lm.get(key)
    if isinstance(val, (list, tuple)) and len(val) >= 3:
        return float(val[2])
    if isinstance(val, (int, float)):
        return float(val)
    return float(default)


def detect_head_facial_frame(
    verts: np.ndarray,
    *,
    landmarks: dict | None = None,
    head_vert_indices: np.ndarray | list[int] | None = None,
) -> dict:
    """Detect canonical head center, radii, and facial feature heights on standalone OR T-pose/A-pose full-body meshes."""
    v = np.asarray(verts, dtype=np.float32)
    if v.ndim != 2 or v.shape[1] != 3 or len(v) < 8:
        raise ValueError(f"Head mesh requires >= 8 3D vertices, got shape {v.shape}")

    lm = landmarks if isinstance(landmarks, dict) else {}
    vmin = v.min(axis=0)
    vmax = v.max(axis=0)
    span = np.maximum(vmax - vmin, 1e-4)
    is_full_body = False
    detection_source = "mesh_bounds"

    # Priority 1: Angelo's exact 3D anime landmarks (angelo_anime_landmarks from anime_char_ops.py)
    if isinstance(lm.get("head_center"), (list, tuple)) and len(lm["head_center"]) >= 3:
        hc = np.array(lm["head_center"][:3], dtype=np.float32)
        hr = lm.get("head_radii")
        if isinstance(hr, (list, tuple)) and len(hr) >= 3:
            rx, ry, rz = max(float(hr[0]), 0.04), max(float(hr[1]), 0.04), max(float(hr[2]), 0.05)
        else:
            rz = max(float(vmax[2] - hc[2]), 0.06)
            rx = ry = rz * 0.85
        neck_z = _vec_z(lm, "neck_base", float(hc[2] - rz * 0.92))
        eye_z = _vec_z(lm, "eye_l", _vec_z(lm, "eye_z", float(hc[2] + 0.06 * rz)))
        nose_z = _vec_z(lm, "nose_tip", _vec_z(lm, "nose_z", float(hc[2] - 0.14 * rz)))
        mouth_z = _vec_z(lm, "mouth_center", _vec_z(lm, "mouth_z", float(hc[2] - 0.36 * rz)))
        is_full_body = str(lm.get("part", "")).upper() != "HEAD_ONLY" and float(span[2]) > 2.8 * rz
        return {
            "center": (float(hc[0]), float(hc[1]), float(hc[2])),
            "radii": (rx, ry, rz),
            "eye_z": eye_z, "nose_z": nose_z, "mouth_z": mouth_z, "neck_z": neck_z,
            "is_full_body": is_full_body, "source": "angelo_anime_landmarks",
        }

    # Priority 2: Armature Head vertex-group weights (works on ANY T-pose / A-pose VRoid/VRM/Mixamo character!)
    if head_vert_indices is not None and len(head_vert_indices) >= 16:
        idx_arr = np.asarray(head_vert_indices, dtype=np.int64)
        idx_arr = idx_arr[(idx_arr >= 0) & (idx_arr < len(v))]
        if len(idx_arr) >= 16:
            hv = v[idx_arr]
            vmin = hv.min(axis=0)
            vmax = hv.max(axis=0)
            h_span = np.maximum(vmax - vmin, 1e-4)
            is_full_body = float(span[2]) > 1.8 * float(h_span[2])
            span = h_span
            detection_source = "head_bone_weights"

    # Priority 3: Profile-based T-pose / A-pose / standing full-body detection
    if detection_source == "mesh_bounds":
        top_band = v[v[:, 2] >= float(vmax[2] - 0.16 * span[2])]
        mid_band = v[(v[:, 2] >= float(vmin[2] + 0.55 * span[2])) & (v[:, 2] <= float(vmin[2] + 0.85 * span[2]))]
        top_w = float(np.ptp(top_band[:, 0])) if len(top_band) >= 8 else float(span[0])
        mid_w = float(np.ptp(mid_band[:, 0])) if len(mid_band) >= 8 else float(span[0])
        tall_narrow = float(span[2]) > 2.4 * float(span[0])
        wide_arms_t_or_a_pose = (float(span[2]) > 0.75) and (mid_w > 1.85 * max(top_w, 1e-4))
        is_full_body = tall_narrow or wide_arms_t_or_a_pose
        if is_full_body:
            head_z_cut = float(vmax[2] - 0.18 * span[2])
            hv = v[v[:, 2] >= head_z_cut]
            if len(hv) >= 16:
                vmin = hv.min(axis=0)
                vmax = hv.max(axis=0)
                span = np.maximum(vmax - vmin, 1e-4)
                detection_source = "full_body_profile"

    center = 0.5 * (vmin + vmax)
    radii = 0.5 * span
    rx = max(float(radii[0]), 0.04)
    ry = max(float(radii[1]), 0.04)
    rz = max(float(radii[2]), 0.05)

    cz = float(lm.get("head_center_z", center[2]))
    eye_z = float(lm.get("eye_z", cz + 0.06 * rz))
    nose_z = float(lm.get("nose_z", cz - 0.14 * rz))
    mouth_z = float(lm.get("mouth_z", cz - 0.36 * rz))
    neck_z = float(lm.get("neck_z", float(vmin[2]) + 0.06 * span[2]))

    return {
        "center": (float(center[0]), float(center[1]), cz),
        "radii": (rx, ry, rz),
        "eye_z": eye_z, "nose_z": nose_z, "mouth_z": mouth_z, "neck_z": neck_z,
        "is_full_body": is_full_body, "source": detection_source,
    }


def compute_3d_view_cheat_deltas(
    verts: np.ndarray,
    frame: dict,
    *,
    style: str = "ANIME_2D",
    intensity: float = 1.0,
) -> dict[str, np.ndarray]:
    """Synthesize 6 smooth, neck-safe, symmetric 2D-look corrective shape key deltas for a 3D anime head."""
    v = np.asarray(verts, dtype=np.float32)
    prof = STYLE_PROFILES.get(str(style or "ANIME_2D").upper(), STYLE_PROFILES["ANIME_2D"])
    gain = float(np.clip(intensity, 0.0, 2.0))

    cx, cy, cz = frame["center"]
    rx, ry, rz = frame["radii"]
    nx = (v[:, 0] - cx) / max(rx, 1e-4)
    ny = (v[:, 1] - cy) / max(ry, 1e-4)
    nz = (v[:, 2] - cz) / max(rz, 1e-4)

    head_mask = _smoothstep(0.0, 1.0, (v[:, 2] - frame["neck_z"]) / max(0.32 * rz, 1e-4))
    # For full-body meshes, also mask laterally so raised hands near head height never deform
    if frame.get("is_full_body"):
        radial_xy = np.sqrt(nx * nx + ny * ny)
        head_mask = head_mask * (1.0 - _smoothstep(1.35, 1.85, radial_xy))
    front_mask = _smoothstep(0.0, 1.0, (-ny + 0.15) / 0.85)
    face_m = head_mask * front_mask

    nose_nz = (frame["nose_z"] - cz) / max(rz, 1e-4)
    mouth_nz = (frame["mouth_z"] - cz) / max(rz, 1e-4)
    eye_nz = (frame["eye_z"] - cz) / max(rz, 1e-4)

    max_disp = 0.11 * min(rx, ry, rz)

    def _clamp_disp(d: np.ndarray) -> np.ndarray:
        mag = np.linalg.norm(d, axis=1, keepdims=True)
        scale = np.where(mag > max_disp, max_disp / np.maximum(mag, 1e-8), 1.0)
        return (d * scale).astype(np.float32)

    out: dict[str, np.ndarray] = {}
    # Smooth vertical cheek-to-jaw profile (zero discontinuity / zero crease!)
    jaw_profile = -0.45 + 1.30 * _smoothstep(-0.55, -0.15, nz)

    for key_name, cam_sgn in (("Angelo2D_YawLeft", 1.0), ("Angelo2D_YawRight", -1.0)):
        d = np.zeros_like(v, dtype=np.float32)
        far_cheek = np.exp(-((nx + cam_sgn * 0.62) / 0.34) ** 2 - ((nz + 0.24) / 0.36) ** 2) * head_mask
        near_cheek = np.exp(-((nx - cam_sgn * 0.58) / 0.36) ** 2 - ((nz + 0.20) / 0.36) ** 2) * head_mask
        d[:, 0] += (-cam_sgn) * (0.048 * rx * prof["cheek_scale"] * gain) * far_cheek * jaw_profile
        d[:, 1] += (0.032 * ry * prof["cheek_scale"] * gain) * near_cheek * front_mask

        nose_w = np.exp(-(nx / 0.20) ** 2 - ((nz - nose_nz) / 0.18) ** 2) * face_m
        d[:, 0] += cam_sgn * (0.022 * rx * prof["nose_scale"] * gain) * nose_w
        d[:, 1] -= (0.018 * ry * prof["nose_scale"] * gain) * nose_w
        d[:, 2] += (0.012 * rz * prof["nose_scale"] * gain) * nose_w

        mouth_w = np.exp(-(nx / 0.30) ** 2 - ((nz - mouth_nz) / 0.16) ** 2) * face_m
        d[:, 0] += cam_sgn * (0.030 * rx * prof["mouth_bias"] * gain) * mouth_w

        far_brow = np.exp(-((nx + cam_sgn * 0.38) / 0.28) ** 2 - ((nz - (eye_nz + 0.16)) / 0.18) ** 2) * face_m
        d[:, 1] += (0.028 * ry * prof["cheek_scale"] * gain) * far_brow
        out[key_name] = _clamp_disp(d)

    d_up = np.zeros_like(v, dtype=np.float32)
    chin_w = np.exp(-(nx / 0.48) ** 2 - ((nz + 0.65) / 0.32) ** 2) * face_m
    d_up[:, 0] -= (0.038 * prof["pitch_scale"] * gain) * (v[:, 0] - cx) * chin_w
    d_up[:, 1] += (0.026 * ry * prof["pitch_scale"] * gain) * chin_w
    d_up[:, 2] += (0.020 * rz * prof["pitch_scale"] * gain) * chin_w
    out["Angelo2D_PitchUp"] = _clamp_disp(d_up)

    d_dn = np.zeros_like(v, dtype=np.float32)
    jaw_under = np.exp(-(nx / 0.55) ** 2 - ((nz + 0.58) / 0.30) ** 2) * head_mask * _smoothstep(0.0, 1.0, (-ny + 0.4) / 1.1)
    nose_under = np.exp(-(nx / 0.22) ** 2 - ((nz - nose_nz) / 0.18) ** 2) * face_m
    d_dn[:, 2] += (0.032 * rz * prof["pitch_scale"] * gain) * jaw_under
    d_dn[:, 1] += (0.028 * ry * prof["pitch_scale"] * gain) * nose_under
    out["Angelo2D_PitchDown"] = _clamp_disp(d_dn)

    # Rescaled illustrative depth compression so default depth_flatten=0.12 gives crisp ~6% visual pop
    d_flat = np.zeros_like(v, dtype=np.float32)
    d_flat[:, 1] = -(v[:, 1] - cy) * (0.48 * prof["flatten_scale"] * gain) * head_mask
    out["Angelo2D_DepthFlatten"] = _clamp_disp(d_flat)

    d_sil = np.zeros_like(v, dtype=np.float32)
    cheek_sym = np.exp(-((np.abs(nx) - 0.64) / 0.28) ** 2 - ((nz + 0.28) / 0.30) ** 2) * head_mask
    d_sil[:, 0] = np.sign(nx) * (0.026 * rx * prof["silhouette_scale"] * gain) * cheek_sym
    out["Angelo2D_SilhouettePop"] = _clamp_disp(d_sil)

    return out


def camera_angle_cheat_weights(
    yaw_rad: float,
    pitch_rad: float,
    *,
    strength: float = 1.0,
    depth_flatten: float = 0.12,
) -> dict[str, float]:
    """Closed-form camera-angle driver response matching Blender XYZ C Simple Expressions & engine scripts.

    ``yaw_rad`` is the camera azimuth in the head's horizontal plane (0 = front -Y, + = character's left, - = right).
    ``pitch_rad`` is the camera elevation (+ = camera above head, - = camera below head).
    """
    s = max(0.0, float(strength))
    back_fade = max(0.0, math.cos(yaw_rad * 0.5))
    lobe_gain = 1.299038
    yaw_l = min(1.5, max(0.0, math.sin(yaw_rad)) * back_fade * lobe_gain * s)
    yaw_r = min(1.5, max(0.0, math.sin(-yaw_rad)) * back_fade * lobe_gain * s)
    front_gate = max(0.0, math.cos(yaw_rad))
    pitch_up = min(1.5, max(0.0, math.sin(pitch_rad)) * front_gate * 1.4 * s)
    pitch_dn = min(1.5, max(0.0, math.sin(-pitch_rad)) * front_gate * 1.4 * s)
    sil_pop = min(1.5, max(yaw_l, yaw_r) * 0.75)
    flat = min(1.0, max(0.0, float(depth_flatten)) * s)
    return {
        "Angelo2D_YawLeft": yaw_l,
        "Angelo2D_YawRight": yaw_r,
        "Angelo2D_PitchUp": pitch_up,
        "Angelo2D_PitchDown": pitch_dn,
        "Angelo2D_DepthFlatten": flat,
        "Angelo2D_SilhouettePop": sil_pop,
    }


def blender_simple_driver_exprs() -> dict[str, str]:
    """Return 100% Python-free Blender C Simple Expressions matching ``camera_angle_cheat_weights``.

    Variables bound per driver (on ``CamRef`` with ``rotation_mode='XYZ'`` and ``TRACK_TO -Y / UP_Z``):
    Under ``XYZ`` Euler order ``R = Rz(yaw) @ Ry(0) @ Rx(-pitch)``, so ``rot_z == yaw`` and ``rot_x == -pitch``
    EXACTLY for ALL combined yaw + pitch angles (zero cross-axis distortion!).
    """
    return {
        "Angelo2D_YawLeft": "min(1.5, max(0.0, sin(yaw)) * max(0.0, cos(yaw * 0.5)) * 1.299038 * max(0.0, strength))",
        "Angelo2D_YawRight": "min(1.5, max(0.0, sin(-yaw)) * max(0.0, cos(yaw * 0.5)) * 1.299038 * max(0.0, strength))",
        "Angelo2D_PitchUp": "min(1.5, max(0.0, sin(-pitch)) * max(0.0, cos(yaw)) * 1.4 * max(0.0, strength))",
        "Angelo2D_PitchDown": "min(1.5, max(0.0, sin(pitch)) * max(0.0, cos(yaw)) * 1.4 * max(0.0, strength))",
        "Angelo2D_DepthFlatten": "min(1.0, max(0.0, flatten) * max(0.0, strength))",
        "Angelo2D_SilhouettePop": "min(1.5, max(max(0.0, sin(yaw)), max(0.0, sin(-yaw))) * max(0.0, cos(yaw * 0.5)) * 0.974279 * max(0.0, strength))",
    }


def generate_engine_view_cheat_scripts(rig_name: str = "AnimeHead", *, strength: float = 1.0, depth_flatten: float = 0.12) -> dict[str, str]:
    """Generate drop-in Unity C#, Godot 4 GDScript, Three.js JS & Unreal AnimBP spec JSON."""
    safe_rig = _sanitize_script_ident(rig_name)
    unity_cs = f"""// Generated by Angelo v4.0.0 — 2D-Look Camera-Angle Blendshape Driver ({safe_rig})
// Unity coordinates (left-handed): +Y up, +Z forward, -X character's left (+X right).
// Assign headTransform to an upright head pivot (facing +Z, up +Y) parented to the Head bone.
using UnityEngine;

public class Angelo2DViewCheat : MonoBehaviour
{{
    public SkinnedMeshRenderer targetRenderer;
    public Transform headTransform;
    public Camera targetCamera;
    [Range(0f, 2f)] public float strength = {strength:.3f}f;
    [Range(0f, 0.6f)] public float depthFlatten = {depth_flatten:.3f}f;

    int _yawL = -1, _yawR = -1, _pitchU = -1, _pitchD = -1, _flat = -1, _sil = -1;

    void Start()
    {{
        if (!targetRenderer) targetRenderer = GetComponent<SkinnedMeshRenderer>();
        if (!headTransform) headTransform = transform;
        if (!targetCamera) targetCamera = Camera.main;
        var m = targetRenderer ? targetRenderer.sharedMesh : null;
        if (!m) return;
        _yawL = m.GetBlendShapeIndex("Angelo2D_YawLeft");
        _yawR = m.GetBlendShapeIndex("Angelo2D_YawRight");
        _pitchU = m.GetBlendShapeIndex("Angelo2D_PitchUp");
        _pitchD = m.GetBlendShapeIndex("Angelo2D_PitchDown");
        _flat = m.GetBlendShapeIndex("Angelo2D_DepthFlatten");
        _sil = m.GetBlendShapeIndex("Angelo2D_SilhouettePop");
    }}

    void LateUpdate()
    {{
        if (!targetRenderer || !headTransform || !targetCamera) return;
        Vector3 localDir = headTransform.InverseTransformDirection(
            (targetCamera.transform.position - headTransform.position).normalized);
        // Negate X so positive yaw corresponds to camera on character's left (-X in Unity left-handed space)
        float yaw = Mathf.Atan2(-localDir.x, localDir.z);
        float horiz = Mathf.Sqrt(localDir.x * localDir.x + localDir.z * localDir.z);
        float pitch = Mathf.Atan2(localDir.y, Mathf.Max(horiz, 1e-4f));
        float backFade = Mathf.Max(0f, Mathf.Cos(yaw * 0.5f));
        float s = Mathf.Max(0f, strength);
        float yl = Mathf.Min(1.5f, Mathf.Max(0f, Mathf.Sin(yaw)) * backFade * 1.299038f * s);
        float yr = Mathf.Min(1.5f, Mathf.Max(0f, Mathf.Sin(-yaw)) * backFade * 1.299038f * s);
        float fg = Mathf.Max(0f, Mathf.Cos(yaw));
        float pu = Mathf.Min(1.5f, Mathf.Max(0f, Mathf.Sin(pitch)) * fg * 1.4f * s);
        float pd = Mathf.Min(1.5f, Mathf.Max(0f, Mathf.Sin(-pitch)) * fg * 1.4f * s);
        if (_yawL >= 0) targetRenderer.SetBlendShapeWeight(_yawL, yl * 100f);
        if (_yawR >= 0) targetRenderer.SetBlendShapeWeight(_yawR, yr * 100f);
        if (_pitchU >= 0) targetRenderer.SetBlendShapeWeight(_pitchU, pu * 100f);
        if (_pitchD >= 0) targetRenderer.SetBlendShapeWeight(_pitchD, pd * 100f);
        if (_flat >= 0) targetRenderer.SetBlendShapeWeight(_flat, Mathf.Min(1f, Mathf.Max(0f, depthFlatten) * s) * 100f);
        if (_sil >= 0) targetRenderer.SetBlendShapeWeight(_sil, Mathf.Min(1.5f, Mathf.Max(yl, yr) * 0.75f) * 100f);
    }}
}}
"""

    godot_gd = f"""# Generated by Angelo v4.0.0 — 2D-Look Camera-Angle Blendshape Driver ({safe_rig})
# glTF/Godot coordinates: +Y up, +Z forward, +X character's left (set head_node to upright head pivot).
extends MeshInstance3D

@export var head_node: Node3D
@export_range(0.0, 2.0) var strength: float = {strength:.3f}
@export_range(0.0, 0.6) var depth_flatten: float = {depth_flatten:.3f}

func _process(_delta: float) -> void:
\tvar cam := get_viewport().get_camera_3d()
\tvar head := head_node if head_node != null else self
\tif cam == null or head == null:
\t\treturn
\tvar to_cam := (cam.global_position - head.global_position).normalized()
\tvar local_dir := head.global_transform.basis.orthonormalized().inverse() * to_cam
\tvar yaw := atan2(local_dir.x, local_dir.z)
\tvar horiz := sqrt(local_dir.x * local_dir.x + local_dir.z * local_dir.z)
\tvar pitch := atan2(local_dir.y, max(horiz, 0.0001))
\tvar back_fade := maxf(0.0, cos(yaw * 0.5))
\tvar s := maxf(0.0, strength)
\tvar yl := minf(1.5, maxf(0.0, sin(yaw)) * back_fade * 1.299038 * s)
\tvar yr := minf(1.5, maxf(0.0, sin(-yaw)) * back_fade * 1.299038 * s)
\tvar fg := maxf(0.0, cos(yaw))
\t_set_bs("Angelo2D_YawLeft", yl)
\t_set_bs("Angelo2D_YawRight", yr)
\t_set_bs("Angelo2D_PitchUp", minf(1.5, maxf(0.0, sin(pitch)) * fg * 1.4 * s))
\t_set_bs("Angelo2D_PitchDown", minf(1.5, maxf(0.0, sin(-pitch)) * fg * 1.4 * s))
\t_set_bs("Angelo2D_DepthFlatten", minf(1.0, maxf(0.0, depth_flatten) * s))
\t_set_bs("Angelo2D_SilhouettePop", minf(1.5, maxf(yl, yr) * 0.75))

func _set_bs(bs_name: String, weight: float) -> void:
\tvar idx := find_blend_shape_by_name(bs_name)
\tif idx >= 0:
\t\tset_blend_shape_value(idx, weight)
"""

    three_js = f"""// Generated by Angelo v4.0.0 — 2D-Look Camera-Angle Morph Driver ({safe_rig})
// glTF/Three.js coordinates: +Y up, +Z forward, +X character's left (zero per-frame allocations).
import * as THREE from 'three';

const _camPos = new THREE.Vector3();
const _headPos = new THREE.Vector3();
const _q = new THREE.Quaternion();

export function updateAngelo2DViewCheat(mesh, headObject, camera, strength = {strength:.3f}, depthFlatten = {depth_flatten:.3f}) {{
  const dict = mesh?.morphTargetDictionary;
  const infl = mesh?.morphTargetInfluences;
  if (!dict || !infl || !headObject || !camera) return;
  headObject.getWorldQuaternion(_q).invert();
  headObject.getWorldPosition(_headPos);
  camera.getWorldPosition(_camPos).sub(_headPos).normalize().applyQuaternion(_q);
  const yaw = Math.atan2(_camPos.x, _camPos.z);
  const pitch = Math.atan2(_camPos.y, Math.max(Math.hypot(_camPos.x, _camPos.z), 1e-4));
  const backFade = Math.max(0, Math.cos(yaw * 0.5));
  const s = Math.max(0, strength);
  const yl = Math.min(1.5, Math.max(0, Math.sin(yaw)) * backFade * 1.299038 * s);
  const yr = Math.min(1.5, Math.max(0, Math.sin(-yaw)) * backFade * 1.299038 * s);
  const fg = Math.max(0, Math.cos(yaw));
  if ('Angelo2D_YawLeft' in dict) infl[dict.Angelo2D_YawLeft] = yl;
  if ('Angelo2D_YawRight' in dict) infl[dict.Angelo2D_YawRight] = yr;
  if ('Angelo2D_PitchUp' in dict) infl[dict.Angelo2D_PitchUp] = Math.min(1.5, Math.max(0, Math.sin(pitch)) * fg * 1.4 * s);
  if ('Angelo2D_PitchDown' in dict) infl[dict.Angelo2D_PitchDown] = Math.min(1.5, Math.max(0, Math.sin(-pitch)) * fg * 1.4 * s);
  if ('Angelo2D_DepthFlatten' in dict) infl[dict.Angelo2D_DepthFlatten] = Math.min(1.0, Math.max(0, depthFlatten) * s);
  if ('Angelo2D_SilhouettePop' in dict) infl[dict.Angelo2D_SilhouettePop] = Math.min(1.5, Math.max(yl, yr) * 0.75);
}}
"""

    unreal_json = json.dumps({
        "schema": "angelo_2d_view_cheat_v1",
        "rig_name": safe_rig,
        "coordinate_system": "Unreal left-handed Z-up (+X forward, +Y character right, -Y character left, +Z up)",
        "morph_targets": list(VIEW_CHEAT_KEYS),
        "default_strength": round(float(strength), 4),
        "default_depth_flatten": round(float(depth_flatten), 4),
        "angles": {
            "yaw": "atan2(-local_cam_dir.Y, local_cam_dir.X)",
            "pitch": "atan2(local_cam_dir.Z, max(hypot(local_cam_dir.X, local_cam_dir.Y), 1e-4))",
            "sign_convention": "yaw > 0 when camera is on character's left (-Y); pitch > 0 when camera is above head (+Z)",
        },
        "formulas": {
            "Angelo2D_YawLeft": "min(1.5, max(0.0, sin(yaw)) * max(0.0, cos(yaw * 0.5)) * 1.299038 * max(0.0, strength))",
            "Angelo2D_YawRight": "min(1.5, max(0.0, sin(-yaw)) * max(0.0, cos(yaw * 0.5)) * 1.299038 * max(0.0, strength))",
            "Angelo2D_PitchUp": "min(1.5, max(0.0, sin(pitch)) * max(0.0, cos(yaw)) * 1.4 * max(0.0, strength))",
            "Angelo2D_PitchDown": "min(1.5, max(0.0, sin(-pitch)) * max(0.0, cos(yaw)) * 1.4 * max(0.0, strength))",
            "Angelo2D_DepthFlatten": "min(1.0, max(0.0, depth_flatten) * max(0.0, strength))",
            "Angelo2D_SilhouettePop": "min(1.5, max(Angelo2D_YawLeft, Angelo2D_YawRight) * 0.75)",
        },
        "unreal_notes": "Bind in AnimBP Control Rig or Tick: GetPlayerCameraManager -> InverseTransformDirection(HeadSocket upright +X fwd/+Z up) -> evaluate formulas -> SetMorphTarget (0..1).",
    }, indent=2)

    return {
        "Angelo2DViewCheat.cs": unity_cs,
        "angelo_2d_view_cheat.gd": godot_gd,
        "angelo2DViewCheat.js": three_js,
        "angelo_2d_view_cheat_spec.json": unreal_json,
    }
