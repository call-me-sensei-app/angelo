# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Main-thread glue for the person's own model servers (personal endpoints) in AI Providers.

Contract: doc/angelo/ai_providers.rst, "Personal model servers". ``ui`` stays the
owner of connections, in-memory keys and controllers. This module owns:

* the personal endpoints of this profile (``personal_endpoints``, read again when
  its file changes, ``refresh``) and their connections
  (``endpoint_connections.personal_records``), which run only while the policy
  allows personal connections (``connection_access.personal_allowed``): when it
  stops, what runs on them ends, as for every personal connection;
* each endpoint's optional key: typed when the server is added (``add``), kept
  in the OS key store through the ``saved_keys`` worker under the endpoint's own
  slot (``endpoint_connections.personal_key_identity``) with the route it was
  given for (``endpoint_routes``), and mirrored into ``ui._memory_keys`` for the
  endpoint's connection;
* finding a server's models before it is added (``start_discovery``), and Test
  connection (``endpoint_check``), both off the main thread; a new server is
  tested as soon as it is added.

Nothing here does network or key-store I/O on the main thread; draw code only reads.
"""

import threading
import time

from . import (credential_binding, endpoint_capabilities, endpoint_connections, endpoint_routes, grant_guard,
               personal_endpoints)
from .display_text import Text
from .endpoint_connections import PERSONAL_CONTEXT, needs_key, personal_key_identity
from .ui_text import n_

READY = n_("Available in chat")
LOADING_KEY = n_("Loading your saved key…")
NEEDS_KEY = n_("Open Manage… and enter the key for {endpoint} again")
OFF = n_("Your organization allows only its Angelo team connections.")
LEFT_OUT = n_("Some of your saved model servers can't be used by this version of Angelo ({count} left out).")
KEY_LABEL = "Angelo personal model server key"   # i18n: label of the OS key-store item; product and kind only.
CONTEXT_TOKENS = PERSONAL_CONTEXT   # The context Test connection checks a personal server holds, per agent runtime.

_endpoints = ()      # The usable personal endpoints, as last read.
_left_out = 0        # Stored entries that are not usable.
_signature = False   # The file's signature at the last read (False: never read).
_records = {}        # Connection id -> record.
_allowed = False     # Whether the policy allowed personal connections at the last refresh.
_keys = {}           # Endpoint id -> its key, in memory.
_routes = {}         # Endpoint id -> the normalized route its key in memory was bound to (endpoint_routes.route).
_attempted = set()   # Endpoint ids whose saved key was asked for (once, without a prompt).
_loading = set()     # Endpoint ids whose saved key is being read.
_checks = {}         # Endpoint id -> endpoint_check.Report (the last Test connection).
_running = set()     # Endpoint ids whose Test connection runs.
_steps = {}          # Endpoint id -> (Text, monotonic start): the running check's current step, set by its thread.
_discovery = {}      # Token -> ("running", None) | ("done", [model names]) | ("failed", Text)
_discovery_images = {}   # Token -> {model_id: bool}: image support advertised in /v1/models.
_finished = []       # ("check", endpoint id, report) and ("models", token, outcome) from threads, applied by ``pump``.
_lock = threading.Lock()


def _ui():
    from . import ui
    return ui


def _directory():
    return _ui().connection_directory()


def records():
    return dict(_records)


def find(identity):
    return _records.get(identity)


def endpoints():
    return _endpoints


def left_out():
    return _left_out


def allowed():
    return _allowed


def has_key(endpoint_id):
    return bool(_keys.get(endpoint_id))


def _policy_allows():
    from .connection_access import personal_allowed
    return personal_allowed()


def refresh(ui=None, force=False):
    """Read the file again when it changed, apply the policy, and recompute the connections; True when anything
    changed. A connection that is gone, or that the policy no longer allows, has its key leave the runtimes and what
    runs on it ends (``endpoint_ui.withdraw_connection``)."""
    global _endpoints, _left_out, _signature, _records, _allowed
    ui = ui or _ui()
    signature = personal_endpoints.signature(_directory())
    allowed_now = _policy_allows()
    if not force and signature == _signature and allowed_now == _allowed:
        return False
    if force or signature != _signature:
        _endpoints, _left_out, _state = personal_endpoints.load(_directory())
        _signature = signature
    _allowed = allowed_now
    endpoint_connections.set_personal(_endpoints, _allowed)
    previous, _records = _records, endpoint_connections.personal_records(_endpoints)
    from .endpoint_ui import withdraw_connection
    present = {e.id for e in _endpoints}
    for endpoint_id in [e for e in list(_keys) if e not in present]:
        _keys.pop(endpoint_id, None)
        _routes.pop(endpoint_id, None)
    for endpoint in _endpoints:
        if endpoint.id in _keys and endpoint_routes.change(_routes.get(endpoint.id), endpoint) is not None:
            _keys.pop(endpoint.id, None)
            _routes.pop(endpoint.id, None)
            _checks.pop(endpoint.id, None)
            endpoint_capabilities.clear_detected(endpoint.id)
            for record in _endpoint_records(endpoint.id):
                withdraw_connection(ui, record["id"])
    for identity in previous.keys() - _records.keys():
        withdraw_connection(ui, identity)
    if _allowed:
        for endpoint_id in present & set(_keys):
            _mirror(ui, endpoint_id)
    else:
        for identity in _records:
            withdraw_connection(ui, identity)
    _load_missing()
    return True


def _endpoint_records(endpoint_id):
    return [r for r in _records.values() if r["endpoint"] == endpoint_id]


def _mirror(ui, endpoint_id):
    key = _keys[endpoint_id]
    for record in _endpoint_records(endpoint_id):
        if ui._memory_keys.get(record["id"]) != key:
            try:
                ui.replace_connection_key(record, key)
            except (ValueError, RuntimeError):
                pass   # A turn runs on it: the next refresh applies the key.


def _vault():
    from . import saved_keys_ui
    return saved_keys_ui._vault


def _load_missing():
    """Ask the key store once for each keyed endpoint's saved key, without a prompt (``key_loaded`` applies it)."""
    if not _allowed:
        return
    vault = _vault()
    if vault is None:
        return   # The store opens later: asked again at the next pump.
    for endpoint in _endpoints:
        if endpoint.credential != "member_key" or endpoint.id in _keys or endpoint.id in _attempted:
            continue
        slot = personal_key_identity(endpoint.id)
        if vault.busy(slot):
            continue
        _attempted.add(endpoint.id)
        if vault.stored.get(slot) is not False:
            _loading.add(endpoint.id)
            vault.load(slot)


