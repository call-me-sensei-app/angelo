# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Non-billable BYOK checks. No inference, generation, redirects or raw logs.

The main thread only queues work and reads sanitized results. Keys are supplied
by the connection manager, not discovered in environment variables or files.
"""

import hashlib, json, math, queue, threading, time  # noqa: E401
from dataclasses import dataclass, field

from . import credential_binding
from .display_text import Text
from .provider_registry import HTTP_MODES, spec_for
from .provider_specs import KIMI_CODE_DEFAULT_WINDOW, KIMI_CODE_PRO_WINDOW
from .team_errors import untrusted_text
from .ui_text import n_

# Verified Kimi Code plan context limits (kimi.com/code/docs/en/kimi-code/models.html, /membership.html):
# Plus / Moderato = 262,144; Pro / Max / Ultra / Allegretto / Allegro / Vivace = 1,048,576;
# unknown tier defaults to 262,144.
KIMI_CODE_TIER_WINDOWS = {
    "plus": KIMI_CODE_DEFAULT_WINDOW,
    "moderato": KIMI_CODE_DEFAULT_WINDOW,
    "intermediate": KIMI_CODE_DEFAULT_WINDOW,
    "basic": KIMI_CODE_DEFAULT_WINDOW,
    "andante": KIMI_CODE_DEFAULT_WINDOW,
    "pro": KIMI_CODE_PRO_WINDOW,
    "max": KIMI_CODE_PRO_WINDOW,
    "ultra": KIMI_CODE_PRO_WINDOW,
    "allegretto": KIMI_CODE_PRO_WINDOW,
    "allegro": KIMI_CODE_PRO_WINDOW,
    "vivace": KIMI_CODE_PRO_WINDOW,
    "advanced": KIMI_CODE_PRO_WINDOW,
}


class ConnectionCheckError(RuntimeError):
    pass


def _check_message(error, secret):
    first = error.args[0] if getattr(error, "args", None) else None
    raw = str(secret or "").strip()
    if isinstance(first, Text) and (not raw or raw not in first) and len(first) <= 250:
        return first
    message = str(error)
    return (message.replace(raw, "[REDACTED]") if raw else message)[:250]


def clean_key(value, mode=None, *, route=None, endpoint=None):
    """Key syntax + the shared issuer / key-format checks (``credential_binding.clean_key``)."""
    return credential_binding.clean_key(value, mode, route=route, endpoint=endpoint)


def _get_request(spec, target, key):
    import urllib.request
    header = spec.get("auth_header", "Authorization")
    # A probe is a path under the service's base URL, or an absolute HTTPS URL on the provider's own API host (fal).
    url = target if target.startswith("https://") else spec["base_url"] + target
    return urllib.request.Request(
        url,
        headers={header: key if header != "Authorization" else spec.get("auth_scheme", "Bearer") + " " + key,
                 "Accept": "application/json", "User-Agent": "Angelo-ConnectionCheck/0.1"},
        method="GET",
    )


def probe_request(mode, api_key):
    spec = spec_for(mode)
    if mode not in HTTP_MODES:
        raise ValueError("This connection uses native runtime authentication")
    key = clean_key(api_key, mode=mode)
    if spec["probe"] is None:
        return None
    return _get_request(spec, spec["probe"], key)


def plan_probe_request(mode, api_key):
    """Non-billable GET request verifying flat-rate plan entitlement (e.g. MiniMax /v1/token_plan/remains)."""
    spec = spec_for(mode)
    target = spec.get("plan_probe")
    if not target:
        return None
    return _get_request(spec, target, clean_key(api_key, mode))


def usage_probe_request(mode, api_key):
    """Non-billable GET request reading plan tier metadata (e.g. Kimi Code /coding/v1/usages)."""
    spec = spec_for(mode)
    target = spec.get("usage_probe")
    if not target:
        return None
    return _get_request(spec, target, clean_key(api_key, mode))


def _kimi_code_known_tier_window(tier):
    """Verified Kimi Code context window for a recognized tier name/level, or None when unknown/missing."""
    if not isinstance(tier, str):
        return None
    normalized = tier.strip().lower()
    for prefix in ("level_", "tier_", "plan_"):
        if normalized.startswith(prefix):
            normalized = normalized[len(prefix):]
    return KIMI_CODE_TIER_WINDOWS.get(normalized)


def kimi_code_tier_window(tier):
    """Verified Kimi Code context window for a membership tier name/level; unknown defaults to 262,144."""
    known = _kimi_code_known_tier_window(tier)
    return known if known is not None else KIMI_CODE_DEFAULT_WINDOW


def _kimi_code_tier(usage_data):
    if not isinstance(usage_data, dict):
        return None
    if usage_data.get("error") or usage_data.get("code", 0) != 0:
        return None
    user = usage_data.get("user")
    membership = user.get("membership") if isinstance(user, dict) else usage_data.get("membership")
    if isinstance(membership, dict):
        for field_name in ("level", "tier", "plan", "name"):
            val = membership.get(field_name)
            if isinstance(val, str) and val.strip():
                return val
    elif isinstance(membership, str) and membership.strip():
        return membership
    for field_name in ("level", "tier", "plan"):
        val = usage_data.get(field_name)
        if isinstance(val, str) and val.strip():
            return val
    return None


def _apply_kimi_code_windows(models, catalog_data, usage_data):
    known = _kimi_code_known_tier_window(_kimi_code_tier(usage_data))
    tier_verified = known is not None
    tier_window = known if tier_verified else KIMI_CODE_DEFAULT_WINDOW
    reported_by_id = {}
    raw_models = catalog_data.get("data") if isinstance(catalog_data, dict) else None
    if isinstance(raw_models, list):
        for item in raw_models[:1000]:
            if isinstance(item, dict) and isinstance(item.get("id"), str):
                reported = item.get("context_length") or item.get("context_window")
                if type(reported) is int and reported > 0:
                    reported_by_id[item["id"]] = reported
    for model in models:
        reported = reported_by_id.get(model["id"])
        model["context_window"] = min(tier_window, reported) if reported else tier_window
    return models, tier_verified


def model_windows(models):
    """Verified ``((model_id, context_window), ...)`` signature used to detect tier/limit changes between turns."""
    return tuple((m["id"], m.get("context_window")) for m in (models or ()) if isinstance(m, dict) and m.get("id"))


# Credential-scoped verified tier limits for usage-probed plans (e.g. Kimi Code): keyed only by SHA-256 digest of
# the credential (never storing raw keys). Warm turns read this cache without blocking on /models or /usages and
# trigger at most one bounded background refresh per REFRESH_MIN_INTERVAL; failed/unknown refreshes keep the last
# verified limits so transient metadata errors never downgrade or close a usable runtime.
REFRESH_MIN_INTERVAL = 60.0
_VERIFIED_LIMITS_MAX = 64
_verified_lock = threading.Lock()
_verified_limits = {}       # (mode, sha256(key)) -> (monotonic, [model_dicts])
_refresh_flights = set()    # (mode, sha256(key)) with a background refresh in flight
_refresh_attempted = {}     # (mode, sha256(key)) -> monotonic timestamp


def _credential_slot(mode, api_key):
    if not mode or not isinstance(api_key, str) or not api_key.strip():
        return None
    if not spec_for(mode).get("usage_probe"):
        return None
    return mode, hashlib.sha256(api_key.strip().encode("utf-8")).hexdigest()


def record_verified_limits(mode, api_key, models, *, tier_verified=True):
    """Record a credential-scoped verified limit snapshot; unknown/failed checks never overwrite last verified."""
    slot = _credential_slot(mode, api_key)
    if slot is None or not models or not tier_verified:
        return
    now = time.monotonic()
    with _verified_lock:
        if len(_verified_limits) >= _VERIFIED_LIMITS_MAX and slot not in _verified_limits:
            oldest = min(_verified_limits, key=lambda key: _verified_limits[key][0])
            _verified_limits.pop(oldest, None)
        _verified_limits[slot] = (now, [dict(m) for m in models])
        _refresh_attempted[slot] = now


def latest_verified_limits(mode, api_key):
    """Latest verified credential-scoped models (O(1), non-blocking), or None when never verified."""
    slot = _credential_slot(mode, api_key)
    if slot is None:
        return None
    with _verified_lock:
        entry = _verified_limits.get(slot)
    return [dict(m) for m in entry[1]] if entry is not None else None


def schedule_limits_refresh(mode, api_key, *, min_interval=None, transport=None):
    """Start at most one bounded background refresh for ``(mode, api_key)``; never blocks the caller."""
    slot = _credential_slot(mode, api_key)
    if slot is None:
        return False
    interval = REFRESH_MIN_INTERVAL if min_interval is None else min_interval
    now = time.monotonic()
    with _verified_lock:
        if slot in _refresh_flights:
            return False
        last = _refresh_attempted.get(slot)
        if last is not None and now - last < interval:
            return False
        _refresh_flights.add(slot)
        _refresh_attempted[slot] = now

    def run():
        try:
            check_connection(mode, api_key, transport)
        except Exception:  # noqa: BLE001 - failed refresh is "unknown, keep last verified"; never closes runtime.
            pass
        finally:
            with _verified_lock:
                _refresh_flights.discard(slot)
                _refresh_attempted[slot] = time.monotonic()

    try:
        threading.Thread(target=run, daemon=True, name="AngeloPlanLimitsRefresh").start()
    except Exception:  # noqa: BLE001 - no thread available: keep last verified limits.
        with _verified_lock:
            _refresh_flights.discard(slot)
        return False
    return True


def clear_verified_limits():
    """Reset in-memory verified-limit cache and refresh cadence timestamps (test isolation)."""
    with _verified_lock:
        _verified_limits.clear()
        _refresh_flights.clear()
        _refresh_attempted.clear()


def _verify_plan_entitlement(mode, data):
    """Confirm active flat-rate plan entitlement from the provider's plan-remains payload."""
    spec = spec_for(mode)
    refusal = Text(n_("Key rejected: this key has no active {name} subscription"), name=spec["name"])
    if not isinstance(data, dict) or data.get("error") or data.get("code", 0) != 0:
        raise ConnectionCheckError(refusal)
    base_resp = data.get("base_resp")
    if not isinstance(base_resp, dict) or type(base_resp.get("status_code")) is not int or base_resp["status_code"] != 0:
        raise ConnectionCheckError(refusal)
    remains = data.get("model_remains")
    if not isinstance(remains, list) or not any(
        isinstance(entry, dict) and (
            (type(entry.get("current_interval_total_count")) is int and entry["current_interval_total_count"] > 0)
            or (type(entry.get("current_weekly_total_count")) is int and entry["current_weekly_total_count"] > 0)
            or ("current_interval_total_count" not in entry and "current_weekly_total_count" not in entry
                and isinstance(entry.get("model_name"), str) and bool(entry["model_name"].strip()))
        )
        for entry in remains
    ):
        raise ConnectionCheckError(refusal)


