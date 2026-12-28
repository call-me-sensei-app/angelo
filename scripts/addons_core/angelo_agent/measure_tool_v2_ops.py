# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""``angelo_measure`` v2 kernels: ``ALL_PAIRS_OVERLAP``, ``frame_range``, and ``UV_AUDIT`` (bounded, lazy, read-only)."""
from collections import defaultdict
import contextlib, math, time  # noqa: E401
from . import handles_v2
from .measure_tool_spec import DEFAULT_MAX_PAIRS, DEFAULT_TEXEL_RES, DEFAULT_TOLERANCE, MAX_ALL_PAIRS_OBJECTS
from .refusal_codes import RefusalError

MAX_UV_OVERLAP_CHECKS, MAX_UV_PAIR_VISITS = 50_000, 50_000
MAX_UV_OVERLAP_TRIS, MAX_UV_CELLS_PER_TRI = 20_000, 64
MAX_AGGREGATE_ELEMENTS, MAX_MEASURE_SECONDS = 1_500_000, 8.0
_UV_OOB_EPS, _UV_ZERO_AREA_EPS, _UV_SAT_EPS = 1e-5, 1e-10, 1e-7
_LOWER_IS_WORSE_METRICS = frozenset({"gap", "distance"})
_ACTIVE_BUDGET = None

class _MeasureBudget:
    __slots__ = ("max_elements", "elements", "deadline")
    def __init__(self, max_elements=None, max_seconds=None):
        self.max_elements = int(MAX_AGGREGATE_ELEMENTS if max_elements is None else max_elements)
        self.elements = 0
        self.deadline = time.monotonic() + float(MAX_MEASURE_SECONDS if max_seconds is None else max_seconds)
    def check_deadline(self):
        if time.monotonic() >= self.deadline:
            raise RefusalError("angelo_measure exceeded wall-clock budget (%.1fs)" % MAX_MEASURE_SECONDS, code="LIMIT_EXCEEDED")
    def charge(self, count):
        self.check_deadline(); self.elements += max(0, int(count))
        if self.elements > self.max_elements:
            raise RefusalError("angelo_measure exceeded aggregate element budget (%d)" % self.max_elements, code="LIMIT_EXCEEDED")

@contextlib.contextmanager
def _budget_scope():
    global _ACTIVE_BUDGET
    from . import measure_tool_ops as mops
    if _ACTIVE_BUDGET is not None: yield _ACTIVE_BUDGET; return
    budget, prev_hook = _MeasureBudget(), mops._BUDGET_HOOK
    _ACTIVE_BUDGET, mops._BUDGET_HOOK = budget, budget.charge
    try: yield budget
    finally: _ACTIVE_BUDGET, mops._BUDGET_HOOK = None, prev_hook

def _is_visible(obj, view_layer):
    if getattr(obj, "hide_viewport", False) is True: return False
    for attr, bad_val in (("hide_get", True), ("visible_get", False)):
        fn = getattr(obj, attr, None)
        if not callable(fn): continue
        try:
            if fn(view_layer=view_layer) is bad_val: return False
        except TypeError:
            try:
                if fn() is bad_val: return False
            except Exception: pass  # noqa: BLE001
        except Exception: pass  # noqa: BLE001
    return True


def _cheap_world_aabb(obj, depsgraph, *, evaluated=True, budget=None):
    """Compute a world AABB cheaply without building full mesh/triangle snapshots."""
    from . import measure_tool_ops as mops
    if budget is not None: budget.check_deadline()
    src = obj.evaluated_get(depsgraph) if (evaluated and depsgraph is not None and hasattr(obj, "evaluated_get")) else obj
    rows = mops._mat_rows(getattr(src, "matrix_world", obj.matrix_world))
    corners = getattr(src, "bound_box", None)
    if corners is not None and len(corners) == 8 and (evaluated or not getattr(obj, "modifiers", ())):
        return mops._bbox_of([mops._apply_mat(rows, c) for c in corners])
    if getattr(obj, "type", None) == "MESH" and getattr(obj, "data", None) is not None:
        eval_obj, mesh = None, obj.data
        try:
            if evaluated and src is not obj and hasattr(src, "to_mesh"):
                eval_obj = src; cand = eval_obj.to_mesh()
                if cand is not None: mesh = cand
            verts = getattr(mesh, "vertices", ())
            if len(verts) > mops.MAX_MEASURE_VERTICES:
                raise RefusalError("Mesh exceeds bounded angelo_measure limits", code="LIMIT_EXCEEDED")
            if verts: return mops._bbox_of([mops._apply_mat(rows, v.co) for v in verts])
        finally:
            if eval_obj is not None and hasattr(eval_obj, "to_mesh_clear"): eval_obj.to_mesh_clear()
    return mops._bbox_of([mops._apply_mat(rows, c) for c in corners] if corners else [mops._apply_mat(rows, (0.0, 0.0, 0.0))])


