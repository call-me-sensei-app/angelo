# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The update's background preparation inside Blender, and what the update card reads about it.

``update_ui`` finds an update; ``consider`` decides whether Angelo can install
it itself (the feed allows it, this install can replace itself, earlier
attempts did not fail twice, and for a newer release line the person said yes:
``accept``) and, if so, starts one worker thread that runs
``update_flow.Preparer.prepare``: the download, then unpacking and verification.
The persistent ``tick`` collects the result on the main thread, shows the
"ready" card (unless the person chose Later or Skip for that version), retries
a download that failed for a passing reason, and throttles a download while an
agent turn runs. The card and the status bar read ``phase``, ``progress`` and
``wait_reason``, which never touch a file or the network.

Restarting is ``update_restart``. The preparation and restart modules are
imported only once an update is offered, so a launch without one loads none of
them. Contract: doc/angelo/updates_and_reports.rst, "Installing updates".
"""

import os
import sys
import threading
import time
import traceback
from dataclasses import replace
from pathlib import Path

import bpy

from . import app_version, card_host, update_feed, update_state, work_guard

AGENT_RATE = 2 * 1024 * 1024        # Bytes a second while an agent turn runs: the agent keeps the connection.
RETRY_AFTER = (900, 3600, 4 * 3600)  # A download that failed for a passing reason is tried again after these.
INSTALL_ATTEMPTS = 2                 # Failed installations of one version before it is offered as a download.

_lock = threading.Lock()
_job = None          # {"version", "phase", "done", "total", "result", "cancel", "thread"} of the running worker
_ready = {}          # version -> update_flow.Ready
_failed = {}         # version -> (code, transient, when, attempts)
_offers = {}         # version -> the Offer being prepared (to show its card when it is ready)
_agent_busy = False
_wait = ""           # The current work_guard reason (refreshed by tick, read by the card).
_results_handled = False
_restarting = None   # The version a restart is installing.
_support_reason = None             # "" when this install can replace itself (``_support``); None: not asked yet.
_install_failures = ("", 0)        # (version, failed installations in a row), from ``updates.json``.
_accepted_line = ""                # The newer release line the person chose to move to, from ``updates.json``.
_accepted_line_unsaved = ""        # Session-only acceptance kept only when writing ``updates.json`` failed.
_accepted_line_unsaved_rev = -1    # Persisted decision_revision when _accepted_line_unsaved was recorded.
_unsaved_stay = None               # (line, recommended, offer) when persisting Stay failed (retried opportunistically).
_unsaved_skips = {}                # version -> offer when persisting ordinary Skip failed.


def directory():
    """``<cache>/updates``, or None when Blender reports no absolute cache or temporary folder (no updates then)."""
    for folder in (getattr(bpy.app, "cachedir", ""), bpy.app.tempdir):
        if folder and os.path.isabs(folder):
            # Normal once, here: cleanup compares recorded paths as strings (update_flow._clean), so an XDG cache
            # path with a ``..`` part would otherwise never match and leak every update's previous app.
            updates = Path(os.path.normpath(os.path.join(folder, "updates")))
            from . import fixed_folders   # Blender's own: a fixed folder, registered at startup (once per path).
            return fixed_folders.register(updates)
    return None


def upgrade_code():
    try:
        import angelo_identity
        return angelo_identity.data()["windows"]["msi_upgrade_code"]
    except (ImportError, KeyError, TypeError): return ""

def _flow():
    from . import update_flow
    return update_flow

def _restart_module():
    from . import update_restart
    return update_restart

def background_allowed():
    from . import update_ui
    return update_ui.automatic_allowed()

def preparer():
    """This install's ``Preparer``, or None when there is nowhere to keep updates."""
    root = directory()
    if root is None: return None
    return _flow().Preparer(root, app_version.current(), update_feed.platform_key(), bpy.app.binary_path, upgrade_code())


def _support():
    """Whether this install can replace itself, asked once per session (it reads the disk or Windows Installer)."""
    global _support_reason
    if _support_reason is None:
        instance = preparer()
        reason = instance.support()[0] if instance is not None else "location"
        if reason == "location" and sys.platform.startswith(("win", "linux")):
            reason = "location_windows" if sys.platform.startswith("win") else "location_linux"
        _support_reason = reason
    return _support_reason

