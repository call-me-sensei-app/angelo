# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The values a managed policy key may take (``managed_policy.parse``): each returns the usable value, or None when
the value is unusable (which ``parse`` applies restrictively and reports). Standard library only; no bpy."""

import os
import re
import uuid

from .team_view import UNSAFE_TEXT

_TRUE, _FALSE = {"1", "true", "yes", "on"}, {"0", "false", "no", "off"}
_DOMAIN = re.compile(r"(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")


def _boolean(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return {0: False, 1: True}.get(value)
    if isinstance(value, str):
        text = value.strip().lower()
        return True if text in _TRUE else False if text in _FALSE else None
    return None


def _url(value):
    from .team_endpoints import parse_origin
    try:
        origin = parse_origin(value, "policy")
    except ValueError:
        return None
    return origin.url if origin.scheme == "https" else None  # Managed origins are always https.


def _feed_url(value):
    """An https link with a host and path, no credentials, query or spaces (the feed itself stays signed)."""
    from urllib.parse import urlsplit
    text = value.strip() if isinstance(value, str) else ""
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        return None
    if (parts.scheme != "https" or not parts.hostname or parts.username or parts.password or port not in {None, 443}
            or parts.query or parts.fragment or len(text) > 2048 or any(ord(c) < 33 for c in text)):
        return None
    return text


def _organization(value):
    try:
        return str(uuid.UUID(str(value).strip()))
    except (ValueError, AttributeError):
        return None


def _domains(value):
    items = value.replace(",", " ").split() if isinstance(value, str) else value
    if not isinstance(items, (list, tuple)) or not items:
        return None
    domains = tuple(dict.fromkeys(str(item).strip().lower().lstrip("@") for item in items))
    return domains if all(_DOMAIN.fullmatch(d) for d in domains) else None


def _file(value):
    path = value.strip() if isinstance(value, str) else ""
    return path if path and os.path.isabs(path) and os.path.isfile(path) and os.access(path, os.R_OK) else None


def _text(value):
    text = value.strip() if isinstance(value, str) else ""
    return text if 0 < len(text) <= 200 and not UNSAFE_TEXT.search(text) else None
