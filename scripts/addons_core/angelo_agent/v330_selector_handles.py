# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Runtime engine for Selector v2 evaluation and program-local topology result handles."""

import math

from .action_schema_types import MAX_EDGES, MAX_FACES, MAX_VERTICES
from .action_selectors import select_edges as _legacy_select_edges, select_faces as _legacy_select_faces
from .action_selectors_v2 import select_elements_v2
from .refusal_codes import RefusalError
from .v330_selector_handles_spec import (
    collect_result_set_refs, infer_operator_selector_domain, merge_selector_expect, normalize_expect_count,
)

_EXTRAS_KEY = "v330_result_sets"
_DOMAIN_LIMITS = {"VERT": MAX_VERTICES, "EDGE": MAX_EDGES, "FACE": MAX_FACES}
_PROV_ATTRS = (("__angelo_prov_v", "POINT"), ("__angelo_prov_e", "EDGE"), ("__angelo_prov_f", "FACE"))
_DOM_COUNT_IDX = {"VERT": 0, "EDGE": 1, "FACE": 2}
def obj_key(obj):
    """Stable lookup key for a staged object (session_uid int, hashable obj, or id)."""
    uid = getattr(obj, "session_uid", None)
    if isinstance(uid, int) and not isinstance(uid, bool): return uid
    try: hash(obj); return obj
    except TypeError: return id(obj)
def _mirror_key(obj):
    uid = getattr(obj, "session_uid", None)
    if isinstance(uid, int) and not isinstance(uid, bool): return f"uid:{uid}"
    name = getattr(obj, "name", None)
    return f"name:{name}" if isinstance(name, str) else f"id:{id(obj)}"

def _mesh_counts(obj):
    data = getattr(obj, "data", None)
    if data is None: return None
    vs, es, fs = getattr(data, "vertices", None), getattr(data, "edges", None), getattr(data, "polygons", None)
    return (len(vs), len(es), len(fs)) if (vs is not None and es is not None and fs is not None) else None

def current_topology_step(context, obj):
    """Return the current topology step recorded on ``context`` for ``obj`` (default 0)."""
    versions = getattr(context, "topology_versions", None)
    if not isinstance(versions, dict): return 0
    try:
        if obj in versions: return int(versions[obj])
    except TypeError: pass
    return int(versions.get(obj_key(obj), 0))

def _ensure_result_sets(context):
    rsets = getattr(context, "result_sets", None)
    if rsets is None: rsets = {}; setattr(context, "result_sets", rsets)
    return rsets

def _target_handles(context, obj):
    """Return {handle_name: entry} for all topology handles registered on ``obj`` (syncing extras)."""
    rsets, ok = _ensure_result_sets(context), obj_key(obj)
    extras, mkey = getattr(context, "extras", None), _mirror_key(obj)
    if isinstance(extras, dict):
        for handle, rec in (extras.get(_EXTRAS_KEY) or {}).get(mkey, {}).items():
            restored = {"domain": rec["domain"], "indices": tuple(int(i) for i in rec["indices"]), "topology_step": int(rec["topology_step"])}
            if isinstance(rec.get("counts"), (list, tuple)) and len(rec["counts"]) == 3:
                restored["counts"] = tuple(int(c) for c in rec["counts"])
            rsets.setdefault((ok, handle), restored)
    found = {}
    for key, entry in rsets.items():
        if isinstance(key, tuple) and len(key) == 2:
            owner, handle = key
            if owner == ok or owner is obj: found[handle] = entry
            else:
                try:
                    if owner == obj: found[handle] = entry
                except Exception: pass  # noqa: BLE001
    return found

