# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""``angelo_studio_*``'s 3D prices: the catalog's estimates per model and the approval card's price.

The agent chooses a 3D model knowing what it costs (``usd_estimates`` in ``angelo_studio_catalog``: from a prompt
or from one image, with and without textures), and the person approves the generation with its price in the
approval card (``model_price_note``), the same ``flow_prices`` rows Media Studio shows under Generate
(``studio_3d_price``). An unknown price is "price unknown", never $0. No Blender dependency.
"""

from . import flow_prices
from .studio_agent_video import kind_of


def model_price(choice, options, refs):
    """Estimated USD for one 3D generation of ``choice`` with ``options`` and ``refs`` images, or None."""
    return flow_prices.estimate(choice["mode"], choice["id"], options, len(refs))


def model_price_note(choice, options, refs):
    """' · ≈ $1.40' for the approval card (kept English, as the rest of its label)."""
    usd = model_price(choice, options, refs)
    from .media_disclosure import amount
    return " · " + ("≈ $" + amount(usd) if usd is not None else "price unknown")


def image_price_note(choice, options, refs):
    """' · ≈ $0.10' for an image's approval card, from the row Studio's dialog and Flows read (kept English)."""
    from .media_disclosure import amount
    usd = flow_prices.estimate(choice["mode"], choice["id"], options, len(refs))
    return " · " + ("≈ $" + amount(usd) if usd is not None else "price unknown")


def model_prices(entry):
    """``{"usd_estimates": ..., "prices_as_of": ...}`` for a 3D catalog entry; nothing for other kinds."""
    if kind_of(entry["mode"], entry["id"]) != "3D":
        return {}
    from .studio_controls import capabilities
    controls, table = capabilities(entry["mode"], entry["id"]), {}
    for source, references in (("text", 0), ("one_image", 1)):   # Only what the model takes (its controls).
        if not controls.get("references_min", 0) <= references <= controls.get("references_max", 1):
            continue
        for label, texture in (("textured", True), ("untextured", False)):
            if texture in controls.get("texture", [True]):
                table[f"{source}_{label}"] = flow_prices.estimate(entry["mode"], entry["id"], {"texture": texture},
                                                                  references)
    return {"usd_estimates": table, "prices_as_of": flow_prices.as_of(entry["mode"], entry["id"])}
