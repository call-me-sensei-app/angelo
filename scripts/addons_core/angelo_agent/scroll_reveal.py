# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The keyboard's focus scrolled into view, shared by every Angelo surface that scrolls its own controls (the 3D
view's welcome, ``welcome_screen``/``intro``; the chat's empty-state welcome, ``chat_welcome``). A control scrolled out
of view stays a Tab stop; Tab to it scrolls it in (2.2.0 review W-M1: the chat welcome's scrolled-out controls left the
Tab order). No ``bpy``."""


def reveal(plan, focus, scroll, height, edge):
    """The scroll that brings the control ``focus`` (action, value) of ``plan`` wholly into a view ``height`` tall,
    ``edge`` from its top and bottom, moving as little as it takes; ``scroll`` when nothing need move. ``plan`` holds
    the controls as laid out (``hits``: (rect, action, value), rect (x, y, w, h) with y up), the most it scrolls
    (``max_scroll``) and the ``scroll`` it was laid out at: each event between two draws (Tab held down) sees the
    control where ``scroll`` puts it now (the scroll lifts every control by the same amount)."""
    rect = next((rect for rect, action, value in plan.get("hits", ()) if (action, value) == focus), None)
    if rect is None or not plan.get("max_scroll"):
        return scroll
    bottom = rect[1] + scroll - plan.get("scroll", scroll)
    if bottom < edge:   # Below the view: lift the content.
        return min(plan["max_scroll"], scroll + edge - bottom)
    if bottom + rect[3] > height - edge:   # Above it: lower the content.
        return max(0.0, scroll - (bottom + rect[3] - height + edge))
    return scroll
