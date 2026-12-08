# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Whether a browser Fab can open is installed, known before any Search.

Fab opens Google Chrome (or Chromium where Fab admits it). Before 2.2.0 a person without one learned it only after a
Search failed ("A supported browser is needed..."), with nothing to do about it. The Fab panel now says so as soon as
it shows, with a way to get Chrome. Finding the browser is a few ``stat``s on fixed paths (``chrome_program`` of each
platform), but no browser I/O runs on the main thread, so it runs on a short daemon thread: at startup, then again when
the panel asks and the answer is older than ``REFRESH_S`` (a browser installed meanwhile is noticed without a
restart). ``missing()`` never waits: ``None`` until the first answer.
"""
import threading
import time

REFRESH_S = 30.0
CHROME_URL = 'https://www.google.com/chrome/'

_lock = threading.Lock()
_state = {'missing': None, 'checked': None, 'running': False, 'changed': False}


def missing():
    """True when no browser Fab can open is installed, False when one is, None before the first answer (or when the
    platform has no Fab browser). Starts a refresh on a daemon thread when the answer is stale; never blocks."""
    with _lock:
        stale = not _state['running'] and (_state['checked'] is None
                                           or time.monotonic() - _state['checked'] >= REFRESH_S)
        if stale:
            _state['running'] = True
        value = _state['missing']
    if stale:
        threading.Thread(target=_probe, name='fab-browser-presence', daemon=True).start()
    return value


def _probe():
    found = None
    try:
        from . import fab_browser_platform
        from .fab_browser_process import BrowserUnavailable
        try:
            fab_browser_platform.chrome_program()
            found = True
        except BrowserUnavailable as error:
            found = False if error.code == 'CHROME_REQUIRED' else None
    except Exception:   # Unknown is never "missing": the panel then says nothing until a Search tells.
        found = None
    finally:
        with _lock:
            value = None if found is None else not found
            _state.update(changed=_state['changed'] or value != _state['missing'], missing=value,
                          checked=time.monotonic(), running=False)


def probing():
    """Whether a probe runs or its new answer has not been shown yet (the Library's tick keeps going until then)."""
    with _lock:
        return _state['running'] or _state['changed']


def take_changed():
    """True once after the answer changed: the Library's main-thread tick then redraws (never the probe thread)."""
    with _lock:
        changed, _state['changed'] = _state['changed'], False
    return changed
