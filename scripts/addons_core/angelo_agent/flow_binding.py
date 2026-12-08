# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A Generation Flow run bills only the key or team account the person approved. No Blender dependency.

Each approved step holds its connection's billing identity at approval (``scopes``: the API key's digest, or the
team's console, organization and person; never a token, never stored). ``flow_host.StudioFlowHost`` compares it with
the connection now before a step starts (``check``) and with the binding the job is about to be sent with
(``check_sent``). A refusal stops the run (``flow_runner.FlowRun``), and the flow's latest run keeps why
(``started``, ``settled``, ``refused``) for the surfaces that show it.
"""

from .flow_approvals import BINDING_REFUSED   # Its English text; translated where it is shown (``step_error``).
from .flow_spec import FlowBindingChanged

_refusals = {}   # flow id -> (run id, the binding refusal that stopped that run): the flow's latest run only
_latest = {}     # flow id -> id of the flow's latest run (an older run settling later never overwrites its outcome)


def binding_scopes(lines):
    """Per line with an approval, the scope digest of its connection's binding now (``GenerationBinding.scope_digest``:
    it changes with a replaced key or another team grant, not per token), or None when it has none. Runtime only:
    never stored. A run compares each step's with the binding it submits with (``StudioFlowHost.start``)."""
    scopes = {}
    for line in lines:
        approval = line.get("approval")
        if approval:
            from . import connection_access   # The billing identity, as a submission's binding digests it.
            scopes[line["node"]] = connection_access.scope_digest(approval["connection_id"])
    return scopes


def check(line):
    """Before anything else about a ready step (its catalog readiness included): its connection still binds the
    approved key or account. A replaced key still being checked, or a removed connection, binds none."""
    from . import connection_access   # Not its health: an unchanged key being checked again is no refusal.
    current = connection_access.scope_digest(line["approval"]["connection_id"])
    if current is None or current != line.get("approved_scope"):
        raise FlowBindingChanged(BINDING_REFUSED)


def check_sent(line, binding):
    """The binding a generation is sent with must be the one the run was approved with: a key replaced on the
    connection since would bill another account under the same connection id. Checked on the very binding the job
    gets (a team one also checks its owner on every token it hands out: generative.request_headers)."""
    approved = line.get("approved_scope")
    if approved is None or binding.scope_digest() != approved:
        raise FlowBindingChanged(BINDING_REFUSED)


def started(flow_id, run_id):
    """A new run of the flow: its outcome is the one shown from now on, and an earlier refusal is no longer it."""
    _latest[flow_id] = run_id
    _refusals.pop(flow_id, None)


def settled(flow_id, run):
    """After a run's tick: a binding refusal that stopped the flow's latest run is kept for the flow."""
    if getattr(run, "refusal", "") and _latest.get(flow_id) == run.id:
        _refusals[flow_id] = (run.id, run.refusal)


def refused(flow_id):
    """The binding refusal that stopped the flow's latest run, or "" (English)."""
    entry = _refusals.get(flow_id)
    return entry[1] if entry else ""


def clear():
    """A file load replaces Main: the runs these named are gone."""
    _refusals.clear()
    _latest.clear()
