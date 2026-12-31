# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Graph traversal, Tailor allowance sync, hair dispatch, and quality-gate helpers for the Simulation Pipeline executor."""

from collections import deque
import json

from .executor_rollback import (  # noqa: F401
    SCENE_AIR_CACHE_KEYS,
    restore_garment_snapshot,
    restore_hair_snapshot,
    restore_scene_air_props,
    snapshot_garment_state,
    snapshot_hair_state,
    snapshot_scene_air_props,
)
from .scene_sync import _safe_nid

_TAILOR_PASSTHROUGH_TYPES = frozenset({"SEAM_PAIR", "SEAM_ALLOWANCE", "TOPSTITCH", "TRIM_TACK", "WAIST_HOLD"})


def collect_connected_inputs(sid, scene, active_nodes, in_links):
    """Collect garments (tracing through Tailor passthrough nodes!), colliders, hairs & airflow feeding ``sid``."""
    garments, colliders, hairs = [], [], []
    seen_g, seen_c, seen_h = set(), set(), set()
    air_nd = None

    def _trace_garments(start_id):
        vis, stack = set(), [start_id]
        while stack:
            nid = stack.pop()
            if nid in vis or nid not in active_nodes:
                continue
            vis.add(nid)
            nd = active_nodes[nid]
            nt = nd.get("type")
            if nt == "GARMENT_INPUT":
                onm = str((nd.get("params") or {}).get("object") or "").strip()
                obj_s = scene.objects.get(onm) if onm else None
                if obj_s is not None and obj_s.type == "MESH" and obj_s.name not in seen_g:
                    seen_g.add(obj_s.name); garments.append(obj_s)
            elif nt in _TAILOR_PASSTHROUGH_TYPES:
                for pfn, _pfs, _pts in in_links.get(nid, ()):
                    stack.append(pfn)

    for fn, _fs, ts in in_links.get(sid, ()):
        src = active_nodes[fn]
        st = src.get("type")
        oname = str((src.get("params") or {}).get("object") or "")
        obj_s = scene.objects.get(oname) if oname else None
        if ts == "garment" and (st == "GARMENT_INPUT" or st in _TAILOR_PASSTHROUGH_TYPES):
            _trace_garments(fn)
        elif ts == "collider" and st == "BODY_COLLIDER" and obj_s is not None and obj_s.type == "MESH" and obj_s.name not in seen_c:
            seen_c.add(obj_s.name); colliders.append(obj_s)
        elif ts == "hair" and st == "HAIR_GROOM" and obj_s is not None and obj_s.type in ("CURVE", "CURVES") and obj_s.name not in seen_h:
            seen_h.add(obj_s.name); hairs.append(obj_s)
        elif ts == "airflow" and st == "AIR_DOMAIN":
            air_nd = src
    return garments, colliders, hairs, air_nd


def resolve_target_garment(node, garments, active_nodes, in_links, *, fallback_primary=True):
    """Resolve the exact garment targeted by a downstream ADAPTIVE_REFINE / FINISHED_VIEW / SEAM_ALLOWANCE node."""
    g_by_name = {g.name: g for g in garments}
    params = node.get("params") or {}
    explicit = str(params.get("target_object") or "").strip()
    if explicit:
        return g_by_name.get(explicit)
    seen, stack = set(), [str(node["id"])]
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        for fn, _fs, _ts in in_links.get(cur, ()):
            src = active_nodes.get(fn)
            if src is None:
                continue
            st = src.get("type")
            if st == "GARMENT_INPUT":
                onm = str((src.get("params") or {}).get("object") or "").strip()
                if onm: return g_by_name.get(onm)
            elif st in ("ADAPTIVE_REFINE", "SEAM_PAIR"):
                to_nm = str((src.get("params") or {}).get("target_object") or "").strip()
                if to_nm: return g_by_name.get(to_nm)
                stack.append(fn)
    nid, lbl, sid_p = str(node.get("id") or ""), str(node.get("label") or ""), str(params.get("seam_id") or "")
    for g in garments:
        if nid in (_safe_nid("fv", g.name), _safe_nid("refine", g.name), _safe_nid("allow", g.name, sid_p)) or lbl.endswith(f": {g.name}"):
            return g
    if node.get("origin") == "scene_sync" and nid.startswith(("fv_", "refine_", "allow_")):
        return None
    return garments[0] if (fallback_primary and garments) else None


