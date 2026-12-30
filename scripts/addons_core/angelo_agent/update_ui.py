# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The update check inside Blender: the worker, the schedule, the notice, the status-bar item and Help entries.

Logic lives in ``update_check`` (host-tested); this module is the Blender side. One daemon thread at a
time runs ``Checker.check``; its result is picked up by the persistent ``tick`` timer on the main thread,
which hands an update Angelo can install itself to ``update_ready`` (download and verification in the
background, then "Restart to Update"), shows the notice card (``update_card``) otherwise, keeps the
status-bar item, and starts the next check when it is due (at launch, then about daily). Drawing and menus
never read a file or touch the network: they read the module's last result.

Text is translated where it is shown (``ui_text``).
"""

import threading
import time
import traceback
from dataclasses import replace

import bpy
from bpy.types import Operator

from . import (app_version, card_host, live_windows, menu_sections, product_env, update_card, update_check,
               update_ready, updates_prefs)
from .team_errors import UNTRUSTED
from .update_restart_save_as import ANGELO_OT_restart_save_as
from .ui_text import iface_, n_

STARTUP_DELAY = 20.0           # Seconds after launch before the first check (keeps startup free).
DELAY_VARIABLE = "UPDATE_CHECK_DELAY"
_busy = None                   # The running worker thread.
_inbox = []                    # [(manual, Result)] filled by the worker, drained by tick on the main thread.
_lock = threading.Lock()
_check_generation = 0          # Advances on check start/finish so quit confirmation never uses a racing snapshot.
_offer_revision, _local_stay_rev = -1, -1   # Guards Accept against earlier/foreign Stay races.
_started = None                # monotonic time of register().
_launch_check_done = False
last = None                    # The latest update_check.Result (any kind); fixtures and menus read it.
offer = None                   # The current Offer the status bar shows (None: up to date, skipped or unknown).
declined = None                # The newer line (Offer) the person stays off: Preferences keeps it in sight.
last_manual_kind = ""

UP_TO_DATE_TITLE = n_("Angelo is up to date")
UP_TO_DATE_BODY = n_("You have Angelo {version}, the latest version.")
COULD_NOT_TITLE = n_("Could not check for updates")
OFFLINE_BODY = n_("Angelo could not reach the update server. Check your internet connection and try again.")
FAILED_BODY = n_("The update information could not be read or verified. Try again later.")
UNAVAILABLE_BODY = n_("Update checks are not available in this build of Angelo.")
DISABLED_TITLE = n_("Update checks are off")
DISABLED_BODY = n_("Your organization turned them off on this computer. Your IT team provides Angelo updates.")
OFFLINE_MODE_BODY = n_("Angelo was started in offline mode, so it does not check for updates.")
TRY_AGAIN, CLOSE = n_("Try again"), n_("Close", "Angelo")  # A dialog button, not a closed shape.
STATUS_ITEM = n_("Angelo {version} available")
STATUS_READY = n_("Restart to Update")


def directory():
    from .ui import state_directory
    return state_directory()

def explicit_offline():
    """Started with ``--offline-mode``. Blender's own "Allow Online Access" preference is not read: it is off by
    default and Angelo's own network features do not depend on it (updates_and_reports.rst)."""
    return bool(bpy.app.online_access_override and not bpy.app.online_access)

def checker(): return update_check.Checker(directory(), explicit_offline=explicit_offline())

def policy_blocks():
    """The organization turned update checks off (``DisableUpdateCheck``, an unusable ``UpdateFeedURL``)."""
    return update_check.disabled_reason(checker().policy, update_check.update_state.UpdateState(), True) == "policy"

def automatic_allowed():
    """Automatic checks (and so background downloads) are allowed: no policy against them, not in offline mode,
    and the person's Check Automatically is on. Reads the state file: call it off the draw path."""
    instance = checker()
    try: state = instance.strict_state()
    except update_check.update_state.StateReadError: return False
    return update_check.disabled_reason(instance.policy, state, False, explicit_offline()) == ""

def enabled():
    """Whether this session runs the check at all: a window session that is not an automation run."""
    from .app_notices import automation_off
    return not bpy.app.background and not automation_off()