def resolve_selector_result_sets(context, obj, selector, domain):
    """Resolve and validate every ``result_set`` handle referenced by ``selector`` (loud invalidation)."""
    refs = collect_result_set_refs(selector)
    if not refs: return {}
    handles, cur_step, cur_counts, resolved = _target_handles(context, obj), current_topology_step(context, obj), _mesh_counts(obj), {}
    for handle in refs:
        if handle not in handles:
            raise RefusalError(f"Topology result handle '{handle}' does not exist on target object (available handles: {', '.join(sorted(handles)) or 'none'})", code="VALIDATION")
        entry, rec_step = handles[handle], int(handles[handle]["topology_step"])
        if rec_step != cur_step:
            raise RefusalError(f"Topology result handle '{handle}' was invalidated by a subsequent topology edit (recorded at topology_step={rec_step}, current={cur_step}); re-select using geometric predicates or capture a handle from the latest step", code="STALE_REVISION")
        rec_counts = entry.get("counts")
        if cur_counts is not None and rec_counts is not None and tuple(rec_counts) != cur_counts:
            raise RefusalError(f"Topology result handle '{handle}' is stale: mesh element counts changed (recorded={tuple(rec_counts)}, current={cur_counts})", code="STALE_REVISION")
        if domain is not None and entry["domain"] != domain:
            raise RefusalError(f"Topology result handle '{handle}' has domain {entry['domain']}, incompatible with {domain} selector", code="VALIDATION")
        indices = tuple(entry["indices"])
        if cur_counts is not None:
            dom_len = cur_counts[_DOM_COUNT_IDX[entry["domain"]]]
            if any(i < 0 or i >= dom_len for i in indices):
                raise RefusalError(f"Topology result handle '{handle}' contains out-of-range {entry['domain']} index for mesh size {dom_len}", code="STALE_REVISION")
        resolved[handle] = indices
    return resolved

def store_result_handles(context, obj, out, slot_map, topology_step):
    """Store captured semantic geometry slots into ``context.result_sets`` and return readback summary."""
    if out is None: return {}
    rsets, ok, step, counts = _ensure_result_sets(context), obj_key(obj), int(topology_step), _mesh_counts(obj)
    extras = getattr(context, "extras", None)
    mirror = extras.setdefault(_EXTRAS_KEY, {}).setdefault(_mirror_key(obj), {}) if isinstance(extras, dict) else None

    def _bind(handle, domain, indices):
        idx_tuple = tuple(sorted({int(i) for i in indices if int(i) >= 0}))
        rec = {"domain": domain, "indices": idx_tuple, "topology_step": step, **({"counts": counts} if counts is not None else {})}
        rsets[(ok, handle)] = rec
        if mirror is not None:
            mirror[handle] = {"domain": domain, "indices": list(idx_tuple), "topology_step": step, **({"counts": list(counts)} if counts is not None else {})}
        return {"domain": domain, "count": len(idx_tuple), "topology_step": step}

    if isinstance(out, str):
        base = {"new_faces": ("FACE", ()), "new_edges": ("EDGE", ()), "new_verts": ("VERT", ()), **slot_map}
        return {f"{out}.{slot}": _bind(f"{out}.{slot}", dom, idxs) for slot, (dom, idxs) in base.items()}
    if isinstance(out, dict):
        summary = {}
        for slot, handle in out.items():
            if slot not in slot_map:
                raise RefusalError(f"Operation does not produce semantic result slot {slot!r} (available slots: {', '.join(sorted(slot_map)) or 'none'})", code="VALIDATION")
            dom, idxs = slot_map[slot]
            summary[handle] = _bind(handle, dom, idxs)
        return summary
    raise RefusalError("Invalid out specification for topology result handles", code="VALIDATION")

def check_expect_count(count, expect_count, label):
    """Verify legacy selector or index counts against top-level ``expect_count``."""
    if expect_count is None: return
    exp = normalize_expect_count(expect_count)
    ex, lo, hi = exp["exactly"], exp["min"], exp["max"]
    if (ex is not None and count != ex) or (lo is not None and count < lo) or (hi is not None and count > hi):
        raise RefusalError(f"Selection matched {count} {label}, violated expect_count {expect_count}", code="VALIDATION")

def _index_bm(bm):
    for seq in (bm.verts, bm.edges, bm.faces): seq.index_update(); seq.ensure_lookup_table()

