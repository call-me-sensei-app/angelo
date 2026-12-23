# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure OAuth 2.1 PKCE + RFC 9728/8414/7591 discovery, registration, and token exchange for provider MCPs.

Standard library only; no bpy. Every discovered URL (protected resource metadata, authorization server,
registration, authorization, token) MUST match the provider's pinned ``mcp_hosts`` allowlist and use
public HTTPS through ``studio_http._PinnedHTTPS`` (pinned public IP; no redirects on token calls).
"""

import base64
import http.client
import json
import re
import time
from urllib.parse import parse_qsl, quote, urlencode

from .mcp_client import McpError, USER_AGENT
from .provider_errors import MAX_ERROR_BODY, credential_values, error_detail, sanitize
from .studio_http import GenerationError, _PinnedHTTPS, public_addresses, public_url
from .ui_text import n_

_RESOURCE_META_RE = re.compile(r'resource_metadata=(?:"([^"]+)"|([^\s,;]+))', re.IGNORECASE)
_SCOPE_HDR_RE = re.compile(r'scope=(?:"([^"]+)"|([^\s,;]+))', re.IGNORECASE)
_MAX_OAUTH_BODY = 2 * 1024 * 1024
_SUPPORTED_AUTH_METHODS = ("none", "client_secret_post", "client_secret_basic")
_FORBIDDEN_AUTH_PARAMS = frozenset({"redirect_uri", "client_id", "state", "code_challenge", "code_challenge_method", "response_type"})


def _canonical_origin_path(parsed):
    path = parsed.path.rstrip("/")
    return f"https://{parsed.hostname}{path}"


def require_host(url, allowed_hosts, *, allow_query=False, forbid_auth_params=False):
    """Validate public HTTPS URL on an allowlisted host with strict character/fragment/query checks."""
    if not isinstance(url, str) or not url:
        raise McpError(n_("This OAuth endpoint host is not admitted for the selected provider"))
    if any(ord(c) <= 32 or ord(c) == 127 or c in {'"', "'", "<", ">", "\\"} for c in url):
        raise McpError(n_("This OAuth endpoint host is not admitted for the selected provider"))
    try:
        parsed = public_url(url)
    except GenerationError:
        raise McpError(n_("This OAuth endpoint host is not admitted for the selected provider")) from None
    if parsed.fragment:
        raise McpError(n_("This OAuth endpoint host is not admitted for the selected provider"))
    if parsed.hostname not in allowed_hosts:
        raise McpError(n_("This OAuth endpoint host is not admitted for the selected provider"))
    if parsed.query and not allow_query:
        raise McpError(n_("This OAuth endpoint host is not admitted for the selected provider"))
    if parsed.query and forbid_auth_params:
        if any(k in _FORBIDDEN_AUTH_PARAMS for k, _ in parse_qsl(parsed.query, keep_blank_values=True)):
            raise McpError(n_("This OAuth endpoint host is not admitted for the selected provider"))
    if ".." in parsed.path.split("/"):
        raise McpError(n_("This OAuth endpoint host is not admitted for the selected provider"))
    return parsed


def _all_www_authenticate(resp):
    headers_obj = getattr(resp, "headers", None)
    if headers_obj is not None and callable(getattr(headers_obj, "get_all", None)):
        values = headers_obj.get_all("WWW-Authenticate") or ()
        if values:
            return ", ".join(str(v) for v in values if v)
    vals = [v for k, v in resp.getheaders() if k.lower() == "www-authenticate" and v]
    return ", ".join(vals)


def oauth_http(url, *, allowed_hosts, method="GET", body=None, headers=None, timeout=30, accept=(200, 201), secrets=()):
    """Pinned-IP HTTPS request to an allowlisted OAuth host with IPv6->IPv4 address fallback."""
    parsed = require_host(url, allowed_hosts, allow_query=True)
    try:
        addresses = public_addresses(parsed.hostname)
    except GenerationError:
        raise McpError(n_("Couldn't reach the provider's OAuth server securely")) from None
    sent = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        sent.update(headers)
    redact_vals = tuple(dict.fromkeys([*credential_values(sent), *(s for s in secrets if s)]))
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    last_err = None
    for address in addresses:
        conn = _PinnedHTTPS(parsed.hostname, address, timeout)
        try:
            conn.connect()
        except OSError as err:
            conn.close()
            last_err = err
            continue
        try:
            conn.request(method, path, body=body, headers=sent)
            resp = conn.getresponse()
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            www_all = _all_www_authenticate(resp)
            if www_all:
                resp_headers["www-authenticate"] = www_all
            raw = resp.read(_MAX_OAUTH_BODY + 1)
            if len(raw) > _MAX_OAUTH_BODY:
                raise McpError(n_("The OAuth server response exceeded the download limit"))
            if resp.status not in accept:
                detail = error_detail(raw[:MAX_ERROR_BODY], redact_vals, resp.status)
                return resp.status, resp_headers, raw, detail
            return resp.status, resp_headers, raw, ""
        except McpError:
            raise
        except (OSError, http.client.HTTPException, ValueError):
            raise McpError(n_("Couldn't reach the provider's OAuth server securely")) from None
        finally:
            conn.close()
    raise McpError(n_("Couldn't reach the provider's OAuth server securely")) from last_err


def parse_json(raw, fallback=None):
    try:
        value = json.loads(raw)
        return value if isinstance(value, dict) else fallback
    except (ValueError, UnicodeError, TypeError):
        return fallback


def _str_list(value):
    return [s for s in value if isinstance(s, str) and s.strip()] if isinstance(value, list) else []


def discover(mcp_url, allowed_hosts, *, http_call=None):
    """Discover RFC 9728 Protected Resource Metadata + RFC 8414 Authorization Server Metadata."""
    call = http_call or oauth_http
    parsed = require_host(mcp_url, allowed_hosts)
    origin = f"https://{parsed.hostname}"
    init_body = json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "Angelo", "version": "2.4.0"}},
    }).encode("utf-8")
    _, probe_hdrs, _, _ = call(
        mcp_url, allowed_hosts=allowed_hosts, method="POST", body=init_body,
        headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
        accept=(200, 401, 403),
    )
    www_auth = str(probe_hdrs.get("www-authenticate") or "")
    prm_candidates = []
    if m := _RESOURCE_META_RE.search(www_auth):
        prm_candidates.append(m.group(1) or m.group(2))
    header_scope = (m.group(1) or m.group(2)).strip() if (m := _SCOPE_HDR_RE.search(www_auth)) else ""
    if parsed.path and parsed.path != "/":
        prm_candidates.append(f"{origin}/.well-known/oauth-protected-resource{parsed.path}")
    prm_candidates.append(f"{origin}/.well-known/oauth-protected-resource")

    prm = {}
    for candidate in dict.fromkeys(prm_candidates):
        try:
            require_host(candidate, allowed_hosts, allow_query=True)
        except McpError:
            continue
        status, _, raw, _ = call(candidate, allowed_hosts=allowed_hosts, accept=(200,))
        if status == 200 and (doc := parse_json(raw)):
            prm = doc
            break

    # RFC 9728 / RFC 8707: only send `resource` when PRM explicitly advertises it and it matches mcp_url's host.
    raw_resource = prm.get("resource") if isinstance(prm.get("resource"), str) and prm.get("resource") else ""
    resource = ""
    if raw_resource:
        rp = require_host(raw_resource, allowed_hosts)
        if rp.hostname != parsed.hostname:
            raise McpError(n_("This OAuth endpoint host is not admitted for the selected provider"))
        resource = raw_resource

    as_urls = _str_list(prm.get("authorization_servers")) or [origin]
    as_meta, matched_as = None, ""
    for as_url in as_urls:
        try:
            ap = require_host(as_url, allowed_hosts)
        except McpError:
            continue
        a_origin = f"https://{ap.hostname}"
        path = ap.path.rstrip("/")
        canonical_as = _canonical_origin_path(ap)
        meta_urls = [
            f"{a_origin}/.well-known/oauth-authorization-server{path}",
            f"{canonical_as}/.well-known/oauth-authorization-server",
            f"{a_origin}/.well-known/openid-configuration{path}",
            f"{canonical_as}/.well-known/openid-configuration",
        ]
        for meta_url in dict.fromkeys(meta_urls):
            status, _, raw, _ = call(meta_url, allowed_hosts=allowed_hosts, accept=(200,))
            if status == 200 and (doc := parse_json(raw)):
                if isinstance(doc.get("authorization_endpoint"), str) and isinstance(doc.get("token_endpoint"), str):
                    as_meta, matched_as = doc, canonical_as
                    break
        if as_meta is not None:
            break
    if as_meta is None:
        raise McpError(n_("The provider's MCP OAuth metadata could not be discovered"))

    # RFC 8414 §3.3 issuer check + endpoint allowlist + PKCE S256 verification.
    issuer = as_meta.get("issuer")
    if isinstance(issuer, str) and issuer:
        ip = require_host(issuer, allowed_hosts)
        if _canonical_origin_path(ip) != matched_as:
            raise McpError(n_("The provider's OAuth issuer does not match its authorization server"))
    cc_methods = _str_list(as_meta.get("code_challenge_methods_supported"))
    if cc_methods and "S256" not in cc_methods:
        raise McpError(n_("This MCP server does not support PKCE S256 sign-in"))
    require_host(as_meta["authorization_endpoint"], allowed_hosts, allow_query=True, forbid_auth_params=True)
    require_host(as_meta["token_endpoint"], allowed_hosts)
    if as_meta.get("registration_endpoint") is not None:
        require_host(as_meta["registration_endpoint"], allowed_hosts)

    as_scopes = _str_list(as_meta.get("scopes_supported"))
    prm_scopes = _str_list(prm.get("scopes_supported"))
    if header_scope:
        parts = header_scope.split()
        if "offline_access" in (prm_scopes + as_scopes) and "offline_access" not in parts:
            parts.append("offline_access")
        scope = " ".join(parts)
    elif prm_scopes:
        parts = list(prm_scopes)
        if "offline_access" in as_scopes and "offline_access" not in parts:
            parts.append("offline_access")
        scope = " ".join(parts)
    else:
        scope = " ".join(s for s in ("openid", "profile", "email", "offline_access") if s in as_scopes)
    return {"resource": resource, "scope": scope, "as_meta": as_meta}


def register_client(as_meta, redirect_uri, allowed_hosts, *, http_call=None):
    """RFC 7591 Dynamic Client Registration for a native PKCE loopback redirect URI."""
    call = http_call or oauth_http
    reg_url = as_meta.get("registration_endpoint")
    if not isinstance(reg_url, str) or not reg_url:
        raise McpError(n_("This MCP server does not publish an OAuth registration endpoint"))
    advertised = _str_list(as_meta.get("token_endpoint_auth_methods_supported")) or ["none"]
    preferred = next((m for m in _SUPPORTED_AUTH_METHODS if m in advertised), "none")
    supported_grants = _str_list(as_meta.get("grant_types_supported"))
    grants = [g for g in ("authorization_code", "refresh_token") if not supported_grants or g in supported_grants]
    if "authorization_code" not in grants:
        grants = ["authorization_code"]
    payload = {
        "client_name": "Angelo",
        "redirect_uris": [redirect_uri],
        "grant_types": grants,
        "response_types": ["code"],
        "token_endpoint_auth_method": preferred,
    }
    status, _, raw, detail = call(
        reg_url, allowed_hosts=allowed_hosts, method="POST",
        body=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"}, accept=(200, 201),
    )
    if status not in (200, 201):
        safe = sanitize(detail, ()) if detail else ""
        raise McpError(safe or n_("OAuth client registration was rejected by the provider"), status=status)
    doc = parse_json(raw) or {}
    client_id = str(doc.get("client_id") or "").strip()
    if not client_id:
        raise McpError(n_("The provider's OAuth registration did not return a client ID"))
    returned_method = str(doc.get("token_endpoint_auth_method") or preferred)
    if returned_method not in _SUPPORTED_AUTH_METHODS:
        returned_method = preferred
    return client_id, str(doc.get("client_secret") or "").strip(), returned_method


def token_post(token_endpoint, form, client_id, client_secret, auth_method, allowed_hosts, *, http_call=None):
    """Exchange an authorization code or refresh token at ``token_endpoint`` with full secret redaction."""
    call = http_call or oauth_http
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    body_dict = dict(form)
    secrets = [s for s in (client_secret, form.get("refresh_token"), form.get("code_verifier"), form.get("code")) if s]
    if client_secret and auth_method == "client_secret_basic":
        basic_pair = f"{quote(client_id, safe='')}:{quote(client_secret, safe='')}"
        b64 = base64.b64encode(basic_pair.encode("utf-8")).decode("ascii")
        headers["Authorization"] = f"Basic {b64}"
        secrets.extend((b64, f"Basic {b64}"))
    else:
        body_dict["client_id"] = client_id
        if client_secret and auth_method != "none":
            body_dict["client_secret"] = client_secret
    kwargs = {"allowed_hosts": allowed_hosts, "method": "POST", "body": urlencode(body_dict).encode("utf-8"),
              "headers": headers, "accept": (200,)}
    if call is oauth_http:
        kwargs["secrets"] = tuple(secrets)
    status, _, raw, detail = call(token_endpoint, **kwargs)
    doc = parse_json(raw) or {}
    if status != 200 or not isinstance(doc.get("access_token"), str) or not doc["access_token"]:
        raw_err = doc.get("error_description") or doc.get("error") or detail or ""
        safe = sanitize(str(raw_err), tuple(secrets))[:240].strip() if raw_err else ""
        raise McpError(safe or n_("OAuth token exchange failed"), status=status)
    expires_in = doc.get("expires_in")
    try:
        ttl = max(30, int(expires_in)) if expires_in is not None else 3600
    except (ValueError, TypeError):
        ttl = 3600
    return {
        "access_token": str(doc["access_token"]),
        "refresh_token": str(doc.get("refresh_token") or ""),
        "expires_at": time.time() + ttl,
        "ttl": ttl,
        "scope": str(doc.get("scope") or ""),
        "token_type": str(doc.get("token_type") or "Bearer"),
    }
