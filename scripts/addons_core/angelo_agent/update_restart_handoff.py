# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Committed native updater handoff, shared by macOS and Windows.

The restart module retains the sole installer record and the save/UI callbacks.
Functions accepting ``restart`` borrow that exact module, never copy its record,
create another owner, or authorize install from Python. Its stable delegates keep
native confirmation and timer/handler identities unchanged. Installer argv,
payload validation and platform scripts remain in update_install and its helpers.
"""

import os
import secrets
import time
import traceback
from pathlib import Path

from . import update_restart_phase as phases
from .ui_text import n_

CHANGED_BODY = n_("Something changed after the save (an edit, an asset catalog, or a file being opened), so Angelo did "
                  "not restart. Restart when you are ready.")


DAEMON_STOP_BUDGET_S = 2.0

def _daemon_blocking():
    try:
        from . import external_background_daemon, update_ui
        return external_background_daemon.daemon_blocking_update(update_ui.directory())
    except Exception: return True   # Fail closed if state directory or endpoint probe raises.

def _offer_authorized(restart, offer, ready, expected_version=None, expected_fingerprint=None, had_ui_offer=False):
    live = restart._ready_module()
    if not (hasattr(live, "automatic") and hasattr(live, "_ready")): return True   # Minimal unit-test stub.
    from . import update_ui
    ui_offer = update_ui.offer
    if (had_ui_offer and ui_offer != offer) or not update_ui.offer_authorizes(offer, ready=ready): return False
    chosen = live.target(offer)
    ver = expected_version or chosen.release.version
    if chosen.release.version != ver or live.is_pending_reboot(ver) or live.automatic(chosen): return False
    latest = live._offers.get(ver)
    if latest is not None:
        lc = live.target(latest)
        if lc.release.version != ver or live.automatic(lc) or not live.ready_matches_offer(ready, lc): return False
    if not live.ready_matches_offer(ready, chosen): return False
    cur = live._ready.get(ver)
    fp = expected_fingerprint if expected_fingerprint is not None else ready.fingerprint
    return cur is not None and cur.version == ver and cur.fingerprint == fp

def _begin_blocked(restart, offer, ready, host):
    live = restart._ready_module()
    from . import update_ui
    chosen = live.target(offer)
    ver = chosen.release.version
    if update_ui.policy_blocks() or live.automatic(chosen) or live.is_pending_reboot(ver):
        live.forget(ver)
        if not live.is_pending_reboot(ver): update_ui.show_notice(offer)
        return True
    if not update_ui.offer_authorizes(offer, chosen=chosen, ready=ready):
        if host is not None: host.close("superseded")
        return True
    if not live.ready_matches_offer(ready, chosen):
        live.forget(ver); live.consider(offer, manual=True); host.redraw()
        return True
    if restart.work_guard.reasons():
        host.redraw()   # The button is disabled already; the reason is on the card.
        return True
    return False

def _continue_begin(restart, offer, ready, host, *, recheck=False, had_ui_offer=False):
    if recheck and (_begin_blocked(restart, offer, ready, host)
                    or not _offer_authorized(restart, offer, ready, had_ui_offer=had_ui_offer)):
        return
    live = restart._ready_module()
    chosen = live.target(offer)
    if restart._other_instances(ready):
        restart._notice(restart.OTHER_TITLE, restart.OTHER_BODY)   # Its files would be replaced under it.
        return
    if not live.preparer().still_valid(ready):
        live.forget(chosen.release.version)
        if hasattr(live, "refresh_support") and live.refresh_support():
            from . import update_ui; update_ui.show_notice(offer)
        else: live.consider(offer, manual=True)
        host.redraw(); return
    if not ask_to_save(restart, offer, ready, host):
        restart._launch_settled(offer, ready, saved=False)

def begin_restart(restart, offer, ready, host, *, wait_seconds=DAEMON_STOP_BUDGET_S):
    """Run ``update_restart.begin``; if a warm CLI daemon endpoint exists, stop it off the main thread first."""
    if _begin_blocked(restart, offer, ready, host): return
    live = restart._ready_module()
    from . import external_background_daemon, update_ui
    had_ui_offer = update_ui.offer is not None
    try:
        state_dir = update_ui.directory()
        ep_state = (external_background_daemon.daemon_endpoint_state(
            external_background_daemon.endpoint_path_for(state_dir)) if state_dir else "absent")
        has_tracked = bool(state_dir and external_background_daemon.live_tracked_pids(state_dir))
    except Exception as error:
        print("Angelo update: daemon endpoint check failed (%s); refusing restart" % error)   # i18n: a log line
        restart._not_started(live.target(offer)); return
    if ep_state == "blocked":
        print("Angelo update: daemon endpoint is inaccessible; refusing restart")   # i18n: a log line
        restart._not_started(live.target(offer)); return
    if ep_state == "absent" and not has_tracked:
        _continue_begin(restart, offer, ready, host, had_ui_offer=had_ui_offer); return
    import threading
    expected_version, expected_fingerprint = live.target(offer).release.version, ready.fingerprint
    initial_stamp = restart._document_stamp()
    outcome, done, doc_replaced = {"status": "alive"}, threading.Event(), [False]
    started, budget = time.monotonic(), max(0.05, float(wait_seconds))
    def worker():
        try: outcome["status"] = external_background_daemon.daemon_stop_if_idle_status(state_dir, wait_seconds=budget)
        except Exception: outcome["status"] = "alive"
        finally: done.set()
    phase = phases.start(restart.bpy, "stop_daemon")
    def on_load_pre(*_args):
        doc_replaced[0] = True; phase.end()
    on_load_pre._bpy_persistent = True
    def poll():
        if not phase.live: return None
        if not done.is_set() and (time.monotonic() - started) < (budget + 0.5): return 0.05
        phase.end()
        if (doc_replaced[0] or restart._document_stamp() != initial_stamp
                or not _offer_authorized(restart, offer, ready, expected_version, expected_fingerprint, had_ui_offer)):
            return None
        current_ready = live._ready.get(expected_version)
        status = outcome["status"] if done.is_set() else "alive"
        if status == "busy":
            print("Angelo update: background CLI daemon is busy; deferring restart")   # i18n: a log line
            restart._notice(restart.SAVE_FAILED_TITLE, restart.update_card.WHY_WAIT["task"]); return None
        if status not in ("absent", "stale", "stopped"):
            print("Angelo update: background CLI daemon did not stop (%s); stop with 'angelo daemon stop'" % status)   # i18n: a log line
            restart._not_started(live.target(offer)); return None
        _continue_begin(restart, offer, current_ready, host, recheck=True, had_ui_offer=had_ui_offer)
        return None
    try:
        phases.add_handler(phase, "load_pre", on_load_pre)
        phase.timer(poll, 0.05, persistent=True)
        threading.Thread(target=worker, daemon=True, name="AngeloUpdateStopDaemon").start()
    except Exception:
        phase.end(); restart._not_started(live.target(offer))


def quit_native():
    import _bpy
    native = _bpy._angelo_jobs
    for name in ("_update_quit_protocol", "_update_quit_request", "_update_quit_revoke", "_update_quit_status", "_update_quit_catalog_generation"):
        if not callable(getattr(native, name, None)): raise RuntimeError("Committed updater quit is unavailable")
    protocol = native._update_quit_protocol()
    if type(protocol) is not int or protocol != 2: raise RuntimeError("Committed updater quit is unavailable")
    return native

def catalog_generation(native):
    value = native._update_quit_catalog_generation()
    if type(value) is not int or not 0 < value <= (1 << 64) - 1: raise RuntimeError("Catalog edit ownership is unavailable")
    return value

def document_stamp(data):
    return (data.filepath, bool(data.is_dirty), tuple((image.as_pointer(), bool(image.is_dirty)) for image in data.images))

def close_original(record):
    if record["original_closed"]: return True
    stream = record["process"].stdin
    if stream is None: return False
    try:
        stream.close(); record["original_closed"] = True; return True
    except Exception: return False


def stand_down(restart, record):
    """Revoke only this invocation. Unproved cleanup retains its exact owner."""
    if restart._installer is not record:
        return False
    record["stopping"] = True
    if record["drain_started"] is None:
        record["drain_started"] = time.monotonic()
    owner = record["owner"]
    native_closed = owner is None
    if owner is not None:
        try:
            native_closed = record["native"]._update_quit_revoke(owner) is True
        except Exception:
            native_closed = False
    channel_closed = restart._close_original(record) and native_closed
    process = record["process"]
    try:
        exited = process.poll() is not None
    except Exception:
        exited = False
    if not exited and not record["kill_attempted"]:
        record["kill_attempted"] = True
        try:
            process.kill()
        except Exception:
            pass  # The original process stays retained; this never certifies exit.
    if channel_closed and exited:
        return restart._release_installer(record)
    # We certify only this Popen leader, never an entire helper process tree.
    # Even an unproved surviving helper cannot install without the native frame.
    return False


def release_installer(restart, record):
    if restart._installer is not record:
        return False
    restart._detach_change_handlers()
    record["live"].set_restarting(None)
    restart._installer = None
    return True


def confirm_installer_quit(restart, invocation):
    """Fixed native handler preflight. No grant is written from Python."""
    record = restart._installer
    if (record is None or record["invocation"] != invocation or record["stopping"]
            or record["owner"] is None or not record["original_closed"] or record["changed"]):
        return False
    try:
        live = record["live"]
        real_live = hasattr(live, "automatic") and hasattr(live, "_ready")
        status = record["native"]._update_quit_status(record["owner"])
        return (type(status) is dict and type(status.get("schema")) is int and status["schema"] == 1
                and status.get("phase") == "PENDING" and status.get("channel_closed") is False
                and record["process"].poll() is None
                and restart.update_install.ready(record["ready"].work, invocation)
                and not restart.work_guard.reasons() and not restart._other_instances(record["ready"])
                and restart._document_stamp() == record["stamp"]
                and restart._catalog_generation(record["native"]) == record["catalog_generation"]
                and (not real_live or not _daemon_blocking())
                and live.preparer().still_valid(record["ready"])
                and (not real_live or _offer_authorized(
                    restart, record["offer"], record["ready"], record.get("expected_version"),
                    record.get("expected_fingerprint"), record.get("had_ui_offer", False))))
    except Exception:
        return False


def poll_installer(restart):
    record = restart._installer
    if record is None:
        return None
    try:
        if record["stopping"]:
            if restart._stand_down(record):
                return None
            # Bound automatic cleanup work; retain owner after expiry. A later
            # explicit launch may check again but cannot start a second helper.
            return 0.1 if time.monotonic() - record["drain_started"] < restart.DRAIN_TIMEOUT else None
        if record["process"].poll() is not None:
            raise RuntimeError("Installer exited before committed quit")
        if record["owner"] is not None:
            status = record["native"]._update_quit_status(record["owner"])
            if type(status) is not dict or status.get("phase") != "PENDING":
                raise RuntimeError("Updater quit was cancelled")
        elif restart.update_install.ready(record["ready"].work, record["invocation"]):
            live = record["live"]
            real_live = hasattr(live, "automatic") and hasattr(live, "_ready")
            if (record["changed"] or restart.work_guard.reasons() or restart._document_stamp() != record["stamp"]
                    or restart._catalog_generation(record["native"]) != record["catalog_generation"]
                    or (real_live and _daemon_blocking())
                    or not live.preparer().still_valid(record["ready"])
                    or (real_live and not _offer_authorized(
                        restart, record["offer"], record["ready"], record.get("expected_version"),
                        record.get("expected_fingerprint"), record.get("had_ui_offer", False)))):
                raise RuntimeError("Work or update state changed while preparing restart")
            stream = record["process"].stdin
            os.set_blocking(stream.fileno(), False)
            # The native request allocates its return capsule before posting the
            # delayed handler. No ordinary quit operator return authorizes install.
            record["owner"] = record["native"]._update_quit_request(stream.fileno(), record["invocation"],
                                                                      record["catalog_generation"])
            if record["owner"] is None or not restart._close_original(record):
                raise RuntimeError("Updater channel ownership failed")
        if time.monotonic() - record["started"] > restart.READY_TIMEOUT:
            raise RuntimeError("Updater quit timed out")
        return 0.1
    except Exception:
        restart._stand_down(record)
        try:
            restart._not_started(record["live"].target(record["offer"]))
        except Exception:
            pass  # A UI failure cannot release or authorize the retained installer.
        if restart._installer is record and time.monotonic() - record["drain_started"] < restart.DRAIN_TIMEOUT:
            return 0.1
        return None


SETTLE_S = 5.0        # How long the document may take to read as settled before the restart gives up.
SETTLE_PASS_S = 0.1   # Between two reads: many of Blender's event-loop passes, so a notifier is handled between them.
CHANGE_KINDS = ("depsgraph_update_post", "load_pre", "save_pre", "undo_pre", "redo_pre")   # restart._change_handlers


def _catalogs_generation(restart):
    """The asset catalogs' edit generation (C), or None on a build that cannot tell (``launch`` then refuses)."""
    try:
        return restart._catalog_generation(restart._quit_native())
    except Exception:
        return None


