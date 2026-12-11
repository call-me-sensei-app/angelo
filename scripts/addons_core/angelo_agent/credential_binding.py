# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One shared invariant for credential destination binding across every form and restore path.

Every entered or persisted credential (built-in providers, personal model servers, and organization
endpoints) is bound to its normalized destination + authentication method:

* ``normalize_destination`` canonicalizes scheme, lowercase host / compressed IP literal, strips
  default ports (80/443), strips trailing slashes, and rejects userinfo, queries, fragments, or
  invalid paths.
* ``provider_route``, ``personal_discovery_route``, and ``endpoint_route`` produce plain JSON-safe
  route dicts for each connection family.
* ``clean_key`` and ``check_issuer_mismatch`` reject malformed keys and recognizable wrong-issuer
  keys (e.g. Anthropic ``sk-ant-`` sent to OpenAI, xAI, MiniMax, Kimi, Google, or a local server)
  BEFORE any outbound HTTP request or persistence.
* ``enforce_binding`` verifies at Find / Add / Test / Save / launch time that a key's entry-time
  bound route equals the target route and passes issuer validation.
* ``pack_stored`` / ``unpack_stored`` / ``verify_restored`` persist the input route alongside every
  saved key and refuse legacy records whose input route cannot be established (requiring re-entry
  without ever auto-probing).

