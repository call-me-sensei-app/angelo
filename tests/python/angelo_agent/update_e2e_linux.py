# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""End-to-end Linux update: an extracted Angelo release updates itself to a newer signed release, as a person sees it.

The macOS and Windows runs' counterpart (update_e2e_macos.py, update_e2e_windows.py). Run on Linux with a display
(X11 or Wayland), with any Python 3.11 or later, from the source tree::

    # 1. A newer release to update to: the release's tree with another version (the application identity, the
    #    top folder and a What's New entry), its file manifest signed again and packed as a release is, with its
    #    .minisig. The key is a rehearsal key (sign_linux_release.py keygen) that KEYS trusts.
    python3 tests/python/angelo_agent/update_e2e_linux.py newer --tarball Angelo-2.2.0-linux-x64.tar.xz \\
        --version 2.2.1 --key-file KEY --key-id ID --keys KEYS --out <dir>

    # 2. The update itself: extract OLD in <work>/apps as a person does, serve a feed (signed with a throwaway feed
    #    key) announcing NEW and its .minisig, start OLD with an isolated profile and update_e2e_driver.py (which
    #    trusts the throwaway feed key, and the rehearsal release key for the release key list only), wait for the
    #    ready card, leave an unsaved change, press Restart to Update and Save and Restart with real window events.
    python3 tests/python/angelo_agent/update_e2e_linux.py run --old OLD.tar.xz --new NEW.tar.xz \\
        --key-id ID --keys KEYS --work <empty dir>

``run`` then requires: OLD's tree is exactly its signed manifest before it starts (an update must start from a
release folder as extracted), OLD quit, the installer reported ``installed``, NEW started again from the same
folder, that folder is exactly NEW's signed manifest (``release_manifest.check_contents``: it keeps the person's
folder name) and says NEW's version, What's
New was shown, the saved file was reopened, and the previous folder and the download were removed. It quits only the
processes it started (by their executable in /proc), never another Angelo. ``<work>/qa/update-e2e.json`` has every
check, the installer's result and log. Contract: doc/angelo/updates_and_reports.rst, "Installing updates".
"""

import argparse
import base64
import json
import os
import shutil
import signal
import subprocess
import sys
import tarfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(ROOT / "scripts/angelo"))
from update_e2e_common import Report, isolated_environment, serve_update, wait_for  # noqa: E402

PLATFORM = "linux-x64"
DRIVER = HERE / "update_e2e_driver.py"
IDENTITY = "scripts/modules/angelo_identity.json"
NOTES = "scripts/addons_core/angelo_agent/assets/release_notes.json"


def top_folder(root):
    """The one top folder an extracted release has."""
    entries = [entry for entry in Path(root).iterdir()]
    if len(entries) != 1 or not entries[0].is_dir():
        raise SystemExit("%s does not hold exactly one release folder" % root)
    return entries[0]


def series_folder(top):
    """``<top>/<Blender major.minor>``, where the scripts live."""
    return next(path for path in Path(top).iterdir() if path.is_dir() and path.name[:1].isdigit())


def version_of(top):
    return json.loads((series_folder(top) / IDENTITY).read_text(encoding="utf-8"))["version"]["label"]


def extract(tarball, into):
    into = Path(into)
    into.mkdir(parents=True, exist_ok=True)
    # As a person does: `tar -xJf` with their own umask (the release's modes are what the packer wrote).
    subprocess.run(["tar", "-xJf", str(tarball), "-C", str(into)], check=True)
    return top_folder(into)


def sign_tool(*args):
    return subprocess.run([sys.executable, "-I", str(ROOT / "scripts/angelo/sign_linux_release.py"), *args],
                          capture_output=True, text=True, check=True).stdout


# -- newer ---------------------------------------------------------------------------------------------------

def newer(tarball, version, key_file, key_id, keys, out):
    """A release of ``version`` made from ``tarball``'s tree: a What's New entry, signed and packed again."""
    from angelo_agent import release_manifest
    out = Path(out)
    stage = out / "stage"
    if stage.exists():
        raise SystemExit("%s already exists" % stage)
    old_top = extract(tarball, stage)
    old = version_of(old_top)
    top = old_top.with_name(release_manifest.root_name(version))
    old_top.rename(top)
    for name in ("angelo-release-manifest.json", "angelo-release-manifest.sig"):
        (top / name).unlink()
    identity = series_folder(top) / IDENTITY
    data = json.loads(identity.read_text(encoding="utf-8"))
    data["version"]["label"] = version
    identity.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    notes = series_folder(top) / NOTES
    data = json.loads(notes.read_text(encoding="utf-8"))
    newest = dict(data["releases"][0])
    newest.update(version=version, date=time.strftime("%Y-%m-%d"), title="Angelo " + version,
                  summary="A test build for the end-to-end update.",
                  highlights=["This build was installed by Angelo's own update."],
                  sections=[{"heading": "Improved", "items": ["Updated from %s to %s in place." % (old, version)]}])
    data["releases"].insert(0, newest)
    notes.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    sign_tool("manifest", "--tree", str(top), "--version", version, "--key-id", key_id, "--key-file", key_file,
              "--keys", keys)
    # linux_package.py pack checks a tree against this source's own version (a release's rule), so this test build
    # of another version is checked against its own, then packed by the same reproducible writer.
    import linux_package
    sign_tool("check-tree", "--tree", str(top), "--version", version, "--keys", keys)
    dist = out / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    linux_package._xz_tar(top, dist / (top.name + ".tar.xz"), int(time.time()))
    made = dist / (top.name + ".tar.xz")
    sign_tool("minisign", str(made), "--key-id", key_id, "--key-file", key_file, "--keys", keys)
    return made


# -- run -----------------------------------------------------------------------------------------------------

def running(executable):
    """This user's processes whose executable is ``executable`` (resolved through /proc), oldest first."""
    target = os.path.realpath(executable)
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if entry.stat().st_uid == os.getuid() and os.path.realpath(entry / "exe") == target:
                found.append(int(entry.name))
        except OSError:
            continue
    return sorted(found)


