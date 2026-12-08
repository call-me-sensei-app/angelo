# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Media Studio is discoverable in the running app (1.0.5, ``studio_toggle``).

Real default startup and real input (``Window.event_simulate``). No CLI, account, network or inference.
Covered, each with a screenshot: with no account connected, the chat bar's + opens Angelo's menu (Media Studio,
Generation Flows, Base meshes) and typing into the waiting field types nothing; in Director the top bar has Studio beside Chat, and a real click on it opens Media
Studio in its own window (the Generative AI editor) and leaves Director's 3D view + chat split as it was, with the
button pressed; a second click closes that window; Flows beside it opens its menu (captured), and its template item
creates a wired flow shown in its own window (New Flow reuses that window); the Angelo menu offers Media Studio, and
its item opens and closes it in Manual mode too; the welcome shows the Media Studio slide, fitting its 3D view in English, German and French,
and a real click on its Try it closes the welcome and opens Media Studio. The flow window frames the template's whole
graph; Chat, Studio, Flows and the mode menu fit their labels in all of Angelo's languages (widest three captured). The empty chat's generation suggestions are
``test_blender_chat_start_states``'s.

Run through ``run_native_suites.py --gui --include test_blender_studio_discoverability``; check
``studio-discoverability.json`` for ``success`` and ``phase == "complete"``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import ctypes
import ctypes.util
import json
import os
import tempfile
import threading
import time
import traceback
from pathlib import Path

import sys

import bpy

from angelo_agent import product_env  # noqa: E402  (bundled add-on path)

sys.path.insert(0, str(Path(__file__).resolve().parent))  # qa_flow_view, inside the app.
sys.path.insert(0, str(Path(__file__).resolve().parent))  # qa_boot, inside the app.
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_input  # noqa: E402  (synthetic clicks; after_clicks)
import qa_hit

product_env.clear('DISABLE_DEFAULT_CHAT')
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-studio-discoverability-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "studio-discoverability.json"
prefs = bpy.context.preferences
prefs.use_preferences_save = False
state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [], "welcome": {}}
checks = state["checks"]
started = time.monotonic()
LANGUAGES = ("en_US", "de_DE", "fr_FR")


def window():
    return bpy.context.window_manager.windows[0]


def windows():
    return bpy.context.window_manager.windows


def capture(name, target=None):
    path = OUT / name
    with bpy.context.temp_override(window=target or window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))
    return path


TOGGLES = []   # (mode, main window?) of each Media Studio toggle the suite's clicks ran (close_diagnosis).


def watch_toggles():
    from angelo_agent import studio_toggle
    cls = studio_toggle.ANGELO_OT_toggle_studio
    original = cls.execute
    if getattr(original, "_watched", False):
        return

    def execute(self, context):
        TOGGLES.append((self.mode, context.window == window()))
        return original(self, context)
    execute._watched = True
    cls.execute = execute


def press_at(where, target=None):
    """A click at a point read again at the press (``where()``): the top bar's buttons move as it redraws."""
    import qa_input
    qa_input.press(target or window(), where)


def press(x, y, target=None):
    import qa_input   # The pointer arrives, then the press, a pass later (a click in one pass could miss).
    qa_input.press(target or window(), x, y)


def settled():
    return qa_boot.started()   # Director's layout and Manual's tabs (qa_boot).


def studio_window():
    from angelo_agent import studio_toggle
    return studio_toggle.opened_window(windows())


def layout_signature():
    return sorted((a.type, a.width, a.height) for a in window().screen.areas)


def top_bar_point(name):
    """Inside a top-bar button: Chat, Studio and Flows follow each other from Chat's left edge (chat_toggle.anchors),
    each as wide as top_bar_fit recorded it; 40% into the button is on it whatever Blender's small gap between them."""
    from angelo_agent import chat_toggle, top_bar_fit
    left, right, bottom = chat_toggle.anchors[window().session_uid]
    fitted = top_bar_fit.widths[window().session_uid]
    x = left
    for each in ("chat", "studio", "flows"):
        _, units, unit = fitted[each]
        if each == name:
            return x + 0.4 * units * unit, bottom + state["top_bar"][1] / 2
        x += units * unit


def studio_button_point():
    return top_bar_point("studio")


def record_top_bar():
    """Keep the top bar's right-hand region as it draws the Chat toggle. The top bar is a global area, which
    ``screen.areas`` never lists, so its height comes from the region that draws the button."""
    from angelo_agent import chat_toggle
    original = chat_toggle.draw

    def draw(layout, context, *args, **kwargs):   # The compact flags too (top_bar_fit).
        state["top_bar"] = (context.region.y, context.region.height)
        return original(layout, context, *args, **kwargs)
    chat_toggle.draw = draw


def chat_view_state(target=None):
    from angelo_agent import chat_view, console
    win = target or window()
    area = next((a for a in win.screen.areas if console.is_chat(a)), None) if win and win.screen else None
    return chat_view._views.get(area.session_uid, {}) if area else {}


def chat_point(action, target=None):
    """Window coordinates of a chat control's centre (its hit rectangle is in the chat's points)."""
    from angelo_agent import console
    win = target or window()
    area = next(a for a in win.screen.areas if console.is_chat(a))
    region = next(r for r in area.regions if r.type == 'WINDOW')
    rect = next(r for r, a, _ in chat_view_state(win).get("hits", []) if a == action)
    import qa_input   # The chat's points as window pixels (its scale, right to left mirrored).
    return qa_input.chat_point(region, rect)


def popped_chat_window():
    from angelo_agent import console
    main, studio = window(), studio_window()
    for win in windows():
        if win != main and win != studio and win.screen and any(console.is_chat(a) for a in win.screen.areas):
            return win
    return None


def plus_hit_point(target, action, value):
    from angelo_agent import console
    import qa_plus_menu
    area = next((a for a in target.screen.areas if console.is_chat(a)), None) if target and target.screen else None
    region = next((r for r in area.regions if r.type == 'WINDOW'), None) if area else None
    rect = qa_plus_menu.hit(chat_view_state(target), action, value)
    return qa_input.chat_point(region, rect) if region is not None and rect is not None else None


def plus_media_studio_point(target):
    return plus_hit_point(target, "popup_add_open", "media_studio")


def window_bounds(target):
    return [target.x, target.y, target.width, target.height]


def native_ordered_handles():
    """Observed native OS window handles in front-to-back stacking order (independent of Blender WM state):
    AppKit ``[NSApp orderedWindows]`` on macOS, Win32 ``EnumWindows`` on Windows, X11 ``XQueryTree`` on Linux."""
    if sys.platform == "darwin":
        import macos_window
        return [handle for handle, _, visible in macos_window.ordered_windows() if visible]
    if sys.platform == "win32":
        user32 = ctypes.windll.user32
        pid = os.getpid()
        found = []
        buf = ctypes.create_unicode_buffer(64)
        enum_cb = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def callback(hwnd, _lparam):
            win_pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(win_pid))
            if win_pid.value == pid and (user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd)):
                if user32.GetClassNameW(hwnd, buf, 64) and buf.value == "GHOST_WindowClass":
                    found.append(int(hwnd))
            return True

        user32.EnumWindows(enum_cb(callback), 0)
        return found
    if sys.platform.startswith("linux") and os.environ.get("DISPLAY"):
        try:
            x11 = ctypes.CDLL("libX11.so.6")
        except OSError:
            return []
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        x11.XDefaultRootWindow.restype = ctypes.c_ulong
        x11.XQueryTree.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.POINTER(ctypes.c_ulong)),
            ctypes.POINTER(ctypes.c_uint)]
        x11.XQueryTree.restype = ctypes.c_int
        x11.XGetGeometry.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint),
            ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint)]
        x11.XGetGeometry.restype = ctypes.c_int
        x11.XFree.argtypes = [ctypes.c_void_p]
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        dpy = x11.XOpenDisplay(None)
        if not dpy:
            return []
        try:
            root = x11.XDefaultRootWindow(dpy)
            r_ret, p_ret = ctypes.c_ulong(), ctypes.c_ulong()
            children = ctypes.POINTER(ctypes.c_ulong)()
            count = ctypes.c_uint()
            if not x11.XQueryTree(dpy, root, ctypes.byref(r_ret), ctypes.byref(p_ret),
                                  ctypes.byref(children), ctypes.byref(count)):
                return []
            try:
                found = []
                for idx in range(count.value - 1, -1, -1):
                    wid = int(children[idx])
                    rr = ctypes.c_ulong()
                    x, y = ctypes.c_int(), ctypes.c_int()
                    w, h, bw, d = ctypes.c_uint(), ctypes.c_uint(), ctypes.c_uint(), ctypes.c_uint()
                    if (x11.XGetGeometry(dpy, wid, ctypes.byref(rr), ctypes.byref(x), ctypes.byref(y),
                                         ctypes.byref(w), ctypes.byref(h), ctypes.byref(bw), ctypes.byref(d))
                            and w.value > 100 and h.value > 100):
                        found.append(wid)
                return found
            finally:
                if children:
                    x11.XFree(children)
        finally:
            x11.XCloseDisplay(dpy)
    return []


def native_stacking_supported():
    """True on backends that expose native OS window stacking (macOS, Windows, Linux X11)."""
    return (sys.platform in ("darwin", "win32")
            or (sys.platform.startswith("linux") and bool(os.environ.get("DISPLAY"))))


