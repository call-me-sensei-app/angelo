# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What a paid media generation discloses before it runs, for any kind (image, 3D, video), from the binding it resolves
to: who bills it, who receives its images (and where they are stored), and its estimated price. No Blender dependency.

Every confirmation of a paid generation reads its sentences here, never its own: Studio's Generate dialog
(``studio_ops``), the agent's approval card (``studio_approvals``), a Flow run's steps (``flow_approvals``,
``flow_ui``), Photo Drop and AI Render. 2.2.0 audit (Codex r2 MUST 5 on F5final16's flow-video head): a native fal
Hunyuan 3D dialog said "this API account" and "Upload 1 image reference" before putting the image on fal's unlisted
storage, a 2K Gemini image showed no price at all, and a Flow rounded a $0.0047 step to "≈ $0.00".

How a provider receives an image is its route (``ROUTES``), read from the request each provider's job sends:

* ``fal_storage``: fal (``fal_video``/``fal_3d`` upload each image and reference video to fal's storage, then send its
  unlisted link with the one submit).
* ``provider_files``: Tripo (``studio_generation``: the image goes to Tripo's file-upload API, then its file token).
* ``inline``: OpenAI, Google, BytePlus and Meshy carry the image inside the one request body (multipart, base64 or a
  data URL), so nothing is stored anywhere else.

``test_native_media_disclosure`` keeps every generation provider in ``ROUTES``; a job whose provider isn't known says
its images go to the account's provider, never that nothing is kept elsewhere.
"""

from .ui_text import iface_, n_, plural_

ROUTES = {"FAL": "fal_storage", "TRIPO": "provider_files", "OPENAI": "inline", "GOOGLE": "inline",
          "BYTEPLUS": "inline", "MESHY": "inline", "ALIBABA": "inline",
          "HIGGSFIELD": "inline", "KLING": "inline", "SCENARIO": "inline", "MAGNIFIC": "inline"}
ONE_OUTPUT = n_("One output requested.")
NOTHING_INSERTED = n_("Nothing is inserted into the scene automatically.")


def mode_of(model_id, account="", *, mode=None):
    """The personal generation mode offering ``model_id`` (preferring explicit ``mode``), or None if ambiguous."""
    from .provider_registry import GENAI, PROVIDER_NAMES, SPECS, USAGE_SEPARATOR, service_mode
    if mode and mode in SPECS:
        return service_mode(mode)
    matches = [m for m, spec in SPECS.items() if spec["group"] == GENAI and not spec.get("personal")
               and any(entry["id"] == model_id for entry in spec.get("models", ()))]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1 and account:
        by_provider = {PROVIDER_NAMES.get(SPECS[m]["provider"]): m for m in matches}
        # Scan right-to-left: usage_label appends the real provider after any user-editable account name.
        for part in reversed([p.strip() for p in account.split(USAGE_SEPARATOR)]):
            if part in by_provider:
                return by_provider[part]
    return None


def provider(mode):
    """The provider key (``provider_registry.SPECS``: "FAL", "BYTEPLUS", ...) a job on ``mode`` goes to, or None."""
    from .provider_registry import SPECS, service_mode
    return SPECS.get(service_mode(mode) if mode in SPECS else mode, {}).get("provider") if mode else None


def provider_name(mode):
    """The provider's own name ("fal", "Tripo", "Google Gemini"), never translated; "" when unknown."""
    from .provider_registry import PROVIDER_NAMES
    return PROVIDER_NAMES.get(provider(mode), "")


def billing(mode, team, mcp=False):
    """Who bills a job on ``mode``: the person's provider account (API or MCP subscription), or their team's key."""
    name = provider_name(mode)
    if mcp:
        return (iface_("Uses your {provider} subscription (MCP), not your coding subscription.", provider=name)
                if name else iface_("Uses your provider subscription (MCP), not your coding subscription."))
    if not name:
        return (iface_("Uses your team's provider key through Angelo.") if team
                else iface_("Billed to this API account, not your coding subscription."))
    return (iface_("Uses your team's {provider} key through Angelo.", provider=name) if team
            else iface_("Billed to this {provider} account by {provider}, not your coding subscription.", provider=name))


def transfer(mode, images, videos=0):
    """``[(sentence, icon)]``: who receives ``images`` (frames and references) and ``videos`` (a reference video), and
    where they are kept, for the provider a job on ``mode`` goes to. Nothing when nothing is sent."""
    name, route = provider_name(mode), ROUTES.get(provider(mode))
    lines = []
    if images:
        if route == "fal_storage":
            lines.append(plural_(images, "Uploads {count} image to fal (an unlisted link).",
                                 "Uploads {count} images to fal (unlisted links)."))
        elif route == "provider_files":
            lines.append(plural_(images, "Uploads {count} image to {provider}'s file storage.",
                                 "Uploads {count} images to {provider}'s file storage.", provider=name))
        elif route == "inline":
            lines.append(plural_(images, "Sends {count} image to {provider} inside the request; nothing is uploaded "
                                 "elsewhere.", "Sends {count} images to {provider} inside the request; nothing is "
                                 "uploaded elsewhere.", provider=name))
        else:   # No known provider (``ROUTES`` covers every registered one): never claimed to keep nothing.
            lines.append(plural_(images, "Sends {count} image to this API account's provider.",
                                 "Sends {count} images to this API account's provider."))
    if videos:
        lines.append(iface_("Uploads the reference video to fal (an unlisted link).") if route == "fal_storage" else
                     iface_("Sends the reference video to {provider}.", provider=name) if route else
                     iface_("Sends the reference video to this API account's provider."))
    return [(text, 'NONE') for text in lines]


def stop_note(mode, mcp=False):
    """What Stop can do to a started video at the provider a job on ``mode`` goes to, or None."""
    if mcp:
        return None
    routed = provider(mode)
    if routed == "BYTEPLUS":   # byteplus_video: it never cancels a created task.
        return iface_("Stop can't cancel a video BytePlus has started: BytePlus may still bill it, and Angelo tries to "
                      "download it when it's ready.")
    if routed == "FAL":
        return iface_("Stop asks fal to cancel; a video already started may still be billed.")
    if routed == "ALIBABA":
        return iface_("Stop asks Alibaba Model Studio to cancel; a video already started may still be billed.")
    if routed == "HIGGSFIELD":
        return iface_("Stop asks Higgsfield to cancel; a video already started may still be billed.")
    if routed == "KLING":
        return iface_("Stop can't cancel a video Kling AI has started: Kling AI may still bill it, and Angelo tries to "
                      "download it when it's ready.")
    return None


def lines(mode, kind, team, images, videos=0, mcp=False):
    """``[(sentence, icon)]`` a paid generation of ``kind`` on ``mode`` discloses after its price: who bills it,
    where its images go and, for a video, what Stop can do."""
    found = [(billing(mode, team, mcp=mcp), 'NONE'), *transfer(mode, images, videos)]
    note = stop_note(mode, mcp=mcp) if kind == "VIDEO" else None
    return found + ([(note, 'INFO')] if note else [])


def amount(usd):
    """An estimate's dollar figure without "$": cents to two places, a positive amount under a cent to its first two
    significant digits ("0.0047"), never "0.00" for a price that isn't zero."""
    if usd is None:
        return None
    if 0 < usd < 0.005:
        from math import floor, log10
        return f"{usd:.{1 - floor(log10(usd))}f}".rstrip("0")
    return f"{usd:.2f}"


def price_line(mode, model_id, total):
    """'≈ $0.10 per generation (estimate, prices as of 2026-10-08)', or that the price is unknown."""
    from . import flow_prices
    if total is None:
        return iface_("Price unknown · confirmation before run")
    return iface_("≈ ${amount} per generation (estimate, prices as of {date})", amount=amount(total),
                  date=flow_prices.as_of(mode, model_id))


def image_price(model, state):
    """(USD or None, its line) for one image Studio's Create column would generate on ``model``: the row Flows read
    (``flow_prices``), with the column's size, quality and reference count."""
    from . import flow_prices
    chosen = {k: state[k] for k in ("aspect", "resolution", "quality", "background", "size") if k in state}
    price = flow_prices.estimate(model["mode"], model["id"], chosen, len(state.get("references", ())))
    return price, price_line(model["mode"], model["id"], price)


def confirmation(model, kind, images, price, videos=0):
    """``[(sentence, icon)]`` that open a Studio Generate confirmation for ``model`` (a ``model_options`` entry): the
    model and account, ``price`` (its price line), who bills it, who receives its images and, for a video, what Stop
    can do there."""
    return [(iface_("{model} · {account}", model=model["name"], account=model["account"]), 'NONE'), (price, 'NONE'),
            *lines(model.get("mode"), kind, model.get("team"), images, videos, mcp=bool(model.get("mcp")))]