def _eval_v2(context, obj, target, domain, params):
    sel = merge_selector_expect(params["selector"], params.get("expect_count"))
    rsets = resolve_selector_result_sets(context, obj, sel, domain)
    return select_elements_v2(target, domain, sel, result_sets=rsets, world_matrix=getattr(obj, "matrix_world", None), max_count=_DOMAIN_LIMITS[domain], obj=obj)

def select_bm_faces(context, obj, mesh, bm, params):
    """Select BMesh faces via Selector v2 (with handle resolution), face_selector, or face_indices."""
    from .action_context import _face_selection
    _index_bm(bm)
    if params.get("selector") is not None:
        matched = _eval_v2(context, obj, mesh if mesh is not None else bm, "FACE", params)
        return [bm.faces[f.index] for f in matched] if mesh is not None else list(matched)
    matched = [bm.faces[f.index] for f in _face_selection(mesh, params)]
    check_expect_count(len(matched), params.get("expect_count"), "faces")
    return matched

def select_bm_edges(context, obj, mesh, bm, params):
    """Select BMesh edges via Selector v2 (with handle resolution), edge_selector, or edge_indices."""
    from .action_context import _edge_selection
    _index_bm(bm)
    if params.get("selector") is not None:
        matched = _eval_v2(context, obj, mesh if mesh is not None else bm, "EDGE", params)
        return [bm.edges[e.index] for e in matched] if mesh is not None else list(matched)
    matched = list(_edge_selection(bm, params))
    check_expect_count(len(matched), params.get("expect_count"), "edges")
    return matched

def select_bridge_edges(context, obj, mesh, bm, params):
    """Return ``(has_explicit, target_edges)`` for edge-mode ``mesh_bridge_fill`` operations."""
    if params.get("selector") is None and params["edge_indices"] is None and params["edge_selector"] is None: return False, None
    return True, select_bm_edges(context, obj, mesh, bm, params)

def select_bridge_faces(context, obj, mesh, bm, params):
    """Return face selection for face-mode ``mesh_bridge_fill`` operations."""
    if params.get("selector") is None and params["face_indices"] is None and params["face_selector"] is None:
        matched = list(bm.faces); check_expect_count(len(matched), params.get("expect_count"), "faces"); return matched
    return select_bm_faces(context, obj, mesh, bm, params)

def select_edge_indices(context, obj, params):
    """Resolve edge indices for ``mesh_set_flow`` across Selector v2, edge_selector, and edge_indices."""
    if params.get("selector") is not None: return [int(e.index) for e in _eval_v2(context, obj, obj.data, "EDGE", params)]
    edge_indices = list(params.get("edge_indices") or ())
    if not edge_indices and params.get("edge_selector") is not None:
        import bmesh
        bm_s = bmesh.new(); bm_s.from_mesh(obj.data)
        try: edge_indices = [int(e.index) for e in _legacy_select_edges(bm_s, params["edge_selector"])]
        finally: bm_s.free()
    if edge_indices: check_expect_count(len(edge_indices), params.get("expect_count"), "edges")
    return edge_indices

def select_face_indices(context, obj, params):
    """Resolve face indices for ``mesh_smart_extrude`` across Selector v2, face_selector, and face_indices."""
    if params.get("selector") is not None: return [int(f.index) for f in _eval_v2(context, obj, obj.data, "FACE", params)]
    face_indices = list(params.get("face_indices") or ())
    if not face_indices and params.get("face_selector") is not None:
        face_indices = [int(f.index) if hasattr(f, "index") else int(f) for f in _legacy_select_faces(obj.data, params["face_selector"])]
    if face_indices: check_expect_count(len(face_indices), params.get("expect_count"), "faces")
    return face_indices