def resolve_base_airflow_cache_path(scene, air_cfg):
    """Resolve a single anchored base AGAF Path for multi-producer runs (stripping chained implicit producer suffixes)."""
    from pathlib import Path
    import re
    import tempfile
    base_raw = str((air_cfg or {}).get("cache_path") or "").strip() if isinstance(air_cfg, dict) else ""
    if base_raw:
        return Path(base_raw)
    try:
        from ..airflow.ops import _resolve_cache_path
        base_p = _resolve_cache_path(scene, None, allocate_uid=True)
    except Exception:
        stored = str((scene or {}).get("angelo_airflow_cache_v1") or "").strip()
        base_p = Path(stored) if stored else (Path(tempfile.gettempdir()) / "angelo-airflow-cache" / "airflow.agaf")
    if base_p is None:
        return None
    clean_stem = re.sub(r"(?:_(?:g|hair|ref)\d+)+$", "", base_p.stem) or base_p.stem
    return base_p.with_name(f"{clean_stem}{base_p.suffix}")


def split_airflow_cache_cfg(scene, air_cfg, tag, *, base_path=None):
    """Return a copy of ``air_cfg`` with a distinct per-producer ``cache_path`` suffix (idempotent across reruns!)."""
    if not (isinstance(air_cfg, dict) and air_cfg.get("enabled", True)):
        return air_cfg
    from pathlib import Path
    base_p = Path(str(base_path)) if base_path is not None else resolve_base_airflow_cache_path(scene, air_cfg)
    if base_p is None:
        return air_cfg
    return dict(air_cfg, cache_path=str(base_p.with_name(f"{base_p.stem}_{tag}{base_p.suffix}")))


def run_hair_nodes(scene, view_layer, hairs, colliders, frames, air_cfg, *, start_frame=1, deferred_air=None, force_suffix=False, base_cache_path=None):
    """Execute connected HAIR_GROOM nodes with start_frame & deferred airflow commit (updating receipt cache_path!)."""
    from ..hair_dynamics.ops import apply_hair_dynamics_sim

    class _Ctx:
        def __init__(self, sc, vl, defer):
            self.scene, self.view_layer, self.is_live_card = sc, vl, True
            if defer:
                self.track_id = lambda x: x
                self.extras = {}

        def resolve(self, h):
            return scene.objects.get(str(h))

    from pathlib import Path
    ctx = _Ctx(scene, view_layer, defer=(deferred_air is not None))
    col_names = [c.name for c in colliders]
    anchored_base = (
        Path(str(base_cache_path)) if base_cache_path is not None
        else (resolve_base_airflow_cache_path(scene, air_cfg) if (isinstance(air_cfg, dict) and air_cfg.get("enabled", True)) else None)
    )
    results = []
    for h_idx, h_obj in enumerate(hairs):
        # Assign distinct per-producer cache destinations anchored to ONE base path (zero collisions & zero suffix chaining!).
        eff_air = air_cfg
        if isinstance(air_cfg, dict) and air_cfg.get("enabled", True) and anchored_base is not None:
            if force_suffix:
                eff_air = split_airflow_cache_cfg(scene, air_cfg, f"hair{h_idx}", base_path=anchored_base)
            elif len(hairs) > 1:
                eff_air = (
                    split_airflow_cache_cfg(scene, air_cfg, f"g{h_idx}", base_path=anchored_base)
                    if h_idx < len(hairs) - 1 else dict(air_cfg, cache_path=str(anchored_base))
                )
        h_res = apply_hair_dynamics_sim(ctx, {
            "kind": "hair_dynamics_sim", "target": None,
            "parameters": {
                "operation": "BAKE_COSSERAT", "groom_object": h_obj.name,
                "collider_objects": col_names, "frames": int(frames),
                "frame_start": int(start_frame), "airflow": eff_air,
            },
        })
        dst_path = None
        if deferred_air is not None and hasattr(ctx, "extras"):
            st = ctx.extras.pop("v300_staged_airflow_cache", None)
            if isinstance(st, dict) and st.get("tmp_path"):
                tp_s = str(st["tmp_path"])
                dst_path = str(st.get("dest_path") or st.get("orig_cache_path") or "")
                deferred_air.append(({
                    "tmp_path": tp_s, "path": dst_path,
                    "abort": (lambda tp=tp_s: Path(tp).unlink(missing_ok=True)),
                }, scene))
        if not isinstance(h_res, dict) or not h_res.get("ok"):
            msg = (h_res.get("message") if isinstance(h_res, dict) else None) or f"Hair dynamics failed on {h_obj.name!r}"
            raise ValueError(str(msg))
        det = h_res.get("details") or h_res
        if dst_path and isinstance(det, dict) and isinstance(det.get("coupled_airflow"), dict):
            det["coupled_airflow"]["cache_path"] = dst_path
        results.append(det)
    return results


