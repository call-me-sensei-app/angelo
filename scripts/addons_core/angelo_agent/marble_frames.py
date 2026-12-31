# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Marble frames that cost only the mark: the chat's last full draw kept as a texture, the mark drawn over it.

Blender can only redraw a whole region, and the chat's whole draw lays out and draws every visible row. While a
turn waits, a frame the marble timer asked for (``request``) therefore does not run that draw again:

* **Full draw** (``keep``): while a wait runs, the chat draws into an offscreen texture the size of its region,
  with the hero and the live row's icon only *placed* (``marble_draw.placing``: where, under which matrix and
  scissor), never drawn into it. The texture is drawn to the region and the marks over it.
* **Marble frame** (``reuse``): when the timer asked for this frame and nothing the picture shows has changed
  (``key``), the region draws the kept texture (one quad) and the marks at their places.

``key`` is what a frame without new input can change: the region's size and scale, the chat's session, version
(every row and status), attachments, scroll, the draft and its font, the canvas's input serial and pointer states
(hover, press, focus), the tooltip and scrollbar visibility, background jobs' shown progress, the interface language,
the hero's size (it shrinks once), and the live row's status line as drawn (``live_progress.lead``: one layout a second).
A popover or an approval card in view, which animate on their own, is never reused,
and nothing is reused for longer than ``REFRESH`` seconds, so a change no key names is at most that late. Any
other redraw (input, a new row, a resize) is a full draw, as before. The texture lives only while a wait runs
(``release``).
"""

import sys
import time

from . import marble_draw

REFRESH = 2.0  # The longest a kept picture is reused (seconds): a full draw every two seconds while the mark moves.
bypass = False  # Diagnostics: draw straight to the region as before (the GUI suite compares the two pictures).
trace = None  # Diagnostics: a list to record each kept draw's framebuffer viewports, before and after (fixtures).
_kept = {}  # area session number -> {"offscreen", "size", "key", "at", "places"}
_requested = set()  # Areas whose next draw the marble timer asked for.
_shader = None
# For the GUI fixtures; "clock": full draws that only the status line's text asked for (``live_progress.lead``, once
# a second by design), counted apart so a check of reuse is not a check of the clock.
last_error = None  # The first error reuse raised (the chat then draws in full; GUI fixtures read it).
stats = {"full": 0, "reused": 0, "reused_seconds": 0.0, "full_seconds": 0.0, "clock": 0}
frame_cost = 0.0  # Recent total draw cost in seconds per timer request. marble_host paces by it.
_tick_cost = _previous_cost = 0.0
_tick_has_full_draw = False


def begin_tick():
    """Start a sample for one redraw request, dropping requests for areas that did not draw."""
    global _tick_cost, _previous_cost, _tick_has_full_draw
    _requested.clear()
    _tick_cost, _previous_cost, _tick_has_full_draw = 0.0, frame_cost, False


def _record_draw(spent, *, full):
    global frame_cost, _tick_cost, _tick_has_full_draw
    _tick_cost += spent
    _tick_has_full_draw |= full
    if _tick_has_full_draw or not _previous_cost:
        frame_cost = _tick_cost
    else:
        frame_cost = 0.8 * _previous_cost + 0.2 * _tick_cost


def request(area):
    """The marble timer asks for ``area``'s next draw (``marble_host``)."""
    _requested.add(area.session_uid)


def release(now=False):
    """The wait ended: no frame is asked for any more. The kept pictures are GPU textures, so they are freed by
    the chat's next draw (``keep``), where a GPU context is current; ``now`` frees them at once (unregister)."""
    _requested.clear()
    if now:
        _kept.clear()


def visible():
    """Whether a kept picture placed any mark in view (True before the first: it is not known yet)."""
    return not _kept or any(place.get("mark", True) for entry in _kept.values() for place in entry["places"])


