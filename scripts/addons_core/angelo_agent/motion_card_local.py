# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Local GGML (kimodo.cpp) setup phase for MotionCard: licence consent, folder import, and verification.

Split out from ``motion_card.py`` so every motion module stays well under the 500-line limit.
Tracks IDs strictly by ``session_uid``.
"""

import os
from pathlib import Path
import threading

import bpy

from . import card_kit as kit, motion_ggml, motion_text as T, owned_paths
from .ui_text import iface_

WARN, ERROR = "warn", "error"   # i18n: notice kinds


def ggml_error_text(error):
    """Map a GGMLImportError code or bundle error string to a plain, translated artist message."""
    code = getattr(error, "code", "") or ""
    detail = getattr(error, "detail", "") or str(error)
    low = (code + " " + detail).lower()
    if "missing_manifest" in low or "bad_manifest" in low:
        return iface_(T.LOCAL_ERR_MANIFEST)
    if "digest_mismatch" in low or "size_mismatch" in low:
        return iface_(T.LOCAL_ERR_DIGEST)
    if "banned_model" in low:
        return iface_(T.LOCAL_ERR_BANNED)
    if "missing_runtime_binary" in low or "not_runnable" in low:
        return iface_(T.LOCAL_ERR_BINARY)
    if "missing_text_encoder" in low or "missing_motion_model" in low or "missing_tokenizer" in low or "invalid_gguf" in low:
        return iface_(T.LOCAL_ERR_FILES)
    if "unsafe_symlink" in low:
        return iface_(T.LOCAL_ERR_SYMLINK)
    if "licence_not_accepted" in low:
        return iface_(T.LOCAL_ERR_LICENCE)
    if "setup_busy" in low:
        return iface_(T.LOCAL_ERR_BUSY)
    if "missing_folder" in low:
        return iface_(T.LOCAL_ERR_FOLDER)
    return iface_(T.LOCAL_ERR_OTHER, detail=detail[:160])


def draw_setup_local(card, b):
    """Draw the local GGML setup screen for Apple Silicon Macs and AMD/Intel/8-16 GB PCs."""
    backend = (card.verdict.encoder_on if card.verdict and card.verdict.encoder_on else "cpu").upper()
    size = "%.1f GB" % motion_ggml.GGML_PACK_GB
    card._heading(b, "motion", iface_(T.LOCAL_SETUP_TITLE),
                  iface_(T.LOCAL_SETUP_WHY, backend=backend, size=size))
    b.scroll_begin("setup_local")
    licences = motion_ggml.ggml_licences()
    for licence in licences:
        b.checkbox("accept", licence.id, iface_(T.ACCEPT, licence=licence.title),
                   bool(card.accepted.get(licence.id)), whole=True)
        b.caption(iface_(licence.summary), 12, x=b.pad + 30 * b.s, width=b.inner - 30 * b.s)
        b.covers("accept", licence.id)
        b.buttons([("read", licence.id, iface_(T.READ), "ghost", True)], align="left", size=12.5, height=28)
        b.gap(14)   # Read belongs to the licence above it.
    for licence in licences:
        if licence.attribution:
            b.paragraph(licence.attribution, 12, kit.MUTED)
    b.gap(8)
    dest_dir = str(motion_ggml.ggml_root(card.base)) if card.base is not None else ""
    b.paragraph(iface_(T.LOCAL_FOLDER_HINT, folder=dest_dir), 12, kit.MUTED)
    b.gap(6)
    b.text_field("local_bundle_field", "0", card.local_bundle_field,
                 placeholder=iface_(T.LOCAL_BUNDLE_PLACEHOLDER))
    b.gap(8)
    if getattr(card, "local_importing", False):
        b.chip("running")
        b.paragraph(iface_(T.LOCAL_IMPORTING), 12, kit.MUTED)
    if card.error:
        b.gap(6)
        b.notice(ERROR, card.error)
    b.gap(12)
    everything = all(card.accepted.get(l.id) for l in licences)
    has_path = bool(card.local_bundle_field.text.strip())
    busy = bool(getattr(card, "local_importing", False))
    b.buttons([
        ("open_motion_folder", None, iface_(T.OPEN_MOTION_FOLDER), "secondary", card.base is not None and not busy),
        ("recheck_local", None, iface_(T.CHECK_AGAIN), "secondary", not busy),
    ], align="left", size=12, height=28)
    b.gap(10)
    b.buttons([
        ("close", None, iface_(T.CANCEL), "secondary", True),
        ("import_local_bundle", None, iface_(T.IMPORT_LOCAL_BUNDLE), "primary", everything and has_path and not busy),
    ])
    b.scroll_end()


def handle_local_action(card, action, value, host):
    """Handle actions on the ``setup_local`` screen; returns True when handled."""
    del value
    if action == "local_bundle_field":
        card.local_bundle_field.editing = True
        return True
    if action == "open_motion_folder":
        if card.base is not None:
            try:
                os.makedirs(owned_paths.require_writable(card.base), exist_ok=True)
                bpy.ops.wm.path_open(filepath=str(card.base))
            except Exception as err:
                card.error = str(err)
        return True
    if action == "recheck_local":
        card.phase, card.error = "checking", ""
        threading.Thread(target=card._check, daemon=True, name="angelo-motion-recheck").start()
        return True
    if action == "import_local_bundle":
        _begin_import(card, host)
        return True
    return False


def _begin_import(card, host):
    if card.base is None or getattr(card, "local_importing", False):
        return
    src_text = card.local_bundle_field.text.strip().strip('"').strip("'")
    if not src_text:
        card.error = iface_(T.LOCAL_ERR_FOLDER)
        return
    src = Path(os.path.expanduser(src_text))
    accepted = dict(card.accepted)
    card.local_importing = True
    card.error = ""
    base = card.base

    def run():
        try:
            motion_ggml.import_ggml_bundle(src, base, accepted=accepted)
        except Exception as err:   # noqa: BLE001
            card.error = ggml_error_text(err)
            card.local_importing = False
            card._version += 1
            return
        card.local_importing = False
        card.error = ""
        card._check()
        card._version += 1

    threading.Thread(target=run, daemon=True, name="angelo-motion-local-import").start()
    host.after(0.4, lambda: _redraw_import(card, host))


def key_event(card, event):
    """Handle typing/pasting into the bundle folder path field on ``setup_local``."""
    from . import ui_kit_field as field
    if not card.local_bundle_field.editing:
        return False
    outcome = field.handle_event(card.local_bundle_field, event,
                                 clipboard=lambda: bpy.context.window_manager.clipboard)
    if outcome in {"submit", "cancel"}:
        card.local_bundle_field.editing = False
    elif outcome is None:
        return False
    card._version += 1
    return True


def _redraw_import(card, host):
    host.redraw()
    return 0.4 if getattr(card, "local_importing", False) or card.phase == "checking" else None
