# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform document continuity helpers for ``document_identity`` and ``conversation_scope``.

Enforces fail-closed continuity across macOS, Windows, and Linux: unstamped ``.blend`` identity +
generation matching, a cross-process locked verified predecessor-chain save ledger (with strict
512 KiB byte budgeting and pinned active-chat history), and private Auto Save / Last Session
recovery receipts synced with native C++. Main thread. No ``bpy`` at import.
"""

from collections import OrderedDict
import hashlib
import json
import math
import ntpath
import os
from pathlib import Path
import re
import sys
import time
import unicodedata

FILE_NAME = "document-saves.json"
LOCK_FILE = "document-saves.lock"
LEDGER_VERSION = 2
MAX_LEDGER_BYTES = 512 * 1024
MAX_ENTRIES = 256
MAX_CHAIN = 128
MAX_PINNED = 32
MAX_CACHE_PROFILES = 8
_ID = re.compile(r"[0-9a-f]{32}")

# Per-load metadata: (serial, stamped, recovered_unsaved, state_dir, file_gen, conflicting).
_meta = (None, True, False, None, None, False)
# Bounded in-memory snapshot cache keyed by str(state_dir); never re-reads disk during UI redraws.
_ledgers = OrderedDict()


def canonical(path):
    """Normalize ``path`` purely as a string without touching the file system."""
    text = str(path)
    if sys.platform == "win32" or text.startswith("\\\\?\\"):
        if text.startswith("\\\\?\\UNC\\") or text.startswith("\\\\?\\unc\\"):
            text = "\\\\" + text[8:]
        elif text.startswith("\\\\?\\"):
            text = text[4:]
    if sys.platform == "win32":
        return ntpath.normcase(ntpath.abspath(text))
    text = os.path.abspath(text)
    if sys.platform == "darwin":
        text = unicodedata.normalize("NFC", text)
    return os.path.normcase(text)


def _valid_id(value):
    return isinstance(value, str) and bool(_ID.fullmatch(value))


def valid_file(value):
    return (isinstance(value, list) and len(value) == 3 and type(value[0]) is int
            and -(1 << 63) <= value[0] < (1 << 64) and type(value[1]) is int
            and 0 <= value[1] < (1 << 128) and type(value[2]) is int and 0 <= value[2] < (1 << 64))


def valid_gen(value):
    return (isinstance(value, list) and len(value) == 2 and type(value[0]) is int
            and 0 <= value[0] < (1 << 63) and type(value[1]) is int and -(1 << 63) <= value[1] < (1 << 64))


def same_gen(recorded_gen, incoming_gen):
    """True only when BOTH sides carry valid OS generation evidence and they match exactly."""
    return valid_gen(recorded_gen) and valid_gen(incoming_gen) and list(recorded_gen) == list(incoming_gen)


def _path_hash(path):
    return hashlib.sha256(canonical(path).encode("utf-8", "surrogatepass")).hexdigest()[:24]


def _entry_key(doc_id, path):
    return f"{doc_id}:{_path_hash(path)}"


def state_dir_of(ui=None, chat=None):
    """Best-effort profile state directory without touching the file system."""
    getter = getattr(ui, "state_directory", None) if ui is not None else None
    if callable(getter):
        try:
            value = getter()
            if value:
                return str(value)
        except Exception:   # noqa: BLE001 - a broken getter never blocks a load or save handler
            pass
    directory = getattr(getattr(chat, "store", None), "directory", None)
    return str(directory) if directory else None


def note_open(serial, *, stamped, recovered_unsaved=False, state_dir=None, file_gen=None, conflicting=False):
    """Record per-load continuity metadata for ``document_identity._open``."""
    global _meta
    clean_gen = list(file_gen) if valid_gen(file_gen) else None
    _meta = (serial, bool(stamped), bool(recovered_unsaved), state_dir, clean_gen, bool(conflicting))


def open_meta(serial=None):
    """(stamped, recovered_unsaved, state_dir, file_gen, conflicting) for ``serial``."""
    if serial is not None and _meta[0] != serial:
        return True, False, _meta[3], None, False
    return _meta[1], _meta[2], _meta[3], _meta[4], _meta[5]


def is_stamped(serial):
    """Whether the document at ``serial`` carries a persisted or verified-stamped ID."""
    return _meta[0] != serial or _meta[1]


def sync_native_id(doc_id, *, stamped=False, file_id=None, file_gen=None):
    """Sync the open document's identity and original OS file metadata to native C++."""
    try:
        from _bpy import _angelo_saved
        setter = getattr(_angelo_saved, "set_document_id", None)
        if setter is None:
            return
        clean_id = doc_id if _valid_id(doc_id) else None
        orig = None
        if clean_id and valid_file(file_id):
            size, mtime_ns = file_gen if valid_gen(file_gen) else (0, 0)
            orig = (file_id[0], file_id[1], size, mtime_ns, file_id[2])
        try:
            setter(clean_id, bool(stamped), orig)
        except TypeError:
            setter(clean_id)   # Older build or 1-arg test stub.
    except Exception:   # noqa: BLE001 - host tests or older builds without the native helper
        pass


