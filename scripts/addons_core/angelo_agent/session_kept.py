# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What a build keeps of a chat it cannot fully read: ``<id>.json.<UTC time>[-n].unreadable`` beside the chat.

``SessionStore.load`` keeps the file (``preserve``) before anything rewrites a
chat that loaded unverified or with a top-level field this build does not know,
so a later build may still read it (``session_journal``, "Other builds"). A key
bound later is redacted in these copies too (``redact_kept``,
``activity_rows.bind_key``). Nothing removes a kept copy; a load removes only an
empty kept name a kill left mid-copy (``session_journal.discard_stale``).

Only a top-level field or a record part this build does not know, or a version
it does not read, keeps the file: a later build's field nested inside one this
build cleans (an option, a task-memory or runtime-session field) is dropped by
the first save here, silently and without a copy. A later build must therefore
add data at the top level of the document or of a record, or raise the version.
"""

import errno
import json
import os
import re
import stat
import time
from pathlib import Path

from . import nofollow, owned_paths, session_journal

# Names one UTC second can give the copies of one chat (two instances keeping it at once take the next).
KEPT_NAMES = 100
_SPACE = re.compile(r"[ \t\n\r]*")


def kept_copies(path):
    """The copies kept of the chat file ``path``, oldest name first."""
    prefix = path.name + "."
    with os.scandir(path.parent) as entries:
        return sorted(path.parent / entry.name for entry in entries
                      if entry.name.startswith(prefix) and entry.name.endswith(".unreadable"))


def preserve(path):
    """Keep the file at ``path`` beside it as ``<name>.<UTC time>.unreadable`` before anything rewrites it.

    A hard link where the file system has them (atomic, no copy; the rewrite then replaces only the chat's own
    name), else a synced copy, then the folder is synced. The kept name is created exclusively: a second
    instance keeping the same chat in the same second never replaces another's copy, it takes the next name
    (``-2``, ``-3``, ...), or reuses one that already holds this very file (a hard link of it). A copy that
    fails leaves neither its temporary file nor the name. Returns the name kept, the name of an earlier copy
    of the same file, or "" when there is no regular file to keep; raises ``OSError`` when it cannot keep it.
    """
    try:
        status = os.stat(path, follow_symlinks=False)
    except FileNotFoundError:
        return ""
    if not stat.S_ISREG(status.st_mode):
        return ""  # A link or anything else is replaced as itself; what it points to is never written.
    data = None
    for earlier in kept_copies(path):
        try:
            kept = os.stat(earlier, follow_symlinks=False)
            if (kept.st_dev, kept.st_ino) == (status.st_dev, status.st_ino):
                return earlier.name
            if kept.st_size == status.st_size:
                data = session_journal.read_bytes(path) if data is None else data
                if session_journal.read_bytes(earlier) == data:   # A kept copy redact_kept rewrites.
                    return earlier.name
        except OSError:
            continue  # Removed meanwhile (another instance's failed copy), or unreadable: compared by link only.
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    links = True
    for number in range(1, KEPT_NAMES + 1):
        name = "%s.%s%s.unreadable" % (path.name, stamp, "-%d" % number if number > 1 else "")
        target = path.parent / name
        try:
            if links:
                try:
                    owned_paths.require_writable(target)
                    os.link(path, target)  # Checked above: a regular file, not a link. Never replaces a name.
                except FileExistsError:
                    raise
                except OSError:  # No hard links here (FAT, exFAT, some network shares): a synced copy.
                    links = False
            if not links:
                _copy_new(path, target)
        except FileExistsError:  # Another instance's copy holds this name.
            try:
                held = os.stat(target, follow_symlinks=False)
            except OSError:
                continue
            if (held.st_dev, held.st_ino) == (status.st_dev, status.st_ino):
                return name  # It kept this very file.
            continue
        _sync_folder(path.parent)  # The kept name is durable before any rewrite of the chat.
        return name
    raise FileExistsError(errno.EEXIST, "No free name to keep the conversation journal under", str(path))


def _copy_new(path, target):
    """A synced copy of ``path`` at the new name ``target``; ``FileExistsError`` when the name is taken.

    The name is created exclusively and empty first, then the copy (``session_journal.rewrite``: its own
    temporary file, synced) replaces only that placeholder. On failure neither the temporary file nor the
    name is left.
    """
    owned_paths.require_writable(target)
    os.close(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | session_journal.BINARY, 0o600))
    try:
        session_journal.rewrite(target, session_journal.read_bytes(path))
    except BaseException:
        try:
            os.unlink(target)
        except OSError:
            pass
        raise


def redact_kept(path, secret):
    """Redact ``secret`` in the copies kept of the chat file ``path``; returns the names that may still hold it.

    A copy is a format this build may not read, so only the key's bytes change: its JSON-encoded forms (raw
    UTF-8 and ``\\u`` escapes) become ``[REDACTED]``, inside the JSON string that held the key. A copy is
    written back only when it then holds as many JSON values as before, every line counted, also past a damaged
    one (``_json_values``): a key whose bytes also occur outside a string is left, and returned. It is written
    atomically and synced: ``session_journal.rewrite`` (a temporary file, ``fsync``, ``os.replace``), then the
    folder. A copy is never changed in place, so one that is still a hard link of the chat file leaves the chat
    file as it is (its next save rewrites it).
    """
    if not secret:
        return []
    forms = {json.dumps(secret, ensure_ascii=escaped)[1:-1].encode("utf-8") for escaped in (False, True)}
    try:
        copies = kept_copies(path)
    except OSError:
        return []  # No folder to list: no copy either.
    held, written = [], False
    for kept in copies:
        try:
            if not stat.S_ISREG(os.stat(kept, follow_symlinks=False).st_mode):
                continue
            data = session_journal.read_bytes(kept)   # Shares delete, as every reader of a rewritten copy.
            clean = data
            for form in forms:
                clean = clean.replace(form, b"[REDACTED]")
            if clean == data:
                continue
            if _json_values(clean) < _json_values(data):
                held.append(kept.name)
                continue
            session_journal.rewrite(kept, clean)
            written = True
        except OSError:
            held.append(kept.name)
    if written:
        _sync_folder(path.parent)
    return held


def _json_values(data):
    """How many JSON values ``data`` holds one after another (a base and its records). Past a value that does not
    parse (damage, a torn record) counting resumes on the next line, so every record line is checked."""
    text, decoder, count, index = data.decode("utf-8", "replace"), json.JSONDecoder(), 0, 0
    while True:
        index = _SPACE.match(text, index).end()
        if index == len(text):
            return count
        try:
            index = decoder.raw_decode(text, index)[1]
            count += 1
        except ValueError:
            end = text.find("\n", index)
            if end < 0:
                return count
            index = end + 1


def _sync_folder(folder):
    if os.name != "nt":
        fd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def index_records(directory, raw, state):
    """``(records, active, state)`` of a chat list (``conversations.json``) as ``kept_state.read`` read it. A chat
    is left out only when its file is known to be gone, never when it can't be told now; a value that is no chat
    list makes the state ``DAMAGED``."""
    from . import kept_state
    from .session_validation import index_record
    if state != kept_state.OK:
        return {}, None, state
    if not isinstance(raw, dict) or not isinstance(raw.get("sessions", []), list):
        return {}, None, kept_state.DAMAGED
    records = {}
    for entry in raw.get("sessions", []):
        record = index_record(entry)
        if record and kept_state.present(Path(directory) / "sessions" / (record["id"] + ".json")) is not False:
            records[record["id"]] = record
    active = raw.get("active") if isinstance(raw.get("active"), str) and raw.get("active") in records else None
    return records, active, state


def take_kept_index(directory, path, records):
    """Add to ``records`` the chats listed by copies of the chat list an earlier save kept beside it because it
    couldn't read it (``kept_state``); the copies that were read, to remove once a save lists them."""
    from . import kept_state
    taken = []
    for kept, value in kept_state.kept_values(path):
        listed, _active, state = index_records(directory, value, kept_state.OK)
        if state == kept_state.OK:
            for identity, record in listed.items():
                records.setdefault(identity, record)
            taken.append(kept)
    return taken


