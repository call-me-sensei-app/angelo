# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Store calls that outlive the team lock: the fence and the in-doubt record (``TeamAccount`` mixin).

Contract: doc/angelo/ai_providers.rst, "Whose credentials a window erases" (*Late store calls*).

A store call runs on its own thread and its caller stops waiting after ``team_token_store.TIMEOUT``; a write or delete
that had started may still land later, after the team lock was released and another window wrote the same item. So
before the team lock is released (``team_account_owned.reentrant``), this process's started, unfinished mutations are
waited for (``team_signins.FENCE_CAP`` in all; not at all once closing). One still running then is recorded in doubt
in the shared record (slot, operation, sign-in id, fingerprint), held by this process's OS lock
``team-store-indoubt-<pid>.lock`` until it returns, and this process makes no more store calls this session
(``team_token_store.STALLED``). While any process's in-doubt lock is held, other windows store nothing in the slots
(the write path keeps the token unsaved and retries) and read an empty slot as "wait", never as a sign-out.

Standard library only; no bpy.
"""

import contextlib
import os
import threading
import time

from . import team_signins, team_token_store
from .display_text import Text
from .team_lock import Holder
from .team_refresh_marks import RecordError
from .team_token_store import STORE_SILENT

INDOUBT_PREFIX = "team-store-indoubt-"
INDOUBT_LOCK = INDOUBT_PREFIX + "%d.lock"


class StoreFence:
    def _indoubt_holder(self, pid):
        folder = self._folder()
        return Holder(folder, INDOUBT_LOCK % pid) if folder is not None else None

    def _indoubt_live(self, others_only=False):
        """Whether a store write or delete that outlived its fence may still land: another live process holds its
        in-doubt lock (``team-store-indoubt-<pid>.lock``, read from the folder, whatever the record could record), or
        (unless ``others_only``) this process still runs one. One recorded by a process that couldn't publish its lock
        counts until ``INDOUBT_KEEP`` (nothing else can tell it ended)."""
        folder = self._folder()
        if folder is not None:
            try:
                names = [name for name in os.listdir(folder) if name.startswith(INDOUBT_PREFIX)]
            except OSError:
                names = []
            for name in names:
                pid = name[len(INDOUBT_PREFIX):-len(".lock")]
                if not pid.isdigit() or int(pid) == os.getpid():
                    continue
                try:
                    if Holder(folder, name).held_elsewhere():
                        return True
                except OSError:
                    return True
        if self._unlocked_indoubt():
            return True
        return not others_only and self._indoubt_running()

    def _unlocked_indoubt(self, entry=None):
        """Whether another process recorded a store call in doubt without its OS lock, within ``INDOUBT_KEEP``."""
        try:
            entry = self._record.entry() if entry is None else entry
        except RecordError:
            return False
        now = self._clock()
        return any(value.get("locked") is False and value.get("pid") != os.getpid()
                   and now - value["t"] < team_signins.INDOUBT_KEEP for value in entry["indoubt"].values())

    def _clear_indoubt(self, entry, now, slot_filled):
        """Drop in-doubt entries whose process no longer runs the call (its OS lock is free) once the refresh slot holds
        an item again, and any after ``INDOUBT_KEEP``."""
        for key, value in list(entry["indoubt"].items()):
            pid = value.get("pid")
            try:
                running = (isinstance(pid, int) and pid != os.getpid() and self._indoubt_holder(pid) is not None
                           and self._indoubt_holder(pid).held_elsewhere())
            except OSError:
                running = True
            running = running or (pid == os.getpid() and self._indoubt_running()) or (
                value.get("locked") is False and pid != os.getpid())   # No lock to tell: kept until INDOUBT_KEEP.
            if (not running and slot_filled) or now - value["t"] >= team_signins.INDOUBT_KEEP:
                del entry["indoubt"][key]

    def _vaults(self):
        found = {}
        for slot, vault in (("refresh", self._stored.vault), ("access", self._shared.vault),
                            ("grant", self._grants.vault)):
            if vault is not None and hasattr(vault, "settle"):
                found.setdefault(id(vault.unsettled), (slot, vault))
        return list(found.values())

    def _indoubt_running(self):
        return any(vault.settle() for _slot, vault in self._vaults()) or team_token_store.mutations_running()

    def _fence_stores(self):
        """Before the team lock is released: wait (``FENCE_CAP`` in all; not at all once closing, so quit and an add-on
        reload stall no longer than before) for this process's store writes and deletes that timed out after they
        started. One still running is recorded in doubt with what it was (slot, operation, sign-in, fingerprint, taken
        when it started), held by this process's in-doubt OS lock until it returns, and the store is used no more by
        this process (``team_token_store.STALLED``). Never runs holding ``_lock``."""
        vaults = self._vaults()
        if not any(vault.unsettled for _slot, vault in vaults):
            return
        deadline = time.monotonic() + (0.0 if self._closed else team_signins.FENCE_CAP)
        for _slot, vault in vaults:
            for item in vault.settle():
                item[0].wait(max(0.0, deadline - time.monotonic()))
        running = [(slot, item) for slot, vault in vaults for item in vault.settle()]
        if not running:
            return
        holder, locked = self._indoubt_holder(os.getpid()), False
        with contextlib.suppress(OSError):
            if holder is not None:
                locked = holder.take() is not False
        team_token_store.stall(Text(STORE_SILENT))   # Every later call of this process would queue behind it.
        now = self._clock()

        def record(entry):
            for number, (slot, (_done, operation, context)) in enumerate(running):
                entry["indoubt"]["%d-%d-%d" % (os.getpid(), int(now), number)] = {
                    "slot": slot, "op": operation, "t": now, "pid": os.getpid(),
                    "sid": context.get("sid", ""), "fp": context.get("fp", ""), "locked": locked}
            return None, True
        with contextlib.suppress(RecordError):   # The OS lock alone still tells the others (``_indoubt_live``).
            self._record.transact(record)
        events = [item[0] for _slot, item in running]

        def release():
            for event in events:
                event.wait()
            if holder is not None:
                with contextlib.suppress(OSError):
                    holder.release()
        threading.Thread(target=release, daemon=True, name="AngeloStoreInDoubt").start()
