# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python Versioned Simulation Pipeline Graph IR, Validator, Planner & Result Store (NO_NUMPY_OK)."""

import copy
import hashlib
import json
import math
import time
import uuid

from ..airflow.recipe import RecipeValidationError, compile_physics_recipe
from ..airflow.spec import build_curve_recipe_binding
from .scene_sync import sync_ir_from_scene  # noqa: F401
from .spec import (
    MAX_STORED_RESULTS, NODE_CATALOG, PARAM_CONSTRAINTS, PIPELINE_PROP,
    PIPELINE_SCHEMA_VERSION, RESULTS_PROP, UPSTREAM_SOLVER_TYPES, get_node_socket_spec,
)


_NULLABLE_PARAMS = frozenset({
    "object", "body_object", "tack_object", "target_object", "cache_path",
    "lining_material", "edge_material", "domain_bounds", "output_node",
    "position", "direction", "seam_fold_deg",
})


def _coerce_node_params(ntype, params):
    """Coerce finite integral floats (e.g. JSON/schema-normalized 24.0) to exact int for int-constrained params."""
    if not isinstance(params, dict):
        return params
    rules = PARAM_CONSTRAINTS.get(str(ntype or "").upper(), {})
    for pk, spec in rules.items():
        if spec[0] == "int" and pk in params:
            pv = params[pk]
            if not isinstance(pv, bool) and isinstance(pv, float) and math.isfinite(pv) and pv.is_integer():
                params[pk] = int(pv)
    return params


def _validate_node_params(nid, ntype, params, errors):
    """Strictly validate per-node parameter types, ranges, enums, and vector shapes before persistence."""
    if not isinstance(params, dict):
        errors.append(f"Node {nid!r} params must be a JSON object")
        return
    rules = PARAM_CONSTRAINTS.get(ntype, {})
    for pk, pv in params.items():
        if isinstance(pv, float) and not math.isfinite(pv):
            errors.append(f"Node {nid!r} param {pk!r} is non-finite")
            continue
        spec = rules.get(pk)
        if spec is None:
            continue
        if pv is None:
            if pk not in _NULLABLE_PARAMS:
                errors.append(f"Node {nid!r} param {pk!r} cannot be null")
            continue
        kind = spec[0]
        if kind == "bool":
            if not isinstance(pv, bool):
                errors.append(f"Node {nid!r} param {pk!r} must be a boolean")
        elif kind == "str":
            if not isinstance(pv, str):
                errors.append(f"Node {nid!r} param {pk!r} must be a string")
        elif kind == "int":
            is_int_like = (not isinstance(pv, bool)) and (
                isinstance(pv, int) or (isinstance(pv, float) and math.isfinite(pv) and pv.is_integer())
            )
            if not is_int_like or not (spec[1] <= int(pv) <= spec[2]):
                errors.append(f"Node {nid!r} param {pk!r}={pv!r} must be an integer in [{spec[1]}, {spec[2]}]")
        elif kind == "float":
            if isinstance(pv, bool) or not isinstance(pv, (int, float)) or not math.isfinite(float(pv)) or not (spec[1] <= float(pv) <= spec[2]):
                errors.append(f"Node {nid!r} param {pk!r}={pv!r} must be a finite number in [{spec[1]}, {spec[2]}]")
        elif kind == "enum":
            if not isinstance(pv, str) or (pv not in spec[1] and pv.upper() not in spec[1]):
                errors.append(f"Node {nid!r} param {pk!r}={pv!r} not in {tuple(spec[1])}")
        elif kind == "vec3":
            if (not isinstance(pv, (list, tuple)) or len(pv) != 3
                    or any(isinstance(c, bool) or not isinstance(c, (int, float)) or not math.isfinite(float(c)) or not (spec[1] <= float(c) <= spec[2]) for c in pv)):
                errors.append(f"Node {nid!r} param {pk!r} must be a finite 3-vector in [{spec[1]}, {spec[2]}]")
        elif kind == "list":
            if not isinstance(pv, list):
                errors.append(f"Node {nid!r} param {pk!r} must be a list")


