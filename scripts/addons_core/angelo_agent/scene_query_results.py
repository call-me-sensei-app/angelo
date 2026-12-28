# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bounded result shaping, literal search filters and immutable snapshot comparisons."""

from itertools import islice
import time
from . import field_encodings
from .object_bounds import instance_fact
from .scene_read_values import BudgetExceeded, dump, hash_value
from .visibility_facts import Pass


def bounded_nested(value, output, path):
    if isinstance(value, dict):
        return {k: bounded_nested(v, output, path+"."+k) for k, v in value.items()}
    if isinstance(value, list):
        # Scalar numeric arrays are semantic values, not paginated collections.
        if not value or all(v is None or type(v) in (int, float, bool, str) for v in value) and len(value) <= 16:
            return list(value)
        return [bounded_nested(v, output, path) for v in output.listing(value, path)]
    return value


def section_fallback(obj, section, work, metadata, geometry):
    """Over-budget geometry must not suppress inexpensive material/rig data."""
    if section == "MODIFIERS":
        return metadata.modifiers(obj, work)[0]
    if section == "MATERIALS":
        return metadata.materials(obj, work)
    if section == "RIG":
        return metadata.rig(obj, work)
    if section == "ANIMATION":
        return {"object": metadata.animation(obj, work), "data": metadata.animation(obj.data, work) if obj.data else None,
                "shape_keys": metadata.animation(obj.data.shape_keys, work) if obj.type == "MESH" and obj.data.shape_keys else None,
                "materials": [metadata.animation(s.material, work) for s in obj.material_slots if s.material]}
    if section == "UV":
        return geometry.uv_metadata(obj, work)
    if section == "CAMERA_LIGHT":
        return metadata.camera_light(obj, work)
    return None


def detail_sections(obj, sections, state, relationships, output, budget, metadata, geometry):
    """Bounded detail sections for one fresh capture; over-budget reads are explicit.

    ``relationships`` is the (edges, complete) pair read before the cache lookup,
    and ``budget`` creates a read budget sharing the detail's deadline.
    """
    shaped = {}
    for section in sections:
        field = section.lower()
        if section == "MESH":
            try:
                value = geometry.mesh(obj, budget(), details=True, output=output,
                                      captured=state["captured"].get("mesh"))
                if value:
                    value.pop("uv_layers", None)
            except BudgetExceeded:
                value = {"source": "LIVE_EDIT_MESH" if obj.mode == "EDIT" else "ORIGINAL_MESH", "unavailable": "work_budget"}
                if obj.type == "MESH" and obj.mode != "EDIT":
                    value.update(vertices=len(obj.data.vertices), edges=len(obj.data.edges), faces=len(obj.data.polygons), corners=len(obj.data.loops))
                output.omitted.append({"field": "mesh", "reason": "work_budget"})
        elif section == "UV":
            try:
                mesh_captured = state["captured"].get("mesh")
                if isinstance(mesh_captured, dict) and "uv_layers" in mesh_captured:
                    value = mesh_captured["uv_layers"]
                elif isinstance(mesh_captured, dict):
                    try:
                        value = geometry.uv_details(obj, budget())
                    except BudgetExceeded:
                        value = geometry.uv_metadata(obj, budget())
                else:
                    value = geometry.uv_metadata(obj, budget())
            except BudgetExceeded:
                value = {"unavailable": "work_budget"}
                output.omitted.append({"field": "uv", "reason": "work_budget"})
        elif section == "RELATIONSHIPS":
            value = relationships[0]
            if not relationships[1]:
                output.omitted.append({"field": "relationships", "reason": "work_budget"})
        else:
            value = state["captured"].get(field)
            if value is None:
                try:
                    value = section_fallback(obj, section, budget(), metadata, geometry)
                except BudgetExceeded:
                    value = {"unavailable": "work_budget"}
                    output.omitted.append({"field": field, "reason": "work_budget"})
        shaped[field] = bounded_nested(value, output, field)
    return shaped