def _resolve_seam_verts_from_pattern(mesh, seam_id):
    """Resolve (seam_verts, panel_a_verts, panel_b_verts) from pattern metadata when no prior allowance record exists."""
    if mesh is None or "angelo_garment_pattern" not in mesh:
        return None, None, None
    try:
        pm = json.loads(str(mesh["angelo_garment_pattern"]))
    except (ValueError, TypeError):
        return None, None, None
    if not isinstance(pm, dict):
        return None, None, None
    from ..ipc_refine.seam_transfer import pair_ab
    trec = (pm.get("tailor_seam_records") or {}).get(seam_id)
    if isinstance(trec, dict) and trec.get("pairs"):
        pa, pb = [], []
        for p in trec["pairs"]:
            ab = pair_ab(p)
            if ab is not None: pa.append(ab[0]); pb.append(ab[1])
        if pa:
            pa_u, pb_u = list(dict.fromkeys(pa)), list(dict.fromkeys(pb))
            return list(dict.fromkeys(pa_u + pb_u)), pa_u, pb_u
    st_list, st_ids = pm.get("sim_stitches") or (), pm.get("stitch_seam_ids") or ()
    pa, pb = [], []
    for i, pair in enumerate(st_list):
        if i < len(st_ids) and str(st_ids[i]) == str(seam_id):
            ab = pair_ab(pair)
            if ab is not None: pa.append(ab[0]); pb.append(ab[1])
    if pa:
        pa_u, pb_u = list(dict.fromkeys(pa)), list(dict.fromkeys(pb))
        return list(dict.fromkeys(pa_u + pb_u)), pa_u, pb_u
    return None, None, None


def apply_connected_tailor_nodes(garments, active_nodes, in_links, sid, mutated_garments):
    """Apply connected upstream Tailor SEAM_ALLOWANCE nodes onto their exact target garments before solving."""
    from ..tailor.allowance import set_seam_allowance_spec
    from ..tailor.spec import TAILOR_META_PROP
    for fn, _fs, ts in in_links.get(sid, ()):
        src = active_nodes.get(fn)
        if src is None or ts != "seams" or src.get("type") != "SEAM_ALLOWANCE":
            continue
        tgt = resolve_target_garment(src, garments, active_nodes, in_links, fallback_primary=(len(garments) == 1))
        if tgt is None:
            continue
        ap = src.get("params") or {}
        seam_id = str(ap.get("seam_id") or "seam_1")
        sv_in, pa_in, pb_in = None, None, None
        if TAILOR_META_PROP in tgt.data:
            try:
                prev_sa = (json.loads(str(tgt.data[TAILOR_META_PROP])).get("seam_allowances") or {}).get(seam_id)
                if isinstance(prev_sa, dict):
                    sv_in = list(prev_sa.get("seam_verts") or ()) or None
                    pa_in = list(prev_sa.get("panel_a_verts") or ()) or None
                    pb_in = list(prev_sa.get("panel_b_verts") or ()) or None
            except (ValueError, TypeError):
                pass
        if not sv_in:
            sv_in, pa_in, pb_in = _resolve_seam_verts_from_pattern(tgt.data, seam_id)
        mutated_garments.add(tgt.name)
        set_seam_allowance_spec(
            tgt, seam_id=seam_id,
            allowance_mode=str(ap.get("allowance_mode") or "PRESSED_OPEN"),
            allowance_width_mm=float(ap.get("allowance_width_mm", 12.0)),
            allowance_side=str(ap.get("allowance_side") or "BOTH"),
            seam_fold_deg=(float(ap["seam_fold_deg"]) if ap.get("seam_fold_deg") is not None else None),
            fold_direction=str(ap.get("fold_direction") or "OUTWARD"),
            fold_stiffness_mult=float(ap.get("fold_stiffness_mult", 10.0)),
            seam_verts=sv_in, panel_a_verts=pa_in, panel_b_verts=pb_in,
        )


