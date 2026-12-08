# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A Blender user switching to Angelo brings their settings: the setup card, the menus, failures and undo.

Run outside Blender (``run_native_suites.py --gui --include test_blender_settings_import`` does this)::

  python3 tests/python/angelo_agent/test_blender_settings_import.py --binary /abs/Angelo --out /fresh/dir \\
      [--blender /Applications/Blender.app/Contents/MacOS/Blender]

Every launch gets an isolated home (HOME, CFFIXED_USER_HOME, XDG and TMPDIR inside ``--out``) and, like a real
install, **no BLENDER_USER_* variable**, so Angelo resolves its own folder and finds stock Blender's where a person's
is. ``blender_profile_fixture.py`` first builds that Blender folder with ``--blender`` (stock Blender; default: the
Angelo binary with its own start-up turned off): a non-default preference, a custom keymap item, a user add-on with
preferences and a folder of its own, an extension standing in for Blender's MCP add-on, an asset library, a Quick
Favorites entry, an operator preset, an app template, a startup script, a MatCap, bookmarks, a recent file, a start-up
scene and an early Angelo build's state folder. The host fingerprints that folder (every byte, time and link) before
and after each launch: it never changes.

Phases (``--native-phase``, one window process each):

1. ``card``: the setup card says it brings settings from Blender 5.2 (English, then Arabic, captured); Arabic, the
   light look and the toggle; Continue imports. Then every kind of setting is present, the start-up scene and the
   early state are not, Angelo's agent is enabled with its chat and the welcome, the language and look are the ones
   chosen, and the result notice follows the welcome; Quick Favorites are opened and captured.
2. ``restart``: the same home again. Everything persisted, the startup script ran, the start panel shows.
3. ``none``: no Blender folder. The row explains and cannot be turned on; the menu entry is disabled.
4. ``broken`` and ``broken-restart`` (``settings_import_broken_phases``): an enabled add-on that sets things up and
   then fails to register. The import's notice counts it; it stays enabled, what it set up stays
   usable, and the failed add-ons' card names it with Turn off; startup and the agent are unaffected. The next start
   names it again; a click on Turn off removes it from the preferences and saves them (``angelo_addon_failures``);
   the start after has it off, nothing of it loaded and no card (``broken-turned-off``).
5. ``menu``: an existing Angelo user (saved preferences) imports from File > Defaults: the confirmation card
   (English and Arabic, captured) says where from, what it replaces, what it keeps and the backup; Import; then Undo
   import from the notice puts Angelo's own preferences back exactly and removes what came over.
