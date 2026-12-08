# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Consent and filesystem witnesses for names an export derives beside its pick.

The browser binds Replace to its selection and to the regular files it showed. The writer classifies each entry
once, carries that witness to the write, and creates a missing entry exclusively. A native ownership record alone
is keyed by file ID. Automatic replacement also requires the directory entry this helper originally created.
"""

import errno
import os
import stat
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

from . import owned_paths, shared_replace


class NotAFile(PermissionError):
    """A folder, link or other non-regular entry; ``paths`` lists the names."""

    def __init__(self, paths):
        super().__init__("not a file: %s" % ", ".join(os.path.basename(p) for p in paths))
        self.paths = list(paths)
        self.refusal_code = "READ_ONLY"


class ReplaceUnconfirmed(PermissionError):
    """Existing files of the person's that need their confirmation; ``paths`` lists the names."""

    def __init__(self, paths):
        super().__init__("these files exist: %s" % ", ".join(os.path.basename(p) for p in paths))
        self.paths = list(paths)
        self.refusal_code = "READ_ONLY"


class HardLinkedFile(PermissionError):
    """Replacing the named entry would detach it from its other hard links."""

    def __init__(self, path):
        super().__init__(errno.EMLINK, "the destination has multiple hard links", path)


class EntryChanged(OSError):
    """A file or its containing directory changed after it was observed."""

    def __init__(self, path):
        super().__init__(errno.EAGAIN, "The export destination changed", path)


_WINDOWS = os.name == "nt"
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_NAME_SURROGATE = 0x20000000   # Windows IsReparseTagNameSurrogate(tag): symlinks, junctions, mount points.


def _identity(info):
    return info.st_dev, info.st_ino


@dataclass(frozen=True)
class FileStamp:
    identity: tuple
    mode: int
    links: int
    size: int
    modified: int
    changed: int | None
    name_surrogate: bool = False
    created: int | None = None

    @classmethod
    def from_stat(cls, info):
        # On Windows, FILE_ATTRIBUTE_REPARSE_POINT is set on both path-redirecting links (name surrogates) and data
        # reparse points (cloud-provider placeholders, dedup, WOF). Only name surrogates are links; data reparse
        # points (including tag 0 when CPython resolves one) with S_IFREG stay regular files.
        reparse = bool(getattr(info, "st_file_attributes", 0) & _REPARSE_POINT)
        name_surrogate = bool(reparse and (getattr(info, "st_reparse_tag", 0) & _NAME_SURROGATE))
        # On Windows, CPython 3.13 copies CreationTime into st_ctime_ns for path stats (win32_xstat) while leaving
        # NT ChangeTime in st_ctime_ns for descriptor stats (_Py_fstat_noraise), and adds 0o111 to non-directory
        # st_mode for .exe/.bat/.cmd/.com on path stats only (update_st_mode_from_path). Drop those path-only
        # divergences on Windows and compare st_birthtime_ns (CreationTime on both) alongside identity, type/readonly
        # mode, links, size, mtime_ns and name_surrogate so path and descriptor stamps always compare the same facts.
        mode = info.st_mode & ~0o111 if _WINDOWS and not stat.S_ISDIR(info.st_mode) else info.st_mode
        changed = None if _WINDOWS else info.st_ctime_ns
        created = getattr(info, "st_birthtime_ns", None) if _WINDOWS else None
        return cls(_identity(info), mode, info.st_nlink, info.st_size, info.st_mtime_ns, changed, name_surrogate,
                   created)


def _directory(path):
    info = os.stat(os.path.dirname(path))
    if not stat.S_ISDIR(info.st_mode) or info.st_ino == 0:
        raise NotAFile([path])
    return _identity(info)


@dataclass(frozen=True)
class Entry:
    path: str
    directory: tuple
    file: FileStamp | None

    @property
    def regular(self):
        return (self.file is None
                or (stat.S_ISREG(self.file.mode) and self.file.identity[1] != 0 and not self.file.name_surrogate))

    @property
    def hard_linked(self):
        return self.file is not None and self.file.links > 1

    def verify(self):
        if observe(self.path) != self:
            raise EntryChanged(self.path)