def recovered_document():
    """During ``load_post`` of a verified recovery: ``(doc_id, orig_path, stamped, orig_file, orig_gen)``, else None."""
    try:
        from _bpy import _angelo_saved
        reader = getattr(_angelo_saved, "recovered_document", None)
        if reader is None:
            return None
        found = reader()
    except Exception:   # noqa: BLE001 - host tests or older builds without the native helper
        return None
    if not isinstance(found, tuple) or len(found) < 2:
        return None
    doc_id, orig_path = found[0], found[1]
    if not (_valid_id(doc_id) and isinstance(orig_path, str)):
        return None
    if len(found) >= 4:
        stamped = bool(found[2])
        orig_file, orig_gen = None, None
        if isinstance(found[3], tuple) and len(found[3]) == 6:
            from . import document_file_identity
            orig_file, orig_gen = document_file_identity.native_tuple(found[3])
        return doc_id, orig_path, stamped, orig_file, orig_gen
    return doc_id, orig_path, True, None, None


def _is_remote_path(path):
    """True when ``path`` is a UNC or native-detected remote network mount (never stat during load_post)."""
    text = str(path or "")
    if len(text) >= 2 and text[0] in "/\\" and text[1] in "/\\":
        return True
    try:
        from _bpy import _angelo_guard
        check = getattr(_angelo_guard, "workspace_dependency_is_remote", None)
        return bool(check and check(text))
    except Exception:   # noqa: BLE001
        return False