def native_is_ahead(front_handle, back_handle):
    """Whether ``front_handle`` is ordered ahead of ``back_handle`` in native OS window order,
    or None when handles are missing or native window order cannot be observed."""
    if front_handle is None or back_handle is None:
        return None
    ordered = native_ordered_handles()
    if front_handle not in ordered or back_handle not in ordered:
        return None
    return ordered.index(front_handle) < ordered.index(back_handle)


def native_order_ok(front_handle, back_handle):
    """True when native order puts ``front_handle`` ahead of ``back_handle``.
    On supported backends (macOS, Windows, X11), ``native_is_ahead`` returning None is a FAILURE.
    Only where the display server cannot expose stacking is an explicit skip recorded."""
    if not native_stacking_supported():
        state.setdefault(
            "native_stacking_skipped",
            f"display server does not expose native stacking ({sys.platform}, DISPLAY={os.environ.get('DISPLAY')!r})",
        )
        return True
    return native_is_ahead(front_handle, back_handle) is True


def record_native_handle(role):
    known = state.setdefault("native_handles", {})
    seen = set(known.values())
    fresh = [h for h in native_ordered_handles() if h not in seen]
    if len(fresh) == 1:
        known[role] = fresh[0]
    elif fresh and role == "main":
        known[role] = fresh[0]
    return known.get(role)


def win32_show(hwnd, cmd):
    ctypes.windll.user32.ShowWindow(ctypes.c_void_p(hwnd), cmd)


def win32_is_zoomed(hwnd):
    return bool(ctypes.windll.user32.IsZoomed(ctypes.c_void_p(hwnd)))


def win32_is_iconic(hwnd):
    return bool(ctypes.windll.user32.IsIconic(ctypes.c_void_p(hwnd)))


class _XWindowAttributes(ctypes.Structure):
    _fields_ = [
        ("x", ctypes.c_int), ("y", ctypes.c_int), ("width", ctypes.c_int), ("height", ctypes.c_int),
        ("border_width", ctypes.c_int), ("depth", ctypes.c_int), ("visual", ctypes.c_void_p),
        ("root", ctypes.c_ulong), ("c_class", ctypes.c_int), ("bit_gravity", ctypes.c_int),
        ("win_gravity", ctypes.c_int), ("backing_store", ctypes.c_int), ("backing_planes", ctypes.c_ulong),
        ("backing_pixel", ctypes.c_ulong), ("save_under", ctypes.c_int), ("colormap", ctypes.c_ulong),
        ("map_installed", ctypes.c_int), ("map_state", ctypes.c_int), ("all_event_masks", ctypes.c_long),
        ("your_event_mask", ctypes.c_long), ("do_not_propagate_mask", ctypes.c_long),
        ("override_redirect", ctypes.c_int), ("screen", ctypes.c_void_p),
    ]


class _XClientMessageEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p), ("window", ctypes.c_ulong), ("message_type", ctypes.c_ulong),
        ("format", ctypes.c_int), ("l", ctypes.c_long * 5),
    ]


class _XMapRequestEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p), ("parent", ctypes.c_ulong), ("window", ctypes.c_ulong),
    ]


class _XEventBuf(ctypes.Union):
    _fields_ = [("type", ctypes.c_int), ("xclient", _XClientMessageEvent),
                ("xmaprequest", _XMapRequestEvent), ("pad", ctypes.c_long * 24)]


_X11_HANDLE = [None]
_MINI_WM = [None]


def _x11():
    if _X11_HANDLE[0] is None:
        lib = ctypes.cdll.LoadLibrary(ctypes.util.find_library("X11") or "libX11.so.6")
        lib.XOpenDisplay.restype = ctypes.c_void_p
        lib.XOpenDisplay.argtypes = [ctypes.c_char_p]
        lib.XDefaultRootWindow.restype = ctypes.c_ulong
        lib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        lib.XDefaultScreen.restype = ctypes.c_int
        lib.XDefaultScreen.argtypes = [ctypes.c_void_p]
        lib.XInternAtom.restype = ctypes.c_ulong
        lib.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        lib.XGetWindowAttributes.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(_XWindowAttributes)]
        lib.XGetWindowProperty.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_long, ctypes.c_long,
            ctypes.c_int, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_void_p),
        ]
        lib.XChangeProperty.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong,
            ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_int,
        ]
        lib.XSendEvent.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_long, ctypes.c_void_p]
        lib.XSelectInput.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_long]
        lib.XPending.restype = ctypes.c_int
        lib.XPending.argtypes = [ctypes.c_void_p]
        lib.XNextEvent.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        lib.XMapWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        lib.XUnmapWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        lib.XRaiseWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        lib.XSetInputFocus.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        lib.XIconifyWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int]
        lib.XFlush.argtypes = [ctypes.c_void_p]
        lib.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.XFree.argtypes = [ctypes.c_void_p]
        lib.XCloseDisplay.argtypes = [ctypes.c_void_p]
        _X11_HANDLE[0] = lib
    return _X11_HANDLE[0]


def x11_has_ewmh_wm():
    x11 = _x11()
    dpy = x11.XOpenDisplay(None)
    if not dpy:
        return False
    try:
        root = x11.XDefaultRootWindow(dpy)
        atom = x11.XInternAtom(dpy, b"_NET_SUPPORTING_WM_CHECK", 0)
        t, fmt, n, rem = ctypes.c_ulong(), ctypes.c_int(), ctypes.c_ulong(), ctypes.c_ulong()
        data = ctypes.c_void_p()
        if x11.XGetWindowProperty(dpy, root, atom, 0, 1, 0, 33, ctypes.byref(t), ctypes.byref(fmt),
                                  ctypes.byref(n), ctypes.byref(rem), ctypes.byref(data)) == 0 and data:
            try:
                return n.value >= 1
            finally:
                x11.XFree(data)
        return False
    finally:
        x11.XCloseDisplay(dpy)


def x11_window_info(wid):
    x11 = _x11()
    dpy = x11.XOpenDisplay(None)
    try:
        attr = _XWindowAttributes()
        x11.XGetWindowAttributes(dpy, wid, ctypes.byref(attr))
        a_wm = x11.XInternAtom(dpy, b"WM_STATE", 0)
        t, fmt, n, rem = ctypes.c_ulong(), ctypes.c_int(), ctypes.c_ulong(), ctypes.c_ulong()
        data = ctypes.c_void_p()
        wm_st = None
        if x11.XGetWindowProperty(dpy, wid, a_wm, 0, 2, 0, a_wm, ctypes.byref(t), ctypes.byref(fmt),
                                  ctypes.byref(n), ctypes.byref(rem), ctypes.byref(data)) == 0 and data:
            try:
                if n.value >= 1:
                    wm_st = int(ctypes.cast(data, ctypes.POINTER(ctypes.c_uint32))[0])
            finally:
                x11.XFree(data)
        return {"map_state": attr.map_state, "wm_state": wm_st}
    finally:
        x11.XCloseDisplay(dpy)


def x11_net_wm_state_names(wid):
    x11 = _x11()
    dpy = x11.XOpenDisplay(None)
    try:
        a_state = x11.XInternAtom(dpy, b"_NET_WM_STATE", 0)
        wanted = {
            x11.XInternAtom(dpy, b"_NET_WM_STATE_MAXIMIZED_HORZ", 0): "MAX_HORZ",
            x11.XInternAtom(dpy, b"_NET_WM_STATE_MAXIMIZED_VERT", 0): "MAX_VERT",
            x11.XInternAtom(dpy, b"_NET_WM_STATE_FULLSCREEN", 0): "FULLSCREEN",
        }
        t, fmt, n, rem = ctypes.c_ulong(), ctypes.c_int(), ctypes.c_ulong(), ctypes.c_ulong()
        data = ctypes.c_void_p()
        names = set()
        if x11.XGetWindowProperty(dpy, wid, a_state, 0, 64, 0, 4, ctypes.byref(t), ctypes.byref(fmt),
                                  ctypes.byref(n), ctypes.byref(rem), ctypes.byref(data)) == 0 and data:
            try:
                ptr = ctypes.cast(data, ctypes.POINTER(ctypes.c_ulong))
                for i in range(n.value):
                    if int(ptr[i]) in wanted:
                        names.add(wanted[int(ptr[i])])
            finally:
                x11.XFree(data)
        return names
    finally:
        x11.XCloseDisplay(dpy)


def x11_set_maximized(wid, enable):
    x11 = _x11()
    dpy = x11.XOpenDisplay(None)
    try:
        root = x11.XDefaultRootWindow(dpy)
        ev = _XClientMessageEvent(
            type=33, send_event=1, window=wid,
            message_type=x11.XInternAtom(dpy, b"_NET_WM_STATE", 0), format=32,
        )
        ev.l[0] = 1 if enable else 0
        ev.l[1] = x11.XInternAtom(dpy, b"_NET_WM_STATE_MAXIMIZED_HORZ", 0)
        ev.l[2] = x11.XInternAtom(dpy, b"_NET_WM_STATE_MAXIMIZED_VERT", 0)
        x11.XSendEvent(dpy, root, 0, (1 << 20) | (1 << 19), ctypes.byref(ev))
        x11.XFlush(dpy)
    finally:
        x11.XCloseDisplay(dpy)


