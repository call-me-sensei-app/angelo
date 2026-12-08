# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Opt-in checks through a REAL freedesktop Secret Service (LIVE class): the Linux keyring, as Angelo keeps API keys.

Host-Python driver. It never touches the caller's own keyring: it starts a private D-Bus session
(``dbus-run-session``) with a throwaway GNOME Keyring (``gnome-keyring-daemon``, secrets component only) whose
data lives in a scratch folder, unlocked with a test-only password, and runs every check inside that session.

1. Host round trip through ``SecretServiceStore`` (libsecret through ctypes): an absent item reads None, create,
   read back, replace, another profile's account reads nothing, delete, a second delete reports absent, and the
   ``SavedKeys`` worker saves, loads and forgets.
2. The app binary: the released ``blender`` in the background reads, replaces and deletes an item the host made,
   loading the system libsecret beside the app's own bundled libraries.
3. Locked keyring: after the default collection is locked, an automatic read, save and removal fail at once as
   ``approval`` (never a prompt), within ``CALL_LIMIT``.
4. No session bus: the store is unavailable with its reason, and ``open_store`` keeps keys in memory.

Requires Linux, ``dbus-run-session``, ``gnome-keyring-daemon``, ``gdbus`` and ``ANGELO_QA_LIVE_KEYCHAIN=1``::

    ANGELO_QA_LIVE_KEYCHAIN=1 python3 tests/python/angelo_agent/run_native_suites.py \\
        --binary <folder>/blender --allow-live --include test_blender_secret_service_live
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

TEST_SERVICE = "Angelo QA test-only service "
TEST_PASSWORD = b"angelo-qa-throwaway-keyring"   # unlocks only the scratch keyring this suite creates
CALL_LIMIT = 10.0  # seconds; a prompt-free call returns in milliseconds
TOOLS = ("dbus-run-session", "gnome-keyring-daemon", "gdbus")
REPORT = "secret-service-live.json"


def fake_key():
    return "test-key-not-real-" + uuid.uuid4().hex[:12]


def bounded(timings, name, function, *args):
    """One keyring call on a worker, so a prompt fails the check instead of hanging the suite."""
    outcome = {}

    def run():
        try:
            outcome["value"] = function(*args)
        except BaseException as error:  # noqa: BLE001 - re-raised below without its arguments.
            outcome["error"] = error
    started = time.perf_counter()
    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(CALL_LIMIT)
    timings[name] = round((time.perf_counter() - started) * 1000, 3)
    if worker.is_alive():
        raise TimeoutError("%s did not return within %.0fs (a keyring prompt?)" % (name, CALL_LIMIT))
    if "error" in outcome:
        raise outcome["error"]
    return outcome.get("value")


def kind_of(timings, name, function, *args):
    """The call's result, or the KeyStoreError kind it raised."""
    from angelo_agent.key_store import KeyStoreError
    try:
        return bounded(timings, name, function, *args)
    except KeyStoreError as error:
        return error.kind


def store(service):
    from angelo_agent.secret_service_linux import SecretServiceStore
    opened = SecretServiceStore.open(os.environ)
    opened.service = service
    return opened


def host_round_trip(report, scratch):
    from angelo_agent.key_store import store_policy
    from angelo_agent.saved_keys import SavedKeys, account_name, profile_id
    timings, checks = report["timings_ms"], report["checks"]
    keyring = store(TEST_SERVICE + str(uuid.uuid4()))
    bounded(timings, "probe", keyring.probe)
    identity = str(uuid.uuid4())
    account = account_name(identity, profile_id(scratch / "accounts-a"))
    other = account_name(identity, profile_id(scratch / "accounts-b"))
    first, second = fake_key(), fake_key()
    checks["app_policy_off_for_automation"] = (not store_policy({"ANGELO_DISABLE_KEYCHAIN": "1"}, "linux", False)[0]
                                               and not store_policy({}, "linux", True)[0])
    checks["absent_item_reads_none"] = bounded(timings, "read_absent", keyring.read, account) is None
    checks["create_reads_back"] = bounded(timings, "create", keyring.write, account, first, "Angelo API key QA") is True
    checks["created_item_reads_back"] = bounded(timings, "read_created", keyring.read, account) == first
    bounded(timings, "replace", keyring.write, account, second, "Angelo API key QA")
    checks["replacement_reads_back"] = bounded(timings, "read_replaced", keyring.read, account) == second
    checks["other_profile_cannot_read"] = bounded(timings, "read_other_profile", keyring.read, other) is None
    checks["delete_removes_item"] = bounded(timings, "delete", keyring.delete, account) is True
    checks["deleted_item_is_gone"] = bounded(timings, "read_deleted", keyring.read, account) is None
    checks["second_delete_reports_absent"] = bounded(timings, "delete_absent", keyring.delete, account) is False
    vault = SavedKeys(keyring, profile_id(scratch / "accounts-a"))
    try:
        for kind, call in (("save", lambda: vault.save(identity, first, "Angelo API key QA")),
                           ("load", lambda: vault.load(identity)), ("forget", lambda: vault.forget(identity))):
            call()
            end, changes = time.monotonic() + CALL_LIMIT, []
            while not changes and time.monotonic() < end:
                changes = vault.pump()
                time.sleep(0.005)
            checks["worker_" + kind] = bool(changes) and changes[0][2] in {"saved", "loaded", "forgotten"}
    finally:
        vault.close()
    checks["worker_left_nothing"] = bounded(timings, "read_after_forget", keyring.read,
                                            account_name(identity, profile_id(scratch / "accounts-a"))) is None