def prepare_operator_selection(context, obj, idname, params):
    """Evaluate Selector v2 on Object-mode ``obj.data`` before ``operator_run`` enters Edit mode."""
    if params.get("selector") is None: return None
    sel = merge_selector_expect(params["selector"], params.get("expect_count"))
    refs = collect_result_set_refs(sel)
    handles = _target_handles(context, obj) if refs else {}
    handle_domains = {handles[h]["domain"] for h in refs if h in handles}
    domain = infer_operator_selector_domain(idname, sel, params.get("selector_domain"), params.get("select_mode"), handle_domains=handle_domains)
    return domain, [int(el.index) for el in _eval_v2(context, obj, obj.data, domain, params)]

def apply_edit_selection(obj, domain, indices):
    """Select exact resolved ``indices`` on ``obj`` inside Edit mode."""
    import bmesh
    bm = bmesh.from_edit_mesh(obj.data)
    for seq in (bm.verts, bm.edges, bm.faces):
        seq.ensure_lookup_table()
        for el in seq: el.select = False
    seq = {"VERT": bm.verts, "EDGE": bm.edges, "FACE": bm.faces}[domain]
    for idx in indices:
        if 0 <= idx < len(seq): seq[idx].select_set(True)
    bm.select_flush_mode()
    bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)

def check_operator_legacy_expect(obj, params, domain):
    """Enforce ``expect_count`` when ``operator_run`` uses legacy selectors or indices."""
    if params.get("expect_count") is None or obj.type != "MESH": return
    dom = domain or "FACE"
    seq = {"VERT": obj.data.vertices, "EDGE": obj.data.edges, "FACE": obj.data.polygons}[dom]
    check_expect_count(sum(1 for el in seq if el.select), params["expect_count"], dom.lower() + "s")


def _vcoord(co): return (round(float(co[0]), 5), round(float(co[1]), 5), round(float(co[2]), 5))

def snapshot_bm(bm, params):
    """Capture pre-edit BMesh element sets for exact semantic output tracking."""
    return {"out": params.get("out"), "pre_v": set(bm.verts), "pre_e": set(bm.edges), "pre_f": set(bm.faces),
            "pre_boundary": {e for e in bm.edges if e.is_boundary}, "pre_v_coords": {_vcoord(v.co) for v in bm.verts}}

def _diff_bm_verts(bm, snap):
    diff_v = [v for v in bm.verts if v.is_valid and v not in snap["pre_v"]]
    if len(diff_v) == len(bm.verts) and snap["pre_v"]:
        diff_v = [v for v in bm.verts if v.is_valid and _vcoord(v.co) not in snap["pre_v_coords"]]
    return diff_v

def capture_mesh_edit(context, obj, kind, bm, snap, op_extra=None):
    """Extract semantic post-edit geometry handles from BMesh and store into ``context.result_sets``."""
    import bmesh
    _index_bm(bm)
    new_f = [f.index for f in bm.faces if f.is_valid and f not in snap["pre_f"]]
    new_e = [e.index for e in bm.edges if e.is_valid and e not in snap["pre_e"]]
    new_v = [v.index for v in _diff_bm_verts(bm, snap)]
    if kind == "mesh_extrude":
        cap = [g.index for g in (op_extra or {}).get("geom", ()) if isinstance(g, bmesh.types.BMFace) and g.is_valid]
        cap_set = set(cap)
        side = [idx for idx in new_f if idx not in cap_set]
        slots = {"cap": ("FACE", cap), "inner": ("FACE", cap), "side": ("FACE", side), "rim": ("FACE", side),
                 "new_faces": ("FACE", new_f), "new_edges": ("EDGE", new_e), "new_verts": ("VERT", new_v)}
    elif kind == "mesh_inset":
        res, in_faces = op_extra if isinstance(op_extra, tuple) else ({}, ())
        inner, rim = [f.index for f in in_faces if f.is_valid], [f.index for f in res.get("faces", ()) if f.is_valid]
        slots = {"inner": ("FACE", inner), "cap": ("FACE", inner), "rim": ("FACE", rim), "side": ("FACE", rim),
                 "new_faces": ("FACE", new_f), "new_edges": ("EDGE", new_e), "new_verts": ("VERT", new_v)}
    elif kind == "mesh_bevel":
        res = op_extra or {}
        bf, be, bv = ([x.index for x in res.get(k, ()) if x.is_valid] for k in ("faces", "edges", "verts"))
        slots = {"bevel_faces": ("FACE", bf), "new_faces": ("FACE", bf), "bevel_edges": ("EDGE", be), "new_edges": ("EDGE", be), "new_verts": ("VERT", bv)}
    elif kind == "mesh_subdivide":
        gv = [g.index for g in (op_extra or {}).get("geom", ()) if isinstance(g, bmesh.types.BMVert) and g.is_valid]
        slots = {"new_faces": ("FACE", new_f), "new_edges": ("EDGE", new_e), "new_verts": ("VERT", gv or new_v)}
    elif kind == "mesh_delete":
        b_edges = [e.index for e in bm.edges if e.is_valid and e.is_boundary and e not in snap["pre_boundary"]]
        slots = {"boundary_edges": ("EDGE", b_edges), "new_edges": ("EDGE", new_e), "new_verts": ("VERT", new_v), "new_faces": ("FACE", new_f)}
    else:
        slots = {"new_faces": ("FACE", new_f), "new_edges": ("EDGE", new_e), "new_verts": ("VERT", new_v)}
    return store_result_handles(context, obj, snap["out"], slots, current_topology_step(context, obj))

