# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python schema & contract for ``shader_translate_ops`` (NO_NUMPY_OK)."""

from ...action_schema_types import array, boolean, enum, integer, nullable, obj, text

SHADER_TRANSLATE_OPS = (
    "INSPECT",
    "DIAGNOSE",
    "TRANSLATE",
    "BAKE_FALLBACKS",
    "EXPORT_BUNDLE",
)
SHADER_TARGETS = ("UE5", "UNITY_URP", "UNITY_HDRP", "GODOT", "THREE_TSL")
RECEIPT_MODES = ("SUMMARY", "FULL")

SHADER_TRANSLATE_SCHEMA = obj(
    {
        "operation": enum(SHADER_TRANSLATE_OPS, "INSPECT"),
        "target_object": nullable(text(64)),
        "material_name": nullable(text(64)),
        "target": enum(SHADER_TARGETS, "UE5"),
        "targets": array(enum(SHADER_TARGETS), 0, 5, []),
        "bake_size_px": integer(64, 4096, 1024),
        "output_dir": nullable(text(512)),
        "dry_run": boolean(False),
        "seed": integer(0, 1000000, 7),
        "receipt": enum(RECEIPT_MODES, "SUMMARY"),
    }
)

SHADER_TRANSLATE_SCHEMAS = {"shader_translate_ops": SHADER_TRANSLATE_SCHEMA}
SHADER_TRANSLATE_SCENE_KINDS = {"shader_translate_ops"}
SHADER_TRANSLATE_MUTATIONS = {
    "shader_translate_ops": ("materials", "images"),
}
SHADER_TRANSLATE_GEOMETRY_KEEPS = frozenset()
SHADER_TRANSLATE_NOTES = {
    "shader_translate_ops": (
        "Use for cross-engine procedural shader graph translation across UE5 (HLSL + safe Python Material Graph "
        "recipe, cm left-handed, DirectX -Y normals, ORM), Unity URP/HDRP (HLSL), Godot 4 (.gdshader), and "
        "Three.js (TSL/MeshPhysical), with per-socket NATIVE/APPROX/BAKED/UNSUPPORTED classification, automatic "
        "fallback map baking (zero grey materials on export), and SHA-256 verified export bundles · "
        "Not for live engine socket streaming -> engine_asset_link."
    ),
}

__all__ = (
    "SHADER_TARGETS",
    "SHADER_TRANSLATE_GEOMETRY_KEEPS",
    "SHADER_TRANSLATE_MUTATIONS",
    "SHADER_TRANSLATE_NOTES",
    "SHADER_TRANSLATE_OPS",
    "SHADER_TRANSLATE_SCENE_KINDS",
    "SHADER_TRANSLATE_SCHEMA",
    "SHADER_TRANSLATE_SCHEMAS",
)
