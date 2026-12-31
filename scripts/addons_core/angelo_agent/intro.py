# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""First-launch welcome: what Director and Manual mode are, how to switch, and demos.

Angelo starts in Director; a separate
welcome screen (not Blender's splash) tells new users what the two modes are
and how to switch between them, and links to recorded demos ("See it in
action", ``first_run.DEMOS``). It stays reachable from Help and from the
Director / Manual menu.

The screen is drawn by ``welcome_screen.py`` over the largest 3D view, while
the chat beside it stays usable: this module's modal handler takes only the
person's pointer and keys over that 3D view. It passes on, wherever the pointer
is, what is not input (timers, window events), Blender's motionless hover
refresh (a quit waits for it: ``input_policy.refresh_move``) and the quit key.
Escape, Return, the close button, Start creating or a click outside the card
dismisses it; Try Manual mode switches through ``director.request_mode``. The
feature slideshow (``welcome_slides``) runs on this module's clock (``_tick``):
it advances unless the pointer or keyboard focus is on it, Left and Right change
slides, and a slide's Try it closes the welcome and opens that feature.

It opens by itself once, after the default Director layout has settled (an
earlier draw would be lost in the layout change), and only on first launch: no
welcome shown before and no mode saved by an older build
(``first_run.should_show_intro``). On a first launch the setup card comes first
(``splash_setup``: Blender's splash art, then the setup card, then this welcome,
each once) and the welcome follows when it closes.
``ANGELO_DISABLE_INTRO=1`` turns both off for automation; the live-evaluation
harness never reaches them because it disables the default layout.
"""

import time
from pathlib import Path

import bpy
from bpy.types import Operator

from .input_policy import modal_options
from . import (canvas_controls, canvas_rtl, connect_hero, first_run, input_policy, live_windows, product_env,
               scroll_input, splash_setup, welcome_screen, welcome_slides)
from .display_text import Text, shown
from .ui_text import rpt_
from .studio_state import atomic_json, read_json

STATE_FILE = "intro.json"
_timer = None
_timer_startup = False  # The scheduled opening is the session's startup (``file_loaded``).
_auto_opened = False  # Startup and load_post both reach the scheduler; open by itself once per session.

opened = 0  # Times the intro opened this session; window fixtures read it.


def state_path():
    from .ui import state_directory
    return Path(state_directory()) / STATE_FILE


def seen():
    value = read_json(state_path(), {})
    return isinstance(value, dict) and value.get("seen") is True


def remember(choice):
    atomic_json(state_path(), {"seen": True, "choice": choice})


def schedule_first_launch(startup=False):
    """Once the default layout has settled: at startup, Angelo's card in place of Blender's splash (the setup
    card on a first launch, the start panel for a returning user, ``splash_setup``), then the welcome if this is
    the first launch. Each opens at most once; Blender's splash itself is never reopened."""
    global _timer, _timer_startup
    from . import director, headless_window_app
    if headless_window_app.active():   # An app's hidden-window session, even once revealed: its window is that
        if startup:                    # app's work, so no setup card, start panel, welcome or update import opens
            splash_setup.startup_settled()   # over it. None is marked seen: the person's own next launch shows them.
        return
    disabled = product_env.flag("DISABLE_INTRO")
    welcome = not _auto_opened and first_run.should_show_intro(seen(), director.mode_path().exists(), disabled)
    card = startup and not disabled and splash_setup.shows_on_startup()
    from . import version_carry_over_ui
    # A newer Blender base's first launch is an update, not a new install: no setup card (version_carry_over_ui).
    update = not disabled and (startup or version_carry_over_ui.owed()) and version_carry_over_ui.pending()
    setup = card and not update and not splash_setup.preferences_saved()
    start = card and not setup and not welcome and not update
    if _timer is not None or not (welcome or setup or start or update):
        if startup:
            splash_setup.startup_settled()
        return

    screens_wait = live_windows.Wait()   # This opening's own wait (bounded) while a window is between screens.

    def open_when_ready():
        global _timer, _auto_opened
        from . import chat_view, console, ui
        from .input_policy import interaction_active
        if screens_wait(not live_windows.settled(bpy.context.window_manager)):
            return .2   # A window between screens could be the main one or hold the chat: decide once settled.
        windows = live_windows.windows(bpy.context.window_manager, temporary=False)
        if not windows:
            _timer = None
            splash_setup.startup_settled()
            return None
        if director._timer is not None or ui._layout_timer is not None or interaction_active(windows[0]):
            return .2
        from . import studio_workspaces
        if studio_workspaces.startup_build_pending():
            return .2   # Manual's tabs are built first, under the start-up cover (studio_workspaces).
        if (setup or start or update) and windows[0].session_uid not in chat_view._modals and any(
                console.is_chat(a) for a in live_windows.areas(windows[0])):
            return .2  # The chat's input handler first: a handler added later would sit above the card and take its keys.
        _timer = None
        show_welcome = welcome and not (_auto_opened or seen())
        window = windows[0]
        with bpy.context.temp_override(window=window):
            if setup or start or update:
                splash_setup.close_popups(window)  # Blender's splash, where no workspace switch closed it.
            splash_setup.startup_settled()
            if update and version_carry_over_ui.finish():
                schedule_first_launch()   # The earlier start-up file was reloaded: let it settle first.
                return None
            if setup and splash_setup.open_setup(window, show_welcome):
                return None  # The welcome follows the setup card (``open_after_setup``).
            if start and splash_setup.open_start(window):
                return None
            if show_welcome:
                _auto_opened = True
                bpy.ops.angelo.intro('INVOKE_DEFAULT')
        return None

    _timer, _timer_startup = open_when_ready, startup
    bpy.app.timers.register(open_when_ready, first_interval=.3)


def startup_done():
    """Whether Angelo's start-up has run what it owes this launch: the default layout, the card that follows the
    splash, and an update's settings import with the start-up file it reloads (``angelo_safe_start`` waits for this
    before a start counts as completed)."""
    import sys
    from . import splash_setup, version_carry_over_ui
    layout = sys.modules.get("angelo_default_layout")
    layout_owed = bool(layout and getattr(layout, "running", lambda: False)())
    scheduled = _timer is not None and bpy.app.timers.is_registered(_timer)
    return not (layout_owed or scheduled or splash_setup.pending() or version_carry_over_ui.owed())


def file_loaded():
    """After a file load (the default layout's ``load_post``). Blender drops non-persistent timers on a load, this
    module's scheduling with them, and ``card_host`` closes a visible card as lost: forget the dropped timer so the
    next ``schedule_first_launch`` is not refused. Returns whether Angelo's startup was still owed (its scheduling
    dropped, or the setup card closed unanswered), so the layout decides it again for the opened file: a .blend
    opened from the Finder at first launch still gets the setup card, then the welcome."""
    global _timer, _timer_startup
    owed = splash_setup.take_setup_lost()
    if _timer is not None and not bpy.app.timers.is_registered(_timer):
        owed = owed or _timer_startup
        _timer, _timer_startup = None, False
    return owed


def open_after_setup(window):
    """The welcome screen, once, after the setup card closed (Continue or Escape)."""
    global _auto_opened
    if _auto_opened or seen() or window is None:
        return
    _auto_opened = True
    bpy.ops.angelo.intro('INVOKE_DEFAULT')



_open = {}  # {"window", "area"} pointers while the welcome is shown; "plan", "hover", "pressed" for input.
_handler = None


def is_open():
    return bool(_open)


def open_demo(url):
    """One place that leaves the app, so window fixtures can record it instead of opening a browser."""
    bpy.ops.wm.url_open(url=url)


def _reduce_motion():
    return getattr(bpy.context.preferences.view, "use_reduce_motion", False)


def _area():
    return next((area for _window, area in live_windows.window_areas(bpy.context.window_manager)
                 if area.session_uid == _open.get("area")), None)


def show_slide(index, now=None, by_person=False):
    """Show slide ``index``: its dwell starts again and it fades in. ``by_person``: the person navigated (an arrow,
    a dot, a key or a swipe), which stops the slideshow advancing by itself for good."""
    now = time.monotonic() if now is None else now
    _open.update(slide=index % len(welcome_slides.slides()), slide_since=now, slide_changed=now)
    if by_person:
        _open["slides_stopped"] = True
    area = _area()
    if area is not None:
        area.tag_redraw()


def _held():
    return welcome_slides.held(_open.get("over_slides"), _open.get("focus"))


def _tick():
    """The slideshow's clock while the welcome is open: the next slide after ``DWELL`` seconds, and redraws while a
    slide fades in. It redraws nothing in between, and ends with the welcome."""
    if not _open or _open.get("token") is None:
        return None
    now = time.monotonic()
    if _held():
        _open["slide_since"] = now   # A full dwell once the pointer leaves.
    following = welcome_slides.auto_next(_open["slide"], len(welcome_slides.slides()), now - _open["slide_since"],
                                         _held(), _reduce_motion(), _open.get("slides_stopped", False))
    if following is not None:
        show_slide(following, now)
    if not _reduce_motion() and now - _open["slide_changed"] < welcome_slides.FADE:
        area = _area()
        if area is not None:
            area.tag_redraw()
        return 1 / 30
    return 0.25


def _fade():
    if _reduce_motion():
        return 1.0
    return min(1.0, (time.monotonic() - _open.get("slide_changed", 0)) / welcome_slides.FADE)


def _target_area(window):
    areas = [a for a in live_windows.areas(window) if a.type == 'VIEW_3D']
    return max(areas, key=lambda a: a.width * a.height, default=None)


def _draw():
    from . import chat_view, ui_tokens
    area, region = bpy.context.area, bpy.context.region
    if not _open or area is None or area.session_uid != _open.get("area") or region is None:
        return
    scale = bpy.context.preferences.system.ui_scale
    from .director import is_director
    here = "director" if is_director(bpy.context.window) else "standard"
    with ui_tokens.themed():
        plan = welcome_screen.layout(chat_view, region.width, region.height, scale, _open.get("hover"), here,
                                     _open.get("slide", 0), _fade(), _open.get("pressed"), _open.get("scroll", 0.0),
                                     _open.pop("follow", None))
        if _open.pop("rehover", None) and _open.get("pointer"):   # A wheel turn moved the screen under the pointer.
            target = welcome_screen.hit(plan, *_open["pointer"])
            _open["hover"] = target if target and target[0] != "outside" else None
            plan = welcome_screen.layout(chat_view, region.width, region.height, scale, _open.get("hover"), here,
                                         _open.get("slide", 0), _fade(), _open.get("pressed"), plan["scroll"]["offset"])
        _open["plan"], _open["scroll"] = plan, plan["scroll"]["offset"]   # Taller than the view: it scrolls.
        connect_hero.paint_beneath(area, region, plan["card"])  # The showcase, not the empty scene, under its scrim.
        import gpu
        gpu.state.blend_set('ALPHA')
        canvas_rtl.begin(region.width)  # Mirrored in a right-to-left language.
        try:
            welcome_screen.draw(chat_view, plan)
            # The screen colours its own hover; pressed and keyboard focus come from the shared canvas states.
            canvas_controls.draw(chat_view, plan["hits"], _open.get("hover"), _open.get("pressed"), _open.get("focus"),
                                 scale=plan["scale"], layers=False)
        finally:
            canvas_rtl.end()
        gpu.state.blend_set('NONE')


def _close(context, choice):
    area = _open.get("area")
    _open.clear()
    welcome_screen.BANNER_PICTURE.hide("welcome")   # Its texture goes with the last surface that shows it.
    for _window, candidate in live_windows.window_areas(context.window_manager):
        if candidate.session_uid == area:
            candidate.tag_redraw()
    try:
        remember(choice)
    except OSError:
        pass  # The welcome may then show again next launch; nothing else depends on it.


class ANGELO_OT_intro(Operator):
    bl_idname = "angelo.intro"
    bl_label = "Welcome to Angelo"
    bl_description = "What Director and Manual mode are, how to switch between them, and short demos"
    bl_options = modal_options(bl_idname)   # Auto-save never waits for it (input_policy).

    def invoke(self, context, event):
        global opened, _handler
        area = _target_area(context.window)
        if area is None:
            self.report({'INFO'}, rpt_("Open a 3D Viewport to see the welcome screen"))
            return {'CANCELLED'}
        welcome_screen.BANNER_PICTURE.show("welcome")   # Read now, outside drawing, unless another surface holds it.
        if _handler is None:
            _handler = bpy.types.SpaceView3D.draw_handler_add(_draw, (), 'WINDOW', 'POST_PIXEL')
        _open.clear()
        self.token = object()  # A reopened welcome retires the previous handler.
        _open.update(window=context.window.session_uid, area=area.session_uid, hover=None, pressed=None, focus=None,
                     token=self.token, over_slides=False, slides_stopped=False)
        show_slide(0)
        if not bpy.app.timers.is_registered(_tick):
            bpy.app.timers.register(_tick, first_interval=0.25)
        opened += 1
        splash_setup.sequence.append("welcome")
        context.window_manager.modal_handler_add(self)
        area.tag_redraw()
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if not _open or _open.get("token") is not self.token:
            return {'FINISHED', 'PASS_THROUGH'}  # Closed: whatever this event is, it belongs to what is below.
        passes = input_policy.overlay_passes(event, context.window_manager)  # Timers, window events, the quit key.
        if passes or context.window.session_uid != _open["window"]:
            return {'PASS_THROUGH'}
        area = next((a for a in live_windows.areas(context.window) if a.session_uid == _open["area"]), None)
        region = next((r for r in area.regions if r.type == 'WINDOW'), None) if area else None
        if region is None:  # The layout changed under it (mode switch, file load): close quietly.
            _close(context, None)
            return {'FINISHED', 'PASS_THROUGH'}
        inside = region.x <= event.mouse_x < region.x + region.width and region.y <= event.mouse_y < region.y + region.height
        left_release = event.type == 'LEFTMOUSE' and event.value == 'RELEASE'
        if not inside or "plan" not in _open:
            if left_release and _open["pressed"] is not None:
                _open["pressed"] = None
                area.tag_redraw()
            _open["over_slides"] = False   # The slideshow runs on once the pointer is elsewhere.
            return {'PASS_THROUGH'}  # The chat and everything else stay usable.
        x = canvas_rtl.pointer_x(event.mouse_x - region.x, region.width)
        target = welcome_screen.hit(_open["plan"], x, event.mouse_y - region.y)
        control = target if target and target[0] != "outside" else None
        if event.type == 'MOUSEMOVE':
            from . import chat_view, console
            # This screen takes the move, so the chat never sees the pointer leave: clear its hover here.
            canvas_controls.leave_areas(context.window, chat_view._views, console.is_chat)
            _open["cursor"] = 'HAND_POINT' if control else 'DEFAULT'  # Kept for window fixtures to read.
            context.window.cursor_set(_open["cursor"])
            if control != _open["hover"]:
                _open["hover"] = control
                area.tag_redraw()
            slides = _open["plan"].get("slides")
            _open["over_slides"] = bool(slides) and welcome_slides.inside(slides, x, event.mouse_y - region.y)
            # Blender's own refresh (no motion) goes on: a quit requested before the welcome opened waits for it.
            return {'PASS_THROUGH'} if input_policy.refresh_move(event) else {'RUNNING_MODAL'}
        if event.value == 'PRESS' and event.type == 'TAB':  # Keyboard focus, as on the console.
            focus = {"hits": _open["plan"].get("focus_hits", _open["plan"]["hits"]), "focus": _open.get("focus")}
            canvas_controls.move_focus(focus, event.shift)   # Every control, scrolled out of view or not:
            _open["focus"] = _open["follow"] = focus["focus"]   # the next layout brings it into view.
            area.tag_redraw()
            return {'RUNNING_MODAL'}
        travel = scroll_input.content_travel(event)
        if event.type in scroll_input.SCROLL_EVENTS and _open["plan"]["scroll"]["most"] and not (
                travel and _open.get("over_slides") and abs(travel[0]) > abs(travel[1])):
            down = -(scroll_input.view_up(event, 54 * _open["plan"]["scale"]) or 0.0)   # A screen taller than the view.
            _open["scroll"] = max(0.0, min(_open["scroll"] + down, _open["plan"]["scroll"]["most"]))
            _open["rehover"], _open["pointer"] = True, (x, event.mouse_y - region.y)
            area.tag_redraw()
            return {'RUNNING_MODAL'}
        if event.type == 'TRACKPADPAN' and _open.get("over_slides"):   # A sideways swipe over the slideshow.
            change, _open["swipe"] = welcome_slides.swipe_step(_open.get("swipe", 0.0), *travel)
            if change:
                show_slide(_open["slide"] + change, by_person=True)
            return {'RUNNING_MODAL'}
        if event.value == 'PRESS' and welcome_slides.key_step(event.type) is not None:
            show_slide(_open["slide"] + welcome_slides.key_step(event.type), by_person=True)
            return {'RUNNING_MODAL'}
        if event.value == 'PRESS' and event.type in {'RET', 'NUMPAD_ENTER', 'SPACE'} and _open.get("focus"):
            if _open["focus"] not in {(action, value) for _rect, action, value in _open["plan"]["hits"]}:
                _open["follow"] = _open["focus"]   # Scrolled out of view: it comes back into view, nothing acts.
                area.tag_redraw()
                return {'RUNNING_MODAL'}
            return self.activate(context, *_open["focus"])
        if event.value == 'PRESS' and event.type in {'ESC', 'RET', 'NUMPAD_ENTER'}:
            _close(context, "DIRECTOR" if event.type != 'ESC' else None)
            return {'FINISHED'}
        if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
            _open["pressed"], _open["focus"] = target, None
            area.tag_redraw()
            return {'RUNNING_MODAL'}
        if left_release:
            from . import chat_input_routing
            chat_input_routing.overlay_release(context.window)
            pressed, _open["pressed"] = _open["pressed"], None
            area.tag_redraw()
            if target != pressed or target is None:
                return {'RUNNING_MODAL'}
            return self.activate(context, *target)
        return {'RUNNING_MODAL'}  # While it covers the 3D view, nothing behind it reacts.

    def activate(self, context, action, value):
        if action == "demo":
            open_demo(first_run.DEMOS[value][1])
            return {'RUNNING_MODAL'}
        if action in {"slide_prev", "slide_next", "slide_dot"}:
            show_slide(value if action == "slide_dot" else _open["slide"] + (1 if action == "slide_next" else -1),
                       by_person=True)
            return {'RUNNING_MODAL'}
        _close(context, "MANUAL" if action == "standard" else "DIRECTOR" if action == "start" else None)
        if action == "slide_try":
            welcome_slides.open_feature(context.window, value)
        if action == "standard":
            from . import director
            try:
                director.request_mode(context.window, "MANUAL")
            except (RuntimeError, ValueError) as error:
                self.report({'ERROR'}, shown(error.args[0]) if error.args and isinstance(error.args[0], Text) else str(error))
        return {'FINISHED'}


def draw_help(self, context):
    self.layout.separator()
    self.layout.operator("angelo.intro", icon='INFO')


def register():
    bpy.utils.register_class(ANGELO_OT_intro)
    from . import menu_sections
    menu_sections.add("TOPBAR_MT_help", draw_help, menu_sections.DEFAULT)   # Before Check for Updates… (update_ui).
    splash_setup.register()
    connect_hero.register()  # After the welcome: the showcase waits while the welcome is open.


def unregister():
    global _timer, _handler
    if _timer is not None and bpy.app.timers.is_registered(_timer):
        bpy.app.timers.unregister(_timer)
    _timer = None
    if bpy.app.timers.is_registered(_tick):
        bpy.app.timers.unregister(_tick)
    connect_hero.unregister()
    splash_setup.unregister()
    _open.clear()
    if _handler is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_handler, 'WINDOW')
        _handler = None
    welcome_screen.release()
    from . import menu_sections
    menu_sections.remove("TOPBAR_MT_help", draw_help)
    bpy.utils.unregister_class(ANGELO_OT_intro)
