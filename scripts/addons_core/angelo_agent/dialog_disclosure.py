# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""``disclosure_gate`` for a Blender confirmation dialog (``invoke_props_dialog``): its sentences drawn whole, measured
as Blender draws them, and the dialog short enough for its window, or the confirm refused.

A dialog's confirm button and its Return can't be withheld from Python, so a dialog that bills or commits draws its
sentences through a ``Dialog`` and its operator's ``execute`` refuses with ``WITHHELD`` unless that same operator's last
draw offered it. Each sentence wraps into native label rows, and every row is measured with the interface font at the
interface's size and scale (Blender's own label font, ``blf`` font 0 at ``ui_styles[0].widget.points`` times the
resolution scale), within the dialog's width less its margins and an icon's room, so a row never meets Blender's label
clipping. The dialog's size is Blender's own: C measures the dialog's real laid-out size before the window clips it
(``UILayout.angelo_dialog_disclosure``, ``UI_angelo_dialog_disclosure``) and builds the popup again at once, before
anything is painted, whenever the size its draw read is not the size it has, so the draw always decides on its own
size. A dialog Blender would have to cut or scroll shows only the request to enlarge the window instead, so the person
sees the reason and the confirm refuses. Where C offers no measurement (an older build, host tests) the size is
estimated from its rows, its other controls and its title and buttons, an estimate that errs high (2.3.0 roadmap s6:
a 16-step Flow came out ~9% tall, so windows ~1620-1772 px got the enlarge hint needlessly). Codex review of the 2.2.0
disclosure surfaces (MUST 1): the first version measured with the chat font at a fixed width and ignored the window's
height. Needs ``bpy`` (and the interface font) only at draw.

