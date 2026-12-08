# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Restart to Update: keep the person's work safe, hand over to the installer, quit; and report the outcome.

Contract: doc/angelo/updates_and_reports.rst, "Installing updates". When the
person presses Restart to Update, ``begin``:

1. refuses while a restart would stop work (``work_guard``: an agent turn, a
   preview awaiting Accept, a Flow run, a generation, a render) or while another
   copy of this same Angelo runs; the card says which;
2. checks the prepared update again (``Preparer.still_valid``); a changed stage
   is prepared again instead of installed;
3. asks to save unsaved changes (``SaveCard``: Save and Restart, Don't Save,
   Cancel). An untitled file opens the restart's own Save As
   (``update_restart_save_as``): the restart continues only after that very save.
   A restored document whose first Save still asks its question is never saved by
   the restart (the answer is native and invisible to it): it says to save first. Images with unsaved
   pixels are saved with the file, and the restart stops if one can't be. Asset catalogs with
   unsaved changes (Blender's own quit dialog asks about them too) are written by that save, with
   "Save modified asset catalogs" on for it whatever the quit dialog last left, and the restart
   stops if one is still unsaved (a library folder that can't be written); Don't Save discards
   them, as Blender's quit does;
4. waits until the document reads settled (``update_restart_handoff.launch_when_settled``): after a save, until
   Blender has marked it saved, whose notifier comes after the save call; the hand-over's document stamp is that,
   and any edit since the person's decision stops it (the save notice, or the person is asked again);
5. starts the installer (``update_install``), waits until it reports it is
   running, and quits. The installer replaces the app once Angelo has exited
   and opens it again with the same file.

At the next launch ``handle_results`` reads what the installer did: a
successful install removes the previous app and the downloads, and one Windows
finishes only when it restarts (``update_install.needs_reboot``) says so once; a failed one is
told once and counted, and after ``update_ready.INSTALL_ATTEMPTS`` failures the
version is offered as a download instead.
"""

import os
import secrets
import time
import sys
import traceback
from pathlib import Path

import bpy

from . import (app_version, card_host, card_kit as kit, live_windows, update_card, update_flow, update_install, update_state,
               work_guard)
from . import owned_paths, update_restart_handoff as handoff, update_restart_phase as phases
from . import update_restart_save as save_watch
from .ui_text import iface_, n_, plural_

READY_TIMEOUT = 15.0
SAVE_WIDTH = 480   # Wide enough for Cancel, Don't Save and Save and Restart on one row in English.
SAVE_TITLE = n_("Save changes before restarting?")
SAVE_BODY = n_("Your changes to “{name}” have not been saved.")
SAVE_BODY_UNTITLED = n_("This file has not been saved yet.")
SAVE, DONT_SAVE, CANCEL = n_("Save and Restart"), n_("Don't Save"), n_("Cancel")
FAILED_TITLE = n_("Angelo {version} could not be installed")
FAILED_BODY = n_("Nothing was changed. Angelo will try again, or you can download the update and install it yourself.")
NOT_STARTED_TITLE = n_("The update could not start")
NOT_STARTED_BODY = n_("Angelo is still open and nothing was changed. Try again, or download the update instead.")
SAVE_FAILED_TITLE = n_("Angelo did not restart")
SAVE_FAILED_BODY = n_("Your file could not be saved, so Angelo kept it open. Save it, then restart.")
IMAGES_FAILED_BODY = n_("Some images could not be saved. Save or pack them in the Image Editor, then restart.")
CATALOGS_BODY = n_("Your asset catalogs have unsaved changes.")
CATALOGS_FAILED_BODY = n_("Some asset catalogs could not be saved. Save them in the Asset Browser, then restart.")
RECOVERY_COPY_BODY = n_("This scene is a recovery copy, not your file: save it with File > Save As")
REBOOT_TITLE = n_("Angelo {version} is installed")
REBOOT_BODY = n_("Restart Windows to finish the update: a file that was in use is replaced when Windows starts again.")
OTHER_TITLE = n_("Close the other Angelo windows first")
OTHER_BODY = n_("Another Angelo window is open from the same app. Close it, then restart to update.")
DOWNLOAD, CLOSE = n_("Download"), n_("Close", "Angelo")

_installer = None  # Sole Popen/native owner; handoff borrows this module, never copies its record.
DRAIN_TIMEOUT = 5.0

_watch = None   # The live Save As watch (``_watch_document``); its phase owns every handler and timer it added.
_areas_seen = set()   # Areas the watches saw running the restart's own Save As: closed at unregister if orphaned.


def _ready_module():
    from . import update_ready
    return update_ready


def _dirty_images():
    return [image for image in bpy.data.images if image.is_dirty]


def _native_jobs():
    try:
        from _bpy import _angelo_jobs
    except ImportError:
        return None
    return _angelo_jobs if hasattr(_angelo_jobs, "catalogs_unsaved") else None


def _catalogs_unsaved():
    """Whether a loaded asset library has catalog changes not written yet; False on a build that cannot tell."""
    native = _native_jobs()
    return bool(native is not None and native.catalogs_unsaved())


def _catalogs_with_file(enable):
    """Set whether saving the file writes modified asset catalogs; the setting before, or None (a build without it)."""
    native = _native_jobs()
    return None if native is None else bool(native.catalogs_save_with_file(enable))


def _other_instances(ready):
    if ready.family == "macos":
        from . import update_stage_mac
        executable = update_stage_mac.info(ready.install_root).get("CFBundleExecutable", "")
        return update_stage_mac.other_instances(ready.install_root, executable, os.getpid())
    if ready.family == "linux":
        from . import update_stage_linux
        return update_stage_linux.other_instances(bpy.app.binary_path, os.getpid())
    from . import update_stage_win
    return update_stage_win.other_instances(bpy.app.binary_path, os.getpid())


def begin(offer, ready, host):
    """The card's Restart to Update. ``offer`` is the card's whole offer: ``target`` says what installs, and every
    card that comes back keeps both options. Every refusal leaves the file as it was; any press ends an earlier
    restart's Save As watch or settle first (a newer decision)."""
    phases.end_live()   # Pressed again: this press supersedes an earlier Save As watch or settle, refused or not.
    live = _ready_module()
    if ready is None:
        return
    from . import update_ui
    chosen = live.target(offer)
    if update_ui.policy_blocks() or live.automatic(chosen):   # Withdrawn since it was prepared: never installed.
        live.forget(chosen.release.version)
        update_ui.show_notice(offer)
        return
    if work_guard.reasons():
        host.redraw()   # The button is disabled already; the reason is on the card.
        return
    if _other_instances(ready):
        _notice(OTHER_TITLE, OTHER_BODY)   # Its files would be replaced under it.
        return
    if not live.preparer().still_valid(ready):
        live.forget(chosen.release.version)
        live.consider(offer, manual=True)   # Prepared again, then offered again.
        host.redraw()
        return
    if handoff.ask_to_save(sys.modules[__name__], offer, ready, host):   # Unsaved changes: the save card.
        return
    _launch_settled(offer, ready, saved=False)


def _after_prompt(choice, offer, ready):
    phases.end_live()   # A newer answer (a second card) supersedes the earlier one's watch or settle, never doubles it.
    if choice == "cancel":
        from . import update_ui
        update_ui.show_notice(offer)   # The update stays ready; its card comes back.
        return
    if choice == "dont_save":
        _launch_settled(offer, ready, saved=False)
        return
    # Images first, as Blender's own quit-after-save does: a generated or packed image is packed into the file,
    # so the file must be written after it (a file that was not modified still is then).
    if _save_images():
        return
    from .restored_document import is_recovery_copy
    if is_recovery_copy(bpy.data.filepath):   # A refused Restore's private copy is never saved over: say why.
        _notice(SAVE_FAILED_TITLE, RECOVERY_COPY_BODY)
        return
    if _restored_question():   # Its first Save asks a native question whose answer the restart can't see: never
        _notice(SAVE_FAILED_TITLE, SAVE_FAILED_BODY)   # authorized by a save it didn't make (review 7dcf445cc78).
        return
    if not bpy.data.filepath:
        try:   # From the phase's start: a setup or an open that fails leaves nothing watching.
            watch = _watch_document(offer, ready)
            window = live_windows.first(bpy.context.window_manager)
            with bpy.context.temp_override(window=window):
                result = bpy.ops.angelo.restart_save_as('INVOKE_DEFAULT', token=watch["token"])
        except Exception as error:
            phases.end_live()
            print("Angelo update: opening the save before the restart failed:", error)
            _notice(SAVE_FAILED_TITLE, SAVE_FAILED_BODY)
            return
        if result == {'CANCELLED'}:
            _stop_watching(watch)
        return
    if _save_file() and not _catalogs_left():
        _launch_settled(offer, ready, saved=True)


def _save_images():
    """Save (or pack) every image with unsaved pixels; the names still unsaved, after a notice ([] when done)."""
    try:
        if _dirty_images():
            window = live_windows.first(bpy.context.window_manager)
            with bpy.context.temp_override(window=window):
                if bpy.ops.image.save_all_modified.poll():
                    bpy.ops.image.save_all_modified()
    except RuntimeError as error:
        print("Angelo update: saving images before the restart failed:", error)
    unsaved = [image.name for image in _dirty_images()]
    if unsaved:
        _notice(SAVE_FAILED_TITLE, IMAGES_FAILED_BODY)
    return unsaved


def _save_file(path=None):
    """Save the open file (to ``path``: the restart's own Save As); False (and a notice) when it did not succeed.

    The save operator's answer decides: Blender marks the file saved only when it handles the save's notifier,
    after this call, so ``bpy.data.is_dirty`` still reads True here (its quit-after-save dialog trusts the
    write's result the same way).
    """
    previous = _catalogs_with_file(True)   # The save's post handler writes the libraries' catalogs.
    try:
        saved = (bpy.ops.wm.save_as_mainfile(filepath=path, check_existing=False) if path
                 else bpy.ops.wm.save_mainfile()) == {'FINISHED'}
    except RuntimeError as error:
        print("Angelo update: saving before the restart failed:", error)
        saved = False
    finally:
        if previous is not None:
            _catalogs_with_file(previous)
    if not saved:
        _notice(SAVE_FAILED_TITLE, SAVE_FAILED_BODY)
    return saved


def _catalogs_left():
    """After the save: True (and a notice) when an asset catalog is still unsaved, so the restart stops."""
    if _catalogs_unsaved():
        _notice(SAVE_FAILED_TITLE, CATALOGS_FAILED_BODY)
        return True
    return False


_restored_question = save_watch.restored_question
OWN_BROWSER_WAIT = 2.0   # How long the restart's own File Browser may take to appear, or stay gone, before it ends.


def _watch_document(offer, ready):
    """Start the Save As watch as one phase (``update_restart_phase``). The restart's own operator
    (``update_restart_save_as``, its ``token``) opens the File Browser: its save goes on (``_saved_as``), its cancel
    ends the watch (``_save_as_cancelled``), and no other save, File Browser or Asset Browser counts. A persistent
    poll ends a watch whose browser is gone without either, and ``_document_replaced`` one whose document a load
    replaced; the add-on's unregister ends it too."""
    global _watch
    watch = {"offer": offer, "ready": ready, "token": secrets.token_hex(8), "opened": time.monotonic(), "seen": None}
    watch["phase"] = phase = phases.start(bpy, "save_as", watch)
    _watch = watch

    def ended():
        global _watch
        if _watch is watch:
            _watch = None
    phase.on_end(ended)
    phases.add_handler(phase, "load_post", _document_replaced)   # Persistent: it ends the watch at that load.
    phase.timer(_watch_save, 0.1, persistent=True)   # Persistent: a Restore refused mid-load drops plain timers.
    return watch


def _own_watch(token):
    watch = _watch
    return watch if watch is not None and token and watch["token"] == token and watch["phase"].live else None


def _saved_as(token, path):
    """The restart's own File Browser confirmed ``path`` (``update_restart_save.saved_as``)."""
    return save_watch.saved_as(sys.modules[__name__], token, path)


def _save_as_refused(token):
    """Its File Browser confirmed a name that can't be written as shown: nothing is saved, the person is told, and its
    own restart stops (a newer restart's watch stays)."""
    _stop_watching(_own_watch(token))
    _notice(SAVE_FAILED_TITLE, SAVE_FAILED_BODY)


def _save_as_cancelled(token):
    """The restart's own File Browser was cancelled: the watch ends at once; the update stays ready."""
    _stop_watching(_own_watch(token))


def _watch_save():
    """The persistent poll: end a watch whose own File Browser never appeared or is gone without a save or a cancel.
    An error ends the watch (with all it registered) and brings the update card back."""
    watch = _watch
    if watch is None or not watch["phase"].live:
        return None
    try:
        now, areas = time.monotonic(), save_watch.own_browsers(bpy, live_windows, watch["token"])
        _areas_seen.update(areas)   # Kept past this watch: a superseded browser's queued Save or Cancel too.
        if areas:
            watch["seen"] = now
        elif now - (watch["seen"] or watch["opened"]) > OWN_BROWSER_WAIT:
            _stop_watching(watch)
            return None
        return 0.3
    except Exception:
        traceback.print_exc()
        watch["phase"].end()
        from . import update_ui
        update_ui.show_notice(watch["offer"])   # Nothing was handed over; the update stays ready.
        return None


def _document_replaced(*_args):
    """load_post while the Save As is up: another window opened a file (Blender's file browser belongs to its window,
    so File > Open elsewhere can succeed while it waits): the watch ends with that document. A failed open
    (load_post_fail) keeps the document and its Save As."""
    _stop_watching(_watch)


# Persistent (the decorator's mark, set directly: host tests import this module over a stand-in bpy): it must outlive
# the very load it watches for.
_document_replaced._bpy_persistent = True


def _stop_watching(watch):
    """End the watch's phase, and with it everything it registered."""
    if watch is not None:
        watch["phase"].end()


_quit_native = handoff.quit_native
_catalog_generation = handoff.catalog_generation


def _document_stamp():
    return handoff.document_stamp(bpy.data)


def _installer_document_changed(*_args):
    if _installer is not None:
        _installer["changed"] = True


# Persistent (the decorator's mark, set directly: host tests import this module over a stand-in bpy): a File > Open
# while the installer runs is itself a change it must see, and Blender drops non-persistent handlers on load.
_installer_document_changed._bpy_persistent = True


def _change_handlers():
    return tuple(getattr(bpy.app.handlers, name) for name in handoff.CHANGE_KINDS)


def _detach_change_handlers():
    for handlers in _change_handlers():
        phases.drop(handlers, _installer_document_changed)   # By identity: never another add-on's __eq__.


def unregister():
    """The add-on goes (a reload, or Blender's quit): the live Save As watch or settle ends with all it registered,
    and the restart's own File Browser is cancelled first (Blender would free its operator without ``cancel``, leaving
    a browser with no Save or Cancel). A running installer keeps its own owner (``_installer``): only its committed
    native exit or stand-down ends it."""
    try:
        save_watch.cancel_own_browsers(bpy, live_windows, set(_areas_seen))
        _areas_seen.clear()
    except Exception:
        traceback.print_exc()
    phases.end_live()


_close_original = handoff.close_original


def _stand_down(record):
    """Revoke only this invocation. Unproved cleanup retains its exact owner."""
    return handoff.stand_down(sys.modules[__name__], record)


def _release_installer(record):
    return handoff.release_installer(sys.modules[__name__], record)


def _confirm_installer_quit(invocation):
    """Fixed native handler preflight. No grant is written from Python."""
    return handoff.confirm_installer_quit(sys.modules[__name__], invocation)


def _poll_installer():
    return handoff.poll_installer(sys.modules[__name__])


def launch(offer, ready):
    """Start one revocable helper; only committed native exit grants installation. Reached only through
    ``_launch_settled``."""
    return handoff.launch(sys.modules[__name__], offer, ready)


def _launch_settled(offer, ready, saved):
    """``launch`` once the document reads settled (``handoff.launch_when_settled``): every way into the hand-over."""
    handoff.launch_when_settled(sys.modules[__name__], offer, ready, saved)


def _decide(choice, offer):
    from . import update_ui
    update_ui.decide(choice, offer)


def _requirement(ready):
    """The code requirement the macOS installer checks the new bundle against, right before it swaps."""
    from . import update_stage_mac
    return update_stage_mac.requirement(ready.install_root)


def _executable(ready):
    if ready.family == "macos":
        from . import update_stage_mac
        return str(update_stage_mac.info(ready.install_root).get("CFBundleExecutable", "Angelo"))
    return Path(bpy.app.binary_path).name


def _program(ready):   # Linux: the running executable's path in the install folder (the other-copy check).
    from . import update_stage_linux
    return update_stage_linux.relaunch_path(bpy.app.binary_path, ready.install_root) if ready.family == "linux" else ""


def _launcher(ready):
    if ready.family == "linux":   # The release's launcher (or the executable) in the folder: started afterwards.
        from . import update_stage_linux
        return update_stage_linux.relaunch_target(bpy.app.binary_path, ready.install_root)
    if ready.family != "windows":
        return ""
    try:
        import angelo_identity
        windows = angelo_identity.data()["windows"]
        name = windows["exe_stem"] + windows["launcher_suffix"] + ".exe"
    except (ImportError, KeyError, TypeError):
        name = Path(bpy.app.binary_path).name
    return str(Path(ready.install_root) / name)


def _notice(title, body, buttons=None, on_action=None, **fields):
    card_host.request(update_card.NoticeCard("alert", iface_(title, **fields), iface_(body),
                                             buttons or [("close", iface_(CLOSE), "primary")], on_action=on_action))


def _not_started(offer):
    def act(action, host):
        if action == "download" and offer.download is not None:
            update_card.open_link(offer.download.url)
            host.close("download")
    _notice(NOT_STARTED_TITLE, NOT_STARTED_BODY, [("close", iface_(CLOSE), "secondary"),
                                                  ("download", iface_(DOWNLOAD), "primary")], act)


def handle_results(preparer, state_directory):
    """At launch: what the previous session's installer did. Successful installs are cleaned up quietly."""
    from . import update_restart_results
    update_restart_results.handle_results(sys.modules[__name__], preparer, state_directory)


class SaveCard(kit.BaseCard):
    """"Save changes before restarting?" over the 3D view, in Angelo's card style."""

    kind, modal, priority, cancel_action = "update_save", True, 90, "cancel"

    def __init__(self, name, image_count, on_choice, catalogs=False, file_changed=True):
        """``catalogs``: asset catalogs are unsaved too; ``file_changed``: the file itself (or an image) is, so the
        file's own line is said (an untitled file's always is: saving it asks for a name)."""
        self.name, self.image_count, self.on_choice = name, image_count, on_choice
        self.catalogs, self.file_changed = catalogs, file_changed

    def layout(self, view, region_w, region_h, scale, ui):
        def build(size):
            width = min(SAVE_WIDTH * size, region_w - 40 * size)
            b = kit.Builder(view, size, width, ui, padding=24)
            width = b.width   # A side strip over the view may narrow it (card_room).
            icon = 40 * size
            b.icon("alert", b.pad, b.y, 40)
            text_x = b.pad + icon + 14 * size
            text_w = width - text_x - b.pad - 20 * size
            top = b.y
            b.paragraph(iface_(SAVE_TITLE), 17, kit.TEXT, x=text_x, width=text_w, leading=1.3)
            if not self.name or self.file_changed:
                body = iface_(SAVE_BODY, name=self.name) if self.name else iface_(SAVE_BODY_UNTITLED)
                b.paragraph(body, 13, kit.MUTED, x=text_x, width=text_w, leading=1.45)
            if self.image_count:
                images = plural_(self.image_count, "{count} image has unsaved changes too.",
                                 "{count} images have unsaved changes too.")
                b.paragraph(images, 13, kit.MUTED, x=text_x, width=text_w, leading=1.45)
            if self.catalogs:
                b.paragraph(iface_(CATALOGS_BODY), 13, kit.MUTED, x=text_x, width=text_w, leading=1.45)
            b.y = max(b.y, top + icon) + 18 * size
            b.buttons([("dont_save", None, iface_(DONT_SAVE), "secondary", True),
                       ("save", None, iface_(SAVE), "primary", True)],
                      left=[("cancel", None, iface_(CANCEL), "ghost", True)])
            b.close_button("cancel")
            return b.place((region_w - width) / 2, (region_h + b.height()) / 2, True, (region_w, region_h))
        return kit.fit(build, region_w, region_h, scale)

    def act(self, action, value, host):
        if action in {"save", "dont_save", "cancel"}:
            host.close(action)
            self.on_choice(action)
