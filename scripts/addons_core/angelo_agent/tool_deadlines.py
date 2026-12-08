# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""How long a native call may wait for the person, and who waits for it.

One table serves both sides. The host (``Controller.request_tool``) expires a
call nobody answered after ``tool_seconds``. A provider that stops waiting
earlier ends the whole turn while the call is still on screen (the Claude plan
used a flat 190 s against the 600 s a reviewed Python script is given), so the
provider waits on the host's own answer instead: until the call's *current*
expiry plus a grace for the UI tick that delivers it.

A turn that ends revokes what it admitted at once (``revoke_turn_calls``), on the
worker thread, so no approval click between the end of the turn and the UI
thread handling it can run a call whose answer nobody is waiting for. A call's start
(``started``) is atomic with it: the revocation either lands first (the call is
refused and nothing ran) or finds the call started (it runs and reports what it
changed). A deferred writer's final admission runs under that lock as well.
"""

from contextlib import nullcontext
import time

from .flow_tool_spec import FLOW_USAGE
from .studio_spec import STUDIO_USAGE

APPROVAL_SECONDS = 180        # Queueing, preparation and the click, for every call.
PYTHON_REVIEW_SECONDS = 600   # angelo_execute_python: the exact code is read first.
MEDIA_SECONDS = 1500          # Generation and Flow runs; a started job sets its own, longer bound.
PROVIDER_GRACE_SECONDS = 15   # How much longer than the host a provider waits for its answer.
POLL_SECONDS = 1.0
TURN_ENDED = "The agent turn ended before this was approved; nothing was run. Ask again if it is still needed."


def tool_seconds(name):
    """The first lifetime of a pending call, in seconds (the host extends a started media job's)."""
    if name == "angelo_execute_python":
        return PYTHON_REVIEW_SECONDS
    if name in STUDIO_USAGE:
        return MEDIA_SECONDS if name.endswith("generate") else APPROVAL_SECONDS
    return MEDIA_SECONDS if name in FLOW_USAGE else APPROVAL_SECONDS


def folder_import(call):
    """Whether a call reads a private payload from an attached folder."""
    return getattr(call, "name", None) == "angelo_attachment_file" and "path" in getattr(call, "arguments", {})


def expired(host, call):
    """Check the same active time from folder metadata through the native write claim."""
    if folder_import(call) and hasattr(host, "_folder_calls_held_at"):
        with host.lock:
            held_at = host._folder_calls_held_at
            active_at = time.monotonic() if held_at is None else max(held_at, call.queued_at)
            return active_at >= call.expires
    return time.monotonic() >= call.expires


def provider_seconds(name):
    """The least a provider waits for a call to ``name`` before the host answers it: its first lifetime plus the
    grace (a started job's longer bound is the host's live expiry, ``await_native``)."""
    return tool_seconds(name) + PROVIDER_GRACE_SECONDS


def held(context):
    """Whether ``context``'s chat waits for its scene to be shown (``document_scene.hold``) or for the person's editing
    tool to end (``edit_tool_hold.hold``): no lifetime of its runs."""
    chat = getattr(context, "host", context)
    return bool(getattr(chat, "_held", False) or getattr(chat, "_tool_held", None))


def await_host(done, context, seconds):
    """Wait until ``done`` is set; False after ``seconds`` during which ``context``'s chat was not held for its scene
    (a held chat's observation or dispatch is not late: break-it R5M1 R2-M-1)."""
    left = seconds
    while not done.wait(POLL_SECONDS):
        left -= 0 if held(context) else POLL_SECONDS
        if left < 0:
            return False
    return True


def await_native(done, context, call_id, name):
    """Wait until ``done`` is set; False only if the host never answered by its call's expiry plus the grace.

    The host answers every call itself when it expires, so a False means its UI thread stopped ticking.
    ``context.tool_expiry`` reads the call's live expiry (paused while the chat is held: ``document_scene.hold``);
    without it the first lifetime applies, paused the same way.
    """
    started = time.monotonic()
    while not done.wait(POLL_SECONDS):
        if held(context):
            started += POLL_SECONDS
            continue
        expires = call_expiry(context, call_id)
        if time.monotonic() > (started + tool_seconds(name) if expires is None else expires) + PROVIDER_GRACE_SECONDS:
            return False
    return True


def call_expiry(context, call_id):
    """The live expiry of the call ``request_tool(call_id)`` admitted, or None once answered: from a request's context
    (``tool_expiry``) or from a chat itself (Claude's routes and external apps wait with the Controller), whose
    pending calls are keyed ``<chat>/<call id>``. A started job's longer bound is read the same way."""
    expiry = getattr(context, "tool_expiry", None)
    if callable(expiry):
        return expiry(call_id)
    pending = getattr(context, "pending", None)
    for key, call in list(pending.items()) if isinstance(pending, dict) else ():
        if key.endswith("/" + str(call_id)):
            return call.expires
    return None


def revoke_turn_calls(host, fence):
    """Revoke admitted work before live apply, including a running private stage.

    ``Controller.expire_tool`` then answers each on its next check (the UI approve operators, ``_tool_available``)
    with ``TURN_ENDED``; ``cancel_tools`` does the same when the ``finished`` event is handled. Thread-safe: only
    a field write under the host lock, no Blender data. True when a call that never ran was revoked.
    """
    from .one_file_target import TEAM_IMPORT, deferred_import, revoke_delivery
    unrun = False
    with host.lock:
        for check in getattr(host, "_folder_admissions", {}).values():
            if check.fence == fence and not check.settled and not check.call.revoked:
                check.call.revoked = TURN_ENDED
                unrun = True
        for call in list(host.pending.values()):
            staged = getattr(call, "staging", False) and not getattr(call, "mutation_started", False)
            team_download = (getattr(call, "name", "") == TEAM_IMPORT
                             and not call.mutation_started)
            if ((call.epoch, call.generation) == (fence.epoch, fence.generation)
                    and (staged or team_download or not (call.committing or call.executing))):
                if staged:
                    call.revoked = "The agent turn ended before the staged edit was applied. Inspect the scene before retrying."
                elif team_download:
                    revoke_delivery(host, call, ("The agent turn ended before the team library import was applied."
                                                 if call.executing else TURN_ENDED))
                elif getattr(call, "name", "") == "angelo_attachment_file" and deferred_import(call):
                    revoke_delivery(host, call, TURN_ENDED)
                else:
                    call.revoked = TURN_ENDED
                if not staged and not call.executing:   # The chat accounts for steps that never started (turn_end).
                    record, unrun = host.__dict__.setdefault("unrun_by_fence", {}), True
                    record.setdefault((fence.epoch, fence.generation), set()).add(call.id)
    return unrun


def started(host, call, *, ready=None, authority=None, **marks):
    """Set ``marks`` (``executing``, ``committing``, ``mutation_started``) on ``call`` unless a revocation landed since
    its last start check: under the lock ``revoke_turn_calls`` takes, so a turn's end never marks a call that then
    runs anyway (the start gap). False when revoked: nothing was started, and the caller refuses it as revoked.
    A host with ``start_refusal`` (a worker's hosted chat: a Stop or consent marked on arrival) is asked here too.
    A deferred writer may check its exact delivery with ``ready``, holding its authority through the marks."""
    with host.lock, (authority if authority is not None else nullcontext()):
        refusal = getattr(host, "start_refusal", None)
        if not getattr(call, "revoked", "") and callable(refusal):
            reason = refusal(call)
            if reason:
                call.revoked = reason
        if getattr(call, "revoked", "") or (ready is not None and not ready()):
            return False
        for name, value in marks.items():
            setattr(call, name, value)
        return True
