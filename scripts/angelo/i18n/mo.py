# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo's catalogues as GNU ``.mo`` files in plain Python, for test apps built before a string was added.

A release build compiles ``locale/angelo/po/<name>.po`` to ``datafiles/locale/<name>/LC_MESSAGES/angelo.mo`` with
its in-tree msgfmt (``BLT_translation.hh``). An app made for a test by overlaying a branch's scripts onto an earlier
build (a cloned Mac app, a Windows MSI with an overlay) keeps that build's catalogues, so every string the branch
added showed untranslated in its captures (the busy card's Arabic title, Windows 2026-11-27): ``install`` compiles
the branch's catalogues into such an app. Same entries as msgfmt: the header, every translated entry, never a fuzzy,
empty or obsolete one; a context is ``ctxt\\x04id``. Standard library only (a Windows test machine has no gettext).
"""

import array
import struct
from pathlib import Path

from . import po

MAGIC = 0x950412DE


def messages(path):
    """``{msgid bytes: msgstr bytes}`` as msgfmt compiles ``path``."""
    header, entries = po.read(str(path))
    found = {b"": header.encode("utf-8")} if header else {}
    for entry in entries:
        if entry.obsolete or not entry.str or "fuzzy" in entry.flags or not entry.id:
            continue
        key = (entry.ctxt + "\x04" + entry.id) if entry.ctxt else entry.id
        found[key.encode("utf-8")] = entry.str.encode("utf-8")
    return found


def compile_catalog(po_path, mo_path):
    """Write ``po_path``'s translations to ``mo_path`` (the layout Python's own Tools/i18n/msgfmt.py writes)."""
    found = messages(po_path)
    keys = sorted(found)
    ids, strs, offsets = b"", b"", []
    for key in keys:
        offsets.append((len(ids), len(key), len(strs), len(found[key])))
        ids += key + b"\0"
        strs += found[key] + b"\0"
    key_start = 7 * 4 + 16 * len(keys)
    value_start = key_start + len(ids)
    table = []
    for id_offset, id_length, _str_offset, _str_length in offsets:
        table += [id_length, id_offset + key_start]
    for _id_offset, _id_length, str_offset, str_length in offsets:
        table += [str_length, str_offset + value_start]
    output = struct.pack("Iiiiiii", MAGIC, 0, len(keys), 7 * 4, 7 * 4 + len(keys) * 8, 0, 0)
    output += array.array("i", table).tobytes() + ids + strs
    Path(mo_path).parent.mkdir(parents=True, exist_ok=True)
    Path(mo_path).write_bytes(output)
    return len(keys)


def install(po_folder, locale_folder):
    """Every ``<name>.po`` of ``po_folder`` as ``<locale_folder>/<name>/LC_MESSAGES/angelo.mo``; ``{name: entries}``."""
    written = {}
    for po_path in sorted(Path(po_folder).glob("*.po")):
        target = Path(locale_folder) / po_path.stem / "LC_MESSAGES" / "angelo.mo"
        written[po_path.stem] = compile_catalog(po_path, target)
    return written
