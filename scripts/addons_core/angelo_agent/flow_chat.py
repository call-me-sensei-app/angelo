# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Generation Flow cards in the chat transcript: the itemized run approval and the run's results.

Layout is pure (``approval_layout`` / ``run_layout`` return drawing operations
and hit rectangles), so its geometry is testable without a GPU; ``draw``
executes the operations with the chat renderer's primitives. Thumbnails reuse
Studio's bounded texture cache. Clicking a thumbnail chooses that output;
its + adds the image to the message being written, like an attachment.
"""

from . import card_kit as kit, disclosure_gate, ui_tokens as tk
from .flow_approvals import price_text, run_lines, step_error, step_transfer
from .media_disclosure import amount
from .flow_setup import step_label
from .flow_templates import flow_label
from .ui_text import iface_, join, n_, plural_

PAD, ROW, THUMB, GAP, SMALL = 12, 26, 72, 8, 48
# Run and step states are shown by name (marked here, translated where drawn).
RUN_STATES = {"RUNNING": n_("Running"), "DONE": n_("Done"), "PARTIAL": n_("Partly done"),
              "FAILED": n_("Failed"), "STOPPED": n_("Stopped")}
STEP_STATES = {"QUEUED": n_("Queued"), "RUNNING": n_("Running"), "DONE": n_("Done"), "FAILED": n_("Failed"),
               "SKIPPED": n_("Skipped"), "STOPPED": n_("Stopped")}
NOTHING_SELECTED = n_("Select at least one step above to run")
SCROLL_TO_RUN = n_("Scroll, or make the chat taller, until this whole card shows to run it")


def __getattr__(name):
    roles = {"TEXT": "TEXT", "MUTED": "MUTED", "CARD": "CARD", "PANEL": "PANEL",
             "BUTTON": "LINE", "DISABLED": "DISABLED_FILL", "ACCENT": "TEAL", "WARN": "AMBER"}
    if name in roles:
        return getattr(tk, roles[name])
    if name == "_AMBER_CHIP":
        return tk.over(tk.AMBER_SOFT, tk.PANEL)
    raise AttributeError("module %r has no attribute %r" % (__name__, name))


def is_run_review(call):
    if call.name != "angelo_flow_run":   # Every other approval: no flow_tools import (it needs Blender).
        return False
    from .flow_tools import FlowReview
    return isinstance(call.precondition, FlowReview)


def choices(call, view=None):
    """The card's mutable choices as one chat view shows them (``view``: that view's state, chat_view._views): each
    view of a chat keeps its own, so a choice in one never changes what another view's Run runs (2.2.0 final audit).
    Without a view (no chat drew it): the call's own, what its approval runs."""
    if view is None:
        if not hasattr(call, "flow_selection"):
            call.flow_selection = {"excluded": set(), "stops": {}}
        return call.flow_selection
    return view.setdefault("flow_choices", {}).setdefault(call.id, {"excluded": set(), "stops": {}})


# Why a Run press ran nothing, said on that view's card until its next press.
NOT_SHOWN = n_("Nothing ran: the card changed or moved after it was drawn. Check it, then press Run again.")


def _frozen(picked):
    return tuple(sorted(picked["excluded"])), tuple(sorted(picked["stops"].items()))


def geometry(view, region, scrolls, scale):
    """What a run card's Run press must still see from its draw: the view's scroll, the region's size, the UI scale and
    the language (``chat_view``'s ``_scroll`` and ``ui_scale``)."""
    from .ui_text import language
    return scrolls.get(view.get("scroll_key")), region.width, region.height, scale, language()


def painted(call, view, geometry):
    """Record what ``view`` just drew of a pending run card whose Run it offered (``disclosure_gate``): its choices,
    its plan and the ``geometry`` it was drawn at (scroll, region size, scale, language)."""
    review = call.precondition
    view.setdefault("flow_painted", {})[call.id] = {
        "choice": _frozen(choices(call, view)), "plan": (review.disclosure_token, review.plan.get("digest")),
        "geometry": geometry}


def offered(call, view, ops, region, scrolls, scale):
    """After ``view`` drew a pending run card: record it when its gate offered Run (an ``approve`` hit)."""
    if any(op[0] == "hit" and op[2] == "approve" for op in ops):
        painted(call, view, geometry(view, region, scrolls, scale))


