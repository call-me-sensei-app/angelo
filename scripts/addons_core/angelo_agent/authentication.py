# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Run providers' own sign-in commands. Never read or intermediate OAuth tokens."""

import json
import queue
import subprocess
import threading
import uuid
from typing import NamedTuple
from pathlib import Path

from . import owned_paths
from .cli_runtime import chosen, launch, with_runtime_path
from . import runtime_environment


def find_executable(name, configured=None):
    from .cli_runtime import find_executable as _find_executable
    return _find_executable(name, configured)


def browser_sign_in(login, api_key):
    """Whether this sign-in command opens the person's browser (``codex login`` without an API key)."""
    return bool(login) and not api_key


def native_auth_command(mode, settings, state_dir, login=False, api_key=False):
    from .providers import child_environment, profile_environment
    if mode not in {"codex_subscription", "codex_api", "claude_subscription"}:
        raise ValueError("API keys are configured separately from subscription sign-in")
    if login and mode.endswith("_api") and not api_key:
        raise ValueError("Use the API-key field for an API connection")
    name = "codex" if mode.startswith("codex_") else "claude"
    executable = find_executable(name, chosen(name))
    env = with_runtime_path(profile_environment(child_environment(mode), mode, settings.get("auth_directory", state_dir),
                            settings.get("reuse_codex_login", True), settings.get("connection_id"), settings.get("native_profile")), executable)
    # Angelo's own runtime: no loader variables (the API key passes through this process), and on Linux the system's
    # program folders, except for the browser sign-in, which keeps the person's PATH: the sign-in page opens through
    # their browser opener (runtime_environment.for_agent_runtime). child_process applies the same at the start.
    runtime_environment.for_agent_runtime(env, executable, keep_path=browser_sign_in(login, api_key))
    if name == "codex":
        command = [executable]
        if mode == "codex_api":
            command += ["-c", 'cli_auth_credentials_store="keyring"']
        return command + ["login"] + (["--with-api-key"] if api_key else [] if login else ["status"]), env
    return [executable, "auth", "login", "--claudeai"] if login else [executable, "auth", "status"], env


def metadata_status(mode, code, output):
    """Whitelist status text; URLs, codes, emails and raw CLI output stay private."""
    if mode.startswith("codex_"):
        if code != 0:
            return "Not connected"
        lowered = output.lower()
        if mode == "codex_subscription":
            return "Connected to ChatGPT" if "chatgpt" in lowered else "Different native billing mode; sign in with ChatGPT"
        return "Native API credential configured" if "api key" in lowered else "Different native billing mode"
    try:
        data = json.loads(output)
    except (ValueError, TypeError):
        return "Unable to check native sign-in"
    return "Connected to Claude" if code == 0 and data.get("loggedIn") and data.get("authMethod") in {"claude.ai", "oauth", "oauth_token"} else "Not connected"


GEMINI = "gemini_subscription"
# The modes whose connections each have a runtime profile of their own, checked at start-up (ui.start_native_checks).
OWN_PROFILE_MODES = frozenset({"codex_subscription", "codex_api", "claude_subscription", GEMINI, "opencode",
                               "deepseek_harness", "qwen_code", "minimax_code", "kimi_code"})


def _log_gemini(login, code):
    """Non-secret console diagnostic for Gemini sign-in and status check failures (reason code or exception type only)."""
    print("Angelo: Gemini %s did not complete (%s)" % ("sign-in" if login else "status check", code))


def gemini_exchange(settings, state_dir, login, cancelled=None, on_browser=None):
    """A Gemini subscription's status check or personal sign-in (``antigravity_signin``) as ``(status, logged_in)``;
    a refusal becomes its translatable sentence (``display_text.Text``), never Python's words."""
    from . import antigravity_signin
    from .display_text import Text
    settings = dict(settings, auth_directory=settings.get("auth_directory") or state_dir)
    try:
        if login:
            if on_browser is not None:
                return antigravity_signin.sign_in(settings, settings["auth_directory"], cancelled, on_browser=on_browser)
            return antigravity_signin.sign_in(settings, settings["auth_directory"], cancelled)
        return antigravity_signin.status(settings, settings["auth_directory"], cancelled)
    except Exception as error:   # noqa: BLE001 - every outcome is a status the page shows.
        from . import gemini_subscription
        recipe = getattr(error, "i18n", None)
        if isinstance(recipe, list) and len(recipe) == 2 and isinstance(recipe[0], str):
            fields = recipe[1] if isinstance(recipe[1], dict) else {}
            try:
                status = Text(recipe[0], **fields)
            except (KeyError, IndexError, ValueError):
                status = None
            if status is not None:
                _log_gemini(login, gemini_subscription.refusal_code(recipe[0]) or type(error).__name__)
                return status, False
        from .antigravity_rpc import AcpError
        from .antigravity_session import Refused
        if isinstance(error, Refused):   # Never the agent's own words (they may name an account).
            _log_gemini(login, gemini_subscription.refusal_code(error.reason) or type(error).__name__)
            return Text(error.reason, **error.fields), False
        if isinstance(error, AcpError):
            _log_gemini(login, "PROTOCOL")
            return Text(gemini_subscription.PROTOCOL), False
        from . import antigravity_home, windows_private
        if isinstance(error, (antigravity_home.Unsafe, windows_private.NotPrivate)):
            _log_gemini(login, "PROFILE_PERMISSIONS")
            return Text(gemini_subscription.PROFILE_PERMISSIONS), False
        _log_gemini(login, type(error).__name__)   # The type only: no paths, no account.
        return Text(gemini_subscription.SIGN_IN_FAILED), False   # AcpEnded, OSError and the rest.