def capture_bridge_fill(context, obj, bm, snap):
    """Capture ``mesh_bridge_fill`` newly created geometry handles into ``context.result_sets``."""
    _index_bm(bm)
    slots = {"new_faces": ("FACE", [f.index for f in bm.faces if f.is_valid and f not in snap["pre_f"]]),
             "new_edges": ("EDGE", [e.index for e in bm.edges if e.is_valid and e not in snap["pre_e"]]),
             "new_verts": ("VERT", [v.index for v in _diff_bm_verts(bm, snap)]),
             "boundary_edges": ("EDGE", [e.index for e in bm.edges if e.is_valid and e.is_boundary])}
    return store_result_handles(context, obj, snap["out"], slots, current_topology_step(context, obj))

def capture_set_flow(context, obj, out, edge_indices):
    """Capture flowed edges from ``mesh_set_flow`` without bumping topology_step."""
    mesh = obj.data
    v_ids = sorted({int(v) for ei in edge_indices if 0 <= ei < len(mesh.edges) for v in mesh.edges[ei].vertices})
    slots = {"selected_edges": ("EDGE", edge_indices), "new_edges": ("EDGE", edge_indices), "selected_verts": ("VERT", v_ids)}
    return store_result_handles(context, obj, out, slots, current_topology_step(context, obj))

def _mesh_edge_sig(verts, e):
    a, b = _vcoord(verts[e.vertices[0]].co), _vcoord(verts[e.vertices[1]].co)
    return (a, b) if a <= b else (b, a)

def _mesh_face_sig(verts, p): return frozenset(_vcoord(verts[vi].co) for vi in p.vertices)

def _mesh_topo_sig(mesh):
    return (len(mesh.vertices), len(mesh.edges), len(mesh.polygons),
            tuple((min(int(e.vertices[0]), int(e.vertices[1])), max(int(e.vertices[0]), int(e.vertices[1]))) for e in mesh.edges),
            tuple(tuple(int(vi) for vi in p.vertices) for p in mesh.polygons))

def tag_mesh_provenance(mesh):
    """Tag pre-edit mesh elements with temporary INT provenance attributes (1 = pre-existing, 0 = new)."""
    attrs = getattr(mesh, "attributes", None)
    if attrs is None or not (callable(getattr(attrs, "new", None)) and callable(getattr(attrs, "remove", None))): return None
    prev_idx, counts = getattr(attrs, "active_index", None), (len(mesh.vertices), len(mesh.edges), len(mesh.polygons))
    for (name, dom), cnt in zip(_PROV_ATTRS, counts):
        old = attrs.get(name) if callable(getattr(attrs, "get", None)) else None
        if old is not None: attrs.remove(old)
        attr = attrs.new(name, "INT", dom)
        if cnt:
            if callable(getattr(attr.data, "foreach_set", None)): attr.data.foreach_set("value", [1] * cnt)
            else:
                for item in attr.data: item.value = 1
    return {"active_index": prev_idx, "pre_counts": counts}

