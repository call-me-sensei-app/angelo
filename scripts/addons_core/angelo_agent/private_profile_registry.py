# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Retained profile registry format and merge. Writers hold the existing account-store lock."""
import errno
import json
import os
from pathlib import Path
import tempfile

from . import shared_replace

RETAINED_PROFILES = "retained-native-profiles.json"
LAST_GOOD = "retained-native-profiles.last-good.json"
RETAINED_LIMIT = 1024 * 1024


class RetainedUnknown(OSError):
    """An existing list could not be read or understood."""


def _read_profiles(folder, name, reader=None):
    try:
        text = reader(name) if reader is not None else shared_replace.read_text(folder / name)
    except FileNotFoundError:
        return None
    except (OSError, RuntimeError) as error:
        raise RetainedUnknown(getattr(error, "errno", errno.EIO), "The retained native-profile list can't be read") from error
    try:
        value = json.loads(text)
    except ValueError:
        value = None
    if type(value) is not list or any(type(item) is not str or '\0' in item or not Path(item).is_absolute()
                                      for item in value):
        raise RetainedUnknown(errno.EINVAL, "The retained native-profile list is damaged")
    return value


def _gone(folder):
    """Whether ``folder`` is positively absent (the system says no such entry); any other answer keeps it."""
    try:
        os.lstat(folder)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False


def _last_name(name):
    return LAST_GOOD if name == RETAINED_PROFILES else name.replace(".json", ".last-good.json")


def _write_list(folder, name, entries, *, bounded=False, writer=None):
    payload = json.dumps(entries) if bounded or writer is not None else None
    if payload is not None and len(payload) > RETAINED_LIMIT:   # json.dumps emits ASCII by default.
        raise RetainedUnknown(errno.EFBIG, "The retained native-profile list is too large")
    if writer is not None:
        writer(name, payload.encode('ascii'))
        return
    _write_temporary(folder, name, payload, entries)


def write_windows_copy(folder, name, payload, owner):
    """Write the existing registry format with Fab's own native replacement owner."""
    if name not in (RETAINED_PROFILES, LAST_GOOD) or owner.uncertain:
        raise RetainedUnknown(errno.EIO, "The retained native-profile write is unproved")
    _write_temporary(folder, name, payload.decode('ascii'), None, owner=owner)


def _write_temporary(folder, name, payload, entries, *, owner=None):
    if owner is not None:
        owner.staging = (folder, name)
    try:
        descriptor, temporary = tempfile.mkstemp(prefix=".retained-", suffix=".tmp", dir=folder)
    except OSError:
        if owner is not None:
            owner.staging = None
        raise
    try:
        if owner is not None:
            owner.staging = (descriptor, temporary)
        handle = os.fdopen(descriptor, "w", encoding="utf-8")
        if owner is not None:
            owner.staging = (handle, temporary)
        try:
            if payload is None:
                json.dump(entries, handle)
            else:
                handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        finally:
            handle.close()
            if owner is not None:
                owner.staging = None
        if owner is None:
            shared_replace.replace(temporary, folder / name)   # Every Angelo reads it: retried, else raised.
        else:
            shared_replace.replace_checked(temporary, folder / name, owner)
    finally:
        if (owner is None or not owner.uncertain) and os.path.exists(temporary):
            os.unlink(temporary)


def _profile_lists(folder, name, reader):
    known = _read_profiles(folder, name, reader)   # RetainedUnknown: nothing is rewritten.
    try:
        backup = _read_profiles(folder, _last_name(name), reader)
    except RetainedUnknown as error:
        if reader is not None and (known is None or error.errno != errno.EINVAL):
            raise
        backup = None   # A malformed backup can be repaired from a readable primary.
    return (known if known is not None else backup or []), (backup or [])


def _merge(folder, name, named, known, backup, *, bounded, writer=None):
    kept = [item for item in known if item in named or not _gone(item)]
    merged = kept + [item for item in named if item not in kept]
    if merged != known:
        _write_list(folder, name, merged, bounded=bounded, writer=writer)
    if merged != backup:
        _write_list(folder, _last_name(name), merged, bounded=bounded, writer=writer)
    return True


def prepare_profile_prune(folder, path, *, reader, writer=None):
    """Read both copies under the store lock, then delete only the proved profile's entry."""
    folder = Path(folder)
    known, backup = _profile_lists(folder, RETAINED_PROFILES, reader)
    target = str(path)

    def prune_registry():
        # Copies can differ after a failed replacement. Preserve their other entries on retry.
        for name, entries in ((RETAINED_PROFILES, known), (LAST_GOOD, backup)):
            kept = [entry for entry in entries if entry != target]
            if kept != entries:
                _write_list(folder, name, kept, bounded=True, writer=writer)

    return prune_registry
