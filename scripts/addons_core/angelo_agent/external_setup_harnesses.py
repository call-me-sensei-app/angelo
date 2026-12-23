# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""External AI apps (MCP) config paths, snippets and discovery for local coding harnesses.

Split from ``external_setup`` (500-line cap). Covers DeepSeek Harness (``dsh``),
Qwen Code (``qwen``), MiniMax Code (``mcode``) and Kimi Code (``kimi``). Pure stdlib, no ``bpy``.
"""

import json
import os
from pathlib import Path

SERVER = "angelo"
TOOL_TIMEOUT_MS = 900_000   # Matches external_mcp.CALL_DEADLINE (900 s) for human approvals and long jobs.

HARNESS_APPS = frozenset({"deepseek_harness", "qwen_code", "minimax_code", "kimi_code"})
JSON_HARNESS_APPS = frozenset({"qwen_code", "minimax_code", "kimi_code"})
CLI_NAMES = {"deepseek_harness": "dsh", "qwen_code": "qwen", "minimax_code": "mcode", "kimi_code": "kimi"}


def _home(home):
    return Path(home) if home is not None else Path.home()


def settings_file(app, home, environ):
    """MCP settings path for ``app``, or None when ``app`` is not a harness app."""
    if app == "deepseek_harness":
        root = Path(environ.get("DSH_HOME") or _home(home) / ".dsh")
        return root / "profiles" / "web" / "cordis.patch.yml"
    if app == "qwen_code":
        return _home(home) / ".qwen" / "settings.json"
    if app == "minimax_code":
        root = Path(environ.get("MINIMAX_DATA_DIR") or _home(home) / ".minimax")
        return root / "mcp.json"
    if app == "kimi_code":
        root = Path(environ.get("KIMI_CODE_HOME") or _home(home) / ".kimi-code")
        return root / "mcp.json"
    return None


def config_dir(app, home, environ):
    """Top-level configuration directory indicating ``app`` has been initialized on this machine."""
    if app == "deepseek_harness":
        return Path(environ.get("DSH_HOME") or _home(home) / ".dsh")
    if app == "qwen_code":
        return _home(home) / ".qwen"
    if app == "minimax_code":
        return Path(environ.get("MINIMAX_DATA_DIR") or _home(home) / ".minimax")
    if app == "kimi_code":
        return Path(environ.get("KIMI_CODE_HOME") or _home(home) / ".kimi-code")
    return None


def installed(app, home, environ, platform, which, find_cli):
    """Whether ``app`` appears installed (CLI found or config folder present)."""
    cli = CLI_NAMES.get(app)
    folder = config_dir(app, home, environ)
    return bool(cli and find_cli(cli, which, environ, platform)) or bool(folder and folder.is_dir())


def json_entry(app, command, args):
    """JSON ``mcpServers.angelo`` entry with each harness's approval-safe timeout field."""
    entry = {"command": command, "args": args}
    if app == "kimi_code":
        entry["toolTimeoutMs"] = TOOL_TIMEOUT_MS
    elif app in ("qwen_code", "minimax_code"):
        entry["timeout"] = TOOL_TIMEOUT_MS
    return entry


def dsh_yaml_snippet(command, args, server=SERVER):
    """Ready-to-paste ``cordis.patch.yml`` YAML block for ``@deepseek-ai/dsh-mcp-client``."""
    quoted_command = json.dumps(str(command), ensure_ascii=False)
    lines = [
        "- insert:",
        f"    - id: mcp-{server}",
        "      name: '@deepseek-ai/dsh-mcp-client'",
        "      config:",
        f"        serverName: {server}",
        "        transport: stdio",
        f"        command: {quoted_command}",
        "        args:",
    ]
    for arg in args:
        lines.append(f"          - {json.dumps(str(arg), ensure_ascii=False)}")
    lines.append(f"        toolCallTimeoutMs: {TOOL_TIMEOUT_MS}")
    return "\n".join(lines) + "\n"


def snippet(app, command, args, server=SERVER):
    """Copy Setup text for ``app``, or None if ``app`` is handled by ``external_setup`` directly."""
    if app == "deepseek_harness":
        return dsh_yaml_snippet(command, args, server=server)
    if app in JSON_HARNESS_APPS:
        return json.dumps({"mcpServers": {server: json_entry(app, command, args)}}, indent=2)
    return None
