# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""At launch: what the previous session's installer did (``update_restart.handle_results``). Each function takes the
restart module, whose notices, texts and helper modules it uses, so a host test's stand-ins reach it too."""


def handle_results(restart, preparer, state_directory):
    """At launch: what the previous session's installer did. Successful installs are cleaned up quietly."""
    current = restart.app_version.current()
    keep = set()
    for version, result in preparer.results():
        # Under the vouched updates folder (C).
        work = restart.owned_paths.require_writable(preparer.work(version))
        if version == current and (result["status"] == "installed" or result.get("step") == "interrupted"):
            restart.update_flow.remove_previous(work, preparer.support()[1])
            _record(restart, state_directory, "", 0)
            if restart.update_install.needs_reboot(result):   # Still a success; said once, even if the folder stays.
                (work / restart.update_install.RESULT_FILE).unlink(missing_ok=True)
                restart._notice(restart.REBOOT_TITLE, restart.REBOOT_BODY,
                                version=restart.app_version.display(version))
            continue
        (work / restart.update_install.RESULT_FILE).unlink(missing_ok=True)
        # Linux: a stop before the swap leaves the app running.
        restart.update_flow.forget_note(work, preparer.support()[1])
        if restart.app_version.parse(version) > restart.app_version.parse(current):
            keep.add(version)
            if result["status"] == "failed":
                state = restart.update_state.load(state_directory)
                count = state.install_failures + 1 if state.install_failed_version == version else 1
                _record(restart, state_directory, version, count)
                print("Angelo update: installing %s failed (%s %s)" % (version, result.get("step", ""),
                                                                        result.get("code", "")))
                restart._notice(restart.FAILED_TITLE, restart.FAILED_BODY,
                                version=restart.app_version.display(version))
    for name in restart.os.listdir(preparer.root) if preparer.root.is_dir() else ():
        parsed = restart.app_version.parse(name)
        if parsed is not None and parsed > restart.app_version.parse(current):
            keep.add(name)   # A newer update, ready or partly downloaded: kept (and checked when it is offered).
    preparer.clean(keep=keep)


def _record(restart, directory, version, count):
    state = restart.update_state.load(directory)
    state.install_failed_version, state.install_failures = version, count
    restart.update_state.save(directory, state)
