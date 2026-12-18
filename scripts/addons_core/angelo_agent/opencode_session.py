# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""OpenCode's ACP model, agent and reasoning choices. Never substitute a different provider silently."""

from .antigravity_session import _choices, option_of
from .chat_settings import EFFORTS, chat_effort
from .protocol import RpcError
from .provider_specs import _model

UNAVAILABLE = "OpenCode no longer offers the selected model, agent or effort. Refresh the connection in AI Providers."


def options(result):
    values = result.get("configOptions") if isinstance(result, dict) else None
    if not isinstance(values, list) or not option_of(values, "model"):
        raise RpcError("OpenCode did not return a model list. Update OpenCode and run opencode auth login.")
    return values


def _effort(values):
    return next((opt for key in ("thought_level", "reasoning_effort", "variant", "effort")
                 if (opt := option_of(values, key))), None)


def _levels(values):
    return [item["value"] for item in _choices(_effort(values) or {}) if item["value"] in EFFORTS]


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


def catalog(values, images):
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
        # Variants are model-specific. Re-read them from the CLI after a model change.
        models.append(_model(key, name[:160], default=current, images=_model_images(row, images),
                             efforts=_levels(values) if current else ()))
    if not models:
        raise RpcError("No OpenCode models available. Run opencode auth login and reconnect.")
    return models


def configure(connection, session, values, agent, choice, *, pinned):
    def select(option, value):
        if not option or value not in {item["value"] for item in _choices(option)}:
            raise RpcError(UNAVAILABLE)
        if option.get("currentValue") == value:
            return values
        after = options(connection.request("session/set_config_option", {
            "sessionId": session, "configId": option["id"], "value": value}, 30))
        if (option_of(after, option["id"]) or {}).get("currentValue") != value:
            raise RpcError(UNAVAILABLE)
        return after

    mode = option_of(values, "mode")
    if mode or agent != "build":
        values = select(mode, agent)
    model = option_of(values, "model")
    wanted = choice.get("model") or model.get("currentValue")
    values = select(model, wanted)
    levels = _levels(values)
    # The controller resolves adaptive effort even before it knows a model's variants.
    # Honor a person's explicit choice. With no variants the CLI controls reasoning.
    if pinned and pinned not in levels:
        raise RpcError(UNAVAILABLE)
    if levels:
        effort = pinned or chat_effort(choice, {"id": wanted, "efforts": levels})
        values = select(_effort(values), effort)
    if ((option_of(values, "model") or {}).get("currentValue") != wanted
            or (mode and (option_of(values, "mode") or {}).get("currentValue") != agent)):
        raise RpcError(UNAVAILABLE)
    return values, wanted
