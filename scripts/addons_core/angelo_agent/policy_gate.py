# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The two choke points for organization file rules (``policy_deny_read``; doc/angelo/script_confinement.rst,
"Deny-read policies"), so no caller can forget one (Codex review of 053c0c7c35a, MUST 3 and 4):

* **every process start** of Codex, Claude Code or Gemini CLI: ``child_process`` calls ``check`` with the child's real
  environment and working folder, enforcing all readable deny-read rules into script confinement and failing closed
  if any policy source is unreadable, malformed or unapplicable;
* **every new thread or user request** on a running runtime: ``recheck`` (Codex ``thread/start|resume|fork`` and
  ``turn/start|steer`` in ``protocol.JsonRpcProcess.request``; Claude Code user messages in
  ``providers.ClaudeProvider._write``) re-applies any newly added deny-read rules and ends the process immediately if
  a policy source became unreadable or its cloud policy cache is unconfirmed.

Standard library only; no bpy.
"""

import os
from pathlib import Path

from . import policy_deny_read

CODEX, CLAUDE, GEMINI = "codex", "claude", "gemini"
LAUNCH = "_angelo_policy_launch"     # The attribute a started process keeps its launch under (``remember``).
ACCOUNT = "_angelo_policy_account"   # The account it said it runs (``note_account``),
PROJECTS = "_angelo_policy_projects"  # and the chat's folders whose project settings count (``note_projects``).
_SUFFIXES = (".exe", ".cmd", ".bat", ".ps1", ".js", ".mjs", ".cjs")
_FETCH = []


def _stem(path):
    name = os.path.basename(str(path).rstrip("/\\")).lower()
    for suffix in _SUFFIXES:
        if name.endswith(suffix):
            return name[:-len(suffix)]
    return name


def _named(path):
    """The runtime a program's path names, or None."""
    text = str(path).replace("\\", "/").lower()
    stem = _stem(path)
    if stem in ("opencode", "opencode2") or "/opencode-ai/" in text or "/@opencode/cli" in text:
        return "opencode"
    if stem == "dsh" or "/@deepseek-ai/dsh/" in text:
        return "dsh"
    if stem == "qwen" or "/@qwen-code/qwen-code/" in text:
        return "qwen"
    if stem in ("mcode", "code-acp") or "/@minimax-ai/code/" in text or "/@minimax-ai/code-acp/" in text:
        return "mcode"
    if stem == "kimi" or "/@moonshot-ai/kimi-code/" in text:
        return "kimi"
    if stem == "codex" or "/@openai/codex/" in text:
        return CODEX
    if stem == "claude" or "/@anthropic-ai/claude-code/" in text or "/claude/versions/" in text:
        return CLAUDE
    if stem in ("gemini", "antigravity") or "/@google/gemini-cli/" in text:
        return GEMINI
    return None


def runtime_of(args, kwargs):
    """``CODEX``, ``CLAUDE``, ``GEMINI`` or None: what a start of ``args`` (``Popen``'s ``kwargs``) runs."""
    if not isinstance(args, (list, tuple)) or not args:
        return None
    from . import agent_runtime
    try:
        programs = [os.fsdecode(args[0])] + list(agent_runtime.started_programs(args, kwargs))
    except (TypeError, ValueError):
        return None
    for path in programs:
        if agent_runtime.is_agent_runtime(path):
            return CODEX
    candidates = list(programs)
    for path in programs:
        try:
            candidates.append(os.path.realpath(path))
        except (OSError, ValueError):
            pass
    if any(_stem(path) == "node" for path in programs) and len(args) > 1:   # An npm shim: node <script>.
        try:
            candidates.append(os.fsdecode(args[1]))
        except TypeError:
            pass
    for path in candidates:
        found = _named(path)
        if found is not None:
            return found
    return None


def _launch(runtime, env, cwd):
    """``(runtime, working folder, CODEX_HOME, CLAUDE_CONFIG_DIR)`` resolved as the child resolves them."""
    env = os.environ if env is None else env
    base = os.fsdecode(cwd) if cwd is not None else os.getcwd()

    def resolved(name):
        value = env.get(name)
        return os.path.normpath(os.path.join(base, value)) if value else None
    return runtime, (os.fsdecode(cwd) if cwd is not None else None), resolved("CODEX_HOME"), resolved("CLAUDE_CONFIG_DIR")


