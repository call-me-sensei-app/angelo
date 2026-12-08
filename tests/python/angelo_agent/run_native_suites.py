# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Run the native Blender suites against a compiled Angelo binary (stdlib only).

From the repository root, with host Python 3.9 or newer::

    python3 tests/python/angelo_agent/run_native_suites.py --binary /abs/path/to/Angelo
    python3 tests/python/angelo_agent/run_native_suites.py --gui --jobs 2 --include '*sculpt*'
    python3 tests/python/angelo_agent/run_native_suites.py --list

``native_suite_manifest.py`` classifies every suite. BACKGROUND suites run by
default; ``--gui`` adds the window suites. LIVE suites (real providers) run
only with ``--allow-live`` and an exact ``--include`` of their name, and still
need their own opt-in variables from the caller's environment. A suite whose
code depends on other platforms (the manifest's ``platforms``) is skipped with
its reason.

Every suite gets fresh directories for HOME (and Windows' USERPROFILE, APPDATA
and LOCALAPPDATA), CODEX_HOME and CLAUDE_CONFIG_DIR inside it, marked as a
test's isolated profile (``provider_isolation``: the suite's own first import,
``suite_isolation``, accepts it and isolates a suite started any other way),
TMPDIR/TMP/TEMP (Blender's recovery and crash files),
Blender's user resources, Angelo state/accounts/library and its QA receipts,
and inherits only a small allowlist of the caller's environment, so neither
real profiles nor provider keys reach it. The suites of every run share one
Python bytecode folder, ``PYTHONPYCACHEPREFIX`` = ``<output>/angelo-native-pycache``
(``PYCACHE_FOLDER``): the app never writes bytecode inside itself, and each
fresh HOME would otherwise start every suite with nothing compiled, as a
person's first launch does. ``ANGELO_DISABLE_KEYCHAIN=1``
keeps the app memory-only in every suite, so none reads an OS key store or
waits on its prompt (only the opt-in LIVE Keychain suite calls the macOS
Keychain itself, prompt-free). ``ANGELO_AGENT_RUNTIME=off`` keeps an app that
bundles its agent runtime on the stand-in CLIs. A LIVE suite that bills a real
provider declares ``ANGELO_TEST_REAL_PROVIDERS`` (``eval-profile:<path>``, the
dedicated evaluation-account profile; never ~/.codex or ~/.claude, refused when invalid):
it keeps the caller's home folders (the login Keychain), its runtime's profile
is that one and the other's an empty folder, and it runs the bundled runtime
or the caller's ``ANGELO_AGENT_RUNTIME``. The Keychain suite keeps the caller's
home folders only; every other LIVE suite is isolated like the rest.
A timed-out suite's process group is terminated on macOS/Linux; Windows attempts
``taskkill /T``. A worker that starts its own session is outside the Unix group.
Such suites need a separately reviewed owner-marker supervisor and live cleanup
handshake for a whole-workload bound; the validated QA marker is forwarded here. A suite fails on a
nonzero exit, a signal, a timeout, a missing/stale/failed receipt, a missing
completion marker, or native assertion, allocator, crash or Python traceback
output in any of its logs, or (a window suite in a run that names a language:
``--language ID`` for every window suite, or the variant's own) a capture drawn in
another language than the run's or its file name's (``qa_capture_looks``).
On macOS, the crash reports written during a suite
for the processes it launched move into its ``crash-reports`` folder and are
summarised at the end of its log (``crash_reports``): none counts against
macOS's 25-report limit, which deliberate crashes once filled. ``summary.json``
and ``summary.txt`` are written to the run directory; the exit status is
nonzero when any selected suite fails.
While another run holds the machine's benchmark lock, the runner refuses to
start (``scripts/angelo/load_guard.py``); ``--list`` still works. On a machine
that keeps a queue for that lock, run it in a slot of your own (``slot_run.zsh``);
the refusal gives the exact command. Once another run takes the lock part-way,
no further suite starts ("refused"; exit 75 unless a suite that ran failed).
"""

import argparse
import datetime
from fnmatch import fnmatchcase
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(1, str(ROOT / "scripts/addons_core"))
sys.path.append(str(ROOT / "scripts/angelo"))   # load_guard; appended, so it shadows nothing.
import cli_stubs
import crash_reports
import gui_launch
import load_guard
import native_addon_guard as addon_guard
import eval_addon_source as addon_source  # Which add-on the suites import: the checkout's or the app's own.
import native_suite_harness
import native_suite_inputs as suite_inputs
import native_suite_manifest as manifest
import native_suite_paths
from native_suite_process import (_kill, _running, _session_options, _wait, evidence,  # noqa: F401 (re-exported)
                                   kill_running, run_all, run_plan)
from native_suite_summary import exit_status, human_summary, summarize  # summary.json and summary.txt
import provider_isolation as isolation
import qa_machine
import qa_capture_looks
import qa_stale_frames
import qa_waits
from angelo_agent import product_env  # Standard library only; imports no Blender module.

# The only caller variables a suite inherits. Everything else, including
# provider keys and profile overrides such as CODEX_HOME, is dropped. The
# Windows names (os.environ spells them in upper case there) locate the system,
# installed programs and processor, never a user profile: Windows processes
# need SYSTEMROOT and WINDIR, shells COMSPEC and PATHEXT.
NO_OPENGL = "ANGELO_QA_NO_OPENGL"   # set (non-empty) where the machine has no working OpenGL: needs_opengl suites skip
# Set (non-empty) where the machine has a Cycles GPU device (the T4 kit): passed to every suite, whose GPU checks
# that cannot run there fail instead of passing as "not run" (test_native_gpu_expected).
EXPECT_CYCLES_GPU = "ANGELO_QA_EXPECT_CYCLES_GPU"
INHERITED_ENV = ("PATH", "LANG", "LANGUAGE", "LC_ALL", "LC_CTYPE", "TERM", "USER", "LOGNAME", "SHELL",
                 "DISPLAY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS",
                 "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "PATHEXT", "OS", "USERNAME",
                 "PROGRAMDATA", "ALLUSERSPROFILE", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432",
                 "COMMONPROGRAMFILES", "COMMONPROGRAMFILES(X86)", "COMMONPROGRAMW6432",
                 "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "PROCESSOR_ARCHITEW6432", "PROCESSOR_IDENTIFIER")
# Rollout switches every suite takes from the caller (non-secret, product_env spellings): a suite that declares
# variants (``native_suite_manifest.Variant``) sets its own for each run instead, so the caller cannot pin one.
SWITCH_ENV = ("ANGELO_WORKER_CHAT_HOST",)
# ``--late-order``: every suite runs as after a script region (script_confinement_blender.late_order_for_qa): a writer
# whose folder was never named for Angelo's own writes is refused where a suite uses it. Opt-in: suites' stand-in chat
# workspaces (a plain folder, never one the app uses) are refused there too (doc/angelo/script_confinement.rst).
LATE_ORDER_ENV = "ANGELO_QA_LATE_ORDER"
# A LIVE suite that declares one of these opt-ins keeps the caller's home folders: the login Keychain (its sign-in
# items are keyed to the pinned CODEX_HOME/CLAUDE_CONFIG_DIR, never the person's own ~/.codex or ~/.claude).
HOME_OPT_INS = (isolation.OPT_IN, isolation.KEYCHAIN_OPT_IN)
LIVE_PROFILE_ENV = ("HOME", "CFFIXED_USER_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME",
                    "USERPROFILE", "APPDATA", "LOCALAPPDATA", "HOMEDRIVE", "HOMEPATH")
# Below the output root, beside the run directories: the bytecode stays warm across runs, as it did when the
# app still wrote it into the build (doc/angelo/releasing.rst, "Nothing is written inside the app").
PYCACHE_FOLDER = "angelo-native-pycache"


def default_output_root():
    # Host drivers with output_root (the external CLI and saved-project continuity fixtures) only accept
    # fixtures under the short temp root: /private/tmp on macOS, the temp folder elsewhere.
    return native_suite_paths.short_temp_root()


def required_output_root(suite):
    """The folder a suite's run directory must be inside, resolved for this platform, or None."""
    if suite.output_root == manifest.SHORT_TEMP_ROOT:
        return native_suite_paths.short_temp_root()
    return Path(suite.output_root) if suite.output_root else None


def select_suites(suites, *, gui=False, includes=(), excludes=(), allow_live=False, platform=None, no_opengl=False):
    """Split the manifest into ``(selected, skipped)``; skipped items carry a reason."""
    platform = sys.platform if platform is None else platform
    selected, skipped = [], []
    for suite in suites:
        names = (suite.name, suite.script, suite.script[:-3])   # A variant run answers to its suite's name too.
        exact = any(pattern in names for pattern in includes)
        if includes and not any(fnmatchcase(name, pattern) for name in names for pattern in includes):
            skipped.append((suite, "not included"))
        elif any(fnmatchcase(name, pattern) for name in names for pattern in excludes):
            skipped.append((suite, "excluded"))
        elif not suite.runs_on(platform):
            skipped.append((suite, "not applicable on %s (runs on %s): %s"
                            % (platform, ", ".join(suite.platforms), suite.platform_reason)))
        elif suite.needs_opengl and no_opengl:
            skipped.append((suite, "needs a working OpenGL driver; this machine has none (ANGELO_QA_NO_OPENGL)"))
        elif suite.kind == manifest.LIVE and not (allow_live and exact):
            skipped.append((suite, "LIVE: needs --allow-live and an exact --include of its name"))
        elif suite.kind == manifest.GUI and not gui:
            skipped.append((suite, "GUI class not selected (pass --gui)"))
        else:
            selected.append(suite)
    return selected, skipped


def uses_window(suite, gui):
    return suite.needs_window or (gui and suite.gui_superset)


# A suite's profile (HOME, TMP) folders: ``<run>/p/<8 hex of its name>``, beside the suites' own folders, so its
# depth never grows with its name (``native_suite_paths.ANGELO_DATA_DEPTH``: a long name put a worker's journal past
# Windows' MAX_PATH).
PROFILE_FOLDER = "p"


def profile_folder(run_dir, suite):
    return Path(run_dir) / PROFILE_FOLDER / hashlib.sha256(suite.name.encode("utf-8")).hexdigest()[:8]


def isolated_paths(directory, state_in_qa=False, profile=None):
    """Fresh locations for one suite; ``state_in_qa`` nests state, accounts and user resources in QA; ``profile``
    holds HOME and TMP (``profile_folder``; ``directory`` itself when None)."""
    qa = directory / "qa"
    base = qa if state_in_qa else directory
    user = base / "blender-user"
    profile = directory if profile is None else profile
    return {"qa": qa, "home": profile / "home", "tmp": profile / "tmp",
            "user": user, "config": user / "config", "scripts": user / "scripts",
            "datafiles": user / "datafiles", "extensions": user / "extensions",
            "state": base / "state", "connections": base / "connections",
            "library": base / "library"}


def build_environment(suite, directory, binary, base_env, log_path, report_path=None, pycache=None, profile=None):
    """The complete child environment; every writable location is inside ``directory`` or its ``profile``
    (``profile_folder``), except the run's shared bytecode folder ``pycache`` (``PYCACHE_FOLDER``)."""
    paths = isolated_paths(directory, suite.state_in_qa, profile)
    for name, path in paths.items():
        path.mkdir(mode=0o700 if name == "connections" else 0o777, parents=True, exist_ok=True)
    home = paths["home"]
    # Windows' profile folders, inside the private home like HOME itself.
    roaming, local = home / "AppData/Roaming", home / "AppData/Local"
    for path in (roaming, local):
        path.mkdir(parents=True, exist_ok=True)
    env = {key: base_env[key] for key in INHERITED_ENV if key in base_env}
    if suite.host_launcher:
        token = base_env.get(load_guard.TOKEN_ENV)
        if token and token == load_guard.lock_owner(load_guard.lock_path(base_env)):
            env[load_guard.TOKEN_ENV] = token
            if base_env.get(load_guard.LOCK_ENV):
                env[load_guard.LOCK_ENV] = base_env[load_guard.LOCK_ENV]
    # A supervised QA slot must retain ownership across the native child's and
    # worker's separate sessions. No credentials or routing environment are widened.
    owner = base_env.get("ANGELO_QA_PROCESS_OWNER", "")
    if isinstance(owner, str) and len(owner) == 32 and all(char in "0123456789abcdef" for char in owner):
        env["ANGELO_QA_PROCESS_OWNER"] = owner
    env.update(
        # Cocoa takes the home folder from CFFIXED_USER_HOME, not HOME: without it a window suite shares the
        # developer's macOS app state, and one crashed suite makes every later launch wait on a modal
        # "reopen windows?" prompt (crash history) until someone dismisses it.
        HOME=str(home), CFFIXED_USER_HOME=str(home), TMPDIR=str(paths["tmp"]), TMP=str(paths["tmp"]),
        TEMP=str(paths["tmp"]), USERPROFILE=str(home), APPDATA=str(roaming), LOCALAPPDATA=str(local),
        XDG_CONFIG_HOME=str(home / ".config"), XDG_CACHE_HOME=str(home / ".cache"),
        XDG_DATA_HOME=str(home / ".local/share"), XDG_STATE_HOME=str(home / ".local/state"),
        BLENDER_USER_RESOURCES=str(paths["user"]), BLENDER_USER_CONFIG=str(paths["config"]),
        BLENDER_USER_SCRIPTS=str(paths["scripts"]), BLENDER_USER_DATAFILES=str(paths["datafiles"]),
        BLENDER_USER_EXTENSIONS=str(paths["extensions"]),
        ANGELO_QA_DIR=str(paths["qa"]), ANGELO_QA_LOG=str(log_path), ANGELO_RUNTIME_QA_DIR=str(paths["qa"]),
        ANGELO_STATE_DIR=str(paths["state"]), ANGELO_CONNECTIONS_DIR=str(paths["connections"]),
        ANGELO_LIBRARY_DIR=str(paths["library"]), ANGELO_EXPECTED_BINARY=str(binary),
        # The app must never read, write or wait on an OS key store in a suite.
        ANGELO_DISABLE_KEYCHAIN="1",
        # A tool whose scene change report drifts from the one schema fails here, never in a person's chat
        # (chat_changes.report_problems). LIVE suites run as shipped (below).
        ANGELO_STRICT_CHANGE_REPORTS="1",
        # The first-launch cards and welcome would cover every fresh-state window; the suites that prove them
        # (``first_launch``) start without this, so they see the real first frames.
        ANGELO_DISABLE_INTRO="1",
        # So would the not-connected showcase over the 3D view (connect_hero); test_blender_connect_hero turns it on.
        ANGELO_DISABLE_HERO="1",
        # The stand-in CLIs on PATH play Codex: an app that bundles its agent runtime would otherwise run the real
        # one (agent_runtime.py), which reaches the real service. LIVE suites use what ships (below).
        ANGELO_AGENT_RUNTIME="off",
        # Every conversation save reads its journal back and must reproduce the saved state (sessions.py); a
        # row changed in place that no save was told about fails the suite. LIVE suites run as shipped (below).
        ANGELO_JOURNAL_VERIFY="1",
        # And a row changed in place without a touch fails it (session_writer.CHECK_TOUCHES): a pump's owed save
        # writes only rows new or touched. LIVE suites run as shipped (below).
        ANGELO_JOURNAL_TOUCHES="1")
    # Both runtimes' profiles inside the private home, and the home marked as a test's isolated profile, so the
    # suite's own entry (suite_isolation) accepts this environment instead of relaunching.
    env.update({isolation.MARKER: str(home), "CODEX_HOME": str(home / ".codex"),
                "CLAUDE_CONFIG_DIR": str(home / ".claude")})
    isolation.prepare(home)
    if pycache is not None:
        env["PYTHONPYCACHEPREFIX"] = str(pycache)
    if not suite.default_chat:
        env["ANGELO_DISABLE_DEFAULT_CHAT"] = "1"
    if suite.first_launch:
        del env["ANGELO_DISABLE_INTRO"]
    if suite.report is not None and suite.report.env:
        env[suite.report.env] = str(report_path)
    env.update({key: base_env[key] for key in suite.options_env if key in base_env})
    env.update({key: base_env[key] for key in (*SWITCH_ENV, LATE_ORDER_ENV, addon_source.ENV) if key in base_env})
    if base_env.get(EXPECT_CYCLES_GPU):
        env[EXPECT_CYCLES_GPU] = "1"
    if suite.variant is not None:
        env.update(dict(suite.variant.env))
    if suite.kind != manifest.LIVE and os.name != "nt":
        # Every provider CLI Angelo can discover is ABSENT first on PATH from the start (cli_stubs): the add-on's
        # start-up discovery runs before a suite's own stub folder, and must never reach the machine's install.
        # A LIVE suite runs the person's real CLIs, as shipped.
        # The launched app's own registry counts too (cli_stubs.runner_folder); a caller with no PATH keeps the
        # system's default search after it, as a process without PATH has.
        imports = base_env.get(addon_source.ENV, addon_source.CHECKOUT)
        absent = cli_stubs.runner_folder(home.parent, binary, require_bundle=imports == addon_source.APP)
        env["PATH"] = os.pathsep.join((str(absent), env["PATH"])) if env.get("PATH") else \
            str(absent) if "PATH" in env else os.pathsep.join((str(absent), os.defpath))
        env[cli_stubs.ENV] = str(absent)   # Kept by a suite that builds a child's environment (cli_stubs.child_folder).
    if suite.kind == manifest.LIVE:
        env.pop("ANGELO_JOURNAL_VERIFY")
        env.pop("ANGELO_JOURNAL_TOUCHES")
        env.pop("ANGELO_STRICT_CHANGE_REPORTS")   # As shipped: a drifting report reads normalized there.
        if any(key in suite.live_env and caller_value(base_env, key) for key in HOME_OPT_INS):
            for key in LIVE_PROFILE_ENV:
                env.pop(key, None)
                if key in base_env:
                    env[key] = base_env[key]
        env.update({key: value for key in suite.live_env if (value := caller_value(base_env, key)) is not None})
        profile = real_provider_profile(suite, base_env)
        if profile is not None:
            family, path = profile
            env.update(isolation.real_provider_environment(env, family, path, home))
            # The bundled agent runtime, or the caller's ANGELO_AGENT_RUNTIME (that spelling only: the variable is
            # newer than the rename) for a build that bundles none.
            env.pop("ANGELO_AGENT_RUNTIME", None)
            if (runtime := base_env.get("ANGELO_AGENT_RUNTIME")) is not None:
                env["ANGELO_AGENT_RUNTIME"] = runtime
    return env


def real_provider_profile(suite, base_env):
    """``(family, path)`` of the caller's evaluation-account opt-in for a LIVE suite that declares it, else None; raises
    ``isolation.Refusal`` for an invalid one (``plan_suite`` turns it into a precondition)."""
    if suite.kind != manifest.LIVE or isolation.OPT_IN not in suite.live_env:
        return None
    return isolation.opt_in_profile(base_env)


def caller_value(base_env, key):
    """A LIVE opt-in value from the caller. A deprecated spelling of an ``ANGELO_`` name
    counts (product_env); the suite always receives it under its ``ANGELO_`` name."""
    if key == isolation.OPT_IN:   # Exactly this name: no deprecated spelling opts a suite in to real providers.
        return base_env.get(key)
    if key.startswith(product_env.PREFIX):
        return product_env.get(key[len(product_env.PREFIX):], base_env)
    return base_env.get(key)


def build_command(suite, binary, window, qa_dir, first=None, looks=None):
    """The suite's command line. ``first``: one line of Python a window suite's process runs before its script (the
    stale-frame watch's start); placed here, where the window flags are, never spliced into a finished command.
    ``looks``: a second such line, its own argument after it (a language run's capture recorder,
    ``qa_capture_looks``)."""
    script = HERE / suite.script
    if suite.host_launcher:
        values = {"binary": str(binary), "qa": str(qa_dir)}
        # A templated argument is a path ("{qa}/fixture"): written in the platform's own form.
        return [sys.executable, str(script)] + [str(Path(arg.format(**values))) if "{" in arg else arg
                                                for arg in suite.host_args]
    command = [str(binary), "--factory-startup"] + ([] if suite.autoexec_preference else ["--disable-autoexec"])
    command += ["--python-exit-code", "1"]
    if not window:
        command.append("--background")
        # C's harness scope exists only with the flag (native_suite_harness); a suite that asserts or calls
        # Window.event_simulate (event_simulate=True) needs it as well. Never through extra_args.
        if suite.harness or suite.event_simulate:
            command.append(native_suite_harness.FLAG)
    else:
        # Behind other applications, never focused, and deaf to real input under event simulation (gui_launch).
        # A variant's window size (native_suite_manifest.Variant.window) goes with the shared flags, never alone.
        size = suite.variant.window if suite.variant is not None else None
        command += gui_launch.window_flags(
            input_isolation=suite.event_simulate or bool(suite.harness) or not suite.real_input) + (
            ["--window-geometry", "0", "0", str(size[0]), str(size[1])] if size else [])
    lines = [line for line in (first, looks) if line] if window else []
    return (command + list(suite.extra_args) + [part for line in lines for part in ("--python-expr", line)]
            + ["--python", str(script)])


def plan_suite(suite, run_dir, binary, base_env, gui=False, timeout_scale=1.0, machine_factor=1.0, platform=None):
    directory, profile = run_dir / suite.name, profile_folder(run_dir, suite)
    directory.mkdir(parents=True)
    window = uses_window(suite, gui)
    log_path = directory / "suite.log"
    qa_dir = isolated_paths(directory)["qa"]
    report_path = qa_dir / suite.report.path if suite.report else None
    preconditions = []
    undeclared = native_suite_harness.refusal(suite)
    if undeclared:
        preconditions.append(undeclared)
    try:
        real_provider_profile(suite, base_env)
    except isolation.Refusal as error:
        preconditions.append(str(error))
        base_env = {key: value for key, value in base_env.items() if key != isolation.OPT_IN}
    env = build_environment(suite, directory, binary, base_env, log_path, report_path,
                            pycache=Path(run_dir).parent / PYCACHE_FOLDER, profile=profile)
    env.update({qa_waits.SCALE_ENV: repr(float(timeout_scale)), qa_waits.FACTOR_ENV: repr(float(machine_factor))})
    runtime = native_suite_paths.suite_cli_runtime(env, directory, platform)   # A person's short socket path.
    env.update({"ANGELO_CLI_RUNTIME_DIR": str(runtime)} if runtime else {})
    # The caller's stale-frame watch (qa_stale_frames), an audit run: started in a window suite's process before
    # its script. Never in a windowless one: it reads the pictures the GPU drew.
    watch = base_env.get(qa_stale_frames.ENV, "")
    watched = isinstance(watch, str) and qa_stale_frames.valid(watch) and window and not suite.host_launcher
    # A language run's pictures must be drawn in its language (qa_capture_looks): the variant's own, else the
    # caller's (--language), which the recorder turns on first; recorded per capture, judged in ``evidence``.
    own = qa_capture_looks.variant_language(suite.variant) if window and not suite.host_launcher else ""
    asked = qa_capture_looks.normalize(base_env.get(qa_capture_looks.CALLER_ENV, "")) \
        if window and not suite.host_launcher and not own else ""
    language = own or asked
    looks = qa_capture_looks.start_line(HERE, apply=base_env.get(qa_capture_looks.CALLER_ENV, "") if asked else "")
    command = build_command(suite, binary, window, qa_dir, first=qa_stale_frames.start_line(HERE) if watched else None,
                            looks=looks if language else None)
    if watched:
        env[qa_stale_frames.ENV] = watch
    if language:
        env[qa_capture_looks.ENV] = language
    missing = [key for key in suite.live_env if caller_value(base_env, key) is None]
    if missing:
        preconditions.append("missing opt-in variables: " + ", ".join(missing))
    too_deep = native_suite_paths.windows_depth_refusal(env.get("LOCALAPPDATA"), platform)   # Before it starts.
    if too_deep:
        preconditions.append(too_deep)
    required = required_output_root(suite)
    if required and not Path(directory).resolve().is_relative_to(required.resolve()):
        preconditions.append("needs --output under %s" % required)
    return {"suite": suite, "directory": directory, "profile": profile, "window": window, "log": log_path, "qa": qa_dir,
            "expect_language": language,
            "report": report_path, "env": env, "command": command, "runtime": runtime,
            "timeout": (suite.timeout + suite.kernel_load_cap) * timeout_scale * max(1.0, float(machine_factor)),
            "preconditions": preconditions}   # Calibrated on the reference Mac, as every absolute limit is (qa_waits).


def binary_info(binary):
    digest = hashlib.sha256()
    with open(binary, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    stat = binary.stat()
    return {"path": str(binary), "sha256": digest.hexdigest(), "bytes": stat.st_size,
            "modified": datetime.datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds")}


def source_revision():
    """This tree's own HEAD, or None: a snapshot inside another checkout has no revision of its own, and that
    checkout's HEAD was once written here in its place (own_checkout)."""
    import own_checkout
    return own_checkout.revision(ROOT)


def list_suites(suites):
    for suite in manifest.expand(suites):
        flags = [flag for flag, on in (("event-simulate", suite.event_simulate), ("real-input", suite.real_input),
                                       ("default-chat", suite.default_chat), ("first-launch", suite.first_launch),
                                       ("serial", suite.serial), ("gui-superset", suite.gui_superset),
                                       ("host-driver", suite.host_launcher), ("state-in-qa", suite.state_in_qa),
                                       ("only " + "/".join(suite.platforms), bool(suite.platforms)))
                 if on]
        suffix = " [" + ", ".join(flags) + "]" if flags else ""
        print("%-10s %-42s %s%s" % (suite.kind, suite.name, suite.purpose, suffix))
    for script, reason in sorted(manifest.EXCLUDED.items()):
        print("%-10s %-42s %s" % ("EXCLUDED", script[:-3], reason))


def parse_args(argv):
    parser = argparse.ArgumentParser(
        description="Run Angelo's native Blender suites with isolated state.",
        epilog="On a machine that keeps a queue for its benchmark lock (/tmp/angelo-billed.order), run suites in a "
               "slot of your own (slot_run.zsh); while another run holds the lock this runner exits 75 with the "
               "exact slot command. See scripts/angelo/load_guard.py.")
    parser.add_argument("--binary", default=product_env.get("BINARY"),
                        help="compiled Angelo executable (default: $ANGELO_BINARY or a deprecated spelling)")
    parser.add_argument("--gui", action="store_true", help="also run GUI suites (opens windows)")
    parser.add_argument("--allow-live", action="store_true",
                        help="permit LIVE suites named exactly by --include (real providers; may bill)")
    parser.add_argument("--include", action="append", default=[], metavar="GLOB", help="only matching suites")
    parser.add_argument("--exclude", action="append", default=[], metavar="GLOB", help="skip matching suites")
    parser.add_argument("--jobs", type=int, default=1, help="suites run concurrently (default 1)")
    parser.add_argument("--timeout-scale", type=float, default=1.0, help="multiply every suite timeout")
    parser.add_argument("--language", default=None, metavar="ID",
                        help="run every window suite in this interface language (an app id such as de, ar, zh_HANS) "
                             "and fail a capture drawn in another (qa_capture_looks; also %s)"
                             % qa_capture_looks.CALLER_ENV)
    parser.add_argument("--machine-factor", default="auto", help="auto (measure, qa_machine.py), off, or a number")
    parser.add_argument("--output", type=Path, default=None,
                        help="parent directory for a new run directory (default /private/tmp on macOS, else temp)")
    parser.add_argument("--list", action="store_true", help="print the manifest classification and exit")
    parser.add_argument("--late-order", action="store_true", help="every suite runs as after a script region (a fixed "
                        "folder missing from the registry turns red where a suite writes it)")
    parser.add_argument(addon_guard.OVERRIDE, action="store_true",
                        help="run although the app's bundled add-on is not this checkout's (native_addon_guard)")
    args = parser.parse_args(argv)
    if args.timeout_scale <= 0:
        parser.error("--timeout-scale must be positive")
    return args


def main(argv=None, suites=manifest.SUITES, base_env=None, launch=subprocess.Popen, addon_check=addon_guard.check,
         watch=None):
    """``watch``: asked before each suite (default: a ``load_guard.Watch`` of this process's environment)."""
    watch = watch or load_guard.Watch("the rest of this native suite run")   # The owner the entry's guard saw.
    args = parse_args(argv)
    if args.list:
        list_suites(suites)
        return 0
    asked = args.language if args.language is not None else \
        (os.environ if base_env is None else base_env).get(qa_capture_looks.CALLER_ENV)
    if asked and not qa_capture_looks.normalize(asked):   # Refused before anything starts or is written.
        print("Unknown interface language %r: one of %s" % (asked, ", ".join(sorted(qa_capture_looks.known()))),
              file=sys.stderr)
        return 2
    if not args.binary:
        print("Pass --binary or set ANGELO_BINARY to the compiled Angelo executable.", file=sys.stderr)
        return 2
    binary = Path(args.binary).expanduser()
    if not binary.is_absolute() or not binary.is_file() or not os.access(binary, os.X_OK):
        print("Not an absolute path to an executable: %s" % args.binary, file=sys.stderr)
        return 2
    binary = binary.resolve()
    bundled = addon_check(binary, ROOT)   # The app runs its own add-on: it must be this checkout's.
    if fetch_first := addon_guard.pointer_refusal(bundled):   # Suites import the checkout's modules: no override.
        print(fetch_first, file=sys.stderr, end="")
        return 2
    # The suites' add-on (suite_isolation): the checkout's, unless the caller names the app's own (eval_addon_source).
    imports = (os.environ if base_env is None else base_env).get(addon_source.ENV, addon_source.CHECKOUT)
    if imports not in (addon_source.CHECKOUT, addon_source.APP):
        print("Unknown %s=%s (app or checkout)." % (addon_source.ENV, imports), file=sys.stderr)
        return 2
    if not bundled["matches"]:
        if not args.allow_addon_mismatch:
            print(addon_guard.refusal(bundled, addon_guard.SUITES_OVERRIDE), file=sys.stderr, end="")
            return 2
        print(addon_guard.warning(bundled, imports), end="", flush=True)
    selected, skipped = select_suites(manifest.expand(suites), gui=args.gui, includes=args.include,
                                      excludes=args.exclude,
                                      allow_live=args.allow_live, platform=sys.platform,
                                      no_opengl=bool((os.environ if base_env is None else base_env).get(NO_OPENGL)))
    if not selected:
        print("No suites selected; check --include/--exclude/--gui (see --list).", file=sys.stderr)
        return 2
    output_root = (args.output or default_output_root()).expanduser().resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix="angelo-native-suites-", dir=str(output_root)))
    base_env = dict(os.environ) if base_env is None else base_env
    base_env = dict(base_env, **{addon_source.ENV: imports}, **({LATE_ORDER_ENV: "1"} if args.late_order else {}))
    if args.language is not None:
        base_env[qa_capture_looks.CALLER_ENV] = args.language
    # Machine inputs (an engine editor, pinned held-out models): resolved once, or the suite is a counted skip.
    # A resolver may ask the app under test itself (its GPU renderer): it is named to them, never to the suites.
    # An input that FAILED (its probe broke) makes its suites errors of this run, with the reason: never skips.
    failed_inputs = {}
    input_values, unavailable = suite_inputs.resolve(
        selected, dict(base_env, **{suite_inputs.BINARY_ENV: str(binary)}), output_root, failed=failed_inputs)
    skipped = skipped + [(suite, unavailable[suite.name]) for suite in selected if suite.name in unavailable]
    selected = [suite for suite in selected if suite.name not in unavailable]
    started = time.time()
    started_at = datetime.datetime.fromtimestamp(started).isoformat(timespec="seconds")
    settings = {"binary": binary_info(binary), "source_root": str(ROOT), "source_revision": source_revision(),
                "platform": sys.platform, "output": str(run_dir), "started_at": started_at,
                "jobs": max(1, args.jobs), "gui": args.gui, "allow_live": args.allow_live,
                "includes": args.include, "excludes": args.exclude, "timeout_scale": args.timeout_scale,
                "late_order": base_env.get(LATE_ORDER_ENV) == "1",
                "bundled_addon": dict(bundled, imports=imports), "machine_factor": qa_machine.resolve(args.machine_factor, binary)}
    factor = settings["machine_factor"]["factor"]
    plans = [plan_suite(suite, run_dir, binary, dict(base_env, **input_values.get(suite.name, {})), args.gui,
                        args.timeout_scale, factor) for suite in selected]
    for plan in plans:
        if plan["suite"].name in failed_inputs:
            plan["preconditions"].append(failed_inputs[plan["suite"].name])
    alone = sum(1 for plan in plans if plan["suite"].serial)
    extra = " (%d serial alone)" % alone if settings["jobs"] > 1 and alone else ""
    print("Running %d native suite(s) with %d job(s)%s; output %s" % (len(plans), settings["jobs"], extra, run_dir),
          flush=True)
    interrupted = False
    try:
        results = run_all(plans, settings["jobs"], launch, progress=lambda line: print(line, flush=True),
                          reports=crash_reports.folder() if launch is subprocess.Popen else None,
                          stop=watch.refusal)
    except KeyboardInterrupt:
        kill_running()
        interrupted, results = True, []
    settings["duration_seconds"] = round(time.time() - started, 3)
    summary = summarize(results, skipped, settings)
    summary["interrupted"] = interrupted
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    text = human_summary(summary)
    (run_dir / "summary.txt").write_text(text, encoding="utf-8")
    print(text, end="")
    return exit_status(summary, interrupted)


if __name__ == "__main__":
    sys.exit(main() if "--list" in sys.argv[1:] else load_guard.refused("native suites") or main())
