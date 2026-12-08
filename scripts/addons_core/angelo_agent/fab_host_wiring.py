# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Fab host's default links to the rest of Angelo (fab_host.Host): the native GLB import check, the Session made
from a verified transport, and the transport observation of a connection. No interface text."""
from .fab_catalog import FabError


def native_ready():
    from .blender_asset_commit import native_api
    try:
        native_api('glb')
        return True
    except Exception:
        return False


def session(transport, root):
    if root is None:
        raise FabError('CACHE_UNAVAILABLE')  # Registration owns path preparation, never a draw/pump fallback.
    from . import fab_preferences, ui
    return fab_preferences.create_session(root, transport.account_scope, transport, ui.preferences())


def observe(connection, stop):
    from .fab_browser_transport import BrowserTransport
    return BrowserTransport.observe(connection, stop)


def kept_hint(store=None):
    """``fab_ui._NO_KEPT_SIGN_IN`` now (macOS, Linux): [True] with no kept Fab sign-in, else []; None when unreadable
    or not POSIX (the hint then stays as it was). Re-read after every close: Disconnect erases one (review 16549 M4)."""
    try:
        from . import fab_browser_platform as platform_owner
        if not platform_owner._posix():
            return None
        from .fab_browser_profile import ProfileStore
        return [True] if (store or ProfileStore())._binding() is None else []
    except Exception:   # A hint only.
        return None


def set_hint(value):
    if value is not None:
        from . import fab_ui
        fab_ui._NO_KEPT_SIGN_IN[:] = value


def startup_notice(host):
    """What the Library says before the first Search (macOS, Linux): once, that the last quit erased a sign-in the
    person had open (fab_browser_profile_allocation.note_unfinished); and with no kept sign-in, how to keep the one
    the first Search opens (press Check Sign-in before closing its window: coordinator ruling, 12-01)."""
    try:
        from . import fab_browser_platform as platform_owner
        if not platform_owner._posix():
            return
        from .fab_browser_profile import ProfileStore
        from .fab_browser_profile_allocation import take_unfinished
        store = ProfileStore()
        if take_unfinished(store):
            host.view.update(reason_code='SIGN_IN_UNFINISHED')
        set_hint(kept_hint(store))
    except Exception:   # A notice only: never a reason Fab can't start.
        pass