def _norm_node(raw):
    ntype = str(raw.get("type") or "").upper()
    cat = NODE_CATALOG.get(ntype)
    if cat is None:
        raise ValueError(f"Unknown pipeline node type {ntype!r}")
    nid = str(raw.get("id") or "").strip()
    if not nid:
        raise ValueError(f"Pipeline node of type {ntype!r} is missing non-empty 'id'")
    params = copy.deepcopy(cat["defaults"])
    if isinstance(raw.get("params"), dict):
        params.update(raw["params"])
    _coerce_node_params(ntype, params)
    pos = raw.get("position")
    if isinstance(pos, (list, tuple)) and len(pos) >= 2:
        pos_out = [round(float(pos[0]), 1), round(float(pos[1]), 1)]
    else:
        pos_out = None
    out = {
        "id": nid, "type": ntype, "label": str(raw.get("label") or cat["label"]),
        "params": params, "muted": bool(raw.get("muted", False)),
    }
    if pos_out is not None: out["position"] = pos_out
    if raw.get("origin"): out["origin"] = str(raw["origin"])
    return out


def _norm_link(raw):
    fn = str(raw.get("from_node") or "").strip()
    fs = str(raw.get("from_socket") or "").strip()
    tn = str(raw.get("to_node") or "").strip()
    ts = str(raw.get("to_socket") or "").strip()
    if not (fn and fs and tn and ts):
        raise ValueError("Pipeline link requires non-empty from_node, from_socket, to_node, to_socket")
    return {"from_node": fn, "from_socket": fs, "to_node": tn, "to_socket": ts}


def default_pipeline_ir(scene=None):
    """Build a canonical empty or scene-derived Pipeline Graph IR (schema_version=1)."""
    ir = {
        "schema_version": PIPELINE_SCHEMA_VERSION, "graph_id": f"sim_{uuid.uuid4().hex[:10]}", "revision": 1,
        "nodes": [_norm_node({"id": "solve_ipc", "type": "COUPLED_IPC_SOLVE"}), _norm_node({"id": "qa_gate", "type": "QUALITY_CHECK"})],
        "links": [{"from_node": "solve_ipc", "from_socket": "result", "to_node": "qa_gate", "to_socket": "result"}],
    }
    return sync_ir_from_scene(scene, base_ir=ir) if scene is not None else ir


def read_scene_pipeline_ir(scene):
    """Read persisted ``scene['angelo_sim_pipeline_v1']`` if valid, else return None."""
    if scene is None or PIPELINE_PROP not in scene:
        return None
    try:
        data = json.loads(str(scene[PIPELINE_PROP]))
        if isinstance(data, dict) and int(data.get("schema_version", 0)) == PIPELINE_SCHEMA_VERSION:
            return data
    except (ValueError, TypeError):
        pass
    return None


def write_scene_pipeline_ir(scene, ir):
    """Persist canonical IR JSON onto ``scene['angelo_sim_pipeline_v1']``."""
    raw = json.dumps(ir, sort_keys=True)
    if scene is not None:
        scene[PIPELINE_PROP] = raw
    return raw


