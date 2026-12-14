# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Background startup load and periodic refresh for the signed remote model catalog (``model_catalog_feed``).

Logic is host-testable without ``bpy`` at module import. On add-on startup, ``load_startup`` loads
and re-verifies any cached ``model-catalog.json`` from Angelo's state directory so Media Studio and
Generation Flows have the latest verified models and pricing immediately, even while offline. After
``STARTUP_DELAY`` seconds (and every ``REFRESH_INTERVAL`` thereafter), a single daemon thread fetches
``https://angelo.studio/catalog/v1/models.json`` via ``app_http`` (respecting system proxy,
``ExtraCACertificates``, ``--offline-mode``, ``ANGELO_OFFLINE``, ``ANGELO_TEST_ISOLATED``, and
managed policy ``DisableUpdateCheck``), verifies the Ed25519 signature and anti-rollback sequence,
caches it atomically, and redraws open Media Studio views. Any error fails closed while keeping the
last verified catalog active.
"""

import threading
import time

from . import managed_policy, model_catalog_feed, product_env, update_feed

STARTUP_DELAY = 25.0
REFRESH_INTERVAL = 6 * 3600.0
DELAY_VARIABLE = "MODEL_CATALOG_DELAY"

_lock = threading.Lock()
_busy = None
_started = None
_loaded = False
_last_attempt = 0.0
_pending_redraw = False
last_error = ""


def _directory():
    from .ui import state_directory
    return state_directory()


def explicit_offline(bpy_mod):
    """True when Blender was started with ``--offline-mode``."""
    app = getattr(bpy_mod, "app", None)
    return bool(app and getattr(app, "online_access_override", False) and not getattr(app, "online_access", True))


def enabled(bpy_mod):
    """Whether this Blender session runs background catalog sync (interactive, non-automation window)."""
    app = getattr(bpy_mod, "app", None)
    if app is None or getattr(app, "background", False):
        return False
    from .app_notices import automation_off
    return not automation_off()


def load_startup(directory, *, keys=None, now=None):
    """Load and activate a verified cached catalog on disk, or return None cleanly."""
    if not directory:
        return None
    cached = model_catalog_feed.load_cached(directory, keys=keys, now=now)
    if cached is not None:
        model_catalog_feed.set_active_catalog(cached)
    return cached


def refresh_now(directory, *, policy=None, is_offline=False, transport=None, keys=None, now=None, environ=None):
    """Fetch, verify, cache, and activate the remote catalog; fails closed preserving any active cache."""
    global last_error
    if is_offline:
        return None
    resolved_policy = managed_policy.current() if policy is None else policy
    try:
        catalog = model_catalog_feed.fetch_and_cache(
            directory, transport=transport, keys=keys, now=now, environ=environ, policy=resolved_policy,
        )
    except (model_catalog_feed.CatalogFeedError, OSError, RuntimeError, ValueError) as error:
        last_error = str(error)
        return None
    if catalog is not None:
        model_catalog_feed.set_active_catalog(catalog)
        last_error = ""
    return catalog


def start_refresh(directory=None, *, policy=None, is_offline=False, transport=None, keys=None, now=None, environ=None):
    """Start at most one daemon worker thread to refresh the remote catalog; returns True if started."""
    global _busy, _last_attempt
    with _lock:
        if _busy is not None and _busy.is_alive():
            return False
        target_dir = _directory() if directory is None else directory
        resolved_policy = managed_policy.current() if policy is None else policy
        _last_attempt = time.monotonic()

        def work():
            global _pending_redraw
            catalog = refresh_now(
                target_dir, policy=resolved_policy, is_offline=is_offline,
                transport=transport, keys=keys, now=now, environ=environ,
            )
            if catalog is not None:
                with _lock:
                    _pending_redraw = True

        worker = threading.Thread(target=work, name="angelo-model-catalog-sync", daemon=True)
        try:
            worker.start()
        except RuntimeError as error:
            global last_error
            last_error = "thread:" + type(error).__name__
            return False
        _busy = worker
        return True


def _redraw_studio():
    try:
        import sys
        studio = sys.modules.get(__package__ + ".studio")
        if studio is not None and callable(getattr(studio, "redraw", None)):
            studio.redraw()
    except Exception:
        pass


def tick():
    """Persistent main-thread timer: activates cached catalog once, refreshes in background when due."""
    global _loaded, _pending_redraw
    import bpy
    if not enabled(bpy):
        return 30.0
    with _lock:
        redraw_needed = _pending_redraw
        _pending_redraw = False
    if redraw_needed:
        _redraw_studio()
    if not _loaded:
        _loaded = True
        try:
            if load_startup(_directory()) is not None:
                _redraw_studio()
        except OSError:
            pass
    with _lock:
        busy = _busy is not None and _busy.is_alive()
    if busy:
        return 2.0
    now = time.monotonic()
    delay = float(product_env.get(DELAY_VARIABLE, default=STARTUP_DELAY))
    if _started is None or now - _started < delay:
        return 2.0
    if not update_feed.load_keys():
        return 3600.0
    if not explicit_offline(bpy) and (_last_attempt == 0.0 or now - _last_attempt >= REFRESH_INTERVAL):
        policy = managed_policy.current()
        if model_catalog_feed.catalog_url(policy=policy):
            start_refresh(policy=policy, is_offline=False)
            return 2.0
    return 60.0


def register():
    global _started, _loaded, _last_attempt, _pending_redraw, last_error
    import bpy
    _started = time.monotonic()
    _loaded = False
    _last_attempt = 0.0
    _pending_redraw = False
    last_error = ""
    if not bpy.app.background:
        try:
            load_startup(_directory())
            _loaded = True
        except OSError:
            pass
        if not bpy.app.timers.is_registered(tick):
            bpy.app.timers.register(tick, first_interval=2.0, persistent=True)


def unregister():
    global _started, _loaded, _last_attempt, _pending_redraw, last_error
    import bpy
    if bpy.app.timers.is_registered(tick):
        bpy.app.timers.unregister(tick)
    _started = None
    _loaded = False
    _last_attempt = 0.0
    _pending_redraw = False
    last_error = ""
    model_catalog_feed.reset_active_catalog()
