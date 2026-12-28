# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-stdlib ``angelo`` client for coding agents: one command, one JSON envelope.

Run by Angelo's bundled Python in isolated mode through the launcher::

    <Angelo Python> -I scripts/angelo/angelo_cli.py status

It writes exactly one JSON envelope to stdout (``--format text`` is for
people), a short note to stderr when the result is not ``ok``, and exits with
the envelope's ``exit`` code. The per-launch token is read from the
owner-only endpoint record; it never appears in argv, the environment or any
output. Nothing here imports ``bpy`` or any other Angelo host module.
"""

import argparse
import json
import math
import os
import secrets
import signal
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

from . import external_cli_protocol as protocol
from . import cli_pipe_windows, external_build, external_places, product_env
from .blender_release import RELEASE
from .cli_client_support import (
    _GLOBAL_BOOL_FLAGS,
    _GLOBAL_VALUE_FLAGS,
    _VERSION_DIR_RE,
    _bounded_lite_candidates,
    _extract_convert_invocation,
    _extract_lite_invocation,
    _is_release_install,
    find_angelo_lite,
)
from .state_paths import STATE_FOLDER, state_override

# The per-version user folder name of this build (the Blender series Angelo is based on). One value with the release
# the agent's texts name, so a base move changes it too: a literal here once stayed 5.2 on 5.3, and the CLI and the
# headless worker read the earlier release's folder.
BLENDER_SERIES = RELEASE
# The user folder names are the application identity's (scripts/modules/angelo_identity.json), never
# Blender's: this client must find the running Angelo's state, not a stock Blender's.
_IDENTITY_FILE = Path(__file__).resolve().parents[2] / "modules" / "angelo_identity.json"
CONNECT_TIMEOUT = 5.0
RESPONSE_MARGIN = 15.0


class UsageError(ValueError):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise UsageError(message)


def default_state_directory(environ=None, platform=None, home=None):
    """Mirror the add-on's ``state_directory()`` without Blender."""
    environ = os.environ if environ is None else environ
    platform = sys.platform if platform is None else platform
    home = Path.home() if home is None else Path(home)
    override, _variable = state_override(environ)
    if override is not None:
        return override
    if environ.get("BLENDER_USER_CONFIG"):
        return Path(environ["BLENDER_USER_CONFIG"]) / STATE_FOLDER
    if environ.get("BLENDER_USER_RESOURCES"):
        return Path(environ["BLENDER_USER_RESOURCES"]) / "config" / STATE_FOLDER
    names = json.loads(_IDENTITY_FILE.read_text(encoding="utf-8"))["paths"]
    if platform == "darwin":
        return home / "Library/Application Support" / names["user_dir_name"] / BLENDER_SERIES / "config" / STATE_FOLDER
    if platform == "win32":
        base = Path(environ.get("APPDATA") or home / "AppData/Roaming")
        return base / names["user_dir_name"] / BLENDER_SERIES / "config" / STATE_FOLDER
    base = Path(environ.get("XDG_CONFIG_HOME") or home / ".config")
    return base / names["user_dir_name_unix"] / BLENDER_SERIES / "config" / STATE_FOLDER