def refresh_support():
    global _support_reason
    _support_reason = None
    return _support()

def _stayed_in(state, offer):
    from . import update_check
    return bool(state.skipped_line) and update_check._stayed(state, offer)

def sync_unsaved(state):
    global _accepted_line, _accepted_line_unsaved, _accepted_line_unsaved_rev
    if not _accepted_line_unsaved: return
    stayed, unsaved = update_feed.line_key(state.skipped_line), update_feed.line_key(_accepted_line_unsaved)
    if state.accepted_line or state.decision_revision != _accepted_line_unsaved_rev or (stayed and unsaved and unsaved <= stayed):
        if _accepted_line == _accepted_line_unsaved: _accepted_line = state.accepted_line
        _accepted_line_unsaved, _accepted_line_unsaved_rev = "", -1

def record_unsaved_skip(selected):
    global _accepted_line, _accepted_line_unsaved, _accepted_line_unsaved_rev, _unsaved_stay
    if selected.critical: return
    if selected.choice:
        line = update_feed.line_of(selected.release.version)
        lk, sk = update_feed.line_key(line), (_unsaved_stay and update_feed.line_key(_unsaved_stay[0]))
        if lk and (not sk or lk > sk): _unsaved_stay = (line, bool(selected.release.recommended), selected)
        elif _unsaved_stay is not None:
            _unsaved_stay = (_unsaved_stay[0], _unsaved_stay[1] or bool(selected.release.recommended), selected)
        _accepted_line, _accepted_line_unsaved, _accepted_line_unsaved_rev = "", "", -1
    else: _unsaved_skips[selected.release.version] = selected

def flush_unsaved_decisions(instance=None):
    global _unsaved_stay
    if _unsaved_stay is None and not _unsaved_skips: return
    if instance is None:
        from . import update_ui; instance = update_ui.checker()
    if _unsaved_stay is not None and instance.skip(_unsaved_stay[2]): _unsaved_stay = None
    for ver, off in list(_unsaved_skips.items()):
        if instance.skip(off): _unsaved_skips.pop(ver, None)

def session_declined(offer):
    if offer is None or offer.critical: return False
    if offer.choice:
        if _unsaved_stay is None: return False
        lk, sk = update_feed.line_key(update_feed.line_of(offer.release.version)), update_feed.line_key(_unsaved_stay[0])
        return bool(lk and sk and lk <= sk) and (_unsaved_stay[1] or not offer.release.recommended)
    return offer.release.version in _unsaved_skips

def _effective_accepted(state, offer=None):
    sync_unsaved(state)
    if _unsaved_stay is not None:
        ak, sk = update_feed.line_key(state.accepted_line), update_feed.line_key(_unsaved_stay[0])
        if ak and sk and ak <= sk: return ""
    if offer is not None and session_declined(offer): return ""
    if state.accepted_line: return state.accepted_line
    return _accepted_line_unsaved if _accepted_line_unsaved and (offer is None or not _stayed_in(state, offer)) else ""

def _load_install_failures():
    global _install_failures, _accepted_line
    try: state = update_state.load_strict(_state_directory())
    except update_state.StateReadError: _accepted_line = ""; return
    _install_failures = (state.install_failed_version, state.install_failures)
    _accepted_line = _effective_accepted(state)   # Keeps a session-only yes only when save genuinely failed.

def automatic(offer, state=None):
    """'' when Angelo can install ``offer`` itself, else the reason (cached unless a fresh ``state`` is supplied)."""
    if (offer is None or offer.download is None or not offer.release.automatic_install
            or not update_feed.installable(offer.download.url)):
        return "manual"
    version = offer.release.version
    failures = (state.install_failed_version, state.install_failures) if state is not None else _install_failures
    if failures[0] == version and failures[1] >= INSTALL_ATTEMPTS: return "failed"
    failure = _failed.get(version)
    if failure is not None and not failure[1]: return "failed"
    if _support_reason: return _support_reason
    accepted = _effective_accepted(state, offer) if state is not None else _accepted_line
    stayed = offer.choice and ((state is not None and _stayed_in(state, offer)) or session_declined(offer))
    if not stayed and (not offer.choice or update_feed.line_of(version) == accepted): return ""
    from . import update_ui
    return "manual" if update_ui.explicit_offline() else "choice"   # In offline mode the person is sent to the download.

