# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The sweep: folding endings and erasing what ended sign-ins left (``TeamAccount`` mixin, with
``team_account_owned``).

Contract: doc/angelo/ai_providers.rst, "Whose credentials a window erases". ``_sweep`` folds ending files into the
shared record (a Sign Out bounded by its own time, ``team_signins.covers``) and erases the shared items the endings
cover, each delete confirmed; ``_repair`` replaces an unusable record when a Sign Out finds one; ``_sweep_due`` says
whether either has work (an ending to fold, a tombstone due, an entry to compact) without the team lock.

Standard library only; no bpy.
"""

import contextlib

from . import team_signins
from .team_access_share import fingerprint
from .team_refresh_marks import RecordError


class SweepTasks:
    def _sweep_due(self):
        """Whether a sweep has work (an ending file to fold or finish, or a tombstone due)."""
        if self._ending_ops():
            return True
        try:
            entry = self._record.entry()
        except RecordError:
            return False
        now = self._clock()   # A Sign Out not done; compaction too (a clean tombstone, a legacy replacement).
        return bool(team_signins.due(entry, now) or team_signins.collectible(entry, now)
                    or any(not receipt["done"] for receipt in entry["signouts"].values()))

    def _sweep(self, repair=False, ending=None):
        """Caller holds the team lock: fold endings into the record (ending files, and ``ending`` = ``(key, sign_out,
        sid, at)`` when its file couldn't be written), attributing each slot's item first under the generation it was
        written in (ended state never stops attribution). A Sign Out (an operation, whatever sign-in its window held) is
        computer-wide, as in every older build, bounded by its own time (``team_signins.covers``): folded once (receipt
        ``signouts`` with its time and the generation it wrote; ``signed_out_at`` its time, never the fold's), every
        sign-in it covers ends, and each shared item it covers is erased (an item nobody can place only while no sign-in
        after it is live and no older build moved the generation since it was made), retried until every delete is
        confirmed while no newer sign-in moved the generation on. Otherwise the items of ended sign-ins go (a refresh
        token of theirs is revoked after, off the lock). An ending file is removed only once its erasure is done. While
        another process's store call is in doubt nothing is read or erased (retried). False when the record can't be
        read (nothing is erased then), unless a Sign Out (any window's file: the intent is durable) finds it unusable:
        ``_repair``."""
        now, made = self._clock(), {}
        ops = self._ending_ops(made)
        if ending is not None and ending[0] not in ops:
            ops[ending[0]] = (ending[3] if len(ending) > 3 and ending[3] is not None else now, ending[1], ending[2])
        files = {sid: flag for _at, flag, sid in ops.values() if sid}
        repair = repair or any(flag for _at, flag, _sid in ops.values())
        try:
            before = self._record.entry()
        except RecordError as error:
            return repair and error.kind == "invalid" and self._repair(ops, now)
        for key, receipt in before["signouts"].items():   # A folded Sign Out not done is retried from its receipt,
            if not receipt["done"] and key not in ops:      # whether or not its file was ever written.
                ops[key] = (receipt["t"], True, "")
        if self._indoubt_live(others_only=True):   # Before any observation: a store call that may still land.
            return None
        stored, problem = self._stored.read()
        stored = stored if stored and not problem else ""
        unread = ["refresh"] if problem else []
        access_fp = self._shared.issued_with(unread)
        grant_fp = self._grants.fixed_fingerprint(unread)
        signouts = [key for key, (_at, flag, _sid) in ops.items() if flag]
        fresh = [key for key in signouts if key not in before["signouts"]]
        seen = {}

        def fold(entry):
            owners, generation = {}, before["gen"]
            if not problem:
                team_signins.confirmed_by_store(entry, fingerprint(stored) if stored else "", now,
                                                settled=not self._indoubt_live())
            for slot, fp in (("refresh", fingerprint(stored) if stored else ""), ("grant", grant_fp)):
                if fp:
                    owners[slot] = team_signins.attribute(entry, slot, fp, now, mint=False, generation=generation)
            if access_fp:
                same = stored and access_fp == fingerprint(stored)
                owners["access"] = team_signins.owner(entry, access_fp) or (owners.get("refresh", "") if same else "")
            if fresh:
                cutoff = max(ops[key][0] for key in fresh)
                entry["signed_out_at"] = max(entry["signed_out_at"], cutoff)   # ``_commit``: accepted before, never.
                team_signins.author(entry, entry["gen"], now)
                team_signins.end_all(entry, now, out=entry["gen"], ops=[(key, ops[key][0]) for key in fresh])
                for key in fresh:   # ``clear``: no generation move since it was made, so an item nobody can place
                    entry["signouts"][key] = {"gen": entry["gen"], "t": ops[key][0], "done": False,   # predates it.
                                              "clear": bool(made.get(key)) and made[key] == generation}
            for sid, flag in files.items():
                team_signins.end(entry, sid, now, why="sign_out" if flag else "ended")
            seen["owners"], seen["gen"], seen["signouts"] = owners, entry["gen"], dict(entry["signouts"])
            seen["ended"] = {sid for sid, value in entry["signins"].items() if value["ended"] is not None}
            seen["due"] = set(team_signins.due(entry, now)) | set(files)
            seen["values"] = {sid: {"t": value["t"], "seen": value["seen"]} for sid, value in entry["signins"].items()}
            seen["live"] = [seen["values"][sid] for sid, value in entry["signins"].items() if value["ended"] is None]
        try:
            if fresh:   # Windows of an older build holding an unsaved token give it up (generation).
                self._record.bump(then=fold)
            else:
                self._record.transact(lambda entry: (fold(entry), True))
        except RecordError:
            return False
        # A Sign Out folded under the current generation still owns the items it covers (no newer sign-in since).
        wiping = [key for key in signouts if (seen["signouts"].get(key) or {}).get("gen") == seen["gen"]]
        wiped = [(key, seen["signouts"][key]["t"]) for key in wiping]
        clear = any(seen["signouts"][key]["clear"] for key in wiping)

        def by_wipe(value):
            return any(team_signins.covers(key, at, value) for key, at in wiped)

        def covered(owner):   # A Sign Out erases what it covers; an item nobody can place only when it predates it
            if not wiped:        # (no generation move since it was made) and no sign-in after it is live.
                return False
            if owner:
                return owner in seen["ended"] or owner not in seen["values"] or by_wipe(seen["values"][owner])
            return clear and all(by_wipe(value) for value in seen["live"])
        owners, gone, left, held, failed = seen["owners"], seen["ended"], {}, set(), False
        # A store may refuse reading an item it still lets this build erase: an unread slot is erased by the rule for
        # an item nobody can place, and is done only when each delete is confirmed.
        if (covered(owners.get("refresh", "")) and (stored or "refresh" in unread)) or (
                stored and owners.get("refresh") in gone):
            self._tag(owners.get("refresh", ""))
            if self._stored.delete():
                if stored and owners.get("refresh") in gone and not self._enqueue("revoke", stored, unique=False):
                    self._revoke_later.append(stored)   # Closing: retried in memory, never dropped here.
            else:
                failed = True
                left[owners.get("refresh", "")] = True
                if stored:
                    held.add(fingerprint(stored))
        elif stored:
            held.add(fingerprint(stored))
        if (covered(owners.get("access", "")) and (access_fp or "access" in unread)) or (
                access_fp and owners.get("access") in gone):
            if not self._shared.erase():
                failed = True
                left[owners.get("access", "")] = True
                if access_fp:
                    held.add(access_fp)
        elif access_fp:
            held.add(access_fp)
        if covered(owners.get("grant", "")) and (grant_fp or "grant" in unread) and not self._grants.erase_fixed():
            failed = True
        named = {sid: self._grants.erase_named(sid) for sid in seen["due"]}
        for key, (_at, flag, sid) in ops.items():   # Done: its file goes (a Sign Out a newer sign-in followed too).
            if not failed and (not sid or named.get(sid, True)) and (not flag or key in wiping or key in seen["signouts"]):
                self._remove_ended(key)

        def after(entry):
            for key in signouts:   # Done: every delete it covers was confirmed (or a newer sign-in followed it).
                if not failed and key in entry["signouts"]:
                    entry["signouts"][key]["done"] = True
            for sid in seen["due"]:
                value = entry["signins"].get(sid)
                if value is not None and named.get(sid):
                    value["named_gone"] = True
                team_signins.left(entry, sid, now, left.get(sid, False) or not named.get(sid, False))
            team_signins.collect(entry, held, now, slots_read=not unread)
            self._clear_indoubt(entry, now, bool(stored))
            return None, True
        with contextlib.suppress(RecordError):
            self._record.transact(after)
        return True

    def _repair(self, ops, now):
        """A Sign Out found the record unusable (no window presents under it): a new record whose only sign-in is a
        synthetic ended one owning the slots' items, which are then erased (the token revoked after), as a sweep
        would. A slot that can't be read keeps the old record (and the repair pending, retried every minute): replacing
        it then could make a surviving token presentable. Caller holds the team lock. True when it was repaired."""
        if self._indoubt_live(others_only=True):
            self._repair_pending = True
            return False
        stored, problem = self._stored.read()
        if problem:
            self._repair_pending = True
            return False
        stored = stored or ""
        sids = {sid for _at, _flag, sid in ops.values() if sid}

        def then(entry):
            team_signins.author(entry, entry["gen"], now)
            sid = team_signins.create(entry, entry["gen"], now)
            for fp in filter(None, (fingerprint(stored) if stored else "", self._shared.issued_with())):
                team_signins.add(entry, sid, fp, now)
            for ended in [sid, *sids]:
                team_signins.end(entry, ended, now, why="sign_out")
            for key, (at, flag, _sid) in ops.items():   # Its Sign Outs' cutoffs survive the new record (``_commit``).
                if flag:
                    entry["signouts"][key] = {"gen": entry["gen"], "t": at, "done": False, "clear": False}
                    entry["signed_out_at"] = max(entry["signed_out_at"], at)
        try:
            self._record.bump(then=then)
        except RecordError:
            self._repair_pending = True
            return False
        self._repair_pending = False
        done = self._stored.delete()
        if done and stored and not self._enqueue("revoke", stored, unique=False):
            self._revoke_later.append(stored)
        done = self._shared.erase() and done
        done = self._grants.erase_fixed() and done
        for sid in sids:
            done = self._grants.erase_named(sid) and done
        if done:   # Its operations stay (and the next sweep's computer-wide erase retries) until every delete held.
            for key in ops:
                self._remove_ended(key)
        return True
