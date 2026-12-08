# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Byte matching and hit accounting shared by the release payload walks."""

import fnmatch

# Files that are build output, never part of an installer: refused by type, whatever they hold.
BUILD_ARTIFACTS = (".pdb", ".exp", ".ilk", ".iobj", ".ipdb", ".obj", ".lib")

def _allowed(allow, relative, text, rule_class, after="", is_upstream=None):
    """The reason an allow entry excuses this hit, or None. ``after``: the text following the hit; ``is_upstream()``:
    whether the hit's file is a file of the pinned upstream library tree."""
    if rule_class in ("secret", "identity", "diagnostic"):
        return None  # never allowed: a credential, this machine's own name or a build without the confinement
    for entry in allow:
        globs, match, reason = entry[:3]
        context, upstream = (tuple(entry[3:5]) + (None, False))[:2]
        if not (match.fullmatch(text) and any(fnmatch.fnmatchcase(relative, glob) for glob in globs)):
            continue
        if context is not None and not context.match(after):
            continue
        if upstream and not (is_upstream and is_upstream()):
            continue
        return reason
    return None


def _pyc_strings(data):
    """A .pyc's text as Python reads it: every string and bytes constant and name of its code objects, one per line,
    so a path ends where its string ends (raw marshal bytes put a type byte right after it). None when this
    interpreter cannot read the file (another Python version, not bytecode): the raw bytes are scanned instead."""
    import importlib.util
    import marshal
    if len(data) < 16 or data[:4] != importlib.util.MAGIC_NUMBER:
        return None
    try:
        code = marshal.loads(data[16:])
    except (ValueError, EOFError, TypeError):
        return None
    found, stack, seen = [], [code], set()
    while stack:
        item = stack.pop()
        if id(item) in seen:
            continue
        seen.add(id(item))
        if isinstance(item, str):
            found.append(item.encode("utf-8", "surrogatepass"))
        elif isinstance(item, bytes):
            found.append(item)
        elif isinstance(item, (tuple, list, frozenset, set)):
            stack.extend(item)
        elif hasattr(item, "co_consts"):
            stack.extend(item.co_consts)
            stack.extend(item.co_names)
            stack.extend(item.co_varnames)
            stack.extend((item.co_filename, item.co_name, getattr(item, "co_qualname", "")))
            stack.extend(getattr(item, "co_freevars", ()) + getattr(item, "co_cellvars", ()))
    return b"\n".join(found)


def _wide(anchor):
    return b"".join(bytes([c]) + b"\x00" for c in anchor)


def _views(data, anchors):
    """``(encoding, start, view)``: the file's bytes, and its UTF-16LE text from byte 0 and from byte 1, re-encoded as
    UTF-8, when it holds an anchor in UTF-16LE. ``start`` is the byte the view begins at (``_file_offset``)."""
    yield "UTF-8", 0, data
    lower = data.lower()
    if any(_wide(anchor) in lower for anchor in anchors):
        for offset in (0, 1):
            wide = data[offset:]
            text = wide[: len(wide) - len(wide) % 2].decode("utf-16-le", "replace")
            yield "UTF-16LE", offset, text.encode("utf-8", "replace")


def _file_offset(encoding, start, view, position):
    """The byte in the file where a hit at ``position`` of a ``_views`` view begins: each character of a UTF-16LE view
    is one 2-byte code unit of the file (an undecodable unit became one replacement character)."""
    if encoding != "UTF-16LE":
        return start + position
    return start + 2 * len(view[:position].decode("utf-8", "replace"))


def scan(files, identity, folders, allow, rules):
    """Apply the same policy to bytes from either the legacy walk or a bound mount."""
    wide_anchors = sorted({anchor for _kind, _pattern, _rule_class, anchor in rules})   # credentials too
    report = {"files": 0, "bytes": 0, "identity": list(identity), "folders": list(folders), "hits": {}, "examples": {},
              "locations": {},
              "allowed": {}, "allowed_files": {}}
    for relative, data, is_upstream in files:
        name = relative.rsplit("/", 1)[-1]
        raw = data
        if name.endswith(".pyc"):
            data = _pyc_strings(data) or data
        report["files"] += 1
        if name.lower().endswith(BUILD_ARTIFACTS):
            report["hits"].setdefault(relative, {})["build artifact (exclude it from the install)"] = 1
            report["examples"].setdefault(relative, []).append(name)
        report["bytes"] += len(data)
        seen = set()
        bytecode = name.endswith(".pyc") and data is not raw
        for encoding, view_start, view in _views(data, wide_anchors):
            if bytecode:
                encoding = "bytecode string constants"   # offsets count in the constants, one per line
            lower = view.lower()
            for kind, pattern, rule_class, anchor in rules:
                if anchor not in lower:
                    continue
                for found in pattern.finditer(view):
                    text = found.group(0).decode("utf-8", "replace")
                    if rule_class == "path":
                        text = text.rstrip(".")  # a sentence's full stop is no part of the path
                    key = (kind, found.start(), len(view))
                    if key in seen:
                        continue
                    seen.add(key)
                    after = view[found.end():found.end() + 256].decode("utf-8", "replace")
                    reason = _allowed(allow, relative, text, rule_class, after, is_upstream)
                    if reason:
                        report["allowed"][reason] = report["allowed"].get(reason, 0) + 1
                        per_file = report["allowed_files"].setdefault(reason, {})
                        per_file[relative] = per_file.get(relative, 0) + 1
                        continue
                    counts = report["hits"].setdefault(relative, {})
                    counts[kind] = counts.get(kind, 0) + 1
                    examples = report["examples"].setdefault(relative, [])
                    if len(examples) < 3:
                        examples.append(text if rule_class != "secret" else text[:8] + "…")
                    locations = report["locations"].setdefault(relative, [])
                    if len(locations) < 3:
                        locations.append([kind, encoding, _file_offset(encoding, view_start, view, found.start())])
    return report
