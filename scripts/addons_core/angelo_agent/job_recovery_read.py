# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Reading a kept render's folders for ``job_recovery`` without taking unknown for absent. No Blender dependency.

A folder or file that can't be read now (a permission or I/O error, a drive that answers with an error) is
neither missing nor empty: these raise ``OSError`` or answer None, and recovery keeps the frames and says so.
Only a name that is not there (``FileNotFoundError``) or a link (never followed) counts as nothing.
"""

import errno
import logging
import os
import stat
import sys
import uuid
from contextlib import ExitStack
from pathlib import Path, PurePosixPath

from . import checkpoint_filesystem as cf
from . import anchored_windows, exclusive_rename, job_frame_check, job_output_links, job_outputs
from .owned_paths import writer_staging

# In a render's staging folder: the relative path of each file its publication moved out (a volume without hard links),
# written before the move. Only these count as moved by an earlier attempt (``moved_earlier``).
MOVED_NOTE = ".angelo-job-moved"


def current_path(staging):
    """Where the held staging folder is now (it may have moved with a folder above it), or None."""
    folder = staging.folder
    try:
        if isinstance(folder, job_outputs.anchored_windows.WindowsDirectory):
            return Path(folder.final_path())
        if isinstance(folder, int) and sys.platform == "darwin":
            import fcntl
            return Path(os.fsdecode(fcntl.fcntl(folder, fcntl.F_GETPATH, bytes(1024)).split(b"\0", 1)[0]))
        if isinstance(folder, int):
            return Path(os.readlink("/proc/self/fd/%d" % folder))
    except (OSError, ValueError, AttributeError):
        pass
    return None


def marker_is(folder, identity):
    """Whether a staging folder carries this job's marker: False when it has none, another job's, or a link at its
    name. A marker that can't be read now raises ``OSError`` (``job_outputs._marked`` answers False then, which only
    keeps a folder its callers would remove; recovery would forget a folder of finished frames)."""
    try:
        descriptor = cf._open_file(folder, job_outputs.MARKER, os.O_RDONLY)
    except (FileNotFoundError, ValueError):
        return False
    except OSError as error:
        if error.errno != errno.ELOOP:   # ELOOP: POSIX O_NOFOLLOW refused a link.
            raise
        return False
    with os.fdopen(descriptor, "rb") as handle:
        return handle.read(64) == identity.encode("utf-8", "replace")


def protect_staging(path, folder):
    """Adopt the held, marked directory for recovery without giving its writer another grant."""
    descriptor = folder.fd if isinstance(folder, anchored_windows.WindowsDirectory) else folder
    return writer_staging(path, descriptor, True, adopt=True)


def _same_directory(parent, name, held):
    named = cf.entry_info(parent, name)
    if not stat.S_ISDIR(named.st_mode) or not os.path.samestat(held, named):
        raise ValueError("The staging directory changed during cleanup")


def _remove_posix_staging(parent, name, held, metadata):
    # POSIX cannot rmdir an fd. Move the entry into an empty working directory before checking its
    # identity for removal. A concurrent replacement is moved intact and is never removed here.
    temporary = ".angelo-cleanup-" + uuid.uuid4().hex
    with job_output_links.private_sibling(parent, temporary) as retirement:
        job_output_links.require_owned_partner(parent, name, metadata)
        try:
            exclusive_rename.rename(parent, name, retirement, name)
        except exclusive_rename.Unsupported:
            # This slot is in our new, empty directory, including on volumes without exclusive rename.
            job_output_links.replace_in_held_folder(parent, name, retirement, name)
        try:
            _same_directory(retirement, name, held)
            job_output_links.remove_entry(retirement, name, metadata)
            return True   # Angelo's own identity-checked removal (removal_proven).
        except (OSError, ValueError):
            try:
                job_output_links._destination_free(parent, name)
                exclusive_rename.rename(retirement, name, parent, name)
            except (OSError, ValueError):
                pass  # Anything still in the working directory is kept.
            raise


_DARWIN = sys.platform == "darwin"


def removal_proven(folder, removed_here):
    """Whether the held staging directory is proven to have no name left (the guard's retire applies the same rule,
    bpy_angelo_guard_confine_writable.cc ``directory_removed``). A link count of 0 proves it (Linux and Windows,
    unchanged). APFS keeps reporting 2 for a removed directory held open, so on macOS it also takes Angelo's own
    identity-checked removal (``removed_here``) AND a probe that a removed directory refuses with ENOENT: an exclusive
    create in it. A probe that
    succeeds is removed at once and the answer is no; any other error, or a probe that can't be removed, is no as well
    (the denial stays) and is logged. Never on the probe alone: a network share can answer ENOENT for a directory
    another client renamed (guard-gaps-220's review of 6d66cd99235)."""
    if cf.directory_info(folder).st_nlink == 0:
        return True
    if not (_DARWIN and removed_here) or isinstance(folder, anchored_windows.WindowsDirectory):
        return False
    probe = ".angelo-removed-" + uuid.uuid4().hex
    try:
        descriptor = os.open(probe, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600,
                             dir_fd=folder)
    except FileNotFoundError:
        return True
    except OSError as error:
        logging.getLogger(__name__).warning("Staging removal unproven: the probe was refused (%s)", error)
        return False
    os.close(descriptor)
    try:
        os.unlink(probe, dir_fd=folder)
    except OSError as error:
        logging.getLogger(__name__).warning("Staging removal probe %s could not be removed (%s)", probe, error)
    return False


def dispose_staging(path, parent, folder, metadata):
    """Remove the registered directory and retire its denial only with proof from the held descriptor."""
    if folder is None:
        raise ValueError("The created staging directory could not be held for cleanup")
    name, held, removed_here = path.name, cf.directory_info(folder), False
    if held.st_nlink:
        _same_directory(parent, name, held)
        job_output_links.require_owned_partner(parent, name, metadata)
        for child in sorted(job_output_links.names(folder), key=lambda name: name == job_outputs.MARKER):
            try:
                job_output_links.remove_staged_entry(folder, child, job_outputs._Budget(job_outputs.REMOVE_ALL))
            except FileNotFoundError:
                pass  # The directory removal still checks that it is empty.
        _same_directory(parent, name, held)
        if isinstance(parent, anchored_windows.WindowsDirectory):
            parent.remove_entry(name, expected=held)
            removed_here = True
        else:
            removed_here = _remove_posix_staging(parent, name, held, metadata)
    if not removal_proven(folder, removed_here):
        raise ValueError("The staging directory changed during cleanup")
    descriptor = folder.fd if isinstance(folder, anchored_windows.WindowsDirectory) else folder
    if not writer_staging(path, descriptor, False, retire=True):
        raise job_outputs.OutputMoved(job_outputs.MOVED)


def discard_path(path, identity):
    if path.name != job_outputs.STAGING_PREFIX + identity:
        return False
    try:
        with cf._private_directory(path.parent) as parent, cf._private_child(parent, path.name) as folder:
            if not marker_is(folder, identity) or not protect_staging(path, folder):
                return False
            dispose_staging(path, parent, folder, set())  # No legacy companion ownership.
        return True
    except (ValueError, OSError, job_outputs.OutputMoved):
        return False


def _why(error):
    """An error's reason for a receipt: its message, never a path."""
    return (getattr(error, "strerror", None) or str(error) or type(error).__name__)[:120]


def _folder_state(path):
    """True (a folder is there), False (nothing, or not a folder) or None: it can't be told now."""
    try:
        return stat.S_ISDIR(os.stat(path).st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except (OSError, ValueError):
        return None


def published_names(folder):
    """Regular file names of a published folder, without following a link: none when it is not there (or is a link);
    ``OSError`` when it can't be read now, so a count made from them never says fewer frames than exist."""
    cf.require_anchored_files()
    try:
        with cf._private_directory(folder) as held:
            names = []
            for name in cf.iter_names(held):
                try:
                    cf._file_info(held, name)
                except (FileNotFoundError, ValueError):
                    continue   # Gone since it was listed, or not a regular file.
                names.append(name)
            return names
    except (FileNotFoundError, ValueError):
        return []


def _regular(folder, name, published=None, relative=""):
    """A regular file with no other name, or whose one other name is the same file in ``published`` (an earlier
    attempt's link of it, at the same relative path). A name gone since it was listed is not one; one that can't be
    read now raises ``OSError`` (unknown is never absent)."""
    try:
        info = cf.entry_info(folder, name)
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(info.st_mode):
        return False
    if info.st_nlink == 1:
        return True
    if info.st_nlink != 2 or published is None:
        return False
    try:
        with ExitStack() as stack:
            target = published
            for part in PurePosixPath(relative).parts:
                target = stack.enter_context(cf._private_child(target, part))
            return job_outputs._entry_identity(target, name) == (info.st_dev, info.st_ino)
    except (FileNotFoundError, ValueError):
        return False   # Its other name is not in ``published`` (or a link is on the way): another file has it.


def staged_whole(staging, relative, root=None):
    """``job_frame_check``'s answer for one staged file (False when it can't be reached without a link); ``root``:
    the held folder to look in instead of staging (an earlier attempt's, ``moved_earlier``). A file or folder that
    can't be read now raises ``OSError``: unknown is never torn."""
    *folders, name = PurePosixPath(relative).parts
    with ExitStack() as stack:
        folder = staging.folder if root is None else root
        try:
            for part in folders:
                folder = stack.enter_context(cf._private_child(folder, part))
        except ValueError:
            return False
        return job_frame_check.check_entry(folder, name)


def moved_earlier(staging, plan, published, present, start, end, step=1):
    """The planned files an earlier attempt published by moving them (a volume without hard links: FAT, exFAT, SMB):
    gone from staging, a regular file at the same relative path in ``published`` (the folder that attempt reserved,
    ``recover_into``). They count as finished files, so the rest of their frames is never dropped as unfinished nor
    thrown away with staging. Only files the note says this job moved (``MOVED_NOTE``): another program's file at
    a planned name is never counted. Relative posix paths; a folder that can't be read raises ``OSError``."""
    from . import job_render_outputs as render_outputs
    noted = moved_names(staging)
    if published is None or not noted:
        return set()
    expected = {render_outputs.file_name(output, frame) for output in plan
                for frame in render_outputs.frame_numbers(start, end, step)}
    found = set()
    for relative in sorted({output["prefix"].rpartition("/")[0] for output in plan}):
        with ExitStack() as stack:
            folder, there = published, staging.folder
            try:
                for part in PurePosixPath(relative).parts:
                    folder = stack.enter_context(cf._private_child(folder, part))
            except (FileNotFoundError, ValueError):
                continue
            try:
                for part in PurePosixPath(relative).parts:
                    there = stack.enter_context(cf._private_child(there, part))
            except FileNotFoundError:
                there = None
            except ValueError:
                continue   # A link on staging's way: nothing of it is counted.
            for name in cf.list_names(folder):
                path = relative + "/" + name if relative else name
                if path in present or path not in expected or path not in noted:
                    continue
                if there is not None and _exists(there, name):
                    continue   # Still in staging (another file, or one that isn't whole): never this one.
                try:
                    info = cf.entry_info(folder, name)
                except FileNotFoundError:
                    continue
                if stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                    found.add(path)
    return found


def moved_names(staging):
    """The relative paths ``MOVED_NOTE`` names (none when there is no note)."""
    try:
        descriptor = cf._open_file(staging.folder, MOVED_NOTE, os.O_RDONLY)
    except FileNotFoundError:
        return set()
    try:
        data = b""
        while chunk := os.read(descriptor, 1 << 20):
            data += chunk
    finally:
        os.close(descriptor)
    return {line for line in data.decode("utf-8", "replace").split("\n") if line}


class MoveNote:
    """Appends to ``MOVED_NOTE`` before each move a publication makes (opened at its first)."""

    def __init__(self, staging):
        self.staging, self.descriptor = staging, None

    def __call__(self, relative):
        if self.descriptor is None:
            self.descriptor = cf._open_file(self.staging.folder, MOVED_NOTE, os.O_WRONLY | os.O_CREAT)
            os.lseek(self.descriptor, 0, os.SEEK_END)
        os.write(self.descriptor, (relative + "\n").encode("utf-8"))   # Written through before the move.

    def close(self):
        if self.descriptor is not None:
            os.close(self.descriptor)
            self.descriptor = None


def _exists(folder, name):
    try:
        cf.entry_info(folder, name)
        return True
    except FileNotFoundError:
        return False
