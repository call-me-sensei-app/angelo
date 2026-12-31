# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python 31-slider millimeter anatomical catalog, validation & version history helpers (NO_NUMPY_OK)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

# 31 millimeter anatomical sliders across 6 groups (10 unilateral supporting _left / _right single-side edits).
SLIDER_SPECS: tuple[dict[str, Any], ...] = (
    # Skull & Forehead (6)
    {"name": "head_height", "group": "skull", "label": "Head Height", "min_mm": -14.0, "max_mm": 14.0, "unilateral": False},
    {"name": "head_width", "group": "skull", "label": "Head Width", "min_mm": -14.0, "max_mm": 14.0, "unilateral": True},
    {"name": "head_depth", "group": "skull", "label": "Head Depth", "min_mm": -14.0, "max_mm": 14.0, "unilateral": False},
    {"name": "forehead_forward", "group": "skull", "label": "Forehead Forward", "min_mm": -5.0, "max_mm": 5.0, "unilateral": False},
    {"name": "brow_forward", "group": "skull", "label": "Brow Forward", "min_mm": -3.0, "max_mm": 3.0, "unilateral": False},
    {"name": "temple_width", "group": "skull", "label": "Temple Width", "min_mm": -8.0, "max_mm": 8.0, "unilateral": True},
    # Eyes (4)
    {"name": "eye_size", "group": "eyes", "label": "Eye Size", "min_mm": -3.0, "max_mm": 3.0, "unilateral": False},
    {"name": "eye_open", "group": "eyes", "label": "Eye Open", "min_mm": -2.0, "max_mm": 2.0, "unilateral": False},
    {"name": "eye_distance", "group": "eyes", "label": "Eye Distance", "min_mm": -5.0, "max_mm": 5.0, "unilateral": False},
    {"name": "eye_height", "group": "eyes", "label": "Eye Height", "min_mm": -3.0, "max_mm": 3.0, "unilateral": True},
    # Ears (3)
    {"name": "ear_size", "group": "ears", "label": "Ear Size", "min_mm": -8.0, "max_mm": 8.0, "unilateral": True},
    {"name": "ear_flare", "group": "ears", "label": "Ear Flare", "min_mm": -7.0, "max_mm": 7.0, "unilateral": True},
    {"name": "ear_height", "group": "ears", "label": "Ear Height", "min_mm": -6.0, "max_mm": 6.0, "unilateral": True},
    # Nose (6)
    {"name": "nose_width", "group": "nose", "label": "Nose Width", "min_mm": -8.0, "max_mm": 8.0, "unilateral": True},
    {"name": "nose_forward", "group": "nose", "label": "Nose Forward", "min_mm": -5.0, "max_mm": 5.0, "unilateral": False},
    {"name": "nose_tip_up", "group": "nose", "label": "Nose Tip Up", "min_mm": -4.0, "max_mm": 4.0, "unilateral": False},
    {"name": "nose_tip_width", "group": "nose", "label": "Nose Tip Width", "min_mm": -3.0, "max_mm": 3.0, "unilateral": False},
    {"name": "nose_length", "group": "nose", "label": "Nose Length", "min_mm": -5.0, "max_mm": 5.0, "unilateral": False},
    {"name": "nose_bridge", "group": "nose", "label": "Nose Bridge", "min_mm": -4.0, "max_mm": 4.0, "unilateral": False},
    # Cheeks & Mouth (6)
    {"name": "cheekbone_width", "group": "cheeks_mouth", "label": "Cheekbone Width", "min_mm": -10.0, "max_mm": 10.0, "unilateral": True},
    {"name": "cheek_width", "group": "cheeks_mouth", "label": "Cheek Width", "min_mm": -12.0, "max_mm": 12.0, "unilateral": True},
    {"name": "cheek_fullness", "group": "cheeks_mouth", "label": "Cheek Fullness", "min_mm": -4.0, "max_mm": 4.0, "unilateral": False},
    {"name": "mouth_width", "group": "cheeks_mouth", "label": "Mouth Width", "min_mm": -8.0, "max_mm": 8.0, "unilateral": False},
    {"name": "upper_lip", "group": "cheeks_mouth", "label": "Upper Lip", "min_mm": -2.0, "max_mm": 2.0, "unilateral": False},
    {"name": "lower_lip", "group": "cheeks_mouth", "label": "Lower Lip", "min_mm": -2.0, "max_mm": 2.0, "unilateral": False},
    # Jaw, Chin & Neck (6)
    {"name": "jaw_width", "group": "jaw_neck", "label": "Jaw Width", "min_mm": -12.0, "max_mm": 12.0, "unilateral": True},
    {"name": "chin_width", "group": "jaw_neck", "label": "Chin Width", "min_mm": -12.0, "max_mm": 12.0, "unilateral": False},
    {"name": "chin_length", "group": "jaw_neck", "label": "Chin Length", "min_mm": -8.0, "max_mm": 8.0, "unilateral": False},
    {"name": "chin_forward", "group": "jaw_neck", "label": "Chin Forward", "min_mm": -7.0, "max_mm": 7.0, "unilateral": False},
    {"name": "double_chin", "group": "jaw_neck", "label": "Double Chin", "min_mm": -8.0, "max_mm": 8.0, "unilateral": False},
    {"name": "neck_width", "group": "jaw_neck", "label": "Neck Width", "min_mm": -14.0, "max_mm": 14.0, "unilateral": False},
)

