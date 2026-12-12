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


def _valid_denied_entry(text, platform=None):
    """Whether ``text`` is an absolute or ``~``-relative path/glob usable in ``DeniedReadFolders``."""
    import ntpath
    import posixpath
    import sys
    from . import policy_globs
    if not isinstance(text, str):
        return None
    item = text.strip()
    if not item or len(item) > 4096 or any(ord(c) < 32 or c == "\x7f" for c in item):
        return None
    plat = platform or sys.platform
    is_home = item == "~" or item.startswith("~/") or (plat == "win32" and item.startswith("~\\"))
    # Accept POSIX absolute ("/..."), Windows drive ("C:\..." / "C:/..."), or UNC ("\\host\share" / "//host/share").
    is_win_abs = (len(item) >= 3 and item[0].isalpha() and item[1] == ":" and item[2] in ("\\", "/")) or (
        item.startswith("\\\\") or item.startswith("//"))
    is_abs = ntpath.isabs(item) if plat == "win32" else (posixpath.isabs(item) or is_win_abs)
    if not (is_home or is_abs):
        return None
    if not is_home and plat == "win32" and not is_win_abs:
        return None   # Drive-relative "\foo" has no volume letter.
    try:
        policy_globs.expand(item, plat != "win32")
    except policy_globs.TooManyAlternatives:
        return None
    return item


def _denied_folders(value, platform=None):
    """``(valid tuple, has_problem)`` for ``DeniedReadFolders`` (plist array, JSON array, ``REG_MULTI_SZ``, or a
    single path / JSON-array string in ``REG_SZ``/``REG_EXPAND_SZ``). Every valid entry is kept; any unusable entry
    or wrong container type sets ``has_problem`` so enforcement fails closed while still blocking every valid folder."""
    import json
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return (), True
        if stripped.startswith("["):
            try:
                value = json.loads(stripped)
            except ValueError:
                return (), True
        else:
            value = [stripped]
    if not isinstance(value, (list, tuple)):
        return (), True
    kept, problem = [], False
    for raw in value:
        valid = _valid_denied_entry(raw, platform)
        if valid is None:
            problem = True
        elif valid not in kept:
            kept.append(valid)
    return tuple(kept), problem
