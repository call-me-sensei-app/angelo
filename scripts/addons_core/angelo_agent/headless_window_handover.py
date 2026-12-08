# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The one decision on an app's ``angelo_show``: accepted (the session becomes the person's window) or rejected (it
had already begun to end), made off Blender's main thread and readable by every process that acts on the session
(doc/angelo/mcp_headless_window.rst, "One session per call on the launcher"). No bpy.

The launcher's show line is read by the app's pipe thread, which decides at once under ``_decided`` against the
session's ending: an ending already begun (its cap, a close, the person's End, an idle end) rejects it; otherwise it is
accepted, and from then on no ending begins (``end_as`` refuses), so the main thread brings the window up on its next
step however long it is busy. The decision is written to ``<state folder>/hidden-handover-<session>`` (a write and a
rename), where the launcher's ``show`` waits for it, the warden reads it (an accepted hand-over is never ended from
there) and the pipe's orphan watch follows it (Codex 5c943aa4dd4 MUST 1, 3cacfe467e4 MUST 5).
"""

import os
import threading
import time
from pathlib import Path

ACCEPTED, REJECTED, ENDING = "accepted", "rejected", "ending"
SETTLE_SECONDS = 2.0   # How long a decision being written is read again before it counts as unconfirmed.
PUBLISH_TRIES = 3      # Writes of a decision before it counts as unconfirmed (a passing I/O error).
_RENAME_PUBLISHES = os.name == "nt"   # Where a rename never replaces: the publish without hard links.
_decided = threading.Lock()


def _hex(text, length):
    """Whether ``text`` is ``length`` lowercase hex digits: a session (32) or a card (16), the only names a decision
    file is built from, never anything else from the app or the agent."""
    return type(text) is str and len(text) == length and all(c in "0123456789abcdef" for c in text)


def path(state_directory, session):
    if not _hex(session, 32):
        raise ValueError("a hidden session's id is 32 hex digits")
    return Path(state_directory) / ("hidden-handover-%s" % session)


def decide(state, state_directory, session):
    """The pipe thread's decision on a show line: True when accepted. ``state``: the app's session state (its
    ``ending``, ``shown`` and ``handover``). The decision is written before it holds: one the launcher and the warden
    can't read is no decision (the show stays undecided and the orphan watch stays on; Codex 75588369fc2 SHOULD)."""
    if not state_directory or not _hex(session, 32):
        return False
    with _decided:
        decision = state.get("handover")
        if decision is None:
            wanted = ACCEPTED if state.get("ending") is None else REJECTED
            published = _publish(path(state_directory, session), wanted)
            if published:
                decision = wanted
            elif published is None:   # Not written (its tries failed): no decision, nothing to wait for.
                return False
            else:   # Decided already: a forced end claimed the session first (ending), or an earlier show.
                found = settled(state_directory, session)
                if found is None:
                    return False
                decision = ACCEPTED if found == ACCEPTED else REJECTED
            state["handover"] = decision
    return decision == ACCEPTED


def for_person(state, state_directory, session):
    """Whether a person's own reveal (their launch, the Dock, a file they opened) may bring the window up: it is a
    hand-over too, so it holds only once the session's one decision says accepted. A forced end that claimed the
    session first (End That Work, a close, the warden) is never overtaken by it, nor it by one (Codex 9b6d1312725
    MUST 4). A session with no state folder has no forced end to meet; one whose decision can't be written stays
    hidden (unconfirmed: never a reveal a forced end could still meet; Codex 87119c412a9 MUST 2)."""
    if not state_directory or not _hex(session, 32):
        return True
    return decide(state, state_directory, session)


def pipe_hooks(state, state_directory, session):
    """The pipe reader's ``decide`` (a show line) and ``claim`` (its orphan watch's end), bound to the session id the
    app started with: once shown the app has no session id, and a claim for none would hold (Codex 0927482a5d1 MUST 1)."""
    return {"decide": lambda: decide(state, state_directory, session),
            "claim": lambda: claim_end(state_directory, session)}


def claim_end(state_directory, session):
    """Before a forced end (END or KILL: the launcher's close, End That Work, the warden): publish ``ending`` for the
    session, first come first served with the app's own decision on a show. True: this end holds (no show can be
    accepted after it); False: the app accepted a show first, and the session is the person's (Codex 2ec8adf5408
    MUST 3). One file, published whole and only once (``_publish``), decides between processes."""
    if not state_directory or not _hex(session, 32):
        return True
    published = _publish(path(state_directory, session), ENDING)
    if published:
        return True
    if published is None:   # Not written after its tries: unconfirmed, so no end (Codex 87119c412a9 MUST 2).
        return False
    return settled(state_directory, session) in (ENDING, REJECTED)   # Unreadable or incomplete: never an end
    # (an app may be writing "accepted" by the exclusive-create fallback; Codex 9b6d1312725 MUST 3).


