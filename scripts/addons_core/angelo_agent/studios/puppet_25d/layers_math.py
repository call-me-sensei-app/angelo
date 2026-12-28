# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy 2.5D layered puppet math: role inference, safe inpainting, concentric curved cards, FFD & springs."""

from __future__ import annotations

import math
import re

import numpy as np

# Ordered back-to-front: (role, z_index, parallax, curvature_mult, parent_bone, clip_to_role)
CANONICAL_LAYERS = (
    ("back_hair", -5, -0.45, 1.00, "BackHair", None),
    ("body", -4, -0.08, 1.00, "Torso", None),
    ("neck", -3, -0.04, 1.00, "Neck", None),
    ("ears", -2, -0.22, 1.00, "Head", None),
    ("head_base", 0, 0.14, 1.00, "Head", None),
    ("eye_sclera_L", 1, 0.42, 1.00, "Head", None),
    ("eye_sclera_R", 1, 0.42, 1.00, "Head", None),
    ("eye_iris_L", 2, 0.54, 1.00, "EyeGaze_L", "eye_sclera_L"),
    ("eye_iris_R", 2, 0.54, 1.00, "EyeGaze_R", "eye_sclera_R"),
    ("eye_lid_L", 3, 0.46, 1.00, "Head", None),
    ("eye_lid_R", 3, 0.46, 1.00, "Head", None),
    ("brow_L", 4, 0.48, 1.00, "Head", None),
    ("brow_R", 4, 0.48, 1.00, "Head", None),
    ("nose", 5, 0.68, 1.00, "Head", None),
    ("mouth", 5, 0.56, 1.00, "Head", None),
    ("side_hair_L", 6, 0.34, 1.00, "SideHair_L", None),
    ("side_hair_R", 6, 0.34, 1.00, "SideHair_R", None),
    ("bangs", 7, 0.48, 1.00, "Bangs", None),
    ("accessory", 8, 0.30, 1.00, "Head", None),
)
LAYER_SPEC_BY_ROLE = {row[0]: row for row in CANONICAL_LAYERS}

_CAMEL_RE = re.compile(r"([a-z0-9])([A-Z])")
_TOK_SPLIT_RE = re.compile(r"[^a-z0-9]+")


def _detect_side(tokens: set[str], raw: str) -> str:
    """Return 'L', 'R', or '' using whole tokens and CJK markers (never mid-word substrings)."""
    has_l = bool(tokens & {"l", "left", "lt"}) or ("左" in raw) or ("왼" in raw)
    has_r = bool(tokens & {"r", "right", "rt"}) or ("右" in raw) or ("오른" in raw)
    if has_l and not has_r:
        return "L"
    if has_r and not has_l:
        return "R"
    return ""


