# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pre-mutation coarse-backup payload decoder & integrity validator for Adaptive IPC Refinement."""

import base64
import json
import zlib

import numpy as np

from .anim_backup import attr_field_spec as _attr_field_spec


def b64_encode(arr):
    return base64.b64encode(np.ascontiguousarray(arr).tobytes()).decode("ascii")


def b64_decode(txt, dtype):
    return np.frombuffer(base64.b64decode(txt.encode("ascii")), dtype=dtype).copy()


def decode_and_validate_backup(blob):
    """Fully decode & validate compressed coarse backup BEFORE mutating any mesh datablock."""
    try:
        payload = json.loads(zlib.decompress(base64.b64decode(blob.encode("ascii"))).decode("utf-8"))
    except Exception as exc:
        raise ValueError(f"Coarse backup payload is corrupt or unreadable: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("polys"), list):
        raise ValueError("Coarse backup payload missing valid polygon list")
    if "verts_b64" in payload:
        n_v = int(payload.get("n_verts", -1))
        if n_v < 0:
            raise ValueError("Coarse backup payload has invalid n_verts")
        raw_v = b64_decode(payload["verts_b64"], np.float32)
        if len(raw_v) != n_v * 3:
            raise ValueError(f"Coarse backup vertex byte length mismatch ({len(raw_v)} != {n_v * 3})")
        v_np = raw_v.reshape(n_v, 3)
        if n_v > 0 and not np.all(np.isfinite(v_np)):
            raise ValueError("Coarse backup contains non-finite vertex coordinates")
        verts_arr = v_np.tolist()
    elif isinstance(payload.get("verts"), list):
        verts_arr = payload["verts"]
        n_v = len(verts_arr)
        v_np = np.asarray(verts_arr, dtype=np.float64).reshape(n_v, 3) if n_v > 0 else np.zeros((0, 3))
        if n_v > 0 and not np.all(np.isfinite(v_np)):
            raise ValueError("Coarse backup contains non-finite vertex coordinates")
    else:
        raise ValueError("Coarse backup payload missing vertex array")
    polys = payload["polys"]
    if n_v < 3 or len(polys) < 1:
        raise ValueError(f"Coarse backup geometry is empty or degenerate (verts={n_v}, polys={len(polys)})")
    n_loops = 0
    poly_edge_set = set()
    for pi, poly in enumerate(polys):
        if not isinstance(poly, list) or len(poly) < 3:
            raise ValueError(f"Coarse backup polygon {pi} invalid")
        m_p = len(poly)
        seen_pv = set()
        for j, vi in enumerate(poly):
            ivi = int(vi)
            if not (0 <= ivi < n_v):
                raise ValueError(f"Coarse backup polygon {pi} vertex index {ivi} out of range [0, {n_v})")
            if ivi in seen_pv:
                raise ValueError(f"Coarse backup polygon {pi} contains duplicate vertex index {ivi}")
            seen_pv.add(ivi)
            nxt = int(poly[(j + 1) % m_p])
            poly_edge_set.add((ivi, nxt) if ivi < nxt else (nxt, ivi))
        n_loops += m_p

    # Strictly validate loose_edges, seam_edges, sharp_edges, per-polygon & vertex group tables BEFORE mesh mutation!
    edge_set_all = set(poly_edge_set)
    for list_k in ("loose_edges", "seam_edges", "sharp_edges"):
        raw_el = payload.get(list_k)
        if raw_el is not None:
            if not isinstance(raw_el, list):
                raise ValueError(f"Coarse backup {list_k!r} must be a list")
            for ei, pair in enumerate(raw_el):
                if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                    raise ValueError(f"Coarse backup {list_k}[{ei}] must be a 2-vertex pair")
                ia, ib = int(pair[0]), int(pair[1])
                if ia == ib or not (0 <= ia < n_v and 0 <= ib < n_v):
                    raise ValueError(f"Coarse backup {list_k}[{ei}] pair ({ia}, {ib}) invalid for n_verts={n_v}")
                if list_k == "loose_edges":
                    edge_set_all.add((ia, ib) if ia < ib else (ib, ia))
    n_edges_exp = len(edge_set_all)
    for pk_arr in ("mat_idx", "poly_smooth"):
        if pk_arr in payload:
            val_p = payload[pk_arr]
            if not isinstance(val_p, list) or len(val_p) != len(polys):
                raise ValueError(f"Coarse backup {pk_arr!r} must be a list matching polygon count ({len(polys)})")
            if pk_arr == "mat_idx":
                for pi_m, mv in enumerate(val_p):
                    if isinstance(mv, bool) or not isinstance(mv, int) or mv < 0:
                        raise ValueError(f"Coarse backup mat_idx[{pi_m}]={mv!r} must be a non-negative integer")
            else:
                for pi_s, sv in enumerate(val_p):
                    if not (isinstance(sv, bool) or (isinstance(sv, int) and sv in (0, 1))):
                        raise ValueError(f"Coarse backup poly_smooth[{pi_s}]={sv!r} must be a boolean or 0/1")
    vg_raw = payload.get("vgroups")
    if vg_raw is not None:
        vg_items = vg_raw if isinstance(vg_raw, list) else ([{"name": k, "entries": v} for k, v in vg_raw.items()] if isinstance(vg_raw, dict) else None)
        if vg_items is None:
            raise ValueError("Coarse backup 'vgroups' malformed")
        for vgi, vgr in enumerate(vg_items):
            if not isinstance(vgr, dict) or not isinstance(vgr.get("name"), str):
                raise ValueError(f"Coarse backup vgroup #{vgi} malformed")
            for ent in (vgr.get("entries") or ()):
                if not isinstance(ent, (list, tuple)) or len(ent) != 2:
                    raise ValueError(f"Coarse backup vgroup {vgr['name']!r} entry malformed")
                vi_e, w_e = int(ent[0]), float(ent[1])
                if not (0 <= vi_e < n_v) or not np.isfinite(w_e):
                    raise ValueError(f"Coarse backup vgroup {vgr['name']!r} entry ({vi_e}, {w_e}) invalid")

    decoded_uvs = {}
    for uvn, uv_rec in (payload.get("uv_layers") or {}).items():
        if isinstance(uv_rec, dict):
            arr = b64_decode(uv_rec["b64"], np.float32)
            if len(arr) != n_loops * 2 or (len(arr) > 0 and not np.all(np.isfinite(arr))):
                raise ValueError(f"Coarse backup UV layer {uvn!r} corrupt or mismatched")
            parr = b64_decode(uv_rec["pin_b64"], np.bool_) if uv_rec.get("pin_b64") else None
            if parr is not None and len(parr) != n_loops:
                raise ValueError(f"Coarse backup UV pin mask {uvn!r} length mismatch")
            decoded_uvs[uvn] = (arr, bool(uv_rec.get("active", False)), bool(uv_rec.get("active_render", False)), parr)
        elif isinstance(uv_rec, list) and len(uv_rec) == n_loops * 2:
            decoded_uvs[uvn] = (np.asarray(uv_rec, dtype=np.float32), False, False, None)
        else:
            raise ValueError(f"Coarse backup UV layer {uvn!r} malformed")
    decoded_sks = []
    for sk_rec in (payload.get("shape_keys") or ()):
        if not isinstance(sk_rec, dict) or not isinstance(sk_rec.get("name"), str):
            raise ValueError("Coarse backup shape key entry malformed")
        co_arr = b64_decode(sk_rec["co_b64"], np.float32) if "co_b64" in sk_rec else np.asarray(sk_rec["co"], dtype=np.float32)
        if len(co_arr) != n_v * 3 or (len(co_arr) > 0 and not np.all(np.isfinite(co_arr))):
            raise ValueError(f"Coarse backup shape key {sk_rec.get('name')!r} corrupt or mismatched")
        decoded_sks.append((sk_rec, co_arr))
    dom_counts = {"POINT": n_v, "EDGE": n_edges_exp, "FACE": len(polys), "CORNER": n_loops}
    decoded_attrs = []
    for arec in (payload.get("custom_attrs") or ()):
        if not isinstance(arec, dict) or not isinstance(arec.get("name"), str):
            raise ValueError("Coarse backup custom attribute entry malformed")
        dom = str(arec.get("domain") or "")
        if dom not in dom_counts:
            raise ValueError(f"Coarse backup custom attribute {arec['name']!r} has unsupported domain {dom!r}")
        field, w, dtype = _attr_field_spec(arec.get("data_type"))
        if field is None:
            raise ValueError(f"Coarse backup custom attribute {arec['name']!r} has unsupported data_type {arec.get('data_type')!r}")
        try:
            arr = b64_decode(arec["b64"], np.dtype(arec.get("dtype") or dtype))
        except Exception as exc:
            raise ValueError(f"Coarse backup custom attribute {arec['name']!r} decode failed: {exc}") from exc
        exp_len = dom_counts[dom] * w
        if len(arr) != exp_len:
            raise ValueError(f"Coarse backup custom attribute {arec['name']!r} length mismatch ({len(arr)} != {exp_len})")
        if np.issubdtype(arr.dtype, np.floating) and len(arr) > 0 and not np.all(np.isfinite(arr)):
            raise ValueError(f"Coarse backup custom attribute {arec['name']!r} contains non-finite floats")
        decoded_attrs.append((arec, field, w, arr))
    return payload, verts_arr, polys, decoded_uvs, decoded_sks, decoded_attrs