def validate_pipeline_ir(ir, scene=None):
    """Validate Graph IR schema, typed sockets, cycles, Finished View downstream invariant, recipe AST & scene refs."""
    errors, warnings = [], []
    if not isinstance(ir, dict):
        return {"valid": False, "errors": ["Pipeline IR must be a JSON object"], "warnings": []}
    if int(ir.get("schema_version", 0)) != PIPELINE_SCHEMA_VERSION:
        errors.append(f"Unsupported schema_version {ir.get('schema_version')!r}; expected {PIPELINE_SCHEMA_VERSION}")
    nodes = ir.get("nodes")
    links = ir.get("links")
    if not isinstance(nodes, list) or not isinstance(links, list):
        return {"valid": False, "errors": errors + ["Pipeline IR requires 'nodes' and 'links' lists"], "warnings": []}

    node_map = {}
    for idx, raw_n in enumerate(nodes):
        if not isinstance(raw_n, dict):
            errors.append(f"Node #{idx} is not an object")
            continue
        nid = str(raw_n.get("id") or "").strip()
        ntype = str(raw_n.get("type") or "").upper()
        if not nid:
            errors.append(f"Node #{idx} missing id")
            continue
        if nid in node_map:
            errors.append(f"Duplicate node id {nid!r}")
            continue
        if ntype not in NODE_CATALOG:
            errors.append(f"Node {nid!r} has unknown type {ntype!r}")
            continue
        node_map[nid] = raw_n
        params = raw_n.get("params") if raw_n.get("params") is not None else {}
        _validate_node_params(nid, ntype, params, errors)
        if not isinstance(params, dict):
            continue
        if scene is not None and ntype in ("GARMENT_INPUT", "BODY_COLLIDER", "HAIR_GROOM"):
            oname = str(params.get("object") or "").strip()
            if oname and scene.objects.get(oname) is None:
                warnings.append(f"Node {nid!r} references missing scene object {oname!r}")
        if ntype == "FIELD_EXPR":
            expr_nodes = params.get("nodes") if isinstance(params.get("nodes"), list) else params.get("recipe_nodes")
            if expr_nodes:
                out_nid = str(params.get("output_node") or (expr_nodes[-1].get("id") if isinstance(expr_nodes[-1], dict) else "") or "").strip()
                binding = {
                    "parameter": str(params.get("parameter") or "wind_speed"),
                    "output_node": out_nid,
                    "nodes": expr_nodes,
                }
                try:
                    compile_physics_recipe({"enabled": True, "recipes": [binding]})
                except (RecipeValidationError, ValueError, TypeError) as exc:
                    errors.append(f"Node {nid!r} FIELD_EXPR invalid: {exc}")
            elif str(params.get("curve_preset") or "STEADY").upper() != "STEADY":
                binding = build_curve_recipe_binding(params.get("curve_preset"), parameter=str(params.get("parameter") or "wind_speed"))
                if binding is None:
                    errors.append(f"Node {nid!r} FIELD_EXPR unknown curve_preset {params.get('curve_preset')!r}")
                else:
                    try:
                        compile_physics_recipe({"enabled": True, "recipes": [binding]})
                    except (RecipeValidationError, ValueError, TypeError) as exc:
                        errors.append(f"Node {nid!r} FIELD_EXPR curve invalid: {exc}")

    # Validate links, typed socket matching, single-input fan-in & build adjacency for cycle / ordering checks.
    adj = {nid: [] for nid in node_map}
    in_counts = {}
    for li, lk in enumerate(links):
        if not isinstance(lk, dict):
            errors.append(f"Link #{li} is not an object")
            continue
        fn, fs = str(lk.get("from_node") or ""), str(lk.get("from_socket") or "")
        tn, ts = str(lk.get("to_node") or ""), str(lk.get("to_socket") or "")
        if fn not in node_map or tn not in node_map:
            errors.append(f"Link #{li} references unknown node ({fn!r} -> {tn!r})")
            continue
        if fn == tn:
            errors.append(f"Link #{li} self-loop on node {fn!r}")
            continue
        out_spec = get_node_socket_spec(node_map[fn]["type"], "outputs", fs)
        in_spec = get_node_socket_spec(node_map[tn]["type"], "inputs", ts)
        if out_spec is None:
            errors.append(f"Link #{li}: unknown output socket {fs!r} on {fn!r} ({node_map[fn]['type']})")
            continue
        if in_spec is None:
            errors.append(f"Link #{li}: unknown input socket {ts!r} on {tn!r} ({node_map[tn]['type']})")
            continue
        if out_spec["type"] != in_spec["type"]:
            errors.append(f"Link #{li}: socket type mismatch {fn}.{fs} ({out_spec['type']}) -> {tn}.{ts} ({in_spec['type']})")
            continue
        in_counts[(tn, ts)] = in_counts.get((tn, ts), 0) + 1
        if in_counts[(tn, ts)] > 1 and not in_spec.get("multi", False):
            errors.append(f"Link #{li}: single-input socket {tn}.{ts} has multiple incoming links")
        adj[fn].append(tn)

    # Full-graph 3-color cycle detection.
    color = {nid: 0 for nid in node_map}
    def _dfs_cycle(u):
        color[u] = 1
        for v in adj[u]:
            if color[v] == 1:
                errors.append(f"Cycle detected involving {u!r} -> {v!r}")
                return True
            if color[v] == 0 and _dfs_cycle(v):
                return True
        color[u] = 2
        return False
    for nid in sorted(node_map.keys()):
        if color[nid] == 0:
            _dfs_cycle(nid)

    # Structural invariant: FINISHED_VIEW MUST NEVER feed upstream into COUPLED_IPC_SOLVE or ADAPTIVE_REFINE!
    for nid, nd in node_map.items():
        if str(nd["type"]).upper() != "FINISHED_VIEW":
            continue
        seen_d, stack = set(), list(adj.get(nid, ()))
        while stack:
            cur = stack.pop()
            if cur in seen_d:
                continue
            seen_d.add(cur)
            if str(node_map[cur]["type"]).upper() in UPSTREAM_SOLVER_TYPES:
                errors.append(f"Structural violation: FINISHED_VIEW ({nid!r}) cannot feed upstream into {cur!r} ({node_map[cur]['type']})")
            stack.extend(adj.get(cur, ()))

    return {"valid": len(errors) == 0, "errors": errors, "warnings": warnings, "node_count": len(node_map), "link_count": len(links)}


