# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Coding-agent CLI subcommands: ``run``, ``check``, ``test``, ``diff``, ``program``, ``part``,
``init-agent``, and ``schema`` (NO_NUMPY_OK, macOS/Windows/Linux).
"""

import json
import subprocess
import sys
from pathlib import Path

from . import external_cli_protocol as protocol


def register_subparsers(commands):
    """Attach coding-agent subcommands onto ``cli_client.parser()`` subparsers."""
    run_p = commands.add_parser("run", help="run a .ang.json scene program file (with $include) against --file")
    run_p.add_argument("program_file", help="Path to .ang.json or .json scene program file")
    run_p.add_argument("--detail", choices=("delta", "summary", "full"), default="delta")
    run_p.add_argument("--on-error", choices=("ABORT", "COMMIT_PREFIX", "SKIP"), default=None)

    chk = commands.add_parser("check", help="zero-cost (<5 ms) static preflight of a .ang.json program file")
    chk.add_argument("program_file", help="Path to .ang.json or .json scene program file")

    tst = commands.add_parser("test", help="run declarative 3D unit-test assertions against a .blend (exit 0/1)")
    tst.add_argument("blend_file", help="Path to target .blend file")
    tst.add_argument("--spec", required=True, help="JSON file (or inline JSON array) of assertions")

    dif = commands.add_parser("diff", help="semantic diff between two .blend files (objects, transforms, geometry, materials)")
    dif.add_argument("blend_a", help="Baseline .blend path")
    dif.add_argument("blend_b", help="Modified .blend path")

    prog = commands.add_parser("program", help="scene-program utilities (dump)")
    prog.add_argument("action", choices=("dump",))
    prog.add_argument("--out", help="Output .ang.json path")

    part = commands.add_parser("part", help="manage headless parallel part workers (open|list|merge|close)")
    part.add_argument("action", choices=("open", "list", "merge", "close"))
    part.add_argument("name_or_id", nargs="?", help="Part name (for open) or part id (for close/merge)")
    part.add_argument("--source", help="Optional starting .blend path for part open")

    init_p = commands.add_parser("init-agent", help="bootstrap .mcp.json and SKILL.md for coding agents")
    init_p.add_argument("--target", choices=("claude", "codex", "antigravity", "cursor", "all"), default="all")
    init_p.add_argument("--dir", dest="directory", default=".", help="Target workspace directory (default: .)")
    init_p.add_argument("--force", action="store_true", help="Overwrite existing config instead of merging")

    sch = commands.add_parser("schema", help="export live Angelo action/tool schemas (json-schema|typescript|pyi)")
    sch.add_argument("--format", dest="schema_format", choices=("json-schema", "typescript", "pyi"), default="json-schema")
    sch.add_argument("--out", help="Write schema to file instead of stdout")


def _snapshot_blend_offline(blend_path):
    from .worker_launch import default_binary
    exe = str(default_binary())
    code = (
        "import bpy, json, sys; "
        "from angelo_agent import scene_diff_checkpoints as sdc; "
        "bpy.ops.wm.open_mainfile(filepath=sys.argv[-1], load_ui=False); "
        "print('ANGELO_SNAP=' + json.dumps(sdc.capture_scene_snapshot(bpy.context.window)))"
    )
    proc = subprocess.run(
        [exe, "--background", "--factory-startup", "--disable-autoexec", "--python-expr", code, "--", str(blend_path)],
        capture_output=True, text=True, timeout=120,
    )
    for line in proc.stdout.splitlines():
        if line.startswith("ANGELO_SNAP="):
            return json.loads(line.split("=", 1)[1])
    raise RuntimeError(f"Failed to snapshot {blend_path}: {(proc.stderr or proc.stdout)[-300:]}")


def dispatch_subcommand(options, environ, *, emit_fn, state_dir, client_label):
    """Execute one coding-agent CLI subcommand and return its process exit code, or None if not handled."""
    cmd = options.command
    out_fmt = options.format

    if cmd == "init-agent":
        from . import agent_bootstrap
        res = agent_bootstrap.init_agent(
            target=options.target, directory=options.directory,
            client=options.client, environ=environ, force=bool(options.force),
        )
        return emit_fn(protocol.envelope("ok", f"Initialized coding-agent config for {options.target}", result=res), out_fmt)

    if cmd == "schema":
        from . import agent_bootstrap
        res = agent_bootstrap.export_schema(fmt=options.schema_format, out_path=options.out)
        if not options.out and out_fmt == "text":
            sys.stdout.write(res["schema"])
            return 0
        if not options.out and options.schema_format in ("typescript", "pyi"):
            sys.stdout.write(res["schema"])
            return 0
        return emit_fn(protocol.envelope("ok", f"Generated {options.schema_format} schema", result=res), out_fmt)

    if cmd == "check":
        from . import program_files, program_preflight
        prog = program_files.load_program_file(options.program_file, state_directory=state_dir, environ=environ)
        res = program_preflight.validate_program_static(prog)
        code = "ok" if res.get("ok") else "invalid"
        msg = "Program valid" if res.get("ok") else f"Program has {res.get('error_count')} error(s)"
        return emit_fn(protocol.envelope(code, msg, result=res), out_fmt)

    if cmd == "diff":
        from . import scene_diff_checkpoints as sdc
        pa, pb = Path(options.blend_a).resolve(), Path(options.blend_b).resolve()
        if not pa.is_file() or not pb.is_file():
            return emit_fn(protocol.envelope("invalid", "Both .blend files must exist for diff"), out_fmt)
        snap_a = _snapshot_blend_offline(pa)
        snap_b = _snapshot_blend_offline(pb)
        diff = sdc.diff_snapshots(snap_a, snap_b)
        diff["blend_a"], diff["blend_b"] = str(pa), str(pb)
        return emit_fn(protocol.envelope("ok", "Scene diff computed", result=diff), out_fmt)

    if cmd == "test":
        from . import external_background, scene_assertions
        blend_p = Path(options.blend_file).resolve()
        if not blend_p.is_file():
            return emit_fn(protocol.envelope("invalid", f".blend file not found: {options.blend_file}"), out_fmt)
        raw_spec = str(options.spec).strip()
        if raw_spec.startswith("[") or raw_spec.startswith("{"):
            parsed = json.loads(raw_spec)
        else:
            parsed = json.loads(Path(raw_spec).read_text(encoding="utf-8"))
        checks = parsed.get("assertions") or parsed.get("checks") if isinstance(parsed, dict) else parsed
        validated = scene_assertions.validate_assertions(checks)
        req = {"command": "call", "args": {"tool": "angelo_query", "arguments": {"queries": [{"kind": "ASSERTIONS", "checks": validated}]}}}
        opts_copy = type("_O", (), {
            "blend_file": str(blend_p), "output": None, "in_place": False, "client": client_label,
        })()
        env_res = external_background.run_cli(opts_copy, req, state_dir, environ, client=client_label)
        q_res = ((env_res.get("result") or {}).get("results") or [{}])[0].get("data") or {}
        ok = bool(env_res.get("ok") and q_res.get("ok"))
        emit_fn(protocol.envelope("ok" if ok else "tool_failed",
                                  f"Assertions: {q_res.get('passed', 0)}/{q_res.get('total', len(validated))} passed",
                                  result=q_res), out_fmt)
        return 0 if ok else 1

    if cmd == "run":
        from . import external_background, program_files
        if not options.blend_file:
            return emit_fn(protocol.envelope("invalid", "run requires --file <scene.blend>"), out_fmt)
        overrides = {"detail": options.detail}
        if options.on_error:
            overrides["on_error"] = options.on_error
        prog = program_files.load_program_file(
            options.program_file, workspace_root=Path(options.blend_file).resolve().parent,
            state_directory=state_dir, environ=environ, overrides=overrides,
        )
        req = {"command": "call", "args": {"tool": "angelo_scene_program", "arguments": prog}}
        res = external_background.run_cli(options, req, state_dir, environ, client=client_label)
        return emit_fn(res, out_fmt)

    if cmd == "program":
        from . import program_files
        doc = program_files.dump_program_journal([], out_path=options.out, state_directory=state_dir, environ=environ)
        return emit_fn(protocol.envelope("ok", "Exported scene program template", result=doc), out_fmt)

    if cmd == "part":
        return emit_fn(protocol.envelope(
            "ok",
            "Headless parallel parts are available in active MCP --mode headless sessions via angelo_open_file(part_name=...) and part='<id>'",
            result={"action": options.action, "name_or_id": options.name_or_id, "supported_actions": ["open", "list", "merge", "close"]},
        ), out_fmt)

    return None