SLIDER_BY_NAME: dict[str, dict[str, Any]] = {s["name"]: s for s in SLIDER_SPECS}
SLIDER_NAMES: tuple[str, ...] = tuple(s["name"] for s in SLIDER_SPECS)
UNILATERAL_SLIDERS: frozenset[str] = frozenset(s["name"] for s in SLIDER_SPECS if s["unilateral"])
MAX_HISTORY_VERSIONS = 32


def normalize_slider_name(raw_name: str) -> tuple[str, str, str]:
    """Normalize a slider name (accepts hyphen or underscore, plus optional ``_left``/``_right``).

    Returns ``(canonical_key, base_name, side)`` where ``side`` is ``'BOTH'``, ``'LEFT'``, or ``'RIGHT'``.
    Raises ``ValueError`` for unknown sliders or unilateral suffixes on bilateral-only sliders.
    """
    cleaned = str(raw_name or "").strip().lower().replace("-", "_").replace(" ", "_")
    while "__" in cleaned:
        cleaned = cleaned.replace("__", "_")
    side = "BOTH"
    base = cleaned
    if cleaned.endswith("_left"):
        base = cleaned[:-5]
        side = "LEFT"
    elif cleaned.endswith("_right"):
        base = cleaned[:-6]
        side = "RIGHT"
    if base not in SLIDER_BY_NAME:
        raise ValueError(f"Unknown millimeter slider '{raw_name}'. Call LIST_SLIDERS for the 31 supported sliders.")
    if side != "BOTH" and base not in UNILATERAL_SLIDERS:
        raise ValueError(
            f"Slider '{base}' is bilateral-only and does not accept '{side.lower()}' suffix. "
            f"Unilateral sliders: {', '.join(sorted(UNILATERAL_SLIDERS))}."
        )
    canon = base if side == "BOTH" else f"{base}_{side.lower()}"
    return canon, base, side


def validate_sliders_mm(
    sliders_mm: dict[str, Any] | None,
    *,
    base_values: dict[str, float] | None = None,
    relative: bool = False,
) -> dict[str, float]:
    """Validate, normalize, merge (optional relative delta), and clamp millimeter slider values."""
    merged: dict[str, float] = {}
    if isinstance(base_values, dict):
        for k, v in base_values.items():
            try:
                canon, base, _side = normalize_slider_name(str(k))
                spec = SLIDER_BY_NAME[base]
                fv = float(v)
                fv = max(float(spec["min_mm"]), min(float(spec["max_mm"]), fv))
                if abs(fv) > 1e-6:
                    merged[canon] = round(fv, 3)
            except (TypeError, ValueError):
                continue

    if not isinstance(sliders_mm, dict):
        return merged

    for raw_k, raw_v in sliders_mm.items():
        canon, base, _side = normalize_slider_name(str(raw_k))
        spec = SLIDER_BY_NAME[base]
        try:
            val = float(raw_v)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Slider '{raw_k}' expects a numeric millimeter value.") from exc
        if val != val or val in (float("inf"), float("-inf")):
            raise ValueError(f"Slider '{raw_k}' must be finite.")
        target = (merged.get(canon, 0.0) + val) if relative else val
        clamped = max(float(spec["min_mm"]), min(float(spec["max_mm"]), target))
        if abs(clamped) <= 1e-6:
            merged.pop(canon, None)
        else:
            merged[canon] = round(clamped, 3)
    return merged