def read_probe(request):
    # Default TLS verification stays on. Never send credentials to a user-supplied
    # host or follow an authentication redirect. A check reads at most 1 MiB.
    import ssl, urllib.error, urllib.request
    from .team_http import tls_context
    opener = urllib.request.build_opener(_no_redirect()(), urllib.request.HTTPSHandler(context=tls_context()))
    try:
        with opener.open(request, timeout=15) as response:
            payload = response.read(1048577)
            if len(payload) > 1048576:
                raise ConnectionCheckError("Provider returned an oversized connection-check response")
        value = json.loads(payload)
        if not isinstance(value, dict):
            raise ValueError()
        return value
    except urllib.error.HTTPError as error:
        error.close()
        qwen_401 = n_("API key was rejected. Qwen API uses the international (Singapore) endpoint (dashscope-intl.aliyuncs.com); mainland China keys won't work here")
        messages = {401: Text(qwen_401 if "dashscope-intl.aliyuncs.com" in request.full_url else n_("API key was rejected")),
                    403: Text(n_("API key has insufficient permissions for this check")),
                    402: "Provider requires billing or credits", 404: "Provider check endpoint is unavailable",
                    429: "Provider rate limit reached; try the check again later"}
        raise ConnectionCheckError(messages.get(error.code, "Provider connection check failed (HTTP %d)" % error.code)) from None
    except (ValueError, UnicodeError):
        raise ConnectionCheckError("Provider returned an invalid connection-check response") from None
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        if isinstance(getattr(error, "reason", error), ssl.SSLCertVerificationError):   # Its certificate: untrusted.
            raise ConnectionCheckError(untrusted_text(request.full_url)) from None
        raise ConnectionCheckError("Couldn't reach the provider securely; check your network and retry") from None


