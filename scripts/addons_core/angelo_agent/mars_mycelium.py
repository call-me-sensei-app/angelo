# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""MARS-02 MYCELIUM: Parallel Spatial-Contract Multi-Zone Compiler & Atomic Merger (NO_NUMPY_OK).

Pure stdlib + Angelo spec modules (zero ``bpy``), cross-platform across macOS, Windows, and Linux.
Compiles spatial zones concurrently via ``ThreadPoolExecutor``, isolates ``$alias`` and object-name
namespaces, deduplicates shared ``palette`` / identical Principled materials across zones, verifies
AABB spatial contracts & grounding via ``apvm_optimizer``, and emits one atomic ``angelo_scene_program``
(or dependency-safe auto-chunked ``programs[]`` up to 6 x 128 = 768 ops).
"""

from concurrent.futures import ThreadPoolExecutor
import copy, json, math, re, time

from . import apvm_lite, apvm_optimizer, headless_session_batch, material_rules, perf_flags, program_spec

MAX_ZONES, MAX_OPS = 64, program_spec.MAX_OPERATIONS
MAX_BATCH_PROGRAMS = headless_session_batch.MAX_BATCH_PROGRAMS
MAX_CHUNKED_OPS = MAX_OPS * MAX_BATCH_PROGRAMS
_ALIAS_MAX_LEN, _NAME_MAX_LEN, _BOUNDS_EPS, _GROUND_EPS = 32, 64, 1e-4, 1e-3
_BOUNDS_MODES = frozenset({"WARN", "CLAMP", "STRICT"})
_OBJ_NAME_CREATORS = frozenset({
    "create_primitive", "create_object", "create_lathe", "create_sweep", "mesh_from_data", "mesh_profile",
    "mesh_parametric", "mesh_heightfield", "object_duplicate", "camera_create", "light_create", "generate",
    "anime_character_base", "anime_eye_kit", "anime_garment_fit", "anime_hair_style", "stylized_hair_spec",
    "armature_create",
})
_SHIFT_CREATORS = frozenset({
    "create_primitive", "create_object", "create_lathe", "create_sweep", "mesh_from_data", "mesh_profile",
    "mesh_parametric", "mesh_heightfield", "generate", "treegen_studio", "anime_character_base",
})
_CANONICAL_BSDF_KEYS = frozenset(material_rules.NEW_INPUTS.keys())
_REF_SCALAR_KEYS = headless_session_batch._REF_SCALAR_KEYS
_REF_LIST_KEYS = headless_session_batch._REF_LIST_KEYS
_NON_ALIAS_TEXT_KEYS = headless_session_batch._NON_ALIAS_TEXT_KEYS
_OPAQUE_PARAM_KEYS = headless_session_batch._OPAQUE_PARAM_KEYS


class MyceliumError(ValueError):
    """Raised when a spatial-zone contract, compilation, or merge fails."""


class MyceliumDisabledError(MyceliumError):
    """Raised when MARS-02 MYCELIUM is disabled via ``ANGELO_MARS_MYCELIUM=0``."""


def _fin(val, label):
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
        raise MyceliumError(f"Expected finite number for {label}")
    return float(val)


def _v3(val, label):
    if not isinstance(val, (list, tuple)) or len(val) != 3: raise MyceliumError(f"{label} must be a 3-number vector")
    return [_fin(val[0], label), _fin(val[1], label), _fin(val[2], label)]


def _parse_bounds(raw, zname):
    if raw is None: return None
    if not isinstance(raw, (list, tuple)) or len(raw) != 2:
        raise MyceliumError(f"Zone {zname!r} bounds must be [[minx,miny,minz],[maxx,maxy,maxz]]")
    lo, hi = _v3(raw[0], f"{zname}.bounds[0]"), _v3(raw[1], f"{zname}.bounds[1]")
    if any(lo[a] > hi[a] for a in range(3)): raise MyceliumError(f"Zone {zname!r} bounds has min > max")
    return [lo, hi]


def _make_zone_slugs(zones):
    seen, used, slugs = set(), set(), []
    for idx, z in enumerate(zones):
        if not isinstance(z, dict) or not isinstance(z.get("name"), str) or not z["name"].strip():
            raise MyceliumError(f"zones[{idx}] must be a dict with non-empty 'name'")
        name = z["name"].strip()
        if name in seen: raise MyceliumError(f"Duplicate zone name {name!r}")
        seen.add(name)
        base = re.sub(r"[^A-Za-z0-9_]+", "_", name).strip("_").lower()[:10] or f"z{idx}"
        cand, seq = base, 1
        while cand in used: seq += 1; cand = f"{base[:7]}_{seq}"
        used.add(cand); slugs.append((name, cand))
    return slugs


def _normalize_palette(palette):
    """Normalize friendly APVM-Lite or canonical BSDF palette dict into ``{name: bsdf_inputs}``."""
    if palette is None: return {}
    if not isinstance(palette, dict): raise MyceliumError("palette must be a dict mapping material names to BSDF specs")
    out = {}
    for raw_name, spec in palette.items():
        if not isinstance(raw_name, str) or not raw_name.strip() or not isinstance(spec, dict):
            raise MyceliumError(f"Invalid palette entry for {raw_name!r}")
        src = spec["inputs"] if isinstance(spec.get("inputs"), dict) and len(spec) == 1 else spec
        friendly, canonical = {}, {}
        for k, v in src.items():
            if v is None: continue
            if k in _CANONICAL_BSDF_KEYS:
                canonical[k] = apvm_lite._rgba(v) if k in ("Base Color", "Emission Color") else (_v3(v, k) if k == "Subsurface Radius" else _fin(v, k))
            else: friendly[k] = v
        if friendly:
            try: canonical.update(apvm_lite._bsdf_inputs(friendly))
            except apvm_lite.ApvmError as exc: raise MyceliumError(f"palette[{raw_name!r}]: {exc}") from None
        out[raw_name.strip()] = canonical
    return out


def _effective_bsdf_sig(inputs):
    merged = {**material_rules.NEW_INPUTS, **(inputs or {})}
    return json.dumps({k: ([round(float(x), 5) for x in v] if isinstance(v, (list, tuple)) else round(float(v), 5))
                       for k, v in merged.items()}, sort_keys=True, separators=(",", ":"))


def _alloc_ns_alias(prefix, raw_alias, used):
    clean = re.sub(r"[^A-Za-z0-9_]", "_", str(raw_alias).strip().lstrip("$")).strip("_") or "obj"
    cand = f"{prefix}{clean[:max(1, _ALIAS_MAX_LEN - len(prefix))]}"
    if not cand[0].isalpha(): cand = f"z_{cand[:_ALIAS_MAX_LEN - 2]}"
    seq = 1
    while cand in used:
        seq += 1; sfx = f"_{seq}"; cand = f"{prefix}{clean[:max(1, _ALIAS_MAX_LEN - len(prefix) - len(sfx))]}{sfx}"
    used.add(cand); return cand


def _rewrite_value(val, alias_map, *, depth=0):
    if isinstance(val, list): return [_rewrite_value(x, alias_map, depth=depth + 1) for x in val]
    if not isinstance(val, dict): return val
    out = {}
    for k, v in val.items():
        if k in ("alias", "camera_alias") or (depth > 0 and k in _OPAQUE_PARAM_KEYS): out[k] = v
        elif k == "values" and isinstance(v, dict):
            out[k] = {vk: (alias_map.get(vv, vv) if isinstance(vv, str) and vv in alias_map else
                           (_rewrite_value(vv, alias_map, depth=depth + 1) if isinstance(vv, (dict, list)) else vv))
                      for vk, vv in v.items()}
        elif k in _REF_SCALAR_KEYS and isinstance(v, str): out[k] = alias_map.get(v, v)
        elif k in _REF_LIST_KEYS and isinstance(v, list):
            out[k] = [alias_map.get(x, x) if isinstance(x, str) else _rewrite_value(x, alias_map, depth=depth + 1) for x in v]
        elif isinstance(v, str) and v.startswith("$") and k not in _NON_ALIAS_TEXT_KEYS and v in alias_map: out[k] = alias_map[v]
        elif depth < 3 and isinstance(v, (dict, list)): out[k] = _rewrite_value(v, alias_map, depth=depth + 1)
        else: out[k] = v
    return out


def _namespace_zone_ops(ops, post, slug, global_names):
    """Isolate every ``$alias`` -> ``$z_<slug>_<alias>`` and object ``name`` -> ``<slug>_<name>``."""
    prefix, used_aliases, alias_map, renamed = f"z_{slug}_", set(), {}, []
    for raw_op in ops:
        if not isinstance(raw_op, dict) or not isinstance(raw_op.get("kind"), str):
            raise MyceliumError(f"Zone {slug!r} contains malformed operation: {raw_op!r}")
        op = copy.deepcopy(raw_op)
        kind, params = op["kind"], (op.get("parameters") if isinstance(op.get("parameters"), dict) else {})
        if isinstance(op.get("target"), str) and op["target"] in alias_map: op["target"] = alias_map[op["target"]]
        params = _rewrite_value(params, alias_map, depth=0); op["parameters"] = params
        for akey in (("alias", "camera_alias") if kind == "scene_studio_setup" else ("alias",)):
            if isinstance(params.get(akey), str) and params[akey].strip():
                old = params[akey].strip().lstrip("$")
                new = _alloc_ns_alias(prefix, old, used_aliases)
                alias_map[f"${old}"] = f"${new}"; params[akey] = new
        for part in (params.get("parts") if isinstance(params.get("parts"), list) else ()):
            if isinstance(part, dict) and isinstance(part.get("alias"), str) and part["alias"].strip():
                old = part["alias"].strip().lstrip("$")
                new = _alloc_ns_alias(prefix, old, used_aliases)
                alias_map[f"${old}"] = f"${new}"; part["alias"] = new
        nkey = "object_name" if kind == "treegen_studio" else ("name" if kind in _OBJ_NAME_CREATORS else None)
        if nkey and isinstance(params.get(nkey), str) and params[nkey].strip():
            raw_n = params[nkey].strip()
            base_n = raw_n if raw_n.startswith(f"{slug}_") else f"{slug}_{raw_n}"
            cand, seq = base_n[:_NAME_MAX_LEN], 1
            while cand in global_names:
                seq += 1; sfx = f"_{seq}"; cand = f"{base_n[:_NAME_MAX_LEN - len(sfx)]}{sfx}"
            global_names.add(cand); params[nkey] = cand
        renamed.append(op)
    new_post = _rewrite_value(copy.deepcopy(post), alias_map, depth=0) if isinstance(post, dict) and post else {}
    return renamed, new_post, alias_map


def _shift_zone_ops(ops, delta, *, scale_factor=None, pivot=None):
    dx, dy, dz = float(delta[0]), float(delta[1]), float(delta[2])
    s, pv = (float(scale_factor) if scale_factor is not None else None), (pivot or [0.0, 0.0, 0.0])

    def _xform(loc):
        x, y, z = float(loc[0]), float(loc[1]), float(loc[2])
        if s is not None: x, y, z = pv[0] + (x - pv[0]) * s, pv[1] + (y - pv[1]) * s, pv[2] + (z - pv[2]) * s
        return [round(x + dx, 6), round(y + dy, 6), round(z + dz, 6)]

    for op in ops:
        k, p = op.get("kind"), op.get("parameters") or {}
        if k in _SHIFT_CREATORS:
            p["location"] = _xform(p.get("location") or [0.0, 0.0, 0.0])
            if s is not None: p["scale"] = [round(float(c) * s, 6) for c in (p.get("scale") or [1.0, 1.0, 1.0])]
        elif k == "object_duplicate" and p.get("location") is not None: p["location"] = _xform(p["location"])
        elif k == "transform" and str(p.get("mode") or "SET").upper() == "SET":
            if p.get("location") is not None: p["location"] = _xform(p["location"])
            if s is not None and p.get("scale") is not None: p["scale"] = [round(float(c) * s, 6) for c in p["scale"]]


def _check_and_fix_zone_spatial(ops, zname, bounds, ground_z, auto_ground, bounds_mode):
    proxy = apvm_optimizer.analyze_proxy_bounds(ops)
    sb = proxy.get("scene_bounds")
    rep = {"bounds_overflow": None, "ground_delta_z": None, "grounded": None, "auto_grounded_shift_z": 0.0, "clamped": False}
    if ground_z is not None and sb is not None:
        dz = float(ground_z) - float(sb["min"][2])
        if auto_ground and abs(dz) > _GROUND_EPS:
            _shift_zone_ops(ops, (0.0, 0.0, dz))
            proxy = apvm_optimizer.analyze_proxy_bounds(ops); sb = proxy.get("scene_bounds")
            rep["auto_grounded_shift_z"] = round(dz, 5)
            dz = float(ground_z) - float(sb["min"][2]) if sb else 0.0
        rep["ground_delta_z"], rep["grounded"] = round(dz, 5), abs(dz) <= _GROUND_EPS
    if bounds is not None and sb is not None:
        blo, bhi, alo, ahi = bounds[0], bounds[1], sb["min"], sb["max"]
        under, over = [max(0.0, blo[a] - alo[a]) for a in range(3)], [max(0.0, ahi[a] - bhi[a]) for a in range(3)]
        max_delta = max(*under, *over)
        if max_delta > _BOUNDS_EPS:
            ov = {"zone": zname, "declared_bounds": bounds, "actual_bounds": [alo, ahi],
                  "under": [round(u, 5) for u in under], "over": [round(o, 5) for o in over], "max_delta": round(max_delta, 5)}
            if bounds_mode == "STRICT":
                raise MyceliumError(f"Zone {zname!r} overflowed declared bounds by {max_delta:.4f}m (under={ov['under']}, over={ov['over']})")
            if bounds_mode == "CLAMP":
                adims, bdims = [ahi[a] - alo[a] for a in range(3)], [bhi[a] - blo[a] for a in range(3)]
                ratios = [bdims[a] / adims[a] for a in range(3) if adims[a] > bdims[a] + 1e-9 and adims[a] > 1e-9]
                s, piv = (min(ratios) if ratios else None), [(alo[a] + ahi[a]) * 0.5 for a in range(3)]
                nlo = [piv[a] + (alo[a] - piv[a]) * (s or 1.0) for a in range(3)]
                nhi = [piv[a] + (ahi[a] - piv[a]) * (s or 1.0) for a in range(3)]
                shift = [(blo[a] - nlo[a]) if nlo[a] < blo[a] else ((bhi[a] - nhi[a]) if nhi[a] > bhi[a] else 0.0) for a in range(3)]
                _shift_zone_ops(ops, shift, scale_factor=s, pivot=piv)
                proxy = apvm_optimizer.analyze_proxy_bounds(ops); rep["clamped"] = ov["clamped"] = True
            rep["bounds_overflow"] = ov
    rep["proxy"] = proxy
    return rep


def _compile_one_zone(idx, zone, slug, *, base_args, scene_handle, run_opt, auto_ground_default, bounds_mode_default, environ):
    t0, zname = time.perf_counter(), zone["name"].strip()
    has_script = isinstance(zone.get("script"), str) and bool(zone["script"].strip())
    has_ops = isinstance(zone.get("operations"), list) and len(zone["operations"]) > 0
    has_crdt = isinstance(zone.get("crdt_ops"), list) and len(zone["crdt_ops"]) > 0
    if int(has_script) + int(has_ops) + int(has_crdt) != 1: raise MyceliumError(f"Zone {zname!r} must provide exactly one of non-empty 'script', 'operations', or 'crdt_ops'")
    bounds = _parse_bounds(zone.get("bounds"), zname)
    ground_z = _fin(zone["ground_z"], f"{zname}.ground_z") if zone.get("ground_z") is not None else None
    auto_ground = bool(zone.get("auto_ground_z", auto_ground_default))
    bmode = str(zone.get("bounds_mode") or bounds_mode_default).strip().upper()
    if bmode not in _BOUNDS_MODES: raise MyceliumError(f"Zone {zname!r} bounds_mode must be one of {sorted(_BOUNDS_MODES)}")
    post, vm_steps = {}, 0
    if has_script:
        try: prog, zmeta = apvm_lite.compile_script_with_meta(zone["script"], base_args=base_args, optimize=False, environ=environ, scene_handle=scene_handle)
        except apvm_lite.ApvmError as exc: raise MyceliumError(f"Zone {zname!r} compile failed: {exc}") from None
        ops = [op for ch in prog["programs"] for op in ch["operations"]] if "programs" in prog else list(prog["operations"])
        post, vm_steps = prog.get("post") or {}, zmeta.get("vm_steps", 0)
    elif has_ops: ops = copy.deepcopy(zone["operations"])
    else: ops = []
    ops, fused = apvm_optimizer.fuse_transforms(ops) if (run_opt and ops) else (ops, 0)
    return {"index": idx, "name": zname, "slug": slug, "ops": ops, "post": post, "bounds": bounds,
            "ground_z": ground_z, "auto_ground": auto_ground, "bounds_mode": bmode, "vm_steps": vm_steps,
            "transforms_fused": fused, "compile_ms": round((time.perf_counter() - t0) * 1000.0, 3)}


def _reconcile_zone_materials(zones_data, norm_palette):
    """Hydrate shared palette & identical Principled materials across zones; isolate conflicting names."""
    canon = {k: (_effective_bsdf_sig(v), copy.deepcopy(v)) for k, v in norm_palette.items()}
    conflicts, zone_uses = [], {}
    for z in zones_data:
        slug, zname, local_rename = z["slug"], z["name"], {}
        for op in z["ops"]:
            k, p = op.get("kind"), (op.get("parameters") if isinstance(op.get("parameters"), dict) else {})
            if k == "material_principled" and apvm_optimizer._is_whole_principled(op):
                mname, inputs = p["name"], p.get("inputs") or {}
                if not inputs and mname in canon: p["inputs"] = copy.deepcopy(canon[mname][1])
                elif mname in canon:
                    if _effective_bsdf_sig(inputs) == canon[mname][0]: p["inputs"] = copy.deepcopy(canon[mname][1])
                    else:
                        new_m = f"{mname}__{slug}"[:_NAME_MAX_LEN]
                        local_rename[mname] = p["name"] = new_m; conflicts.append({"zone": zname, "original": mname, "renamed": new_m})
                else: canon[mname] = (_effective_bsdf_sig(inputs), copy.deepcopy(inputs))
                zone_uses.setdefault(p["name"], set()).add(zname)
            elif k == "material_assign" and not p.get("source") and not p.get("copy_as"):
                mname = p.get("material")
                if mname in local_rename: p["material"] = local_rename[mname]
                elif mname in canon and not p.get("face_indices") and p.get("face_selector") is None and p.get("slot", -1) in (-1, 0):
                    op["kind"] = "material_principled"
                    op["parameters"] = {"name": mname, "inputs": copy.deepcopy(canon[mname][1]), **({"also": p["also"]} if p.get("also") else {})}
                    zone_uses.setdefault(mname, set()).add(zname)
            elif k in ("node_graph_patch", "node_edit") and p.get("material") in local_rename:
                p["material"] = local_rename[p["material"]]
    return sorted(m for m, zs in zone_uses.items() if len(zs) >= 2), conflicts


def _detect_cross_zone_overlaps(zones_data):
    overlaps = []
    for i in range(len(zones_data)):
        sbi = zones_data[i]["spatial"]["proxy"].get("scene_bounds")
        if sbi is None: continue
        loi, hii = sbi["min"], sbi["max"]
        for j in range(i + 1, len(zones_data)):
            sbj = zones_data[j]["spatial"]["proxy"].get("scene_bounds")
            if sbj is None: continue
            loj, hij = sbj["min"], sbj["max"]
            ov = [min(hii[a], hij[a]) - max(loi[a], loj[a]) for a in range(3)]
            if all(v > _BOUNDS_EPS for v in ov):
                bi, bj = zones_data[i]["bounds"], zones_data[j]["bounds"]
                disjoint = (True if (bi is None or bj is None) else
                            not all(min(bi[1][a], bj[1][a]) - max(bi[0][a], bj[0][a]) > _BOUNDS_EPS for a in range(3)))
                overlaps.append({"zones": [zones_data[i]["name"], zones_data[j]["name"]],
                                 "overlap_dims": [round(v, 5) for v in ov], "overlap_volume": round(ov[0] * ov[1] * ov[2], 6),
                                 "overlap_box": [[round(max(loi[a], loj[a]), 5) for a in range(3)], [round(min(hii[a], hij[a]), 5) for a in range(3)]],
                                 "declared_disjoint": disjoint})
    return overlaps


def _op_aliases_touched(op):
    touched = set()
    if isinstance(op.get("target"), str) and op["target"].startswith("$"): touched.add(op["target"])
    p = op.get("parameters") if isinstance(op.get("parameters"), dict) else {}
    for ak in ("alias", "camera_alias"):
        if isinstance(p.get(ak), str) and p[ak].strip(): touched.add("$" + p[ak].strip().lstrip("$"))
    for k, v in p.items():
        if k in _OPAQUE_PARAM_KEYS: continue
        if isinstance(v, str) and v.startswith("$"): touched.add(v)
        elif isinstance(v, list):
            for x in v:
                if isinstance(x, str) and x.startswith("$"): touched.add(x)
                elif isinstance(x, dict) and isinstance(x.get("alias"), str): touched.add("$" + x["alias"].strip().lstrip("$"))
    return touched


def _chunk_dependency_safe(raw_ops, *, run_opt):
    """Partition >128 merged ops into <=6 self-contained dependency-closed chunks (<=128 ops each)."""
    n, parent, owner = len(raw_ops), list(range(len(raw_ops))), {}

    def _find(x):
        while parent[x] != x: parent[x] = parent[parent[x]]; x = parent[x]
        return x

    for idx, op in enumerate(raw_ops):
        for ref in _op_aliases_touched(op):
            if ref in owner:
                ra, rb = _find(owner[ref]), _find(idx)
                if ra != rb: parent[max(ra, rb)] = min(ra, rb)
            else: owner[ref] = idx
    groups = {}
    for idx in range(n): groups.setdefault(_find(idx), []).append(raw_ops[idx])
    chunks, cur, total_co, total_in = [], [], 0, 0

    def _flush(buf):
        nonlocal total_co, total_in
        c_ops, co = apvm_optimizer.coalesce_materials(buf)
        c_ops, ins = apvm_optimizer.auto_instance_geometry(c_ops, max_ops=MAX_OPS) if (run_opt and c_ops) else (c_ops, 0)
        chunks.append({"operations": c_ops}); total_co += co; total_in += ins

    for k in sorted(groups):
        grp = groups[k]
        if len(grp) > MAX_OPS: raise MyceliumError(f"Single connected dependency group has {len(grp)} ops (> {MAX_OPS})")
        if cur and len(cur) + len(grp) > MAX_OPS: _flush(cur); cur = []
        cur.extend(grp)
    if cur: _flush(cur)
    if len(chunks) > MAX_BATCH_PROGRAMS:
        raise MyceliumError(f"Merged scene requires {len(chunks)} chunks (max {MAX_BATCH_PROGRAMS} x {MAX_OPS} = {MAX_CHUNKED_OPS} ops)")
    return chunks, total_co, total_in


def _merge_posts(base_post, zone_posts):
    merged = copy.deepcopy(base_post) if isinstance(base_post, dict) else {}
    for zp in zone_posts:
        for pk, pv in (zp or {}).items():
            if pk in ("measure", "assert") and isinstance(pv, list): merged[pk] = list(merged.get(pk) or []) + copy.deepcopy(pv)
            elif pk in ("render", "export"):
                prev = merged.get(pk)
                items = (prev if isinstance(prev, list) else ([prev] if prev else [])) + (pv if isinstance(pv, list) else [pv])
                merged[pk] = items[0] if len(items) == 1 else items
            else: merged[pk] = copy.deepcopy(pv)
    return merged


def build_zone_contract_prompt(zone_name, *, bounds=None, ground_z=None, palette=None,
                               neighbor_bounds=None, objective="", extra_rules=None):
    """Build a compact spatial-contract prompt for a parallel MYCELIUM zone sub-worker."""
    lines = [f"MYCELIUM ZONE CONTRACT: {str(zone_name).strip()}"]
    if objective: lines.append(f"Objective: {str(objective).strip()}")
    if bounds is not None:
        lo, hi = _parse_bounds(bounds, str(zone_name))
        lines.append(f"Allowed AABB: min={lo}, max={hi}, dims={[round(hi[a] - lo[a], 4) for a in range(3)]} (do not overflow).")
    if ground_z is not None: lines.append(f"Ground plane Z: {float(ground_z):.4f}m (rest base cleanly on ground_z).")
    if neighbor_bounds: lines.append("Keep-out neighbor zones: " + ", ".join(f"{k}:{v}" for k, v in neighbor_bounds.items()) + ".")
    if palette: lines.append("Shared palette (reuse exact names for cross-zone dedup): " + ", ".join(sorted(_normalize_palette(palette))) + ".")
    lines.append("Author clean APVM-Lite script using local aliases freely (MYCELIUM isolates namespaces automatically).")
    lines.extend(f"- {str(r).strip()}" for r in (extra_rules or ()) if str(r).strip())
    return "\n".join(lines)


def compile_spatial_zones(zones, *, palette=None, max_workers=4, base_args=None, scene_handle=None,
                          auto_ground_z=False, bounds_mode="WARN", optimize=None, environ=None):
    """Compile spatial zones concurrently, verify spatial contracts, deduplicate materials, and emit atomic program."""
    if not perf_flags.mars_mycelium(environ):
        raise MyceliumDisabledError("MARS-02 MYCELIUM is disabled via ANGELO_MARS_MYCELIUM=0")
    t0 = time.perf_counter()
    if not isinstance(zones, (list, tuple)) or not (1 <= len(zones) <= MAX_ZONES):
        raise MyceliumError(f"zones must be a non-empty list of 1-{MAX_ZONES} spatial zone specs")
    norm_palette, zone_slugs = _normalize_palette(palette), _make_zone_slugs(zones)
    run_opt = perf_flags.p2_cpp_cad_bridge(environ) if optimize is None else bool(optimize)
    scn_h = apvm_lite._infer_scene_handle(base_args, scene_handle)
    workers = max(1, min(int(max_workers or 1), len(zones), 16))
    kw = {"base_args": base_args, "scene_handle": scn_h, "run_opt": run_opt,
          "auto_ground_default": auto_ground_z, "bounds_mode_default": bounds_mode, "environ": environ}
    if workers == 1:
        compiled = [_compile_one_zone(i, zones[i], zone_slugs[i][1], **kw) for i in range(len(zones))]
    else:
        compiled = [None] * len(zones)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for fut, idx in {pool.submit(_compile_one_zone, i, zones[i], zone_slugs[i][1], **kw): i for i in range(len(zones))}.items():
                compiled[idx] = fut.result()

    global_names = set()
    for z in compiled:
        z["ops"], z["post"], z["alias_map"] = _namespace_zone_ops(z["ops"], z["post"], z["slug"], global_names)
        z["spatial"] = _check_and_fix_zone_spatial(z["ops"], z["name"], z["bounds"], z["ground_z"], z["auto_ground"], z["bounds_mode"])

    shared_mats, mat_conflicts = _reconcile_zone_materials(compiled, norm_palette)
    overlaps = _detect_cross_zone_overlaps(compiled)
    from . import jupiter_auto_wiring as _jaw
    crdt_merge = _jaw.merge_zone_crdt_ops(zones, environ=environ)
    raw_merged = [op for z in compiled for op in z["ops"]] + (crdt_merge["operations"] if crdt_merge else [])
    if not raw_merged: raise MyceliumError("Merged spatial zones emitted 0 operations")

    opt_ops, coalesced = apvm_optimizer.coalesce_materials(raw_merged)
    opt_ops, instanced = apvm_optimizer.auto_instance_geometry(opt_ops, max_ops=MAX_CHUNKED_OPS) if (run_opt and opt_ops) else (opt_ops, 0)
    if len(opt_ops) > MAX_CHUNKED_OPS:
        raise MyceliumError(f"Merged scene exceeds maximum chunked budget ({MAX_CHUNKED_OPS}, got {len(opt_ops)})")

    base, chunked_count = (dict(base_args) if isinstance(base_args, dict) else {}), 0
    if len(opt_ops) <= MAX_OPS:
        carry = ("on_error", "detail", "max_bytes", "rollback", "read_set", "write_set", "expected_checks", "post_views", "restore_checkpoint")
        prog = {"mode": base.get("mode", "APPLY"), "operations": opt_ops, **{k: copy.deepcopy(base[k]) for k in carry if k in base and base[k] is not None}}
        emitted_ops = len(opt_ops)
    else:
        chunks, coalesced, instanced = _chunk_dependency_safe(raw_merged, run_opt=run_opt)
        for ck in ("expected_checks", "post_views"):
            if base.get(ck) is not None: chunks[-1][ck] = copy.deepcopy(base[ck])
        carry = ("on_error", "detail", "max_bytes", "rollback", "restore_checkpoint")
        prog = {"mode": base.get("mode", "APPLY"), "programs": chunks, **{k: copy.deepcopy(base[k]) for k in carry if k in base and base[k] is not None}}
        chunked_count, emitted_ops = len(chunks), sum(len(ch["operations"]) for ch in chunks)

    merged_post = _merge_posts(base.get("post"), [z["post"] for z in compiled])
    if merged_post: prog["post"] = merged_post
    overflows = [z["spatial"]["bounds_overflow"] for z in compiled if z["spatial"]["bounds_overflow"] is not None]
    ungrounded = [{"zone": z["name"], "ground_z": z["ground_z"], "delta_z": z["spatial"]["ground_delta_z"]}
                  for z in compiled if z["spatial"]["grounded"] is False]
    warnings = (
        [f"Zone {ov['zone']!r} overflowed declared bounds by {ov['max_delta']}m" for ov in overflows]
        + [f"Cross-zone AABB overlap: {ov['zones'][0]!r} <-> {ov['zones'][1]!r} (vol={ov['overlap_volume']})" for ov in overlaps]
        + [f"Zone {ug['zone']!r} off ground_z={ug['ground_z']} by {ug['delta_z']}m" for ug in ungrounded]
    )
    dt_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    perf_flags.record_trace(
        "mars_mycelium", dt_ms, tool="angelo_scene_program",
        extra={"zones": len(compiled), "workers": workers, "raw_ops": len(raw_merged), "emitted_ops": emitted_ops,
               "chunks": chunked_count, "materials_coalesced": coalesced, "overflows": len(overflows), "overlaps": len(overlaps)},
        environ=environ,
    )
    return {
        "ok": True, "program": prog,
        "zones": [{"name": z["name"], "slug": z["slug"], "ops": len(z["ops"]), "aliases": dict(z["alias_map"]),
                   "bounds": z["bounds"], "ground_z": z["ground_z"], "scene_bounds": z["spatial"]["proxy"].get("scene_bounds"),
                   "grounded": z["spatial"]["grounded"], "ground_delta_z": z["spatial"]["ground_delta_z"],
                   "auto_grounded_shift_z": z["spatial"]["auto_grounded_shift_z"], "clamped": z["spatial"]["clamped"],
                   "compile_ms": z["compile_ms"]} for z in compiled],
        "spatial_contract": {"ok": not (overflows or overlaps or ungrounded), "bounds_overflows": overflows,
                             "cross_zone_overlaps": overlaps, "ungrounded_zones": ungrounded, "warnings": warnings},
        "materials": {"palette": sorted(norm_palette), "shared_across_zones": shared_mats,
                      "coalesced_ops": coalesced, "conflicts_renamed": mat_conflicts},
        "stats": {"zones": len(compiled), "workers": workers, "raw_ops": len(raw_merged), "emitted_ops": emitted_ops,
                  "chunked_programs": chunked_count, "instanced_count": instanced,
                  "transforms_fused": sum(z["transforms_fused"] for z in compiled), "compile_ms": dt_ms},
    }


def compile_spatial_zones_to_program(zones, **kwargs):
    """Convenience wrapper returning only the merged ``angelo_scene_program`` payload."""
    return compile_spatial_zones(zones, **kwargs)["program"]