def refused(call, view, context):
    """Whether a Run press in ``view`` (a click or a key) on ``call`` runs nothing: a Flow card whose last offering
    draw doesn't bind (``bind_view``). The card then says why at once (a key press draws nothing by itself)."""
    if call is None or not is_run_review(call):
        return False
    from . import chat_view   # The chat's own scroll and scale (read only for a Flow card's press).
    if bind_view(call, view, geometry(view, context.region, chat_view._scroll, chat_view.ui_scale())) is None:
        return False
    context.area.tag_redraw()
    return True


def bind_view(call, view, geometry):
    """Run in ``view`` (a click or a key): the call gets exactly the choices that view last drew with Run offered,
    once, while the press still sees the ``geometry`` of that draw. None when bound, else why not (said on the card):
    a tick, or a scroll, resize, scale or language change, since the draw, or a second press on one draw. A copy:
    later clicks change nothing in the bound run."""
    record = view.get("flow_painted", {}).pop(call.id, None)
    picked = choices(call, view)
    review = call.precondition
    if (record is None or record["plan"] != (review.disclosure_token, review.plan.get("digest"))
            or record["choice"] != _frozen(picked) or record["geometry"] != geometry):
        view.setdefault("flow_refused", {})[call.id] = NOT_SHOWN
        return NOT_SHOWN
    view.get("flow_refused", {}).pop(call.id, None)
    call.flow_selection = {"excluded": set(picked["excluded"]), "stops": dict(picked["stops"])}
    return None


def _inputs(review):
    """Library images the planned steps read, for the card's input row."""
    seen = []
    for line in review.plan["lines"]:
        for kind, value in (line.get("approval") or {}).get("references", []):
            if kind == "asset" and value not in seen:
                seen.append(value)
    return seen[:6]


def wrapped(wrap, value, width, size):
    """``value``'s rows within ``width`` at ``size``, each drawn whole (the transcript's measured ``wrap``)."""
    return [row.rstrip() for row, _ in wrap(value, max(40, width), size)] or [""]


def detail_text(line):
    """A generating step's Details line: its exact request, its inputs by what they are (a video step's are frames,
    ``flow_graph.plan``) and who receives them, as its row says (``media_disclosure``)."""
    import json
    request = line["approval"]
    fields = dict(node=line['node'], model=request['model'], prompt=request['prompt'],
                  options=json.dumps(request['options'], sort_keys=True))
    text = (plural_(len(request['references']), "{node}: {model} · options {options} · {count} frame · prompt: {prompt}",
                    "{node}: {model} · options {options} · {count} frames · prompt: {prompt}", **fields)
            if line.get("type") == "GENERATE_VIDEO" else
            plural_(len(request['references']), "{node}: {model} · options {options} · {count} reference · prompt: {prompt}",
                    "{node}: {model} · options {options} · {count} references · prompt: {prompt}", **fields))
    return " · ".join((text, *step_transfer(line)))


