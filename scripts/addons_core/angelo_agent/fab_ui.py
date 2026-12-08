# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cached Fab presentation and fenced human actions. The library_host facade owns every Session and job.

Draw helpers never connect, search, read files or start jobs. A returned request number means enqueue only;
existing library job cards report actual import completion. No account identity or private path is shown here.
"""
import json
import re

from . import fab_settings
from .fab_catalog import MAX_RESULTS, MAX_VARIANTS
from .fab_host_state import expired
from .team_library_files import MAX_BYTES
from .ui_text import iface_, n_
from . import grant_guard as _grant_guard  # noqa: E402  (the entry behind a grant: grant_guard.entry)

CONNECTION_ACTIONS = frozenset({'fab_connect', 'fab_disconnect', 'fab_reconnect'})
PREF_OPERATORS = {name: ('fab_connection', 'EXEC_DEFAULT', 'request') for name in CONNECTION_ACTIONS}
STATUS = {
    'disconnected': n_('Not connected to Fab'), 'connecting': n_('Opening Fab…'),
    'sign_in_required': n_('Finish signing in to Fab'), 'verifying': n_('Checking Fab sign-in…'),
    'connected': n_('Connected to Fab'), 'disconnecting': n_('Disconnecting Fab…'),
    'cleanup_required': n_('Fab could not finish disconnecting'), 'error': n_('Fab needs attention'),
    'unavailable': n_('Fab is unavailable'),
}
REASONS = {
    'LIVE_CONNECTOR_UNAVAILABLE': n_('The Fab connection is not ready.'),
    'BROWSER_REQUIRED': n_("Fab opens in Google Chrome, which isn't installed on this computer. Install it, then search "
                           "again."),
    'CHROME_UNVERIFIED': n_("Google Chrome's signature couldn't be verified. Reinstall Google Chrome, then try again."),
    'CHROMIUM_CHANGED': n_('Chromium changed after Angelo started. Restart Angelo to use it with Fab.'),
    'CHROMIUM_NOT_RECORDED': n_('Chromium was installed after Angelo started. Restart Angelo to use it with Fab.'),
    'CHROMIUM_UNVERIFIED': n_("This Chromium has no code signature, so Fab can't confirm what runs. Use Google Chrome with Fab."),
    'PLATFORM_UNAVAILABLE': n_('Fab is not available on this platform.'),
    'DISPLAY_UNSAFE': n_("Fab couldn't confirm this desktop's display is safe to use, so it didn't open the browser."),
    'DISPLAY_CHANGED': n_("This desktop's display changed while Fab was opening, so Fab closed its browser. Try again."),
    'SIGN_IN_REQUIRED': n_('After you sign in, press Check Sign-in before closing the Fab window.'),
    'SIGN_IN_FIRST': n_('After you sign in, press Check Sign-in before closing the Fab window.'),
    'SIGN_IN_UNFINISHED': n_("Angelo quit before Check Sign-in, so your Fab sign-in wasn't kept. Sign in again, and "
                             "press Check Sign-in before closing the Fab window."),
    'CONNECT_CLICK_REQUIRED': n_("Press Search to connect Fab: Enter alone never opens a sign-in."),
    'ACCOUNT_UNVERIFIED': n_('Sign in in the Fab window that opens, then press Check Sign-in.'),
    'ACCOUNT_CHANGED': n_('The Fab account changed. Search and choose the asset again.'),
    'AUTH_REQUIRED': n_('Connect your Fab account to continue.'),
    'CANCELLED': n_('The Fab action stopped.'),
    'SIGN_IN_WINDOW_CLOSED': n_("The Fab sign-in window closed before Check Sign-in, so nothing was kept. Sign in "
                                "again, and press Check Sign-in before you close that window."),
    'EXPIRED': n_('This Fab choice expired. Search and choose it again.'),
    'SERVICE_UNAVAILABLE': n_("Fab couldn't finish this action. Try again."),
    'METADATA_UNAVAILABLE': n_('Fab has not provided the details needed to add this asset.'),
    'SELECTION_REQUIRED': n_('Choose an asset and a version before adding it.'),
    'VARIANT_UNAVAILABLE': n_('This version is no longer available. Choose another version.'),
    'UNSUPPORTED_FORMAT': n_("This asset has no download on Fab in a format Angelo can add yet."),
    'PURCHASE_REQUIRED': n_('This asset is paid. Buy it on Fab, then add it here.'),
    'ACQUISITION_REQUIRED': n_('Add this asset to your Fab library before importing it.'),
    'DOWNLOAD_PERMISSION_UNKNOWN': n_('Fab has not confirmed permission to download this asset.'),
    'IMPORT_CLEANUP_REQUIRED': n_('Fab import cleanup is incomplete. New imports are blocked.'),
    'LICENSE_UNVERIFIED': n_('The license has not been confirmed.'),
    'DOWNLOAD_LIMIT': n_('This file exceeds the supported download size.'),
    'DOWNLOAD_FAILED': n_('The Fab download failed. Try again.'),
    'CACHE_UNAVAILABLE': n_("The Fab download couldn't be stored on this computer."),
    'IMPORT_FAILED': n_("The Fab asset couldn't be added. Check the scene before trying again."),
    'CLEANUP_REQUIRED': n_('Fab could not finish disconnecting. Try Disconnect again.'),
    'PROFILE_RECOVERY_REQUIRED': n_('Fab needs help recovering this browser profile. Contact support.'),
    'UNDO_REQUIRED': n_('Enable Global Undo and set Undo Steps above zero before importing an asset.'),
    'IMPORT_UNAVAILABLE': n_('Fab imports are not available in this build.'),
}
ACCESS = {'unverified': n_('Access not confirmed'), 'owned': n_('In your Fab library'), 'free': n_('Free'),
          'purchase_required': n_('Purchase required'), 'acquisition_required': n_('Add to your Fab library first'),
          'unavailable': n_('Access unavailable')}
GENERATION = re.compile(r'[0-9a-f]{32}\Z')
LICENSE_NAMES = {'Fab Standard': n_('the Fab Standard License'), 'CC-BY-4.0': n_('the CC BY 4.0 license')}


def acquisition_note(license):
    """What adding a listing that is not yet in the person's Fab library also does, wherever it is offered (the details
    footer, the agent's approval card): it joins their library, accepting its license."""
    return iface_('Also adds it to your Fab library, accepting {license}.',
                  license=iface_(LICENSE_NAMES.get(license, n_('its Fab license'))))


