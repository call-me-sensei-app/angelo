# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The headless agent on Windows, end to end (LIVE, billed): Claude Code, and a plain MCP client, drive a hidden-window
Angelo through its real MCP launcher, while a sampler proves no window of Angelo's ever appears.

The Windows counterpart of ``check_mcp_hidden_window.py`` (doc/angelo/mcp_headless_window.rst, "Validation"); its
MCP client and steps are shared. Every 50 ms the sampler enumerates the top-level windows (``EnumWindows``) and counts
those that are visible (``IsWindowVisible``) and owned by an Angelo process or any process it started (workers,
helpers, a console), and reads the foreground window's process (``GetForegroundWindow``). A visible top-level window
is what shows on screen and on the taskbar, so zero visible windows and zero foreground samples is the proof.

1. Claude Code (signed in on this machine; nothing signs in) opens the file without the window, has Angelo's agent add
   a cube, looks at the viewport and closes the file: the output is saved beside the source, the source unchanged;
2. ``angelo_open_file``'s start-up time (the macOS comparison) and ``angelo_viewport`` drawing while hidden;
3. a card relayed read-only, approve answers ``needs_person``, decline declines it;
4. ``angelo_show`` brings the window up, in front, and it outlives the launcher;
5. ``angelo_close_file`` saves next to the source;
6. the person's own launch (``Angelo.exe``, and ``Angelo-launcher.exe`` as the Start menu starts it) reveals the
   hidden session and the second launch ends;
7. a one-minute time cap ends the session with its edits saved.

``--binary`` is the installed ``Angelo.exe``; ``--connections-dir`` the bench's Angelo connections, ``--claude`` and
``--claude-config-dir`` the signed-in Claude Code. ``--unbilled`` runs every step that needs no model (no Claude Code,
no message to Angelo's agent): the sampling while hidden, drawing, show, close, the person's launches and the cap. Refuses to start while any Angelo runs; ends processes by pid::

    <install>\\<v>\\python\\bin\\python.exe -I check_mcp_hidden_window_windows.py --binary <install>\\Angelo.exe ^
        --connections-dir C:\\angelo\\bench\\connections --claude <claude.cmd> --claude-config-dir <profile> --out <dir>
"""

import argparse
import base64
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import provider_isolation as isolation  # noqa: E402
from check_mcp_hidden_window import SCRIPT_SEND, SEND, Client, read_until, wait_for  # noqa: E402
from measure_hidden_startup import ACCESS_ON_FRESH  # noqa: E402

SAMPLE = 0.05
CLAUDE_PROMPT = ("Use only the angelo MCP tools for this, never a shell. Open the file {file} without Angelo's window "
                 "(angelo_open_file). Ask Angelo's agent (angelo_send) to add a cube named ClaudeHidden of size 0.5 "
                 "at x=0, y=0, z=1. Follow its progress with angelo_read, passing the cursor it returns and "
                 "wait_seconds, until its turn is idle. Look at the viewport with angelo_viewport, then close the file "
                 "with angelo_close_file and tell me in one sentence what you saw.")
# The real-client show (break-it SHOULD-1): Claude Code as a long-lived MCP client asks for the window, and what
# angelo_show answers is checked against the screen.
SHOW_PROMPT = ("Use only the angelo MCP tools for this, never a shell. Open the file {file} without Angelo's window "
               "(angelo_open_file), then bring Angelo's window up for the person with angelo_show, and reply with "
               "exactly the JSON that angelo_show returned.")


def _user32():
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user32.IsWindowVisible.argtypes = (wintypes.HWND,)
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.EnumWindows.argtypes = (ctypes.c_void_p, wintypes.LPARAM)
    return ctypes, wintypes, user32


def table():
    from angelo_agent import carry_over_processes
    return carry_over_processes.windows_table()


def angelo_pids(binary, rows=None):
    name = Path(binary).name.lower()
    return sorted(pid for pid, _parent, exe in (rows or table()) if exe.lower() == name)


def session_pids(binary, rows=None):
    """The Angelo processes no Angelo started: a session's own process, never its worker Blenders (Angelo.exe too,
    started once its agent has a connection: a billed run's session had one, a Windows test machine 2026-11-26)."""
    rows = rows or table()
    every = set(angelo_pids(binary, rows))
    return sorted(pid for pid, parent, _exe in rows if pid in every and parent not in every)


def family(binary, rows=None):
    """Every Angelo process and every process one of them started, transitively."""
    rows = rows or table()
    members = set(angelo_pids(binary, rows))
    while True:
        more = {pid for pid, parent, _exe in rows if parent in members and pid not in members}
        if not more:
            return members
        members |= more


def visible_windows(pids):
    """``{pid: count}`` of visible top-level windows owned by ``pids``."""
    ctypes, wintypes, user32 = _user32()
    counts = {}

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _param):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value in pids and user32.IsWindowVisible(hwnd):
            counts[owner.value] = counts.get(owner.value, 0) + 1
        return True
    user32.EnumWindows(each, 0)
    return counts


