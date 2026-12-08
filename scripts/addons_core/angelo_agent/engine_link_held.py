# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The engine link's held input for an import: the checked file's bytes and its sidecars, copied into a private folder
once, so the glTF reference check, the digest and the importer all read those very bytes (doc/angelo/engine_link.rst,
"Saving and working files"). No bpy.

* ``open_checked`` / ``folder_holding``: Open's check takes the model's identity on what it opened at its resolved
  path, and its folder's from that folder held with the model's entry opened through it (one handle binds the pair),
  through no link in any component (``CheckedFile`` carries them); a file numbered 0 (Windows:
  none) is never taken for another (``same_file``).
* ``held_copy``: the model's bytes, read through a descriptor that is the checked file, written to the private folder;
  its digest is of exactly the bytes copied.
* ``stage_sidecars``: a glTF's buffer and image files, read beneath the checked folder (still that folder) through a
  held handle of it (``fbx_textures.TextureFolder``: opened one component at a time, never through a link, one mount,
  a file with more than one hard link left out), at exactly the relative path the importer would open, written beside
  the copy; names another reader would resolve differently, and a buffer that can't be read so, are ``Refused``.
* An FBX's textures are read by both importers themselves through the checked folder (FOLDER policy, its base the
  original's), which they compare with its identity (``identity_text``) before reading, never from the private folder.
"""

import hashlib
import os
import posixpath
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

from . import owned_paths, shared_replace

BLOCK = 1 << 20


class Refused(Exception):
    """An Open that can't read only the checked file's bytes: nothing of the asset is imported, nothing changes."""


def identified(info):
    """Whether a stat names a file by number (Windows gives 0 for a file it can't number: never one to compare)."""
    return bool(info.st_ino)


def same_file(found, checked):
    """``os.path.samestat`` for two numbered files only."""
    return identified(found) and identified(checked) and os.path.samestat(found, checked)


def identity_text(info):
    """``st_dev`` and ``st_ino`` as the FBX importers take them (``angelo_texture_root_identity``): device, low and high
    64 bits of the file number, in decimal; the device's own bits where it is negative."""
    mask = (1 << 64) - 1
    return "%d:%d:%d" % (info.st_dev & mask, info.st_ino & mask, info.st_ino >> 64)


def _held(folder):
    """``fbx_textures.TextureFolder``'s no-link walk for a project's own folder: on Windows a UNC share's too (the
    rules that refuse one guard texture names an FBX gives, never the project Angelo was asked to open)."""
    from .fbx_textures import TextureFolder, _path_text
    walk = TextureFolder(str(folder), str(folder), False)
    if walk.root is None and os.name == "nt":
        text = _path_text(str(Path(folder).absolute()), allow_foreign=True)
        walk.root = walk.basedir = Path(text) if text is not None else None
    return walk


class CheckedFile:
    """What Open's check found (``engine_link_import.recheck``): the checked file's stat (its attributes are this
    object's: ``st_dev``, ``st_ino``...), the folder its buffers, images or textures are read beneath (``folder``,
    resolved, in the project) and that folder's own stat (``folder_info``), both taken on what was opened, never on a
    second lookup of a name."""

    def __init__(self, info, folder, folder_info):
        self.info, self.folder, self.folder_info = info, folder, folder_info

    def __getattr__(self, name):
        return getattr(self.info, name)


def open_checked(path):
    """The stat of the regular file at the resolved ``path``, opened through no link in any component (each folder
    held in turn, the file itself never followed): the very file that path names when it was opened. OSError when it
    can't be opened so, or can't be numbered."""
    path = Path(path)
    with _held(path.parent).held() as held:
        if held.fd is None:
            raise OSError("%s can't be opened" % path.name)
        descriptor = held._open_at(held.fd, path.name, directory=False)
        try:
            info = os.fstat(descriptor)
        finally:
            os.close(descriptor)
    import stat
    if not stat.S_ISREG(info.st_mode) or not identified(info):
        raise OSError("%s isn't a file Angelo can identify" % path.name)
    return info


def folder_holding(folder, name, info):
    """The stat of the folder at the resolved ``folder``, held through no link in any component, whose entry ``name``
    (opened through that very handle, a link at that name followed on every system) is the file ``info`` describes: the model and
    its dependency folder bound by one handle, never two lookups a link could tell apart. OSError otherwise."""
    with _held(folder).held() as held:
        if held.fd is None:
            raise OSError("%s can't be opened" % Path(folder).name)
        if held.api is None:   # The engine's name in that folder (an alias in it is followed, once).
            entry = os.open(name, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0), dir_fd=held.fd)
        else:   # The same on Windows: relative to the held folder's handle, a link at the name followed.
            from .anchored_windows import FILE_GENERIC_READ, FILE_NON_DIRECTORY_FILE, check_name
            entry = held.api.open_following_at(held.fd, check_name(name), FILE_GENERIC_READ, FILE_NON_DIRECTORY_FILE)
        try:
            found = os.fstat(entry)
        finally:
            os.close(entry)
        if not same_file(found, info):
            raise OSError("%s in its folder isn't the file Angelo checked" % name)
        folder_info = os.fstat(held.fd)
    if not identified(folder_info):
        raise OSError("%s can't be identified" % Path(folder).name)
    return folder_info