def approval_layout(call, x, top, width, wrap, line_height, details=False, note="", band=None, covers=(), view=None):
    """(ops, height) for a pending angelo_flow_run approval. ``details`` adds each step's exact request; ``note`` is
    the muted line saying why it asks in Auto (``approval_wait.reason_text``), under the warning. ``band``: the
    transcript's visible (bottom, top) where the card is drawn; None lays it out alone (its height). ``covers``: what
    is drawn over the transcript after it (the Rules page, the @ list: chat_view's transcript covers). ``view``: the
    chat view drawing it (chat_view._views), whose own choices it shows (``choices``)."""
    review, picked = call.precondition, choices(call, view)
    rows, selection = run_lines(review, picked)
    # The decision-card language (chat_card_draw): amber rail, a Needs your approval chip, the action as the title.
    amber_chip = tk.over(tk.AMBER_SOFT, tk.PANEL)
    left, full = x, width
    x, width = x + 4, width - 4   # Everything on the card shares one edge, clear of the amber rail.
    ops, y = [], top - PAD - 22
    chip_x = x + PAD
    for label, fill, color in ((iface_("Needs your approval"), amber_chip, kit.AMBER),
                               (iface_("Uses API credits"), amber_chip, kit.AMBER)):
        chip_w = 20 + 6.2 * len(label)
        ops.append(("rect", chip_x, y - 4, chip_w, 20, fill, 10))
        ops.append(("text", label, chip_x + 10, y + 2, 11, color, chip_w - 14))
        chip_x += chip_w + 6
    y -= 30
    ops.append(("text", iface_("Run Generation Flow “{flow}”", flow=flow_label(review.tree_name)), x + PAD, y, 16, tk.TEXT, width - 2 * PAD))
    y -= 6
    inputs = _inputs(review)
    if inputs:
        y -= SMALL + GAP
        ops.append(("text", iface_("Inputs"), x + PAD, y + SMALL / 2 - 4, 11, tk.MUTED, 60))
        for index, identity in enumerate(inputs):
            ops.append(("thumb", identity, x + PAD + 52 + index * (SMALL + GAP), y, SMALL, SMALL, False))
    # Each step's account and cost, the totals and the warning wrap whole (``wrapped``): Run is never offered beside a
    # row cut short (2.2.0 audit of F5final16: the card elided them). A row of several lines grows the card.
    for row in rows:
        y -= ROW
        if row["state"] in {"NOW", "LATER", "LEFT_OUT"}:
            room = width - 2 * PAD - 150
            lines = wrapped(wrap, row["text"], room, 12)
            box = (x + PAD, y - 3, 16, 16)
            ops.append(("rect",) + box + (tk.LINE, 4))
            if row["state"] != "LEFT_OUT":
                ops.append(("text", "✓", box[0] + 3, box[1] + 3, 12, tk.TEAL if row["state"] == "NOW" else tk.MUTED, 14))
            tall = (len(lines) - 1) * (line_height - 4)
            ops.append(("hit", (x + PAD - 4, y - 8 - tall, width - 2 * PAD - 120, ROW + tall), "flow_toggle",
                        (call.id, row["node"])))
            stop = (x + width - PAD - 112, y - 6, 112, 20)
            ops.append(("rect",) + stop + (tk.LINE if row["stop"] else tk.DETAIL_FILL, 6))
            ops.append(("text", iface_("Stop for review") if row["stop"] else iface_("No review stop"), stop[0] + 8, stop[1] + 5, 11,
                        tk.TEXT if row["stop"] else tk.MUTED, stop[2] - 12))
            ops.append(("hit", stop, "flow_stop", (call.id, row["node"])))
            for index, value in enumerate(lines):
                y -= line_height - 4 if index else 0
                ops.append(("text", value, x + PAD + 24, y, 12, tk.TEXT if row["state"] == "NOW" else tk.MUTED, room))
        else:
            for index, value in enumerate(wrapped(wrap, "· " + row["text"], width - 2 * PAD, 12)):
                y -= line_height - 4 if index else 0
                ops.append(("text", value, x + PAD, y, 12, tk.MUTED, width - 2 * PAD))
    if details:
        for line in review.plan["lines"]:
            if not line.get("approval"):
                continue
            for value, _ in wrap(detail_text(line), max(40, width - 2 * PAD), 11)[:6]:
                y -= line_height - 4
                ops.append(("text", value.rstrip(), x + PAD, y, 11, tk.MUTED, width - 2 * PAD))
    y -= ROW + 4
    total = price_text(selection["total"], selection["unknown_prices"], selection["now"])
    for index, value in enumerate(wrapped(wrap, plural_(selection["count"], "Runs {count} paid generation now · {total}",
                                                        "Runs {count} paid generations now · {total}", total=total),
                                          width - 2 * PAD, 13)):
        y -= line_height if index else 0
        ops.append(("text", value, x + PAD, y, 13, tk.TEXT, width - 2 * PAD))
    if selection["later"]:
        from .flow_approvals import later_text   # Unknown prices said as such, never ≈ $0.00 (2.2.0 final audit).
        for value in wrapped(wrap, later_text(selection), width - 2 * PAD, 12):
            y -= line_height
            ops.append(("text", value, x + PAD, y, 12, tk.MUTED, width - 2 * PAD))
    from .flow_approvals import message
    warning = message("angelo_flow_run", dict(call.arguments, _review=review, _choices=picked), getattr(call, "usage_label", ""))["warning"]
    y -= 4   # The warning is its own group under the total.
    for value, _ in [*wrap(warning, max(40, width - 2 * PAD), 11), *(wrap(note, max(40, width - 2 * PAD), 11) if note else ())]:
        y -= line_height - 4
        ops.append(("text", value.rstrip(), x + PAD, y, 11, tk.MUTED, width - 2 * PAD))
    # Run is offered only while everything above it is in the transcript's visible ``band`` (bottom, top), drawn whole
    # (``wrapped``): scrolled partly out of view, Run is drawn off and says why (disclosure_gate).
    # The card down to its Run row must be in the band, and each step's column wide enough for the transcript's wrap,
    # whose narrowest row is 40 (``wrapped``): narrower, ``draw`` would elide its account or cost (Codex MUST 4).
    gate = disclosure_gate.Gate('flow_run_chat')
    gate.part(not rows or width - 2 * PAD - 150 >= 40)
    y -= 18 + 28
    span = (left, y, full, top - y)
    gate.part(disclosure_gate.uncovered(span, covers), rect=span,
              clip=None if band is None else (left, band[0], full, band[1] - band[0]))
    runnable = selection["count"] > 0
    offered = runnable and gate.offered()
    buttons = ((iface_("Run {count}", count=selection["count"]) if runnable else iface_("Nothing selected"), "approve" if offered else None),
               (iface_("Decline"), "decline"), (iface_("Hide details") if details else iface_("Details"), "flow_details"))
    for index, (label, action) in enumerate(buttons):
        rect = (x + PAD + index * 112, y, 104, 30)
        # Run is the teal primary, Decline the quiet secondary, Details a text toggle (chat_card_draw's action row).
        fill = (kit.TEAL if action == "approve" else kit.PANEL_HOVER if action == "decline" else kit.PANEL
                if action else tk.DISABLED_FILL)
        ops.append(("rect",) + rect + (fill, 8))
        ops.append(("text", label, rect[0] + 12, rect[1] + 10, 12.5, kit.INK if action == "approve" else
                    tk.TEXT if action == "decline" else tk.MUTED, rect[2] - 14))
        # A disabled button still answers the pointer: the not-allowed cursor and why (canvas_controls).
        ops.append(("hit", rect, action, call.id) if action else
                   ("hit", rect, "disabled", NOTHING_SELECTED if not runnable or index else SCROLL_TO_RUN))
    refusal = (view or {}).get("flow_refused", {}).get(call.id)
    for value in wrapped(wrap, iface_(refusal), width - 2 * PAD, 12) if refusal else ():   # Why the last press here
        y -= line_height   # ran nothing: under Run, outside the span its gate measures (Codex r2 SHOULD).
        ops.append(("text", value, x + PAD, y, 12, kit.AMBER, width - 2 * PAD))
    height = top - y + PAD
    card = [("rect", left, top - height, full, height, kit.LINE, 13),
            ("rect", left + 1, top - height + 1, full - 2, height - 2, kit.PANEL, 12),
            ("rect", left + 1, top - height + 1, 4, height - 2, kit.AMBER, 2)]
    return card + ops, height


