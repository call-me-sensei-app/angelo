# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A scripted stand-in for ``agy acp``: an in-process object with a subprocess's pipes, for host tests only.

``FakeAgent`` answers ACP JSON-RPC lines the way Google's documentation describes ``agy acp`` (initialize with auth
methods, ``Authentication required`` code -32000 when signed out, config options, prompts). Its sign-ins live in a
``Credentials`` store keyed by the home folder it was started with (``HOME``) or, with ``shared=True``, in one place
for every home: the two credential stores Angelo must tell apart (``antigravity_signin``). Behaviour is changed per
test through attributes (``models``, ``turn``, ``initialize_result`` ...). Nothing here starts a process.
"""

import io
import json
import os
import queue
import threading
from pathlib import Path


class Credentials:
    def __init__(self, shared=False):
        self.shared, self.signed = shared, set()
        self.authenticated, self.logouts = [], 0

    def key(self, home):
        return "*" if self.shared else str(home)

    def signed_in(self, home):
        return self.key(home) in self.signed

    def sign_in(self, home, method):
        self.authenticated.append(method)
        self.signed.add(self.key(home))

    def sign_out(self, home):
        self.logouts += 1
        self.signed.discard(self.key(home))


def carbon_options(models=("gemini-4-carbon", "gemini-4-neon"), current=None, modes=("default", "auto"),
                   mode="auto", thinking=("low", "medium", "high"), names=None):
    names = names or {}
    options = [{"id": "model", "name": "Model", "category": "model", "type": "select",
                "currentValue": current or models[0],
                "options": [{"value": m, "name": names.get(m, m)} for m in models]}]
    if modes is not None:
        options.append({"id": "mode", "name": "Mode", "category": "mode", "type": "select", "currentValue": mode,
                        "options": [{"value": m, "name": m.title()} for m in modes]})
    if thinking:
        options.append({"id": "thinking", "name": "Thinking level", "category": "thought_level", "type": "select",
                        "currentValue": thinking[0], "options": [{"value": t, "name": t.title()} for t in thinking]})
    return options


class _Stdout:
    """Bytes, one line per ``readline`` (a subprocess's binary pipe)."""

    def __init__(self):
        self.lines = queue.Queue()

    def readline(self, _limit=-1):
        return self.lines.get()


class _Stdin:
    def __init__(self, agent):
        self.agent, self.closed, self.block = agent, False, None   # block: an Event the writes wait on (tests).

    def write(self, data):
        if self.block is not None:
            self.block.wait()
        data = bytes(data)   # The writer hands over a memoryview (``antigravity_rpc``'s short-write loop).
        for line in data.decode("utf-8").splitlines():
            if line.strip():
                self.agent._received(json.loads(line))
        return len(data)

    def flush(self):
        pass

    def close(self):
        self.closed = True


class FakeAgent:
    """One fake ``agy acp`` process (module docstring)."""

    def __init__(self, credentials, env, *, models=None, initialize_result=None, load=True, logout=True,
                 signed_out=(-32000, "Authentication required"), tools_connect="before", tools_gate=None):
        self.credentials, self.env, self.home = credentials, dict(env), env.get("HOME")
        self.stdin, self.stdout, self.stderr = _Stdin(self), _Stdout(), io.BytesIO(b"")
        self.returncode, self.terminated = None, False
        self.received, self.sessions, self.cancels = [], {}, []
        self.options = carbon_options() if models is None else models
        self.load, self.logout = load, logout
        self.signed_out = signed_out   # (code, message) of the answer a signed-out home gives.
        self.initialize_result = initialize_result
        self.turn = None             # callable(agent, session_id, params, reply) for session/prompt; default end_turn.
        self.legacy_mode = None      # An older server's ``modes.currentModeId`` in session results, when set.
        self.client_answers = {}     # id -> answer Angelo gave to a request the agent sent.
        # How it reaches the HTTP MCP servers a session names, as a real CLI does: "before" its answer to session/new
        # or session/load (MCP initialize, then tools/list), "after" it, or "never".
        self.tools_connect = tools_connect
        self.tools_seen = []         # (method, HTTP status) of each MCP request it made.
        self.tools_gate = tools_gate   # An Event an "after" connection waits for (a test's synchronization).
        self._next = 1000
        self._lock = threading.Lock()

    # The process interface ---------------------------------------------------------------------------------

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self._end()

    kill = terminate

    def wait(self, _timeout=None):
        return self.returncode

    def _end(self):
        if self.returncode is None:
            self.returncode = -15
            self.stdout.lines.put(b"")

    # Sending ------------------------------------------------------------------------------------------------

    def send(self, message):
        self.stdout.lines.put((json.dumps(message) + "\n").encode("utf-8"))

    def send_raw(self, line):
        self.stdout.lines.put(line if isinstance(line, bytes) else line.encode("utf-8"))

    def notify(self, session, update):
        self.send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": session, "update": update}})

    def ask(self, method, params):
        with self._lock:
            identity, self._next = self._next, self._next + 1
        self.send({"jsonrpc": "2.0", "id": identity, "method": method, "params": params})
        return identity

    def _result(self, identity, value):
        self.send({"jsonrpc": "2.0", "id": identity, "result": value})

    def _error(self, identity, code, text):
        self.send({"jsonrpc": "2.0", "id": identity, "error": {"code": code, "message": text}})

    # Receiving ----------------------------------------------------------------------------------------------

    def _received(self, message):
        self.received.append(message)
        if "method" not in message:
            self.client_answers[message.get("id")] = message
            return
        method, identity, params = message["method"], message.get("id"), message.get("params") or {}
        if identity is None:
            if method == "session/cancel":
                self.cancels.append(params.get("sessionId"))
            return
        handler = getattr(self, "_on_" + method.replace("/", "_"), None)
        if handler is None:
            return self._error(identity, -32601, "Method not found")
        handler(identity, params)

    def _on_initialize(self, identity, params):
        result = self.initialize_result or {
            "protocolVersion": 1,
            "agentCapabilities": {"loadSession": self.load, "promptCapabilities": {"image": True},
                                  "mcpCapabilities": {"http": True}, "auth": {"logout": {}} if self.logout else None},
            "authMethods": [{"id": "oauth-personal", "name": "Log in with Google"},
                            {"id": "oauth-business", "name": "Log in with Gemini Enterprise"},
                            {"id": "gemini-api-key", "name": "Gemini API key"}]}
        self._result(identity, result)

    def _on_authenticate(self, identity, params):
        self.credentials.sign_in(self.home, params.get("methodId"))
        self._result(identity, {})

    def _on_logout(self, identity, _params):
        self.credentials.sign_out(self.home)
        self._result(identity, {})

    def _signed(self, identity):
        if not self.credentials.signed_in(self.home):
            self._error(identity, *self.signed_out)
            return False
        return True

    def _mcp_post(self, server, message):
        import urllib.error
        import urllib.request
        headers = {h["name"]: h["value"] for h in server.get("headers") or ()}
        headers.update({"Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
        request = urllib.request.Request(server["url"], data=json.dumps(message).encode("utf-8"), headers=headers,
                                         method="POST")
        try:
            with urllib.request.urlopen(request, timeout=10) as answer:
                status = answer.status
        except urllib.error.HTTPError as error:
            status = error.code
        except (OSError, ValueError):
            status = None
        self.tools_seen.append((message.get("method"), status))

    def _connect_tools(self, servers):
        """MCP's handshake with each HTTP server the session names: initialize, initialized, tools/list."""
        for server in servers or ():
            if isinstance(server, dict) and server.get("type") == "http" and isinstance(server.get("url"), str):
                self._mcp_post(server, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                        "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                                   "clientInfo": {"name": "fake-agy", "version": "1"}}})
                self._mcp_post(server, {"jsonrpc": "2.0", "method": "notifications/initialized"})
                if self.tools_connect != "initialize":   # "initialize": connects, never lists the tools.
                    self._mcp_post(server, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})

    def _answer_session(self, identity, servers, result):
        """The session's answer, with the MCP connection where ``tools_connect`` puts it (off the writer's thread)."""
        def run():
            if self.tools_connect in ("before", "initialize"):
                self._connect_tools(servers)
            self._result(identity, result)
            if self.tools_connect == "after":
                if self.tools_gate is not None:   # A test's: connect only once Angelo waits for the proof.
                    self.tools_gate.wait(30)
                self._connect_tools(servers)
        threading.Thread(target=run, daemon=True).start()

    def _on_session_new(self, identity, params):
        if not self._signed(identity):
            return
        session = "sess-%d" % (len(self.sessions) + 1)
        self.sessions[session] = {"mcp": params.get("mcpServers"), "options": json.loads(json.dumps(self.options))}
        result = {"sessionId": session, "configOptions": self.sessions[session]["options"]}
        if self.legacy_mode is not None:
            result["modes"] = {"currentModeId": self.legacy_mode, "availableModes": [{"id": "default"}]}
        self._answer_session(identity, params.get("mcpServers"), result)

    def _on_session_load(self, identity, params):
        if not self._signed(identity):
            return
        session = params.get("sessionId")
        if not self.load or session not in self.sessions:
            return self._error(identity, -32602, "Unknown session")
        self.sessions[session]["mcp"] = params.get("mcpServers")
        self._answer_session(identity, params.get("mcpServers"), {"configOptions": self.sessions[session]["options"]})

    def _on_session_set_config_option(self, identity, params):
        options = self.sessions[params["sessionId"]]["options"]
        for option in options:
            if option["id"] == params["configId"]:
                option["currentValue"] = params["value"]
        self._result(identity, {"configOptions": options})

    def _on_session_prompt(self, identity, params):
        session = params.get("sessionId")
        if self.turn is None:
            self.notify(session, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Done."}})
            return self._result(identity, {"stopReason": "end_turn"})
        threading.Thread(target=self.turn, args=(self, session, params, lambda value: self._result(identity, value)),
                         daemon=True).start()


class Launcher:
    """``cli_runtime.launch`` for tests: each call starts a ``FakeAgent`` with the command's environment."""

    def __init__(self, credentials, **options):
        self.credentials, self.options, self.agents, self.commands = credentials, options, [], []

    def __call__(self, command, *, env, cwd=None, **_kwargs):
        self.commands.append(list(command))
        agent = FakeAgent(self.credentials, env, **self.options)
        # What a real CLI finds as it starts: its working folder's contents and its home's settings.
        agent.cwd, agent.cwd_at_start = cwd, sorted(os.listdir(cwd)) if cwd else None
        settings = Path(env.get("HOME", "")) / ".gemini" / "antigravity-cli" / "settings.json"
        agent.settings_at_start = json.loads(settings.read_text("utf-8")) if env.get("HOME") and settings.is_file() \
            else None
        gemini = Path(env.get("HOME", "")) / ".gemini"   # Every configuration file the CLI could read there.
        agent.gemini_files_at_start = sorted(f.relative_to(gemini).as_posix() for f in gemini.rglob("*") if f.is_file()) \
            if env.get("HOME") and gemini.is_dir() else []
        self.agents.append(agent)
        return agent
