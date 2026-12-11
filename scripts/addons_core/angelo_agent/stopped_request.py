# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The notice that ends a request the host stopped (``plan_recovery.ended_row``): what failed, in the person's terms,
and the ways out. No ``bpy`` at import. A request the person's own Decline ended (``decision_row``, ``DECISION_ROWS``)
says so as theirs, on every route, with the same ways out except Try Again.

The model wrote its last words before the failure, so they can read as done (2026-11-26 build-accuracy, Opus 5.5
garden bed: nothing was built, the reply described the plan, the ending was the refusal's own text). The row carries
the facts of the step that stopped the request, read from that step's own result, never from its wording:

* ``facts``: the object it acted on (its name as the person knows it: the step's readbacks, else the name the program
  gave it) and the kind of change (``family``, from the operation's kind); the checks that failed. Unknown stays
  unknown: a generic sentence, never a guess.
* ``view``: the kit's notice. The first sentence says what could not be done to which object ("Angelo couldn't give
  “Planter” its material."), then the host's reason (``activity_text.friendly_error``), then what became of the scene.
  Details say which planned results did not come out, in the person's words about the objects they know
  (``CHECK_LINES``); the host's exact text (each check as it wrote it, then its own words) is one Copy Technical
  Details away, never shown: check keys, $aliases, operations and codes mean nothing to a person (audit AC-4).
* Ways out: Try again on both states (the same request sent again, the person's click only, while the notice is the
  chat's latest row); where earlier edits stay, Show what changed (selects and frames the objects this chat changed
  since its request began, ``change_feed``) and Undo these changes (the request's snapshot restored, one step that
  is itself undone by Undo restore).

UI/UX audit 2.2.0 (AC-1, AC-2): the reason named what to change for no one, and Undo had to be found by hand.
Control labels are Title Case, as Blender's (house rule; AC-5).
"""

from .ui_text import iface_, n_

TRY_AGAIN = "notice_try_again"
SHOW_CHANGES = "notice_show_changes"
MAX_CHECKS = 12

# The first sentence by the kind of change that failed; the object is the person's own name (data, untranslated).
SENTENCES = {
    "make": n_("Angelo couldn't make “{object}”."),
    "material": n_("Angelo couldn't give “{object}” its material."),
    "modifier": n_("Angelo couldn't change the modifiers of “{object}”."),
    "shape": n_("Angelo couldn't change the shape of “{object}”."),
    "place": n_("Angelo couldn't place or size “{object}”."),
    "delete": n_("Angelo couldn't remove “{object}”."),
    "join": n_("Angelo couldn't join parts into “{object}”."),
    "convert": n_("Angelo couldn't convert “{object}” to a mesh."),
    "animate": n_("Angelo couldn't animate “{object}”."),
    "change": n_("Angelo couldn't change “{object}”."),
}
UNKNOWN = n_("One step of this request couldn't be done.")
_PLACING = frozenset({"transform", "transform_apply", "origin_set", "parent_set", "batch"})

# A failed check in the person's words, by what it looked at (``validation_spec`` kinds; a kind not listed reads as a
# setting). The object is the person's name for it (data, untranslated).
CHECK_GROUPS = {
    "object_name": "name", "object_exists": "exists",
    "dimensions": "size", "transform": "size", "aim": "size",
    "object_count": "count", "copies": "count",
    "material_values": "material", "material_assignment": "material", "node_graph": "material",
    "modifier": "modifiers", "modifier_stack": "modifiers", "modifier_values": "modifiers",
    "mesh_counts": "shape", "mesh_degenerate": "shape", "mesh_manifold": "shape", "curve_counts": "shape",
    "mesh_section": "section",   # Its cross-section at a fixed plane (the mesh may be right and elsewhere).
    "mesh_clearance": "clearance",   # Its gap to another object.
    "finite_coordinates": "shape", "uv_layer": "shape", "smooth_shading_graph": "shape", "shape_key": "shape",
    "shape_key_audit": "shape",
    "parent": "organize", "collection_membership": "organize", "visibility": "organize",
    "animation": "animation", "keyframes": "animation", "fcurve_modifier": "animation", "nla": "animation",
    "markers": "animation", "bone": "animation", "rig": "animation", "armature_binding": "animation",
    "constraint_values": "animation",
    "property": "setting", "particle_values": "setting", "object_type": "setting", "camera_settings": "setting",
    "light_settings": "setting", "world_settings": "scene",
    "material_identity": "material", "node_link_absence": "material",   # The host's own; a link's graph decides.
}
CHECK_LINES = {
    "name": n_("The name of “{object}” isn't as planned."),
    "exists": n_("“{object}” isn't in the scene."),
    "size": n_("The size or placement of “{object}” isn't as planned."),
    "clearance": n_("“{object}” is closer to another object than planned, or overlaps it."),
    "section": n_("The cross-section of “{object}” isn't as planned."),
    "count": n_("The number of objects isn't as planned."),
    "material": n_("The material of “{object}” isn't as planned."),
    "modifiers": n_("The modifiers of “{object}” aren't as planned."),
    "shape": n_("The shape of “{object}” isn't as planned."),
    "organize": n_("The parent, collection or visibility of “{object}” isn't as planned."),
    "animation": n_("The animation or rig of “{object}” isn't as planned."),
    "setting": n_("A setting of “{object}” isn't as planned."),
    "scene": n_("A setting of the scene isn't as planned."),
}
NAMED = n_("“{object}” is named “{value}”, not as planned.")
STILL_THERE = n_("“{object}” is still in the scene.")
UNCONFIRMED = n_("Angelo couldn't confirm a check of “{object}”.")
UNCONFIRMED_ANY = n_("Angelo couldn't confirm one of the checks.")
ANY_CHECK = n_("One of the checks didn't pass.")
COPY = n_("Copy Technical Details")
# The person's own Decline that ended the request (``decision``), said to them rather than as something
# Angelo couldn't do, and never as the model-facing error ("The user declined this operation. Do not repeat it.",
# English, addressed to "the user"). The model gets no turn after it, so this row is the only reply: what ran before
# the step stays, the step and everything after it did not run. Real runs, 2026-11-26: 40 of 44 declines in billed live
# turns, across seven lanes and both runtimes, ended with that English error and nothing else.
DECISION_ROWS = {
    "DECLINED": n_("You declined this step, so it and anything after it didn't run. Send a message to try another "
                   "way."),
}
DECISION_HEADLINES = {"DECLINED": n_("Declined")}
DECLINED_ERROR = "The user declined this operation. Do not repeat it."   # i18n: Decline's result, model-facing


def request_host(controller):
    """The object holding the request's mutation flag and snapshot: the controller itself, or the host of a request
    context (``routing.RuntimeContext.host``), which is what the Claude routes pass."""
    return getattr(controller, "host", None) or controller


def decision(result):
    """``DECLINED`` when ``result`` is the person's Decline of the step, else None. Only a Decline: an ``EXPIRED``
    result is also a step that started and then ran out of time (a download, a video past the chat's deadline), so it
    cannot say the step didn't run (``call_ended``)."""
    if not isinstance(result, dict):
        return None
    if result.get("error_code") == "DECLINED":
        return "DECLINED"
    return "DECLINED" if result.get("error_code") is None and result.get("error") == DECLINED_ERROR else None


def decision_row(operations, results, problem, controller=None):
    """The row ending a request the person's own Decline ended (every route: plan_recovery.ended_row, codex_plan),
    else None: marked ``decision``, its text said to the person (``DECISION_ROWS``), the host's words kept for Copy
    Technical Details. It claims nothing about earlier steps and offers no scene action: which earlier edits are
    Angelo's is not known reliably here (a script reports its changes apart; a view observes the person's own edit; a
    worker's part snapshot cannot be restored from the lead), so the row says what did not run, and R1's plain row
    offered nothing either (Codex r3 of 9f7034afeda). ``controller`` is accepted for the callers' shape."""
    from .ui_text import notice
    code = decision(results[-1]) if results else None
    if code is None:
        return None
    stopped = dict(facts(operations, results), changed=False, decision=code, reason=str(problem)[:240])
    return dict(notice(DECISION_ROWS[code]), role="system", stopped_request=stopped)


def kept_fields(data, redact):
    """A system row's flags on the stored chat row (``Controller``: a message event's row is rebuilt from the event),
    and a Decline's notice: its facts, every text through ``redact``, and its snapshot. Only a Decline's: every other
    stopped request keeps R1's plain row (its generic notice offered Try Again on a paid job still running and hid a
    download's reason: Codex r2 of dffeea94f4d)."""
    out = {flag: True for flag in ("host_summary", "notice") if data.get(flag) is True and data.get("role") == "system"}
    stopped = data.get("stopped_request")
    if data.get("role") != "system" or not isinstance(stopped, dict) or stopped.get("decision") not in DECISION_ROWS:
        return out
    out["stopped_request"] = _redacted(data["stopped_request"], redact)
    if isinstance(data.get("undo_checkpoint"), str):
        out["undo_checkpoint"] = data["undo_checkpoint"]
    return out


def _redacted(value, redact):
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {key: _redacted(item, redact) for key, item in value.items()}
    if isinstance(value, list):
        return [_redacted(item, redact) for item in value]
    return value


def family(kind, operation):
    """The kind of change ``operation`` (of ``kind``) makes, as ``SENTENCES`` words it."""
    from .action_schemas import CREATE_KINDS
    from .material_rules import KINDS as MATERIAL_KINDS
    named = {"object_delete": "delete", "object_join": "join", "object_convert": "convert"}
    if kind in named:
        return named[kind]
    if kind in CREATE_KINDS and kind != "batch" or operation.get("target") is None and kind != "batch":
        return "make"
    if kind in MATERIAL_KINDS:
        return "material"
    if kind.startswith("modifier_"):
        return "modifier"
    if kind in _PLACING:
        return "place"
    if kind.startswith("mesh_"):
        return "shape"
    if kind.startswith(("keyframe", "property_keyframe", "anim")):
        return "animate"
    return "change"


def _named(target, operations, results):
    """The person's name for ``target`` (a handle or $alias): a readback of it in this request, else the name the
    program gave the object it made."""
    for result in reversed(results):
        for row in (result.get("operation_results") if isinstance(result, dict) else None) or ():
            if isinstance(row, dict) and target in (row.get("alias"), row.get("target")) and row.get("object"):
                return str(row["object"])
    if isinstance(target, str) and target.startswith("$"):
        for operation in operations:
            params = operation.get("parameters") if isinstance(operation, dict) else None
            if isinstance(params, dict) and "$" + str(params.get("alias") or "").lstrip("$") == target:
                return str(params.get("name") or "") or None
    return None


def facts(calls, results):
    """``{"object", "family", "checks"}`` of the step that stopped the request, from its call and result."""
    found = {"object": None, "family": None, "checks": []}
    result = results[-1] if results and isinstance(results[-1], dict) else {}
    call = calls[len(results) - 1] if 0 < len(results) <= len(calls) else None
    arguments = call.get("arguments") if isinstance(call, dict) else None
    operations = arguments.get("operations") if isinstance(arguments, dict) else None
    failed = result.get("failed_operation")
    if isinstance(operations, list) and isinstance(failed, dict) and isinstance(failed.get("index"), int) \
            and 0 <= failed["index"] < len(operations) and isinstance(operations[failed["index"]], dict):
        operation = operations[failed["index"]]
        kind = str(failed.get("kind") or operation.get("kind") or "")
        target = operation.get("target")
        params = operation.get("parameters") if isinstance(operation.get("parameters"), dict) else {}
        name = _named(target, operations, results) if target else (params.get("name") or None)
        found.update(object=str(name)[:64] if name else None, family=family(kind, operation))
    for check in result.get("checks") or ():
        rows = check.get("checks") if isinstance(check, dict) and isinstance(check.get("checks"), list) else [check]
        for row in rows:
            if isinstance(row, dict) and row.get("passed") is False and len(found["checks"]) < MAX_CHECKS:
                found["checks"].append(_check(row, operations or [], results))
    return found


def _check(row, operations, results):
    """A failed check row as the notice keeps it: what it looked at, about which object, and the host's own line."""
    target, kind = row.get("target"), str(row.get("kind") or "")
    planned = _planned(target, operations) if kind == "object_name" else None   # The name it was meant to have.
    name = planned or (_named(target, operations, results) if target else None)
    observed = row.get("observed") if isinstance(row.get("observed"), dict) else {}
    raw = " ".join(str(part) for part in (kind, target, "—", row.get("reason") or row.get("status") or "",
                                          json_text(observed)) if part).strip()[:240]
    value = observed.get("name") if kind == "object_name" else observed.get("exists") if kind == "object_exists" else None
    group = CHECK_GROUPS.get(kind, "setting")
    if kind == "node_link_absence":   # A link left in a material's, a geometry modifier's or the World's graph.
        group = {"world": "scene", "modifier": "modifiers"}.get(row.get("graph"), "material")
    if observed.get("target_exists") is False:   # Its own object is gone, whatever it checked (a key's "exists" isn't).
        group = "exists"
    elif observed.get("other_exists") is False:   # The object it measured against is gone (a clearance's other).
        other = row.get("other")
        group, name = "exists", (_named(other, operations, results) if other else None)
    return {"group": group, "object": str(name)[:64] if name else None,
            "value": str(value)[:64] if isinstance(value, str) else value, "confirmed": row.get("status") == "fail",
            "raw": raw}


def _planned(target, operations):
    for operation in operations:
        params = operation.get("parameters") if isinstance(operation, dict) else None
        if isinstance(params, dict) and isinstance(target, str) and target.startswith("$") \
                and "$" + str(params.get("alias") or "").lstrip("$") == target and params.get("name"):
            return str(params["name"])
    return None


def json_text(observed):
    import json
    return json.dumps(observed, sort_keys=True, default=str)[:120] if observed else ""


def check_line(check):
    """One failed check in the person's words, in their language (a row saved by an earlier build: its own line)."""
    if not isinstance(check, dict):
        return str(check)
    name = check.get("object")
    if not check.get("confirmed"):
        return iface_(UNCONFIRMED, object=name) if name else iface_(UNCONFIRMED_ANY)
    group = check.get("group")
    if group == "name" and name and isinstance(check.get("value"), str) and check["value"] != name:
        return iface_(NAMED, object=name, value=check["value"])
    if group == "exists" and name and check.get("value") is True:
        return iface_(STILL_THERE, object=name)
    template = CHECK_LINES.get(group)
    if template is None or "{object}" in template and not name:
        return iface_(ANY_CHECK)
    return iface_(template, object=name) if "{object}" in template else iface_(template)


def technical(message, stopped):
    """The host's exact text behind the notice, for Copy Technical Details: each failed check as it wrote it, then
    the row's stored (English) text."""
    lines = [check["raw"] if isinstance(check, dict) else str(check) for check in stopped.get("checks") or ()]
    return "\n".join(filter(None, ("\n".join(lines), str(message.get("text") or ""), str(stopped.get("reason") or ""))))


def sentence(stopped):
    """What could not be done to which object, or the generic sentence where the step's facts don't say."""
    template = SENTENCES.get(stopped.get("family")) if stopped.get("object") else None
    return iface_(template, object=stopped["object"]) if template else iface_(UNKNOWN)


def view(message, stopped, reason):
    """The notice's tone, headline, body, Details and ways out (``activity_text.notice_view``)."""
    what = sentence(stopped)
    checks = stopped.get("checks") or ()
    # One header over failed and unconfirmed lines alike: each line says which it is (break-it F2 N-5).
    lines = [iface_("Checks that didn't pass:")] + ["• " + check_line(check) for check in checks]
    details = "\n".join(lines) if checks else None
    # Only the ways out depend on the row's place; what happened (tone, headline, body, Details) is history, read from
    # the row's own facts alone, so it never changes when later work moves the notice up (audit #260: a past notice of
    # a request whose edits stayed said "nothing changed" and "Nothing was built").
    return dict(account(stopped, what, reason), details=details, actions=ways_out(message, stopped))


def account(stopped, what, reason):
    """What became of the request, from its facts only: never from the row's place in the chat (``ways_out``). The
    person's own decision (``decision``) is said as theirs; what changed earlier stays, with its ways out."""
    decision = stopped.get("decision")
    if decision in DECISION_ROWS:   # What did not run, said as the person's; no claim about earlier steps.
        return {"tone": "neutral", "headline": iface_(DECISION_HEADLINES[decision]),
                "body": iface_(DECISION_ROWS[decision])}
    if stopped.get("changed"):
        return {"tone": "coral", "headline": iface_("Angelo couldn't finish this"),
                "body": iface_("{what} {reason}. What it changed earlier in this request stays in your scene.",
                               what=what, reason=reason)}
    return {"tone": "amber", "headline": iface_("Angelo couldn't finish this, so nothing changed"),
            "body": iface_("{what} {reason}. Nothing was built. Try again, or say what to change.", what=what,
                           reason=reason)}


def ways_out(message, stopped):
    """The notice's actions: Try again, Show what changed and Undo these changes only while it is the chat's latest
    row (an older one's request is behind later work, which its snapshot would undo too: chat_blocks marks it
    ``_past``; ``_row`` is the stored row's identity a press is checked against); Copy on every row."""
    row = (message.get("_row", id(message)),)
    past = bool(message.get("_past"))
    # The same request again would ask for the step the person just declined: they say what to do instead.
    again = not (past or message.get("tried_again") or stopped.get("decision") == "DECLINED")
    actions = [(TRY_AGAIN, row, iface_("Try Again"), "primary")] if again else []
    if stopped.get("changed") and not past:
        actions.append((SHOW_CHANGES, row, iface_("Show What Changed"), "secondary"))
        if message.get("undo_checkpoint"):
            actions.append(("restore", message["undo_checkpoint"], iface_("Undo These Changes"), "secondary"))
    # The host's exact text, for a support report (chat_view's "copy"). It changes nothing in the scene, so a past
    # notice keeps it too: an older request's text stays reachable (break-it F2 N-5).
    actions.append(("copy", technical(message, stopped), iface_(COPY), "secondary"))
    return tuple(actions)


def _request_row_of(rows, index):
    from .request_rows import own_words, starts_request
    request = next((row for row in reversed(rows[:index]) if starts_request(row)), None)
    return request if own_words(request) else None


def request_of(rows, index):
    """``(text, references)`` of the person's request the row at ``index`` ended, or None (not the person's own)."""
    from .request_rows import IMAGE_ONLY_TEXT
    request = _request_row_of(rows, index)
    if request is None:
        return None
    text = str(request.get("text") or "")
    return ("" if text == IMAGE_ONLY_TEXT else text), [dict(r) for r in request.get("references") or ()
                                                       if isinstance(r, dict)]


def latest(controller, value):
    """The stopped row the press was on, while it is still the chat's latest row (else None: things moved on)."""
    from . import turn_tail
    rows = controller.state.get("messages") or []
    row = turn_tail.last_row(rows)
    if not (isinstance(value, tuple) and value and isinstance(row, dict) and id(row) == value[-1]
            and isinstance(row.get("stopped_request"), dict)):
        return None
    return row


def try_again(controller, value):
    """The person's click: the same request sent again through the entry point Enter uses (price and approval as
    usual), once; None when the notice is no longer the latest row or the request was not the person's."""
    from . import console
    row = latest(controller, value)
    if row is None or row.get("tried_again") or row["stopped_request"].get("decision") == "DECLINED":
        return False   # After a Decline there is no Try Again (ways_out): never resend the declined step.
    rows = controller.state["messages"]
    row_index = next(index for index, item in enumerate(rows) if item is row)
    request = _request_row_of(rows, row_index)
    found = request_of(rows, row_index)
    if found is None or request is None:
        return False
    row["tried_again"] = True   # One click, one request: the row's buttons go with it.
    console.send_message(controller, found[0], found[1], run_chosen_tools=False,
                         **({"from_plan": True} if request.get("from_plan") is True else {}))
    return True


def show_changes(controller, window):
    """Select and frame the objects this chat changed since its request began (change_feed), in the 3D view."""
    import bpy
    from . import change_feed, scene_queries
    from .merge_framing import _view
    rows = change_feed.recent_objects(controller.state["id"], int(window.scene.session_uid),
                                      scene_queries.document_epoch())
    layer = window.view_layer
    uids = {uid for uid, _name in rows}
    objects = [obj for obj in layer.objects if obj.session_uid in uids and obj.visible_get(view_layer=layer)]
    if not objects:
        return False
    for obj in layer.objects:
        obj.select_set(obj in objects, view_layer=layer)
    layer.objects.active = objects[0]
    found = _view(window)
    if found is not None:
        area, region, _data = found
        with bpy.context.temp_override(window=window, area=area, region=region):
            bpy.ops.view3d.view_selected('EXEC_DEFAULT', use_all_regions=False)
    return True