def observe(path):
    """One observation (including absence) using the filesystem's own filename matching."""
    path = os.path.abspath(path)
    if _WINDOWS:
        from .anchored_windows import check_name
        try:
            check_name(os.path.basename(path))
        except ValueError as error:
            raise NotAFile([path]) from error
    directory = _directory(path)
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return Entry(path, directory, None)
    return Entry(path, directory, FileStamp.from_stat(info))


def beside(picked, path):
    """An entry in the chosen directory. Deriving a name gives no permission to follow or overwrite it."""
    path = os.path.abspath(path)
    owned_paths.entry_name(os.path.basename(path))
    if os.path.normcase(os.path.dirname(path)) != os.path.normcase(os.path.dirname(picked.path)):
        raise ValueError("An export sibling must be in the picked file's directory")
    entry = observe(path)
    if entry.directory != picked.directory:
        raise EntryChanged(path)
    return entry


# The native ownership table still makes the permission decision. Keep only enough names to identify its recent
# derived entries and forget older ones conservatively (they can be replaced with confirmation).
_MADE = OrderedDict()
_MADE_LIMIT = 4096


def remember(entry, *, written=True):
    """Keep the exact entry created by the exporter. Only a descriptor writer can supply the final stamp here."""
    _MADE[entry.file.identity] = entry, written
    _MADE.move_to_end(entry.file.identity)
    if len(_MADE) > _MADE_LIMIT:
        _MADE.popitem(last=False)


def _is_ours(entry, legacy):
    if entry.file.links != 1 or not owned_paths.owned(entry.path):
        return False
    record = _MADE.get(entry.file.identity)
    if record is None:
        # Keep the old path clients' stand-in for native ownership outside Angelo. The descriptor writer always
        # requires a recorded entry, including when it is run in stock Blender or host code.
        return legacy and owned_paths._GUARD is None
    try:
        original, written = record
        old = observe(original.path)
        # With one link, looking up the same file at its original name proves it is the same directory entry.
        # This also accepts a case variant on a case-insensitive volume without conflating files on other volumes.
        return (old.directory == entry.directory and old.file == entry.file
                and (entry.file == original.file if written else legacy))
    except OSError:
        return False


def to_replace(paths, *, legacy=False):
    """Paths to offer in the browser. A write reports unusable entries with their own error."""
    result = []
    for path in paths:
        try:
            entry = observe(path)
        except OSError:
            continue
        if entry.regular and entry.file is not None and not _is_ours(entry, legacy):
            result.append(entry.path)
    return result


@dataclass
class BrowserOffer:
    selection: tuple
    entries: tuple
    approved: bool = False

    def current(self, properties):
        return all(getattr(properties, name) == value for name, value in self.selection)

    def validate(self):
        for entry in self.entries:
            entry.verify()


def show_offer(previous, properties, paths, *fields):
    """Refresh what's shown without changing RNA. A redraw can retain consent only for the identical offer."""
    selection = tuple((field, getattr(properties, field)) for field in fields)
    try:
        entries = tuple(entry for path in paths if (entry := observe(path)).regular and entry.file is not None)
    except OSError:
        entries = ()
    return (previous if previous and previous.selection == selection and previous.entries == entries
            else BrowserOffer(selection, entries))


def invalidate(shown, properties):
    """Drop an offer on a filepath or export option update, including before the next redraw."""
    key = properties.as_pointer()
    offer = shown.get(key)
    if offer and not offer.current(properties):
        shown[key] = None


def replace_checkbox(shown):
    """RNA getter and setter shared by both browsers. Both receive the operator's properties pointer."""
    def get(properties):
        offer = shown.get(properties.as_pointer())
        if offer and offer.approved and offer.current(properties):
            try:
                offer.validate()
            except OSError:
                offer.approved = False
            return offer.approved
        return False

    def set_value(properties, value):
        offer = shown.get(properties.as_pointer())
        if offer:
            offer.approved = False
            if value and offer.entries and offer.current(properties):
                try:
                    offer.validate()   # The file may have changed between drawing and clicking the checkbox.
                except OSError:
                    return
                offer.approved = True

    return {"get": get, "set": set_value}


