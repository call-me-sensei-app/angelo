# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which model a new chat starts on: the model the chat it replaces uses, when that still fits.

A person can select a model other than the connection's catalog default. Previously each new chat fell back to that
catalog default, so the choice had to be made again. A new chat inherits the connection of the chat it replaces
(``ui.create_session`` and ``external_host.create_conversation``); it now inherits the model with it, under two limits:
only an explicit choice is carried (a chat running on its connection's default leaves the next one there), and only
when the new chat lands on the same connection and that connection still offers the model (a removed or renamed model
is never started).

The person's latest explicit choice is also remembered per connection (``new-chat-model.json`` in the state folder),
so "New chat" starts on it even when the chat on screen still runs on the old default: choosing the model once makes it
this connection's default for every chat started from then on. Choosing *Default* in the model menu clears it.

Pure: no bpy at import, so the host suite checks it (``test_native_new_chat_model``).
"""

FILE_NAME = "new-chat-model.json"


def for_chat(directory, current, connection_id, offered=None):
    """Carry a chat's explicit choice, else this connection's remembered choice, only if still offered."""
    from .chat_settings import stored_options
    if not connection_id:
        return ""
    same_connection = current is not None and getattr(current, "selection_connection_id", None) == connection_id
    if offered is not None:
        models = offered
    elif same_connection:
        models = getattr(current, "selection_models", None) or getattr(current, "models", None) or []
    else:
        models = []
    if current is not None:
        state = getattr(current, "state", None) or {}
        found = inherited_model(stored_options(state.get("options")).get("model") or "",
                                getattr(current, "selection_connection_id", None), connection_id, models)
        if found:
            return found
    return inherited_model(remembered(directory, connection_id), connection_id, connection_id, models)


def apply_new_chat(directory, current, controller, record, offered=None):
    """Apply an inherited or remembered model to ``controller`` before its first save, if still offered."""
    if not record:
        return ""
    inherited = for_chat(directory, current, record["id"], offered)
    if inherited:
        from .chat_settings import stored_options
        controller.state["options"] = stored_options(
            (controller.state.get("options") or {}) | {"model": inherited}, mode=record.get("mode"))
    return inherited


def inherit_external(directory, state):
    """Inherit the shown chat's ready coding connection and model for a fresh External MCP conversation.

    Approval floors already set on ``state["options"]`` are preserved unchanged; if no UI or ready coding connection is
    available (including non-GUI host tests), ``state`` stays unbound.
    """
    try:
        from . import ui
        from .chat_settings import stored_options
        shown = ui.get_controller()
        record = ui.connection_record(shown) if shown is not None else None
        if record is None or not ui.connection_ready(record):
            return ""
        if hasattr(ui, "is_coding") and not ui.is_coding(record):
            return ""
        provider = record["mode"]
        connection_id = record["id"]
        catalog = ui.catalogs() if hasattr(ui, "catalogs") else None
        offered = catalog.entries.get(connection_id) if catalog is not None and hasattr(catalog, "entries") else None
        model = for_chat(directory, shown, connection_id, offered)
        new_options = (
            stored_options((state.get("options") or {}) | {"model": model}, mode=provider)
            if model else None
        )
    except (ImportError, RuntimeError, ValueError, AttributeError, KeyError):
        return ""
    state["provider"] = provider
    state["connection_id"] = connection_id
    if model:
        state["model"] = model
        state["options"] = new_options
    return model


def memory_path(directory):
    from pathlib import Path
    return Path(directory) / FILE_NAME


def remembered(directory, connection_id):
    """The model remembered for ``connection_id`` ("" when none, or a file Angelo cannot read)."""
    if not directory or not connection_id:
        return ""
    try:
        from .studio_state import read_json
        value = read_json(memory_path(directory), {})
    except (OSError, ValueError):
        return ""
    chosen = value.get(connection_id) if isinstance(value, dict) else None
    return chosen[:128] if isinstance(chosen, str) else ""


def remember(directory, connection_id, model):
    """Keep the person's explicit choice for ``connection_id`` ("" clears it). Never raises: a chat starts without it."""
    if not directory or not connection_id:
        return
    try:
        from .studio_state import atomic_json, read_json
        path = memory_path(directory)
        value = read_json(path, {})
        value = dict(value) if isinstance(value, dict) else {}
        if model:
            value[connection_id] = model[:128]
        else:
            value.pop(connection_id, None)
        atomic_json(path, value)
    except (OSError, ValueError) as error:   # Remembered for nothing: the chat still starts.
        print("Angelo: new chat: could not remember the model:", error)


def inherited_model(chosen, chat_connection, connection_id, offered=()):
    """The model id a new chat starts on, or "" for the connection's own default.

    ``chosen``: the chat's explicit model (``stored_options(state["options"])["model"]``), "" when it runs on its
    connection's default. ``chat_connection``: the connection that chat is bound to. ``offered``: the model ids the
    new chat's connection lists now.
    """
    if not chosen or not connection_id or chat_connection != connection_id:
        return ""
    identities = {model["id"] if isinstance(model, dict) else model for model in offered}
    identities.discard("")
    return chosen if chosen in identities else ""
