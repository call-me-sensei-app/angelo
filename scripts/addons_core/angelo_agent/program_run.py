# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Inline post-commit views and intra-plan $alias resolution for native programs.

Eliminates Edit -> View round-trips across Claude and Codex plans without weakening
any commit, rollback, or view-budget invariant:

* ``post_views`` on ``angelo_scene_program`` are validated strictly against
  ``view_spec.validate_view`` and the conversation's ``VIEW_IMAGE_LIMIT``.
* ``post_views`` ONLY run when ``mode == "APPLY"`` AND the program committed
  successfully; NEVER on ``PREVIEW``, rollback, validation error, decline or failure.
* ``$alias`` references in ``post_views`` or in subsequent read-only plan steps
  (``angelo_view``, ``angelo_scene_object``, ``angelo_scene_relationships``) resolve
  strictly against earlier steps' committed ``created_objects`` / ``live_revisions``
  and fail closed if any alias has no committed handle.
"""

import copy

from .claude_evidence import VIEW_IMAGE_LIMIT, one_shot
from .scene_spec import HANDLE_PATTERN
from .view_spec import RENDERED, RENDERED_CAMERA, TOOL_NAME as VIEW_TOOL, rendered_split, validate_view

MAX_POST_VIEWS = 4
_PLACEHOLDER_PREFIX = "scn:" + "0" * 32 + ":"
_ALIAS_TARGET_TOOLS = frozenset({VIEW_TOOL, "angelo_scene_object", "angelo_scene_relationships"})
_VIEW_RECEIPT_FIELDS = ("id", "view_id", "name", "view", "framing", "shading", "width", "height", "reference_guide",
                        "diff", "hotspots", "silhouette", "silhouette_diff", "against", "hotspot_crop", "sheet", "grid", "tiles")


def _next_placeholder(used, counter):
    while True:
        candidate = _PLACEHOLDER_PREFIX + str(counter)
        counter += 1
        if candidate not in used:
            used.add(candidate)
            return candidate, counter


def _alias_error(prefix, reference, consumed):
    if reference in consumed:
        from .program_temporaries import USED_UP
        return prefix + (USED_UP % repr(reference))
    return (f"{prefix}references unknown alias {reference!r}; only aliases created earlier "
            "in this program can be targeted")


def validate_post_views(post_views, *, aliases=frozenset(), consumed=frozenset()):
    """Validate bounded ``post_views`` specs against ``view_spec`` and ``VIEW_IMAGE_LIMIT``."""
    if type(post_views) is not list or not 1 <= len(post_views) <= MAX_POST_VIEWS:
        raise ValueError(f"post_views must be a list of 1-{MAX_POST_VIEWS} view requests")
    normalized, counted_views = [], 0
    for index, entry in enumerate(post_views):
        prefix = f"post_views[{index}]: "
        if type(entry) is not dict:
            raise ValueError(prefix + "each view request must be an object")
        item = dict(entry)
        if "target" in item and "targets" in item:
            raise ValueError(prefix + "specify target or targets, not both")
        if "target" in item:
            single = item.pop("target")
            if type(single) is not str or not single:
                raise ValueError(prefix + "target must be an observed object handle or $alias")
            item["targets"] = [single]
        placeholder_to_alias = {}
        if "targets" in item:
            targets = item["targets"]
            if type(targets) is not list:
                raise ValueError(prefix + "targets must be a list of handles or $aliases")
            used = {ref for ref in targets if isinstance(ref, str)}
            alias_to_placeholder, counter, substituted = {}, 1, []
            for ref in targets:
                if isinstance(ref, str) and ref.startswith("$"):
                    if ref in consumed or ref not in aliases:
                        raise ValueError(_alias_error(prefix, ref, consumed))
                    if ref not in alias_to_placeholder:
                        token, counter = _next_placeholder(used, counter)
                        alias_to_placeholder[ref] = token
                        placeholder_to_alias[token] = ref
                    substituted.append(alias_to_placeholder[ref])
                else:
                    substituted.append(ref)
            item["targets"] = substituted
        try:
            checked = validate_view(VIEW_TOOL, item)
        except ValueError as error:
            raise ValueError(prefix + str(error)) from None
        if rendered_split(checked) is not None:
            raise ValueError(prefix + RENDERED_CAMERA)
        if placeholder_to_alias:
            checked["targets"] = [placeholder_to_alias.get(ref, ref) for ref in checked["targets"]]
        if checked.get("shading") != RENDERED:
            counted_views += 1 if checked.get("sheet") else len(checked["views"])
            if counted_views > VIEW_IMAGE_LIMIT:
                raise ValueError(f"post_views requests {counted_views} kept views, exceeding the "
                                 f"{VIEW_IMAGE_LIMIT}-view conversation limit")
        normalized.append(checked)
    return normalized


def resolve_post_view_handles(arguments, resolve):
    """Expand short handles (``o<n>``) inside ``post_views`` and ``post.preview`` via ``resolve``."""
    if not callable(resolve) or not isinstance(arguments, dict):
        return arguments
    out = arguments
    post_views = arguments.get("post_views")
    if isinstance(post_views, list):
        expanded_views, changed = [], False
        for entry in post_views:
            if not isinstance(entry, dict):
                expanded_views.append(entry)
                continue
            item, item_changed = dict(entry), False
            if isinstance(item.get("target"), str) and not item["target"].startswith("$"):
                resolved = resolve(VIEW_TOOL, {"targets": [item["target"]], "views": ["ISO"]})["targets"][0]
                if resolved != item["target"]:
                    item["target"], item_changed = resolved, True
            if isinstance(item.get("targets"), list):
                new_targets = []
                for ref in item["targets"]:
                    if isinstance(ref, str) and not ref.startswith("$"):
                        resolved = resolve(VIEW_TOOL, {"targets": [ref], "views": ["ISO"]})["targets"][0]
                        if resolved != ref:
                            item_changed = True
                        new_targets.append(resolved)
                    else:
                        new_targets.append(ref)
                if item_changed:
                    item["targets"] = new_targets
            changed = changed or item_changed
            expanded_views.append(item)
        if changed:
            out = dict(out, post_views=expanded_views)
    post = out.get("post")
    if isinstance(post, dict) and isinstance(post.get("preview"), dict):
        prev = dict(post["preview"])
        prev_changed = False
        if isinstance(prev.get("target"), str) and not prev["target"].startswith("$"):
            resolved = resolve(VIEW_TOOL, {"targets": [prev["target"]], "views": ["ISO"]})["targets"][0]
            if resolved != prev["target"]:
                prev["target"], prev_changed = resolved, True
        if isinstance(prev.get("targets"), list):
            new_targets = []
            for ref in prev["targets"]:
                if isinstance(ref, str) and not ref.startswith("$"):
                    resolved = resolve(VIEW_TOOL, {"targets": [ref], "views": ["ISO"]})["targets"][0]
                    if resolved != ref:
                        prev_changed = True
                    new_targets.append(resolved)
                else:
                    new_targets.append(ref)
            if prev_changed:
                prev["targets"] = new_targets
        if prev_changed:
            out = dict(out, post=dict(post, preview=prev))
    return out


def created_plan_aliases(operation):
    """Surviving ``$alias`` names created by a validated (canonical) ``APPLY`` ``angelo_scene_program`` operation: the
    same aliases, counted the same way, as the program's own validation defines (``program_spec.operation_aliases``:
    a batch's and an object_arrange's copies share one ordinal, a studio setup's camera alias)."""
    if not isinstance(operation, dict) or operation.get("tool") != "angelo_scene_program":
        return set()
    args = operation.get("arguments")
    if not isinstance(args, dict) or args.get("mode") != "APPLY" or args.get("rollback"):
        return set()
    ops = args.get("operations")
    if not isinstance(ops, list):
        return set()
    from .program_spec import operation_aliases
    from .program_temporaries import consumed_references
    aliases, batches = set(), {}
    for item in ops:
        if not isinstance(item, dict) or not isinstance(item.get("parameters"), dict):
            continue
        for name in operation_aliases(item, batches):
            if isinstance(name, str) and name:
                aliases.add(name if name.startswith("$") else "$" + name)
        for reference in consumed_references(item):
            aliases.discard(reference)
    return aliases


