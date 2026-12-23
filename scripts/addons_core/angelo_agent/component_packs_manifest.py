# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Manifest parsing, Ed25519 signature verification, and URL allowlist for optional component packs."""

import base64
import binascii
import json
import os
from pathlib import Path
import re
import threading
from urllib.parse import urlsplit

from . import ed25519, product_env, update_feed

ALLOWED_HOSTS = frozenset({"downloads.angelo.studio"})
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
MANIFEST_FORMAT = "angelo-component-manifest"
SIGNING_CONTEXT = b"angelo-component-manifest-v1\n"
MAX_ENVELOPE_BYTES = 512 * 1024
MAX_LOCALE_UNPACKED_BYTES = 128 * 1024 * 1024     # 128 MiB per language pack.
MAX_GPU_UNPACKED_BYTES = 2 * 1024 * 1024 * 1024   # 2 GiB per GPU kernel pack.
MAX_ARCHIVE_UNPACKED_BYTES = MAX_GPU_UNPACKED_BYTES
MAX_ARCHIVE_MEMBERS = 512

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_LOCALE_CODE_RE = re.compile(r"^[a-z]{2,3}(?:_[A-Za-z0-9]{2,8}){0,2}(?:@[A-Za-z0-9]{1,16})?$")
_GPU_PACK_RE = re.compile(r"^(cuda|hip)$")

DEFAULT_MANIFEST_PATH = Path(__file__).resolve().parent / "component_packs_manifest.json"
_cache_lock = threading.Lock()
_manifest_cache = {}
_install_epoch = 0


def invalidate_caches():
    """Invalidate cached manifest and install-state lookups after install/remove."""
    global _install_epoch
    with _cache_lock:
        _manifest_cache.clear()
        _install_epoch += 1


def cache_epoch():
    with _cache_lock:
        return _install_epoch


def max_unpacked_bytes(kind):
    return MAX_LOCALE_UNPACKED_BYTES if kind == "locales" else MAX_GPU_UNPACKED_BYTES


def validate_pack_entry(entry, *, kind="gpu"):
    if not isinstance(entry, dict):
        raise ValueError("Pack entry must be an object")
    url = str(entry.get("url") or "").strip()
    digest = str(entry.get("sha256") or "").strip().lower()
    size = entry.get("size")
    limit = max_unpacked_bytes(kind)
    if not url:
        raise ValueError("Pack entry missing url")
    if not _SHA256_RE.fullmatch(digest):
        raise ValueError("Pack entry missing valid sha256")
    if not isinstance(size, int) or isinstance(size, bool) or size <= 0 or size > limit:
        raise ValueError("Pack entry missing valid size")
    return {
        "url": url,
        "sha256": digest,
        "size": size,
        "name": str(entry.get("name") or ""),
        "files": [str(f) for f in (entry.get("files") or ())],
    }


def verify_manifest_envelope(raw, keys=None):
    """Verify an Ed25519-signed component manifest envelope using ``update_keys.json`` (fail-closed)."""
    pub_keys = update_feed.load_keys() if keys is None else keys
    if not pub_keys:
        raise ValueError("No component manifest signing keys are configured")
    if not isinstance(raw, (bytes, bytearray)) or len(raw) > MAX_ENVELOPE_BYTES:
        raise ValueError("Component manifest envelope is invalid or oversized")
    envelope = json.loads(raw.decode("utf-8"))
    if not isinstance(envelope, dict) or envelope.get("format") != MANIFEST_FORMAT or envelope.get("version") != 1:
        raise ValueError("Not an Angelo component manifest envelope (v1)")
    key = pub_keys.get(envelope.get("key_id"))
    if key is None:
        raise ValueError("Component manifest signed with unknown key_id")
    try:
        payload = base64.b64decode(envelope["payload"], validate=True)
        sig = base64.b64decode(envelope["signature"], validate=True)
    except (KeyError, TypeError, ValueError, binascii.Error) as exc:
        raise ValueError("Malformed component manifest base64 payload/signature") from exc
    if not ed25519.verify(key, SIGNING_CONTEXT + payload, sig):
        raise ValueError("Component manifest signature verification failed")
    return json.loads(payload.decode("utf-8"))


