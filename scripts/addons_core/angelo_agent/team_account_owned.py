# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Whose shared team credentials a window writes and erases: sign-in ids (``TeamAccount`` mixin).

Contract: doc/angelo/ai_providers.rst, "Whose credentials a window erases".

Every Angelo window here shares one stored sign-in: its refresh token (``team_token_store``), the shared access item
(``team_access_share``) and the grant key (``team_grants``). Each sign-in has an id (``_sid``, ``team_signins``), and
the shared record keeps which refresh tokens are whose (lineage). So:

* **Writing** (``_write_ahead``): before this build stores a refresh token, the record says whose it is (one record
  write, in the same hold of the team lock as the store write). If that fails, nothing is stored (the token stays
  unsaved, as after a failed store write); if the sign-in has ended meanwhile, nothing is stored and it is revoked.
* **Ending** (``_end_sid``): only an authoritative ending ends a sign-in id: Sign Out, the console refusing its refresh
  token, a managed-policy refusal, an answer lost after the token was presented. A request's 401 ends it in this window
  only. The ending is made durable first without the team lock (``team_signins.write_ended``), then folded into the
  record under it: a tombstone that marks every token of the sign-in spent, so no window of any build presents one.
* **Erasing** is a sweep (``_sweep``) under the team lock: an item is erased only when it belongs to an ended sign-in
  id. It runs at every ending, whenever an ending is waiting to be folded, and every minute while an ended sign-in's
  item could not be erased yet (backing off to an hour). A window whose record can't be read erases only what is
  provably its own (``_erase_tokens_of``).
* **Older builds** (``_older_move``): a generation this build never wrote was moved by an older build; its windows
  here do what that build does (give up a token only they hold, never revoked; adopt a stored one, an unknown one under
  a legacy id that ends nothing; sign out when none is stored). Nothing is inferred from slot contents.
* **Late store calls** (``team_store_fence``): before the team lock is released, a store write or delete this process
  started and gave up waiting for is waited for; one still running then is recorded in doubt and reserves the slots.

The team lock is an OS file lock, which a process can't take twice: ``reentrant`` lets a thread that holds it run code
that takes it again under the hold it has, and runs the fence when the outermost hold ends.

