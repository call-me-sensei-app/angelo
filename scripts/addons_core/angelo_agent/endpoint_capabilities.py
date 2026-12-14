# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Read whether a model on a custom or personal model server accepts image input, from the server's own API.

Contract: doc/angelo/ai_providers.rst, "Personal model servers". Model servers
report vision capability in their own metadata:

* OpenAI-compatible ``/v1/models`` entries (Strata, OpenRouter, vLLM and proxies):
  ``capabilities.vision`` / ``capabilities`` list, ``input_modalities`` /
  ``inputModalities`` (top-level or under ``architecture``), ``architecture.modality``
  (e.g. ``"text+image->text"``), ``modalities`` (dict or list), ``supports_vision``,
  or ``type`` (``"vlm"`` vs ``"llm"``).
* llama.cpp and Strata: ``GET /props`` reports ``modalities.vision`` (bool).
* LM Studio: ``GET /api/v1/models`` reports ``capabilities.vision`` per model;
  ``GET /api/v0/models`` reports ``type`` (``"vlm"`` vs ``"llm"``).
* Ollama: ``POST /api/show`` reports ``capabilities`` (containing ``"vision"``)
  and, on older builds, vision/projector keys under ``model_info``.

Every reader returns ``True``, ``False``, or ``None`` (unknown: the server did
not say, so callers never clip multimodal models). Standard library only; no bpy.
"""

import json

from .endpoint_check_window import same_model

_IMAGE_WORDS = frozenset({"image", "images", "vision"})
_detected = {}   # (endpoint_id, model_id) -> bool: live server-reported image support from Test connection.


def detected(endpoint_id, model_id):
    """Live server-reported image-input capability for ``(endpoint_id, model_id)``, or None."""
    return _detected.get((endpoint_id, model_id))


def set_detected(endpoint_id, model_images):
    """Store live server-reported image support for ``endpoint_id``'s models (Test connection)."""
    for model_id, value in (model_images or {}).items():
        if isinstance(model_id, str) and isinstance(value, bool):
            _detected[(endpoint_id, model_id)] = value


def clear_detected(endpoint_id=None):
    """Forget cached live-detected image capabilities for ``endpoint_id``, or all when omitted."""
    if endpoint_id is None:
        _detected.clear()
        return
    for key in [k for k in _detected if k[0] == endpoint_id]:
        _detected.pop(key, None)


def prune_detected(present_ids):
    """Drop cached live-detected image capabilities for endpoints no longer in ``present_ids``."""
    for key in [k for k in _detected if k[0] not in present_ids]:
        _detected.pop(key, None)


def _from_string_list(values):
    """Whether a non-empty list of modality/capability strings includes image/vision, else None."""
    if not isinstance(values, list):
        return None
    words = [item.strip().lower() for item in values if isinstance(item, str) and item.strip()]
    if not words:
        return None
    return any(word in _IMAGE_WORDS for word in words)


def _from_architecture(arch):
    if not isinstance(arch, dict):
        return None
    for key in ("input_modalities", "inputModalities"):
        found = _from_string_list(arch.get(key))
        if found is not None:
            return found
    modality = arch.get("modality")
    if isinstance(modality, str) and "->" in modality:
        inputs = modality.split("->", 1)[0].strip().lower()
        if inputs:
            parts = {part.strip() for part in inputs.replace(",", "+").split("+") if part.strip()}
            return bool(parts & _IMAGE_WORDS)
    return None


def _from_modalities(modalities):
    if isinstance(modalities, dict):
        for key in ("vision", "image"):
            if isinstance(modalities.get(key), bool):
                return modalities[key]
        return _from_string_list(modalities.get("input"))
    return _from_string_list(modalities)


def images_from_model_entry(entry):
    """``True``, ``False``, or ``None`` for one model object from ``/v1/models`` or an LM Studio model list."""
    if not isinstance(entry, dict):
        return None
    # Check explicit capabilities first: LM Studio v1 uses type="llm" even for vision models.
    caps = entry.get("capabilities")
    if isinstance(caps, dict):
        for key in ("vision", "image", "images"):
            if isinstance(caps.get(key), bool):
                return caps[key]
    else:
        found = _from_string_list(caps)
        if found is not None:
            return found
    for key in ("input_modalities", "inputModalities"):
        found = _from_string_list(entry.get(key))
        if found is not None:
            return found
    found = _from_architecture(entry.get("architecture"))
    if found is not None:
        return found
    found = _from_modalities(entry.get("modalities"))
    if found is not None:
        return found
    for key in ("supports_vision", "vision"):
        if isinstance(entry.get(key), bool):
            return entry[key]
    kind = entry.get("type")
    if isinstance(kind, str):
        lowered = kind.strip().lower()
        if lowered == "vlm":
            return True
        if lowered == "llm":
            return False
    return None