def compute_pipeline_digest(ir):
    """Return canonical graph SHA-256 + per-node upstream dependency digests for exact dirty-node invalidation."""
    nodes = sorted((ir.get("nodes") or ()), key=lambda n: str(n.get("id", "")))
    links = sorted(
        (ir.get("links") or ()),
        key=lambda l: (str(l.get("from_node", "")), str(l.get("from_socket", "")), str(l.get("to_node", "")), str(l.get("to_socket", ""))),
    )
    node_map = {str(n["id"]): n for n in nodes if isinstance(n, dict) and n.get("id")}
    in_edges = {nid: [] for nid in node_map}
    for lk in links:
        tn = str(lk.get("to_node") or "")
        if tn in in_edges and str(lk.get("from_node") or "") in node_map:
            in_edges[tn].append((str(lk["from_node"]), str(lk["from_socket"]), str(lk["to_socket"])))

    memo = {}
    def _ndig(nid, stack=()):
        if nid in memo:
            return memo[nid]
        if nid in stack:
            return "CYCLE"
        nd = node_map[nid]
        up = [(fn, fs, ts, _ndig(fn, stack + (nid,))) for fn, fs, ts in sorted(in_edges[nid])]
        payload = {"id": nid, "type": nd.get("type"), "muted": bool(nd.get("muted", False)), "params": nd.get("params") or {}, "inputs": up}
        dig = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:16]
        memo[nid] = dig
        return dig

    per_node = {nid: _ndig(nid) for nid in sorted(node_map.keys())}
    whole = hashlib.sha256(json.dumps({"v": ir.get("schema_version", 1), "nodes": per_node}, sort_keys=True).encode("utf-8")).hexdigest()[:24]
    return {"graph_digest": whole, "node_digests": per_node}


def diff_pipeline_digests(prev_node_digests, cur_node_digests):
    prev = prev_node_digests or {}
    cur = cur_node_digests or {}
    dirty = sorted(nid for nid, dig in cur.items() if prev.get(nid) != dig)
    removed = sorted(nid for nid in prev if nid not in cur)
    clean = sorted(nid for nid, dig in cur.items() if prev.get(nid) == dig)
    return {"dirty_nodes": dirty, "clean_nodes": clean, "removed_nodes": removed}