def parser():
    root = _Parser(prog="angelo", description="Angelo's local CLI for coding agents: inspect status, list tools, "
                   "call Angelo's typed 3D tools directly against a running Angelo (connected app key) or standalone "
                   "against a .blend file (--file) in background mode.")
    root.add_argument("--client", help="client label (1-32 of [A-Za-z0-9._-]); default $ANGELO_CLIENT "
                      "(or a deprecated spelling) or 'external'")
    root.add_argument("--format", choices=("json", "text"), default="json")
    root.add_argument("--state-dir", help="Angelo agent state directory (default: $ANGELO_STATE_DIR or the user config)")
    root.add_argument("--file", dest="blend_file", help="standalone background mode: run directly against this .blend file without Angelo's GUI")
    root.add_argument("--output", help="with --file: write edited .blend to this path instead of a working copy")
    root.add_argument("--in-place", action="store_true", help="with --file: save edits back to the original --file path")
    root.add_argument("--daemon", action="store_true", help="with --file: auto-start and use the warm background worker daemon")
    root.add_argument("--no-daemon", action="store_true", help="with --file: bypass any running warm background worker daemon")
    commands = root.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="instance, document and this client's conversation")
    session = commands.add_parser("session", help="session new: rotate to a fresh External conversation")
    session.add_argument("action", choices=("new",))
    commands.add_parser("tools", help="list direct tools available to this client")
    call = commands.add_parser("call", help="call one Angelo tool directly with JSON arguments")
    call.add_argument("tool", help="Angelo tool name (e.g. angelo_inspect_scene, angelo_view, angelo_part_open)")
    call.add_argument("arguments", nargs="?", default="{}", help="JSON object of tool arguments (default: '{}')")
    call.add_argument("--args-file", help="read JSON arguments from a file (use '-' for stdin)")
    call.add_argument("--part", help="optional parallel part id from angelo_part_open")
    call.add_argument("--wait", type=float, default=25.0, help="seconds to wait for completion (0-300, default 25)")
    call.add_argument("--call-id", dest="call_id", help="idempotency call id (1-128 of [A-Za-z0-9._:-])")
    batch = commands.add_parser("batch", help="with --file: run a sequence of direct calls in one worker (shares handles)")
    batch.add_argument("calls", nargs="?", default="[]", help="JSON array of {tool, arguments?} objects")
    batch.add_argument("--calls-file", help="read JSON call array from a file (use '-' for stdin)")
    lite = commands.add_parser("lite", help="Tier-3 native C++20 edge CLI (inspect/check/fix/weld/optimize/shrink/shot/render/mcp/convert; zero Blender/GPU)")
    lite.add_argument("lite_args", nargs=argparse.REMAINDER, help="Arguments passed directly to angelo-lite (or 'convert' for .blend <-> .angelo)")
    conv = commands.add_parser("convert", help="Convert between stock .blend (file/folder) and compact .angelo (single scene or bundle; zero Blender/GPU)")
    conv.add_argument("convert_args", nargs=argparse.REMAINDER, help="Arguments passed to angelo-convert (input [output] [--bundle-mode ...] [--unpack-mode ...])")
    daemon = commands.add_parser("daemon", help="manage the warm background worker pool for fast --file CLI calls")
    daemon.add_argument("action", choices=("start", "status", "stop", "serve"))
    daemon.add_argument("--workers", type=int, default=None, help="warm background worker count (1-16)")
    daemon.add_argument("--idle-seconds", type=float, default=120.0, help="auto-exit after idle seconds (0 disables)")
    guide = commands.add_parser("guide", help="print Angelo's offline studio guides (beyond-blender, anime-and-vroid, hair-studio, unreal-and-engines, system-readiness)")
    guide.add_argument("topic", nargs="?", default="beyond-blender",
                       help="Guide topic (beyond-blender, anime-and-vroid, hair-studio, unreal-and-engines, system-readiness, or list)")
    from . import coding_agent_cli
    coding_agent_cli.register_subparsers(commands)
    return root


def _run_convert(convert_args, output_format="json", prog="angelo convert"):
    from .studios.blend_compact.cli import run_cli

    argv = list(convert_args or ())
    has_fmt = any(a == "--format" or a.startswith("--format=") for a in argv)
    if not has_fmt:
        argv = ["--format", output_format, *argv]
    return int(run_cli(argv, prog=prog))


