# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which tool results count as recorded scene changes in the chat.

Pure helpers without Blender imports, shared by the chat's change summary
(chat_view) and the Changes popup (ui) so both use one definition.
"""

from collections import OrderedDict
from contextlib import contextmanager

GROUPS = ("added", "removed", "modified")
_FILE_KEYS = ("written", "deleted")
_TRANSCRIPT_CACHE_LIMIT = 4
_TRANSCRIPT_MIN_LEN = 64
_revert_gen = 0
_bound_controller = None
_transcript_cache = OrderedDict()


@contextmanager
def bound(controller):
    """Bind ``controller`` while drawing so ``change_counts``/``file_counts`` reuse its versioned cache in O(1)."""
    global _bound_controller
    previous = _bound_controller
    _bound_controller = controller
    try:
        yield
    finally:
        _bound_controller = previous


def invalidate(owner=None):
    """Drop cached transcript counts and counted-report references after edits, redaction, restore/revert, or unload."""
    global _revert_gen
    _revert_gen += 1
    _transcript_cache.clear()
    _counted.clear()
    if owner is not None and hasattr(owner, "_chat_counts_cache"):
        owner._chat_counts_cache = None


def dispose(owner=None):
    """Drop all chat count and opened-row detail caches (credential redaction or session close)."""
    invalidate(owner)
    from . import chat_rows_details
    chat_rows_details.clear_cache()


def _active_changes(result):
    if not isinstance(result, dict):
        return None
    if (result.get("dry_run") or result.get("status") == "rolled_back") and result.get("scene_changed") is False:
        return None
    return result.get("changes")


def scene_change_report(result):
    """Return the result's mutation report, its rows as the chat reads them, or None when it has none.

    Mutating tools report {added, removed, modified} lists. Read-only results
    can reuse the key differently: angelo_scene_delta returns a list of
    observation rows, which describe a comparison, not changes the tool made.
    Any dict that names one of the groups is a report (``_is_report``): a group it lacks or cannot hold is empty, an
    entry it cannot read is still a row, so a drifting report never vanishes from the summary (REVIEW-CHAT-GUARD M3).
    """
    changes = _active_changes(result)
    if not _is_report(changes):
        return None
    return dict(changes, truncated=bool(changes.get("truncated")),
                **{group: [_row(entry, group) for entry in _rows(changes, group)] for group in GROUPS})


def _names(changes):
    """``(names, added, removed)`` of a report as ``_row`` names them, without retaining stale report references."""
    rows = {name: _rows(changes, name) for name in GROUPS}
    names = frozenset(entry["name"] if type(entry) is dict and type(entry.get("name")) is str else _name(entry)
                      for group in GROUPS for entry in rows[group])
    return names, len(rows["added"]), len(rows["removed"])


_counted = {}   # Kept empty; cleared by invalidate() for backward compatibility.


def _is_report(changes):
    return isinstance(changes, dict) and any(group in changes for group in GROUPS)


def _rows(changes, group):
    """A group's entries: a list's; a dict's, by name (N6); a single name as one; none for nothing, or for a value
    that names no object (a count, a flag: REVIEW-CHAT-GUARD-3 L6)."""
    rows = changes.get(group)
    if isinstance(rows, (list, tuple)):
        return list(rows)
    if isinstance(rows, dict):
        return [dict(entry, name=entry["name"] if isinstance(entry.get("name"), str) else str(name))
                if isinstance(entry, dict) else {"name": str(name)} for name, entry in rows.items()]
    return [rows] if isinstance(rows, str) and rows else []


def _name(entry):
    record = entry if isinstance(entry, dict) else {"name": entry}
    name = record.get("name")
    return (name if isinstance(name, str) else str(name) if isinstance(name, (int, float))
            and not isinstance(name, bool) else repr(entry)[:80])


def _row(entry, group):
    """One change row as the chat and the Changes popup read it: a tool's ``{"name", "type"[, "fields"]}`` record, a
    bare object name, or what an unreadable entry is, as text. A report of names (the parallel merge's, 9060a812b84)
    raised on every draw of the chat, which then showed its console text (Director capture, 2026-10-25): no tool's
    report may, and none of its entries is silently dropped."""
    record = entry if isinstance(entry, dict) else {"name": entry}
    kind = record.get("type")
    row = dict(record, name=_name(entry), type=kind if isinstance(kind, str) else "" if kind is None else str(kind))
    if group == "modified":
        fields = record.get("fields")
        row["fields"] = [str(field) for field in fields] if isinstance(fields, (list, tuple)) else []
    return row


def _post_written_paths(result):
    post = result.get("post") if isinstance(result, dict) else None
    if not isinstance(post, dict):
        return []
    written = []
    for key in ("save", "preview", "log"):
        item = post.get(key)
        if isinstance(item, dict) and isinstance(item.get("path"), str) and item["path"]:
            written.append(item["path"])
    return written


def file_report(result):
    """The result's ``file_changes`` (plus committed ``post`` output files) as ``{"written": [str], "deleted": [str]}``."""
    files = result.get("file_changes") if isinstance(result, dict) else None
    post_written = _post_written_paths(result)
    has_files = isinstance(files, dict) and bool(files)
    if not has_files and not post_written:
        return None
    written = [str(path) for path in files["written"]] if has_files and isinstance(files.get("written"), (list, tuple)) else []
    deleted = [str(path) for path in files["deleted"]] if has_files and isinstance(files.get("deleted"), (list, tuple)) else []
    seen = set(written)
    for path in post_written:
        if path not in seen:
            written.append(path)
            seen.add(path)
    return {"written": written, "deleted": deleted}


def recorded(message):
    """Whether ``message`` reports scene or file changes (the Changes popup's list)."""
    result = message.get("result") if isinstance(message, dict) else None
    return scene_change_report(result) is not None or file_report(result) is not None


def report_problems(changes, files=None):
    """Why a tool's ``changes`` (and ``files``, its ``file_changes``) break the one schema every tool's report follows,
    or [] when they keep it (or are no such report). The schema: ``added`` and ``removed`` hold ``{"name": str,
    "type": str}`` records, ``modified`` ``{"name": str, "fields": [str]}`` records, all three present as lists in any
    dict that names one of them; ``truncated``, when given, is a bool; ``file_changes``' ``written`` and ``deleted``,
    when given, list paths. ``controller.finish_tool`` checks every tool's result with it: a producer that drifts (the
    parallel merge reported bare names, which blanked the chat on every draw: Director capture, 2026-10-25) fails its
    suites (``STRICT``), never a person's chat."""
    problems = []
    if _is_report(changes):
        for group in GROUPS:
            if not isinstance(changes.get(group), list):
                problems.append("%s is not a list: %s" % (group, repr(changes.get(group))[:40]))
                continue
            for index, row in enumerate(changes[group]):
                if not isinstance(row, dict) or not isinstance(row.get("name"), str):
                    problems.append("%s[%d] is not a record with a name: %s" % (group, index, repr(row)[:80]))
                elif group != "modified" and not isinstance(row.get("type"), str):
                    problems.append("%s[%d] has no type" % (group, index))
                elif group == "modified" and not (isinstance(row.get("fields"), list)
                                                  and all(isinstance(field, str) for field in row["fields"])):
                    problems.append("%s[%d] has no list of field names" % (group, index))
        if not isinstance(changes.get("truncated", False), bool):
            problems.append("truncated is not true or false")
    if files is not None:
        if not isinstance(files, dict):
            problems.append("file_changes is not a record: %s" % repr(files)[:40])
        else:
            problems += ["file_changes.%s is not a list of paths" % key for key in ("written", "deleted")
                         if key in files and not (isinstance(files[key], list)
                                                  and all(isinstance(path, str) for path in files[key]))]
    return problems[:8]


STRICT = "ANGELO_STRICT_CHANGE_REPORTS"   # Set by the suite runner (not for LIVE suites): drift is an error there.
_drift_logged = set()


def drifted(tool, problems, result):
    """``result`` of ``tool`` whose change report breaks the schema. In a suite (``STRICT``) it keeps everything it
    says (partial changes, recovery, files, its own error) and adds the drift: its ``change_report_problems``, and
    the tool's error when it had none, so the suite fails. Otherwise the result as it is (the chat reads its rows
    normalized), logged once per tool."""
    import os
    if os.environ.get(STRICT) == "1":
        flagged = dict(result, change_report_problems=problems)
        if not flagged.get("error"):
            flagged.update(error_code="CHANGE_REPORT_SCHEMA", error="%s reported scene changes outside the one "
                           "schema: %s" % (tool, "; ".join(problems)))
        return flagged
    if tool not in _drift_logged:
        _drift_logged.add(tool)
        print("Angelo: %s reported scene changes outside the schema: %s" % (tool, "; ".join(problems)))
    return result


def _group_sizes(changes):
    return tuple(len(group) if isinstance(group := changes.get(name), (list, tuple, dict)) else -1 for name in GROUPS)


def _file_sizes(files):
    return tuple(len(items) if isinstance(items := files.get(key), (list, tuple)) else -1 for key in _FILE_KEYS)


def _direct_change_counts(messages):
    identities, added, removed = set(), 0, 0
    for message in messages:
        result = message.get("result") if isinstance(message, dict) and not message.get("reverted") else None
        changes = _active_changes(result)
        if not _is_report(changes):
            continue
        names, plus, minus = _names(changes)
        added, removed = added + plus, removed + minus
        identities.update(names)
    return len(identities), added, removed


def _direct_file_counts(messages):
    written, deleted = set(), set()
    for message in messages:
        files = file_report(message.get("result")) if isinstance(message, dict) \
            and not message.get("reverted") else None
        if files is not None:
            written.update(files["written"])
            deleted.update(files["deleted"])
    return len(written | deleted), len(written), len(deleted)


def _scan_slice(messages, start, stop, change_entries, file_entries, pending):
    added_change = False
    added_file = False
    for index in range(start, stop):
        message = messages[index]
        if not isinstance(message, dict):
            continue
        result = message.get("result")
        if message.get("status") == "running" or (message.get("role") in ("tool", "activity") and result is None):
            pending.append((message, result))
        if isinstance(result, dict):
            changes = _active_changes(result)
            if _is_report(changes):
                change_entries.append([message, bool(message.get("reverted")), changes, _group_sizes(changes)])
                added_change = True
            files = file_report(result)
            if files is not None:
                file_entries.append([message, bool(message.get("reverted")), files, _file_sizes(files)])
                added_file = True
    return added_change, added_file


def _recompute_changes(change_entries):
    identities, added, removed = set(), 0, 0
    kept = []
    for entry in change_entries:
        message = entry[0]
        reverted = bool(message.get("reverted"))
        result = message.get("result")
        changes = _active_changes(result)
        if not _is_report(changes):
            continue
        entry[1] = reverted
        entry[2] = changes
        entry[3] = _group_sizes(changes)
        kept.append(entry)
        if reverted:
            continue
        names, plus, minus = _names(changes)
        added, removed = added + plus, removed + minus
        identities.update(names)
    change_entries[:] = kept
    return len(identities), added, removed


def _recompute_files(file_entries):
    written, deleted = set(), set()
    kept = []
    for entry in file_entries:
        message = entry[0]
        reverted = bool(message.get("reverted"))
        result = message.get("result")
        parsed = file_report(result)
        if parsed is None:
            continue
        entry[1] = reverted
        entry[2] = parsed
        entry[3] = _file_sizes(parsed)
        kept.append(entry)
        if reverted:
            continue
        written.update(parsed["written"])
        deleted.update(parsed["deleted"])
    file_entries[:] = kept
    return len(written | deleted), len(written), len(deleted)


def _transcript_entry(messages):
    key = id(messages)
    length = len(messages)
    entry = _transcript_cache.get(key)
    if (entry is not None and entry["ref"] is messages and length >= entry["length"]
            and (entry["length"] == 0 or (messages[0] is entry["first"] and messages[entry["length"] - 1] is entry["last"]))):
        _transcript_cache.move_to_end(key)
        dirty_change = False
        dirty_file = False
        if entry["pending"]:
            still_pending = []
            seen_change = {id(item[0]) for item in entry["change_entries"]}
            seen_file = {id(item[0]) for item in entry["file_entries"]}
            for msg, prev_res in entry["pending"]:
                cur_res = msg.get("result")
                if cur_res is not prev_res or msg.get("status") != "running":
                    if isinstance(cur_res, dict):
                        changes = _active_changes(cur_res)
                        if _is_report(changes) and id(msg) not in seen_change:
                            entry["change_entries"].append([msg, bool(msg.get("reverted")), changes, _group_sizes(changes)])
                            seen_change.add(id(msg))
                            dirty_change = True
                        files = file_report(cur_res)
                        if files is not None and id(msg) not in seen_file:
                            entry["file_entries"].append([msg, bool(msg.get("reverted")), files, _file_sizes(files)])
                            seen_file.add(id(msg))
                            dirty_file = True
                if msg.get("status") == "running" or (msg.get("role") in ("tool", "activity") and cur_res is None):
                    still_pending.append((msg, cur_res))
            entry["pending"] = still_pending
        if length > entry["length"]:
            add_c, add_f = _scan_slice(messages, entry["length"], length, entry["change_entries"], entry["file_entries"], entry["pending"])
            dirty_change = dirty_change or add_c
            dirty_file = dirty_file or add_f
            entry["length"] = length
            entry["first"] = messages[0]
            entry["last"] = messages[length - 1]
        if dirty_change:
            entry["change_result"] = None
        if dirty_file:
            entry["file_result"] = None
        return entry
    change_entries, file_entries, pending = [], [], []
    _scan_slice(messages, 0, length, change_entries, file_entries, pending)
    entry = {
        "ref": messages, "length": length,
        "first": messages[0] if length else None, "last": messages[length - 1] if length else None,
        "change_entries": change_entries, "file_entries": file_entries, "pending": pending,
        "change_result": None, "file_result": None,
    }
    _transcript_cache[key] = entry
    if len(_transcript_cache) > _TRANSCRIPT_CACHE_LIMIT:
        _transcript_cache.popitem(last=False)
    return entry


def _controller_cache(messages):
    controller = _bound_controller
    if controller is None:
        return None, None
    state = getattr(controller, "state", None)
    if not isinstance(state, dict) or state.get("messages") is not messages:
        return None, None
    version = getattr(controller, "version", None)
    if version is None:
        return None, None
    sig = (state.get("id"), id(messages), len(messages), version, _revert_gen)
    cached = getattr(controller, "_chat_counts_cache", None)
    if cached is not None and cached[0] == sig:
        return controller, cached
    fresh = [sig, None, None]
    try:
        controller._chat_counts_cache = fresh
    except AttributeError:
        return None, None
    return controller, fresh


def change_counts(messages):
    """Changed object names plus added and removed counts across unreverted messages."""
    ctrl, ctrl_cached = _controller_cache(messages)
    if ctrl_cached is not None and ctrl_cached[1] is not None:
        return ctrl_cached[1]
    if ctrl is not None and type(messages) is list and len(messages) > _TRANSCRIPT_MIN_LEN:
        entry = _transcript_entry(messages)
        result = entry["change_result"]
        if result is not None:
            for item in entry["change_entries"]:
                msg, rev, ch, sizes = item
                res = msg.get("result")
                cur_ch = _active_changes(res)
                if bool(msg.get("reverted")) != rev or cur_ch is not ch or not _is_report(cur_ch) or (
                        _group_sizes(cur_ch) != sizes):
                    result = None
                    break
        if result is None:
            result = _recompute_changes(entry["change_entries"])
            entry["change_result"] = result
    else:
        result = _direct_change_counts(messages)
    if ctrl_cached is not None:
        ctrl_cached[1] = result
    return result


def file_counts(messages):
    ctrl, ctrl_cached = _controller_cache(messages)
    if ctrl_cached is not None and ctrl_cached[2] is not None:
        return ctrl_cached[2]
    if ctrl is not None and type(messages) is list and len(messages) > _TRANSCRIPT_MIN_LEN:
        entry = _transcript_entry(messages)
        result = entry["file_result"]
        if result is not None:
            for item in entry["file_entries"]:
                msg, rev, fl, sizes = item
                res = msg.get("result")
                cur_fl = file_report(res)
                if bool(msg.get("reverted")) != rev or cur_fl != fl or cur_fl is None or (
                        _file_sizes(cur_fl) != sizes):
                    result = None
                    break
        if result is None:
            result = _recompute_files(entry["file_entries"])
            entry["file_result"] = result
    else:
        result = _direct_file_counts(messages)
    if ctrl_cached is not None:
        ctrl_cached[2] = result
    return result