def _follows(decision, seen, now, saved):
    """Whether ``now`` is still the document the person decided on: the same file and images and, after a save,
    only the save marking them saved (never modified again once read saved: ``seen``); otherwise exactly as decided."""
    if now[0] != decision[0] or [pointer for pointer, _ in now[2]] != [pointer for pointer, _ in decision[2]]:
        return False
    if not saved:
        return now == decision
    return (not now[1] or seen[1]) and all(not dirty or was for (_p, dirty), (_q, was) in zip(now[2], seen[2]))


def launch_when_settled(restart, offer, ready, saved):
    """The one way into ``launch``: the hand-over's document stamp is recorded only once the document reads the same
    across Blender's event-loop passes and, after a save (``saved``), reads as saved, file and images.

    ``bpy.data.is_dirty`` reads True until Blender handles the save's notifier, after the save call; a stamp taken
    before then no longer matches at the installer's readiness, which stands the update down (the Windows end-to-end
    update 1.0.11 -> 2.0.0, 2026-11-18). Past ``SETTLE_S`` the restart stops: after a save with the save notice (the
    file changed again, so that work is not saved), otherwise with the not-started notice.

    The person's decision is kept from the moment they made it (the maintainer's audit of 2.0.1, P1: an undoable edit
    landing while a clean file or Don't Save settled became the stamp the installer kept, so it was treated as
    accepted): its stamp, the catalogs' generation and every edit event (``_change_handlers``: an undo step, a
    depsgraph update, a load, a save) since. Only the expected save's marking may settle (its catalog write included:
    after a save, catalogs count as edited only when they read unsaved again); any other change stops the hand-over
    at once (``changed_while_settling``).

    The wait is one phase (``update_restart_phase``, the maintainer's final audit of 2.2.0, P1-13): its edit
    listeners and its timer go together when it ends, however it ends: its outcome, an error in ``settled`` (the
    not-started notice), a newer decision, or the add-on's unregister."""
    from . import update_ui
    had_ui_offer = update_ui.offer is not None
    expected_version = getattr(ready, "version", None)
    expected_fingerprint = getattr(ready, "fingerprint", None)
    began, previous = time.monotonic(), []
    decision, generation, edits = restart._document_stamp(), _catalogs_generation(restart), []
    seen = [decision]
    phase = phases.start(restart.bpy, "settle")

    def noting(kind):
        def edited(*_args):
            edits.append(kind)
        # Persistent (the decorator's mark, set directly as for a stand-in bpy), as the timer below: a File > Open
        # while this settles is an edit the wait must see, and Blender drops the others at that load (handlers audit
        # r2 SHOULD 1: the settle then ended with no word, the update card never back).
        edited._bpy_persistent = True
        return edited
    end = phase.end

    def settled():
        if not phase.live:   # Ended elsewhere (a newer decision, the add-on's unregister): nothing to hand over.
            return None
        try:
            return settle_step()
        except Exception:
            traceback.print_exc()
            end()
            restart._not_started(restart._ready_module().target(offer))
            return None

    def settle_step():
        stamp = restart._document_stamp()
        now_generation = _catalogs_generation(restart)
        # The save writes the catalogs (each catalog write or load advances the generation, C's CatalogEditScope):
        # after a save only catalogs unsaved again are an edit; otherwise any advance is.
        catalogs_edited = now_generation != generation and (not saved or restart._catalogs_unsaved())
        if edits or catalogs_edited or not _follows(decision, seen[0], stamp, saved):
            end()
            print("Angelo update: the document changed after the restart was decided (events %s, catalogs %s -> %s, "
                  "stamp %s -> %s); not handed over" % (sorted(set(edits)), generation, now_generation, decision,
                                                         stamp))   # i18n: a log line
            changed_while_settling(restart, offer, ready, saved)
            return None
        seen[0] = stamp
        marked = not saved or (not stamp[1] and not any(dirty for _pointer, dirty in stamp[2]))
        if marked and previous and previous[0] == stamp:
            end()
            if _daemon_blocking():
                print("Angelo update: background CLI daemon is active; refusing hand-over")   # i18n: a log line
                restart._not_started(restart._ready_module().target(offer)); return None
            if not _offer_authorized(restart, offer, ready, expected_version, expected_fingerprint, had_ui_offer): return None
            restart.launch(offer, ready); return None
        if time.monotonic() - began > SETTLE_S:
            end()
            if saved:
                restart._notice(restart.SAVE_FAILED_TITLE, restart.SAVE_FAILED_BODY)
            else:
                restart._not_started(restart._ready_module().target(offer))
            return None
        previous[:] = [stamp] if marked else []
        return SETTLE_PASS_S
    try:
        for kind in CHANGE_KINDS:
            phases.add_handler(phase, kind, noting(kind))
        phase.timer(settled, SETTLE_PASS_S, persistent=True)
    except Exception:   # Never half a wait: what was registered goes, and the person hears the update did not start.
        traceback.print_exc()
        end()
        restart._not_started(restart._ready_module().target(offer))