def _collect_strings(value):
    if isinstance(value, str):
        return {value}
    if isinstance(value, list):
        return {item for item in value if isinstance(item, str)}
    return set()


def substitute_plan_aliases(tool, arguments, known_aliases):
    """Temporarily replace known intra-plan ``$alias`` references with valid placeholder handles for validation."""
    if tool not in _ALIAS_TARGET_TOOLS or not isinstance(arguments, dict) or not known_aliases:
        return arguments, {}
    fields = ("targets",) if tool == VIEW_TOOL else (("object", "objects") if tool == "angelo_scene_object" else ("object",))
    used = set()
    for field in fields:
        used |= _collect_strings(arguments.get(field))
    alias_to_token, token_to_alias, counter = {}, {}, 1
    out, changed = None, False

    def swap(value):
        nonlocal counter, changed
        if isinstance(value, str) and value.startswith("$") and value in known_aliases:
            if value not in alias_to_token:
                token, counter = _next_placeholder(used, counter)
                alias_to_token[value] = token
                token_to_alias[token] = value
            changed = True
            return alias_to_token[value]
        return value

    for field in fields:
        if field not in arguments:
            continue
        raw = arguments[field]
        if isinstance(raw, str):
            replaced = swap(raw)
            if replaced != raw:
                out = dict(arguments) if out is None else out
                out[field] = replaced
        elif isinstance(raw, list):
            replaced_list = [swap(item) for item in raw]
            if replaced_list != raw:
                out = dict(arguments) if out is None else out
                out[field] = replaced_list
    return (out if changed else arguments), token_to_alias