def _run_lite(lite_args, environ, output_format="json"):
    args_list = list(lite_args or ())
    if args_list and args_list[0] in ("convert", "blend-inspect", "angelo-verify"):
        cmd0 = args_list[0]
        tail = args_list[1:]
        if cmd0 == "convert":
            # Pass nested subcommands (`angelo lite convert verify x`, `angelo lite convert inspect x`) cleanly!
            if tail and tail[0] in ("convert", "inspect", "verify", "-h", "--help"):
                forward = tail
            else:
                forward = ["convert", *tail]
        elif cmd0 == "blend-inspect":
            forward = ["inspect", *tail]
        else:
            forward = ["verify", *tail]
        return _run_convert(forward, output_format=output_format, prog="angelo lite convert")
    binary = find_angelo_lite(environ)
    if binary is None:
        return emit(
            protocol.envelope("unavailable", "angelo-lite native binary was not found in this Angelo install"),
            output_format,
        )
    completed = subprocess.run([str(binary), *args_list], env=environ)
    return int(completed.returncode)


def _read_arguments(options):
    if options.args_file is not None:
        raw = sys.stdin.read() if options.args_file == "-" else Path(options.args_file).read_text(encoding="utf-8")
    else:
        raw = options.arguments
    try:
        parsed = json.loads(raw)
    except ValueError as error:
        raise UsageError(f"Tool arguments must be valid JSON: {error}") from None
    if not isinstance(parsed, dict):
        raise UsageError("Tool arguments must be a JSON object")
    return parsed


def _read_batch_calls(options):
    if options.calls_file is not None:
        raw = sys.stdin.read() if options.calls_file == "-" else Path(options.calls_file).read_text(encoding="utf-8")
    else:
        raw = options.calls
    try:
        parsed = json.loads(raw)
    except ValueError as error:
        raise UsageError(f"Batch calls must be valid JSON: {error}") from None
    if not isinstance(parsed, list) or not parsed:
        raise UsageError("Batch calls must be a non-empty JSON array of {tool, arguments?}")
    return parsed


def build_request(options):
    """Translate parsed options to the wire request. Raises UsageError."""
    if options.command == "session":
        return {"command": "session", "args": {"action": options.action}}
    if options.command == "daemon":
        return {"command": "daemon", "args": {
            "action": options.action,
            "workers": options.workers,
            "idle_seconds": options.idle_seconds,
        }}
    if options.command == "tools":
        return {"command": "tools", "args": {}}
    if options.command == "batch":
        return {"command": "batch", "args": {"calls": _read_batch_calls(options)}}
    if options.command == "call":
        if not math.isfinite(options.wait) or options.wait < 0 or options.wait > protocol.MAX_WAIT:
            raise UsageError(f"--wait must be between 0 and {protocol.MAX_WAIT:g} seconds")
        if options.call_id is not None and not protocol.CALL_ID.fullmatch(options.call_id):
            raise UsageError("--call-id must be 1-128 characters from [A-Za-z0-9._:-]")
        if options.part is not None and not protocol.valid_label(options.part):
            raise UsageError("--part must be 1-32 characters from [A-Za-z0-9._-]")
        args = {"tool": options.tool, "arguments": _read_arguments(options),
                "id": options.call_id or uuid.uuid4().hex, "wait": min(50.0, float(options.wait))}
        if options.part is not None:
            args["part"] = options.part
        return {"command": "call", "args": args}
    return {"command": options.command, "args": {}}


def _app_key(state_directory, label):
    """Read this client's saved MCP app key if connected in Angelo; None for a keyless CLI label."""
    key_path = Path(state_directory) / "mcp" / "keys" / label
    if not key_path.is_file():
        return None
    try:
        return protocol.read_key(key_path)
    except (OSError, ValueError):
        return None


def _unavailable(message):
    return protocol.envelope("unavailable", message)


def endpoint_mismatch(state_directory):
    """The incompatible-build sentence for the endpoint record, read without connecting, or "" (``external_build``)."""
    endpoint = Path(state_directory) / "cli" / protocol.ENDPOINT_FILE
    try:
        protocol.check_private_directory(endpoint.parent)
        return external_build.record_mismatch(protocol.read_endpoint(endpoint))
    except (FileNotFoundError, protocol.UnsafePath):
        return ""