def snapshot():
    """The facade's bounded public memory snapshot; no second cache or transport is constructed here."""
    from . import library_host
    read = getattr(library_host, 'fab_snapshot', None)
    value = read() if callable(read) else None
    return value if isinstance(value, dict) and type(value.get('version')) is int and value['version'] == 1 else None


def epoch(view):
    if not isinstance(view, dict):
        return None
    generation, request = view.get('generation'), view.get('request_id')
    if ((generation is not None and (not isinstance(generation, str) or not GENERATION.fullmatch(generation)))
            or type(request) is not int or request < 0):
        return None
    return generation, request


def reason(code):
    return iface_(REASONS.get(code, REASONS['SERVICE_UNAVAILABLE']))


def status(view):
    view = view or {}
    state = 'error' if view.get('reason_code') == 'PROFILE_RECOVERY_REQUIRED' else view.get('status')
    return iface_(STATUS.get(state, STATUS['unavailable']))


def items(view):
    rows = (view or {}).get('items', [])
    return rows if isinstance(rows, list) and len(rows) <= MAX_RESULTS else []


def variants(view):
    rows = (view or {}).get('variants', [])
    return rows if isinstance(rows, list) and len(rows) <= MAX_VARIANTS else []


def selected(view):
    row = (view or {}).get('selected_item')
    return row if isinstance(row, dict) and row.get('id') == view.get('selected_item_id') else None


def choice(view, identity):
    return next((row for row in variants(view) if isinstance(row, dict) and row.get('id') == identity), None)


def ticket(view, item_id, variant_id=None):
    held = epoch(view)
    return (*held, item_id, variant_id) if held is not None else None


def matches(view, value):
    return (isinstance(value, (tuple, list)) and len(value) == 4 and type(value[1]) is int and epoch(view) is not None
            and tuple(value[:2]) == epoch(view))