def restore_plan_aliases(tool, arguments, token_to_alias):
    """Restore temporary placeholder handles back to their ``$alias`` names after validation/normalization."""
    if not token_to_alias or tool not in _ALIAS_TARGET_TOOLS or not isinstance(arguments, dict):
        return arguments
    fields = ("targets",) if tool == VIEW_TOOL else (("object", "objects") if tool == "angelo_scene_object" else ("object",))
    out = dict(arguments)
    for field in fields:
        raw = out.get(field)
        if isinstance(raw, str) and raw in token_to_alias:
            out[field] = token_to_alias[raw]
        elif isinstance(raw, list):
            out[field] = [token_to_alias.get(item, item) if isinstance(item, str) else item for item in raw]
    return out


def program_committed(operation, result):
    """True ONLY when an APPLY ``angelo_scene_program`` committed cleanly with live scene changes."""
    if not isinstance(operation, dict) or operation.get("tool") != "angelo_scene_program":
        return False
    args = operation.get("arguments")
    if not isinstance(args, dict) or args.get("mode") != "APPLY":
        return False
    if not isinstance(result, dict):
        return False
    if (result.get("error") or result.get("success") is not True or result.get("status") != "committed"
            or result.get("scene_changed") is not True or result.get("partial_changes_possible")
            or result.get("rolled_back") or result.get("rollback_verified")
            or result.get("cancelled") or result.get("expired")):
        return False
    return True


def extract_created_aliases(result):
    """Extract ``{$alias: handle}`` ONLY from a committed program result's ``created_objects`` or ``live_revisions``."""
    if not isinstance(result, dict):
        return {}
    if (result.get("error") or result.get("success") is False
            or result.get("status") in ("preview", "failed", "cancelled", "progress", "ready_to_commit")
            or result.get("scene_changed") is False or result.get("rolled_back") or result.get("rollback_verified")):
        return {}
    live = result.get("live_revisions")
    committed = (result.get("status") == "committed"
                 or (isinstance(live, dict) and live.get("status") == "COMMITTED")
                 or ("created_objects" in result and result.get("success") is True))
    if not committed:
        return {}
    mapping = {}
    if isinstance(live, dict) and live.get("status") == "COMMITTED":
        for row in live.get("objects") or ():
            if isinstance(row, dict):
                alias, handle = row.get("alias"), row.get("handle")
                if isinstance(alias, str) and alias and isinstance(handle, str) and handle and not handle.startswith("$"):
                    mapping["$" + alias.lstrip("$")] = handle
    created = result.get("created_objects")
    if isinstance(created, dict):
        for alias, value in created.items():
            handle = value.get("handle") if isinstance(value, dict) else value
            if isinstance(alias, str) and alias and isinstance(handle, str) and handle and not handle.startswith("$"):
                mapping["$" + alias.lstrip("$")] = handle
    elif isinstance(created, list):
        for row in created:
            if isinstance(row, dict):
                alias, handle = row.get("alias"), row.get("handle")
                if isinstance(alias, str) and alias and isinstance(handle, str) and handle and not handle.startswith("$"):
                    mapping["$" + alias.lstrip("$")] = handle
    return mapping


