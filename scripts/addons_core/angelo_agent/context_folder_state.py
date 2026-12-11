# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure state, identity, key and exception helpers for ``context_folder_grants``.

Standard library only; no ``bpy``.
"""

import hashlib
import os
import re
import uuid

from . import context_folder_root

OWNED_CAP = 128        # Files remembered as the agent's own per folder (17 characters each of C's 4,096); an older
#                        one asks again (fails safe).
OWN = "own"            # "<chat>/<folder id>/own": the folder's State.
_HEX16 = re.compile(r"^[0-9a-f]{16}$")
_NUMBER = re.compile(r"^[0-9]{1,9}$")   # ASCII digits only (str.isdigit admits other scripts' digits).


class TooMany(ValueError):
    """The chat has ``MAX_FOLDERS`` folders already."""


class AlreadyAttached(ValueError):
    """That folder is attached to this chat already."""


class Overlaps(ValueError):
    """That folder is inside one attached to this chat, or holds one: a write to the working folder could otherwise
    reach a reference folder, or a reference read reach the working one by another name."""


def identity(folder):
    """The folder as it is now: its real path, device and inode (OSError when it is gone)."""
    real = os.path.realpath(str(folder))
    info = os.stat(real)
    return real, info.st_dev, info.st_ino


digest = context_folder_root.digest   # What C holds for a folder: one definition, the root step's.


def folder_digest(folder):
    """What C holds for a folder: the SHA-256 of its real path with its device and inode, so a grant follows that
    folder, never another one later at its path (F-2). None when the folder is gone."""
    try:
        return digest(*identity(folder))
    except OSError:
        return None


def key(chat_id, folder_id):
    return "%s/%s" % (chat_id, folder_id)


def own_key(chat_id, folder_id):
    return "%s/%s/%s" % (chat_id, folder_id, OWN)


def _saved_digest(record):
    return digest(record["real"], record["device"], record["inode"])


def _within(path, root):
    path, root = os.path.normcase(path), os.path.normcase(root)
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def _valid_record(value):
    return (isinstance(value, dict) and isinstance(value.get("id"), str) and bool(_HEX16.match(value["id"]))
            and isinstance(value.get("path"), str) and isinstance(value.get("real"), str)
            and type(value.get("device")) is int and type(value.get("inode")) is int
            and type(value.get("at")) in (int, float))


def token(signature):
    """A file as the agent left it (``context_folder_working.file_signature``: size, mtime, inode, device, ctime), as
    16 hex characters: any change to the file, or another file at its name, is another token."""
    return hashlib.sha256(("%d:%d:%d:%d:%d" % tuple(signature)).encode()).hexdigest()[:16]


class State:
    """A folder's state as C holds it: ``"s<order> c<created>[ L] <token> ..."`` (at most 4,096 characters)."""

    def __init__(self, order=0, created=0, legacy=False, owned=()):
        self.order, self.created, self.legacy, self.owned = order, created, legacy, list(owned)[-OWNED_CAP:]

    @classmethod
    def parse(cls, text):
        """The state of C's (or the file's) text; None when it is not one (left out: fails closed)."""
        if not isinstance(text, str) or len(text) > 4096:
            return None
        order = created = None
        legacy, owned = False, []
        for part in text.split():
            if part[:1] == "s" and _NUMBER.match(part[1:]) and order is None:
                order = int(part[1:])
            elif part[:1] == "c" and _NUMBER.match(part[1:]) and created is None:
                created = int(part[1:])
            elif part == "L":
                legacy = True
            elif _HEX16.match(part):
                owned.append(part)
            else:
                return None
        if order is None or created is None:
            return None
        return cls(order, created, legacy, owned)

    def text(self):
        return " ".join(["s%d" % self.order, "c%d" % self.created] + (["L"] if self.legacy else []) + self.owned)


def _new_id():
    return uuid.uuid4().hex[:16]