def _open(record):
    """A connection to the record's address: its Unix socket, or on Windows its pipe, whose serving process must be
    the record's PID (``cli_pipe_windows.connect``). Raises ``OSError``."""
    if record.get("pipe") is not None:
        sock = cli_pipe_windows.connect(record["pipe"], record["pid"], CONNECT_TIMEOUT)
        sock.settimeout(CONNECT_TIMEOUT)
        return sock
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(CONNECT_TIMEOUT)
    try:
        sock.connect(record["socket"])
    except OSError:
        sock.close()
        raise
    return sock


def connect(state_directory, label, key=None):
    """Authenticate to the instance named by the endpoint record; returns (socket, None) or (None, envelope).

    ``key`` is a connected app's own 32-byte key (``external_mcp``); its proof rides along the launch-token proof.
    """
    endpoint = Path(state_directory) / "cli" / protocol.ENDPOINT_FILE
    try:
        protocol.check_private_directory(endpoint.parent)
        record = protocol.read_endpoint(endpoint)
    except FileNotFoundError:
        return None, _unavailable("Angelo is not running, or access for external apps is off (Preferences > AI "
                                  "Providers). Open Angelo and retry")
    except protocol.UnsafePath as error:
        return None, _unavailable(f"Refusing an unsafe endpoint: {error}")
    if record["cli_protocol"] != protocol.CLI_PROTOCOL:
        return None, protocol.envelope("incompatible", f"Angelo speaks CLI protocol {record['cli_protocol']}; "
                                       f"this client speaks {protocol.CLI_PROTOCOL}")
    if record.get("pipe") is None:
        path = Path(record["socket"])
        try:
            protocol.check_private_directory(path.parent)
        except (protocol.UnsafePath, FileNotFoundError) as error:
            return None, _unavailable(f"Refusing an unsafe or missing socket directory: {error}")
    elif sys.platform != "win32":
        return None, _unavailable("The endpoint record names a Windows pipe; run this client on Windows")
    try:
        sock = _open(record)
    except OSError as error:
        return None, _unavailable(f"Angelo is not reachable ({error}); is it running with local CLI access on?")
    try:
        challenge = protocol.recv_frame(sock, 64 * 1024)
        if challenge.get("type") == "error" and isinstance(challenge.get("envelope"), dict):
            sock.close()
            return None, protocol.unproven_refusal(challenge["envelope"])   # Not yet proven: fixed words only.
        if challenge.get("type") != "challenge" or not protocol.valid_nonce(challenge.get("server_nonce")):
            raise protocol.FrameError("Unexpected handshake")
        token = bytes.fromhex(record["token"])
        nonce = secrets.token_hex(32)
        hello = {"type": "hello", "cli_protocol": protocol.CLI_PROTOCOL, "client": label, "client_nonce": nonce,
                 "proof": protocol.client_proof(token, challenge["server_nonce"], nonce),
                 "agent_protocol": external_build.AGENT_PROTOCOL}
        if key is not None:
            hello["app_proof"] = protocol.app_proof(key, challenge["server_nonce"], nonce)
        protocol.send_frame(sock, hello, 16 * 1024)
        welcome = protocol.recv_frame(sock, 64 * 1024)
        if welcome.get("type") == "error" and isinstance(welcome.get("envelope"), dict):
            sock.close()
            return None, protocol.unproven_refusal(welcome["envelope"])   # Not yet proven: fixed words only.
        expected = protocol.server_proof(token, challenge["server_nonce"], nonce)
        if welcome.get("type") != "welcome" or not protocol.proof_matches(expected, welcome.get("server_proof")):
            sock.close()
            return None, _unavailable("The socket did not prove it belongs to the Angelo instance in the endpoint record")
        theirs = welcome.get("agent_protocol")   # Another build holds access (2.0.0 says nothing): never a command.
        if theirs != external_build.AGENT_PROTOCOL:
            sock.close()
            version = external_build.holder_version(dict(record, angelo_version=welcome.get("angelo_version")
                                                         or record.get("angelo_version")))   # A version, or None.
            return None, protocol.envelope("incompatible", external_build.host_mismatch(
                version, record["pid"], theirs if type(theirs) is int else None))
        return sock, None
    except (OSError, protocol.FrameError) as error:
        sock.close()
        return None, _unavailable(f"Angelo is not reachable ({error}); is it running with local CLI access on?")


