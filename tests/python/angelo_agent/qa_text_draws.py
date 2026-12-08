# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The text a draw really submitted to ``blf.draw``, for GUI suites that judge what a card shows (the review of
bcf643173f3, MUST 6 and 7: strings handed to ``chat_view.text`` or rows a card prepared prove nothing when the glyphs
are dropped, moved off the clip or cut by it on their way to the screen).

``track`` follows the GPU scissor for the whole run; ``Recorder`` patches ``blf.size``, ``blf.position`` and
``blf.draw`` while it is entered; each
``blf.draw`` made while ``recording`` is true becomes a ``Draw``: the font, the string as submitted, its glyph box in
region pixels (the position and ``blf.dimensions`` at the size in force, through the model-view matrix, so scaling and
right-to-left mirroring are applied as drawn, plus the viewport's origin: framebuffer pixels, as a scissor is; from a
quarter of the size below the baseline to the string's measured height or 0.8 of the size above it, whichever is
more) and the scissor in force, or None with the scissor test off. ``inked`` tells a row with glyphs from a blank or
zero-width separator, which no clip check judges. Runs inside Blender."""

from dataclasses import dataclass


@dataclass
class Draw:
    font: int
    text: str
    box: tuple    # (x0, y0, x1, y1) framebuffer pixels.
    clip: tuple   # (x, y, w, h) framebuffer pixels, or None.
    baseline: float

    def inside(self, rect, slack=0.5):
        """Whether the whole glyph box lies in ``rect`` (x, y, w, h)."""
        x0, y0, x1, y1 = self.box
        return rect[0] - slack <= x0 and x1 <= rect[0] + rect[2] + slack and rect[1] - slack <= y0 \
            and y1 <= rect[1] + rect[3] + slack

    @property
    def inked(self):
        """Whether the draw puts glyphs on screen: a blank or zero-width string (a separator row) does not."""
        return bool(self.text.strip()) and self.box[2] - self.box[0] > 0

    def shown(self, slack=0.5):
        """Whether the scissor in force keeps the whole glyph box (always with the test off)."""
        return self.clip is None or self.inside(self.clip, slack)

    def touches(self, rect):
        x0, y0, x1, y1 = self.box
        return min(x1, rect[0] + rect[2]) > max(x0, rect[0]) and min(y1, rect[1] + rect[3]) > max(y0, rect[1])


TRACKED = {"installed": False, "test": False, "scissor": None}   # The GPU scissor as last set, from ``track``.


def track():
    """Follow every ``gpu.state.scissor_set`` and ``scissor_test_set`` from now on (idempotent). Run as a suite
    loads, before the first draw: a recorder entered inside a draw then knows the scissor the transcript set before it
    (the review of aa21d6542bd: a recorder that began with the test off read every inherited clip as none)."""
    import gpu
    if TRACKED["installed"]:
        return
    scissor_set, test_set = gpu.state.scissor_set, gpu.state.scissor_test_set

    def scissor(*rect):
        TRACKED["scissor"] = tuple(rect)
        return scissor_set(*rect)

    def test(on):
        TRACKED["test"] = bool(on)
        return test_set(on)
    gpu.state.scissor_set, gpu.state.scissor_test_set = scissor, test
    TRACKED["installed"] = True


class Recorder:
    """``with Recorder() as rec:`` then set ``rec.recording`` around the draw to judge; ``rec.draws`` in order."""

    def __init__(self):
        self.draws, self.recording = [], False
        self._sizes, self._positions = {}, {}

    def __enter__(self):
        import blf
        assert TRACKED["installed"], "qa_text_draws.track() must run as the suite loads, before any draw"
        self._saved = (blf.size, blf.position, blf.draw)
        size, position, draw = self._saved

        def sized(font, value, *args):
            self._sizes[font] = value
            return size(font, value, *args)

        def placed(font, x, y, z=0):
            self._positions[font] = (x, y)
            return position(font, x, y, z)

        def drawn(font, value, *args):
            if self.recording:
                self.draws.append(self._draw(font, str(value)))
            return draw(font, value, *args)
        blf.size, blf.position, blf.draw = sized, placed, drawn
        return self

    def __exit__(self, *exc):
        import blf
        blf.size, blf.position, blf.draw = self._saved
        return False

    def _draw(self, font, value):
        import blf
        import gpu
        x, y = self._positions.get(font, (0.0, 0.0))
        size = self._sizes.get(font, 11.0)
        width, height = blf.dimensions(font, value)
        matrix = gpu.matrix.get_model_view_matrix()
        vx, vy = gpu.state.viewport_get()[:2]   # A scissor is in framebuffer pixels: the viewport's origin added.
        top = y + max(height, 0.8 * size)   # blf's height is ymax - ymin, not placed: an ascender reaches 0.8 em.
        corners = [matrix @ _vector(px, py) for px in (x, x + width) for py in (y - 0.25 * size, top)]
        xs, ys = [c[0] + vx for c in corners], [c[1] + vy for c in corners]
        base = matrix @ _vector(x, y)
        clip = TRACKED["scissor"] if TRACKED["test"] else None
        return Draw(font, value, (min(xs), min(ys), max(xs), max(ys)), clip, base[1] + vy)


def _vector(x, y):
    from mathutils import Vector
    return Vector((x, y, 0.0, 1.0))


def rows(draws):
    """The draws as rows: grouped by baseline (within a pixel), each row's strings joined left to right."""
    found = []
    for draw in sorted(draws, key=lambda d: (-round(d.baseline), d.box[0])):
        if found and abs(found[-1][0] - draw.baseline) <= 1.0:
            found[-1][1].append(draw)
        else:
            found.append((draw.baseline, [draw]))
    return [("".join(d.text for d in sorted(group, key=lambda d: d.box[0])), group) for _base, group in found]