def _all_pairs_overlap(window, item, depsgraph):
    from . import measure_tool_ops as mops, scene_queries
    tol, max_pairs = float(item.get("tolerance", DEFAULT_TOLERANCE)), int(item.get("max_pairs", DEFAULT_MAX_PAIRS))
    evaluated, view_layer, truncated_objs = bool(item.get("evaluated", True)), getattr(window, "view_layer", None), False
    if "targets" in item:
        from . import headless_read_helpers as _rh
        objs = [(ch, o) for o, ch in (_rh.resolve_read_target(window, h) for h in item["targets"])]
        if len({ch for ch, _o in objs}) != len(objs):
            raise RefusalError("ALL_PAIRS_OVERLAP targets must refer to distinct objects", code="VALIDATION")
        if any(getattr(o, "type", None) != "MESH" or getattr(o, "data", None) is None for _h, o in objs):
            raise RefusalError("ALL_PAIRS_OVERLAP requires MESH objects", code="VALIDATION")
    else:
        objs = []
        for obj in getattr(getattr(window, "scene", None), "objects", ()):
            if getattr(obj, "type", None) != "MESH" or getattr(obj, "data", None) is None or not _is_visible(obj, view_layer):
                continue
            if len(objs) >= MAX_ALL_PAIRS_OBJECTS:
                truncated_objs = True; break
            objs.append((scene_queries.object_handle(obj), obj))
    with _budget_scope() as budget:
        entries = [(h, o, lo, hi) for h, o in objs
                   if (ab := _cheap_world_aabb(o, depsgraph, evaluated=evaluated, budget=budget))[0] is not None
                   and (lo := ab[0]) is not None and (hi := ab[1]) is not None]
        ordered = sorted(entries, key=lambda e: (e[2][0], e[0]))
        candidates, n = [], len(ordered)
        for i in range(n):
            ha, oa, la, ha_max = ordered[i]
            hi_x, ya0, ya1, za0, za1 = ha_max[0] + tol, la[1], ha_max[1], la[2], ha_max[2]
            for j in range(i + 1, n):
                hb, ob, lb, hb_max = ordered[j]
                if lb[0] > hi_x: break
                if ya0 <= hb_max[1] + tol and lb[1] <= ya1 + tol and za0 <= hb_max[2] + tol and lb[2] <= za1 + tol:
                    candidates.append(((ha, oa), (hb, ob)))
        broad_phase_pairs, pairs_truncated = len(candidates), len(candidates) > max_pairs
        to_test, snap_cache = candidates[:max_pairs], {}

        def _snap(h, o):
            s = snap_cache.get(h)
            if s is None:
                budget.check_deadline()
                s = mops._extract_mesh_snap(o, h, depsgraph, evaluated=evaluated, space="WORLD")
                snap_cache[h] = s
            return s

        overlapping_pairs, overlap_count, contact_count, unconfirmed_pairs, methods = [], 0, 0, 0, set()
        for (ha, oa), (hb, ob) in to_test:
            budget.check_deadline()
            sa, sb = _snap(ha, oa), _snap(hb, ob)
            row = mops._pair_gap_overlap(sa, sb, tol)
            methods.add(row["method"])
            if row["status"] == "OVERLAP":
                overlap_count += 1
                overlapping_pairs.append({
                    "target": sa.handle, "target_name": sa.name, "target_b": sb.handle, "target_b_name": sb.name,
                    "status": row["status"], "method": row["method"], "gap": row["gap"],
                    "bbox_overlap_extents": row["bbox_overlap_extents"],
                    "confirmed_intersection": row["confirmed_intersection"], "contained": row["contained"],
                })
            elif row["status"] == "CONTACT": contact_count += 1
            elif row["status"] in ("UNCONFIRMED", "BBOX_OVERLAP_UNCONFIRMED") or row.get("incomplete"):
                unconfirmed_pairs += 1
    reasons = [r for flag, r in ((truncated_objs, "objects_truncated"), (pairs_truncated, "pairs_truncated"),
                                 (unconfirmed_pairs > 0, "unconfirmed_pairs")) if flag]
    method = "BBOX" if "BBOX" in methods else ("MESH_BVH_APPROX" if "MESH_BVH_APPROX" in methods else "MESH_BVH")
    return ({
        "object_count": len(entries), "broad_phase_pairs": broad_phase_pairs, "tested_pairs": len(to_test),
        "overlapping_pairs": overlapping_pairs, "overlap_count": overlap_count, "contact_count": contact_count,
        "truncated": bool(reasons), "objects_truncated": bool(truncated_objs),
        "pairs_truncated": bool(pairs_truncated), "incomplete_reasons": reasons, "method": method,
    }, float(overlap_count), "overlap_count")


