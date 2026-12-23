# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The apps Angelo knows how to set up, by name, and how a connection's label is shown to the person: "Claude Code",
never its label "claude-code" (2.2.0 break-it NIT-7). No other imports: the busy launch and the chat titles read it
without loading the connection code (``external_clients`` re-exports these)."""

import re

# The apps Angelo knows how to set up, keyed in app_policy.APPS order (the one list of app kinds; this module imports
# nothing so the busy launch stays light, and test_native_external_app_names pins the keys). Any other MCP client
# connects as "other".
APP_NAMES = {"claude_code": "Claude Code", "codex": "Codex", "claude_desktop": "Claude Desktop",
             "cursor": "Cursor", "vscode": "VS Code", "deepseek_harness": "DeepSeek Harness",
             "qwen_code": "Qwen Code", "minimax_code": "MiniMax Code", "kimi_code": "Kimi Code",
             "other": "MCP app"}
DEFAULT_CLIENT = {"claude_code": "claude-code", "codex": "codex", "claude_desktop": "claude-desktop",
                  "cursor": "cursor", "vscode": "vscode", "deepseek_harness": "deepseek-harness",
                  "qwen_code": "qwen-code", "minimax_code": "minimax-code", "kimi_code": "kimi-code",
                  "other": "mcp-app"}
CLI = "cli"   # The kind a local CLI client's conversation records (external_host): its label is its name.
LABEL = re.compile(r"[A-Za-z0-9._-]{1,32}\Z")   # external_cli_protocol.LABEL (test_native_external_app_names).


def conversation_title(first):
    """A conversation's title from its first user row: an app's conversation names the app, not its label
    ("External: Claude Code"); any other is the row's text ("" for none)."""
    if not isinstance(first, dict):
        return ""
    if first.get("request_kind") == "external_session" and first.get("client"):
        # A row from before the app was recorded (no "app") keeps the label it was saved with: its provenance is
        # unknown, and a local CLI client named "codex" must never read as Codex (Codex b54b5e18e7b NIT).
        return "External: " + display_name(first["client"], first.get("app") or CLI)
    return first.get("text") or ""


def first_row(apps, label):
    """The first user row of ``label``'s External conversation, which titles its switcher entry ("External: <app>",
    ``conversation_title``), also in builds that predate the CLI (they show it as an ordinary chat). ``apps``: the
    app registry's records by label; a label with none is a local CLI client's (``CLI``)."""
    app = (apps.get(label) or {}).get("app") or CLI
    return {"role": "user", "text": "External: " + display_name(label, app), "request_kind": "external_session",
            "client": label, "app": app}


def display_name(label, app=None):
    """The person-facing name of the connection ``label`` ("" for none), the one rule for every surface (the
    conversation's title and notice, what the agent is told to point to, the busy card). ``app``: the registry
    record's app when known, else the app whose default label it is. Only an app's own default connection reads as
    the app ("Claude Code" for ``claude-code``); any other keeps the label it was given, and one that would read as
    another app's name says what it is ("codex (MCP app)"), so two connections never share a name (break-it delta3
    NIT-4)."""
    if not isinstance(label, str) or not label:
        return ""
    if app == CLI:
        return label   # A local CLI client's own label, never read as an app's (break-it delta4 NIT-D).
    if app not in APP_NAMES:
        if label in APP_NAMES.values() or not LABEL.match(label):
            return label   # Already a name (no label has a space): naming twice never changes it.
        app = next((each for each, default in DEFAULT_CLIENT.items() if default == label), "other")
    if app != "other" and DEFAULT_CLIENT[app] == label:
        return APP_NAMES[app]
    folded = label.casefold()
    if any(other != app and folded in (DEFAULT_CLIENT[other].casefold(), APP_NAMES[other].casefold())
           for other in APP_NAMES if other != "other"):
        return "%s (%s)" % (label, APP_NAMES[app])
    return label


def reported_name(name):
    """The name an MCP client reports for itself (``clientInfo``), as a Preferences row shows it: one that reads as
    an app Angelo sets up says it is another MCP app ("Claude Code (MCP app)"), never a second "Claude Code" beside
    the real one (break-it delta4 NIT-E)."""
    if not isinstance(name, str) or not name:
        return ""
    folded = name.strip().casefold()
    if any(folded in (DEFAULT_CLIENT[app].casefold(), APP_NAMES[app].casefold()) for app in APP_NAMES if app != "other"):
        return "%s (%s)" % (name, APP_NAMES["other"])
    return name
