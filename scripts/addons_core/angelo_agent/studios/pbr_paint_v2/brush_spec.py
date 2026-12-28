# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Painterly brush schema, 10 curated built-in presets, lock merge & deterministic digest (NO_NUMPY_OK)."""

import copy
import hashlib
import json
import math

from ...action_schema_types import array, boolean, enum, integer, nullable, number, obj, stated, text
from ...ui_text import n_
from .presets import ALPHA_STENCILS

CONTROL_MODES = ("OFF", "PEN_PRESSURE", "PEN_TILT", "FADE")
ANGLE_CONTROL_MODES = ("OFF", "DIRECTION", "INITIAL_DIRECTION", "PEN_TILT", "PEN_PRESSURE")
DUAL_MODES = ("MULTIPLY", "DARKEN", "OVERLAY", "COLOR_BURN", "LINEAR_BURN", "HARD_MIX")
RADIUS_SPACES = ("UV", "SCENE")
LOCK_CATEGORIES = ("shape", "scatter", "dual", "transfer", "color", "wet_edges", "noise", "buildup", "smoothing")
MAX_STROKE_DABS = 65536

BUILTIN_TIPS = ALPHA_STENCILS + (
    "CHALK_BLOCK",
    "ROUGH_BRISTLE",
    "CROSSHATCH",
    "SOFT_CHARCOAL",
    "WATERCOLOR_BLOB",
    "SKIN_PORE",
)
BUILTIN_TIP_IDS = BUILTIN_TIPS
BUILTIN_PRESET_IDS = (
    "ROUND_SOFT", "CHALK_BLOCK", "ROUGH_BRISTLE", "CROSSHATCH", "SOFT_CHARCOAL",
    "WATERCOLOR_WASH", "SKIN_PORE_SCATTER", "DRY_GRUNGE", "INK_LINER", "SPLATTER_DUAL",
)
TIP_ID_PATTERN = r"^(?:[A-Z0-9_]{1,32}|tip:[0-9a-f]{16})$"


def _dyn(controls=CONTROL_MODES):
    return obj({
        "jitter": number(0.0, 1.0, 0.0),
        "min": number(0.0, 1.0, 0.0),
        "control": enum(controls, "OFF"),
        "fade": integer(1, 9999, 25),
    })


BRUSH_SCHEMA = obj({
    "tip": obj({
        "id": text(48, "ROUND_SOFT", pattern=TIP_ID_PATTERN),
        "spacing": number(0.01, 10.0, 0.25),
        "roundness": number(0.01, 1.0, 1.0),
        "angle": number(-180.0, 180.0, 0.0),
        "flip_x": boolean(False),
        "flip_y": boolean(False),
    }),
    "shape": obj({
        "size": _dyn(),
        "angle": _dyn(ANGLE_CONTROL_MODES),
        "roundness": _dyn(),
        "flip_x_jitter": boolean(False),
        "flip_y_jitter": boolean(False),
    }),
    "scatter": obj({
        "amount": number(0.0, 10.0, 0.0),
        "both_axes": boolean(False),
        "count": integer(1, 16, 1),
        "count_jitter": number(0.0, 1.0, 0.0),
    }),
    "dual": nullable(obj({
        "tip": text(48, pattern=TIP_ID_PATTERN),
        "mode": enum(DUAL_MODES, "MULTIPLY"),
        "scale": number(0.05, 4.0, 0.5),
        "spacing": number(0.01, 10.0, 0.25),
        "scatter": number(0.0, 10.0, 0.0),
        "both_axes": boolean(False),
        "count": integer(1, 16, 1),
        "flip": boolean(False),
    })),
    "transfer": obj({
        "flow": _dyn(),
        "opacity": _dyn(),
    }),
    "color": obj({
        "fg_bg": _dyn(),
        "per_tip": boolean(True),
        "background": array(number(0.0, 1.0), 4, 4, [1.0, 1.0, 1.0, 1.0]),
        "hue": number(0.0, 1.0, 0.0),
        "saturation": number(0.0, 1.0, 0.0),
        "brightness": number(0.0, 1.0, 0.0),
        "purity": number(-1.0, 1.0, 0.0),
        "roughness": number(0.0, 1.0, 0.0),
        "height": number(0.0, 1.0, 0.0),
    }),
    "wet_edges": nullable(obj({
        "width": number(0.02, 0.5, 0.12),
        "strength": number(0.0, 1.0, 0.5),
        "darken": number(0.0, 1.0, 0.2),
        "ridge": number(0.0, 1.0, 0.0),
    })),
    "noise": number(0.0, 1.0, 0.0),
    "buildup": number(0.0, 1.0, 0.0),
})

