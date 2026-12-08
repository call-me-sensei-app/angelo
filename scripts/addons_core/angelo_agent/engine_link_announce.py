# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The engine link's announcements in order: a link's "ended" waits until every write-back of its saves has ended
and its editors heard of it as the link's own "saved" (or why it wasn't written); what follows it ("opened" of the
next link, that link's news) waits behind it (2.3.0: a save written after a switch never reached the editors).
``state`` is ``engine_link._state``: its ``announce`` list holds ``{"send", "wait", "asset", "at"}``.

Every message to an editor goes through it once one waits (``engine_link._send``), replies included, so none overtakes
an earlier one. A link's end waits at most ``WAIT_S``: a write that stalls (a hung mount) never holds every later
transition; its news is then dropped as before 2.3.0, and the editors re-import the file when they next look at it."""

import time

from . import engine_link_facts as facts

WAIT_S = 120.0   # A link's "ended" waits at most this long for its write-backs (each is seconds for a typical asset).


def send(state, send, wait=None, asset=None):
    """``send()`` now, unless an announcement waits: then after it, in order (``flush``). ``wait``: a link's number:
    this one (its "ended") waits until no write-back of that link is left (``in_flight``); ``asset`` is that link's."""
    outbox = state["announce"]
    if wait is None and not outbox:
        send()
        return
    outbox.append({"send": send, "wait": wait, "asset": asset, "at": time.monotonic()})
    flush(state)


def flush(state, force=False):
    """Send the waiting announcements in order, up to the first whose link still has a write-back (all: ``force``).
    Nothing while ``state["staging"]``: a batch of ended write-backs is staged whole first, so no link's "ended"
    goes out before its own end, taken in the same batch, is staged before it."""
    outbox = state["announce"]
    if state.get("staging") and not force:
        return
    while outbox:
        head = outbox[0]
        if (not force and head["wait"] is not None and in_flight(state, head["wait"])
                and (time.monotonic() - head["at"] < WAIT_S or ready(state, head["wait"]))):
            return   # Past the limit only while nothing of the link's has ended: an end to take always goes first.
        outbox.pop(0)
        if not outbox:
            state["announced_at"] = now = time.monotonic()   # SAVE's acknowledgement clock starts no earlier.
            facts.save_released(state["facts"], now)
        try:
            head["send"]()
        except Exception as error:  # noqa: BLE001 - one failed send never holds the others.
            state["error"] = facts.plain(error, 300)


def stage(state, take):
    """``take()`` (engine_link_saves.written over one batch of ended write-backs) with nothing flushed until it has
    staged them all, then ``flush``."""
    state["staging"] = True
    try:
        take()
    finally:
        state["staging"] = False
    flush(state)


def in_flight(state, link):
    """Whether a write-back of a save made by link number ``link`` is yet to be reported (``WriteBack.pending``:
    running, waiting, or ended and not yet taken)."""
    writer = state["writeback"]
    return writer is not None and any(key[2] == link for key in writer.pending())


def ready(state, link):
    """Whether a write-back of link ``link`` has ended and waits to be taken (``WriteBack.ended``)."""
    writer = state["writeback"]
    return writer is not None and any(key[2] == link for key in writer.ended())


def ended_link(state, broadcast_now, link):
    """``(asset, broadcast)`` for a write-back by link ``link`` whose "ended" still waits for it: its news goes out
    just before that "ended", after everything announced earlier. None when no such link waits. By the link's number
    alone (one asset per link): no file system call on the main thread."""
    outbox = state["announce"]
    for entry in outbox:
        if entry["wait"] == link and entry["asset"] is not None:
            def before_end(asset, header, payload=b"", live=False, _entry=entry):
                outbox.insert(outbox.index(_entry), {"send": lambda: broadcast_now(asset, header, payload, live),
                                                     "wait": None, "asset": None, "at": time.monotonic()})
            return entry["asset"], before_end
    return None
