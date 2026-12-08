# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The one card that says where the shared working folder's files went (``chat_workspace.migrate``).

``offer`` runs when a chat is loaded for the person (``ui.get_controller``): when a move has not been told yet, that
chat gets one person-only card: its title (``CARD``, the row's own sentence), one line (``BODY``), **Open Earlier
Files** (``ACTION``, ``chat_notices``), which opens the folder the files are in, in the system's file browser, and a
close button (``CLOSE``). The card is posted once for the moves not told yet, and names their folders (``MOVES``:
EARLIER folder names, never a path); Open Earlier Files stands while a moved folder exists; a close hides it for good
(``chat_workspace.mark_dismissed``, in the move record), and a later move never brings it back. The row is saved before
the moves are recorded as told, so a crash between can repeat the card, never lose it. The row is person-only
(``row_audience``): no model, handoff or connected app reads it, and no path is in its text. Main thread.
"""

import os
import time

from . import chat_workspace
from .ui_text import n_, notice

CARD = n_("Each chat on an unsaved document now has its own folder")
BODY = n_("Files your chats shared before this update moved to a folder that chats and connected apps can't open.")
LABEL = n_("Open Earlier Files")   # Which folder: the earlier files' (the card names each chat's folder too).
ACTION = "notice_show_earlier_files"
CLOSE = "notice_close_earlier_files"
MOVES = "earlier"   # The row's EARLIER folder names: the moves this card is about.


def offer(controller, state_directory):
    """Post the card in ``controller``'s chat when a move is untold, then record it as told. Returns whether it did."""
    if getattr(controller, "remote_executor", None) is not None:   # A worker's chat: the person sees the lead's.
        return False
    untold = chat_workspace.untold(state_directory)
    if not untold:
        return False
    from pathlib import Path
    controller.emit("message", {"role": "system", "notice": True, "person_only": True,
                                MOVES: [Path(move["folder"]).name for move in untold], **notice(CARD)})
    save = getattr(controller, "save", None)   # The Controller's own (test_native_write_sinks' DYNAMIC).
    if callable(save):
        save()   # The row first (the break-it of 20b6e6f205f, NIT-2): a crash now repeats the card, never loses it.
    chat_workspace.mark_told(state_directory)
    return True


_found = {}   # (State folder, names) -> (when, folder): drawn on every redraw of a chat's page, checked once a second.
FRESH_S = 1.0


def card_moves(value):
    """The EARLIER folder names carried by a notice row or click value as a hashable tuple, or None."""
    if isinstance(value, dict):
        value = value.get(MOVES)
    if isinstance(value, (list, tuple)) and all(isinstance(name, str) for name in value):
        return tuple(value)
    return None


def folder(state_directory, folders=None):
    """The newest move's folder (among ``folders`` when given) that still exists, or None (looked up at most once a
    second: a draw asks)."""
    from pathlib import Path
    names = card_moves(folders)
    key = (str(state_directory), names)
    now = time.monotonic()
    cached = _found.get(key)
    if cached is not None and now - cached[0] < FRESH_S:
        return cached[1]
    allowed = set(names) if names is not None else None
    found = None
    for move in reversed(chat_workspace.moves(state_directory)):
        path = Path(move["folder"])
        if allowed is not None and path.name not in allowed:
            continue
        if os.path.isdir(path):
            found = path
            break
    _found[key] = (now, found)
    return found


def stands(controller, message=None):
    """Open Earlier Files is drawn while one of this card's moved folders is there to open."""
    store = getattr(controller, "store", None)
    return store is not None and folder(store.directory, card_moves(message)) is not None


def closed(controller, message=None):
    """The person closed this card (the moves it names, ``MOVES``): it is not drawn again, in any chat."""
    store = getattr(controller, "store", None)
    return store is not None and chat_workspace.dismissed(store.directory, card_moves(message))


def close(controller, folders=None):
    """The person's close: this card's moves (or every card told so far when unnamed) are gone for good; a later move
    posts a card of its own, and closing one card never hides another."""
    store = getattr(controller, "store", None)
    if store is not None:
        chat_workspace.mark_dismissed(store.directory, card_moves(folders))


def show(controller, folders=None):
    """The person's Open Earlier Files: this card's folder in the system's file browser. False when it is gone."""
    store = getattr(controller, "store", None)
    path = folder(store.directory, card_moves(folders)) if store is not None else None
    if path is None:
        return False
    _open(path)
    return True


def _open(path):
    """The system's file browser at ``path`` (Blender's own Open Folder)."""
    import bpy
    bpy.ops.wm.path_open(filepath=str(path))