def from_models_list(value):
    """``{model_id: bool}`` for entries in a ``/v1/models`` payload whose image support is explicitly stated."""
    entries = value.get("data") if isinstance(value, dict) else None
    output = {}
    for entry in entries if isinstance(entries, list) else ():
        if not isinstance(entry, dict):
            continue
        model = entry.get("id")
        if not isinstance(model, str) or not model or model in output:
            continue
        found = images_from_model_entry(entry)
        if found is not None:
            output[model] = found
    return output


def from_props(props):
    """Whether a llama.cpp / Strata ``GET /props`` answer enables vision input, or None."""
    if not isinstance(props, dict):
        return None
    modalities = props.get("modalities")
    if isinstance(modalities, dict) and isinstance(modalities.get("vision"), bool):
        return modalities["vision"]
    return None


def from_ollama_show(shown):
    """Whether an Ollama ``POST /api/show`` answer supports vision input, or None."""
    if not isinstance(shown, dict):
        return None
    found = _from_string_list(shown.get("capabilities"))
    if found is not None:
        return found
    info = shown.get("model_info")
    if isinstance(info, dict):
        for key in info:
            lowered = str(key).lower()
            if ".vision." in lowered or lowered.startswith("clip.") or lowered.endswith(".mmproj"):
                return True
    return None


def _lm_studio_v1_matches(entry, model):
    if not isinstance(entry, dict):
        return False
    for key in ("key", "id"):
        if same_model(entry.get(key), model):
            return True
    instances = entry.get("loaded_instances")
    if isinstance(instances, list):
        return any(isinstance(inst, dict) and same_model(inst.get("id"), model) for inst in instances)
    return False


def from_lm_studio_v1(listed, model):
    """Whether an LM Studio ``GET /api/v1/models`` answer marks ``model`` as vision-capable, or None."""
    models = listed.get("models") if isinstance(listed, dict) else None
    if not isinstance(models, list):
        return None
    entry = next((m for m in models if _lm_studio_v1_matches(m, model)), None)
    return images_from_model_entry(entry) if entry is not None else None


def from_lm_studio_v0(listed, model):
    """Whether an LM Studio ``GET /api/v0/models`` answer marks ``model`` as vision-capable, or None."""
    data = listed.get("data") if isinstance(listed, dict) else None
    if not isinstance(data, list):
        return None
    entry = next((m for m in data if isinstance(m, dict) and same_model(m.get("id"), model)), None)
    return images_from_model_entry(entry) if entry is not None else None


def cached_asker(ask):
    """Wrap ``ask(path, body=None)`` so one Test connection run fetches each probe URL/body at most once."""
    cache = {}

    def cached(path, body=None):
        key = (path, None if body is None else json.dumps(body, sort_keys=True))
        if key not in cache:
            cache[key] = ask(path, body)
        return cache[key]
    return cached


def _from_v1_models(ask, model):
    listed = ask("/v1/models")
    data = listed.get("data") if isinstance(listed, dict) else None
    if not isinstance(data, list):
        return None
    entry = next((m for m in data if isinstance(m, dict) and same_model(m.get("id"), model)), None)
    return images_from_model_entry(entry) if entry is not None else None


def _is_ollama(ask):
    ps = ask("/api/ps")
    if isinstance(ps, dict) and isinstance(ps.get("models"), list):
        return True
    version = ask("/api/version")
    return isinstance(version, dict) and isinstance(version.get("version"), str)


def read(ask, model):
    """Whether the server reports image-input support for ``model``: ``True``, ``False``, or ``None``."""
    found = _from_v1_models(ask, model)
    if found is not None:
        return found
    found = from_props(ask("/props"))
    if found is not None:
        return found
    found = from_lm_studio_v1(ask("/api/v1/models"), model)
    if found is not None:
        return found
    found = from_lm_studio_v0(ask("/api/v0/models"), model)
    if found is not None:
        return found
    if _is_ollama(ask):
        return from_ollama_show(ask("/api/show", {"model": model}))
    return None
