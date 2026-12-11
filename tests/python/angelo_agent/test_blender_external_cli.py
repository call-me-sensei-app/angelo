# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native GUI fixture: real ``angelo`` processes against the live local CLI listener.

Run outside Blender, with one fresh disposable directory under the short temp
root (``native_suite_paths.short_temp_root()``: ``/private/tmp`` on macOS)::

    python3 tests/python/angelo_agent/test_blender_external_cli.py \\
        --binary /absolute/path/to/Angelo --out <short temp root>/angelo-external-cli-<id>

The runner launches the actual GUI binary with factory startup, event
simulation and private HOME, TMPDIR, user config, agent state, accounts and
CLI runtime directories. Inside, the fixture enables Preferences > Allow local
CLI access and real client processes (bundled Python, ``-I``) exercise status,
``session new``, refused tool calls and catalogue requests (2.0.1: no client
runs a tool), a document change after a file load, the kill switch and
toggle-off. The scene must stay unchanged. No provider,
inference, network or paid service is used; logs are checked for native
assertions, tracebacks and leaks.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[3]
LAUNCHER = ROOT / "scripts/angelo/angelo_cli.py"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(1, str(Path(__file__).resolve().parent))
from angelo_agent import product_env  # noqa: E402  (standard library only)
import native_suite_paths  # noqa: E402  (standard library only)
import local_endpoint  # noqa: E402  (socket or pipe, lsof or netstat; standard library only)
LOG_MARKERS = ("BLI_assert failed", "Segmentation fault", "Traceback", "Not freed memory blocks")
# external_cli.SUN_PATH_LIMIT (macOS sun_path is 104 bytes with the NUL) and
# the length of the listener's per-state socket name.
SUN_PATH_LIMIT = 103
SOCKET_NAME = "angelo-cli-" + "0" * 16 + ".sock"


def runtime_directory(root):
    """``root/run`` when the socket path fits; deep roots (run_native_suites.py) get a short private one."""
    run = root / "run"
    if len(os.fsencode(run / SOCKET_NAME)) <= SUN_PATH_LIMIT:
        return run
    short = native_suite_paths.short_temp_root()
    return short / ("angelo-cli-run-" + hashlib.sha256(os.fsencode(root)).hexdigest()[:12])


def isolated_environment(root, run=None):
    """The app's and clients' environment; ``run`` reuses the runtime directory the host already chose."""
    folders = {name: root / name for name in ("home", "tmp", "config", "resources", "state", "accounts")}
    folders["run"] = Path(run) if run else runtime_directory(root)
    for folder in folders.values():
        folder.mkdir(mode=0o700, exist_ok=True)
    # The XDG base directories go too, so on Linux they default under the private HOME (external_app_env.py).
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("BLENDER_", product_env.PREFIX, *product_env.LEGACY_PREFIXES, "PYTHON"))
           and key not in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "XDG_CONFIG_DIRS",
                           "XDG_DATA_DIRS")}
    env.update(HOME=str(folders["home"]), TMPDIR=str(folders["tmp"]) + "/",
               BLENDER_USER_RESOURCES=str(folders["resources"]), BLENDER_USER_CONFIG=str(folders["config"]),
               ANGELO_STATE_DIR=str(folders["state"]), ANGELO_CONNECTIONS_DIR=str(folders["accounts"]),
               ANGELO_CLI_RUNTIME_DIR=str(folders["run"]), ANGELO_DISABLE_DEFAULT_CHAT="1",
               ANGELO_QA_DIR=str(root), **local_endpoint.private_home(folders))   # Windows: USERPROFILE, APPDATA...
    return env