def validate_keep_sliders(keep_sliders: list[str] | tuple[str, ...] | None) -> list[str]:
    """Normalize and deduplicate ``keep_sliders`` list."""
    out: list[str] = []
    if not keep_sliders:
        return out
    for raw in keep_sliders:
        canon, _base, _side = normalize_slider_name(str(raw))
        if canon not in out:
            out.append(canon)
    return out


def slider_catalog_summary() -> dict[str, Any]:
    """Return a clean JSON-serializable summary of all 31 millimeter sliders."""
    return {
        "count": len(SLIDER_SPECS),
        "unilateral_count": len(UNILATERAL_SLIDERS),
        "addressable_controls": len(SLIDER_SPECS) + 2 * len(UNILATERAL_SLIDERS),
        "unilateral_suffixes": ["_left", "_right", "-left", "-right"],
        "sliders": [dict(s) for s in SLIDER_SPECS],
    }


def make_history_entry(
    version_num: int,
    *,
    label: str,
    preset: str,
    params: dict[str, Any],
    sliders_mm: dict[str, float],
    keep_sliders: list[str] | None = None,
    max_delta_mm: float = 0.0,
) -> dict[str, Any]:
    """Create a compact non-destructive head edit snapshot entry (no vertex payload bloat)."""
    return {
        "version_id": f"v{int(version_num):03d}",
        "label": str(label or f"Edit v{int(version_num):03d}")[:64],
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "preset": str(preset or "NEUTRAL_ADULT"),
        "params": {k: round(float(v), 5) if isinstance(v, (int, float)) else v for k, v in (params or {}).items()},
        "sliders_mm": {str(k): round(float(v), 3) for k, v in (sliders_mm or {}).items() if abs(float(v)) > 1e-6},
        "keep_sliders": list(keep_sliders or ()),
        "max_delta_mm": round(float(max_delta_mm), 3),
    }


def append_history_snapshot(
    history: list[dict[str, Any]] | None,
    *,
    label: str,
    preset: str,
    params: dict[str, Any],
    sliders_mm: dict[str, float],
    keep_sliders: list[str] | None = None,
    max_delta_mm: float = 0.0,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Append a monotonically versioned snapshot to ``history``, capping at ``MAX_HISTORY_VERSIONS``."""
    hist = list(history) if isinstance(history, list) else []
    max_num = 0
    for item in hist:
        vid = str(item.get("version_id") or "")
        if vid.startswith("v") and vid[1:].isdigit():
            max_num = max(max_num, int(vid[1:]))
    next_num = max(max_num + 1, len(hist) + 1)
    entry = make_history_entry(
        next_num,
        label=label,
        preset=preset,
        params=params,
        sliders_mm=sliders_mm,
        keep_sliders=keep_sliders,
        max_delta_mm=max_delta_mm,
    )
    hist.append(entry)
    if len(hist) > MAX_HISTORY_VERSIONS:
        # Always preserve v001 base snapshot + latest (MAX_HISTORY_VERSIONS - 1) edits
        hist = [hist[0]] + hist[-(MAX_HISTORY_VERSIONS - 1) :]
    return hist, entry


def resolve_history_version(
    history: list[dict[str, Any]] | None,
    version_id: str | None,
    *,
    active_version: str | None = None,
) -> dict[str, Any] | None:
    """Resolve ``version_id`` (``'v001'``, ``'BASE'``, ``'PREV'``, ``'LATEST'``, or 1-based index).

    When ``version_id`` is ``'PREV'``, steps backward one entry from ``active_version`` (or the latest entry if omitted),
    clamping cleanly at ``history[0]`` so repeated ``PREV`` calls traverse ``v004 -> v003 -> v002 -> v001``.
    """
    if not isinstance(history, list) or not history:
        return None
    raw = str(version_id or "PREV").strip().upper()
    if raw in ("BASE", "V001", "1", "FIRST"):
        return history[0]
    if raw in ("LATEST", "LAST"):
        return history[-1]
    if raw in ("PREV", "PREVIOUS", "UNDO"):
        cur_idx = len(history) - 1
        if active_version:
            av = str(active_version).strip().upper()
            for i, item in enumerate(history):
                if str(item.get("version_id") or "").upper() == av:
                    cur_idx = i
                    break
        return history[max(0, cur_idx - 1)]
    for item in history:
        if str(item.get("version_id") or "").upper() == raw:
            return item
    if raw.isdigit():
        idx = int(raw) - 1
        if 0 <= idx < len(history):
            return history[idx]
    return None