def _state_directory():
    from . import update_ui
    return update_ui.directory()

def _handle_results_once():
    global _results_handled
    if _results_handled: return
    _results_handled = True
    instance = preparer()
    if instance is not None:
        try: _restart_module().handle_results(instance, _state_directory())
        except Exception: traceback.print_exc()

def _supersede(version):
    global _job
    newer, dropped = app_version.parse(version), False
    for table in (_failed, _offers, _ready):
        for old in [v for v in table if app_version.parse(v) < newer]:
            table.pop(old, None); dropped = True
    with _lock:
        job = _job
        if job is not None and app_version.parse(job["version"]) < newer:
            job["cancel"].set(); _job = None; dropped = True
    if dropped:
        from . import update_restart_phase; update_restart_phase.end_live()

_pending_reboot = set()   # Versions installed with reboot=required that have not yet booted after restart.

def mark_pending_reboot(version): _pending_reboot.add(version); _ready.pop(version, None)
def clear_pending_reboot(version): _pending_reboot.discard(version)
def is_pending_reboot(version): return version in _pending_reboot

def pending_reboot_for(offer):
    _handle_results_once(); _load_install_failures()
    return offer is not None and target(offer).release.version in _pending_reboot


def ready_matches_offer(ready, chosen):
    """Whether ``ready`` matches the exact version and feed payload digest authorized by ``chosen``."""
    if ready is None or chosen is None or ready.version != chosen.release.version or chosen.download is None:
        return False
    digest = chosen.download.sha256
    if ready.family == "windows":
        return bool(digest) and ready.fingerprint == digest
    return bool(digest) and bool(ready.download_sha256) and ready.download_sha256 == digest


def clear_for_current():
    """Feed now reports this version is current: cancel any pending restart, download, or staged ready entry."""
    global _job
    from . import update_restart_phase
    update_restart_phase.end_live()
    for table in (_ready, _offers):
        table.clear()
    with _lock:
        if _job is not None:
            _job["cancel"].set()
            _job = None


def consider(offer, manual=False):
    """Start preparing ``offer`` when Angelo can install it itself; True when it will (the card follows it).

    ``manual``: the person asked (Check for Updates…); otherwise only when automatic checks are allowed.
    """
    global _job
    _handle_results_once()
    _support()
    _load_install_failures()
    chosen = target(offer)
    version = chosen.release.version
    if offer.own_skipped and chosen is offer:
        return False   # The person skipped this update; the newer line beside it still shows.
    if chosen is offer:
        _supersede(version)
    if version in _pending_reboot:
        return False
    from . import update_ui
    flush_unsaved_decisions()
    try: state = update_state.load_strict(_state_directory())
    except update_state.StateReadError: return False
    if (automatic(chosen, state=state) or (not chosen.choice and (state.skipped(version, chosen.critical) or session_declined(chosen)))
            or ((state.envelope or state.last_sequence > 0) and not update_ui._persisted_offer_authorizes(chosen))):
        forget(version); _offers.pop(version, None)
        with _lock:
            if _job is not None and _job["version"] == version:
                _job["cancel"].set(); _job = None
        return False
    if version in _ready and not ready_matches_offer(_ready[version], chosen):
        forget(version)   # Same-version respin: discard the superseded payload and re-prepare.
    with _lock:
        if _job is not None and _job["version"] == version and _job.get("sha256") != chosen.download.sha256:
            _job["cancel"].set()
            _job = None
    _offers[version] = offer
    if not manual and not background_allowed():
        return version in _ready
    if version in _ready or (_job is not None and _job["version"] == version):
        return True
    failure = _failed.get(version)
    if failure is not None and not manual and time.time() < failure[2] + RETRY_AFTER[min(failure[3], 3) - 1]:
        return True   # A passing failure: tick tries again after the backoff.
    _start(chosen)
    return True


def target(offer):
    """Which side of ``offer`` Angelo prepares: the newer line once the person said yes and it can be installed;
    otherwise the update of their own line, which comes back by itself if the newer line can't be prepared."""
    later = offer.later
    if later is None or update_feed.line_of(later.release.version) != _accepted_line or automatic(later):
        return offer
    return later


