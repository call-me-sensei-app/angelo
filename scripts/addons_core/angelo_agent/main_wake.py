# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Coalesced event-driven main-thread wakeup with pure-Python fallback.

Background provider and worker threads push events (`event_queue.put`), tool calls
(`pending_delivery.publish`), observation requests (`controller.request_continuation_observation`),
and worker lane replies (`worker_dispatch.Lane._wake`), then call ``wake()``.

In native Angelo builds, ``_bpy._angelo_wake_main()`` wakes Blender's main event loop out of its
idle sleep (`WM_angelo_sleep_or_wake_us`) and marks the bound `bpy.app.timers` pump due immediately
(`BLI_timer_wake_now`), eliminating the 20-100 ms polling wait while preserving the fallback timer.
Without the native primitive (host unit tests or older binaries), ``wake()`` sets a thread-safe
``threading.Event`` and notifies an optional Python wakeup hook; ``ui.pump()`` also checks
``pending()`` before returning so work arriving mid-tick schedules an immediate next tick.

Standard library only and no required ``bpy`` import.
"""

import sys
import threading
import time

_lock = threading.Lock()
_event = threading.Event()
_pending = False
_held = False
_active_work = False
_bound_timer = None
_hook = None
_native_checked = False
_native_wake = None
_native_set_timer = None
_native_activity = None
_last_housekeeping = 0.0
_housekeeping_requested = True
_stats = {
    "requests": 0,
    "coalesced": 0,
    "native_wakes": 0,
    "fallback_wakes": 0,
    "acknowledged": 0,
    "active_work_begins": 0,
    "active_work_ends": 0,
}


def _resolve_native():
    global _native_checked, _native_wake, _native_set_timer, _native_activity
    if _native_checked:
        return _native_wake, _native_set_timer
    with _lock:
        if _native_checked:
            return _native_wake, _native_set_timer
        mod = sys.modules.get("_bpy")
        if mod is None:
            try:
                import _bpy as mod  # type: ignore[import-not-found]
            except Exception:
                mod = None
        wake_fn = getattr(mod, "_angelo_wake_main", None) if mod is not None else None
        bind_fn = getattr(mod, "_angelo_wake_set_timer", None) if mod is not None else None
        activity_fn = getattr(mod, "_angelo_wake_activity", None) if mod is not None else None
        _native_wake = wake_fn if callable(wake_fn) else None
        _native_set_timer = bind_fn if callable(bind_fn) else None
        _native_activity = activity_fn if callable(activity_fn) else None
        _native_checked = True
        return _native_wake, _native_set_timer


def _resolve_activity():
    _resolve_native()
    return _native_activity


def native_available():
    """Return True when the C++ ``_bpy._angelo_wake_main`` primitive is available."""
    wake_fn, _ = _resolve_native()
    return wake_fn is not None


def bind_timer(timer_func):
    """Main thread only: bind ``timer_func`` so native wakes mark it due immediately."""
    global _bound_timer
    wake_fn, bind_fn = _resolve_native()
    with _lock:
        _bound_timer = timer_func
        is_held = _held
        already_pending = _pending
    if bind_fn is None:
        return False
    try:
        bind_fn(None if is_held else timer_func)
        if already_pending and not is_held and wake_fn is not None:
            wake_fn()
            with _lock:
                _stats["native_wakes"] += 1
        return True
    except Exception:
        return False


def unbind_timer():
    """Main thread only: clear any bound native wake timer, release activity guard, and reset wake state."""
    global _bound_timer, _held
    set_active_work(False)
    reset_housekeeping()
    _, bind_fn = _resolve_native()
    with _lock:
        _bound_timer = None
        _held = False
    acknowledge()
    if bind_fn is None:
        return False
    try:
        bind_fn(None)
        return True
    except Exception:
        return False


def set_active_work(is_active):
    """Main thread only: balanced transition for latency-critical active-work (macOS App Nap guard).

    Calls ``_bpy._angelo_wake_activity(True)`` only on False -> True transitions and
    ``_bpy._angelo_wake_activity(False)`` only on True -> False transitions, with a graceful
    no-op fallback when the native symbol is unavailable.
    """
    global _active_work
    flag = bool(is_active)
    with _lock:
        if flag == _active_work:
            return False
        _active_work = flag
        _stats["active_work_begins" if flag else "active_work_ends"] += 1
    activity_fn = _resolve_activity()
    if activity_fn is not None:
        try:
            activity_fn(flag)
        except Exception:
            pass
    return True


def active_work():
    """Return True while the main thread holds an active-work App Nap guard."""
    return _active_work


def has_external_work(external_host):
    """O(1) check for queued CLI/MCP commands or active external agent waiters."""
    host = getattr(external_host, "_host", None)
    if host is None:
        return False
    if getattr(host, "_agent_waiters", None):
        return True
    service = getattr(host, "service", None)
    return bool(service is not None and len(service.work))


def housekeeping_due(interval=0.1, *, now=None):
    """Return True at most once per ``interval`` seconds (or immediately when requested)."""
    global _last_housekeeping, _housekeeping_requested
    current = time.monotonic() if now is None else now
    if _housekeeping_requested or (current - _last_housekeeping) >= interval:
        _last_housekeeping = current
        _housekeeping_requested = False
        return True
    return False


def request_housekeeping():
    """Force the next ``housekeeping_due()`` call to return True immediately."""
    global _housekeeping_requested
    _housekeeping_requested = True


def reset_housekeeping():
    """Reset the housekeeping throttle so the next tick runs housekeeping immediately."""
    global _last_housekeeping, _housekeeping_requested
    _last_housekeeping = 0.0
    _housekeeping_requested = True


def set_held(is_held):
    """Main thread only: pause/resume native immediate timer wake while modal/edit tools hold pump()."""
    global _held
    flag = bool(is_held)
    with _lock:
        if flag == _held:
            return
        _held = flag
        bound = _bound_timer
        already_pending = _pending
    wake_fn, bind_fn = _resolve_native()
    if bind_fn is not None:
        try:
            bind_fn(None if flag else bound)
        except Exception:
            pass
    if not flag and already_pending and wake_fn is not None:
        try:
            wake_fn()
            with _lock:
                _stats["native_wakes"] += 1
        except Exception:
            pass


def set_hook(callback):
    """Register an optional pure-Python wakeup callback (invoked on coalesced wake transitions)."""
    global _hook
    with _lock:
        previous = _hook
        _hook = callback
    return previous


def clear_hook():
    """Clear the pure-Python wakeup callback."""
    return set_hook(None)


def wake():
    """Signal the main thread from any thread. Rapid calls while pending are coalesced."""
    global _pending
    with _lock:
        _stats["requests"] += 1
        if _pending:
            _stats["coalesced"] += 1
            return False
        _pending = True
        _event.set()
        hook = _hook
        is_held = _held
    wake_fn, _ = _resolve_native()
    if wake_fn is not None and not is_held:
        try:
            wake_fn()
            with _lock:
                _stats["native_wakes"] += 1
        except Exception:
            with _lock:
                _stats["fallback_wakes"] += 1
    else:
        with _lock:
            _stats["fallback_wakes"] += 1
    if hook is not None:
        try:
            hook()
        except Exception:
            pass
    return True


def acknowledge():
    """Main thread: consume the pending wakeup flag before draining queues."""
    global _pending
    with _lock:
        was_pending = _pending
        _pending = False
        _event.clear()
        if was_pending:
            _stats["acknowledged"] += 1
        return was_pending


def pending():
    """Return True if work has signaled a wakeup since the last ``acknowledge()``."""
    return _pending


def wait(timeout=None):
    """Pure-Python fallback wait: block until ``wake()`` is called or ``timeout`` expires."""
    return _event.wait(timeout)


def stats():
    """Return a snapshot dict of wakeup coalescing counters."""
    with _lock:
        return dict(_stats)


def reset_stats():
    """Zero wakeup counters (primarily for tests and benchmarks)."""
    with _lock:
        for key in _stats:
            _stats[key] = 0


def _reset_for_tests(*, clear_native_cache=True):
    """Reset module state cleanly between unit tests."""
    global _pending, _held, _active_work, _bound_timer, _hook
    global _native_checked, _native_wake, _native_set_timer, _native_activity
    global _last_housekeeping, _housekeeping_requested
    with _lock:
        _pending = False
        _held = False
        _active_work = False
        _bound_timer = None
        _event.clear()
        _hook = None
        _last_housekeeping = 0.0
        _housekeeping_requested = True
        if clear_native_cache:
            _native_checked = False
            _native_wake = None
            _native_set_timer = None
            _native_activity = None
        for key in _stats:
            _stats[key] = 0