def recovered_index(folder):
    """A switcher entry for every chat file in ``folder`` (``sessions/``), for a chat list that could not be read: its
    title and connection come back when it is opened. Nothing when the folder can't be listed."""
    from .session_validation import index_record
    records = {}
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                stem, suffix = os.path.splitext(entry.name)
                if suffix != ".json":
                    continue   # A kept copy, a journal's temporary file.
                try:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    updated = entry.stat(follow_symlinks=False).st_mtime
                except OSError:
                    updated = 0   # Listed all the same: unknown is never gone.
                record = index_record({"id": stem, "updated": updated})
                if record:
                    records[record["id"]] = record
    except OSError:
        return {}
    return records


OWED = ".owed"   # Beside a chat list whose last save was refused (``mark_owed``).
INDEX_LOCK = "conversations.lock"   # Serializes concurrent chat-list writes across Angelo processes.


def _merge_concurrent_sessions(path, payload):
    """Merge concurrent chat-list changes under ``INDEX_LOCK``: keep strictly newer on-disk metadata, preserve
    concurrent additions whose journals exist on disk, and drop stale records whose journals were already deleted."""
    from . import kept_state
    raw, state = kept_state.read(path)
    listed = {}
    if state == kept_state.OK:
        parsed_listed, _active, parsed_state = index_records(path.parent, raw, state)
        if parsed_state == kept_state.OK:
            listed = parsed_listed
    sessions_dir = path.parent / "sessions"
    merged = {}
    for entry in (payload.get("sessions") or ()):
        if not (isinstance(entry, dict) and entry.get("id")):
            continue
        sid = entry["id"]
        if kept_state.present(sessions_dir / (sid + ".json")) is False:
            continue   # Journal already deleted on disk (or sessions/ absent): never resurrect stale metadata.
        disk_rec = listed.get(sid)
        if disk_rec is not None and (disk_rec.get("updated") or 0) > (entry.get("updated") or 0):
            merged[sid] = disk_rec   # Preserve strictly newer metadata written by another process.
        else:
            merged[sid] = entry
    for sid, disk_rec in listed.items():
        if sid not in merged and kept_state.present(sessions_dir / (sid + ".json")) is True:
            merged[sid] = disk_rec
    active = payload.get("active")
    if active not in merged:
        active = max(merged.values(), key=lambda r: r.get("updated") or 0, default={}).get("id")
    return dict(payload, active=active, sessions=list(merged.values()))