def changed_while_settling(restart, offer, ready, saved):
    """The document changed after the person's decision: never handed over. After a save, a notice that something
    changed after it (an edit, an asset catalog, or a file opened or only attempted: the save itself succeeded,
    handlers audit r3-r6); otherwise the person is asked again: the save card for what is unsaved, else the update
    card."""
    if saved:
        restart._notice(restart.SAVE_FAILED_TITLE, CHANGED_BODY)
        return
    if not ask_to_save(restart, offer, ready):
        from . import update_ui
        update_ui.show_notice(offer)   # The update stays ready; its card comes back.


def ask_to_save(restart, offer, ready, host=None):
    """The save card when the file, an image or an asset catalog has unsaved changes (``begin``'s question); False
    when there is nothing to ask about. ``host``: the update card's, which the save card replaces."""
    data = restart.bpy.data
    images, catalogs = restart._dirty_images(), restart._catalogs_unsaved()
    if not (data.is_dirty or images or catalogs):
        return False
    if host is not None:
        host.close("save")
    elif restart.card_host.is_active("update"):
        restart.card_host.close("save")
    restart.card_host.request(restart.SaveCard(
        Path(data.filepath).name, len(images), lambda choice: restart._after_prompt(choice, offer, ready),
        catalogs=catalogs, file_changed=data.is_dirty or bool(images)))
    return True