def infer_layer_role(name: str) -> str:
    """Infer canonical 2.5D semantic role from an arbitrary PSD/PNG layer name (whole-token + CJK safe)."""
    raw = str(name or "").strip()
    if raw in LAYER_SPEC_BY_ROLE:
        return raw
    norm = _CAMEL_RE.sub(r"\1_\2", raw).lower()
    if norm in LAYER_SPEC_BY_ROLE:
        return norm
    toks = {t for t in _TOK_SPLIT_RE.split(norm) if t}
    side = _detect_side(toks, raw) or "L"

    # Hair layers
    if (("back" in toks or "rear" in toks) and "hair" in toks) or ("後ろ髪" in raw or "後髪" in raw or "뒷머리" in raw):
        return "back_hair"
    if (toks & {"bang", "bangs", "fringe", "forelock"}) or ("front" in toks and "hair" in toks) or ("前髪" in raw or "앞머리" in raw):
        return "bangs"
    if ("side" in toks and "hair" in toks) or ("横髪" in raw or "もみあげ" in raw or "옆머리" in raw):
        return f"side_hair_{side}"

    # Brows MUST be tested before eyes so "eyebrow" never matches eye_lid
    if (toks & {"brow", "brows", "eyebrow", "eyebrows"}) or ("眉" in raw or "눈썹" in raw):
        return f"brow_{side}"

    # Eyes (explicit lid/lash first, then sclera/white, then iris/pupil/generic eye)
    if (toks & {"lid", "eyelid", "lash", "eyelash", "lashes"}) or ("まぶた" in raw or "まつ毛" in raw or "まつげ" in raw or "속눈썹" in raw):
        return f"eye_lid_{side}"
    if (toks & {"sclera", "eyewhite"}) or ("eye" in toks and "white" in toks) or ("白目" in raw or "흰자" in raw):
        return f"eye_sclera_{side}"
    if (toks & {"iris", "pupil", "highlight", "eye", "eyes"}) or ("瞳" in raw or "黒目" in raw or "虹彩" in raw or "目" in raw or "눈" in raw):
        return f"eye_iris_{side}"

    # Mouth, nose, ears, neck, face/head, body
    if (toks & {"mouth", "lip", "lips"}) or ("口" in raw or "입" in raw):
        return "mouth"
    if ("nose" in toks) or ("鼻" in raw or "코" in raw):
        return "nose"
    if (toks & {"ear", "ears"}) or ("耳" in raw or "귀" in raw):
        return "ears"
    if ("neck" in toks) or ("首" in raw or "목" in raw):
        return "neck"
    if (toks & {"head", "face", "skin", "jaw", "chin"}) or ("顔" in raw or "頭" in raw or "얼굴" in raw):
        return "head_base"
    if (toks & {"body", "torso", "cloth", "clothes", "shirt", "dress", "jacket", "cardigan", "coat", "outfit"}) or ("体" in raw or "服" in raw or "몸" in raw):
        return "body"
    return "accessory"


def dilate_rgb_into_transparent(rgba_u8: np.ndarray, iterations: int = 4) -> np.ndarray:
    """Bleed boundary RGB into alpha==0 pixels to prevent dark fringe halos under bilinear filtering."""
    arr = np.ascontiguousarray(rgba_u8, dtype=np.uint8).copy()
    rgb = arr[..., :3].astype(np.float32)
    mask = arr[..., 3] > 2
    for _ in range(max(0, int(iterations))):
        if mask.all() or not mask.any():
            break
        acc = np.zeros_like(rgb)
        cnt = np.zeros(mask.shape, dtype=np.float32)
        p_rgb = np.pad(rgb, ((1, 1), (1, 1), (0, 0)), mode="edge")
        p_m = np.pad(mask, ((1, 1), (1, 1)), mode="constant", constant_values=False)
        for ys, xs in (
            (slice(0, -2), slice(1, -1)),
            (slice(2, None), slice(1, -1)),
            (slice(1, -1), slice(0, -2)),
            (slice(1, -1), slice(2, None)),
        ):
            w = p_m[ys, xs].astype(np.float32)
            acc += p_rgb[ys, xs] * w[..., None]
            cnt += w
        fill = (~mask) & (cnt > 0.0)
        if not fill.any():
            break
        rgb[fill] = acc[fill] / cnt[fill, None]
        mask = mask | fill
    arr[..., :3] = np.clip(np.round(rgb), 0, 255).astype(np.uint8)
    return arr


