# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Optional AI Clean Surface integration — checks Media Studio image-gen accounts & prompts user when none enabled."""

import time

from ...ui_text import iface_, n_

NO_IMAGE_GEN_MSG = n_(
    "No image generation provider is enabled. Open AI Providers and connect an image model "
    "(e.g. Nano Banana / Gemini, Seedream, or fal) to use AI Clean Surface — or continue with Local Mode (free & offline)."
)
AI_CLEAN_PROMPT_DEFAULT = (
    "Clean flat front-facing seamless material texture photograph derived from the reference surface: "
    "preserve exact material pigment, scale, and pattern, remove foreground obstructions, cast shadows, "
    "and harsh specular glare, even diffuse studio lighting, orthogonal flat view."
)

_STATUS_CACHE = {"ts": 0.0, "value": None}
_CACHE_TTL_S = 2.0


def invalidate_cache():
    """Clear the short-lived Media Studio account discovery cache."""
    _STATUS_CACHE["ts"] = 0.0
    _STATUS_CACHE["value"] = None


def _public_account(acc):
    """Strip private raw model dict before returning JSON-safe account metadata."""
    return {k: v for k, v in acc.items() if not str(k).startswith("_")}


def _discover_image_accounts(entries=None):
    """Discover ready Media Studio IMAGE accounts safely (pure-Python fallback if headless/isolated).

    Returns ``(accounts, discovery_error)``. Keeps raw Media Studio ``model_options`` entry on
    ``account["_model_entry"]`` so UI confirmation can capture ``studio_ops.binding_scope`` and call
    ``studio_ops.start_job`` with the exact user-shown account.
    """
    discovery_error = ""
    if entries is not None:
        raw = []
        for item in entries:
            if isinstance(item, dict):
                copy_item = dict(item)
                copy_item.setdefault("kind", "IMAGE")
                raw.append(copy_item)
    else:
        try:
            from ... import ai_render, studio_state, ui
            models = studio_state.model_options("IMAGE", ui.generation_connections(), ui.generation_health())
            # Stamp kind="IMAGE" because studio_state.model_options omits "kind" while ai_render.accounts checks it!
            stamped = [{**m, "kind": m.get("kind") or "IMAGE"} for m in (models or ()) if isinstance(m, dict)]
            raw = ai_render.accounts(stamped)
        except ImportError:
            raw = []
        except Exception as exc:  # noqa: BLE001
            raw = []
            discovery_error = str(exc)

    ready = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        if item.get("kind", "IMAGE") != "IMAGE" or not item.get("ready", True):
            continue
        price_usd = None
        try:
            from ... import ai_render
            price_usd = ai_render.price(item, "1:1")
        except Exception:  # noqa: BLE001
            price_usd = item.get("price_usd")
        ready.append({
            "connection": str(item.get("connection") or ""),
            "id": str(item.get("id") or ""),
            "name": str(item.get("name") or item.get("id") or "Image Model"),
            "account": str(item.get("account") or item.get("connection") or "AI Provider"),
            "mode": str(item.get("mode") or ""),
            "verified": bool(item.get("verified", True)),
            "price_usd": price_usd,
            "_model_entry": dict(item),
        })
    return ready, discovery_error


def capture_binding_scope(model_entry):
    """Capture Media Studio credential scope digest for the exact model shown in a confirmation UI."""
    if not isinstance(model_entry, dict):
        return None
    try:
        from ... import studio_ops
        return studio_ops.binding_scope(model_entry)
    except Exception:  # noqa: BLE001
        return None


def inspect_image_gen_status(entries=None, *, use_cache=False, include_private=False):
    """Return structured readiness for optional AI Clean Surface (prompts user cleanly if no image-gen is enabled)."""
    now = time.monotonic()
    if entries is None and use_cache and _STATUS_CACHE["value"] is not None and (now - _STATUS_CACHE["ts"]) < _CACHE_TTL_S:
        cached = _STATUS_CACHE["value"]
        if include_private:
            return cached
        return _strip_private_status(cached)

    accounts, disc_err = _discover_image_accounts(entries=entries)
    if not accounts:
        msg = iface_(NO_IMAGE_GEN_MSG)
        if disc_err:
            msg = f"{msg} ({disc_err})"
        out = {
            "ready": False,
            "requires_image_gen": True,
            "local_fallback_available": True,
            "accounts": [],
            "preferred": None,
            "open_ai_providers_operator": "angelo.image_to_pbr_open_ai_providers",
            "prompt_message": msg,
        }
        if disc_err:
            out["discovery_error"] = disc_err
    else:
        pref = accounts[0]
        price_suffix = (
            f" (~${pref['price_usd']:.2f}/image)" if isinstance(pref.get("price_usd"), (int, float)) else ""
        )
        out = {
            "ready": True,
            "requires_image_gen": False,
            "local_fallback_available": True,
            "accounts": accounts,
            "preferred": pref,
            "open_ai_providers_operator": "angelo.image_to_pbr_open_ai_providers",
            "prompt_message": iface_(n_("Ready with {model} ({account}){price}")).format(
                model=pref["name"], account=pref["account"], price=price_suffix,
            ),
        }

    if entries is None:
        _STATUS_CACHE["ts"] = now
        _STATUS_CACHE["value"] = out
    return out if include_private else _strip_private_status(out)


