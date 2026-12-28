# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python schema & contract for ``lookdev_turntable_ops`` (NO_NUMPY_OK)."""

from ...action_schema_types import array, boolean, enum, integer, nullable, number, obj, text

LOOKDEV_TURNTABLE_OPS = (
    "INSPECT",
    "DIAGNOSE",
    "FILM_LOOK",
    "ADD_LOOKDEV_KIT",
    "BUILD_TURNTABLE",
    "BUILD_PASS_WIPE",
    "PROBE",
)
FILM_ACTIONS = ("APPLY", "SET", "REMOVE")
FILM_PRESETS = ("NEUTRAL_ACES", "KODAK_2383", "FUJI_3513", "VISION3_500T", "BLEACH_BYPASS")
RECEIPT_MODES = ("SUMMARY", "FULL")

LOOKDEV_TURNTABLE_SCHEMA = obj(
    {
        "operation": enum(LOOKDEV_TURNTABLE_OPS, "INSPECT"),
        "target_object": nullable(text(64)),
        "target_objects": array(text(64), 0, 128, []),
        "film_action": enum(FILM_ACTIONS, "APPLY"),
        "preset": enum(FILM_PRESETS, "KODAK_2383"),
        "halation_strength": number(0.0, 2.0, 0.25),
        "halation_threshold": number(0.2, 20.0, 1.2),
        "bloom_strength": number(0.0, 2.0, 0.15),
        "anamorphic_streak": number(0.0, 2.0, 0.0),
        "grain_strength": number(0.0, 1.0, 0.06),
        "dispersion": number(0.0, 0.1, 0.004),
        "vignette": number(0.0, 1.0, 0.18),
        "frame_start": integer(-100000, 100000, 1),
        "frame_count": integer(4, 1440, 72),
        "spin_hdri": boolean(True),
        "include_macbeth": boolean(True),
        "include_spheres": boolean(True),
        "passes": array(enum(("WIREFRAME", "CLAY", "ALBEDO", "FINAL")), 2, 4, ["WIREFRAME", "CLAY", "ALBEDO", "FINAL"]),
        "dry_run": boolean(False),
        "seed": integer(0, 1000000, 7),
        "receipt": enum(RECEIPT_MODES, "SUMMARY"),
    }
)

LOOKDEV_TURNTABLE_SCHEMAS = {"lookdev_turntable_ops": LOOKDEV_TURNTABLE_SCHEMA}
LOOKDEV_TURNTABLE_SCENE_KINDS = {"lookdev_turntable_ops"}
LOOKDEV_TURNTABLE_MUTATIONS = {
    "lookdev_turntable_ops": ("scene", "object", "mesh", "materials", "compositor", "animation"),
}
LOOKDEV_TURNTABLE_GEOMETRY_KEEPS = frozenset()
LOOKDEV_TURNTABLE_NOTES = {
    "lookdev_turntable_ops": (
        "Use for scene-linear non-destructive filmic post-look compositing (additive linear halation/bloom, "
        "anamorphic streak, resolution-scaled animated grain, Kodak/Fuji/ACES/Bleach-Bypass presets with double-tonemap "
        "guard), calibrated linear Rec.709 24-patch Macbeth ColorChecker + invisible-to-GI chrome/18%-grey lookdev spheres, "
        "seamless 0..360 LINEAR turntable + HDRI spin (f0..f0+N-1 zero duplicate frame), Wireframe->Clay->Albedo->Final "
        "pass wipes, and numeric luminance PROBE checks · Not for per-light exposure -> light_mixer_adjust."
    ),
}

__all__ = (
    "FILM_ACTIONS",
    "FILM_PRESETS",
    "LOOKDEV_TURNTABLE_GEOMETRY_KEEPS",
    "LOOKDEV_TURNTABLE_MUTATIONS",
    "LOOKDEV_TURNTABLE_NOTES",
    "LOOKDEV_TURNTABLE_OPS",
    "LOOKDEV_TURNTABLE_SCENE_KINDS",
    "LOOKDEV_TURNTABLE_SCHEMA",
    "LOOKDEV_TURNTABLE_SCHEMAS",
)