def payload_bound(result, max_payload_bytes):
    """Hard byte budget, with explicit section omission rather than hidden loss."""
    truncations = result.get("truncations", [])
    if len(truncations) > 128:
        result.update(truncation_report_total=len(truncations), truncation_report_truncated=True)
        result["truncations"] = truncations[:128] + [{"reason": "truncation_report_limit", "omitted_records": len(truncations)-128}]
    if len(dump(result).encode("utf-8")) <= max_payload_bytes:
        return result
    result["truncated"] = True
    result.setdefault("truncations", []).append({"reason": "payload_byte_budget", "limit": max_payload_bytes})
    if "sections" in result:
        for section in reversed(list(result["sections"])):
            result["sections"][section] = {"unavailable": "payload_byte_budget"}
            if len(dump(result).encode("utf-8")) <= max_payload_bytes:
                return result
    for field in ("objects", "relationships", "changes"):
        if field in result:
            original = len(result[field])
            while result[field] and len(dump(result).encode("utf-8")) > max_payload_bytes:
                result[field].pop()
            result["truncations"].append({"field": field, "returned": len(result[field]), "page_items_before_byte_limit": original,
                                           "recovery": "Query again with a smaller limit; this cursor must not be used to skip omitted entries"})
            result["next_cursor"] = None
            if isinstance(result.get("page"), dict):
                result["page"]["returned"] = len(result[field])
            while result[field] and len(dump(result).encode("utf-8")) > max_payload_bytes:
                result[field].pop()
                if isinstance(result.get("page"), dict):
                    result["page"]["returned"] = len(result[field])
                result["truncations"][-1]["returned"] = len(result[field])
    if len(dump(result).encode("utf-8")) > max_payload_bytes:
        return {"read_only": True, "truncated": True, "document_epoch": result.get("document_epoch"),
                "observation_token": result.get("observation_token"), "next_cursor": None,
                "truncations": [{"reason": "payload_byte_budget", "limit": max_payload_bytes}],
                "recovery": "Repeat with a smaller limit or fewer detail sections; no omitted page entries can be skipped"}
    return result


def compile_filter(args):
    """Pre-casefold literal filter arguments once per scene scan."""
    return (
        args["query"].casefold(),
        args["types"],
        "selected" in args,
        args.get("selected"),
        "visible" in args,
        args.get("visible"),
        "collection" in args,
        args.get("collection"),
        args["modifier"].casefold() if "modifier" in args else None,
        args["material"].casefold() if "material" in args else None,
    )


def object_matches_compiled(obj, compiled, selected, visible, collections_of):
    """Fast literal filter predicate accepting pre-casefolded criteria and lazy selection/visibility getters."""
    query_cf, types, has_sel, want_sel, has_vis, want_vis, has_col, want_col, mod_cf, mat_cf = compiled
    if (query_cf and query_cf not in obj.name.casefold()) or (types and obj.type not in types):
        return False
    if has_sel and (selected() if callable(selected) else selected) != want_sel:
        return False
    if has_vis and (visible() if callable(visible) else visible) != want_vis:
        return False
    if has_col and not any(c.name == want_col for c in collections_of(obj)):
        return False
    if mod_cf is not None and not any(m.name.casefold() == mod_cf or m.type.casefold() == mod_cf for m in obj.modifiers):
        return False
    if mat_cf is not None and not any(s.material and mat_cf in s.material.name.casefold() for s in obj.material_slots):
        return False
    return True


def object_matches(obj, args, selected, visible, collections_of):
    """The literal search filters. Every search coverage applies exactly these."""
    return object_matches_compiled(obj, compile_filter(args), selected, visible, collections_of)


def matching_objects(window, args, snapshot, object_handle, scan_limit, collections_of):
    """``(matches, complete)`` over the snapshot's rows within ``scan_limit`` (a row the pass did not capture is
    skipped, the rest still filtered). collections_of is the snapshot pass's reader; a collection filter asks it for its
    index first, and without one (each object's collections walked one by one) checks the reader's read deadline before
    every such read, the first included, stopping with ``complete`` False so the result says its count is not exact."""
    matches, complete, unindexed_deadline = [], True, None
    compiled = compile_filter(args)
    if compiled[6] and hasattr(collections_of, "ensure_index") and not collections_of.ensure_index():
        unindexed_deadline = getattr(collections_of, "deadline", None)
    for obj in islice(window.scene.objects, scan_limit):
        row = snapshot["objects"].get(object_handle(obj))
        if row is None:
            continue
        if unindexed_deadline is not None and time.monotonic() > unindexed_deadline:
            complete = False
            break
        summary = row["summary"]
        if object_matches_compiled(obj, compiled, summary["selected"], summary["visible"], collections_of):
            matches.append(summary)
    matches.sort(key=lambda o: int(o["object"].rsplit(":", 1)[1]))
    return matches, complete