@dataclass(frozen=True)
class Confirmation:
    entries: tuple

    def __iter__(self):
        # The path-based clip writer uses these names for its transient native permission check.
        return (entry.path for entry in self.entries)


def confirmed(shown, theirs, properties=None):
    """Consume a browser offer. The two-list form is retained for trusted path-based clients."""
    if properties is None:
        seen = set(shown)
        return [path for path in theirs if path in seen]
    if not shown or not shown.approved:
        return ()
    shown.validate()
    if not shown.current(properties) or set(theirs) != {entry.path for entry in shown.entries}:
        raise EntryChanged(shown.entries[0].path)
    return Confirmation(shown.entries)


def claim(picked, siblings, confirmed=(), *, legacy=False, refuse_hard_links=False):
    """Classify the picked entry and derived names before creating anything. Return sibling witnesses."""
    if not picked.regular:
        raise NotAFile([picked.path])
    owned_paths.require_writable(picked.path)
    entries, odd = [], []
    for path in siblings:
        try:
            entry = beside(picked, path)
        except NotAFile as error:
            odd.extend(error.paths)
        else:
            entries.append(entry)
            if not entry.regular or os.path.normcase(entry.path) == os.path.normcase(picked.path):
                odd.append(entry.path)
    if odd:
        raise NotAFile(odd)
    if refuse_hard_links:
        for entry in entries:
            if entry.hard_linked:
                raise HardLinkedFile(entry.path)
    approved = {entry.path: entry for entry in confirmed.entries} if isinstance(confirmed, Confirmation) else {}
    for entry in approved.values():
        if entry not in entries:
            raise EntryChanged(entry.path)
    names = set(confirmed)
    asked = [entry.path for entry in entries if entry.file is not None
             and entry.path not in names and not _is_ours(entry, legacy)]
    if asked:
        raise ReplaceUnconfirmed(asked)
    return entries


@dataclass(frozen=True)
class Reservation:
    path: str
    directory: tuple
    identity: tuple

    def entry(self):
        current = observe(self.path)
        if (current.directory != self.directory or not current.regular or current.file is None
                or current.file.identity != self.identity or current.file.links != 1):
            raise EntryChanged(self.path)
        return current

    def remove(self, expected=None):
        """Delete only this reservation. If another file occupies the name, leave it alone."""
        current = observe(self.path)
        if current.directory != self.directory:
            raise EntryChanged(self.path)
        if current.file is not None and current.file.identity == self.identity:
            current = self.entry()
            if expected is not None and current != expected:
                raise EntryChanged(self.path)
            shared_replace.remove(current.path, told=False, verify=current.verify)


def _open_new(entry, flags):
    directory, name = os.path.split(entry.path)
    if os.name == "nt":
        from . import anchored_windows
        with anchored_windows.open_directory(Path(directory).resolve(strict=True)) as parent:
            if _identity(parent.info()) != entry.directory:
                raise EntryChanged(entry.path)
            return parent.open(name, flags, 0o600)
    parent = os.open(directory, os.O_DIRECTORY | getattr(os, "O_SEARCH", os.O_RDONLY))
    try:
        if _identity(os.fstat(parent)) != entry.directory:
            raise EntryChanged(entry.path)
        return os.open(name, flags, 0o600, dir_fd=parent)
    finally:
        os.close(parent)


def reserve(entry, picked):
    """Create a claimed absent entry and return the very descriptor the caller must fill."""
    if entry.file is not None or entry.directory != picked.directory:
        raise EntryChanged(entry.path)
    owned_paths.require_writable(picked.path)
    entry.verify()
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = _open_new(entry, flags)
    except FileExistsError as error:
        raise EntryChanged(entry.path) from error
    try:
        return fd, Reservation(entry.path, entry.directory, _identity(os.fstat(fd)))
    except BaseException:
        os.close(fd)
        raise
