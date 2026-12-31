# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender scene -> Canonical Simulation Pipeline Graph IR reconciler (NO_NUMPY_OK)."""

import copy
import hashlib
import json
import uuid

from ..airflow.spec import AIRFLOW_CACHE_PROP, AIRFLOW_RECIPE_PROP, resolve_airflow_settings
from .spec import NODE_CATALOG, PIPELINE_SCHEMA_VERSION, get_node_socket_spec


def _safe_nid(prefix, *parts, max_len=48):
    """Build a collision-free deterministic node ID with hash suffix whenever sanitized/truncated."""
    raw = "::".join(str(p) for p in parts)
    clean = "_".join("".join(ch if ch.isalnum() or ch == "_" else "_" for ch in str(p)) for p in parts).strip("_")
    cand = f"{prefix}_{clean}" if clean else prefix
    if len(cand) <= max_len and clean == "_".join(str(p) for p in parts):
        return cand
    h = hashlib.sha256(f"{prefix}:{raw}".encode("utf-8")).hexdigest()[:6]
    head = cand[: max(1, max_len - 7)].rstrip("_")
    return f"{head}_{h}"


def _current_doc_path_safe():
    try:
        import bpy
        return str(getattr(bpy.data, "filepath", "") or "")
    except Exception:
        return ""


def _ensure_node(nodes_by_id, norm_node_fn, nid, ntype, params_patch, *, label=None, seen_sync=None, is_sync=True):
    if seen_sync is not None and is_sync:
        seen_sync.add(nid)
    existing = nodes_by_id.get(nid)
    if existing is None:
        raw = {"id": nid, "type": ntype, "label": label or NODE_CATALOG[ntype]["label"], "params": params_patch}
        if is_sync:
            raw["origin"] = "scene_sync"
        node = norm_node_fn(raw)
        nodes_by_id[nid] = node
        return node
    existing["params"].update(params_patch)
    if label:
        existing["label"] = label
    return existing


def _ensure_link(link_set, links_out, nodes_by_id, fn, fs, tn, ts):
    """Add link only if not duplicate AND single-input target socket is not already bound by another node."""
    key = (fn, fs, tn, ts)
    if key in link_set:
        return
    tn_node = nodes_by_id.get(tn)
    if tn_node is None:
        return
    in_spec = get_node_socket_spec(tn_node.get("type"), "inputs", ts)
    if in_spec is not None and not in_spec.get("multi", False):
        if any(lk["to_node"] == tn and lk["to_socket"] == ts for lk in links_out):
            return
    link_set.add(key)
    links_out.append({"from_node": fn, "from_socket": fs, "to_node": tn, "to_socket": ts})