def parse_manifest(doc, *, signed=False):
    """Validate and normalize a decoded component manifest payload (skipping individual bad entries)."""
    if not isinstance(doc, dict):
        raise ValueError("Component manifest payload must be a JSON object")
    locales = {}
    for code, entry in (doc.get("locales") or {}).items():
        if not _LOCALE_CODE_RE.fullmatch(str(code)):
            continue
        try:
            locales[str(code)] = validate_pack_entry(entry, kind="locales")
        except ValueError:
            continue
    gpu = {}
    for plat_key, vendors in (doc.get("gpu") or {}).items():
        if not isinstance(vendors, dict):
            continue
        valid_vendors = {}
        for vendor, entry in vendors.items():
            if not _GPU_PACK_RE.fullmatch(str(vendor)):
                continue
            try:
                valid_vendors[str(vendor)] = validate_pack_entry(entry, kind="gpu")
            except ValueError:
                continue
        if valid_vendors:
            gpu[str(plat_key)] = valid_vendors
    return {
        "schema": int(doc.get("schema") or 1),
        "version": str(doc.get("version") or ""),
        "blender_series": str(doc.get("blender_series") or ""),
        "signed": bool(signed),
        "locales": locales,
        "gpu": gpu,
    }


def _allow_unsigned_manifest(environ=None):
    env = os.environ if environ is None else environ
    if str(env.get("ANGELO_COMPONENTS_ALLOW_UNSIGNED") or "").strip().lower() in {"1", "true", "yes"}:
        return True
    override, _ = product_env.lookup("COMPONENTS_URL", environ)
    if override:
        host = (urlsplit(override).hostname or "").lower()
        return host in LOOPBACK_HOSTS
    return False


def load_local_manifest(path=None, environ=None, *, keys=None):
    """Load, cache, and verify the local component manifest (fail-closed for non-empty manifests)."""
    env_path, _ = product_env.lookup("COMPONENTS_MANIFEST", environ)
    candidate = Path(path) if path is not None else (Path(env_path) if env_path else DEFAULT_MANIFEST_PATH)
    if not candidate.is_file():
        return {"schema": 1, "version": "", "blender_series": "", "signed": False, "locales": {}, "gpu": {}}
    st = candidate.stat()
    if st.st_size > MAX_ENVELOPE_BYTES:
        raise ValueError("Component manifest exceeds maximum allowed size")
    allow_unsigned = _allow_unsigned_manifest(environ)
    cache_key = (str(candidate), st.st_mtime_ns, st.st_size, allow_unsigned, keys is None)
    if keys is None:
        with _cache_lock:
            cached = _manifest_cache.get(cache_key)
            if cached is not None:
                return cached
    raw = candidate.read_bytes()
    doc = json.loads(raw.decode("utf-8"))
    signed = False
    if isinstance(doc, dict) and doc.get("format") == MANIFEST_FORMAT and "signature" in doc:
        doc = verify_manifest_envelope(raw, keys=keys)
        signed = True
    else:
        has_entries = bool((doc.get("locales") or {}) or (doc.get("gpu") or {})) if isinstance(doc, dict) else False
        if has_entries and not allow_unsigned:
            raise ValueError("Component manifest is unsigned; Ed25519 signature required")
    parsed = parse_manifest(doc, signed=signed)
    if keys is None:
        with _cache_lock:
            _manifest_cache[cache_key] = parsed
    return parsed


def resolve_pack_url(entry, *, environ=None):
    """Return validated pack URL (HTTPS on ``downloads.angelo.studio``, or loopback under override)."""
    override, _ = product_env.lookup("COMPONENTS_URL", environ)
    if override:
        raw_path = urlsplit(entry["url"]).path.lstrip("/")
        rel_path = ""
        for marker in ("locales/", "cycles/"):
            idx = raw_path.find(marker)
            if idx >= 0:
                rel_path = raw_path[idx:]
                break
        if not rel_path:
            rel_path = os.path.basename(raw_path)
        if not rel_path:
            raise ValueError("Missing pack filename in URL")
        url = override.rstrip("/") + "/" + rel_path
        loopback_ok = True
    else:
        url = str(entry["url"])
        loopback_ok = False
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Unexpected URL component in pack URL")
    if parsed.scheme == "https" and host in ALLOWED_HOSTS:
        return url
    if loopback_ok and parsed.scheme in {"http", "https"} and host in LOOPBACK_HOSTS:
        return url
    raise ValueError("Disallowed component pack download host")
