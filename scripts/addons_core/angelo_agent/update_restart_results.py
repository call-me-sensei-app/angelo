# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""At launch: what the previous session's installer did (``update_restart.handle_results``). Each function takes the
restart module, whose notices, texts and helper modules it uses, so a host test's stand-ins reach it too."""

import hashlib
import stat


def _preserve_protected_recovery(restart, preparer, work, keep, version):
    """If ``work`` holds protected Linux user files, create ``preserved.recovery`` before ``result.txt`` can be
    consumed. Returns False if marker creation fails so the caller retains both ``work`` and ``result.txt``."""
    check = getattr(restart.update_flow, "_folder_has_protected_user_files", None)
    if not callable(check) or not check(work, family=getattr(preparer, "family", "")):
        return True
    keep.add(version)
    marker = work / getattr(restart.update_flow, "PRESERVED_RECOVERY_FILE", "preserved.recovery")
    try:
        st = restart.os.lstat(marker)
    except FileNotFoundError:
        st = None
    except OSError:
        return False
    if st is not None:
        return stat.S_ISREG(st.st_mode)
    try:
        restart.owned_paths.require_writable(marker)
        marker.write_text("1\n", encoding="utf-8")
        return stat.S_ISREG(restart.os.lstat(marker).st_mode)
    except OSError:
        return False


def handle_results(restart, preparer, state_directory):
    """At launch: what the previous session's installer did. Successful installs are cleaned up quietly."""
    current = restart.app_version.current()
    keep = set()
    for version, result in preparer.results():
        # Under the vouched updates folder (C).
        work = restart.owned_paths.require_writable(preparer.work(version))
        if version == current and (result["status"] == "installed" or result.get("step") == "interrupted"):
            restart._ready_module().clear_pending_reboot(version)
            try:
                restart.update_flow.remove_previous(work, preparer.support()[1], family=getattr(preparer, "family", ""))
            except TypeError:
                restart.update_flow.remove_previous(work, preparer.support()[1])
            if not _preserve_protected_recovery(restart, preparer, work, keep, version):
                continue
            outcome = _consume_receipt(restart, state_directory, work, version, failed=False)
            if outcome in ("consumed", "consumed_retained"):
                if restart.update_install.needs_reboot(result):   # Still a success; said once, even if the folder stays.
                    restart._notice(restart.REBOOT_TITLE, restart.REBOOT_BODY,
                                    version=restart.app_version.display(version))
            if outcome in ("failed", "consumed_retained"):
                keep.add(version)
            continue
        if (restart.app_version.parse(version) > restart.app_version.parse(current)
                and result["status"] == "installed" and restart.update_install.needs_reboot(result)):
            # Core executable replacement was deferred until Windows restarts: keep result.txt until the new
            # version actually launches, prevent re-preparing this version, and prompt the person to reboot.
            keep.add(version)
            restart._ready_module().mark_pending_reboot(version)
            restart._notice(restart.REBOOT_TITLE, restart.REBOOT_BODY,
                            version=restart.app_version.display(version))
            continue
        # Linux: a stop before the swap leaves the app running.
        restart.update_flow.forget_note(work, preparer.support()[1])
        if not _preserve_protected_recovery(restart, preparer, work, keep, version):
            continue
        if restart.app_version.parse(version) > restart.app_version.parse(current):
            keep.add(version)
            if result["status"] == "failed":
                if _consume_receipt(restart, state_directory, work, version, failed=True) in ("consumed", "consumed_retained"):
                    print("Angelo update: installing %s failed (%s %s)" % (version, result.get("step", ""),
                                                                            result.get("code", "")))
                    restart._notice(restart.FAILED_TITLE, restart.FAILED_BODY,
                                    version=restart.app_version.display(version))
                continue
        try:
            (work / restart.update_install.RESULT_FILE).unlink(missing_ok=True)
        except OSError:
            keep.add(version)
    for name in restart.os.listdir(preparer.root) if preparer.root.is_dir() else ():
        parsed = restart.app_version.parse(name)
        if parsed is not None and parsed > restart.app_version.parse(current):
            keep.add(name)   # A newer update, ready or partly downloaded: kept (and checked when it is offered).
    try:
        preparer.clean(keep=keep, preserve_receipts=True)
    except TypeError:
        preparer.clean(keep=keep)


def _receipt_id(result_path, version, failed):
    """Complete fingerprint of ``result.txt``; raises ``OSError`` if metadata or bytes cannot be read."""
    st = result_path.stat()
    if not stat.S_ISREG(st.st_mode):
        raise FileNotFoundError(str(result_path))
    digest = hashlib.sha256(result_path.read_bytes()[:4096]).hexdigest()[:16]
    return "%s:%s:%d:%d:%d:%d:%s" % (version, "f" if failed else "ok",
                                     st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, digest)


def _consume_receipt(restart, directory, work, version, *, failed):
    """Record and consume ``result.txt`` atomically under ``state_lock`` so overlapping launches and partial unlink
    failures never double-count. Returns ``"consumed"``, ``"consumed_retained"``, ``"already_consumed"``, or ``"failed"``."""
    result_path = work / restart.update_install.RESULT_FILE
    lock = getattr(restart.update_state, "state_lock", None)
    load_state = getattr(restart.update_state, "load_strict", restart.update_state.load)

    def _apply():
        try:
            receipt_id = _receipt_id(result_path, version, failed)
        except FileNotFoundError:
            return "already_consumed"
        state = load_state(directory)
        pending = [item for item in getattr(state, "install_receipt_id", "").splitlines() if item]
        if receipt_id in pending:
            try:
                result_path.unlink(missing_ok=True)
            except OSError:
                return "failed"
            state.install_receipt_id = "\n".join(item for item in pending if item != receipt_id)
            restart.update_state.save(directory, state)
            return "already_consumed"
        if failed:
            count = state.install_failures + 1 if state.install_failed_version == version else 1
            state.install_failed_version, state.install_failures = version, count
        else:
            state.install_failed_version, state.install_failures = "", 0
        pending = (pending + [receipt_id])[-8:]
        state.install_receipt_id = "\n".join(pending)
        if not restart.update_state.save(directory, state):
            return "failed"
        try:
            result_path.unlink(missing_ok=True)
        except OSError:
            return "consumed_retained"
        state.install_receipt_id = "\n".join(item for item in pending if item != receipt_id)
        restart.update_state.save(directory, state)
        return "consumed"

    try:
        if lock is not None:
            with lock(directory):
                return _apply()
        return _apply()
    except OSError:
        return "failed"