def accept(offer, whole=None):
    global _accepted_line, _accepted_line_unsaved, _accepted_line_unsaved_rev, _unsaved_stay
    from . import update_ui
    _support()
    selected = whole or offer
    outcome, rev = update_ui.offer_authorizes(selected, chosen=offer, allow_choice=True, persist_accept=True)
    if outcome == "stale": return False
    line = update_feed.line_of(offer.release.version)
    _unsaved_stay = None
    _accepted_line = line
    _accepted_line_unsaved, _accepted_line_unsaved_rev = (("", -1) if outcome == "saved" else (line, rev))
    consider(selected, manual=True)
    return True


def withdraw(offer):
    """The person stays off a newer line: nothing of it runs, comes back or stays on disk."""
    global _accepted_line, _accepted_line_unsaved, _accepted_line_unsaved_rev, _job
    from . import update_restart_phase
    update_restart_phase.end_live()
    _accepted_line, _accepted_line_unsaved, _accepted_line_unsaved_rev = "", "", -1
    version = offer.release.version
    for table in (_failed, _ready):
        table.pop(version, None)
    for held, whole in list(_offers.items()):
        if held == version:
            del _offers[held]
        elif whole.later is not None and whole.later.release.version == version:
            _offers[held] = replace(whole, later=None)
    with _lock:
        job = _job
        if job is not None and job["version"] == version:
            job["cancel"].set()
            _job = None
    instance = preparer()
    if instance is not None and not is_pending_reboot(version):
        def forget():   # Off the main thread: a stage is gigabytes. A worker still writing there removes it as it stops.
            instance.forget(version, unless=lambda: _wanted(version))
        threading.Thread(target=forget, name="angelo-update-forget", daemon=True).start()


def _wanted(version):
    job = _job
    return version in _ready or version in _pending_reboot or (job is not None and job["version"] == version)


def _start(offer):
    global _job
    if _job is not None and _job["thread"].is_alive():
        _job["cancel"].set()   # A newer version supersedes the one being prepared.
    flow, instance, cancel = _flow(), preparer(), threading.Event()
    job = {"version": offer.release.version, "sha256": offer.download.sha256, "phase": "downloading", "done": 0,
           "total": offer.download.size, "result": None, "cancel": cancel, "clean": not offer.choice}   # A yes can be taken back: the own update stays.

    def progress(done, total):
        with _lock:
            job["done"], job["total"] = done, total
            job["phase"] = "preparing" if done >= total else "downloading"

    def work():
        try:
            result = instance.prepare(offer.release, offer.download, cancel=cancel, progress=progress,
                                      limit=lambda: AGENT_RATE if _agent_busy else None)
        except flow.PrepareError as error:
            result = error
        except Exception as error:   # A worker must never end silently or take Blender down with it; retried later.
            result = flow.PrepareError("exception:" + type(error).__name__, transient=True)
        with _lock:
            job["result"] = result

    job["thread"] = threading.Thread(target=work, name="angelo-update-prepare", daemon=True)
    _job = job
    try:
        job["thread"].start()
    except RuntimeError as error:   # No thread to prepare on: a passing failure, collected and retried (``tick``).
        with _lock:
            job["result"] = flow.PrepareError("exception:" + type(error).__name__, transient=True)


def phase(offer):
    version = offer.release.version
    if _restarting == version: return "restarting"
    if version in _ready and not automatic(offer) and ready_matches_offer(_ready[version], offer): return "ready"
    with _lock:
        if _job is not None and _job["version"] == version and _job["result"] is None: return _job["phase"]
    return "notify"

def progress(offer):
    with _lock:
        if _job is not None and _job["version"] == offer.release.version: return _job["done"], _job["total"]
    return 0, 0

def unsupported_reason(offer): return automatic(offer) if phase(offer) == "notify" else ""
def wait_reason(): return _wait

def ready_for(offer):
    if offer is None: return False
    chosen = target(offer)
    return not automatic(chosen) and ready_matches_offer(_ready.get(chosen.release.version), chosen)

def restart(offer, host):
    from . import update_ui
    chosen = target(offer)
    ready = _ready.get(chosen.release.version)
    if not (ready_matches_offer(ready, chosen) and update_ui.offer_authorizes(offer, chosen=chosen, ready=ready)):
        if host is not None: host.close("superseded")
        return
    _restart_module().begin(offer, ready, host)

