# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Person-named folder extraction and per-chat cache for ``write_roots`` (doc/angelo/write_roots.rst).

Extracts absolute or ``~``-prefixed paths written in the person's own chat messages (never agent,
tool, worker brief, plan-copy or external-task rows: ``request_rows.own_words`` / ``persons_text``).
Uses the folder itself if it exists as a directory, its parent if it is an existing file, else its
nearest existing parent directory, always non-recursive and subject to base exclusions.

No ``bpy``: host-testable.
"""

import os
import re
import sys
import threading

from . import request_rows
from . import write_roots_policy as policy

_QUOTED_RE = re.compile(r'"([^"\r\n]+)"|\'([^\'\r\n]+)\'|`([^`\r\n]+)`')
_UNQUOTED_RE = re.compile(
    r"(?<![A-Za-z0-9_.:/\\-])"
    r"(~[/\\][^\s\"'`<>|;()\[\]{}]+|"
    r"[A-Za-z]:[/\\][^\s\"'`<>|;()\[\]{}]+|"
    r"/(?!/)[^\s\"'`<>|;()\[\]{}]+)"
)
_TRAILING_PUNCT = ".,;:!?)]}\"'`"

_lock = threading.RLock()
_named_by_chat = {}     # chat_id -> list[str]
_named_seen_rows = {}   # chat_id -> int transcript rows scanned


def person_send_text(controller, text, *, host_request=None, host_kind=None, from_plan=False,
                     consumes_draft=True):
    """Extract only the person's own words for a pending send, matching ``request_rows.persons_text``."""
    if (host_request is not None or host_kind is not None or from_plan
            or getattr(controller, "_from_plan", False)
            or getattr(controller, "_external_task", False) or not isinstance(text, str) or not text):
        return ""
    from . import planning_state
    state = getattr(controller, "state", None) if isinstance(getattr(controller, "state", None), dict) else {}
    messages = state.get("messages") or ()
    choice = getattr(controller, "_plan_choice", None)
    if not isinstance(choice, dict):
        choice = planning_state.choice_for_text(messages, text)
    if isinstance(choice, dict):
        row = {"role": "user", "text": text, "plan_choice": dict(choice)}
    else:
        for prev in reversed(list(messages)):
            if isinstance(prev, dict) and prev.get("role") == "user" and prev.get("text") == text:
                if prev.get("from_plan") is True or prev.get("request_kind"):
                    return ""
                break
        mark = (state.get("options", {}).get("plan_draft")
                if consumes_draft and isinstance(state.get("options"), dict) else None)
        row = {"role": "user", "text": text, **({"from_plan": True} if planning_state.marked(mark, text) else {})}
    if not request_rows.own_words(row):
        return ""
    return request_rows.persons_text(row) or ""


def _is_candidate_path(token, platform):
    if not token or "\0" in token or policy._URL_SCHEME_RE.match(token):
        return False
    if token.startswith(("//", "\\\\")):   # Never Blender-relative or UNC network shares.
        return False
    if token.startswith(("~/", "~\\")) or token == "~":
        return True
    if len(token) >= 3 and token[0].isalpha() and token[1] == ":" and token[2] in ("/", "\\"):
        return True
    return platform != "win32" and token.startswith("/")


def _raw_path_candidates(text, platform):
    """Yield raw absolute or ``~``-prefixed path tokens from ``text``."""
    if not isinstance(text, str) or not text:
        return
    consumed = []
    for match in _QUOTED_RE.finditer(text):
        token = (match.group(1) or match.group(2) or match.group(3) or "").strip()
        if token and _is_candidate_path(token, platform):
            consumed.append((match.start(), match.end()))
            yield token
    for match in _UNQUOTED_RE.finditer(text):
        start, end = match.span()
        if any(a <= start and end <= b for a, b in consumed):
            continue
        ws = start
        while ws > 0 and not text[ws - 1].isspace():
            ws -= 1
        if "://" in text[ws:start]:
            continue
        token = match.group(1).rstrip(_TRAILING_PUNCT)
        if token:
            yield token


def _unsafe_join_tail(rest):
    """True when ``rest`` starts with a path root or Windows drive prefix that makes ``join()`` drop its base."""
    return bool(rest) and (rest[0] in ("/", "\\") or (len(rest) >= 2 and rest[0].isalpha() and rest[1] == ":"))


def expand_and_normalize(token, home_dir, platform):
    pm = policy._pathmod(platform)
    if token == "~":
        expanded = home_dir
    elif token.startswith(("~/", "~\\")):
        rest = token[2:]
        if _unsafe_join_tail(rest):
            return None
        expanded = pm.join(home_dir, rest) if rest else home_dir
    else:
        expanded = token
    if platform == "win32":
        expanded = expanded.replace("/", "\\")
    return pm.normpath(expanded)


def _is_windows_drive_token(token):
    return len(token) >= 3 and token[0].isalpha() and token[1] == ":" and token[2] in ("/", "\\")


