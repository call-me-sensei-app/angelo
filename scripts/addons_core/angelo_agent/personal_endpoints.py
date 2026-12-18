# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The person's own model servers (personal endpoints): what they added in AI Providers, kept in a file of their own.

Contract: doc/angelo/ai_providers.rst, "Personal model servers". A person points
Angelo's agent at a server on their own computer or network (Ollama, LM Studio,
vLLM, llama.cpp's server or any server speaking OpenAI's Responses API or
Anthropic's Messages API), with no team and, when the server checks none, no key.

* **Where**: ``personal_endpoints.json`` beside ``connections.json`` in the
  person's own connection folder (``ui.connection_directory``). Not in
  ``connections.json``: an older build that saves that file keeps only the
  records whose modes it knows, so it would drop these. Each entry is the JSON
  shape an organization's endpoint has (``custom_endpoints.endpoint``, source
  ``personal``), parsed with the same rules plus the personal ones (a host on the
  person's own network, their own key or none). No key is ever written here: a
  key lives in the OS key store (``personal_endpoint_ui``).
* **Writes** (``add``, ``remove``) re-read the file under ``connections.lock``'s
  sibling lock, change it and replace it whole, so two windows never undo each
  other's change. A file that can't be read now is never written over as if empty
  (``kept_state``): ``add`` and ``remove`` refuse; a damaged one is kept beside it
  first.
* **Describing a server** (``describe``): the person's address, format and chosen
  models become an entry. The address is the server's root or its OpenAI-style
  ``/v1`` prefix, written either way: Codex adds ``/responses`` to the
  ``/v1`` address, Claude Code adds ``/v1/messages`` to the root.

Standard library only; no bpy.
"""

import errno
import json
import os
import tempfile
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from . import credential_binding, custom_endpoints, kept_state, shared_replace
from .connections import metadata_lock
from .display_text import Text
from .ui_text import n_

FILE = "personal_endpoints.json"
LOCK = "personal-endpoints.lock"
VERSION = 1
MAX_ENDPOINTS = custom_endpoints.MAX_ENDPOINTS
# Under the server's root: where each format's requests go (``custom_endpoints.Format.path``).
FORMAT_PATHS = {"openai-responses": "/v1", "anthropic-messages": ""}
FORMATS = tuple(FORMAT_PATHS)   # What a person can choose: the formats Ollama, LM Studio and vLLM all serve.


UNREADABLE = n_("Your model servers can't be read now; nothing was changed.")
DAMAGED = n_("Your model servers' file is damaged and couldn't be set aside; nothing was changed.")
NOT_SAVED = n_("Your model servers couldn't be saved; nothing was changed ({reason}).")
TOO_MANY = n_("You can add up to {count} model servers. Remove one first.")


class StoreError(OSError):
    """The file can't be changed now (unreadable, or not written); nothing was changed. ``args[1]``: a ``Text``."""


def path_in(directory):
    return Path(directory) / FILE


def load(directory):
    """``(endpoints, left_out, state)``: the usable personal endpoints, how many stored entries were not usable, and
    the file's ``kept_state`` state (``UNKNOWN`` or ``DAMAGED`` give no endpoints)."""
    raw, state = kept_state.read(path_in(directory))
    if state != kept_state.OK:
        return (), (1 if state == kept_state.DAMAGED else 0), state
    entries = raw.get("endpoints") if isinstance(raw, dict) else None
    if not isinstance(entries, list):
        return (), 1, kept_state.DAMAGED
    endpoints, left_out = custom_endpoints.endpoints(entries, source="personal")
    return endpoints, left_out, state


def root_url(address):
    """The server's normalized root from what the person typed (``http://localhost:11434`` or ``…/v1``), or None when
    it is not an address a personal endpoint may have (``credential_binding.normalize_destination``)."""
    return credential_binding.normalize_destination(address, personal=True, strip_v1=True)


def describe(name, address, format_id, models, with_key, model_images=None):
    """The stored entry of a new personal endpoint, or None when any part is unusable. ``models``: the server's model
    names the person chose, in that format; ``with_key``: whether the person gave a key (credential ``member_key``),
    else the server checks none; ``model_images``: optional ``{model_id: bool}`` advertised by the server."""
    root = root_url(address)
    if root is None or format_id not in FORMAT_PATHS or not models:
        return None
    images_map = model_images if isinstance(model_images, dict) else {}
    described_models = []
    for model in models:
        item = {"id": model, "format": format_id}
        if isinstance(images_map.get(model), bool):
            item["images"] = images_map[model]
        described_models.append(item)
    entry = {"id": uuid.uuid4().hex, "name": (name or "").strip()[:64] or urlsplit(root).hostname,
             "baseUrl": root, "server": "other",
             "formats": {format_id: {"path": FORMAT_PATHS[format_id]}},
             "credential": "member_key" if with_key else "none",
             "models": described_models}
    return entry if custom_endpoints.endpoint(entry, source="personal") is not None else None


def _read_entries(path):
    """The stored entries for a change, or ``StoreError`` when the file can't be read now. A damaged file is kept
    beside it first (``kept_state.keep_before_write``) and read as empty."""
    raw, state = kept_state.read(path)
    if state == kept_state.NONE:
        return []
    if state == kept_state.UNKNOWN:
        raise StoreError(errno.EIO, Text(UNREADABLE))
    entries = raw.get("endpoints") if state == kept_state.OK and isinstance(raw, dict) else None
    if not isinstance(entries, list):
        if not kept_state.keep_before_write(path):
            raise StoreError(errno.EIO, Text(DAMAGED))
        return []
    return entries


def _write(directory, entries):
    path = path_in(directory)
    fd, temporary = tempfile.mkstemp(prefix=".personal-endpoints-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"version": VERSION, "endpoints": entries}, handle, allow_nan=False, indent=1)
            handle.flush()
            os.fsync(handle.fileno())
        shared_replace.replace(temporary, path)
    except OSError as error:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise StoreError(errno.EIO, Text(NOT_SAVED, reason=type(error).__name__)) from None


def add(directory, entry):
    """Store ``entry`` (``describe``'s); ``StoreError`` when it can't be, ``ValueError`` when there are already
    ``MAX_ENDPOINTS``. Returns its endpoint id."""
    with metadata_lock(directory, LOCK):
        entries = _read_entries(path_in(directory))
        if len(entries) >= MAX_ENDPOINTS:
            raise ValueError(Text(TOO_MANY, count=MAX_ENDPOINTS))
        entries.append(entry)
        _write(directory, entries)
    return entry["id"]


def remove(directory, endpoint_id):
    """Remove the endpoint with ``endpoint_id``; True when it was there. ``StoreError`` when the file can't be
    changed."""
    with metadata_lock(directory, LOCK):
        entries = _read_entries(path_in(directory))
        kept = [e for e in entries if not (isinstance(e, dict) and e.get("id") == endpoint_id)]
        if len(kept) == len(entries):
            return False
        _write(directory, kept)
    return True


def update_model_images(directory, endpoint_id, model_images):
    """Persist live-detected ``{model_id: bool}`` flags on an existing personal endpoint's models.

    Returns True when the file changed, False when nothing changed or the endpoint is gone.
    """
    updates = {k: v for k, v in (model_images or {}).items() if isinstance(k, str) and isinstance(v, bool)}
    if not updates:
        return False
    with metadata_lock(directory, LOCK):
        entries = _read_entries(path_in(directory))
        changed = False
        for entry in entries:
            if not isinstance(entry, dict) or entry.get("id") != endpoint_id:
                continue
            models = entry.get("models")
            if not isinstance(models, list):
                continue
            for item in models:
                if isinstance(item, dict) and item.get("id") in updates:
                    value = updates[item["id"]]
                    if item.get("images") is not value:
                        item["images"] = value
                        changed = True
        if not changed:
            return False
        _write(directory, entries)
    return True


def signature(directory):
    """The file's (inode, mtime, size), or None: another window's change shows as a new signature."""
    try:
        stat = path_in(directory).stat()
        return stat.st_ino, stat.st_mtime_ns, stat.st_size
    except OSError:
        return None
