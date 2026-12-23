# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Managed ``texture_bake`` schema, budget guards, and registry tables (NO_NUMPY_OK)."""

from pathlib import Path

from .action_schema_types import NULLABLE_POINTER, boolean, enum, integer, nullable, number, obj, text
from .refusal_codes import RefusalError

BAKE_TYPES = ("DIFFUSE", "NORMAL", "AO", "ROUGHNESS", "EMIT", "COMBINED")
BAKE_FILE_FORMATS = ("PNG", "OPEN_EXR", "JPEG")
DATA_BAKE_TYPES = frozenset({"NORMAL", "AO", "ROUGHNESS"})

MIN_BAKE_DIM = 64
MAX_BAKE_DIM = 4096
MIN_BAKE_SAMPLES = 1
MAX_BAKE_SAMPLES = 128
# Guard interactive synchronous baking against heavy multi-second/minute jobs:
# 128M sample-pixels (also strictly below 4096*4096*32 = 536.8M).
MAX_BAKE_SAMPLE_PIXELS = 128_000_000

TEXTURE_BAKE_SCHEMA = obj({
    "bake_type": enum(BAKE_TYPES, "DIFFUSE"),
    "image_name": text(64, default="Angelo_Bake"),
    "width": integer(MIN_BAKE_DIM, MAX_BAKE_DIM, 1024),
    "height": integer(MIN_BAKE_DIM, MAX_BAKE_DIM, 1024),
    "samples": integer(MIN_BAKE_SAMPLES, MAX_BAKE_SAMPLES, 16),
    "margin": integer(0, 64, 16),
    "uv_map": nullable(text(64)),
    "source_object": NULLABLE_POINTER,
    "ray_distance": number(0.0, 10.0, 0.1),
    "cage_extrusion": number(0.0, 10.0, 0.05),
    "save_path": nullable(text(1024)),
    "file_format": enum(BAKE_FILE_FORMATS, "PNG"),
    "pack_image": boolean(True),
    "overwrite": boolean(True),
}, required=("bake_type",))

V330_TEXTURE_BAKE_SCHEMAS = {
    "texture_bake": TEXTURE_BAKE_SCHEMA,
}
V330_TEXTURE_BAKE_CREATE_KINDS = frozenset()
V330_TEXTURE_BAKE_SCENE_KINDS = frozenset()
V330_TEXTURE_BAKE_MUTATIONS = {
    "texture_bake": ("object", "materials", "images"),
}
V330_TEXTURE_BAKE_GEOMETRY_KEEPS = frozenset({"texture_bake"})
V330_TEXTURE_BAKE_NOTES = {
    "texture_bake": (
        "Managed Cycles texture bake (DIFFUSE/NORMAL/AO/ROUGHNESS/EMIT/COMBINED) with optional "
        "selected-to-active source_object, heavy-bake budget guard (advising angelo_job_start), "
        "confined post-verify save_path, hydration-safe packed image tracking, and full state restoration."
    ),
}


def check_bake_budget(width, height, samples):
    """Refuse heavy synchronous bakes exceeding ``MAX_BAKE_SAMPLE_PIXELS`` and advise ``angelo_job_start``."""
    w, h, s = int(width), int(height), int(samples)
    if w < MIN_BAKE_DIM or w > MAX_BAKE_DIM or h < MIN_BAKE_DIM or h > MAX_BAKE_DIM:
        raise RefusalError(
            f"Bake resolution {w}x{h} outside allowed range {MIN_BAKE_DIM}..{MAX_BAKE_DIM}",
            code="VALIDATION",
        )
    if s < MIN_BAKE_SAMPLES or s > MAX_BAKE_SAMPLES:
        raise RefusalError(
            f"Bake samples {s} outside allowed range {MIN_BAKE_SAMPLES}..{MAX_BAKE_SAMPLES}",
            code="VALIDATION",
        )
    sample_pixels = w * h * s
    if sample_pixels > MAX_BAKE_SAMPLE_PIXELS:
        raise RefusalError(
            f"Requested bake workload ({w}x{h}x{s} = {sample_pixels:,} sample-pixels) exceeds the "
            f"synchronous limit ({MAX_BAKE_SAMPLE_PIXELS:,}); use angelo_job_start for background high-res baking",
            code="LIMIT_EXCEEDED",
        )
    return sample_pixels


def _screen_save_path(raw_path):
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise RefusalError("save_path must be a non-empty string when provided", code="VALIDATION")
    if "\0" in raw_path or any(ord(c) < 32 or ord(c) == 127 or c in ("\x85", "\u2028", "\u2029") for c in raw_path):
        raise RefusalError("save_path contains NUL or control characters", code="READ_ONLY")
    stripped = raw_path.strip()
    if "://" in stripped:
        raise RefusalError("save_path cannot use a URI scheme", code="READ_ONLY")
    if ".." in Path(stripped.replace("\\", "/")).parts:
        raise RefusalError("save_path cannot contain '..' path traversal", code="READ_ONLY")
    return stripped


def _canon_texture_bake(result, _raw):
    p = result["parameters"]
    check_bake_budget(p["width"], p["height"], p["samples"])
    if p.get("save_path") is not None:
        p["save_path"] = _screen_save_path(p["save_path"])
    if not bool(p.get("pack_image", True)) and p.get("save_path") is None:
        raise RefusalError(
            "texture_bake requires pack_image=True or a save_path so baked pixels are not discarded",
            code="VALIDATION",
        )


def v330_texture_bake_spec_rules():
    return {
        "texture_bake": _canon_texture_bake,
    }


def v330_texture_bake_references(operation):
    if operation.get("kind") != "texture_bake":
        return []
    src = (operation.get("parameters") or {}).get("source_object")
    return [src] if isinstance(src, str) else []


def v330_texture_bake_work_counts(kind, _params, base_counts):
    if kind not in V330_TEXTURE_BAKE_SCHEMAS:
        return None
    return int(base_counts[0]), int(base_counts[1]), int(base_counts[2])