An offered draw records the size it needs (``Dialog.needed``), and ``still_fits`` checks it against the window again
when the confirm runs. Blender places a dialog that fits its window wholly inside it (``block_bounds_calc_popup``
clamps it in, so nothing is cut and nothing scrolls), but it doesn't rebuild an open dialog when its window shrinks
(only centred popups listen for that), so a draw offered in a larger window doesn't certify the smaller one. Return
and Numpad Enter press the same confirm, and both run ``execute`` (Codex r2 MUST 2 on the flow-video head). A draw that
shows every sentence marks its build disclosing, and C arms that dialog's confirm (button and Return) only once the
build has been painted: a Return queued before the first frame runs nothing and leaves the dialog open (2.3.0; 2.2.0
documented it as a limit).
"""

from . import disclosure_gate
from .ui_text import iface_, n_

WITHHELD = n_("Nothing ran: its confirmation couldn't show everything it commits you to. Make the window larger and try again")
ENLARGE = n_("Make the window larger to see everything this confirms.")
CHANGED = n_("Nothing was sent: the account or model changed after this was shown. Try again")
MARGIN = 2.0    # Interface units (UI_UNIT_X) a dialog keeps between its edge and a label's text, both sides together.
CHROME = 4.5    # Widget units of a dialog's own height besides its rows: title, confirm row and margins.
ROOM = 2.0      # Interface units a popup keeps from the window's top and bottom edges.


def _scale():
    """Interface pixels per unscaled pixel: ``system.ui_scale`` already holds the display's own pixel density (Codex
    review r2: multiplying in ``pixel_size``, the line-width factor, doubled it on a Retina display)."""
    import bpy
    return bpy.context.preferences.system.ui_scale


def _metrics():
    """``(unit, spacing, box)`` in pixels, as Blender lays a dialog out: its widget unit
    (``roundf(18 * scale) + 2 * line width``, wm_window.cc, rounded half up as C's ``roundf``), the space between rows
    (8 inside a box, 5 in the popup's own column: the larger, so the estimate never comes out short) and a box's
    padding (``boxspace``, 5) with the gap before the next item (5), all times the scale (interface_style.cc,
    interface_layout.cc). Codex reviews r5/r6: smaller figures undercounted a long Flow and Thick lines."""
    import math
    import bpy
    system = bpy.context.preferences.system
    scale = system.ui_scale
    return math.floor(18.0 * scale + 0.5) + 2 * system.ui_line_width, math.ceil(8 * scale), math.ceil(5 * scale)


def _window_pixels(window):
    """``window``'s size in the pixels Blender lays popups out in: the extent of its screen's areas (area and region
    coordinates are those pixels on every display and DPI setting, unlike ``window.width``; Codex review r3)."""
    from . import live_windows
    areas = list(live_windows.areas(window) or ())
    if not areas:
        return None
    return (max(a.x + a.width for a in areas) - min(a.x for a in areas),
            max(a.y + a.height for a in areas) - min(a.y for a in areas))


def _font_size():
    import bpy
    styles = bpy.context.preferences.ui_styles
    return (styles[0].widget.points if len(styles) else 11.0) * _scale()


def measure(text):
    """``text``'s width in window pixels as a native label draws it."""
    import blf
    blf.size(0, _font_size())
    return blf.dimensions(0, text)[0]


def rows(text, width_px):
    """``text`` wrapped into rows that each fit ``width_px`` as Blender draws them, or None where one can't."""
    from . import chat_view
    unit = 20.0 * _scale()
    for shrink in (1.0, 0.92, 0.84, 0.76):   # The chat wrap's measure differs from the label font's: tighten.
        layout_width = max(8, int(width_px * shrink / _scale()))
        lines = [line.rstrip() for line, _ in chat_view.wrap(text, layout_width, 12, chat_view._font)] or [""]
        if all(measure(line) <= width_px + 0.5 for line in lines):
            return lines
        if width_px < unit:
            break
    return disclosure_gate.rows(text, measure, width_px)


def _measured(layout):
    """``(width, height, margin_x, margin_y)`` in window pixels: C's measurement of this dialog's last disclosing build
    and the margins the window keeps around a popup; ``()`` before the first (its draw is optimistic, and C builds it
    again before any paint); None where C offers none (an older build, a host test's stand-in): the estimate decides."""
    call = getattr(layout, "angelo_dialog_disclosure", None) if layout is not None else None
    if not callable(call):
        return None
    try:
        measure = tuple(float(value) for value in call(disclosing=False))
    except (TypeError, ValueError, RuntimeError):
        return None
    if len(measure) != 4 or measure[0] < 0:
        return None   # -1: no measurement can be had here (not a refreshable popup's build).
    return measure if measure[0] > 0 and measure[1] > 0 else ()


def _fits(needed, size, unit=0.0):
    """``needed``: C's ``(width, height, margin_x, margin_y)`` or the estimate's ``(width, height)``; ``size``: the
    window's pixels. C's margins are the ones Blender keeps; the estimate keeps ``ROOM`` units each side."""
    if len(needed) == 4:
        return needed[0] + needed[2] <= size[0] and needed[1] + needed[3] <= size[1]
    return needed[1] <= size[1] - 2 * ROOM * unit and needed[0] <= size[0] - 2 * ROOM * unit


class Dialog:
    """One confirmation's sentences for one draw: ``add`` each (its index is returned), ``extra`` for rows of other
    controls, then ``fit``; ``line`` draws one sentence where the dialog places it, ``hint`` the request to enlarge.
    ``draw`` does all three for a dialog of sentences only."""

    def __init__(self, action, width):
        self.action, self.width, self.lines, self.other, self.box_count = action, width, [], 0, 0
        self.wrapped, self.offered, self.needed = [], False, None

    def add(self, text, icon='NONE'):
        self.lines.append((text, icon))
        return len(self.lines) - 1

    def extra(self, rows):
        """Rows of other controls the dialog draws (a checkbox row, an operator button), each a widget unit tall."""
        self.other += rows

    def boxes(self, count):
        """Boxes (``layout.box()``) the dialog draws: each adds its padding and the space before the next."""
        self.box_count += count

    def fit(self, context, layout=None):
        """Measures every sentence and the dialog against its window (C's measurement of its last disclosing build
        through ``layout``, else the estimate); returns whether it is offered. An offered draw marks its build
        disclosing: ``layout`` must then draw every sentence."""
        scale = _scale()
        unit, spacing, box = _metrics()
        gate = disclosure_gate.Gate(self.action)
        self.wrapped = []
        for text, icon in self.lines:
            room = self.width * scale - MARGIN * unit - (unit if icon != 'NONE' else 0)
            lines = rows(text, room)
            gate.part(lines is not None)
            self.wrapped.append((lines or [text], icon))
        measured = _measured(layout)
        if measured:
            needed = measured
        else:
            count = sum(len(lines) for lines, _ in self.wrapped) + self.other
            tall = count * (unit + spacing) + self.box_count * 3 * box + CHROME * unit   # A box: padding twice, a gap.
            needed = (self.width * scale, tall)
        window = getattr(context, "window", None)
        size = _window_pixels(window) if window is not None else None
        if size is not None and measured != ():   # Cut or scrolled, in either direction (Codex r2-r5).
            gate.part(_fits(needed, size, unit))
        self.needed = needed
        self.offered = self.needed if gate.offered() else False
        if self.offered and measured is not None:
            layout.angelo_dialog_disclosure(disclosing=True)   # Armed after paint; measured for the next draw.
        return self.offered

    def line(self, layout, index):
        lines, icon = self.wrapped[index]
        for row, text in enumerate(lines):
            layout.label(text=text, translate=False,
                         icon=icon if row == 0 else ('NONE' if icon == 'NONE' else 'BLANK1'))

    def hint(self, layout):
        unit = _metrics()[0]
        for text in rows(iface_(ENLARGE), self.width * _scale() - MARGIN * unit - unit) or [iface_(ENLARGE)]:
            layout.label(text=text, translate=False, icon='ERROR')

    def draw(self, layout, context):
        """Every sentence, or only the request to enlarge the window; returns the size an offered confirm needs (keep it
        for ``still_fits``), else False."""
        if self.fit(context, layout):
            for index in range(len(self.lines)):
                self.line(layout, index)
        else:
            self.hint(layout)
        return self.offered


def still_fits(context, offered):
    """Whether a confirm its dialog's last draw ``offered`` (the size ``Dialog.draw`` returned) still fits its window
    as it is now. Anything else (no draw, a withheld one) refuses."""
    if not isinstance(offered, tuple) or len(offered) not in (2, 4):
        return False
    window = getattr(context, "window", None)
    size = _window_pixels(window) if window is not None else None
    if size is None:
        return True   # No window to measure (a dialog always has one): the draw's own check stands.
    return _fits(offered, size) if len(offered) == 4 else _fits(offered, size, _metrics()[0])