def check_quality_gates(qa_nodes, sim_res, primary, colliders, scene, *, extra_results=()):
    """Strictly enforce ALL reachable QUALITY_CHECK gates across primary, secondary & hair results BEFORE commits!"""
    all_res = [r for r in (sim_res, *(extra_results or ())) if isinstance(r, dict)]
    crossings = sim_res.get("crossing_edges_final", sim_res.get("ipc_crossing_pairs_final")) if isinstance(sim_res, dict) else None
    peak_crossings = sim_res.get("max_crossing_edges", sim_res.get("ipc_max_crossing_pairs")) if isinstance(sim_res, dict) else None
    penetrations = sim_res.get("ipc_body_penetrations", sim_res.get("through", 0)) if isinstance(sim_res, dict) else 0
    fit_report = None
    for qa_nd in qa_nodes:
        qp = qa_nd.get("params") or {}
        max_x, max_p = int(qp.get("max_crossings", 0)), int(qp.get("max_penetrations", 0))
        for res_i in all_res:
            st_u = str(res_i.get("status") or "").upper()
            unsolved_i = int(res_i.get("ipc_unsolved_steps", res_i.get("unsolved", 0)) or 0)
            cx_i = res_i.get("crossing_edges_final", res_i.get("ipc_crossing_pairs_final"))
            px_i = res_i.get("max_crossing_edges", res_i.get("ipc_max_crossing_pairs"))
            pen_i = res_i.get("ipc_body_penetrations", res_i.get("through", 0))
            if st_u == "WARNING":
                raise ValueError(f"Quality gate {qa_nd['id']!r} failed: solver status is WARNING")
            if unsolved_i > 0:
                raise ValueError(f"Quality gate {qa_nd['id']!r} failed: unsolved_steps={unsolved_i} > 0")
            if cx_i is not None and int(cx_i) > max_x:
                raise ValueError(f"Quality gate {qa_nd['id']!r} failed: crossings={cx_i} > max_crossings={max_x}")
            if px_i is not None and int(px_i) > max_x:
                raise ValueError(f"Quality gate {qa_nd['id']!r} failed: peak_crossings={px_i} > max_crossings={max_x}")
            if pen_i is not None and int(pen_i) > max_p:
                raise ValueError(f"Quality gate {qa_nd['id']!r} failed: penetrations={pen_i} > max_penetrations={max_p}")
        if bool(qp.get("check_fit_slide", False)) and primary is not None:
            b_obj = scene.objects.get(str(qp.get("body_object") or "")) or (colliders[0] if colliders else None)
            if b_obj is not None:
                from ..tailor.dressing import check_fit_slide
                fit_report = check_fit_slide(primary, b_obj)
    return crossings, peak_crossings, penetrations, fit_report


def collect_reachable_downstream(start_ids, active_nodes, out_links):
    """BFS all downstream nodes reachable from ``start_ids`` (deduplicated; catches Solve->FV->QA!)."""
    refine_nodes, fv_nodes, qa_nodes, flow_nodes = [], [], [], []
    visited = set(start_ids)
    q = deque(start_ids)
    while q:
        cur = q.popleft()
        for tn, _fs, _ts in out_links.get(cur, ()):
            if tn in visited or tn not in active_nodes:
                continue
            visited.add(tn)
            q.append(tn)
            nd = active_nodes[tn]
            nt = nd.get("type")
            if nt == "ADAPTIVE_REFINE": refine_nodes.append(nd)
            elif nt == "FINISHED_VIEW": fv_nodes.append(nd)
            elif nt == "QUALITY_CHECK": qa_nodes.append(nd)
            elif nt == "FLOW_VIEW_OUTPUT": flow_nodes.append(nd)
    return refine_nodes, fv_nodes, qa_nodes, flow_nodes
