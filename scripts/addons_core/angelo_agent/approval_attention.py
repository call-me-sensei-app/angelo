# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A card waits for the person while Angelo's window is not in front: say so outside the window.

A card is the one thing Angelo cannot finish without the person (``approval_wait.awaiting``), and the person is
usually somewhere else: another application, another desktop, a full-screen window. The card has a deadline
(``approval_wait.UNTIL``), so a card nobody notices is a step that ends refused. This asks the system to say it:
the notification where the platform has one, else the attention call (``desktop_say.say``), plus one beep on Windows
where a flash alone is easy to miss.

What it does, per chat:

* Only while a card waits. No card, nothing to do, and what was remembered about the chat is dropped.
* Windows' attention call suppresses alerts while Angelo is in front. Other desktops use their native notification
  presentation policy. A reported ``foreground`` is never counted as "said": leaving the window can notify later.
* Once per card, then at most once more every ``GAP`` seconds while it still waits, so a long wait is remembered
  without becoming noise. A new card in the same chat is a new ask.
* Never in an automation run (``desktop_say.allowed``), and never with the preference off
  (``approval_notify``: Preferences > AI Providers, Background jobs).

Main thread, on the UI pump; no bpy here, so the host suite checks the policy without Blender
(``test_native_approval_attention``).
"""

import os
import subprocess
import sys
import time

from . import approval_wait, desktop_say
from .ui_text import iface_, n_

GAP = 120.0   # Seconds between two asks about the same waiting card.
NEEDS = n_("Angelo needs your approval: {action}")

_alerts = {}   # Chat id -> (its waiting call's id, when it was last asked).


def preference(name="approval_notify", default=True):
    """The person's switch (``job_desktop_prefs``), on by default when there are no preferences at all."""
    from . import ui
    prefs = ui.preferences()
    return bool(getattr(prefs, name, default)) if prefs is not None else default


def text(call):
    """``(heading, body)`` for a waiting call: the card's own title, and nothing that could carry a path."""
    return iface_(NEEDS, action=approval_wait.title(call)), ""


def _beep(platform=sys.platform):
    """One system beep on Windows: a taskbar flash alone is easy to miss from another app. Silent elsewhere."""
    if not platform.startswith("win32"):
        return "unsupported"
    try:
        import ctypes
        ctypes.WinDLL("user32").MessageBeep(0x30)   # MB_ICONEXCLAMATION
        return "beeped"
    except (OSError, AttributeError, ValueError):
        return "failed"


def _flash(platform=sys.platform):
    """The attention call for a card: a taskbar flash that asks even where the job path waits for its Windows check.

    It has no effect beyond asking for attention (no job held, no file, nothing written), and ``desktop_os`` returns
    its outcome as a word, so the approval alert does not depend on the job calls' own unverified-Windows rule.
    """
    from . import desktop_say
    return desktop_say.flash(platform, verified_only=False)


def scene_label():
    """What the toast names beside the title: the file this window has open ("<name> · Angelo"), or "Angelo"."""
    try:
        import bpy
        name = os.path.basename(bpy.data.filepath or "")
    except Exception:   # no Blender (a host test), or no file: the window alone
        name = ""
    return (name + " · Angelo") if name else "Angelo"


def _toast(heading, body, platform=sys.platform, seconds=20):
    """A corner card of its own on top of everything, started from this process (``approval_toast.ps1``).

    The approval card lives inside Angelo's window, so a person working elsewhere never sees it; the taskbar flash
    alone is easy to miss. Blender's Python has no tkinter, and Windows' WinForms needs nothing installed, so a short
    PowerShell process draws the card. It is a notification, never a decision: the card in Angelo stays the only
    place to approve. Never raises; returns the status word.
    """
    if platform != "win32":
        return "unsupported"
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "approval_toast.ps1")
    try:
        subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
                          "-File", script, "-Title", heading, "-Body", body, "-Context", scene_label(),
                          "-Seconds", str(int(seconds)), "-OwnerPid", str(os.getpid())],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         close_fds=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return "toast"
    except (OSError, ValueError):
        return "failed"


def check(controllers, now=None, platform=sys.platform, say=None, enabled=None, allowed=None, beep=None, toast=None):
    """Best effort: notification failures must never unregister the main UI pump timer."""
    try:
        return _check(controllers, now=now, platform=platform, say=say, enabled=enabled,
                      allowed=allowed, beep=beep, toast=toast)
    except Exception as error:
        print("Angelo: the approval notification failed:", type(error).__name__, error)
        return 0


def _check(controllers, now=None, platform=sys.platform, say=None, enabled=None, allowed=None, beep=None, toast=None):
    """Ask about chats whose cards wait; foreground suppression is provided by the platform attention route.

    Returns how many asks were posted (an attention word is a post; ``foreground``, ``unsupported`` and a failed
    call are not). ``say``/``enabled``/``allowed``/``beep`` are the seams a test replaces.
    """
    enabled = preference() if enabled is None else enabled
    allowed = desktop_say.allowed() if allowed is None else allowed
    if not enabled or not allowed:
        _alerts.clear()
        return 0
    say = desktop_say.say if say is None else say
    beep = _beep if beep is None else beep
    now = time.monotonic() if now is None else now
    posted, live = 0, set()
    for controller in controllers:
        identity = controller.state.get("id") if isinstance(getattr(controller, "state", None), dict) else None
        call = approval_wait.awaiting(controller)
        if identity is None or call is None:
            if identity is not None:
                _alerts.pop(identity, None)
            continue
        live.add(identity)
        seen = _alerts.get(identity)
        if seen is not None and seen[0] == call.id and now - seen[1] < GAP:
            continue
        heading, body = text(call)
        status = say("angelo.approval." + str(identity), heading, body, platform=platform,
                     attention=lambda: _flash(platform))
        if status == "foreground":   # The person is looking at the card: nothing to say, and ask again if they leave.
            _alerts.pop(identity, None)
            continue
        _alerts[identity] = (call.id, now)
        if status not in ("unsupported", "failed", "no_window"):
            posted += 1
        if toast is not None and toast(heading, body) in ("toast", "shown"):
            posted += 1
        if beep(platform) == "beeped":
            posted += 1
    for identity in list(_alerts):
        if identity not in live:
            _alerts.pop(identity, None)
    return posted