Standard library only; no bpy.
"""

import contextlib
import json
import os
import threading
import uuid

from . import team_signins
from .key_store import MUTATION_CONFIRMED, MUTATION_MAYBE
from .team_access_share import fingerprint
from .team_account_endings import EndingTasks
from .team_lock import LockTimeout
from .team_refresh_marks import RecordError
from .team_account_sweep import SweepTasks
from .team_store_fence import StoreFence
from .team_view import END_CONSOLE, OTHER_ACCOUNT_ENDS, SIGNED_OUT


def reentrant(process_lock, before_release=None):
    """``process_lock`` (a factory of the OS team lock, which isn't re-entrant) taken once per thread: a nested use
    inside a held one runs under the hold the thread already has. ``before_release`` runs when the outermost hold ends,
    before the lock is released. Arguments (a shorter wait) pass through."""
    local = threading.local()

    @contextlib.contextmanager
    def held(*args, **kwargs):
        if getattr(local, "depth", 0):
            local.depth += 1
            try:
                yield
            finally:
                local.depth -= 1
            return
        with process_lock(*args, **kwargs):
            local.depth = 1
            try:
                yield
            finally:
                try:
                    if before_release is not None:
                        before_release()
                finally:
                    local.depth = 0
    return held


class OwnedSignIn(StoreFence, EndingTasks, SweepTasks):
    """Sign-in ids: binding, the write path, endings and the sweep (module docstring)."""

    # Binding and writing -------------------------------------------------

    def _folder(self):
        return self._record.path.parent if self._record.path is not None else None

    def _ending_ops(self, generations=None):
        """``{key: (time, sign_out, sid)}``: ended files (or, for a record in memory, this process's endings); a
        ``generations`` dict gets each Sign Out's generation when it was made."""
        if self._folder() is None:   # A record in memory: its endings too (one process shares it).
            if generations is not None:
                generations.update(self._ended_gens)
            return dict(self._ended_memory)
        return team_signins.read_ended(self._folder(), self.console_url, generations)

    def _ended_files(self):
        """``{sid: (time, sign_out)}``: the sign-ins whose ending is written and not folded yet, and ``"*"``: the Sign
        Outs not folded yet, ``[(op key, time)]`` (each ends every sign-in made before it, ``team_signins.ended``)."""
        found = {}
        for key, (at, flag, sid) in self._ending_ops().items():
            if sid:
                found[sid] = (at, flag or found.get(sid, (0, False))[1])
            if flag:
                found.setdefault("*", []).append((key, at))
        return found

    def _write_ended(self, sid, sign_out, op="", at=None):
        """A sign-in's ending (key: its id), or a Sign Out (key: ``signout-<op>``, its own operation, made at ``at``:
        every writer of one operation writes the time it was made, and one already folded is never written again, so a
        retry can't move its cutoff, ``team_signins.covers``)."""
        key = ("signout-" + (op or uuid.uuid4().hex)) if sign_out else sid
        at = self._clock() if at is None else at
        try:
            entry = self._record.entry()
        except RecordError:
            entry = None
        if sign_out and entry is not None and key in entry["signouts"]:
            return True   # Folded already (its file removed after its erasure): done, never re-made.
        generation = entry["gen"] if entry is not None else ""
        if self._folder() is None:
            self._ended_memory.setdefault(key, (at, sign_out, sid or ""))
            self._ended_gens.setdefault(key, generation)
            return True
        return team_signins.write_ended(self._folder(), self.console_url, key, at, sign_out, sid, generation)

    def _remove_ended(self, key):
        if self._folder() is None:
            self._ended_memory.pop(key, None)
            self._ended_gens.pop(key, None)
        else:
            team_signins.remove_ended(self._folder(), self.console_url, key)

    def _reconcile(self, stored, readable=True, settled=False):
        """Caller holds the team lock, before deciding about any token. Returns the sign-in id of the stored refresh
        token ``stored`` ("" for none, or for an ended sign-in's: never presented). When ``readable``, a slot holding a
        token of a pending new sign-in confirms it (its write landed), and when ``settled`` (every outstanding store
        mutation finished), an empty or other-owner slot resolves a pending sign-in's uncertainty to ``FAILED``. An item
        nothing can attribute gets a legacy id and ends nothing: what an older build did is never inferred from slot
        contents (``older_move`` reads its generation change the way that build does). Raises ``RecordError``."""
        now, files, made = self._clock(), self._ended_files(), {}
        self._ending_ops(made)   # A legacy id minted under a generation a pending Sign Out was made under predates it.
        fp = fingerprint(stored) if stored else ""

        def change(entry):
            before = json.dumps(entry, sort_keys=True)
            if readable:
                team_signins.confirmed_by_store(entry, fp, now, settled=settled)
            sid = team_signins.attribute(entry, "refresh", fp, now, made_under=frozenset(
                generation for generation in made.values() if generation)) if fp else ""
            if sid and team_signins.ended(entry, sid, files):
                if sid in entry["signins"]:   # An ended sign-in's item in the slot (a late landing): swept again.
                    entry["signins"][sid]["clean"] = False
                sid = ""
            return sid, json.dumps(entry, sort_keys=True) != before
        return self._record.transact(change)

    def _older_move(self, entry):
        """Whether an older build signed in or out since this window took its sign-in: the generation moved, and no
        sign-in here wrote the new one. This window then does what that build's windows do: gives up a token only it
        holds (never revoked: nothing is known about the grant), adopts a stored one, signs out when none is stored."""
        return (self._generation is not None and entry["gen"] != self._generation   # Only a move it saw.
                and team_signins.moved_by_older_build(entry))

    def _sid_ended_now(self, sid, replaced=False):
        """Whether sign-in ``sid`` has ended in any window, read from the ledger without the team lock."""
        return self._sid_status_now(sid, replaced=replaced)[0]

    def _sid_status_now(self, sid, replaced=False):
        """``(ended, signed_out)`` for sign-in ``sid``, read in one files-first snapshot without the team lock (an
        ended file, a Sign Out covering it, a tombstone; with ``replaced``, also no longer current,
        ``team_signins.state``, a legacy replacement included). Admission and reason share this snapshot so a fold and
        unlink between reads can't misreport a published Sign Out as lost; folded receipts take precedence over
        lingering files for duplicate operation IDs. A record that can't be read keeps the last answer."""
        if not sid:
            return False, False
        with self._lock:
            accepted = self._accepted_at if self._pending_gen and sid == self._sid else None
            pending_value = {"t": self._accepted_at, "seen": self._accepted_seen} if accepted is not None else None
        # Stat first (no read while nothing changed), then the record only to see whether anything that ends,
        # replaces or folds happened (``endings``): routine marks and rotations never change the answer.
        asked = (sid, replaced, accepted)
        signature, cached = self._ending_signature(), (self._ended_cache or {}).get(asked)
        if signature is not None and cached is not None and cached[0] == signature:
            return cached[2]
        files = self._ended_files()
        try:
            entry = self._record.entry()
        except RecordError:   # Record unreadable: an explicit ending file for this sid still decides; else last answer.
            if sid in files:
                return True, bool(files[sid][1])
            return cached[2] if cached is not None else (False, False)
        content = (entry["gen"], entry["endings"],
                   tuple(sorted((key, files[key][1]) for key in files if key != "*")),
                   tuple(sorted(files.get("*", ()))), entry["signed_out_at"])   # The operations themselves.
        if cached is not None and cached[1] == content:
            self._remember_ended(asked, (signature, content, cached[2]))
            return cached[2]
        answer = self._sid_ended_in(sid, entry, files, replaced=replaced, pending_value=pending_value)
        self._remember_ended(asked, (signature, content, answer))
        return answer

    def _sid_ended_in(self, sid, entry, files, *, replaced=False, pending_value=None):
        """``(ended, signed_out)`` for sign-in ``sid`` from one files-first ``(entry, files)`` snapshot."""
        written = files.get("*", ())
        if sid in files:
            ended = True
            value = entry["signins"].get(sid) or pending_value
            signed_out = (bool(files[sid][1])
                          or (value is not None and self._signed_out_since(value, entry, written))
                          or team_signins.why_ended(entry, sid) == "sign_out")
        elif sid not in entry["signins"]:   # Collected (its outcome stays), not committed yet (pending), or a record
            by_sign_out = pending_value is not None and self._signed_out_since(pending_value, entry, written)
            ended = sid in entry["outcomes"] or by_sign_out   # that lost it (proves nothing).
            signed_out = by_sign_out or (ended and team_signins.why_ended(entry, sid) == "sign_out")
        else:   # A replaced one moves on at renewal while a sign-in on its chain lives; once none does, it ended.
            value = entry["signins"][sid]
            by_sign_out = self._signed_out_since(value, entry, written)
            receipts = entry["signouts"]
            ended = ((value["ended"] is not None and (replaced or not value["replaced"]
                                                      or not team_signins.successor_live(entry, sid, files)))
                     or any(team_signins.covers(key, receipts[key]["t"] if key in receipts else at, value)
                            for key, at in written)
                     or (replaced and team_signins.state(entry, sid, files) != team_signins.CURRENT))
            signed_out = ended and (by_sign_out or team_signins.why_ended(entry, sid) == "sign_out")
        return ended, signed_out

    def _remember_ended(self, asked, answer):   # A few questions at once (handout, key, pending); bounded.
        cache = dict(self._ended_cache or {})
        cache[asked] = answer
        self._ended_cache = dict(list(cache.items())[-8:])

    def _ending_signature(self):
        """Whether the ledger may have changed (the record's stat, the ending folder's names): a cheap first check. What
        the answer depends on is then read by content (``endings``)."""
        folder = self._folder()
        if folder is None:
            return None
        try:
            st = os.stat(self._record.path)
            names = tuple(sorted(os.listdir(folder / team_signins.ENDED_DIR))) \
                if (folder / team_signins.ENDED_DIR).exists() else ()
            return (st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, names)
        except OSError:
            return None

    def _write_ahead(self, sid, token, stored=None, unreadable=False):
        """Caller holds the team lock, before storing ``token`` of sign-in ``sid``: record it in the lineage (one
        record write). True: store it. False: the sign-in ended (store nothing; the caller revokes). None: store
        nothing now (the record can't be written; another process's store call is in doubt; an older build moved the
        generation; or ``stored``, the slot as read in this hold, holds another live sign-in's item; or the slot can't
        be read (``unreadable``) while another live sign-in's first write is pending there: it may have landed unseen):
        kept unsaved, and the next retry gives it up or stores it (``_commit``). A slot that can't be read is written
        otherwise (a store that lets this build replace an item it may not read: the supported "unreadable" save)."""
        if not sid:
            return None
        if self._indoubt_live():   # A store call in this or another process may still land on the slot.
            return None
        now, files = self._clock(), self._ended_files()
        held = fingerprint(stored) if stored else ""

        def ahead(entry):
            status = team_signins.state(entry, sid, files)
            if status == team_signins.ENDED and sid in entry["signins"]:
                team_signins.add(entry, sid, fingerprint(token), now)   # Spent at once: never presented.
                return False, True
            other = team_signins.owner(entry, held) if held else ""
            mark = entry["slots"].get("refresh") or {}
            # Never over another live sign-in's item, but a pending new sign-in replaces the one it follows.
            foreign = (other and other != sid and team_signins.state(entry, other, files) == team_signins.CURRENT
                       and not (mark.get("pending") == sid and mark.get("sid") == other))
            foreign = foreign or (unreadable and team_signins.blocking_pending(entry, sid, files))
            if status != team_signins.CURRENT or self._older_move(entry) or foreign:
                return None, False
            team_signins.write_outcome(entry, sid, "")   # An attempt of its own may land from here on.
            team_signins.add(entry, sid, fingerprint(token), now)
            return True, True
        try:
            return self._record.transact(ahead)
        except RecordError:
            return None

    def _record_write_result(self, sid, token, stored, mutation, *, erase=False, share=None):
        """Apply one refresh-token write's mutation certainty (confirmed, maybe, or none) to the ledger, shared access
        item, and consumed-predecessor cleanup — the same rule for first save, rotation, quit, and add-on reload."""
        if mutation == MUTATION_CONFIRMED:
            if stored == "saved":
                self._used_preds[:] = []
                if share is not None:
                    self._shared.write(share)
            self._confirm(sid)
            return
        if mutation is not None:
            self._write_failed(sid, mutation)
        if erase:
            self._erase_used(sid, token, uncertain=mutation == MUTATION_MAYBE)

    def _write_failed(self, sid, mutation=None):
        """A store write of this sign-in, still pending in the refresh slot, didn't confirm: record ``FAILED`` for a
        skipped call or proven refusal (nonblocking), or ``MAYBE`` for genuine uncertainty (sticky until confirmed or
        resolved by a conclusive slot observation once outstanding writes have settled)."""
        if not sid:
            return
        if mutation is None:
            mutation = self._stored.last_mutation
        outcome = team_signins.MAYBE if mutation == MUTATION_MAYBE else team_signins.FAILED
        with contextlib.suppress(RecordError):
            self._record.transact(lambda entry: (None, team_signins.write_outcome(entry, sid, outcome)))

    def _confirm(self, sid):
        """After this sign-in's refresh-token write landed: it owns the refresh slot (its previous owner is replaced)."""
        now = self._clock()

        def confirm(entry):
            mark = entry["slots"].get("refresh") or {}
            if sid not in entry["signins"] or (mark.get("sid") == sid and mark.get("pending") != sid):
                return None, False
            team_signins.confirm(entry, "refresh", sid, now)
            return None, True
        with contextlib.suppress(RecordError):
            self._record.transact(confirm)

    def _new_sign_in(self, token, stored="", sid=None, accepted=None, seen=None):
        """Caller holds the team lock: record a new sign-in (a new generation, its id ``sid`` and acceptance time
        ``accepted`` given when the browser sign-in was accepted, the token's write-ahead) in one record write; returns
        ``(generation, sid)``. Raises ``RecordError``."""
        made, held = {}, fingerprint(stored) if stored else ""

        def then(entry):
            team_signins.confirmed_by_store(entry, held, self._clock())   # A landed pending one first (r3 MUST 3).
            team_signins.author(entry, entry["gen"], self._clock())
            made_sid = team_signins.create(entry, entry["gen"], self._clock(), sid=sid, t=accepted, seen=seen)
            team_signins.add(entry, made_sid, fingerprint(token), self._clock())
            team_signins.pending(entry, "refresh", made_sid, self._clock())
            made["sid"] = made_sid
        generation = self._record.bump(then=then)
        return generation, made["sid"]

    # Endings ---------------------------------------------------------------

    def _end(self, epoch, message, ended=END_CONSOLE, erase=True, sid=None, tombstone=None):
        """The sign-in can't continue: forget it here; when ``erase``, end its sign-in id for every window (its items
        are then erased by the sweep). ``erase=False``: nothing known ended (a request's 401, a store this window
        can't read): this window only.

        ``sid``: the sign-in the refusal was for (read with its bearer); another one now here is left alone.
        ``tombstone``: the sign-in id that ended, when it isn't the installed one (a token chosen, not yet adopted).
        ``ended``: why (``team_view.ENDS``). After OTHER_ACCOUNT_ENDS (no longer a member, or an account the managed
        policy refused) its email is no hint for the next sign-in: the same account can't come back.
        """
        with self._lock:
            if epoch != self._epoch or (sid is not None and sid != self._sid):
                return
            self._login_hint = "" if ended in OTHER_ACCOUNT_ENDS else self._view.email or self._login_hint
            sid, token = (self._sid if tombstone is None else tombstone), self._refresh_token
            self._epoch += 1
            self._clear_tokens()
            self._update(status=SIGNED_OUT, message=message, ended=ended, ended_org=self._view.org_name,
                         **self._no_org())
        self._release_holder_if_free()
        if erase:
            self._end_sid(sid, token, sign_out=False)

    def _end_sid(self, sid, token, sign_out, op="", held=False, at=None):
        """End sign-in ``sid`` (or, for a Sign Out, the whole team sign-in on this computer) durably: its ending file
        first (a Sign Out's under its own operation id ``op``), then fold and sweep under the team lock. Work the lock
        or the record held up is kept (each request as it was, in a flat list) and retried every minute (``tick``); the
        sweep folds an ending whose file couldn't be written all the same. Without an id, only what is provably
        ``token``'s goes, but a Sign Out is computer-wide whatever this window held. ``at``: when the Sign Out was made
        (its cutoff; every retry writes and folds that time, never a later one)."""
        # A window that never held a sign-in ends nothing; a Sign Out from one showing a sign-in is computer-wide. The
        # ending is written whatever the OS store can do now (the folder holds the ledger); only the erase needs it.
        if not (sid or token or (sign_out and held)):
            return
        if not sign_out and not self._stored.shares:   # Its own sign-in's ending: what this window can't read may be a
            return                                     # newer sign-in another window saved (review of rel7, MUST 1).
        ending = None
        if sid or sign_out:
            key = ("signout-" + (op or uuid.uuid4().hex)) if sign_out else sid
            at = self._clock() if at is None else at
            ending = (key, sign_out, sid or "", at)
            self._write_ended(sid, sign_out, key[len("signout-"):] if sign_out else "", at)
        self._run_cleanup([{"ending": ending, "token": token, "repair": sign_out}])

    def _run_cleanup(self, requests):
        try:
            with self._process_lock():
                left = [request for request in requests if not self._clean_up(request)]
        except LockTimeout:
            left = list(requests)
        if left:
            with self._lock:
                self._cleanup = (self._cleanup or []) + [r for r in left if r not in (self._cleanup or [])]

    def _clean_up(self, request):
        """Caller holds the team lock: fold and sweep ``request``'s ending (a Sign Out also repairs an unusable record).
        True when it is done; False to keep it (a record that can't be read yet, or a repair waiting for a readable
        store). With no ending, only what is provably its token's goes."""
        swept = self._sweep(repair=request["repair"] or self._repair_pending, ending=request["ending"])
        if swept is None:   # Deferred (another process's store call may still land): kept, retried.
            return False
        if swept and request["ending"]:
            return True
        if request["token"] and self._stored.shares:
            self._erase_tokens_of(request["token"])
        return not (request["ending"] or (request["repair"] and self._repair_pending))

    def _task_sign_out(self, token, sid, op="", held=True, at=None):
        """Revoke this window's token, then end the team sign-in on this computer (``_end_sid``). Its operation file
        was written by ``sign_out`` already (``_write_ending``, made at ``at``); written again here when that failed,
        with the same time (never once folded)."""
        if held:
            self._write_ended(sid, True, op, at)
        if token:
            self._task_revoke(token)
        self._release_holder_if_free()
        self._end_sid(sid, token, sign_out=True, op=op, held=held, at=at)

    def _task_cleanup(self):
        """Endings the team lock or the record held up (``_cleanup``), a repair waiting for a readable store, or the
        minute's check for an ended sign-in's items left to erase (read without the lock first: a quiet record costs
        no lock)."""
        with self._lock:
            pending, self._cleanup = list(self._cleanup or []), None
        if not pending and not self._repair_pending and not self._sweep_due():
            return
        if pending:
            self._run_cleanup(pending)
            return
        with contextlib.suppress(LockTimeout):
            with self._process_lock():
                self._sweep(repair=self._repair_pending)