def start_check(manual=False):
    """Run a check on a worker thread. At most one runs at a time; returns False when one already does."""
    global _busy, _check_generation
    with _lock:
        if _busy is not None and _busy.is_alive(): return False
    instance = checker()
    update_ready.flush_unsaved_decisions(instance)
    with _lock:
        if _busy is not None and _busy.is_alive(): return False
        try: initial_state = instance.strict_state()
        except update_check.update_state.StateReadError:
            _inbox.append((manual, update_check.Result(update_check.FAILED, detail="state_unreadable")))
            _check_generation += 1
            return True
        if hasattr(instance, "_initial_state"): instance._initial_state = initial_state
        update_ready.sync_unsaved(initial_state)
        _check_generation += 1

        def work():
            global _check_generation
            try:
                result = instance.check(manual=manual)
            except Exception as error:  # A worker must never end silently or take Blender down with it.
                result = update_check.Result(update_check.FAILED, detail="exception:" + type(error).__name__)
            with _lock:
                _inbox.append((manual, result))
                _check_generation += 1

        _busy = threading.Thread(target=work, name="angelo-update-check", daemon=True)
        try:
            _busy.start()
        except RuntimeError as error:   # No thread to check on (``thread_start``): a check that failed, as ``work``'s.
            _busy = None
            failed = update_check.Result(update_check.FAILED, detail="exception:" + type(error).__name__)
            _inbox.append((manual, failed))
            _check_generation += 1
    return True


def decide(choice, selected):
    """The notice's Later and Skip (and Download, which counts as Later)."""
    global declined, offer, _offer_revision, _local_stay_rev
    from . import update_restart_phase
    update_restart_phase.end_live()   # Any Later/Skip/Download cancels an in-flight restart wait immediately.
    instance, _local_stay_rev = checker(), -1
    if choice == "skip":
        saved = instance.skip(selected)
        if not saved: update_ready.record_unsaved_skip(selected)
        if selected.choice:
            update_ready.withdraw(selected); declined = selected
        if offer is not None and selected.choice and not offer.choice:
            offer = replace(offer, later=None); update_ready.consider(offer)
        elif not selected.critical: offer = None
        if saved and selected.choice and offer is None:
            _local_stay_rev = getattr(instance, "_last_saved_revision", -1)
    else: saved = instance.snooze(selected)
    _offer_revision = -1 if offer is None or not saved else getattr(instance, "_last_saved_revision", -1)
    _redraw_status()


def show_notice(selected):
    news = _line_news(selected)
    if news:
        checker().tell_line(news)
    from . import addon_compat_live   # Which of the person's add-ons are not yet known to work on it.
    visible = card_host.active_card()
    if visible is not None and visible.kind == "update":
        # The card on screen may be an earlier check's (a card a more important one displaced comes back from the
        # queue): the latest offer replaces it rather than waiting behind it, and the same offer is not queued to
        # show again after the person closes it (test_native_update_card_supersede).
        if getattr(visible, "offer", None) == selected:
            return
        card_host.close("superseded")
    card_host.request(update_card.UpdateCard(selected, app_version.current(), decide, live=update_ready,
                                             addons=addon_compat_live.summary_for))


def _line_news(selected):
    line = selected.newer_line
    return "%s%s" % (line.release.version, " recommended" if line.release.recommended else "") if line else ""
def _dismiss_obsolete_cards(current=None):
    if current is None:
        card_host.withdraw("update")
        if card_host.is_active("update"): card_host.close("superseded")
    else:
        card_host._queue[:] = [item for item in card_host._queue
                               if item[2].kind != "update" or getattr(item[2], "offer", None) == current]
        visible = card_host.active_card()
        if visible is not None and visible.kind == "update" and getattr(visible, "offer", None) != current:
            card_host.close("superseded")
    card_host.withdraw("update_save")
    if card_host.is_active("update_save"): card_host.close("superseded")


def has_pending_results():
    with _lock: return bool(_inbox) or (_busy is not None and _busy.is_alive())
def _auth_snapshot(state):
    return (state.last_sequence, state.envelope, state.install_failed_version, state.install_failures,
            state.accepted_line, state.skipped_line, state.skipped_version, state.skipped_recommended, state.decision_revision)