def run_host():
    import gui_launch
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--client-python", help="default: the app bundle's Python")
    parser.add_argument("--objects", type=int, default=0, help="extra objects for a scale cohort (e.g. 2000)")
    args = parser.parse_args()
    root = native_suite_paths.fresh_fixture_root(args.out)
    binary = Path(args.binary).resolve(strict=True)
    import app_layout
    python = Path(args.client_python or app_layout.python(binary)).resolve(strict=True)
    root.mkdir(mode=0o700)
    env = isolated_environment(root)
    log = root / "angelo.log"
    command = [str(binary), "--factory-startup", "--disable-autoexec", *gui_launch.window_flags(),
               "--window-geometry", "80", "80", "1280", "800", "--python", str(Path(__file__).resolve()),
               "--", "--native-phase", "gui", "--fixture-root", str(root), "--client-python", str(python),
               "--objects", str(args.objects)]
    try:
        with log.open("w") as output:
            result = subprocess.run(command, env=env, stdout=output, stderr=subprocess.STDOUT, timeout=300)
    finally:
        runtime = Path(env["ANGELO_CLI_RUNTIME_DIR"])
        if not runtime.is_relative_to(root):
            shutil.rmtree(runtime, ignore_errors=True)  # The short directory outside the fixture root.
    text = log.read_text(errors="replace")
    try:
        report = json.loads((root / "external-cli.json").read_text())
    except (OSError, ValueError):
        report = {"success": False, "error": "The native phase wrote no report"}
    report["exit_code"] = result.returncode
    report["fatal_log_markers"] = [marker for marker in LOG_MARKERS if marker in text]
    report["isolated_tmp_entries"] = sorted(path.name for path in (root / "tmp").iterdir())
    socket_left = bool(report.get("socket_at_quit")) and local_endpoint.present(report["socket_at_quit"])
    report["exit_withdrew_endpoint_and_socket"] = (not (root / "state/cli/endpoint.json").exists()
                                                   and bool(report.get("socket_at_quit")) and not socket_left)
    report["success"] = (bool(report.get("success")) and result.returncode == 0 and not report["fatal_log_markers"]
                         and report["exit_withdrew_endpoint_and_socket"])
    (root / "external-cli.json").write_text(json.dumps(report, indent=2))
    print(json.dumps({key: report.get(key) for key in ("success", "error", "exit_code", "fatal_log_markers",
                                                       "failed_checks", "latency", "isolated_tmp_entries",
                                                       "exit_withdrew_endpoint_and_socket")}, indent=2))
    return 0 if report["success"] else 1


if "--native-phase" not in sys.argv:
    if __name__ == "__main__":
        sys.exit(run_host())
    raise SystemExit


import traceback  # noqa: E402

import addon_utils  # noqa: E402
import bpy  # noqa: E402

assert "--factory-startup" in sys.argv and "--enable-event-simulate" in sys.argv and not bpy.app.background
_parser = argparse.ArgumentParser()
_parser.add_argument("--native-phase", required=True)
_parser.add_argument("--fixture-root", required=True)
_parser.add_argument("--client-python", required=True)
_parser.add_argument("--objects", type=int, default=0)
ARGS = _parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
OUT = Path(ARGS.fixture_root)
STATE = Path(os.environ["ANGELO_STATE_DIR"])
# The host chose the runtime directory; outside macOS the short root follows TMPDIR, which differs in the app.
CLIENT_ENV = isolated_environment(OUT, os.environ["ANGELO_CLI_RUNTIME_DIR"])
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import ui, external_host, team_account_ui  # noqa: E402
from angelo_agent.catalogs import ModelCatalogs  # noqa: E402
from angelo_agent.controller import Controller  # noqa: E402

# Only external discovery is stubbed; the listener, controller and pump are production paths.
ui._authentication.start = lambda *args, **kwargs: None
type(ui._authentication).start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
Controller.refresh_models = lambda *args, **kwargs: None
ModelCatalogs.refresh = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
sys.path.insert(0, str(Path(__file__).resolve().parent))  # qa_boot, inside the app.
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.filepaths.file_preview_type = 'NONE'
(OUT / "blender-temp").mkdir(exist_ok=True)
bpy.context.preferences.filepaths.temporary_directory = str(OUT / "blender-temp")
report = {"checks": {}, "success": False, "paid_requests": 0, "binary": bpy.app.binary_path,
          "host_modules": str(Path(ui.__file__).parent), "client_python": ARGS.client_python, "calls": []}
state = {"phase": "boot", "started": time.monotonic(), "worker": None, "results": {}}


def check(name, condition):
    report["checks"][name] = bool(condition)


