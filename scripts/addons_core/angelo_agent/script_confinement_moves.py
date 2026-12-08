# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What a confined move would carry, for the Python stand-in of the confinement (``script_confinement_hook``'s
``move`` role; C: ``Folders::move_refusal`` and the moved-folder walk, bpy_angelo_guard_confine_moves.cc and
bpy_angelo_guard_confine_tree.cc; doc/angelo/script_confinement.rst, "A script moves no protected folder").

``build`` binds everything the walk calls once, as the hook's own ``build`` does, so a script that rebinds a module
name changes nothing it relies on. It runs inside the audit hook, whose ``busy`` flag keeps its own ``scandir`` and
``lstat`` calls from being judged again.
"""

import os
import stat

# The walk's refusals, worded as C's (bpy_angelo_guard_confine_tree.cc ``move_tree_refusal``).
MOVED_LINK = ("An agent script can't move a folder that holds a symbolic link, junction or mounted folder: a path "
              "checked before the move could then lead through it. Move the files inside it instead.")
MOVED_LARGE = ("An agent script can't move a folder this large (more than 100000 entries, or folders nested more "
               "than 128 deep): it can't be checked for links. Move its contents in parts instead.")
MOVED_UNREADABLE = "An agent script can't move this folder: a folder inside it can't be read to check it for links."
MOVED_PROTECTED = ("An agent script can't move a folder that holds a folder Angelo protects (its private state, a "
                   "startup folder or files its tools saved): moved, it would no longer be protected where Angelo "
                   "writes. Move the other files inside it instead.")
SURROGATE = 0x20000000   # Windows: a reparse tag that names another place (IsReparseTagNameSurrogate).
LIMIT, DEPTH_LIMIT = 100000, 128


def build(key, sep, roots, family, open_of, open_names, link_reason):
    """The walk: ``roots`` the private, startup and tool-output roots (``Roots``, with their ``ids``), ``family`` the
    private families (with their parents' ``ids``), ``open_of(resolved)`` the key of the open folder holding a path
    (the own folder of the chat this run is for, or None: as ``judge`` opens it) and ``open_names`` the names private
    below it, ``link_reason`` the refusal of a moved link (C's ``link_refused``: GUARD)."""
    lstat, scandir, is_dir, is_link = os.lstat, os.scandir, stat.S_ISDIR, stat.S_ISLNK
    missing, oserror, any_, len_, getattr_ = (FileNotFoundError, NotADirectoryError), OSError, any, len, getattr

    def protected_identity(found):
        return any_(found in group.ids for group in roots) or found in family.ids

    def named_private(inner):
        opened = open_of(inner)
        return opened is not None and any_(part in open_names for part in key(inner)[len_(opened):].split(sep)
                                           if part)

    def moved_refusal(source, resolved):
        """None when nothing is there or it may move; else the refusal's text. Nothing is followed: the source a link
        (the link rule's), a link, junction or mount inside, a folder whose identity is a root's or a family parent's,
        or a privately named folder below the open folder that holds it."""
        try:
            info = lstat(source)
        except missing:
            return None   # Nothing there: the move itself fails.
        except oserror:
            return MOVED_UNREADABLE
        if is_link(info.st_mode) or getattr_(info, "st_reparse_tag", 0) & SURROGATE:
            return link_reason   # A moved link is the same link elsewhere.
        if not is_dir(info.st_mode):
            return None
        if (info.st_dev, info.st_ino) in family.ids:
            return MOVED_PROTECTED
        pending, walked = [(source, resolved, 0)], 0
        while pending:
            current, spelled, depth = pending.pop()
            try:
                with scandir(current) as entries:
                    for entry in entries:
                        walked += 1
                        if walked > LIMIT:
                            return MOVED_LARGE
                        if entry.is_symlink() or entry.is_junction():
                            return MOVED_LINK
                        if not entry.is_dir(follow_symlinks=False):
                            continue
                        if depth + 1 >= DEPTH_LIMIT:
                            return MOVED_LARGE
                        found = lstat(entry.path)   # Not the entry's own stat: on Windows it has no identity.
                        if getattr_(found, "st_reparse_tag", 0) & SURROGATE or found.st_dev != info.st_dev:
                            return MOVED_LINK   # A reparse point or a mount: another place inside.
                        if protected_identity((found.st_dev, found.st_ino)):
                            return MOVED_PROTECTED
                        inner = spelled.rstrip(sep) + sep + entry.name
                        if key(entry.name) in open_names and named_private(inner):
                            return MOVED_PROTECTED
                        pending.append((entry.path, inner, depth + 1))
            except oserror:
                return MOVED_UNREADABLE
        return None

    return moved_refusal
