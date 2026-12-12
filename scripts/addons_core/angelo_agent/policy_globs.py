# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Glob patterns of deny-read rules (``policy_deny_read``), matched the way Codex matches them, and by the same rules
as the C confinement's matcher (``bpy_angelo_guard_confine_policy.cc``, ``PolicyGlobs``; both are checked against
``tests/python/angelo_agent/policy_glob_cases.json``).

Codex builds its matcher with ``globset`` (``literal_separator``, an unclosed ``[`` literal, backslash escapes on
POSIX only, case-insensitive on Windows): ``*`` and ``?`` stay inside one path component, ``**`` as a whole component
is any number of components, ``[...]`` is one character of a class (``!`` or ``^`` negates), ``{a,b}`` is either.
Angelo adds two things, both of which refuse more, never less:

* a path is denied when it **or any folder above it** matches (a matched folder's contents are inside it);
* on macOS too, not only on Windows, ASCII letters are compared without case, as the confinement compares folders
  (both file systems ignore case).

``expand`` removes braces first (each alternative becomes its own pattern), so the matcher here and in C never sees
one. Patterns and paths are absolute, ``/``-separated and folded (``fold``) before they meet.
Standard library only.
"""

import sys

MAX_ALTERNATIVES = 256   # Brace expansion past this is refused (policy_deny_read reports the rule), never cut short.
GLOB_CHARACTERS = "*?["  # Codex's metacharacters: a rule with none of them is a literal path.


class TooManyAlternatives(ValueError):
    pass


def folds(platform=None):
    """Whether paths are compared without case (ASCII letters), as the confinement's ``key`` compares them."""
    platform = platform or sys.platform
    return platform == "win32" or platform == "darwin"


def fold(text, platform=None):
    """``text`` with ``\\`` as ``/`` on Windows (stripping any extended-path prefix) and ASCII letters lowered where the file system ignores case."""
    platform = platform or sys.platform
    if platform == "win32":
        text = text.replace("\\", "/")
        if len(text) >= 8 and text[:8].lower() == "//?/unc/":
            text = "//" + text[8:]
        elif len(text) >= 6 and text.startswith("//?/") and text[4].isalpha() and text[5] == ":":
            text = text[4:]
    if folds(platform):
        text = "".join(chr(ord(c) + 32) if "A" <= c <= "Z" else c for c in text)
    return text


def is_glob(text):
    return any(character in GLOB_CHARACTERS for character in text)


def _is_win_drive_root(text):
    return len(text) == 2 and text[0].isalpha() and text[1] == ":"


def _trim_folded(text):
    while len(text) > 1 and text.endswith("/"):
        if len(text) == 3 and _is_win_drive_root(text[:2]):
            break
        text = text[:-1]
    return text


def literal_prefix(text, escapes):
    """The folder part before the first metacharacter (``a/b`` of ``a/b/*.pem``) and the rest (``*.pem``)."""
    index, end = 0, len(text)
    while index < end:
        character = text[index]
        if escapes and character == "\\":
            index += 2
            continue
        if character in GLOB_CHARACTERS or character == "{":
            break
        index += 1
    cut = max(text.rfind("/", 0, index), text.rfind("\\", 0, index) if not escapes else -1)
    if cut < 0:
        return "", text
    prefix = text[:cut]
    if not prefix or _is_win_drive_root(prefix):
        prefix = text[:cut + 1]
    return prefix, text[cut + 1:]


def glob_prefix(pattern, escapes):
    """Literal folder prefix of a folded ``/``-separated glob pattern, for parent-folder protection."""
    index, end = 0, len(pattern)
    while index < end:
        character = pattern[index]
        if escapes and character == "\\":
            index += 2
            continue
        if character in GLOB_CHARACTERS or character == "{":
            break
        index += 1
    if index >= end:
        return _trim_folded(pattern)
    prefix, _ = literal_prefix(pattern, escapes)
    return _trim_folded(prefix) if prefix else ""


def expand(pattern, escapes):
    """Every brace-free alternative of ``pattern`` (``a/{b,c}/*`` -> ``a/b/*``, ``a/c/*``); a ``{`` with no closing
    ``}`` is literal. Raises ``TooManyAlternatives`` past ``MAX_ALTERNATIVES``."""
    results, pending = [], [pattern]
    while pending:
        current = pending.pop()
        span = _first_brace(current, escapes)
        if span is None:
            results.append(current)
            if len(results) > MAX_ALTERNATIVES:
                raise TooManyAlternatives(pattern)
            continue
        start, end, choices = span
        for choice in choices:
            pending.append(current[:start] + choice + current[end + 1:])
        if len(pending) + len(results) > MAX_ALTERNATIVES:
            raise TooManyAlternatives(pattern)
    return sorted(set(results))


def _first_brace(text, escapes):
    """The first ``{...}`` with its alternatives split at top-level commas, or None."""
    index = 0
    while index < len(text):
        character = text[index]
        if escapes and character == "\\":
            index += 2
            continue
        if character == "{":
            depth, cursor, choices, begin = 0, index + 1, [], index + 1
            while cursor < len(text):
                current = text[cursor]
                if escapes and current == "\\":
                    cursor += 2
                    continue
                if current == "{":
                    depth += 1
                elif current == "}":
                    if depth == 0:
                        choices.append(text[begin:cursor])
                        return index, cursor, choices
                    depth -= 1
                elif current == "," and depth == 0:
                    choices.append(text[begin:cursor])
                    begin = cursor + 1
                cursor += 1
            return None   # Unclosed: literal, and so is everything after it.
        index += 1
    return None


def matches(pattern, path, escapes):
    """Whether the folded, brace-free absolute ``pattern`` matches the folded absolute ``path`` or a folder above it."""
    wanted, parts = pattern.split("/"), path.split("/")
    return any(_components(wanted, parts, count, escapes) for count in range(1, len(parts) + 1))


def _components(wanted, parts, count, escapes):
    """Iterative two-pointer component matcher (polynomial worst-case; no exponential ``**`` backtracking)."""
    i, j, wlen = 0, 0, len(wanted)
    star_i, star_j = -1, 0
    while j < count:
        if i < wlen and wanted[i] == "**":
            while i < wlen and wanted[i] == "**":
                i += 1
            if i == wlen:
                return True   # j < count: trailing "**" covers anything below a matched folder (at least 1 part).
            star_i, star_j = i, j
            continue
        if i < wlen and component(wanted[i], parts[j], escapes):
            i, j = i + 1, j + 1
            continue
        if star_i != -1:
            star_j += 1
            i, j = star_i, star_j
            continue
        return False
    return i == wlen


def component(pattern, name, escapes):
    """One path component against one pattern component: ``*``, ``?``, ``[...]``, escapes (POSIX), literals;
    ``**`` that is not a whole component is ``*``. Iterative two-pointer matching avoids exponential backtracking."""
    p, n, plen, nlen = 0, 0, len(pattern), len(name)
    star_p, star_n = -1, 0
    while n < nlen:
        if p < plen and pattern[p] == "*":
            while p < plen and pattern[p] == "*":
                p += 1
            if p == plen:
                return True
            star_p, star_n = p, n
            continue
        if p < plen:
            character = pattern[p]
            if character == "?":
                p, n = p + 1, n + 1
                continue
            if character == "[":
                matched, after = _class(pattern, p, name[n])
                if after is not None:
                    if matched:
                        p, n = after, n + 1
                        continue
                elif name[n] == "[":
                    p, n = p + 1, n + 1
                    continue
            else:
                next_p = p
                if escapes and character == "\\" and next_p + 1 < plen:
                    next_p += 1
                    character = pattern[next_p]
                if name[n] == character:
                    p, n = next_p + 1, n + 1
                    continue
        if star_p != -1:
            star_n += 1
            p, n = star_p, star_n
            continue
        return False
    while p < plen and pattern[p] == "*":
        p += 1
    return p == plen


def _class(pattern, p, character):
    """Whether ``character`` is in the class at ``pattern[p]`` (``[``) and the index after its ``]``; (False, None)
    when the class never closes (then ``[`` is literal)."""
    cursor = p + 1
    negated = cursor < len(pattern) and pattern[cursor] in "!^"
    if negated:
        cursor += 1
    first, found = cursor, False
    while cursor < len(pattern) and (pattern[cursor] != "]" or cursor == first):
        low = pattern[cursor]
        if cursor + 2 < len(pattern) and pattern[cursor + 1] == "-" and pattern[cursor + 2] != "]":
            high = pattern[cursor + 2]
            found = found or low <= character <= high
            cursor += 3
        else:
            found = found or low == character
            cursor += 1
    if cursor >= len(pattern):
        return False, None
    return found != negated, cursor + 1


class PolicyMatcher:
    """Stand-in deny-read matcher for ``script_confinement_hook`` (literal roots + folded glob patterns)."""

    def __init__(self, checks):
        self.roots = checks.roots()
        self._globs = []
        self._prefixes = []
        self._escapes = sys.platform != "win32"

    def add(self, paths=(), patterns=()):
        for path in paths:
            self.roots.add(path)
        for pattern in patterns:
            if isinstance(pattern, str) and pattern not in self._globs:
                self._globs.append(pattern)
                prefix = glob_prefix(pattern, self._escapes)
                if prefix and prefix not in self._prefixes:
                    self._prefixes.append(prefix)

    def holds(self, resolved, chain):
        if self.roots.holds(resolved, chain):
            return True
        if not self._globs:
            return False
        folded = fold(resolved)
        return any(matches(pattern, folded, self._escapes) for pattern in self._globs)

    def above(self, resolved):
        if self.roots.above(resolved):
            return True
        if not self._prefixes:
            return False
        folded = _trim_folded(fold(resolved))
        if not folded:
            return False
        slash = folded if folded.endswith("/") else folded + "/"
        return any(prefix == folded or prefix.startswith(slash) for prefix in self._prefixes)
