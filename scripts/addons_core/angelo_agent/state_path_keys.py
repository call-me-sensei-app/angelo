# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One key per file of Angelo's state, whichever spelling named it, and whether one is inside a folder.

The group-commit queues (``session_group_commit``), the chat leases (``session_lease``) and a state folder's move
(``session_lease.moving``) compare files and folders by these keys. Standard library only; no bpy.
"""

import os


def plain(path):
    """``path`` without Windows' long-path prefix where it names a drive or a share (``\\\\?\\C:\\``,
    ``\\\\?\\UNC\\``, any case), so one file has one key whichever form named it; any other ``\\\\?\\`` path (a
    volume's GUID) stays as it is, the only spelling that reaches it."""
    text = os.fspath(path)
    if not text.startswith(("\\\\?\\", "//?/")):
        return text
    rest = text[4:]
    if rest[:4].upper() in ("UNC\\", "UNC/"):
        return "\\\\" + rest[4:]
    return rest if len(rest) >= 2 and rest[1] == ":" else text


def path_key(path):
    """Resolved as named (a long path needs its prefix to resolve), then compared without the prefix."""
    return os.path.normcase(plain(os.path.realpath(os.fspath(path))))


def under(key, root_key):
    """Whether the file keyed ``key`` is ``root_key`` or inside it (both ``path_key``s)."""
    return key == root_key or key.startswith(root_key.rstrip(os.sep) + os.sep)