def _persisted_offer_authorizes(chosen, ready=None, *, allow_choice=False, raise_busy=False, persist_accept=False, gen_before=None):
    """Verify ``chosen`` (and ``ready``, when installing) against authoritative persisted state and signed feed;
    with ``persist_accept=True`` also persists Accept atomically inside the same state lock."""
    global _offer_revision, _local_stay_rev
    from . import update_feed
    stale, ustate = (("stale", -1) if persist_accept else False), update_check.update_state
    instance = checker()
    try: state = instance.strict_state()
    except ustate.StateReadError:
        if raise_busy: raise
        return stale
    if update_check.disabled_reason(instance.policy, state, True) == "policy": return stale
    if persist_accept and ((_offer_revision >= 0 and state.decision_revision != _offer_revision)
                           or (offer is not None and _offer_revision < 0)):
        return stale
    snap = _auth_snapshot(state)
    update_ready._support()
    if not state.envelope:
        if state.last_sequence > 0: return stale   # Positive rollback floor with missing envelope fails closed.
        local_reaccept = persist_accept and _offer_revision < 0 and _local_stay_rev >= 0 and state.decision_revision == _local_stay_rev
        if chosen.choice and (update_check._stayed(state, chosen) or update_ready.session_declined(chosen)) and not local_reaccept: return stale
        if not chosen.choice and (state.skipped(chosen.release.version, chosen.critical) or update_ready.session_declined(chosen)): return stale
        auto = update_ready.automatic(chosen, state=state)
        if (auto not in ("", "choice") if allow_choice and ready is None else bool(auto)): return stale
    else:
        if not instance.keys: return stale   # Never fail open on an unverifiable persisted envelope.
        feed = update_check.cached_feed(state, instance.keys)
        if feed is None: return stale
        ver, effective_accepted = chosen.release.version, update_ready._effective_accepted(state, chosen)
        live_offer = update_feed.offer_for(feed, instance.current, instance.platform, effective_accepted)
        if live_offer is not None and live_offer.newer_line is not None and update_check._stayed(state, live_offer.newer_line):
            live_offer = update_feed.offer_for(feed, instance.current, instance.platform, effective_accepted, state.skipped_line)
        if live_offer is None: return stale
        matched = (live_offer if live_offer.release.version == ver
                   else live_offer.later if live_offer.later is not None and live_offer.later.release.version == ver else None)
        if matched is None or not matched.release.automatic_install or matched.download is None: return stale
        if matched.choice and (update_check._stayed(state, matched) or update_ready.session_declined(matched)): return stale
        if not matched.choice and (state.skipped(matched.release.version, matched.critical) or update_ready.session_declined(matched)): return stale
        if not update_feed.installable(matched.download.url): return stale
        auto_reason = update_ready.automatic(matched, state=state)
        if ready is not None:
            if auto_reason or not update_ready.ready_matches_offer(ready, matched): return stale
        elif (auto_reason not in ("", "choice") if allow_choice else bool(auto_reason)) or (chosen.download is not None and matched.download.sha256 != chosen.download.sha256):
            return stale
    try:
        with update_check._LOCK, ustate.state_lock(instance.directory):
            latest = instance.strict_state()
            if _auth_snapshot(latest) != snap: return stale
            if not persist_accept: return True
            if gen_before is not None:
                with _lock:
                    if _check_generation != gen_before or _inbox or (_busy is not None and _busy.is_alive()): return stale
            rev = latest.decision_revision
            latest.accepted_line = update_feed.line_of(chosen.release.version)
            latest.skipped_line, latest.skipped_recommended, latest.snoozed_version, latest.snoozed_until = "", False, "", 0.0
            latest.decision_revision += 1
            if ustate.save(instance.directory, latest):
                _offer_revision, _local_stay_rev = latest.decision_revision, -1
                return "saved", latest.decision_revision
            return "failed", rev
    except (ustate.LockBusyError, ustate.StateReadError, PermissionError):
        if raise_busy: raise
        return stale

