# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Signed remote model catalog feed: envelope verification, capability gating, caching, and overlay.

Exposes newly launched models and updated price estimates from a signed JSON feed without an app
update while keeping older builds safe: Ed25519 verification with dedicated signing context
(matching ``update_feed.py``), fail-closed validation, per-model capability/control-version gating
into ``Catalog.skipped``, atomic cache + anti-rollback state via ``shared_replace``, stdlib only.
"""

import base64, binascii, json, math, os, re, threading, uuid  # noqa: E401
from dataclasses import dataclass, fields
from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType
from urllib.parse import urlsplit

from . import ed25519, shared_replace, update_feed

FORMAT = "angelo-model-catalog"
SIGNING_CONTEXT = b"angelo-model-catalog-v1\n"
DEFAULT_URL = "https://angelo.studio/catalog/v1/models.json"
CATALOG_HOSTS = (".angelo.studio",)
MAX_ENVELOPE, MAX_PAYLOAD, MAX_STATE = 512 * 1024, 384 * 1024, 16 * 1024
MAX_MODELS, MAX_DURATION, MAX_USD = 512, 120, 1000.0
CLIENT_SCHEMA_VERSION = 1
CACHE_FILE, STATE_FILE = "model-catalog.json", "model-catalog-state.json"

SUPPORTED_PROVIDERS = frozenset({
    "fal_api", "seedream_api", "model_studio_api", "higgsfield_api", "kling_api", "scenario_api", "magnific_api",
    "meshy_api", "tripo_api",
})
SUPPORTED_KINDS = frozenset({"VIDEO", "IMAGE", "3D"})
SUPPORTED_CONTROLS = frozenset({
    "duration", "resolution", "aspect", "audio", "frames", "references", "reference_videos",
    "background", "quality", "size", "polycount", "texture", "soul_id", "loras", "scale",
    "creativity", "hdr", "resemblance", "relight_prompt", "style_reference",
})
DURATION_FORMATS = frozenset({"string", "seconds_suffix", "float", "integer"})

_UNSAFE = re.compile(r"[\x00-\x1f\x7f\u2028\u2029\u202a-\u202e\u2066-\u2069]")
_STAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_KEY_NAME = re.compile(r"[a-z][a-z0-9_]{0,31}")
_FIELD_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
_ID_TEXT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}")
_SEGMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_EMPTY_MAP = MappingProxyType({})
_LOCK = threading.RLock()
_ACTIVE = None


class CatalogFeedError(Exception):
    """A catalog feed that must not be used. ``code`` is stable (logs, tests); message is internal English."""

    def __init__(self, code, message=""):
        super().__init__(message or code)
        self.code = code


@dataclass(frozen=True)
class CatalogModel:
    """One verified, capability-compatible model entry from the signed remote catalog."""

    id: str
    name: str
    provider: str
    kind: str
    min_client_schema: int = 1
    required_controls: tuple = ()
    app: str = ""
    endpoints: object = _EMPTY_MAP
    durations: tuple = ()
    duration_format: str = ""
    resolutions: tuple = ()
    aspects: object = ()
    audio_field: str | None = None
    frames: tuple | None = None
    references: object = None
    reference_videos: object = None
    prompt_required: object = None
    rates: object = _EMPTY_MAP
    price_per_output: float | None = None
    canonical_id: str = ""
    default: bool = False

    def price_for(self, resolution=None):
        """USD override for ``resolution`` (or flat output price when ``resolution`` is None), else None."""
        if resolution is None:
            return self.price_per_output if self.price_per_output is not None else self.rates.get("")
        if resolution in self.rates:
            return self.rates[resolution]
        if isinstance(resolution, str) and resolution:
            hit = next((rate for k, rate in self.rates.items() if k.lower() == resolution.lower()), None)
            if hit is not None:
                return hit
        return self.price_per_output if (not self.rates and self.price_per_output is not None) else None

    def as_spec(self):
        """Shallow-copied dict compatible with Angelo provider model tables."""
        spec = {f.name: (dict(v) if isinstance(v, MappingProxyType) else v)
                for f in fields(self) if f.name != "min_client_schema" for v in (getattr(self, f.name),)}
        if not spec["app"]:
            spec.pop("app")
        return spec


@dataclass(frozen=True)
class Catalog:
    """Verified remote model catalog snapshot."""

    sequence: int
    issued: str
    expires: str
    models: tuple
    skipped: tuple = ()
    as_of: str = ""

    def models_for(self, service_mode, kind=None):
        provider = _provider_key(service_mode)
        return tuple(m for m in self.models if m.provider == provider and (kind is None or m.kind == kind))

    def model(self, service_mode, model_id):
        provider = _provider_key(service_mode)
        return next((m for m in self.models if m.provider == provider and m.id == model_id), None)


def _provider_key(service_mode):
    if not isinstance(service_mode, str):
        return ""
    return service_mode[:-5] + "_api" if service_mode.endswith("_team") and (service_mode[:-5] + "_api") in SUPPORTED_PROVIDERS else service_mode


def _b64(value, field):
    try:
        return base64.b64decode(value if isinstance(value, str) else 0, validate=True)
    except (TypeError, ValueError, binascii.Error):
        raise CatalogFeedError("malformed", "%s is not base64" % field) from None


def _text(value, field, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or _UNSAFE.search(value):
        raise CatalogFeedError("invalid", "%s is not usable text (at most %d characters)" % (field, limit))
    return value.strip()


def _safe_id(value, field):
    text = _text(value, field, 128)
    if value != text or "://" in text or ".." in text or "//" in text or text.endswith("/") or not _ID_TEXT.fullmatch(text):
        raise CatalogFeedError("invalid", "%s is not a valid identifier" % field)
    return text


def _safe_endpoint(value, field):
    if (not isinstance(value, str) or not value or len(value) > 256 or _UNSAFE.search(value)
            or "://" in value or ".." in value or "\\" in value or value.startswith("/") or value.endswith("/")
            or any(ch in value for ch in (":", "@", "?", "#", " ", "\t"))
            or any(not _SEGMENT.fullmatch(seg) or ".." in seg for seg in value.split("/"))):
        raise CatalogFeedError("invalid", "%s must be a safe relative endpoint path" % field)
    return value


def _safe_field(value, field):
    if not isinstance(value, str) or not _FIELD_NAME.fullmatch(value):
        raise CatalogFeedError("invalid", "%s must be a field identifier" % field)
    return value


def _stamp(value, field):
    try:
        if not isinstance(value, str) or not _STAMP.fullmatch(value):
            raise ValueError()
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        raise CatalogFeedError("invalid", "%s must be a UTC timestamp like 2026-10-20T09:00:00Z" % field) from None


def _pos_int(value, field, maximum=None):
    if type(value) is not int or value < 1 or (maximum is not None and value > maximum):
        raise CatalogFeedError("invalid", "%s must be a positive integer" % field)
    return value


def _pos_usd(value, field):
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or (isinstance(value, float) and not math.isfinite(value)) or value <= 0 or value > MAX_USD):
        raise CatalogFeedError("invalid", "%s must be a positive USD amount" % field)
    return float(value)


def _str_list(value, field, limit=32, text_limit=32):
    if not isinstance(value, list) or len(value) > limit:
        raise CatalogFeedError("invalid", "%s must be a list of at most %d items" % (field, limit))
    return tuple(_text(item, "%s[%d]" % (field, i), text_limit) for i, item in enumerate(value))


def _mode_dict(value, field, parse_val, limit=16):
    if not isinstance(value, dict) or len(value) > limit:
        raise CatalogFeedError("invalid", "%s must be an object" % field)
    parsed = {}
    for key, val in value.items():
        if not isinstance(key, str) or not _KEY_NAME.fullmatch(key):
            raise CatalogFeedError("invalid", "%s has an invalid mode key" % field)
        parsed[key] = parse_val(val, "%s.%s" % (field, key))
    return MappingProxyType(parsed)


def _parse_frames(value, field):
    if not isinstance(value, list) or len(value) != 2:
        raise CatalogFeedError("invalid", "%s must be a 2-element list" % field)
    return (_safe_field(value[0], field + "[0]"), None if value[1] is None else _safe_field(value[1], field + "[1]"))


def _parse_ref_limit(value, field, max_count):
    if type(value) is int and 0 <= value <= max_count:
        return value
    if isinstance(value, list) and len(value) == 2:
        return (_safe_field(value[0], field + "[0]"), _pos_int(value[1], field + "[1]", max_count))
    raise CatalogFeedError("invalid", "%s must be [field, count] or an integer" % field)


def _parse_rates(value, field):
    if not isinstance(value, dict) or len(value) > 64:
        raise CatalogFeedError("invalid", "%s must be an object of resolution to USD rate" % field)
    parsed = {}
    for key, rate in value.items():
        if not isinstance(key, str) or len(key) > 32 or _UNSAFE.search(key):
            raise CatalogFeedError("invalid", "%s has an invalid resolution key" % field)
        parsed[key] = _pos_usd(rate, "%s.%s" % (field, key or "default"))
    return MappingProxyType(parsed)


def _parse_model(item, index):
    where = "models[%d]" % index
    if not isinstance(item, dict):
        raise CatalogFeedError("invalid", "%s must be an object" % where)
    model_id = _safe_id(item.get("id"), where + ".id")
    name, provider, kind = (_text(item.get("name"), where + ".name", 120),
                            _text(item.get("provider"), where + ".provider", 64),
                            _text(item.get("kind"), where + ".kind", 32))
    min_schema = _pos_int(item.get("min_client_schema", 1), where + ".min_client_schema", 1000)
    controls = _str_list(item.get("required_controls", []), where + ".required_controls", limit=64, text_limit=64)

    if min_schema > CLIENT_SCHEMA_VERSION:
        return None, (model_id, "requires_client_schema:%d" % min_schema)
    if provider not in SUPPORTED_PROVIDERS:
        return None, (model_id, "unsupported_provider:%s" % provider)
    if kind not in SUPPORTED_KINDS:
        return None, (model_id, "unsupported_kind:%s" % kind)
    missing = [c for c in controls if c not in SUPPORTED_CONTROLS]
    if missing:
        return None, (model_id, "unsupported_controls:%s" % ",".join(missing))

    def _opt(key, fn, default=None):
        val = item.get(key)
        return default if val is None else fn(val, "%s.%s" % (where, key))

    def _bool(v, f):
        if not isinstance(v, bool):
            raise CatalogFeedError("invalid", "%s must be true or false" % f)
        return v

    dur_raw, dur_fmt, asp, preq = item.get("durations"), item.get("duration_format"), item.get("aspects"), item.get("prompt_required")
    if dur_raw is not None and (not isinstance(dur_raw, list) or len(dur_raw) > MAX_DURATION):
        raise CatalogFeedError("invalid", "%s.durations must be a list of positive integers" % where)
    durations = () if dur_raw is None else tuple(_pos_int(d, "%s.durations[%d]" % (where, i), MAX_DURATION) for i, d in enumerate(dur_raw))
    if dur_fmt is not None and (not isinstance(dur_fmt, str) or dur_fmt not in DURATION_FORMATS):
        raise CatalogFeedError("invalid", "%s.duration_format is unsupported" % where)
    aspects = () if asp is None else (_str_list(asp, where + ".aspects") if isinstance(asp, list) else _mode_dict(asp, where + ".aspects", _str_list))
    prompt_req = preq if (preq is None or isinstance(preq, bool)) else _mode_dict(preq, where + ".prompt_required", _bool)

    return CatalogModel(
        id=model_id, name=name, provider=provider, kind=kind, min_client_schema=min_schema, required_controls=controls,
        app=_opt("app", _safe_endpoint, ""),
        endpoints=_opt("endpoints", lambda v, f: _mode_dict(v, f, lambda e, ef: None if e is None else _safe_endpoint(e, ef)), _EMPTY_MAP),
        durations=durations, duration_format=dur_fmt or "", resolutions=_opt("resolutions", _str_list, ()), aspects=aspects,
        audio_field=_opt("audio_field", _safe_field), frames=_opt("frames", _parse_frames),
        references=_opt("references", lambda v, f: _parse_ref_limit(v, f, 100)),
        reference_videos=_opt("reference_videos", lambda v, f: _parse_ref_limit(v, f, 20)),
        prompt_required=prompt_req, rates=_opt("rates", _parse_rates, _EMPTY_MAP),
        price_per_output=_opt("price_per_output", _pos_usd), canonical_id=_opt("canonical_id", _safe_id, ""),
        default=_bool(item.get("default", False), where + ".default"),
    ), None


def verify_envelope(raw, keys):
    """Return verified payload bytes from a signed envelope, or raise ``CatalogFeedError``."""
    if not keys:
        raise CatalogFeedError("no_keys", "No catalog signing key is configured in this build")
    if not isinstance(raw, bytes):
        raise CatalogFeedError("malformed", "The catalog envelope must be bytes")
    if len(raw) > MAX_ENVELOPE:
        raise CatalogFeedError("too_large", "The catalog envelope exceeds %d bytes" % MAX_ENVELOPE)
    try:
        envelope = json.loads(raw)
    except (ValueError, UnicodeError):
        raise CatalogFeedError("malformed", "The catalog envelope is not valid JSON") from None
    if (not isinstance(envelope, dict) or envelope.get("format") != FORMAT
            or type(envelope.get("version")) is not int or envelope.get("version") != 1):
        raise CatalogFeedError("malformed", "Not an Angelo model catalog (version 1)")
    key = keys.get(envelope.get("key_id")) if isinstance(envelope.get("key_id"), str) else None
    if key is None:
        raise CatalogFeedError("unknown_key", "The catalog names a key this build does not trust")
    payload, signature = _b64(envelope.get("payload"), "payload"), _b64(envelope.get("signature"), "signature")
    if len(payload) > MAX_PAYLOAD:
        raise CatalogFeedError("too_large", "The catalog payload exceeds %d bytes" % MAX_PAYLOAD)
    if not ed25519.verify(key, SIGNING_CONTEXT + payload, signature):
        raise CatalogFeedError("bad_signature", "The catalog signature does not match")
    return payload


def parse_payload(payload, now=None, min_sequence=0):
    """Parse verified payload bytes into a ``Catalog``; raises ``CatalogFeedError`` on any failure."""
    now = datetime.now(timezone.utc) if now is None else (now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now)
    try:
        document = json.loads(payload)
    except (ValueError, UnicodeError):
        raise CatalogFeedError("malformed", "The catalog payload is not valid JSON") from None
    if not isinstance(document, dict) or type(document.get("schema")) is not int or document.get("schema") != 1:
        raise CatalogFeedError("malformed", "Unsupported catalog payload schema")
    sequence = _pos_int(document.get("sequence"), "sequence")
    if sequence < min_sequence:
        raise CatalogFeedError("rollback", "Catalog %d is older than accepted sequence %d" % (sequence, min_sequence))
    issued = document.get("issued")
    _stamp(issued, "issued")
    expires = "" if document.get("expires") is None else document.get("expires")
    if not isinstance(expires, str):
        raise CatalogFeedError("invalid", "expires must be a UTC timestamp string")
    if expires and now > _stamp(expires, "expires"):
        raise CatalogFeedError("expired", "The catalog expired on %s" % expires)
    as_of = "" if document.get("as_of") is None else document.get("as_of")
    if not isinstance(as_of, str) or (as_of and (not _DATE.fullmatch(as_of) or not _stamp(as_of + "T00:00:00Z", "as_of"))):
        raise CatalogFeedError("invalid", "as_of must look like YYYY-MM-DD")
    entries = document.get("models")
    if not isinstance(entries, list) or len(entries) > MAX_MODELS:
        raise CatalogFeedError("invalid", "models must be a list of at most %d entries" % MAX_MODELS)

    models, skipped, seen = [], [], set()
    for index, entry in enumerate(entries):
        model, skip = _parse_model(entry, index)
        if skip is not None:
            skipped.append(skip)
            continue
        if (model.provider, model.id) in seen:
            raise CatalogFeedError("invalid", "Duplicate model entry %s/%s" % (model.provider, model.id))
        seen.add((model.provider, model.id))
        models.append(model)
    return Catalog(sequence=sequence, issued=issued, expires=expires,
                   models=tuple(models), skipped=tuple(skipped), as_of=as_of or issued[:10])


def open_catalog(raw, keys=None, now=None, min_sequence=0):
    """Verify and parse a signed catalog envelope in one step."""
    return parse_payload(verify_envelope(raw, update_feed.load_keys() if keys is None else keys), now=now, min_sequence=min_sequence)


def validate_catalog_url(value, field="url"):
    """Require an HTTPS catalog URL on ``CATALOG_HOSTS`` with no userinfo or non-443 port."""
    text = _text(value, field, 2048)
    try:
        parts, port = urlsplit(text), urlsplit(text).port
    except ValueError:
        raise CatalogFeedError("invalid", "%s is not a valid URL" % field) from None
    host = (parts.hostname or "").lower()
    if (parts.scheme != "https" or not host or parts.username or parts.password or port not in {None, 443}
            or " " in text or not any(update_feed.allowed_host(host, rule) for rule in CATALOG_HOSTS)):
        raise CatalogFeedError("invalid", "%s must be an https URL on angelo.studio" % field)
    return text


def catalog_url(environ=None, policy=None):
    """Resolved remote catalog URL, or ``""`` when disabled by policy, env, or invalid override."""
    if policy is not None and getattr(policy, "disable_update_check", False):
        return ""
    env = os.environ if environ is None else environ
    isolated = str(env.get("ANGELO_TEST_ISOLATED", "")).strip().lower()
    if str(env.get("ANGELO_OFFLINE", "")).strip().lower() in {"1", "true", "yes"} or (isolated and isolated not in {"0", "false", "no"}):
        return ""
    if "ANGELO_MODEL_CATALOG_URL" not in env:
        return DEFAULT_URL
    override = str(env.get("ANGELO_MODEL_CATALOG_URL") or "").strip()
    try:
        return validate_catalog_url(override, "ANGELO_MODEL_CATALOG_URL") if override else ""
    except CatalogFeedError:
        return ""


def _read_state_sequence(directory):
    path = Path(directory) / STATE_FILE
    try:
        doc = None if path.stat().st_size > MAX_STATE else json.loads(shared_replace.read_bytes(path).decode("utf-8"))
    except (OSError, ValueError, UnicodeError):
        return 0
    seq = doc.get("accepted_sequence", 0) if isinstance(doc, dict) else 0
    return seq if type(seq) is int and seq > 0 else 0


def _atomic_write_bytes(path, data):
    from . import owned_paths
    path = owned_paths.require_writable(Path(path))
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = owned_paths.require_writable(path.with_name("%s.%s.tmp" % (path.name, uuid.uuid4().hex)))
    try:
        fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        shared_replace.replace(temporary, path)
    finally:
        shared_replace.discard(temporary)


def _default_transport(url, *, headers=None, limit=MAX_ENVELOPE, timeout=20, service=False):
    from . import app_http
    try:
        response = app_http.request("GET", url, headers=headers, timeout=timeout, limit=limit)
    except app_http.NetworkError as error:
        raise CatalogFeedError("network", "Could not fetch model catalog (%s)" % error.kind) from None
    if response.status != 200:
        raise CatalogFeedError("http", "Model catalog server returned HTTP %d" % response.status)
    return response.body


def fetch_and_cache(directory, *, url=None, transport=None, keys=None, now=None, environ=None, policy=None):
    """Download, verify against anti-rollback state, atomically cache, and return ``Catalog`` (or None if disabled)."""
    target = catalog_url(environ=environ, policy=policy) if url is None else ("" if url == "" else validate_catalog_url(url))
    if not target:
        return None
    resolved_keys = update_feed.load_keys() if keys is None else keys
    if not resolved_keys:
        raise CatalogFeedError("no_keys", "No catalog signing key is configured in this build")
    if transport is None:
        transport = _default_transport
    raw = transport(target, headers={"Accept": "application/json", "User-Agent": "Angelo-ModelCatalog/1"},
                    limit=MAX_ENVELOPE, timeout=20, service=False)
    min_sequence = _read_state_sequence(directory)
    catalog = open_catalog(raw, keys=resolved_keys, now=now, min_sequence=min_sequence)
    folder = Path(directory)
    _atomic_write_bytes(folder / CACHE_FILE, raw)
    _atomic_write_bytes(folder / STATE_FILE, json.dumps({"accepted_sequence": max(min_sequence, catalog.sequence)}, sort_keys=True).encode("utf-8"))
    return catalog


def load_cached(directory, *, keys=None, now=None):
    """Load and re-verify cached catalog from ``directory``; returns None cleanly on any problem."""
    cache_path = Path(directory) / CACHE_FILE
    try:
        if cache_path.stat().st_size > MAX_ENVELOPE:
            return None
        return open_catalog(shared_replace.read_bytes(cache_path), keys=keys, now=now, min_sequence=_read_state_sequence(directory))
    except (OSError, CatalogFeedError):
        return None


def active_catalog():
    with _LOCK:
        return _ACTIVE


def set_active_catalog(catalog):
    if catalog is not None and not isinstance(catalog, Catalog):
        raise TypeError("catalog must be a Catalog or None")
    with _LOCK:
        global _ACTIVE
        _ACTIVE = catalog
        return catalog


def reset_active_catalog():
    set_active_catalog(None)


def extra_models_for(service_mode, kind=None, *, catalog=None):
    current = active_catalog() if catalog is None else catalog
    return () if current is None else current.models_for(service_mode, kind=kind)


def price_override(service_mode, model_id, resolution=None, *, catalog=None):
    current = active_catalog() if catalog is None else catalog
    model = None if current is None else current.model(service_mode, model_id)
    return None if model is None else model.price_for(resolution)


def model_spec_override(service_mode, model_id, *, catalog=None):
    current = active_catalog() if catalog is None else catalog
    model = None if current is None else current.model(service_mode, model_id)
    return None if model is None else model.as_spec()
