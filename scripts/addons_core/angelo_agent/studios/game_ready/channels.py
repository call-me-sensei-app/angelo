# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy deterministic engine PBR channel packing (Unreal ORM, Unity HDRP/URP MaskMap, Godot ORM)."""

from __future__ import annotations

import numpy as np

ENGINE_PACK_SPECS = {
    "UNREAL": {
        "label": "Unreal Engine ORM (DirectX Normal)",
        "suffix": "ORM",
        "channels": {"R": "AO", "G": "Roughness", "B": "Metallic", "A": "1.0"},
        "normal_y_sign": -1.0,
        "colorspace": "Non-Color",
    },
    "UNITY_HDRP": {
        "label": "Unity HDRP MaskMap (OpenGL Normal)",
        "suffix": "MaskMap",
        "channels": {"R": "Metallic", "G": "AO", "B": "DetailMask", "A": "Smoothness (1-Roughness)"},
        "normal_y_sign": 1.0,
        "colorspace": "Non-Color",
    },
    "UNITY_URP": {
        "label": "Unity URP MaskMap (assign to Metallic + Occlusion, OpenGL Normal)",
        "suffix": "MaskMap",
        "channels": {"R": "Metallic", "G": "AO", "B": "DetailMask", "A": "Smoothness (1-Roughness)"},
        "normal_y_sign": 1.0,
        "colorspace": "Non-Color",
    },
    "GODOT": {
        "label": "Godot 4 ORM (OpenGL Normal)",
        "suffix": "ORM",
        "channels": {"R": "AO", "G": "Roughness", "B": "Metallic", "A": "1.0"},
        "normal_y_sign": 1.0,
        "colorspace": "Non-Color",
    },
}


def pack_engine_channels(engine, ao_hw, roughness_hw, metallic_hw, *, detail_mask_value=0.5, normal_hw3=None):
    """Pack grayscale ``(H, W)`` PBR maps into ``(packed_rgba_hw4, converted_normal_rgba_hw4_or_None, spec_dict)``.

    Unreal ORM:   R=AO, G=Roughness, B=Metallic, A=1.0, Normal Y = -1 (DirectX)
    Unity MaskMap: R=Metallic, G=AO, B=DetailMask, A=1-Roughness, Normal Y = +1 (OpenGL)
    Godot ORM:    R=AO, G=Roughness, B=Metallic, A=1.0, Normal Y = +1 (OpenGL)
    """
    eng = str(engine or "UNREAL").upper()
    if eng not in ENGINE_PACK_SPECS:
        raise ValueError(f"Unsupported engine {eng!r}; expected one of {tuple(ENGINE_PACK_SPECS.keys())}")
    spec = ENGINE_PACK_SPECS[eng]

    ao = np.clip(np.asarray(ao_hw, dtype=np.float32), 0.0, 1.0)
    rgh = np.clip(np.asarray(roughness_hw, dtype=np.float32), 0.0, 1.0)
    mtl = np.clip(np.asarray(metallic_hw, dtype=np.float32), 0.0, 1.0)
    if ao.shape != rgh.shape or ao.shape != mtl.shape or ao.ndim != 2:
        raise ValueError(f"Channel maps must share identical 2D shape; got AO={ao.shape}, R={rgh.shape}, M={mtl.shape}")
    h, w = ao.shape
    packed = np.ones((h, w, 4), dtype=np.float32)

    if eng in {"UNREAL", "GODOT"}:
        packed[..., 0] = ao
        packed[..., 1] = rgh
        packed[..., 2] = mtl
        packed[..., 3] = 1.0
    else:  # UNITY_HDRP / UNITY_URP
        packed[..., 0] = mtl
        packed[..., 1] = ao
        packed[..., 2] = float(np.clip(detail_mask_value, 0.0, 1.0))
        packed[..., 3] = 1.0 - rgh

    out_nrm = None
    if normal_hw3 is not None:
        nrm = np.clip(np.asarray(normal_hw3, dtype=np.float32)[..., :3], 0.0, 1.0)
        out_nrm = np.ones((nrm.shape[0], nrm.shape[1], 4), dtype=np.float32)
        out_nrm[..., 0] = nrm[..., 0]
        out_nrm[..., 1] = (1.0 - nrm[..., 1]) if spec["normal_y_sign"] < 0.0 else nrm[..., 1]
        out_nrm[..., 2] = nrm[..., 2]

    return packed, out_nrm, dict(spec)
