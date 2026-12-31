# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python contracts, enums, validation, and schema fragments for Robust Weight Transfer (NO_NUMPY_OK).

Imports NO ``bpy`` and NO ``numpy`` so bare-Python release gates, card builders, and MCP schema
registries stay lightweight and dependency-free.
"""

from dataclasses import dataclass
import math

from .action_schema_types import (
    boolean,
    enum,
    integer,
    nullable,
    number,
    text,
)

MAX_INPAINT_VERTS = 250_000
MAX_INPAINT_SOURCE_VERTS = 300_000
MAX_INPAINT_BONES = 4096
MAX_INFLUENCES_LIMIT = 8
MAX_WORK_BYTES = 512 * 1024 * 1024  # Checked dense working-set cap (512 MiB)

INPAINT_MODES = ("POINT", "SURFACE")
ANATOMY_GUARD_MODES = ("AUTO", "ON", "OFF")
BIND_ARMATURE_MODES = ("AUTO", "WEIGHTS_ONLY", "MATCH_SOURCE")

# Rejection bitflags (per-vertex diagnostics & unit-test assertions)
REJ_NONE = 0
REJ_NO_HIT = 1 << 0
REJ_DISTANCE = 1 << 1
REJ_NORMAL = 1 << 2
REJ_ANATOMY = 1 << 3
REJ_INNER_LINING = 1 << 4
REJ_INPAINT_MASK = 1 << 5
REJ_ZERO_SOURCE_WEIGHT = 1 << 6
REJ_SPIKE = 1 << 7

# Shell classification codes
SHELL_SINGLE = 0
SHELL_OUTER_DRIVER = 1
SHELL_INNER_FOLLOWER = 2
SHELL_DETACHED_TRIM = 3

# Shared parameter schema fragment reused by skin_weight_layer(operation='TRANSFER')
# and optional overrides on cloth_refit_avatar / cloth_refit_multilayer.
WEIGHT_TRANSFER_SCHEMA_PROPS = {
    "inpaint_mode": enum(INPAINT_MODES, "POINT"),
    "anatomy_guard": enum(ANATOMY_GUARD_MODES, "AUTO"),
    "max_distance": nullable(number(0.0005, 5.0)),
    "max_normal_angle": number(5.0, 175.0, 60.0),
    "transfer_mask": nullable(text(64)),
    "invert_transfer_mask": boolean(False),
    "inpaint_mask": nullable(text(64)),
    "invert_inpaint_mask": boolean(False),
    "inpaint_threshold": number(0.0, 1.0, 0.5),
    "smooth_strength": number(0.0, 1.0, 0.25),
    "max_influences": integer(0, MAX_INFLUENCES_LIMIT, 4),
    "preserve_rigid_islands": boolean(True),
    "bind_armature": enum(BIND_ARMATURE_MODES, "AUTO"),
}


@dataclass(frozen=True)
class WeightTransferOptions:
    """Validated options for Robust Skin Weight Transfer via Weight Inpainting."""

    inpaint_mode: str = "POINT"
    anatomy_guard: str = "AUTO"
    max_distance: float | None = None
    max_normal_angle: float = 60.0
    transfer_mask: str = ""
    invert_transfer_mask: bool = False
    inpaint_mask: str = ""
    invert_inpaint_mask: bool = False
    inpaint_threshold: float = 0.5
    smooth_strength: float = 0.25
    max_influences: int = 4
    min_weight: float = 1e-4
    preserve_rigid_islands: bool = True
    bind_armature: str = "AUTO"
    backend: str = "AUTO"


def normalize_transfer_options(
    *,
    inpaint_mode="POINT",
    anatomy_guard="AUTO",
    max_distance=None,
    max_normal_angle=60.0,
    transfer_mask="",
    invert_transfer_mask=False,
    inpaint_mask="",
    invert_inpaint_mask=False,
    inpaint_threshold=0.5,
    smooth_strength=0.25,
    max_influences=4,
    min_weight=1e-4,
    preserve_rigid_islands=True,
    bind_armature="AUTO",
    backend="AUTO",
):
    """Validate and normalize options into a frozen ``WeightTransferOptions`` instance."""
    im = str(inpaint_mode or "POINT").strip().upper()
    if im not in INPAINT_MODES:
        raise ValueError(f"Unknown inpaint_mode {inpaint_mode!r}; expected one of {INPAINT_MODES}")
    ag = str(anatomy_guard or "AUTO").strip().upper()
    if ag not in ANATOMY_GUARD_MODES:
        raise ValueError(f"Unknown anatomy_guard {anatomy_guard!r}; expected one of {ANATOMY_GUARD_MODES}")
    bm = str(bind_armature or "AUTO").strip().upper()
    if bm not in BIND_ARMATURE_MODES:
        raise ValueError(f"Unknown bind_armature {bind_armature!r}; expected one of {BIND_ARMATURE_MODES}")
    bk = str(backend or "AUTO").strip().upper()
    if bk not in ("AUTO", "NATIVE", "NUMPY", "PCG"):
        raise ValueError(f"Unknown backend {backend!r}")

    md = None
    if max_distance is not None:
        md_val = float(max_distance)
        if not math.isfinite(md_val) or md_val <= 0.0:
            raise ValueError("max_distance must be finite and > 0 (or None for Auto)")
        md = max(0.0005, min(5.0, md_val))

    for nm, val in (("max_normal_angle", max_normal_angle), ("inpaint_threshold", inpaint_threshold),
                    ("smooth_strength", smooth_strength), ("min_weight", min_weight)):
        if not math.isfinite(float(val)):
            raise ValueError(f"{nm} must be finite")
    ang = max(5.0, min(175.0, float(max_normal_angle)))
    ith = max(0.0, min(1.0, float(inpaint_threshold)))
    sm = max(0.0, min(1.0, float(smooth_strength)))
    mi = max(0, min(MAX_INFLUENCES_LIMIT, int(max_influences)))
    mw = max(1e-7, min(0.05, float(min_weight)))

    return WeightTransferOptions(
        inpaint_mode=im,
        anatomy_guard=ag,
        max_distance=md,
        max_normal_angle=ang,
        transfer_mask=str(transfer_mask or "").strip(),
        invert_transfer_mask=bool(invert_transfer_mask),
        inpaint_mask=str(inpaint_mask or "").strip(),
        invert_inpaint_mask=bool(invert_inpaint_mask),
        inpaint_threshold=ith,
        smooth_strength=sm,
        max_influences=mi,
        min_weight=mw,
        preserve_rigid_islands=bool(preserve_rigid_islands),
        bind_armature=bm,
        backend=bk,
    )


def coerce_transfer_options(options):
    """Return validated ``WeightTransferOptions``; reject unknown types instead of silently defaulting."""
    if options is None:
        return normalize_transfer_options()
    if isinstance(options, WeightTransferOptions):
        return normalize_transfer_options(
            inpaint_mode=options.inpaint_mode, anatomy_guard=options.anatomy_guard,
            max_distance=options.max_distance, max_normal_angle=options.max_normal_angle,
            transfer_mask=options.transfer_mask, invert_transfer_mask=options.invert_transfer_mask,
            inpaint_mask=options.inpaint_mask, invert_inpaint_mask=options.invert_inpaint_mask,
            inpaint_threshold=options.inpaint_threshold, smooth_strength=options.smooth_strength,
            max_influences=options.max_influences, min_weight=options.min_weight,
            preserve_rigid_islands=options.preserve_rigid_islands,
            bind_armature=options.bind_armature, backend=options.backend,
        )
    if isinstance(options, dict):
        return normalize_transfer_options(**options)
    raise TypeError(f"Expected WeightTransferOptions, dict, or None; got {type(options).__name__}")


def check_transfer_memory_budget(n_src, n_tgt, n_bones, *, budget_bytes=MAX_WORK_BYTES):
    """Preflight working-matrix memory before allocating dense float64 arrays."""
    est = int(n_src + 3 * n_tgt) * max(1, int(n_bones)) * 8
    if est > int(budget_bytes):
        mb = est / (1024.0 * 1024.0)
        cap_mb = int(budget_bytes) / (1024.0 * 1024.0)
        raise OverflowError(
            f"Weight transfer working memory ({mb:.1f} MiB for {n_tgt} target verts x {n_bones} active bones) "
            f"exceeds safe {cap_mb:.0f} MiB budget; simplify mesh or reduce active deform bones"
        )


def parse_name_list(raw):
    """Parse a JSON string array or comma-separated object name list (Blender-free / NO_NUMPY_OK)."""
    import json

    text = str(raw or "").strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return [str(s) for s in parsed if isinstance(s, str) and s.strip()]
        except ValueError:
            pass
    return [s.strip() for s in text.split(",") if s.strip()]


WEIGHT_INPAINT_ALIASES = {
    k: ["skin_weight_layer", "cloth_refit_avatar", "cloth_refit_multilayer", "rig_transfer"]
    for k in (
        "robust_weight_transfer",
        "weight_transfer",
        "weight_inpaint",
        "weight_inpainting",
        "harmonic_inpaint",
        "transfer_weights",
        "skin_weight_transfer",
        "data_transfer_weights",
        "copy_weights",
        "copy_skin_weights",
        "skin_transfer",
        "armpit_bleed",
        "cloth_weights",
        "inpaint_mask",
        "transfer_mask",
        "double_wall_weights",
        "lining_weights",
        "clothing_weights",
        "garment_weights",
        "robust_inpaint",
        "ウェイト転送",
        "スキニング転送",
        "权重传递",
        "蒙皮权重",
        "骨骼權重轉移",
        "웨이트_전송",
        "웨이트_전달",
    )
}
