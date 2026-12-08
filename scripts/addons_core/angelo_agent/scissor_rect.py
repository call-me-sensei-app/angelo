# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The add-on's one scissor helper: every clip is scoped, inside its caller's, and put back however its draw ends.

A draw callback is a ``host()``: on entry it takes Blender's scissor as it finds it (the rectangle, the test, the
colour and depth write masks; a region drawn into its own frame-buffer has the test on, ``wm_draw_region_bind``) and
on leaving, normally or by an exception, puts every one of them back, so the next callback and Blender's own drawing
after it see what they would have seen without the add-on.

``with clip(x, y, w, h) as c:`` draws inside the whole-pixel rectangle ``(x, y, w, h)`` cut to the clip in force (the
caller's clip; the whole viewport while nothing clips), and on leaving restores the caller's rectangle AND test
exactly: no rectangle outlives the draw that set it, no test is left on, and a later ``gpu.state.scissor_get`` never
reads a popup's or a transcript's old rectangle (2.2.0 second audit, P1-11: a field turned the test on and never off;
popovers left their rectangles behind, and the chat kept them across frames). ``with scope() as c:`` clips nothing
until ``c.narrow(rect)`` (a popup's chrome, its list, then the chrome again); only the innermost open scope narrows.

An EMPTY clip (scrolled wholly out of its box, two disjoint clips, any clip inside an empty one) draws nothing, and an
empty rectangle is never widened to a pixel. A rectangle with no width or height clips everything in OpenGL, but
Blender's Metal backend turns the scissor test off for it (``MTLContext::set_scissor``), drawing everything, and
Vulkan widens it to a pixel (``VKFrameBuffer`` render area), so while the clip is empty colour AND depth writes are
masked (a 3D view's overlay draws with a depth attachment bound: a hidden card must not write scene depth), and its
native rectangle stays inside the viewport so Vulkan's one-pixel floor never leaves the attachments (2.2.0 F5final16
audit: ``ui_kit.clip`` read a zero-area caller as unbounded and widened a disjoint clip to a pixel). The masks are
written at every change, never skipped on a record: Blender keeps them per GPU context (each window).

The test and the colour mask are read from ``gpu.state`` where the build reports them (``scissor_test_get``,
``color_mask_get``); otherwise the host takes the test from Blender's region contract (``_contract_test``) and the
colour mask as all channels on. While a host draws, this module is the only writer of that state
(``test_native_scissor_rect`` scans the add-on for any other), so its record of the test stays true."""

from contextlib import contextmanager

ON = (True, True, True, True)
OFF = (False, False, False, False)
# The state this module last wrote (or a host found): the test and both write masks, which ``gpu.state`` may not
# report, and the open scopes (innermost last).
_state = {"test": False, "colour": ON, "depth": True, "masked": False, "scopes": [], "hosts": 0}


def empty(rect):
    """Whether a scissor ``(x, y, w, h)`` shows nothing."""
    return rect[2] <= 0 or rect[3] <= 0


def intersect(a, b):
    """The part of ``(x, y, w, h)`` ``a`` inside ``b``: an empty ``b`` (or a disjoint pair) leaves an empty rectangle,
    never ``a`` whole or a pixel of it."""
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    if empty(a) or empty(b) or x1 <= x0 or y1 <= y0:
        return (x0, y0, 0, 0)
    return (x0, y0, x1 - x0, y1 - y0)


def contains(outer, inner):
    """Whether rectangle ``outer`` covers all of ``inner`` (an empty ``outer`` covers only an empty ``inner``)."""
    if empty(inner):
        return True
    return (not empty(outer) and outer[0] <= inner[0] and outer[1] <= inner[1]
            and outer[0] + outer[2] >= inner[0] + inner[2] and outer[1] + outer[3] >= inner[1] + inner[3])


def current():
    """The clip in force: the scissor rectangle while the test is on, else the whole viewport."""
    import gpu
    return tuple(gpu.state.scissor_get()) if _state["test"] else tuple(gpu.state.viewport_get())


def _native(rect):
    """An empty ``rect`` as the GPU is given it: at a point inside the viewport (still empty, so a clip inside it is
    empty too), never outside the attachments Vulkan clamps its one-pixel render area into."""
    if not empty(rect):
        return rect
    import gpu
    vx, vy, vw, vh = gpu.state.viewport_get()
    return (min(max(rect[0], vx), vx + max(0, vw - 1)), min(max(rect[1], vy), vy + max(0, vh - 1)), 0, 0)


def _apply(rect, test, colour, depth):
    """Write the GPU's scissor ``rect`` and test, and both write masks, exactly as given (a restore puts back what it
    saved, verbatim; a clip that hides passes the masks off). Every one is written each time: Blender keeps them per
    GPU context."""
    import gpu
    gpu.state.scissor_test_set(test)
    gpu.state.scissor_set(*rect)
    gpu.state.color_mask_set(*colour)
    gpu.state.depth_mask_set(depth)
    _state.update(test=bool(test), colour=tuple(colour), depth=bool(depth), masked=tuple(colour) == OFF)


def _contract_test():
    """The scissor test a region's callbacks start with, ONLY for a build whose ``gpu.state`` cannot report it (older
    than 2.2.0's ``scissor_test_get``; never consulted where the getter exists): a region drawn into its own
    frame-buffer has it on (``wm_draw_region_bind``); one drawn through a ``GPUViewport`` (the 3D view, Image, Node
    and Sequencer editors' main regions) has it off. A widget an editor drew before the callbacks can leave it
    otherwise (a curve widget turns it off), which only the getter sees."""
    try:
        import bpy
        area, region = bpy.context.area, bpy.context.region
        kind, part = getattr(area, "type", None), getattr(region, "type", None)
    except Exception:   # noqa: BLE001  No context (a host test's stand-in): nothing clips.
        return False
    if not (isinstance(kind, str) and isinstance(part, str)):   # Not a real editor (a stand-in): nothing clips.
        return False
    viewport = (kind in {"VIEW_3D", "IMAGE_EDITOR", "NODE_EDITOR"} and part == "WINDOW") or (
        kind == "SEQUENCE_EDITOR" and part in {"WINDOW", "PREVIEW"})
    return kind is not None and not viewport


class _Host:
    """A draw callback's boundary; see ``host``."""

    def __enter__(self):
        import gpu
        test_get, colour_get = getattr(gpu.state, "scissor_test_get", None), getattr(gpu.state, "color_mask_get", None)
        self.rect = tuple(gpu.state.scissor_get())
        if test_get is not None:
            self.test = bool(test_get())
        else:   # An older build: inside another host the record is the truth; a callback's own, the region's kind.
            self.test = _state["test"] if _state["hosts"] else _contract_test()
        self.colour = tuple(bool(v) for v in colour_get()) if colour_get is not None else ON
        self.depth = bool(gpu.state.depth_mask_get())
        self.viewport = tuple(gpu.state.viewport_get())
        self.saved = dict(_state, scopes=list(_state["scopes"]))
        _state.update(test=self.test, colour=self.colour, depth=self.depth, masked=self.colour == OFF, scopes=[],
                      hosts=_state["hosts"] + 1)
        # Blender draws a region's callbacks with the test off, or on with the whole region, and every colour channel
        # written. A test left on over less than the region (empty included) or a channel left off is another draw's
        # leak: the surface then draws unclipped and in every channel, as 6434e7c drew it, so it shows wherever its
        # hits and consent regions are (2.2.0 consent ruling); all of it is put back verbatim on exit.
        # Inside another host the state is the add-on's own (a caller's clip, or an empty clip's mask): never a leak.
        nested = self.saved["hosts"] > 0
        self.foreign = not nested and ((self.test and not contains(self.rect, self.viewport)) or self.colour != ON)
        if self.foreign:
            _apply(self.viewport, False, ON, self.depth)
        return self

    def plain(self):
        """Whether Blender's state clips nothing and writes every colour channel: a picture drawn elsewhere and
        composited here is then the same as drawing here (marble_frames keeps the chat's picture only then)."""
        return not self.foreign   # A foreign clip or mask is drawn over in place (see __enter__).

    def reapply(self):
        """Blender's scissor and masks as found, written again (after a frame-buffer switch reset them, before
        compositing into the region again)."""
        _apply(self.rect, self.test, self.colour, self.depth)

    def __exit__(self, *exc):
        _apply(self.rect, self.test, self.colour, self.depth)   # Blender's scissor and masks, exactly as found.
        _state.update(self.saved)
        return False

    def begin(self):
        """``__enter__`` for a host whose ``try``/``finally`` already spans its draw; ``end`` in its ``finally``."""
        return self.__enter__()

    def end(self):
        self.__exit__(None, None, None)


def hosted(function):
    """``@hosted`` on a registered draw callback: all of it is one ``host``, from its first line to its last, so a
    clip or mask another draw leaked is drawn over for everything it paints (a card's showcase, a tooltip after the
    renderer), and Blender's state comes back exactly (test_native_scissor_baseline_scan: every callback that clips
    or publishes consent regions is one)."""
    import functools

    @functools.wraps(function)
    def callback(*args, **kwargs):
        with _Host():
            return function(*args, **kwargs)
    return callback


def host():
    """``with host():`` around a draw callback's drawing (or ``h = host().begin()`` ... ``h.end()`` in its
    ``finally``): Blender's scissor and write masks taken as found and put back exactly however the draw ends."""
    return _Host()


class _Scope:
    """A scope of clipping; see ``scope`` and ``clip``."""

    def __init__(self):
        self.previous = self.outer = self.rect = self.colour = None
        self.was = self.depth = self.open = False

    def __enter__(self):
        import gpu
        self.previous, self.was = tuple(gpu.state.scissor_get()), _state["test"]
        # The caller's masks as the GPU has them now (other drawing may set depth writes itself), put back verbatim.
        colour_get = getattr(gpu.state, "color_mask_get", None)
        self.colour = tuple(bool(v) for v in colour_get()) if colour_get is not None else _state["colour"]
        self.depth = bool(gpu.state.depth_mask_get())
        self.outer = self.rect = current()
        self.open = True
        _state["scopes"].append(self)
        return self

    def narrow(self, x, y, w, h):
        """Clip to the whole-pixel ``(x, y, w, h)`` cut to the caller's clip (empty: nothing drawn); returns it. Only
        the innermost open scope narrows: an outer one would change the clip under a scope still drawing."""
        if not self.open or not _state["scopes"] or _state["scopes"][-1] is not self:
            raise RuntimeError("scissor_rect: narrow() outside its scope, or under an inner one still open")
        self.rect = intersect((x, y, max(0, w), max(0, h)), self.outer)
        hide = empty(self.rect)   # Nothing shows: no colour or depth written (Metal and Vulkan ignore the rectangle).
        _apply(_native(self.rect), True, OFF if hide else self.colour, False if hide else self.depth)
        return self.rect

    def __exit__(self, *exc):
        self.open = False
        if self in _state["scopes"]:
            del _state["scopes"][_state["scopes"].index(self):]
        _apply(self.previous, self.was, self.colour, self.depth)   # The caller's state, verbatim.
        return False


def scope():
    """``with scope() as c:``: nothing clipped until ``c.narrow``; the caller's scissor put back after."""
    return _Scope()


@contextmanager
def clip(x, y, w, h):
    """``with clip(x, y, w, h) as c:``: drawn inside that whole-pixel rectangle and the caller's clip (``c.rect``),
    then the caller's scissor put back."""
    with _Scope() as area:
        area.narrow(x, y, w, h)
        yield area


def masked():
    """Whether an empty clip currently masks colour writes (tests and QA)."""
    return _state["masked"]