def settled(state_directory, session, seconds=SETTLE_SECONDS, clock=time.monotonic, sleep=time.sleep):
    """The decision once it reads whole: a file that exists but reads empty or unreadable (its writer is still
    writing it, on a file system with no hard links) is read again for up to ``seconds``; None if it never settles."""
    deadline = clock() + seconds
    while True:
        found = read(state_directory, session)
        if found is not None or clock() >= deadline:
            return found
        sleep(0.05)


def end_as(state, reason):
    """Begin the session's end for ``reason`` unless a hand-over was accepted first: then False, and the session
    becomes the person's window instead (the main thread's ``step``)."""
    with _decided:
        if state.get("handover") == ACCEPTED:
            return False
        state["ending"] = reason
        return True


def read(state_directory, session):
    """The decision written for ``session``: ``accepted``, ``rejected``, or None (none yet, or unreadable)."""
    try:
        value = path(state_directory, session).read_text(encoding="utf-8").strip()
    except (OSError, ValueError):   # Unreadable, or no session's name.
        return None
    return value if value in (ACCEPTED, REJECTED, ENDING) else None


def forget(state_directory, session):
    if not state_directory or not _hex(session, 32):
        return
    try:
        path(state_directory, session).unlink()
    except OSError:
        pass


def declined_path(state_directory, session, card):
    if not (_hex(session, 32) and _hex(card, 16)):
        raise ValueError("a decline's names are a 32-hex session and a 16-hex card")
    return Path(state_directory) / ("hidden-decline-%s-%s" % (session, card))


def record_decline(state_directory, session, card, outcome):
    """What the app's decline of ``card`` did: ``declined``, ``expired`` (its time ran out first) or ``gone`` (no
    such card was waiting: answered or expired before). The launcher confirms a decline by it, never by the card's
    absence alone (Codex 75588369fc2 MUST 4)."""
    if state_directory and _hex(session, 32) and _hex(card, 16):
        _write(declined_path(state_directory, session, card), outcome)


def read_decline(state_directory, session, card):
    if not (state_directory and _hex(session, 32) and _hex(card, 16)):
        return None
    target = declined_path(state_directory, session, card)
    try:
        value = target.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    try:
        target.unlink()
    except OSError:
        pass
    return value


def _publish(target, value, tries=PUBLISH_TRIES, sleep=time.sleep):
    """``_publish_once``, tried again after a failed write (a passing I/O error), never after "something was there".
    None when every try failed: the decision is unconfirmed for everyone who acts on it."""
    for attempt in range(tries):
        published = _publish_once(target, value)
        if published is not None:
            return published
        if attempt + 1 < tries:
            sleep(0.1)
    return None


def _close(descriptor):
    try:
        os.close(descriptor)
    except OSError:
        pass


def _publish_once(target, value):
    """Publish ``value`` at ``target`` whole, only if nothing is there yet: written aside, then hard-linked into place
    (a link never replaces). False when something was there first, None when it couldn't be written. A file system
    with no hard links gets an exclusive create instead (a reader may then find it empty for an instant: ``settled``)."""
    temporary = target.with_name(target.name + ".%d.%d.tmp" % (os.getpid(), threading.get_ident()))
    try:
        temporary.write_text(value, encoding="utf-8")
        try:
            os.link(temporary, target)
            return True
        except FileExistsError:
            return False
        except OSError:   # No hard links on this file system.
            if _RENAME_PUBLISHES:   # A Windows rename never replaces: whole and exclusive at once.
                try:
                    os.rename(temporary, target)
                    return True
                except FileExistsError:
                    return False
            try:
                descriptor = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                return False
            data = value.encode("utf-8")
            try:   # One unbuffered write: nothing can write it again later (a buffered close retried a failed
                written = os.write(descriptor, data)   # flush and showed it whole just before removal, 761e9bfd8e2).
            except OSError:   # Nothing written, never read as a decision: its own create goes and a later try
                _close(descriptor)   # publishes whole (Codex 0927482a5d1 SHOULD); the error says why.
                target.unlink(missing_ok=True)
                raise
            if written != len(data):   # A prefix only, never read as a decision: likewise.
                _close(descriptor)
                target.unlink(missing_ok=True)
                raise OSError("the decision was not written whole (%d of %d bytes)" % (written, len(data)))
            _close(descriptor)   # Written whole: it stands even if closing fails, as a reader may have acted on it.
            return True
    except OSError as error:
        print("Angelo: could not record the hidden session's decision:", error)
        return None
    finally:
        try:
            temporary.unlink()
        except OSError:
            pass


def _write(target, value):
    """Write ``value`` to ``target`` whole (a write and a rename); False when it could not be written."""
    if not str(target):
        return False
    temporary = target.with_name(target.name + ".%d.tmp" % os.getpid())
    try:
        temporary.write_text(value, encoding="utf-8")
        os.replace(temporary, target)
        return True
    except OSError as error:
        print("Angelo: could not record the hidden session's answer:", error)
        return False
