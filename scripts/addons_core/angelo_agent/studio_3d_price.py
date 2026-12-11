# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A 3D model's price in Media Studio before Generate (the button, the line under it, the confirmation and the
record), and whether a 3D request sends the typed prompt at all. No Blender dependency.

A price is quoted only for a request the model would run: the request goes through the model's own checks first
(``studio_generation.validate_generation``, the ones Generate runs), so a refused choice reads its reason, never a
price. The estimate is ``flow_prices``' row for the chosen model with the Create column's settings (Textures & PBR,
how many reference images), the rows Flows and a dropped photo use, so one generation reads one price everywhere. A
model without a row reads "Price unknown", never $0.

Every 3D model Studio offers makes a model from a reference image alone: Tripo's and Meshy's image-to-3D bodies carry
no prompt (``studio_generation.generate``), nor do the fal image endpoints (``fal_3d.sends_prompt``). The person is
told before paying (Studio's confirmation, the agent's approval card: ``studio_approvals``).
"""

from . import flow_prices
from .ui_text import iface_


def options(state):
    """The settings a 3D generation is checked and priced with (``flow_prices`` reads ``texture``)."""
    return {"polycount": state.get("polycount", "10000"), "texture": state.get("texture", True)}


def refusal(state, model):
    """The error Generate would refuse this 3D request with, or None when the model would run it."""
    from .studio_generation import GenerationError, validate_generation
    try:
        validate_generation(model["mode"], model["id"], state.get("prompt", ""), options(state),
                            list(state.get("references", ())))
    except (ValueError, GenerationError) as error:
        return error
    return None


def estimate(state, model):
    """Estimated USD for one generation of ``model`` with the Create column's 3D settings, or None when unknown or
    when the model would refuse the request."""
    if not model or not model.get("mode") or state.get("kind") != "3D" or refusal(state, model) is not None:
        return None
    return flow_prices.estimate(model["mode"], model["id"], options(state), len(state.get("references", ())))


def short_price(state, model):
    """'≈ $1.40' for the Generate button, or "" when unknown or refused (the line under it says which)."""
    total = estimate(state, model)
    from .media_disclosure import amount
    return "" if total is None else f"≈ ${amount(total)}"


def price_line(state, model):
    """'≈ $1.40 per generation (estimate, prices as of 2026-12-01)', why the model would refuse, or that the price
    is unknown."""
    from .studio_state import error_text
    refused = refusal(state, model) if model and model.get("mode") else None
    if refused is not None:
        return error_text(refused)
    total = estimate(state, model)
    from .media_disclosure import price_line as line
    return line(model["mode"], model["id"], total)


def count_note(model):
    """What the polygon count means for ``model`` when it is only a target the model may exceed, else ""."""
    from . import fal_3d
    if model and str(model.get("id", "")).startswith("meshy-t3"):
        return iface_("Meshy T3 outputs clean quad topology (100–15,000 quads) in one generation.")
    if model and fal_3d.MODELS.get(model.get("id"), {}).get("polycount_target"):
        return iface_("This model treats the count as a target and may return more triangles where the shape needs it.")
    return ""


def is_3d_model(model_id):
    """Whether ``model_id`` is one of the 3D models a connection offers (``provider_registry``)."""
    from .provider_registry import SPECS, model_kind
    return any(model_kind(mode, model_id) == "3D" for mode in SPECS
               if any(m["id"] == model_id for m in SPECS[mode].get("models", ())))


def sends_prompt(model_id, references):
    """Whether a 3D generation of ``model_id`` with ``references`` images sends the typed prompt."""
    from . import fal_3d
    if model_id in fal_3d.MODELS:
        return fal_3d.sends_prompt(model_id, references)
    return not references   # Tripo's and Meshy's image-to-3D take no prompt (studio_generation.generate).


def prompt_unused(state, model):
    """Whether this 3D generation sends an image but not the typed prompt."""
    if not model or state.get("kind", "3D") != "3D" or not state.get("prompt", "").strip():
        return False
    return not sends_prompt(model.get("id"), state.get("references", ()))