def app_binary(report, binary, scratch):
    """The released app's own Python and libraries load the system libsecret and handle the host's item."""
    timings, checks = report["timings_ms"], report["checks"]
    service = TEST_SERVICE + str(uuid.uuid4())
    keyring = store(service)
    account = "qa-" + uuid.uuid4().hex
    first = fake_key()
    bounded(timings, "app_host_create", keyring.write, account, first, "Angelo API key QA")
    child_out = scratch / "app-binary.json"
    command = [str(binary), "--background", "--factory-startup", "--disable-autoexec", "--python-exit-code", "1",
               "--python", str(Path(__file__).resolve()), "--", "--app", service, account, first, str(child_out)]
    started = time.perf_counter()
    try:
        code = subprocess.run(command, cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=120).returncode
    except subprocess.TimeoutExpired:
        code = "timeout"
    timings["app_child_process"] = round((time.perf_counter() - started) * 1000, 3)
    child = json.loads(child_out.read_text()) if child_out.is_file() else {"error": "no child report"}
    report["app_binary"] = dict(child, exit_code=code)
    checks["app_never_prompted"] = code == 0 and child.get("prompt_free") is True
    checks["app_reads_the_host_item"] = child.get("read") == "same"
    checks["app_replaces_and_reads_back"] = child.get("write") is True and child.get("read_after_write") == "replaced"
    checks["app_deletes"] = child.get("delete") is True
    checks["host_sees_the_deletion"] = bounded(timings, "app_host_read_after", keyring.read, account) is None


def app_main(service, account, expected, out):
    """Inside the app binary: every call prompt-free; record outcomes, never values."""
    result, timings = {"prompt_free": False}, {}
    try:
        keyring = store(service)
        value = bounded(timings, "read", keyring.read, account)
        result["read"] = "same" if value == expected else ("absent" if value is None else "different")
        replacement = fake_key()
        result["write"] = bounded(timings, "write", keyring.write, account, replacement, "Angelo API key QA")
        result["read_after_write"] = "replaced" if bounded(timings, "read_after", keyring.read, account) == replacement \
            else "other"
        result["delete"] = bounded(timings, "delete", keyring.delete, account)
        result["prompt_free"] = True
    except Exception as error:  # noqa: BLE001 - reported (its type and message hold no key).
        result["error"] = type(error).__name__ + ": " + str(error)
    result["timings_ms"] = timings
    Path(out).write_text(json.dumps(result, indent=2))
    os._exit(0 if result["prompt_free"] else 1)  # Never wait on an abandoned, blocked call.


def locked_keyring(report):
    """Lock the default collection; automatic calls must fail as ``approval`` at once, never prompt."""
    timings, checks = report["timings_ms"], report["checks"]
    keyring = store(TEST_SERVICE + str(uuid.uuid4()))
    account = "qa-" + uuid.uuid4().hex
    bounded(timings, "locked_create", keyring.write, account, fake_key(), "Angelo API key QA")
    locked = subprocess.run(["gdbus", "call", "--session", "--dest", "org.freedesktop.secrets", "--object-path",
                             "/org/freedesktop/secrets", "--method", "org.freedesktop.Secret.Service.Lock",
                             "['/org/freedesktop/secrets/aliases/default']"],
                            capture_output=True, text=True, timeout=CALL_LIMIT)
    report["lock"] = {"exit_code": locked.returncode, "stderr": locked.stderr[-300:]}
    checks["keyring_locked"] = locked.returncode == 0
    checks["locked_read_needs_approval"] = kind_of(timings, "locked_read", keyring.read, account) == "approval"
    checks["locked_save_needs_approval"] = kind_of(timings, "locked_save", keyring.write, account, fake_key(),
                                                   "Angelo API key QA") == "approval"
    checks["locked_delete_needs_approval"] = kind_of(timings, "locked_delete", keyring.delete, account) == "approval"


def no_session_bus(report):
    from angelo_agent.key_store import KeyStoreUnavailable, open_store
    from angelo_agent.secret_service_linux import SecretServiceStore
    checks = report["checks"]
    environ = {key: value for key, value in os.environ.items() if key != "DBUS_SESSION_BUS_ADDRESS"}
    try:
        SecretServiceStore.open(environ)
        checks["no_bus_is_unavailable"] = False
    except KeyStoreUnavailable as error:
        checks["no_bus_is_unavailable"] = "D-Bus" in error.message
    backend, reason = open_store(environ, "linux", False)
    checks["no_bus_keeps_keys_in_memory"] = backend is None and bool(str(reason))