def canonical_token_key(token, *, home=None, platform=None):
    """Canonical key for one complete path token (normalizing separators, ``~``, and trailing slashes)."""
    if not isinstance(token, str):
        return None
    cleaned = token.strip()
    plat = policy._platform(platform)
    token_plat = "win32" if _is_windows_drive_token(cleaned) else plat
    if not _is_candidate_path(cleaned, token_plat):
        return None
    home_dir = policy._home(home)
    if token_plat == "win32" and cleaned.startswith(("~/", "~\\")):
        expanded = expand_and_normalize(cleaned, home_dir, "win32")
    elif cleaned.startswith("~\\") and token_plat != "win32":
        expanded = expand_and_normalize(cleaned.replace("\\", "/"), home_dir, token_plat)
    else:
        expanded = expand_and_normalize(cleaned, home_dir, token_plat)
    return policy._norm_key(expanded, token_plat) if expanded else None


def path_tokens(text, *, home=None, platform=None):
    """Return a frozenset of canonical complete path tokens parsed from ``text`` using the collector's parser."""
    if not isinstance(text, str) or not text:
        return frozenset()
    plat = policy._platform(platform)
    keys = set()
    for raw in _raw_path_candidates(text, plat):
        key = canonical_token_key(raw, home=home, platform=plat)
        if key:
            keys.add(key)
    return frozenset(keys)


def extract_named_paths(text, *, home=None, environ=None, platform=None, temp_dirs=()):
    """Extract normalized existing folders from a person's message text (non-recursive ``named`` roots)."""
    plat = policy._platform(platform)
    home_dir = policy._home(home)
    env = policy._environ(environ)
    results, seen = [], set()
    for token in _raw_path_candidates(text, plat):
        if not _is_candidate_path(token, plat) or policy.has_raw_hidden_component(token, plat):
            continue
        candidate = expand_and_normalize(token, home_dir, plat)
        if not candidate:
            continue
        # Reject before walking upward so ``~/.config/missing/x`` or hidden/config symlink aliases never walk up.
        if policy.is_hidden_or_config_base(candidate, home=home_dir, environ=env, platform=plat, temp_dirs=temp_dirs):
            continue
        resolved = policy.nearest_existing_dir(candidate, platform=plat)
        if not resolved:
            continue
        if policy.is_hidden_or_config_base(resolved, home=home_dir, environ=env, platform=plat, temp_dirs=temp_dirs):
            continue
        real = policy._real_path(resolved, plat)
        rk = policy._norm_key(real, plat)
        if policy._is_fs_root(rk, plat):
            continue
        if policy.is_hidden_or_config_base(real, home=home_dir, environ=env, platform=plat, temp_dirs=temp_dirs,
                                           already_real=True):
            continue
        if rk not in seen:
            seen.add(rk)
            results.append(real)
    return results


def note_person_text(chat_id, text, *, home=None, environ=None, platform=None, temp_dirs=()):
    """Extract and record named folders from one person message ``text`` for ``chat_id``."""
    if not chat_id or not isinstance(text, str) or not text:
        return []
    plat = policy._platform(platform)
    extracted = extract_named_paths(text, home=home, environ=environ, platform=plat, temp_dirs=temp_dirs)
    if not extracted:
        return []
    with _lock:
        existing = list(_named_by_chat.get(chat_id, ()))
        seen = {policy._norm_key(p, plat) for p in existing}
        added = []
        for folder in extracted:
            key = policy._norm_key(folder, plat)
            if key not in seen:
                seen.add(key)
                existing.append(folder)
                added.append(folder)
        if added:
            _named_by_chat[chat_id] = existing
    return added


def scan_person_messages(chat_id, messages, *, home=None, environ=None, platform=None, temp_dirs=()):
    """Incrementally extract named folders from person-authored transcript rows only."""
    if not chat_id or not isinstance(messages, (list, tuple)):
        return []
    plat = policy._platform(platform)
    with _lock:
        start = _named_seen_rows.get(chat_id, 0)
        shrunk = start > len(messages)
        prev_existing = list(_named_by_chat.get(chat_id, ())) if shrunk else None
        if shrunk:
            start = 0
            existing = []
        else:
            existing = list(_named_by_chat.get(chat_id, ()))
    seen = {policy._norm_key(p, plat) for p in existing}
    added = False
    for row in messages[start:]:
        if not request_rows.own_words(row):
            continue
        text = request_rows.persons_text(row)
        if not text:
            continue
        for folder in extract_named_paths(text, home=home, environ=environ, platform=plat, temp_dirs=temp_dirs):
            key = policy._norm_key(folder, plat)
            if key not in seen:
                seen.add(key)
                existing.append(folder)
                added = True
    changed = (existing != prev_existing) if shrunk else added
    with _lock:
        _named_seen_rows[chat_id] = len(messages)
        if changed or chat_id not in _named_by_chat:
            _named_by_chat[chat_id] = existing
        return list(_named_by_chat[chat_id])