def _models(mode, data):
    spec = spec_for(mode)
    values = data.get("models") if spec["provider"] == "GOOGLE" else data.get("data")   # Google lists "models"
    if not isinstance(values, list):
        raise ConnectionCheckError("Provider didn't return a model catalog")
    identities = set()
    for value in values[:1000]:
        if isinstance(value, dict):
            identity = value.get("id") or value.get("name", "").removeprefix("models/")
            if isinstance(identity, str):
                identities.add(identity)
    # Capabilities come from primary docs, not untrusted response metadata. We
    # don't accidentally offer embeddings, image models or an incompatible wire
    # model as a coding agent. Unknown/new models require registry admission.
    models = [dict(m, access="listed") for m in spec["models"] if m["id"] in identities]
    if models and not any(m["default"] for m in models):
        models[0]["default"] = True
    return models


@dataclass
class CheckResult:
    state: str
    message: str
    verified: bool = False
    models: list = field(default_factory=list)
    balance: float | None = None
    currency: str = ""
    tier_verified: bool = True


def _parse_balance(body, mode):
    """Parse Tripo/Meshy balance: Tripo's USD ``balance_amount`` + ``currency``, with legacy ``balance`` fallback."""
    if not isinstance(body, dict):
        raise ConnectionCheckError("Provider didn't return a valid credit balance")
    if mode == "tripo_api" and body.get("balance_amount") is not None:
        raw = body.get("balance_amount")
        if isinstance(raw, bool):
            raise ConnectionCheckError("Provider didn't return a valid credit balance")
        if isinstance(raw, str):
            raw = raw.strip()
            try:
                amount = float(raw) if raw else math.nan
            except ValueError:
                raise ConnectionCheckError("Provider didn't return a valid credit balance") from None
        elif isinstance(raw, (float, int)):
            amount = float(raw)
        else:
            raise ConnectionCheckError("Provider didn't return a valid credit balance")
        if not math.isfinite(amount) or amount < 0:
            raise ConnectionCheckError("Provider didn't return a valid credit balance")
        cur = body.get("currency")
        currency = cur.strip().upper() if isinstance(cur, str) and cur.strip().isalpha() and len(cur.strip()) <= 8 else "USD"
        return amount, currency
    balance = body.get("balance")
    if isinstance(balance, bool) or not isinstance(balance, (float, int)) or not math.isfinite(balance) or balance < 0:
        raise ConnectionCheckError("Provider didn't return a valid credit balance")
    return float(balance), ""