def size_text(variant):
    """Exact observed bytes, or an explicit existing admission maximum; never an estimated exact size."""
    size, maximum = variant.get('size_bytes'), variant.get('maximum_bytes')
    if type(maximum) is not int or not 0 < maximum <= MAX_BYTES['model']:
        return None
    if size is not None:
        if type(size) is not int or not 0 < size <= maximum:
            return None
        return iface_('Download: {bytes} bytes', bytes=format(size, ','))
    return iface_('Download size not stated; at most {bytes} bytes.', bytes=format(maximum, ','))


def can_select(view, variant):
    item = selected(view)
    return bool(item and view.get('status') == 'connected' and item.get('import_ready') is True
                and item.get('license') in ('Fab Standard', 'CC-BY-4.0') and item.get('access') in ('owned', 'free')
                and variant and variant.get('supported') is True and size_text(variant) is not None)


def will_add(view):
    """The version Add to scene adds: the chosen one, else the first the person may choose. Not in their Fab library
    yet, it is the first that becomes choosable once it is (the same item-level facts; _carry_add picks it then)."""
    chosen = choice(view, (view or {}).get('selected_variant_id'))
    if chosen is not None and can_select(view, chosen):
        return chosen
    item = selected(view)
    pending = bool(item and (view or {}).get('reason_code') == 'ACQUISITION_REQUIRED'
                   and item.get('license') in ('Fab Standard', 'CC-BY-4.0'))
    return next((row for row in variants(view) if can_select(view, row) or pending and isinstance(row, dict)
                 and row.get('supported') is True and size_text(row) is not None), None)


def can_use(view):
    variant = choice(view, (view or {}).get('selected_variant_id'))
    return bool(view and view.get('import_ready') is True and can_select(view, variant))


def connection_request(action, expected):
    return json.dumps([action, *expected], separators=(',', ':'))


def run_connection_request(window, request):
    try:
        value = json.loads(request)
    except (TypeError, ValueError):
        return False
    if not isinstance(value, list) or len(value) != 3:
        return False
    return connection_action(value[0], window, value[1:])


run_connection_request = _grant_guard.entry(run_connection_request)


def connection_action(action, window, expected):
    """A stale Preferences hit cannot connect/disconnect a replacement runtime or request."""
    from . import library_host
    view = snapshot()
    if (not isinstance(action, str) or action not in CONNECTION_ACTIONS or epoch(view) is None or not isinstance(expected, (tuple, list))
            or len(expected) != 2 or type(expected[1]) is not int or tuple(expected) != epoch(view)):
        return False
    if action == 'fab_reconnect':
        return sign_in_again(window, expected)
    if ((view or {}).get('can_connect' if action == 'fab_connect' else 'can_disconnect') is not True
            or (action == 'fab_connect' and expired(view))):
        return False
    request = getattr(library_host, action)(window)
    if action == 'fab_disconnect' and type(request) is int and request >= 0:
        _PENDING.clear()   # Disconnect ends a waiting search too: never run on a later connection (review 53cf900829f).
    return type(request) is int and request >= 0


_PENDING = []   # A search asked for before Fab was connected: run once the connection is ready (resume_pending).


_CLICK = []   # The view epoch in which Enter asked for a connection that only a click may start (search).
_NO_KEPT_SIGN_IN = []   # [True] when Angelo started with no kept Fab sign-in (fab_host._startup_notice).


def _retry_view(view):
    """Fab is idle and a click may start it: disconnected, or a failed open the person can retry."""
    return (view.get('status') in ('disconnected', 'error') and view.get('can_connect') is True
            and view.get('can_search') is not True and not expired(view))