def placement(baseline, line, band):
    """Where a row whose ``baseline`` sits in a block of rows ``line`` apart should show in the transcript's visible
    ``band`` (bottom, top), from the layout alone: ``"whole"`` (its line inside, a line clear of each edge),
    ``"outside"`` (wholly past it: overdraw the scissor discards) or ``"edge"`` (at an edge: shown, cut or dropped)."""
    low, high = baseline - 0.3 * line, baseline + 0.7 * line
    if band[0] + line <= low and high <= band[1] - line:   # A line clear of each edge: the layout's band and the
        return "whole"                                      # transcript's scissor differ by up to a row (recheck 4).
    return "outside" if high <= band[0] or low >= band[1] else "edge"


def intended(rect, scale):
    """The transcript's intended viewport in framebuffer pixels, from the layout alone: its rect (``message_viewport``,
    unscaled layout pixels, the full width so no mirror moves it) times the chat's ``scale``, unrounded. Never the
    scissor the chat computes from it (``chat_view._scissor``): a conversion that shortened the clip would shorten
    what is expected with it (review 8 of 556aedb8eaa); ``edge_shown``'s half-pixel slack is the rounding allowed."""
    return tuple(float(value) * scale for value in rect)


def kept_part(draw, viewport):
    """The part of ``draw``'s glyph box the intended ``viewport`` (x, y, w, h, framebuffer pixels: the transcript's
    ``message_viewport`` as its scissor, ``chat_view._scissor``) shows, as (x0, y0, x1, y1), or None when it shows
    less than a whole pixel of it."""
    x0, y0 = max(draw.box[0], viewport[0]), max(draw.box[1], viewport[1])
    x1, y1 = min(draw.box[2], viewport[0] + viewport[2]), min(draw.box[3], viewport[1] + viewport[3])
    return (x0, y0, x1, y1) if x1 - x0 >= 1.0 and y1 - y0 >= 1.0 else None


def edge_shown(group, viewport, slack=0.5):
    """Whether an ``"edge"`` row shows what the intended viewport shows of it: each glyph box's part inside
    ``viewport`` (``kept_part``) inside the scissor it was drawn under. A row the viewport cuts may be cut there, never
    cut further (review 7 of 556aedb8eaa: a Details scissor lowered under a visible edge row passed)."""
    for draw in group:
        part = kept_part(draw, viewport)
        if part is not None and draw.clip is not None and not (
                draw.clip[0] - slack <= part[0] and part[2] <= draw.clip[0] + draw.clip[2] + slack
                and draw.clip[1] - slack <= part[1] and part[3] <= draw.clip[1] + draw.clip[3] + slack):
            return False
    return True


def judge_rows(draws, wanted, places=None, viewport=None, baselines=None, tolerance=2.0):
    """A block's draws against the rows it should show (``wanted``, nonblank, in order; ``places``: each one's
    ``placement`` from the layout, else every row ``"whole"`` except overdraw at the ends): ``submitted`` every wanted
    row was handed to blf, in order, and nothing else; ``placed`` each ``"whole"`` row on screen wholly inside its
    scissor; an ``"edge"`` row showing what the intended ``viewport`` shows of it (``edge_shown``; any cut, without
    one) and an ``"outside"`` row cut or dropped (the reviews of 3ebfb6d2fba and a428a4e5999: a scissor narrowed to
    the title must not pass as overdraw); ``seen`` the rows on screen. With ``baselines`` (each wanted row's baseline
    as the layout placed it, in the draws' pixels) every drawn row also sits there, within ``tolerance``: a row moved
    after the layout chose it, then clipped away, never judges itself by where it was moved (review 9 of
    8c77be0322c)."""
    drawn = rows([d for d in draws if d.inked])
    texts = [text.rstrip() for text, _group in drawn]
    on = [any(d.clip is None or d.touches(d.clip) for d in group) for _text, group in drawn]
    places = list(places) if places is not None else ["whole"] * len(drawn)
    placed = len(places) == len(drawn) and all(
        (all(d.shown() for d in group) if where == "whole" else
         edge_shown(group, viewport) if where == "edge" and viewport is not None else True)
        for i, ((_text, group), where) in enumerate(zip(drawn, places)))
    if baselines is not None:
        placed = placed and len(baselines) == len(drawn) and all(
            abs(group[0].baseline - wanted_at) <= tolerance for (_text, group), wanted_at in zip(drawn, baselines))
    return {"submitted": texts == list(wanted), "placed": placed,
            "seen": [texts[i] for i in range(len(texts)) if on[i]]}