def inpaint_rgba_region(
    rgba_u8: np.ndarray,
    hole_mask: np.ndarray,
    iterations: int = 24,
    *,
    support_mask: np.ndarray | None = None,
) -> np.ndarray:
    """Edge-padded harmonic diffusion inpainting (zero wrap-around bleed; respects ``support_mask``)."""
    arr = np.ascontiguousarray(rgba_u8, dtype=np.uint8).copy()
    hole = np.asarray(hole_mask, dtype=bool)
    if support_mask is not None:
        hole = hole & np.asarray(support_mask, dtype=bool)
    if not hole.any():
        return arr
    valid = (arr[..., 3] > 20) & (~hole)
    if not valid.any():
        return arr
    mean_rgb = arr[valid, :3].astype(np.float32).mean(axis=0)
    rgb = arr[..., :3].astype(np.float32)
    rgb[hole] = mean_rgb
    for _ in range(max(1, int(iterations))):
        pad = np.pad(rgb, ((1, 1), (1, 1), (0, 0)), mode="edge")
        nb = (pad[:-2, 1:-1] + pad[2:, 1:-1] + pad[1:-1, :-2] + pad[1:-1, 2:]) * 0.25
        rgb[hole] = nb[hole]
    arr[..., :3] = np.clip(np.round(rgb), 0, 255).astype(np.uint8)
    arr[hole, 3] = np.maximum(arr[hole, 3], 255)
    return arr


def build_curved_card_mesh_data(
    rgba_u8: np.ndarray,
    canvas_w: int,
    canvas_h: int,
    *,
    height_m: float = 1.6,
    z_offset_m: float = 0.0,
    curvature: float = 0.22,
    grid_subdiv: int = 12,
    pad_px: int = 3,
) -> dict | None:
    """Build alpha-trimmed, gently curved quad grid mesh data in Blender coordinates (+X left, -Y front, +Z up)."""
    ys, xs = np.nonzero(rgba_u8[..., 3] > 4)
    if len(ys) == 0:
        return None
    y0 = max(0, int(ys.min()) - pad_px)
    y1 = min(canvas_h - 1, int(ys.max()) + pad_px)
    x0 = max(0, int(xs.min()) - pad_px)
    x1 = min(canvas_w - 1, int(xs.max()) + pad_px)

    aspect = float(canvas_w) / max(float(canvas_h), 1.0)
    width_m = float(height_m) * aspect
    nx = max(2, int(grid_subdiv))
    ny = max(2, int(grid_subdiv))

    u0, u1 = x0 / float(canvas_w), (x1 + 1) / float(canvas_w)
    v_top = 1.0 - (y0 / float(canvas_h))
    v_bot = 1.0 - ((y1 + 1) / float(canvas_h))

    us = np.linspace(u0, u1, nx + 1, dtype=np.float32)
    vs = np.linspace(v_bot, v_top, ny + 1, dtype=np.float32)
    uu, vv = np.meshgrid(us, vs)

    x_world = (uu - 0.5) * width_m
    z_world = vv * float(height_m)
    rx_norm = (uu - 0.5) * 2.0
    rz_norm = (vv - 0.55) * 2.0
    bow = float(curvature) * (0.06 * float(height_m)) * (rx_norm * rx_norm + 0.35 * rz_norm * rz_norm)
    y_world = -float(z_offset_m) + bow

    verts = np.stack([x_world, y_world, z_world], axis=-1).reshape((-1, 3))
    uvs = np.stack([uu, vv], axis=-1).reshape((-1, 2))
    faces = []
    stride = nx + 1
    for iy in range(ny):
        for ix in range(nx):
            a = iy * stride + ix
            faces.append((a, a + 1, a + stride + 1, a + stride))

    return {
        "verts": verts,
        "uvs": uvs,
        "faces": faces,
        "bbox_px": (y0, x0, y1 + 1, x1 + 1),
        "uv_bounds": (u0, v_bot, u1, v_top),
        "world_xz_bounds": (float(x_world.min()), float(z_world.min()), float(x_world.max()), float(z_world.max())),
        "center_world": (float(x_world.mean()), float(y_world.mean()), float(z_world.mean())),
    }