def offer_authorizes(selected, *, chosen=None, ready=None, allow_choice=False, persist_accept=False):
    """Authoritative gate for Accept, Restart, Launch, and native quit confirmation."""
    stale = ("stale", -1) if persist_accept else False
    if selected is None or policy_blocks(): return stale
    with _lock:
        if _inbox or (_busy is not None and _busy.is_alive()): return stale
        gen_before = _check_generation
    if last is not None:
        if last.kind == update_check.CURRENT: return stale
        if last.kind == update_check.UPDATE and (offer is None or (selected != offer and (offer.later is None or selected != offer.later))): return stale
    elif offer is not None and selected != offer and (offer.later is None or selected != offer.later): return stale
    target_offer = chosen if chosen is not None else update_ready.target(selected)
    res = _persisted_offer_authorizes(target_offer, ready=ready, allow_choice=allow_choice, persist_accept=persist_accept, gen_before=gen_before)
    if persist_accept or not res: return res
    with _lock: return _check_generation == gen_before and not _inbox and not (_busy is not None and _busy.is_alive())

def apply(result, manual):
    """Main thread: what the person sees for a finished check."""
    global last, offer, last_manual_kind, declined, _offer_revision, _local_stay_rev
    from . import update_feed, update_restart_phase
    _local_stay_rev = -1
    update_ready.flush_unsaved_decisions()
    try: fresh_state = checker().strict_state()
    except update_check.update_state.StateReadError: fresh_state = None
    if fresh_state is not None: update_ready.sync_unsaved(fresh_state)
    previous_offer = offer
    last = result
    if result.kind == update_check.UPDATE:
        if fresh_state is None:
            offer, _offer_revision = None, -1; update_restart_phase.end_live(); _dismiss_obsolete_cards(None)
            updates_prefs.refresh(); _redraw_status(); return
        declined = result.declined
        if update_ready.pending_reboot_for(result.offer):
            offer, _offer_revision = None, -1; update_restart_phase.end_live(); _dismiss_obsolete_cards(None)
            if manual:
                last_manual_kind = result.kind
                from . import update_restart
                ver = app_version.display(update_ready.target(result.offer).release.version)
                card_host.request(update_card.NoticeCard(
                    "alert", iface_(update_restart.REBOOT_TITLE, version=ver), iface_(update_restart.REBOOT_BODY),
                    [("close", iface_(CLOSE), "primary")]))
            updates_prefs.refresh(); _redraw_status(); return
        res_offer, res_skipped = result.offer, result.skipped
        if not res_skipped and not res_offer.choice and (fresh_state.skipped(res_offer.release.version, res_offer.critical) or update_ready.session_declined(res_offer)):
            if res_offer.later is None: res_skipped = True
            else: res_offer = replace(res_offer, own_skipped=True)
        elif (not res_skipped and res_offer.choice and (update_check._stayed(fresh_state, res_offer) or update_ready.session_declined(res_offer))
              and update_feed.line_of(res_offer.release.version) != update_ready._effective_accepted(fresh_state, res_offer)):
            res_skipped, declined = True, res_offer
        if (not res_skipped and res_offer.later is not None
                and (update_check._stayed(fresh_state, res_offer.later) or update_ready.session_declined(res_offer.later))
                and update_feed.line_of(res_offer.later.release.version) != update_ready._effective_accepted(fresh_state, res_offer.later)):
            declined, res_offer = res_offer.later, replace(res_offer, later=None)
            if res_offer.own_skipped: res_skipped = True
        offer = None if res_skipped else res_offer
        _offer_revision = -1 if offer is None else fresh_state.decision_revision
        if offer != previous_offer: update_restart_phase.end_live(); _dismiss_obsolete_cards(offer)
        automatic = update_ready.consider(res_offer, manual) if not res_skipped else False
        news = _line_news(res_offer) not in {"", fresh_state.told_line}
        quiet = result.snoozed or automatic or res_offer.own_skipped
        if not res_skipped and (manual or not (quiet and not news)): show_notice(res_offer)
    elif result.kind == update_check.CURRENT:
        offer, declined, _offer_revision = None, None, -1; update_ready.clear_for_current(); _dismiss_obsolete_cards(None)
    if manual:
        last_manual_kind = result.kind
        notice = _result_notice(result)
        if notice is not None: card_host.request(notice)
    updates_prefs.refresh(); _redraw_status()


