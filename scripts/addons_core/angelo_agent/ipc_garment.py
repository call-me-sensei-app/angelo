# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fabric stiffness and seam and crease extraction for IPC cloth."""

import json
import math
import numpy as np


def _detect_crease_vertex_mask(t_obj, n_verts):
    """Return boolean ``(n_verts,)`` mask of pleat/fold crease vertices from ``angelo_pleat`` or pattern metadata."""
    mask = np.zeros(int(n_verts), dtype=bool)
    if t_obj is None or getattr(t_obj, "type", "") != "MESH" or t_obj.data is None:
        return mask
    pvg = t_obj.vertex_groups.get("angelo_pleat")
    if pvg is not None:
        gid = pvg.index
        for v in t_obj.data.vertices:
            if v.index < n_verts:
                for gr in v.groups:
                    if gr.group == gid and float(gr.weight) > 0.1:
                        mask[v.index] = True
                        break
    raw_meta = t_obj.data.get("angelo_garment_pattern")
    if raw_meta:
        try:
            meta = json.loads(str(raw_meta))
            for k in (meta.get("fold_edge_angles") or {}).keys():
                parts = str(k).split(",")
                if len(parts) == 2:
                    a, b = int(parts[0]), int(parts[1])
                    if 0 <= a < n_verts:
                        mask[a] = True
                    if 0 <= b < n_verts:
                        mask[b] = True
        except (ValueError, TypeError):
            pass
    return mask


def _detect_crease_triangle_mask(t_obj, sl_tris_local, n_verts):
    """Return boolean ``(len(sl_tris_local),)`` mask of crease-incident triangles.

    Prefers exact authored crease-edge incidence from ``angelo_garment_pattern["fold_edge_angles"]``
    when available (so unrelated edges between tagged vertices on arbitrary topology are never
    misclassified); falls back to ``angelo_pleat`` vertex-group incidence (>= 2 vertices in tri).
    """
    n_t = len(sl_tris_local)
    if n_t == 0 or t_obj is None or getattr(t_obj, "type", "") != "MESH" or t_obj.data is None:
        return None
    raw_meta = t_obj.data.get("angelo_garment_pattern")
    if raw_meta:
        try:
            meta = json.loads(str(raw_meta))
            edge_map = meta.get("fold_edge_angles") or {}
            if edge_map:
                crease_edges = set()
                for k in edge_map.keys():
                    parts = str(k).split(",")
                    if len(parts) == 2:
                        a, b = int(parts[0]), int(parts[1])
                        if 0 <= a < n_verts and 0 <= b < n_verts:
                            crease_edges.add((a, b) if a < b else (b, a))
                if crease_edges:
                    tmask = np.zeros(n_t, dtype=bool)
                    for ti, tri in enumerate(sl_tris_local):
                        a, b, c = int(tri[0]), int(tri[1]), int(tri[2])
                        if (
                            ((a, b) if a < b else (b, a)) in crease_edges
                            or ((b, c) if b < c else (c, b)) in crease_edges
                            or ((c, a) if c < a else (a, c)) in crease_edges
                        ):
                            tmask[ti] = True
                    return tmask
        except (ValueError, TypeError):
            pass
    crease_v = _detect_crease_vertex_mask(t_obj, n_verts)
    if not bool(np.any(crease_v)):
        return None
    return np.sum(crease_v[np.clip(sl_tris_local, 0, max(0, int(n_verts) - 1))], axis=1) >= 2


def _extract_unwelded_pattern_seams(slices, existing_loose=()):
    """Build per-object deduplicated union of loose sewing edges + unwelded ``seam_pairs``."""
    seen = set()
    out = []
    for a, b in (existing_loose or ()):
        ia, ib = int(a), int(b)
        if ia == ib:
            continue
        ek = (ia, ib) if ia < ib else (ib, ia)
        if ek not in seen:
            seen.add(ek)
            out.append((ia, ib))

    for t_obj, v0_i, v1_i, _t0, _t1 in slices:
        if t_obj is None or getattr(t_obj, "data", None) is None:
            continue
        raw_meta = t_obj.data.get("angelo_garment_pattern")
        if not raw_meta:
            continue
        try:
            meta = json.loads(str(raw_meta))
        except (ValueError, TypeError):
            continue
        if meta.get("seams_welded"):
            continue
        from .studios.ipc_refine.seam_transfer import pair_ab
        n_loc = int(v1_i - v0_i)
        for pair in (meta.get("seam_pairs") or ()):
            ab = pair_ab(pair)
            if ab is not None:
                a, b = ab
                if 0 <= a < n_loc and 0 <= b < n_loc and a != b:
                    ga, gb = v0_i + a, v0_i + b
                    ek = (ga, gb) if ga < gb else (gb, ga)
                    if ek not in seen:
                        seen.add(ek)
                        out.append((ga, gb))
    return out


def _scale_ipc_fabric_stiffness(fab, stiffness_scale=1.0, fold_boost=1.0, keep_rest_folds=None):
    """Return a copy of SI fabric dict scaled by ``stiffness_scale`` and optional crease ``fold_boost``."""
    out = dict(fab)
    st = max(0.05, min(20.0, float(stiffness_scale)))
    fb = max(1.0, min(40.0, float(fold_boost)))
    if abs(st - 1.0) > 1e-6:
        st_mem = math.sqrt(st)
        out["warp"] = max(20.0, float(out["warp"]) * st_mem)
        out["weft"] = max(20.0, float(out["weft"]) * st_mem)
        out["shear"] = max(2.0, float(out["shear"]) * st)
        out["bend_warp"] = max(1e-7, float(out["bend_warp"]) * st)
        out["bend_weft"] = max(1e-7, float(out["bend_weft"]) * st)
    if fb > 1.0 + 1e-6:
        out["bend_warp"] = max(1e-7, float(out["bend_warp"]) * fb)
        out["bend_weft"] = max(1e-7, float(out["bend_weft"]) * fb)
    if keep_rest_folds is not None:
        out["flat"] = 0.0 if keep_rest_folds else 1.0
    return out
