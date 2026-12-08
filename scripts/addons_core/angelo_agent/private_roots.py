# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every folder of Angelo application state on this computer, active or retained: one registry for every privacy
consumer (the file tools' admission, ``files.FileWorkspace``).

* the agent state folder (chats, snapshots, scene maps, task memory, the default workspace's parent) and the account
  store (connections, native CLI profiles);
* the pre-rename agent state folder beside it (``state_paths.legacy_sibling``), where ``state_migration`` leaves the
  native CLI profiles it retains and ``storage.native_profile_directory`` keeps using them;
* the per-user application data folder and its pre-rename one (``storage.data_directory``), where
  ``data_migration`` retains profiles under ``connections`` and other app-wide secrets live;
* each connection's saved native CLI profile (``native_profile``), wherever it is.

A folder that does not exist is listed anyway: it costs nothing and is private if it appears (break-it r2m4c round 2,
R2-M-1).

Folders Angelo makes for its own processes' private state (a worker Blender's, a headless session's: their state,
accounts and logs) are registered by their creators, where they are made, through ``allocate``; each creator also
declares its family (``declare``: every folder named ``<prefix>*`` in the temporary folder) when its module loads, so a
folder a crashed child left is private until its sweep removes it (round 3 M-1). File tools read the live registry on
every check (``registered``, ``families``), so a folder made after a workspace was set up is refused too.
"""

from dataclasses import dataclass
import os
from pathlib import Path
import sys
import tempfile
import threading
import uuid

from . import change_clock, owned_paths, private_io, state_paths, storage
from .private_io import unleased_directory_gone as _handle_gone
from .private_profile_registry import (LAST_GOOD, RETAINED_LIMIT, RETAINED_PROFILES, RetainedUnknown,
                                       _last_name, _merge, _profile_lists, _read_profiles, prepare_profile_prune)


# Every family of folders Angelo's own processes keep private state in, one prefix per line in ``private_families``:
# re-exported, as creators take their prefixes from here, and declared at this module's import (``_families``).
from .private_families import (FAB_BROWSER_PREFIX, FAMILIES, HEADLESS_PREFIX,  # noqa: E402,F401
                               LEGACY_WORKER_PREFIX, SCRATCH_PREFIXES, WORKER_PREFIX)
# Native CLI homes an inherited environment can point anywhere (a reused sign-in: round 7 M-1), as runtime_launch and
# codex_runtime read them.
RUNTIME_HOME_VARIABLES = ("CODEX_HOME", "CODEX_SQLITE_HOME", "CLAUDE_CONFIG_DIR")
# Every state folder and account store Angelo has used, in the per-user data folder (fixed, whatever the overrides
# say now): a former custom ANGELO_STATE_DIR or ANGELO_CONNECTIONS_DIR stays private (round 8 M-2).
USED_STORES = "used-private-stores.json"


def _profiles(records):
    found = []
    for record in records:
        profile = record.get("native_profile") if isinstance(record, dict) else None
        if isinstance(profile, str) and profile and Path(profile).is_absolute() and profile not in found:
            found.append(profile)
    return found


class Roots(list):
    """``private_roots``' folders. ``complete`` is False when the retained-profile list could not be read: its last
    good entries stay refused; ``refresh()`` reads again (round 7). Convention locations are refused regardless."""
    complete = True
    arguments = None

    def refresh(self):
        """The set now: recomputed only when the list file or the environment's runtime homes changed."""
        if self.arguments is None:
            return self
        state_directory, connection_directory, records, environ = self.arguments
        signature = _registry_signature(connection_directory, environ)   # Every registry file (R9-M-3).
        current = (signature, tuple(runtime_homes(environ)))
        cached = getattr(self, "_cached", None)
        if signature is not None and cached is not None and cached[0] == current:
            return cached[1]
        fresh = _compute(*self.arguments)
        self._cached = (current, fresh)
        return fresh


def retained_profiles(connection_directory, name=None, *, reader=None):
    """The native profile folders recorded in the account store (``remember_profiles``): [] when there is no list yet;
    ``RetainedUnknown`` when it exists but cannot be read, or is not a list of absolute folder paths (fail closed)."""
    return _read_profiles(Path(connection_directory), name or RETAINED_PROFILES, reader) or []


def remember_profiles(connection_directory, records, locked=False, name=RETAINED_PROFILES, *, reader=None, writer=None):
    """Record the native profile folders ``records`` name, keeping each earlier one until it is positively gone: a
    merge under the account store's own lock (``connections.metadata_lock``; ``locked``: the caller holds it), the list
    read only after it is taken (round 6 M-1); an unreadable list is never rewritten. Atomic. True when every named
    folder is recorded. Fab supplies a bounded reader under its held store and lock, and may supply a writer."""
    named = _profiles(records)
    folder = Path(connection_directory)
    if reader is None and not named and not (folder / name).exists() and not (folder / _last_name(name)).exists():
        return True
    try:
        if locked:
            return _remember(folder, named, name, reader, writer)
        from .connections import metadata_lock
        with metadata_lock(folder, name + ".lock" if name != RETAINED_PROFILES else "connections.lock"):
            return _remember(folder, named, name, reader, writer)
    except (OSError, ValueError, TypeError):
        return False


def _remember(folder, named, name, reader, writer):
    if reader is None:
        known = retained_profiles(folder, name)
        backup = _last_good(folder, name)
        if not (folder / name).exists():
            known = backup
    else:
        known, backup = _profile_lists(folder, name, reader)
    return _merge(folder, name, named, known, backup, bounded=reader is not None, writer=writer)


def _last_good(folder, name=RETAINED_PROFILES):
    """The last good copy of a list beside it, or [] when there is none or it is unusable too."""
    try:
        return retained_profiles(folder, _last_name(name))
    except RetainedUnknown:
        return []


def _registry_signature(connection_directory, environ):
    """(device, inode, mtime, size) of every registry file this set depends on, or None when one cannot be checked:
    the account store's retained list and its last good copy, and the used-store list and its copy."""
    try:
        data = storage.data_directory()   # The process's own, as where it is written (private_roots).
    except ValueError:
        data = None
    files = [Path(connection_directory) / RETAINED_PROFILES, Path(connection_directory) / LAST_GOOD]
    if data is not None:
        files += [data / USED_STORES, data / _last_name(USED_STORES)]
    signature = []
    for path in files:
        try:
            info = os.stat(path)
            signature.append(change_clock.cache_key(info, (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size)))
        except FileNotFoundError:
            signature.append(None)
        except OSError:
            return None
    return tuple(signature)


def _version_root(state_directory):
    """The product folder holding every version's state (``<product>/<major.minor>/config/angelo-agent``), or None:
    an older version's state is private too (round 7 M-3)."""
    path = Path(state_directory)
    parts = path.parent.parent.name.split(".")
    if (path.name == state_paths.STATE_FOLDER and path.parent.name == "config" and len(parts) == 2
            and all(part.isdigit() for part in parts)):
        return path.parent.parent.parent
    return None


def runtime_homes(environ=None):
    """The native CLI homes the environment names (absolute paths only)."""
    environ = os.environ if environ is None else environ
    return [Path(environ[name]) for name in RUNTIME_HOME_VARIABLES
            if environ.get(name) and Path(environ[name]).is_absolute()]


_retained_cache = {}   # account store -> (the list file's (device, inode, mtime, size), its last good entries)


def _retained_now(connection_directory, name=RETAINED_PROFILES):
    """(entries, complete): the list read again only when its file changed; when it cannot be read, its last good
    entries and complete False (fail closed narrowly: those folders stay refused; nothing else is blocked)."""
    folder = str(Path(connection_directory))
    key = (folder, name)
    try:
        info = os.stat(Path(folder) / name)
        signature = change_clock.cache_key(info, (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size))
    except FileNotFoundError:
        if (Path(folder) / _last_name(name)).exists():
            return _fallback(folder, name), False   # Lost, not first use: its last good copy stands (R9-M-5).
        signature = None
    except OSError:
        return _fallback(folder, name), False
    cached = _retained_cache.get(key)
    if cached is not None and cached[0] == signature and signature is not None:
        return cached[1], True
    try:
        entries = retained_profiles(folder, name)
    except RetainedUnknown:
        return _fallback(folder, name), False
    _retained_cache[key] = (signature, entries)
    return entries, True


def _fallback(folder, name=RETAINED_PROFILES):
    """When the list cannot be read: this process's last good read and the last good copy beside it, together."""
    entries = list(_retained_cache.get((folder, name), (None, []))[1])
    return entries + [item for item in _last_good(folder, name) if item not in entries]


def _compute(state_directory, connection_directory, records, environ):
    roots = [Path(state_directory), Path(connection_directory)]
    for extra in (state_paths.legacy_sibling, lambda state, _environ: _version_root(state)):
        try:
            found = extra(state_directory, environ)
        except ValueError:
            found = None
        if found is not None:
            roots.append(found)
    for folder in (storage.DATA_FOLDER, storage.LEGACY_DATA_FOLDER):
        for source in (environ, None):   # The environment named, and the process's own (where Angelo writes).
            try:
                roots.append(storage.data_directory(source, folder=folder))
            except ValueError:
                continue
    retained, complete = _retained_now(connection_directory)
    try:
        stores, _ = _retained_now(storage.data_directory(), USED_STORES)
    except ValueError:
        stores = []
    retained = retained + [item for item in stores if item not in retained]
    unique = Roots()
    unique.complete = complete
    for root in roots + runtime_homes(environ) + [Path(profile) for profile in _profiles(records) + retained]:
        if root not in unique:
            unique.append(root)
    unique.arguments = (state_directory, connection_directory, records, environ)
    return unique


def private_roots(state_directory, connection_directory, records=(), environ=None):
    """The application-state folders for this state folder, account store and connection ``records``, with the
    native CLI homes the environment names; each named profile and home is recorded (``remember_profiles``). The
    result's ``refresh()`` gives the current set, so a workspace consumes later registrations (round 7 M-2)."""
    records = list(records)
    remember_profiles(connection_directory, records + [{"native_profile": str(home)}
                                                       for home in runtime_homes(environ)])
    try:   # Every state folder and account store used, wherever the overrides point later. The used-store list is in
        # the process's own data folder (as the scratch root): ``environ`` names runtime homes, never where Angelo
        # keeps its records, so reading and writing always agree (Linux CI, round 10: XDG_STATE_HOME).
        data = storage.data_directory()
        data.mkdir(parents=True, exist_ok=True, mode=0o700)
        remember_profiles(data, [{"native_profile": str(Path(folder).absolute())}
                                 for folder in (state_directory, connection_directory)]
                          + [{"native_profile": str(home)} for home in runtime_homes(environ)], name=USED_STORES)
    except (OSError, ValueError):
        pass
    return _compute(state_directory, connection_directory, records, environ)


_lock = threading.Lock()
_folders = []    # Each private folder a creator made in this process.
_owned = {}   # (device, inode / file index) -> owner token, surviving rename and distinguishing inode reuse.
OWNER = ".angelo-private-owner"   # Hidden, so no file tool can name it; written when the folder is made.
_families = [(parent, prefix) for prefix, parent in FAMILIES]   # (parent or None for the temporary folder, prefix).
_FAB_TMP = "/private/tmp" if sys.platform == "darwin" else "/tmp"   # The system's own, never TMPDIR.
if sys.platform == "darwin" or sys.platform.startswith("linux"):
    # The fallback root itself matches this family, protecting its contents after a restart as well.
    _families.append((_FAB_TMP, FAB_BROWSER_PREFIX))


SCRATCH = "scratch"


def scratch_root(environ=None, *, fab=False):
    """Where Angelo's own process and scratch folders are made: ``<per-user data folder>/scratch``, a stable folder
    inside a private root, so a leftover is private by where it is, after a restart or a change of the temporary
    folder too (R9-M-2). The system temporary folder only when the data folder cannot be made."""
    if fab:
        if os.name == "nt" or not (sys.platform == "darwin" or sys.platform.startswith("linux")):
            raise private_io.PrivatePathRefused("PLATFORM", SCRATCH)
        return _fab_scratch(environ, os.getuid())
    try:   # The path is proved before anything is made (private_io: never through a link another account planted).
        return private_io.make_private_dir(storage.data_directory(environ) / SCRATCH)
    except (OSError, ValueError):
        return Path(tempfile.gettempdir())


def _fab_scratch(environ, uid):
    try:
        primary = storage.data_directory(environ) / SCRATCH
        with private_io.fab_directory(primary, create=True):
            return primary
    except (OSError, ValueError):
        fallback = Path(_FAB_TMP) / (FAB_BROWSER_PREFIX + "scratch-" + str(uid))
        with private_io.fab_directory(fallback, create=True):
            return fallback


def declare(prefix, parent=None):
    """A creator's family of private folders: ``<parent or the temporary folder>/<prefix>*``."""
    with _lock:
        if (parent, prefix) not in _families:
            _families.append((parent, prefix))


def allocate(prefix, parent=None, *, fab=False, parent_identity=None):
    """Make a private folder (``tempfile.mkdtemp``) and register it and its family before anything is written there.
    ``prefix`` must be one of ``FAMILIES``: a crashed process's folder is then private from a fresh start."""
    if prefix not in {name for name, _ in FAMILIES}:
        raise ValueError("Add the private folder's prefix to private_families (FAMILIES)")
    declare(prefix, parent)
    where = parent if parent is not None else scratch_root(fab=fab)
    if fab:
        with private_io.fab_directory(where, identity=parent_identity):
            folder = _make_scratch(where, prefix)
            # Prove the new leaf before writing its owner token.
            with private_io.fab_directory(folder):
                _own(folder)
        return folder
    folder = _make_scratch(where, prefix)
    _own(folder)
    return folder


def _make_scratch(where, prefix):
    made = owned_paths.make_dir(where, prefix)   # Made and recorded by C at once: no birth time needed (C's record).
    return Path(made) if made is not None else Path(tempfile.mkdtemp(prefix=prefix, dir=where))


def adopt_fab_profile(folder, fd, identity):
    """The allocation owner keeps the descriptor reachable until this hold retires it."""
    with _lock:
        held = _held.get(identity)
        if held is not None:
            return held.descriptor == fd and held.fab_profile
        _folders.append(folder)
        _held[identity] = _DirectoryHold(fd, True)
        return True


def mark_fab_profile(identity, token):
    prune()
    with _lock:
        _owned[identity] = token


@dataclass
class _DirectoryHold:
    descriptor: int | None
    fab_profile: bool


HANDLES = os.name != "nt"   # Windows file IDs carry a reuse sequence.
_held = {}   # identity -> _DirectoryHold (POSIX); the descriptor pins a folder across moves.


def hold(path, *, fab_profile=False, directory_fd=None):
    """Pin the checked descriptor or path identity on POSIX. Windows uses its file ID as is."""
    try:
        info = os.stat(path) if directory_fd is None else os.fstat(directory_fd)
    except (OSError, ValueError):
        return None
    if not info.st_ino:
        return None
    identity = (info.st_dev, info.st_ino)
    if not HANDLES:
        return identity
    with _lock:
        held = _held.get(identity)
        if held is not None:
            held.fab_profile |= fab_profile
            if held.descriptor is None:   # A close was unproved. The number may already have been reused.
                return None
            return identity
        try:
            descriptor = (os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                          if directory_fd is None else os.dup(directory_fd))
        except OSError:
            return None
        opened = os.fstat(descriptor)
        if (opened.st_dev, opened.st_ino) != identity:
            os.close(descriptor)
            return None
        _held[identity] = _DirectoryHold(descriptor, fab_profile)
    return identity


def _release_hold(identity, held):
    descriptor, held.descriptor = held.descriptor, None
    try:
        os.close(descriptor)
    except OSError:
        return False
    del _held[identity]
    _owned.pop(identity, None)
    return True


def drop_fab_hold(identity):
    """A resume that failed under its lock leaves no hold behind; False when the close was unproved."""
    with _lock:
        return identity not in _held or (_held[identity].descriptor is not None
                                         and _release_hold(identity, _held[identity]))


def retire_fab_profile(path, identity):
    """Release the exact privacy hold after the leased macOS tree was removed."""
    with _lock:
        held = _held.get(identity)
        return (held is not None and held.fab_profile and held.descriptor is not None
                and owned_paths.retire_removed_directory(path, identity, held.descriptor)
                and _release_hold(identity, held))


def alive(identity):
    """Whether the identity is still held or retirement is unproved. None without holds."""
    if not HANDLES:
        return None
    with _lock:
        held = _held.get(identity)
        if held is None:
            return False
        # A leased Fab profile retires through its purge, including when the workspace prunes.
        return (held.fab_profile or held.descriptor is None or not _handle_gone(held.descriptor, identity)
                or not _release_hold(identity, held))


def prune():
    with _lock:
        identities_now = list(_held)
    for identity in identities_now:
        alive(identity)


def _own(folder, *, directory_fd=None, identity=None):
    """Register ``folder`` with an owner token written inside it (its identity counts only while the token is there)."""
    token = uuid.uuid4().hex
    try:
        owned_paths.require_writable(folder)   # Refused (OSError): no token; its path and family still protect it.
        marker = Path(folder) / OWNER if directory_fd is None else OWNER
        descriptor = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
                             0o600, dir_fd=directory_fd)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(token)
    except OSError:
        token = None   # Unwritable: its path and family name still protect it.
    prune()
    if directory_fd is None:
        owned_paths.own(folder)   # C's record: what Angelo's cleanups may remove (owned_paths).
        identity = hold(folder)
    with _lock:
        _folders.append(Path(folder))
        if identity is not None:
            _owned[identity] = token or ""


