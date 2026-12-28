# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python Macbeth ColorChecker linear Rec.709 swatches, Film Look presets & seamless turntable math (NO_NUMPY_OK)."""

from __future__ import annotations

# Standard 24-patch X-Rite / BabelColor ColorChecker24 (Post-Nov 2014) CIE L*a*b* D50 -> Bradford D50->D65 -> Linear Rec.709.
MACBETH_24_LINEAR_REC709 = (
    ("Dark Skin", (0.1737, 0.0788, 0.0528)),
    ("Light Skin", (0.5599, 0.2774, 0.2109)),
    ("Blue Sky", (0.1042, 0.1889, 0.3289)),
    ("Foliage", (0.1058, 0.1507, 0.0508)),
    ("Blue Flower", (0.2275, 0.2124, 0.4264)),
    ("Bluish Green", (0.1153, 0.5074, 0.4111)),
    ("Orange", (0.7460, 0.2021, 0.0298)),
    ("Purplish Blue", (0.0587, 0.1012, 0.3877)),
    ("Moderate Red", (0.5602, 0.0801, 0.1146)),
    ("Purple", (0.1092, 0.0420, 0.1381)),
    ("Yellow Green", (0.3328, 0.4973, 0.0426)),
    ("Orange Yellow", (0.7711, 0.3578, 0.0204)),
    ("Blue", (0.0209, 0.0475, 0.2841)),
    ("Green", (0.0461, 0.2920, 0.0615)),
    ("Red", (0.4462, 0.0364, 0.0405)),
    ("Yellow", (0.8418, 0.5743, 0.0046)),
    ("Magenta", (0.5224, 0.0778, 0.2893)),
    ("Cyan", (0.0000, 0.2337, 0.3772)),
    ("White 9.5", (0.8797, 0.8849, 0.8342)),
    ("Neutral 8", (0.5846, 0.5921, 0.5844)),
    ("Neutral 6.5", (0.3578, 0.3670, 0.3652)),
    ("Neutral 5", (0.1901, 0.1908, 0.1898)),
    ("Neutral 3.5", (0.0859, 0.0887, 0.0898)),
    ("Black 2", (0.0314, 0.0315, 0.0323)),
)

FILM_PRESET_PARAMS = {
    "NEUTRAL_ACES": {"lift": (1.0, 1.0, 1.0), "gamma": (1.0, 1.0, 1.0), "gain": (1.0, 1.0, 1.0), "sat": 1.0, "halation_tint": (1.0, 0.22, 0.06), "display_referred": False},
    "KODAK_2383": {"lift": (0.985, 0.995, 1.015), "gamma": (1.01, 1.0, 0.985), "gain": (1.04, 1.01, 0.96), "sat": 1.08, "halation_tint": (1.0, 0.18, 0.04), "display_referred": True},
    "FUJI_3513": {"lift": (0.98, 1.01, 1.01), "gamma": (0.99, 1.02, 1.0), "gain": (1.01, 1.02, 0.98), "sat": 1.05, "halation_tint": (1.0, 0.24, 0.08), "display_referred": True},
    "VISION3_500T": {"lift": (0.97, 0.99, 1.03), "gamma": (1.0, 1.0, 0.99), "gain": (1.03, 1.0, 0.95), "sat": 1.04, "halation_tint": (1.0, 0.14, 0.03), "display_referred": False},
    "BLEACH_BYPASS": {"lift": (0.96, 0.96, 0.97), "gamma": (0.94, 0.94, 0.94), "gain": (1.12, 1.12, 1.10), "sat": 0.45, "halation_tint": (1.0, 0.35, 0.25), "display_referred": True},
}


def turntable_schedule(frame_start: int = 1, frame_count: int = 72) -> dict:
    """Compute seamless loop schedule: key 0 deg at f0, 360 deg at f0 + N, render f0..f0+N-1 (no duplicate seam)."""
    f0 = int(frame_start)
    n = max(4, int(frame_count))
    return {
        "frame_start": f0,
        "key_end_frame": f0 + n,
        "render_end_frame": f0 + n - 1,
        "frame_count": n,
        "deg_per_frame": round(360.0 / float(n), 4),
        "loop_seamless": True,
    }


def check_double_tonemap(preset: str, view_transform: str) -> bool:
    """Warn if a display-referred print-emulation preset is stacked onto a tone-mapped AgX/Filmic view transform."""
    spec = FILM_PRESET_PARAMS.get(str(preset).upper(), FILM_PRESET_PARAMS["NEUTRAL_ACES"])
    vt = str(view_transform or "AgX").lower()
    return bool(spec["display_referred"]) and ("agx" in vt or "filmic" in vt)


__all__ = (
    "FILM_PRESET_PARAMS",
    "MACBETH_24_LINEAR_REC709",
    "check_double_tonemap",
    "turntable_schedule",
)