def patch_pipeline_ir(ir, patch):
    """Apply an atomic, revision-checked transactional patch to Pipeline IR (rolls back on validation error)."""
    if not isinstance(patch, dict):
        raise ValueError("pipeline_patch must be a JSON object")
    cur_rev = int(ir.get("revision", 1))
    exp_rev = patch.get("expected_revision")
    if exp_rev is not None and int(exp_rev) != cur_rev:
        raise ValueError(f"Revision conflict: expected_revision={exp_rev}, current revision={cur_rev}")

    cand = copy.deepcopy(ir)
    nodes_by_id = {str(n["id"]): n for n in (cand.get("nodes") or ()) if isinstance(n, dict) and n.get("id")}
    links = list(cand.get("links") or ())

    for rem_id in (patch.get("remove_nodes") or ()):
        rid = str(rem_id)
        nodes_by_id.pop(rid, None)
        links = [lk for lk in links if str(lk.get("from_node")) != rid and str(lk.get("to_node")) != rid]

    for raw_n in (patch.get("add_nodes") or ()):
        nn = _norm_node(raw_n)
        if nn["id"] in nodes_by_id:
            raise ValueError(f"Cannot add duplicate node {nn['id']!r}; use update_nodes or set_params")
        nodes_by_id[nn["id"]] = nn

    for raw_u in (patch.get("update_nodes") or ()):
        uid = str(raw_u.get("id") or "")
        if uid not in nodes_by_id:
            raise ValueError(f"Cannot update missing node {uid!r}")
        if isinstance(raw_u.get("params"), dict):
            nodes_by_id[uid].setdefault("params", {}).update(raw_u["params"])
            _coerce_node_params(nodes_by_id[uid].get("type"), nodes_by_id[uid]["params"])
        if raw_u.get("label") is not None:
            nodes_by_id[uid]["label"] = str(raw_u["label"])
        if raw_u.get("muted") is not None:
            nodes_by_id[uid]["muted"] = bool(raw_u["muted"])
        if isinstance(raw_u.get("position"), (list, tuple)) and len(raw_u["position"]) >= 2:
            nodes_by_id[uid]["position"] = [round(float(raw_u["position"][0]), 1), round(float(raw_u["position"][1]), 1)]

    for nid, pdict in (patch.get("set_params") or {}).items():
        if str(nid) not in nodes_by_id or not isinstance(pdict, dict):
            raise ValueError(f"set_params target {nid!r} invalid or missing")
        nodes_by_id[str(nid)].setdefault("params", {}).update(pdict)
        _coerce_node_params(nodes_by_id[str(nid)].get("type"), nodes_by_id[str(nid)]["params"])

    for rlk in (patch.get("remove_links") or ()):
        nl = _norm_link(rlk)
        links = [lk for lk in links if not (
            lk.get("from_node") == nl["from_node"] and lk.get("from_socket") == nl["from_socket"]
            and lk.get("to_node") == nl["to_node"] and lk.get("to_socket") == nl["to_socket"]
        )]

    existing_lk = {(lk["from_node"], lk["from_socket"], lk["to_node"], lk["to_socket"]) for lk in links}
    for alk in (patch.get("add_links") or ()):
        nl = _norm_link(alk)
        k = (nl["from_node"], nl["from_socket"], nl["to_node"], nl["to_socket"])
        if k not in existing_lk:
            existing_lk.add(k)
            links.append(nl)

    cand["nodes"] = list(nodes_by_id.values())
    cand["links"] = links
    cand["revision"] = cur_rev + 1
    val = validate_pipeline_ir(cand)
    if not val["valid"]:
        raise ValueError("Patched pipeline invalid: " + "; ".join(val["errors"]))
    return cand