def key(area, region, controller, state, wait, now, *, drawn=False):
    """What a frame with no new input could show differently, or None when it may not be reused at all."""
    from . import canvas_controls, chat_scrollbar, chat_view, composer_scroll, job_ui, live_progress, ui_text
    if state.get("popover") or any(call.approval for call in tuple(controller.pending.values())):
        return None
    # Use what was selected during paint when keeping pixels. The hover delay can elapse before compositing ends.
    tip = state.get("tip_message") if drawn else canvas_controls.tip_message(state, now)
    space = area.spaces.active
    history = space.history
    scroll_shown = bool(state.get("scroll_drag") or state.get("scroll_hover")
                        or now - state.get("scroll_time", 0) < chat_scrollbar.LINGER)
    return (region.width, region.height, chat_view.ui_scale(), chat_view._font, ui_text.is_rtl(),
            controller.state["id"], controller.version, str(controller.status), len(controller.attachments),
            chat_view._scroll.get((area.session_uid, controller.state["id"])), state.get("history_start"), history[-1].body if history else "", space.font_size,
            state.get("input_serial"), state.get("hover"), state.get("pressed"), state.get("focus"),
            state.get("focused"), state.get("selection"), scroll_shown, composer_scroll.frame_key(state, now),
            tuple(job_ui._shown.values()),
            round(wait.hero_size(now) * 2), tip,
            live_progress.lead(controller, now))  # Last: reuse() counts a change of it alone as the clock's refresh.


def _blit(offscreen, width, height):
    global _shader
    import gpu
    from gpu_extras.batch import batch_for_shader
    if _shader is None:
        _shader = gpu.shader.from_builtin('IMAGE')
    gpu.state.blend_set('NONE')
    batch = batch_for_shader(_shader, 'TRIS', {"pos": [(0, 0), (width, 0), (width, height), (0, height)],
                                               "texCoord": [(0, 0), (1, 0), (1, 1), (0, 1)]},
                             indices=[(0, 1, 2), (0, 2, 3)])
    _shader.bind()
    _shader.uniform_sampler("image", offscreen.texture_color)
    batch.draw(_shader)


def _wait(controller):
    from . import marble_host
    return marble_host.current(controller) if controller is not None else None


def reuse(area, region):
    """Draw a marble frame from the kept picture: True when it did (the chat's own draw is skipped).

    Decoration never takes the chat's draw down: any error here means the chat draws in full this time, recorded in
    ``last_error``, and reuse stays off for the session, as a failed marble tick stops the animation (marble_host).
    """
    global last_error
    if last_error is not None:
        return False
    try:
        return _reuse(area, region)
    except Exception as error:
        last_error = "reuse: %s" % error
        host = sys.modules.get(__package__ + ".marble_host")
        if host is not None and host.last_error is None:   # The animation stops too: no full draw per frame.
            host.last_error = last_error
        return False


def _reuse(area, region):
    pointer = area.session_uid
    asked = pointer in _requested
    _requested.discard(pointer)
    entry = _kept.get(pointer)
    if not asked or entry is None:
        return False
    from . import chat_view, ui
    controller, now = ui._controller, time.monotonic()
    wait = _wait(controller)
    if wait is None or now - entry["at"] > REFRESH or entry["size"] != (region.width, region.height):
        return False
    state = chat_view._views.get(pointer, {})
    current, kept = key(area, region, controller, state, wait, now), entry["key"]
    if kept is None or current != kept:
        # A picture kept before any key (or one that may not be reused) has nothing to compare: only a change of the
        # status line's second or token count against a real key is the clock's scheduled refresh.
        if current is not None and kept is not None and current[:-1] == kept[:-1]:
            stats["clock"] += 1
        return False
    started = time.perf_counter()
    tip = entry.get("tip")
    if tip is not None:
        from . import window_tips
        if not window_tips.renew(tip):
            return False  # The canvas may need the fallback or new rows for different metrics.
    _blit(entry["offscreen"], region.width, region.height)
    from . import scissor_rect
    with scissor_rect.host():   # A reused frame skips the chat's draw: its marks replay in a host of their own.
        marble_draw.replay(entry["places"], now)
    spent = time.perf_counter() - started
    stats["reused"] += 1
    stats["reused_seconds"] += spent
    _record_draw(spent, full=False)
    return True


def _created_in_region(gpu, size):
    """A new offscreen, with the region's framebuffer bound again afterwards and the framebuffer stack as it was.

    Creating an offscreen ends with Blender's ``GPU_framebuffer_restore()``, which binds the window's own
    framebuffer: every draw after it in this region's draw would land in the window, not the region (the chat's
    first frame of a wait showed Blender's console text). A ``with region.bind():`` around the creation cannot
    undo that: its exit refuses ("Framebuffer is not bound", the window's is bound by then) and leaves the stack
    one deeper on every wait. So the region's framebuffer is pushed by entering its bind, and the new
    offscreen's ``unbind(restore=True)`` pops it and binds it again.
    """
    pushed = gpu.state.active_framebuffer_get().bind()
    pushed.__enter__()   # Pushes the region's framebuffer, which stays bound.
    try:
        offscreen = gpu.types.GPUOffScreen(*size)
    except BaseException:
        pushed.__exit__(None, None, None)   # Nothing was created: the region's is still bound, an ordinary exit.
        raise
    offscreen.unbind(restore=True)   # Pops the region's framebuffer and binds it again.
    return offscreen