def key_loaded(ui, identity, kind, outcome, secret):
    """A finished key-store operation for ``identity``; True when it was a personal endpoint's key slot."""
    endpoint = next((e for e in _endpoints if personal_key_identity(e.id) == identity), None)
    if endpoint is None:
        return False
    if kind == "load":
        _loading.discard(endpoint.id)
        if outcome == "loaded" and secret and not _keys.get(endpoint.id):
            kept, key = endpoint_routes.read(secret)
            if key is not None and endpoint_routes.change(kept, endpoint) is None:   # Only along its own route.
                route = endpoint_routes.route(endpoint)
                try:
                    key = credential_binding.clean_key(key, route=route, endpoint=endpoint)
                except ValueError:
                    return True
                _keys[endpoint.id], _routes[endpoint.id] = key, route
                if _allowed:
                    _mirror(ui, endpoint.id)
    return True


def reason(record):
    """Why this personal connection can't be used now (a ``Text``), or ""."""
    if not _allowed:
        from . import managed_policy
        return managed_policy.personal_refusal(managed_policy.current(), False) or Text(OFF)
    endpoint = endpoint_connections.find_personal(record.get("endpoint")) if record else None
    if endpoint is None:
        return Text(endpoint_connections.PERSONAL_REMOVED)
    if not needs_key(endpoint.credential) or _keys.get(endpoint.id):
        return ""
    return Text(LOADING_KEY) if endpoint.id in _loading else Text(NEEDS_KEY, endpoint=endpoint.name)