def identities():
    """Every private folder's identity made here, wherever it is now; it counts only while its owner token is in it."""
    with _lock:
        return set(_owned)


def owner_token(identity):
    """The token an allocated folder with ``identity`` holds in its owner file, or None."""
    with _lock:
        return _owned.get(identity)


def registered():
    """Every private folder a creator made in this process (cheap: no folder is listed)."""
    with _lock:
        return list(_folders)


def families():
    """Declared (parent, prefix) families: FileWorkspace matches names without listing temporary folders."""
    with _lock:
        declared = list(_families)
    found = []
    for parent, prefix in declared:   # The default: the scratch root, and the temporary folder (an earlier build's).
        for folder in ([Path(parent)] if parent is not None else [scratch_root(), Path(tempfile.gettempdir())]):
            if (folder, prefix) not in found:
                found.append((folder, prefix))
    return found


def mkdtemp(prefix, dir=None):
    """``tempfile.mkdtemp`` for Angelo's own folders: registered (``allocate``)."""
    return str(allocate(prefix, dir))


class TemporaryDirectory(tempfile.TemporaryDirectory):
    """Registered TemporaryDirectory; ordinary cleanup also prunes its retained directory handle."""
    def __init__(self, prefix, dir=None, **options):   # options: tempfile's, e.g. ignore_cleanup_errors.
        if prefix not in {name for name, _ in FAMILIES}:
            raise ValueError("Add the private folder's prefix to private_families (FAMILIES)")
        super().__init__(prefix=prefix, dir=dir if dir is not None else scratch_root(), **options)
        declare(prefix, dir)
        _own(self.name)

    def cleanup(self):
        # The folder made here, never what ``name`` says now: the finalizer holds the name it was made with, and
        # only a folder on C's record is removed (owned_paths), whatever an agent script changed in this object.
        made = self._finalizer.peek()
        if made is not None and made[2]:
            self.name = made[2][0]
        if owned_paths.owned(self.name):
            owned_paths.disown(self.name)
            super().cleanup()
        else:
            self._finalizer.detach()
        prune()   # Its handle goes with it.