def compute_puppet_shape_keys(
    verts: np.ndarray,
    role: str,
    head_center: tuple[float, float, float],
    head_radius: float,
    *,
    parallax: float = 0.2,
    max_turn_deg: float = 40.0,
    eye_center_z: float | None = None,
) -> dict[str, np.ndarray]:
    """Compute concentric spherical-shell Head-Turn FFD and core ARKit-named expression shape key deltas."""
    v = np.asarray(verts, dtype=np.float32)
    hc = np.array(head_center, dtype=np.float32)
    r = max(float(head_radius), 1e-3)
    rel = v - hc[None, :]
    rx = rel[:, 0] / r
    rz = rel[:, 2] / r

    yaw_rad = math.radians(float(max_turn_deg))
    pitch_rad = math.radians(float(max_turn_deg) * 0.72)
    sin_y = math.sin(yaw_rad)
    cos_y = math.cos(yaw_rad)
    sin_p = math.sin(pitch_rad)
    par = float(parallax)

    keys: dict[str, np.ndarray] = {}
    if role == "body":
        for name, sgn in (("HeadTurn_L", 1.0), ("HeadTurn_R", -1.0)):
            d = np.zeros_like(v)
            d[:, 0] = sgn * 0.04 * r * sin_y * np.clip(1.0 + rz, 0.0, 1.0)
            keys[name] = d
        return keys

    # Concentric spherical-shell FFD head turn:
    # Turning head left (HeadTurn_L, sgn=+1, Rz(+yaw)) shifts +X cheek BACK (+Y) and -X cheek FORWARD (-Y),
    # while positive-parallax front features slide toward +X (matching real 3D head turn with zero layer crossing!).
    for name, sgn in (("HeadTurn_L", 1.0), ("HeadTurn_R", -1.0)):
        d = np.zeros_like(v)
        far_side = np.clip(-sgn * rx, 0.0, 1.5)
        foreshorten = 1.0 - (1.0 - cos_y) * (0.24 + 0.28 * far_side)
        shift_x = sgn * par * r * 0.34 * sin_y
        d[:, 0] = (rel[:, 0] * (foreshorten - 1.0)) + shift_x
        d[:, 1] = sgn * rel[:, 0] * sin_y * 0.36
        d[:, 2] = -0.03 * r * far_side * sin_y
        keys[name] = d

    for name, sgn in (("HeadPitch_Up", 1.0), ("HeadPitch_Down", -1.0)):
        d = np.zeros_like(v)
        shift_z = sgn * par * r * 0.28 * sin_p
        d[:, 2] = shift_z - (1.0 - math.cos(pitch_rad)) * 0.18 * rel[:, 2]
        d[:, 1] = sgn * rel[:, 2] * sin_p * 0.32
        lower = np.clip(-rz, 0.0, 1.2)
        d[:, 0] = sgn * 0.035 * rel[:, 0] * lower * sin_p
        keys[name] = d

    # Core ARKit-named expression shape keys (14 targeted facial morphs across eyes, brows, mouth, cheeks)
    c_local = v.mean(axis=0)
    blink_z = float(eye_center_z) if eye_center_z is not None else float(c_local[2])
    if role in ("eye_sclera_L", "eye_iris_L", "eye_lid_L"):
        blink = np.zeros_like(v)
        blink[:, 2] = (blink_z - v[:, 2]) * (0.94 if "lid" not in role else 0.88)
        keys["eyeBlinkLeft"] = blink
    if role in ("eye_sclera_R", "eye_iris_R", "eye_lid_R"):
        blink = np.zeros_like(v)
        blink[:, 2] = (blink_z - v[:, 2]) * (0.94 if "lid" not in role else 0.88)
        keys["eyeBlinkRight"] = blink

    if role == "eye_iris_L":
        gaze = 0.095 * r
        keys["eyeLookInLeft"] = np.tile(np.array([-gaze, 0.0, 0.0], dtype=np.float32), (len(v), 1))
        keys["eyeLookOutLeft"] = np.tile(np.array([gaze, 0.0, 0.0], dtype=np.float32), (len(v), 1))
        keys["eyeLookUpLeft"] = np.tile(np.array([0.0, 0.0, gaze * 0.7], dtype=np.float32), (len(v), 1))
        keys["eyeLookDownLeft"] = np.tile(np.array([0.0, 0.0, -gaze * 0.7], dtype=np.float32), (len(v), 1))
    elif role == "eye_iris_R":
        gaze = 0.095 * r
        keys["eyeLookInRight"] = np.tile(np.array([gaze, 0.0, 0.0], dtype=np.float32), (len(v), 1))
        keys["eyeLookOutRight"] = np.tile(np.array([-gaze, 0.0, 0.0], dtype=np.float32), (len(v), 1))
        keys["eyeLookUpRight"] = np.tile(np.array([0.0, 0.0, gaze * 0.7], dtype=np.float32), (len(v), 1))
        keys["eyeLookDownRight"] = np.tile(np.array([0.0, 0.0, -gaze * 0.7], dtype=np.float32), (len(v), 1))

    if role == "brow_L":
        keys["browInnerUp"] = np.tile(np.array([0.0, 0.0, 0.06 * r], dtype=np.float32), (len(v), 1))
        keys["browDownLeft"] = np.tile(np.array([0.0, 0.0, -0.055 * r], dtype=np.float32), (len(v), 1))
    elif role == "brow_R":
        keys["browInnerUp"] = np.tile(np.array([0.0, 0.0, 0.06 * r], dtype=np.float32), (len(v), 1))
        keys["browDownRight"] = np.tile(np.array([0.0, 0.0, -0.055 * r], dtype=np.float32), (len(v), 1))

    if role == "mouth":
        jaw = np.zeros_like(v)
        jaw[:, 2] = (v[:, 2] - c_local[2]) * 1.15 - 0.045 * r
        jaw[:, 0] = (v[:, 0] - c_local[0]) * -0.15
        keys["jawOpen"] = jaw
        for side_key, sgn in (("mouthSmileLeft", 1.0), ("mouthSmileRight", -1.0)):
            sm = np.zeros_like(v)
            corner = np.clip(sgn * (v[:, 0] - c_local[0]) / max(0.08 * r, 1e-4), 0.0, 1.0)
            sm[:, 2] = 0.05 * r * corner
            sm[:, 0] = sgn * 0.03 * r * corner
            keys[side_key] = sm

    if role == "head_base":
        puff = np.zeros_like(v)
        cheek = np.exp(-((np.abs(rx) - 0.55) / 0.35) ** 2 - ((rz + 0.22) / 0.32) ** 2)
        puff[:, 0] = np.sign(rel[:, 0]) * 0.075 * r * cheek
        keys["cheekPuff"] = puff

    return keys