def resolve_plan_aliases(operation, alias_map):
    """Resolve intra-plan ``$alias`` references against ``alias_map``; returns ``(operation, error_or_None)``."""
    if not isinstance(operation, dict) or operation.get("tool") not in _ALIAS_TARGET_TOOLS:
        return operation, None
    tool, arguments = operation["tool"], operation.get("arguments")
    if not isinstance(arguments, dict):
        return operation, None
    fields = ("targets",) if tool == VIEW_TOOL else (("object", "objects") if tool == "angelo_scene_object" else ("object",))
    out, changed = None, False
    for field in fields:
        raw = arguments.get(field)
        if isinstance(raw, str) and raw.startswith("$"):
            handle = alias_map.get(raw)
            if not handle:
                return operation, f"Unresolved plan alias {raw!r}: earlier step did not commit a handle for it"
            out = copy.deepcopy(arguments) if out is None else out
            out[field] = handle
            changed = True
        elif isinstance(raw, list) and any(isinstance(item, str) and item.startswith("$") for item in raw):
            resolved_list = []
            for item in raw:
                if isinstance(item, str) and item.startswith("$"):
                    handle = alias_map.get(item)
                    if not handle:
                        return operation, f"Unresolved plan alias {item!r}: earlier step did not commit a handle for it"
                    resolved_list.append(handle)
                else:
                    resolved_list.append(item)
            out = copy.deepcopy(arguments) if out is None else out
            out[field] = list(dict.fromkeys(resolved_list))
            changed = True
    return (dict(operation, arguments=out) if changed else operation), None


def resolve_view_aliases(view_args, alias_map):
    """Resolve ``$alias`` strings inside a single ``post_views`` item and return canonical ``angelo_view`` args."""
    item = copy.deepcopy(view_args)
    if "target" in item:
        single = item.pop("target")
        item["targets"] = [single]
    if "targets" in item and isinstance(item["targets"], list):
        resolved = []
        for ref in item["targets"]:
            if isinstance(ref, str) and ref.startswith("$"):
                handle = alias_map.get(ref)
                if not handle:
                    raise ValueError(f"post_views alias {ref!r} has no committed handle in program receipt")
                resolved.append(handle)
            else:
                resolved.append(ref)
        item["targets"] = list(dict.fromkeys(resolved))
    return validate_view(VIEW_TOOL, item)


def record_view_budget(evidence, operation, result):
    """Record a succeeded view call into ``evidence`` (falling back to budget tracking when references lack images)."""
    if evidence is None or not isinstance(result, dict) or result.get("error"):
        return
    refs = getattr(evidence, "references", None)
    if refs is not None and callable(getattr(refs, "tool_images", None)):
        try:
            images = refs.tool_images(result)
        except Exception:
            images = None
        if isinstance(images, list) and (one_shot(operation) or len(images) == len(evidence._parts(operation))):
            evidence.admit(operation, result)
            return
    if not one_shot(operation):
        for key, request in evidence._parts(operation):
            evidence.requests[key] = request


def _image_refs(view_result):
    return [ref for entry in (view_result.get("views") or ()) if isinstance(entry, dict)
            and (ref := {key: entry[key] for key in _VIEW_RECEIPT_FIELDS if key in entry})]


def run_post_views(operation, result, call_view, current=None, *, evidence=None, budget=None, in_place=False):
    """Execute bounded ``post_views`` inline after an APPLY program commits; attach receipts to result."""
    args = operation.get("arguments") if isinstance(operation, dict) else None
    post_views = args.get("post_views") if isinstance(args, dict) else None
    if not post_views or not program_committed(operation, result):
        return result
    from .plan_recovery import cancelled_by_person, decided
    alias_map, receipts, images = extract_created_aliases(result), [], []
    for index, view_args in enumerate(post_views):
        if callable(current) and not current():
            return None
        try:
            resolved = resolve_view_aliases(view_args, alias_map)
        except ValueError as error:
            receipts.append({"index": index, "success": False, "error": str(error), "error_code": "VALIDATION"})
            continue
        view_op = {"tool": VIEW_TOOL, "arguments": resolved}
        problem = evidence.problem([view_op]) if evidence is not None else (budget([view_op]) if callable(budget) else None)
        if problem:
            receipts.append({"index": index, "success": False, "error": problem, "error_code": "LIMIT_EXCEEDED"})
            break
        if evidence is not None:
            evidence.pin_cameras([view_op])
        view_result = call_view(view_op)
        if callable(current) and not current():
            return None
        if not isinstance(view_result, dict):
            receipts.append({"index": index, "success": False, "error": "Host returned no view result"})
            continue
        if view_result.get("error"):
            receipts.append({"index": index, "success": False, "error": str(view_result["error"]),
                             **({"error_code": view_result["error_code"]} if "error_code" in view_result else {})})
            if decided(view_result):
                break
            continue
        record_view_budget(evidence, view_op, view_result)
        view_images = _image_refs(view_result)
        images.extend(view_images)
        receipt = {"index": index, "success": True, "shading": resolved["shading"], "views": view_images,
                   **({"targets": list(resolved["targets"])} if resolved.get("targets") else {})}
        receipts.append(receipt)
        if cancelled_by_person(view_result):
            break
    if in_place:
        result["post_views"] = receipts
        if images:
            result["post_view_images"] = images
        return result
    return dict(result, post_views=receipts, **({"post_view_images": images} if images else {}))