def sync_unread_messages(chat_id, messages, *, home=None, environ=None, platform=None, temp_dirs_fn=None):
    """Advance incremental transcript cursor with 0 filesystem calls when new rows carry no path candidates."""
    if not chat_id or not isinstance(messages, (list, tuple)):
        return False
    total = len(messages)
    with _lock:
        start = _named_seen_rows.get(chat_id, 0)
        if start == total:
            return False
        shrunk = start > total
        prev_existing = list(_named_by_chat.get(chat_id, ())) if shrunk else None
        if shrunk:
            start = 0
    plat = policy._platform(platform)
    candidate_texts = []
    for row in messages[start:]:
        if not request_rows.own_words(row):
            continue
        text = request_rows.persons_text(row)
        if text and any(True for _ in _raw_path_candidates(text, plat)):
            candidate_texts.append(text)
    if not candidate_texts and not shrunk:
        with _lock:
            _named_seen_rows[chat_id] = total
            _named_by_chat.setdefault(chat_id, [])
        return False
    temp_dirs = temp_dirs_fn() if callable(temp_dirs_fn) else ()
    with _lock:
        existing = [] if shrunk else list(_named_by_chat.get(chat_id, ()))
    seen = {policy._norm_key(p, plat) for p in existing}
    added = False
    for text in candidate_texts:
        for folder in extract_named_paths(text, home=home, environ=environ, platform=plat, temp_dirs=temp_dirs):
            key = policy._norm_key(folder, plat)
            if key not in seen:
                seen.add(key)
                existing.append(folder)
                added = True
    changed = (existing != prev_existing) if shrunk else added
    with _lock:
        _named_seen_rows[chat_id] = total
        if changed or chat_id not in _named_by_chat:
            _named_by_chat[chat_id] = existing
    return changed


def named_folders(chat_id):
    with _lock:
        return list(_named_by_chat.get(chat_id, ()))


def forget_chat(chat_id):
    with _lock:
        _named_by_chat.pop(chat_id, None)
        _named_seen_rows.pop(chat_id, None)


def _resolve_longest_existing(path_str, platform):
    """Resolve symlinks on the longest existing ancestor, keeping any uncreated tail."""
    pm = policy._pathmod(platform)
    if platform != sys.platform:
        return pm.normpath(path_str)
    head, tail = pm.normpath(path_str), []
    for _ in range(256):
        if os.path.exists(head):
            real = os.path.realpath(head)
            return pm.join(real, *reversed(tail)) if tail else real
        parent, leaf = pm.split(head)
        if not parent or parent == head:
            return pm.normpath(path_str)
        if leaf:
            tail.append(leaf)
        head = parent
    return pm.normpath(path_str)


def _raw_to_folder_candidate(raw, *, base_filepath="", is_dir=False, home=None, platform=None):
    """Parse an RNA path string into its raw candidate folder path (no realpath/policy work)."""
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text or "\0" in text or policy._URL_SCHEME_RE.match(text) or text.startswith("\\\\"):
        return None
    plat = policy._platform(platform)
    pm = policy._pathmod(plat)
    trailing_sep = text.endswith(("/", "\\"))
    if text.startswith("//"):
        rest = text[2:]
        if not base_filepath or _unsafe_join_tail(rest):
            return None
        base_dir = pm.dirname(str(base_filepath))
        joined = pm.join(base_dir, rest) if rest else base_dir
        if policy.has_raw_hidden_component(joined, plat):
            return None
        candidate = pm.normpath(joined)
    elif text == "~" or text.startswith(("~/", "~\\")):
        if policy.has_raw_hidden_component(text, plat):
            return None
        candidate = expand_and_normalize(text, policy._home(home), plat)
        if not candidate:
            return None
    elif pm.isabs(text):
        if policy.has_raw_hidden_component(text, plat):
            return None
        candidate = pm.normpath(text)
    else:
        return None
    folder = (pm.normpath(candidate) if (is_dir or trailing_sep or (plat == sys.platform and os.path.isdir(candidate)))
              else pm.dirname(candidate))
    return folder or None


def _resolve_rna_folder(raw, *, base_filepath="", is_dir=False, home=None, environ=None,
                        platform=None, temp_dirs=(), policy_ctx=None, folder_cache=None):
    """Resolve an RNA file or directory value to its non-recursive folder, or ``None`` if excluded."""
    plat = policy._platform(platform)
    folder = _raw_to_folder_candidate(raw, base_filepath=base_filepath, is_dir=is_dir, home=home, platform=plat)
    if not folder:
        return None
    if folder_cache is not None and folder in folder_cache:
        return folder_cache[folder]
    ctx = policy_ctx if policy_ctx is not None else policy.make_policy_context(
        home=home, environ=environ, platform=plat, temp_dirs=temp_dirs)
    result = None
    if not policy.is_hidden_or_config_base(folder, ctx=ctx):
        resolved = _resolve_longest_existing(folder, plat)
        if (not policy._is_fs_root(policy._norm_key(resolved, plat), plat)
                and not policy.is_hidden_or_config_base(resolved, ctx=ctx, already_real=True)):
            result = resolved
    if folder_cache is not None:
        folder_cache[folder] = result
    return result


def reset():
    with _lock:
        _named_by_chat.clear()
        _named_seen_rows.clear()
