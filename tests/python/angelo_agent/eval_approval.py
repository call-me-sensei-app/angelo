# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The live eval's approval settings and the tester's answers to pending cards.

By default each trial's chats keep the product's default approval, Auto bounded
edits (``chat_settings.DEFAULT_APPROVAL``), so a benchmark measures what a
person gets: typed bounded edits run without asking and the in-app tester only
answers what still asks. ``--approval ask`` puts the chats in Ask, for suites
that measure every approval. ``--always-allow-scripts`` sets the person's
Always allow scripts preference in the trial's own profile, as the script
card's button does, so scene Python runs unasked in Auto (the opted-in path).
``--python-approvals`` keeps answering any script that still asks. Each trial
reports the mode its chat actually had (``apply``); a report without one was
recorded in Ask, before the default changed (``eval_gate.approval_mode``), and
the gate tools refuse to compare runs of different modes. Contract:
doc/angelo/agent_execution.rst, "Always allow scripts".
"""

import os

CHOICES = ("default", "ask")


def add_arguments(parser):
    parser.add_argument("--approval", choices=CHOICES, default="default",
                        help="default: each new chat keeps the product's default approval, Auto · bounded edits "
                             "(typed bounded edits run without asking, as for a person); ask: Ask before changes, "
                             "for suites that measure the approval of every edit")
    parser.add_argument("--always-allow-scripts", action="store_true",
                        help="set the person's Always allow scripts preference in the trial's own profile, as the "
                             "script card's button does: scene Python runs without a review in Auto chats")


def check(parser, args, prefix=""):
    """Refuse Always allow scripts with Ask before anything runs (``prefix``: the bench's ``angelo_`` options)."""
    if getattr(args, prefix + "always_allow_scripts", False) and getattr(args, prefix + "approval", "default") == "ask":
        flag = "--" + prefix.replace("_", "-")
        parser.error("%salways-allow-scripts covers Auto chats only; with %sapproval ask every script still asks"
                     % (flag, flag))
    return args


def plan(args):
    return {"approval": getattr(args, "approval", "default"),
            "always_allow_scripts": bool(getattr(args, "always_allow_scripts", False))}


def environment(args):
    """The trial's variables: ``ANGELO_EVAL_APPROVAL`` is ASK or empty (the product default)."""
    return {"ANGELO_EVAL_APPROVAL": "ASK" if getattr(args, "approval", "default") == "ask" else "",
            "ANGELO_EVAL_ALWAYS_ALLOW_SCRIPTS": "1" if getattr(args, "always_allow_scripts", False) else ""}


# In the app (eval_live_agent_session) -----------------------------------------------------------

def options():
    """The chat options the tester sets: none for the product default, Ask for --approval ask."""
    approval = os.environ.get("ANGELO_EVAL_APPROVAL", "")
    if approval not in {"", "ASK"}:
        raise ValueError("ANGELO_EVAL_APPROVAL is ASK or empty")
    return {"approval": approval} if approval else {}


def apply(ui, controller):
    """After the chat's options: Always allow scripts when asked for; the report fields of the chat's actual mode."""
    from angelo_agent import always_allow
    from angelo_agent.chat_settings import clean_options
    if os.environ.get("ANGELO_EVAL_ALWAYS_ALLOW_SCRIPTS") == "1":
        # The person's press of the card's button (C's harness scope: --enable-event-simulate, which the live eval's
        # input isolation adds), saved in this trial's own state folder.
        from qa_person import as_person
        as_person(always_allow.set_enabled, True)
    approval = clean_options(controller.state.get("options"))["approval"]
    return {"approval": approval, "approval_policy": approval + " with test-only typed allowlist for what still asks",
            "always_allow_scripts": bool(controller.always_allow_scripts)}


def offer_collaborators(controller, connection_id, delegation_model, task_set):
    """Only the approved model on this connection, or none in the delegation set's other arm."""
    if delegation_model:
        offered = [dict(entry, models=[m for m in entry["models"] if m["id"] == delegation_model])
                   for entry in controller.collaborators if entry["connection_id"] == connection_id]
        offered = [entry for entry in offered if entry["models"]]
        if not offered:
            raise RuntimeError("--approve-delegation %s is not in this connection's model catalog" % delegation_model)
        controller.collaborators = offered
    elif task_set == "delegation":
        controller.collaborators = []


def answer_pending(bpy, ui, trial, *, delegation):
    """Answer the lead's and workers' cards that still ask, and record each decision in the trial."""
    import eval_live_tasks as live
    import eval_parallel

    for chat, call in eval_parallel.cards(ui, trial.controller):
        lead = chat is trial.controller
        key = call.id if lead else (chat.state["id"], call.id)
        if not call.approval or call.executing or call.authorized or key in trial.decided:
            continue
        if chat._automatic_script(call) or chat._auto_bounded(call):
            continue  # Trusted, always-allowed or Auto-bounded: the chat runs it itself (Controller.pump_tools).
        trial.decided.add(key)
        task = trial.tasks[trial.index] if trial.index < len(trial.tasks) else {}
        decision = (eval_parallel.decide(call.name) if lead else None) or (
            trial.scenario.decide(call.name) if trial.scenario is not None
            else "approve" if call.name in task.get("approvable", ())   # A task's own (eval_bake_tasks).
            else live.approval_decision(call.name, call.arguments, delegation=delegation))
        if decision == "approve":
            from angelo_agent import grant_guard
            with bpy.context.temp_override(window=trial.window):
                result = grant_guard.stand_in().approve('EXEC_DEFAULT', True, call_id=call.id,
                                                       session_id=chat.state["id"])
                if 'CANCELLED' in result and call.id in chat.reviewed_calls:
                    # Reviewed Python takes two clicks: the first opens the script, the second runs it.
                    grant_guard.stand_in().approve('EXEC_DEFAULT', True, call_id=call.id, session_id=chat.state["id"])
            trial.record["approved"].append(call.name if lead else "worker:" + call.name)
        else:
            chat.decline_tool(call.id)
            trial.record["declined"].append(call.name if lead else "worker:" + call.name)
