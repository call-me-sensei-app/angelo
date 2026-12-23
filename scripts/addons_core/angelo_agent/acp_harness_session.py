# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""ACP model, reasoning effort and safety-mode selection for local CLI harnesses. No bpy."""

from .acp_harness_specs import spec_for
from .antigravity_session import _choices, option_of
from .chat_settings import EFFORTS, chat_effort
from .protocol import RpcError
from .provider_specs import _model

# Effort config option categories/IDs across DeepSeek Harness, Qwen Code, MiniMax Code and Kimi Code.
EFFORT_KEYS = ("thought_level", "reasoning_effort", "thinkingEffort", "thinking", "variant", "effort")
_EFFORT_SENTINELS = frozenset({"", "default", "provider_default", "auto", "off", "on"})


def unavailable_message(mode):
    name = spec_for(mode)["name"]
    return f"{name} no longer offers the selected model or effort. Refresh the connection in AI Providers."


def options(mode, result):
    values = result.get("configOptions") if isinstance(result, dict) else None
    if not isinstance(values, list) or not option_of(values, "model"):
        spec = spec_for(mode)
        raise RpcError(f"{spec['name']} did not return a model list. Update {spec['name']} and sign in with {spec['login_hint']}.")
    return values


def _effort_option(values):
    return next((opt for key in EFFORT_KEYS if (opt := option_of(values, key))), None)


def _effort_levels(values):
    opt = _effort_option(values)
    if not opt:
        return []
    found = []
    for item in _choices(opt):
        raw = item["value"]
        if raw in EFFORTS and raw not in found:
            found.append(raw)
    return found


def _model_images(row, session_images):
    """Per-model image capability intersected with the session's ``promptCapabilities.image``."""
    if not session_images:
        return False
    from . import endpoint_capabilities
    meta = endpoint_capabilities.images_from_model_entry(row)
    if meta is None and isinstance(row.get("meta"), dict):
        meta = endpoint_capabilities.images_from_model_entry(row["meta"])
    if meta is None and isinstance(row.get("_meta"), dict):
        meta = endpoint_capabilities.images_from_model_entry(row["_meta"])
    return bool(session_images) if meta is None else bool(meta)


def catalog(mode, values, images):
    model = option_of(values, "model")
    seen, models = set(), []
    for row in _choices(model):
        key = row["value"]
        if not key or key in seen or len(key) > 128 or not key.isprintable():
            continue
        seen.add(key)
        name = row.get("name")
        name = name if isinstance(name, str) and name.isprintable() and name else key
        current = key == model.get("currentValue")
        models.append(_model(key, name[:160], default=current, images=_model_images(row, images),
                             efforts=_effort_levels(values) if current else ()))
    if not models:
        spec = spec_for(mode)
        raise RpcError(f"No {spec['name']} models available. Sign in with {spec['login_hint']} and reconnect.")
    return models


def _select(connection, session, values, option, value, mode):
    if not option or value not in {item["value"] for item in _choices(option)}:
        raise RpcError(unavailable_message(mode))
    if option.get("currentValue") == value:
        return values
    after = options(mode, connection.request("session/set_config_option", {
        "sessionId": session, "configId": option["id"], "value": value}, 30))
    if (option_of(after, option["id"]) or {}).get("currentValue") != value:
        raise RpcError(unavailable_message(mode))
    return after


def configure(mode, connection, session, values, choice, *, pinned):
    spec = spec_for(mode)
    # Apply safety pins (e.g., MiniMax permissionMode="ask", Qwen/Kimi mode="default") when offered by the CLI.
    for config_key, wanted_value in spec.get("pin_config", ()):
        opt = option_of(values, config_key)
        if opt and wanted_value in {item["value"] for item in _choices(opt)}:
            values = _select(connection, session, values, opt, wanted_value, mode)

    model = option_of(values, "model")
    wanted = choice.get("model") or model.get("currentValue")
    values = _select(connection, session, values, model, wanted, mode)

    levels = _effort_levels(values)
    if pinned and pinned not in levels:
        raise RpcError(unavailable_message(mode))
    if levels:
        effort = pinned or chat_effort(choice, {"id": wanted, "efforts": levels})
        if effort in levels:
            values = _select(connection, session, values, _effort_option(values), effort, mode)
    if (option_of(values, "model") or {}).get("currentValue") != wanted:
        raise RpcError(unavailable_message(mode))
    return values, wanted