def has_card(message):
    from .legacy_names import current_tool_name
    result = message.get("result") or {}
    return (message.get("role") == "activity" and current_tool_name(message.get("tool", "")) == "angelo_flow_run"
            and bool(result.get("run_id")))


def run_data(message):
    """The run's live summary while it runs in this session, else the saved result."""
    from . import flow_host
    result = message.get("result") or {}
    run = flow_host.run_for(result.get("run_id"))
    return run.result() if run else result


def run_layout(message, x, top, width, wrap, line_height):
    """(ops, height) for a flow run's results inside its activity row."""
    from . import flow_host
    import bpy
    data = run_data(message)
    flow = data.get("flow", "")
    tree = bpy.data.node_groups.get(flow) if flow else None
    ops, y = [], top - PAD - 12
    status = iface_(RUN_STATES[data["status"]]) if data.get("status") in RUN_STATES else iface_("Running…")
    if data.get("review_stop"):
        status = iface_("Stopped for your pick")
    ops.append(("text", iface_("Generation Flow “{flow}” · {status}", flow=flow_label(flow), status=status), x + PAD, y, 12, tk.TEXT, width - 2 * PAD - 90))
    live = flow_host.run_for((message.get("result") or {}).get("run_id"))
    if live and not live.finished:
        stop = (x + width - PAD - 80, y - 6, 80, 22)
        ops.append(("rect",) + stop + (tk.LINE, 6))
        ops.append(("text", iface_("Stop"), stop[0] + 22, stop[1] + 6, 11, tk.TEXT, 50))
        ops.append(("hit", stop, "flow_stop_run", live.id))
    library = flow_host.library().assets
    for step in data.get("steps", []):
        y -= ROW
        current = flow_host.node_state(tree, step["node"]) if tree else None
        chosen = (current or {}).get("chosen") or step.get("chosen")
        label = iface_("{node} · {state}", node=step_label(step["node"]),
                       state=iface_(STEP_STATES[step["state"]]) if step["state"] in STEP_STATES else step["state"].title())
        if step.get("error"):
            label = join([label, step_error(step["error"], short=True)])
        ops.append(("text", label, x + PAD, y, 12, tk.AMBER if step["state"] in {"FAILED", "SKIPPED"} else tk.TEXT, width - 2 * PAD))
        outputs = step.get("outputs", [])[:4]
        if not outputs:
            continue
        y -= THUMB + GAP
        for index, identity in enumerate(outputs):
            rect = (x + PAD + index * (THUMB + GAP), y, THUMB, THUMB)
            asset = library.get(identity) or {}
            ready = asset.get("status") == "ready"
            ops.append(("thumb", identity, *rect, identity == chosen))
            if not ready:
                ops.append(("text", "…" if asset.get("status") not in {"failed", "stopped"} else iface_("failed"),
                            rect[0] + 26, rect[1] + 30, 12, tk.MUTED, THUMB - 8))
                continue
            # The chat gives a click to the first hit that holds it (chat_view's mouse handler), so the inset "+" is
            # registered before the thumbnail's Choose it sits on: a click on "+" attaches, anywhere else chooses.
            if asset.get("kind") == "IMAGE":
                plus = (rect[0] + THUMB - 22, rect[1] + THUMB - 22, 20, 20)
                ops.append(("rect",) + plus + (tk.PANEL, 5))
                ops.append(("text", "+", plus[0] + 6, plus[1] + 4, 13, tk.TEXT, 14))
                ops.append(("hit", plus, "flow_attach", identity))
            if tree is not None and current and identity in current.get("outputs", []):
                ops.append(("hit", rect, "flow_choose", (flow, step["node"], identity)))
    if data.get("stopped_because"):   # The run's own refusal, whole: what was and wasn't sent, and what to do.
        for value, _ in wrap(step_error(data["stopped_because"]), max(40, width - 2 * PAD), 11):
            y -= line_height - 4
            ops.append(("text", value.rstrip(), x + PAD, y, 11, tk.AMBER, width - 2 * PAD))
    if data.get("review_stop"):
        note = iface_("Click the variant to continue with, then ask Angelo to continue, or use “From here” on that node "
                      "in the Node Editor. The next steps need a new approval.")
        for value, _ in wrap(note, max(40, width - 2 * PAD), 11):
            y -= line_height - 4
            ops.append(("text", value.rstrip(), x + PAD, y, 11, tk.MUTED, width - 2 * PAD))
    height = top - y + PAD
    return [("rect", x, top - height, width, height, tk.PANEL, 10)] + ops, height


