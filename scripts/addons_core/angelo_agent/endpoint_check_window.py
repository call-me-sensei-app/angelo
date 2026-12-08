# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The context window a person's own model server gives a model, read from the server's own API.

Contract: doc/angelo/ai_providers.rst, "Personal model servers" (Test connection).
Test connection's context check (``endpoint_check_context``) can always measure
the window by sending a request as long as Angelo's, but on a model running on
one computer that request takes minutes, and some servers report no token
counts at all, so the measurement can't tell. The common local servers say the
window themselves:

* Ollama: ``/api/ps`` names each loaded model's ``context_length``; ``/api/show``
  gives the model's own maximum (``<architecture>.context_length``).
* LM Studio: ``/api/v0/models`` gives ``loaded_context_length`` and
  ``max_context_length``.
* llama.cpp's server: ``/props`` gives ``default_generation_settings.n_ctx``,
  one request slot's context.
* vLLM: its model list gives ``max_model_len``.

Each is asked after the check's first request, which loads the model on a server
that loads models on demand. Every request is short and quiet: a server that
doesn't answer one, or answers in another shape, gives nothing, and the check
measures instead. Standard library only; no bpy. Blocking: call it off the main
thread.
"""

import json
from dataclasses import dataclass

PROBE_TIMEOUT = 5.0     # Seconds for each question: a local server answers these at once.
PROBE_BYTES = 1024 * 1024


@dataclass(frozen=True)
class Window:
    served: int | None    # The context the server gives the model now, in tokens.
    maximum: int | None   # The model's own longest context, in tokens.


def same_model(a, b):
    """Whether two model names are one model: Ollama reads a name without a tag as ``name:latest``."""
    def canonical(name):
        name = str(name or "")
        return name if ":" in name.rsplit("/", 1)[-1] else name + ":latest"
    return bool(a) and bool(b) and canonical(a) == canonical(b)


def _count(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _ollama(ask, model):
    loaded = ask("/api/ps")
    if not isinstance(loaded, dict) or not isinstance(loaded.get("models"), list):
        return None
    served = next((_count(m.get("context_length")) for m in loaded["models"] if isinstance(m, dict)
                   and (same_model(m.get("name"), model) or same_model(m.get("model"), model))), None)
    shown = ask("/api/show", {"model": model})
    info = shown.get("model_info") if isinstance(shown, dict) else None
    maximum = next((_count(v) for k, v in info.items() if str(k).endswith(".context_length")), None) \
        if isinstance(info, dict) else None
    return Window(served, maximum)


def _lm_studio(ask, model):
    listed = ask("/api/v0/models")
    if not isinstance(listed, dict) or not isinstance(listed.get("data"), list):
        return None
    entry = next((m for m in listed["data"] if isinstance(m, dict) and same_model(m.get("id"), model)), None)
    if entry is None:
        return None
    return Window(_count(entry.get("loaded_context_length")), _count(entry.get("max_context_length")))


def _llama_cpp(ask, model):
    props = ask("/props")
    settings = props.get("default_generation_settings") if isinstance(props, dict) else None
    if not isinstance(settings, dict) or _count(settings.get("n_ctx")) is None:
        return None
    return Window(_count(settings.get("n_ctx")), None)


def _vllm(ask, model):
    listed = ask("/v1/models")
    data = listed.get("data") if isinstance(listed, dict) else None
    entry = next((m for m in data or () if isinstance(m, dict) and same_model(m.get("id"), model)), None)
    if entry is None or _count(entry.get("max_model_len")) is None:
        return None
    return Window(_count(entry["max_model_len"]), None)


SERVERS = (_ollama, _lm_studio, _llama_cpp, _vllm)


def read(ask, model):
    """The ``Window`` ``model`` has on the server, or None when the server doesn't say. ``ask(path, body=None)``
    returns the parsed JSON of one request under the server's address, or None for any failure."""
    for server in SERVERS:
        window = server(ask, model)
        if window is not None and (window.served or window.maximum):
            return window
    return None


def asker(opener, endpoint, format_id, key):
    """``ask(path, body=None)`` for ``read``: one quiet request under ``endpoint``'s address, with the person's key
    sent as ``format_id``'s requests send it."""
    from . import endpoint_check
    import urllib.request
    headers = endpoint_check._headers(endpoint, format_id, key, False)

    def ask(path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(endpoint.base_url + path, data=data, headers=headers,
                                         method="POST" if data is not None else "GET")
        try:
            with opener.open(request, timeout=PROBE_TIMEOUT) as response:
                return json.loads(response.read(PROBE_BYTES) or b"null")
        except (OSError, ValueError):   # Unreachable, refused, an HTTP error (URLError/HTTPError are OSErrors), or
            return None                 # not JSON: this server doesn't say, and the check measures instead.
    return ask
