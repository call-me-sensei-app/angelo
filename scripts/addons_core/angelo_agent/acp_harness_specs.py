# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Local ACP coding-agent harness definitions and confinement builders. No bpy.

Each harness uses the user's locally installed CLI profile over Agent Client Protocol v1
with Angelo's authenticated loopback HTTP MCP tool server (``antigravity_mcp.ToolServer``).
Built-in CLI shell, file, web, and subagent tools are disabled per launch so every 3D action
stays inside Angelo's controller, approval, Undo, and script-review boundary.
"""

import os
from pathlib import Path

from . import cli_runtime, owned_paths, runtime_environment

# Built-in tool plugin IDs in @deepseek-ai/dsh-base (0.3.0-rc.5) disabled for Angelo ACP sessions.
DSH_DISABLED_PLUGINS = (
    "hmr", "session-title-llm", "tool-plugin-manager", "tool-bash", "tool-pwsh", "tool-jobs",
    "tool-fs", "tool-fs-search", "tool-str-replace-editor", "tool-skill", "tool-subagent",
    "tool-subagent-fork", "tool-subagent-control", "tool-agent-team", "tool-workflow", "tool-web",
    "tool-todo", "tool-goal", "tool-ask-user", "tool-schedule", "tool-present", "tool-cordis",
    "tool-workspace-dependencies", "skill", "skill-filesystem", "upstream-skills",
)

# Built-in tools in @qwen-code/qwen-code (0.31.1) excluded in Angelo ACP sessions.
QWEN_EXCLUDED_TOOLS = (
    "exec", "read_file", "zoom_image", "write_file", "edit", "notebook_edit", "glob", "grep_search",
    "run_shell_command", "list_directory", "read_mcp_resource", "web_fetch", "web_search",
    "image_gen", "video_gen", "display_image", "todo_write", "save_memory", "manage_memory",
    "search_memory", "lsp", "cron_create", "cron_list", "cron_delete", "loop_wakeup",
    "create_sub_session", "list_sub_sessions", "wait_sub_sessions", "agent", "list_agents",
    "task_stop", "task_create", "task_update", "task_list", "team_create", "team_delete",
    "team_plan_approval", "request_shutdown", "send_message", "skill", "monitor", "autofix_pr",
    "enter_plan_mode", "exit_plan_mode", "ask_user_question", "ask_user_question_async",
    "wait_for_user_input", "mcp_events", "subscribe_mcp_event", "advisor", "enter_worktree",
    "exit_worktree", "workflow", "artifact", "record_artifact", "record_source", "report_findings",
    "get_goal", "update_goal", "propose_goal",
)

# Built-in tools in MoonshotAI/kimi-code (2.11.0) disabled via KIMI_CODE_TOOLS_DISABLED (never written to config.toml).
KIMI_DISABLED_TOOLS = (
    "Bash", "Read", "Write", "Edit", "Glob", "Grep", "ReadMediaFile", "WebSearch", "FetchURL",
    "Agent", "AgentSwarm", "Skill", "AskUserQuestion", "NotifyUser", "SetTodoList", "TodoList",
    "TaskList", "TaskOutput", "TaskStop", "WaitFor", "CronCreate", "CronList", "CronDelete",
    "ExitPlanMode", "CreateGoal", "GetGoal", "SetGoalBudget", "UpdateGoal",
)

HARNESS_MODES = ("deepseek_harness", "qwen_code", "minimax_code", "kimi_code")

HARNESSES = {
    "deepseek_harness": {
        "mode": "deepseek_harness",
        "provider": "DEEPSEEK",
        "cli": "dsh",
        "name": "DeepSeek Harness",
        "connect_status": "Connected to DeepSeek Harness",
        "pref_path": "deepseek_harness_path",
        "workspace_dir": "deepseek-harness",
        "agent_names": ("deepseek-harness-acp", "deepseek-harness", "dsh"),
        "docs": "https://github.com/deepseek-ai/deepseek-harness",
        "login_hint": "dsh",
        "install": "npm install -g @deepseek-ai/dsh",
        "linux_install": "npm install -g @deepseek-ai/dsh",
        "windows_install": "npm install -g @deepseek-ai/dsh",
        "update": "npm install -g @deepseek-ai/dsh@latest",
        "linux_update": "npm install -g @deepseek-ai/dsh@latest",
        "extra_dirs": (".dsh/bin",),
        "pin_config": (),
    },
    "qwen_code": {
        "mode": "qwen_code",
        "provider": "QWEN",
        "cli": "qwen",
        "name": "Qwen Code",
        "connect_status": "Connected to Qwen Code",
        "pref_path": "qwen_code_path",
        "workspace_dir": "qwen-code",
        "agent_names": ("qwen-code", "qwen"),
        "docs": "https://github.com/QwenLM/qwen-code",
        "login_hint": "qwen",
        "install": "npm install -g @qwen-code/qwen-code, or brew install qwen-code",
        "linux_install": "npm install -g @qwen-code/qwen-code",
        "windows_install": "npm install -g @qwen-code/qwen-code",
        "update": "npm install -g @qwen-code/qwen-code@latest",
        "linux_update": "npm install -g @qwen-code/qwen-code@latest",
        "extra_dirs": (".qwen/bin",),
        "pin_config": (("mode", "default"),),
    },
    "minimax_code": {
        "mode": "minimax_code",
        "provider": "MINIMAX",
        "cli": "mcode",
        "name": "MiniMax Code",
        "connect_status": "Connected to MiniMax Code",
        "pref_path": "minimax_code_path",
        "workspace_dir": "minimax-code",
        "agent_names": ("minimax-code", "mcode"),
        "docs": "https://github.com/MiniMax-AI/minimax-code",
        "login_hint": "mcode login",
        "install": "npm install -g @minimax-ai/code",
        "linux_install": "npm install -g @minimax-ai/code",
        "windows_install": "npm install -g @minimax-ai/code",
        "update": "mcode update, or npm install -g @minimax-ai/code@latest",
        "linux_update": "mcode update, or npm install -g @minimax-ai/code@latest",
        "extra_dirs": (".minimax/bin",),
        "pin_config": (("permissionMode", "ask"),),
    },
    "kimi_code": {
        "mode": "kimi_code",
        "provider": "KIMI",
        "cli": "kimi",
        "name": "Kimi Code",
        "connect_status": "Connected to Kimi Code",
        "pref_path": "kimi_code_path",
        "workspace_dir": "kimi-code",
        "agent_names": ("kimi code cli", "kimi-code", "kimi"),
        "docs": "https://github.com/MoonshotAI/kimi-code",
        "login_hint": "kimi",
        "install": "curl -fsSL https://code.kimi.com/kimi-code/install.sh | bash",
        "linux_install": "curl -fsSL https://code.kimi.com/kimi-code/install.sh | bash",
        "windows_install": "irm https://code.kimi.com/kimi-code/install.ps1 | iex",
        "update": "kimi upgrade",
        "linux_update": "kimi upgrade",
        "extra_dirs": (".kimi-code/bin", ".kimi/bin"),
        "pin_config": (("mode", "default"),),
    },
}

CLI_BY_MODE = {mode: spec["cli"] for mode, spec in HARNESSES.items()}
MODE_BY_CLI = {spec["cli"]: mode for mode, spec in HARNESSES.items()}
PREF_PATHS = tuple(spec["pref_path"] for spec in HARNESSES.values())


def is_harness_mode(mode):
    return mode in HARNESSES


def spec_for(mode):
    return HARNESSES[mode]


def dsh_patch_yaml():
    """Cordis patch disabling all built-in DeepSeek Harness tool plugins for Angelo ACP sessions."""
    lines = ["# Managed by Angelo: keep ACP tool execution strictly inside Angelo's MCP tool server."]
    for plugin_id in DSH_DISABLED_PLUGINS:
        lines.append(f"- id: {plugin_id}\n  disabled: true")
    return "\n".join(lines) + "\n"


def _write_private_patch(workspace):
    patch_file = Path(workspace) / "angelo-acp-patch.yml"
    owned_paths.require_writable(patch_file)
    patch_file.write_text(dsh_patch_yaml(), encoding="utf-8")
    if os.name != "nt":
        os.chmod(patch_file, 0o600)
    return patch_file


def launch_command(mode, program, workspace):
    """Build the confined CLI argv for ``mode`` without mutating the user's global profile."""
    if mode == "deepseek_harness":
        patch_file = _write_private_patch(workspace)
        return [program, "--profile", "acp", "--patch", str(patch_file)]
    if mode == "qwen_code":
        return [program, "--acp", "--exclude-tools", ",".join(QWEN_EXCLUDED_TOOLS)]
    if mode == "minimax_code":
        return [program, "acp", "--no-ptc"]
    if mode == "kimi_code":
        return [program, "acp"]
    raise ValueError(f"Unknown ACP harness mode: {mode}")


def launch_environment(mode, program):
    """Clean process environment for ``mode``: never forwards ambient API keys; disables telemetry and built-in tools."""
    env = runtime_environment.without_loader(runtime_environment.inherited(os.environ))
    env["DO_NOT_TRACK"] = "1"
    if mode == "minimax_code":
        env["MCODE_DISABLE_TELEMETRY"] = "1"
    elif mode == "kimi_code":
        env["KIMI_CODE_TOOLS_DISABLED"] = ",".join(KIMI_DISABLED_TOOLS)
    return cli_runtime.with_runtime_path(env, program)


def model_text(mode):
    """Opening system instructions for ``mode`` (model-facing English, never translated)."""
    name = HARNESSES[mode]["name"]
    return (f"You are running inside Angelo through {name}. Use only the host's angelo_ tools. "
            "Never use shell, web or file tools. Respect Angelo's approval and review decisions.\n\n")
