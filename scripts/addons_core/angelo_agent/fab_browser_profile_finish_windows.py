# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fab's private Windows FINISH publication and one-use cold reservation."""
from contextlib import ExitStack

from .fab_browser_profile_metadata_windows import ProfileUnavailable, encode_record, read_record

FINISH_FILE = 'fab-profile-finish.json'
FINISH_STAGING_FILE = 'fab-profile-finish-prepared.json'


def _require_absent(store, name):
    with store._file(store._metadata, name, observe=True) as found:
        if found is not None:
            raise ProfileUnavailable('PROFILE_RECOVERY_REQUIRED')


def require_no_finish(store):
    _require_absent(store, FINISH_FILE)
    _require_absent(store, FINISH_STAGING_FILE)


def _payload(store, lease):
    def identity(value):
        volume, file_id = value
        return [volume, file_id.hex()]

    return encode_record(dict(version=1, binding=lease._row,
                              binding_id=identity(lease._binding.identity),
                              metadata_id=identity(store._metadata.identity),
                              scratch_id=identity(store._scratch.identity),
                              marker_id=identity(lease._marker_identity),
                              lifetime_lock_id=identity(lease._lock_identity)))


def _check_payload(api, handle, payload):
    if handle is None or read_record(api, handle) != payload:
        raise ProfileUnavailable('PROFILE_RECOVERY_REQUIRED')


def _local_volume(root):
    root._api.require_finish_volume(root._handles[-1], root.path.anchor)


def _check_canonical_witness(store, handle):
    root, api = store._metadata, store._metadata._api
    with store._file(root, FINISH_FILE, observe=True) as observed:
        if observed is None or api.file_identity(observed, root._sid) != api.file_identity(handle, root._sid):
            raise ProfileUnavailable('PROFILE_RECOVERY_REQUIRED')


def _publish(store, payload):
    root, api = store._metadata, store._metadata._api
    require_no_finish(store)
    with ExitStack() as anchors:
        with store._file(root, FINISH_STAGING_FILE, create=True, write=True) as writer:
            if writer is None:
                raise ProfileUnavailable('PROFILE_RECOVERY_REQUIRED')
            api.write(writer, payload)
            _check_payload(api, writer, payload)
            anchor = anchors.enter_context(store._file(root, FINISH_STAGING_FILE, observe=True))
            expected = api.file_identity(writer, root._sid)
            if anchor is None or api.file_identity(anchor, root._sid) != expected:
                raise ProfileUnavailable('PROFILE_RECOVERY_REQUIRED')
        # The data writer has closed. The observer pins its file ID across the
        # close-to-rename gap, and the new rename handle denies writers and deleters.
        with store._file(root, FINISH_STAGING_FILE) as prepared:
            if prepared is None or api.file_identity(prepared, root._sid) != expected:
                raise ProfileUnavailable('PROFILE_RECOVERY_REQUIRED')
            _check_payload(api, prepared, payload)
            api.close(anchor)
            store._current()
            api.rename_finish(prepared, root._handles[-1], FINISH_FILE)


def close_retained_binding(store, lease):
    binding = lease._binding
    if 'finish_attempt' not in lease._row:
        binding.close()
        return
    root, api = store._metadata, store._metadata._api
    _local_volume(root)
    _local_volume(store._scratch)
    binding.check(lease._row)
    with store._file(root, binding.name, observe=True) as anchor:
        if anchor is None or api.file_identity(anchor, root._sid) != binding.identity:
            raise ProfileUnavailable('PROFILE_RECOVERY_REQUIRED')
        binding.close()  # Checked last same-file-object duplicate close after the original transaction.
        with store._file(root, binding.name, delete=False) as pinned:
            if (pinned is None or api.file_identity(pinned, root._sid) != binding.identity or
                    store._binding(pinned) != lease._row):
                raise ProfileUnavailable('PROFILE_RECOVERY_REQUIRED')
            api.close(anchor)
            # A read pin keeps the canonical row fixed during publication. This
            # pin and later Store-root closes convey no rights to a fresh Store.
            _publish(store, _payload(store, lease))


def admit_finish(store, lease):
    root, api = store._metadata, store._metadata._api
    _local_volume(root)
    _local_volume(store._scratch)
    _require_absent(store, FINISH_STAGING_FILE)
    with store._file(root, FINISH_FILE, write=True) as witness:
        if witness is None:
            raise ProfileUnavailable('PROFILE_RECOVERY_REQUIRED')
        lease._binding.acquire(lease._row)
        lease._open(create=False)
        lease._inactive_observation(require_absent=True)
        lease.verify()
        lease._binding.check(lease._row)
        _check_payload(api, witness, _payload(store, lease))
        _check_canonical_witness(store, witness)
        # Burn the exact bytes durably first. Even if disposition is uncertain
        # or the name reappears after a crash, the spent bytes cannot reserve.
        lease._reserved_attempt = lease._row['finish_attempt']
        spent = b'{}'
        api.write(witness, spent, rewrite=True)
        _check_payload(api, witness, spent)
        api.mark_binding_delete(witness)
    require_no_finish(store)
    lease._transition('pending')  # Full write, EOF, flush and held readback before yielding a lease.


def admit_legacy(store, lease):
    """Reserve a version-1 profile using current Windows ownership evidence."""
    _local_volume(store._metadata)
    _local_volume(store._scratch)
    require_no_finish(store)
    lease._binding.acquire(lease._row)
    lease._open(create=False)  # Hold the same lifetime byte lock used by published 2.1.0.
    lease._inactive_observation(require_absent=True)
    store._require_registered_profile(lease.path)
    lease.verify()
    lease._binding.check(lease._row)
    require_no_finish(store)
    lease._legacy_recovery = True
    lease._transition('pending')


def check_unspawned_reservation(lease):
    """Inside the finish transaction, verify the reservation can return to its retained state."""
    if lease._cold_unadmitted or lease._row['state'] != 'pending':
        raise ProfileUnavailable('PROFILE_RECOVERY_REQUIRED', owner=lease)
    require_no_finish(lease.store)
    lease._inactive_observation(require_absent=True)


def release_unadmitted(lease):
    """Release only checked handles after cold refusal, preserving every saved file."""
    lease.store._current()
    if lease._root is not None:
        if lease._handles:
            lease._release_files()
        lease._root.release()
    lease._binding.close()
    lease._released = True