def _clean_float(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return float(value)
    return 0.0


def _clean_entries(raw):
    if not isinstance(raw, dict):
        return None
    version = raw.get("version")
    if version not in (1, LEDGER_VERSION):
        return None
    entries = raw.get("entries")
    if not isinstance(entries, dict):
        return None
    cleaned = {}
    for key, value in list(entries.items())[:MAX_ENTRIES * 2]:
        if not isinstance(key, str) or not isinstance(value, dict):
            continue
        latest = list(value["latest"]) if valid_file(value.get("latest")) else None
        if version == LEDGER_VERSION:
            chain = [list(item) for item in (value.get("chain") or ()) if valid_file(item)][-MAX_CHAIN:]
            pinned = [list(item) for item in (value.get("pinned") or ()) if valid_file(item)][-MAX_PINNED:]
        else:
            # Never promote v1 flat ``known`` history into a verified continuous predecessor chain.
            chain, pinned = ([latest] if latest else []), []
        upgraded_from = list(value["upgraded_from"]) if valid_file(value.get("upgraded_from")) else None
        upgraded_gen = list(value["upgraded_gen"]) if valid_gen(value.get("upgraded_gen")) else None
        cleaned[key] = {"latest": latest, "chain": chain, "pinned": pinned,
                        "stamped": bool(value.get("stamped", True)), "upgraded_from": upgraded_from,
                        "upgraded_gen": upgraded_gen, "updated": _clean_float(value.get("updated", 0.0))}
    return cleaned


def _cache_put(state_dir, entries):
    _ledgers[state_dir] = entries
    _ledgers.move_to_end(state_dir)
    while len(_ledgers) > MAX_CACHE_PROFILES:
        _ledgers.popitem(last=False)


def _read_ledger_disk(state_dir):
    """Read ``document-saves.json`` with Windows delete sharing. Returns ``(entries, status)``."""
    path = Path(state_dir) / FILE_NAME
    try:
        from . import shared_replace
        raw_text = shared_replace.read_text(path, encoding="utf-8")
    except FileNotFoundError:
        _cache_put(state_dir, {})
        return {}, "missing"
    except (OSError, UnicodeError):
        _ledgers.pop(state_dir, None)
        return None, "io_error"
    if len(raw_text.encode("utf-8", "replace")) > MAX_LEDGER_BYTES:
        _ledgers.pop(state_dir, None)
        return None, "corrupt"
    try:
        parsed = _clean_entries(json.loads(raw_text))
    except (ValueError, TypeError, OverflowError, RecursionError):
        _ledgers.pop(state_dir, None)
        return None, "corrupt"
    if parsed is None:
        _ledgers.pop(state_dir, None)
        return None, "corrupt"
    _cache_put(state_dir, parsed)
    return parsed, "ok"


def refresh_ledger(state_dir):
    """Refresh the cached ledger snapshot from disk at load/save/restore boundaries (never during UI redraw)."""
    if not state_dir:
        return {}
    entries, status = _read_ledger_disk(state_dir)
    return entries if status in ("ok", "missing") and entries is not None else {}


def _snapshot(state_dir, *, reload=False):
    if not state_dir:
        return {}
    if not reload and state_dir in _ledgers:
        return _ledgers[state_dir]
    entries, status = _read_ledger_disk(state_dir)
    return entries if status in ("ok", "missing") and entries is not None else {}


def _encode_bounded(entries):
    """Trim entries/chains deterministically so serialized UTF-8 bytes never exceed ``MAX_LEDGER_BYTES``."""
    if len(entries) > MAX_ENTRIES:
        ordered = sorted(entries.items(), key=lambda item: item[1].get("updated", 0.0), reverse=True)
        entries = dict(ordered[:MAX_ENTRIES])
    raw = json.dumps({"version": LEDGER_VERSION, "entries": entries}, separators=(",", ":"), allow_nan=False).encode("utf-8")
    while len(raw) > MAX_LEDGER_BYTES and entries:
        trimmed = False
        for rec in entries.values():
            chain = rec.get("chain") or []
            if len(chain) > 2:
                rec["chain"] = chain[-(len(chain) // 2):]
                trimmed = True
        if not trimmed:
            oldest = min(entries, key=lambda k: entries[k].get("updated", 0.0))
            del entries[oldest]
        raw = json.dumps({"version": LEDGER_VERSION, "entries": entries}, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return entries, raw


def _write_ledger_locked(state_dir, entries):
    entries, raw = _encode_bounded(entries)
    path = Path(state_dir) / FILE_NAME
    from . import owned_paths, owned_replace, shared_replace
    owned_paths.require_writable(path)
    tmp = path.with_name("%s.%d.tmp" % (path.name, os.getpid()))
    try:
        with open(tmp, "wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        owned_replace.adopt(path)
        owned_replace.replace(tmp, path)
    except Exception:
        shared_replace.discard(tmp)
        raise
    _cache_put(state_dir, entries)


def _trim_chain(chain, pinned, same_file, active_files=()):
    kept = [list(item) for item in pinned if valid_file(item)]
    if len(chain) > MAX_CHAIN:
        evicted, chain = chain[:-MAX_CHAIN], chain[-MAX_CHAIN:]
        for item in evicted:
            if (any(same_file(item, p) for p in active_files if valid_file(p))
                    and not any(same_file(item, k) for k in kept)):
                kept.append(item)
    return chain, kept[-MAX_PINNED:]


def record_save(state_dir, doc_id, path, previous_file, new_file, *, same_file, stamped=True,
                was_previously_stamped=True, previous_gen=None, active_files=()):
    """Record an Angelo document save as a verified predecessor link under a cross-process lock."""
    if not (state_dir and _valid_id(doc_id) and path):
        return
    try:
        from . import connections, owned_paths
        owned_paths.require_writable(Path(state_dir)).mkdir(parents=True, exist_ok=True, mode=0o700)
        with connections.metadata_lock(Path(state_dir), LOCK_FILE):
            entries, status = _read_ledger_disk(state_dir)
            if status == "io_error":
                return   # Never clobber on a transient I/O error.
            entries = dict(entries) if (status in ("ok", "missing") and entries is not None) else {}
            key = _entry_key(doc_id, path)
            existing = entries.get(key) or {}
            ext_latest = existing.get("latest")
            continues = (valid_file(ext_latest) and valid_file(previous_file)
                         and same_file(ext_latest, previous_file))
            if continues:
                chain = list(existing.get("chain") or ())
                pinned = list(existing.get("pinned") or ())
                upgraded_from = existing.get("upgraded_from")
                upgraded_gen = existing.get("upgraded_gen")
            else:
                chain = [list(previous_file)] if valid_file(previous_file) else []
                pinned = []
                first_stamp = bool(stamped) and not was_previously_stamped and valid_file(previous_file)
                upgraded_from = list(previous_file) if first_stamp else None
                upgraded_gen = list(previous_gen) if (first_stamp and valid_gen(previous_gen)) else None
            if valid_file(new_file):
                chain = [item for item in chain if not same_file(item, new_file)]
                chain.append(list(new_file))
                chain, pinned = _trim_chain(chain, pinned, same_file, active_files)
                latest = list(new_file)
            else:
                latest = None   # Unverified save identity: never auto-bind a later load to it.
            entries[key] = {"latest": latest, "chain": chain, "pinned": pinned,
                            "stamped": bool(stamped) or bool(existing.get("stamped")),
                            "upgraded_from": upgraded_from, "upgraded_gen": upgraded_gen, "updated": time.time()}
            _write_ledger_locked(state_dir, entries)
    except OSError:
        pass


def was_stamped(state_dir, doc_id, path, *, reload=False):
    """Whether Angelo previously saved ``doc_id`` stamped onto ``path``."""
    if not (state_dir and _valid_id(doc_id) and path):
        return False
    entry = _snapshot(state_dir, reload=reload).get(_entry_key(doc_id, path))
    return bool(entry and entry.get("stamped"))


def saved_by_angelo(state_dir, doc_id, path, recorded_file, incoming_file, same_file, *, reload=False):
    """Whether ``incoming_file`` is Angelo's latest verified save in a continuous chain from ``recorded_file``."""
    if not (state_dir and _valid_id(doc_id) and path and valid_file(recorded_file) and valid_file(incoming_file)):
        return False
    entry = _snapshot(state_dir, reload=reload).get(_entry_key(doc_id, path))
    if not entry or not valid_file(entry.get("latest")):
        return False
    return (same_file(entry["latest"], incoming_file)
            and (any(same_file(item, recorded_file) for item in entry.get("chain", ()))
                 or any(same_file(item, recorded_file) for item in entry.get("pinned", ()))))


def has_unstamped_upgrade(state_dir, doc_id, path, *, reload=False):
    if not (state_dir and _valid_id(doc_id) and path):
        return False
    entry = _snapshot(state_dir, reload=reload).get(_entry_key(doc_id, path))
    return bool(entry and valid_file(entry.get("upgraded_from")))


def upgraded_from_file(state_dir, doc_id, path, recorded_file, same_file, *, reload=False):
    if not (state_dir and _valid_id(doc_id) and path and valid_file(recorded_file)):
        return False
    entry = _snapshot(state_dir, reload=reload).get(_entry_key(doc_id, path))
    return bool(entry and valid_file(entry.get("upgraded_from")) and same_file(entry["upgraded_from"], recorded_file))


def upgraded_from_unstamped(state_dir, doc_id, path, recorded_file, incoming_file, same_file, *,
                            recorded_gen=None, reload=False):
    """Whether ``(doc_id, path)`` was stamped directly from the exact unstamped file ``recorded_file``."""
    if not (state_dir and _valid_id(doc_id) and path and valid_file(recorded_file) and valid_file(incoming_file)):
        return False
    entry = _snapshot(state_dir, reload=reload).get(_entry_key(doc_id, path))
    if not entry or not valid_file(entry.get("latest")) or not valid_file(entry.get("upgraded_from")):
        return False
    return (same_file(entry["latest"], incoming_file)
            and same_file(entry["upgraded_from"], recorded_file)
            and same_gen(recorded_gen, entry.get("upgraded_gen")))


def same_document_match(recorded_id, recorded_path, identity, path, recorded_file, file, *,
                        same_file, stamped=True, recovered_unsaved=False, state_dir=None,
                        recorded_stamped=None, recorded_gen=None, incoming_gen=None, conflicting=False):
    """Fail-closed document continuity check across stamped, unstamped, multi-chat saves, and recovery."""
    if recovered_unsaved and not recorded_path and not path and recorded_id and identity and recorded_id == identity:
        return True
    if conflicting or not (recorded_path and path) or canonical(recorded_path) != canonical(path):
        return False
    if recorded_id and identity and recorded_id == identity:
        if (recorded_stamped is False or recorded_stamped is None) and stamped and upgraded_from_file(state_dir, identity, path, recorded_file, same_file):
            return upgraded_from_unstamped(state_dir, identity, path, recorded_file, file, same_file, recorded_gen=recorded_gen)
        if same_file(recorded_file, file):
            return (True if (recorded_stamped is True or recorded_gen is None) else same_gen(recorded_gen, incoming_gen)) if (stamped and recorded_stamped is not False) else same_gen(recorded_gen, incoming_gen)
        if recorded_stamped is False:
            return upgraded_from_unstamped(state_dir, identity, path, recorded_file, file, same_file, recorded_gen=recorded_gen)
        return saved_by_angelo(state_dir, identity, path, recorded_file, file, same_file)
    if not stamped:
        if recorded_stamped is not False:
            return False   # Only explicitly unstamped chats auto-rebind to an unstamped file.
        return same_file(recorded_file, file) and same_gen(recorded_gen, incoming_gen)
    if recorded_stamped is not True and identity and not was_stamped(state_dir, recorded_id, recorded_path):
        return upgraded_from_unstamped(state_dir, identity, path, recorded_file, file, same_file,
                                       recorded_gen=recorded_gen)
    return False


def same_place_match(recorded_id, recorded_path, identity, path, *, stamped=True, state_dir=None,
                     recorded_stamped=None, conflicting=False):
    """Same canonical path where the file on disk cannot confirm identity: ask via ``CHANGED``."""
    if conflicting or not (recorded_path and path) or canonical(recorded_path) != canonical(path):
        return False
    if recorded_id and recorded_id == identity:
        return True
    # Only offer CHANGED for an unstamped incoming file when the chat explicitly came from an unstamped file.
    return not stamped and recorded_stamped is False


def elsewhere_match(record, identity, path, file, *, same_file, stamped=True,
                    recovered_unsaved=False, state_dir=None, incoming_gen=None, conflicting=False):
    """Whether the waiting ``record`` should be offered the open file (``OFFER`` or ``CHANGED``)."""
    rec_stamped, rec_gen = record.get("stamped"), record.get("gen")
    if same_document_match(record["id"], record["path"], identity, path, record["file"], file,
                           same_file=same_file, stamped=stamped, recovered_unsaved=recovered_unsaved,
                           state_dir=state_dir, recorded_stamped=rec_stamped, recorded_gen=rec_gen,
                           incoming_gen=incoming_gen, conflicting=conflicting):
        return False
    if conflicting or not (record["path"] and path):
        return False
    if record["id"] and record["id"] == identity:
        return True
    if canonical(record["path"]) != canonical(path):
        return False
    if not stamped:
        if rec_stamped is False:
            return True
        if rec_stamped is None and not was_stamped(state_dir, record["id"], record["path"]):
            return same_file(record["file"], file)
        return False
    if rec_stamped is not True and identity and not was_stamped(state_dir, record["id"], record["path"]):
        if upgraded_from_file(state_dir, identity, path, record["file"], same_file):
            return True
        if rec_stamped is False and (has_unstamped_upgrade(state_dir, identity, path)
                                     or (record["file"] is None and was_stamped(state_dir, identity, path))):
            return True
    return False


def resolve_load(ui, previous, *, failed, stored_state_fn, loaded_file_fn, prev_serial):
    """Compute ``(identity, path, file, file_gen, stamped, recovered_unsaved, conflicting)`` for ``after_load``."""
    from . import document_file_identity
    prev_stamped, prev_rec_unsaved, _, prev_gen, prev_conflict = open_meta(prev_serial)
    path = ui.bpy.data.filepath or ""
    if failed:
        return previous[0], previous[1], previous[2], prev_gen, prev_stamped, prev_rec_unsaved, prev_conflict
    if ui._restoring_snapshot:
        found, state = stored_state_fn(ui.bpy.data.scenes)
        identity, kept_path = found or previous[0], previous[1]
        return (identity, kept_path, previous[2], prev_gen, (state == "stamped" or prev_stamped),
                (prev_rec_unsaved if not kept_path else False), state == "conflicting")
    recovered = recovered_document()
    if recovered is not None and not recovered[1]:
        return recovered[0], "", None, None, False, True, False
    found, state = stored_state_fn(ui.bpy.data.scenes) if path else (None, "unstamped")
    if state == "conflicting":
        file = loaded_file_fn(path) if path else None
        return None, path, file, document_file_identity.last_gen(path) if file is not None else None, False, False, True
    if recovered is not None and path and canonical(recovered[1]) == canonical(path):
        rec_id, _rec_path, rec_stamped, rec_orig_file, rec_orig_gen = recovered
        is_doc_stamped = bool(rec_stamped)
        identity = rec_id if not is_doc_stamped else (found or rec_id)
        if rec_orig_file is not None:
            file, gen = rec_orig_file, rec_orig_gen
        elif _is_remote_path(path):
            file, gen = None, None   # Never stat an unreachable network share during Auto Save recovery.
        else:
            file = loaded_file_fn(path)
            gen = document_file_identity.last_gen(path) if file is not None else None
        return identity, path, file, gen, is_doc_stamped, False, False
    file = loaded_file_fn(path) if path else None
    gen = document_file_identity.last_gen(path) if (path and file is not None) else None
    return found, path, file, gen, (state == "stamped"), False, False
