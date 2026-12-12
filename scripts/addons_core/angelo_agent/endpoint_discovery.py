# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Find the models a model server on the person's own network offers, before they add it (personal endpoints).

Contract: doc/angelo/ai_providers.rst, "Personal model servers". One ``GET`` of
the server's OpenAI-style model list (``/v1/models``, which Ollama, LM Studio,
vLLM and llama.cpp's server all answer, ``{"data": [{"id": ...}]}``), straight
to its host: no proxy, no redirects, its name checked on every connection
(``endpoint_check``'s opener, ``endpoint_pin``), the person's
key only when they typed one. Every model the server lists is offered in the
order it lists them; Angelo picks none by name, since a server's names say
nothing reliable about what a model can do (Test connection does).

Standard library only; no bpy. ``models`` is blocking: call it off the main thread.
"""

import json
import threading
import urllib.error
import urllib.request

from .display_text import Text
from .endpoint_network_reason import reason as network_reason
from .ui_text import n_

TIMEOUT = 15.0            # Seconds: a local server answers its list at once; a sleeping one may take a moment.
MAX_MODELS = 200          # The most names one list offers.
MAX_BYTES = 4 * 1024 * 1024
_thread = threading.local()   # Per-thread image capabilities parsed from the last ``models`` response.

NOT_OWN_NETWORK = n_("Use a server on this computer or your own network, such as http://localhost:11434 (Ollama) or "
                     "http://localhost:1234 (LM Studio). Your organization's servers come from your Angelo team.")
UNREACHABLE = n_("Nothing answered at {address}. Check that the server is running and listening there ({message}).")
NO_LIST = n_("{address} has no model list (/v1/models). Check the address: it is the server's own, such as "
             "http://localhost:11434.")
KEY_REFUSED = n_("The server refused the request (HTTP {status}). Add the key it expects.")
HTTP_ERROR = n_("The server answered HTTP {status}: {message}")
EMPTY = n_("The server lists no models. Download or load a model on it first, then search again.")
BAD_REPLY = n_("The server's model list isn't one Angelo can read ({message}).")
FAILED = n_("Couldn't search for models: {message}")


def _opener():
    from .endpoint_check import _opener as opener
    return opener(personal=True)


def _clean(text, key):
    text = " ".join(str(text).split())
    return (text.replace(key, "[REDACTED]") if key else text)[:200]


def names(value):
    """The model names of a ``/v1/models`` answer, in its order, without repeats."""
    entries = value.get("data") if isinstance(value, dict) else None
    output = []
    for entry in entries if isinstance(entries, list) else ():
        model = entry.get("id") if isinstance(entry, dict) else None
        if isinstance(model, str) and model and model not in output:
            output.append(model)
    return output[:MAX_MODELS]


def clear_thread_images():
    """Clear per-thread image capabilities before calling ``models`` on a worker thread."""
    _thread.images = {}


def take_thread_images():
    """Return and clear ``{model_id: bool}`` advertised by the last ``models`` call on this thread."""
    found = dict(getattr(_thread, "images", None) or {})
    _thread.images = {}
    return found


def models(root, key="", opener=None):
    """``("done", [names])`` or ``("failed", Text)`` for the server at ``root`` (its root URL, without ``/v1``)."""
    from . import credential_binding, endpoint_capabilities
    from .custom_endpoints import model_name
    _thread.images = {}
    if key:
        try:
            key = credential_binding.clean_key(key, route=credential_binding.personal_discovery_route(root))
        except ValueError as error:
            return "failed", Text(FAILED, message=str(error)[:200])
    opener = opener or _opener()
    headers = {"Accept": "application/json", "User-Agent": "Angelo-EndpointCheck/1"}
    if key:
        headers["Authorization"] = "Bearer " + key
    request = urllib.request.Request(root + "/v1/models", headers=headers, method="GET")
    try:
        with opener.open(request, timeout=TIMEOUT) as response:
            body = response.read(MAX_BYTES)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return "failed", Text(NO_LIST, address=root)
        if error.code in (401, 403):
            return "failed", Text(KEY_REFUSED, status=error.code)
        message = _clean(error.read(4096).decode("utf-8", "replace"), key)
        return "failed", Text(HTTP_ERROR, status=error.code, message=message)
    except urllib.error.URLError as error:
        from .endpoint_pin import Refused
        if isinstance(error.reason, Refused):   # The name points outside the person's own network now.
            return "failed", error.reason.text
        return "failed", Text(UNREACHABLE, address=root, message=network_reason(error))
    except (OSError, ValueError) as error:
        return "failed", Text(UNREACHABLE, address=root, message=network_reason(error))
    try:
        parsed = json.loads(body or b"{}")
        found = names(parsed)
    except ValueError as error:
        return "failed", Text(BAD_REPLY, message=_clean(error, key))
    found = [name for name in found if model_name(name)]   # Only names Angelo can send as they are.
    if found:
        advertised = endpoint_capabilities.from_models_list(parsed)
        _thread.images = {name: advertised[name] for name in found if name in advertised}
    return ("done", found) if found else ("failed", Text(EMPTY))
