# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""The chat's Enable Fast confirmation popover: offered only beside its whole charge warning (``disclosure_gate``).

The popover takes the height its measured warning needs (``chat_popovers.fast_confirm_height``), in this language and
scale; in a chat too short for that, the warning gives way to a hint and Enable Fast is drawn off, with no hit to
press or Tab to (2.2.0 audit of F5final16). A popover laid out for another chat size or scale takes no press or
release on its old hits until it is drawn again. Split from ``chat_view`` (its size limit).
"""

from . import disclosure_gate, ui_tokens as tk
from .chat_popovers import FAST_TALLER, fast_confirm_height, fast_confirm_text, popup_width
from .ui_text import iface_


def measured(kind, claude, width, wrap, busy):
    """(the warning's wrapped lines, the height the popover needs) for ``kind`` "fast_confirm", else (None, None)."""
    if kind != "fast_confirm":
        return None, None
    explanation = wrap(fast_confirm_text(claude), popup_width(width) - 28)
    return explanation, fast_confirm_height(len(explanation), busy)


def draw(popup, geometry, explanation, rect, text, shape, centered, hit, wrap):
    x, y, w, h = rect
    whole = popup["fast_whole"] = disclosure_gate.Gate('enable_fast').part(geometry["whole"])
    text(iface_("Enable Fast mode?"), x + 14, y + h - 25, 14)
    shown = explanation if whole else wrap(iface_(FAST_TALLER), w - 28)
    for i, (line, _) in enumerate(shown):
        if y + h - 50 - i * 18 < y + 46:   # The hint too stops above the buttons in the shortest chat.
            break
        text(line, x + 14, y + h - 50 - i * 18, 12, tk.MUTED if whole else tk.TEXT)
    if geometry["busy_height"] and whole:
        text(iface_("Applies to your next message"), x + 14, y + 54, 11, tk.MUTED)
    button_width = (w - 38) / 2
    cancel = (x + 14, y + 13, button_width, 29)
    confirm = (x + 24 + button_width, y + 13, button_width, 29)
    shape(*cancel, tk.HIGHLIGHT, 10)
    shape(*confirm, tk.TEAL if whole else tk.DISABLED_FILL, 10)
    centered(iface_("Cancel"), cancel[0] + button_width / 2, y + 22, 12)
    centered(iface_("Enable Fast"), confirm[0] + button_width / 2, y + 22, 12, tk.INK if whole else tk.DISABLED_TEXT)
    hit(cancel, "popup_cancel_fast")
    if whole:
        hit(confirm, "popup_enable_fast", popup.get("confirm_model"))


def stale(popup, region, scale):
    """Whether the chat changed size or scale since ``popup`` was drawn: its pending press is dropped and the chat
    redrawn, so neither a press nor a release lands on hits the new size may not hold."""
    if not popup.get("drawn_region") or region is None or popup["drawn_region"] == (region.width, region.height, scale):
        return False
    popup.pop("pending", None)
    region.tag_redraw()
    return True