Standard library only; no ``bpy``, no UI text helpers (English validation reasons only).
"""

import ipaddress
import json
from urllib.parse import urlsplit

from . import custom_endpoints
from .display_text import Text
from .provider_registry import TEAM, is_endpoint, key_family, spec_for
from .ui_text import n_

# Official API base URLs and default auth headers for built-in CLI-backed modes that do not carry a
# ``base_url`` in ``provider_registry.SPECS``.
_BUILTIN_DESTINATIONS = {
    "codex_api": ("https://api.openai.com/v1", "authorization", "bearer"),
    "claude_api": ("https://api.anthropic.com", "x-api-key", "none"),
}

# Unambiguous provider-issued credential prefixes.
# Each entry: (prefix, issuer_label, allowed_providers, allowed_methods, allowed_endpoint_hosts).
# Generic prefixes (bare ``sk-``, UUIDs, JWTs, proxy virtual keys) are intentionally omitted so
# legitimate custom/proxy keys and synthetic test keys are never falsely rejected.
ISSUER_PREFIXES = (
    ("sk-ant-", "Anthropic", frozenset({"ANTHROPIC"}), frozenset({"API_KEY"}), frozenset({"api.anthropic.com"})),
    ("sk-proj-", "OpenAI", frozenset({"OPENAI"}), frozenset({"API_KEY"}), frozenset({"api.openai.com"})),
    ("sk-svcacct-", "OpenAI", frozenset({"OPENAI"}), frozenset({"API_KEY"}), frozenset({"api.openai.com"})),
    ("sk-admin-", "OpenAI", frozenset({"OPENAI"}), frozenset({"API_KEY"}), frozenset({"api.openai.com"})),
    ("xai-", "xAI / Grok", frozenset({"XAI"}), frozenset({"API_KEY"}), frozenset({"api.x.ai"})),
    ("AIza", "Google", frozenset({"GOOGLE"}), frozenset({"API_KEY"}), frozenset({"generativelanguage.googleapis.com"})),
    ("sk-cp-", "MiniMax M Plan", frozenset({"MINIMAX"}), frozenset({"SUBSCRIPTION"}), frozenset()),
    ("sk-api-", "MiniMax API", frozenset({"MINIMAX"}), frozenset({"API_KEY"}), frozenset({"api.minimax.io"})),
    ("sk-kimi-", "Kimi Code", frozenset({"KIMI"}), frozenset({"SUBSCRIPTION"}), frozenset({"api.kimi.ai"})),
    ("tsk_", "Tripo", frozenset({"TRIPO"}), frozenset({"API_KEY"}), frozenset({"openapi.tripo3d.ai"})),
    ("msy_", "Meshy", frozenset({"MESHY"}), frozenset({"API_KEY"}), frozenset({"api.meshy.ai"})),
    ("agk_", "Angelo team", frozenset(), frozenset({TEAM}), frozenset()),
)


def uses_key(mode):
    """Whether built-in ``mode`` authenticates with a user-entered API or plan key."""
    if not mode or is_endpoint(mode):
        return False
    try:
        spec = spec_for(mode)
    except ValueError:
        return False
    return spec["method"] != TEAM and (spec["method"] == "API_KEY" or bool(spec.get("key_auth")))


def normalize_destination(url, *, personal=False, strip_v1=False):
    """Canonical ``scheme://host[:port][/path]``, or None if unusable.

    Lowercases scheme and host, compresses IP literals, strips default ports (80 for http, 443 for
    https), removes trailing slashes, optionally strips a trailing ``/v1`` (for personal model server
    roots), and rejects userinfo, queries, fragments, control characters, or invalid host/path syntax.
    """
    raw = custom_endpoints.base_url(url, personal=personal)
    if raw is None:
        return None
    parts = urlsplit(raw)
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    try:
        host = ipaddress.ip_address(host).compressed
    except ValueError:
        pass
    port = parts.port
    default_port = 443 if scheme == "https" else 80
    shown_host = "[%s]" % host if ":" in host else host
    port_part = ":%d" % port if port and port != default_port else ""
    path = parts.path.rstrip("/")
    if strip_v1 and path.endswith("/v1"):
        path = path[:-3]
    return "%s://%s%s%s" % (scheme, shown_host, port_part, path)


def _origin_of(url):
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    try:
        host = ipaddress.ip_address(host).compressed
    except ValueError:
        pass
    port = parts.port or (443 if scheme == "https" else 80)
    shown_host = "[%s]" % host if ":" in host else host
    return "%s://%s:%d" % (scheme, shown_host, port)


def provider_route(mode, *, workspace_id=None, region=None):
    """Normalized destination + auth route dict for a keyed built-in provider mode, or None."""
    if not uses_key(mode):
        return None
    spec = spec_for(mode)
    if spec.get("workspace_host"):
        if workspace_id is not None:
            from . import alibaba_models
            try:
                base = alibaba_models.workspace_base_url(workspace_id, region)
            except ValueError:
                return None
            destination = normalize_destination(base)
        elif spec.get("base_url"):
            destination = normalize_destination(spec["base_url"])
        else:
            return None
        header = spec.get("auth_header", "Authorization").lower()
        scheme = spec.get("auth_scheme", "Bearer").lower() if header == "authorization" else "none"
    elif spec.get("base_url"):
        destination = normalize_destination(spec["base_url"])
        header = spec.get("auth_header", "Authorization").lower()
        scheme = spec.get("auth_scheme", "Bearer").lower() if header == "authorization" else "none"
    elif mode in _BUILTIN_DESTINATIONS:
        destination, header, scheme = _BUILTIN_DESTINATIONS[mode]
    else:
        return None
    if not destination:
        return None
    route = {
        "kind": "provider",
        "mode": mode,
        "destination": destination,
        "auth_method": {"method": spec["method"], "header": header, "scheme": scheme},
    }
    probe = spec.get("probe")
    if isinstance(probe, str) and probe.startswith("https://"):
        route["probe_origin"] = _origin_of(probe)
    if spec.get("service_hosts"):
        route["service_hosts"] = sorted(h.lower() for h in spec["service_hosts"])
    return route


def record_route(record):
    """Normalized destination + auth route for a stored built-in connection record."""
    if not isinstance(record, dict) or not record.get("mode"):
        return None
    mode = record["mode"]
    try:
        workspace_host = bool(spec_for(mode).get("workspace_host"))
    except ValueError:
        return None
    if workspace_host:
        return provider_route(mode, workspace_id=record.get("workspace_id") or "", region=record.get("region"))
    return provider_route(mode)


def form_route(group, provider, method, *, workspace_id=None, region=None):
    """Normalized route for ``(group, provider, method)`` in a built-in connection form, or None."""
    from .provider_registry import MODE_BY_CONNECTION
    mode = MODE_BY_CONNECTION.get((group, provider, method))
    return provider_route(mode, workspace_id=workspace_id, region=region) if mode else None


def personal_discovery_route(address):
    """Normalized destination + auth route for a personal model server draft / model search, or None."""
    root = normalize_destination(address, personal=True, strip_v1=True)
    if root is None:
        return None
    return {
        "kind": "personal_server",
        "destination": root,
        "auth_method": {"method": "member_key", "header": "authorization", "scheme": "bearer"},
    }


def endpoint_route(endpoint):
    """Normalized route dict for a personal or organization ``Endpoint``, or None."""
    if endpoint is None:
        return None
    return {
        "origin": _origin_of(endpoint.base_url),
        "credential": endpoint.credential,
        "formats": {
            name: [normalize_destination(endpoint.url(name), personal=endpoint.personal) or endpoint.url(name),
                   form.header.lower(), form.scheme.lower()]
            for name, form in endpoint.formats
        },
        "headers": sorted([name, value] for name, value in endpoint.extra_headers),
    }


def route_for_mode(mode):
    """Normalized route for any keyed built-in mode or live endpoint mode, or None."""
    if not mode:
        return None
    if is_endpoint(mode):
        from .endpoint_connections import endpoint_for
        endpoint = endpoint_for(mode)
        return endpoint_route(endpoint) if endpoint is not None else None
    return provider_route(mode)


def routes_compatible_for_sharing(source_mode, target_mode):
    """Whether ``source_mode`` and ``target_mode`` may share one API key (same key family, destination & auth)."""
    try:
        family = key_family(source_mode)
        if not family or family != key_family(target_mode):
            return False
    except ValueError:
        return False
    source_route, target_route = provider_route(source_mode), provider_route(target_mode)
    return bool(source_route and target_route
                and source_route["destination"] == target_route["destination"]
                and source_route["auth_method"] == target_route["auth_method"])


def _destination_hosts(route, endpoint=None):
    hosts = set()
    if endpoint is not None and endpoint.host:
        hosts.add(endpoint.host.lower())
    if isinstance(route, dict):
        if isinstance(route.get("destination"), str):
            host = urlsplit(route["destination"]).hostname
            if host:
                hosts.add(host.lower())
        if isinstance(route.get("origin"), str):
            host = urlsplit(route["origin"]).hostname
            if host:
                hosts.add(host.lower())
    return hosts


def check_issuer_mismatch(secret, *, mode=None, route=None, endpoint=None, format_rules=True):
    """Raise ``ValueError`` if ``secret`` carries a recognizable prefix belonging to another issuer/method.

    ``format_rules`` also applies the mode's own key-format policy (``key_prefix`` / ``forbidden_key_prefixes``),
    which is checked where a key is entered or restored; a launch re-checks only the issuer table."""
    if not secret:
        return
    if mode is None and isinstance(route, dict) and route.get("kind") == "provider":
        mode = route.get("mode")
    if mode and is_endpoint(mode) and endpoint is None:
        from .endpoint_connections import endpoint_for
        endpoint = endpoint_for(mode)

    spec = None
    if mode and not is_endpoint(mode):
        try:
            spec = spec_for(mode)
        except ValueError:
            spec = None

    if spec is not None and spec["method"] == TEAM:
        return
    if spec is not None and format_rules:
        required_prefix = spec.get("key_prefix")
        if required_prefix and not secret.startswith(required_prefix):
            raise ValueError(Text(
                n_("Key rejected: {name} requires a subscription key ({prefix}…) from Plan Details, "
                   "not a pay-as-you-go API key"),
                name=spec["name"], prefix=required_prefix,
            ))
        for forbidden in spec.get("forbidden_key_prefixes", ()):
            if secret.startswith(forbidden):
                raise ValueError(Text(
                    n_("Key rejected: {name} uses a pay-as-you-go API key, not a subscription key ({prefix}…); "
                       "choose Subscription instead"),
                    name=spec["name"], prefix=forbidden,
                ))

    for prefix, issuer, allowed_providers, allowed_methods, allowed_hosts in ISSUER_PREFIXES:
        if not secret.startswith(prefix):
            continue
        if spec is not None:
            provider_ok = spec["provider"] in allowed_providers
            method_ok = not allowed_methods or spec["method"] in allowed_methods
            if provider_ok and method_ok:
                return
            raise ValueError(Text(
                n_("Key rejected: this looks like a {issuer} key ({prefix}…), not a {name} key"),
                issuer=issuer, prefix=prefix, name=spec["name"],
            ))
        # Personal model server or organization custom endpoint.
        is_personal = bool((endpoint is not None and endpoint.personal)
                           or (isinstance(route, dict) and route.get("kind") == "personal_server"))
        hosts = _destination_hosts(route, endpoint)
        if not is_personal and allowed_hosts and hosts and hosts <= allowed_hosts:
            return
        raise ValueError(Text(
            n_("Key rejected: this looks like a {issuer} key ({prefix}…), "
               "which cannot be sent to this personal model server")
            if is_personal else
            n_("Key rejected: this looks like a {issuer} key ({prefix}…), "
               "which cannot be sent to this model server"),
            issuer=issuer, prefix=prefix,
        ))


def clean_key(value, mode=None, *, route=None, endpoint=None, format_rules=True):
    """Validate key syntax and reject recognizable issuer mismatches before any request or persistence."""
    text = str(value or "").strip()
    if not text or len(text) > 4096 or any(ord(c) < 33 or ord(c) > 126 for c in text):
        raise ValueError(Text(n_("Enter a valid API key without spaces or control characters")))
    if mode is not None or route is not None or endpoint is not None:
        check_issuer_mismatch(text, mode=mode, route=route, endpoint=endpoint, format_rules=format_rules)
    return text


def enforce_binding(secret, bound_route, target_route, *, mode=None, endpoint=None):
    """Verify ``secret`` was entered for ``target_route`` and passes syntax + issuer checks."""
    if target_route is None:
        raise ValueError(Text(n_("Key rejected: destination is invalid or does not accept an API key")))
    secret = clean_key(secret, mode=mode, route=target_route, endpoint=endpoint)   # The specific reason first.
    if bound_route is None or bound_route != target_route:
        raise ValueError(Text(n_("Key rejected: destination changed after the key was entered; re-enter the key")))
    return secret


def pack_stored(route, secret):
    """Serialize a key with its bound input route for OS key-store persistence."""
    if not isinstance(route, dict) or not route:
        raise ValueError("A saved key must carry its bound destination route")
    clean = clean_key(secret, route=route)
    return json.dumps({"route": route, "key": clean}, sort_keys=True)


def unpack_stored(raw):
    """Decode ``(route_dict, key)`` from a stored OS key-store blob, or ``(None, None)`` for legacy/unrouteable items.

    Legacy records stored as bare key strings (without route metadata) return ``(None, None)`` so callers
    require re-entry and NEVER auto-probe them.
    """
    if not isinstance(raw, str) or not raw.startswith("{"):
        return None, None
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return None, None
    if not isinstance(value, dict) or not isinstance(value.get("key"), str):
        return None, None
    if isinstance(value.get("route"), dict) and value["route"]:
        return value["route"], value["key"]
    return None, None


# Connection-record fields that would carry a destination of the person's own (none do today): a bare saved key of a
# record holding any of them can't be tied to the mode's official destination.
_ADDRESS_FIELDS = ("base_url", "api_base", "base", "address", "url", "endpoint", "host", "origin", "proxy",
                   "proxy_url", "override", "base_url_override")


def legacy_route(record):
    """The route a pre-2.3 bare saved key of built-in ``record`` establishes, or None.

    A built-in mode with exactly one fixed official destination (its API base, with no second host for uploads or
    checks) and a record that stores no address of its own binds the key to that destination and the mode's auth
    method. An unknown, non-keyed or endpoint mode, a mode with more than one destination, or a record carrying an
    address establishes nothing: that key is entered again.
    """
    if not isinstance(record, dict):
        return None
    try:
        if spec_for(record.get("mode")).get("workspace_host"):
            return None
    except ValueError:
        return None
    route = provider_route(record.get("mode"))
    if route is None or route.get("service_hosts"):
        return None
    if route.get("probe_origin") and route["probe_origin"] != _origin_of(route["destination"]):
        return None
    if any(record.get(name) for name in _ADDRESS_FIELDS):
        return None
    return route


def _issued_for(secret, mode):
    """Whether ``secret`` carries a recognized prefix of ``mode``'s own provider and method."""
    spec = spec_for(mode)
    return any(secret.startswith(prefix) and spec["provider"] in providers and (not allowed or spec["method"] in allowed)
               for prefix, _issuer, providers, allowed, _hosts in ISSUER_PREFIXES)


