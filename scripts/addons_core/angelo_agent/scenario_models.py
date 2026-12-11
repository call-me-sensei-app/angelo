# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scenario custom LoRA models: Basic auth, project scoping, multi-LoRA composition, and request body.

No Blender dependency. Verified against Scenario's REST API v1 on 2026-12-10:

* Base URL ``https://api.cloud.scenario.com/v1`` (Angelo team gateway route ``/v1/scenario``).
* Personal BYOK uses HTTP Basic auth ``Authorization: Basic <base64(api_key:api_secret)>``; team
  connections use Angelo team Bearer tokens (provider keys stay on Angelo's servers).
* ``POST /generate/custom/{modelId}`` accepts ``prompt``, ``width``, ``height``, ``numOutputs``,
  optional ``negativePrompt``, ``guidance``, ``numInferenceSteps``, ``seed``, multi-LoRA
  ``loras: [{"modelId", "weight"}]``, ``projectId`` scoping, and img2img ``image`` + ``strength``.
"""

import base64
import math
import re

from .display_text import Text
from .provider_errors import REDACTED, credential_values
from .ui_text import n_

BASE_URL = "https://api.cloud.scenario.com/v1"
SERVICE_HOST = "api.cloud.scenario.com"
TEAM_GATEWAY_PATH = "/v1/scenario"
DEFAULT_MODEL = "scenario-custom"
_ASPECTS = ("1:1", "16:9", "9:16", "4:3", "3:4", "21:9")
_RESOLUTIONS = ("1K", "2K")
MODELS = {DEFAULT_MODEL: {"name": "Scenario Studio LoRA", "resolutions": _RESOLUTIONS, "aspects": _ASPECTS}}
_DIMENSIONS_1K = {
    "1:1": (1024, 1024), "16:9": (1344, 768), "9:16": (768, 1344),
    "4:3": (1152, 896), "3:4": (896, 1152), "21:9": (1536, 640),
}
MAX_LORAS, MAX_PROMPT, MAX_NEGATIVE_PROMPT = 5, 16000, 4000
MIN_LORA_WEIGHT, MAX_LORA_WEIGHT, DEFAULT_LORA_WEIGHT = 0.05, 2.0, 1.0
MIN_GUIDANCE, MAX_GUIDANCE, MIN_STEPS, MAX_STEPS = 1.0, 20.0, 1, 60
MIN_STRENGTH, MAX_STRENGTH, DEFAULT_STRENGTH = 0.05, 1.0, 0.75
MAX_SEED = (1 << 53) - 1

_PROJECT_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,128}")
_MODEL_ID_RE = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
_BASIC_RE = re.compile(r"\bBasic\s+[A-Za-z0-9+/=_-]+", re.IGNORECASE)


def _refusal(template, **fields):
    from .refusal_codes import coded
    from .studio_state import StudioValueError
    return coded(StudioValueError(template, **fields), "VALIDATION")


def basic_auth_header(credential):
    """Build ``{"Authorization": "Basic <b64>"}`` from ``api_key:api_secret`` or an already-prefixed ``Basic ...``."""
    err = ValueError(Text(n_("Enter both your Scenario API key and API secret (or paste api_key:api_secret without spaces)")))
    if not isinstance(credential, str) or not credential or len(credential) > 4096:
        raise err
    if credential.startswith("Basic "):
        token = credential[6:]
        if not token or any(ord(c) < 33 or ord(c) > 126 for c in token):
            raise err
        try:
            pair = base64.b64decode(token.encode("ascii"), validate=True).decode("ascii")
        except (ValueError, UnicodeError):
            raise err from None
    else:
        pair = credential
    if not pair or len(pair) > 4096 or any(ord(c) < 33 or ord(c) > 126 for c in pair):
        raise err
    api_key, sep, api_secret = pair.partition(":")
    if not sep or not api_key or not api_secret:
        raise err
    return {"Authorization": "Basic " + base64.b64encode(f"{api_key}:{api_secret}".encode("ascii")).decode("ascii")}


def credential_secrets(headers=None, credential=None):
    """Collect raw key/secret, ``key:secret`` pair, and Base64 Basic token strings for exact-match redaction."""
    found = list(credential_values(headers))
    items = ([credential] if isinstance(credential, str) and credential else []) + [
        v for k, v in (headers or {}).items()
        if isinstance(v, str) and any(p in k.lower() for p in ("auth", "key", "token"))
    ]
    for item in items:
        found.append(item)
        if item.startswith("Basic ") and item[6:]:
            token = item[6:]
            found.append(token)
            try:
                decoded = base64.b64decode(token.encode("ascii"), validate=True).decode("ascii")
            except (ValueError, UnicodeError):
                decoded = ""
            if decoded:
                found.append(decoded)
                item = decoded
        if ":" in item and not item.startswith("Bearer "):
            api_key, _, api_secret = item.partition(":")
            b64 = base64.b64encode(item.encode("ascii", "ignore")).decode("ascii")
            found.extend(s for s in (api_secret, b64, "Basic " + b64, api_key if len(api_key) >= 4 else "") if s)
    return tuple(sorted(dict.fromkeys(s for s in found if isinstance(s, str) and len(s) >= 3), key=len, reverse=True))


def redact_text(text, headers=None, credential=None, binding=None):
    """Redact Scenario raw secrets, Base64 Basic headers/tokens, and team credentials from ``text``."""
    out = str(text)
    for secret in credential_secrets(headers, credential):
        out = out.replace(secret, REDACTED)
    out = _BASIC_RE.sub(REDACTED, out)
    return binding.redact(out) if binding is not None and hasattr(binding, "redact") else out


def clean_project_id(value):
    """Validate an optional Scenario project ID (blank returns ``""``)."""
    if value is None or value == "":
        return ""
    if not isinstance(value, str) or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError(Text(n_("Enter a valid Scenario project ID")))
    text = value.strip()
    if text and not _PROJECT_ID_RE.fullmatch(text):
        raise ValueError(Text(n_("Enter a valid Scenario project ID")))
    return text


def clean_model_id(value):
    """Validate a Scenario model or LoRA identifier (rejecting path traversal and control characters)."""
    if not isinstance(value, str) or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise _refusal(n_("Enter a valid Scenario model or LoRA ID"))
    text = value.strip()
    if not text or text == "." or ".." in text or not _MODEL_ID_RE.fullmatch(text):
        raise _refusal(n_("Enter a valid Scenario model or LoRA ID"))
    return text


def _bounded(value, low, high, template, *, integer=False):
    if isinstance(value, bool) or (integer and isinstance(value, float)):
        raise _refusal(template)
    try:
        number = int(value) if integer else float(value)
    except (TypeError, ValueError):
        raise _refusal(template) from None
    if not math.isfinite(number) or not low <= number <= high:
        raise _refusal(template)
    return number if integer else round(number, 4)


def _clean_lora_entry(entry):
    if isinstance(entry, dict):
        raw_id = entry.get("id") if "id" in entry else entry.get("modelId")
        raw_weight = entry.get("weight", DEFAULT_LORA_WEIGHT)
    elif isinstance(entry, (list, tuple)) and len(entry) in (1, 2):
        raw_id, raw_weight = entry[0], (entry[1] if len(entry) == 2 else DEFAULT_LORA_WEIGHT)
    elif isinstance(entry, str):
        left, sep, right = entry.strip().rpartition(":")
        raw_id, raw_weight = (left, right) if sep else (entry.strip(), DEFAULT_LORA_WEIGHT)
    else:
        raise _refusal(n_("Enter each Scenario LoRA as an ID with an optional weight between 0.05 and 2.0"))
    weight = (DEFAULT_LORA_WEIGHT if raw_weight is None else
              _bounded(raw_weight, MIN_LORA_WEIGHT, MAX_LORA_WEIGHT,
                       n_("LoRA weight must be between 0.05 and 2.0")))
    return {"id": clean_model_id(raw_id), "weight": weight}


def parse_loras_spec(text):
    """Parse a comma-separated UI LoRA specification such as ``'style_lora_1:0.8, char_lora_2:0.9'``."""
    if text is None:
        return []
    if not isinstance(text, str):
        raise _refusal(n_("Enter Scenario LoRAs as comma-separated IDs with optional weights"))
    return clean_loras([part.strip() for part in text.split(",") if part.strip()])


def clean_loras(loras):
    """Validate up to ``MAX_LORAS`` Scenario LoRA entries (dicts, tuples, or ``'id:weight'`` strings)."""
    if loras is None or loras == "":
        return []
    if isinstance(loras, str):
        return parse_loras_spec(loras)
    if not isinstance(loras, (list, tuple)):
        raise _refusal(n_("Provide Scenario LoRAs as a list of IDs and weights"))
    if len(loras) > MAX_LORAS:
        raise _refusal(n_("Combine at most {count} Scenario LoRAs at once"), count=MAX_LORAS)
    cleaned, seen = [], set()
    for entry in loras:
        item = _clean_lora_entry(entry)
        if item["id"] in seen:
            raise _refusal(n_("Remove duplicate Scenario LoRA '{lora}'"), lora=item["id"])
        seen.add(item["id"])
        cleaned.append(item)
    return cleaned


def dimensions(aspect="1:1", resolution="1K"):
    """Map ``(aspect, resolution)`` to Scenario ``(width, height)`` pixel dimensions (all multiples of 16)."""
    if aspect not in _DIMENSIONS_1K:
        raise _refusal(n_("Scenario doesn't offer that aspect ratio"))
    if resolution not in _RESOLUTIONS:
        raise _refusal(n_("Scenario doesn't offer that resolution"))
    width, height = _DIMENSIONS_1K[aspect]
    return (width * 2, height * 2) if resolution == "2K" else (width, height)


def request(model, prompt, options, references=(), *, project_id=""):
    """Build Scenario ``(endpoint, body)`` for ``POST /generate/custom/{modelId}``."""
    opts = dict(options or {})
    loras = clean_loras(opts.get("loras"))
    if model != DEFAULT_MODEL:
        target_id = clean_model_id(model)
    elif opts.get("scenario_model_id"):
        target_id = clean_model_id(opts["scenario_model_id"])
    elif loras:
        target_id = loras[0]["id"]
    else:
        raise _refusal(n_("Choose a Scenario model or LoRA before generating"))
    text = prompt.strip() if isinstance(prompt, str) else ""
    if not text:
        raise _refusal(n_("Describe what you want to generate"))
    if len(text) > MAX_PROMPT:
        raise _refusal(n_("Keep the prompt under {count} characters"), count=f"{MAX_PROMPT:,}")
    refs = list(references or ())
    if len(refs) > 1:
        raise _refusal(n_("Scenario image-to-image uses at most one reference image"))
    width, height = dimensions(opts.get("aspect") or "1:1", opts.get("resolution") or "1K")
    body = {"prompt": text, "width": width, "height": height, "numOutputs": 1}
    neg = opts.get("negative_prompt") if "negative_prompt" in opts else opts.get("negativePrompt")
    if neg not in (None, ""):
        if not isinstance(neg, str) or len(neg.strip()) > MAX_NEGATIVE_PROMPT:
            raise _refusal(n_("Keep the negative prompt under {count} characters"), count=f"{MAX_NEGATIVE_PROMPT:,}")
        if neg.strip():
            body["negativePrompt"] = neg.strip()
    if opts.get("guidance") not in (None, ""):
        body["guidance"] = _bounded(opts["guidance"], MIN_GUIDANCE, MAX_GUIDANCE,
                                    n_("Guidance scale must be between 1.0 and 20.0"))
    steps = opts.get("steps", opts.get("num_inference_steps", opts.get("numInferenceSteps")))
    if steps not in (None, ""):
        body["numInferenceSteps"] = _bounded(steps, MIN_STEPS, MAX_STEPS,
                                             n_("Inference steps must be a whole number between 1 and 60"), integer=True)
    if opts.get("seed") not in (None, ""):
        body["seed"] = _bounded(opts["seed"], 0, MAX_SEED, n_("Seed must be a whole number of 0 or greater"), integer=True)
    if loras:
        body["loras"] = [{"modelId": item["id"], "weight": item["weight"]} for item in loras]
    scoped, opt_pid = clean_project_id(project_id), clean_project_id(opts.get("project_id", ""))
    if scoped and opt_pid and scoped != opt_pid:
        raise _refusal(n_("This connection is scoped to Scenario project '{project}'"), project=scoped)
    if scoped or opt_pid:
        body["projectId"] = scoped or opt_pid
    strength = (DEFAULT_STRENGTH if opts.get("strength") in (None, "") else
                _bounded(opts["strength"], MIN_STRENGTH, MAX_STRENGTH,
                         n_("Image strength must be between 0.05 and 1.0")))
    if refs:
        if not isinstance(refs[0], str) or not refs[0].strip():
            raise _refusal(n_("Provide a valid reference image URL or data URI"))
        body["image"], body["strength"] = refs[0], strength
    return f"/generate/custom/{target_id}", body
