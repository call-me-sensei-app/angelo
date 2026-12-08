# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""This computer's policy as last read (``managed_policy.machine``), and whether that read could read every policy
source present (``machine_checked``).

Every read gets a number when it starts and is published with its verdict, together, only if no newer read was
published first: two reads that overlap while a source's access changes can't leave one read's snapshot beside the
other's verdict, or an older snapshot over a newer one (r9). A feature that must refuse while a source is present
but unreadable (``gemini_subscription``) makes every read in its process a checked one (``check_reads_with``).
Standard library only; no bpy.
"""

import threading

_current = None       # The newest published policy.
_unverified = False   # The newest published checked read found a source present but unreadable.
_checker = None       # ``check_reads_with``: () -> (policy or None, unverified); never raises.
_reads, _lock = [0, 0], threading.Lock()   # Reads started, and the newest one published.


def machine():
    """This computer's policy, read on first use (the organization's never changes it); never None once any read is
    published (``publish``)."""
    if _current is None:
        reload_checked()
    return _current


def reload_checked(checker=None, **readers):
    """``(policy, unverified)`` of one read made now and published (``publish``); a read of no policy answers with the
    published one. ``checker`` (else the one ``check_reads_with`` set) reads and says whether a present source couldn't
    be read; without one, or with ``readers`` for ``managed_policy.load``, nothing is checked (``unverified`` None: the
    last checked verdict stands)."""
    from .managed_policy import load
    seq, checker = begin_read(), None if readers else (checker or _checker)
    policy, unverified = checker() if checker else (load(**readers), None)
    publish(seq, policy, unverified)
    if policy is None:   # It read none: what is published stands (``reload``'s callers always get a policy, r12),
        with _lock:      # or with nothing published (a reset meanwhile), no policy.
            policy = _current
        if policy is None:
            from .managed_policy import Policy
            policy = Policy()
    return policy, unverified


def check_reads_with(checker):
    """Make every read in this process (``machine``, ``managed_policy.reload``) a checked one; a policy already read
    unchecked is read again now."""
    global _checker
    _checker = checker
    if _current is not None:
        reload_checked()


def begin_read():
    """The number of a read about to start: ``publish`` keeps the newest read's results, never an older one's."""
    with _lock:
        _reads[0] += 1
        return _reads[0]


def publish(seq, policy, unverified=None):
    """Cache read ``seq``'s ``policy`` and ``unverified`` (None: not checked) together, in read order: a read finishing
    after a newer one changes neither. A read that read no policy (None) keeps the last snapshot, or with none yet
    leaves no policy (as ``managed_policy`` reads an unreadable source), its verdict standing beside it (r11).
    Returns whether it was published."""
    global _current, _unverified
    with _lock:
        if seq <= _reads[1]:
            return False
        _reads[1] = seq
        if policy is None and _current is None:
            from .managed_policy import Policy
            policy = Policy()
        _current = policy if policy is not None else _current
        _unverified = unverified if unverified is not None else _unverified
        return True


def machine_checked():
    """``(machine(), unverified)`` from one publication: a decision that must fail closed on an unreadable source reads
    both at once, never one read's snapshot with another's verdict."""
    machine()
    with _lock:
        return _current, _unverified


def reset(policy=None):
    """Tests and add-on reload: forget (or replace) the cached policy; reads already started publish nothing over it."""
    global _current, _unverified
    with _lock:
        _current, _unverified, _reads[1] = policy, False, _reads[0]