def sync_ir_from_scene(scene, *, base_ir=None, read_fn=None, norm_node_fn=None, norm_link_fn=None):
    """Reconcile live scene objects, Tailor metadata, Finished View & Airflow recipe into canonical Pipeline IR."""
    from .ir import _norm_link, _norm_node, read_scene_pipeline_ir
    _read = read_fn or read_scene_pipeline_ir
    _n_node = norm_node_fn or _norm_node
    _n_link = norm_link_fn or _norm_link

    loaded_ir = copy.deepcopy(base_ir) if isinstance(base_ir, dict) else _read(scene)
    had_existing_ir = loaded_ir is not None
    ir = loaded_ir
    if ir is None:
        ir = {
            "schema_version": PIPELINE_SCHEMA_VERSION,
            "graph_id": f"sim_{uuid.uuid4().hex[:10]}",
            "revision": 1,
            "nodes": [],
            "links": [],
        }
    nodes_by_id = {}
    for n in (ir.get("nodes") or ()):
        try:
            nn = _n_node(n)
            nodes_by_id[nn["id"]] = nn
        except ValueError:
            pass
    preexisting_ids = set(nodes_by_id.keys()) if had_existing_ir else set()
    links_out, link_set = [], set()
    for lk in (ir.get("links") or ()):
        try:
            nl = _n_link(lk)
            k = (nl["from_node"], nl["from_socket"], nl["to_node"], nl["to_socket"])
            if k not in link_set and nl["from_node"] in nodes_by_id and nl["to_node"] in nodes_by_id:
                link_set.add(k)
                links_out.append(nl)
        except ValueError:
            pass

    if scene is None:
        ir["nodes"], ir["links"] = list(nodes_by_id.values()), links_out
        return ir

    seen_sync = set()
    _ensure_node(nodes_by_id, _n_node, "solve_ipc", "COUPLED_IPC_SOLVE", {}, is_sync=False)
    _ensure_node(nodes_by_id, _n_node, "qa_gate", "QUALITY_CHECK", {}, is_sync=False)
    if "solve_ipc" not in preexisting_ids or "qa_gate" not in preexisting_ids:
        _ensure_link(link_set, links_out, nodes_by_id, "solve_ipc", "result", "qa_gate", "result")

    # 1. Reconcile Airflow recipe & Flow View cache from scene (strictly respecting Save-As document identity!).
    air_stored, stored_doc = {}, None
    if AIRFLOW_RECIPE_PROP in scene:
        try:
            blob = json.loads(str(scene[AIRFLOW_RECIPE_PROP]))
            if isinstance(blob, dict):
                stored_doc = blob.get("doc_path")
                air_stored = blob.get("airflow") if isinstance(blob.get("airflow"), dict) else blob
        except (ValueError, TypeError):
            air_stored = {}
    cur_doc = _current_doc_path_safe()
    explicit_p = str(air_stored.get("cache_path") or "").strip() if (stored_doc is None or str(stored_doc) == cur_doc) else ""
    same_cache_doc = (str(scene.get("angelo_airflow_cache_doc") or "") == cur_doc)
    cache_p = explicit_p or (str(scene.get(AIRFLOW_CACHE_PROP) or "").strip() if same_cache_doc else "")
    if air_stored or cache_p:
        acfg = resolve_airflow_settings(air_stored or {"enabled": True})
        _ensure_node(nodes_by_id, _n_node, "air_domain", "AIR_DOMAIN", {
            "enabled": bool(acfg.get("enabled", True)),
            "preset": str(acfg.get("preset", "WIND_TUNNEL")),
            "backend": str(acfg.get("backend", "AUTO")).upper(),
            "cell_size_m": float(acfg.get("cell_size_m", 0.06)),
            "max_cells": int(acfg.get("max_cells", 262144)),
            "air_density": float(acfg.get("air_density", 1.225)),
            "ambient_wind": [float(x) for x in (acfg.get("ambient_wind") or (0.0, 0.0, 0.0))],
            "vorticity": float(acfg.get("vorticity", 0.35)),
            "viscosity": float(acfg.get("viscosity", 1.5e-5)),
            "cloth_permeability": float(acfg.get("cloth_permeability", 0.05)),
            "cloth_drag_coeff": float(acfg.get("cloth_drag_coeff", 1.2)),
            "hair_drag_coeff": float(acfg.get("hair_drag_coeff", 1.1)),
            "hair_sheltering": float(acfg.get("hair_sheltering", 0.45)),
            "two_way": bool(acfg.get("two_way", True)),
            "use_bfecc": bool(acfg.get("use_bfecc", True)),
            "substeps": int(acfg.get("substeps", 2)),
            "pressure_iters": int(acfg.get("pressure_iters", 24)),
            "domain_padding_m": float(acfg.get("domain_padding_m", 0.35)),
            "domain_bounds": list(acfg["domain_bounds"]) if acfg.get("domain_bounds") is not None else None,
            "buoyancy": float(acfg.get("buoyancy", 0.0)),
            "cache_path": explicit_p,
            "flow_view_mode": str(acfg.get("flow_view_mode") or "OFF").upper(),
            "slice_axis": str(acfg.get("slice_axis") or "Y").upper(),
            "slice_fraction": float(acfg.get("slice_fraction", 0.5)),
            "streamline_count": int(acfg.get("streamline_count", 36)),
            "tracer_count": int(acfg.get("tracer_count", 96)),
            "verify_recipe_digest": bool(acfg.get("verify_recipe_digest", False)),
            "strict_frame": bool(acfg.get("strict_frame", False)),
            "keep_for_render": bool(acfg.get("keep_for_render", False)),
        }, seen_sync=seen_sync)
        if "air_domain" not in preexisting_ids:
            _ensure_link(link_set, links_out, nodes_by_id, "air_domain", "airflow", "solve_ipc", "airflow")
        used_nz_ids = set()
        existing_nz_nodes = [
            (nid_e, nd_e) for nid_e, nd_e in nodes_by_id.items() if nd_e.get("type") == "AIR_NOZZLE"
        ]
        for idx, nz in enumerate(acfg.get("nozzles") or ()):
            raw_nz_id = str(nz.get("id") or "").strip()
            raw_nz_obj = str(nz.get("object") or "").strip()
            matched_nid = None
            for nid_e, nd_e in existing_nz_nodes:
                if nid_e in used_nz_ids:
                    continue
                ep = nd_e.get("params") or {}
                if (raw_nz_id and (nid_e == raw_nz_id or str(ep.get("id") or "") == raw_nz_id)) or (
                    raw_nz_obj and str(ep.get("object") or "") == raw_nz_obj
                ):
                    matched_nid = nid_e
                    break
            if matched_nid is not None:
                nid = matched_nid
            elif raw_nz_id:
                nid = raw_nz_id if raw_nz_id.startswith("nozzle_") else _safe_nid("nozzle", raw_nz_id)
            elif raw_nz_obj:
                nid = _safe_nid("nozzle", raw_nz_obj)
            else:
                nid = f"nozzle_{idx}"
            if nid in used_nz_ids:
                nid = f"{nid}_{idx}"
            used_nz_ids.add(nid)
            raw_pos = nz.get("position") if nz.get("position") is not None else nz.get("origin")
            raw_dir = nz.get("direction")
            _ensure_node(nodes_by_id, _n_node, nid, "AIR_NOZZLE", {
                "id": raw_nz_id or nid,
                "shape": str(nz.get("shape") or nz.get("kind") or "CONE").upper(),
                "object": raw_nz_obj,
                "position": ([float(x) for x in raw_pos] if isinstance(raw_pos, (list, tuple)) and len(raw_pos) == 3 else None),
                "direction": ([float(x) for x in raw_dir] if isinstance(raw_dir, (list, tuple)) and len(raw_dir) == 3 else None),
                "velocity_mps": [float(x) for x in (nz.get("velocity_mps") or [0.0, 0.0, float(nz.get("speed_mps", 8.0))])],
                "velocity_space": str(nz.get("velocity_space") or "LOCAL").upper(),
                "radius_m": float(nz.get("radius_m", 0.08)),
                "length_m": float(nz.get("length_m", 0.45)),
                "slot_height_m": float(nz.get("slot_height_m", 0.04)),
                "spread_rad": float(nz.get("spread_rad", 0.2)),
                "strength": float(nz.get("strength", 0.88)),
                "swirl_rad_s": float(nz.get("swirl_rad_s", 0.0)),
                "falloff": float(nz.get("falloff", 0.25)),
                "follow_transform": bool(nz.get("follow_transform", True)),
                "inherit_motion": bool(nz.get("inherit_motion", False)),
                "active": bool(nz.get("active", True)),
                "start_frame": int(nz.get("start_frame", 1)),
                "end_frame": int(nz.get("end_frame", 1000000)),
            }, label=f"Nozzle {raw_nz_id or (idx + 1)}", seen_sync=seen_sync)
            if nid not in preexisting_ids:
                _ensure_link(link_set, links_out, nodes_by_id, nid, "field", "air_domain", "nozzles")
        for ridx, rbind in enumerate(acfg.get("recipes") or ()):
            if not isinstance(rbind, dict):
                continue
            eid = f"field_expr_{ridx}"
            _ensure_node(nodes_by_id, _n_node, eid, "FIELD_EXPR", {
                "parameter": str(rbind.get("parameter") or "wind_speed"),
                "curve_preset": "STEADY",
                "output_node": str(rbind.get("output_node") or ""),
                "nodes": copy.deepcopy(rbind.get("nodes") or []),
            }, label=f"Expr: {rbind.get('parameter', 'wind_speed')}", seen_sync=seen_sync)
            if eid not in preexisting_ids:
                _ensure_link(link_set, links_out, nodes_by_id, eid, "field", "air_domain", "field_expr")
        if cache_p or (acfg.get("flow_view_mode") and str(acfg.get("flow_view_mode")).upper() != "OFF"):
            _ensure_node(nodes_by_id, _n_node, "flow_view", "FLOW_VIEW_OUTPUT", {
                "mode": str(acfg.get("flow_view_mode") or "STREAMLINES").upper(),
                "slice_axis": str(acfg.get("slice_axis") or "Y").upper(),
                "slice_fraction": float(acfg.get("slice_fraction", 0.5)),
                "keep_for_render": bool(acfg.get("keep_for_render", False)),
                "cache_path": cache_p,
            }, seen_sync=seen_sync)
            if "flow_view" not in preexisting_ids:
                _ensure_link(link_set, links_out, nodes_by_id, "air_domain", "airflow", "flow_view", "airflow")
                _ensure_link(link_set, links_out, nodes_by_id, "solve_ipc", "result", "flow_view", "result")

    # 2. Reconcile garment, Tailor craft, adaptive refine, Finished View & hair objects.
    for obj in getattr(scene, "objects", ()):
        if obj is None or getattr(obj, "data", None) is None:
            continue
        me = obj.data
        otype = str(getattr(obj, "type", ""))
        if otype == "CURVES":
            hid = _safe_nid("hair", obj.name)
            _ensure_node(nodes_by_id, _n_node, hid, "HAIR_GROOM", {"object": obj.name}, label=f"Hair: {obj.name}", seen_sync=seen_sync)
            if hid not in preexisting_ids:
                _ensure_link(link_set, links_out, nodes_by_id, hid, "geometry", "solve_ipc", "hair")
            continue
        if otype != "MESH":
            continue
        is_garment = any(k in me for k in (
            "angelo_garment_pattern", "angelo_tailor_v1", "angelo_finished_view_v1",
            "angelo_ipc_refine_v1", "angelo_deformable_sim", "angelo_waist_hold_v1",
        ))
        if not is_garment:
            continue
        gid = _safe_nid("garment", obj.name)
        _ensure_node(nodes_by_id, _n_node, gid, "GARMENT_INPUT", {"object": obj.name}, label=f"Garment: {obj.name}", seen_sync=seen_sync)
        if gid not in preexisting_ids:
            _ensure_link(link_set, links_out, nodes_by_id, gid, "geometry", "solve_ipc", "garment")
        downstream_geom_node, downstream_geom_sock = "solve_ipc", "garment_out"

        if "angelo_tailor_v1" in me:
            try:
                tm = json.loads(str(me["angelo_tailor_v1"]))
                for sid, rec in sorted((tm.get("seam_allowances") or {}).items()):
                    aid = _safe_nid("allow", obj.name, sid)
                    raw_fold = rec.get("seam_fold_deg", rec.get("fold_deg"))
                    _ensure_node(nodes_by_id, _n_node, aid, "SEAM_ALLOWANCE", {
                        "target_object": obj.name,
                        "seam_id": str(sid),
                        "allowance_mode": str(rec.get("allowance_mode") or rec.get("mode") or "PRESSED_OPEN").upper(),
                        "allowance_width_mm": float(rec.get("allowance_width_mm", rec.get("width_mm", 12.0))),
                        "allowance_side": str(rec.get("allowance_side") or rec.get("side") or "BOTH").upper(),
                        "seam_fold_deg": (float(raw_fold) if raw_fold is not None else None),
                        "fold_direction": str(rec.get("fold_direction") or "OUTWARD").upper(),
                        "fold_stiffness_mult": float(rec.get("fold_stiffness_mult", 10.0)),
                    }, label=f"Allowance: {sid}", seen_sync=seen_sync)
                    if aid not in preexisting_ids:
                        _ensure_link(link_set, links_out, nodes_by_id, aid, "seam", "solve_ipc", "seams")
            except (ValueError, TypeError):
                pass
        if "angelo_topstitch_v1" in me:
            try:
                for st in json.loads(str(me["angelo_topstitch_v1"])):
                    tid = _safe_nid("topstitch", obj.name, st.get("id", "1"))
                    _ensure_node(nodes_by_id, _n_node, tid, "TOPSTITCH", {
                        "topstitch_id": str(st.get("id", "topstitch_1")),
                        "preset": str(st.get("preset", "LOCKSTITCH")),
                        "stretch_nm": float(st.get("stretch_nm", 1200.0)),
                    }, label=f"Topstitch: {st.get('id', '1')}", seen_sync=seen_sync)
                    if tid not in preexisting_ids:
                        _ensure_link(link_set, links_out, nodes_by_id, tid, "seam", "solve_ipc", "seams")
            except (ValueError, TypeError):
                pass
        if "angelo_trim_tacks_v1" in me:
            try:
                for tk in json.loads(str(me["angelo_trim_tacks_v1"])):
                    tkid = _safe_nid("tack", obj.name, tk.get("id", "1"))
                    _ensure_node(nodes_by_id, _n_node, tkid, "TRIM_TACK", {
                        "tack_id": str(tk.get("id", "tack_1")),
                        "kind": str(tk.get("trim_kind") or tk.get("kind") or "BUTTON").upper(),
                        "mass_g": float(tk.get("mass_grams", tk.get("mass_g", 3.0))),
                        "tack_object": str(tk.get("trim_object") or tk.get("tack_object") or ""),
                        "anchor_tri": int(tk.get("anchor_tri", 0)),
                    }, label=f"Tack: {tk.get('id', '1')}", seen_sync=seen_sync)
                    if tkid not in preexisting_ids:
                        _ensure_link(link_set, links_out, nodes_by_id, gid, "geometry", tkid, "geometry")
                        _ensure_link(link_set, links_out, nodes_by_id, tkid, "seam", "solve_ipc", "seams")
            except (ValueError, TypeError):
                pass
        if "angelo_waist_hold_v1" in me:
            try:
                wh = json.loads(str(me["angelo_waist_hold_v1"]))
                wid = _safe_nid("waist", obj.name)
                bname = str(wh.get("body_object") or "")
                _ensure_node(nodes_by_id, _n_node, wid, "WAIST_HOLD", {
                    "body_object": bname, "pin_group": str(wh.get("pin_group") or "angelo_pin"),
                    "hold_stiffness": float(wh.get("hold_stiffness", 850.0)),
                    "hold_damping": float(wh.get("hold_damping", 0.18)),
                }, label=f"Waist Hold: {obj.name}", seen_sync=seen_sync)
                if wid not in preexisting_ids:
                    _ensure_link(link_set, links_out, nodes_by_id, gid, "geometry", wid, "geometry")
                    _ensure_link(link_set, links_out, nodes_by_id, wid, "seam", "solve_ipc", "seams")
                if bname:
                    bid = _safe_nid("body", bname)
                    _ensure_node(nodes_by_id, _n_node, bid, "BODY_COLLIDER", {"object": bname}, label=f"Body: {bname}", seen_sync=seen_sync)
                    if bid not in preexisting_ids:
                        _ensure_link(link_set, links_out, nodes_by_id, bid, "geometry", "solve_ipc", "collider")
                        _ensure_link(link_set, links_out, nodes_by_id, bid, "geometry", wid, "body")
            except (ValueError, TypeError):
                pass
        if "angelo_ipc_refine_v1" in me:
            rid = _safe_nid("refine", obj.name)
            _ensure_node(nodes_by_id, _n_node, rid, "ADAPTIVE_REFINE", {"target_object": obj.name}, label=f"Adaptive Refine: {obj.name}", seen_sync=seen_sync)
            if rid not in preexisting_ids:
                _ensure_link(link_set, links_out, nodes_by_id, "solve_ipc", "result", rid, "result")
                _ensure_link(link_set, links_out, nodes_by_id, "solve_ipc", "garment_out", rid, "garment")
            downstream_geom_node, downstream_geom_sock = rid, "garment_out"
        if "angelo_finished_view_v1" in me:
            try:
                fvm = json.loads(str(me["angelo_finished_view_v1"]))
                fvid = _safe_nid("fv", obj.name)
                _ensure_node(nodes_by_id, _n_node, fvid, "FINISHED_VIEW", {
                    "target_object": obj.name,
                    "smoothness": int(fvm.get("smoothness", 1)),
                    "thickness_mm": float(fvm.get("thickness_mm", 2.0)),
                    "plies": int(fvm.get("plies", 1)),
                    "seam_lines": bool(fvm.get("seam_lines", True)),
                    "seam_groove_mm": float(fvm.get("seam_groove_mm", 0.8)),
                    "piping_mm": float(fvm.get("piping_mm", 0.0)),
                    "stitch_dents": float(fvm.get("stitch_dents", 0.5)),
                    "handmade": float(fvm.get("handmade", 0.0)),
                    "lining_material": str(fvm.get("lining_material") or ""),
                    "edge_material": str(fvm.get("edge_material") or ""),
                }, label=f"Finished View: {obj.name}", seen_sync=seen_sync)
                if fvid not in preexisting_ids:
                    _ensure_link(link_set, links_out, nodes_by_id, downstream_geom_node, downstream_geom_sock, fvid, "garment")
            except (ValueError, TypeError):
                pass

    # 3. Prune stale auto-generated scene_sync nodes whose live scene objects/metadata were removed.
    stale_ids = {nid for nid, nd in nodes_by_id.items() if nd.get("origin") == "scene_sync" and nid not in seen_sync}
    if stale_ids:
        for sid in stale_ids:
            nodes_by_id.pop(sid, None)
        links_out = [lk for lk in links_out if lk["from_node"] not in stale_ids and lk["to_node"] not in stale_ids]

    ir["nodes"] = list(nodes_by_id.values())
    ir["links"] = links_out
    return ir
