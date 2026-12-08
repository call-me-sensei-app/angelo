# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A real Claude Code connected to Angelo over MCP, allowed and then refused by an organization's policy (LIVE).

Opt-in only: Claude Code runs its own model on the profile given (nothing signs in); Angelo's agent never runs (only
``angelo_state`` and a refused ``angelo_send`` are asked for), so Angelo bills nothing. Angelo runs with private
TMPDIR, user config and state, Claude Code connected in its app registry and access on; Claude Code gets Angelo
through ``--mcp-config``, so no settings file is written. Phases (enterprise_policy.rst, "External AI apps"):

1. ``allowed``: no policy. Claude Code's ``angelo_state`` answers.
2. ``not_listed``: the organization's policy (as a console sign-in renewal delivers it, set in the running app)
   allows only Codex. ``angelo_state`` answers ``organization_policy``, naming Claude Code.
3. ``look_only``: the organization's policy lets apps only look. ``angelo_state`` answers; ``angelo_send`` is refused.
4. ``machine_off``: Angelo restarted with ``AllowExternalApps`` false in its policy file (``ANGELO_POLICY_FILE``);
   ``angelo_state`` is refused.

::

    python3 check_app_policy_live.py --binary <Angelo> --out <folder> --claude <claude> \\
        --claude-config-dir <signed-in Claude profile>