def verify_folder(checked):
    """OSError unless the folder Open's check held (``checked.folder``) is, held again through no link, still that very
    folder (``checked.folder_info``): before an import replaces the document."""
    with _held(checked.folder).held() as held:
        if held.fd is None or not same_file(os.fstat(held.fd), checked.folder_info):
            raise OSError("The model's folder changed while Angelo opened it")


def importers_hold(folder):
    """Whether the FBX importers' texture reader can hold ``folder`` as its root (it refuses a Windows UNC share): when
    it can't, an import leaves external textures out (nothing beyond the checked model is read)."""
    from .fbx_textures import _local_path
    return _local_path(str(Path(folder).absolute())) is not None


def working_file_link(root, info):
    """Whether the file ``info`` describes (a stat, best taken on the opened file) is a hard link to a file in the
    project ``root``'s working folder: the working file itself under another name."""
    from . import engine_link_assets as assets
    working = Path(root) / assets.WORKING_FOLDER
    if info.st_nlink < 2 or not working.exists():
        return False
    if working.is_symlink() or working.is_junction():   # A linked working folder is never walked (break-it 6-F5).
        return True
    return assets._holds_inode(working, info)


def held_copy(source, checked, folder):
    """``(path, digest)``: the bytes of the file ``checked`` (its stat) copied from ``source`` into ``folder``, read
    through a descriptor that is that file; OSError when ``source`` names another file now."""
    target = os.path.join(folder, os.path.basename(source))
    hasher = hashlib.sha256()
    with shared_replace.open_file(source) as handle:   # Never refuses the write-back's replace.
        if not same_file(os.fstat(handle.fileno()), checked):
            raise OSError("%s changed since Angelo checked it" % os.path.basename(source))
        owned_paths.require_writable(target)
        with open(target, "xb") as out:
            for block in iter(lambda: handle.read(BLOCK), b""):
                hasher.update(block)
                out.write(block)
    return target, hasher.hexdigest()


def sidecar_paths(document):
    """``[(relative path, required)]``: the files a glTF's buffers (required) and images name (not ``data:``), as its
    importer resolves them: ``normpath(unquote(uri))``. Refused (``Refused``) before anything is read: a URI with a
    backslash (Blender's image loader takes one as a separator on any system, the check here would not), one leaving
    the folder (``..``, absolute), and two that differ only by case (one folder may tell them apart and another not)."""
    from .gltf_checks import is_data_uri
    found, folded = [], {}
    for field in ("buffers", "images"):
        for record in document.get(field) or ():
            uri = record.get("uri") if isinstance(record, dict) else None
            if not isinstance(uri, str) or is_data_uri(uri):
                continue
            decoded = unquote(uri)
            if "\\" in decoded:
                raise Refused("A file this model names has a backslash in its name; it wasn't imported.")
            relative = PurePosixPath(posixpath.normpath(decoded))
            if relative.is_absolute() or not relative.parts or ".." in relative.parts:
                raise Refused("This model names a file outside its own folder; it wasn't imported.")
            if folded.setdefault(str(relative).casefold(), relative) != relative:
                raise Refused("This model names one file by two spellings that differ only by case; it wasn't "
                              "imported.")
            required = field == "buffers"
            for index, (known, needed) in enumerate(found):
                if known == relative:
                    found[index] = (known, needed or required)
                    break
            else:
                found.append((relative, required))
    return found


def stage_sidecars(copy, checked):
    """Each sidecar of the glTF ``copy`` read beneath the folder Open's check held (``checked.folder``, which must
    still be that very folder: ``checked.folder_info``) through a held handle of it, and written beside the copy at
    the same relative path: ``{staged path: original path}``. An image that can't be read so (missing, through a link,
    hard-linked, on another mount) is left out, and the import shows it missing; a buffer that can't, or another
    folder at that path now, is ``Refused``: before anything in the document changes."""
    from .gltf_checks import read_document
    original = Path(checked.folder)
    staged, beside = {}, Path(copy).parent
    wanted = sidecar_paths(read_document(copy))
    with _held(original).held() as held:
        if held.fd is None or not same_file(os.fstat(held.fd), checked.folder_info):
            raise Refused("The model's folder changed while Angelo opened it; it wasn't imported.")
        for relative, required in wanted:
            try:
                with held._directory(held.fd, relative.parts[:-1]) as parent:
                    found = held._read(parent, relative.parts[-1])
            except (OSError, ValueError):
                found = None
            if found is None:
                if required:
                    raise Refused("A data file this model needs (%s) can't be read from its folder; it wasn't "
                                  "imported." % relative.name)
                continue
            target = beside.joinpath(*relative.parts)
            owned_paths.require_writable(target.parent)
            owned_paths.require_writable(target)
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(target, "xb") as out:
                out.write(found[1])
            staged[str(target)] = str(original.joinpath(*relative.parts))
    return staged