BRUSH_OVERRIDE_SCHEMA = nullable(stated(BRUSH_SCHEMA))


def default_brush_config():
    return {
        "tip": {"id": "ROUND_SOFT", "spacing": 0.25, "roundness": 1.0, "angle": 0.0, "flip_x": False, "flip_y": False},
        "shape": {
            "size": {"jitter": 0.0, "min": 0.0, "control": "OFF", "fade": 25},
            "angle": {"jitter": 0.0, "min": 0.0, "control": "OFF", "fade": 25},
            "roundness": {"jitter": 0.0, "min": 0.25, "control": "OFF", "fade": 25},
            "flip_x_jitter": False,
            "flip_y_jitter": False,
        },
        "scatter": {"amount": 0.0, "both_axes": False, "count": 1, "count_jitter": 0.0},
        "dual": None,
        "transfer": {
            "flow": {"jitter": 0.0, "min": 0.0, "control": "OFF", "fade": 25},
            "opacity": {"jitter": 0.0, "min": 0.0, "control": "OFF", "fade": 25},
        },
        "color": {
            "fg_bg": {"jitter": 0.0, "min": 0.0, "control": "OFF", "fade": 25},
            "per_tip": True,
            "background": [1.0, 1.0, 1.0, 1.0],
            "hue": 0.0,
            "saturation": 0.0,
            "brightness": 0.0,
            "purity": 0.0,
            "roughness": 0.0,
            "height": 0.0,
        },
        "wet_edges": None,
        "noise": 0.0,
        "buildup": 0.0,
    }


