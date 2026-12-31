# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Single-standard facial animation router (OpenXR 68 / ARKit 52 / joint-NNLS VRM binds + smart bone/lid gaze).

Invariants:
- Picks **exactly one** facial standard per mesh: ``OPENXR_68`` (>=40 keys), else ``ARKIT_52``
  (>=20 canonical ARKit keys — so "Perfect Sync" VRMs with both ARKit & VRM presets receive ARKit
  only, never both!), else ``VRM_BINDS`` (keying each bind's mesh shape key * bind weight), else
  ``NO_FACE_TARGET``.
- VRM vowels ``{aa, ih, ou, ee, oh}`` are solved jointly via box-constrained NNLS
  ``min ||R*v - a||^2 + 0.01*||v||^2, 0 <= v <= 1`` so ``jawOpen`` alone never fires all five vowels.
- Gaze inspects eyeball vertex displacement once: if look keys move eyeballs <= 0.2 mm (as on GNM
  where ``EyesLook*`` moves eyelids only), drives eye bones (respecting VRM LookAt range limits)
  PLUS lid-follow keys faded by blink.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .... import face_rig_spec
from ...gnm_head.openxr_bridge import (
    ARKIT_52_EXPRESSIONS,
    OPENXR_68_EXPRESSIONS,
    normalize_openxr_name,
    openxr68_to_arkit52,
)

# ---------------------------------------------------------------------------
# Pure-NumPy VRM joint-NNLS vowel solver & gaze lid-follow math (host-testable)
# ---------------------------------------------------------------------------

VRM_VOWELS = ("aa", "ih", "ou", "ee", "oh")

# Basis matrix R (7 ARKit mouth-aperture features x 5 VRM vowels: aa, ih, ou, ee, oh)
# Smile is intentionally excluded so a closed-mouth smile NEVER opens the mouth with `ih`/`ee`!
# Rows: [jawOpen, mouthFunnel, mouthPucker, mouthStretchAvg, mouthLowerDownAvg, mouthUpperUpAvg, mouthClose]
_VRM_VOWEL_BASIS = np.array(
    [
        #   aa    ih    ou    ee    oh
        [0.95, 0.22, 0.22, 0.35, 0.72],  # jawOpen
        [0.10, 0.00, 0.75, 0.05, 0.80],  # mouthFunnel
        [0.00, 0.00, 0.90, 0.00, 0.45],  # mouthPucker
        [0.05, 0.80, 0.00, 0.88, 0.00],  # mouthStretchAvg
        [0.60, 0.25, 0.10, 0.45, 0.35],  # mouthLowerDownAvg
        [0.35, 0.40, 0.05, 0.40, 0.15],  # mouthUpperUpAvg
        [0.00, 0.05, 0.00, 0.00, 0.00],  # mouthClose
    ],
    dtype=np.float64,
)
_VRM_H = _VRM_VOWEL_BASIS.T @ _VRM_VOWEL_BASIS + 0.01 * np.eye(5, dtype=np.float64)


def solve_vrm_vowels_nnls(arkit_weights: dict[str, float]) -> dict[str, float]:
    """Solve ``min ||R*v - a||^2 + 0.01*||v||^2`` subject to ``0 <= v <= 1`` over ``{aa, ih, ou, ee, oh}``."""
    g = lambda k: float(np.clip(float(arkit_weights.get(k, 0.0)), 0.0, 1.0))  # noqa: E731
    jaw = g("jawOpen")
    funnel = g("mouthFunnel")
    pucker = g("mouthPucker")
    stretch = 0.5 * (g("mouthStretchLeft") + g("mouthStretchRight"))
    lo_dn = 0.5 * (g("mouthLowerDownLeft") + g("mouthLowerDownRight"))
    hi_up = 0.5 * (g("mouthUpperUpLeft") + g("mouthUpperUpRight"))
    m_close = g("mouthClose")
    # Gate vowel activation smoothly by actual mouth opening so closed-mouth grins/stretches stay sealed
    aperture = max(jaw, funnel, pucker, lo_dn, hi_up)
    if aperture < 1e-4:
        return {k: 0.0 for k in VRM_VOWELS}
    a = np.array([jaw, funnel, pucker, stretch, lo_dn, hi_up, m_close], dtype=np.float64)
    if float(np.dot(a, a)) < 1e-8:
        return {k: 0.0 for k in VRM_VOWELS}

    rhs = _VRM_VOWEL_BASIS.T @ a
    # Exact projected coordinate descent on strictly convex 5x5 QP (converges to <1e-7 in <= 25 sweeps)
    v = np.zeros(5, dtype=np.float64)
    diag = np.diag(_VRM_H)
    for _ in range(30):
        max_diff = 0.0
        for i in range(5):
            r_i = rhs[i] - float(np.dot(_VRM_H[i], v) - diag[i] * v[i])
            nv = float(np.clip(r_i / diag[i], 0.0, 1.0))
            diff = abs(nv - v[i])
            if diff > max_diff:
                max_diff = diff
            v[i] = nv
        if max_diff < 1e-7:
            break
    gate = min(1.0, aperture / 0.08)
    v *= gate
    # Suppress tiny cross-talk noise below 0.03 so clean single-vowel mouth shapes stay crisp
    return {nm: round(float(v[i]) if v[i] >= 0.03 else 0.0, 5) for i, nm in enumerate(VRM_VOWELS)}


def solve_vrm_expressions_from_openxr(oxr_weights: dict[str, float]) -> dict[str, float]:
    """Convert one frame of OpenXR 68 weights into VRM 1.0 preset + custom tongue expression weights."""
    ark = openxr68_to_arkit52(oxr_weights)
    g = lambda k: float(np.clip(float(ark.get(k, 0.0)), 0.0, 1.0))  # noqa: E731
    out = solve_vrm_vowels_nnls(ark)

    # Blink rule: both eyes close -> drive `blink`, leaving only unilateral remainder on `blinkLeft`/`blinkRight`
    bl = g("eyeBlinkLeft")
    br = g("eyeBlinkRight")
    both = min(bl, br)
    if both > 0.25:
        out["blink"] = round(both, 5)
        out["blinkLeft"] = round(max(0.0, bl - both), 5)
        out["blinkRight"] = round(max(0.0, br - both), 5)
    else:
        out["blink"] = 0.0
        out["blinkLeft"] = round(bl, 5)
        out["blinkRight"] = round(br, 5)

    # Emotional presets: drive ONE dominant emotion preset so happy+relaxed never double-stack on VRM!
    smile = 0.5 * (g("mouthSmileLeft") + g("mouthSmileRight"))
    frown = 0.5 * (g("mouthFrownLeft") + g("mouthFrownRight"))
    brow_dn = 0.5 * (g("browDownLeft") + g("browDownRight"))
    brow_up = max(g("browInnerUp"), 0.5 * (g("browOuterUpLeft") + g("browOuterUpRight")))
    eye_wide = 0.5 * (g("eyeWideLeft") + g("eyeWideRight"))
    cheek_sq = 0.5 * (g("cheekSquintLeft") + g("cheekSquintRight"))
    emotions = {
        "happy": min(1.0, 0.75 * smile + 0.25 * cheek_sq),
        "angry": min(1.0, 0.65 * brow_dn + 0.35 * max(g("noseSneerLeft"), g("noseSneerRight"))),
        "sad": min(1.0, 0.55 * frown + 0.45 * g("browInnerUp")),
        "surprised": min(1.0, 0.55 * eye_wide + 0.45 * brow_up),
        "relaxed": min(1.0, 0.45 * smile * (1.0 - g("jawOpen"))) if smile < 0.25 else 0.0,
    }
    dom_emo = max(emotions, key=emotions.get)
    dom_val = emotions[dom_emo]
    for ek in emotions:
        out[ek] = round(dom_val, 5) if (ek == dom_emo and dom_val >= 0.03) else 0.0

    # Custom VRM tongue expressions (allows VRMs with custom `tongueOut` / `TongueOut` binds to animate!)
    t_out = max(
        g("tongueOut"),
        float(np.clip(float((oxr_weights or {}).get("TongueOut", 0.0)), 0.0, 1.0)),
        0.7 * float(np.clip(float((oxr_weights or {}).get("TongueUp", 0.0)), 0.0, 1.0)),
        0.7 * float(np.clip(float((oxr_weights or {}).get("TongueDown", 0.0)), 0.0, 1.0)),
        0.7 * float(np.clip(float((oxr_weights or {}).get("TongueLeft", 0.0)), 0.0, 1.0)),
        0.7 * float(np.clip(float((oxr_weights or {}).get("TongueRight", 0.0)), 0.0, 1.0)),
    )
    out["tongueOut"] = round(t_out if t_out >= 0.03 else 0.0, 5)

    # LookAt expression weights (used only when lookAt mode is expression-based)
    out["lookUp"] = round(0.5 * (g("eyeLookUpLeft") + g("eyeLookUpRight")), 5)
    out["lookDown"] = round(0.5 * (g("eyeLookDownLeft") + g("eyeLookDownRight")), 5)
    out["lookLeft"] = round(0.5 * (g("eyeLookOutLeft") + g("eyeLookInRight")), 5)
    out["lookRight"] = round(0.5 * (g("eyeLookInLeft") + g("eyeLookOutRight")), 5)
    return out


def lid_follow_from_gaze(
    yaw_l_rad: float,
    pitch_l_rad: float,
    yaw_r_rad: float,
    pitch_r_rad: float,
    *,
    blink_l: float = 0.0,
    blink_r: float = 0.0,
) -> dict[str, float]:
    """Compute analytic OpenXR ``EyesLook*`` lid-follow weights from eye angles (up 15°, down 30°, in 30°, out 35°).

    Convention (Blender Z-up, character facing -Y):
    - ``+yaw`` rotates gaze toward character's left (+X): Left eye OUT (35°), Right eye IN (30°).
    - ``-yaw`` rotates gaze toward character's right (-X): Left eye IN (30°), Right eye OUT (35°).
    - ``+pitch`` rotates gaze UP (15°); ``-pitch`` rotates gaze DOWN (30°).
    Faded smoothly as each eye closes (``1 - blink``).
    """
    up_max = math.radians(15.0)
    dn_max = math.radians(30.0)
    in_max = math.radians(30.0)
    out_max = math.radians(35.0)
    fade_l = float(np.clip(1.0 - float(blink_l), 0.0, 1.0))
    fade_r = float(np.clip(1.0 - float(blink_r), 0.0, 1.0))

    return {
        "EyesLookUpL": float(np.clip(pitch_l_rad / up_max, 0.0, 1.0)) * fade_l,
        "EyesLookDownL": float(np.clip(-pitch_l_rad / dn_max, 0.0, 1.0)) * fade_l,
        "EyesLookLeftL": float(np.clip(yaw_l_rad / out_max, 0.0, 1.0)) * fade_l,
        "EyesLookRightL": float(np.clip(-yaw_l_rad / in_max, 0.0, 1.0)) * fade_l,
        "EyesLookUpR": float(np.clip(pitch_r_rad / up_max, 0.0, 1.0)) * fade_r,
        "EyesLookDownR": float(np.clip(-pitch_r_rad / dn_max, 0.0, 1.0)) * fade_r,
        "EyesLookLeftR": float(np.clip(yaw_r_rad / in_max, 0.0, 1.0)) * fade_r,
        "EyesLookRightR": float(np.clip(-yaw_r_rad / out_max, 0.0, 1.0)) * fade_r,
    }


# ---------------------------------------------------------------------------
# Blender mesh/armature channel resolution & keying
# ---------------------------------------------------------------------------

def _measure_eyeball_disp_on_look_keys(
    mesh_obj,
    look_key_names: list[str],
    eye_bones: tuple[str | None, str | None] = (None, None),
) -> float:
    """Measure max vertex displacement (meters) on eyeball vertices under look shape keys.

    GNM Body/Head ``EyesLook*`` keys move eyelids only (0.0 mm on eyeball vertices), so any value
    ``<= 0.0002`` m (0.2 mm) tells the router to drive eye bones + lid-follow keys!
    """
    sk = getattr(mesh_obj.data, "shape_keys", None)
    if sk is None or "Basis" not in sk.key_blocks or not look_key_names:
        return 0.0
    nv = len(mesh_obj.data.vertices)
    if nv == 0:
        return 0.0

    # Identify eyeball vertices via vertex groups (exclude lid/brow/lash/socket groups so `eye_lid` never disables eye bones!)
    eye_tokens = [
        "eye.l", "eye.r", "left_eye", "right_eye", "lefteye", "righteye",
        "faceeye", "eye_l", "eye_r", "eye_int", "iris", "pupil", "sclera", "eyeball",
    ]
    exclude_tokens = ("lid", "brow", "lash", "socket", "rim", "bag", "crease")
    for eb in eye_bones:
        if eb:
            eye_tokens.append(str(eb).lower())
    eye_gi = {
        vg.index
        for vg in mesh_obj.vertex_groups
        if any(tok in vg.name.lower() for tok in eye_tokens)
        and not any(ex in vg.name.lower() for ex in exclude_tokens)
    }
    eye_mask = np.zeros(nv, dtype=bool)
    if eye_gi:
        for v in mesh_obj.data.vertices:
            for g in v.groups:
                if g.group in eye_gi and g.weight > 0.5:
                    eye_mask[v.index] = True
                    break
    if not np.any(eye_mask):
        # No eye vertex groups on mesh: measure max displacement across all vertices
        eye_mask[:] = True

    basis = np.empty((nv, 3), dtype=np.float32)
    sk.key_blocks["Basis"].data.foreach_get("co", basis.ravel())
    buf = np.empty_like(basis)
    max_d = 0.0
    for kn in look_key_names[:8]:
        kb = sk.key_blocks.get(kn)
        if kb is None:
            continue
        kb.data.foreach_get("co", buf.ravel())
        d = float(np.linalg.norm(buf[eye_mask] - basis[eye_mask], axis=-1).max())
        if d > max_d:
            max_d = d
    return max_d


def _find_eye_bones(arm_obj) -> tuple[str | None, str | None, dict[str, float]]:
    """Locate left/right eye bones and VRM LookAt angular limits (radians)."""
    limits = {
        "h_inner": math.radians(30.0),
        "h_outer": math.radians(35.0),
        "v_down": math.radians(30.0),
        "v_up": math.radians(15.0),
    }
    if arm_obj is None or arm_obj.type != "ARMATURE":
        return None, None, limits
    left_b = None
    right_b = None
    vrm = getattr(arm_obj.data, "angelo_vrm", None)
    if vrm is not None:
        hum = getattr(vrm, "humanoid", None)
        if hum is not None:
            lb = str(getattr(hum, "leftEye", "") or "")
            rb = str(getattr(hum, "rightEye", "") or "")
            if lb in arm_obj.pose.bones:
                left_b = lb
            if rb in arm_obj.pose.bones:
                right_b = rb
        # Only apply VRM LookAt range limits when the armature actually carries VRM LookAt config
        # (prevents Blender's default 10 deg RNA PropertyGroup values from clamping every non-VRM rig!)
        raw_hi = float(getattr(vrm, "look_at_h_inner", 10.0) or 10.0)
        raw_ho = float(getattr(vrm, "look_at_h_outer", 10.0) or 10.0)
        raw_vd = float(getattr(vrm, "look_at_v_down", 10.0) or 10.0)
        raw_vu = float(getattr(vrm, "look_at_v_up", 10.0) or 10.0)
        has_vrm_lookat = bool(
            arm_obj.data.get("angelo_vrm_configured")
            or getattr(vrm, "model_name", "")
            or len(getattr(vrm, "expressions", ())) > 0
            or len(getattr(vrm, "springs", ())) > 0
            or any(abs(v - 10.0) > 1e-3 for v in (raw_hi, raw_ho, raw_vd, raw_vu))
        )
        if has_vrm_lookat:
            limits["h_inner"] = math.radians(max(5.0, raw_hi))
            limits["h_outer"] = math.radians(max(5.0, raw_ho))
            limits["v_down"] = math.radians(max(5.0, raw_vd))
            limits["v_up"] = math.radians(max(5.0, raw_vu))
    if not left_b or not right_b:
        for cand_l, cand_r in (("eye.L", "eye.R"), ("Eye.L", "Eye.R"), ("LeftEye", "RightEye"), ("left_eye", "right_eye")):
            if not left_b and cand_l in arm_obj.pose.bones:
                left_b = cand_l
            if not right_b and cand_r in arm_obj.pose.bones:
                right_b = cand_r
    return left_b, right_b, limits


def resolve_face_channels(mesh_obj, arm_obj=None) -> dict[str, Any]:
    """Pick **exactly one** facial standard for ``mesh_obj`` (and gaze strategy with ``arm_obj``).

    Priority:
    1. ``OPENXR_68`` when >= 40 OpenXR 68 shape keys exist on ``mesh_obj``.
    2. ``ARKIT_52`` when >= 20 canonical ARKit 52 shape keys exist (beats VRM presets on Perfect Sync avatars!).
    3. ``VRM_BINDS`` when ``arm_obj.data.angelo_vrm.expressions`` defines binds.
    4. ``NO_FACE_TARGET`` otherwise.
    """
    oxr_map: dict[str, str] = {}
    ark_map: dict[str, str] = {}
    sk = getattr(mesh_obj.data, "shape_keys", None) if (mesh_obj is not None and mesh_obj.type == "MESH") else None
    if sk is not None and sk.key_blocks:
        for kb in sk.key_blocks:
            if kb.name == "Basis":
                continue
            ox = normalize_openxr_name(kb.name)
            if ox is not None and ox not in oxr_map:
                oxr_map[ox] = kb.name
            ak = face_rig_spec.canonical(kb.name)
            if ak is not None and ak not in ark_map:
                ark_map[ak] = kb.name

    standard = "NO_FACE_TARGET"
    channel_map: dict[str, Any] = {}
    vrm_binds: dict[str, list[tuple[str, str, float]]] = {}

    if len(oxr_map) >= 40:
        standard = "OPENXR_68"
        channel_map = oxr_map
    elif len(ark_map) >= 20:
        standard = "ARKIT_52"
        channel_map = ark_map
    else:
        vrm = getattr(arm_obj.data, "angelo_vrm", None) if (arm_obj is not None and arm_obj.type == "ARMATURE") else None
        exprs = getattr(vrm, "expressions", None) if vrm is not None else None
        if exprs:
            for item in exprs:
                ename = str(getattr(item, "name", "") or "").strip()
                if not ename:
                    continue
                binds_list = []
                for b in getattr(item, "binds", ()):
                    mn = str(getattr(b, "mesh_name", "") or "")
                    skn = str(getattr(b, "shape_key", "") or "")
                    wt = float(getattr(b, "weight", 1.0))
                    if skn and wt > 0.0:
                        # Keep binds on ALL meshes (primary face + separate teeth/brows/eyelashes meshes!)
                        binds_list.append((mn or (mesh_obj.name if mesh_obj else ""), skn, wt))
                if binds_list:
                    vrm_binds[ename] = binds_list
        if vrm_binds:
            standard = "VRM_BINDS"
            channel_map = vrm_binds

    # Gaze strategy
    eye_l, eye_r, eye_limits = _find_eye_bones(arm_obj)
    look_keys = [
        channel_map[k]
        for k in (
            "EyesLookUpL", "EyesLookDownL", "EyesLookLeftL", "EyesLookRightL",
            "EyesLookUpR", "EyesLookDownR", "EyesLookLeftR", "EyesLookRightR",
            "eyeLookUpLeft", "eyeLookDownLeft", "eyeLookInLeft", "eyeLookOutLeft",
            "eyeLookUpRight", "eyeLookDownRight", "eyeLookInRight", "eyeLookOutRight",
        )
        if isinstance(channel_map.get(k), str)
    ]
    eyeball_disp = _measure_eyeball_disp_on_look_keys(mesh_obj, look_keys, eye_bones=(eye_l, eye_r)) if (mesh_obj is not None and look_keys) else 0.0
    if eyeball_disp > 0.0002 and look_keys:
        gaze_mode = "SHAPE_KEYS"
    elif eye_l and eye_r:
        gaze_mode = "BONES_AND_LIDS"
    elif look_keys or (standard == "VRM_BINDS" and any(k in vrm_binds for k in ("lookUp", "lookDown", "lookLeft", "lookRight"))):
        gaze_mode = "SHAPE_KEYS"
    else:
        gaze_mode = "NONE"

    return {
        "standard": standard,
        "channel_map": channel_map,
        "gaze_mode": gaze_mode,
        "eye_bones": (eye_l, eye_r),
        "eye_limits": eye_limits,
        "eyeball_look_disp_mm": round(eyeball_disp * 1000.0, 3),
        "has_both_oxr_and_arkit": bool(len(oxr_map) >= 40 and len(ark_map) >= 20),
    }


def _insert_sk_fcurves(mesh_obj, frames: np.ndarray, key_series: dict[str, np.ndarray], *, action_name: str, breakdown_frames=None) -> int:
    import bpy
    from ..._shared.fcurve_io import ensure_channelbag

    sk = getattr(mesh_obj.data, "shape_keys", None)
    if sk is None or not key_series:
        return 0
    valid_series = [(kname, vals) for kname, vals in key_series.items() if kname in sk.key_blocks]
    if not valid_series:
        return 0
    if sk.animation_data is None:
        sk.animation_data_create()
    elif sk.animation_data.action is not None:
        # Preserve previous face animation so saving never discards it!
        sk.animation_data.action.use_fake_user = True
    sk.animation_data.action = bpy.data.actions.new(name=action_name)
    _act, _slot, bag = ensure_channelbag(sk, action_name=action_name)
    fcurves = bag.fcurves
    bd_arr = np.asarray(breakdown_frames, dtype=bool) if breakdown_frames is not None else None
    n_f = len(frames)
    fr_f = np.asarray(frames, dtype=np.float64)
    co_buf = np.empty(2 * n_f, dtype=np.float64)
    co_buf[0::2] = fr_f
    lin_interp = [1] * n_f  # Blender BEZIER=2, LINEAR=1, CONSTANT=0 (fallback via setattr if enum differs)
    bd_indices = np.flatnonzero(bd_arr[:n_f]).tolist() if bd_arr is not None else ()

    written = 0
    for kname, vals in valid_series:
        dp = f'key_blocks["{bpy.utils.escape_identifier(kname)}"].value'
        fc = fcurves.find(dp)
        if fc is None:
            fc = fcurves.new(data_path=dp)
        fc.keyframe_points.add(n_f)
        clamped = np.clip(np.nan_to_num(np.asarray(vals[:n_f], dtype=np.float64), nan=0.0, posinf=1.0, neginf=0.0), 0.0, 1.0)
        co_buf[1::2] = clamped
        fc.keyframe_points.foreach_set("co", co_buf)
        try:
            fc.keyframe_points.foreach_set("interpolation", lin_interp)
        except Exception:
            for kp in fc.keyframe_points:
                kp.interpolation = "LINEAR"
        for bi in bd_indices:
            fc.keyframe_points[bi].type = "BREAKDOWN"
        fc.update()
        written += 1
    return written


def apply_face_clip_routed(
    scene,
    face_mesh,
    arm_obj,
    frames: np.ndarray,
    face_oxr_68: np.ndarray | list[dict[str, float]],
    *,
    gaze_yaw_pitch: np.ndarray | None = None,
    action_name: str = "MoCap_Face",
    breakdown_frames: np.ndarray | None = None,
) -> dict[str, Any]:
    """Route OpenXR-68 face weights (and optional 2D gaze) to ``face_mesh`` & ``arm_obj`` using exactly one standard."""
    import bpy
    from mathutils import Matrix
    from ..._shared.fcurve_io import ensure_channelbag

    plan = resolve_face_channels(face_mesh, arm_obj)
    std = plan["standard"]
    if std == "NO_FACE_TARGET" and not (plan["gaze_mode"] == "BONES_AND_LIDS" and gaze_yaw_pitch is not None):
        return {
            "standard": "NO_FACE_TARGET",
            "keys_written": 0,
            "gaze_mode": plan["gaze_mode"],
            "eye_bones_written": 0,
        }

    # Normalize input into [T, 68] float32 OpenXR matrix
    n_f = len(frames)
    oxr_idx = {nm: i for i, nm in enumerate(OPENXR_68_EXPRESSIONS)}
    if isinstance(face_oxr_68, np.ndarray) and face_oxr_68.ndim == 2 and face_oxr_68.shape[1] == 68:
        oxr_mat = np.clip(face_oxr_68[:n_f].astype(np.float32), 0.0, 1.0)
    else:
        oxr_mat = np.zeros((n_f, 68), dtype=np.float32)
        # Overlap keys present in both ARKit-52 and OpenXR-68 (must NOT alone trigger OpenXR classification)
        _ambig = frozenset({"mouthleft", "mouthright", "tongueout"})
        for fi, raw in enumerate(face_oxr_68[:n_f]):
            if not isinstance(raw, dict) or not raw:
                continue
            oxr_unique = 0
            ark_unique = 0
            for k in raw.keys():
                k_low = str(k).strip().lower().replace("_", "")
                if k_low in _ambig:
                    continue
                if normalize_openxr_name(k) is not None:
                    oxr_unique += 1
                elif face_rig_spec.canonical(k) is not None:
                    ark_unique += 1
            if ark_unique > oxr_unique:
                from ...gnm_head.openxr_bridge import arkit52_to_openxr68
                conv = arkit52_to_openxr68({face_rig_spec.canonical(k) or k: float(v) for k, v in raw.items()})
                for nm, v in conv.items():
                    if nm in oxr_idx:
                        oxr_mat[fi, oxr_idx[nm]] = float(v)
            else:
                matched_any = False
                for k, v in raw.items():
                    nm = normalize_openxr_name(k)
                    if nm is not None:
                        oxr_mat[fi, oxr_idx[nm]] = float(np.clip(float(v), 0.0, 1.0))
                        matched_any = True
                if not matched_any:
                    from ...gnm_head.openxr_bridge import arkit52_to_openxr68
                    conv = arkit52_to_openxr68({face_rig_spec.canonical(k) or k: float(v) for k, v in raw.items()})
                    for nm, v in conv.items():
                        if nm in oxr_idx:
                            oxr_mat[fi, oxr_idx[nm]] = float(v)

    # Inject analytic lid-follow weights from gaze when gaze_yaw_pitch is provided
    gaze_arr = None
    if gaze_yaw_pitch is not None and len(gaze_yaw_pitch) >= n_f:
        gaze_arr = np.asarray(gaze_yaw_pitch[:n_f], dtype=np.float64)
        bl_i = oxr_idx["EyesClosedL"]
        br_i = oxr_idx["EyesClosedR"]
        for fi in range(n_f):
            if np.all(np.isfinite(gaze_arr[fi])):
                lids = lid_follow_from_gaze(
                    float(gaze_arr[fi, 0, 0]), float(gaze_arr[fi, 0, 1]),
                    float(gaze_arr[fi, 1, 0]), float(gaze_arr[fi, 1, 1]),
                    blink_l=float(oxr_mat[fi, bl_i]), blink_r=float(oxr_mat[fi, br_i]),
                )
                for lnm, lval in lids.items():
                    oxr_mat[fi, oxr_idx[lnm]] = float(lval)

    # Prevent double displacement when a mesh carries both OpenXR and ARKit keys
    if plan["has_both_oxr_and_arkit"] and face_mesh is not None and getattr(face_mesh.data, "shape_keys", None):
        kb = face_mesh.data.shape_keys.key_blocks
        for k in OPENXR_68_EXPRESSIONS:
            if k in kb:
                kb[k].mute = (std != "OPENXR_68")
        for k in ARKIT_52_EXPRESSIONS:
            if k in kb:
                kb[k].mute = (std != "ARKIT_52")
        face_mesh["angelo_gnm_active_standard"] = std

    keys_written = 0
    if std == "OPENXR_68":
        series = {
            actual_k: oxr_mat[:, oxr_idx[oxr_k]]
            for oxr_k, actual_k in plan["channel_map"].items()
            if oxr_k in oxr_idx
        }
        keys_written = _insert_sk_fcurves(face_mesh, frames, series, action_name=action_name, breakdown_frames=breakdown_frames)

    elif std == "ARKIT_52":
        ark_series: dict[str, np.ndarray] = {actual_k: np.zeros(n_f, dtype=np.float32) for actual_k in plan["channel_map"].values()}
        for fi in range(n_f):
            ox_d = {OPENXR_68_EXPRESSIONS[j]: float(oxr_mat[fi, j]) for j in range(68)}
            ark_d = openxr68_to_arkit52(ox_d)
            for ak, actual_k in plan["channel_map"].items():
                ark_series[actual_k][fi] = float(ark_d.get(ak, 0.0))
        keys_written = _insert_sk_fcurves(face_mesh, frames, ark_series, action_name=action_name, breakdown_frames=breakdown_frames)

    elif std == "VRM_BINDS":
        # Accumulate per-(mesh_name, shape_key) weighted contributions across VRM expression binds (clamped <= 1.0)
        by_mesh: dict[str, dict[str, np.ndarray]] = {}
        for fi in range(n_f):
            ox_d = {OPENXR_68_EXPRESSIONS[j]: float(oxr_mat[fi, j]) for j in range(68)}
            vrm_d = solve_vrm_expressions_from_openxr(ox_d)
            vrm_lower = {k.lower().replace("_", ""): v for k, v in vrm_d.items()}
            for ename, binds_list in plan["channel_map"].items():
                if plan["gaze_mode"] == "BONES_AND_LIDS" and ename in ("lookUp", "lookDown", "lookLeft", "lookRight"):
                    continue
                ew = float(vrm_d.get(ename, vrm_lower.get(ename.lower().replace("_", ""), 0.0)))
                if ew <= 1e-6:
                    # Also check direct OpenXR or canonical ARKit custom expression name match
                    ox_match = normalize_openxr_name(ename)
                    if ox_match and ox_match in ox_d:
                        ew = float(ox_d[ox_match])
                if ew <= 1e-6:
                    continue
                for mn, skn, bw in binds_list:
                    m_bucket = by_mesh.setdefault(mn, {})
                    if skn not in m_bucket:
                        m_bucket[skn] = np.zeros(n_f, dtype=np.float32)
                    m_bucket[skn][fi] = min(1.0, m_bucket[skn][fi] + ew * bw)
        for mn, series in by_mesh.items():
            mobj = scene.objects.get(mn) if mn else face_mesh
            if mobj is not None and mobj.type == "MESH":
                keys_written += _insert_sk_fcurves(
                    mobj, frames, series,
                    action_name=f"{action_name}_{mobj.name}",
                    breakdown_frames=breakdown_frames,
                )

    # Drive eye bones when gaze_mode == BONES_AND_LIDS (clamped to VRM LookAt range limits, world-space aware!)
    eye_bones_written = 0
    if plan["gaze_mode"] == "BONES_AND_LIDS" and gaze_arr is not None and arm_obj is not None:
        eye_l, eye_r = plan["eye_bones"]
        lim = plan["eye_limits"]
        _act, _slot, bag = ensure_channelbag(arm_obj, action_name=f"{action_name}_Eyes")
        fcurves = bag.fcurves
        # Compute eye orientation in world space so FBX rigs with 90-deg X object rotation look the right way!
        mw_r = arm_obj.matrix_world.to_3x3().normalized()
        mw_r_t = mw_r.transposed()
        pitch_sign = -1.0
        if eye_l in arm_obj.data.bones and eye_r in arm_obj.data.bones:
            el_w = arm_obj.matrix_world @ arm_obj.data.bones[eye_l].head_local
            er_w = arm_obj.matrix_world @ arm_obj.data.bones[eye_r].head_local
            if float(el_w.x - er_w.x) < -1e-4:
                pitch_sign = 1.0
        fr_f = np.asarray(frames, dtype=np.float64)
        co_buf = np.empty(2 * n_f, dtype=np.float64)
        co_buf[0::2] = fr_f
        lin_interp = [1] * n_f
        for ei, bname in ((0, eye_l), (1, eye_r)):
            if not bname or bname not in arm_obj.pose.bones:
                continue
            pb = arm_obj.pose.bones[bname]
            pb.rotation_mode = "QUATERNION"
            # World rotation -> armature space -> bone-local rest frame (handles FBX/glTF/VRM/Rigify seamlessly!)
            m_rest_w = (mw_r @ arm_obj.data.bones[bname].matrix_local.to_3x3()).normalized()
            m_rest_w_t = m_rest_w.transposed()
            qs = np.empty((n_f, 4), dtype=np.float64)
            prev_q = None
            for fi in range(n_f):
                yaw = float(gaze_arr[fi, ei, 0]) if np.isfinite(gaze_arr[fi, ei, 0]) else 0.0
                pitch = float(gaze_arr[fi, ei, 1]) if np.isfinite(gaze_arr[fi, ei, 1]) else 0.0
                if ei == 0:
                    yaw = float(np.clip(yaw, -lim["h_inner"], lim["h_outer"]))
                else:
                    yaw = float(np.clip(yaw, -lim["h_outer"], lim["h_inner"]))
                pitch = float(np.clip(pitch, -lim["v_down"], lim["v_up"]))
                r_gaze_w = Matrix.Rotation(yaw, 3, "Z") @ Matrix.Rotation(pitch_sign * pitch, 3, "X")
                q = (m_rest_w_t @ r_gaze_w @ m_rest_w).to_quaternion().normalized()
                if prev_q is not None and prev_q.dot(q) < 0.0:
                    q.negate()
                prev_q = q
                qs[fi] = (q.w, q.x, q.y, q.z)
            dp = f'pose.bones["{bpy.utils.escape_identifier(bname)}"].rotation_quaternion'
            for ci in range(4):
                fc = fcurves.find(dp, index=ci)
                if fc is not None:
                    fcurves.remove(fc)
                fc = fcurves.new(data_path=dp, index=ci)
                fc.keyframe_points.add(n_f)
                co_buf[1::2] = qs[:, ci]
                fc.keyframe_points.foreach_set("co", co_buf)
                try:
                    fc.keyframe_points.foreach_set("interpolation", lin_interp)
                except Exception:
                    for kp in fc.keyframe_points:
                        kp.interpolation = "LINEAR"
                fc.update()
            eye_bones_written += 1

    return {
        "standard": std,
        "keys_written": int(keys_written),
        "gaze_mode": plan["gaze_mode"],
        "eye_bones_written": int(eye_bones_written),
        "eyeball_look_disp_mm": plan["eyeball_look_disp_mm"],
    }
