# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live 2D pattern-canvas visual audit cache and extended cloth diagnosis helpers."""

import json

from .garment_pattern_templates import validate_pattern_graph_structure


def cached_canvas_audit(st):
    """Return cached ``{inverted_panels, mismatched_seams, warning_count, error_count}`` for ``PatternEditorState``."""
    graph = getattr(st, "graph", None) or {}
    key = json.dumps(
        {
            "p": [(p.get("id"), p.get("outline_mm")) for p in (graph.get("panels") or ())],
            "s": [(s.get("id"), s.get("panel_a"), s.get("panel_b"), s.get("edge_a"), s.get("edge_b"),
                   s.get("seam_kind"), s.get("planned_ba_ratio"), s.get("reversed"))
                  for s in (graph.get("seams") or ())],
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    cached = getattr(st, "_audit_cache", None)
    if cached is not None and cached[0] == key:
        return cached[1]
    val = validate_pattern_graph_structure(graph)
    inv_panels = set()
    bad_seams = {}
    for iss in val.get("issues") or ():
        code = iss.get("code")
        if code == "INVERTED_PANEL_WINDING" and iss.get("panel"):
            inv_panels.add(str(iss["panel"]))
        elif code in ("SEAM_LENGTH_MISMATCH", "SEAM_RESIDUAL_EXCEEDED", "NOTCH_DRIFT_EXCEEDED") and iss.get("seam"):
            bad_seams[str(iss["seam"])] = float(iss.get("delta_mm", 0.0))
    summary = {
        "inverted_panels": inv_panels,
        "mismatched_seams": bad_seams,
        "warning_count": len(val.get("warnings") or ()),
        "error_count": len(val.get("errors") or ()),
    }
    st._audit_cache = (key, summary)
    return summary


def is_error_notice(text):
    low = str(text or "").lower()
    return any(tok in low for tok in ("error", "fail", "mismatch", "invalid", "inverted", "crossing", "penetrat", "exceed"))


def extra_cloth_diagnosis(garment_obj, *, paper_uv_name="Paper_mm"):
    """Compute metric Paper_mm grain stretch, per-panel KES check, and displayed-surface crossings."""
    from .cloth_fabric_kes import resolve_directional_fabric
    from .cloth_pattern_checks import (
        check_stretch_against_kes,
        evaluate_displayed_surface_crossings,
        read_draped_grain_stretch,
    )

    out = {"paper_uv_stretch": None, "kes_check": None, "display_crossings": None}
    mesh = getattr(garment_obj, "data", None)
    if mesh is not None and paper_uv_name in getattr(mesh, "uv_layers", ()):
        try:
            rep, axial, _shear = read_draped_grain_stretch(garment_obj, paper_uv_name=paper_uv_name)
            out["paper_uv_stretch"] = rep
            preset = None
            raw_meta = mesh.get("angelo_pattern_meta") if hasattr(mesh, "get") else None
            if raw_meta:
                meta = json.loads(str(raw_meta)) if isinstance(raw_meta, str) else raw_meta
                if isinstance(meta, dict):
                    preset = meta.get("fabric_preset")
            if not preset and hasattr(mesh, "get") and mesh.get("angelo_pattern_graph"):
                pg = json.loads(str(mesh["angelo_pattern_graph"]))
                panels = pg.get("panels") or ()
                if panels and isinstance(panels[0], dict):
                    preset = panels[0].get("fabric_preset")
            if preset:
                out["kes_check"] = check_stretch_against_kes(axial, resolve_directional_fabric(preset))
        except Exception:  # noqa: BLE001
            out["paper_uv_stretch"] = None
    try:
        out["display_crossings"] = evaluate_displayed_surface_crossings(garment_obj, max_pairs=32)
    except Exception:  # noqa: BLE001
        out["display_crossings"] = None
    return out