6. ``upgrade``: an earlier Angelo version's folder (and a Blender one) exist: an update, so no setup card shows; the
   earlier settings come over on their own (Blender's own import, ``preferences.copy_prev``, with Angelo kept enabled) and
   one notice says the update is ready (``version_carry_over_ui``).
7. ``crashing-import``, ``crashing-safe``, ``crashing-restart``, ``crashing-start`` and ``crashing-start-safe``
   (group ``crashing``; doc/angelo/app_identity.rst, "A start that did not finish"): Blender's folder enables an
   add-on that crashes natively as it loads in Angelo (``ANGELO_QA_CRASH_ON_LOAD``). The setup card's import must end
   in that crash; the next launch must open with every third-party add-on off and one notice leading with it; the
   one after must open normally with them still off, and enables it again. The normal start after that must crash
   as it enables add-ons (before any phase runs), and the next launch must lead its notice with it again. Every
   launch of the group runs (and is reported) whatever an earlier one did.

Receipts: ``settings-import.json`` and one ``<phase>.json`` per phase, with the PNGs beside them. No provider,
account, network (``--offline-mode``) or real user folder is used.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import argparse
import crash_dialog
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
EXPECTED_FAILURE = "Broken Tool fails to register (fixture)"
GROUPS = {"switcher": 2, "fresh": 1, "broken": 3, "menu": 1, "upgrade": 1, "crashing": 5}   # Launches per group.
CRASH = {"ANGELO_QA_CRASH_ON_LOAD": "1"}   # The crashing group's add-on crashes in each of its launches.


def fingerprint(root):
    """Every entry under ``root``: path, type, mode, size, times and content (or link target)."""
    found = {}
    for folder, names, files in os.walk(root):
        for name in sorted(names + files):
            path = Path(folder) / name
            info = os.lstat(path)
            key = str(path.relative_to(root))
            if os.path.islink(path):
                found[key] = ["link", os.readlink(path)]
            elif path.is_dir():
                found[key] = ["dir", info.st_mode, info.st_mtime_ns]
            else:
                found[key] = ["file", info.st_mode, info.st_size, info.st_mtime_ns,
                              hashlib.sha256(path.read_bytes()).hexdigest()]
    return found


def run_host():
    sys.path.insert(0, str(HERE))
    sys.path.insert(0, str(ROOT / "scripts/addons_core"))
    sys.path.insert(0, str(ROOT / "scripts/modules"))
    import fake_provider_cli
    import gui_launch
    import native_suite_checks
    from angelo_agent import blender_folders
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--blender", default=os.environ.get("ANGELO_QA_STOCK_BLENDER"),
                        help="stock Blender for the fixture folder (default: --binary, start-up off)")
    parser.add_argument("--groups", default=",".join(GROUPS),
                        help="comma list of phase groups to run (default: all; the receipt fails unless all ran)")
    args = parser.parse_args()
    out = Path(args.out).resolve()
    if out.exists() and any(out.iterdir()):
        raise ValueError("Use a fresh disposable directory")
    out.mkdir(parents=True, exist_ok=True)
    binary = Path(args.binary).resolve(strict=True)
    blender = Path(args.blender).resolve(strict=True) if args.blender else binary
    fake_bin = fake_provider_cli.install(out / "fake-cli-bin")
    report = {"success": False, "phases": [], "binary": str(binary), "fixture_blender": str(blender),
              "provider_starts": 0, "paid_requests": 0}

    def environment(home, extra=None):
        env = {key: value for key, value in os.environ.items()
               if not key.startswith(("BLENDER_", "ANGELO_", "SENSEI_", "TOONLAB_"))}
        for folder in (home / ".config", home / ".cache", home / ".local/share", home / ".local/state",
                       home / "AppData/Roaming", home / "AppData/Local", home.parent / "tmp"):
            folder.mkdir(parents=True, exist_ok=True)
        env.update(HOME=str(home), CFFIXED_USER_HOME=str(home), USERPROFILE=str(home), TMPDIR=str(home.parent / "tmp"),
                   APPDATA=str(home / "AppData/Roaming"), LOCALAPPDATA=str(home / "AppData/Local"),
                   XDG_CONFIG_HOME=str(home / ".config"), XDG_CACHE_HOME=str(home / ".cache"),
                   XDG_DATA_HOME=str(home / ".local/share"), XDG_STATE_HOME=str(home / ".local/state"),
                   ANGELO_DISABLE_KEYCHAIN="1", ANGELO_AGENT_RUNTIME="off", ANGELO_DISABLE_HERO="1",
                   ANGELO_STATE_DIR=str(home.parent / "state"), ANGELO_CONNECTIONS_DIR=str(home.parent / "accounts"),
                   ANGELO_LIBRARY_DIR=str(home.parent / "library"), ANGELO_FAKE_CLI_STATE=str(home.parent / "fake-cli"),
                   PATH=str(fake_bin) + os.pathsep + os.environ.get("PATH", ""))
        # This prepared home is the launch's isolated profile (suite_isolation): marked as one, the launched app keeps
        # it instead of relaunching into a fresh home that holds none of this fixture.
        import provider_isolation
        provider_isolation.prepare(home)
        env = provider_isolation.isolated_environment(env, home, keep_home=True)
        env.update(extra or {})
        return env

    def blender_folder(home, env):
        return blender_folders.version_folder(sys.platform, home, env, "5.2")

    def earlier_angelo_folder(home, env):
        import angelo_identity
        names = angelo_identity.data()["paths"]
        name = names["user_dir_name"] if sys.platform in {"darwin", "win32"} else names["user_dir_name_unix"]
        return blender_folder(home, env).parent.parent / name / "5.1"

    def make_profile(name, variant):
        home = out / name / "home"
        home.mkdir(parents=True)
        env = environment(home)
        folder = blender_folder(home, env)
        folder.mkdir(parents=True)
        env.update(BLENDER_USER_RESOURCES=str(folder), ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_DISABLE_INTRO="1")
        command = [str(blender), "--factory-startup", *gui_launch.window_flags(input_isolation=False),
                   "--window-geometry", "60", "60", "1200", "800", "--python", str(HERE / "blender_profile_fixture.py"), "--", "--variant", variant,
                   "--fixture", str(out / name)]
        with (out / name / "profile.out").open("w") as log:
            subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=180)
        made = json.loads((out / name / "profile.json").read_text())
        if not made["success"]:
            raise AssertionError("The Blender fixture folder was not made: " + str(made.get("error")))
        return home

    def phase(name, home, sandbox, allowed_failure=False, extra=None, crashes=False, keep_going=False):
        """One window launch. ``crashes``: it must end in the native crash, after the phase recorded its steps;
        ``"at start"``: before any phase ran (as Blender enables the add-ons), so with no receipt."""
        env = environment(home, dict(extra or {}, ANGELO_QA_DIR=str(out)))
        folder = blender_folder(home, env)
        before = fingerprint(folder) if folder.exists() else None
        command = [str(binary), "--disable-autoexec", *gui_launch.window_flags(), "--window-geometry", "60", "60",
                   "1440", "900", "--offline-mode", "--python", str(Path(__file__).resolve()),
                   "--", "--native-phase", name, "--fixture-root", str(out), "--sandbox", str(sandbox)]
        output = out / (name + ".out")   # Not *.log: the broken add-on's traceback is expected (checked below).
        with output.open("w") as log:   # On Windows a windowed crash waits on its dialog until it is closed.
            process = subprocess.Popen(command, env=env, stdout=log, stderr=subprocess.STDOUT)
            returncode, dialog = crash_dialog.wait(
                process, 240, record=lambda window: crash_dialog.record(window, out / (name + "-crash-dialog.png")))
        result = subprocess.CompletedProcess(command, returncode)
        text = output.read_text(errors="replace")
        receipt = out / (name + ".json")
        data = json.loads(receipt.read_text()) if receipt.exists() else {"phase": name, "error": "no receipt"}
        findings = [f for f in native_suite_checks.scan_log(text)
                    if not (allowed_failure and f["kind"] == "python_traceback" and EXPECTED_FAILURE in f["line"])]
        host = {"blenders_folder_unchanged": before is None or fingerprint(folder) == before}
        if crashes == "at start":   # Blender enables add-ons before it runs --python: no phase, no receipt.
            host.update(ended_in_a_crash=result.returncode != 0, crashed_before_any_phase=not receipt.exists())
        elif crashes:   # The receipt holds the steps up to the click; the process never reached its own end.
            host.update(ended_in_a_crash=result.returncode != 0 and not data.get("finished"),
                        reached_the_crashing_step=bool(data.get("checks")) and all(data["checks"].values()))
        else:
            host.update(exit_code_zero=result.returncode == 0, no_unexpected_failures_in_output=not findings)
            host["phase_passed"] = bool(data.get("success"))
        data.update(exit_code=result.returncode, findings=findings, host=host, crash_dialog=dialog)
        data["success"] = all(host.values())
        report["phases"].append(data)
        if not data["success"] and not keep_going:
            raise AssertionError("Phase failed: %s %s %s" % (name, json.dumps(host), data.get("error")))

    def upgrade():
        home = make_profile("upgrade", "full")
        env = environment(home)
        earlier = earlier_angelo_folder(home, env)
        earlier.parent.mkdir(parents=True, exist_ok=True)
        blender_folder(home, env).rename(earlier)   # Made by the same fixture, as an Angelo 5.1 install saved it.
        made = json.loads((out / "upgrade/profile.json").read_text())
        (out / "upgrade/profile.json").write_text(json.dumps(dict(made, root=str(earlier))))
        blender_folder(home, env).mkdir(parents=True)   # A Blender folder too: the earlier Angelo still wins.
        (blender_folder(home, env) / "config").mkdir()
        (blender_folder(home, env) / "config/bookmarks.txt").write_text("[Bookmarks]\n")
        phase("upgrade", home, "upgrade")

    groups = set(args.groups.split(","))
    try:
        if "switcher" in groups:
            home = make_profile("switcher", "full")
            phase("card", home, "switcher")
            phase("restart", home, "switcher")
        if "fresh" in groups:
            home = out / "fresh" / "home"
            home.mkdir(parents=True)
            phase("none", home, "fresh")
        if "broken" in groups:
            home = make_profile("broken", "broken")
            phase("broken", home, "broken", allowed_failure=True)
            phase("broken-restart", home, "broken", allowed_failure=True)
            phase("broken-turned-off", home, "broken")
        if "menu" in groups:
            home = make_profile("menu", "full")
            phase("menu", home, "menu")
        if "upgrade" in groups:
            upgrade()
        if "crashing" in groups:
            home = make_profile("crashing", "crashing")
            for name, crashes in (("crashing-import", True), ("crashing-safe", False), ("crashing-restart", False),
                                  ("crashing-start", "at start"), ("crashing-start-safe", False)):
                phase(name, home, "crashing", extra=CRASH, crashes=crashes, keep_going=True)
            # The import's native crash left Blender's crash log, as a person's would. It is this group's evidence,
            # kept beside the receipts under a name the suite runner does not read as a crash of this run
            # (native_suite_checks.find_crash_logs reads every *.crash.txt in the suite's folder).
            logs = sorted((out / "crashing").rglob("*.crash.txt"))
            # What the crash left, whatever its name (a record written elsewhere, a .partial side file), and how the
            # crashed launch's output ended: a missing log then says where it went or that nothing was written.
            report["crashing_evidence"] = {
                "crash_named_files": sorted(str(path.relative_to(out)) for path in (out / "crashing").rglob("*")
                                            if "crash" in path.name.lower() and path.is_file())[:40],
                "import_output_tail": ((out / "crashing-import.out").read_text(errors="replace").splitlines()[-12:]
                                       if (out / "crashing-import.out").is_file() else None)}
            kept = []
            for log in logs:
                target = out / ("crashing-" + log.name.replace(".crash.txt", ".crash-log.txt"))
                log.rename(target)
                kept.append(target.name)
            report["crashing_logs_kept"] = kept
            imported = next(item for item in report["phases"] if item.get("phase") == "crashing-import")
            imported["host"]["left_a_native_crash_log"] = bool(kept)
            imported["success"] = all(imported["host"].values())
        expected = sum(GROUPS.get(group, 0) for group in groups)   # The launches of the groups chosen (--groups).
        report["success"] = len(report["phases"]) == expected and all(item["success"] for item in report["phases"])
    finally:
        (out / "settings-import.json").write_text(json.dumps(report, indent=2, default=str))
        print(json.dumps({"success": report["success"], "phases": [(p["phase"], p["success"]) for p in report["phases"]]}))
    if report["success"]:
        print("ANGELO_SETTINGS_IMPORT_OK", flush=True)
    else:
        raise SystemExit(1)


if "--native-phase" not in sys.argv:
    if __name__ == "__main__":
        run_host()
    raise SystemExit

sys.path.insert(0, str(HERE))
import settings_import_phases  # noqa: E402  (the in-app half: Blender only)
import settings_import_broken_phases  # noqa: E402,F401  (adds the broken group's phases)
import settings_import_crash_phases  # noqa: E402,F401  (adds the crashing group's phases)

settings_import_phases.start()
