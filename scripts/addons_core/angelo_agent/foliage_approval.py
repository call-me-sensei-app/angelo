# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Single-use paid AI approval tokens and biome palette rules for Angelo Foliage Studio."""

import hashlib
from pathlib import Path
import time
import uuid

import bpy

_PAID_APPROVALS = {}
_PAID_APPROVAL_TTL_S = 300.0


def _provider_key(model_info):
    if not isinstance(model_info, dict):
        return ("", "", "")
    return (
        str(model_info.get("connection") or ""),
        str(model_info.get("mode") or ""),
        str(model_info.get("id") or ""),
    )


def _photo_sha256(photo_path):
    """Return ``(norm_path, content_digest)`` binding approved photo bytes via SHA-256."""
    norm_path = str(bpy.path.abspath(str(photo_path or ""))) if hasattr(bpy, "path") else str(photo_path or "")
    if not norm_path:
        return "", ""
    path = Path(norm_path)
    if path.is_symlink():
        return norm_path, "symlink"
    if not path.is_file():
        return norm_path, "missing"
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            digest.update(chunk)
    return str(path.resolve()), f"sha256:{digest.hexdigest()}"


def _paid_approval_binding(photo_path, img_model, mesh_model, want_vol, budget, cost_usd=None):
    norm_path, photo_hash = _photo_sha256(photo_path)
    providers = (_provider_key(img_model), _provider_key(mesh_model) if want_vol else ("", "", ""))
    if cost_usd is None:
        from . import foliage_gen_spec
        cost_usd, _ = foliage_gen_spec.estimate_foliage_cost(
            img_model, mesh_model, use_volumetric=bool(want_vol), local_only=False, budget=str(budget or "MEDIUM"))
    cost_key = round(float(cost_usd), 4)
    return (norm_path, photo_hash, providers, str(budget or "MEDIUM"), cost_key)


def issue_paid_approval(photo_path, img_model, mesh_model, want_vol, budget, cost_usd, cost_desc):
    """Mint a single-use UI dialog approval token bound to photo SHA-256, frozen providers, budget & cost."""
    token = uuid.uuid4().hex
    binding = _paid_approval_binding(photo_path, img_model, mesh_model, want_vol, budget, cost_usd=cost_usd)
    _PAID_APPROVALS.clear()
    _PAID_APPROVALS[token] = {
        "binding": binding,
        "photo_sha256": binding[1],
        "providers": binding[2],
        "budget": binding[3],
        "ts": time.monotonic(),
        "cost_usd": binding[4],
        "cost_desc": str(cost_desc or ""),
    }
    return token


def revoke_paid_approval(token):
    if token:
        _PAID_APPROVALS.pop(str(token), None)


def consume_paid_approval(token, photo_path, img_model, mesh_model, want_vol, budget, cost_usd=None):
    """Validate and atomically consume a single-use approval token matching exact photo bytes, providers, budget & cost."""
    grant = _PAID_APPROVALS.pop(str(token), None) if token else None
    if grant is None:
        return False
    try:
        expected = _paid_approval_binding(photo_path, img_model, mesh_model, want_vol, budget, cost_usd=cost_usd)
    except (OSError, ValueError, TypeError):
        return False
    if grant.get("binding") != expected:
        return False
    return (time.monotonic() - float(grant.get("ts", 0.0))) <= _PAID_APPROVAL_TTL_S


def clear_paid_approvals():
    """Clear all pending single-use paid AI Foliage dialog approvals."""
    _PAID_APPROVALS.clear()


def apply_biome_layers_to_palette(palette, b_layers):
    """Apply biome preset layer transforms and slope/height rules onto ``palette`` in place."""
    if not b_layers:
        return
    for i, sp in enumerate(palette):
        bl = b_layers[i % len(b_layers)]
        tf = bl.get("transform", {})
        sc = tf.get("scale", [sp["scale_min"], sp["scale_max"]])
        sp.update(
            density=float(bl.get("density", sp["density"])),
            spacing=float(bl.get("spacing", sp["spacing"])),
            scale_min=float(sc[0]), scale_max=float(sc[1]),
            align=float(tf.get("align", sp["align"])),
            tilt=float(tf.get("tilt", sp["tilt"])),
            yaw=bool(tf.get("yaw", sp["yaw"])),
        )
        for rule in bl.get("rules", ()):
            if rule.get("type") == "slope":
                sp["slope_min"] = float(rule.get("min", 0.0))
                sp["slope_max"] = float(rule.get("max", 90.0))
            elif rule.get("type") == "height":
                sp["use_height"] = True
                sp["height_min"] = float(rule.get("min", -100.0))
                sp["height_max"] = float(rule.get("max", 100.0))