def ready(record):
    if reason(record):
        return False
    endpoint = endpoint_connections.find_personal(record["endpoint"])
    return not needs_key(endpoint.credential) or bool(_ui()._memory_keys.get(record["id"]))


def status(record):
    return reason(record) or Text(READY)


def send_refusal(mode, connection_id):
    """Why a request may not start on personal connection ``connection_id`` now, or None (``endpoint_ui``)."""
    record = _records.get(connection_id)
    return (reason(record) or None) if record is not None else Text(endpoint_connections.PERSONAL_REMOVED)


def add(name, address, format_id, models, key="", remember=True, bound_route=None, model_images=None):
    """Add a server the person described; its id. Raises ``ValueError`` (a ``Text``) or ``StoreError``."""
    if not _policy_allows():
        from . import managed_policy   # Not signed in to the team yet: to sign in (int29 review N1, int30 N2).
        raise ValueError(managed_policy.personal_refusal(managed_policy.current(), False) or Text(OFF))
    target = credential_binding.personal_discovery_route(address)
    if key and key.strip():
        bound = target if bound_route is None else bound_route
        key = credential_binding.enforce_binding(key, bound, target)
    else:
        key = ""
    entry = personal_endpoints.describe(name, address, format_id, models, bool(key), model_images=model_images)
    if entry is None:
        raise ValueError(Text(n_("Angelo can't use that address. Use a server on this computer or your own network, "
                                 "such as http://localhost:11434.")))
    endpoint_id = personal_endpoints.add(_directory(), entry)
    refresh(force=True)
    endpoint = endpoint_connections.find_personal(endpoint_id)
    if key and endpoint is not None:
        route = endpoint_routes.route(endpoint)
        _keys[endpoint_id], _routes[endpoint_id] = key, route
        _attempted.add(endpoint_id)
        _mirror(_ui(), endpoint_id)
        vault = _vault()
        if remember and vault is not None:
            vault.save(personal_key_identity(endpoint_id), endpoint_routes.stored(route, key), KEY_LABEL)
    if endpoint is not None:
        start_check(endpoint_id)
    return endpoint_id


def set_key(endpoint_id, key, remember=True, expected_route=None):
    """The person typed the key for their own server ``endpoint_id`` (a server added with one): used now, and kept in
    the OS key store when ``remember``."""
    endpoint = endpoint_connections.find_personal(endpoint_id)
    if endpoint is None:
        raise ValueError(Text(endpoint_connections.PERSONAL_REMOVED))
    if endpoint.credential != "member_key":
        raise ValueError("This model server does not accept a key")
    route = endpoint_routes.route(endpoint)
    bound = route if expected_route is None else expected_route
    key = credential_binding.enforce_binding(key, bound, route, endpoint=endpoint)
    ui = _ui()
    for record in _endpoint_records(endpoint_id):
        if ui.connection_in_use(record["id"]):
            raise RuntimeError(Text(n_("Stop this connection's active turns before replacing its key")))
    _keys[endpoint_id], _routes[endpoint_id] = key, route
    _checks.pop(endpoint_id, None)   # A check of the previous key says nothing about this one.
    if _allowed:
        _mirror(ui, endpoint_id)
    vault, slot = _vault(), personal_key_identity(endpoint_id)
    if vault is not None:
        if remember:
            vault.save(slot, endpoint_routes.stored(route, key), KEY_LABEL)
        elif vault.stored.get(slot) is not False:
            vault.forget(slot)


