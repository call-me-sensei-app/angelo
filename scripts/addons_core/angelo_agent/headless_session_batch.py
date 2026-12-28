# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Session $alias persistence, multi-program batching, post.render & jN/LAST_JOB tracking (NO_NUMPY_OK).

Keeps ``worker_direct_client.py`` and ``external_background.py`` cleanly within the 500-line rule while
providing cross-platform (macOS, Windows, Linux) zero-friction execution for headless MCP sessions.
"""

from . import external_direct, identifiers

MAX_BATCH_PROGRAMS = 6

# Top-level parameter keys whose values reference an existing object handle / $alias.
_REF_SCALAR_KEYS = frozenset({
    "target", "target_b", "target_object", "source", "parent", "operand", "mirror_object", "origin", "curve", "object",
    "offset_object", "start_cap", "end_cap", "texture_object", "a", "b", "armature", "body_object", "head_object",
    "character", "character_object", "mesh_object", "emitter", "guide_object", "camera", "cutter", "ground_object",
})
_REF_LIST_KEYS = frozenset({
    "targets", "target_objects", "sources", "also", "objects", "colliders", "include", "exclude", "cutters",
    "contact_objects", "scatter_assets",
})
_NON_ALIAS_TEXT_KEYS = frozenset({"alias", "name", "label", "description", "filepath", "output", "path", "material", "text"})
# Sub-dict containers inside an operation's parameters that hold opaque/non-handle schemas (never rewrite inside).
_OPAQUE_PARAM_KEYS = frozenset({"steps", "nodes", "links", "inputs", "settings"})
_BATCH_FORBIDDEN_TOP_KEYS = frozenset({"expected_checks", "read_set", "write_set", "post_views"})


class AliasCollisionError(ValueError):
    """Raised when a new program attempts to redefine an already-bound session $alias."""


def _norm_alias(raw):
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    return text if text.startswith("$") else f"${text}"


def _created_aliases_in_ops(operations):
    """Return ordered list of ``$alias`` names created by ANY op with ``parameters.alias`` or ``parts[].alias``."""
    found = []
    for op in operations if isinstance(operations, list) else ():
        if not isinstance(op, dict):
            continue
        params = op.get("parameters") if isinstance(op.get("parameters"), dict) else {}
        if isinstance(params.get("alias"), str) and params["alias"].strip():
            found.append(_norm_alias(params["alias"]))
        parts = params.get("parts")
        if isinstance(parts, list):
            for part in parts:
                if isinstance(part, dict) and isinstance(part.get("alias"), str) and part["alias"].strip():
                    found.append(_norm_alias(part["alias"]))
    return found


def _resolve_long(handle, table):
    if not isinstance(handle, str) or not handle:
        return None
    if identifiers.SHORT_HANDLE.fullmatch(handle) and table is not None:
        resolved = table.known_handle(handle)
        if resolved:
            handle = resolved
    return handle if identifiers.LONG_HANDLE.fullmatch(handle) else None


def prune_aliases_from_layout(session_aliases, layout):
    """Drop session ``$aliases`` whose target object no longer exists in a complete worker layout."""
    if not session_aliases or not isinstance(layout, dict) or layout.get("truncated"):
        return
    objs = layout.get("objects")
    if not isinstance(objs, list):
        return
    live_handles = {row.get("handle") for row in objs if isinstance(row, dict) and isinstance(row.get("handle"), str)}
    # Only prune when layout actually carries object handles (skip minimal mock layouts without handles).
    if objs and not live_handles:
        return
    for alias in [k for k, v in session_aliases.items() if v not in live_handles]:
        del session_aliases[alias]


def record_created_aliases(session_aliases, table, result, *, operations=None):
    """Record newly committed ``$alias -> long_handle`` entries and prune removed/consumed handles."""
    if not isinstance(result, dict) or result.get("error") or result.get("success") is False:
        return
    if (result.get("status") in ("preview", "failed", "cancelled", "progress", "ready_to_commit")
            or result.get("scene_changed") is False or result.get("rolled_back") or result.get("rollback_verified")):
        return
    dead = set()
    # Prune exact handles deleted or consumed by committed operations (object_delete target, object_join sources).
    for op in operations if isinstance(operations, list) else ():
        if not isinstance(op, dict):
            continue
        kind = op.get("kind")
        if kind == "object_delete":
            dead.add(_resolve_long(op.get("target"), table))
        elif kind == "object_join":
            for src in (op.get("parameters") or {}).get("sources") or ():
                dead.add(_resolve_long(src, table))
    removed = (result.get("changes") or {}).get("removed") if isinstance(result.get("changes"), dict) else None
    if isinstance(removed, list):
        for r in removed:
            dead.add(_resolve_long(r.get("handle") if isinstance(r, dict) else r, table))
    dead.discard(None)
    if dead:
        for k in [k for k, v in session_aliases.items() if v in dead]:
            del session_aliases[k]
    from . import program_run
    for alias, handle in program_run.extract_created_aliases(result).items():
        long_h = _resolve_long(handle, table)
        if long_h:
            session_aliases[alias] = long_h
    created = result.get("created")
    if isinstance(created, list):
        for row in created:
            if isinstance(row, dict):
                alias, long_h = _norm_alias(row.get("alias")), _resolve_long(row.get("handle"), table)
                if alias and long_h:
                    session_aliases[alias] = long_h


def _resolve_ref_str(v, alias_lookup, in_program_created, table):
    if not isinstance(v, str):
        return v
    if v.startswith("$") and v not in in_program_created and v in alias_lookup:
        return alias_lookup[v]
    if table is not None and identifiers.SHORT_HANDLE.fullmatch(v):
        known = table.known_handle(v)
        if known:
            return known
    return v


def _rewrite_refs(node, alias_lookup, *, in_program_created=frozenset(), expand_shorts_table=None, depth=0):
    """Rewrite session ``$alias`` (and optionally ``o<n>``) in handle-typed keys without touching opaque sub-dicts."""
    if isinstance(node, list):
        return [_rewrite_refs(item, alias_lookup, in_program_created=in_program_created,
                              expand_shorts_table=expand_shorts_table, depth=depth + 1) for item in node]
    if not isinstance(node, dict):
        return node
    out = {}
    for k, v in node.items():
        if k == "alias" or (depth > 0 and k in _OPAQUE_PARAM_KEYS):
            out[k] = v
            continue
        if k == "values" and isinstance(v, dict):
            out[k] = {
                vk: (_resolve_ref_str(vv, alias_lookup, in_program_created, expand_shorts_table)
                     if vk in ("camera", "parent", "target", "object") and isinstance(vv, str) else vv)
                for vk, vv in v.items()
            }
            continue
        if k in _REF_SCALAR_KEYS and isinstance(v, str):
            out[k] = _resolve_ref_str(v, alias_lookup, in_program_created, expand_shorts_table)
            continue
        if isinstance(v, str) and v.startswith("$") and k not in _NON_ALIAS_TEXT_KEYS and v not in in_program_created and v in alias_lookup:
            out[k] = alias_lookup[v]
            continue
        if k in _REF_LIST_KEYS and isinstance(v, list):
            out[k] = [
                _resolve_ref_str(item, alias_lookup, in_program_created, expand_shorts_table)
                if isinstance(item, str)
                else _rewrite_refs(item, alias_lookup, in_program_created=in_program_created,
                                   expand_shorts_table=expand_shorts_table, depth=depth + 1)
                for item in v
            ]
            continue
        if depth < 2 and isinstance(v, (dict, list)):
            out[k] = _rewrite_refs(v, alias_lookup, in_program_created=in_program_created,
                                   expand_shorts_table=expand_shorts_table, depth=depth + 1)
        else:
            out[k] = v
    return out


def prepare_session_aliases(tool, arguments, session_aliases, table):
    """Enforce session $alias collision refusal and expand prior-session $aliases to handles."""
    if not isinstance(arguments, dict):
        return arguments
    if not session_aliases and table is None and not (tool == "angelo_scene_program" and ("post" in arguments or "post_views" in arguments)):
        return arguments
    lookup = {alias: (table.short_handle(lh) if table is not None else lh) for alias, lh in session_aliases.items()}
    long_lookup = dict(session_aliases)

    if tool == "angelo_scene_program" and isinstance(arguments.get("operations"), list):
        from . import headless_zero_lifecycle as _hzl
        new_ops, final_lookup, created_so_far = _hzl.resolve_scoped_session_aliases(
            arguments["operations"], session_aliases, table,
        )
        out = dict(arguments, operations=new_ops)
        if "expected_checks" in out and final_lookup:
            out["expected_checks"] = _rewrite_refs(out["expected_checks"], final_lookup,
                                                   in_program_created=created_so_far, expand_shorts_table=table)
        for key in ("post", "post_views"):
            if key in out:
                out[key] = _rewrite_refs(out[key], final_lookup, in_program_created=created_so_far,
                                         expand_shorts_table=table)
        return out

    if tool in ("angelo_query", "angelo_measure", "angelo_view") and lookup:
        return _rewrite_refs(arguments, lookup)
    return arguments


def _append_bounded_images(collected, incoming, budget_bytes):
    """Append image dicts from ``incoming`` to ``collected`` without exceeding ``budget_bytes``."""
    used = sum(len(str(img.get("data") or "")) for img in collected if isinstance(img, dict))
    for img in incoming or ():
        if not isinstance(img, dict):
            continue
        size = len(str(img.get("data") or ""))
        if used + size <= budget_bytes:
            collected.append(img)
            used += size


def run_program_batch(client, arguments, *, deliver_out=None):
    """Execute ``angelo_scene_program(programs=[p1..p6], ...)`` sequentially with a single final save."""
    programs = arguments.get("programs")
    if "operations" in arguments and arguments["operations"] is not None:
        return "invalid", "Specify either 'operations' or 'programs', not both", {
            "tool": "angelo_scene_program", "error_code": "VALIDATION", "scene_changed": False,
        }
    bad_top = sorted(k for k in _BATCH_FORBIDDEN_TOP_KEYS if arguments.get(k) is not None)
    if bad_top:
        return "invalid", (
            f"Top-level {', '.join(bad_top)} cannot be combined with 'programs'; "
            "place them inside the individual sub-program objects in programs[]."
        ), {"tool": "angelo_scene_program", "error_code": "VALIDATION", "scene_changed": False}
    if not isinstance(programs, list) or not (1 <= len(programs) <= MAX_BATCH_PROGRAMS):
        return "invalid", f"programs must be a list of 1-{MAX_BATCH_PROGRAMS} scene program objects", {
            "tool": "angelo_scene_program", "error_code": "VALIDATION", "scene_changed": False,
        }
    top_mode, top_post, top_rollback = arguments.get("mode", "APPLY"), arguments.get("post"), arguments.get("rollback")
    # Pre-validate all sub-programs up front (shape, known kinds, simulated alias collisions across batch).
    from . import action_schemas, headless_zero_lifecycle as _hzl
    for idx, sub in enumerate(programs):
        if not isinstance(sub, dict) or not isinstance(sub.get("operations"), list) or not sub["operations"]:
            return "invalid", f"programs[{idx}] must be an object with a non-empty operations list", {
                "tool": "angelo_scene_program", "error_code": "VALIDATION", "scene_changed": False,
            }
        if sub.get("mode", top_mode) == "PREVIEW":
            return "refused", "programs[] batch does not support mode='PREVIEW' in a background worker", {
                "tool": "angelo_scene_program", "error_code": "UNSUPPORTED", "scene_changed": False,
            }
        for op_i, op in enumerate(sub["operations"]):
            if not isinstance(op, dict) or op.get("kind") not in action_schemas.OPERATION_SCHEMAS:
                bad_k = op.get("kind") if isinstance(op, dict) else None
                return "invalid", f"programs[{idx}].operations[{op_i}] has unknown action kind {bad_k!r}", {
                    "tool": "angelo_scene_program", "error_code": "VALIDATION", "scene_changed": False,
                }
    alias_err = _hzl.validate_scoped_batch_aliases(programs, client.session_aliases, getattr(client, "table", None))
    if alias_err:
        return "invalid", alias_err, {"tool": "angelo_scene_program", "error_code": "ALIAS_COLLISION", "scene_changed": False}

    results, collected_images, any_committed = [], [], False
    max_b64 = int(external_direct.MAX_TOTAL_IMAGE_BYTES * 4 // 3)
    for idx, sub in enumerate(programs):
        is_last = (idx == len(programs) - 1)
        sub_args = dict(sub)
        sub_args.setdefault("mode", top_mode)
        if top_rollback is not None and "rollback" not in sub_args:
            sub_args["rollback"] = top_rollback
        if is_last and top_post is not None and "post" not in sub_args:
            sub_args["post"] = top_post
        code, message, res = client.call(
            "angelo_scene_program", sub_args,
            deliver_out=deliver_out if is_last else None,
            defer_save=(not is_last),
        )
        if isinstance(res, dict) and isinstance(res.get("images"), list):
            _append_bounded_images(collected_images, res["images"], max_b64)
        if code != "ok":
            if any_committed:
                try:
                    client.save(if_dirty=True)
                except Exception:  # noqa: BLE001
                    pass
            payload = {
                "batch": True, "completed": idx, "total": len(programs), "failed_index": idx,
                "error": message, "results": results, "failed_result": res, "scene_changed": any_committed,
            }
            if collected_images:
                payload["images"] = collected_images
            return code, f"programs[{idx}] failed: {message}", payload
        if (not sub_args.get("rollback") and sub_args.get("mode") != "PREVIEW"
                and (not isinstance(res, dict) or res.get("scene_changed") is not False)):
            any_committed = True
        results.append({k: v for k, v in res.items() if k != "images"} if isinstance(res, dict) else res)

    payload = {
        "batch": True, "status": "committed" if any_committed else "ok",
        "completed": len(programs), "total": len(programs), "results": results, "scene_changed": any_committed,
    }
    if results and isinstance(results[-1], dict) and "post" in results[-1]:
        payload["post"] = results[-1]["post"]
    if collected_images:
        payload["images"] = collected_images
    return "ok", f"angelo_scene_program batch completed ({len(programs)} programs)", payload


from .headless_worker_helpers import (  # noqa: F401 - re-exported for callers/tests.
    MAX_SESSION_JOBS,
    THUMBNAIL_MAX_SIDE,
    _encode_png_rgba,
    append_bounded_images,
    build_render_thumbnail,
    extract_post_render,
    hydratable_omission,
    hydrate_long_handles,
    merge_post_render_result,
    register_background_job,
    retry_precondition_if_hydrated,
    run_post_render_for_session,
    stage_blank_session,
    try_reuse_blank_worker,
)


def _latest_table_epoch(table):
    with table._lock:
        if not table._handles:
            return None
        last = next(reversed(table._handles.values()))
    return last.split(":")[1] if isinstance(last, str) and last.startswith("scn:") and last.count(":") == 2 else None


def _ensure_scene_handle(client):
    """Return observed current-epoch scene_handle from ``client.table``; fetch SETTINGS if missing or stale-epoch."""
    table = getattr(client, "table", None)
    if table is None:
        return None
    scene_h = getattr(table, "scene_handle", None)
    if not scene_h:
        o1 = table.known_handle("o1")
        if isinstance(o1, str) and o1.startswith("scn:") and table.observed(o1) is not None:
            scene_h = o1
    latest_ep = _latest_table_epoch(table)
    epoch_ok = not latest_ep or (isinstance(scene_h, str) and scene_h.startswith(f"scn:{latest_ep}:"))
    if scene_h and epoch_ok and table.observed(scene_h) is not None:
        return scene_h
    worker = getattr(client, "worker", None)
    if worker is None:
        return scene_h
    try:
        answer = worker.request("execute", 30.0, session=client.session_id,
                                name="angelo_query", arguments={"queries": [{"kind": "SETTINGS"}]}, direct=True)
        res = answer.get("result") if isinstance(answer, dict) else None
        if isinstance(res, dict):
            from . import query_tool_ops
            obs = query_tool_ops.observed_for_table(res)
            table.compact(obs)
            table.observe(obs, latest=False)
            sc = obs.get("scene_settings") or {}
            if isinstance(sc.get("handle"), str):
                table.scene_handle = sc["handle"]
                if isinstance(sc.get("revision"), str):
                    table.observe({"objects": [{"handle": sc["handle"], "object_revision": sc["revision"]}]}, latest=False)
                return sc["handle"]
    except Exception:  # noqa: BLE001
        pass
    return scene_h


def _autofill_headless_program_defaults(arguments, table=None, *, client=None):
    """Default omitted mode='APPLY' and auto-bind scene_handle when target is omitted on scene-only ops."""
    if not isinstance(arguments, dict):
        return arguments
    if table is None and client is not None:
        table = getattr(client, "table", None)
    out = dict(arguments)
    if "operations" in out and "mode" not in out:
        out["mode"] = "APPLY"
    ops = out.get("operations")
    if isinstance(ops, list):
        from . import scene_binding
        needs_scene = any(isinstance(op, dict) and op.get("target") is None and scene_binding.scene_only(op) for op in ops)
        if needs_scene:
            scene_h = _ensure_scene_handle(client) if client is not None else (
                getattr(table, "scene_handle", None) or (
                    o1 if table is not None and isinstance(o1 := table.known_handle("o1"), str) and o1.startswith("scn:") else None
                )
            )
            if scene_h:
                out["operations"] = [
                    (dict(op, target=scene_h) if isinstance(op, dict) and op.get("target") is None and scene_binding.scene_only(op) else op)
                    for op in ops
                ]
    return out


def _auto_hydrate_listing_revisions(client, coerced):
    """Hydrate exact revisions for known handles omitted only by a listing/post-commit budget in headless mode."""
    table = getattr(client, "table", None)
    if table is None or not isinstance(coerced, dict):
        return False
    candidates = []
    def _collect(val):
        if isinstance(val, str):
            lh = table.known_handle(val) if identifiers.SHORT_HANDLE.fullmatch(val) else (
                val if identifiers.LONG_HANDLE.fullmatch(val) else None)
            if lh and lh != getattr(table, "scene_handle", None) and table.observed(lh) is None:
                if hydratable_omission(table._missing.get(lh)) and lh not in candidates:
                    candidates.append(lh)
        elif isinstance(val, list):
            for it in val: _collect(it)
        elif isinstance(val, dict):
            for v in val.values(): _collect(v)
    _collect(coerced.get("operations"))
    return hydrate_long_handles(client, candidates)


def validate_direct_with_aliases(client, tool, arguments):
    """Apply headless defaults, session $alias expansion, handle expansion, and tool validation."""
    from . import tool_specs
    from .claude_direct_schema import typed_arguments
    raw = arguments if isinstance(arguments, dict) else {}
    if tool == "angelo_scene_program":
        raw = _autofill_headless_program_defaults(raw, client.table, client=client)
    aliased = prepare_session_aliases(tool, raw, client.session_aliases, client.table)
    coerced = typed_arguments(tool, aliased)
    try:
        expanded = identifiers.expand_call(tool, coerced, client.table)
    except identifiers.IdentifierError as err:
        if tool == "angelo_scene_program" and "has no revision in your latest observation" in str(err):
            if _auto_hydrate_listing_revisions(client, coerced):
                expanded = identifiers.expand_call(tool, coerced, client.table)
            else:
                raise
        else:
            raise
    return tool_specs.validate_call(tool, expanded)