def run(request, state_directory, label, response_timeout, key=None):
    sock, failure = connect(state_directory, label, key)
    if failure is not None:
        return failure
    try:
        protocol.send_frame(sock, dict(request, type="request"), protocol.MAX_REQUEST_BYTES)
        response = protocol.recv_frame(sock, protocol.MAX_RESPONSE_BYTES, response_timeout)
    except (OSError, protocol.FrameError) as error:
        return _unavailable(f"The connection ended before a response ({error})")
    finally:
        sock.close()
    value = response.get("envelope")
    if response.get("type") not in {"response", "error"} or not isinstance(value, dict):
        return _unavailable("Angelo sent an unexpected response")
    return value


def render_text(value):
    lines = [f"{value.get('code')} (exit {value.get('exit')}, retry {value.get('retry')}): "
             + protocol.escape_text(value.get("message", ""))]
    for key in ("conversation", "document", "toolset_version"):
        if value.get(key) is not None:
            lines.append(f"{key}: {protocol.escape_text(value[key])}")
    if value.get("result") is not None:
        lines.append("result:")
        lines.extend(json.dumps(value["result"], ensure_ascii=True, indent=2, sort_keys=True).splitlines())
    return "\n".join(lines)


def emit(value, output_format, stdout=None, stderr=None):
    stdout, stderr = stdout or sys.stdout, stderr or sys.stderr
    # ensure_ascii escapes control, ANSI and bidirectional characters in JSON mode too.
    text = render_text(value) if output_format == "text" else json.dumps(value, ensure_ascii=True, separators=(",", ":"))
    stdout.write(text + "\n")
    stdout.flush()
    if not value.get("ok") and output_format == "json":
        stderr.write(f"angelo: {value.get('code')}: {protocol.escape_text(value.get('message', ''))}\n")
    exit_code = value.get("exit")
    return exit_code if type(exit_code) is int and exit_code in protocol.EXIT_CODES.values() else 8


def _interrupt(signum, frame):
    raise KeyboardInterrupt


