# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The team account's token refresh, a part of ``team_account.TeamAccount`` kept in its own module.

Contract: doc/angelo/ai_providers.rst, "Single flight" and "A rotated token the store refuses".

A refresh holds ``_refresh_lock`` (this process) and ``_process_lock``
(``team_lock``, every Angelo process here). Under them it re-reads the stored
token and the shared record (``team_refresh_marks``) and presents only the
stored token or this process's own one, never a marked one; it marks the
token before presenting it. A rotated token the store refuses stays in this
process's memory (``_unsaved``, with the holder lock taken) and its save is
retried; the others wait for it instead of presenting the used token. A new
sign-in whose generation couldn't be recorded yet (``_pending_gen``) records it
at the next retry. ``close`` waits for a token being presented, and hands an
unsaved one to the next account in this process (an add-on reload).

``TeamAccount`` provides ``_lock``, ``_refresh_lock``, ``_process_lock``,
``_epoch``, ``_view``, ``_stored``, ``_record``, ``_shared``, ``_transport``,
``_accept``, ``_end``, ``_enqueue``, ``_update``, ``_update_if`` and the token
fields. Standard library only; no bpy.
"""

from . import net_integrity, team_http, team_signin, team_signins
from .display_text import Text
from .key_store import MUTATION_CONFIRMED
from .team_errors import (BAD_RECORD, BUSY, DROPPED, HELD_ELSEWHERE, LOCKED, LOST, NO_RECORD, OTHER_ACCOUNT,
                          READ_LATER, SIGN_IN, SIGNED_OUT_NOTE, NotSent, OwnerChanged, SignInRequired, TeamError,
                          Unanswered, oauth_error, unreachable)
from .team_http import form_body, json_object
from .team_lock import LockTimeout
from .team_refresh_marks import RecordError, fingerprint, marked
from .team_token_store import STORE_UNREAD, TIMEOUT as STORE_TIMEOUT
from .team_view import END_NONE, END_SIGNED_OUT, OFFLINE, SIGNED_IN, RESTORING, parse_tokens

ACCESS_MARGIN = 60   # seconds: refresh an access token with less left
HOLDER_TRIES = 50     # 10 ms apart
QUIT_LOCK_WAIT = 3.0  # seconds ``close`` waits for the team lock to save an unsaved token one last time
# Seconds ``close`` waits while a token is being presented: the transport's connect and answer timeouts (each an idle
# timeout per socket operation, so a trickling answer can take longer), then one store call, so a rotated token the
# console answered is stored (or kept unsaved) before the process ends. At quit a slower answer is lost and its token
# stays marked spent (the others end the sign-in without presenting it); at an add-on reload it is still stored or
# handed off.
QUIT_REFRESH_WAIT = 2 * team_http.TIMEOUT + STORE_TIMEOUT  # Connecting, the answer, then the store.
REFRESH_WAIT = QUIT_REFRESH_WAIT + team_signins.FENCE_CAP + 60   # A refresh's own lock wait (team_lock.TIMEOUT) too.


def record_message(error):
    return Text(NO_RECORD if error.kind == "io" else BAD_RECORD)


class RefreshTasks:
    def owner_scope(self):
        """Who this account's tokens bill (console, organization, person): a generation binding's scope."""
        with self._lock:
            return "|".join((self.console_url, self._view.org_id, self._view.user_id))

    def _check_owner(self, owner):   # Caller holds ``_lock``; another account than ``owner`` sends nothing.
        if owner is not None and "|".join((self.console_url, self._view.org_id, self._view.user_id)) != owner:
            raise OwnerChanged(Text(OTHER_ACCOUNT))

    def access_token(self, stale="", owner=None, context=None):
        """A valid access token, refreshing at most once at a time. ``stale``: a token the server refused. ``owner``:
        the approved scope (``owner_scope``), checked under the lock with every token returned, renewed ones too.
        ``context``: a dict given the epoch and sign-in id the token belongs to, read in the same hold as the token (a
        refusal of it then ends that sign-in, never a later one). A refresh in this process that takes longer than
        ``REFRESH_WAIT`` (a store call past the fence included) is waited for no longer: ``TeamError`` (retried)."""
        with self._lock:
            epoch, sid = self._epoch, self._sid
        ended = self._ended_elsewhere(epoch, sid)   # Ended in another window: none of its bearers is handed out.
        if ended is not None:
            self._enqueue("cleanup")   # Its items are swept from here too (the ending window's store may fail).
            raise ended
        with self._lock:
            self._check_owner(owner)
            if self._access and self._access != stale and self._access_expiry - self._monotonic() > ACCESS_MARGIN:
                return self._bearer_of(context)
            if self._view.status not in {SIGNED_IN, RESTORING, OFFLINE}:
                raise SignInRequired(Text(SIGN_IN))
        if not self._refresh_lock.acquire(timeout=REFRESH_WAIT):
            raise TeamError(Text(LOCKED))
        try:
            ended = self._ended_elsewhere(epoch, self._sid)   # Rechecked after the wait, before any handout.
            if ended is not None:
                raise ended
            with self._lock:  # Another thread may have refreshed while this one waited.
                self._check_owner(owner)
                if self._access and self._access != stale and self._access_expiry - self._monotonic() > ACCESS_MARGIN:
                    return self._bearer_of(context)
                epoch = self._epoch
            self._refresh(epoch, stale)
            ended = self._ended_elsewhere(epoch, self._sid)
            if ended is not None:
                raise ended
            with self._lock:
                if epoch == self._epoch and self._access:
                    self._check_owner(owner)
                    return self._bearer_of(context)
        finally:
            self._refresh_lock.release()
        raise SignInRequired(Text(SIGN_IN))

    def _bearer_of(self, context):   # Caller holds ``_lock``.
        if context is not None:   # The binding the bearer is for: sign-in, and the account a request path names.
            context.update(epoch=self._epoch, sid=self._sid, org=self._view.org_id, user=self._view.user_id)
        return self._access

    def _token_call(self, form):
        body, headers = form_body(dict(form, client_id=team_signin.CLIENT_ID))
        url = net_integrity.checked(self.console_url) + "/api/oauth/token"   # Only a console Angelo named.
        status, _answer, data = self._transport("POST", url, headers, body)
        if 200 <= status < 300:
            tokens = parse_tokens(json_object(data))
            if tokens is None:
                raise Unanswered("The token answer was not usable")  # It may have rotated the token.
            return tokens
        if status in {400, 401}:
            raise oauth_error(status, data)
        if status in {429, 503}:  # Refused before processing: the token was not used.
            raise TeamError(Text(BUSY), status=status)
        raise Unanswered("HTTP %d" % status)

    def _refresh(self, epoch, stale=""):
        """Rotate the refresh token (caller holds ``_refresh_lock``). Raises SignInRequired or TeamError."""
        try:
            with self._process_lock():
                self._refresh_locked(epoch, stale)
        except LockTimeout:
            raise TeamError(Text(LOCKED)) from None  # Nothing was presented; the token is kept.

    def _refresh_locked(self, epoch, stale=""):
        if self._unsaved or self._pending_gen:
            self._settle(epoch)
        try:
            token, sid = self._choose(epoch)
        except SignInRequired as error:
            self._end(epoch, error.message, ended=error.ended, erase=error.erase)
            raise
        except TeamError as error:  # Waiting, never presenting: shown, and retried every minute (``tick``).
            self._update_if(epoch, status=OFFLINE, message=error.message)
            raise
        try:
            # Another Angelo process here refreshed less than a token's lifetime ago: use its newer answer (never
            # the token this process holds or the server refused), rotate nothing.
            shared = self._shared.read(token)
            if (shared is not None and shared["access"] not in {stale, self._access}
                    and shared["expires_in"] > ACCESS_MARGIN):
                if not self._accept(shared, epoch, sid=sid, borrowed=True):   # Another's answer: never revoked here.
                    raise SignInRequired(self._view.message or Text(SIGNED_OUT_NOTE))
                self._update(stored=self._view.stored or "saved")
                self._enqueue("providers")  # Another process's refresh is still a refresh for this one.
                return
            self._present(token, epoch, sid)
        finally:
            with self._lock:
                self._presenting = False

    def _choose(self, epoch):
        """``(token, sign-in id)`` to present, never a marked token: this process's own where no other process can hold
        it, else the stored one, else its own when the store holds none or a used one. The id is installed with the
        answer (``_accept``), never before. A token is given up only when its sign-in has ended or been replaced
        (``team_signins.state``), or, for a token only this window holds, when an older build signed in or out since
        (``_older_move``: as that build does, never revoked). Raises TeamError to wait (nothing presented) or
        SignInRequired when the sign-in is gone."""
        if self._stored.shares and self._sweep_due():   # An ending to fold, or an ended sign-in's items to erase.
            self._sweep()
        # Reserved before the slot is observed: a store call that may still land makes this hold's observation unusable
        # for a write (a call settling between a read and a later check can't slip through).
        reserved = self._stored.shares and self._indoubt_live()
        stored, problem = self._stored.read()
        shares = self._stored.shares   # After the read: a store that proved unusable shares nothing any more.
        # This hold's one observation of the slot; the save after the answer reuses it (nothing else writes the slot
        # under the lock). None when reserved: then the save writes nothing.
        self._observed = None if reserved else (stored, problem)
        settled = not reserved and not problem and not self._indoubt_live()
        try:
            # Whose the stored token is (an older build's sign-in or Sign Out read first); "" for an ended sign-in's.
            stored_sid = self._reconcile(stored if stored and not problem else "", readable=not problem,
                                         settled=settled) if shares else ""
            if shares and stored and not problem and not stored_sid and self._sweep_due():
                self._sweep()   # The slot holds an ended sign-in's item (a late landing): erased now.
            files, entry = self._ended_files(), self._record.entry()
        except RecordError as error:
            raise TeamError(record_message(error)) from None
        spent = frozenset(entry["spent"])
        if stored and not problem and shares and not stored_sid:
            spent = spent | {fingerprint(stored)}
        waiting = shares and (self._record.holder_elsewhere() or self._indoubt_live())
        # An older build moved the generation while a store call may still land: what it did isn't known yet.
        unsettled = waiting and team_signins.moved_by_older_build(entry)
        dropped, chosen, chosen_sid, wait, revoke = "", "", "", None, False
        with self._lock:
            if epoch != self._epoch:
                raise SignInRequired(Text(SIGNED_OUT_NOTE))
            if self._closed:  # Quitting: nothing new is presented (``close`` saves what is in flight).
                raise TeamError(Text(LOCKED))
            mine, sid, had = self._refresh_token, self._kept_sid or self._sid, self._shared_sign_in   # The token's own.
            first = mine   # The token this window held before anything below (for why its sign-in ended).
            kept = bool(mine) and mine == self._kept_marked
            # A token only this process can hold: unsaved, kept, a new sign-in not recorded yet, or saved where
            # no other process can read it.
            own = (self._unsaved or kept or self._pending_gen or not shares
                   or self._view.stored == "unreadable")
            # A new sign-in not committed yet (its id is in no record yet: ``_commit`` ends it if a Sign Out covers
            # it); a window that shares nothing needs no id.
            status = (team_signins.CURRENT if not shares or (self._pending_gen and sid not in entry["signins"])
                      else team_signins.state(entry, sid, files))
            older = shares and self._older_move(entry)
            # Its sign-in ended, or another replaced it, or (a token only this window holds) an older build signed in
            # or out since.
            if mine and sid and (status != team_signins.CURRENT or (own and older)):
                dropped, mine, self._refresh_token, self._kept_marked, self._unsaved = mine, "", "", "", False
                self._used_preds[:], self._kept_sid = [], ""   # Its consumed-token evidence goes with it.
                # Revoked only when this build ended or replaced its sign-in (a tombstone: never an inference), and
                # only one this window alone held.
                revoke = own and status != team_signins.CURRENT and \
                    (entry["signins"].get(sid) or {}).get("ended") is not None
            usable = bool(mine) and (kept or not marked(mine, spent))
            if usable and own:
                chosen, chosen_sid = mine, sid
            elif problem and shares:
                wait = Text(READ_LATER, problem=problem)
            elif stored and not marked(stored, spent):
                self._generation, self._shared_sign_in = entry["gen"], True  # The sign-in every window shares.
                chosen, chosen_sid = stored, stored_sid
            elif usable and not unsettled and not older:  # The store holds none or an older one: presenting it heals.
                chosen, chosen_sid = mine, sid
        if dropped:
            self._release_holder_if_free()
            if revoke and not problem and stored != dropped:   # Still the stored one: others may renew it.
                self._enqueue("revoke", dropped, unique=False)
        if chosen:
            return chosen, chosen_sid
        if wait is not None:
            raise TeamError(wait)
        # First, whatever this window could read (team rel12): while another window holds the live token (its confirmed
        # successor's too) or a store call that may have emptied the slot is in doubt, this window waits, unless its own
        # sign-in is known ended: never an unreadable store or an empty slot read as a sign-out then.
        if (waiting or self._record.holder_elsewhere()) and (
                not sid or status != team_signins.ENDED or entry["signins"].get(sid, {}).get("replaced")):
            raise TeamError(Text(HELD_ELSEWHERE))
        if problem:  # A store this window can't read again this session: no sign-out or loss is known (as at startup).
            raise SignInRequired(Text(STORE_UNREAD, problem=problem), ended=END_NONE, erase=False)
        # Why its sign-in ended, read from the sign-in of the token this window holds (installed or not: a restore that
        # has no id yet): a Sign Out in any window of any build is a sign-out, whatever this window still holds of it
        # (review of rel9, MUST 5); the console or a lost answer elsewhere is a loss (review of rel10, MUST 2).
        held = sid or (team_signins.owner(entry, fingerprint(first)) if shares and first else "")
        held_status = team_signins.state(entry, held, files) if held else status
        # A Sign Out that covers this sign-in (written or folded), or one that ended it or the one that replaced it; a
        # Sign Out made before it says nothing about it (``team_signins.covers``).
        if had and (held_status != team_signins.CURRENT or older):
            raise self._ending_error(held, older)
        if not stored and not mine:   # A window that never held one (it waited for one that quit unsaved).
            raise SignInRequired(Text(SIGN_IN), ended=END_NONE, erase=False)
        # Used, and nobody holds the token that replaced it: this window signs out. Nothing ended for the others (the
        # stored token may be a live one this window can't prove; review r1 of confirmed use, MUST 2).
        raise SignInRequired(Text(LOST), erase=False)

    def _present(self, token, epoch, sid):
        with self._lock:
            if epoch != self._epoch:
                raise SignInRequired(Text(SIGNED_OUT_NOTE))
            if self._closed:  # Quitting: nothing new is presented; the token is kept.
                raise TeamError(Text(LOCKED))
            self._refresh_token = ""  # Presented at most once.
            self._presenting = True  # From here until the answer is stored, ``close`` waits (``_refresh_locked``).
        try:
            if token != self._kept_marked:
                self._record.mark(token)  # Before presenting: no other process presents it after this.
        except RecordError as error:
            self._keep(token, epoch, sid)
            self._update_if(epoch, status=OFFLINE, message=record_message(error))
            raise TeamError(record_message(error)) from None
        ended = self._ended_elsewhere(epoch, sid)   # Ended elsewhere since it was chosen (checked after the mark: an
        if ended is not None:                        # ending published meanwhile is seen): never sent.
            raise ended
        try:
            tokens = self._token_call({"grant_type": "refresh_token", "refresh_token": token})
        except SignInRequired as error:   # The console refused the token: its sign-in id ends (authoritative).
            self._end(epoch, error.message, ended=error.ended, erase=error.erase, tombstone=sid)
            raise
        except (NotSent, TeamError) as error:
            self._keep(token, epoch, sid)  # Never reached the console, or refused unprocessed: still valid.
            self._unmark(token, epoch, sid)
            raise error if isinstance(error, TeamError) else unreachable(self.console_url, error) from None
        except Unanswered:
            self._end(epoch, Text(DROPPED), tombstone=sid)
            raise SignInRequired(Text(DROPPED)) from None
        self._kept_marked = ""   # ``token`` is consumed (the console answered): the evidence ``_save_rotated`` uses.
        if not self._accept(tokens, epoch, sid=sid):
            with self._lock:  # Quitting: still the live token, for the next launch (or the next account here).
                closing = self._closed and epoch == self._epoch
                if closing:
                    self._refresh_token, self._sid = tokens["refresh"], sid if sid is not None else self._sid
            if closing:
                self._save_rotated(tokens, epoch, used=token, sid=sid)
                if self._handed_off:  # ``close`` stopped waiting and handed off already: this one goes too.
                    self._hand_off()
            raise SignInRequired(self._view.message or Text(SIGNED_OUT_NOTE))
        self._save_rotated(tokens, epoch, used=token, sid=sid)
        self._enqueue("providers")  # Each token refresh re-reads which providers the team offers (seat changes too).

    def _save_rotated(self, tokens, epoch, used="", sid=None):
        """Store a token the console just issued (caller holds the team lock); share its access when saved. A new
        sign-in not recorded yet keeps it unsaved for ``_settle``; a sign-in ended meanwhile writes nothing. ``used``:
        the token the console consumed for it (its answer is the evidence, kept with an unsaved successor for every
        retry, quit and hand-off: ``_used_preds``, until a read shows it gone). ``sid``: its sign-in id."""
        with self._lock:
            if epoch != self._epoch:
                return
            sid = self._sid if sid is None else sid
            pending = self._pending_gen and self._stored.shares
            if pending:
                self._unsaved, self._rotated = True, tokens
            if used and used not in self._used_preds:
                self._used_preds.append(used)
        if pending:
            self._take_holder()
            self._update_if(epoch, stored="session")
            return
        if not self._stored.shares:
            ahead = True
        else:   # The slot as ``_choose`` read it in this hold (reserved or unreadable: no write).
            observed, self._observed = self._observed, None
            ahead = None if observed is None else self._write_ahead(
                sid, tokens["refresh"], "" if observed[1] else observed[0], unreadable=bool(observed[1]))
        if ahead is False:   # Its sign-in ended in another window meanwhile: nothing of it is stored.
            self._end(epoch, Text(SIGNED_OUT_NOTE), ended=END_SIGNED_OUT, erase=False)
            self._enqueue("revoke", tokens["refresh"], unique=False)
            return
        if ahead is None:   # Whose it is can't be recorded first: kept unsaved, retried (``_settle``).
            stored, problem, mutation = "failed", record_message(RecordError("io")), None
        else:
            self._tag(sid, fingerprint(tokens["refresh"]))
            stored, problem = self._stored.write(tokens["refresh"])
            mutation = self._stored.last_mutation
        confirmed = mutation == MUTATION_CONFIRMED
        with self._lock:
            if epoch != self._epoch:  # Signed out or ended meanwhile: nothing of it is kept.
                return
            unsaved = not confirmed and self._stored.vault is not None and (
                stored == "failed" or (stored == "session" and self._shared_sign_in))
            self._unsaved = unsaved
            if confirmed:
                self._shared_sign_in = True
        if unsaved:
            self._take_holder()
        self._record_write_result(sid, tokens["refresh"], stored, mutation, erase=unsaved, share=tokens)
        self._release_holder_if_free()  # Also when a sign-out between ``_lock`` and the take cleared ``_unsaved``.
        self._update_if(epoch, stored=stored, save_problem=problem if unsaved else "")

    def _settle(self, epoch, quitting=False):
        """``_commit``, with ``_committing`` cleared afterwards (``close`` waits while it is set)."""
        try:
            self._commit(epoch, quitting)
        finally:
            with self._lock:
                self._committing = False

    def _commit(self, epoch, quitting):
        """Commit a new sign-in, or retry saving this process's unsaved token (caller holds the team lock).

        A new sign-in (``_pending_gen``) records its generation, its sign-in id and the token's write-ahead in one
        record write, then is stored. Nothing else of the older sign-in changes: it stays current (its windows keep
        renewing it) until this one's store write is confirmed, so this window's failure to store it, or a quit, ends
        nothing of theirs. After ``close`` only close's own last try commits. An unsaved token whose sign-in has
        ended or been replaced since (``team_signins.state``) is given up (revoked unless it is the stored one); so is
        one a process presented after a store write reported as failed landed after all (given up: it is used). A
        definitive failure deletes the consumed predecessor it replaced (``_erase_used``, evidence kept)."""
        if epoch != self._epoch:  # Of a sign-in that has ended: nothing of the current one is touched.
            return
        with self._lock:
            token = self._refresh_token
            if self._pending_gen and not token:  # The sign-in never got its token (refused, or closed meanwhile).
                self._pending_gen = self._unsaved = False
            committing = self._pending_gen and not (self._closed and not quitting)
            if committing:
                self._committing = True  # From the record write until the store write: ``close`` waits.
        # A Sign Out that covers a browser sign-in not committed yet ends it first: abandoning stores nothing, so it
        # needs no reservation (``team_signins.covers``; its id and acceptance time came with it).
        if self._pending_gen and committing:
            try:
                if self._signed_out_since(self._pending_value()):
                    self._abandon_sign_in(token, epoch)
                    return
            except RecordError:
                pass   # Decided below with the record (kept unsaved meanwhile).
        # One observation of the slot, after the reservation check, used for every decision below (quit included):
        # a store call that may still land writes nothing.
        if self._stored.shares and self._indoubt_live():
            return
        in_store, problem = self._stored.read() if self._stored.shares else (None, "")
        unreadable = bool(problem)
        settled = not unreadable and not self._indoubt_live()
        try:
            if self._pending_gen:  # Newer than any sign-in the record names (it also replaces an unusable one).
                if not committing:
                    return
                if self._signed_out_since(self._pending_value()):   # The person signed out after it was accepted.
                    self._abandon_sign_in(token, epoch)
                    return
                # A slot that can't be read is written over (the supported "unreadable" save) unless another live
                # sign-in's first write is pending there (it may have landed unseen); an ended one's marker never blocks.
                if unreadable and team_signins.blocking_pending(self._record.entry(), self._sid, self._ended_files()):
                    return
                # Its id (from acceptance) and the token's write-ahead in one write (a landed pending one confirmed first).
                generation, sid = self._new_sign_in(token, "" if unreadable else in_store or "", sid=self._sid,
                                                    accepted=self._accepted_at, seen=self._accepted_seen)
                with self._lock:
                    if epoch != self._epoch:
                        return
                    self._generation, self._pending_gen, self._sid = generation, False, sid
            files, entry = self._ended_files(), self._record.entry()
        except RecordError:
            if self._pending_gen:
                self._update_if(epoch, stored="session")  # This window's until it can be recorded and saved.
            return  # Kept, and tried again; nothing is presented meanwhile (``_choose``).
        if not self._unsaved:
            return
        if not unreadable and not committing and self._stored.shares:
            try:   # Confirm a landed pending item, or resolve an uncertain one absent once writes have settled.
                self._reconcile(in_store or "", readable=True, settled=settled)
                files, entry = self._ended_files(), self._record.entry()
            except RecordError:
                return
        if token and not committing and self._stored.shares and self._older_move(entry):
            self._give_up(token, epoch, revoke=False)   # An older build signed in or out since: as it does.
            return
        if token and team_signins.state(entry, self._sid, files) != team_signins.CURRENT:
            # Its sign-in ended or was replaced elsewhere. If a timed-out write of it landed after all, the others
            # may be renewing it from the store: given up, not revoked (revoking would end their sign-in too). A
            # store that can't be read can't tell, so nothing is revoked then (the grant lapses unused).
            tombstoned = (entry["signins"].get(self._sid) or {}).get("ended") is not None   # Never on an inference.
            self._give_up(token, epoch, revoke=tombstoned and not unreadable and in_store != token)
            return
        if not token or (marked(token, entry["spent"]) and token != self._kept_marked):   # Presented elsewhere.
            self._give_up(token, epoch, revoke=False)
            return
        self._take_holder()  # Again, in case an earlier take met another process's probe.
        # A new sign-in's first write recorded its write-ahead with its generation.
        ahead = True if committing else self._write_ahead(self._sid, token, None if unreadable else in_store,
                                                          unreadable=unreadable)
        if ahead is False:   # Its sign-in ended in another window: given up and revoked, never stored.
            self._give_up(token, epoch, revoke=True)
            return
        if not unreadable and in_store == token:  # A write that timed out landed after all.
            stored, problem, mutation = "saved", "", MUTATION_CONFIRMED
        elif ahead is None:   # Not now (``_write_ahead``): kept unsaved and tried again.
            return
        else:
            self._tag(self._sid, fingerprint(token))
            stored, problem = self._stored.write(token)
            mutation = self._stored.last_mutation
        confirmed = mutation == MUTATION_CONFIRMED
        with self._lock:
            if epoch != self._epoch:
                return
            if confirmed:
                self._unsaved, self._shared_sign_in = False, True
            rotated = self._rotated if committing and stored == "saved" else None
        share = rotated if rotated is not None and rotated["refresh"] == token else None
        self._record_write_result(self._sid, token, stored, mutation, erase=stored == "failed", share=share)
        self._release_holder_if_free()
        self._update_if(epoch, stored=stored, save_problem="" if confirmed else problem)

    def _task_refresh(self, epoch):
        try:
            with self._refresh_lock:
                with self._lock:  # A caller may have refreshed (access_token) while this task waited.
                    held = self._access and self._access_expiry - self._monotonic() > ACCESS_MARGIN
                if not held:
                    self._refresh(epoch)
        except SignInRequired:
            return
        except TeamError as error:
            self._update_if(epoch, status=OFFLINE, message=error.message)
            return

    def _task_save(self, epoch):
        """The minute's retry of an unsaved token, or of a new sign-in's generation."""
        with self._refresh_lock:
            if not (self._unsaved or self._pending_gen):
                self._release_holder_if_free()  # Nothing is held for the others any more.
                return
            try:
                with self._process_lock():
                    self._settle(epoch)
            except LockTimeout:
                return
