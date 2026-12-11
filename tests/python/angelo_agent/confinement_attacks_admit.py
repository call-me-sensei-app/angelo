# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Admitting a test's agent script as Angelo's approval would (shared by the confinement suites)."""


def admit(call_id, text):
    """Admit one run as Angelo's own approval would (the authority's C ledger, v201-local-models): a single-use
    approved digest for this call. Without the authority (this branch alone) every run is admitted already."""
    try:
        import _bpy
        guard = getattr(_bpy, "_angelo_guard", None)
    except ImportError:
        return
    if guard is None or not hasattr(guard, "automatic"):
        return
    import hashlib
    guard.automatic(guard.set, "approved_scripts", call_id, hashlib.sha256(text.encode("utf-8")).hexdigest())


_CHAT_ROOTS = {}


def publish_chat_roots(chat_id, *folders, kind="workspace"):
    """Publish test work folders for ``chat_id`` on native ``_angelo_guard`` (additive per chat, so live
    ``write_roots.refresh()`` leaves dedicated test chats intact while still exercising real shared refreshes)."""
    try:
        import _bpy
        guard = getattr(_bpy, "_angelo_guard", None)
    except ImportError:
        return
    if guard is None or not hasattr(guard, "set_write_roots"):
        return
    import os
    from angelo_agent.write_roots_policy import stat_dir_identity
    entries = _CHAT_ROOTS.setdefault(chat_id, [])
    for folder in folders:
        real = os.path.realpath(str(folder))
        item = (kind, real, True, stat_dir_identity(real))
        if item not in entries:
            entries.append(item)
    guard.set_write_roots(chat_id, tuple(entries))


def clear_chat_roots(chat_id):
    """Clear published test work folders for ``chat_id``."""
    _CHAT_ROOTS.pop(chat_id, None)
    try:
        import _bpy
        guard = getattr(_bpy, "_angelo_guard", None)
    except ImportError:
        return
    if guard is not None and hasattr(guard, "set_write_roots"):
        guard.set_write_roots(chat_id, ())


class chat_work_folders:
    """Context manager publishing ``folders`` under ``chat_id`` only for the enclosed block."""

    def __init__(self, chat_id, *folders, kind="workspace"):
        self._chat_id = chat_id
        self._folders = folders
        self._kind = kind
        self._previous = None

    def __enter__(self):
        self._previous = list(_CHAT_ROOTS.get(self._chat_id, ()))
        publish_chat_roots(self._chat_id, *self._folders, kind=self._kind)
        return self

    def __exit__(self, *_exc):
        try:
            import _bpy
            guard = getattr(_bpy, "_angelo_guard", None)
        except ImportError:
            guard = None
        if self._previous:
            _CHAT_ROOTS[self._chat_id] = list(self._previous)
            if guard is not None and hasattr(guard, "set_write_roots"):
                guard.set_write_roots(self._chat_id, tuple(self._previous))
        else:
            clear_chat_roots(self._chat_id)