def run(area, region, region_host, draw_chat):
    """The chat's draw (``chat_view.draw``): in place while Blender's scissor or masks would make a kept picture
    differ (``region_host.plain``), its kept picture invalidated; else a marble frame reuses the picture, or the
    full draw keeps a new one (scissor_rect.host is the region's, written again before the picture is composited)."""
    started = time.perf_counter() if _requested and area.session_uid in _requested else None
    if not region_host.plain():
        _requested.discard(area.session_uid)
        invalidate(area)   # The picture kept before no longer goes with the hits drawn now.
        draw_chat()
    elif reuse(area, region):
        return
    else:
        with keep(area, region, region_host):
            draw_chat()
    if started is not None:
        # Pace the next tick by this full draw immediately. Reused frames smooth the estimate as they resume.
        _record_draw(time.perf_counter() - started, full=True)


def invalidate(area):
    """The chat drew without its kept picture (marble_frames.keep): that picture no longer matches the hits and
    geometry drawn since, so no marble frame reuses it; the next full draw keeps a new one."""
    entry = _kept.get(area.session_uid)
    if entry is not None:
        entry["key"] = None


class keep:
    """Around the chat's full draw: into a kept picture while a wait runs, then the marks over it."""

    def __init__(self, area, region, region_host=None):
        """``region_host``: the region's ``scissor_rect.host``, whose scissor and masks are written again once the
        kept picture's frame-buffer is unbound (a rebind resets them on Vulkan), before the picture is drawn in."""
        self.area, self.region, self.offscreen, self.bound = area, region, None, None
        self.region_host = region_host

    def __enter__(self):
        from . import ui
        self.controller = ui._controller
        self.wait = _wait(self.controller)
        pointer = self.area.session_uid
        if self.wait is None or bypass:
            _kept.clear()  # Every chat's: here a GPU context is current to free them in.
            return self
        import gpu
        self.started = time.perf_counter()
        size = (self.region.width, self.region.height)
        entry = _kept.get(pointer)
        if entry is None or entry["size"] != size:
            offscreen = _created_in_region(gpu, size)
            entry = _kept[pointer] = {"offscreen": offscreen, "size": size, "key": None, "at": 0.0, "places": []}
        self.entry = entry
        self.offscreen = entry["offscreen"]
        self.before = list(gpu.state.active_framebuffer_get().viewport_get()) if trace is not None else None
        self.bound = self.offscreen.bind()
        self.bound.__enter__()
        marble_draw.placing.clear()
        marble_draw.placing.append([])
        return self

    def __exit__(self, kind, error, traceback):
        if self.offscreen is None:
            return False
        places = marble_draw.placing.pop() if marble_draw.placing else []
        self.bound.__exit__(kind, error, traceback)
        if self.region_host is not None:
            self.region_host.reapply()
        from . import chat_view
        now = time.monotonic()
        width, height = self.entry["size"]
        _blit(self.offscreen, width, height)
        if trace is not None and len(trace) < 64:  # Where the picture went: the region's own framebuffer.
            import gpu
            trace.append({"before": self.before, "after": list(gpu.state.active_framebuffer_get().viewport_get()),
                          "size": [width, height], "error": chat_view.last_error})
        from . import scissor_rect
        with scissor_rect.host():   # Over the blitted picture: Blender's scissor as found, put back after.
            marble_draw.replay(places, now)
        state = chat_view._views.get(self.area.session_uid, {})
        good = kind is None and chat_view.last_error is None
        tip = state.get("window_tip") if good else None
        if tip is not None:
            from . import window_tips
            tip = window_tips.for_frame(tip)
        self.entry.update(places=places, at=now, tip=tip,
                          key=key(self.area, self.region, self.controller, state, self.wait, now, drawn=True)
                          if good else None)
        stats["full"] += 1
        stats["full_seconds"] += time.perf_counter() - self.started
        return False
