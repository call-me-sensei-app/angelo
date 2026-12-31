# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Chat-list scoping ("This file" / "All chats") for the Conversations popover.

Each entry in ``conversations.json`` records ``document`` (the bound ``.blend`` path, or ``""`` when explicitly
unsaved/unbound) and ``document_id`` (the 32-hex ``_angelo_document_id`` when known). Matching prefers
``document_id`` when both sides carry one (surviving renames, Save As, symlinks, and APFS case differences without
false-matching a different file saved at the same path) and falls back to pure-string path normalization for legacy
records without statting historical paths.

Legacy profiles whose ``conversations.json`` records omit ``document`` are backfilled lazily once when the
Conversations popover opens, reading through ``session_journal.read`` and writing ``""`` for unsaved chats so nothing
runs at startup and nothing is re-read on subsequent opens.
"""

import os
import sys
import unicodedata

from . import document_identity, session_journal, ui_text, ui_tokens
from .ui_text import iface_, n_

THIS_FILE = n_("This file")
ALL_CHATS = n_("All chats")
NO_FILE_CHATS = n_("No chats for this file yet.")
NO_CHATS = n_("No chats yet.")


def _index_doc_id(doc):
    """Only persist a real stamped document ID (or an unsaved recovered ID) in ``conversations.json``.
    Ephemeral random IDs of unstamped files are omitted so stamping the file later never hides earlier chats."""
    if not doc or not doc.get("id"):
        return None
    if doc.get("path") and doc.get("stamped") is False:
        return None
    return doc["id"]


def stamp_record(record, state):
    """Attach ``document`` (always present; ``""`` when unbound) and optional scope proof fields from ``state``."""
    doc = document_identity.clean_record(state.get("document_file"))
    record["document"] = doc["path"] if doc else ""
    doc_id = _index_doc_id(doc)
    if doc_id:
        record["document_id"] = doc_id
    else:
        record.pop("document_id", None)
    if doc and doc.get("stamped") is True:
        record["document_stamped"] = True
        record.pop("document_file", None)
    elif doc and doc.get("stamped") is False:
        record["document_stamped"] = False
        record.pop("document_file", None)
    elif doc and doc.get("file"):
        record["document_stamped"] = False
        record["document_file"] = list(doc["file"])
    elif doc_id:
        record["document_stamped"] = True
        record.pop("document_file", None)
    else:
        record.pop("document_stamped", None)
        record.pop("document_file", None)
    return record


def clean_fields(raw):
    """Validated optional scope fields from a ``conversations.json`` or Recently Deleted record."""
    from . import document_continuity
    from .session_validation import public_string
    extra = {}
    if "document" in raw and public_string(raw["document"], document_identity.MAX_PATH):
        extra["document"] = raw["document"]
    doc_id = raw.get("document_id")
    if isinstance(doc_id, str) and document_identity._ID.fullmatch(doc_id):
        extra["document_id"] = doc_id
    if type(raw.get("document_stamped")) is bool:
        extra["document_stamped"] = raw["document_stamped"]
    if document_continuity.valid_file(raw.get("document_file")):
        extra["document_file"] = list(raw["document_file"])
    return extra


def preserve_record(record):
    """The chat-list fields stored in a Recently Deleted entry so Undo restores ``This file`` membership too."""
    kept = {key: record.get(key) for key in ("id", "title", "provider", "updated")}
    for field in ("document", "document_id", "document_stamped", "document_file"):
        if field in record:
            kept[field] = record[field]
    return kept


def sync_open(ui):
    """Refresh index records for open controllers so a recent Save/Save As is visible before filtering."""
    sessions = getattr(ui, "_sessions", None)
    if sessions is None:
        return
    for ctrl in list(getattr(ui, "_controllers", {}).values()):
        state = getattr(ctrl, "state", None)
        if isinstance(state, dict) and state.get("id") in sessions.records:
            sessions.note(state)


def backfill(sessions):
    """Lazily populate missing ``document`` / ``document_id`` fields for legacy index records, once.

    Reads each unmigrated chat safely via ``session_journal.read`` (respecting nofollow, Windows delete sharing, and
    appended journal lines) and writes ``""`` when a chat has no ``document_file`` so unsaved chats are never re-read.
    Returns the number of records updated.
    """
    if sessions is None:
        return 0
    missing = [record for record in sessions.records.values()
               if "document" not in record or ("document_id" in record and "document_stamped" not in record)]
    if not missing:
        return 0
    sessions_dir = sessions.directory / "sessions"
    updated = 0
    for record in missing:
        path = sessions_dir / (record["id"] + ".json")
        try:
            raw, _opened = session_journal.read(path)
        except (FileNotFoundError, ValueError, TypeError, UnicodeError):
            record.setdefault("document", "")
            if "document_id" in record:
                record["document_stamped"] = True
            updated += 1
            continue
        except OSError:
            continue   # Transient lock/sharing error: retry on a future popover open.
        if isinstance(raw, dict):
            stamp_record(record, raw)
        else:
            record.setdefault("document", "")
            if "document_id" in record:
                record["document_stamped"] = True
        updated += 1
    if updated:
        sessions._dirty = True
        sessions.save()
    return updated


def open_document(ui):
    """``(document_id, path, realpath)`` for the currently open file, resolving only the open local file."""
    if ui is None or getattr(ui, "bpy", None) is None:
        return (None, "", "")
    try:
        doc_id, path, _file = document_identity.open_document(ui)
        if path and not document_identity.is_stamped(ui):
            doc_id = None
    except Exception:   # noqa: BLE001
        path = getattr(getattr(ui.bpy, "data", None), "filepath", "") or ""
        doc_id = None
    real = ""
    if path:
        from . import document_continuity
        if not document_continuity._is_remote_path(path):
            try:
                real = os.path.realpath(path)
            except OSError:
                real = ""
    return (doc_id, path or "", real)


def prepare(ui):
    """Sync live controllers, lazily backfill any legacy index records, and return ``open_document(ui)``."""
    sync_open(ui)
    backfill(getattr(ui, "_sessions", None))
    return open_document(ui)


def default_scope(open_doc):
    """Saved files open on ``"file"``; unsaved scenes open on ``"all"``."""
    path = open_doc if isinstance(open_doc, str) else (open_doc[1] if open_doc else "")
    return "file" if path else "all"


def _norm_path(path):
    """Normalize a path purely as a string (never stats historical recorded paths)."""
    from . import document_continuity
    return document_continuity.canonical(path)


def matches_open(record, open_doc, *, state_dir=None):
    """Whether ``record`` belongs to ``open_doc`` (``(id, path, realpath)`` or a bare path string)."""
    if isinstance(open_doc, str):
        open_id, open_path, open_real = None, open_doc, ""
    elif open_doc:
        open_id, open_path, open_real = open_doc
    else:
        return False
    rec_id = record.get("document_id")
    rec_path = record.get("document") or ""
    if isinstance(rec_id, str) and document_identity._ID.fullmatch(rec_id) and open_id:
        if rec_id == open_id:
            return True
        # Stamped or unverified foreign IDs fail closed; legacy v4.0.x unstamped chats match only when
        # their recorded OS file identity equals the ledger's verified ``upgraded_from`` predecessor.
        rec_file = record.get("document_file")
        if not (state_dir and open_path and rec_path and rec_file and record.get("document_stamped") is not True):
            return False
        from . import document_continuity
        if (document_continuity.was_stamped(state_dir, rec_id, rec_path)
                or not document_continuity.upgraded_from_file(
                    state_dir, open_id, open_path, rec_file, document_identity.same_file)):
            return False
    if not (open_path and rec_path):
        return False
    candidates = {_norm_path(open_path)}
    if open_real:
        candidates.add(_norm_path(open_real))
    return _norm_path(rec_path) in candidates


def filter_records(records, scope, open_doc, *, state_dir=None):
    """Filter ``records`` to the open document when ``scope == "file"``."""
    if scope != "file":
        return list(records)
    return [record for record in records if matches_open(record, open_doc, state_dir=state_dir)]


def chip_rects(rect):
    """Disjoint ``(this_file_rect, all_chats_rect)`` inside the ``scope`` row."""
    rx, ry, rw, rh = rect
    pad, gap = 6.0, 6.0
    half = max(1.0, (rw - 2 * pad - gap) / 2.0)
    return ((rx + pad, ry + 3.0, half, rh - 6.0),
            (rx + pad + half + gap, ry + 3.0, half, rh - 6.0))


def draw_row(view, state, popup, rect, clip, width, height, hit_fn, lit_fn):
    """Draw the ``This file`` / ``All chats`` chips and register disjoint ``popup_conversations_scope`` hits."""
    active = popup.get("scope", "all")
    left, right = chip_rects(rect)
    for chip, value, label in ((left, "file", iface_(THIS_FILE)), (right, "all", iface_(ALL_CHATS))):
        selected = active == value
        hovered = lit_fn(popup, "scope", value)
        fill = ui_tokens.TEAL_TINT if selected else (ui_tokens.HIGHLIGHT if hovered else ui_tokens.CANVAS)
        ink = ui_tokens.TEAL if selected else (ui_tokens.TEXT if hovered else ui_tokens.MUTED)
        view.shape(*chip, fill, 7)
        shown = view.elide(label, max(0, chip[2] - 12), 12)
        view.text(shown, chip[0] + (chip[2] - view.measure(shown, 12)) / 2, chip[1] + chip[3] / 2 - 4, 12, ink)
        hit_fn(view, state, chip, "scope", value, width, height, clip)


def key_target(popup, event_type):
    """Target scope when a key activates the focused ``scope`` row, or None."""
    if event_type in {'RET', 'NUMPAD_ENTER', 'SPACE'}:
        return "all" if popup.get("scope") == "file" else "file"
    if event_type in {'LEFT_ARROW', 'RIGHT_ARROW'}:
        left_value, right_value = ("all", "file") if ui_text.is_rtl() else ("file", "all")
        return left_value if event_type == 'LEFT_ARROW' else right_value
    return None


def apply_scope(popup, value):
    """Switch the popover's active scope and reset transient row states while preserving keyboard focus on the row."""
    popup.update(scope=value, scroll=0, rename=None, confirm=None, banner=None,
                 cursor=0 if popup.get("keyboard") else None)