def _decide(launch, account=None, projects=(), at_start=False):
    runtime, cwd, codex_home, claude_folder = launch[:4]
    policy = policy_deny_read.require(runtime, cwd, codex_home=codex_home, claude_folder=claude_folder,
                                      projects=projects)
    cloud = len(launch) > 4 and launch[4]   # A start that may fetch a cloud policy (``check``).
    if runtime == CODEX and not at_start and (cloud or account is not None):
        from . import policy_cloud, policy_sources
        if cloud or policy_cloud.applies(account):
            home = codex_home or str(Path.home() / ".codex")
            if not policy_cloud.confirmed(home):   # Cloud policy can't be established: never a thread on it.
                source = policy_sources.organization(policy_sources.Source(
                    home, "Codex", "json", "requirements", home, None, (policy_cloud.UNCONFIRMED, {})),
                    policy_sources.PLACE_CLOUD, home)
                policy_deny_read.refuse(policy_deny_read.Finding(source, (policy_cloud.UNCONFIRMED, {})))
    return policy


def process_of(rpc):
    """The started process behind a Codex connection: a ``JsonRpcProcess``'s, or a shared app-server lease's."""
    process = getattr(rpc, "process", None)
    if process is None:
        process = getattr(getattr(getattr(rpc, "runtime", None), "rpc", None), "process", None)
    return process


def note_account(rpc, account):
    """The account a Codex runtime says it runs (``account/read``), checked with its cloud policy now and at every
    ``recheck``: ``DenyReadRefused`` when its cloud policy can't be established (policy_cloud)."""
    process = process_of(rpc)
    launch = getattr(process, LAUNCH, None)
    if launch is None:
        return None
    setattr(process, ACCOUNT, dict(account) if isinstance(account, dict) else None)
    try:
        return _decide(launch, getattr(process, ACCOUNT), getattr(process, PROJECTS, ()))
    except policy_deny_read.DenyReadRefused:
        _end(rpc)
        raise


def _end(rpc):
    for close in (getattr(rpc, "close", None), getattr(getattr(getattr(rpc, "runtime", None), "rpc", None), "close",
                                                       None)):
        if callable(close):
            close()


def note_projects(process, controller):
    """The folders ``controller``'s tools may read (context_folder_host), whose project settings every ``recheck`` of
    ``process`` reads too; returns the policy now (None for a process started outside child_process)."""
    launch = getattr(process, LAUNCH, None)
    if launch is None:
        return None
    setattr(process, PROJECTS, chat_folders(controller))
    return _decide(launch, getattr(process, ACCOUNT, None), getattr(process, PROJECTS))


def chat_folders(controller):
    """Every folder ``controller``'s file tools may read: its granted working and context folders."""
    try:
        from . import context_folder_host
        return tuple(str(record["path"]) for record in context_folder_host.labels(controller))
    except (AttributeError, KeyError, TypeError):
        return ()


def check(args, kwargs):
    """Before a child starts (``child_process``): applies all enforceable deny-read rules, raises ``DenyReadRefused``
    when any policy source cannot be read or applied, and returns the launch record for ``remember`` (None for other
    programs). For a Codex ChatGPT sign-in whose plan may fetch a cloud policy, isolates startup in an empty private
    folder until ``note_account``/``recheck`` confirm an unexpired cache."""
    runtime = runtime_of(args, kwargs)
    if runtime is None:
        return None
    launch = _launch(runtime, kwargs.get("env"), kwargs.get("cwd"))
    _decide(launch, at_start=True)
    if runtime == CODEX:
        from . import policy_cloud
        if policy_cloud.capable(launch[2] or str(Path.home() / ".codex")):
            kwargs["cwd"] = _fetch_folder()
            env = dict(os.environ if kwargs.get("env") is None else kwargs["env"])
            if launch[2]:
                env["CODEX_HOME"] = launch[2]
            kwargs["env"] = env
            launch = launch + (True,)
    return launch


def _fetch_folder():
    """The empty private folder every cloud policy fetch of this Angelo runs in (made once)."""
    if not _FETCH:
        from . import private_roots
        _FETCH.append(str(private_roots.allocate("angelo-policy-fetch-")))
    return _FETCH[0]


def remember(process, launch):
    """Keep ``launch`` on a started ``process`` for ``recheck``; returns ``process``."""
    if launch is not None and process is not None:
        try:
            setattr(process, LAUNCH, launch)
        except (AttributeError, TypeError):
            pass
    return process


def recheck(process, end):
    """Before a new thread or user request on a running runtime: re-enforces all rules and re-verifies every source.
    On a refusal ``end()`` ends the runtime first, then ``DenyReadRefused`` is raised."""
    launch = getattr(process, LAUNCH, None)
    if launch is None:
        return None
    try:
        return _decide(launch, getattr(process, ACCOUNT, None), getattr(process, PROJECTS, ()))
    except policy_deny_read.DenyReadRefused:
        end()
        raise


def verify_codex_connect(rpc, controller, account):
    """After Codex connect: apply project & cloud policies before any thread opens and notify skipped user files."""
    note_projects(process_of(rpc), controller)
    decision = note_account(rpc, account)
    if decision is None:
        decision = policy_deny_read.require("codex", getattr(controller, "workspace", None),
                                            projects=chat_folders(controller))
    policy_deny_read.notify_skipped(controller, decision)