def front_pid():
    ctypes, wintypes, user32 = _user32()
    hwnd, owner = user32.GetForegroundWindow(), wintypes.DWORD()
    if hwnd:
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
    return owner.value or None


class Watch:
    """Samples every 50 ms until stopped: visible windows of Angelo's processes and their children, and whether one of
    them holds the foreground."""

    def __init__(self, binary):
        self.binary, self.samples, self.running, self.front = binary, [], True, front_pid()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        while self.running:
            try:
                members = family(self.binary)
                if members:
                    windows, front = visible_windows(members), front_pid()
                    self.samples.append({"t": time.monotonic(), "pids": len(members),
                                         "windows": sum(windows.values()), "owners": sorted(windows),
                                         "front": front in members})
            except OSError:
                pass
            time.sleep(SAMPLE)

    def stop(self):
        self.running = False
        self.thread.join(5)  # window: the sampler ends within one 50 ms sample
        shown = [s for s in self.samples if s["windows"] or s["front"]]
        return {"samples": len(self.samples), "windows_on_screen": sum(s["windows"] for s in self.samples),
                "frontmost": sum(1 for s in self.samples if s["front"]), "first_shown": shown[:3],
                "front_still": front_pid() == self.front,
                "span_seconds": round(self.samples[-1]["t"] - self.samples[0]["t"], 1) if self.samples else 0}


def session_record(state):
    """The state folder's lock record (``headless_window_lock``): the one authority for which process is the hidden
    session. The process list alone is not: Angelo starts short-lived children of its own binary (Cycles' GPU
    listing), so "the Angelo pids" can name one of those."""
    for path in [Path(state) / "gui.lock", *Path(state).rglob("gui.lock")]:
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(record, dict) and type(record.get("pid")) is int:
            return record
    return {}


def edited(out, before):
    """Outputs beside the source that differ from it (an unedited working copy is a byte copy of the source)."""
    return sorted(path.name for path in out.glob("proof.angelo-*.blend") if path.read_bytes() != before)


def screenshot(out, name):
    path = out / (name + ".png")
    script = ("Add-Type -AssemblyName System.Windows.Forms,System.Drawing; $b=[Windows.Forms.SystemInformation]::"
              "VirtualScreen; $i=New-Object Drawing.Bitmap $b.Width,$b.Height; $g=[Drawing.Graphics]::FromImage($i); "
              "$g.CopyFromScreen($b.Left,$b.Top,0,0,$i.Size); $i.Save('%s')" % str(path).replace("'", "''"))
    subprocess.run(["powershell.exe", "-NoProfile", "-Command", script], check=False, timeout=60,
                   creationflags=0x08000000)
    return path.name