def main(argv=None, environ=None):
    environ = dict(os.environ if environ is None else environ)
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    lite_call = _extract_lite_invocation(raw_argv)
    if lite_call is not None:
        lite_args, lite_format = lite_call
        return _run_lite(lite_args, environ, output_format=lite_format)
    conv_call = _extract_convert_invocation(raw_argv)
    if conv_call is not None:
        conv_args, conv_format = conv_call
        return _run_convert(conv_args, output_format=conv_format, prog="angelo convert")
    output_format = "json"
    try:
        options = parser().parse_args(argv)
        output_format = options.format
        if options.command == "lite":
            return _run_lite(list(options.lite_args), environ, output_format=output_format)
        if options.command == "convert":
            return _run_convert(list(options.convert_args), output_format=output_format, prog="angelo convert")
        if options.command == "guide":
            from . import agent_discovery_guides
            topic = str(options.topic or "beyond-blender").strip().lower()
            if topic == "list":
                res = agent_discovery_guides.list_resources()
                if output_format == "text":
                    sys.stdout.write("\n".join(f"{r['uri']}: {r['name']} — {r['description']}" for r in res) + "\n")
                    return 0
                return emit(protocol.envelope("ok", "Available Angelo guides", result={"resources": res}), output_format)
            try:
                content = agent_discovery_guides.render_guide(topic)
            except KeyError as err:
                return emit(protocol.envelope("invalid", str(err)), output_format)
            if output_format == "text":
                sys.stdout.write(content + ("" if content.endswith("\n") else "\n"))
                return 0
            return emit(protocol.envelope("ok", f"Guide: {topic}", result={"topic": topic, "content": content}), output_format)
        label = options.client or product_env.get("CLIENT", environ) or "external"
        if not protocol.valid_label(label):
            raise UsageError("Use a client label of 1-32 characters from [A-Za-z0-9._-]")
        state = Path(options.state_dir) if options.state_dir else default_state_directory(environ)
        external_places.follow(state, environ)
        from . import coding_agent_cli
        handled_rc = coding_agent_cli.dispatch_subcommand(
            options, environ, emit_fn=emit, state_dir=state, client_label=label,
        )
        if handled_rc is not None:
            return handled_rc
        request = build_request(options)
    except (UsageError, OSError) as error:
        return emit(protocol.envelope("invalid", str(error)), output_format)
    previous = signal.signal(signal.SIGTERM, _interrupt)
    try:
        if options.command == "daemon":
            from . import external_background_daemon as bg_daemon
            action = request["args"]["action"]
            if action == "status":
                value = bg_daemon.daemon_status(state)
            elif action == "stop":
                value = bg_daemon.daemon_stop(state)
            elif action == "start":
                value = bg_daemon.ensure_daemon_started(
                    state, environ=environ,
                    workers=request["args"]["workers"],
                    idle_seconds=request["args"]["idle_seconds"],
                )
            else:
                server = bg_daemon.BackgroundDaemon(
                    state,
                    workers=request["args"]["workers"],
                    idle_seconds=request["args"]["idle_seconds"],
                    environ=environ,
                )
                server.start()
                server.serve_forever()
                return 0
        elif options.blend_file:
            from . import external_background
            explicit_client = options.client or product_env.get("CLIENT", environ) or None
            # Keep background worker diagnostics off JSON protocol stdout.
            saved_stdout = sys.stdout
            sys.stdout = sys.stderr
            try:
                value = None
                use_daemon = not (getattr(options, "no_daemon", False) or environ.get("ANGELO_CLI_NO_DAEMON") == "1")
                if use_daemon and request["command"] in ("call", "batch"):
                    from . import external_background_daemon as bg_daemon, worker_direct_client as _wdc
                    auto_env = str(environ.get("ANGELO_CLI_AUTO_DAEMON", "1")).strip().lower() not in ("0", "false", "no", "off")
                    auto_start = bool(getattr(options, "daemon", False)) or (
                        auto_env and getattr(external_background, "WorkerDirectClient", None) is _wdc.WorkerDirectClient
                    )
                    value = bg_daemon.try_forward_cli(
                        options, request, state, client=explicit_client, auto_start=auto_start, environ=environ,
                    )
                if value is None:
                    value = external_background.run_cli(options, request, state, environ, client=explicit_client)
            finally:
                sys.stdout = saved_stdout
        else:
            if request["command"] == "batch":
                return emit(protocol.envelope("invalid", "batch is only supported with --file"), output_format)
            key = _app_key(state, label)
            run_kwargs = {"key": key} if key is not None else {}
            if request["command"] == "call":
                total_wait = max(0.0, float(options.wait))
                deadline = time.monotonic() + total_wait
                while True:
                    slice_wait = round(min(50.0, max(0.0, deadline - time.monotonic())), 3)
                    req = {"command": "call", "args": dict(request["args"], wait=slice_wait)}
                    value = run(req, state, label, slice_wait + RESPONSE_MARGIN, **run_kwargs)
                    if value.get("code") != "pending" or time.monotonic() >= deadline or total_wait == 0.0:
                        break
            else:
                value = run(request, state, label, protocol.FRAME_TIMEOUT + RESPONSE_MARGIN, **run_kwargs)
    except KeyboardInterrupt:
        value = protocol.envelope("unavailable", "Interrupted by a signal before Angelo answered")
    finally:
        signal.signal(signal.SIGTERM, previous)
    return emit(value, output_format)
