# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Zero-cost (<5 ms) static preflight validator for ``angelo_scene_program(mode='VALIDATE')`` and
``angelo check <file.ang.json>`` (NO_NUMPY_OK).

Validates ALL 1-128 operations, ``$alias`` declarations/consumptions, target handle vs. name
mistakes, parameter names/enums/types, and ``post`` options in one static pass with zero scene
mutation — returning every error at once with JSON Pointer paths, compact signatures for ONLY the
failing ops, and machine-applicable ``suggested_patch`` hints.
"""

import difflib
import time

from . import action_schemas, action_signature_card, headless_fast_path, post_review


def _op_aliases(op):
    params = op.get("parameters") if isinstance(op, dict) else None
    if not isinstance(params, dict):
        return []
    out = []
    for k in ("alias", "camera_alias", "armature_alias"):
        val = params.get(k)
        if isinstance(val, str) and val.strip():
            out.append(val if val.startswith("$") else "$" + val.strip())
    if isinstance(params.get("aliases"), list):
        for val in params["aliases"]:
            if isinstance(val, str) and val.strip():
                out.append(val if val.startswith("$") else "$" + val.strip())
    return out


def _check_param_type(val, prop_schema):
    if not isinstance(prop_schema, dict):
        return True, ""
    if "enum" in prop_schema:
        allowed = prop_schema["enum"]
        if val not in allowed:
            return False, f"must be one of {allowed[:8]}"
    ptype = prop_schema.get("type")
    if ptype is None:
        return True, ""
    types = ptype if isinstance(ptype, list) else [ptype]
    py_map = {
        "string": (str,),
        "integer": (int,),
        "number": (int, float),
        "boolean": (bool,),
        "array": (list,),
        "object": (dict,),
        "null": (type(None),),
    }
    ok = False
    for t in types:
        if t == "integer" and isinstance(val, bool):
            continue
        if t == "number" and isinstance(val, bool):
            continue
        if isinstance(val, py_map.get(t, (object,))):
            ok = True
            break
    if not ok:
        return False, f"expected {ptype}, got {type(val).__name__}"
    return True, ""


def validate_program_static(arguments, *, scene_objects=None, known_handles=None):
    """Run full static preflight across all operations, returning ALL errors + suggested patches."""
    t0 = time.perf_counter()
    errors = []
    if not isinstance(arguments, dict):
        return {
            "ok": False, "mode": "VALIDATE", "scene_changed": False, "op_count": 0, "error_count": 1,
            "errors": [{"path": "/", "error_code": "INVALID_PROGRAM", "message": "Program must be a JSON object"}],
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    # Build optional name -> handle lookup from live session summary
    name_to_handles = {}
    handle_set = set(known_handles or ())
    for obj in scene_objects or ():
        if isinstance(obj, dict):
            h = obj.get("handle") or obj.get("object")
            n = obj.get("name")
            if isinstance(h, str):
                handle_set.add(h)
                if isinstance(n, str) and n:
                    name_to_handles.setdefault(n, []).append(h)

    all_kinds = sorted(action_schemas.OPERATION_SCHEMAS.keys())
    create_kinds, scene_kinds, dual_kinds = action_signature_card._target_sets()

    # Validate batch programs list or single operations list
    ops = arguments.get("operations")
    if ops is None and isinstance(arguments.get("programs"), list):
        sub_results = [
            validate_program_static(sub, scene_objects=scene_objects, known_handles=known_handles)
            for sub in arguments["programs"]
        ]
        all_errs = []
        for idx, sr in enumerate(sub_results):
            for e in sr.get("errors") or ():
                e2 = dict(e, program_index=idx)
                e2["path"] = f"/programs/{idx}" + str(e.get("path") or "")
                all_errs.append(e2)
        return {
            "ok": len(all_errs) == 0,
            "mode": "VALIDATE",
            "scene_changed": False,
            "program_count": len(sub_results),
            "op_count": sum(sr.get("op_count", 0) for sr in sub_results),
            "error_count": len(all_errs),
            "errors": all_errs[:24],
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    if not isinstance(ops, list) or not (1 <= len(ops) <= 128):
        errors.append({
            "path": "/operations",
            "error_code": "INVALID_OPERATIONS",
            "message": "operations must be a non-empty list of 1-128 operation objects",
        })
        ops = []

    defined_aliases = set()
    consumed_aliases = set()
    failing_kinds = set()

    for idx, op in enumerate(ops):
        base_path = f"/operations/{idx}"
        if not isinstance(op, dict):
            errors.append({"operation_index": idx, "path": base_path, "error_code": "INVALID_OP",
                           "message": "Operation must be a JSON object"})
            continue
        kind = op.get("kind")
        if not isinstance(kind, str) or kind not in action_schemas.OPERATION_SCHEMAS:
            close = difflib.get_close_matches(str(kind or ""), all_kinds, n=3, cutoff=0.45)
            err = {
                "operation_index": idx, "kind": str(kind or ""), "path": f"{base_path}/kind",
                "error_code": "UNKNOWN_ACTION_KIND",
                "message": f"Unknown action kind {kind!r}",
            }
            if close:
                err["did_you_mean"] = close[0]
                err["suggestions"] = close
                err["suggested_patch"] = {"op": "replace", "path": f"{base_path}/kind", "value": close[0]}
            errors.append(err)
            continue

        schema = action_schemas.OPERATION_SCHEMAS[kind]
        p_props, p_req, _defs = action_signature_card._param_object(schema)
        params = op.get("parameters")
        if params is None:
            params = {}
        elif not isinstance(params, dict):
            errors.append({"operation_index": idx, "kind": kind, "path": f"{base_path}/parameters",
                           "error_code": "INVALID_PARAMETERS", "message": "parameters must be an object"})
            failing_kinds.add(kind)
            params = {}

        # Target check (missing target, forward alias, consumed alias, or object name used instead of o<n> handle)
        target = op.get("target")
        if isinstance(target, str) and target:
            if target.startswith("$"):
                if target in consumed_aliases:
                    errors.append({
                        "operation_index": idx, "kind": kind, "path": f"{base_path}/target",
                        "error_code": "CONSUMED_ALIAS",
                        "message": f"Alias {target!r} was already consumed by an earlier operation",
                    })
                elif target not in defined_aliases:
                    errors.append({
                        "operation_index": idx, "kind": kind, "path": f"{base_path}/target",
                        "error_code": "UNDEFINED_ALIAS",
                        "message": f"Alias {target!r} is referenced before being created",
                    })
            elif target in name_to_handles and target not in handle_set:
                handles = name_to_handles[target]
                err = {
                    "operation_index": idx, "kind": kind, "path": f"{base_path}/target",
                    "error_code": "NAME_INSTEAD_OF_HANDLE",
                    "message": f"Use handle {handles[0]!r} instead of object name {target!r}",
                    "did_you_mean": handles[0],
                    "suggested_patch": {"op": "replace", "path": f"{base_path}/target", "value": handles[0]},
                }
                errors.append(err)
        elif target is None and kind not in create_kinds and kind not in scene_kinds and kind not in dual_kinds:
            errors.append({
                "operation_index": idx, "kind": kind, "path": f"{base_path}/target",
                "error_code": "MISSING_TARGET",
                "message": f"Action {kind!r} requires a target handle (o<n> or $alias)",
            })
            failing_kinds.add(kind)

        # Required parameters check
        for req_k in sorted(p_req):
            if req_k not in params:
                errors.append({
                    "operation_index": idx, "kind": kind, "path": f"{base_path}/parameters/{req_k}",
                    "error_code": "MISSING_PARAMETER",
                    "message": f"{kind} requires parameter {req_k!r}",
                })
                failing_kinds.add(kind)

        # Unknown & typed parameter checks
        allowed_keys = set(p_props.keys())
        allow_extra = (schema.get("properties") or {}).get("parameters", {}).get("additionalProperties", True)
        for pk, pv in params.items():
            if pk not in allowed_keys and allow_extra is False:
                close_p = difflib.get_close_matches(pk, sorted(allowed_keys), n=2, cutoff=0.45)
                err = {
                    "operation_index": idx, "kind": kind, "path": f"{base_path}/parameters/{pk}",
                    "error_code": "UNKNOWN_PARAMETER",
                    "message": f"{kind} does not accept parameter {pk!r}",
                }
                if close_p:
                    err["did_you_mean"] = close_p[0]
                    err["suggested_patch"] = {
                        "op": "move", "from": f"{base_path}/parameters/{pk}",
                        "path": f"{base_path}/parameters/{close_p[0]}",
                    }
                errors.append(err)
                failing_kinds.add(kind)
            elif pk in p_props:
                ok_t, why = _check_param_type(pv, p_props[pk])
                if not ok_t:
                    err = {
                        "operation_index": idx, "kind": kind, "path": f"{base_path}/parameters/{pk}",
                        "error_code": "INVALID_PARAMETER_VALUE",
                        "message": f"{kind}.parameters.{pk} {why}",
                    }
                    if isinstance(pv, str) and isinstance(p_props[pk].get("enum"), list):
                        close_e = difflib.get_close_matches(pv.upper(), [str(x) for x in p_props[pk]["enum"]], n=1, cutoff=0.45)
                        if close_e:
                            err["did_you_mean"] = close_e[0]
                            err["suggested_patch"] = {"op": "replace", "path": f"{base_path}/parameters/{pk}", "value": close_e[0]}
                    errors.append(err)
                    failing_kinds.add(kind)

        # Track newly defined and consumed aliases
        for al in _op_aliases(op):
            if al in defined_aliases:
                errors.append({
                    "operation_index": idx, "kind": kind, "path": f"{base_path}/parameters/alias",
                    "error_code": "DUPLICATE_ALIAS",
                    "message": f"Alias {al!r} was already defined earlier in this program",
                })
            defined_aliases.add(al)
        if kind == "object_delete" and isinstance(target, str) and target.startswith("$"):
            defined_aliases.discard(target)
            consumed_aliases.add(target)

    # Validate post block (host-extracted + worker post)
    if isinstance(arguments.get("post"), dict) and arguments["post"]:
        try:
            stripped, _host = headless_fast_path.extract_host_post_actions(arguments)
            if isinstance(stripped.get("post"), dict) and stripped["post"]:
                post_review.validate_post(stripped["post"], rollback=bool(arguments.get("rollback")))
        except ValueError as err:
            errors.append({"path": "/post", "error_code": "INVALID_POST", "message": str(err)})

    signatures = {}
    for fk in sorted(failing_kinds)[:6]:
        sig = action_signature_card.signature_for_kind(fk)
        if sig:
            signatures[fk] = sig

    return {
        "ok": len(errors) == 0,
        "mode": "VALIDATE",
        "scene_changed": False,
        "op_count": len(ops),
        "error_count": len(errors),
        "errors": errors[:24],
        **({"signatures": signatures} if signatures else {}),
        "aliases_defined": sorted(defined_aliases)[:32],
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }
