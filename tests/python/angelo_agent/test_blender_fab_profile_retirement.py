# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""macOS and Linux background witness for Fab's held directory identities, without a browser or account. Both
systems keep the same native Fab registry (``own_fab_directory`` / ``retire_owned_directory``, by identity); Linux's
generic records are ``O_PATH`` descriptors, so a folder nobody may read still registers through ``own_path`` there."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import errno
import fcntl
from contextlib import ExitStack
from functools import partial
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import traceback
from unittest.mock import call, patch

import _bpy
import addon_utils
import bpy

from confinement_attacks_admit import admit
from fab_profile_allocation_fixtures import (
    acl_refusal, binding_replacement, metadata_failures, populated_allocation, transaction_close_error,
)

MACOS = sys.platform == "darwin"
PROGRAM = "/Applications/Fixture.app/Contents/MacOS/Chrome" if MACOS else "/opt/fixture/chrome/chrome"
TEMPORARY = "/private/tmp" if MACOS else tempfile.gettempdir()


def directory_descriptors(identity):
    """Match actual held descriptors to this fixture's identity, even after its name is gone."""
    matches = set()
    for name in os.listdir("/dev/fd" if MACOS else "/proc/self/fd"):
        if not name.isdecimal():
            continue
        descriptor = int(name)
        try:
            info = os.fstat(descriptor)
        except OSError as error:
            if error.errno != errno.EBADF:
                raise
            continue  # The descriptor used by listdir itself is already closed.
        if (info.st_dev, info.st_ino) == identity:
            matches.add(descriptor)
    return matches


def identity(path):
    info = path.stat()
    return info.st_dev, info.st_ino


def descriptor_name(descriptor):
    """The name the system reports for an open descriptor (Linux appends " (deleted)" once it is removed)."""
    if MACOS:
        return fcntl.fcntl(descriptor, fcntl.F_GETPATH, bytes(1024)).split(b"\0", 1)[0]
    return os.readlink(b"/proc/self/fd/%d" % descriptor)


def filesystem(folder):
    """The folder's filesystem type, for the receipt."""
    if MACOS:
        from angelo_agent.job_output_links import volume_info
        return volume_info(folder)["kind"]
    info = os.fstat(folder)
    with open("/proc/self/mountinfo", encoding="utf-8") as mounts:
        for line in mounts:
            fields = line.split()
            major, minor = fields[2].split(":")
            if (int(major), int(minor)) == (os.major(info.st_dev), os.minor(info.st_dev)):
                return fields[fields.index("-") + 1]
    return "unknown"


def descriptor_observation(descriptor, expected_path):
    result = {"link_count": os.fstat(descriptor).st_nlink}
    try:
        name = descriptor_name(descriptor)
    except OSError as error:
        return dict(result, lookup="error", errno=error.errno)
    if not name.startswith(b"/"):
        return dict(result, lookup="non_absolute")
    result.update(lookup="absolute", expected_name=name == os.fsencode(expected_path))
    try:
        os.lstat(name)
    except OSError as error:
        result["name_errno"] = error.errno
    else:
        result["name_present"] = True
    return result


def native_registration(guard, root, checks, telemetry):
    folder = root / "registration"
    folder.mkdir(mode=0o700)
    folder_id = identity(folder)
    folder.chmod(0)
    try:
        if MACOS:   # Linux's generic record is an O_PATH descriptor, which needs no read permission.
            assert guard.own_path(str(folder)) is False
            assert guard.owned_path(str(folder)) is False
        if os.geteuid() != 0:   # A privileged runner reads a mode-000 folder anyway (DAC override).
            assert guard.own_fab_directory(str(folder), *folder_id) is False
        assert not directory_descriptors(folder_id)
    finally:
        folder.chmod(0o700)
    assert guard.own_path(str(folder)) is True
    assert guard.owned_path(str(folder)) is True
    assert guard.fab_directory_owned(str(folder), *folder_id) is True
    (native_fd,) = directory_descriptors(folder_id)
    assert guard.retire_owned_directory(str(folder), *folder_id) is False, "a live folder never retires"
    folder.rmdir()
    telemetry["native_registration_after_removal"] = descriptor_observation(native_fd, folder)
    assert guard.retire_owned_directory(str(folder), *folder_id) is True
    assert not directory_descriptors(folder_id)
    checks["registration_requires_a_directory_descriptor"] = True


def native_refusals(guard, confinement, checks, telemetry):
    with tempfile.TemporaryDirectory(dir=TEMPORARY) as temporary:
        root = Path(temporary)
        descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            telemetry["native_root_filesystem"] = filesystem(descriptor)
        finally:
            os.close(descriptor)
        native_registration(guard, root, checks, telemetry)
        original, moved = root / "original", root / "moved"
        original.mkdir()
        original_id = identity(original)
        assert guard.own_path(str(original))
        (native_fd,) = directory_descriptors(original_id)
        retire = guard.retire_owned_directory

        assert retire(str(root / "unused"), *original_id) is False
        original.rename(moved)
        telemetry["native_after_move"] = descriptor_observation(native_fd, moved)
        assert retire(str(original), *original_id) is False
        assert guard.owned_path(str(moved))
        assert directory_descriptors(original_id) == {native_fd}
        checks["live_and_moved_refused"] = True

        original.mkdir()
        replacement_id = identity(original)
        assert guard.own_fab_directory(str(original), *original_id) is False
        assert not directory_descriptors(replacement_id)
        assert guard.own_path(str(original))
        (replacement_fd,) = directory_descriptors(replacement_id)
        assert guard.fab_directory_owned(str(original), *original_id) is False
        assert guard.fab_directory_owned(str(original), *replacement_id) is True
        assert guard.fab_directory_owned(str(moved), *original_id) is True
        checks["native_registration_and_query_refuse_wrong_lease_identity"] = True
        moved.rmdir()
        telemetry["native_after_removal"] = descriptor_observation(native_fd, moved)
        assert retire(str(original), *original_id) is False
        assert directory_descriptors(original_id) == {native_fd}
        assert directory_descriptors(replacement_id) == {replacement_fd}
        assert guard.owned_path(str(original))
        checks["replacement_keeps_both_records"] = True
        original.rmdir()
        telemetry["native_replacement_after_removal"] = descriptor_observation(replacement_fd, original)

        source = "result = retire(path, device, inode)"
        admit("fab-profile-retirement", source)
        namespace = dict(__name__="__angelo_script__", retire=retire, path=str(original),
                         device=original_id[0], inode=original_id[1])
        _, refused = confinement.run_confined(source, namespace, call_id="fab-profile-retirement",
                                              finish=lambda values: values["result"])
        assert refused is False
        assert directory_descriptors(original_id) == {native_fd}
        assert retire(str(original), *original_id) is True
        assert not directory_descriptors(original_id)
        assert directory_descriptors(replacement_id) == {replacement_fd}
        assert retire(str(original), *replacement_id) is True
        assert not directory_descriptors(replacement_id)
        checks["confinement_gate_and_exact_retirement"] = True


def allocation_registration_retry(store, profile, checks, *, native_fault=None):
    from angelo_agent import fab_browser_connection, fab_browser_process, fab_host, owned_paths

    factory = partial(fab_browser_connection.create_owned_connection, store=store)
    driver = fab_host.Driver(factory, None)
    before = set(store.scratch.iterdir())
    allocations = []

    def allocate(parent, prefix, parent_fd):
        if native_fault is None:
            return None
        name, fd = native_fault(parent, prefix, parent_fd)
        info = os.fstat(fd)
        allocations.append((Path(parent) / name, (info.st_dev, info.st_ino), fd))
        return name, fd

    # Both Chrome probes: the open's and the worker close's (fab_browser_profile_allocation), so a host without Chrome
    # (a trial builder) runs the same case (integrator-220, L1b: the close stopped at CHROME_REQUIRED there).
    with patch.object(fab_browser_connection, "chrome_program", return_value=PROGRAM), \
         patch.object(fab_browser_process, "chrome_program", return_value=PROGRAM), \
         patch.object(fab_browser_connection, "_open_profile_connection",
                      side_effect=AssertionError("Incomplete allocation reached browser startup")), \
         patch.object(owned_paths, "_MAKE_FAB_DIR", side_effect=allocate) as native_allocate, \
         patch.object(owned_paths, "_OWN_FAB_DIRECTORY", return_value=False) as register, \
         patch.object(store, "_remember", wraps=store._remember) as remember:
        try:
            driver.connect(threading.Event(), False)
        except fab_browser_process.BrowserUnavailable as error:
            assert error.reason == "PROFILE_CREATION_INCOMPLETE"
            lease = error.owner
            # Why the worker's immediate close kept the owner (fab_host_state.note_cleanup), for a failed count below.
            cleanup = (getattr(error, "cleanup_code", None), getattr(error, "cleanup_reason", None))
        else:
            raise AssertionError("An unregistered allocation was published")
        assert type(lease) is profile.ProfileLease and driver.partial is lease
        native_allocate.assert_called_once()
        assert native_allocate.call_args.args[:2] == (str(store.scratch), profile.private_roots.FAB_BROWSER_PREFIX)
        python_fd = profile.private_roots._held[lease.identity].descriptor
        # The allocation's own registration (Python's fallback allocator only), then the worker's immediate close of
        # the failed open retried it once (fab_host_state.closed_now) and was refused too, so the owner is kept.
        expected = [call(str(lease.path), *lease.identity)] * (2 if native_fault is None else 1)
        assert register.call_args_list == expected, (register.call_args_list, "the worker's close kept it:", cleanup)
        if native_fault is not None:
            assert allocations == [(lease.path, lease.identity, python_fd)]
        remember.assert_not_called()
        assert store._binding() is None
        assert _bpy._angelo_guard.fab_directory_owned(str(lease.path), *lease.identity) is False
        assert directory_descriptors(lease.identity) == {python_fd}
        assert set(store.scratch.iterdir()) == before | {lease.path}

        register.reset_mock()
        with patch.object(fab_browser_process, "chrome_program", return_value=PROGRAM):
            try:
                driver.close()
            except profile.ProfileUnavailable as error:
                assert error.owner is lease and error.code == "PROFILE_PRIVACY_REGISTRATION_FAILED"
            else:
                raise AssertionError("Cleanup proceeded without native ownership")
        register.assert_called_once_with(str(lease.path), *lease.identity)
        assert driver.partial is lease and driver.cleanup_required
        assert store._binding() is None and lease.path.is_dir()

    with patch.object(fab_browser_process, "chrome_program", return_value=PROGRAM), \
         patch.object(owned_paths, "_OWN_FAB_DIRECTORY", wraps=_bpy._angelo_guard.own_fab_directory) as register:
        driver.close()
        register.assert_called_once_with(str(lease.path), *lease.identity)
    assert driver.partial is None and not driver.cleanup_required
    assert lease._released and not lease.path.exists() and store._binding() is None
    assert not directory_descriptors(lease.identity) and not profile.private_roots.alive(lease.identity)
    assert set(store.scratch.iterdir()) == before
    witness = ("allocation_registration_refusal_retries_through_disconnect" if native_fault is None else
               "native_allocation_registration_refusal_preserves_exact_cleanup_owner")
    checks[witness] = True


def fixture_browser(lease):
    from angelo_agent.fab_browser_process import BrowserProcess

    browser = BrowserProcess.__new__(BrowserProcess)
    browser._lock = threading.RLock()
    browser._pid = browser._read = browser._write = None
    browser._closed = False
    browser._profile_lease = lease
    browser._program = PROGRAM
    browser.profile = lease.claim(browser, PROGRAM)
    return browser


def refused_disconnect(browser, reason="PROFILE_PRIVACY_REGISTRATION_FAILED"):
    from angelo_agent.fab_browser_process import BrowserUnavailable

    try:
        browser.close()
    except BrowserUnavailable as error:
        assert error.owner is browser
        assert error.reason == reason
    else:
        raise AssertionError("Disconnect should keep the exact cleanup owner")


def metadata_retry(store, private_roots, checks):
    lease = store.create()
    browser = fixture_browser(lease)
    primary = store.directory / private_roots.RETAINED_PROFILES
    backup = store.directory / private_roots.LAST_GOOD
    primary.write_text(json.dumps([str(lease.path), "/other-primary"]))
    backup.write_text(json.dumps([str(lease.path), "/other-backup"]))
    write = store._write_metadata

    def refuse_backup(name, payload):
        if name == backup.name:
            raise OSError(errno.EIO, "Fixture registry write refused")
        write(name, payload)

    with patch.object(store, "_write_metadata", side_effect=refuse_backup):
        refused_disconnect(browser)
    assert not lease.path.exists() and not directory_descriptors(lease.identity)
    assert not private_roots.alive(lease.identity)
    assert store._binding() == dict(lease._row, state="cleanup_required")
    assert lease._browser is browser
    assert json.loads(primary.read_text()) == ["/other-primary"]
    assert json.loads(backup.read_text()) == [str(lease.path), "/other-backup"]
    with patch.object(lease, "_remove_profile", side_effect=AssertionError("Removal replayed")), \
         patch.object(lease, "validate", side_effect=AssertionError("Profile reopened")), \
         patch.object(private_roots, "retire_fab_profile", side_effect=AssertionError("Retirement replayed")):
        browser.close()
    assert store._binding() is None and lease._released and browser.profile is None
    assert json.loads(primary.read_text()) == ["/other-primary"]
    assert json.loads(backup.read_text()) == ["/other-backup"]
    checks["metadata_only_disconnect_retry"] = True


def published_binding_replacement(store, profile, private_roots, checks):
    binding = store.directory / profile.BINDING
    saved = store.directory / "fixture-original-cleanup-binding"
    replace, read_binding = os.replace, store._binding_entry
    for same_row, failed_lookup in ((False, False), (True, False), (True, True)):
        lease = store.create()
        browser = fixture_browser(lease)
        cleanup_row = dict(lease._row, state="cleanup_required")
        replacement_row = cleanup_row if same_row else dict(cleanup_row, state="retained")

        def install_replacement():
            binding.rename(saved)
            store._write(replacement_row)

        def replace_on_publish(source, target, **kwargs):
            replace(source, target, **kwargs)
            if target == profile.BINDING and not saved.exists():
                install_replacement()

        def refuse_first_lookup(folder):
            if lease._row == cleanup_row:
                raise OSError(errno.EIO, "Fixture cleanup binding lookup failed")
            return read_binding(folder)

        fault = (patch.object(store, "_binding_entry", side_effect=refuse_first_lookup) if failed_lookup else
                 patch.object(os, "replace", side_effect=replace_on_publish))
        with fault:
            refused_disconnect(browser, "PROFILE_METADATA_CHANGED")
        if failed_lookup:
            assert store._binding() == cleanup_row and not saved.exists()
            install_replacement()
        original, replacement = identity(saved), identity(binding)
        assert original != replacement
        assert (saved.read_bytes() == binding.read_bytes()) is same_row
        assert store._binding() == replacement_row
        assert directory_descriptors(original), "Incomplete cleanup lost the published binding pin"
        refused_disconnect(browser, "PROFILE_METADATA_CHANGED")
        assert identity(saved) == original and identity(binding) == replacement
        assert store._binding() == replacement_row
        assert lease.path.is_dir() and not lease._released and lease._browser is browser
        assert private_roots.alive(lease.identity) and lease._row == cleanup_row

        saved.replace(binding)
        assert identity(binding) == original
        browser.close()
        assert store._binding() is None and lease._released and browser.profile is None
        assert not lease.path.exists() and not private_roots.alive(lease.identity)
        assert not directory_descriptors(original) and not directory_descriptors(lease.identity)
    checks["published_rollback_preserves_replacement_binding_and_allows_exact_retry"] = True


def close_uncertainty(store, private_roots, checks):
    lease = store.create()
    browser = fixture_browser(lease)
    held = private_roots._held[lease.identity]
    descriptor = held.descriptor
    assert len(directory_descriptors(lease.identity) - {descriptor}) == 1
    real_close, real_fstat = os.close, os.fstat
    sentinel = os.open(store.directory, os.O_RDONLY | os.O_DIRECTORY)
    reused = None

    def uncertain(fd):
        nonlocal reused
        if fd != descriptor:
            return real_close(fd)
        real_close(fd)
        # Request the first free slot at or above the old number without ever replacing another open slot.
        reused = fcntl.fcntl(sentinel, fcntl.F_DUPFD_CLOEXEC, fd)
        assert reused == fd
        raise OSError(errno.EIO, "Fixture lost close result")

    def check_access(operation, fd):
        assert fd != reused, "Retry accessed the old descriptor number"
        return operation(fd)

    try:
        with patch.object(os, "close", side_effect=uncertain):
            refused_disconnect(browser)
        assert reused == descriptor and held.descriptor is None
        assert not directory_descriptors(lease.identity) and not lease.path.exists()
        assert store._binding() == dict(lease._row, state="cleanup_required")
        assert lease._browser is browser and private_roots.alive(lease.identity)
        with patch.object(os, "close", side_effect=lambda fd: check_access(real_close, fd)), \
             patch.object(os, "fstat", side_effect=lambda fd: check_access(real_fstat, fd)), \
             patch.object(private_roots.owned_paths, "retire_removed_directory",
                          side_effect=AssertionError("Retirement probed again after uncertain close")):
            refused_disconnect(browser)
        sentinel_info, reused_info = real_fstat(sentinel), real_fstat(reused)
        assert (sentinel_info.st_dev, sentinel_info.st_ino) == (reused_info.st_dev, reused_info.st_ino)
        assert store._binding() == lease._row and lease._browser is browser
        checks["uncertain_privacy_close_keeps_disconnect_owner"] = True
    finally:
        if reused is not None:
            real_close(reused)
        real_close(sentinel)


def cold_resume(store, profile, private_roots, checks):
    """A kept sign-in resumed after a restart (C's table and Python's holds empty): a busy resume takes no hold
    (review d15df002ae7 MUST 1), a free one takes both under its lock, and its purge releases both."""
    from angelo_agent import fab_browser_process

    lease = store.create()
    browser = fixture_browser(lease)
    browser._closed = True
    lease.finish_drained(browser, retain=True)
    path, held = lease.path, lease.identity
    store.close()
    _bpy._angelo_guard.disown_path(str(path))   # The restart: this process's records of it end, the folder stays.
    assert private_roots.drop_fab_hold(held) and not directory_descriptors(held)
    holder = os.open(path / profile.PROFILE_LOCK, os.O_RDWR)
    try:
        fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)   # Another Angelo holds this kept sign-in.
        try:
            profile.ProfileStore().resume()
        except profile.ProfileUnavailable as error:
            assert error.code in ("PROFILE_BUSY", "PROFILE_REOPEN_INCOMPLETE")
        else:
            raise AssertionError("A busy kept sign-in was resumed")
        assert not directory_descriptors(held) and not private_roots.alive(held)
    finally:
        os.close(holder)
    resumed = profile.ProfileStore().resume()
    assert resumed.identity == held and len(directory_descriptors(held)) == 2
    assert _bpy._angelo_guard.fab_directory_owned(str(path), *held) is True
    with patch.object(fab_browser_process, "chrome_program", return_value=PROGRAM):
        resumed.purge_retained()
    assert not path.exists() and not directory_descriptors(held) and not private_roots.alive(held)
    checks["cold_resume_takes_both_holds_under_its_lock_and_purge_releases_them"] = True


def reserved_entry_replacement(store, profile, checks, telemetry):
    observations = telemetry["reserved_entry_case_behavior"] = {}
    for name in profile.LEASE_ENTRIES:
        lease = store.create()
        canonical, variant = lease.path / name, lease.path / name.swapcase()
        aliases = variant.exists()
        observations[name] = "aliases" if aliases else "distinct"
        if not aliases:
            variant.write_text("ordinary profile content")
        original = identity(canonical)
        moved = lease.path / ".fixture-original"
        replacement = variant if aliases else canonical
        real_listdir = os.listdir
        replaced = False

        def replace_during_walk(folder):
            nonlocal replaced
            if isinstance(folder, int):
                info = os.fstat(folder)
                if not replaced and (info.st_dev, info.st_ino) == lease.identity:
                    canonical.rename(moved)
                    replacement.write_text("replacement")
                    replaced = True
            return real_listdir(folder)

        try:
            with patch.object(os, "listdir", side_effect=replace_during_walk):
                try:
                    lease.cancel_pending(PROGRAM)
                except profile.ProfileUnavailable as error:
                    assert error.code in {"PROFILE_CHANGED", "PROFILE_ROOT_CHANGED"} and error.owner is lease
                else:
                    raise AssertionError("Purge accepted a replaced reserved entry")
            assert replaced and replacement.read_text() == "replacement"
            assert identity(moved) == original and not lease._removed_lease_entries
        finally:
            if replaced and replacement.is_file() and replacement.read_text() == "replacement" and moved.exists():
                assert identity(moved) == original
                replacement.unlink()
                moved.rename(canonical)
        lease.cancel_pending(PROGRAM)
        assert lease._released and not lease.path.exists() and store._binding() is None
    checks["replaced_reserved_entries_preserved_during_purge"] = True


def worker_purges(profile, private_roots, checks, telemetry, native_allocation_fault):
    failures = []

    def work():
        try:
            with ExitStack() as fixture:
                fixture.enter_context(patch.object(profile, "snapshot", return_value={}))
                if not MACOS:   # Linux accepts only an installed Chrome's folder; this fixture runs none.
                    fixture.enter_context(patch.object(profile, "browser_bundle", return_value="/opt/fixture/chrome/"))
                store = profile.ProfileStore()
                with store._directory() as folder:
                    telemetry["connection_store_filesystem"] = filesystem(folder)
                with profile.private_io.fab_directory(store.scratch, identity=store.scratch_identity) as folder:
                    telemetry["profile_scratch_filesystem"] = filesystem(folder)
                retire = private_roots.retire_fab_profile
                telemetry["worker_after_removal"] = observations = []

                def observe_removal(path, lease_identity):
                    python_fd = private_roots._held[lease_identity].descriptor
                    (native_fd,) = directory_descriptors(lease_identity) - {python_fd}
                    observations.append({"python": descriptor_observation(python_fd, path),
                                         "native": descriptor_observation(native_fd, path)})
                    return retire(path, lease_identity)

                with patch.object(private_roots, "retire_fab_profile", side_effect=observe_removal):
                    allocation_registration_retry(store, profile, checks)
                    if native_allocation_fault is not None:
                        allocation_registration_retry(store, profile, checks, native_fault=native_allocation_fault)
                    acl_refusal(store, _bpy._angelo_guard, PROGRAM, directory_descriptors, checks)
                    metadata_failures(store, PROGRAM, directory_descriptors, checks)
                    binding_replacement(store, PROGRAM, directory_descriptors, checks)
                    populated_allocation(store, PROGRAM, directory_descriptors, checks)
                    for _ in range(4):
                        lease = store.create()
                        nested = lease.path / "cache" / "entries"
                        nested.mkdir(parents=True)
                        (nested / "payload").write_text("fixture")
                        assert len(directory_descriptors(lease.identity)) == 2
                        lease.cancel_pending(PROGRAM)
                        assert not directory_descriptors(lease.identity)
                        assert not private_roots.alive(lease.identity)
                        assert store._binding() is None and lease._released
                checks["repeated_worker_purges_release_both_descriptors"] = True
                cold_resume(store, profile, private_roots, checks)
                reserved_entry_replacement(store, profile, checks, telemetry)
                metadata_retry(store, private_roots, checks)
                published_binding_replacement(store, profile, private_roots, checks)
                close_uncertainty(store, private_roots, checks)
                transaction_close_error(store, _bpy._angelo_guard, PROGRAM, directory_descriptors, checks)
        except Exception:  # The main thread writes the receipt.
            failures.append(traceback.format_exc())

    worker = threading.Thread(target=work, name="Fab retirement fixture", daemon=True)
    worker.start()
    worker.join(timeout=20)
    assert not worker.is_alive(), "Fab cleanup did not finish within the fixture's worker deadline"
    assert not failures, "".join(failures)


def main():
    report = {"success": False, "phase": "running", "binary": bpy.app.binary_path,
              "build_hash": bpy.app.build_hash.decode(), "checks": {}, "filesystem_observations": {}}
    try:
        assert sys.platform == "darwin" or sys.platform.startswith("linux")
        addon_utils.enable("angelo_agent", default_set=False, persistent=False)
        from angelo_agent import (fab_browser_profile, fab_browser_profile_allocation, owned_paths, private_io,
                                  private_roots, script_confinement)

        checkout = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent"
        report["addon_sha256"] = digests = {}
        for module in (fab_browser_profile, fab_browser_profile_allocation, owned_paths, private_io, private_roots):
            bundled = Path(module.__file__)
            digests[bundled.name] = hashlib.sha256(bundled.read_bytes()).hexdigest()
            assert digests[bundled.name] == hashlib.sha256((checkout / bundled.name).read_bytes()).hexdigest()
        checks, telemetry = report["checks"], report["filesystem_observations"]
        guard = _bpy._angelo_guard
        native_refusals(guard, script_confinement, checks, telemetry)
        native_close_error = getattr(guard, "_test_retirement_close_error", None)
        report["native_close_error_fixture"] = "requires_WITH_GTESTS"
        if native_close_error is not None:
            assert native_close_error() is True
            report["native_close_error_fixture"] = "passed"
            checks["uncertain_native_close_latches_without_the_old_descriptor"] = True
        native_allocation_fault = getattr(guard, "_test_fab_allocation_registration_refused", None)
        report["native_allocation_refusal_fixture"] = "requires_WITH_GTESTS"
        worker_purges(fab_browser_profile, private_roots, checks, telemetry, native_allocation_fault)
        if native_allocation_fault is not None:
            assert checks["native_allocation_registration_refusal_preserves_exact_cleanup_owner"]
            report["native_allocation_refusal_fixture"] = "passed"
        report.update(success=True, phase="complete")
    except Exception:
        report["error"] = traceback.format_exc()
    finally:
        path = Path(os.environ["ANGELO_QA_DIR"]) / "fab-profile-retirement.json"
        path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    if not report["success"]:
        raise RuntimeError(report["error"])


main()