def start_keyring():
    """The throwaway keyring in this private session; its login collection becomes the default."""
    daemon = subprocess.run(["gnome-keyring-daemon", "--replace", "--unlock", "--components=secrets", "--daemonize"],
                            input=TEST_PASSWORD, capture_output=True, timeout=30)
    if daemon.returncode != 0:
        raise RuntimeError("gnome-keyring-daemon failed: %s" % daemon.stderr.decode(errors="replace")[-300:])
    for line in daemon.stdout.decode(errors="replace").splitlines():
        name, _, value = line.partition("=")
        if name in {"GNOME_KEYRING_CONTROL", "SSH_AUTH_SOCK"} and value:
            os.environ[name] = value


def session_main(binary, out):
    """Inside the private D-Bus session started by host_main."""
    out = Path(out)
    scratch = Path(os.environ["XDG_DATA_HOME"]).parent
    report = {"success": False, "checks": {}, "timings_ms": {},
              "fixture": "A throwaway GNOME Keyring in a private D-Bus session; fake keys only"}
    try:
        start_keyring()
        host_round_trip(report, scratch)
        app_binary(report, Path(binary), scratch)
        no_session_bus(report)
        locked_keyring(report)   # last: the scratch keyring stays locked
        report["success"] = all(report["checks"].values())
    except Exception as error:  # noqa: BLE001 - reported in the receipt.
        report.update(error=type(error).__name__ + ": " + str(error), traceback=traceback.format_exc())
    (out / REPORT).write_text(json.dumps(report, indent=2))
    return 0 if report["success"] else 1


def scratch_processes(run, stop=False):
    """This user's processes still running in the scratch session (the keyring daemon may outlive its bus): only
    those whose XDG_RUNTIME_DIR is ``run``, so the person's own keyring is never touched. Returns their PIDs;
    ``stop`` sends each SIGTERM."""
    marker = b"XDG_RUNTIME_DIR=" + os.fsencode(run) + b"\0"
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        try:
            if entry.stat().st_uid == os.getuid() and marker in (entry / "environ").read_bytes():
                found.append(int(entry.name))
        except OSError:
            continue
    for pid in found if stop else ():
        try:
            os.kill(pid, 15)
        except OSError:
            pass
    return found


def host_main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--binary", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    missing = [tool for tool in TOOLS if not shutil.which(tool)]
    report = None
    if not sys.platform.startswith("linux") or os.environ.get("ANGELO_QA_LIVE_KEYCHAIN") != "1":
        report = {"success": False, "checks": {},
                  "error": "Requires Linux and ANGELO_QA_LIVE_KEYCHAIN=1 (starts a throwaway GNOME Keyring)"}
    elif missing:
        report = {"success": False, "checks": {}, "error": "Missing: %s" % ", ".join(missing)}
    else:
        scratch = Path(tempfile.mkdtemp(prefix="secret-service-live-", dir=out))
        for name in ("home", "data", "config", "cache", "run"):
            (scratch / name).mkdir(mode=0o700)
        # Only the scratch folders: the caller's bus, keyring and XDG folders never reach the session.
        env = {key: value for key, value in os.environ.items()
               if key not in {"DBUS_SESSION_BUS_ADDRESS", "GNOME_KEYRING_CONTROL", "SSH_AUTH_SOCK"}
               and not key.startswith("XDG_")}
        env.update(HOME=str(scratch / "home"), XDG_DATA_HOME=str(scratch / "data"),
                   XDG_CONFIG_HOME=str(scratch / "config"), XDG_CACHE_HOME=str(scratch / "cache"),
                   XDG_RUNTIME_DIR=str(scratch / "run"))
        try:
            subprocess.run(["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()), "--session",
                            str(Path(args.binary).resolve()), str(out)], env=env, timeout=300)
        except subprocess.TimeoutExpired:
            report = {"success": False, "checks": {}, "error": "the private session did not finish within 300 s"}
        stopped = scratch_processes(scratch / "run", stop=True)
        deadline, report_left = time.monotonic() + 5, stopped
        while report_left and time.monotonic() < deadline:
            time.sleep(0.2)
            report_left = scratch_processes(scratch / "run")
        if report is None:
            path = out / REPORT
            report = json.loads(path.read_text()) if path.is_file() else {
                "success": False, "checks": {}, "error": "the private session wrote no report"}
        report["scratch_processes_stopped"] = len(stopped)
        report["checks"]["no_keyring_process_left"] = not report_left
        report["success"] = report["success"] and not report_left
    (out / REPORT).write_text(json.dumps(report, indent=2))
    print("ANGELO_SECRET_SERVICE_LIVE", json.dumps({"success": report["success"], "checks": report["checks"]}),
          flush=True)
    return 0 if report["success"] else 1


if "--app" in sys.argv:
    position = sys.argv.index("--app")
    app_main(*sys.argv[position + 1:position + 5])
elif "--session" in sys.argv:
    position = sys.argv.index("--session")
    sys.exit(session_main(*sys.argv[position + 1:position + 3]))
elif __name__ == "__main__":
    sys.exit(host_main())