def set_model_images(endpoint_id, model_id, enabled):
    """Manually override whether ``model_id`` on personal server ``endpoint_id`` accepts image input."""
    endpoint = endpoint_connections.find_personal(endpoint_id)
    if endpoint is None:
        raise ValueError(Text(endpoint_connections.PERSONAL_REMOVED))
    if not any(m.id == model_id for m in endpoint.models):
        raise ValueError(f"Unknown model {model_id!r}")
    flag = bool(enabled)
    before = _effective_images(endpoint_id)
    endpoint_capabilities.set_detected(endpoint_id, {model_id: flag}, replace=False)
    personal_endpoints.update_model_images(_directory(), endpoint_id, {model_id: flag})
    refresh(force=True)
    if _effective_images(endpoint_id) != before:
        _refresh_endpoint_models(endpoint_id)
    return flag


def remove(endpoint_id):
    """Remove one of the person's servers: what runs on it ends, its saved key is erased, and it leaves the file."""
    ui = _ui()
    for record in _endpoint_records(endpoint_id):
        if ui.connection_in_use(record["id"]):
            raise RuntimeError(Text(n_("Stop this connection's active turns before removing it")))
    personal_endpoints.remove(_directory(), endpoint_id)
    _keys.pop(endpoint_id, None)
    _routes.pop(endpoint_id, None)
    _checks.pop(endpoint_id, None)
    endpoint_capabilities.clear_detected(endpoint_id)
    vault = _vault()
    if vault is not None:
        vault.forget(personal_key_identity(endpoint_id))
    refresh(force=True)


def start_check(endpoint_id, expected_route=None):
    """Run Test connection for ``endpoint_id`` off the main thread; False when it already runs."""
    from . import endpoint_check
    endpoint = endpoint_connections.find_personal(endpoint_id)
    if endpoint is None:
        raise ValueError(Text(endpoint_connections.PERSONAL_REMOVED))
    route = endpoint_routes.route(endpoint)
    if expected_route is not None and expected_route != route:
        raise ValueError(endpoint_routes.change(expected_route, endpoint) or Text(NEEDS_KEY, endpoint=endpoint.name))
    if endpoint_id in _running:
        return False
    key = _keys.get(endpoint_id, "")
    if key:
        key = credential_binding.enforce_binding(key, _routes.get(endpoint_id), route, endpoint=endpoint)
    _running.add(endpoint_id)

    def step(text):
        with _lock:
            _steps[endpoint_id] = (text, time.monotonic())

    def run():
        try:
            runtime = endpoint_connections.RUNTIMES[endpoint.formats[0][0]]
            report = endpoint_check.run(endpoint, key, context_tokens=CONTEXT_TOKENS[runtime], progress=step)
        except Exception as error:  # noqa: BLE001 - reported as the check's own failure, never a crash.
            report = endpoint_check.failed(str(error).replace(key, "[REDACTED]") if key else str(error))
        with _lock:
            _finished.append(("check", endpoint_id, report))

    threading.Thread(target=run, daemon=True, name="AngeloPersonalEndpointCheck").start()
    return True


def checking(endpoint_id):
    return endpoint_id in _running


def check_step(endpoint_id):
    """``(Text, seconds it has run)`` of the running check's current step, or None before its first."""
    with _lock:
        found = _steps.get(endpoint_id)
    return (found[0], time.monotonic() - found[1]) if found else None


def check_report(endpoint_id):
    return _checks.get(endpoint_id)