def shown_reason(view):
    """The reason the panel shows: the host's, else BROWSER_REQUIRED while Fab is idle and no browser it can open is
    installed (fab_browser_presence), so a person without one learns it before searching. A failed open's
    BROWSER_REQUIRED clears once a browser is found (installed meanwhile): Search then retries. Enter that could not
    start a connection says a click is needed (CONNECT_CLICK_REQUIRED)."""
    view = view or {}
    code = view.get('reason_code')
    if (code is None and view.get('status') == 'disconnected') or code == 'BROWSER_REQUIRED':
        from . import fab_browser_presence, library_host
        missing = fab_browser_presence.missing()
        if fab_browser_presence.probing():
            library_host._wake()   # Main thread (a draw): the Library redraws when the answer lands.
        if code is None and missing is True:
            return 'BROWSER_REQUIRED'
        if code == 'BROWSER_REQUIRED' and missing is False and _retry_view(view):
            code = None   # Installed since the failed open: Search tries again.
    if code is None and _CLICK and _CLICK[0] == epoch(view) and _retry_view(view):
        return 'CONNECT_CLICK_REQUIRED'
    if code is None and _NO_KEPT_SIGN_IN and view.get('status') == 'disconnected':
        return 'SIGN_IN_FIRST'   # Before the sign-in window opens: how to keep it (coordinator ruling, 12-01).
    return code


def can_start(view):
    """Search may also start the connection: a kept sign-in resumes on its own, a new one opens Fab's sign-in, and
    after a failed open the same Search tries again (review SHOULD: the copy said to search again, the gate refused)."""
    return bool(view) and (view.get('status') == 'connected' or view.get('can_search') is True or _retry_view(view))


def search(window, query, expected):
    from . import library_host
    view = snapshot()
    if (not can_start(view) or epoch(view) is None
            or not isinstance(expected, (tuple, list)) or tuple(expected) != epoch(view) or not isinstance(query, str)
            or not 1 <= len(query) <= 200 or not query.isprintable()):
        return False
    if _retry_view(view):
        request = library_host.fab_connect(window)   # Refused outside a click's grant (Enter): said, not silent.
        if type(request) is int and request >= 0:
            _PENDING[:] = [query]
            _CLICK.clear()
            return True
        _CLICK[:] = [epoch(view)]
        return False
    _PENDING.clear()
    request = library_host.fab_search(window, query, limit=8)
    return type(request) is int and request >= 0


def sign_in_again(window, expected):
    """Sign in to Fab: in this ticketed click, close the expired kept sign-in and open Fab's sign-in window as one
    worker job (library_host.fab_reconnect); never a silent login, never a second step a later timer has no grant for."""
    from . import library_host
    view = snapshot()
    if not expired(view) or epoch(view) is None or not isinstance(expected, (tuple, list)) or tuple(expected) != epoch(view):
        return False
    request = library_host.fab_reconnect(window)
    if type(request) is not int or request < 0:
        return False   # The search asked for before stays pending: it runs once the new sign-in connects.
    _PAYING.clear()
    _AUTO.clear()
    return True


_PAYING = set()   # Buy on Fab: the listings waiting for the person to finish buying them on Fab.
# Add to scene's click until its version is added: one dict, bound to what the person saw and where it was pressed:
# the listing's facts, the version, the request its click (or its own lookup and select) left, and the scene. The
# window, area and region are kept as pointers, never the wrappers: a wrapper kept across ticks outlives a closed
# window (the review of 6254b053a1c, MUST-2's class), so each tick resolves them again (``_live_place``).
_AUTO = []


def _scene(window):
    return getattr(getattr(window, 'scene', None), 'session_uid', None)


def _facts(item):
    """The listing facts the person reviewed beside Add to scene (its access may change: the add itself changes it)."""
    return tuple((item or {}).get(key) for key in ('id', 'title', 'author', 'license'))


def add_to_scene(window, area, region, value):
    """One click: add the asset to the person's Fab library when it is not there (the click accepts its license, as the
    button says), then choose its GLB and add it to the scene (resume_pending carries it through)."""
    view = snapshot()
    item = selected(view)
    if not isinstance(value, (tuple, list)) or len(value) != 4 or area is None or region is None:
        return False
    if view.get('reason_code') == 'PURCHASE_REQUIRED':
        # Buy on Fab: that listing comes forward to buy; once it is theirs the read finishes and its details show.
        if not lookup(window, value, 'buy'):
            return False
        _PAYING.add(value[2])
        return True   # Nothing is added by itself: once it is theirs, its details show and they press Add to scene.
    elif type(value[3]) is not str:
        return False   # Add to scene names the version its details drew (review 96230c5f71d MUST 1).
    elif item is None or item['id'] != value[2] or not matches(view, value):
        return False
    elif (view.get('reason_code') == 'ACQUISITION_REQUIRED'
          and not lookup(window, value, ('add', item.get('license'), item.get('title'), item.get('author'),
                                          value[3]))):   # Bound to what the person reviewed: facts and version.
        return False
    _AUTO[:] = [dict(item=value[2], window=window.as_pointer(), area=area.as_pointer(), region=region.as_pointer(),
                     wanted=value[3], armed=False, facts=_facts(item), scene=_scene(window),
                     request=(snapshot() or {}).get('request_id'))]
    return True


