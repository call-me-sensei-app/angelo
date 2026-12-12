# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""How ``runtime_service.RuntimeService`` builds a worker chat's launch (``plan``): the command and environment from
Angelo's own settings and key for the chat's connection, with the same code a chat in the window uses; nothing the
worker sends names a program, a flag outside that grammar or an environment variable. Standard library only and no
``bpy``.
"""

import time
import uuid
from types import SimpleNamespace

from . import runtime_environment
from .api_connections import model_windows
from .protocol import RpcError
from .provider_registry import TEAM_MODES
from .runtime_bindings import binding

CODEX_MODEL_PROVIDER = "openai"
PROBED_TTL_SECONDS = 30.0


class Plans:
    """Mixed into ``RuntimeService``: ``executable``, ``_lock`` and ``_recorded`` are its."""

    def _remember_probed_models(self, session, chat, models):
        """Store the credential-scoped probe models just fetched for ``session`` so its immediate launch uses them."""
        if not isinstance(session, str):
            return
        with self._lock:
            cache = getattr(self, "_probed_models", None)
            if cache is None:
                cache = self._probed_models = {}
            if models:
                cache[session] = (binding(chat), time.monotonic(), [dict(m) for m in models])
            else:
                cache.pop(session, None)

    def _take_probed_models(self, session, chat):
        """Consume the freshly probed models for ``session`` when the binding and TTL still match, else None."""
        if not isinstance(session, str):
            return None
        with self._lock:
            cache = getattr(self, "_probed_models", None)
            entry = cache.pop(session, None) if cache is not None else None
        if entry is None:
            return None
        saved_binding, recorded_at, models = entry
        if saved_binding != binding(chat) or time.monotonic() - recorded_at > PROBED_TTL_SECONDS:
            return None
        return models

    def plan(self, request, chat):
        """``{kind, command, env, cwd, key, model_provider, secrets, login}`` from Angelo's own records."""
        from .provider_registry import custom_provider, runtime_kind
        kind = runtime_kind(chat.mode)
        if kind not in ("codex", "claude"):   # A Gemini subscription's session is the person's own, in Angelo's window.
            raise RpcError("A worker chat can't run this connection; use it in Angelo's own chat")
        if request.get("provider_kind") != kind:
            raise RpcError("The worker asked for another runtime than its chat's connection uses")
        if request.get("workspace") != str(chat.workspace):
            raise RpcError("The worker asked for another working folder than its chat's")
        settings, executable = dict(chat.settings), self.executable(kind, chat.settings)
        from .agent_runtime import launched
        runtime = launched(executable) if kind == "codex" else None
        if kind == "codex":
            command, env, models = self._codex(request, chat, settings, executable)
        else:
            command, env = self._claude(request, chat, settings, executable)
            models = None
        names = runtime_environment.CREDENTIALS
        secrets = [chat.api_key] + [value for name, value in env.items() if name.upper() in names
                                    or name.upper().endswith(("_API_KEY", "_PLAN_KEY", "_CODE_KEY", "_TOKEN",
                                                              "_GRANT_KEY", "_ENDPOINT_KEY"))]
        from .runtime_launch import launch_binding
        windows = (model_windows(models),) if kind == "codex" and custom_provider(chat.mode) and models else ()
        return {"kind": kind, "command": command, "env": env, "cwd": str(chat.workspace), "secrets": secrets,
                "key": (request.get("session"),) + launch_binding(command, env, chat.workspace) + windows,
                "model_provider": chat.mode if custom_provider(chat.mode) else CODEX_MODEL_PROVIDER,
                "login": kind == "codex" and chat.mode == "codex_api" and bool(chat.api_key), "runtime": runtime}

    def _codex(self, request, chat, settings, executable):
        import sys
        from . import api_connections
        from .provider_registry import custom_provider, is_endpoint, spec_for
        from .runtime_launch import codex_command
        models = getattr(chat, "models", None)
        usage_probed = (custom_provider(chat.mode) and not is_endpoint(chat.mode)
                        and chat.mode not in TEAM_MODES and bool(spec_for(chat.mode).get("usage_probe")))
        if usage_probed:
            models = self._take_probed_models(request.get("session"), chat)
            tier_verified = True
            if not models:
                check = api_connections.check_connection(chat.mode, chat.api_key)
                if not check.models:
                    raise RpcError(check.message)
                models, tier_verified = check.models, check.tier_verified
                if not tier_verified:
                    models = api_connections.latest_verified_limits(chat.mode, chat.api_key) or models
            if chat.connection_id:
                ui = sys.modules.get(__package__ + ".ui")
                if ui is not None and hasattr(ui, "catalogs") and (tier_verified or chat.connection_id not in ui.catalogs().entries):
                    ui.catalogs().entries[chat.connection_id] = list(models)
        elif not models and chat.connection_id:
            ui = sys.modules.get(__package__ + ".ui")
            if ui is not None and hasattr(ui, "catalogs"):
                models = ui.catalogs().entries.get(chat.connection_id) or None
        command, env = codex_command(executable, chat.mode, settings.get("auth_directory", chat.store_directory),
                                     settings.get("reuse_codex_login", True), settings.get("connection_id"),
                                     chat.api_key, settings.get("native_profile"),
                                     extended_context_1m=(settings.get("extended_context_1m") is True),
                                     models=models, write_catalog=True)
        if request.get("text_only") is True:
            command += ["-c", 'web_search="disabled"']
        from . import policy_deny_read
        policy_deny_read.require("codex", chat.workspace, env.get("CODEX_HOME"))
        return command, env, models

    def _claude(self, request, chat, settings, executable):
        from .claude_transport import check_command_budget, claude_arguments, launch_values
        from .cli_runtime import with_runtime_path
        from .runtime_launch import child_environment, profile_environment
        arguments = request.get("arguments")
        options = request.get("session_options") or {}
        if not isinstance(arguments, list) or not all(isinstance(part, str) for part in arguments):
            raise RpcError("The Claude launch is not one Angelo builds")
        ttl = options.get("prompt_cache_ttl")
        if ttl not in (None,) + runtime_environment.PROMPT_CACHE_TTLS or not all(
                type(options.get(name, False)) is bool for name in ("claude_direct_tools", "single_model")):
            raise RpcError("The Claude session options are not ones Angelo sets")
        values = launch_values(arguments)
        values["gateway"] = chat.mode in TEAM_MODES   # A team chat's WebFetch goes through the gateway, whatever was asked.
        from .claude_transport import model_overrides   # And the chat's own endpoint models, never the worker's list.
        values["overrides"] = model_overrides(chat.mode)
        from .claude_transport import window_unknown   # The window rule from the chat's endpoint and this model too.
        values["window_200k"] = window_unknown(chat.mode, values["model"])
        values.pop("hooks_blocked", None)   # And the administrator's hook policy as this host reads it (claude_managed).
        if values["resume"] and values["resume"] not in self._recorded(request.get("session")):
            values["resume"] = str(uuid.uuid4())   # Not one Angelo saw this chat open: a session that cannot exist.
        command = claude_arguments(executable, values)
        check_command_budget(command)
        env = with_runtime_path(profile_environment(child_environment(chat.mode, chat.api_key), chat.mode,
                                                    settings.get("auth_directory", chat.store_directory),
                                                    settings.get("reuse_codex_login", True),
                                                    settings.get("connection_id"), settings.get("native_profile")),
                                executable)
        runtime_environment.session_environment(env, SimpleNamespace(
            prompt_cache_ttl=ttl, claude_direct_tools=options.get("claude_direct_tools", False),
            single_model=options.get("single_model", False)))
        runtime_environment.require_angelo_profile(chat.mode, env, settings.get("connection_id"))
        from . import policy_deny_read
        policy_deny_read.require("claude", getattr(chat, "workspace", None), claude_folder=env.get("CLAUDE_CONFIG_DIR"))
        return command, env