def check_connection(mode, api_key, transport=None):
    from . import runtime_relay
    if not api_key and runtime_relay.relayed():   # A worker chat: Angelo holds the key and runs the check (C5).
        found = runtime_relay.probe("check_connection")
        return CheckResult(str(found.get("state") or "error"), str(found.get("message") or ""),
                           verified=found.get("verified") is True, models=list(found.get("models") or []),
                           tier_verified=found.get("tier_verified") is not False)
    transport = read_probe if transport is None else transport
    request = probe_request(mode, api_key)
    spec = spec_for(mode)
    if request is None:
        # There is no documented non-billable image-scoped Seedream auth probe.
        # A saved key isn't a verified key; don't fabricate a success or send an
        # empty generation request to try to elicit a validation response.
        return CheckResult("configured", "Key configured · verification deferred until first generation",
                           models=[dict(m, access="not_checked") for m in spec["models"]])
    plan_req = plan_probe_request(mode, api_key)
    if plan_req is not None:
        _verify_plan_entitlement(mode, transport(plan_req))
    data = transport(request)
    base_resp = data.get("base_resp") if isinstance(data, dict) else None
    if (data.get("error") or data.get("code", 0) != 0
            or (isinstance(base_resp, dict) and base_resp.get("status_code", 0) != 0)):
        raise ConnectionCheckError("Provider rejected the connection check")
    if mode in {"tripo_api", "meshy_api"}:
        body = data.get("data", {}) if mode == "tripo_api" else data
        balance, currency = _parse_balance(body, mode)
        return CheckResult("verified", "API key verified · model access checked when generating", True,
                           [dict(m, access="not_checked") for m in spec["models"]], balance, currency)
    if spec.get("kind") == "VIDEO":
        # fal's model list proves the key; which models it may run is only known when a request is queued.
        return CheckResult("verified", "API key verified · model access checked when generating", True,
                           [dict(m, access="not_checked") for m in spec["models"]])
    models = _models(mode, data)
    tier_verified = True
    usage_req = usage_probe_request(mode, api_key) if models else None
    if usage_req is not None:
        try:
            usage_data = transport(usage_req)
        except ConnectionCheckError:
            usage_data = None
        models, tier_verified = _apply_kimi_code_windows(models, data, usage_data)
        if models and tier_verified:
            record_verified_limits(mode, api_key, models, tier_verified=True)
    return CheckResult("verified" if models else "no_models",
                       "API key verified · requested models listed" if models else "Authenticated · requested models not listed for this key",
                       True, models, tier_verified=tier_verified)