def clear_mesh_provenance(mesh, token):
    """Remove temporary provenance attributes from ``mesh`` and restore ``active_index``."""
    if token is None or mesh is None: return
    attrs = getattr(mesh, "attributes", None)
    if attrs is None or not callable(getattr(attrs, "remove", None)): return
    for name, _dom in _PROV_ATTRS:
        try:
            old = attrs.get(name) if callable(getattr(attrs, "get", None)) else None
            if old is not None: attrs.remove(old)
        except (ReferenceError, RuntimeError, KeyError, AttributeError): pass
    prev_idx = token.get("active_index")
    if isinstance(prev_idx, int):
        try:
            if -1 <= prev_idx < len(attrs): attrs.active_index = prev_idx
        except (ReferenceError, RuntimeError, AttributeError, TypeError): pass

def _read_prov_zeros(mesh):
    attrs = getattr(mesh, "attributes", None)
    if attrs is None or not callable(getattr(attrs, "get", None)): return None
    out = []
    for (name, _dom), seq in zip(_PROV_ATTRS, (mesh.vertices, mesh.edges, mesh.polygons)):
        attr = attrs.get(name)
        if attr is None: return None
        data = getattr(attr, "data", attr)
        if len(data) != len(seq): return None
        if callable(getattr(data, "foreach_get", None)):
            from array import array
            buf = array("i", [0]) * len(data)
            if len(data): data.foreach_get("value", buf)
            out.append([i for i, val in enumerate(buf) if val == 0])
        else: out.append([i for i, item in enumerate(data) if getattr(item, "value", item) == 0])
    return tuple(out)

def snapshot_mesh(mesh, *, face_indices=None, params=None):
    """Snapshot an Object-mode Mesh for post-op new-element diffing (smart_extrude & operator_run)."""
    verts = mesh.vertices
    snap = {"pre_v": {_vcoord(v.co) for v in verts}, "pre_e": {_mesh_edge_sig(verts, e) for e in mesh.edges},
            "pre_f": {_mesh_face_sig(verts, p) for p in mesh.polygons},
            "pre_counts": (len(verts), len(mesh.edges), len(mesh.polygons)), "pre_topo": _mesh_topo_sig(mesh)}
    if face_indices and params is not None:
        sel_polys, d = [mesh.polygons[i] for i in face_indices if 0 <= i < len(mesh.polygons)], params.get("direction")
        if d is not None:
            ln = math.sqrt(sum(float(c) * float(c) for c in d)) or 1.0
            axis = tuple(float(c) / ln for c in d)
        else:
            acc = [sum(float(p.normal[k]) * max(1e-6, float(p.area)) for p in sel_polys) for k in range(3)]
            ln = math.sqrt(sum(c * c for c in acc))
            axis = tuple(c / ln for c in acc) if ln > 1e-7 else (0.0, 0.0, 1.0)
        dist = float(params.get("distance", 0.05))
        snap.update(delta=tuple(c * dist for c in axis), sel_centers=[tuple(float(c) for c in p.center) for p in sel_polys])
    return snap

def _diff_mesh(mesh, snap):
    verts = mesh.vertices
    return ([v.index for v in verts if _vcoord(v.co) not in snap["pre_v"]],
            [e.index for e in mesh.edges if _mesh_edge_sig(verts, e) not in snap["pre_e"]],
            [p.index for p in mesh.polygons if _mesh_face_sig(verts, p) not in snap["pre_f"]])