def _uv_area2(a, b, c): return abs((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1]))
def _tri2d_overlap(ta, tb):
    for t1, t2 in ((ta, tb), (tb, ta)):
        for k in range(3):
            p, q, r = t1[k], t1[(k + 1) % 3], t1[(k + 2) % 3]; nx, ny = -(q[1] - p[1]), q[0] - p[0]; nlen = math.hypot(nx, ny)
            if nlen < 1e-12: return False
            if (r[0] - p[0]) * nx + (r[1] - p[1]) * ny > 0.0: nx, ny = -nx, -ny
            if all((v[0] - p[0]) * nx + (v[1] - p[1]) * ny >= -_UV_SAT_EPS * nlen for v in t2): return False
    return True

def _count_uv_overlaps(tri_uvs, tri_polys, *, deadline=None):
    """2D uniform-grid broad-phase + exact SAT narrow-phase UV overlap count (strictly bounded)."""
    n = len(tri_uvs)
    if n < 2: return 0, False
    if deadline is None: deadline = time.monotonic() + MAX_MEASURE_SECONDS
    truncated, limit_n = n > MAX_UV_OVERLAP_TRIS, min(n, MAX_UV_OVERLAP_TRIS)
    boxes = [(min(t[0][0], t[1][0], t[2][0]), min(t[0][1], t[1][1], t[2][1]),
              max(t[0][0], t[1][0], t[2][0]), max(t[0][1], t[1][1], t[2][1])) for t in tri_uvs[:limit_n]]
    med = sorted(max(b[2] - b[0], b[3] - b[1]) for b in boxes)[limit_n // 2]
    cell = max(1e-3, min(0.25, med * 2.0 if med > 1e-4 else 1.0 / max(8, min(64, int(math.sqrt(limit_n))))))
    inv_cell, grid, oversized = 1.0 / cell, defaultdict(list), []
    for i, (u0, v0, u1, v1) in enumerate(boxes):
        cx0, cx1, cy0, cy1 = math.floor(u0 * inv_cell), math.floor(u1 * inv_cell), math.floor(v0 * inv_cell), math.floor(v1 * inv_cell)
        if (cx1 - cx0 + 1) * (cy1 - cy0 + 1) > MAX_UV_CELLS_PER_TRI: oversized.append(i)
        else:
            for cx in range(cx0, cx1 + 1):
                for cy in range(cy0, cy1 + 1): grid[(cx, cy)].append(i)
    seen, overlaps, checks, visits, stop = set(), 0, 0, 0, False
    def _test_pair(i, j):
        nonlocal overlaps, checks, visits, truncated, stop
        if stop: return
        if visits >= MAX_UV_PAIR_VISITS or checks >= MAX_UV_OVERLAP_CHECKS or len(seen) >= MAX_UV_OVERLAP_CHECKS or time.monotonic() >= deadline:
            truncated = stop = True; return
        visits += 1
        if i == j or tri_polys[i] == tri_polys[j]: return
        pair = (i, j) if i < j else (j, i); ba, bb = boxes[pair[0]], boxes[pair[1]]
        if ba[2] <= bb[0] + _UV_SAT_EPS or bb[2] <= ba[0] + _UV_SAT_EPS or ba[3] <= bb[1] + _UV_SAT_EPS or bb[3] <= ba[1] + _UV_SAT_EPS: return
        if pair in seen: return
        if len(seen) >= MAX_UV_OVERLAP_CHECKS or checks >= MAX_UV_OVERLAP_CHECKS:
            truncated = stop = True; return
        seen.add(pair); checks += 1
        if _tri2d_overlap(tri_uvs[pair[0]], tri_uvs[pair[1]]): overlaps += 1
    for bucket in grid.values():
        if stop: break
        blen = len(bucket)
        for a in range(blen):
            if stop: break
            ia = bucket[a]
            for b in range(a + 1, blen):
                _test_pair(ia, bucket[b])
                if stop: break
    for oi in oversized:
        if stop: break
        for j in range(limit_n):
            if oi != j: _test_pair(oi, j)
            if stop: break
    return overlaps, truncated

def _read_loop_uv(layer, loop_idx):
    data = getattr(layer, "data", None)
    if data is not None: uv = data[loop_idx].uv; return (float(uv[0]), float(uv[1]))
    uv_prop = getattr(layer, "uv", None)
    if uv_prop is not None: uv = uv_prop[loop_idx].vector; return (float(uv[0]), float(uv[1]))
    raise RefusalError("UV layer has no readable loop UV data", code="INTERNAL_ERROR")
def _poly_loop_indices(poly):
    li = getattr(poly, "loop_indices", None)
    if li is not None: return tuple(int(i) for i in li)
    start, total = int(getattr(poly, "loop_start", 0)), int(getattr(poly, "loop_total", len(poly.vertices)))
    return tuple(range(start, start + total))
def _percentile(sorted_vals, q):
    if not sorted_vals: return None
    if len(sorted_vals) == 1: return sorted_vals[0]
    pos = q * (len(sorted_vals) - 1); lo = int(math.floor(pos)); hi = min(len(sorted_vals) - 1, lo + 1)
    return sorted_vals[lo] * (1.0 - (pos - lo)) + sorted_vals[hi] * (pos - lo)
def _uv_tri_specs(mesh, polys):
    tri_specs = []
    if hasattr(mesh, "calc_loop_triangles") and hasattr(mesh, "loop_triangles"):
        try:
            mesh.calc_loop_triangles()
            tri_specs = [(int(lt.polygon_index), (int(lt.vertices[0]), int(lt.vertices[1]), int(lt.vertices[2])),
                          (int(lt.loops[0]), int(lt.loops[1]), int(lt.loops[2]))) for lt in mesh.loop_triangles]
        except (RuntimeError, AttributeError, TypeError): tri_specs = []
    if not tri_specs:
        for pi, p in enumerate(polys):
            pv, pl = tuple(int(i) for i in p.vertices), _poly_loop_indices(p)
            for k in range(1, len(pv) - 1): tri_specs.append((pi, (pv[0], pv[k], pv[k + 1]), (pl[0], pl[k], pl[k + 1])))
    return tri_specs


def _uv_audit(window, item, depsgraph):
    from . import headless_read_helpers as _rh, measure_tool_ops as mops
    obj, handle = _rh.resolve_read_target(window, item["target"])
    if getattr(obj, "type", None) != "MESH" or getattr(obj, "data", None) is None:
        raise RefusalError("UV_AUDIT measurement requires a MESH object", code="VALIDATION")
    evaluated, space = bool(item.get("evaluated", True)), item.get("space", "WORLD")
    texel_res, req_uv = int(item.get("texel_resolution", DEFAULT_TEXEL_RES)), item.get("uv_map")
    rows, name = (mops._mat_rows(obj.matrix_world) if space == "WORLD" else None), str(obj.name)[:128]
    eval_obj, mesh = None, obj.data
    with _budget_scope() as budget:
        try:
            budget.check_deadline()
            if evaluated and depsgraph is not None and hasattr(obj, "evaluated_get"):
                eval_obj = obj.evaluated_get(depsgraph)
                if space == "WORLD" and hasattr(eval_obj, "matrix_world"): rows = mops._mat_rows(eval_obj.matrix_world)
                cand = eval_obj.to_mesh() if hasattr(eval_obj, "to_mesh") else None
                if cand is not None: mesh = cand
            if len(mesh.vertices) > mops.MAX_MEASURE_VERTICES or len(getattr(mesh, "polygons", ())) > mops.MAX_MEASURE_FACES:
                raise RefusalError("Mesh exceeds bounded angelo_measure limits", code="LIMIT_EXCEEDED")
            polys, uv_layers = list(getattr(mesh, "polygons", ())), getattr(mesh, "uv_layers", None)
            layer_list = list(uv_layers) if uv_layers is not None else []
            layer_names = [str(getattr(l, "name", "")) for l in layer_list]
            if req_uv is not None:
                layer = next((l for l in layer_list if str(getattr(l, "name", "")) == req_uv), None)
                if layer is None: raise RefusalError("UV layer %r not found on %r" % (req_uv, name), code="VALIDATION")
            else:
                layer = (getattr(uv_layers, "active", None) or layer_list[0]) if layer_list else None
            if layer is None:
                zf = len(polys)
                return ({"target": handle, "name": name, "evaluated": evaluated, "space": space, "has_uv": False,
                         "uv_map": None, "uv_layers": layer_names, "face_count": zf, "triangle_count": 0,
                         "texel_resolution": texel_res, "out_of_bounds_faces": 0, "uv_bounds": None,
                         "overlap_pairs": 0, "overlap_truncated": False, "uv_overlap_truncated": False,
                         "truncated": False, "incomplete_reasons": [], "area_stretch": None,
                         "texel_density_px_per_m": None, "zero_area_uv_faces": zf, "defect_count": zf}, float(zf), "defect_count")
            verts, tri_specs = [mops._apply_mat(rows, v.co) for v in mesh.vertices], _uv_tri_specs(mesh, polys)
            budget.charge(len(verts) + len(tri_specs))
            oob_faces, min_u, min_v, max_u, max_v = 0, math.inf, math.inf, -math.inf, -math.inf
            for p in polys:
                oob = False
                for li in _poly_loop_indices(p):
                    u, v = _read_loop_uv(layer, li)
                    if math.isfinite(u) and math.isfinite(v):
                        min_u, max_u, min_v, max_v = min(min_u, u), max(max_u, u), min(min_v, v), max(max_v, v)
                        if u < -_UV_OOB_EPS or u > 1.0 + _UV_OOB_EPS or v < -_UV_OOB_EPS or v > 1.0 + _UV_OOB_EPS: oob = True
                    else: oob = True
                if oob: oob_faces += 1
            face_uv_area, tri_uvs_valid, tri_polys_valid, tri_areas = [0.0] * len(polys), [], [], []
            for pi, (v0, v1, v2), (l0, l1, l2) in tri_specs:
                uv0, uv1, uv2 = _read_loop_uv(layer, l0), _read_loop_uv(layer, l1), _read_loop_uv(layer, l2)
                a3 = 0.5 * mops._norm(mops._cross(mops._sub(verts[v1], verts[v0]), mops._sub(verts[v2], verts[v0])))
                a2 = 0.5 * _uv_area2(uv0, uv1, uv2) if all(math.isfinite(c) for uv in (uv0, uv1, uv2) for c in uv) else 0.0
                if 0 <= pi < len(face_uv_area): face_uv_area[pi] += a2
                tri_areas.append((a3, a2))
                if a2 >= _UV_ZERO_AREA_EPS: tri_uvs_valid.append((uv0, uv1, uv2)); tri_polys_valid.append(pi)
            zero_faces = sum(1 for a in face_uv_area if a < _UV_ZERO_AREA_EPS)
            overlap_pairs, overlap_truncated = _count_uv_overlaps(tri_uvs_valid, tri_polys_valid, deadline=budget.deadline)
            total_3d, total_2d = sum(a3 for a3, _ in tri_areas), sum(a2 for _, a2 in tri_areas)
            ratios, distortions, texel_vals = [], [], []
            for a3, a2 in tri_areas:
                if a3 > 1e-12:
                    texel_vals.append(texel_res * math.sqrt(max(0.0, a2) / a3))
                    if a2 > 1e-12 and total_3d > 1e-12 and total_2d > 1e-12:
                        r = (a2 / total_2d) / (a3 / total_3d); ratios.append(r); distortions.append(max(r, 1.0 / r))
            sr = sorted(ratios) if ratios else []
            area_stretch = ({"mean": sum(ratios) / len(ratios), "max": sr[-1], "p95": _percentile(sr, 0.95),
                             "max_distortion": max(distortions)} if sr else None)
            st = sorted(texel_vals) if texel_vals else []
            texel_density = ({"min": st[0], "max": st[-1], "median": _percentile(st, 0.5),
                              "std": math.sqrt(sum((x - sum(st) / len(st)) ** 2 for x in st) / len(st))} if st else None)
            has_b = all(math.isfinite(x) for x in (min_u, max_u, min_v, max_v))
            defect_count = oob_faces + overlap_pairs + zero_faces
            return ({
                "target": handle, "name": name, "evaluated": evaluated, "space": space, "has_uv": True,
                "uv_map": str(getattr(layer, "name", "")), "uv_layers": layer_names, "face_count": len(polys),
                "triangle_count": len(tri_specs), "texel_resolution": texel_res, "out_of_bounds_faces": oob_faces,
                "uv_bounds": {"min": [min_u, min_v], "max": [max_u, max_v]} if has_b else None,
                "overlap_pairs": overlap_pairs, "overlap_truncated": overlap_truncated,
                "uv_overlap_truncated": overlap_truncated, "truncated": overlap_truncated,
                "incomplete_reasons": (["uv_overlap_truncated"] if overlap_truncated else []),
                "area_stretch": area_stretch, "texel_density_px_per_m": texel_density,
                "zero_area_uv_faces": zero_faces, "defect_count": defect_count,
            }, float(defect_count), "defect_count")
        finally:
            if eval_obj is not None and hasattr(eval_obj, "to_mesh_clear"): eval_obj.to_mesh_clear()


def measure_v2_one(window, item, depsgraph):
    if item["kind"] == "ALL_PAIRS_OVERLAP": return _all_pairs_overlap(window, item, depsgraph)
    if item["kind"] == "UV_AUDIT": return _uv_audit(window, item, depsgraph)
    raise ValueError("Unsupported v2 measurement kind: %s" % item["kind"])

def _iter_action_fcurves(action, slot_handle=None):
    if action is None: return
    for layer in getattr(action, "layers", ()) or ():
        for strip in getattr(layer, "strips", ()) or ():
            for bag in getattr(strip, "channelbags", ()) or ():
                if slot_handle is not None and getattr(bag, "slot_handle", None) not in (None, slot_handle): continue
                yield from getattr(bag, "fcurves", ()) or ()
    yield from getattr(action, "fcurves", ()) or ()

def _read_rna_channel(id_block, data_path, array_index):
    if not isinstance(data_path, str) or not data_path: return None, False
    if hasattr(id_block, "path_resolve"):
        try: val = id_block.path_resolve(data_path)
        except Exception: return None, False
    else:
        val = id_block
        for part in data_path.split("."):
            if not hasattr(val, part): return None, False
            val = getattr(val, part)
    if isinstance(val, bool): return (1.0 if val else 0.0), True
    if isinstance(val, (int, float)): return float(val), True
    try:
        idx = int(array_index)
        if 0 <= idx < len(val):
            v = val[idx]; return (1.0 if v else 0.0) if isinstance(v, bool) else float(v), True
    except Exception: pass  # noqa: BLE001
    return None, False

def _check_id_unkeyed_edits(id_block, eval_frame):
    anim = getattr(id_block, "animation_data", None)
    if anim is None: return
    driven = {(getattr(d, "data_path", ""), int(getattr(d, "array_index", 0))) for d in (getattr(anim, "drivers", ()) or ())}
    checks = [(anim.action, getattr(anim, "action_slot_handle", None), eval_frame)] if getattr(anim, "action", None) is not None else []
    if not checks:
        strips = [st for tr in (getattr(anim, "nla_tracks", ()) or ()) if not getattr(tr, "mute", False)
                  for st in (getattr(tr, "strips", ()) or ())
                  if not getattr(st, "mute", False) and getattr(st, "action", None) is not None
                  and getattr(st, "frame_start", 0.0) <= eval_frame <= getattr(st, "frame_end", -1.0)]
        if len(strips) == 1 and getattr(strips[0], "blend_type", "REPLACE") == "REPLACE" and float(getattr(strips[0], "repeat", 1.0)) == 1.0:
            st = strips[0]; scale = float(getattr(st, "scale", 1.0) or 1.0)
            checks.append((st.action, getattr(st, "action_slot_handle", None),
                           float(getattr(st, "action_frame_start", getattr(st, "frame_start", 0.0))) + (eval_frame - float(getattr(st, "frame_start", 0.0))) / scale))
    for action, slot_handle, f_eval in checks:
        for fc in _iter_action_fcurves(action, slot_handle):
            if getattr(fc, "mute", False) or not getattr(fc, "is_valid", True) or not callable(getattr(fc, "evaluate", None)): continue
            dp, idx = getattr(fc, "data_path", ""), int(getattr(fc, "array_index", 0))
            if (dp, idx) in driven: continue
            cur_val, ok = _read_rna_channel(id_block, dp, idx)
            if not ok or not math.isfinite(cur_val): continue
            try: exp_val = float(fc.evaluate(f_eval))
            except Exception: continue  # noqa: BLE001
            if math.isfinite(exp_val) and abs(cur_val - exp_val) > max(1e-4, 1e-4 * max(1.0, abs(exp_val))):
                raise RefusalError("frame_range refused: animated objects have unkeyed edits that frame_set would overwrite",
                                   code="READ_ONLY", details={"reason": "UNKEYED_EDITS_CONFLICT"})

def _check_frame_range_safety(window, scene, orig_frame, orig_subframe):
    screen, mode = getattr(window, "screen", None), None
    try:
        import bpy
        ctx = getattr(bpy, "context", None)
        if ctx is not None:
            if screen is None: screen = getattr(ctx, "screen", None)
            mode = getattr(ctx, "mode", None)
    except ImportError: pass
    if getattr(screen, "is_animation_playing", False):
        raise RefusalError("frame_range refused while animation playback is active", code="UNSUPPORTED")
    if mode is None:
        mode = getattr(getattr(getattr(getattr(window, "view_layer", None), "objects", None), "active", None), "mode", None)
    if isinstance(mode, str) and mode != "OBJECT":
        raise RefusalError("frame_range requires OBJECT mode (current mode: %s)" % mode, code="UNSUPPORTED")
    if scene is None or orig_frame is None: return
    eval_frame = float(orig_frame) + float(orig_subframe or 0.0)
    _check_id_unkeyed_edits(scene, eval_frame)
    for obj in getattr(scene, "objects", ()):
        _check_id_unkeyed_edits(obj, eval_frame)
        if getattr(obj, "data", None) is not None: _check_id_unkeyed_edits(obj.data, eval_frame)

def _set_frame(window, scene, frame, subframe=0.0):
    frame_set = getattr(scene, "frame_set", None)
    if callable(frame_set):
        try: frame_set(int(frame), subframe=float(subframe))
        except TypeError: frame_set(int(frame))
    elif scene is not None:
        scene.frame_current = int(frame)
        if hasattr(scene, "frame_subframe"): scene.frame_subframe = float(subframe)
    vl = getattr(window, "view_layer", None)
    if vl is not None:
        dg = getattr(vl, "depsgraph", None)
        if dg is not None and callable(getattr(dg, "update", None)): dg.update()
        elif callable(getattr(vl, "update", None)): vl.update()
        return getattr(vl, "depsgraph", None)
    return None

def _severity_key(val, assert_op, assert_value, metric_name):
    if assert_op in ("LT", "LE"): return val
    if assert_op in ("GT", "GE"): return -val
    if assert_op == "EQ": return abs(val - assert_value)
    return -val if metric_name in _LOWER_IS_WORSE_METRICS else val


def measure_frame_range(window, item, entry_id, precision, measure_one_fn, eval_assertion_fn):
    """Sample any measurement across ``frame_range`` safely and always restore original scene frame."""
    from . import measure_tool_ops as mops
    fr = item["frame_range"]; start, end, step = fr["start"], fr["end"], fr["step"]
    frames, scene = list(range(start, end + 1, step)), getattr(window, "scene", None)
    orig_frame = getattr(scene, "frame_current", None)
    orig_subframe = getattr(scene, "frame_subframe", 0.0) if scene is not None else 0.0
    _check_frame_range_safety(window, scene, orig_frame, orig_subframe)
    sub_item = {k: v for k, v in item.items() if k != "frame_range"}
    has_assert, assert_op, assert_value = "assert_op" in item, item.get("assert_op"), item.get("assert_value")
    samples, violating_frames, truncated_frames, all_reasons = [], [], [], []
    metric_name, last_meta, any_incomplete = None, None, False
    worst_frame = best_frame = worst_value = best_value = None
    worst_sev, best_sev = -math.inf, math.inf
    try:
        with _budget_scope() as budget:
            for f in frames:
                budget.check_deadline()
                dg = _set_frame(window, scene, f, 0.0)
                raw, metric_val, m_name = measure_one_fn(window, sub_item, dg)
                f_reasons = mops._truncation_reasons(raw); f_trunc = bool(f_reasons)
                if f_trunc:
                    truncated_frames.append(f)
                    for r in f_reasons:
                        if r not in all_reasons: all_reasons.append(r)
                metric_name, row = m_name, {"frame": f, "value": metric_val, "truncated": f_trunc}
                if f_reasons: row["incomplete_reasons"] = f_reasons
                if isinstance(raw, dict) and isinstance(raw.get("status"), str): row["status"] = raw["status"]
                if has_assert:
                    a_res = eval_assertion_fn(metric_val, assert_op, assert_value, item["tolerance"],
                                              precision=precision, explicit_tol=item.get("assert_tolerance"),
                                              truncated=f_trunc, metric=m_name)
                    last_meta, row["passed"] = a_res, bool(a_res["passed"])
                    if a_res.get("status") == "INCOMPLETE":
                        any_incomplete = True; row["assertion_status"] = "INCOMPLETE"
                    if not a_res["passed"]: violating_frames.append(f)
                samples.append(row)
                if metric_val is not None and math.isfinite(metric_val):
                    sev = _severity_key(float(metric_val), assert_op, assert_value, m_name)
                    if sev > worst_sev: worst_sev, worst_frame, worst_value = sev, f, float(metric_val)
                    if sev < best_sev: best_sev, best_frame, best_value = sev, f, float(metric_val)
                elif has_assert and not row.get("passed", True) and worst_sev < math.inf:
                    worst_sev, worst_frame, worst_value = math.inf, f, None
    finally:
        if orig_frame is not None: _set_frame(window, scene, orig_frame, orig_subframe)
    data = {
        "frame_range": {"start": start, "end": end, "step": step, "frames_sampled": len(frames)},
        "worst_frame": worst_frame, "worst_value": worst_value, "best_frame": best_frame, "best_value": best_value,
        "metric": metric_name, "violating_frames": violating_frames, "truncated": bool(truncated_frames),
        "truncated_frames": truncated_frames, "incomplete_reasons": all_reasons, "samples": samples,
    }
    entry = {"id": entry_id, "kind": item["kind"], "ok": True, "data": handles_v2.round_payload(data, sig_figs=precision)}
    passed = None
    if has_assert:
        passed = (len(violating_frames) == 0) and (not any_incomplete)
        a_out = {"passed": passed, "op": last_meta["op"] if last_meta else assert_op,
                 "actual": worst_value, "expected": assert_value,
                 "tolerance": last_meta["tolerance"] if last_meta else item["tolerance"],
                 "metric": metric_name, "frames_sampled": len(frames),
                 "violating_frames": list(violating_frames), "worst_frame": worst_frame}
        if any_incomplete:
            a_out.update(passed=False, status="INCOMPLETE", reason=mops._INCOMPLETE_REASON, truncated_frames=list(truncated_frames))
            passed = False
        entry["assertion"] = handles_v2.round_payload(a_out, sig_figs=precision)
    return entry, passed
