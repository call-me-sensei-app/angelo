# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""One rule for every action that commits the person's money, a licence or their account (2.2.0).

Such an action is offered (enabled, clickable, reachable by a key) only in a draw pass that drew its whole disclosure
where the person can see it: every line whole (wrapped, never clipped, elided or dropped) and inside the visible
rectangle (not scrolled away, not under a pinned control). Where that cannot be, the action is withheld and the
surface shows its own hint to make room (widen, enlarge or scroll), with every other control still working.

A surface draws its disclosure, tells a ``Gate`` what it drew, and asks ``offered()`` before it registers the action::

    gate = disclosure_gate.Gate('fab_add_scene')
    rows = disclosure_gate.rows(note, measure, room)      # None: it cannot be drawn whole at this width
    gate.part(rows is not None, rect=drawn_rect, clip=visible_rect)
    button(..., enabled=other_conditions and gate.offered())

``COMMITS`` names every such action and where it is drawn; test_native_disclosure_gate fails on a listed site that
does not route its action through a ``Gate``, and on a drawing function that shows commitment wording beside a
clickable action without one. 2.2.0 audits of F5final16: the Fab acceptance note dropped at 380 px in German, Dutch
and Russian while Add to scene stayed enabled; Codex review f4481aef0f6 found the same class on other surfaces.
"""

from . import canvas_rtl

# action -> (module, function) drawing it. ``PENDING`` sites are being converted (owner lane) and must be emptied
# before the 2.2.0 merge (test_native_disclosure_gate fails a site that is in neither).
COMMITS = {
    'fab_add_scene': ('fab_overlay', '_use_footer'),
    'fab_buy': ('fab_overlay', '_paid_details'),
    'approve_plain': ('chat_guard', 'draw_approval'),
    'approve_card': ('approval_disclosure', 'offered'),   # The chat's approval card (chat_card_draw._draw_approval).
    'motion_accept': ('motion_card', '_draw_setup'),
    'library_direct_add': ('library_overlay_footer', 'draw'),
    # Studio, Flow, Markup, Enable Fast, AI Render, Photo Drop and the model server sheet (second lane of the split,
    # 2.2.0). A Blender dialog can't withhold its confirm button, so its operator refuses the confirm of a pass that
    # wasn't offered instead (``dialog_disclosure``).
    'studio_generate': ('studio_ops', 'draw'),
    'studio_generate_video': ('studio_ops', '_draw_video'),
    'studio_enhance': ('studio_ops', 'draw'),
    'magnific_finish': ('magnific_ops', 'draw'),
    'studio_fit_parts': ('studio_workflow_ops', 'draw'),
    'studio_check_parts': ('studio_workflow_ops', 'draw'),
    'flow_run': ('flow_ui', 'draw'),
    'flow_run_chat': ('flow_chat', 'approval_layout'),
    'markup_paid_answer': ('markup_layout', 'layout'),
    'enable_fast': ('chat_fast_confirm', 'draw'),
    'enable_fast_dialog': ('model_picker_ui', 'draw'),   # angelo.toggle_fast's own confirmation (Codex MUST 8).
    'ai_render': ('ai_render_card', '_compose'),
    'photo_drop_3d': ('photo_drop_card', '_make_row'),
    'endpoint_test': ('endpoint_sheet', '_plan'),   # Test connection sends billed model requests (review c20323b5aa7).
}
PENDING = {}


def rows(text, measure, width):
    """``text`` wrapped in reading order into rows that each ``measure`` within ``width``, or None where one cannot be
    (a glyph wider than the room): a disclosure is drawn whole or not at all, never elided."""
    if not text or width <= 0:
        return None
    lines = canvas_rtl.rows(text, measure, width)
    if not lines or any(measure(line) > width + 0.5 for line in lines):
        return None
    return lines


def wide(lines, measure, width):
    """How wide ``lines`` are drawn (at most ``width``): a cover over blank room beside text hides none of it (Codex
    r10 #4). ``measure(text)`` is the drawn width; no lines count as the whole ``width``."""
    return min(width, max([measure(line) for line in lines or ()] or [width]))


def inside(rect, clip, scale=None):
    """Whether ``rect`` (x, y, w, h) lies wholly inside ``clip`` (None: nothing clips it). ``scale``: the pixels per
    unit of both rects (1.0 for a surface laid out in region pixels, the chat's draw scale for its unscaled layout).
    With it the test is in pixels, against the clip as a scissor cuts it (each edge at its nearest pixel,
    ``canvas_rtl.pixels``), give or take half a pixel. Without it the test is exact, with no slack: a caller that has
    not said its scale fails closed, never with a tolerance in the wrong unit. A tolerance of half a layout unit was
    a whole pixel at 2x and let a note cut by one pass as whole (2.2.0, the Mac Retina run of the approval gate: glyph
    top 484 px, scissor top 483 px)."""
    if rect is None or clip is None:
        return True
    if scale is None:
        x, y, w, h = rect[:4]
        cx, cy, cw, ch = clip[:4]
        return x >= cx and y >= cy and x + w <= cx + cw and y + h <= cy + ch
    import math
    s = float(scale)
    x0, y0, x1, y1 = rect[0] * s, rect[1] * s, (rect[0] + rect[2]) * s, (rect[1] + rect[3]) * s
    cx0, cy0, cx1, cy1 = (float(math.floor(value * s + 0.5))
                          for value in (clip[0], clip[1], clip[0] + clip[2], clip[1] + clip[3]))
    return x0 >= cx0 - 0.5 and y0 >= cy0 - 0.5 and x1 <= cx1 + 0.5 and y1 <= cy1 + 0.5


def clear_of(rect, covers):
    """Whether ``rect`` (x, y, w, h) meets none of ``covers``: regions Blender draws over a view (the Adjust Last
    Operation HUD, a sidebar), which hide whatever is drawn under them (review 3910131d48d MUST 1)."""
    x, y, w, h = rect[:4]
    return not any(x < cx + cw and cx < x + w and y < cy + ch and cy < y + h for cx, cy, cw, ch in covers)


def uncovered(rect, covers):
    """Whether no rectangle in ``covers`` (what is drawn over ``rect``'s surface after it, such as the chat's Rules
    page; None entries ignored) overlaps ``rect`` (x, y, w, h; None: nothing to cover): ``clear_of``."""
    return rect is None or clear_of(rect, [c[:4] for c in covers or () if c is not None])


def row_top(view, text, baseline, size):
    """How high a drawn row of ``text`` reaches, in the surface's layout units: its measured glyph height (shaped and
    rasterised as the chat canvas draws it, ``view``: a module with ``_font`` and ``_scale``) or a full em above the
    baseline, whichever is more. Marks above Arabic letters reach past an em. Without a font to measure with, an em."""
    font = getattr(view, "_font", None)
    if font is None or not text:
        return baseline + size
    try:
        import blf
    except ImportError:   # Outside Blender (host tests): nothing to measure with.
        return baseline + size
    from . import canvas_rtl
    scale = getattr(view, "_scale", 1.0) or 1.0
    blf.size(font, size * scale)
    height = blf.dimensions(font, canvas_rtl.visual(text, remember=False))[1]
    if not isinstance(height, (int, float)):   # A stand-in font module measures nothing: an em.
        return baseline + size
    return baseline + max(height / scale, size)


class Gate:
    """One commit action's disclosure in one draw pass: offered only when every part was drawn whole and visible."""

    def __init__(self, action):
        self.action, self.whole, self.parts = action, True, 0

    def part(self, drawn, rect=None, clip=None, scale=None):
        """Record one part of the disclosure: ``drawn`` whole, at ``rect`` inside ``clip`` (``scale``: their pixels per
        unit, ``inside``). Returns ``offered()``."""
        self.parts += 1
        self.whole = self.whole and bool(drawn) and inside(rect, clip, scale)
        DISCLOSED[self.action] = self.offered()
        return self.offered()

    def offered(self):
        return self.whole and self.parts > 0


DISCLOSED = {}   # action -> whether its last pass drew its whole disclosure (the action may still be withheld for
# another reason): what a QA suite reads beside the drawn pixels.