def _live_place(window_pointer, area_pointer, region_pointer):
    """The window, area and region the add began in, resolved from their pointers now (live_windows), or Nones: a
    wrapper kept across ticks outlives a closed window (the review of 6254b053a1c, MUST-2's class)."""
    import bpy
    from . import live_windows
    window = live_windows.find(bpy.context.window_manager, live_windows.Address(window_pointer))   # As _AUTO holds it.
    area = next((a for a in live_windows.areas(window) if a.as_pointer() == area_pointer), None) if window else None
    region = next((r for r in area.regions if r.as_pointer() == region_pointer), None) if area else None
    return (window, area, region) if region is not None else (None, None, None)


def _carry_add(view):
    """Main-thread tick for Add to scene: choose the GLB, then add it; any refusal ends it (its reason shows). It ends
    too when anything moved under it: another request (a replacement lookup, other work), the scene, or the listing's
    facts the person reviewed: they press Add to scene again (2.2.0 review cbdf2457b24)."""
    click = _AUTO[0]
    item_id, wanted = click['item'], click['wanted']
    window, area, region = _live_place(click['window'], click['area'], click['region'])
    if region is None:
        _AUTO.clear()   # Its window, area or region closed while it waited: nothing to add it into.
        return True
    item = selected(view)
    if view.get('lookup_status') == 'loading' and view.get('request_id') == click['request']:
        return False
    _PAYING.discard(item_id)
    if (view.get('lookup_status') != 'ready' or item is None or item['id'] != item_id
            or view.get('reason_code') not in (None, 'SELECTION_REQUIRED') or view.get('request_id') != click['request']
            or _scene(window) != click['scene'] or _facts(item) != click['facts']):
        _AUTO.clear()
        return True
    chosen = choice(view, view.get('selected_variant_id'))
    rows = [row for row in variants(view) if can_select(view, row)]
    if ((not rows or rows[0]['id'] != wanted) if chosen is None else chosen['id'] != wanted):
        _AUTO.clear()   # Not the version the person saw on the button: they choose again.
        return True
    if can_use(view):
        _AUTO.clear()
        return use(window, area, region, ticket(view, item_id, chosen['id']))
    # Not usable yet: choose it (again). A finished add leaves its version chosen but no longer import-ready (the host
    # arms one import per choice), so a second Add to scene chooses it again; a choice that is refused, or that leaves
    # it still unusable, ends the add with its reason showing: never a wait without end (2.2.0 audit P1-12).
    target = chosen['id'] if chosen is not None else rows[0]['id'] if rows else None
    if click['armed'] or target is None or not select(window, ticket(view, item_id, target)):
        _AUTO.clear()
        return True
    click.update(armed=True, request=(snapshot() or {}).get('request_id'))   # Its own select's request.
    return True


def working(view):
    """What Fab is busy with for the person, as the results space's spinner line; None when idle."""
    view = view or {}
    if view.get('status') == 'sign_in_required':
        return None   # Waiting for the person, not working: the panel's notice says what to do (fab_overlay_notice).
    if view.get('status') in ('connecting', 'verifying') or (_PENDING and view.get('status') == 'disconnected'):
        return n_('Connecting to Fab…')
    if view.get('search_status') == 'searching' or (_PENDING and view.get('status') == 'connected'):
        return n_('Searching Fab…')
    if view.get('lookup_status') == 'loading':
        if view.get('selected_item_id') in _PAYING:   # Only that listing's read (2.2.0 audit P2: never a free one's).
            return n_('This asset is paid. Buy it on Fab, then add it here.')
        return n_('Adding it to your Fab library…') if _AUTO else n_('Getting asset details…')
    if _AUTO:
        return n_('Adding it to your scene…')
    return None