def write_report():
    report["failed_checks"] = sorted(name for name, passed in report["checks"].items() if not passed)
    (OUT / "external-cli.json").write_text(json.dumps(report, indent=2, default=str))


def cli(*argv, label="fixture", state_dir=STATE):
    command = [ARGS.client_python, "-I", str(LAUNCHER), "--state-dir", str(state_dir), "--client", label, *argv]
    started = time.monotonic()
    done = subprocess.run(command, capture_output=True, text=True, timeout=120, env=CLIENT_ENV)
    elapsed = round((time.monotonic() - started) * 1000, 1)
    try:
        envelope = json.loads(done.stdout) if "--format" not in argv else {"text": done.stdout}
    except ValueError:
        envelope = {"unparsed": done.stdout[-2000:], "stderr": done.stderr[-2000:]}
    report["calls"].append({"argv": list(argv)[:3], "exit": done.returncode, "code": envelope.get("code"),
                            "client_ms": elapsed, "timings": envelope.get("timings")})
    return done.returncode, envelope


RAW = ("import json, sys; sys.path.insert(0, sys.argv[1]); from angelo_agent import cli_client; "
       "print(json.dumps(cli_client.run(json.loads(sys.argv[2]), sys.argv[3], 'fixture', 60)))")


def raw(request):
    """One wire request an older client may still send (``call``, ``tools``), from a real client process."""
    command = [ARGS.client_python, "-I", "-c", RAW, str(ROOT / "scripts/addons_core"), json.dumps(request), str(STATE)]
    done = subprocess.run(command, capture_output=True, text=True, timeout=120, env=CLIENT_ENV)
    try:
        return json.loads(done.stdout)
    except ValueError:
        return {"unparsed": done.stdout[-2000:], "stderr": done.stderr[-2000:]}


def in_worker(name, steps):
    def run():
        try:
            state["results"][name] = steps()
        except Exception:
            state["results"][name] = {"error": traceback.format_exc()}
    state["worker"] = threading.Thread(target=run, daemon=True)
    state["worker"].start()


def scene_signature():
    objects = []
    for obj in sorted(bpy.data.objects, key=lambda item: item.name):
        mesh = ""
        if obj.type == 'MESH':
            mesh = hashlib.sha256(b"".join(v.co.to_tuple(6).__repr__().encode() for v in obj.data.vertices)).hexdigest()
        objects.append((obj.name, obj.type, tuple(round(v, 6) for row in obj.matrix_world for v in row), mesh))
    return {"objects": objects, "counts": [len(bpy.data.objects), len(bpy.data.meshes), len(bpy.data.materials)],
            "frame": bpy.context.scene.frame_current, "dirty": bpy.data.is_dirty}


def external_controllers():
    return [c for c in ui._controllers.values() if c.external_client]


def refuses_model_turn(controller):
    try:
        controller.send("A model turn must never start in an External conversation")
    except RuntimeError:
        return not controller.busy and controller.provider is None
    return False


class Layout:
    """Records what the AI Providers preferences draw, without a window."""
    def __init__(self, seen):
        self.seen = seen

    def __getattr__(self, name):
        def call(*args, **kwargs):
            if name == "prop":
                self.seen.append(args[1])
            return self
        return call