def collect_mesh_provenance_diff(mesh, pre_counts_or_snap):
    """Return ``(new_verts, new_edges, new_faces)`` via provenance attributes + topology-aware diff."""
    snap = {"pre_counts": pre_counts_or_snap} if isinstance(pre_counts_or_snap, tuple) else (pre_counts_or_snap or {})
    prov, pre_topo = _read_prov_zeros(mesh), snap.get("pre_topo")
    cur_topo = _mesh_topo_sig(mesh) if pre_topo is not None else None
    if pre_topo is not None and cur_topo == pre_topo: return prov if prov is not None else ([], [], [])
    geo = _diff_mesh(mesh, snap) if "pre_v" in snap else ([], [], [])
    if prov is None: return geo
    pre_counts, cur_counts, out = snap.get("pre_counts"), (len(mesh.vertices), len(mesh.edges), len(mesh.polygons)), []
    dom_same = (False, pre_topo is not None and cur_topo[3] == pre_topo[3], pre_topo is not None and cur_topo[4] == pre_topo[4])
    for idx in range(3):
        p_ids, g_ids = prov[idx], geo[idx]
        growth = (cur_counts[idx] - pre_counts[idx]) if pre_counts is not None else 0
        keep_prov = dom_same[idx] or (p_ids and len(p_ids) >= max(0, growth)) or (idx == 0 and growth <= 0)
        out.append(p_ids if keep_prov else (sorted(set(p_ids) | set(g_ids)) if g_ids else p_ids))
    return tuple(out)

def capture_smart_extrude(context, obj, out, snap):
    """Capture semantic cap/side/new geometry handles after ``mesh_smart_extrude``."""
    mesh = obj.data
    new_v, new_e, new_f = snap["provenance"] if "provenance" in snap else collect_mesh_provenance_diff(mesh, snap)
    new_v_set = set(new_v)
    cap = [fi for fi in new_f if all(vi in new_v_set for vi in mesh.polygons[fi].vertices)]
    if not cap and snap.get("sel_centers") and snap.get("delta"):
        dx, dy, dz = snap["delta"]
        targets = [(cx + dx, cy + dy, cz + dz) for cx, cy, cz in snap["sel_centers"]]
        tol = max(1e-3, 0.05 * math.sqrt(dx * dx + dy * dy + dz * dz))
        cap = [fi for fi in new_f if any(math.dist(tuple(mesh.polygons[fi].center), t) <= tol for t in targets)]
    cap_set = set(cap)
    side = [fi for fi in new_f if fi not in cap_set]
    slots = {"cap": ("FACE", cap), "inner": ("FACE", cap), "side": ("FACE", side), "rim": ("FACE", side),
             "new_faces": ("FACE", new_f), "new_edges": ("EDGE", new_e), "new_verts": ("VERT", new_v)}
    return store_result_handles(context, obj, out, slots, current_topology_step(context, obj))

def capture_operator_run(context, obj, out, snap):
    """Capture post-operator selected and newly created mesh handles into ``context.result_sets``."""
    mesh, e_counts = obj.data, {}
    new_v, new_e, new_f = snap["provenance"] if "provenance" in snap else collect_mesh_provenance_diff(mesh, snap)
    for p in mesh.polygons:
        vs = list(p.vertices)
        for k in range(len(vs)):
            a, b = int(vs[k]), int(vs[(k + 1) % len(vs)])
            ek = (a, b) if a < b else (b, a)
            e_counts[ek] = e_counts.get(ek, 0) + 1
    b_edges = [e.index for e in mesh.edges if e_counts.get((min(e.vertices), max(e.vertices)), 0) == 1]
    slots = {"selected_faces": ("FACE", [p.index for p in mesh.polygons if p.select]),
             "selected_edges": ("EDGE", [e.index for e in mesh.edges if e.select]),
             "selected_verts": ("VERT", [v.index for v in mesh.vertices if v.select]),
             "new_faces": ("FACE", new_f), "new_edges": ("EDGE", new_e), "new_verts": ("VERT", new_v), "boundary_edges": ("EDGE", b_edges)}
    return store_result_handles(context, obj, out, slots, current_topology_step(context, obj))