def resume_pending():
    """Main-thread tick: the search asked for before connecting runs once Fab is connected; a failed or abandoned
    connection drops it (signing in first keeps it: Check Sign-in then runs it)."""
    from . import library_host
    view = snapshot() or {}
    if _PAYING and (view.get('lookup_status') != 'loading' or view.get('selected_item_id') not in _PAYING):
        _PAYING.clear()   # The purchase's read ended: its details (and Add to scene) or its reason show.
    if _AUTO:
        return _carry_add(view)
    if not _PENDING:
        return False
    if view.get('status') == 'connected' and view.get('can_search') is True:
        query = _PENDING.pop()
        request = library_host.fab_search(None, query, limit=8)
        return type(request) is int and request >= 0
    if (view.get('status') in ('unavailable', 'cleanup_required', 'disconnecting')
            or (view.get('status') == 'error' and not (_retry_view(view) or expired(view)))):
        _PENDING.clear()   # A failed open the person can retry keeps it: Try Again or Sign in to Fab then runs it.
    return False


def lookup(window, value, show=False):
    """Read a result's listing again; ``show``: then bring that listing forward so the person can add it on Fab."""
    from . import library_host
    view = snapshot()
    if not matches(view, value) or not any(row.get('id') == value[2] for row in items(view)):
        return False
    request = library_host.fab_lookup(window, value[2], show)
    accepted = type(request) is int and request >= 0
    if accepted:   # This read replaces any other: a purchase wait belongs only to the listing it was pressed for.
        _PAYING.intersection_update({value[2]} if show == 'buy' else ())
    return accepted


def select(window, value):
    from . import library_host
    view = snapshot()
    if (not matches(view, value) or not selected(view) or selected(view)['id'] != value[2]
            or not can_select(view, choice(view, value[3]))):
        return False
    return library_host.fab_select(window, value[2], value[3],
        expected_generation=value[0], expected_request_id=value[1]) is True


def use(window, area, region, value, *, at=None):
    from . import library_host
    view = snapshot()
    if (not matches(view, value) or not can_use(view) or view['selected_item_id'] != value[2]
            or view['selected_variant_id'] != value[3] or window is None or area is None or region is None):
        return False
    request = library_host.fab_use(window, area, region, value[2], value[3],
        expected_generation=value[0], expected_request_id=value[1], at=at)
    return type(request) is int and request >= 0


def connect_label(view):
    if expired(view):
        return n_('Sign in to Fab')
    return n_('Check Sign-in') if (view or {}).get('status') == 'sign_in_required' else n_('Connect Fab')


def preferences_section(preferences):
    view = snapshot()
    rows = fab_settings.section(preferences)['rows']
    buttons = []
    connect = 'fab_reconnect' if expired(view) else 'fab_connect'
    for action, field, label in [(connect, 'can_connect', connect_label(view)),
                                 ('fab_disconnect', 'can_disconnect', n_('Disconnect'))]:
        if view and view.get(field) is True and epoch(view) is not None:
            buttons.append((iface_(label), action, connection_request(action, epoch(view)), 'secondary'))
    lines = [reason(view['reason_code'])] if view and view.get('reason_code') else []
    rows.insert(0, {'kind': 'connection', 'name': 'Fab', 'lines': lines, 'buttons': buttons,
                   'chip': (status(view), 'teal' if view and view.get('status') == 'connected' else 'muted',
                            bool(view and view.get('status') in ('connecting', 'verifying', 'disconnecting')))})
    return {'title': 'Fab', 'description': iface_('Find assets on Fab and review a version before adding it.'), 'rows': rows}


def draw_preferences(layout, preferences):
    """Native fallback uses the same cached facts and existing saved preference as the canvas page."""
    section = preferences_section(preferences)
    box = layout.box()
    box.label(text=section['title'], translate=False)
    row = section['rows'][0]
    box.label(text=row['chip'][0], translate=False)
    from .text_layout import label_rows
    for text in row['lines']:
        for line in label_rows(text):
            box.label(text=line, translate=False)
    for label, action, expected, _style in row['buttons']:
        operator = box.operator('angelo.fab_connection', text=label, translate=False)
        operator.request = expected
    box.prop(preferences, fab_settings.NAME)
