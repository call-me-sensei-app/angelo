# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Saying something outside Angelo's window: the system's notification, else the platform's attention call.

The order is the one a long background job's end already used (``job_desktop._ended``), now in one place: a native
notification (macOS Notification Center, ``_bpy._angelo_jobs``: posted under Angelo's name), the Linux desktop's
notification service, and when neither is available the attention call (the Dock icon bounces once, or the Windows
taskbar button flashes until Angelo comes to the front). Every step returns a status word: nothing here blocks, asks
or raises, and a caller reads only the word (``posted``, ``bounced``, ``flashed``, ``foreground``, ``no_window``,
``unsupported``, ``failed``).

Pure standard library and importable without bpy for the policy above; the calls themselves are the platform's.
"""

import sys


def native():
    """``_bpy._angelo_jobs`` when this build posts native notifications, else None."""
    try:
        from _bpy import _angelo_jobs
    except ImportError:
        return None
    return _angelo_jobs if hasattr(_angelo_jobs, "desktop_notify") else None


def allowed():
    """Never in an automation run, unless the suite that proves these notices opts in."""
    from . import product_env
    if product_env.flag("ENABLE_JOB_NOTIFICATIONS"):
        return True
    from .app_notices import automation_off
    return not automation_off()


def flash(platform=sys.platform, *, verified_only=True):
    """The taskbar flash for ``platform``.

    The current platform's job path calls it with no argument at all, as it always has, so a test that replaces
    ``desktop_os.flash_taskbar`` with a no-argument callable still drives it; only an approval alert passes
    ``verified_only=False`` (``approval_attention``).
    """
    from .desktop_os import flash_taskbar
    if platform != sys.platform:
        return flash_taskbar(platform=platform, verified_only=verified_only)
    return flash_taskbar() if verified_only else flash_taskbar(verified_only=False)


def say(identifier, heading, body, *, native_call=None, platform=sys.platform, attention=None):
    """Say ``heading``/``body`` as the system's notification for ``identifier``; else ask for attention.

    ``native_call``: a callable returning the native module (``job_desktop._native``), so callers keep that seam and a
    test can replace it. ``attention``: the platform's own attention call, used when no notification was posted and
    the native module has no attention of its own; default the taskbar flash. Returns the status word.
    """
    native_call = native if native_call is None else native_call
    module = native_call() if callable(native_call) else native_call
    status = module.desktop_notify(identifier, heading, body) if module is not None else "unsupported"
    if status == "unsupported" and platform.startswith("linux"):
        from .desktop_linux import notify
        status = notify(heading, body)   # The desktop's notification service over the session bus.
    if status == "posted":
        return status
    if module is not None:
        bounced = module.desktop_attention()
        if bounced != "unsupported":
            return bounced
    if attention is not None:
        return attention()
    return flash(platform)
