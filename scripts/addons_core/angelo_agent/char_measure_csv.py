# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Read-only CSV formatter and atomic CSV writer for Character Studio anthropometric reports (NO_NUMPY_OK)."""

import csv
import io
import os
import tempfile

from .v300_path_guard import require_write_path


def _flat_rows(report, targets_cm=None):
    """Flatten a ``char_measure`` report dictionary into standardized CSV rows."""
    targets = targets_cm or {}
    rows = []
    meas = report.get("measurements") or {}
    for key in sorted(meas.keys()):
        val = meas[key]
        if val is None or isinstance(val, (dict, list)):
            continue
        unit = "cm" if key.endswith("_cm") else ("deg" if key.endswith("_deg") else "ratio")
        tgt = targets.get(key)
        diff = round(float(val) - float(tgt), 4) if tgt is not None else ""
        rows.append({
            "category": "body",
            "metric": key,
            "measured": round(float(val), 4),
            "unit": unit,
            "target": round(float(tgt), 4) if tgt is not None else "",
            "diff": diff,
            "confidence": report.get("landmark_confidence", "high"),
        })

    sym = report.get("symmetry") or {}
    for key in sorted(sym.keys()):
        val = sym[key]
        if isinstance(val, (int, float)):
            unit = "mm" if key.endswith("_mm") else ("pct" if key.endswith("_pct") else "ratio")
            rows.append({
                "category": "symmetry",
                "metric": key,
                "measured": round(float(val), 4),
                "unit": unit,
                "target": "",
                "diff": "",
                "confidence": "measured",
            })

    ext = report.get("extremities") or {}
    for part in sorted(ext.keys()):
        sub = ext.get(part)
        if not isinstance(sub, dict):
            continue
        for k in sorted(sub.keys()):
            val = sub[k]
            if isinstance(val, (int, float)):
                unit = "cm" if k.endswith("_cm") else ("mm" if k.endswith("_mm") else "ratio")
                rows.append({
                    "category": f"extremity_{part}",
                    "metric": k,
                    "measured": round(float(val), 4),
                    "unit": unit,
                    "target": "",
                    "diff": "",
                    "confidence": "measured",
                })

    audit = report.get("pose_overlap_audit") or {}
    if isinstance(audit, dict) and audit:
        for k in ("intersecting_pairs", "extremity_overlap_pairs", "max_penetration_mm"):
            if k in audit and isinstance(audit[k], (int, float)):
                is_cnt = not k.endswith("_mm")
                v_fmt = int(audit[k]) if is_cnt else round(float(audit[k]), 4)
                rows.append({
                    "category": "pose_overlap_audit",
                    "metric": k,
                    "measured": v_fmt,
                    "unit": "count" if is_cnt else "mm",
                    "target": 0,
                    "diff": v_fmt,
                    "confidence": "evaluated_pose",
                })
    return rows


def format_measure_csv(report, *, targets_cm=None):
    """Return a UTF-8 CSV string (read-only, zero disk side effects) for a ``char_measure`` report."""
    buf = io.StringIO()
    cols = ("category", "metric", "measured", "unit", "target", "diff", "confidence")
    writer = csv.DictWriter(buf, fieldnames=cols, lineterminator="\n")
    writer.writeheader()
    for row in _flat_rows(report, targets_cm=targets_cm):
        writer.writerow(row)
    return buf.getvalue()


def write_measure_csv_atomic(filepath, report, *, targets_cm=None, enforce_path_guard=True):
    """Atomically write a ``char_measure`` report as CSV to ``filepath`` under path confinement."""
    raw = str(filepath or "").strip()
    if not raw:
        raise ValueError("CSV output path is empty")
    if not raw.lower().endswith(".csv"):
        raw = f"{raw}.csv"
    path = str(require_write_path(raw, forbid_symlinks=True)) if enforce_path_guard else os.path.abspath(os.path.expanduser(raw))
    text = format_measure_csv(report, targets_cm=targets_cm)
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".angelo_csv_", suffix=".csv", dir=parent or None)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        from . import shared_replace
        shared_replace.replace(tmp, path)
        tmp = None
    finally:
        if tmp and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return {"filepath": path, "bytes": len(text.encode("utf-8")), "rows": max(0, text.count("\n") - 1)}
