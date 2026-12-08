# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unreleased private import payloads, retried independently of their call and document."""

import threading
from collections import OrderedDict

from . import owned_paths

_waiting = OrderedDict()
_lock = threading.Lock()


def _retain(kind, record, state_directory=None):
    with _lock:
        _waiting[(kind, record, state_directory)] = None


def remove_team_folder(folder):
    if owned_paths.owned(folder) and not owned_paths.remove_tree(folder):
        _retain("team", folder)


def retain_copy(copy, state_directory):
    _retain("attachment", copy, state_directory)


def pump():
    """The persistent UI timer takes one retry per tick, including after chat or file close."""
    with _lock:
        if not _waiting:
            return
        (kind, record, state_directory), _ = _waiting.popitem(last=False)
    if kind == "team":
        remove_team_folder(record)
    else:
        from .attachment_file import remove_copy
        remove_copy(record, state_directory=state_directory)