def set_restarting(version):
    global _restarting
    _restarting = version; card_host.refresh("update")

def forget(version):
    from . import update_restart_phase
    update_restart_phase.end_live(); _ready.pop(version, None)


def _collect():
    """Main thread: take a finished worker's result."""
    global _job
    with _lock:
        job = _job
        if job is None or job["result"] is None:
            return None
        _job = None
    version, result = job["version"], job["result"]
    if isinstance(result, _flow().Ready):
        try: state = update_state.load_strict(_state_directory())
        except update_state.StateReadError: return None
        sync_unsaved(state)
        current = _offers.get(version)
        chosen = current and target(current)
        if chosen is not None and (chosen.release.version != version or automatic(chosen, state=state)
                                   or not ready_matches_offer(result, chosen)):
            return None
        _ready[version] = result
        _failed.pop(version, None)
        instance = preparer()
        if instance is not None and job["clean"]:
            instance.clean_older(version)   # Never a newer version's folder.
        return version
    attempts = _failed.get(version, (None, None, 0, 0))[3] + 1
    _failed[version] = (result.code, result.transient, time.time(), attempts)
    print("Angelo update: %s could not be prepared (%s)" % (version, result.code))
    # The person still hears of the update: at once when it can't be prepared, or after three passing failures
    # (a network that reaches the feed but not the downloads); the download keeps being tried meanwhile.
    return version if (not result.transient or attempts >= len(RETRY_AFTER)) else None


def _show_card(version):
    from . import update_ui
    offer = _offers.get(version)
    if offer is None or card_host.is_active("update"):
        card_host.refresh("update"); return
    state = update_ui.checker().state()
    if state.skipped(version, offer.critical) or state.snoozed(version, time.time()): return
    update_ui.show_notice(offer)

def tick():
    """Called from ``update_ui.tick`` once a second while Angelo runs in a window."""
    global _agent_busy, _wait
    if not _results_handled:
        _handle_results_once(); _load_install_failures()
    flush_unsaved_decisions()
    reasons = work_guard.reasons() if (_job is not None or _ready) else []
    _agent_busy, wait = "agent" in reasons, (reasons[0] if reasons else "")
    if wait != _wait: _wait = wait; card_host.refresh("update")
    finished = _collect()
    if finished is not None:
        _show_card(finished); from . import update_ui; update_ui.redraw_status()
    elif _job is not None: card_host.refresh("update")
    if _failed and _job is None:
        from . import update_ui
        try: state = update_state.load_strict(_state_directory())
        except update_state.StateReadError: state = None
        for version, (code, transient, when, attempts) in (list(_failed.items()) if state is not None else ()):
            if not transient: continue
            offer = _offers.get(version)
            offer = offer and target(offer)
            if offer is None or offer.release.version != version: continue
            try:
                blocked = (bool(automatic(offer, state=state)) or (not offer.choice and (state.skipped(version, offer.critical) or session_declined(offer)))
                           or (bool(state.envelope or state.last_sequence > 0) and not update_ui._persisted_offer_authorizes(offer, raise_busy=True)))
            except (update_state.LockBusyError, update_state.StateReadError, PermissionError): continue
            if blocked: _failed.pop(version, None); _offers.pop(version, None); continue
            if time.time() >= when + RETRY_AFTER[min(attempts, 3) - 1] and background_allowed(): _start(offer); break

def register():
    global _job, _agent_busy, _wait, _results_handled, _restarting, _support_reason, _install_failures, _accepted_line, _accepted_line_unsaved, _accepted_line_unsaved_rev, _unsaved_stay
    _job, _agent_busy, _wait, _results_handled, _restarting = None, False, "", False, None
    _support_reason, _install_failures, _accepted_line, _accepted_line_unsaved, _accepted_line_unsaved_rev, _unsaved_stay = None, ("", 0), "", "", -1, None
    for table in (_ready, _failed, _offers, _pending_reboot, _unsaved_skips): table.clear()

def unregister():
    global _job
    with _lock: job, _job = _job, None
    if job is not None: job["cancel"].set()   # The partial download stays and resumes at the next launch.
    restart = sys.modules.get(__package__ + ".update_restart")   # Loaded only once an update was offered.
    if restart is not None: restart.unregister()   # A Save As watch or settle in progress ends cleanly.