def _result_notice(result):
    kind, current = result.kind, app_version.display(app_version.current())
    if kind == update_check.UPDATE:
        return None  # The update card itself is the answer.
    if kind == update_check.CURRENT:
        return update_card.NoticeCard("check", iface_(UP_TO_DATE_TITLE), iface_(UP_TO_DATE_BODY, version=current),
                                      [("close", iface_(CLOSE), "primary")], lifetime=9)
    if kind == update_check.DISABLED:
        return update_card.NoticeCard("alert", iface_(DISABLED_TITLE), iface_(DISABLED_BODY),
                                      [("close", iface_(CLOSE), "primary")])
    if kind == update_check.UNAVAILABLE:
        return update_card.NoticeCard("alert", iface_(COULD_NOT_TITLE), iface_(UNAVAILABLE_BODY),
                                      [("close", iface_(CLOSE), "primary")])
    if result.detail == "offline_mode":
        return update_card.NoticeCard("alert", iface_(DISABLED_TITLE), iface_(OFFLINE_MODE_BODY),
                                      [("close", iface_(CLOSE), "primary")])
    if result.untrusted_origin:   # The feed's certificate was not verified: neither offline nor a bad feed.
        body = iface_(UNTRUSTED, origin=result.untrusted_origin)
    else:
        body = iface_(OFFLINE_BODY if kind == update_check.OFFLINE else FAILED_BODY)
    return update_card.NoticeCard("alert", iface_(COULD_NOT_TITLE), body,
                                  [("close", iface_(CLOSE), "secondary"), ("retry", iface_(TRY_AGAIN), "primary")],
                                  on_action=_retry)


def _retry(action, host):
    if action == "retry": start_check(manual=True); host.close("retry")

def redraw_status(): _redraw_status()


def _redraw_status():
    """Redraw the status bar, the top bar and Preferences after the offer changed.

    The status bar and the top bar are global areas, absent from ``screen.areas``: only the message bus
    reaches them. The status bar listens to ``Window.view_layer`` (as ``team_account_ui`` uses), the top bar to
    its workspace's ``tools``.
    """
    bpy.msgbus.publish_rna(key=(bpy.types.Window, "view_layer"))
    for window in live_windows.windows(bpy.context.window_manager):
        if window.workspace is not None:
            bpy.msgbus.publish_rna(key=window.workspace.path_resolve("tools", False))
        for area in live_windows.areas(window):
            if area.type == 'PREFERENCES':
                area.tag_redraw()


def tick():
    """Persistent main-thread timer: collects finished checks and starts the due one. Returns the next interval."""
    global _launch_check_done, offer, declined, _offer_revision
    if not enabled(): return 30.0
    with _lock: finished, _inbox[:] = list(_inbox), []
    for manual, result in finished: apply(result, manual)
    if _busy is not None and _busy.is_alive(): return 1.0
    delay = float(product_env.get(DELAY_VARIABLE, default=STARTUP_DELAY))
    if time.monotonic() - _started < delay: return 1.0
    instance = checker()
    if not instance.keys: return 3600.0
    try: state = instance.strict_state()
    except update_check.update_state.StateReadError: return 60.0
    if not _launch_check_done:
        _launch_check_done = True
        if offer is None and last is None and not instance.policy.disable_update_check:
            pending = instance.pending()   # The stored offer, so the status bar is right at once while offline.
            declined = pending.declined
            if pending.kind == update_check.UPDATE and not pending.skipped and not update_ready.pending_reboot_for(pending.offer):
                offer, _offer_revision = pending.offer, state.decision_revision
                # A download left by the last session resumes, a ready one is offered: only where automatic
                # checks are allowed (consider checks), never in offline mode or against a policy.
                update_ready.consider(offer); _redraw_status()
        if update_check.disabled_reason(instance.policy, state, False, explicit_offline()) == "":
            if update_check.due(state, time.time(), launch=True): start_check()
        return 5.0
    if update_check.disabled_reason(instance.policy, state, False, explicit_offline()) == "":
        if update_check.due(state, time.time()): start_check()
    return 60.0