def _strip_private_status(status):
    out = dict(status)
    out["accounts"] = [_public_account(a) for a in (status.get("accounts") or ())]
    out["preferred"] = _public_account(status["preferred"]) if status.get("preferred") else None
    return out


def prepare_ai_clean_plan(
    swatch_name,
    *,
    prompt="",
    connection_id="",
    model_id="",
    confirm_billing=False,
    entries=None,
    include_private=False,
):
    """Validate enabled image-gen provider & billing consent before dispatching optional AI Clean Surface.

    Never bills silently and never falls back to a different account when an explicit account/model is requested:
      - No image-gen account enabled -> ``ok=False, code='NOT_CONFIGURED'`` with user prompt.
      - Explicit ``connection_id`` / ``model_id`` not matched -> ``ok=False, code='VALIDATION'`` listing available accounts.
      - Ready & ``confirm_billing=False`` -> ``ok=True, status='NEEDS_CONFIRMATION'`` with model, account, price & scope.
      - Ready & ``confirm_billing=True`` -> ``ok=True, status='APPROVED'`` with resolved provider & prompt.
    """
    status = inspect_image_gen_status(entries=entries, include_private=True)
    if not status["ready"]:
        out = {
            "ok": False,
            "code": "NOT_CONFIGURED",
            "requires_image_gen": True,
            "local_fallback_available": True,
            "open_ai_providers_operator": status["open_ai_providers_operator"],
            "message": status["prompt_message"],
        }
        if status.get("discovery_error"):
            out["discovery_error"] = status["discovery_error"]
        return out

    req_conn = str(connection_id or "").strip()
    req_model = str(model_id or "").strip()
    chosen = None
    if req_conn or req_model:
        for acc in status["accounts"]:
            if req_conn and acc["connection"] != req_conn:
                continue
            if req_model and acc["id"] != req_model:
                continue
            chosen = acc
            break
        if chosen is None:
            avail = ", ".join(f"{a['connection']}/{a['id']}" for a in status["accounts"])
            return {
                "ok": False,
                "code": "VALIDATION",
                "requires_image_gen": False,
                "local_fallback_available": True,
                "available_accounts": [_public_account(a) for a in status["accounts"]],
                "message": iface_(
                    n_("Requested image provider/model ({conn}/{model}) is not ready. Available: {avail}")
                ).format(conn=req_conn or "*", model=req_model or "*", avail=avail),
            }
    else:
        chosen = status["preferred"]

    full_prompt = str(prompt or "").strip() or AI_CLEAN_PROMPT_DEFAULT
    price_str = (
        f"~${chosen['price_usd']:.2f}" if isinstance(chosen.get("price_usd"), (int, float)) else iface_(n_("price unknown"))
    )
    scope = capture_binding_scope(chosen.get("_model_entry"))
    pub_chosen = chosen if include_private else _public_account(chosen)

    if not confirm_billing:
        out = {
            "ok": True,
            "status": "NEEDS_CONFIRMATION",
            "requires_confirmation": True,
            "swatch_name": str(swatch_name),
            "model": chosen["name"],
            "model_id": chosen["id"],
            "connection_id": chosen["connection"],
            "account": chosen["account"],
            "estimated_price_usd": chosen.get("price_usd"),
            "prompt": full_prompt,
            "message": iface_(
                n_("AI Clean Surface will generate 1 cleaned texture for '{swatch}' using {model} ({account}, {price}). "
                   "Click Confirm & Generate in Image to PBR or pass confirm_billing=True.")
            ).format(swatch=swatch_name, model=chosen["name"], account=chosen["account"], price=price_str),
        }
        if include_private:
            out["_model_entry"] = chosen.get("_model_entry")
            out["_binding_scope"] = scope
        return out

    return {
        "ok": True,
        "status": "APPROVED",
        "requires_confirmation": False,
        "swatch_name": str(swatch_name),
        "chosen": pub_chosen,
        "prompt": full_prompt,
        **({"_binding_scope": scope} if include_private else {}),
    }