PAINTERLY_BRUSH_PRESETS = {
    "ROUND_SOFT": {
        "label": n_("Round Soft"),
        "hardness": 0.55, "flow": 0.85, "opacity": 1.0,
        "brush": {},
    },
    "CHALK_BLOCK": {
        "label": n_("Chalk Block"),
        "hardness": 0.72, "flow": 0.78, "opacity": 0.95,
        "brush": {
            "tip": {"id": "CHALK_BLOCK", "spacing": 0.16, "roundness": 0.78, "angle": 15.0},
            "shape": {"size": {"jitter": 0.12, "min": 0.35, "control": "PEN_PRESSURE"},
                      "angle": {"jitter": 0.08, "control": "DIRECTION"}},
            "dual": {"tip": "GRUNGE_SPATTER", "mode": "MULTIPLY", "scale": 0.65, "spacing": 0.22, "scatter": 0.25, "count": 2, "flip": True},
            "color": {"roughness": 0.18, "height": 0.14},
            "noise": 0.32,
        },
    },
    "ROUGH_BRISTLE": {
        "label": n_("Rough Bristle"),
        "hardness": 0.65, "flow": 0.72, "opacity": 1.0,
        "brush": {
            "tip": {"id": "ROUGH_BRISTLE", "spacing": 0.12, "roundness": 0.68},
            "shape": {"size": {"jitter": 0.10, "min": 0.25, "control": "PEN_PRESSURE"},
                      "angle": {"jitter": 0.06, "control": "DIRECTION"},
                      "flip_x_jitter": True},
            "transfer": {"flow": {"jitter": 0.10, "min": 0.2, "control": "PEN_PRESSURE"}},
            "color": {"fg_bg": {"jitter": 0.25}, "per_tip": True, "brightness": 0.08, "roughness": 0.15, "height": 0.16},
        },
    },
    "CROSSHATCH": {
        "label": n_("Crosshatch"),
        "hardness": 0.88, "flow": 0.85, "opacity": 0.9,
        "brush": {
            "tip": {"id": "CROSSHATCH", "spacing": 0.24, "roundness": 0.85, "angle": 35.0},
            "shape": {"angle": {"jitter": 0.15, "control": "INITIAL_DIRECTION"}, "flip_x_jitter": True},
            "scatter": {"amount": 0.18, "both_axes": True, "count": 2, "count_jitter": 0.25},
        },
    },
    "SOFT_CHARCOAL": {
        "label": n_("Soft Charcoal"),
        "hardness": 0.42, "flow": 0.65, "opacity": 0.92,
        "brush": {
            "tip": {"id": "SOFT_CHARCOAL", "spacing": 0.15, "roundness": 0.82},
            "shape": {"size": {"jitter": 0.18, "min": 0.30, "control": "PEN_PRESSURE"}, "angle": {"jitter": 0.45}},
            "dual": {"tip": "GRUNGE_SPATTER", "mode": "COLOR_BURN", "scale": 0.55, "spacing": 0.20, "scatter": 0.35, "count": 2},
            "color": {"roughness": 0.22, "height": 0.10},
            "noise": 0.45,
        },
    },
    "WATERCOLOR_WASH": {
        "label": n_("Watercolor Wash"),
        "hardness": 0.35, "flow": 0.55, "opacity": 0.78,
        "brush": {
            "tip": {"id": "WATERCOLOR_BLOB", "spacing": 0.18, "roundness": 0.90},
            "shape": {"size": {"jitter": 0.15, "min": 0.40, "control": "PEN_PRESSURE"}, "angle": {"jitter": 1.0}},
            "dual": {"tip": "SOFT_CHARCOAL", "mode": "MULTIPLY", "scale": 0.80, "spacing": 0.25, "scatter": 0.20, "count": 1},
            "color": {"fg_bg": {"jitter": 0.30}, "hue": 0.04, "saturation": 0.12},
            "wet_edges": {"width": 0.16, "strength": 0.62, "darken": 0.28, "ridge": 0.06},
            "noise": 0.18,
        },
    },
    "SKIN_PORE_SCATTER": {
        "label": n_("Skin Pore Scatter"),
        "hardness": 0.50, "flow": 0.45, "opacity": 0.75,
        "brush": {
            "tip": {"id": "SKIN_PORE", "spacing": 0.40},
            "shape": {"size": {"jitter": 0.45, "min": 0.35}, "angle": {"jitter": 1.0}, "flip_x_jitter": True, "flip_y_jitter": True},
            "scatter": {"amount": 0.65, "both_axes": True, "count": 4, "count_jitter": 0.4},
            "color": {"hue": 0.02, "brightness": 0.08, "roughness": 0.20, "height": 0.25},
        },
    },
    "DRY_GRUNGE": {
        "label": n_("Dry Grunge"),
        "hardness": 0.60, "flow": 0.70, "opacity": 0.90,
        "brush": {
            "tip": {"id": "GRUNGE_SPATTER", "spacing": 0.22},
            "shape": {"size": {"jitter": 0.35, "min": 0.30}, "angle": {"jitter": 1.0}},
            "scatter": {"amount": 0.45, "both_axes": True, "count": 3, "count_jitter": 0.35},
            "dual": {"tip": "CRACK_STAMP", "mode": "DARKEN", "scale": 0.70, "spacing": 0.28, "scatter": 0.30, "count": 2},
            "color": {"roughness": 0.28, "height": 0.18},
            "noise": 0.38,
        },
    },
    "INK_LINER": {
        "label": n_("Ink Liner"),
        "hardness": 0.94, "flow": 1.0, "opacity": 1.0,
        "brush": {
            "tip": {"id": "ROUND_SOFT", "spacing": 0.08, "roundness": 0.95},
            "shape": {"size": {"jitter": 0.0, "min": 0.20, "control": "PEN_PRESSURE"}},
        },
    },
    "SPLATTER_DUAL": {
        "label": n_("Splatter Dual Color"),
        "hardness": 0.70, "flow": 0.85, "opacity": 0.95,
        "brush": {
            "tip": {"id": "GRUNGE_SPATTER", "spacing": 0.30},
            "shape": {"size": {"jitter": 0.55, "min": 0.25}, "angle": {"jitter": 1.0}},
            "scatter": {"amount": 0.90, "both_axes": True, "count": 5, "count_jitter": 0.5},
            "dual": {"tip": "CHALK_BLOCK", "mode": "HARD_MIX", "scale": 0.60, "spacing": 0.25, "scatter": 0.35, "count": 2},
            "color": {"fg_bg": {"jitter": 0.85}, "per_tip": True, "saturation": 0.15, "roughness": 0.22, "height": 0.15},
        },
    },
}