def sequence_a():
    out = {"status": cli("status"),
           "search": raw({"command": "call", "args": {"tool": "angelo_scene_search", "arguments": {"limit": 10},
                                                      "id": "search-1"}}),
           "python": raw({"command": "call", "args": {"tool": "angelo_execute_python",
                                                      "arguments": {"description": "x", "code": "pass"}}}),
           "tools": raw({"command": "tools", "args": {}}),
           "keyless_call": cli("call", "angelo_inspect_scene"), "bad_call": cli("call"),
           "rotate": cli("session", "new"),
           "after": cli("status"), "text": cli("--format", "text", "status")}
    record = json.loads((STATE / "cli/endpoint.json").read_text())
    forged = OUT / "forged-state"
    local_endpoint.make_private(forged / "cli")   # Private as Angelo's own, so only the token is wrong.
    descriptor = os.open(forged / "cli/endpoint.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        json.dump(dict(record, token="0" * 64), handle)
    out["forged"] = cli("status", state_dir=forged)
    out["inet_sockets"] = local_endpoint.inet_text()
    return out


def sequence_b():
    return {"status": cli("status"), "rotate": cli("session", "new"), "after": cli("status")}


def phase_after_sequence_a(results):
    exit_status, status = results["status"]
    check("status_ok_before_any_conversation", exit_status == 0 and status["result"]["conversation"] is None)
    check("envelope_has_every_documented_field", set(status) >= {"cli_protocol", "ok", "code", "exit", "retry",
          "toolset_version", "document", "conversation", "call", "result", "message"})
    check("status_lists_expected_commands", status["result"]["commands"] == ["status", "session new", "tools", "call"])
    for key in ("search", "python", "tools"):
        value = results[key]
        check(f"{key}_refused_exit_4", value.get("code") == "refused" and value.get("exit") == 4
              and "Connect this app" in value.get("message", ""))
    check("keyless_call_refused_exit_4", results["keyless_call"][0] == 4)
    check("invalid_call_usage_exit_2", results["bad_call"][0] == 2)
    exit_rotate, rotated = results["rotate"]
    check("session_new_creates_the_conversation", exit_rotate == 0 and rotated["conversation"])
    check("status_shows_the_conversation", results["after"][1]["result"]["conversation"]["id"] == rotated["conversation"])
    check("text_format_reports_ok", results["text"][0] == 0 and results["text"][1]["text"].startswith("ok (exit 0"))
    check("forged_token_unavailable_exit_8", results["forged"][0] == 8)
    # The team sign-in callback (team_signin.py) is Angelo's only network
    # listener and exists only while a sign-in waits for the browser.
    check("no_team_sign_in_waiting", not team_account_ui.signing_in())
    check("no_tcp_listener_in_angelo", "LISTEN" not in results["inet_sockets"])
    report["inet_sockets"] = results["inet_sockets"]
    externals = external_controllers()
    check("one_external_conversation_for_the_label", len(externals) == 1)
    controller = externals[0]
    title = ui._sessions.records[controller.state["id"]]["title"]
    check("switcher_title_is_external_label", title == "External: fixture")
    check("no_tool_ran_for_the_client", not [m for m in controller.state["messages"] if m["role"] == "activity"]
          and not controller.state["results"])
    check("no_request_left_open", not controller.busy and not controller.pending)
    check("scene_unchanged", scene_signature() == state["baseline"])
    state["old_conversation"] = controller.state["id"]


def phase_after_sequence_b(results):
    check("status_reports_invalid_document", results["status"][1]["result"]["conversation"]["document_valid"] is False)
    rotated = results["rotate"][1]
    check("session_new_rotates_explicitly", results["rotate"][0] == 0
          and rotated["result"]["previous"] == state["old_conversation"])
    check("the_fresh_conversation_is_bound_to_the_new_document",
          results["after"][1]["result"]["conversation"]["document_valid"] is True)
    check("old_transcript_stays_readable", state["old_conversation"] in ui._sessions.records
          and rotated["conversation"] in ui._sessions.records)


def heartbeat():
    try:
        phase = state["phase"]
        if time.monotonic() - state["started"] > 240:
            from angelo_agent import external_host as listener   # So a timeout names the listener's own status.
            raise TimeoutError("Fixture timed out in phase %s (local access: %s; allow_local_cli %s)" % (
                phase, listener.status_text(), getattr(ui.preferences(), "allow_local_cli", None)))
        prefs = ui.preferences()
        if phase == "boot":
            if ARGS.objects:
                mesh = bpy.data.meshes["Cube"]  # Shared data keeps the cohort light; objects are what scale.
                for index in range(ARGS.objects):
                    obj = bpy.data.objects.new(f"Cohort{index:05d}", mesh)
                    obj.location = (index % 50, index // 50, 0)
                    bpy.context.scene.collection.objects.link(obj)
            bpy.ops.wm.save_as_mainfile(filepath=str(OUT / "document-b.blend"), copy=True)
            check("cli_access_off_by_default", prefs.allow_local_cli is False and not (STATE / "cli/endpoint.json").exists())
            seen = []
            ui.draw_ai_providers(Layout(seen), bpy.context)
            check("preferences_show_the_toggle", "allow_local_cli" in seen)
            state["baseline"] = scene_signature()
            from angelo_agent import grant_guard  # The test acts as the person (grant_guard.setting).
            grant_guard.harness(setattr, prefs, "allow_local_cli", True)
            state["phase"] = "listening"
        elif phase == "listening" and (STATE / "cli/endpoint.json").exists():
            endpoint = STATE / "cli/endpoint.json"
            record = json.loads(endpoint.read_text())
            for name, passed in local_endpoint.private_facts(endpoint, record,
                                                             os.environ["ANGELO_CLI_RUNTIME_DIR"]).items():
                check(name, passed)   # POSIX: modes 0600/0700; Windows: access lists and the pipe's name.
            in_worker("a", sequence_a)
            state["phase"] = "sequence_a"
        elif phase == "sequence_a" and "a" in state["results"]:
            results = state["results"]["a"]
            if "error" in results:
                raise RuntimeError(results["error"])
            phase_after_sequence_a(results)
            with bpy.context.temp_override(window=bpy.context.window_manager.windows[0]):
                bpy.ops.wm.open_mainfile(filepath=str(OUT / "document-b.blend"), load_ui=False)
            state["phase"] = "loaded"
            return 0.3
        elif phase == "loaded":
            state["baseline_b"] = scene_signature()
            in_worker("b", sequence_b)
            state["phase"] = "sequence_b"
        elif phase == "sequence_b" and "b" in state["results"]:
            results = state["results"]["b"]
            if "error" in results:
                raise RuntimeError(results["error"])
            phase_after_sequence_b(results)
            state["socket"] = local_endpoint.address(json.loads((STATE / "cli/endpoint.json").read_text()))
            prefs.allow_local_cli = False
            state["phase"] = "closing"
            return 0.3
        elif phase == "closing":
            check("toggle_off_removes_endpoint_and_socket", not (STATE / "cli/endpoint.json").exists()
                  and not local_endpoint.present(state["socket"]))
            in_worker("c", lambda: {"off": cli("status")})
            state["phase"] = "sequence_c"
        elif phase == "sequence_c" and "c" in state["results"]:
            check("status_after_toggle_off_unavailable_exit_8", state["results"]["c"]["off"][0] == 8)
            os.environ[external_host.KILL_SWITCH] = "1"
            from angelo_agent import grant_guard  # The test acts as the person (grant_guard.setting).
            grant_guard.harness(setattr, prefs, "allow_local_cli", True)
            state["phase"] = "kill_switch"
            return 0.5
        elif phase == "kill_switch":
            check("kill_switch_keeps_listener_closed", not (STATE / "cli/endpoint.json").exists()
                  and "ANGELO_DISABLE_LOCAL_CLI" in external_host.status_text())
            prefs.allow_local_cli = False
            del os.environ[external_host.KILL_SWITCH]
            check("scene_unchanged_after_all_cli_work", scene_signature() == state["baseline_b"])
            check("no_provider_started", all(c.provider is None for c in ui._controllers.values()))
            check("external_chats_refuse_model_turns", all(refuses_model_turn(c) for c in external_controllers()))
            from angelo_agent import grant_guard  # The test acts as the person (grant_guard.setting).
            grant_guard.harness(setattr, prefs, "allow_local_cli", True)  # Quit while listening: exit must withdraw the record and socket.
            state["phase"] = "quit_listening"
        elif phase == "quit_listening" and (STATE / "cli/endpoint.json").exists():
            report["socket_at_quit"] = local_endpoint.address(json.loads((STATE / "cli/endpoint.json").read_text()))
            report["success"] = all(report["checks"].values())
            return finish()
        return 0.05
    except Exception:
        report["error"] = traceback.format_exc()
        return finish()


def finish():
    write_report()
    bpy.app.timers.register(lambda: bpy.ops.wm.quit_blender() and None, first_interval=0.2)
    return None


# Held until Angelo's start-up (the first tab build its enable schedules) is over: qa_boot.gated.
bpy.app.timers.register(qa_boot.gated(heartbeat), first_interval=0.5, persistent=True)
