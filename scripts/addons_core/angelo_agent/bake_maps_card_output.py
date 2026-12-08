# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The file size, format, packing and material controls of the Bake Maps card."""

from .bake_maps_spec import PACKINGS
from .bake_maps_text import PACKING_LABELS
from .ui_kit_controls import segmented_width
from .ui_text import iface_, n_

PACKING, SIZE, FORMAT, MARGIN = n_("Packing"), n_("Size"), n_("File format"), n_("Margin")
DEEP = n_("16 bits for every map")
DEEP_WHY = n_("Normal and height maps are 16-bit already")
MATERIAL = n_("Make a baked material")
MATERIAL_WHY = n_("A new material wired to the maps; nothing is assigned until you choose")
SIZES = (1024, 2048, 4096, 8192)
MARGINS = (4, 8, 16, 32)


def draw(card, b, view, column):
    sizes = [(str(size), "%dK" % (size // 1024)) for size in SIZES]
    formats = [("PNG", "PNG"), ("OPEN_EXR", "OpenEXR")]
    # Size and file format side by side when each fits its column (a large interface scale stacks them).
    beside = max(segmented_width(view, b.s, sizes), segmented_width(view, b.s, formats)) <= column
    top = b.y
    card._label(b, iface_(SIZE))
    b.segmented("size", sizes, str(card.size), width=column if beside else None)
    right = b.pad + column + 12 * b.s if beside else b.pad
    if beside:
        bottom, b.y = b.y, top
    else:
        b.gap(12)
    b.paragraph(iface_(FORMAT), 12.5, x=right + 2 * b.s, width=column if beside else b.inner)
    b.y += 4 * b.s
    b.segmented("format", formats, card.image_format, x=right, width=column if beside else None)
    if beside:
        b.y = max(b.y, bottom)
    b.gap(12)
    card._label(b, iface_(MARGIN))
    b.segmented("margin", [(str(px), "%d px" % px) for px in MARGINS], str(card.margin))
    b.gap(12)
    if card.image_format == "PNG":
        b.toggle("deep", None, iface_(DEEP), card.deep, caption=iface_(DEEP_WHY))
        b.gap(12)
    b.toggle("material", None, iface_(MATERIAL), card.material, caption=iface_(MATERIAL_WHY))
    b.gap(12)
    b.select("packing_open", None, [(name, iface_(PACKING_LABELS[name])) for name in PACKINGS], card.packing,
             open=lambda: card.phase == "compose" and not card.fold.folded and card.select_open,
             label=iface_(PACKING), option_action="packing", close_action="packing_close")