BUILTIN_PRESETS = PAINTERLY_BRUSH_PRESETS


def deep_merge(dst, src):
    """Merge sparse nested dict ``src`` onto deep-copied ``dst`` cleanly."""
    if not isinstance(src, dict):
        return dst
    for k, v in src.items():
        if k in ("dual", "wet_edges") and v is None:
            dst[k] = None
        elif isinstance(v, dict) and isinstance(dst.get(k), dict):
            deep_merge(dst[k], v)
        elif isinstance(v, dict) and dst.get(k) is None:
            if k == "dual":
                base = {"tip": "GRUNGE_SPATTER", "mode": "MULTIPLY", "scale": 0.5, "spacing": 0.25,
                        "scatter": 0.0, "both_axes": False, "count": 1, "flip": False}
                deep_merge(base, v)
                dst[k] = base
            elif k == "wet_edges":
                base = {"width": 0.12, "strength": 0.5, "darken": 0.2, "ridge": 0.0}
                deep_merge(base, v)
                dst[k] = base
            else:
                dst[k] = copy.deepcopy(v)
        else:
            dst[k] = copy.deepcopy(v)
    return dst


def resolve_brush_config(
    preset_id=None,
    brush_override=None,
    flat_params=None,
    scene_presets=None,
    *,
    strict=False,
    allow_scene_prefixes=False,
):
    """Resolve canonical brush dict + scalar hardness/flow/opacity in strict deterministic order.

    Order: defaults -> preset -> sparse ``brush_override`` -> flat params (``stencil``, ``brush_hardness``,
    ``brush_flow``, ``opacity``). When ``strict=True``, unknown preset IDs and conflicting ``stencil`` +
    ``brush_preset`` / ``brush.tip.id`` combinations raise ``ValueError`` with actionable suggestions.
    """
    cfg = default_brush_config()
    hardness, flow, opacity = 0.55, 0.85, 1.0
    pid = str(preset_id or "").strip()
    if pid:
        pdict = None
        if scene_presets and pid in scene_presets:
            pdict = scene_presets[pid]
        elif pid.upper() in PAINTERLY_BRUSH_PRESETS:
            pdict = PAINTERLY_BRUSH_PRESETS[pid.upper()]
        elif pid.startswith("tip:") or pid.upper() in BUILTIN_TIPS:
            cfg["tip"]["id"] = pid if pid.startswith("tip:") else pid.upper()
        elif allow_scene_prefixes and (pid.startswith("IMP_") or pid.startswith("USR_")):
            pass
        elif strict:
            import difflib
            pool = list(PAINTERLY_BRUSH_PRESETS.keys()) + list((scene_presets or {}).keys())
            close = difflib.get_close_matches(pid, pool, n=3, cutoff=0.4)
            hint = f" Did you mean: {', '.join(close)}?" if close else ""
            raise ValueError(
                f"Unknown brush_preset {pid!r}.{hint} Built-in presets: {', '.join(PAINTERLY_BRUSH_PRESETS.keys())}"
            )
        if isinstance(pdict, dict):
            deep_merge(cfg, pdict.get("brush") or {})
            hardness = float(pdict.get("hardness", hardness))
            flow = float(pdict.get("flow", flow))
            opacity = float(pdict.get("opacity", opacity))

    ov = brush_override if isinstance(brush_override, dict) else {}
    fp = flat_params if isinstance(flat_params, dict) else {}
    raw_stencil = fp.get("_raw_stencil")
    ov_tip = (ov.get("tip") or {}).get("id") if isinstance(ov.get("tip"), dict) else None
    if raw_stencil and raw_stencil != "ROUND_SOFT" and ov_tip and ov_tip != raw_stencil:
        raise ValueError(f"Conflicting tip selection: stencil={raw_stencil!r} and brush.tip.id={ov_tip!r}")
    if strict and raw_stencil and raw_stencil != "ROUND_SOFT" and pid and not ov_tip:
        preset_tip = (cfg.get("tip") or {}).get("id") or "ROUND_SOFT"
        if preset_tip != raw_stencil:
            raise ValueError(
                f"Conflicting tip selection: stencil={raw_stencil!r} conflicts with brush_preset={pid!r} "
                f"(tip={preset_tip!r}); use brush.tip.id to override a preset's tip explicitly."
            )
    deep_merge(cfg, ov)
    if raw_stencil and not ov_tip and not pid:
        cfg["tip"]["id"] = str(raw_stencil).upper()
    elif fp.get("stencil") and fp["stencil"] != "ROUND_SOFT" and not ov_tip and not pid:
        cfg["tip"]["id"] = str(fp["stencil"]).upper()
    if "brush_hardness" in fp and fp["brush_hardness"] is not None:
        hardness = float(fp["brush_hardness"])
    if "brush_flow" in fp and fp["brush_flow"] is not None:
        flow = float(fp["brush_flow"])
    if "opacity" in fp and fp["opacity"] is not None:
        opacity = float(fp["opacity"])
    if cfg.get("dual") is not None and not str(cfg["dual"].get("tip") or "").strip():
        raise ValueError("brush.dual requires dual.tip to be specified")
    return cfg, max(0.0, min(0.99, hardness)), max(0.01, min(1.0, flow)), max(0.0, min(1.0, opacity))


