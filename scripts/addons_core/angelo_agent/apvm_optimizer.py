# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""APVM Phase 2-A optimizer & pre-realization proxy validator (NO_NUMPY_OK).

Pure stdlib + Angelo spec modules (zero ``bpy``), cross-platform across macOS, Windows, and Linux.
Passes: (1) Transform Fusion, (2) Material Coalescing, (3) Structural-Hash Auto-Instancing
(honoring ``program_rules.linked_edits`` and ``program_spec.MAX_OPERATIONS``), and
(4) Pre-Realization Proxy Bounds / Grounding Check.
"""

import copy
import hashlib
import json
import math

from . import action_schemas, material_rules, perf_flags, program_spec

_FUSABLE_FULL = frozenset({
    "create_primitive", "mesh_from_data", "mesh_profile", "mesh_heightfield",
    "mesh_parametric", "anime_character_base", "create_object", "armature_create", "anime_hair_strand",
})
_FUSABLE_DEG = frozenset({"generate", "treegen_studio"})
_FUSABLE_LOC_ROT = frozenset({"camera_create", "light_create"})
_DATA_FAMILIES = frozenset({"mesh", "armature", "camera", "light", "curve", "data"})
_WHOLE_MAT_KINDS = frozenset({"material_principled", "material_assign"})
_PRIM_SKIP = frozenset({"name", "alias", "location", "rotation", "scale"})
_MESH_SKIP = frozenset({"name", "alias", "location", "rotation", "rotation_deg", "scale", "parent", "collection"})
_Z3, _O3 = (0.0, 0.0, 0.0), (1.0, 1.0, 1.0)
_MAX_PROXY_OBJECTS = 64


def _norm_alias(raw):
    if not isinstance(raw, str) or not raw.strip(): return None
    s = raw.strip()
    return s if s.startswith("$") else f"${s}"

def _v3(val, default=_Z3):
    return [float(val[0]), float(val[1]), float(val[2])] if isinstance(val, (list, tuple)) and len(val) == 3 else list(default)

def _vclose(a, b, tol=1e-7):
    return all(abs(float(x) - float(y)) <= tol for x, y in zip(a, b))

def _rot_rad(p):
    return [math.radians(float(v)) for v in p["rotation_deg"]] if p.get("rotation_deg") is not None else _v3(p.get("rotation"))

def _mutates_data(kind):
    fams = action_schemas.NATIVE_MUTATIONS.get(kind)
    if fams is None:
        return kind not in ("transform", "parent_set", "object_delete", "object_rename",
                            "visibility_set", "collection_link", "weathering_ops", "treegen_studio")
    return bool(set(fams) & _DATA_FAMILIES)


def fuse_transforms(operations):
    """Fold immediate ``transform(mode='SET')`` ops into preceding creator ops."""
    ops, out, fused, i, n = [copy.deepcopy(op) for op in operations], [], 0, 0, len(operations)
    while i < n:
        op = ops[i]
        kind, p = op.get("kind"), op.get("parameters") if isinstance(op.get("parameters"), dict) else {}
        ref = _norm_alias(p.get("alias"))
        can_fuse = ref is not None and (
            kind in _FUSABLE_FULL or kind in _FUSABLE_DEG
            or (kind in _FUSABLE_LOC_ROT and "look_at" not in p and "orbit" not in p)
        )
        while can_fuse and i + 1 < n:
            nxt = ops[i + 1]
            np = nxt.get("parameters") if isinstance(nxt.get("parameters"), dict) else {}
            if nxt.get("kind") != "transform" or nxt.get("target") != ref or str(np.get("mode") or "SET").upper() != "SET":
                break
            if kind in _FUSABLE_LOC_ROT and np.get("scale") is not None:
                break
            if np.get("location") is not None: p["location"] = [float(v) for v in np["location"]]
            if np.get("rotation") is not None:
                if kind in _FUSABLE_DEG: p["rotation_deg"] = [math.degrees(float(v)) for v in np["rotation"]]
                else: p["rotation"] = [float(v) for v in np["rotation"]]; p.pop("rotation_deg", None)
            if np.get("scale") is not None and kind not in _FUSABLE_LOC_ROT:
                p["scale"] = [float(v) for v in np["scale"]]
            fused += 1; i += 1
        out.append(op); i += 1
    return out, fused


def _is_whole_principled(op):
    if op.get("kind") != "material_principled" or not isinstance(op.get("target"), str): return False
    p = op.get("parameters")
    if not isinstance(p, dict): return False
    name = p.get("name")
    return (isinstance(name, str) and bool(name.strip()) and name != "Angelo Material"
            and not p.get("face_indices") and p.get("face_selector") is None
            and p.get("slot", -1) in (-1, 0) and str(p.get("shared") or "REFUSE").upper() == "REFUSE")

def _op_mentions(op, refs):
    if op.get("target") in refs: return True
    p = op.get("parameters")
    if not isinstance(p, dict): return False
    return any((isinstance(v, str) and v in refs) or (isinstance(v, list) and any(isinstance(x, str) and x in refs for x in v))
               for v in p.values())

def _barrier_between(ops, lo, hi, mat_name, targets):
    for idx in range(lo + 1, hi):
        op = ops[idx]
        k, p = op.get("kind"), op.get("parameters") if isinstance(op.get("parameters"), dict) else {}
        if k in ("node_graph_patch", "node_edit") and p.get("material") == mat_name: return True
        if k in ("material_principled", "material_assign", "shader_nodes", "material_pbr_setup"):
            if (p.get("name") or p.get("material") or p.get("material_name")) == mat_name and not _is_whole_principled(op):
                return True
        if k in ("object_delete", "object_join", "object_duplicate", "weathering_ops") and _op_mentions(op, targets):
            return True
    return False


def coalesce_materials(operations):
    """Merge repeated identical ``material_principled`` ops into ``also`` batches (<= MAX_ALSO)."""
    ops, groups = [copy.deepcopy(op) for op in operations], {}
    for idx, op in enumerate(ops):
        if _is_whole_principled(op):
            sig = json.dumps([op["parameters"]["name"], op["parameters"].get("inputs") or {}], sort_keys=True, separators=(",", ":"))
            groups.setdefault(sig, []).append(idx)

    drop, replace, merged, max_chunk = set(), {}, 0, 1 + material_rules.MAX_ALSO
    for indices in groups.values():
        if len(indices) < 2: continue
        runs = [[indices[0]]]
        for idx in indices[1:]:
            cur = runs[-1]
            tset = {t for ci in cur for t in ([ops[ci]["target"]] + list(ops[ci]["parameters"].get("also") or ()))}
            if _barrier_between(ops, cur[0], idx, ops[cur[0]]["parameters"]["name"], tset): runs.append([idx])
            else: cur.append(idx)
        defined = False
        for run in runs:
            if len(run) < 2 and not defined:
                defined = True; continue
            targets = list(dict.fromkeys(t for ci in run for t in ([ops[ci]["target"]] + list(ops[ci]["parameters"].get("also") or ()))))
            bp = ops[run[0]]["parameters"]
            mname, inputs, emitted = bp["name"], copy.deepcopy(bp.get("inputs") or {}), []
            for ci in range(0, len(targets), max_chunk):
                ch = targets[ci:ci + max_chunk]
                also_d = {"also": ch[1:]} if len(ch) > 1 else {}
                if not defined:
                    emitted.append({"kind": "material_principled", "target": ch[0], "parameters": {"name": mname, "inputs": inputs, **also_d}})
                    defined = True
                else:
                    emitted.append({"kind": "material_assign", "target": ch[0], "parameters": {"material": mname, **also_d}})
            drop.update(run[:-1]); replace[run[-1]] = emitted; merged += len(run) - len(emitted)

    if not drop and not replace: return ops, 0
    out = []
    for idx, op in enumerate(ops):
        if idx in drop: continue
        out.extend(replace[idx]) if idx in replace else out.append(op)
    return out, max(0, merged)


def _geom_hash(op, *, fast=False, environ=None):
    k, p = op.get("kind"), op.get("parameters")
    if not isinstance(p, dict) or not _norm_alias(p.get("alias")): return None
    if k == "create_primitive": canon = {x: v for x, v in p.items() if x not in _PRIM_SKIP}
    elif k == "mesh_from_data" and p.get("parent") is None and p.get("collection") is None:
        if fast and perf_flags.mars_forge_jit(environ):
            from . import apvm_bytecode as _abc
            fast_h = _abc.fast_mesh_geom_hash(op, environ=environ)
            if fast_h is not None: return fast_h
        canon = {x: v for x, v in p.items() if x not in _MESH_SKIP}
    else: return None
    return hashlib.sha256(json.dumps([k, canon], sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:24]

def _whole_mat_key(op):
    if op.get("kind") not in _WHOLE_MAT_KINDS: return None
    p = op.get("parameters") or {}
    if p.get("face_indices") or p.get("face_selector") is not None or p.get("slot", -1) not in (-1, 0) or p.get("copy_as"):
        return None
    name = p.get("material") or p.get("name")
    return name if isinstance(name, str) and name and name != "Angelo Material" else None


def auto_instance_geometry(operations, *, max_ops=program_spec.MAX_OPERATIONS, environ=None):
    """Rewrite identical ``create_primitive`` / ``mesh_from_data`` ops into linked duplicates."""
    ops, n = [copy.deepcopy(op) for op in operations], len(operations)
    deleted_at, bad_data, mat_events, obj_mutated_at = {}, {}, {}, {}
    for idx, op in enumerate(ops):
        k, p, tgt = op.get("kind"), op.get("parameters") if isinstance(op.get("parameters"), dict) else {}, op.get("target")
        if k == "object_delete" and isinstance(tgt, str): deleted_at.setdefault(tgt, idx)
        elif k == "object_join":
            for src in p.get("sources") or ():
                if isinstance(src, str): deleted_at.setdefault(src, idx)
        if k in _WHOLE_MAT_KINDS:
            mk = _whole_mat_key(op)
            for r in ([tgt] if isinstance(tgt, str) else []) + list(p.get("also") or ()):
                bad_data.setdefault(r, []).append(idx) if mk is None else mat_events.setdefault(r, []).append((idx, mk))
        elif _mutates_data(k):
            for r in ([tgt] if isinstance(tgt, str) else []) + (list(p.get("sources") or ()) if k == "object_join" else []):
                bad_data.setdefault(r, []).append(idx)
        elif isinstance(tgt, str) and isinstance(k, str) and (
            k.startswith("modifier_") or k.startswith("constraint_") or k == "parent_set"
        ):
            obj_mutated_at.setdefault(tgt, idx)

    buckets = {}
    for idx, op in enumerate(ops):
        gh = _geom_hash(op, fast=True, environ=environ)
        if gh is None: continue
        ref = _norm_alias(op["parameters"]["alias"])
        mev = mat_events.get(ref, ())
        if bad_data.get(ref) or len(mev) > 1 or (op["kind"] == "mesh_from_data" and mev): continue
        buckets.setdefault((gh, mev[0][1] if mev else None), []).append(idx)

    rewrites, budget, instanced = {}, max_ops - n, 0
    for idxs in buckets.values():
        if len(idxs) < 2: continue
        pp = ops[idxs[0]]["parameters"]
        pref = _norm_alias(pp["alias"])
        pdel, pmat, pmut = deleted_at.get(pref, n + 1), (mat_events[pref][0][0] if mat_events.get(pref) else n + 1), obj_mutated_at.get(pref, n + 1)
        prot, psc = _rot_rad(pp), _v3(pp.get("scale"), _O3)
        for di in idxs[1:]:
            if pdel <= di or pmat < di or pmut < di: continue
            dp = ops[di]["parameters"]
            dal = dp["alias"].lstrip("$")
            dloc, drot, dsc = _v3(dp.get("location")), _rot_rad(dp), _v3(dp.get("scale"), _O3)
            need_rot, need_sc = not _vclose(drot, prot), not _vclose(dsc, psc)
            extra = 1 if (need_rot or need_sc) else 0
            if extra > budget: continue
            dup_p = {"source": pref, "alias": dal, "linked": True, "location": dloc}
            if isinstance(dp.get("name"), str) and dp["name"].strip(): dup_p["name"] = dp["name"]
            rep = [{"kind": "object_duplicate", "target": None, "parameters": dup_p}]
            if extra:
                tp = {"mode": "SET", **({"rotation": drot} if need_rot else {}), **({"scale": dsc} if need_sc else {})}
                rep.append({"kind": "transform", "target": "$" + dal, "parameters": tp})
            rewrites[di], budget, instanced = rep, budget - extra, instanced + 1

    if not rewrites: return ops, 0
    out = []
    for idx, op in enumerate(ops):
        out.extend(rewrites[idx]) if idx in rewrites else out.append(op)
    return out, instanced


def _local_aabb(kind, p, warnings, ref):
    if kind == "create_primitive":
        pr = p.get("primitive")
        if pr == "CUBE": h = float(p.get("size", 2.0)) * 0.5; return [-h, -h, -h], [h, h, h], True
        if pr in ("PLANE", "GRID"): h = float(p.get("size", 2.0)) * 0.5; return [-h, -h, 0.0], [h, h, 0.0], False
        if pr in ("UV_SPHERE", "ICO_SPHERE"): r = float(p.get("radius", 1.0)); return [-r, -r, -r], [r, r, r], True
        if pr == "CYLINDER": r, hz = float(p.get("radius", 1.0)), float(p.get("depth", 2.0)) * 0.5; return [-r, -r, -hz], [r, r, hz], True
        if pr == "CONE": r, hz = max(float(p.get("radius", 1.0)), float(p.get("radius_top", 0.0))), float(p.get("depth", 2.0)) * 0.5; return [-r, -r, -hz], [r, r, hz], True
        if pr == "CIRCLE": r = float(p.get("radius", 1.0)); return [-r, -r, 0.0], [r, r, 0.0], False
        if pr == "TORUS": R, m = float(p.get("major_radius", 1.0)) + float(p.get("minor_radius", 0.25)), float(p.get("minor_radius", 0.25)); return [-R, -R, -m], [R, R, m], True
        return [-0.5, -0.5, -0.5], [0.5, 0.5, 0.5], True
    if kind == "mesh_from_data":
        verts = p.get("verts")
        if not isinstance(verts, list) or len(verts) < 3:
            warnings.append(f"{ref}: degenerate mesh_from_data (< 3 vertices)"); return None, None, False
        us, lo, hi = float(p.get("unit_scale", 1.0)), [math.inf] * 3, [-math.inf] * 3
        for v in verts:
            if not isinstance(v, (list, tuple)) or len(v) != 3: continue
            for ax in range(3):
                val = float(v[ax]) * us
                if not math.isfinite(val): warnings.append(f"{ref}: non-finite vertex coordinate"); return None, None, False
                lo[ax], hi[ax] = min(lo[ax], val), max(hi[ax], val)
        return (lo, hi, False) if math.isfinite(lo[0]) else (None, None, False)
    if kind == "mesh_heightfield":
        sz = p.get("size") or [10.0, 10.0]
        hx, hy = float(sz[0]) * 0.5, float(sz[1]) * 0.5
        return [-hx, -hy, 0.0], [hx, hy, 0.0], False
    return None, None, False


def _world_aabb(lo, hi, loc, rot, scale):
    cx, sx, cy, sy, cz, sz = math.cos(rot[0]), math.sin(rot[0]), math.cos(rot[1]), math.sin(rot[1]), math.cos(rot[2]), math.sin(rot[2])
    m = ((cy * cz, sx * sy * cz - cx * sz, cx * sy * cz + sx * sz),
         (cy * sz, sx * sy * sz + cx * cz, cx * sy * sz - sx * cz), (-sy, sx * cy, cx * cy))
    wlo, whi = [math.inf] * 3, [-math.inf] * 3
    for ix in (lo[0], hi[0]):
        x = ix * scale[0]
        for iy in (lo[1], hi[1]):
            y = iy * scale[1]
            for iz in (lo[2], hi[2]):
                z = iz * scale[2]
                for a in range(3):
                    w = m[a][0] * x + m[a][1] * y + m[a][2] * z + loc[a]
                    wlo[a], whi[a] = min(wlo[a], w), max(whi[a], w)
    return wlo, whi


def analyze_proxy_bounds(operations):
    """Compute lightweight analytic AABBs and pre-realization warnings (NaN, zero scale, degeneracy)."""
    state, warnings = {}, []

    def _chk(ref, loc, rot, scale, solid):
        if any(not math.isfinite(v) for v in (*loc, *rot, *scale)):
            warnings.append(f"{ref}: non-finite transform value"); return False
        if any(abs(s) < 1e-6 for s in scale):
            warnings.append(f"{ref}: zero or near-zero scale {scale}")
            if solid: warnings.append(f"{ref}: degenerate zero-volume solid")
        elif any(s < 0.0 for s in scale): warnings.append(f"{ref}: negative scale {scale} may invert normals")
        if any(abs(v) > 1e4 for v in loc): warnings.append(f"{ref}: extreme world location {loc}")
        return True

    for op in operations:
        k, p = op.get("kind"), op.get("parameters") if isinstance(op.get("parameters"), dict) else {}
        if k in ("create_primitive", "mesh_from_data", "mesh_heightfield"):
            ref = _norm_alias(p.get("alias")) or f"op_{len(state)}"
            lo, hi, solid = _local_aabb(k, p, warnings, ref)
            if lo is None: continue
            loc, rot, sc = _v3(p.get("location")), _rot_rad(p), _v3(p.get("scale"), _O3)
            if solid and any(hi[a] - lo[a] < 1e-6 for a in range(3)):
                warnings.append(f"{ref}: degenerate zero-extent solid geometry")
            if _chk(ref, loc, rot, sc, solid):
                state[ref] = {"lo": lo, "hi": hi, "loc": loc, "rot": rot, "scale": sc, "solid": solid}
        elif k == "object_duplicate":
            src, dst = p.get("source"), _norm_alias(p.get("alias"))
            if dst and src in state:
                st = copy.deepcopy(state[src])
                if p.get("location") is not None: st["loc"] = _v3(p["location"], st["loc"])
                if _chk(dst, st["loc"], st["rot"], st["scale"], st["solid"]): state[dst] = st
        elif k == "transform" and op.get("target") in state:
            ref, st, delta = op["target"], state[op["target"]], str(p.get("mode") or "SET").upper() == "DELTA"
            for field, key, dflt, mul in (("location", "loc", _Z3, False), ("rotation", "rot", _Z3, False), ("scale", "scale", _O3, True)):
                if p.get(field) is not None:
                    v = _v3(p[field], dflt)
                    st[key] = ([st[key][a] * v[a] if mul else st[key][a] + v[a] for a in range(3)] if delta else v)
            _chk(ref, st["loc"], st["rot"], st["scale"], st["solid"])
        elif k == "object_delete": state.pop(op.get("target"), None)
        elif k == "object_join":
            for src in p.get("sources") or (): state.pop(src, None)

    slo, shi, objs = [math.inf] * 3, [-math.inf] * 3, {}
    for ref, st in state.items():
        wlo, whi = _world_aabb(st["lo"], st["hi"], st["loc"], st["rot"], st["scale"])
        for a in range(3): slo[a], shi[a] = min(slo[a], wlo[a]), max(shi[a], whi[a])
        if len(objs) < _MAX_PROXY_OBJECTS:
            objs[ref] = {"min": [round(v, 5) for v in wlo], "max": [round(v, 5) for v in whi],
                         "dims": [round(whi[a] - wlo[a], 5) for a in range(3)]}
    bounds = ({"min": [round(v, 5) for v in slo], "max": [round(v, 5) for v in shi],
               "dims": [round(shi[a] - slo[a], 5) for a in range(3)]} if math.isfinite(slo[0]) else None)
    return {"object_count": len(state), "scene_bounds": bounds, "min_z": bounds["min"][2] if bounds else None,
            "grounded": (abs(bounds["min"][2]) <= 1e-2) if bounds else None, "objects": objs, "warnings": warnings}


def optimize_program(operations, post=None, meta=None, *, max_ops=program_spec.MAX_OPERATIONS, environ=None):
    """Run all APVM Phase 2-A optimization passes and proxy bounds analysis."""
    ops_before = len(operations)
    ops, fused = fuse_transforms(operations)
    ops, coalesced = coalesce_materials(ops)
    ops, instanced = auto_instance_geometry(ops, max_ops=max_ops, environ=environ)
    proxy = analyze_proxy_bounds(ops)
    out_meta = dict(meta) if isinstance(meta, dict) else {}
    out_meta["optimizer"] = {"ops_before": ops_before, "ops_after": len(ops),
                             "transforms_fused": fused, "materials_coalesced": coalesced, "instanced_count": instanced}
    out_meta["proxy_summary"] = proxy
    return ops, (dict(post) if isinstance(post, dict) else {}), out_meta
