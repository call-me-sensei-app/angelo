# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where an FBX clip set may be written, before anything is (doc/angelo/rigging.rst, "Clips"; script_confinement.rst,
"Angelo's own I/O"). No Blender, so the host suite pins it (test_native_clip_paths).

``model_file(picked)``: the picked file itself when it ends in ``.fbx`` (any case), else it with ``.fbx``.
``clip_files(model, names)``: ``<stem>@<clip>.fbx`` beside it, one per action name, the name's path characters
replaced; two actions that would write one file (they clean to one name, or differ only in case: one file on macOS
and Windows) are refused by name (``ClipNameClash``), never one clip lost.

``claim(model, clips, confirmed=())``: the picked file is checked with C (``owned_paths.require_writable``) first. A
folder or a link at a clip name is refused by name (``NotAFile``): never replaced, so never offered to. An
existing clip file Angelo did not make this session is the person's: it is replaced only when they confirmed it
(``confirmed``: ticked in the same save browser) and C allows it for the call (the export vouches the
confirmed files with ``owned_paths.vouched_during``, C's call scope, refused while a script runs); otherwise
``ReplaceUnconfirmed`` names it, whatever C would answer (before any script region C allows every path; the
question is the same in both states). Then every existing clip file is checked with C, and only then is each
missing clip file made by C beside the picked one (``owned_paths.create_beside``, exclusively). A refusal at any
point writes nothing more and removes the clip files this claim made. Returns the files made, which the export
removes again if it fails.

The classification and browser consent come from ``sibling_files``. This adapter passes reserved names to the
path-based FBX and crash-report writers.
"""

import os
import re

from . import owned_paths, sibling_files
from .sibling_files import (EntryChanged, NotAFile, ReplaceUnconfirmed, confirmed, invalidate,  # noqa: F401
                            replace_checkbox, show_offer)

UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


class ClipNameClash(ValueError):
    """Actions whose clips would be one file; ``names`` lists them."""

    def __init__(self, names):
        super().__init__("these actions would write one clip file: %s" % ", ".join(names))
        self.names = list(names)


def model_file(picked):
    stem, ext = os.path.splitext(picked)
    return picked if ext.lower() == ".fbx" else stem + ".fbx"


def clip_files(model, names):
    stem, _ = os.path.splitext(model)
    clips, seen = {}, {}
    for name in names:
        path = "%s@%s.fbx" % (stem, UNSAFE.sub("_", name))
        seen.setdefault(os.path.normcase(path).casefold(), []).append(name)
        clips[name] = path
    clashes = [name for group in seen.values() if len(group) > 1 for name in group]
    if clashes:
        raise ClipNameClash(clashes)
    return clips


def to_replace(paths):
    return sibling_files.to_replace(paths, legacy=True)


class _Created(list):
    """Paths handed to legacy callers, with the identities needed if they release them."""

    def __init__(self):
        super().__init__()
        self.reservations = []


def claim(model, clips, confirmed=()):
    picked = sibling_files.observe(model)
    entries = sibling_files.claim(picked, clips, confirmed, legacy=True)
    approved = set(confirmed)
    for entry in entries:
        if entry.file is not None:
            entry.verify()
            if entry.path in approved and not owned_paths.may_write(entry.path):
                raise ReplaceUnconfirmed([entry.path])
            owned_paths.require_writable(entry.path)

    made = _Created()
    try:
        for entry in entries:
            entry.verify()
            if entry.file is None:
                path = owned_paths.create_beside(model, os.path.basename(entry.path))
                created = sibling_files.observe(path)
                if (created.directory != entry.directory or not created.regular or created.file is None
                        or created.file.links != 1 or not owned_paths.owned(path)):
                    raise EntryChanged(entry.path)
                made.append(path)
                made.reservations.append(sibling_files.Reservation(path, created.directory, created.file.identity))
                sibling_files.remember(created, written=False)
        for entry in entries:
            if entry.file is not None:
                entry.verify()
        for reservation in made.reservations:
            reservation.entry()
    except BaseException as error:
        try:
            release(made)
        except OSError as cleanup:
            error.add_note(str(cleanup))
        raise
    return made


def release(made):
    """Delete only the claim's own entries after a legacy writer fails."""
    failures = []
    for reservation in getattr(made, "reservations", ()):
        try:
            reservation.remove()
        except OSError as error:
            failures.append(error)
    if failures:
        raise failures[0]