def draw(ops, hits, elide, shape, text, thumbnail):
    """Execute layout operations with the chat renderer's primitives; hits go to the chat's hit list."""
    from . import flow_host
    library = flow_host.library().assets
    for op in ops:
        kind = op[0]
        if kind == "rect":
            shape(*op[1:7])
        elif kind == "text":
            _, value, x, y, size, color, limit = op
            text(elide(value, max(8, limit), size), x, y, size, color)
        elif kind == "thumb":
            _, identity, x, y, w, h, selected = op
            if selected:
                shape(x - 3, y - 3, w + 6, h + 6, tk.TEAL, 8)
            shape(x, y, w, h, tk.LINE, 6)
            asset = library.get(identity)
            if asset and asset.get("status") == "ready":
                thumbnail(asset, (x + 2, y + 2, w - 4, h - 4))
        elif kind == "hit":
            hits.append(op[1:])


def dispatch(context, controller, action, value):
    """Handle a flow card click on the main thread. Returns whether it did what its button says: the chat runs the
    tick, review stop, Choose, Attach and Stop through ``chat_cards.perform``, which says a falsy result as a refusal
    (``chat_cards.REFUSED``); Details, Run and Decline have their own routes."""
    import bpy
    if action in {"flow_toggle", "flow_stop"}:
        call = controller.pending.get(value[0])
        if call is None or not call.approval or not is_run_review(call):
            return False
        from .chat_view import _views
        picked, node = choices(call, _views.setdefault(context.area.session_uid, {})), value[1]   # This view's.
        if action == "flow_toggle":
            picked["excluded"].symmetric_difference_update({node})
        else:
            line = next(l for l in call.precondition.plan["lines"] if l["node"] == node)
            picked["stops"][node] = not picked["stops"].get(node, line["review"])
        return True
    if action == "flow_choose":
        return 'FINISHED' in bpy.ops.angelo.flow_choose(tree=value[0], node=value[1], asset_id=value[2])
    if action == "flow_attach":
        from . import flow_host
        asset = flow_host.library().assets.get(value)
        if not asset or asset.get("status") != "ready" or asset.get("kind") != "IMAGE":
            return False
        path = flow_host.library().checked_file(asset, asset["files"][0])
        added = controller.references.import_images([str(path)], controller.attachments)
        controller.attachments.extend(added)
        return bool(added)
    if action == "flow_stop_run":
        from . import flow_host
        return flow_host.stop_run(value)
    return False