def search_matches(window, args, snapshot, object_handle, scan_limit, collections_of):
    """``(matches, pin, exact)`` for a whole-scene search: its matches (``matching_objects``), what its cursors pin
    (the snapshot fingerprint and the ordered match handles, so a filter that stops at a different point on the next
    page of an unchanged scene is refused, never skipping or repeating a match) and whether its count is exact."""
    matches, complete = matching_objects(window, args, snapshot, object_handle, scan_limit, collections_of)
    pin = snapshot["fingerprint"] + ":" + hash_value([match["object"] for match in matches])
    return matches, pin, snapshot["membership_complete"] and complete


def hidden_rows(window, rows, object_handle):
    """A search page's object rows, each a copy with ``visibility`` for an object something hides
    (``visibility_facts``; read for the page's rows only, never cached with the snapshot).

    Scene.objects.get is a linear scene walk that rebuilds its collection iterator each time. Resolve the
    page's observed handles in one pass instead, checking exact identity only for its requested UIDs. Names
    may be shortened, renamed or shared by linked objects. Keep no RNA references beyond this query.
    """
    hidden, shown = Pass(getattr(window, "view_layer", None)), []
    wanted = {row["object"] for row in rows}
    pending = {int(handle.rsplit(":", 1)[1]) for handle in wanted}
    objects = {}
    if pending:
        for obj in window.scene.objects:
            uid = obj.session_uid
            if uid not in pending:
                continue
            handle = object_handle(obj)   # A matching UID alone never authorizes a stale or replaced handle.
            if handle in wanted:
                objects[handle] = obj
            pending.remove(uid)
            if not pending:
                break
    for row in rows:
        obj = objects.get(row["object"])
        facts = hidden.of(obj) if obj is not None else None
        shown.append(dict(row, visibility=facts) if facts else row)
    return shown


def delta_changes(before, after):
    old, new = before["objects"], after["objects"]
    changes = []
    for key in sorted(new.keys() - old.keys()):
        changes.append({"change": "ADDED" if before["membership_complete"] else "NEWLY_OBSERVED", "object": new[key]["summary"]})
    for key in sorted(old.keys() - new.keys()):
        changes.append({"change": "REMOVED" if after["membership_complete"] else "NO_LONGER_OBSERVED", "object": old[key]["summary"]})
    unchanged = 0
    uncertain = 0
    for key in sorted(new.keys() & old.keys()):
        # A field whose two digests come from different readers (an object that moved between the native fast pass
        # and the Python capture, or into Edit Mode) is not compared: unknown, never an exact change (field_encodings).
        skipped = field_encodings.uncompared(old[key], new[key])
        fields = sorted(field for field in new[key]["fields"] if field not in skipped
                        and (field not in old[key]["fields"] or new[key]["fields"][field] != old[key]["fields"][field]))
        captured_exact = old[key]["exact"] and new[key]["exact"]
        exact = captured_exact and not skipped
        if fields:
            changes.append({"change": "MODIFIED", "object": new[key]["summary"], "fields": fields, "exact": exact})
        elif exact:
            unchanged += 1
        else:
            reason = "revision_source_changed" if captured_exact else "baseline_or_current_work_budget"
            changes.append({"change": "UNCERTAIN", "object": new[key]["summary"], "reason": reason})
        uncertain += not exact
    return changes, unchanged, uncertain


GEOMETRY_NOTE = ("GEOMETRY local_bounds and counts describe its base data, which it does not show: instances.bounds "
                 "is what it shows")


def instance_detail(window, obj):
    """``{"instances": ...}`` for an object that makes them (``object_bounds``) and ``{"visibility": ...}`` for one
    something hides (``visibility_facts``), both read live, never cached with the detail: an animated tree moves its
    instances without a revision change, and a collection's eye changes no object's revision. Its own geometry section
    leaves instances out; for an object that shows none of its own, ``geometry_note`` says its GEOMETRY section is its
    base data's."""
    layer = getattr(window, "view_layer", None)
    facts = Pass(layer).of(obj)
    detail = {"visibility": facts} if facts else {}
    fact = instance_fact(obj, getattr(layer, "depsgraph", None))
    if fact is None:
        return detail
    shows_none = fact.get("own_geometry") is False   # Known: an unread fact says nothing of it (REVIEW-OVERLAP-A-2 L5).
    return dict(detail, instances=fact, **({"geometry_note": GEOMETRY_NOTE} if shows_none else {}))
