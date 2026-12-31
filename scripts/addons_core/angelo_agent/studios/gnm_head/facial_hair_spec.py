# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python specs & presets for standalone barycentric-anchored 3D facial hair (NO_NUMPY_OK)."""

from __future__ import annotations

from typing import Any

FACIAL_HAIR_REGIONS: tuple[str, ...] = ("eyebrows", "eyelashes", "mustache", "beard", "stubble")
FACIAL_HAIR_REGION_IDS: dict[str, int] = {name: i for i, name in enumerate(FACIAL_HAIR_REGIONS)}

FACIAL_HAIR_PRESETS: tuple[str, ...] = (
    "NONE",
    "BROWS_LASHES",
    "STUBBLE",
    "MUSTACHE",
    "GOATEE",
    "SHORT_BEARD",
    "FULL_BEARD",
    "LONG_BEARD",
    "CUSTOM",
)

FACIAL_HAIR_OUTPUT_MODES: tuple[str, ...] = ("CURVES", "MESH_STRANDS")

DEFAULT_REGION_CONFIG: dict[str, dict[str, Any]] = {
    "eyebrows": {
        "enabled": True,
        "density": 1.0,
        "strand_count_base": 180,
        "length_mm": 11.0,
        "thickness_mm": 0.65,
        "sweep_deg": 0.0,
        "lift_deg": 0.0,
        "color": (0.12, 0.08, 0.05),
    },
    "eyelashes": {
        "enabled": True,
        "density": 1.0,
        "strand_count_base": 120,
        "length_mm": 7.5,
        "thickness_mm": 0.40,
        "sweep_deg": 0.0,
        "lift_deg": 12.0,
        "color": (0.06, 0.04, 0.03),
    },
    "mustache": {
        "enabled": False,
        "density": 1.0,
        "strand_count_base": 220,
        "length_mm": 18.0,
        "thickness_mm": 0.78,
        "sweep_deg": 0.0,
        "lift_deg": 0.0,
        "color": (0.12, 0.08, 0.05),
    },
    "beard": {
        "enabled": False,
        "density": 1.0,
        "strand_count_base": 520,
        "length_mm": 26.0,
        "thickness_mm": 0.85,
        "sweep_deg": 0.0,
        "lift_deg": 0.0,
        "goatee_only": False,
        "color": (0.12, 0.08, 0.05),
    },
    "stubble": {
        "enabled": False,
        "density": 1.0,
        "strand_count_base": 420,
        "length_mm": 3.0,
        "thickness_mm": 0.55,
        "sweep_deg": 0.0,
        "lift_deg": 0.0,
        "color": (0.14, 0.10, 0.07),
    },
}

PRESET_REGION_OVERRIDES: dict[str, dict[str, dict[str, Any]]] = {
    "NONE": {r: {"enabled": False} for r in FACIAL_HAIR_REGIONS},
    "BROWS_LASHES": {
        "eyebrows": {"enabled": True},
        "eyelashes": {"enabled": True},
        "mustache": {"enabled": False},
        "beard": {"enabled": False},
        "stubble": {"enabled": False},
    },
    "STUBBLE": {
        "eyebrows": {"enabled": True},
        "eyelashes": {"enabled": True},
        "mustache": {"enabled": False},
        "beard": {"enabled": False},
        "stubble": {"enabled": True, "density": 1.0, "length_mm": 3.2},
    },
    "MUSTACHE": {
        "eyebrows": {"enabled": True},
        "eyelashes": {"enabled": True},
        "mustache": {"enabled": True, "density": 1.1, "length_mm": 20.0},
        "beard": {"enabled": False},
        "stubble": {"enabled": False},
    },
    "GOATEE": {
        "eyebrows": {"enabled": True},
        "eyelashes": {"enabled": True},
        "mustache": {"enabled": True, "density": 1.0, "length_mm": 17.0},
        "beard": {"enabled": True, "density": 0.9, "length_mm": 22.0, "goatee_only": True},
        "stubble": {"enabled": False},
    },
    "SHORT_BEARD": {
        "eyebrows": {"enabled": True},
        "eyelashes": {"enabled": True},
        "mustache": {"enabled": True, "density": 1.0, "length_mm": 16.0},
        "beard": {"enabled": True, "density": 1.0, "length_mm": 18.0, "goatee_only": False},
        "stubble": {"enabled": True, "density": 0.55, "length_mm": 3.0},
    },
    "FULL_BEARD": {
        "eyebrows": {"enabled": True},
        "eyelashes": {"enabled": True},
        "mustache": {"enabled": True, "density": 1.2, "length_mm": 24.0},
        "beard": {"enabled": True, "density": 1.25, "length_mm": 36.0, "goatee_only": False},
        "stubble": {"enabled": True, "density": 0.6, "length_mm": 3.5},
    },
    "LONG_BEARD": {
        "eyebrows": {"enabled": True},
        "eyelashes": {"enabled": True},
        "mustache": {"enabled": True, "density": 1.25, "length_mm": 30.0},
        "beard": {"enabled": True, "density": 1.35, "length_mm": 64.0, "goatee_only": False},
        "stubble": {"enabled": True, "density": 0.55, "length_mm": 4.0},
    },
}


