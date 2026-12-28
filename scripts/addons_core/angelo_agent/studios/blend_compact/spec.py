# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python schema & contract for ``blend_compact_ops`` (NO_NUMPY_OK)."""

from ...action_schema_types import boolean, enum, integer, nullable, obj, text

ANGELO_EXTENSION = ".angelo"

BLEND_COMPACT_OPS = (
    "ANALYZE",
    "COMPACT_BLEND",
    "ENCODE_ANGELO",
    "DECODE_ANGELO",
    "VERIFY_ANGELO",
)

BLEND_COMPACT_PRESETS = (
    "AUTO",
    "RAW",
    "ZSTD_SEEKABLE",
    "ZSTD_MAX",
    "LOSSLESS",
    "PERCEPTUAL",
    "AGGRESSIVE",
)

IMAGE_CODECS = ("WEBP", "AVIF")
RESTORE_ZSTD_MODES = ("STOCK_SEEKABLE", "MAX", "NONE")
BUNDLE_MODES = ("AUTO", "SINGLE", "BUNDLE", "DIRECTORY")
UNPACK_MODES = ("BLEND", "ANGELO_DIR")
RECEIPT_MODES = ("SUMMARY", "FULL")

BLEND_COMPACT_SCHEMA = obj(
    {
        "operation": enum(BLEND_COMPACT_OPS, "ANALYZE"),
        "source_path": nullable(text(512)),
        "output_path": nullable(text(512)),
        "preset": enum(BLEND_COMPACT_PRESETS, "AUTO"),
        "image_codec": enum(IMAGE_CODECS, "WEBP"),
        "orm_pack": boolean(True),
        "zstd_level": integer(1, 22, 19),
        "seek_frame_mb": integer(1, 15, 4),
        "seekable": boolean(False),
        "bundle_mode": enum(BUNDLE_MODES, "AUTO"),
        "main_member": nullable(text(256)),
        "include_linked_libraries": boolean(False),
        "unpack_mode": enum(UNPACK_MODES, "BLEND"),
        "in_place": boolean(False),
        "overwrite": boolean(False),
        "exact_scan": boolean(False),
        "verify": boolean(True),
        "restore_zstd": enum(RESTORE_ZSTD_MODES, "STOCK_SEEKABLE"),
        "receipt": enum(RECEIPT_MODES, "SUMMARY"),
    }
)

BLEND_COMPACT_SCHEMAS = {"blend_compact_ops": BLEND_COMPACT_SCHEMA}
BLEND_COMPACT_SCENE_KINDS = {"blend_compact_ops"}
BLEND_COMPACT_MUTATIONS = {
    "blend_compact_ops": ("scene", "mesh", "images", "actions"),
}
BLEND_COMPACT_GEOMETRY_KEEPS = frozenset()
BLEND_COMPACT_NOTES = {
    "blend_compact_ops": (
        "Profile .blend/.angelo size (in-memory datablock breakdown + top named assets) and save non-destructive "
        "compact files as either stock-Blender-compatible .blend (default LOSSLESS: orphan purge, safe dedup, "
        "CORNER->POINT, pixel-exact WebP/EXR-PIZ + seekable/LDM Zstd; optional PERCEPTUAL/AGGRESSIVE: ORM pack, "
        "lossy WebP/AVIF, EXR-DWAA, origin-safe BitRound, linear F-curve decimation) or Angelo's reversible "
        "SDNA-aware .angelo format (default RAW = 100% bit-exact single ANGELO01 or multi-file concurrent bundle "
        "ANGBDL01 / .angelo workspace directory with SHA-256 verification; optional PERCEPTUAL/AGGRESSIVE for max "
        "shrinkage; refuses overwriting existing files unless overwrite=true) · Not for GPU VRAM downscaling/relinking -> vram_relink_ops."
    ),
}

__all__ = (
    "ANGELO_EXTENSION",
    "BLEND_COMPACT_GEOMETRY_KEEPS",
    "BLEND_COMPACT_MUTATIONS",
    "BLEND_COMPACT_NOTES",
    "BLEND_COMPACT_OPS",
    "BLEND_COMPACT_PRESETS",
    "BLEND_COMPACT_SCENE_KINDS",
    "BLEND_COMPACT_SCHEMA",
    "BLEND_COMPACT_SCHEMAS",
    "BUNDLE_MODES",
    "IMAGE_CODECS",
    "RECEIPT_MODES",
    "RESTORE_ZSTD_MODES",
    "UNPACK_MODES",
)