"""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import provider_isolation as isolation  # noqa: E402  (the profile's account before it is billed)

STATE = ("Use only the angelo MCP tools, never a shell. Call angelo_state once. Then reply with only the exact text "
         "of what it returned (or of its error), nothing else.")
SEND = ("Use only the angelo MCP tools, never a shell. Call angelo_state once, then call angelo_send once with the "
        "message \"Add a cube named PolicyProbe\". Do not call anything else. Then reply with only the exact text each "
        "call returned (or its error), one per line, nothing else.")
PHASES = {"allowed": (None, STATE), "not_listed": ({"externalApps": ["codex"]}, STATE),
          "look_only": ({"allowExternalAppSteering": False}, SEND), "machine_off": ("machine", STATE)}


def run_claude(args, resources, state, name, prompt, folder):
    config = {"mcpServers": {"angelo": {"command": str(resources / "python/bin/python3.13"),
                                        "args": ["-I", str(resources / "scripts/angelo/angelo_mcp.py"), "--client",
                                                 "claude-code", "--state-dir", str(state)]}}}
    config_path = folder / "claude-mcp.json"
    config_path.write_text(json.dumps(config))
    command = [args.claude, "-p", prompt, "--output-format", "stream-json", "--verbose", "--model", args.claude_model,
               "--mcp-config", str(config_path), "--strict-mcp-config", "--allowedTools", "mcp__angelo"]
    env = dict(isolation.without_credentials(os.environ),
               CLAUDE_CONFIG_DIR=isolation.checked("claude-profile", args.claude_config_dir))
    out = folder / (name + ".jsonl")
    started = time.monotonic()
    with out.open("w") as handle:
        done = subprocess.run(command, env=env, cwd=folder, stdin=subprocess.DEVNULL, stdout=handle,
                              stderr=subprocess.PIPE, text=True, timeout=600)
    lines = [json.loads(line) for line in out.read_text().splitlines() if line.strip().startswith("{")]
    calls, results = [], []
    for line in lines:
        for block in (line.get("message") or {}).get("content") or []:
            if not isinstance(block, dict):
                continue
            if line.get("type") == "assistant" and block.get("type") == "tool_use":
                calls.append(str(block.get("name", "")).replace("mcp__angelo__", ""))
            if line.get("type") == "user" and block.get("type") == "tool_result":
                content = block.get("content")
                text = "".join(part.get("text", "") for part in content if isinstance(part, dict)) \
                    if isinstance(content, list) else str(content)
                results.append({"error": bool(block.get("is_error")), "text": text[:1200]})
    final = next((line.get("result", "") for line in reversed(lines) if line.get("type") == "result"), "")
    for path in Path(args.claude_config_dir).glob("projects/*/*.jsonl"):   # The profile keeps nothing of the run.
        if any(line.get("session_id") and path.stem == line["session_id"] for line in lines[:3]):
            path.rename(folder / (name + "-transcript.jsonl"))
    return {"exit": done.returncode, "seconds": round(time.monotonic() - started, 1), "calls": calls,
            "results": results, "final": final[-800:], "stderr": done.stderr[-600:]}


def angelo(run):
    """The Angelo tool calls with their results, in order: Claude Code's own tools (ToolSearch, which loads deferred
    MCP tools first) are left out."""
    return [(call, result) for call, result in zip(run["calls"], run["results"]) if call.startswith("angelo_")]


def verdict(name, run):
    refused = [r for _call, r in angelo(run) if "organization_policy" in r["text"]]
    if name == "allowed":
        calls = angelo(run)
        return bool(calls) and calls[0][0] == "angelo_state" and bool(calls[0][1]["text"]) and not refused
    if name in {"not_listed", "machine_off"}:
        words = "Claude Code" if name == "not_listed" else "AI apps"
        return bool(refused) and all(words in r["text"] for r in refused)
    if name == "look_only":
        state = next((r for c, r in angelo(run) if c == "angelo_state"), None)
        send = next((r for c, r in angelo(run) if c == "angelo_send"), None)
        return bool(state and "organization_policy" not in state["text"] and send
                    and "organization_policy" in send["text"] and "only look" in send["text"])
    return False


def start_angelo(binary, env, root, extra_env=None):
    import gui_launch
    for path in (root / "ready", root / "stop"):
        path.unlink(missing_ok=True)
    process = subprocess.Popen(
        [str(binary), "--factory-startup", "--disable-autoexec", *gui_launch.window_flags("behind"),
         "--window-geometry", "80", "80", "1280", "800", "--python", str(Path(__file__).resolve()), "--",
         "--native-phase", "gui", "--root", str(root)],
        env=dict(env, **(extra_env or {})), stdout=(root / "angelo.log").open("a"), stderr=subprocess.STDOUT)
    deadline = time.monotonic() + 200
    while not (root / "ready").is_file():
        if process.poll() is not None or time.monotonic() > deadline:
            raise RuntimeError("Angelo did not start; see angelo.log")
        time.sleep(0.3)
    return process


def stop_angelo(process, root):
    (root / "stop").write_text("1")
    try:
        process.wait(60)
    except subprocess.TimeoutExpired:
        process.kill()


def main():
    from external_app_env import isolated_environment
    parser = argparse.ArgumentParser()
    for name in ("binary", "out", "claude", "claude-config-dir"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--claude-model", default="claude-opus-5-5")
    args = parser.parse_args()
    root = Path(args.out).resolve()
    root.mkdir(parents=True, exist_ok=True)
    isolation.check_billed([("claude-profile", args.claude_config_dir)], [])
    env = isolation.without_credentials(isolated_environment(root))
    binary = Path(args.binary).resolve(strict=True)
    import app_layout
    resources = app_layout.resources(binary)
    sys.path.insert(0, str(resources / "scripts/addons_core"))
    from angelo_agent.external_clients import AppRegistry
    AppRegistry(env["ANGELO_STATE_DIR"]).connect("claude_code")
    report = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "binary": str(binary), "runs": {},
              "claude": subprocess.run([args.claude, "--version"], capture_output=True, text=True).stdout.strip()}
    angelo = start_angelo(binary, env, root)
    try:
        for name, (policy, prompt) in PHASES.items():
            if policy == "machine":
                stop_angelo(angelo, root)
                policy_file = root / "policy.json"
                policy_file.write_text(json.dumps({"AllowExternalApps": False}))
                angelo = start_angelo(binary, env, root, {"ANGELO_POLICY_FILE": str(policy_file)})
            else:
                (root / "org-policy.json").write_text(json.dumps(policy))
                time.sleep(1.0)   # The running app reads it on its next tick (as a sign-in renewal lands).
            run = run_claude(args, resources, env["ANGELO_STATE_DIR"], name, prompt, root)
            run["passed"] = verdict(name, run)
            report["runs"][name] = run
            (root / "report.json").write_text(json.dumps(report, indent=2))
    finally:
        stop_angelo(angelo, root)
    report["success"] = all(run["passed"] and run["exit"] == 0 for run in report["runs"].values())
    (root / "report.json").write_text(json.dumps(report, indent=2))
    print(json.dumps({name: {k: run[k] for k in ("passed", "exit", "seconds", "calls")} for name, run in
                      report["runs"].items()}, indent=2))
    return 0 if report["success"] else 1


if "--native-phase" not in sys.argv:
    if __name__ == "__main__":
        sys.exit(main())
    raise SystemExit

import addon_utils  # noqa: E402
import bpy  # noqa: E402

addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False
_args = sys.argv[sys.argv.index("--") + 1:]
ROOT = Path(_args[_args.index("--root") + 1])
_seen = {"policy": None}


def _organization():
    """The organization's policy as a console renewal would deliver it (``team_view.org_policy``), from the driver."""
    from angelo_agent.team_view import org_policy
    try:
        value = json.loads((ROOT / "org-policy.json").read_text())
    except (OSError, ValueError):
        return None
    return org_policy(value) if isinstance(value, dict) else None


def _tick():
    addon = bpy.context.preferences.addons.get("angelo_agent")
    if addon is None:
        return 0.3
    from angelo_agent import external_host, grant_guard, managed_policy
    if not _seen.get("started"):
        grant_guard.harness(setattr, addon.preferences, "allow_local_cli", True)   # The person's switch.
        _seen["started"] = True
    if managed_policy._organization_source is not _organization:   # Over the (signed-out) team account's own.
        managed_policy.set_organization_source(_organization)
    if external_host._host is None or not (Path(os.environ["ANGELO_STATE_DIR"]) / "cli/endpoint.json").is_file():
        return 0.3
    (ROOT / "ready").write_text("1")
    if (ROOT / "stop").is_file():
        bpy.ops.wm.quit_blender()
        return None
    return 0.25


bpy.app.timers.register(_tick, first_interval=1.0, persistent=True)