def launch(restart, offer, ready):
    """Start one revocable helper; only committed native exit grants installation."""
    if restart._installer is not None:
        restart._stand_down(restart._installer)
        return
    live = restart._ready_module()
    if restart.work_guard.reasons():
        return
    real_live = hasattr(live, "automatic") and hasattr(live, "_ready")
    had_ui_offer = False
    if real_live:
        from . import update_ui
        had_ui_offer = update_ui.offer is not None
        if _daemon_blocking(): restart._not_started(live.target(offer)); return
        if not live.preparer().still_valid(ready):
            live.forget(live.target(offer).release.version)
            if hasattr(live, "refresh_support") and live.refresh_support(): update_ui.show_notice(offer)
            else: restart._not_started(live.target(offer))
            return
        if not _offer_authorized(restart, offer, ready, getattr(ready, "version", None), getattr(ready, "fingerprint", None), had_ui_offer): return
    record = None
    try:
        native = restart._quit_native()  # Older native builds cannot use an unsafe fallback.
        invocation = secrets.token_hex(16)
        install_root, mac, windows = ready.install_root, ready.family == "macos", ready.family == "windows"
        kept, note, note_text = (restart.update_card.linux_recovery(install_root, ready.version)
                                 if ready.family == "linux" else ("", "", ""))
        if kept:   # Recorded where the installer never writes: cleanup finds them by this, never by their text.
            restart.update_flow.record_recovery(ready.work, install_root, restart.app_version.current(), kept, note,
                                                note_text)
        request = restart.update_install.Request(
            family=ready.family, work=Path(ready.work), pid=os.getpid(), version=ready.version,
            executable=restart._executable(ready), open_file=restart.bpy.data.filepath, app=install_root if mac else "",
            new="" if windows else ready.payload, msi=ready.payload if windows else "", root="" if mac else install_root,
            launcher=restart._launcher(ready), program=restart._program(ready), kept=kept, note=note,
            note_text=note_text, requirement=restart._requirement(ready) if mac else "",
            sha256=ready.fingerprint if windows else "", gatekeeper=mac and ready.gatekeeper == "1",
            invocation=invocation)
        record = dict(process=None, native=native, owner=None, invocation=invocation, live=live, ready=ready,
                      offer=offer, expected_version=getattr(ready, "version", None),
                      expected_fingerprint=getattr(ready, "fingerprint", None), had_ui_offer=had_ui_offer,
                      stamp=restart._document_stamp(), catalog_generation=restart._catalog_generation(native),
                      changed=False, original_closed=False,
                      stopping=False, drain_started=None, kill_attempted=False, started=time.monotonic())
        for handlers in restart._change_handlers():
            if not phases.holds(handlers, restart._installer_document_changed):   # Identity: no __eq__ runs.
                handlers.append(restart._installer_document_changed)
        process = restart.update_install.start(request)
        record["process"] = process
        restart._installer = record  # Retain exact Popen before any timer/card callback can fail.
        live.set_restarting(ready.version)
        # Persistent: a File > Open while the installer runs must not drop the poll that ends the restart.
        restart.bpy.app.timers.register(restart._poll_installer, first_interval=0.1, persistent=True)
        if not restart.card_host.is_active("update"):
            restart.card_host.request(restart.update_card.UpdateCard(offer, restart.app_version.current(), restart._decide, live=live))
    except Exception:
        if restart._installer is record and record is not None:
            restart._stand_down(record)
        elif restart._installer is None:
            restart._detach_change_handlers()
        restart._not_started(live.target(offer))
