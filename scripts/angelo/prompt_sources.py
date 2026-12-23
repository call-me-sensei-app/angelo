# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every route's Angelo-authored text and tools, assembled from a source tree (``prompt_audit.py sources``).

The recordings show what a model received on the builds that were run; this shows what the tree in hand would send,
so a per-route gap fails before any trial runs (the class that left the Blender 5.2 facts on Codex only). Each
variant is built by the code the route launches with (``claude_session``, ``codex_instructions``, ``app_tools``,
the Studio editor's context) and named by the registry route a recording of it is classified as. Runtime-added text
is not here: only a recording shows it.

Imports the add-on's pure modules from ``tree`` (default: this checkout); no ``bpy``, launches nothing.
"""

import ast
import importlib.util
import itertools
import json
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]


def claude_prompt(initialize):
    """Angelo's text from a Claude Code initialize request: ``systemPrompt`` (the whole prompt) or the appended one."""
    request = initialize["request"]
    if "systemPrompt" in request:
        system = request["systemPrompt"]
        return "\n".join(system) if isinstance(system, list) else system
    return request["appendSystemPrompt"]


def _claude(context):
    """``(text, tools)`` of a Claude launch: the plan schema (StructuredOutput) or the direct tool list."""
    from angelo_agent import claude_direct
    from angelo_agent.claude_transport import claude_session
    _command, initialize = claude_session("claude", context)
    request = initialize["request"]
    if claude_direct.enabled(context):
        from angelo_agent import claude_direct_schema
        tools = [dict(tool, name="mcp__angelo__" + tool["name"]) for tool in claude_direct_schema.tool_list()]
    else:
        tools = [{"name": "StructuredOutput", "input_schema": request.get("jsonSchema")}]
    return claude_prompt(initialize), tools


def _acp_harness(mode):
    """``(text, tools)`` of a local ACP harness launch: opening instructions and MCP ``tools/list`` payload."""
    from angelo_agent import acp_harness_provider, antigravity_mcp, antigravity_turns, claude_direct_schema
    context = SimpleNamespace(turn_options=None, state={"provider": mode, "options": {}}, allowed_tools=None)
    provider_cls = acp_harness_provider.PROVIDER_CLASSES[mode]
    text = antigravity_turns.instructions(context, provider_cls.model_text)
    tools = [
        dict(tool, _meta=dict(tool.get("_meta") or {}, **{antigravity_mcp.ALWAYS_LOAD: True}))
        for tool in claude_direct_schema.tool_list()
    ]
    return text, tools


def _opencode():
    """``(text, tools)`` of an OpenCode ACP launch: opening instructions and MCP ``tools/list`` payload."""
    from angelo_agent import antigravity_mcp, antigravity_turns, claude_direct_schema, opencode_provider
    context = SimpleNamespace(turn_options=None, state={"provider": "opencode", "options": {}}, allowed_tools=None)
    text = antigravity_turns.instructions(context, opencode_provider.OpenCodeProvider.model_text)
    tools = [
        dict(tool, _meta=dict(tool.get("_meta") or {}, **{antigravity_mcp.ALWAYS_LOAD: True}))
        for tool in claude_direct_schema.tool_list()
    ]
    return text, tools


def _collaborator_instructions(tree):
    """The text a delegated collaborator's context appends (``delegation``), read without starting one."""
    source = (Path(tree) / "scripts/addons_core/angelo_agent/delegation.py").read_text()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Assign) and any(getattr(t, "attr", None) == "instructions" for t in node.targets):
            return ast.literal_eval(node.value)
    raise RuntimeError("delegation.py no longer assigns its instructions: update prompt_sources")


def _initial_codex_tools(tool_specs, *, short_identifiers, deferred, allowed=None):
    """Initial declarations only: deferLoading descriptions have not reached the model yet."""
    tools = tool_specs.codex_tools(allowed, short_identifiers=short_identifiers, defer=deferred)
    return [{key: value for key, value in tool.items() if key != "tools"}
            if tool.get("type") == "namespace" else tool for tool in tools]