def resolve_facial_hair_config(
    preset: str = "BROWS_LASHES",
    region_overrides: dict[str, Any] | None = None,
    global_color: tuple[float, float, float] | list[float] | None = None,
) -> dict[str, dict[str, Any]]:
    """Merge preset defaults + per-region overrides + optional global RGB color."""
    pkey = str(preset or "BROWS_LASHES").upper()
    cfg = {r: dict(DEFAULT_REGION_CONFIG[r]) for r in FACIAL_HAIR_REGIONS}
    p_ovr = PRESET_REGION_OVERRIDES.get(pkey, {})
    for r, ovr in p_ovr.items():
        if r in cfg:
            cfg[r].update(ovr)

    if isinstance(global_color, (list, tuple)) and len(global_color) >= 3:
        gc = tuple(max(0.0, min(1.0, float(c))) for c in global_color[:3])
        for r in FACIAL_HAIR_REGIONS:
            if r == "eyelashes":
                # Keep eyelashes naturally darker than brow/beard color
                cfg[r]["color"] = tuple(round(c * 0.55, 4) for c in gc)
            else:
                cfg[r]["color"] = tuple(round(c, 4) for c in gc)

    if isinstance(region_overrides, dict):
        for raw_r, rov in region_overrides.items():
            rk = str(raw_r).strip().lower()
            if rk not in cfg or not isinstance(rov, dict):
                continue
            if "enabled" in rov and rov["enabled"] is not None:
                cfg[rk]["enabled"] = bool(rov["enabled"])
            if "density" in rov and rov["density"] is not None:
                cfg[rk]["density"] = max(0.0, min(3.0, float(rov["density"])))
            if "length_mm" in rov and rov["length_mm"] is not None:
                cfg[rk]["length_mm"] = max(1.0, min(120.0, float(rov["length_mm"])))
            if "thickness_mm" in rov and rov["thickness_mm"] is not None:
                cfg[rk]["thickness_mm"] = max(0.15, min(3.0, float(rov["thickness_mm"])))
            if "sweep_deg" in rov and rov["sweep_deg"] is not None:
                cfg[rk]["sweep_deg"] = max(-60.0, min(60.0, float(rov["sweep_deg"])))
            if "lift_deg" in rov and rov["lift_deg"] is not None:
                cfg[rk]["lift_deg"] = max(-45.0, min(60.0, float(rov["lift_deg"])))
            if "goatee_only" in rov and rov["goatee_only"] is not None:
                cfg[rk]["goatee_only"] = bool(rov["goatee_only"])
            if isinstance(rov.get("color"), (list, tuple)) and len(rov["color"]) >= 3:
                cfg[rk]["color"] = tuple(max(0.0, min(1.0, float(c))) for c in rov["color"][:3])
    return cfg
