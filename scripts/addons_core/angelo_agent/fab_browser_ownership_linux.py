# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Linux half of ``fab_browser_ownership.ProcessOwner``: the inspection and the exact signals (that module's docstring).

Proof is the pinned leader and kernel parentage only. No environment entry or argument proves anything: a process of
the installation that names the private profile and that nothing proves (Chrome's crash handler, detached from its
parent before it is first seen) is only waited for.

Signal authority is narrower than proof (review d15df002ae7 MUST 2). The leader, Angelo's own unreaped child, is
signaled through ``signal_exact`` (a pidfd checked against its start; by PID only where the kernel has no pidfd, as its
PID can't be reused before Angelo reaps it). A helper is signaled only through a pidfd opened while its parent was a
live anchor of this same pass: the leader, or a helper whose held pidfd still reaches its process (a pidfd keeps
naming the process it was opened on, and a live process keeps its PID). Identities remembered from an earlier pass,
or proved under a helper that has no pidfd, are only waited for: a PID reused within the same start tick can then
match a remembered row, but it never gets a descriptor from it.
"""
from . import fab_browser_ownership as ownership
from .fab_browser_ownership import MAX_CANDIDATES, OwnershipUnavailable, identity, names_profile


def _alive(descriptor):
    """Whether the process a held pidfd was opened on still runs: its pidfd is not yet readable, which it becomes when
    the process exits, an unreaped zombie included (signal 0 would still reach a zombie)."""
    from . import fab_browser_linux
    try:
        return not fab_browser_linux.exited(descriptor)
    except OSError:
        return False


def _foreign(owner, row):
    """A readable program from outside the installation: something the browser launched, never Chrome itself."""
    return row['program'] != '' and not row['program'].startswith(owner.bundle)


def _candidates(owner, rows, deadline):
    """The leader's group, pinned identities, the installation's programs naming the profile, and descendants."""
    candidates = {pid for pid, row in rows.items() if pid == owner.leader or row['group'] == owner.leader
                  or pid in owner.known or pid in owner.proven}
    installed = {pid for pid, row in rows.items()
                 if pid not in candidates and not row['zombie'] and row['program'].startswith(owner.bundle)}
    texts = ownership.arguments_text(installed, deadline)
    candidates |= {pid for pid in installed if names_profile(texts.get(pid, ''), owner.profile)}
    for _ in range(MAX_CANDIDATES):
        children = {pid for pid, row in rows.items() if row['parent'] in candidates}
        if children <= candidates:
            break
        candidates |= children
    if len(candidates) > MAX_CANDIDATES:
        raise OwnershipUnavailable('Browser process limit')
    return candidates


def inspect(owner, rows, deadline):
    """``ProcessOwner.inspect`` on Linux: the rows to signal; sets ``owner.waiting`` to those only waited for."""
    if owner._exited_child is not None:   # Passive cleanup of a leader first identified after it exited.
        child = rows.get(owner.leader) or ownership.process(owner.leader, deadline)
        if not owner._is_child(child) or not child['zombie'] or identity(child) != owner._exited_child:
            raise OwnershipUnavailable('Refusing reused browser PID')
    leader = owner.spawned or owner._exited_child
    facts, texts = {}, {}
    for pid in sorted(_candidates(owner, rows, deadline)):
        row = rows[pid]
        if row['zombie']:
            continue
        pinned = owner.known.get(pid) or owner.proven.get(pid)
        if pinned is not None and pinned[:2] != identity(row)[:2]:
            raise OwnershipUnavailable('Tracked browser identity changed')
        text = ownership.arguments_text({pid}, deadline).get(pid)
        fresh = ownership.process(pid, deadline)
        if fresh is None or fresh['zombie']:
            continue
        if identity(fresh)[:2] != identity(row)[:2]:
            raise OwnershipUnavailable('Browser identity changed during inspection')
        row = fresh   # An exec in place keeps PID and start: the same process, judged by its program now.
        if text is None and not _foreign(owner, row):
            owner._refused(row, None, 'HELPER_UNREADABLE')
            raise OwnershipUnavailable('Browser helper inspection unknown')
        texts[pid] = text or ''
        facts[pid] = (row, names_profile(texts[pid], owner.profile))
    handles = _handles(owner)
    for pid in list(handles):   # A held descriptor anchors only while its own process still runs as proved.
        if pid not in facts or handles[pid][1] != identity(facts[pid][0]) or not _alive(handles[pid][0]):
            _close(handles.pop(pid)[0])
    anchors = set(handles)
    lead = facts.get(owner.leader, (None,))[0]
    if leader is not None and lead is not None and identity(lead) == leader:
        anchors.add(owner.leader)   # Angelo's own unreaped child, still running the exact program it was spawned as.
    authority = owner._grow(facts, set(anchors))
    _open_handles(owner, facts, authority, anchors, handles, deadline)
    # Remembered identities (and their descendants) stay proved for waiting, never for a signal.
    remembered = {pid for pid, (row, _named) in facts.items()
                  if row['program'].startswith(owner.bundle) and owner.proven.get(pid) == identity(row)}
    proven = owner._grow(facts, set(authority) | remembered)
    waited = owner._waited_by_argument(facts, proven, texts, leader)
    owned, owner.waiting = [], []
    for pid, (row, profile_named) in sorted(facts.items()):
        if pid in proven:
            owner.known[pid] = owner.proven[pid] = identity(row)
            if pid == owner.leader or pid in handles:
                owned.append(row)
            else:
                owner.waiting.append(row)   # Proved, but no exact handle: only waited for, never signaled.
        elif pid in waited:
            owner.waiting.append(row)   # Waited for, never signaled.
        elif _foreign(owner, row):
            continue   # Launched by the browser, not the browser: never signaled, never a reason to refuse.
        elif pid == owner.leader or pid in owner.known or row['group'] == owner.leader or profile_named:
            owner._refused(row, profile_named, 'HELPER_OWNERSHIP_UNKNOWN')
            raise OwnershipUnavailable('Browser helper ownership unknown')
    return owned


def _still(owner, pid, expected, deadline):
    """Whether ``pid`` is, read again now, still exactly ``expected`` (PID, start, program) in the installation."""
    try:
        row = ownership.process(pid, deadline)
    except OwnershipUnavailable:
        return False
    return (row is not None and not row['zombie'] and identity(row) == expected
            and row['program'].startswith(owner.bundle))


def _open_handles(owner, facts, authority, anchors, handles, deadline):
    """A pidfd for each helper proved from this pass's anchors, parents before children: opened only while its parent
    is a live anchor, and kept only if that parent is still live after the helper's row was read again with its
    descriptor held (so that row's parent was that very process) and the helper itself still runs. A helper whose
    parent has no live handle gets none, and stays only waited for (review b44c1731c16 MUST 2)."""
    from . import fab_browser_linux

    def anchored(pid):
        """Its parent is a live anchor now: the leader as spawned, or a helper whose held pidfd still reaches it and
        whose facts read again are still the installation program it was proved as (an exec in place changes them)."""
        parent = facts[pid][0]['parent']
        if parent == owner.leader:
            return owner.leader in anchors and _still(owner, parent, owner.spawned or owner._exited_child, deadline)
        return (parent in handles and _alive(handles[parent][0])
                and _still(owner, parent, handles[parent][1], deadline))
    pending = set(authority) - anchors - set(handles)
    while pending:
        ready = sorted(pid for pid in pending if facts[pid][0]['parent'] not in pending)
        if not ready:
            break
        for pid in ready:
            pending.discard(pid)
            if not anchored(pid):
                continue
            descriptor = fab_browser_linux.open_exact(pid, facts[pid][0])   # Part of the proof: the exact process.
            if descriptor is None:
                continue
            if anchored(pid) and _alive(descriptor):
                handles[pid] = (descriptor, identity(facts[pid][0]))
            else:
                _close(descriptor)
    for pid in sorted(set(handles) - anchors):   # One that exited during the pass gives no signal authority either.
        if not _alive(handles[pid][0]):
            _close(handles.pop(pid)[0])


def signal_exact(row, sig, *, own_child=False):
    """Signal the process ``row`` names, only while it is still that process (a pidfd checked against its start; the
    leader, Angelo's own unreaped child, by PID after that check where the kernel has no pidfd: its PID can't be
    reused before Angelo reaps it). Any other process without an exact handle: refused."""
    from . import fab_browser_linux
    try:
        fab_browser_linux.signal_exact(row['pid'], row['start'], sig, own_child=own_child)
    except PermissionError:
        raise OwnershipUnavailable('Refusing reused browser PID') from None


def _handles(owner):
    """``{pid: (pidfd, identity)}`` held for proved helpers (``inspect``), closed by ``release``."""
    if getattr(owner, '_pidfds', None) is None:
        owner._pidfds = {}
    return owner._pidfds


def _close(descriptor):
    import os
    try:
        os.close(descriptor)
    except OSError:
        pass


def release(owner):
    """Close every helper descriptor (the drain is over, either way)."""
    for descriptor, _identity in _handles(owner).values():
        _close(descriptor)
    owner._pidfds = {}


def signal_helper(owner, row, sig, deadline):
    """A helper proved by parentage, through the descriptor opened with its proof and only while that proof still
    names it; anything else refuses (a foreign exec is left alone). Never by PID."""
    held = _handles(owner).get(row['pid'])
    if held is None or held[1] != owner.proven.get(row['pid']) or held[1] != identity(row):
        raise OwnershipUnavailable('Refusing unproved browser PID')
    fresh = ownership.process(row['pid'], deadline)
    if fresh is None or fresh['zombie'] or not fresh['program'].startswith(owner.bundle):
        return   # Gone, or now running a program that isn't (or can't be read as) the browser's: never signaled.
    from . import fab_browser_linux
    try:
        fab_browser_linux.send(held[0], sig)
    except PermissionError:
        raise OwnershipUnavailable('Refusing unproved browser PID') from None