def assemble(tree=ROOT):
    """``[(route, variant, text, tools)]`` for every route the tree can launch."""
    sys.path[:0] = [str(Path(tree) / "scripts/addons_core")]
    from angelo_agent import external_mcp_tools, providers, studio_enhance, tool_specs
    out = []

    def claude_context(**fields):
        return SimpleNamespace(turn_options=None, state={"provider": "claude_subscription", "options": {}}, **fields)

    for direct, web in itertools.product((False, True), (True, False)):
        context = claude_context(native_tools=("WebSearch", "WebFetch") if web else (), claude_direct_tools=direct)
        out.append(("claude-direct" if direct else "claude-plan", "web" if web else "no web", *_claude(context)))
    collaborator = _collaborator_instructions(tree)
    context = claude_context(native_tools=("WebSearch", "WebFetch"), claude_direct_tools=False,
                             allowed_tools=tool_specs.COLLABORATOR_TOOLS, instructions=collaborator)
    out.append(("collaborator-claude", "plan", *_claude(context)))
    out.append(("collaborator-codex", "full plan",
                providers.codex_instructions(short_identifiers=True, deferred=False, plan=True,
                                             allowed=tool_specs.COLLABORATOR_TOOLS) + collaborator,
                _initial_codex_tools(tool_specs, short_identifiers=True, deferred=False,
                                     allowed=tool_specs.COLLABORATOR_TOOLS)))
    for short, deferred, plan, team in itertools.product((False, True), repeat=4):
        text = providers.codex_instructions(short_identifiers=short, deferred=deferred, plan=plan, team=team)
        route = "codex-%s-%s%s" % ("deferred" if deferred else "full", "plan" if plan else "chat", "" if short else "-long")
        tools = _initial_codex_tools(tool_specs, short_identifiers=short, deferred=deferred)
        out.append((route, "team" if team else "personal", text, tools))
        if not deferred and not plan:   # a third-party provider without web search appends its notice
            out.append((route, "no web", text + providers.NO_WEB_SEARCH, tools))
    out.append(("voice", "voice", providers.INSTRUCTIONS, tool_specs.dynamic_tools()))
    if importlib.util.find_spec("angelo_agent.opencode_provider") is not None:
        out.append(("opencode", "acp", *_opencode()))
    if importlib.util.find_spec("angelo_agent.acp_harness_provider") is not None:
        from angelo_agent import acp_harness_specs
        for mode in acp_harness_specs.HARNESS_MODES:
            out.append((mode, "acp", *_acp_harness(mode)))
    # A connected app's one answer: it works through Angelo's agent (doc/angelo/external_mcp.rst).
    answer = external_mcp_tools.app_tools()
    for client in ("mcp-claude-code", "mcp-codex"):
        out.append((client, "agent", answer["instructions"], answer["tools"]))
    # Studio's editor, and Generation Flows' parts check where the tree has it (same context, its own text).
    parts = None
    if importlib.util.find_spec("angelo_agent.parts_check") is not None:
        from angelo_agent import parts_check
        parts = parts_check.INSTRUCTIONS
    with tempfile.TemporaryDirectory() as folder:
        for kind, text in (("studio", None), ("parts-check", parts)):
            if kind == "parts-check" and text is None:
                continue
            for runtime, mode in (("claude", "claude_api"), ("codex", "grok_api"), ("codex", "codex_api")):
                # The context's own text is chosen by its use (studio_enhance.OWN_TEXTS), never passed in.
                context = studio_enhance.EnhancementContext(folder, {"mode": mode}, {}, "probe", "probe", [],
                                                            threading.Event(),
                                                            use="parts_check" if kind == "parts-check" else "editor")
                route = "%s-%s" % (kind, runtime)
                if runtime == "claude":
                    out.append((route, mode, *_claude(context)))
                else:
                    out.append((route, mode, context.base_instructions + getattr(context, "instructions", ""), []))
    return out


def recording(text, tools):
    """The shape ``prompt_audit.received`` reads, for assembled text."""
    return {"angelo_text": text, "angelo_tools": json.loads(json.dumps(tools))}