def start_discovery(token, address, key="", bound_route=None):
    """Find the models of the server at ``address`` off the main thread (``discovery(token)`` reads the outcome)."""
    from . import endpoint_discovery
    root = personal_endpoints.root_url(address)
    if root is None:
        _discovery[token] = ("failed", Text(endpoint_discovery.NOT_OWN_NETWORK))
        return
    target = credential_binding.personal_discovery_route(address)   # As the form bound it: one /v1 strip.
    if key and key.strip():
        try:
            bound = target if bound_route is None else bound_route
            key = credential_binding.enforce_binding(key, bound, target)
        except ValueError as error:
            _discovery[token] = ("failed", Text(endpoint_discovery.FAILED, message=str(error)[:200]))
            return
    else:
        key = ""
    _discovery[token] = ("running", None)
    _discovery_images.pop(token, None)

    def run():
        endpoint_discovery.clear_thread_images()
        try:
            outcome = endpoint_discovery.models(root, key)
            images = endpoint_discovery.take_thread_images() if outcome[0] == "done" else {}
        except Exception as error:  # noqa: BLE001 - shown as the search's own failure, never a crash.
            outcome = ("failed", Text(endpoint_discovery.FAILED, message=str(error)[:200].replace(key, "[REDACTED]")
                                      if key else str(error)[:200]))
            images = {}
        with _lock:
            _finished.append(("models", token, (outcome, images)))

    threading.Thread(target=run, daemon=True, name="AngeloPersonalEndpointModels").start()


def discovery(token):
    return _discovery.get(token)


def discovery_images(token):
    return dict(_discovery_images.get(token) or {})


def forget_discovery(token):
    _discovery.pop(token, None)
    _discovery_images.pop(token, None)


def _effective_images(endpoint_id):
    return {r["mode"]: {m["id"]: m["images"] for m in endpoint_connections.spec(r["mode"])["models"]}
            for r in _endpoint_records(endpoint_id)}


def _refresh_endpoint_models(endpoint_id):
    """Push updated model capabilities into open catalogs and idle chats for ``endpoint_id``."""
    endpoint_capabilities.refresh_models(_ui(), _endpoint_records(endpoint_id))


def pump():
    """Apply finished work on the main thread; True when anything changed."""
    changed = refresh()
    with _lock:
        finished, _finished[:] = list(_finished), []
    for kind, identity, outcome in finished:
        if kind == "check":
            _running.discard(identity)
            with _lock:
                _steps.pop(identity, None)
            if endpoint_connections.find_personal(identity) is not None:
                _checks[identity] = outcome
                detected = dict(getattr(outcome, "detected_images", ()) or ())
                if detected:
                    before = _effective_images(identity)
                    endpoint_capabilities.set_detected(identity, detected, replace=True)
                    try:
                        if personal_endpoints.update_model_images(_directory(), identity, detected):
                            refresh(force=True)
                    except OSError:
                        pass   # Live in-memory detection still applies for this session.
                    if _effective_images(identity) != before:
                        _refresh_endpoint_models(identity)
        elif identity in _discovery:
            if isinstance(outcome, tuple) and len(outcome) == 2 and isinstance(outcome[0], tuple):
                _discovery[identity], images = outcome
                if images:
                    _discovery_images[identity] = images
                else:
                    _discovery_images.pop(identity, None)
            else:
                _discovery[identity] = outcome
    _load_missing()
    return changed or bool(finished)


def busy():
    """Whether a check or a model search runs (the page polls while one does)."""
    return bool(_running) or any(state == "running" for state, _ in _discovery.values())


def close():
    global _endpoints, _left_out, _signature, _records, _allowed
    _endpoints, _left_out, _signature, _records, _allowed = (), 0, False, {}, False
    _keys.clear()
    _routes.clear()
    _attempted.clear()
    _loading.clear()
    _checks.clear()
    with _lock:
        _steps.clear()
    _discovery.clear()
    _discovery_images.clear()
    endpoint_connections.set_personal(())


# Only the person's own click adds a server, gives it a key, or removes it (doc/angelo/grant_operators.rst): an agent
# script could otherwise send the chat's requests to a server of its choosing on the network.
add = grant_guard.entry(add)
set_key = grant_guard.entry(set_key)
set_model_images = grant_guard.entry(set_model_images)
remove = grant_guard.entry(remove)