def restore_saved(raw, record):
    """``(key, upgraded)`` for the saved value ``raw`` of built-in ``record``, or ``ValueError`` (never probes).

    A ``{route, key}`` value must match the record's route (``verify_restored``). A bare pre-2.3 value is accepted
    only with positive evidence: ``legacy_route`` establishes the route and the key carries a recognized prefix of
    the mode's own provider (``ISSUER_PREFIXES``). ``upgraded`` then says the caller should keep it again in the
    routed shape. An opaque key is entered again once.
    """
    mode = record.get("mode") if isinstance(record, dict) else None
    expected = record_route(record) if isinstance(record, dict) else None
    if unpack_stored(raw)[0] is not None:
        return verify_restored(raw, expected, mode=mode), False
    if not isinstance(raw, str) or not raw.strip() or raw.startswith("{"):
        raise ValueError("Saved key has no bound destination route; re-enter the key")
    route = legacy_route(record)
    if expected is not None:
        clean_key(raw, mode, route=expected)   # A recognizably wrong key says why, whatever its route.
    if route is None or route != expected:
        raise ValueError("Saved key has no bound destination route; re-enter the key")
    if not _issued_for(raw.strip(), mode):
        # A 2.2 form kept a typed key across any provider change: only the key's own issuer proves it is this one's.
        raise ValueError("Saved key may belong to another provider; re-enter the key")
    return clean_key(raw, mode, route=route), True


def verify_restored(raw, expected_route, *, mode=None, endpoint=None):
    """Verify a key restored from the OS key store against ``expected_route``.

    Returns the validated secret string, or raises ``ValueError`` (legacy record whose route cannot be
    established, route mismatch, malformed key, or recognizable issuer mismatch). Never probes.
    """
    if expected_route is None:
        raise ValueError("Saved key cannot be restored: destination route is unavailable")
    kept_route, key = unpack_stored(raw)
    if kept_route is None or key is None:
        if isinstance(raw, str) and raw.strip() and not raw.startswith("{"):
            clean_key(raw, mode=mode, route=expected_route, endpoint=endpoint)   # A wrong key says why.
        raise ValueError("Saved key has no bound destination route; re-enter the key")
    if kept_route != expected_route:
        raise ValueError("Saved key was bound to another destination; re-enter the key")
    return clean_key(key, mode=mode, route=expected_route, endpoint=endpoint)