def simulate_hair_spring_track(
    drive_angles_rad: np.ndarray,
    *,
    fps: float = 24.0,
    stiffness: float = 14.0,
    damping: float = 0.32,
    lag_gain: float = 0.55,
    max_sway_rad: float = 0.42,
) -> np.ndarray:
    """Solve unconditionally stable damped spring secondary hair sway from a head-rotation sequence."""
    angles = np.asarray(drive_angles_rad, dtype=np.float64)
    n = len(angles)
    if n == 0:
        return np.zeros(0, dtype=np.float32)
    dt = 1.0 / max(float(fps), 1.0)
    k = max(1.0, float(stiffness))
    c = 2.0 * math.sqrt(k) * max(0.05, float(damping))
    substeps = max(4, int(math.ceil(dt * math.sqrt(k) * 4.0)))
    h = dt / substeps

    x = 0.0
    v = 0.0
    out = np.zeros(n, dtype=np.float32)
    for i in range(n):
        prev_a = angles[max(0, i - 1)]
        curr_a = angles[i]
        vel_drive = (curr_a - prev_a) / dt
        target = -float(lag_gain) * vel_drive * 0.18
        for _ in range(substeps):
            acc = k * (target - x) - c * v
            v += acc * h
            x += v * h
            if x > max_sway_rad:
                x = max_sway_rad
                v = min(0.0, v)
            elif x < -max_sway_rad:
                x = -max_sway_rad
                v = max(0.0, v)
        out[i] = float(x)
    return out