def end_all(binary):
    """By pid only: the proof's own leftovers (``taskkill`` on each Angelo pid, then its tree)."""
    for pid in angelo_pids(binary):
        subprocess.run(["taskkill.exe", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)
    wait_for(lambda: not angelo_pids(binary), 60)


def app_command(program, *arguments):
    """An app's CLI as Windows can start it with JSON in its arguments (cli_windows.launch_command); elsewhere
    unchanged."""
    command = [program, *arguments]
    if os.name != "nt":
        return command, {}
    import shutil
    from angelo_agent import cli_windows
    return cli_windows.launch_command(command, lambda: shutil.which("node.exe"), os.environ)


def run_claude(args, python, launcher, state, environ, out, source, prompt=CLAUDE_PROMPT):
    config = out / "claude-mcp.json"
    config.write_text(json.dumps({"mcpServers": {"angelo": {
        "command": python, "args": ["-I", str(launcher), "--client", "claude-code", "--state-dir", str(state)],
        "env": {name: environ[name] for name in ("ANGELO_CONNECTIONS_DIR", "ANGELO_STATE_DIR", "BLENDER_USER_CONFIG",
                                                 "ANGELO_HIDDEN_APP_LOG") if name in environ}}}}), encoding="utf-8")
    # An npm ``.cmd`` shim starts as ``node.exe`` and its script, never through cmd.exe (cli_windows). Never imported
    # from check_external_mcp_clients: that module ends the process at import outside its native phase, which ended
    # this check with exit 0 and no output on a Windows test machine (2026-11-26; test_native_import_exits).
    command, extra = app_command(args.claude, "-p", prompt.format(file=source), "--output-format",
                                 "stream-json", "--verbose", "--model", args.claude_model, "--mcp-config", str(config),
                                 "--strict-mcp-config", "--allowedTools", "mcp__angelo")
    env = dict(isolation.without_credentials(os.environ),
               CLAUDE_CONFIG_DIR=isolation.checked("claude-profile", args.claude_config_dir), **extra)
    started = time.monotonic()
    with (out / "claude.jsonl").open("wb") as handle:
        done = subprocess.run(command, env=env, cwd=out, stdin=subprocess.DEVNULL, stdout=handle,
                              stderr=subprocess.PIPE, timeout=900)
    lines = [json.loads(line) for line in (out / "claude.jsonl").read_text(encoding="utf-8", errors="replace")
             .splitlines() if line.strip().startswith("{")]
    calls = [str(block.get("name", "")).replace("mcp__angelo__", "") for line in lines if line.get("type") == "assistant"
             for block in (line.get("message") or {}).get("content") or [] if isinstance(block, dict)
             and block.get("type") == "tool_use"]
    final = next((line.get("result", "") for line in reversed(lines) if line.get("type") == "result"), "")
    for path in Path(args.claude_config_dir).glob("projects/*/%s.jsonl" % next(
            (line.get("session_id") for line in lines if line.get("session_id")), "-")):
        path.replace(out / "claude-transcript.jsonl")   # The signed-in profile keeps nothing of the run.
    return {"exit": done.returncode, "seconds": round(time.monotonic() - started, 1), "calls": calls,
            "final": final[-600:], "stderr": done.stderr.decode("utf-8", "replace")[-800:],
            "show_result": show_answer(lines)}


def show_answer(lines):
    """What ``angelo_show`` answered in a stream-json run: the first non-error result of a call to ``angelo_show``
    (matched by its ``tool_use_id``; break-it delta3 NIT-5) that parses to an object. Parsed, never matched as text: a
    result's content is a JSON string, so searching its ``json.dumps`` for ``"shown"`` found only escaped quotes and
    missed the answer (a Windows test machine, 2026-11-27)."""
    calls = {block.get("id") for line in lines if line.get("type") == "assistant"
             for block in (line.get("message") or {}).get("content") or []
             if isinstance(block, dict) and block.get("type") == "tool_use"
             and str(block.get("name", "")).endswith("angelo_show")
             and isinstance(block.get("id"), str) and block.get("id")}   # An id-less or blank-id call matches nothing.
    for line in lines:
        if line.get("type") != "user":
            continue
        for block in (line.get("message") or {}).get("content") or []:
            if (isinstance(block, dict) and block.get("type") == "tool_result" and not block.get("is_error")
                    and block.get("tool_use_id") in calls):
                found = _tool_json(block)   # An error result is never an answer, whatever it holds.
                if isinstance(found, dict):
                    return found
    return None


def _tool_json(block):
    """The JSON an angelo tool answered, from a tool_result block (its text content)."""
    content = block.get("content")
    texts = [item.get("text", "") for item in content if isinstance(item, dict)] if isinstance(content, list) else [content]
    for text in texts:
        try:
            return json.loads(text)
        except (TypeError, ValueError):
            continue
    return None


def show_truthful(claude, visible, front):
    """Claude Code ran angelo_show and was told exactly what the screen shows: ``shown`` is whether Angelo's window is
    visible and ``front`` whether it is the foreground window, both present and boolean."""
    told = claude.get("show_result") or {}
    return (claude.get("exit") == 0 and "angelo_show" in claude.get("calls", ()) and told.get("shown") is visible
            and told.get("front") is front)


def claude_show(args, python, launcher, state, environ, out, source, binary, step):
    """Claude Code asks for the window; ``shown`` and ``front`` it was told must be what the screen shows."""
    claude = run_claude(args, python, launcher, state, environ, out, source, SHOW_PROMPT)
    pids = set(angelo_pids(binary))
    visible, front = bool(visible_windows(pids)), front_pid() in pids
    step("claude_code_show_is_truthful", show_truthful(claude, visible, front), claude=claude, visible=visible,
         front=front, front_row=next(([pid, parent, exe] for pid, parent, exe in table() if pid == front_pid()), None),
         shot=screenshot(out, "claude-show"))
    step("claude_code_show_came_up", visible, front=front)   # In front or not, the window is up for the person.
    end_all(binary)


def phase_label(state, name):
    """A connected app of its own for one phase: an app's conversation keeps the mode it ended in as the floor of its
    next one (``external_settings.record_end``), so a phase after one that narrowed to Ask (or Claude Code's own
    run, which may) would wait for the person instead of editing (a Windows test machine, 2026-11-26)."""
    from angelo_agent.external_clients import AppRegistry
    return AppRegistry(state).connect("other", name)


def main():
    parser = argparse.ArgumentParser()
    for name in ("binary", "out"):
        parser.add_argument("--" + name, required=True)
    for name in ("connections-dir", "task-connection", "claude", "claude-config-dir"):
        parser.add_argument("--" + name)
    parser.add_argument("--claude-model", default="claude-opus-5-5")
    mode = parser.add_mutually_exclusive_group()   # --unbilled never runs a billed step (Codex 4d3230a0899).
    mode.add_argument("--unbilled", action="store_true", help="only the steps that need no model")
    mode.add_argument("--claude-show-only", action="store_true", help="only Claude Code's angelo_show (billed)")
    args = parser.parse_args()
    billed = not args.unbilled
    if billed and not (args.connections_dir and args.task_connection and args.claude and args.claude_config_dir):
        parser.error("--connections-dir, --task-connection, --claude and --claude-config-dir (or --unbilled)")
    binary, out = Path(args.binary).resolve(strict=True), Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    resources = max((path for path in binary.parent.glob("[0-9]*.[0-9]*") if (path / "scripts").is_dir()),
                    key=lambda path: [int(part) if part.isdigit() else -1 for part in path.name.split(".")])
    # The newest: a build folder reused across releases keeps older ones (Windows build6f, 12-04: 5.2 beside 5.3).
    sys.path.insert(0, str(resources / "scripts/addons_core"))
    store = None
    if billed:   # Angelo gets a store holding only the connection its agent uses (store_subset), checked as it is.
        import store_subset
        store = store_subset.subset(args.connections_dir, [args.task_connection], out / "store")
        isolation.check_billed([("claude-profile", args.claude_config_dir)], [str(store)])
    if angelo_pids(binary):
        sys.exit("An Angelo runs already: quit it first (a hidden session is refused while one runs).")
    state, config = out / "state", out / "config"
    environ = isolation.without_credentials(dict(os.environ))
    environ.update(ANGELO_CONNECTIONS_DIR=str(store or out / "connections"), ANGELO_STATE_DIR=str(state),
                   BLENDER_USER_CONFIG=str(config), ANGELO_HIDDEN_APP_LOG=str(out / "hidden-app.log"))
    os.environ.update({name: environ[name] for name in ("ANGELO_STATE_DIR", "BLENDER_USER_CONFIG")})
    with open(out / "access-on.log", "w") as access_log:   # The person's switch, in this check's own preferences.
        subprocess.run([str(binary), "--enable-event-simulate", "--python-expr", ACCESS_ON_FRESH], check=True,
                       timeout=180,
                       env=dict(environ, ANGELO_PROOF_ACCESS=str(out / "access.txt")), stdout=access_log,
                       stderr=subprocess.STDOUT)
    if not (out / "access.txt").is_file() or (out / "access.txt").read_text() != "True":
        sys.exit("App access could not be turned on in this check's preferences; see access-on.log.")
    wait_for(lambda: not angelo_pids(binary), 60)
    from angelo_agent.external_clients import AppRegistry
    label = phase_label(state, "proof-plain")   # Its own: never the floor Claude Code's run may leave.
    AppRegistry(state).connect("claude_code")
    launcher, python = resources / "scripts/angelo/angelo_mcp.py", sys.executable
    report, log = {"steps": []}, open(out / "launcher.log", "w")

    def step(name, ok, **facts):
        report["steps"].append(dict(facts, step=name, ok=bool(ok)))
        print(("PASS " if ok else "FAIL ") + name, json.dumps(facts, default=str)[:600], flush=True)
        (out / "report.json").write_text(json.dumps(report, indent=2, default=str))

    from check_mcp_hidden_window import fixture
    source = fixture(binary, out, environ)
    before = source.read_bytes()

    if args.claude_show_only:   # One small billed run: the real client's show, nothing else.
        claude_show(args, python, launcher, state, environ, out, source, binary, step)
        report["passed"], report["billed"] = all(entry["ok"] for entry in report["steps"]), True
        (out / "report.json").write_text(json.dumps(report, indent=2, default=str))
        return 0 if report["passed"] else 1

    # 1. Claude Code drives the whole session, watched.
    watch = Watch(binary) if billed else None
    if billed:
        claude_run(args, python, launcher, state, environ, out, source, before, watch, binary, step)

    # 2-4. The plain client: start-up time, drawing, the relayed card, show.
    plain(binary, python, launcher, environ, log, label, state, source, before, out, step, billed)
    report["passed"] = all(entry["ok"] for entry in report["steps"])
    report["billed"] = billed
    (out / "report.json").write_text(json.dumps(report, indent=2, default=str))
    return 0 if report["passed"] else 1


def claude_run(args, python, launcher, state, environ, out, source, before, watch, binary, step):
    claude = run_claude(args, python, launcher, state, environ, out, source)
    claude_watch = watch.stop()
    outputs = sorted(path.name for path in out.glob("proof.angelo-*.blend"))
    step("claude_code_drives_a_hidden_session", claude["exit"] == 0 and {"angelo_open_file", "angelo_send",
         "angelo_close_file"} <= set(claude["calls"]) and outputs and source.read_bytes() == before,
         claude=claude, outputs=outputs)
    step("claude_code_no_window_or_focus", claude_watch["samples"] > 0 and claude_watch["windows_on_screen"] == 0
         and claude_watch["frontmost"] == 0 and claude_watch["front_still"], **claude_watch)
    end_all(binary)
    for leftover in out.glob("proof.angelo-*.blend"):
        leftover.unlink()


def plain(binary, python, launcher, environ, log, label, state, source, before, out, step, billed):
    client = Client(python, launcher, environ, log, label, state)
    tools = {tool["name"] for tool in client.request("tools/list", {})["result"]["tools"]}
    step("tools", {"angelo_open_file", "angelo_show", "angelo_send", "angelo_read"} <= tools, tools=sorted(tools))
    watch = Watch(binary)
    started = time.monotonic()
    opened, _raw = client.call("angelo_open_file", {"file": str(source), "caps": {"usd": 2}})
    open_seconds = round(time.monotonic() - started, 2)
    pids = wait_for(lambda: session_pids(binary), 30)
    step("opened_hidden", opened.get("hidden") is True and len(pids) == 1, result=opened, pids=pids,
         open_seconds=open_seconds, shot=screenshot(out, "1-hidden"))
    if billed:
        client.call("angelo_send", {"message": SEND, "wait_seconds": 120})
        state_now = read_until(client, lambda s: s.get("turn") in ("idle", "done", "ended"), 240)
        step("turn", (state_now.get("session") or {}).get("hidden") is True
             and not any(row.get("role") == "error" for row in state_now.get("rows") or ()), state=state_now)
    else:   # No conversation yet, so angelo_read has no session block: the file status and the lock record say it.
        status, _raw = client.call("angelo_file_status")
        record = session_record(state)
        step("session_reported", status.get("hidden") is True and record.get("pid") in pids
             and bool(record.get("session")), status=status, record_pid=record.get("pid"))
    _view, raw = client.call("angelo_viewport")
    image = next((part for part in raw.get("content") or () if part.get("type") == "image"), None)
    if image:
        (out / "2-viewport-hidden.png").write_bytes(base64.b64decode(image["data"]))
    step("draws_while_hidden", image is not None and len(image.get("data", "")) > 4000,
         bytes=image and len(image["data"]))
    if billed:
        narrowed, _raw = client.call("angelo_settings", {"approval": "ASK"})
        step("narrowed_to_ask", narrowed.get("approval") == "ASK", result=narrowed)
        client.call("angelo_send", {"message": SCRIPT_SEND.format(x=2), "wait_seconds": 0})
        state_now = read_until(client, lambda s: isinstance(s.get("approval"), dict) and s["approval"].get("card"),
                               240)
        approval = state_now.get("approval") or {}
        step("relayed_read_only", bool(approval.get("card")) and "digest" not in json.dumps(approval),
             approval=approval)
        approve, _raw = client.call("angelo_answer_approval", {"card": approval.get("card", ""), "answer": "approve"})
        step("approve_needs_person", approve.get("code") == "needs_person", result=approve)
        declined, _raw = client.call("angelo_answer_approval", {"card": approval.get("card", ""), "answer": "decline"})
        step("decline", declined.get("declined") is True, result=declined)
    else:
        time.sleep(30)   # window: the hidden app idles while sampled (its start-up, ticks and saves run meanwhile)
    hidden_watch = watch.stop()
    step("no_window_or_focus_while_hidden", hidden_watch["samples"] > 0 and hidden_watch["windows_on_screen"] == 0
         and hidden_watch["frontmost"] == 0 and hidden_watch["front_still"], **hidden_watch)
    if billed:
        client.call("angelo_send", {"message": SCRIPT_SEND.format(x=3), "wait_seconds": 0})
        read_until(client, lambda s: isinstance(s.get("approval"), dict) and s["approval"].get("card"), 240)
    shown, _raw = client.call("angelo_show")
    up = wait_for(lambda: visible_windows(set(pids)) and front_pid() in pids, 10, 0.25)
    front = front_pid()   # Which process holds the foreground, by name and parent, when it is not the session.
    front_row = next(([pid, parent, exe] for pid, parent, exe in table() if pid == front), None)
    step("shown", shown.get("shown") is True and bool(up), result=shown, front=front, front_row=front_row,
         shot=screenshot(out, "3-shown-with-card"))
    step("show_reports_front_truthfully", shown.get("front") is (front in pids), told=shown.get("front"),
         actual=front in pids)   # Break-it SHOULD-1: never claimed in front when it isn't.
    client.end()
    step("shown_window_outlives_the_launcher", wait_for(lambda: pids[0] in session_pids(binary), 5))
    end_all(binary)

    # 5. Close saves beside the source.
    for leftover in out.glob("proof.angelo-*.blend"):
        leftover.unlink()   # The shown window's copy is the person's; this step starts clean.
    client = Client(python, launcher, environ, log, phase_label(state, "proof-close"), state)
    client.call("angelo_open_file", {"file": str(source)})
    if billed:
        client.call("angelo_send", {"message": SEND, "wait_seconds": 120})
        read_until(client, lambda s: s.get("turn") in ("idle", "done", "ended"), 240)
    closed, _raw = client.call("angelo_close_file")
    gone = wait_for(lambda: not angelo_pids(binary), 90)
    client.end()
    outputs = sorted(path.name for path in out.glob("proof.angelo-*.blend"))
    # Billed: the edits are saved beside the source. Unbilled: the unedited copy is removed, nothing is left.
    step("close_saves_beside_the_source" if billed else "close_ends_and_leaves_no_unedited_copy",
         gone and bool(edited(out, before)) == billed and (billed or not outputs) and source.read_bytes() == before,
         closed=closed, outputs=outputs)

    # 6. The person's own launch reveals the session: the app itself, and the launcher the Start menu runs.
    for name, program in (("person_launch_reveals", binary),
                          ("start_menu_launch_reveals", binary.with_name(binary.stem + "-launcher.exe"))):
        client = Client(python, launcher, environ, log, label, state)
        client.call("angelo_open_file", {"file": str(source)})
        hidden = wait_for(lambda: session_record(state).get("session") and session_record(state)["pid"], 60)
        time.sleep(5)
        with open(out / (name + ".log"), "wb") as launch_log:   # The person's launch's own output (hand_over).
            person = subprocess.Popen([str(program)], env=environ, stdout=launch_log, stderr=subprocess.STDOUT)
        up = wait_for(lambda: hidden and visible_windows({hidden}), 60, 0.5)
        revealed = wait_for(lambda: session_record(state).get("pid") == hidden
                            and not session_record(state).get("session"), 30, 0.5)
        ended = wait_for(lambda: person.poll() is not None, 60)
        step(name, program.is_file() and bool(up) and bool(revealed) and bool(ended) and hidden in angelo_pids(binary),
             hidden_pid=hidden, launch_exit=person.poll(), pids=angelo_pids(binary), shot=screenshot(out, "4-" + name))
        client.end()
        end_all(binary)

    # 7. A one-minute time cap ends the session with its edits saved.
    for leftover in out.glob("proof.angelo-*.blend"):
        leftover.unlink()
    client = Client(python, launcher, environ, log, phase_label(state, "proof-cap"), state)
    client.call("angelo_open_file", {"file": str(source), "caps": {"minutes": 1}})
    if billed:
        client.call("angelo_send", {"message": SEND, "wait_seconds": 50})
    gone = wait_for(lambda: not angelo_pids(binary), 150)
    client.end()   # The launcher removes an unedited copy when it lets the session go.
    outputs = sorted(path.name for path in out.glob("proof.angelo-*.blend"))
    step("cap_ends_and_saves" if billed else "cap_ends", gone and bool(edited(out, before)) == billed
         and (billed or not outputs), outputs=outputs)
    end_all(binary)


if __name__ == "__main__":
    sys.exit(main())