def write_index(path, payload, refused_at=None):
    """Write the chat list ``payload`` whole at ``path`` (``shared_replace``) under ``INDEX_LOCK``: None when written.
    Merges concurrently added sessions from disk under the lock and uses a unique temp filename so parallel Angelo
    instances never lose each other's chats. When refused (on Windows its file held open past the retries) the list is
    marked owed and the time of the refusal returned, said once."""
    import uuid
    owned_paths.require_writable(path)
    from . import connections, shared_replace
    temporary = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        with connections.metadata_lock(path.parent, INDEX_LOCK):
            merged = _merge_concurrent_sessions(path, payload)
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(merged, handle, ensure_ascii=False, allow_nan=False)
                handle.flush()
                os.fsync(handle.fileno())
            shared_replace.replace(temporary, path)
    except OSError as error:
        shared_replace.discard(temporary)
        if refused_at is None:
            print("Angelo: the chat list could not be saved yet; Angelo tries again:", error)
        mark_owed(path)
        return time.monotonic()
    return None


def retry_due(refused_at):
    """Whether an owed chat list is saved now: never refused, or ``shared_replace.RETRY_SECONDS`` after it was."""
    from . import shared_replace
    return refused_at is None or time.monotonic() - refused_at >= shared_replace.RETRY_SECONDS


def mark_owed(path):
    """A chat list whose save was refused (Windows: its file held open, ``shared_replace``): a marker beside it, so
    a load before a later save lands lists every chat on disk again (``owed``), never losing one made meanwhile from
    the switcher (quit with the save still refused)."""
    try:
        os.close(nofollow.open(str(path) + OWED, os.O_CREAT | os.O_WRONLY, 0o600))
    except OSError as error:
        print("Angelo: the chat list's owed save could not be marked:", error)


def owed(path):
    return os.path.lexists(str(path) + OWED)


def settled(path, kept):
    """A chat list saved whole: the copies it holds now (``kept``) and its owed marker go. Returns no copies."""
    owned_paths.require_writable(path)
    from . import kept_state
    kept_state.remove_copies(kept)
    try:
        os.unlink(str(path) + OWED)
    except FileNotFoundError:
        pass
    except OSError as error:   # Left: the next load lists the chats on disk again, which loses nothing.
        print("Angelo: the chat list's owed marker could not be removed:", error)
    return []