def release_key(keys, key_id):
    entry = next(k for k in json.loads(Path(keys).read_text())["keys"] if k["id"] == key_id)
    return entry["public_key"]


def run(old, new, key_id, keys, work, timeout=1500, choice=False):
    from angelo_agent import release_manifest
    from loopback_server import LoopbackServer
    work = Path(work)
    if work.exists() and any(work.iterdir()):
        raise SystemExit("%s is not empty" % work)
    report = Report(work / "qa" / "update-e2e.json")
    env = dict(os.environ, **isolated_environment(work))
    root = extract(old, work / "apps")
    # The keys the old release ships, and the rehearsal key the newer one is signed with (as the driver trusts them).
    shipped = series_folder(root) / "scripts/addons_core/angelo_agent/linux_release_keys.json"
    trusted = dict(release_manifest.load_keys(shipped), **release_manifest.load_keys(keys))
    old_version = version_of(root)
    executable, launcher = root / "blender", root / "angelo"
    report.data.update(old=str(old), new=str(new), install_root=str(root), old_version=old_version)
    try:
        release_manifest.check_tree(root, old_version, trusted)
        report.check("old_release_folder_is_its_signed_manifest", True)
    except Exception as error:  # noqa: BLE001 - reported.
        report.check("old_release_folder_is_its_signed_manifest", False, str(error))
        return report.finish()
    with tarfile.open(new) as archive:
        new_version = Path(archive.next().name).parts[0].split("-")[1]
    report.data["new_version"] = new_version
    signature = Path(str(new) + ".minisig")
    server = LoopbackServer().start()
    started = []
    try:
        env.update(serve_update(server, PLATFORM, new_version, new, None, old_version, choice))
        server.serve_file("/%s/%s" % (new_version, signature.name), signature.read_bytes())
        env.update(ANGELO_E2E_FILE=str(work / "scene.blend"), ANGELO_E2E_RELEASE_KEY_ID=key_id,
                   ANGELO_E2E_RELEASE_KEY=release_key(keys, key_id))
        log = open(work / "qa" / "app-old.log", "w")
        report.event("starting %s %s" % (old_version, launcher))
        subprocess.Popen([str(launcher), "--enable-event-simulate", "--python", str(DRIVER)], env=env,
                         stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        pids = wait_for(lambda: running(executable), 90)
        started += pids or []
        report.check("old_version_started", pids)
        first = pids[0] if pids else None
        report.check("old_version_quit_for_the_update",
                     wait_for(lambda: first is not None and first not in running(executable), timeout, 2.0))
        driver = work / "qa" / "update-e2e-driver.json"
        cache = json.loads(driver.read_text()).get("cachedir", "") if driver.exists() else ""
        updates = Path(cache) / "updates" / new_version
        report.data["updates_folder"] = str(updates)
        result = wait_for(lambda: (updates / "result.txt").exists() and updates / "result.txt", 600, 2.0)
        if result:
            report.data["installer_result"] = result.read_text()
            if (updates / "install.log").exists():
                report.data["installer_log"] = (updates / "install.log").read_text()
        report.check("installer_reports_installed", result and "status=installed" in result.read_text())
        relaunched = wait_for(lambda: [p for p in running(executable) if p != first], 180, 2.0)
        started += relaunched or []
        report.check("new_version_relaunched_from_the_same_folder", relaunched)
        report.check("installed_folder_is_the_new_version", version_of(root) == new_version, version_of(root))
        try:
            # The person's folder keeps its name (the installer swaps the new release into that path).
            release_manifest.check_contents(root, new_version, trusted)
            report.check("installed_folder_is_exactly_the_new_signed_manifest", True)
        except Exception as error:  # noqa: BLE001 - reported.
            report.check("installed_folder_is_exactly_the_new_signed_manifest", False, str(error))
        state = Path(env["ANGELO_STATE_DIR"]) / "updates.json"
        report.check("new_version_showed_whats_new", wait_for(lambda: state.exists() and json.loads(
            state.read_text()).get("last_seen_version") == new_version, 120, 2.0))
        recent = Path(env["BLENDER_USER_CONFIG"]) / "recent-files.txt"
        report.check("new_version_reopened_the_saved_file", wait_for(
            lambda: recent.exists() and recent.read_text().splitlines()[:1] == [env["ANGELO_E2E_FILE"]], 60, 2.0))
        report.check("new_version_removed_the_update_folder", wait_for(lambda: not updates.exists(), 120, 2.0))
        leftovers = [p.name for p in root.parent.iterdir() if p != root]
        report.check("no_previous_folder_left_beside_the_install", not leftovers, repr(leftovers))
        if driver.exists():
            report.data["driver"] = json.loads(driver.read_text())
            report.check("driver_checks_passed", all(report.data["driver"].get("checks", {}).values()))
        report.data["requests"] = [(r.method, r.path, r.headers.get("range", "")) for r in server.requests]
        report.check("the_signature_was_fetched_with_the_download", any(
            r.path.endswith(signature.name) for r in server.requests))
    finally:
        server.stop()
        for pid in running(executable):
            if pid in started:   # Only what this run started or the update relaunched: never another Angelo.
                try:
                    os.kill(pid, signal.SIGTERM)
                except OSError:
                    pass
    return report.finish()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("newer")
    make.add_argument("--tarball", required=True)
    make.add_argument("--version", required=True)
    make.add_argument("--key-file", required=True)
    make.add_argument("--key-id", required=True)
    make.add_argument("--keys", required=True)
    make.add_argument("--out", required=True)
    update = commands.add_parser("run")
    update.add_argument("--old", required=True)
    update.add_argument("--new", required=True)
    update.add_argument("--key-id", required=True)
    update.add_argument("--keys", required=True)
    update.add_argument("--work", required=True)
    update.add_argument("--timeout", type=int, default=1500)
    update.add_argument("--choice", action="store_true", help="the update is a newer release line: press Update")
    arguments = parser.parse_args(argv)
    if arguments.command == "newer":
        print(newer(arguments.tarball, arguments.version, arguments.key_file, arguments.key_id, arguments.keys,
                    arguments.out))
        return 0
    return 0 if run(arguments.old, arguments.new, arguments.key_id, arguments.keys, arguments.work, arguments.timeout,
                    arguments.choice) else 1


if __name__ == "__main__":
    sys.exit(main())