def apply_preset_with_locks(current_cfg, target_preset_id, locks, scene_presets=None):
    """Switch to ``target_preset_id`` while preserving every locked category from ``current_cfg``."""
    nxt, hrd, flw, opc = resolve_brush_config(preset_id=target_preset_id, scene_presets=scene_presets)
    locked = set(locks or ())
    out = copy.deepcopy(nxt)
    for cat in ("shape", "scatter", "dual", "transfer", "color", "wet_edges", "noise", "buildup"):
        if cat in locked and cat in current_cfg:
            out[cat] = copy.deepcopy(current_cfg[cat])
    return out, hrd, flw, opc


def brush_digest(resolved_cfg, tip_hashes=None):
    """Return deterministic 16-hex blake2b digest of the resolved brush and its tip hashes."""
    payload = json.dumps({"brush": resolved_cfg, "tips": sorted((tip_hashes or {}).items())}, sort_keys=True, separators=(",", ":"))
    return hashlib.blake2b(payload.encode("utf-8"), digest_size=8).hexdigest()


def stroke_default_seed(canonical_params):
    """Deterministic fallback seed derived from canonical stroke parameters."""
    raw = json.dumps(canonical_params, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return int.from_bytes(hashlib.blake2b(raw, digest_size=4).digest(), "big") & 0x7FFFFFFF


def estimate_dab_count(points_3d, brush_cfg, brush_radius, mirror_x=False, uv_points=None):
    """Conservative upper-bound dab count estimator for host-side `_canon` validation (no NumPy)."""
    pts = points_3d or ()
    seg_len = 0.0
    if len(pts) >= 2:
        for p0, p1 in zip(pts[:-1], pts[1:]):
            dx, dy, dz = float(p1[0]) - float(p0[0]), float(p1[1]) - float(p0[1]), float(p1[2]) - float(p0[2])
            seg_len += math.sqrt(dx * dx + dy * dy + dz * dz)
    elif uv_points and len(uv_points) >= 2:
        for p0, p1 in zip(uv_points[:-1], uv_points[1:]):
            dx, dy = float(p1[0]) - float(p0[0]), float(p1[1]) - float(p0[1])
            seg_len += math.sqrt(dx * dx + dy * dy)
    diam = max(1e-4, 2.0 * float(brush_radius))
    spacing = max(0.01, float((brush_cfg.get("tip") or {}).get("spacing", 0.25)))
    count = max(1, int((brush_cfg.get("scatter") or {}).get("count", 1)))
    steps = max(1, int(math.ceil(seg_len / max(1e-4, spacing * diam))) + 1)
    main_dabs = steps * count
    dual_dabs = 0
    dual = brush_cfg.get("dual")
    if isinstance(dual, dict):
        d_diam = max(1e-4, diam * float(dual.get("scale", 0.5)))
        d_sp = max(0.01, float(dual.get("spacing", 0.25)))
        d_cnt = max(1, int(dual.get("count", 1)))
        dual_dabs = (max(1, int(math.ceil(seg_len / max(1e-4, d_sp * d_diam))) + 1)) * d_cnt
    return (main_dabs + dual_dabs) * (2 if mirror_x else 1)
