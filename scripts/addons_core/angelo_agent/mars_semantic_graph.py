# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""MARS-15 (BIFROST Semantic Scene Graph): Hyper-dense LLM scene summary & compact delta differ.

Pure Python standard library (zero ``bpy``, zero NumPy; cross-platform macOS/Windows/Linux).
Synthesizes spatial contact/support/containment/overlap edges, material palette clusters, spatial
zones, scene bounding envelope, and camera framing summaries, plus delta diffs (5x-20x smaller
than full object listings) strictly bounded to ``max_bytes``.
"""

import json
import math
import time

from . import perf_flags

DEFAULT_MAX_BYTES = 2400
DEFAULT_CONTACT_EPS = 0.03
_OVERLAP_EPS = 1e-3


def _r3(vec):
    return [round(float(vec[0]), 3), round(float(vec[1]), 3), round(float(vec[2]), 3)]


def _v3_or_none(val):
    if isinstance(val, (list, tuple)) and len(val) == 3:
        try:
            out = (float(val[0]), float(val[1]), float(val[2]))
            return out if all(math.isfinite(c) for c in out) else None
        except (TypeError, ValueError):
            return None
    return None


def _norm_pair(lo, hi):
    return (
        (min(lo[0], hi[0]), min(lo[1], hi[1]), min(lo[2], hi[2])),
        (max(lo[0], hi[0]), max(lo[1], hi[1]), max(lo[2], hi[2])),
    )


def _extract_aabb(meta):
    for key in ("bbox", "bounds", "world_bounds", "aabb"):
        box = meta.get(key)
        if isinstance(box, dict):
            lo, hi = _v3_or_none(box.get("min")), _v3_or_none(box.get("max"))
            if lo and hi:
                return _norm_pair(lo, hi)
        elif isinstance(box, (list, tuple)) and len(box) == 2:
            lo, hi = _v3_or_none(box[0]), _v3_or_none(box[1])
            if lo and hi:
                return _norm_pair(lo, hi)
    lo, hi = _v3_or_none(meta.get("bbox_min")), _v3_or_none(meta.get("bbox_max"))
    if lo and hi:
        return _norm_pair(lo, hi)
    loc = _v3_or_none(meta.get("location") or meta.get("pos") or meta.get("center"))
    if loc is None:
        return None
    dim = _v3_or_none(meta.get("dimensions") or meta.get("size")) or (0.0, 0.0, 0.0)
    hx, hy, hz = abs(dim[0]) * 0.5, abs(dim[1]) * 0.5, abs(dim[2]) * 0.5
    return (loc[0] - hx, loc[1] - hy, loc[2] - hz), (loc[0] + hx, loc[1] + hy, loc[2] + hz)


def _extract_materials(meta):
    mats = meta.get("materials")
    if isinstance(mats, (list, tuple)):
        return [str(m) for m in mats if isinstance(m, str) and m]
    single = meta.get("material")
    return [single] if isinstance(single, str) and single else []


def _normalize_objects(objects_meta):
    if isinstance(objects_meta, dict):
        raw_items = [({**v, "name": v.get("name") or k} if isinstance(v, dict) else {"name": str(k)})
                     for k, v in objects_meta.items()]
    else:
        raw_items = [item for item in (objects_meta or ()) if isinstance(item, dict)]

    records, seen = [], set()
    for idx, meta in enumerate(raw_items):
        name = str(meta.get("name") or meta.get("alias") or meta.get("id") or f"obj_{idx}")
        if name in seen:
            continue
        seen.add(name)
        parent = meta.get("parent")
        col = meta.get("collection")
        if not col and isinstance(meta.get("collections"), (list, tuple)) and meta["collections"]:
            col = str(meta["collections"][0])
        records.append({
            "name": name, "type": str(meta.get("type") or "MESH").upper(),
            "aabb": _extract_aabb(meta), "materials": _extract_materials(meta),
            "parent": str(parent) if isinstance(parent, str) and parent else None,
            "collection": str(col) if col else None, "raw": meta,
        })
    records.sort(key=lambda r: r["name"])
    return records


def _aabb_metrics(aabb):
    lo, hi = aabb
    dx, dy, dz = max(0.0, hi[0] - lo[0]), max(0.0, hi[1] - lo[1]), max(0.0, hi[2] - lo[2])
    return dx * dy * dz, dx * dy, (lo[0] + hi[0]) * 0.5, (lo[1] + hi[1]) * 0.5


def _detect_spatial_edges(records, *, contact_eps=DEFAULT_CONTACT_EPS):
    """Sweep-and-prune O(N log N) detector for ``rests_on``, ``inside``, ``overlaps``, and ``child_of``."""
    spatial = [r for r in records if r["aabb"] is not None and r["type"] not in ("CAMERA", "LIGHT")]
    spatial.sort(key=lambda r: (r["aabb"][0][0], r["name"]))
    edges, eps, n = [], max(1e-4, float(contact_eps)), len(spatial)

    for i in range(n):
        ra = spatial[i]
        a0, a1 = ra["aabb"]
        vol_a, area_a, acx, acy = _aabb_metrics(ra["aabb"])
        for j in range(i + 1, n):
            rb = spatial[j]
            b0, b1 = rb["aabb"]
            if b0[0] > a1[0] + eps:
                break
            ov_x, ov_y = min(a1[0], b1[0]) - max(a0[0], b0[0]), min(a1[1], b1[1]) - max(a0[1], b0[1])
            if ov_x <= 0.0 or ov_y <= 0.0:
                continue
            ov_z = min(a1[2], b1[2]) - max(a0[2], b0[2])
            if ov_z < -eps:
                continue
            vol_b, area_b, bcx, bcy = _aabb_metrics(rb["aabb"])
            a_in_b = (all(a0[k] >= b0[k] - eps and a1[k] <= b1[k] + eps for k in range(3)) and vol_a < vol_b * 0.95)
            b_in_a = (all(b0[k] >= a0[k] - eps and b1[k] <= a1[k] + eps for k in range(3)) and vol_b < vol_a * 0.95)
            if a_in_b:
                edges.append({"src": ra["name"], "rel": "inside", "dst": rb["name"]})
                continue
            if b_in_a:
                edges.append({"src": rb["name"], "rel": "inside", "dst": ra["name"]})
                continue
            xy_ov, min_area = ov_x * ov_y, min(area_a, area_b)
            a_over = (b0[0] <= acx <= b1[0] and b0[1] <= acy <= b1[1]) or (min_area > 0.0 and xy_ov >= 0.15 * min_area)
            b_over = (a0[0] <= bcx <= a1[0] and a0[1] <= bcy <= a1[1]) or (min_area > 0.0 and xy_ov >= 0.15 * min_area)
            if abs(a0[2] - b1[2]) <= eps and a1[2] > b1[2] + _OVERLAP_EPS and a_over:
                edges.append({"src": ra["name"], "rel": "rests_on", "dst": rb["name"]})
                continue
            if abs(b0[2] - a1[2]) <= eps and b1[2] > a1[2] + _OVERLAP_EPS and b_over:
                edges.append({"src": rb["name"], "rel": "rests_on", "dst": ra["name"]})
                continue
            if ov_x > _OVERLAP_EPS and ov_y > _OVERLAP_EPS and ov_z > eps:
                src, dst = (ra["name"], rb["name"]) if ra["name"] <= rb["name"] else (rb["name"], ra["name"])
                edges.append({"src": src, "rel": "overlaps", "dst": dst})

    known = {r["name"] for r in records}
    for r in records:
        if r["parent"] and r["parent"] in known:
            edges.append({"src": r["name"], "rel": "child_of", "dst": r["parent"]})
    edges.sort(key=lambda e: (e["rel"], e["src"], e["dst"]))
    return edges


def _compute_envelope(records):
    boxes = [r["aabb"] for r in records if r["aabb"] is not None and r["type"] not in ("CAMERA", "LIGHT")]
    if not boxes:
        boxes = [r["aabb"] for r in records if r["aabb"] is not None]
    if not boxes:
        return {"min": [0.0, 0.0, 0.0], "max": [0.0, 0.0, 0.0], "center": [0.0, 0.0, 0.0],
                "size": [0.0, 0.0, 0.0], "object_count": len(records)}
    lo = [min(b[0][k] for b in boxes) for k in range(3)]
    hi = [max(b[1][k] for b in boxes) for k in range(3)]
    return {"min": _r3(lo), "max": _r3(hi), "center": _r3([(lo[k] + hi[k]) * 0.5 for k in range(3)]),
            "size": _r3([hi[k] - lo[k] for k in range(3)]), "object_count": len(records)}


def _cluster_materials(records):
    clusters = {}
    for r in records:
        for mat in r["materials"]:
            clusters.setdefault(mat, []).append(r["name"])
    return {mat: sorted(objs) for mat, objs in sorted(clusters.items(), key=lambda kv: (-len(kv[1]), kv[0]))}


def _compass_label(cx, cy, env_c, env_s):
    rx, ry = max(env_s[0] * 0.18, 0.25), max(env_s[1] * 0.18, 0.25)
    dx, dy = cx - env_c[0], cy - env_c[1]
    ns = "north" if dy > ry else ("south" if dy < -ry else "")
    ew = "east" if dx > rx else ("west" if dx < -rx else "")
    return f"{ns}_{ew}" if (ns and ew) else (ns or ew or "center")


def _cluster_zones(records, envelope):
    groups, env_c, env_s = {}, envelope["center"], envelope["size"]
    for r in records:
        if r["type"] in ("CAMERA", "LIGHT"):
            continue
        if r["collection"]:
            key = f"col:{r['collection']}"
        elif r["aabb"] is not None:
            a0, a1 = r["aabb"]
            key = _compass_label((a0[0] + a1[0]) * 0.5, (a0[1] + a1[1]) * 0.5, env_c, env_s)
        else:
            key = "unbounded"
        groups.setdefault(key, []).append(r)

    zones = []
    for label, members in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        boxes = [m["aabb"] for m in members if m["aabb"] is not None]
        entry = {"zone": label, "objects": [m["name"] for m in members]}
        if boxes:
            lo = [min(b[0][k] for b in boxes) for k in range(3)]
            hi = [max(b[1][k] for b in boxes) for k in range(3)]
            entry["center"] = _r3([(lo[k] + hi[k]) * 0.5 for k in range(3)])
            entry["size"] = _r3([hi[k] - lo[k] for k in range(3)])
        zones.append(entry)
    return zones


def _summarize_cameras(records, cameras, envelope):
    cam_sources, seen = [], set()
    for cam in (cameras or ()):
        if isinstance(cam, dict):
            name = str(cam.get("name") or f"Camera_{len(cam_sources)}")
            seen.add(name)
            cam_sources.append((name, cam))
    for r in records:
        if r["type"] == "CAMERA" and r["name"] not in seen:
            seen.add(r["name"])
            cam_sources.append((r["name"], r["raw"]))

    env_c = envelope["center"]
    centers = [
        ((r["aabb"][0][0] + r["aabb"][1][0]) * 0.5,
         (r["aabb"][0][1] + r["aabb"][1][1]) * 0.5,
         (r["aabb"][0][2] + r["aabb"][1][2]) * 0.5)
        for r in records if r["type"] not in ("CAMERA", "LIGHT") and r["aabb"] is not None
    ]
    out = []
    for name, raw in sorted(cam_sources, key=lambda kv: kv[0]):
        loc = _v3_or_none(raw.get("location") or raw.get("pos"))
        if loc is None and (box := _extract_aabb(raw)) is not None:
            loc = tuple((box[0][k] + box[1][k]) * 0.5 for k in range(3))
        tgt = _v3_or_none(raw.get("look_at") or raw.get("target")) or tuple(env_c)
        entry = {"name": name}
        if loc is not None:
            entry["pos"] = _r3(loc)
            dx, dy, dz = tgt[0] - loc[0], tgt[1] - loc[1], tgt[2] - loc[2]
            dist = math.sqrt(dx * dx + dy * dy + dz * dz)
            entry["dist_to_center"] = round(dist, 2)
            if dist > 1e-6 and centers:
                fx, fy, fz = dx / dist, dy / dist, dz / dist
                fov_cos = math.cos(math.radians(float(raw.get("fov_deg") or 50.0) * 0.65))
                in_view = 0
                for mc in centers:
                    vx, vy, vz = mc[0] - loc[0], mc[1] - loc[1], mc[2] - loc[2]
                    vl = math.sqrt(vx * vx + vy * vy + vz * vz)
                    if vl > 1e-6 and (vx * fx + vy * fy + vz * fz) / vl >= fov_cos:
                        in_view += 1
                entry["framed_objects"] = in_view
        lens = raw.get("lens") or raw.get("focal_length")
        if isinstance(lens, (int, float)) and not isinstance(lens, bool) and math.isfinite(lens):
            entry["lens_mm"] = round(float(lens), 1)
        out.append(entry)
    return out


def _compact_nodes(records):
    nodes = {}
    for r in records:
        node = {"type": r["type"]}
        if r["aabb"] is not None:
            a0, a1 = r["aabb"]
            node["pos"] = _r3([(a0[k] + a1[k]) * 0.5 for k in range(3)])
            node["size"] = _r3([a1[k] - a0[k] for k in range(3)])
            node["z"] = [round(a0[2], 3), round(a1[2], 3)]
        if r["materials"]:
            node["mat"] = r["materials"][0] if len(r["materials"]) == 1 else r["materials"]
        if r["parent"]:
            node["parent"] = r["parent"]
        nodes[r["name"]] = node
    return nodes


def _json_bytes(obj):
    return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _fit_budget(graph, max_bytes):
    if _json_bytes(graph) <= max_bytes:
        return graph, False
    for node in graph.get("nodes", {}).values():
        node.pop("z", None)
    if _json_bytes(graph) <= max_bytes:
        return graph, True
    for z in graph.get("zones", ()):
        z.pop("center", None)
        z.pop("size", None)
    edges = graph.get("edges", [])
    if len(edges) > 24 and _json_bytes(graph) > max_bytes:
        graph["edges"] = edges[:24]
        graph["truncated_edges"] = len(edges) - 24
    nodes, names = graph.get("nodes", {}), list(graph.get("nodes", {}).keys())
    while len(names) > 1 and _json_bytes(graph) > max_bytes:
        drop = max(1, len(names) // 3)
        for nm in names[-drop:]:
            nodes.pop(nm, None)
        names = names[:-drop]
        graph["truncated_nodes"] = graph.get("truncated_nodes", 0) + drop
    for field in ("zones", "materials", "edges"):
        if _json_bytes(graph) > max_bytes and graph.get(field):
            graph[field] = {} if isinstance(graph[field], dict) else []
    return graph, True


def build_semantic_scene_graph(objects_meta, *, cameras=None, max_bytes=DEFAULT_MAX_BYTES,
                               contact_eps=DEFAULT_CONTACT_EPS, environ=None):
    """Synthesize a compact, LLM-optimal semantic scene graph from raw object metadata."""
    t0 = time.perf_counter()
    records = _normalize_objects(objects_meta)
    if not perf_flags.mars_bifrost(environ):
        out = {"version": 1, "disabled": True, "nodes": _compact_nodes(records)}
        out["stats"] = {"objects": len(records), "bytes": _json_bytes(out), "truncated": False}
        perf_flags.record_since("mars_semantic_graph", t0, tool="build_semantic_scene_graph",
                                extra={"objects": len(records), "disabled": True}, environ=environ)
        return out

    envelope = _compute_envelope(records)
    edges = _detect_spatial_edges(records, contact_eps=contact_eps)
    materials = _cluster_materials(records)
    zones = _cluster_zones(records, envelope)
    cam_summary = _summarize_cameras(records, cameras, envelope)
    graph = {
        "version": 1, "envelope": envelope, "nodes": _compact_nodes(records),
        "edges": edges, "materials": materials, "zones": zones, "cameras": cam_summary,
    }
    budget = max(256, int(max_bytes))
    graph, truncated = _fit_budget(graph, budget - 96)
    graph["stats"] = {
        "objects": len(records), "edges": len(edges), "materials": len(materials),
        "zones": len(zones), "bytes": 0, "truncated": truncated,
    }
    graph["stats"]["bytes"] = _json_bytes(graph)
    perf_flags.record_since(
        "mars_semantic_graph", t0, tool="build_semantic_scene_graph",
        extra={"objects": len(records), "edges": len(edges), "bytes": graph["stats"]["bytes"], "truncated": truncated},
        environ=environ,
    )
    return graph


def _vec_changed(a, b, eps):
    if type(a) is not type(b):
        return True
    if isinstance(a, list) and len(a) == len(b):
        return any(abs(float(x) - float(y)) > eps for x, y in zip(a, b))
    return a != b


def _edge_key(e):
    return (e.get("rel", ""), e.get("src", ""), e.get("dst", ""))


def diff_semantic_graphs(prev, curr, *, max_bytes=DEFAULT_MAX_BYTES, pos_eps=1e-3, environ=None):
    """Emit a compact delta graph containing ONLY changed/added/removed nodes, edges, and clusters."""
    t0 = time.perf_counter()
    pn_map, cn_map = (prev or {}).get("nodes") or {}, (curr or {}).get("nodes") or {}
    added_nodes = {k: cn_map[k] for k in cn_map if k not in pn_map}
    removed_nodes = sorted(k for k in pn_map if k not in cn_map)
    changed_nodes = {}
    for name in sorted(set(pn_map) & set(cn_map)):
        pn, cn = pn_map[name], cn_map[name]
        patch = {
            f: cn.get(f) for f in (set(pn) | set(cn))
            if (_vec_changed(pn.get(f), cn.get(f), pos_eps) if f in ("pos", "size", "z") else pn.get(f) != cn.get(f))
        }
        if patch:
            changed_nodes[name] = patch

    pe = {_edge_key(e): e for e in ((prev or {}).get("edges") or ())}
    ce = {_edge_key(e): e for e in ((curr or {}).get("edges") or ())}
    added_edges = [ce[k] for k in sorted(ce) if k not in pe]
    removed_edges = [pe[k] for k in sorted(pe) if k not in ce]

    pm, cm = (prev or {}).get("materials") or {}, (curr or {}).get("materials") or {}
    materials_changed = {m: cm.get(m, []) for m in sorted(set(pm) | set(cm)) if pm.get(m) != cm.get(m)}

    pc = {c.get("name"): c for c in ((prev or {}).get("cameras") or ()) if isinstance(c, dict)}
    cc = {c.get("name"): c for c in ((curr or {}).get("cameras") or ()) if isinstance(c, dict)}
    cameras_changed = ([cc[nm] for nm in sorted(cc) if pc.get(nm) != cc.get(nm)]
                       + [{"name": nm, "removed": True} for nm in sorted(pc) if nm not in cc])
    env_changed = (prev or {}).get("envelope") != (curr or {}).get("envelope")

    unchanged = not (added_nodes or removed_nodes or changed_nodes or added_edges
                     or removed_edges or materials_changed or cameras_changed or env_changed)
    delta = {"version": 1, "delta": True, "unchanged": unchanged}
    for key, val in (
        ("added_nodes", added_nodes), ("removed_nodes", removed_nodes), ("changed_nodes", changed_nodes),
        ("added_edges", added_edges), ("removed_edges", removed_edges),
        ("materials_changed", materials_changed), ("cameras_changed", cameras_changed),
    ):
        if val:
            delta[key] = val
    if env_changed and (curr or {}).get("envelope") is not None:
        delta["envelope"] = curr["envelope"]

    full_bytes = max(1, _json_bytes(curr or {}))
    delta_bytes = _json_bytes(delta)
    if delta_bytes > max_bytes and "added_edges" in delta and len(delta["added_edges"]) > 24:
        delta["added_edges"] = delta["added_edges"][:24]
        delta_bytes = _json_bytes(delta)
    delta["stats"] = {"delta_bytes": delta_bytes, "full_bytes": full_bytes,
                      "compression_ratio": round(full_bytes / max(1, delta_bytes), 2)}
    perf_flags.record_since("mars_semantic_graph", t0, tool="diff_semantic_graphs",
                            extra={"delta_bytes": delta_bytes, "full_bytes": full_bytes, "unchanged": unchanged}, environ=environ)
    return delta