def x11_iconify(wid):
    x11 = _x11()
    dpy = x11.XOpenDisplay(None)
    try:
        x11.XIconifyWindow(dpy, wid, x11.XDefaultScreen(dpy))
        x11.XFlush(dpy)
    finally:
        x11.XCloseDisplay(dpy)


class _MiniEwmhWm:
    """Minimal ICCCM/EWMH responder activated ONLY under bare Xvfb when no real X11 WM owns _NET_SUPPORTING_WM_CHECK.

    Fixture limits (review ag1-0317, constructed):
    * It needs bare Xvfb with a responsive display. A window manager without the EWMH marker may already own root
      redirection; then ``XSync`` can deliver ``BadAccess`` to Xlib's default handler, which exits the fixture before
      the mask check, and a stalled Xlib leaves the worker running: ``stop()`` joins it for one second only, so cleanup
      after a timeout is best effort.
    * An exception the worker raises while handling an event after ``_ready`` is set ends it silently (``_run``'s
      handler records only start errors): an early one shows as a generic phase timeout, and a late one can leave a
      passing receipt, because the runner never sees its traceback.
    """

    def __init__(self):
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._settled = threading.Event()
        self._start_error = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self, timeout=5.0):
        self._thread.start()
        if not self._settled.wait(timeout=timeout):
            self.stop()
            raise TimeoutError("mini EWMH WM did not finish XSelectInput/XSync within %.1f s" % timeout)
        if self._start_error is not None:
            self.stop()
            raise RuntimeError("mini EWMH WM failed to start: %s" % self._start_error) from self._start_error
        if not self._ready.is_set():
            self.stop()
            raise RuntimeError("mini EWMH WM exited before completing XSelectInput/XSync")

    def stop(self):
        self._stop.set()
        self._thread.join(timeout=1.0)

    def _run(self):
        x11 = None
        dpy = None
        try:
            x11 = _x11()
            dpy = x11.XOpenDisplay(None)
            if not dpy:
                self._start_error = RuntimeError("XOpenDisplay(None) returned NULL")
                return
            root = x11.XDefaultRootWindow(dpy)
            a_state = x11.XInternAtom(dpy, b"_NET_WM_STATE", 0)
            a_active = x11.XInternAtom(dpy, b"_NET_ACTIVE_WINDOW", 0)
            a_change = x11.XInternAtom(dpy, b"WM_CHANGE_STATE", 0)
            a_wm = x11.XInternAtom(dpy, b"WM_STATE", 0)
            mask = (1 << 19) | (1 << 20)
            x11.XSelectInput(dpy, root, mask)
            x11.XSync(dpy, 0)
            attr = _XWindowAttributes()
            if not x11.XGetWindowAttributes(dpy, root, ctypes.byref(attr)) or (attr.your_event_mask & mask) != mask:
                self._start_error = RuntimeError(
                    "XSelectInput root subscription failed (your_event_mask=0x%x)" % attr.your_event_mask
                )
                return
            self._ready.set()
            self._settled.set()
            ev = _XEventBuf()
            while not self._stop.is_set():
                if x11.XPending(dpy) == 0:
                    time.sleep(0.01)
                    continue
                x11.XNextEvent(dpy, ctypes.byref(ev))
                if ev.type == 20:  # MapRequest
                    wid = ev.xmaprequest.window
                    arr = (ctypes.c_uint32 * 2)(1, 0)
                    x11.XChangeProperty(dpy, wid, a_wm, a_wm, 32, 0, arr, 2)
                    x11.XMapWindow(dpy, wid)
                    x11.XFlush(dpy)
                elif ev.type == 33:  # ClientMessage
                    msg = ev.xclient
                    wid = msg.window
                    if msg.message_type == a_state:
                        t, fmt, n, rem = ctypes.c_ulong(), ctypes.c_int(), ctypes.c_ulong(), ctypes.c_ulong()
                        data = ctypes.c_void_p()
                        atoms = []
                        if x11.XGetWindowProperty(dpy, wid, a_state, 0, 64, 0, 4, ctypes.byref(t),
                                                  ctypes.byref(fmt), ctypes.byref(n), ctypes.byref(rem),
                                                  ctypes.byref(data)) == 0 and data:
                            try:
                                ptr = ctypes.cast(data, ctypes.POINTER(ctypes.c_ulong))
                                atoms = [int(ptr[i]) for i in range(n.value)]
                            finally:
                                x11.XFree(data)
                        action = msg.l[0]
                        for a in (msg.l[1], msg.l[2]):
                            if not a:
                                continue
                            if action == 1 and a not in atoms:
                                atoms.append(int(a))
                            elif action == 0 and a in atoms:
                                atoms.remove(int(a))
                            elif action == 2:
                                atoms.remove(int(a)) if a in atoms else atoms.append(int(a))
                        arr = (ctypes.c_ulong * len(atoms))(*atoms)
                        x11.XChangeProperty(dpy, wid, a_state, 4, 32, 0, arr, len(atoms))
                        x11.XFlush(dpy)
                    elif msg.message_type == a_change and msg.l[0] == 3:
                        arr = (ctypes.c_uint32 * 2)(3, 0)
                        x11.XChangeProperty(dpy, wid, a_wm, a_wm, 32, 0, arr, 2)
                        x11.XUnmapWindow(dpy, wid)
                        x11.XFlush(dpy)
                    elif msg.message_type == a_active:
                        arr = (ctypes.c_uint32 * 2)(1, 0)
                        x11.XChangeProperty(dpy, wid, a_wm, a_wm, 32, 0, arr, 2)
                        x11.XMapWindow(dpy, wid)
                        x11.XRaiseWindow(dpy, wid)
                        x11.XSetInputFocus(dpy, wid, 1, 0)
                        x11.XFlush(dpy)
        except Exception as exc:
            if not self._ready.is_set():
                self._start_error = exc
        finally:
            self._settled.set()
            if dpy:
                x11.XCloseDisplay(dpy)


def stop_mini_wm():
    if _MINI_WM[0] is not None:
        _MINI_WM[0].stop()
        _MINI_WM[0] = None


def flows_button_point():
    return top_bar_point("flows")


TEXT_MARGINS = 1.5   # UI units beside a header label: its icon and Blender's text margins (interface_widgets.cc).


BLANK = 0.015   # Share of a window's pixels away from its main colour: 0.0 blank, ~0.04 Media Studio, ~0.16 a flow.


def pixels(path):
    """A capture's pixels as an (height, width, 3) array of 0-255 integers, bottom row first."""
    import numpy
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        width, height = image.size
        values = numpy.empty(width * height * 4, dtype=numpy.float32)
        image.pixels.foreach_get(values)
    finally:
        bpy.data.images.remove(image)
    return (values.reshape(height, width, 4)[..., :3] * 255).round().astype(numpy.int32)