def policy_refusal(group=None):
    """Why the managed policy forbids checking a personal key now, or None (``connection_access``)."""
    from . import connection_access
    return connection_access.personal_refusal_now(group)


class ApiConnections:
    def __init__(self, transport=None):
        self.results, self.running, self.generations = {}, set(), {}
        self.events = queue.Queue()
        self.transport, self.closed = transport, False

    def invalidate(self, identity):
        self.generations[identity] = self.generations.get(identity, 0) + 1
        self.results.pop(identity, None)
        self.running.discard(identity)

    def start(self, record, api_key, *, bound_route=None):
        identity, mode = record["id"], record["mode"]
        if self.closed or identity in self.running:
            raise RuntimeError("A connection check is already running")
        try:
            refusal = policy_refusal(spec_for(mode)["group"])
        except TypeError:
            refusal = policy_refusal()
        if refusal is not None:
            self.invalidate(identity); self.results[identity] = CheckResult("failed", refusal); return
        try:   # Binding, issuer and key-format checks run before any request; a refusal is this check's result.
            if bound_route is not None:
                api_key = credential_binding.enforce_binding(
                    api_key, bound_route, credential_binding.record_route(record), mode=mode)
            else:
                api_key = clean_key(api_key, mode)
        except ValueError as error:
            refused = CheckResult("failed", _check_message(error, api_key))
            self.invalidate(identity)
            self.running.add(identity)
            self.results[identity] = CheckResult("checking", "Checking API connection…")
            self.events.put((identity, self.generations[identity], refused)); from . import main_wake; main_wake.wake()
            return
        self.invalidate(identity)
        generation = self.generations[identity]
        self.running.add(identity)
        self.results[identity] = CheckResult("checking", "Checking API connection…")

        def run():
            try:
                result = check_connection(mode, api_key, self.transport)
                if result.verified and result.models and not result.tier_verified:
                    previous = latest_verified_limits(mode, api_key)
                    if previous:
                        result = CheckResult(result.state, result.message, result.verified, previous,
                                             result.balance, result.currency, tier_verified=False)
            except (ConnectionCheckError, ValueError) as error:
                result = CheckResult("failed", _check_message(error, api_key))
            except Exception:
                # Never expose a library exception that might include headers.
                result = CheckResult("failed", "Connection check failed; retry or check the provider's API settings")
            self.events.put((identity, generation, result)); from . import main_wake; main_wake.wake()
        try:
            threading.Thread(target=run, daemon=True, name="AngeloApiConnectionCheck").start()
        except Exception:   # noqa: BLE001 - no thread to check on (``thread_start``): failed, and a retry may start.
            self.running.discard(identity)
            self.results[identity] = CheckResult("failed", "The connection check couldn't start; retry")

    def pump(self):
        changes = []
        while True:
            try:
                identity, generation, result = self.events.get_nowait()
            except queue.Empty:
                return changes
            if self.closed or generation != self.generations.get(identity):
                continue
            self.running.discard(identity)
            self.results[identity] = result
            changes.append(identity)

    def close(self):
        self.closed = True
        self.running.clear()
        self.results.clear()


_NO_REDIRECT = None
def _no_redirect():
    global _NO_REDIRECT
    if _NO_REDIRECT is None:
        import urllib.request
        _NO_REDIRECT = type("_NoRedirect", (urllib.request.HTTPRedirectHandler,), {"redirect_request": lambda *_: (_ for _ in ()).throw(ConnectionCheckError("Provider redirected the check; credentials were not forwarded"))})
    return _NO_REDIRECT
def __getattr__(name):
    if name == "_NoRedirect": return _no_redirect()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
