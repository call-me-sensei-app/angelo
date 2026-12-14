# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""HappyWan video on an Alibaba Cloud Model Studio key: capability table, workspace hosts, and request body.

No Blender dependency. Read from Alibaba Cloud Model Studio's official API reference on 2026-12-10
(``https://www.alibabacloud.com/help/en/model-studio/happywan-video-generation-api-reference``):

* HappyWan models run only on the workspace-specific regional domain
  ``https://{WorkspaceId}.{region}.maas.aliyuncs.com/api/v1`` (the shared DashScope host is refused).
* ``POST /services/aigc/video-generation/video-synthesis`` with ``X-DashScope-Async: enable`` takes
  ``{"model", "input": {"prompt", "media": [{"type", "url"}]}, "parameters": {...}}`` where ``type`` is
  ``first_frame``, ``last_frame`` or ``reference_image`` (frames and references are mutually exclusive),
  ``resolution`` is uppercase (``480P`` / ``720P`` / ``1080P``), ``ratio`` is ``adaptive`` or an aspect
  ratio, ``duration`` is an integer in ``2..45``, and ``audio`` is boolean.
* Images go inline as ``data:<mime>;base64,...`` URIs (nothing uploaded to third-party storage). Reference
  videos require a public URL or Alibaba OSS upload, so local reference videos stay on fal.
"""

import re

from .display_text import Text
from .ui_text import n_

TEXT, IMAGE, REFERENCE = "text", "image", "reference"
_ASPECTS = ("21:9", "16:9", "4:3", "1:1", "3:4", "9:16")

# Official Model Studio deployment regions documented for HappyWan (2026-12-10).
REGIONS = (
    ("ap-southeast-1", "Singapore"),
    ("us-east-1", "US (Virginia)"),
    ("ap-northeast-1", "Japan (Tokyo)"),
    ("eu-central-1", "Germany (Frankfurt)"),
    ("cn-hongkong", "China (Hong Kong)"),
    ("cn-beijing", "China (Beijing)"),
)
DEFAULT_REGION = "ap-southeast-1"
REGION_IDS = frozenset(region_id for region_id, _label in REGIONS)
_WORKSPACE_RE = re.compile(r"[a-z0-9][a-z0-9-]{1,62}")
_HOST_RE = re.compile(
    r"^[a-z0-9][a-z0-9-]{1,62}\.(?:" + "|".join(re.escape(r) for r, _ in REGIONS) + r")\.maas\.aliyuncs\.com$"
)


def clean_workspace_id(value):
    """Validate and normalize an Alibaba Cloud Model Studio workspace ID (e.g. ``llm-xxxxxxxx``)."""
    text = str(value or "").strip().lower()
    if not _WORKSPACE_RE.fullmatch(text):
        raise ValueError(Text(n_("Enter a valid Model Studio workspace ID (for example llm-xxxxxxxx)")))
    return text


def valid_region(value):
    """Validate an Alibaba Cloud Model Studio region code (defaulting blank to Singapore)."""
    text = str(value or "").strip().lower() or DEFAULT_REGION
    if text not in REGION_IDS:
        raise ValueError(Text(n_("Choose a supported Alibaba Model Studio region")))
    return text


def workspace_host(workspace_id, region=DEFAULT_REGION):
    """Exact admitted hostname ``<workspace_id>.<region>.maas.aliyuncs.com``."""
    return f"{clean_workspace_id(workspace_id)}.{valid_region(region)}.maas.aliyuncs.com"


def workspace_base_url(workspace_id, region=DEFAULT_REGION):
    """Base API URL for a workspace-specific Model Studio connection."""
    return f"https://{workspace_host(workspace_id, region)}/api/v1"


def is_workspace_host(host):
    """Whether ``host`` is a strictly valid Alibaba Cloud Model Studio workspace hostname."""
    return isinstance(host, str) and bool(_HOST_RE.fullmatch(host.lower()))


def _happywan(name):
    # Angelo's canonical resolution labels are lowercase ("480p", "720p", "1080p") for seamless model-route
    # portability with fal; ``request`` converts to Alibaba's required uppercase ("480P", "720P", "1080P").
    return {"name": name, "durations": tuple(range(2, 46)), "duration_format": "integer",
            "resolutions": ("480p", "720p", "1080p"), "audio_field": "audio",
            "endpoints": {TEXT: "alibaba", IMAGE: "alibaba", REFERENCE: "alibaba"},
            "aspects": {TEXT: _ASPECTS, REFERENCE: _ASPECTS}, "frames": ("first_frame", "last_frame"),
            "references": ("reference_image", 50),
            "prompt_required": {TEXT: True, IMAGE: False, REFERENCE: False}}


MODELS = {
    "happywan": _happywan("HappyWan"),
    "happywan-prime": _happywan("HappyWan Prime"),
}
DEFAULT_MODEL = "happywan"


def _refusal(template, **fields):
    from .refusal_codes import coded
    from .studio_state import StudioValueError
    return coded(StudioValueError(template, **fields), "VALIDATION")


def request(model, prompt, options, first="", last="", references=(), videos=()):
    """The video-synthesis body for one generation. Images are HTTPS URLs or ``data:`` URIs."""
    from . import fal_models
    if model not in MODELS:
        raise _refusal(n_("Choose a supported video model"))
    if videos:
        raise _refusal(n_("This model can't use a reference video"))
    mode = fal_models.mode_for(bool(first), bool(last), len(references))
    found = fal_models.capabilities(model, mode)
    prompt = (prompt or "").strip()
    if found["prompt_required"] and not prompt:
        raise _refusal(n_("Describe the shot you want"))
    if len(prompt) > fal_models.MAX_PROMPT:
        raise _refusal(n_("Keep the video prompt under {count} characters"), count=f"{fal_models.MAX_PROMPT:,}")
    if len(references) > found["references"]:
        raise _refusal(n_("Use at most {count} reference images with this model"), count=found["references"])
    chosen = fal_models.checked_options(model, mode, options)
    input_body = {}
    if prompt:
        input_body["prompt"] = prompt
    if mode == IMAGE:
        media = [{"type": role, "url": url} for url, role in ((first, "first_frame"), (last, "last_frame")) if url]
        if media:
            input_body["media"] = media
    elif mode == REFERENCE:
        media = [{"type": "reference_image", "url": url} for url in references if url]
        if media:
            input_body["media"] = media
    parameters = {
        "reference_task_type": "reference" if mode == REFERENCE else "auto",
        "resolution": chosen["resolution"].upper(),
        "ratio": chosen["aspect"] or "adaptive",
        "duration": chosen["duration"],
        "audio": chosen["audio"],
        "output_format": "mp4",
        "watermark": False,
    }
    return "alibaba", {"model": model, "input": input_body, "parameters": parameters}