def content_share(path):
    """How much of a captured window is drawn: the share of pixels clearly away from its most common colour."""
    import numpy
    flat = pixels(path).reshape(-1, 3)
    keys = flat[:, 0] * 65536 + flat[:, 1] * 256 + flat[:, 2]
    values, counts = numpy.unique(keys, return_counts=True)
    main = values[counts.argmax()]
    return float((numpy.abs(flat - numpy.array([main // 65536, main // 256 % 256, main % 256])).sum(axis=1) > 24).mean())


def drawn(name, path):
    """Record and return whether a window's capture shows content (a blank window is one colour)."""
    share = content_share(path)
    state.setdefault("content_share", {})[name] = round(share, 4)
    return share > BLANK


def no_stock_header(name, path):
    """Whether a Media Studio window's top band is the Studio's own canvas colour, not Blender's grey editor header
    (calibrated: header (47, 47, 47), canvas (11, 6, 18), 106 apart)."""
    import numpy
    px = pixels(path)   # Bottom row first: the window's top is the last rows.
    height, width, _ = px.shape

    def main(block):
        flat = block.reshape(-1, 3)
        keys = flat[:, 0] * 65536 + flat[:, 1] * 256 + flat[:, 2]
        values, counts = numpy.unique(keys, return_counts=True)
        value = int(values[counts.argmax()])
        return numpy.array([value // 65536, value // 256 % 256, value % 256])
    band = main(px[height - max(4, int(6 * prefs.system.ui_scale)):, int(width * .3):int(width * .95)])
    canvas = main(px[int(height * .4):int(height * .7), int(width * .4):int(width * .9)])
    state.setdefault("studio_top_band", {})[name] = {"top": band.tolist(), "canvas": canvas.tolist()}
    return int(numpy.abs(band - canvas).sum()) <= 24


def changed_share(before, after, box):
    """The share of pixels inside ``box`` (x0, y0, x1, y1, window pixels, y up) that differ between two captures."""
    import numpy
    a, b = pixels(before), pixels(after)
    x0, y0, x1, y1 = (int(v) for v in box)
    a, b = a[max(0, y0):y1, max(0, x0):x1], b[max(0, y0):y1, max(0, x0):x1]
    return float((numpy.abs(a - b).sum(axis=2) > 24).mean()) if a.size else 0.0


def redraw_top_bar():
    """Lay out and draw the top bar now, in the language set on an earlier tick."""
    from angelo_agent import chat_toggle
    chat_toggle.redraw_top_bars()
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)


def clipped_top_bar_labels(expected=("chat", "studio", "flows", "mode")):
    """Top-bar buttons whose label, as drawn now, would not fit the width top_bar_fit gave them, or that were drawn
    without one; [] when every label fits. The label's width is measured here at Blender's widget font."""
    import blf
    from angelo_agent import top_bar_fit
    fitted = top_bar_fit.widths.get(window().session_uid, {})
    blf.size(0, prefs.ui_styles[0].widget.points * prefs.system.ui_scale)
    clipped = [name for name in expected if name not in fitted]
    for name, (label, units, unit) in fitted.items():
        if not label:   # Icon only: one unit drawn in its row (top_bar_fit.ICON_ROW_UNITS); no label to fit.
            if units < top_bar_fit.ICON_UNITS:
                clipped.append(name)
        elif blf.dimensions(0, label)[0] + TEXT_MARGINS * unit > units * unit:
            clipped.append(name)
    return clipped


def graph_framed(area):
    import qa_flow_view
    from angelo_agent import chat_view, flow_window
    return qa_flow_view.graph_framed(area, prefs.system.ui_scale, state.setdefault("flow_graph", {}),
                                     flow_window.bar_height(chat_view.ui_scale()))


def main_colour(block):
    import numpy
    flat = block.reshape(-1, 3)
    keys = flat[:, 0] * 65536 + flat[:, 1] * 256 + flat[:, 2]
    values, counts = numpy.unique(keys, return_counts=True)
    value = int(values[counts.argmax()])
    return numpy.array([value // 65536, value // 256 % 256, value % 256])


def flow_window_checks(target, path):
    """What a person sees in a template's flow window, read from its capture and from what was drawn: Angelo's bar
    (its colour across the top, its title and buttons), no stock sidebar, no red before any action, and every node
    text field whole."""
    import numpy
    from angelo_agent import card_kit, flow_text_field, flow_window
    from angelo_agent.ui_text import iface_
    area = target.screen.areas[0]
    tree = area.spaces.active.node_tree
    px = pixels(path)
    height, width, _ = px.shape
    scale = prefs.system.ui_scale
    bar = main_colour(px[height - int(10 * scale):, int(width * .3):int(width * .6)])
    expected = numpy.array([round(c * 255) for c in card_kit.CARD[:3]])
    right = main_colour(px[int(height * .3):int(height * .7), int(width * .9):int(width * .99)])
    left = main_colour(px[int(height * .3):int(height * .7), int(width * .005):int(width * .03)])
    bounds = state.get("flow_graph", {}).get("bounds") or [0, 0, width, height]
    x0, y0, x1, y1 = (max(0, int(v)) for v in bounds)
    nodes = px[y0:y1, x0:x1]
    r, g, b = nodes[..., 0], nodes[..., 1], nodes[..., 2]
    # Calibrated on the 1.0.5 capture with "Can't run" (about 800 such pixels): an error red has blue near its green;
    # an orange socket or link (blue far under green) is not one.
    red = int(((r >= 160) & (g <= 110) & (b >= 70) & (abs(g - b) <= 25)).sum())
    drawn_bar = flow_window._bars.get(area.session_uid, {}).get("drawn") or {}
    fields = {key: lines for key, lines in flow_text_field.drawn.items() if key[0] == tree.name}
    whole = all("".join(lines).replace(" ", "") == getattr(tree.nodes[key[1]], key[2]).replace(" ", "").replace("\n", "")
                for key, lines in fields.items())
    state["flow_window"] = {"bar": bar.tolist(), "expected_bar": expected.tolist(), "right": right.tolist(),
                            "left": left.tolist(), "red": red, "bar_drawn": drawn_bar,
                            "fields": {"/".join(k[1:]): v for k, v in fields.items()}}
    checks["the_flow_window_shows_angelos_bar_not_the_stock_header"] = (
        int(numpy.abs(bar - expected).sum()) <= 24 and drawn_bar.get("labels") == [iface_(flow_window.ADD),
                                                                                    iface_(flow_window.RUN)]
        and drawn_bar.get("title") == tree.name)
    checks["the_flow_window_has_no_stock_sidebar"] = int(numpy.abs(right - left).sum()) <= 24
    checks["a_fresh_template_shows_no_red"] = red < 40
    checks["every_node_text_field_is_drawn_whole"] = bool(fields) and whole
    checks["a_long_prompt_wraps_instead_of_being_cut"] = any(len(lines) > 1 for lines in fields.values())


def click_welcome(action, value=None):
    from angelo_agent import intro
    area = next(a for a in window().screen.areas if a.session_uid == intro._open["area"])
    region = next(r for r in area.regions if r.type == 'WINDOW')
    rect = next(r for r, a, v in intro._open["plan"]["hits"] if a == action and (value is None or v == value))
    press(*qa_hit.point(qa_hit.PIXELS, region, rect))


def welcome_fits():
    from angelo_agent import intro
    plan = intro._open.get("plan")
    area = next((a for a in window().screen.areas if a.session_uid == intro._open.get("area")), None)
    region = next((r for r in area.regions if r.type == 'WINDOW'), None) if area else None
    if not plan or not region:
        return None
    most = (plan.get("scroll") or {}).get("most", 0)   # The welcome's own scroll (welcome_screen.layout).
    return {"height": round(plan["height"]), "view": region.height, "scale": round(plan["scale"], 3),
            # Reachable: on screen or scrolled to (focus_hits: every control, Tab and the wheel bring it in).
            "card": any((action, value) == ("slide_try", "studio")
                        for _, action, value in plan.get("focus_hits", plan["hits"])),
            "fits": plan["height"] <= region.height - 32 * prefs.system.ui_scale or most > 0,
            "max_scroll": round(most), "compact": plan.get("compact")}


def finish(error=None):
    stop_mini_wm()
    if error:
        state["error"] = "".join(traceback.format_exception(error)).replace("Traceback (most recent", "Trace (most recent")
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_STUDIO_DISCOVERABILITY", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def wait(phase, condition, limit=20):
    since = state.setdefault("since", {}).setdefault(phase, time.monotonic())
    if condition():
        return True
    if time.monotonic() - since > limit:
        raise AssertionError("Timed out in " + phase)
    return False


def tick():
    from angelo_agent import director, intro, studio_toggle
    phase = state["phase"]
    try:
        assert time.monotonic() - started < 240, "Suite timed out"
        if phase == "boot":
            if not state.get("recording"):
                record_top_bar()
                watch_toggles()
                state["recording"] = True
            if not ("top_bar" in state and settled() and director.is_director(window())
                    and any(a == "attach" for _, a, _ in chat_view_state().get("hits", []))):
                return .3
            record_native_handle("main")
            window_rna = bpy.types.Window.bl_rna
            raise_fn = window_rna.functions.get("angelo_raise")
            active_prop = window_rna.properties.get("angelo_is_active")
            checks["window_rna_exposes_angelo_raise_and_wm_active_property"] = bool(
                raise_fn is not None and "raised" in raise_fn.parameters
                and raise_fn.parameters["raised"].type == 'BOOLEAN'
                and active_prop is not None and active_prop.type == 'BOOLEAN' and active_prop.is_readonly
                and active_prop.description == "Whether this window is currently active in Angelo's window manager")
            state["layout"] = layout_signature()
            # No account is connected here: the chat bar is still Angelo's navigation (1.0.5). Its + opens the menu.
            press(*chat_point("attach"))
            state["phase"] = "plus"
            return .5
        if phase == "plus":
            if not wait(phase, lambda: (chat_view_state().get("popover") or {}).get("kind") == "add"
                        and (chat_view_state().get("popover") or {}).get("rows")):
                return .2
            rows = chat_view_state()["popover"]["rows"]
            top = [r["value"] for r in rows if r["kind"] in {"row", "group"} and not r.get("depth")]
            # Offered, in this order, among the other features the menu lists between them (Photo to 3D, the Library,
            # the Video and Render groups): the menu's order is chat_destinations.TOP_LEVEL's.
            wanted = ["attach", "media_studio", "flows", "workflows", "base_mesh"]
            checks["before_a_connection_plus_offers_studio_flows_workflows_and_base_meshes"] = [
                value for value in top if value in wanted] == wanted
            capture("studio-0-plus-before-a-connection.png")
            w = window()
            x, y = int(chat_point("attach")[0]), int(chat_point("attach")[1]) + 60
            for kind, text in (('ESC', None), ('A', "a")):   # Close the menu, then type into the waiting field.
                # Blender takes a typed character only on a press; a release (or ESC) carries none.
                w.event_simulate(type=kind, value='PRESS', x=x, y=y, **({"unicode": text} if text else {}))
                w.event_simulate(type=kind, value='RELEASE', x=x, y=y)
            state["phase"] = "typed"
            return .4
        if phase == "typed":
            from angelo_agent import console
            area = next(a for a in window().screen.areas if console.is_chat(a))
            checks["the_field_waits_for_a_connection"] = (chat_view_state().get("composer_hidden") is True
                                                         and area.spaces.active.history[-1].body == "")
            capture("studio-1-director-top-bar.png")
            checks["the_angelo_menu_offers_media_studio"] = studio_toggle.menu_item in getattr(
                bpy.types.TOPBAR_MT_blender.draw, "_draw_funcs", [])
            press_at(studio_button_point)
            state["phase"] = "opened"
            return .5
        if phase == "opened":
            if not wait(phase, lambda: studio_window() is not None):
                return .2
            studio = studio_window()
            checks["a_click_on_studio_opens_media_studio_in_its_own_window"] = (
                studio is not None and studio != window() and studio_toggle.is_studio(studio.screen.areas[0]))
            checks["directors_layout_is_unchanged"] = layout_signature() == state["layout"]
            from angelo_agent import director, ui   # What it was instead, and whether a layout change was under way.
            state["layout_at_open"] = {"layout": layout_signature(), "workspace": window().workspace.name,
                                       "layout_timer": ui._layout_timer is not None,
                                       "director_timer": director._timer is not None}
            state["phase"] = "opened_look"
            return .6
        if phase == "opened_look":
            # A new window captured before it has presented reads back flat (Metal), though it draws on screen: looked
            # at as the welcome's window is, after 0.6 s and again for up to 3 s more until it shows content (d-final
            # on d8e801755eb captured it at once and read 0.0).
            studio = studio_window()
            seen = state.setdefault("since", {}).setdefault("top_bar_window", time.monotonic())
            path = capture("studio-2-media-studio-window.png", studio)
            if not drawn("top_bar", path) and time.monotonic() - seen < 3.0:
                return .3
            checks["media_studio_from_the_top_bar_draws_its_content"] = drawn("top_bar", path)
            checks["media_studio_from_the_top_bar_has_no_stock_header"] = no_stock_header("top_bar", path)
            capture("studio-3-director-button-pressed.png")
            record_native_handle("studio")
            # Q4-3: open a live Expand prompt draft in Studio, focus main, then use the real registered
            # + ▸ Create ▸ Media Studio entry from docked Chat and from popped-out Chat; Studio must
            # raise in place with WM activation, native OS window order, same window/area identity,
            # same bounds, and draft kept.
            from angelo_agent import studio as studio_mod
            area = studio.screen.areas[0]
            with bpy.context.temp_override(window=studio, area=area):
                bpy.ops.angelo.studio_prompt('INVOKE_DEFAULT', area_pointer=str(area.session_uid),
                                             prompt="applied base prompt")
            studio_mod.view(area)["expanded_prompt"] = "unapplied expand draft"
            area.tag_redraw()
            state["studio_before_raise"] = {
                "window": studio.as_pointer(), "area": area.as_pointer(),
                "bounds": window_bounds(studio), "draft": "unapplied expand draft",
            }
            window().angelo_raise()
            state["phase"] = "docked_focus"
            return .3
        if phase == "docked_focus":
            handles = state.get("native_handles", {})
            # On Windows, Studio is an owned popup and always stacks above its owner main window; verify activation
            # in the docked case and stacking against the sibling popped-out Chat window in popped_focus/popped_raised.
            if not wait(phase, lambda: studio_window() is not None and window().angelo_is_active
                        and not studio_window().angelo_is_active
                        and (sys.platform == "win32" or native_order_ok(handles.get("main"), handles.get("studio")))
                        and any(a == "attach" for _, a, _ in chat_view_state(window()).get("hits", []))):
                return .2
            state["native_order_before_docked_raise"] = native_is_ahead(handles.get("main"), handles.get("studio"))
            press(*chat_point("attach", window()), target=window())
            state["phase"] = "docked_plus_open"
            return .4
        if phase == "docked_plus_open":
            import qa_plus_menu
            if not wait(phase, lambda: qa_plus_menu.at_top(chat_view_state(window()))
                        and plus_media_studio_point(window()) is not None):
                return .2
            press(*plus_media_studio_point(window()), target=window())
            state["phase"] = "docked_raised"
            return .4
        if phase == "docked_raised":
            from angelo_agent import console, studio as studio_mod
            handles = state.get("native_handles", {})
            if not wait(phase, lambda: studio_window() is not None and studio_window().angelo_is_active
                        and not window().angelo_is_active
                        and native_order_ok(handles.get("studio"), handles.get("main"))):
                return .2
            studio = studio_window()
            area = studio.screen.areas[0]
            view_state = studio_mod.view(area)
            before = state["studio_before_raise"]
            studio_ahead = native_is_ahead(handles.get("studio"), handles.get("main"))
            docked_order_ok = (
                True if not native_stacking_supported()
                else (studio_ahead is True if sys.platform == "win32"
                      else (studio_ahead is True and state.get("native_order_before_docked_raise") is True))
            )
            state["studio_raise_docked"] = {
                "window": studio.as_pointer(), "area": area.as_pointer(), "bounds": window_bounds(studio),
                "studio_active": studio.angelo_is_active, "main_active": window().angelo_is_active,
                "native_main_ahead_before": state.get("native_order_before_docked_raise"),
                "native_studio_ahead_after": studio_ahead,
                "prompt_dialog": bool(view_state.get("prompt_dialog")),
                "expanded_prompt": view_state.get("expanded_prompt"),
            }
            checks["plus_media_studio_from_docked_chat_raises_in_place_with_focus_bounds_and_draft"] = (
                studio.angelo_is_active and not window().angelo_is_active
                and docked_order_ok
                and studio.as_pointer() == before["window"] and area.as_pointer() == before["area"]
                and window_bounds(studio) == before["bounds"]
                and bool(view_state.get("prompt_dialog")) and view_state.get("expanded_prompt") == before["draft"])
            chat_area = next(a for a in window().screen.areas if console.is_chat(a))
            chat_region = next(r for r in chat_area.regions if r.type == 'WINDOW')
            with bpy.context.temp_override(window=window(), area=chat_area, region=chat_region):
                bpy.ops.angelo.pop_out()
            state["phase"] = "popped_chat_ready"
            return .4
        if phase == "popped_chat_ready":
            if not wait(phase, lambda: popped_chat_window() is not None):
                return .2
            popped = popped_chat_window()
            with bpy.context.temp_override(window=popped):
                bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=1)
            record_native_handle("popped")
            if not popped.angelo_is_active:
                popped.angelo_raise()
            state["phase"] = "popped_focus"
            return .3
        if phase == "popped_focus":
            popped = popped_chat_window()
            handles = state.get("native_handles", {})
            if not wait(phase, lambda: popped is not None and studio_window() is not None
                        and popped.angelo_is_active and not studio_window().angelo_is_active
                        and native_order_ok(handles.get("popped"), handles.get("studio"))
                        and any(a == "attach" for _, a, _ in chat_view_state(popped).get("hits", []))):
                return .2
            state["native_order_before_popped_raise"] = native_is_ahead(handles.get("popped"), handles.get("studio"))
            press(*chat_point("attach", popped), target=popped)
            state["phase"] = "popped_plus_open"
            return .4
        if phase == "popped_plus_open":
            import qa_plus_menu
            popped = popped_chat_window()
            if not wait(phase, lambda: popped is not None and qa_plus_menu.at_top(chat_view_state(popped))
                        and plus_media_studio_point(popped) is not None):
                return .2
            press(*plus_media_studio_point(popped), target=popped)
            state["phase"] = "popped_raised"
            return .4
        if phase == "popped_raised":
            from angelo_agent import console, studio as studio_mod
            popped = popped_chat_window()
            handles = state.get("native_handles", {})
            if not wait(phase, lambda: studio_window() is not None and popped is not None
                        and studio_window().angelo_is_active and not popped.angelo_is_active
                        and native_order_ok(handles.get("studio"), handles.get("popped"))):
                return .2
            studio = studio_window()
            area = studio.screen.areas[0]
            view_state = studio_mod.view(area)
            before = state["studio_before_raise"]
            studio_ahead = native_is_ahead(handles.get("studio"), handles.get("popped"))
            popped_order_ok = (
                True if not native_stacking_supported()
                else (studio_ahead is True and state.get("native_order_before_popped_raise") is True)
            )
            state["studio_raise_popped"] = {
                "window": studio.as_pointer(), "area": area.as_pointer(), "bounds": window_bounds(studio),
                "popped_bounds": window_bounds(popped),
                "studio_active": studio.angelo_is_active, "popped_active": popped.angelo_is_active,
                "native_popped_ahead_before": state.get("native_order_before_popped_raise"),
                "native_studio_ahead_after": studio_ahead,
                "prompt_dialog": bool(view_state.get("prompt_dialog")),
                "expanded_prompt": view_state.get("expanded_prompt"),
            }
            checks["plus_media_studio_from_popped_chat_raises_in_place_with_focus_bounds_and_draft"] = (
                studio.angelo_is_active and not popped.angelo_is_active
                and popped_order_ok
                and studio.as_pointer() == before["window"] and area.as_pointer() == before["area"]
                and window_bounds(studio) == before["bounds"]
                and bool(view_state.get("prompt_dialog")) and view_state.get("expanded_prompt") == before["draft"])
            chat_area = next(a for a in popped.screen.areas if console.is_chat(a))
            chat_region = next(r for r in chat_area.regions if r.type == 'WINDOW')
            with bpy.context.temp_override(window=popped, area=chat_area, region=chat_region):
                bpy.ops.angelo.return_dock()
            state["phase"] = "popped_returned"
            return .4
        if phase == "popped_returned":
            from angelo_agent import console, studio as studio_mod
            if not wait(phase, lambda: popped_chat_window() is None and len(windows()) == 2
                        and any(console.is_chat(a) for a in window().screen.areas)):
                return .2
            state.get("native_handles", {}).pop("popped", None)
            # MUST 1 (GUI): leave Image Studio's model picker open with Expand draft + pending Enhance,
            # focus docked Chat, and choose + ▸ Create ▸ Video. Studio must raise in place, switch to
            # Video, dismiss the Image popover and clear its hit targets, preserve Expand/Enhance, and
            # never let a click at the old row write the Image model into Video's selection.
            studio = studio_window()
            area = studio.screen.areas[0]
            view_state = studio_mod.view(area)
            view_state["kind"] = "IMAGE"
            view_state["enhancing"] = True
            view_state["popover"] = {
                "action": "model", "kind": "IMAGE", "title": "Select model",
                "entries": [{"label": "GPT Image", "value": ("fixture_img", "gpt-image-1")}],
                "anchor": (40, 500), "scroll": 0,
            }
            with bpy.context.temp_override(window=studio, area=area):
                area.tag_redraw()
                bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
            state["video_old_popover_rect"] = view_state["popup_hits"][0][0]
            window().angelo_raise()
            state["phase"] = "video_contextual_focus"
            return .3
        if phase == "video_contextual_focus":
            handles = state.get("native_handles", {})
            if not wait(phase, lambda: window().angelo_is_active and not studio_window().angelo_is_active
                        and (sys.platform == "win32" or native_order_ok(handles.get("main"), handles.get("studio")))
                        and any(a == "attach" for _, a, _ in chat_view_state(window()).get("hits", []))):
                return .2
            press(*chat_point("attach", window()), target=window())
            state["phase"] = "video_plus_open"
            return .4
        if phase == "video_plus_open":
            import qa_plus_menu
            if not wait(phase, lambda: qa_plus_menu.at_top(chat_view_state(window()))
                        and plus_hit_point(window(), "popup_add_group", "video_tools") is not None):
                return .2
            press(*plus_hit_point(window(), "popup_add_group", "video_tools"), target=window())
            state["phase"] = "video_group_open"
            return .4
        if phase == "video_group_open":
            import qa_plus_menu
            if not wait(phase, lambda: qa_plus_menu.on_page(chat_view_state(window()), "video_tools")
                        and plus_hit_point(window(), "popup_add_open", "video") is not None):
                return .2
            press(*plus_hit_point(window(), "popup_add_open", "video"), target=window())
            state["phase"] = "video_contextual_raised"
            return .4
        if phase == "video_contextual_raised":
            from angelo_agent import studio as studio_mod
            handles = state.get("native_handles", {})
            if not wait(phase, lambda: studio_window() is not None and studio_window().angelo_is_active
                        and not window().angelo_is_active
                        and studio_mod.view(studio_window().screen.areas[0]).get("kind") == "VIDEO"
                        and native_order_ok(handles.get("studio"), handles.get("main"))):
                return .2
            studio = studio_window()
            area = studio.screen.areas[0]
            reg = next(r for r in area.regions if r.type == 'WINDOW')
            view_state = studio_mod.view(area)
            state["video_contextual_before_click"] = {
                "kind": view_state.get("kind"),
                "popover": bool(view_state.get("popover")),
                "popup_hits": len(view_state.get("popup_hits") or ()),
                "prompt_dialog": bool(view_state.get("prompt_dialog")),
                "expanded_prompt": view_state.get("expanded_prompt"),
                "enhancing": bool(view_state.get("enhancing")),
            }
            rx, ry = qa_hit.point(qa_hit.PIXELS, reg, state["video_old_popover_rect"])
            press(rx, ry, target=studio)
            state["phase"] = "video_contextual_clicked"
            return .4
        if phase == "video_contextual_clicked":
            from angelo_agent import studio as studio_mod
            studio = studio_window()
            area = studio.screen.areas[0]
            view_state = studio_mod.view(area)
            before = state["studio_before_raise"]
            pre = state["video_contextual_before_click"]
            handles = state.get("native_handles", {})
            video_model = view_state.get("models", {}).get("VIDEO")
            state["video_contextual_after_click"] = {"video_model": video_model}
            checks["contextual_video_open_dismisses_image_popover_and_preserves_expand_and_enhance"] = (
                studio.as_pointer() == before["window"] and area.as_pointer() == before["area"]
                and window_bounds(studio) == before["bounds"]
                and native_order_ok(handles.get("studio"), handles.get("main"))
                and pre["kind"] == "VIDEO" and not pre["popover"] and pre["popup_hits"] == 0
                and pre["prompt_dialog"] and pre["expanded_prompt"] == before["draft"] and pre["enhancing"]
                and video_model != ("fixture_img", "gpt-image-1"))
            view_state["enhancing"] = False
            if sys.platform == "win32":
                studio_hwnd = handles.get("studio")
                if not studio_hwnd:
                    checks["win32_raising_minimized_maximized_studio_preserves_maximized_placement"] = False
                    raise AssertionError("Missing native Studio HWND on Windows")
                win32_show(studio_hwnd, 3)   # SW_MAXIMIZE
                state["phase"] = "win32_maximized"
                return .4
            if sys.platform.startswith("linux") and os.environ.get("DISPLAY"):
                studio_xid = handles.get("studio")
                if not studio_xid:
                    checks["x11_raising_minimized_maximized_after_fullscreen_studio_restores_and_activates"] = False
                    raise AssertionError("Missing native Studio X11 window handle")
                if not x11_has_ewmh_wm():
                    wm_helper = _MiniEwmhWm()
                    wm_helper.start()
                    _MINI_WM[0] = wm_helper
                x11_set_maximized(studio_xid, True)
                state["phase"] = "x11_maximized"
                return .3
            if not window().angelo_is_active:
                window().angelo_raise()
            state["phase"] = "popped_returned_focus"
            return .3
        if phase == "x11_maximized":
            studio = studio_window()
            studio_xid = state["native_handles"]["studio"]
            if not wait(phase, lambda: {"MAX_HORZ", "MAX_VERT"} <= x11_net_wm_state_names(studio_xid)):
                return .2
            with bpy.context.temp_override(window=studio):
                bpy.ops.wm.window_fullscreen_toggle()
            state["phase"] = "x11_fullscreen_on"
            return .3
        if phase == "x11_fullscreen_on":
            studio = studio_window()
            studio_xid = state["native_handles"]["studio"]
            if not wait(phase, lambda: "FULLSCREEN" in x11_net_wm_state_names(studio_xid)):
                return .2
            with bpy.context.temp_override(window=studio):
                bpy.ops.wm.window_fullscreen_toggle()
            state["phase"] = "x11_fullscreen_off"
            return .3
        if phase == "x11_fullscreen_off":
            studio_xid = state["native_handles"]["studio"]
            if not wait(phase, lambda: "FULLSCREEN" not in x11_net_wm_state_names(studio_xid)):
                return .2
            x11_iconify(studio_xid)
            state["phase"] = "x11_minimized"
            return .3
        if phase == "x11_minimized":
            studio_xid = state["native_handles"]["studio"]
            info = x11_window_info(studio_xid)
            if not wait(phase, lambda: info["map_state"] == 0 and info["wm_state"] == 3):
                return .2
            state["x11_minimized_info"] = info
            window().angelo_raise()
            state["phase"] = "x11_chat_focus"
            return .3
        if phase == "x11_chat_focus":
            if not wait(phase, lambda: window().angelo_is_active
                        and any(a == "attach" for _, a, _ in chat_view_state(window()).get("hits", []))):
                return .2
            press(*chat_point("attach", window()), target=window())
            state["phase"] = "x11_plus_open"
            return .4
        if phase == "x11_plus_open":
            import qa_plus_menu
            if not wait(phase, lambda: qa_plus_menu.at_top(chat_view_state(window()))
                        and plus_media_studio_point(window()) is not None):
                return .2
            press(*plus_media_studio_point(window()), target=window())
            state["phase"] = "x11_restored"
            return .4
        if phase == "x11_restored":
            from angelo_agent import studio as studio_mod
            handles = state["native_handles"]
            studio_xid = handles["studio"]
            info = x11_window_info(studio_xid)
            if not wait(phase, lambda: studio_window() is not None
                        and info["map_state"] == 2 and info["wm_state"] == 1
                        and studio_window().angelo_is_active and not window().angelo_is_active
                        and native_order_ok(studio_xid, handles.get("main"))):
                return .2
            studio = studio_window()
            area = studio.screen.areas[0]
            view_state = studio_mod.view(area)
            before = state["studio_before_raise"]
            ahead = native_is_ahead(studio_xid, handles.get("main"))
            net_states = sorted(x11_net_wm_state_names(studio_xid))
            state["x11_maximize_fullscreen_minimize_raise"] = {
                "before": state.get("x11_minimized_info"),
                "after": info,
                "net_wm_states": net_states,
                "studio_active": studio.angelo_is_active,
                "main_active": window().angelo_is_active,
                "native_studio_ahead": ahead,
                "same_window": studio.as_pointer() == before["window"],
                "same_area": area.as_pointer() == before["area"],
                "draft_kept": bool(view_state.get("prompt_dialog"))
                and view_state.get("expanded_prompt") == before["draft"],
            }
            checks["x11_raising_minimized_maximized_after_fullscreen_studio_restores_and_activates"] = (
                state.get("x11_minimized_info", {}).get("map_state") == 0
                and state.get("x11_minimized_info", {}).get("wm_state") == 3
                and info["map_state"] == 2 and info["wm_state"] == 1
                and studio.angelo_is_active and not window().angelo_is_active
                and ahead is True
                and studio.as_pointer() == before["window"] and area.as_pointer() == before["area"]
                and bool(view_state.get("prompt_dialog")) and view_state.get("expanded_prompt") == before["draft"])
            x11_set_maximized(studio_xid, False)
            stop_mini_wm()
            window().angelo_raise()
            state["phase"] = "popped_returned_focus"
            return .3
        if phase == "win32_maximized":
            studio_hwnd = state["native_handles"]["studio"]
            if not wait(phase, lambda: win32_is_zoomed(studio_hwnd)):
                return .2
            win32_show(studio_hwnd, 6)   # SW_MINIMIZE
            state["phase"] = "win32_minimized"
            return .4
        if phase == "win32_minimized":
            studio_hwnd = state["native_handles"]["studio"]
            if not wait(phase, lambda: win32_is_iconic(studio_hwnd)):
                return .2
            window().angelo_raise()
            state["phase"] = "win32_chat_focus"
            return .3
        if phase == "win32_chat_focus":
            if not wait(phase, lambda: window().angelo_is_active
                        and any(a == "attach" for _, a, _ in chat_view_state(window()).get("hits", []))):
                return .2
            press(*chat_point("attach", window()), target=window())
            state["phase"] = "win32_plus_open"
            return .4
        if phase == "win32_plus_open":
            import qa_plus_menu
            if not wait(phase, lambda: qa_plus_menu.at_top(chat_view_state(window()))
                        and plus_media_studio_point(window()) is not None):
                return .2
            press(*plus_media_studio_point(window()), target=window())
            state["phase"] = "win32_restored"
            return .4
        if phase == "win32_restored":
            from angelo_agent import studio as studio_mod
            handles = state["native_handles"]
            studio_hwnd = handles["studio"]
            if not wait(phase, lambda: studio_window() is not None and not win32_is_iconic(studio_hwnd)
                        and studio_window().angelo_is_active):
                return .2
            studio = studio_window()
            area = studio.screen.areas[0]
            view_state = studio_mod.view(area)
            before = state["studio_before_raise"]
            zoomed = win32_is_zoomed(studio_hwnd)
            iconic = win32_is_iconic(studio_hwnd)
            ahead = native_is_ahead(studio_hwnd, handles.get("main"))
            state["win32_maximize_minimize_raise"] = {
                "zoomed": zoomed, "iconic": iconic, "native_studio_ahead": ahead,
                "same_window": studio.as_pointer() == before["window"],
                "same_area": area.as_pointer() == before["area"],
                "draft_kept": bool(view_state.get("prompt_dialog"))
                and view_state.get("expanded_prompt") == before["draft"],
            }
            checks["win32_raising_minimized_maximized_studio_preserves_maximized_placement"] = (
                zoomed and not iconic and ahead is True
                and studio.as_pointer() == before["window"] and area.as_pointer() == before["area"]
                and bool(view_state.get("prompt_dialog")) and view_state.get("expanded_prompt") == before["draft"])
            win32_show(studio_hwnd, 9)   # SW_RESTORE back to normal placement
            state["phase"] = "win32_unmaximized"
            return .3
        if phase == "win32_unmaximized":
            studio_hwnd = state["native_handles"]["studio"]
            if not wait(phase, lambda: not win32_is_zoomed(studio_hwnd)):
                return .2
            window().angelo_raise()
            state["phase"] = "popped_returned_focus"
            return .3
        if phase == "popped_returned_focus":
            if not wait(phase, lambda: window().angelo_is_active):
                return .2
            press_at(studio_button_point)
            state["phase"] = "closed"
            return .5
        if phase == "closed":
            import qa_input
            from angelo_agent import layout_after
            state["close_diagnosis"] = {"sent": list(qa_input.sent), "deferred": list(layout_after.deferred),
                                        "busy": layout_after.busy(), "windows": len(windows()),
                                        "studio_open": studio_window() is not None, "toggles": list(TOGGLES)}
            if not wait(phase, lambda: studio_window() is None and len(windows()) == 1):
                return .2
            checks["a_second_click_closes_it"] = studio_window() is None and len(windows()) == 1
            state["flows_before"] = str(capture("studio-4a-before-the-flows-menu.png"))
            press(*flows_button_point())   # Flows beside Studio: Angelo's Flows popup (flow_menu) under it.
            state["phase"] = "flows_menu"
            return .6
        if phase == "flows_menu":
            from angelo_agent import flow_menu

            def flows_rows():
                return [row["value"] for row in (flow_menu._open or {}).get("rows", []) if row["kind"] == "row"]
            if not wait(phase, lambda: flow_menu.is_open(window()) and flow_menu._open.get("layout") and flows_rows(),
                        limit=6):
                return .2
            after = capture("studio-4-director-flows-menu.png")
            # The popup opens under the button over the editor below it: its rows are the registry's, and the pixels
            # under it change against the capture before the click.
            area = next(a for a in window().screen.areas if a.session_uid == flow_menu._open["area"])
            region = next(r for r in area.regions if r.type == 'WINDOW')
            x, y, w_, h_ = qa_hit.rect(qa_hit.LAYOUT, region, flow_menu._open["layout"]["rect"])
            box = (x, y, x + w_, y + h_)
            state["flows_menu_changed"] = round(changed_share(state["flows_before"], after, box), 4)
            state["flows_rows"] = flows_rows()
            # Calibrated offscreen (flow_menu.paint over the chat's ground, 1.0.5): the popup's CARD panel is close to
            # the chat's colour, so its border, shadow, tile and text change 9.3% of its rectangle; nothing does without it.
            checks["the_flows_button_opens_angelos_flows_popup"] = (
                {"flows:new", "flows:template:image_to_3d", "flows:template:image_reference_3d"} <= set(flows_rows())
                and state["flows_menu_changed"] > 0.04)
            w = window()
            w.event_simulate(type='ESC', value='PRESS', x=w.width // 2, y=w.height // 2)
            w.event_simulate(type='ESC', value='RELEASE', x=w.width // 2, y=w.height // 2)
            with bpy.context.temp_override(window=window()):
                bpy.ops.angelo.flow_create(template="image_reference_3d")   # The menu's template item.
            state["phase"] = "flow_window"
            return .5
        if phase == "flow_window":
            from angelo_agent import flow_open
            if not wait(phase, lambda: flow_open.flow_window(windows()) is not None):
                return .2
            target = flow_open.flow_window(windows())
            # The template's whole graph is framed once its window and nodes are drawn (flow_open.frame_when_drawn).
            since = state.setdefault("since", {}).setdefault("flow_framed", time.monotonic())
            if not graph_framed(target.screen.areas[0]) and time.monotonic() - since < 6:
                return .2
            checks["the_flow_window_frames_the_whole_graph"] = graph_framed(target.screen.areas[0])
            tree = target.screen.areas[0].spaces.active.node_tree
            checks["director_reaches_a_flow_template_in_its_own_window"] = bool(
                tree and {"Image", "Reference", "3D model", "Place in scene"} <= {n.name for n in tree.nodes}
                and len(tree.links) == 3)
            checks["directors_layout_is_unchanged_by_the_flow"] = layout_signature() == state["layout"]
            path = capture("studio-5-flow-window.png", target)
            checks["the_flow_window_draws_its_content"] = drawn("flow", path)
            flow_window_checks(target, path)
            with bpy.context.temp_override(window=window()):
                bpy.ops.angelo.flow_create()   # New Flow: shown in the same flow window.
            checks["a_new_flow_reuses_the_flow_window"] = (flow_open.flow_window(windows()) == target
                                                          and len(windows()) == 2)
            with bpy.context.temp_override(window=target, area=target.screen.areas[0]):
                bpy.ops.wm.window_close()
            director.request_mode(window(), "MANUAL", persist=False)
            state["phase"] = "manual"
            return .5
        if phase == "manual":
            if not wait(phase, lambda: settled() and not director.is_director(window())):
                return .3
            with bpy.context.temp_override(window=window()):
                bpy.ops.angelo.toggle_studio()   # Angelo menu > Media Studio: in Manual, its tab (studio_workspaces).
            state["phase"] = "manual_opened"
            return .7
        if phase == "manual_opened":
            from angelo_agent import studio_workspaces
            checks["the_menu_item_opens_it_in_manual_mode"] = (studio_window() is not None
                                                               or studio_workspaces.active(window(), "studio"))
            capture("studio-6-manual-menu-opened.png")
            with bpy.context.temp_override(window=window()):
                bpy.ops.angelo.toggle_studio()   # Pressed: back where it came from (or the window closes).
            state["phase"] = "manual_closed"
            return .7
        if phase == "manual_closed":
            from angelo_agent import studio_workspaces
            checks["and_closes_it"] = studio_window() is None and not studio_workspaces.active(window(), "studio")
            director.request_mode(window(), "DIRECTOR", persist=False)
            state["phase"] = "welcome"
            state["languages"] = list(LANGUAGES[1:]) + [LANGUAGES[0]]
            return .5
        if phase == "welcome":
            if not wait(phase, lambda: settled() and director.is_director(window())):
                return .3
            language = state["languages"][0]
            prefs.view.language = language
            prefs.view.use_translate_interface = True
            with bpy.context.temp_override(window=window()):
                bpy.ops.angelo.intro('INVOKE_DEFAULT')
            state["phase"] = "welcome_open"
            return 1.0
        if phase == "welcome_open":
            if not wait(phase, lambda: intro.is_open() and "plan" in intro._open):
                return .2
            from angelo_agent import welcome_slides
            if intro._open["plan"].get("slide") != 1:   # The slideshow's Media Studio slide (1.0.5).
                intro.show_slide(1)
                intro._open["slide_changed"] = 0.0
                return .3
            language = state["languages"].pop(0)
            fit = welcome_fits()
            state["welcome"][language] = fit
            capture("studio-7-welcome-%s.png" % language)
            checks["the_welcome_shows_the_studio_card_and_fits_" + language] = bool(fit and fit["card"] and fit["fits"])
            from angelo_agent.ui_text import iface_
            plan = intro._open["plan"]
            box, s = plan["slides"], plan["scale"]
            within = [op for op in plan["ops"] if op[0] == "text" and box[1] <= op[3] <= box[1] + box[3]]
            title = [op[1] for op in within if op[4] == 17 * s]
            lines = [op[1] for op in within if op[4] == 13.5 * s]
            state.setdefault("studio_card", {})[language] = {"title": title, "lines": lines}
            tiles = [op[2] for op in intro._open["plan"]["ops"] if op[0] == "tile"]
            checks["every_demo_tile_title_is_whole_" + language] = bool(tiles) and not any(
                line.endswith("\u2026") for lines in tiles for line in lines)
            # Drawn in this language and whole: every line of its title and text, none cut with "…".
            checks["the_studio_card_is_translated_and_whole_" + language] = bool(
                title and lines and "".join(title).replace(" ", "") == iface_(welcome_slides.ALL_SLIDES[1][1]).replace(" ", "")
                and not any(line.endswith("\u2026") for line in title + lines))
            if state["languages"]:
                click_welcome("close")
                state["phase"] = "welcome_next"
                return .5
            click_welcome("slide_try", "studio")   # English, last: the Media Studio slide's Try it.
            state["phase"] = "welcome_studio"
            return .5
        if phase == "welcome_next":
            if not wait(phase, lambda: not intro.is_open()):
                return .2
            state["phase"] = "welcome"
            return .2
        if phase == "welcome_studio":
            if not wait(phase, lambda: not intro.is_open() and studio_window() is not None):
                return .2
            # The welcome opens the window from a timer a moment after the click: look at it once it has been on
            # screen as long as the top bar's (0.6 s), then for up to 3 s more until it shows content.
            seen = state.setdefault("since", {}).setdefault("welcome_window", time.monotonic())
            waited = time.monotonic() - seen
            if waited < .6:
                return .2
            studio = studio_window()
            area = studio.screen.areas[0]
            state["welcome_window"] = {"ui_type": area.ui_type, "regions": [(r.type, r.width, r.height)
                                                                           for r in area.regions]}
            path = capture("studio-8-from-the-welcome.png", studio)
            if not drawn("welcome", path) and waited < 3.6:
                return .3
            checks["the_welcome_card_opens_media_studio"] = studio_window() is not None and not intro.is_open()
            checks["media_studio_from_the_welcome_draws_its_content"] = drawn("welcome", path)
            checks["media_studio_from_the_welcome_has_no_stock_header"] = no_stock_header("welcome", path)
            with bpy.context.temp_override(window=window()):
                bpy.ops.angelo.toggle_studio()
            from angelo_agent import setup_card
            identifiers = [i.identifier for i in prefs.view.bl_rna.properties["language"].enum_items]
            state["label_languages"] = [setup_card.resolve(code, identifiers) for code, _ in setup_card.LANGUAGES]
            state["clipped"], state["label_units"], state["label_mode"], state["rooms"] = {}, {}, "director", {}
            state["phase"] = "labels"
            return .3
        if phase == "labels":
            # Every top-bar label fits in each of Angelo's languages (a German or Russian label is longer). A language
            # takes effect on the next event-loop pass, so it is set on one tick and measured on the next, and a
            # measurement only counts when the drawn Studio and Flows labels are that language's.
            from angelo_agent import flow_open, setup_card, top_bar_fit
            from angelo_agent.ui_text import iface_
            language = state.pop("measuring", None)
            if language:
                redraw_top_bar()
                fitted = top_bar_fit.widths.get(window().session_uid, {})
                room = top_bar_fit.rooms.get(window().session_uid, {})
                tight = room.get("level", 0) >= top_bar_fit.STUDIO_ICONS   # No room: icon-only (top_bar_fit.compact).
                state["rooms"].setdefault(state["label_mode"], {})[language] = room
                current = {"studio": "" if tight else studio_toggle.label(),
                           "flows": "" if tight else iface_(flow_open.TOP_BAR_LABEL)}
                stale = [name for name, text in current.items() if fitted.get(name, ("",))[0] != text]
                state["clipped"][language] = clipped_top_bar_labels() + [name + " (stale)" for name in stale]
                state["label_units"][language] = sum(units for _, units, _ in fitted.values())
            if state["label_languages"]:
                language = state["label_languages"].pop(0)
                if language:
                    top_bar_fit.widths.pop(window().session_uid, None)   # Re-recorded by the next draw.
                    prefs.view.language = state["measuring"] = language
                return .3
            mode = state["label_mode"]
            state.setdefault("clipped_by_mode", {})[mode] = dict(state["clipped"])
            checks["every_%s_top_bar_label_fits_in_every_language" % mode] = (
                len(state["clipped"]) == len(setup_card.LANGUAGES) and not any(state["clipped"].values()))
            if mode == "manual":
                checks["manual_shows_labelled_studio_and_flows_where_there_is_room"] = any(
                    room.get("level", 0) < top_bar_fit.STUDIO_ICONS for room in state["rooms"]["manual"].values())
                prefs.view.language = "en_US"
                state["phase"] = "scale_two"
                return .3
            state["longest"] = sorted(state["label_units"], key=state["label_units"].get)[-3:]
            state["phase"] = "label_shots"
            return .1
        if phase == "label_shots":   # The three widest top bars, for the eye: each set, then captured a tick later.
            if state.get("shooting"):
                redraw_top_bar()
                capture("studio-9-top-bar-%s.png" % state.pop("shooting"))
            if state["longest"]:
                prefs.view.language = state["shooting"] = state["longest"].pop()
                return .3
            prefs.view.language = "en_US"
            director.request_mode(window(), "MANUAL", persist=False)   # The same labels in Manual's top bar.
            from angelo_agent import setup_card
            identifiers = [i.identifier for i in prefs.view.bl_rna.properties["language"].enum_items]
            state["label_languages"] = [setup_card.resolve(code, identifiers) for code, _ in setup_card.LANGUAGES]
            state["clipped"], state["label_units"], state["label_mode"] = {}, {}, "manual"
            state["phase"] = "labels_manual"
            return .5
        if phase == "labels_manual":
            if not wait(phase, lambda: settled() and not director.is_director(window())):
                return .3
            state["phase"] = "labels"
            return .1
        if phase == "scale_two":   # Manual's top bar (workspace tabs, Chat, the mode menu) at UI scale 2.
            if not wait(phase, lambda: settled() and not director.is_director(window())):
                return .3
            if prefs.view.ui_scale != 2.0:
                from angelo_agent import top_bar_fit
                top_bar_fit.widths.pop(window().session_uid, None)   # Director's buttons are not drawn in Manual.
                prefs.view.ui_scale = 2.0
                return .5
            redraw_top_bar()
            from angelo_agent import top_bar_fit
            state["clipped_at_scale_two"] = clipped_top_bar_labels()
            room = state["room_at_scale_two"] = top_bar_fit.rooms.get(window().session_uid, {})
            checks["the_top_bar_labels_fit_at_ui_scale_two"] = not state["clipped_at_scale_two"]
            # Angelo's buttons leave the menus and tabs their room: everything fits, or Studio and Flows went
            # icon-only and Chat dropped its shortcut (measured: top_bar_fit.compact).
            fitted = top_bar_fit.widths.get(window().session_uid, {})
            checks["at_ui_scale_two_angelos_buttons_leave_the_tabs_room"] = bool(room) and (
                room["left"] + room["right"] <= room["width"])   # Review N4: fits, never "at the last fold".
            checks["at_ui_scale_two_the_model_holds_the_drawn_right_side"] = bool(room) and (
                room.get("right_drawn") is not None and room["right_drawn"] <= room["right"] + 1)
            # Permanent: whatever the level, both buttons are drawn (an icon at least).
            checks["at_ui_scale_two_studio_and_flows_are_still_there"] = "studio" in fitted and "flows" in fitted
            capture("studio-10-manual-top-bar-ui-scale-2.png")
            prefs.view.ui_scale = 1.0
            state["phase"] = "complete"
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


# Never a phase while a click it sent is still on its way (qa_input.after_clicks).
bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)
