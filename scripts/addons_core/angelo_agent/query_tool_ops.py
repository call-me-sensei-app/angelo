# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender main-thread read-only executor for ``angelo_query``.

Dispatches 1-16 batched query items to existing read owners (``scene_queries``,
``scene_settings``, ``data_read``, ``blend_file``, ``scene_validation``), adds
``ASSEMBLY`` custom-property scanning and live ``NODE_TYPE`` socket introspection,
rounds floats via ``handles_v2.round_payload``, and returns ``observed_objects``.
"""

import hashlib, json, time  # noqa: E401
from itertools import islice

from . import handles_v2, headless_read_helpers as _read_helpers, v330_tools_registry
from .query_tool_spec import validate_query
from .refusal_codes import RefusalError, refusal_code

_ASSEMBLY_ROOT_KEYS = ("_angelo_assembly_root", "_angelo_assembly_id")
_ASSEMBLY_MEMBER_KEY = "_angelo_assembly_key"


def _record_observed(observed_map, handle, revision=None, *, name=None, obj_type=None, omitted=None, limitations=None):
    """Record a long-handle observation without downgrading an exact revision to None."""
    if not isinstance(handle, str) or not handles_v2.LONG_HANDLE_RE.fullmatch(handle): return
    prev = observed_map.get(handle)
    has_exact = isinstance(revision, str) and bool(handles_v2.FULL_REVISION_RE.fullmatch(revision))
    if prev is not None and prev.get("revision_exact") is True and not has_exact: return
    entry = {"handle": handle}
    if name is not None: entry["name"] = str(name)[:128]
    if obj_type is not None: entry["type"] = str(obj_type)
    if has_exact:
        entry.update(object_revision=revision, revision_exact=True)
    else:
        entry["revision_exact"] = False
        if isinstance(omitted, dict): entry["revision_omitted"] = dict(omitted)
        elif isinstance(omitted, str) and omitted: entry["revision_omitted"] = {"reason": omitted}
        if isinstance(limitations, list) and limitations:
            entry["revision_limitations"] = [str(c)[:64] for c in limitations if isinstance(c, str)][:8]
    observed_map[handle] = entry


def _record_scene(observed_scene, handle, revision=None, omitted=None):
    if not isinstance(handle, str) or not handles_v2.LONG_HANDLE_RE.fullmatch(handle): return
    has_exact = isinstance(revision, str) and bool(handles_v2.FULL_REVISION_RE.fullmatch(revision))
    if observed_scene.get("revision") and not has_exact: return
    observed_scene["handle"] = handle
    if has_exact:
        observed_scene["revision"] = revision
        observed_scene.pop("revision_omitted", None)
    elif isinstance(omitted, dict):
        observed_scene["revision_omitted"] = dict(omitted)


def _harvest_query_rows(observed_map, legacy_tool, result):
    from . import query_observations
    rows = query_observations.query_rows(legacy_tool, result)
    if not rows: return
    src = result.get("objects") if isinstance(result.get("objects"), list) else [result]
    meta = {r["object"]: (r.get("name"), r.get("type"), r.get("revision_limitations"))
            for r in src if isinstance(r, dict) and isinstance(r.get("object"), str)}
    for handle, revision, omitted in rows:
        name, obj_type, limitations = meta.get(handle, (None, None, None))
        _record_observed(observed_map, handle, revision, name=name, obj_type=obj_type, omitted=omitted, limitations=limitations)


def _paged_search(window, base_args, offset, limit, observed_map, *, harvest=True):
    from . import scene_queries
    if offset == 0 or "cursor" in base_args:
        res = scene_queries.execute(window, "angelo_scene_search", dict(base_args, limit=limit))
        objs = list(res.get("objects") or ())
        if harvest: _harvest_query_rows(observed_map, "angelo_scene_search", res)
        page = res.get("page") if isinstance(res.get("page"), dict) else {}
        total = page.get("total") if type(page.get("total")) is int else None
        page_off = page.get("offset", 0) if type(page.get("offset")) is int else 0
        has_more = (page_off + len(objs) < total) if total is not None else bool(res.get("next_cursor"))
        return res, objs, bool(res.get("truncated")) or has_more, total, page_off + len(objs)
    page_limit = min(100, offset + limit)
    collected, seen, cur, seen_cursors, last_res, total, scan_trunc = [], 0, None, set(), {}, None, False
    for _ in range(min(200, (offset + limit) // max(1, page_limit) + 3)):
        call_args = dict(base_args, limit=page_limit, **({} if cur is None else {"cursor": cur}))
        last_res = scene_queries.execute(window, "angelo_scene_search", call_args)
        scan_trunc = scan_trunc or bool(last_res.get("truncated"))
        page = last_res.get("page") if isinstance(last_res.get("page"), dict) else {}
        if type(page.get("total")) is int: total = page["total"]
        chunk = list(last_res.get("objects") or ())
        start, end = max(0, offset - seen), min(len(chunk), offset + limit - seen)
        if start < end: collected.extend(chunk[start:end])
        seen += len(chunk)
        nxt = last_res.get("next_cursor")
        if len(collected) >= limit or not chunk or not isinstance(nxt, str) or nxt in seen_cursors: break
        seen_cursors.add(nxt); cur = nxt
    if harvest and collected:
        _harvest_query_rows(observed_map, "angelo_scene_search", dict(last_res, objects=collected))
    has_more = ((offset + len(collected) < total) if total is not None
                else (bool(last_res.get("next_cursor")) or seen > offset + len(collected)))
    return last_res, collected, scan_trunc or has_more, total, seen


def _exec_summary(window, item, observed_map, observed_scene):
    from . import scene_queries, scene_settings
    from .scene_read_values import label
    scene, layer = window.scene, window.view_layer
    active = getattr(getattr(layer, "objects", None), "active", None)
    keep = set(item["fields"]) if item.get("fields") else None
    type_counts = {}
    for obj in islice(scene.objects, scene_queries.MAX_OBJECTS):
        t = getattr(obj, "type", "UNKNOWN")
        type_counts[t] = type_counts.get(t, 0) + 1
    types = list(item.get("types") or ())
    if "object_type" in item and item["object_type"] not in types: types.append(item["object_type"])
    search_res, objects, truncated = {}, [], False
    if keep is None or bool(keep & {"objects", "truncated", "observation_token"}):
        s_args = {"query": "", "types": types, "coverage": "PAGE", **({"collection": item["collection"]} if "collection" in item else {})}
        search_res, objects, truncated, _, _ = _paged_search(
            window, s_args, item.get("offset", 0), item["limit"], observed_map, harvest=(keep is None or "objects" in keep))
    s_handle, s_rev = scene_settings.scene_handle(scene), None
    if keep is None or "scene_settings" in keep:
        try:
            s_rev = scene_settings.settings_revision(scene)
            _record_observed(observed_map, s_handle, s_rev, name=scene.name, obj_type="SCENE")
            _record_scene(observed_scene, s_handle, s_rev)
        except Exception: pass  # noqa: BLE001
    summary = {
        "scene": label(scene.name), "scene_handle": s_handle, "frame_current": int(getattr(scene, "frame_current", 1)),
        "mode": getattr(active, "mode", "OBJECT") if active is not None else "OBJECT",
        "active_object": scene_queries.object_handle(active) if active is not None else None,
        "object_count": len(scene.objects), "selected_count": len(getattr(getattr(layer, "objects", None), "selected", ())),
        "type_counts": type_counts, "objects": objects, "truncated": truncated,
        "observation_token": search_res.get("observation_token"),
    }
    if s_rev is not None: summary["scene_settings"] = {"handle": s_handle, "revision": s_rev}
    return {k: v for k, v in summary.items() if k in keep} if keep is not None else summary


def _exec_search(window, item, observed_map):
    args = {"query": item.get("pattern", ""), "types": list(item.get("types") or ()), "coverage": item.get("coverage", "SCENE")}
    for key in ("collection", "modifier", "material", "selected", "visible", "cursor"):
        if key in item: args[key] = item[key]
    offset, limit = item.get("offset", 0), item["limit"]
    last_res, objs, truncated, total, chunk_end = _paged_search(window, args, offset, limit, observed_map)
    if item.get("fields"):
        keep = set(item["fields"]) | {"object", "handle"}
        objs = [({k: v for k, v in row.items() if k in keep} if isinstance(row, dict) else row) for row in objs]
    result = dict(last_res, objects=objs, truncated=truncated)
    if offset > 0 or isinstance(result.get("page"), dict):
        page_info = dict(result.get("page") or {}, offset=offset, limit=limit, returned=len(objs))
        if total is not None: page_info["total"] = total
        result["page"] = page_info
    if offset > 0 and chunk_end != offset + len(objs): result["next_cursor"] = None
    return result


def _exec_object(window, item, observed_map, controller=None):
    from . import scene_queries
    target_h = _read_helpers.resolve_read_target(window, item["target"])[1] if "target" in item else None
    targets_h = [_read_helpers.resolve_read_target(window, t)[1] for t in item["targets"]] if "targets" in item else None
    args = {"sections": list(item["fields"]), "limit": item["limit"],
            **({"object": target_h} if target_h is not None else {"objects": targets_h})}
    if "frames" in item: args["frames"] = list(item["frames"])
    result = scene_queries.execute(window, "angelo_scene_object", args)
    if "frames" in item and target_h is not None:
        try:
            from .motion_facts import motion_at_frames
            from .view_policy import mode_of
            result["at_frames"] = motion_at_frames(window, target_h, item["frames"], mode_of(controller))
        except Exception: pass  # noqa: BLE001
    _harvest_query_rows(observed_map, "angelo_scene_object", result)
    return result


def _exec_relationships(window, item, observed_map):
    from . import scene_queries
    _obj, target_h = _read_helpers.resolve_read_target(window, item["target"])
    args = {"object": target_h, "direction": item["direction"], "kinds": list(item["fields"]), "limit": item["limit"],
            **({"cursor": item["cursor"]} if "cursor" in item else {})}
    result = scene_queries.execute(window, "angelo_scene_relationships", args)
    _record_observed(observed_map, target_h, omitted={"reason": "NOT_OFFERED"})
    return result


def _exec_delta(window, item, observed_map):
    from . import query_observations, scene_queries
    args = {"observation_token": item["observation_token"], "limit": item["limit"],
            **({"cursor": item["cursor"]} if "cursor" in item else {})}
    result = scene_queries.execute(window, "angelo_scene_delta", args)
    for row in result.get("changes") or ():
        if not isinstance(row, dict) or row.get("change") in ("REMOVED", "NO_LONGER_OBSERVED"): continue
        obj_info = row.get("object")
        if isinstance(obj_info, dict) and isinstance(obj_info.get("object"), str):
            exact = obj_info.get("revision_exact") is True and not (obj_info.get("revision_limitations") or [])
            rev = obj_info.get("object_revision") if exact else None
            om = None if exact else query_observations._omitted("angelo_scene_delta", obj_info)
            _record_observed(observed_map, obj_info["object"], rev, name=obj_info.get("name"),
                             obj_type=obj_info.get("type"), omitted=om, limitations=obj_info.get("revision_limitations"))
        elif isinstance(obj_info, str):
            rev = row.get("object_revision") if row.get("revision_exact", True) is not False else None
            _record_observed(observed_map, obj_info, rev, name=row.get("name"), obj_type=row.get("type"),
                             omitted=None if rev else {"reason": "NOT_OFFERED"})
    return result


def _exec_settings(window, item, observed_map, observed_scene):
    from . import scene_settings
    result = scene_settings.execute(window, {})
    _record_observed(observed_map, result.get("handle"), result.get("revision"),
                     name=result.get("name"), obj_type="SCENE", omitted=result.get("revision_omitted"))
    _record_scene(observed_scene, result.get("handle"), result.get("revision"), result.get("revision_omitted"))
    fields = item.get("fields")
    if fields and isinstance(result.get("values"), dict):
        keep = set(fields)
        result = dict(result, values={k: v for k, v in result["values"].items() if k in keep})
    return result


def _exec_data_path(window, item):
    from . import data_read
    return data_read.execute(window, {k: item[k] for k in ("path", "offset", "limit", "depth")})


def _exec_blend_file(window, item, workspace, *, single=False):
    from . import blend_file
    from .studio_agent import StudioPending
    args = {"file": item.get("file", ""), "offset": item["offset"], "limit": item["limit"],
            **({"list": item["list"]} if "list" in item else {})}
    result = blend_file.execute(window, args, workspace)
    if isinstance(result, StudioPending):
        if single: return result
        cancel = getattr(result, "cancel", None)
        if callable(cancel):
            try: cancel()
            except Exception: pass  # noqa: BLE001
        return {"pending": True, "readable": None, "note": "External .blend inspection requires standalone angelo_blend_file call"}
    if not isinstance(result, dict):
        return {"pending": True, "readable": None, "note": "External .blend inspection requires standalone angelo_blend_file call"}
    return result


def _exec_verify(window, item, observed_map, observed_scene):
    from . import scene_queries, scene_settings, scene_validation
    from .validation_spec import check_references
    checks = item["checks"]
    if "read_set" in item:
        read_set = item["read_set"]
    else:
        scene = window.scene
        s_handle, read_set = scene_settings.scene_handle(scene), []
        for handle in list(dict.fromkeys(ref for check in checks for ref in check_references(check))):
            if handle == s_handle:
                rev = scene_settings.settings_revision(scene)
                _record_observed(observed_map, handle, rev, name=scene.name, obj_type="SCENE")
                _record_scene(observed_scene, handle, rev)
            else:
                obj = scene_queries.resolve_object(window, handle)
                rev = scene_queries.object_revision(window, obj)
                _record_observed(observed_map, handle, rev, name=obj.name, obj_type=obj.type)
            read_set.append({"handle": handle, "revision": rev})
    return scene_validation.execute(window, "angelo_scene_verify", {"read_set": read_set, "checks": checks})


def _exec_assembly(window, item, observed_map):
    from . import scene_queries
    from .scene_read_values import label
    filter_id, filter_target = item.get("assembly_id"), item.get("target")
    if filter_target is not None:
        obj, filter_h = _read_helpers.resolve_read_target(window, filter_target)
        membership = _read_helpers.assembly_membership(obj)
        if membership is None:
            return {"assemblies": [], "assembly_count": 0, "target": filter_h, "found": False,
                    "note": "Target object carries neither _angelo_assembly_root nor _angelo_assembly_key"}
        filter_id = filter_id or membership[0]
    grouped = {}
    for obj in islice(window.scene.objects, scene_queries.MAX_OBJECTS):
        info = _read_helpers.assembly_membership(obj)
        if info is not None and (filter_id is None or info[0] == filter_id):
            grouped.setdefault(info[0], []).append((obj, info[1], info[2]))
    offset, limit, assemblies = item["offset"], item["limit"], []
    for asm_id in sorted(grouped):
        raw_members = sorted(grouped[asm_id], key=lambda r: (not r[2], r[1], str(r[0].name)))
        total_members, page = len(raw_members), raw_members[offset : offset + limit]
        members_out, rev_pairs, root_entry, all_exact = [], [], None, True
        for obj, member_key, is_root in page:
            handle = scene_queries.object_handle(obj)
            row = {"handle": handle, "name": label(obj.name), "type": obj.type, "assembly_key": member_key, "is_root": is_root}
            parent = getattr(obj, "parent", None)
            if parent is not None: row["parent"] = scene_queries.object_handle(parent)
            try:
                rev = scene_queries.object_revision(window, obj)
                row["object_revision"] = rev
                rev_pairs.append((handle, member_key, rev))
                _record_observed(observed_map, handle, rev, name=obj.name, obj_type=obj.type)
            except (scene_queries.SceneQueryError, RuntimeError, AttributeError, ValueError) as err:
                all_exact = False
                omitted = {"reason": "UNSUPPORTED", "detail": str(err)[:160]}
                row["revision_omitted"] = omitted
                _record_observed(observed_map, handle, None, name=obj.name, obj_type=obj.type, omitted=omitted)
            members_out.append(row)
            if is_root and root_entry is None: root_entry = dict(row)
        asm_rev = hashlib.sha256(json.dumps(sorted(rev_pairs), separators=(",", ":")).encode("utf-8")).hexdigest() \
            if (all_exact and offset == 0 and len(page) == total_members and rev_pairs) else None
        assemblies.append({"assembly_id": asm_id, "root": root_entry, "member_count": total_members, "offset": offset,
                           "returned": len(members_out), "truncated": offset + len(members_out) < total_members,
                           "assembly_revision": asm_rev, "members": members_out})
    return {"assemblies": assemblies, "assembly_count": len(assemblies), "found": bool(assemblies)}


def introspect_node_types(*, node_type=None, node_types=None, pattern="", family="ALL", limit=16, bpy_module=None):
    """Read-only Blender 5.3 ``NODE_TYPE`` socket & property introspection (live temp tree or offline fallback)."""
    fam_filter, lim = str(family or "ALL").upper(), max(1, min(64, int(limit)))
    explicit = [node_type] if node_type else (list(node_types) if node_types else None)
    bpy = bpy_module
    if bpy is None:
        try: import bpy  # noqa: PLC0415
        except ImportError: bpy = None
    if not (bpy is not None and hasattr(bpy, "data") and hasattr(bpy.data, "node_groups") and hasattr(bpy, "types")):
        return v330_tools_registry.offline_introspect_node_types(explicit=explicit, pattern=pattern, family=fam_filter, limit=lim)
    pat_low = str(pattern or "").strip().lower()
    sub_py = getattr(getattr(bpy.types, "Node", None), "bl_rna_get_subclass_py", None)
    is_custom_py = lambda n: bool(callable(sub_py) and sub_py(n) is not None)
    if explicit is not None: targets, total_matched = explicit, len(explicit)
    else:
        cands = []
        for attr in dir(bpy.types):
            if attr in v330_tools_registry.ABSTRACT_NODES or not attr.startswith(v330_tools_registry.NODE_ID_PREFIXES) or is_custom_py(attr): continue
            nf = v330_tools_registry.node_family_of(attr)
            if v330_tools_registry.node_policy_flags(attr, nf)[0] or (fam_filter != "ALL" and nf not in (fam_filter, "ALL")): continue
            cls = getattr(bpy.types, attr, None)
            lbl = str(getattr(cls, "bl_label", "") or getattr(getattr(cls, "bl_rna", None), "name", "") or attr)
            if v330_tools_registry.match_node_pattern(attr, lbl, pat_low): cands.append(attr)
        cands.sort(key=lambda n: (n.lower() != pat_low, not n.lower().startswith(pat_low), n))
        total_matched, targets = len(cands), cands[:lim]
    tree_map = {"SHADER": "ShaderNodeTree", "GEOMETRY": "GeometryNodeTree", "COMPOSITOR": "CompositorNodeTree"}
    grouped, results_by_name, missing, unknown, denied_names = {}, {}, [], [], []
    for name in targets:
        nf = v330_tools_registry.node_family_of(name)
        if v330_tools_registry.node_policy_flags(name, nf)[0]:
            denied_names.append(name)
            if explicit is not None: results_by_name[name] = {"bl_idname": name, "family": nf, "found": False, "denied": True, "generic_admitted": False, "error": "Node type is denied for live introspection"}
            continue
        if not isinstance(name, str) or name in v330_tools_registry.ABSTRACT_NODES or not name.startswith(v330_tools_registry.NODE_ID_PREFIXES) or is_custom_py(name):
            unknown.append(name)
            if explicit is not None: results_by_name[name] = {"bl_idname": name, "family": nf, "found": False, "denied": False, "generic_admitted": False, "error": "Node type is not an allowed built-in node"}
            continue
        grouped.setdefault(fam_filter if (nf in ("ALL", "UNKNOWN") and fam_filter in tree_map) else (nf if nf in tree_map else "SHADER"), []).append(name)
    for t_fam, names in grouped.items():
        tmp = bpy.data.node_groups.new("__angelo_introspect_tmp", tree_map[t_fam])
        try:
            for name in names:
                try: results_by_name[name] = v330_tools_registry.read_live_node_spec(tmp.nodes.new(name), name, t_fam)
                except Exception as err:  # noqa: BLE001
                    missing.append(name)
                    if explicit is not None: results_by_name[name] = {"bl_idname": name, "found": False, "error": str(err)[:160], "denied": False, "generic_admitted": False}
        finally: bpy.data.node_groups.remove(tmp)
    ordered = [results_by_name[n] for n in targets if n in results_by_name]
    unmatched = len(missing) + len(unknown) + len(denied_names)
    return {"source": "live_blender", "family": fam_filter, "total_matched": max(0, total_matched - (unmatched if explicit else 0)),
            "nodes": ordered, **({"missing": missing} if missing else {}),
            **({"unknown": unknown} if unknown else {}), **({"denied": denied_names} if denied_names else {})}


def _exec_system_readiness(window, item):
    from . import system_readiness
    return system_readiness.snapshot(item.get("domains"), scene=getattr(window, "scene", None), verbose=bool(item.get("verbose", False)))

def _exec_slice(item):
    from . import context_budget
    return context_budget.default_store().slice_ref(item["ref"], item.get("path", ""), offset=item.get("offset", 0), limit=item.get("limit", 50))

def _exec_assertions(window, item, workspace=None):
    from . import scene_assertions
    return scene_assertions.run_assertions(window, item["checks"], workspace_root=getattr(workspace, "root", None) if workspace is not None else None)

def _exec_scene_diff(window, item):
    from . import scene_diff_checkpoints as sdc
    against = item.get("against")
    if isinstance(against, str):
        if against.startswith("__save__:"): return sdc.save_checkpoint(window, against[len("__save__:"):])
        if against.startswith("__restore__:"): return sdc.restore_checkpoint(window, against[len("__restore__:"):])
        if against == "__hydra_batch__" or against.startswith("__hydra_batch__:"):
            from . import mars_hydra_worker as mhw; return mhw.run_worker_hydra_batch(window, mhw.load_ipc_spec(against, item))
        if against == "__diff_lookdev_gpu__" or against.startswith("__diff_lookdev_gpu__:"):
            from . import mars_hydra_worker as mhw; return mhw.run_worker_diff_lookdev_gpu(window, mhw.load_ipc_spec(against, item))
    return sdc.query_scene_diff(window, against=against)

def _dispatch_one(window, item, observed_map, observed_scene, workspace, controller, *, single=False):
    kind = item["kind"]
    dispatch = {
        "SUMMARY": lambda: _exec_summary(window, item, observed_map, observed_scene), "SEARCH": lambda: _exec_search(window, item, observed_map),
        "OBJECT": lambda: _exec_object(window, item, observed_map, controller=controller), "RELATIONSHIPS": lambda: _exec_relationships(window, item, observed_map),
        "DELTA": lambda: _exec_delta(window, item, observed_map), "SETTINGS": lambda: _exec_settings(window, item, observed_map, observed_scene),
        "DATA_PATH": lambda: _exec_data_path(window, item), "BLEND_FILE": lambda: _exec_blend_file(window, item, workspace, single=single),
        "VERIFY": lambda: _exec_verify(window, item, observed_map, observed_scene), "ASSEMBLY": lambda: _exec_assembly(window, item, observed_map),
        "NODE_TYPE": lambda: introspect_node_types(node_type=item.get("node_type"), node_types=item.get("node_types"),
                                                   pattern=item.get("pattern", ""), family=item.get("family", "ALL"), limit=item.get("limit", 16)),
        "SYSTEM_READINESS": lambda: _exec_system_readiness(window, item), "SLICE": lambda: _exec_slice(item),
        "ASSERTIONS": lambda: _exec_assertions(window, item, workspace=workspace), "SCENE_DIFF": lambda: _exec_scene_diff(window, item),
    }
    if kind not in dispatch: raise ValueError("Unsupported query kind: %s" % kind)
    return dispatch[kind]()


def execute(window, arguments, *, workspace=None, controller=None):
    """Execute 1-16 read-only ``angelo_query`` items in one main-thread snapshot."""
    from . import scene_queries
    from .studio_agent import StudioPending
    checked = validate_query("angelo_query", arguments)
    scene_queries._main_thread()
    if workspace is None and controller is not None: workspace = getattr(controller, "files", None)
    started, initial_epoch, precision = time.monotonic(), scene_queries.document_epoch(), checked["precision"]
    observed_map, observed_scene, results, all_ok, single = {}, {}, [], True, len(checked["queries"]) == 1
    for index, item in enumerate(checked["queries"]):
        entry_id, kind = item.get("id", "q%d" % index), item["kind"]
        try:
            raw = _dispatch_one(window, item, observed_map, observed_scene, workspace, controller, single=single)
            if single and isinstance(raw, StudioPending): return raw
            entry = {"id": entry_id, "kind": kind, "ok": True, "data": handles_v2.round_payload(raw, sig_figs=precision)}
            if isinstance(raw, dict) and raw.get("pending") is True:
                entry["pending"], entry["ok"], all_ok = True, False, False
            results.append(entry)
        except (RefusalError, scene_queries.SceneQueryError, ValueError) as err:
            all_ok = False
            code = refusal_code(err)
            err_payload = handles_v2.build_self_healing_error(
                "VALIDATION" if code == "UNKNOWN" else code, str(err),
                op_index=index, kind=kind, path=item.get("target") or item.get("path"),
            )
            results.append({"id": entry_id, "kind": kind, "ok": False, "error_code": err_payload["error_code"],
                            "error": err_payload["error"], "recovery": err_payload})
    is_restore = any(it.get("kind") == "SCENE_DIFF" and str(it.get("against") or "").startswith("__restore__:") for it in checked["queries"])
    did_commit = is_restore or any(
        r.get("kind") == "SCENE_DIFF" and isinstance(r.get("data"), dict) and bool(r["data"].get("committed"))
        for r in results
    )
    cur_epoch = scene_queries.document_epoch()
    if not is_restore and cur_epoch != initial_epoch:
        raise RefusalError("Document IDs were replaced during angelo_query observation; query again", code="STALE_REVISION")
    out = {"ok": all_ok, "read_only": not did_commit, "scene_changed": did_commit, "document_epoch": cur_epoch, "precision": precision,
           "results": results, "observed_objects": list(observed_map.values()), "query_ms": round((time.monotonic() - started) * 1000.0, 3)}
    if observed_scene.get("handle"): out["observed_scene_settings"] = dict(observed_scene)
    return out


def observed_for_table(query_result):
    """Wrap ``angelo_query``'s ``observed_objects`` for direct ``IdentifierTable.observe()``."""
    items = query_result.get("observed_objects") if isinstance(query_result, dict) else None
    out = {"objects": list(items) if isinstance(items, list) else []}
    if isinstance(query_result, dict) and isinstance(query_result.get("observed_scene_settings"), dict):
        out["scene_settings"] = dict(query_result["observed_scene_settings"])
    return out