class AuthChange(NamedTuple):
    identity: str
    logged_in: bool
    attempt: str


class NativeAuthentication:
    def __init__(self):
        self.status = {}
        self.running = set()
        self.events = queue.Queue()
        self.processes = {}
        self.lock = threading.Lock()
        self.closed = False
        self.modes = {}
        self._attempts = {}
        self._cancelled = {}

    def attempt(self, identity):
        """The current logical sign-in/status attempt; a completion recheck retains this owner."""
        with self.lock:
            return self._attempts.get(identity)

    @staticmethod
    def _drain(process):
        if process is None:
            return True
        try:
            if process.poll() is not None:
                return True
            process.terminate()
            try:
                process.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate(timeout=5)
        except Exception:
            return False  # Retain the exact owner when process inspection/termination cannot prove its exit.
        return process.poll() is not None

    def start(self, mode, settings, state_dir, login=False, identity=None, api_key="", continuation=None):
        owned_paths.require_writable(Path(state_dir)).mkdir(parents=True, exist_ok=True, mode=0o700)
        from .provider_registry import GENAI, is_mcp
        from .acp_harness_specs import is_harness_mode, spec_for as harness_spec
        gemini, mcp = mode == GEMINI, is_mcp(mode)
        local_acp = mode == "opencode" or is_harness_mode(mode)
        if (gemini or mcp or local_acp) and api_key:
            raise ValueError("API keys are configured separately from subscription sign-in")
        if api_key:
            from . import credential_binding
            api_key = credential_binding.clean_key(api_key, mode=mode)
        if (login or api_key or mcp or local_acp) and not gemini:
            from .connection_access import personal_refusal_now
            if (refusal := personal_refusal_now(GENAI if mcp else None)) is not None:
                with self.lock:
                    self.status[identity or mode] = refusal
                return None
        command, env = (None, None) if (gemini or mcp or local_acp) else native_auth_command(mode, settings, state_dir, login, bool(api_key))
        identity = identity or mode
        with self.lock:
            if identity in self.running or self.closed:
                raise RuntimeError("A native sign-in/status check is already running")
            if continuation is not None and (continuation != self._attempts.get(identity)
                                             or self._cancelled.get(identity) == continuation):
                raise RuntimeError("The sign-in attempt changed before its status recheck")
            attempt = continuation if continuation is not None else uuid.uuid4().hex
            self._attempts[identity] = attempt
            self._cancelled.pop(identity, None)
            self.modes[identity] = mode
            self.running.add(identity)
            from .display_text import Text
            from .ui_text import n_
            self.status[identity] = ("Saving API credential…" if api_key
                                     else "Complete sign-in in your browser…" if (login and not gemini)
                                     else Text(n_("Checking MCP connection…")) if mcp else "Checking native sign-in…")

        def run():
            process, status, logged_in = None, "Native runtime unavailable; check its executable path", False
            try:
                with self.lock:
                    cancelled = self.closed or self._cancelled.get(identity) == attempt
                if not cancelled and mode == "opencode":
                    from .opencode_provider import executable
                    executable()   # The chat catalog verifies the protocol and the local account's models.
                    status = "Connected to OpenCode"
                elif not cancelled and is_harness_mode(mode):
                    from .acp_harness_provider import executable as harness_executable
                    harness_executable(mode)   # The chat catalog verifies the protocol and local account's models.
                    status = harness_spec(mode)["connect_status"]
                elif not cancelled and (gemini or mcp):
                    def stopped():   # Cancel, close or a newer attempt: its mark is never published.
                        with self.lock:
                            return (self.closed or self._cancelled.get(identity) == attempt
                                    or self._attempts.get(identity) != attempt)
                    if mcp:
                        from . import mcp_sessions
                        rec = settings.get("record") or {"id": identity, "mode": mode}
                        status, logged_in = mcp_sessions.exchange(rec, settings.get("auth_directory") or state_dir, login, stopped)
                    else:
                        def opening_browser():
                            with self.lock:
                                if (not self.closed and self._attempts.get(identity) == attempt
                                        and self._cancelled.get(identity) != attempt):
                                    self.status[identity] = "Complete sign-in in your browser…"
                        status, logged_in = gemini_exchange(settings, state_dir, login, stopped,
                                                            on_browser=opening_browser if login else None)
                elif not cancelled:
                    # Provider-owned browser flow; cancellation never closes a browser window.
                    process = launch(command, env=env, cwd=str(state_dir), stdin=subprocess.PIPE if api_key else subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                     keep_gui_programs=browser_sign_in(login, api_key))
                    with self.lock:
                        if self._attempts.get(identity) == attempt:
                            self.processes[identity] = process
                        if self.closed or self._cancelled.get(identity) == attempt:
                            process.terminate()
                    output, _ = process.communicate(input=api_key + "\n" if api_key else None, timeout=600 if login else 30)
                    if login:
                        status = "Sign-in complete. Refresh status to confirm." if process.returncode == 0 else "Sign-in did not complete. Retry or use the native Terminal command."
                    else:
                        status = metadata_status(mode, process.returncode, output)
                    logged_in = login and process.returncode == 0
            except subprocess.TimeoutExpired:
                status = "Native sign-in/status check timed out"
            except PermissionError as error:   # C refused to start it: its message says why (owned_paths).
                status = str(error)
            except Exception:
                status = "Native runtime unavailable; check its executable path"
            finally:
                drained = self._drain(process)
                with self.lock:
                    if drained and self.processes.get(identity) is process:
                        self.processes.pop(identity, None)  # Never remove a newer attempt's process.
                    if self.closed or self._cancelled.get(identity) == attempt:
                        status, logged_in = "Native sign-in/status check cancelled", False
                    if not drained:
                        status, logged_in = "Native sign-in/status check could not stop; restart Angelo", False
                # A failed drain remains running/owned; it cannot trigger success or a new login.
                self.events.put((identity, status, logged_in, attempt, drained))
                from . import main_wake; main_wake.wake()

        try:
            threading.Thread(target=run, daemon=True, name="AngeloNativeAuthentication").start()
        except RuntimeError:
            self.events.put((identity, "Native sign-in/status check couldn't start; retry", False, attempt, True))
            from . import main_wake; main_wake.wake()
        return attempt

    def pump(self):
        changes = []
        while True:
            try:
                identity, status, logged_in, attempt, drained = self.events.get_nowait()
            except queue.Empty:
                return changes
            with self.lock:
                if self._attempts.get(identity) != attempt:
                    continue  # A late result never changes a newer login's readiness or running state.
                cancelled = self.closed or self._cancelled.get(identity) == attempt
                if cancelled:
                    status, logged_in = "Native sign-in/status check cancelled", False
                if drained:
                    self.running.discard(identity)
                self.status[identity] = status
                if self.modes.get(identity) == GEMINI and (cancelled or logged_in):   # Applied under Cancel's fence:
                    from . import antigravity_signin                                   # a sign-in it published is
                    antigravity_signin.settle(identity, keep=logged_in)               # kept, or withdrawn if cancelled.
                elif cancelled and self.modes.get(identity):
                    from .provider_registry import is_mcp
                    if is_mcp(self.modes[identity]):
                        from . import mcp_sessions
                        mcp_sessions.settle(identity, keep=False)
            changes.append(AuthChange(identity, logged_in, attempt))

    def cancel(self, identity, *, attempt=None):
        with self.lock:
            current = self._attempts.get(identity)
            if attempt is not None and attempt != current:
                return False
            if current is not None:
                self._cancelled[identity] = current  # Also fences a queued thread before process publication.
            process = self.processes.get(identity)
            if process and process.poll() is None:
                process.terminate()
            gemini = self.modes.get(identity) == GEMINI
            from .provider_registry import is_mcp
            mcp = bool(self.modes.get(identity) and is_mcp(self.modes[identity]))
        if gemini:   # Its ACP processes are antigravity_signin's own: they end too.
            from . import antigravity_signin
            antigravity_signin.end_attempts(identity)
        if mcp:
            from . import mcp_sessions
            mcp_sessions.end_attempts(identity)
        return current is not None or process is not None

    def close(self):
        with self.lock:
            self.closed = True
            for process in self.processes.values():
                if process.poll() is None:
                    process.terminate()
        from . import antigravity_signin, mcp_sessions
        antigravity_signin.end_all()
        mcp_sessions.end_all(clear_sessions=True)


from . import grant_guard as _grant_guard  # noqa: E402  (the entry behind a grant: grant_guard.entry)
_grant_guard.entry_methods(NativeAuthentication, "start", widens=("login", "api_key"))   # Not a status check.
_grant_guard.entry_methods(NativeAuthentication, "cancel")   # Never a script's: ACCOUNT_OPERATORS.
