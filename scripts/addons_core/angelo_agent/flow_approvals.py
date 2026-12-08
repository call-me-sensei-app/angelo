# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Approval text for Generation Flow tools: every paid generation is listed on the card.

Card text is translated where it is drawn (``ui_text``): whole sentences with
named placeholders, so a translator can move the counts, accounts and costs
but never drop one. ``flow_prices.describe`` stays English for tool results;
``price_text`` is its display twin.
"""

from . import flow_prices
from .flow_setup import step_label
from .flow_templates import flow_label
from .ui_text import iface_, n_, plural_

# A Generation Flow step whose connection binds another key or account than the person approved, or none
# (flow_host.StudioFlowHost.check_binding). Stored in English in the run's result (what the agent reads); translated where
# a person reads it (``step_error``).
BINDING_REFUSED = n_("This step's generation connection changed or became unavailable after you approved the run, so "
                     "the run stopped and starts nothing more. Generations already sent may still finish and be "
                     "billed. Run the flow again to review and approve it")


# Its one-line form, where a single line is shown (a step's row, a status bar); the full text is wrapped beside it.
BINDING_REFUSED_SHORT = n_("Stopped: this step's connection changed after you approved the run")


def step_error(error, short=False):
    """A run step's error as a person reads it: Angelo's own refusal translated (``short``: its one-line form), a
    provider's words as they are."""
    if error == BINDING_REFUSED:
        return iface_(BINDING_REFUSED_SHORT if short else BINDING_REFUSED)
    return error


def price_text(total, unknown, lines=()):
    """``flow_prices.describe`` for display: the same facts, in the interface language, dated by the oldest price
    row among ``lines`` (the selection's priced steps)."""
    if unknown and not total:
        return iface_("price unknown")
    from .media_disclosure import amount as figure   # A positive sub-cent total keeps its digits, never $0.00.
    amount, date = figure(total), flow_prices.prices_as_of(lines)
    if unknown:
        return iface_("at least ≈ ${amount} (estimate, prices as of {date})", amount=amount, date=date)
    return iface_("≈ ${amount} (estimate, prices as of {date})", amount=amount, date=date)


def step_cost(line):
    """'≈ $0.0047' for a plan line's generations, or "price unknown"."""
    from .media_disclosure import amount
    each = line["price_each"]
    return "≈ $" + amount(each * line["count"]) if each is not None else iface_("price unknown")


def step_transfer(line):
    """The sentences naming who receives a generating plan line's images (a video's frames are images it uploads)."""
    from .media_disclosure import transfer
    images = len((line.get("approval") or {}).get("references") or ())
    return [text for text, _icon in transfer(flow_prices._mode(line), images)]


# The person's Flow Stop (flow_runner.FlowRun.stop; the Workflows tab's too): queued steps never start, fal is asked to
# cancel the videos and 3D models Angelo is following (StudioJobs.stop(remote=True)), and anything else already sent,
# a paused job included (no worker follows it), is not cancelled (Codex r2 SHOULD).
STOP = n_("Stop starts no new steps and asks fal to cancel the videos and 3D models Angelo is following. Anything "
          "else already sent, a paused job included, isn't cancelled and may still finish, be billed and be saved.")


def later_text(selection):
    """The deferred steps' line: their count and subtotal, with the unknown-price language ``price_text`` uses (a
    batch of unknown prices reads "price unknown", never ≈ $0.00)."""
    total = price_text(selection["later_total"], selection["later_unknown"], selection["later"])
    return plural_(len(selection["later"]), "After review: {count} more step, {total}, on a new card",
                   "After review: {count} more steps, {total}, on a new card", total=total)


def run_lines(review, choices=None):
    """(rows, selection) for a run card: one row per step that would generate."""
    selection = review.selection(choices)
    now = {line["node"] for line in selection["now"]}
    later = {line["node"] for line in selection["later"]}
    rows = []
    for line in review.plan["lines"]:
        if line["action"] == "REUSE":
            rows.append({"node": line["node"], "text": iface_("{label} · reused, free", label=step_label(line["label"])), "state": "REUSE"})
            continue
        if line["action"] != "GENERATE":
            rows.append({"node": line["node"], "state": line["action"],
                         "text": iface_("{label} · can't run: {reason}", label=step_label(line["label"]), reason=line["reason"])})
            continue
        cost = step_cost(line)
        state = "NOW" if line["node"] in now else "LATER" if line["node"] in later else "LEFT_OUT"
        fields = dict(label=step_label(line["label"]), count=line["count"], account=line["account"], cost=cost)
        text = (iface_("{label} ×{count} · {account} · {cost}", **fields) if state == "NOW" else
                iface_("{label} ×{count} · {account} · {cost} · after review, next card", **fields) if state == "LATER" else
                iface_("{label} ×{count} · {account} · {cost} · left out", **fields))
        text = " · ".join((text, *step_transfer(line)))   # Who receives its images (frames too), as Studio says it.
        rows.append({"node": line["node"], "state": state, "stop": selection["stops"].get(line["node"], False), "text": text})
    return rows, selection


def message(name, args, usage_label=""):
    if name == "angelo_flow_build":
        nodes, removed = args.get("nodes", []), args.get("remove", [])
        body = [iface_("Edit Generation Flow “{flow}”", flow=flow_label(args["flow"])) if args.get("expected_revision")
                else iface_("Create Generation Flow “{flow}”", flow=flow_label(args["flow"]))]
        if nodes:
            body.append(iface_("Set {nodes}", nodes=", ".join(n.get("id", "?") for n in nodes[:8]) + ("…" if len(nodes) > 8 else "")))
        if removed:
            body.append(iface_("Remove {nodes}", nodes=", ".join(removed[:8])))
        if args.get("links") or args.get("unlink"):
            body.append(plural_(len(args.get("links", [])) + len(args.get("unlink", [])), "Rewire {count} input", "Rewire {count} inputs"))
        return {"title": iface_("Edit Generation Flow"), "body": "\n".join(body),
                "warning": iface_("Free and undoable. Nothing is generated; runs need their own approval.")}
    if name == "angelo_flow_choose":
        return {"title": iface_("Choose an output in “{flow}”", flow=flow_label(args["flow"])),
                "body": iface_("Pass asset {asset} from '{node}' to the steps after it.", asset=args["asset_id"], node=step_label(args["node"])),
                "warning": iface_("Free and undoable. Steps after it become out of date until they run again.")}
    review = args.get("_review")
    if review is None:
        return {"title": iface_("Run Generation Flow “{flow}”", flow=flow_label(args["flow"])), "body": iface_("Preparing the itemized plan…"), "warning": ""}
    rows, selection = run_lines(review, args.get("_choices"))
    total = price_text(selection["total"], selection["unknown_prices"], selection["now"])
    body = "\n".join(("☑ " if row["state"] == "NOW" else "☐ " if row["state"] in {"LATER", "LEFT_OUT"} else "· ") + row["text"]
                     for row in rows)
    body += "\n\n" + plural_(selection["count"], "Runs {count} paid generation now · {total}", "Runs {count} paid generations now · {total}", total=total)
    if selection["later"]:
        body += "\n" + later_text(selection)
    return {"title": plural_(selection["count"], "Run {count} paid generation in “{flow}”", "Run {count} paid generations in “{flow}”",
                             flow=flow_label(args["flow"])), "body": body,
            "warning": iface_("Billed to {account}, NOT your coding subscription. Only the listed generations can run. "
                              "Unchanged steps are reused for free. No automatic retries.",
                              account=usage_label or iface_("these API accounts")) + " " + iface_(STOP)}
