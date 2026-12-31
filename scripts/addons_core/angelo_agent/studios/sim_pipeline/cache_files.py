# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Transaction-local disk recovery. Capture originals before allowing any simulation writes."""

import os
from pathlib import Path
import shutil
import tempfile
import weakref

from . import ptcache_mem_backup as memory


def _discard_all(directories):
    while directories:
        memory._discard(directories.pop())


class RecoveryFiles:
    """Private independent copies survive ENOSPC even when the destination cannot stage a file."""

    def __init__(self):
        self.root = None
        self._directories = []
        self._cleanup = weakref.finalize(self, _discard_all, self._directories)

    def capture(self, path):
        if self.root is None:
            self.root = memory._new_dir("disk_")
            self._directories.append(self.root)
        with tempfile.NamedTemporaryFile(dir=self.root, suffix=path.suffix, delete=False) as copy:
            with path.open("rb") as source:
                before = os.fstat(source.fileno())
                shutil.copyfileobj(source, copy)
                after = path.lstat()
                if (not os.path.samestat(before, after) or before.st_size != copy.tell()
                        or before.st_mtime_ns != after.st_mtime_ns or before.st_size != after.st_size):
                    raise OSError(f"Cache changed during snapshot: {path}")
        return Path(copy.name)

    def capture_memory(self, pc):
        snapshot = memory.snapshot_mem_cache(pc)
        if snapshot is None:
            return None
        frames, name, index = snapshot
        folder = Path(memory.save_mem_backup_dir(frames))
        self._directories.append(folder)
        return folder, name, index

    def retain(self):
        self._cleanup.detach()

    def close(self, *, recovered=False):
        # Normal executor teardown must keep recovery data after failure. A successful
        # retry can explicitly consume the same snapshot and release its directories.
        if recovered:
            _discard_all(self._directories)
        self._cleanup()


def _identical(path, source):
    if path.is_symlink():
        raise ValueError(f"Cache destination is a symbolic link: {path}")
    try:
        current = path.open("rb")
    except FileNotFoundError:
        return False
    with current:
        if isinstance(source, bytes):
            return current.read() == source
        with source.open("rb") as old:
            while True:
                chunk = old.read(1024 * 1024)
                if current.read(1024 * 1024) != chunk:
                    return False
                if not chunk:
                    return True


def atomic_restore(path, source):
    """Leave the live file intact on any failed write, flush, close or rename."""
    path = Path(path)
    stage = None
    try:
        if _identical(path, source):
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".rb-", delete=False) as fh:
            stage = Path(fh.name)
            if isinstance(source, bytes):
                fh.write(source)
            else:
                with source.open("rb") as old:
                    shutil.copyfileobj(old, fh)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(stage, path)
        stage = None
    except OSError as exc:
        if isinstance(source, bytes):
            try:
                with tempfile.NamedTemporaryFile(dir=memory.mem_backup_root(), suffix=path.suffix, delete=False) as fh:
                    fh.write(source)
                source = Path(fh.name)
            except OSError as err:
                raise OSError(f"{exc}. Recovery write also failed: {err}") from exc
        raise OSError(exc.errno, f"Rollback failed for {path}: {exc}. Recovery copy at {source}") from exc
    finally:
        if stage is not None:
            stage.unlink(missing_ok=True)
