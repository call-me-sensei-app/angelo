# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A hidden staging folder whose clean-up a quit cut short goes at the next start (2.2.0 audit P2, abandon race).

A Bake Maps set abandoned while a writer still writes hands its staging to a clean-up thread
(``bake_maps_lifecycle.abandon``), which discards it once the writer ends. The job's record ends at once and
``JobManager._end`` drops ``detail["staging"]``, so a quit before the writer ended left the hidden ``.angelo-job-<id>``
folder with no owner, and nothing reconciled it at the next start. Now ``_end`` keeps the path the record already
held, with the process that owns the clean-up (``note``). The next start (``job_ui._reconcile``, once the queue has
loaded) removes it off the main thread (``start``):
* only a folder of that exact name carrying this job's marker (``job_outputs.discard_path``);
* never while the owning process still runs (another Angelo sharing the state folder, or this one when the add-on
  registered again). It is tried again at a later start instead.
A folder a record keeps on purpose (a render's finished frames, a failed publication's maps: ``detail["staging"]``)
never carries this key, so it is never swept. Nothing new is learned to tell ownership: the record already held the
path (``JobManager._start``); it is only no longer dropped while a clean-up owns the folder.
"""

import os
import threading
from pathlib import Path

KEY = "discard_staging"   # Local only: never in a model-facing view (job_store.context_entry picks its keys).


def note(record, runner):
    """In ``JobManager._end``: the staging a clean-up thread took from ``runner`` (``handed_over``), kept on the
    record with this process's id until a later start sees it gone."""
    path = getattr(runner, "handed_over", None)
    if isinstance(path, str) and path:
        record["detail"][KEY] = {"path": path, "pid": os.getpid()}


def start(store, *, alive=None, run=None):
    """At startup, on the main thread: forget the entries whose folder is gone (their clean-up ran) and remove the
    others' folders on a thread of their own. An entry stays on its record until a start finds its folder gone, so a
    removal a quit cut short, or one whose owner still ran, is tried again. Returns the thread (None: nothing due)."""
    alive = _alive if alive is None else alive
    due = []
    for record in store.records.values():
        held = record["detail"].get(KEY)
        if held is None:
            continue
        if not isinstance(held, dict) or not isinstance(held.get("path"), str) or type(held.get("pid")) is not int:
            record["detail"].pop(KEY, None)   # Not one this module wrote: nothing to tell ownership by.
            continue
        if alive(held["pid"]):
            continue   # Its clean-up may still wait on a writer in that process: never removed under it.
        state = _folder_state(held["path"])
        if state is False:
            record["detail"].pop(KEY, None)
        elif state is True:
            due.append((Path(held["path"]), record["id"]))
    if not due:
        return None
    if run is not None:   # A test runs it in place.
        run(_sweep, due)
        return None
    sweeper = threading.Thread(target=_sweep, args=(due,), name="angelo-staging-sweep", daemon=True)
    try:
        sweeper.start()
    except RuntimeError:   # No thread now: the entries stay, and a later start tries again.
        return None
    return sweeper


def _sweep(due):
    from .job_outputs import discard_path
    for path, identity in due:
        try:
            discard_path(path, identity)   # Only a folder of this name holding this job's marker.
        except Exception as error:   # noqa: BLE001 - never lose the rest to one folder; it is tried again later.
            print("Angelo: removing a job's leftover staging failed:", type(error).__name__, error)


def _folder_state(path):
    from .job_recovery_read import _folder_state as state
    return state(path)


def _alive(pid):
    """Whether process ``pid`` runs. Never a signal-0 kill (on Windows it reaches a console process group): the
    engine link's check, as ``crash_resume._alive``. Can't tell: alive, so nothing is removed under a writer."""
    if pid <= 0:
        return False
    from . import engine_link_protocol
    try:
        return engine_link_protocol.process_alive(pid)
    except OSError:
        return True