class ANGELO_OT_check_for_updates(Operator):
    bl_idname = "angelo.check_for_updates"
    bl_label = "Check for Updates…"
    bl_description = "Look for a newer version of Angelo, and get it ready to install"
    def execute(self, context): start_check(manual=True); return {'FINISHED'}

class ANGELO_OT_update_show(Operator):
    bl_idname = "angelo.update_show"
    bl_label = "Show Update"
    bl_description = "Show the available update, with its release notes, or restart to install it"
    def execute(self, context):
        if offer is None: start_check(manual=True)
        else: show_notice(offer)
        return {'FINISHED'}


def draw_status(self, context):
    if offer is None:
        return
    row = self.layout.row(align=True)
    row.separator(factor=-0.5)
    row.label(text="|", translate=False)  # A separator, as the version's own (uiTemplateStatusInfo).
    row.separator(factor=-0.5)
    row.emboss = 'NONE'
    row.operator("angelo.update_show", text=_status_text(), icon=_status_icon(), translate=False)


def _status_text():
    if update_ready.ready_for(offer): return iface_(STATUS_READY)
    return iface_(STATUS_ITEM, version=app_version.display(update_ready.target(offer).release.version))

def _status_icon(): return 'FILE_REFRESH' if update_ready.ready_for(offer) else 'IMPORT'


def draw_help(self, context):
    """Help > Check for Updates… and What's New (Manual mode), and the same in Director's mode menu,
    because Director hides the Help menu (``director.ANGELO_MT_workspace_mode``)."""
    self.layout.separator()
    self.layout.operator("angelo.check_for_updates", icon='FILE_REFRESH')
    self.layout.operator("angelo.whats_new", icon='SEQ_PREVIEW')


def draw_director_bar(self, context):
    """Director hides the status bar, so a pending update sits beside the mode's title in the top bar."""
    from .director_layout import is_director
    if offer is None or context.region.alignment == 'RIGHT' or not is_director(context.window):
        return
    row = self.layout.row(align=True)
    row.separator()
    row.emboss = 'NONE'
    row.operator("angelo.update_show", text=_status_text(), icon=_status_icon(), translate=False)


def _ready_tick():
    """``update_ready``'s pace: every second while an update is being prepared, shown or ready, else every 5."""
    if not enabled():
        return 30.0
    try:
        update_ready.tick()
    except Exception:   # Blender unregisters a timer that raises: updates would stop for the session.
        traceback.print_exc()
    busy = update_ready._job is not None or update_ready._ready or card_host.is_active("update")
    return 1.0 if busy else 5.0


CLASSES = (ANGELO_OT_check_for_updates, ANGELO_OT_update_show, ANGELO_OT_restart_save_as)


def register():
    global _started, _launch_check_done, offer, last, declined, last_manual_kind, _check_generation, _offer_revision, _local_stay_rev
    _started, _launch_check_done, offer, last, declined, last_manual_kind, _offer_revision, _local_stay_rev = time.monotonic(), False, None, None, None, "", -1, -1
    with _lock:
        _inbox.clear()
        _check_generation += 1
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.STATUSBAR_HT_header.append(draw_status)
    # After Welcome to Angelo (intro.py, DEFAULT), whichever registers first (app_identity.rst, the Help menu).
    menu_sections.add("TOPBAR_MT_help", draw_help, menu_sections.DEFAULT + 1)
    bpy.types.ANGELO_MT_workspace_mode.append(draw_help)   # Registered by director.py (ui.register runs first).
    bpy.types.TOPBAR_HT_upper_bar.append(draw_director_bar)
    update_ready.register()
    bpy.app.timers.register(tick, first_interval=2.0, persistent=True)
    bpy.app.timers.register(_ready_tick, first_interval=3.0, persistent=True)


def unregister():
    for timer in (tick, _ready_tick):
        if bpy.app.timers.is_registered(timer):
            bpy.app.timers.unregister(timer)
    update_ready.unregister()
    bpy.types.TOPBAR_HT_upper_bar.remove(draw_director_bar)
    bpy.types.ANGELO_MT_workspace_mode.remove(draw_help)
    menu_sections.remove("TOPBAR_MT_help", draw_help)
    bpy.types.STATUSBAR_HT_header.remove(draw_status)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