def plan_simulation(ir, scene=None):
    """Dry-run cost, memory, step, dirty-node & blocker estimator (strictly read-only, zero side effects)."""
    val = validate_pipeline_ir(ir, scene=scene)
    dig = compute_pipeline_digest(ir)
    nodes = ir.get("nodes") or ()
    total_garment_tris, frames, refine_passes, refine_mult = 0, 16, 1, 1.0
    air_voxels, air_ram_mb = 0, 0.0
    for nd in nodes:
        if nd.get("muted"):
            continue
        nt, pr = str(nd.get("type", "")).upper(), nd.get("params") or {}
        if nt == "GARMENT_INPUT":
            o = scene.objects.get(str(pr.get("object") or "")) if scene is not None else None
            if o is not None and getattr(o, "type", "") == "MESH" and o.data is not None:
                total_garment_tris += max(len(o.data.polygons), sum(max(1, len(p.vertices) - 2) for p in o.data.polygons))
            else:
                total_garment_tris += 2000
        elif nt == "COUPLED_IPC_SOLVE":
            try: frames = max(1, int(pr.get("frames", 24)))
            except (ValueError, TypeError): frames = 24
        elif nt == "ADAPTIVE_REFINE":
            try: refine_passes = max(1, int(pr.get("passes", 2)))
            except (ValueError, TypeError): refine_passes = 2
            try: refine_mult = max(1.0, float(pr.get("max_increase", 2.5)))
            except (ValueError, TypeError): refine_mult = 2.5
        elif nt == "AIR_DOMAIN" and bool(pr.get("enabled", True)):
            try: dx = max(0.015, float(pr.get("cell_size_m", 0.06)))
            except (ValueError, TypeError): dx = 0.06
            n_side = min(96, max(16, int(round(2.4 / dx))))
            air_voxels += n_side * n_side * n_side
            air_ram_mb += (n_side ** 3) * 32.0 / (1024.0 * 1024.0)

    peak_tris = int(round(total_garment_tris * refine_mult))
    est_ram_mb = round(air_ram_mb + (peak_tris * 0.0025 * max(1, frames)), 2)
    est_ms = round((peak_tris * 0.03 + air_voxels * 0.0004) * frames * refine_passes, 1)
    prev_res = read_results_store(scene)
    last_digs = prev_res[-1].get("node_digests") if prev_res else {}
    dirty = diff_pipeline_digests(last_digs, dig["node_digests"])
    return {
        "valid": val["valid"],
        "blockers": list(val["errors"]),
        "warnings": list(val["warnings"]),
        "graph_digest": dig["graph_digest"],
        "estimated_frames": frames,
        "estimated_passes": refine_passes,
        "estimated_initial_tris": total_garment_tris,
        "estimated_peak_tris": peak_tris,
        "estimated_airflow_voxels": air_voxels,
        "estimated_memory_mb": est_ram_mb,
        "estimated_wall_ms": est_ms,
        "dirty_nodes": dirty["dirty_nodes"],
        "clean_nodes": dirty["clean_nodes"],
    }


def read_results_store(scene):
    if scene is None or RESULTS_PROP not in scene:
        return []
    try:
        data = json.loads(str(scene[RESULTS_PROP]))
        return data if isinstance(data, list) else []
    except (ValueError, TypeError):
        return []


def record_simulation_result(scene, ir, metrics, *, solve_id=None):
    """Append a certified simulation solve record with restorable pipeline snapshot onto ``scene['angelo_sim_results_v1']``."""
    dig = compute_pipeline_digest(ir)
    sid = str(solve_id or f"solve_{uuid.uuid4().hex[:8]}")
    from .scene_sync import _current_doc_path_safe
    rec = {
        "solve_id": sid,
        "timestamp": round(time.time(), 3),
        "doc_path": _current_doc_path_safe(),
        "revision": int(ir.get("revision", 1)),
        "pipeline_digest": dig["graph_digest"],
        "node_digests": dig["node_digests"],
        "metrics": dict(metrics or {}),
        "pipeline_snapshot": copy.deepcopy(ir),
    }
    store = read_results_store(scene)
    store.append(rec)
    store = store[-MAX_STORED_RESULTS:]
    raw = json.dumps(store, sort_keys=True)
    if scene is not None:
        scene[RESULTS_PROP] = raw
    return rec, raw


def compare_results(res_a, res_b):
    """Compare two recorded SimulationResult records (metrics deltas + changed pipeline nodes)."""
    ma, mb = res_a.get("metrics") or {}, res_b.get("metrics") or {}
    metric_keys = sorted(set(ma.keys()) | set(mb.keys()))
    deltas = {}
    for k in metric_keys:
        va, vb = ma.get(k), mb.get(k)
        if isinstance(va, (int, float)) and isinstance(vb, (int, float)) and not isinstance(va, bool) and not isinstance(vb, bool):
            deltas[k] = {"a": va, "b": vb, "delta": round(float(vb) - float(va), 6)}
        elif va != vb:
            deltas[k] = {"a": va, "b": vb}
    ndiff = diff_pipeline_digests(res_a.get("node_digests"), res_b.get("node_digests"))
    return {
        "result_a": res_a.get("solve_id"),
        "result_b": res_b.get("solve_id"),
        "digest_same": (res_a.get("pipeline_digest") == res_b.get("pipeline_digest")),
        "changed_nodes": ndiff["dirty_nodes"],
        "removed_nodes": ndiff["removed_nodes"],
        "metric_deltas": deltas,
    }