def run_post_actions(operation, result, call_view, current=None, *,
                     workspace_root=None, references=None, window=None, controller=None,
                     save_fn=None, in_place=False):
    from . import post_review_hooks
    return post_review_hooks.run_program_post_actions(
        operation, result, call_view, current, extract_created_aliases, program_committed,
        workspace_root=workspace_root, references=references, window=window, controller=controller,
        save_fn=save_fn, in_place=in_place,
    )


def canonical_view(view_args):
    """``view_args`` as one view request is keyed everywhere (the screen's budget, a runner's evidence, the refresh):
    ``validate_post_views``' form, ``target`` as ``targets`` and every default filled, ``$alias`` targets kept. A
    request that does not validate is returned as written (its own validation refuses it)."""
    targets = view_args.get("targets")
    refs = {ref for ref in [view_args.get("target")] + (list(targets) if isinstance(targets, list) else [])
            if isinstance(ref, str) and ref.startswith("$")}
    try:
        return validate_post_views([view_args], aliases=refs)[0]
    except (ValueError, TypeError):
        return view_args


def _budget_view(view_args, scopes):
    """A view as the screen's view budget counts it: ``canonical_view`` (so one view written two ways, standalone or
    post, is one entry), and a ``$alias`` target scoped to the program that created it (``scopes``: alias -> its index
    in the plan), so two programs' ``$post`` are two entries, as they are two objects when the plan runs, and a later
    lookup of ``$post`` is its creator's."""
    canonical = canonical_view(view_args)
    if canonical is view_args or not isinstance(canonical.get("targets"), list):
        return canonical
    return dict(canonical, targets=["%s@%s" % (ref, scopes.get(ref, "plan")) if isinstance(ref, str)
                                    and ref.startswith("$") else ref for ref in canonical["targets"]])


def _program_aliases(call):
    """The aliases an APPLY program call creates, read from its validated form; none when it does not validate (its
    own validation refuses it)."""
    try:
        from .tool_specs import validate_call
        return created_plan_aliases({"tool": call["tool"], "arguments": validate_call(call["tool"], call["arguments"])})
    except (ValueError, TypeError, KeyError):
        return set()


def budget_calls(calls):
    """The plan's calls as the view budget counts them (``VIEW_IMAGE_LIMIT``): each ``angelo_view`` canonical, and each
    ``APPLY`` program followed by its ``post_views`` as virtual ``angelo_view`` calls (``_budget_view``)."""
    expanded, scopes = [], {}
    for index, call in enumerate(calls):
        if isinstance(call, dict) and call.get("tool") == VIEW_TOOL and isinstance(call.get("arguments"), dict):
            expanded.append(dict(call, arguments=_budget_view(call["arguments"], scopes)))
            continue
        expanded.append(call)
        if isinstance(call, dict) and call.get("tool") == "angelo_scene_program":
            args = call.get("arguments")
            if isinstance(args, dict) and args.get("mode") == "APPLY" and not args.get("rollback"):
                scopes.update(dict.fromkeys(_program_aliases(call), index))   # A later program's $post is its own.
                for view_args in args.get("post_views") or ():
                    if isinstance(view_args, dict):
                        expanded.append({"tool": VIEW_TOOL, "arguments": _budget_view(view_args, scopes)})
                from . import post_review_hooks
                if (post_call := post_review_hooks.budget_post_preview_call(args, VIEW_TOOL, _budget_view, scopes)):
                    expanded.append(post_call)
    return expanded


def validate_handle(value):
    """Return True when ``value`` matches the canonical long scene handle pattern."""
    import re
    return type(value) is str and re.fullmatch(HANDLE_PATTERN, value) is not None
