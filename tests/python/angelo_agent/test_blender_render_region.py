# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Render a region over the last render in the running app (doc/angelo/render_region.rst).

Real default startup (Director Mode with the chat) and real input (``Window.event_simulate``). No account or network.
The person's path: a full render opens the render window; its *Render region* pill starts the region tool, whose hint
shows; a drag over the render renders that region with the last render still on screen; the card says the region was
rendered over the last render, and every pixel of every pass outside the region is bit-identical to the full render;
Revert gives the full render back bit for bit and the pill reads *Show region render*; a region render stopped (as its
Cancel does) keeps the last render exactly and the card says so. The chat bar's + menu lists Render region, and the Render
menu has the item.

Run through ``run_native_suites.py --gui --include test_blender_render_region``; check ``render-region.json`` for
``success`` and ``phase == "complete"``. The screenshots are the GUI proof (Director, the default view).
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import ctypes
import json
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

import bpy

from angelo_agent import product_env  # noqa: E402  (bundled add-on path)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_input  # noqa: E402  (synthetic clicks and drags)
import render_region_scenes  # noqa: E402  (an ordinary look-dev scene: the pixel suite's product shot)
import qa_hit
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-render-region-qa"))
REPORT = OUT / "render-region.json"
state = {"phase": "boot", "success": False, "checks": {}, "skipped_checks": {}, "screenshots": [], "measured": {}}
checks = state["checks"]
skipped_checks = state["skipped_checks"]
started = time.monotonic()
DRAG = ((0.30, 0.30), (0.62, 0.70))   # The dragged region, as fractions of the render window's image area.
PIXELS = {}   # Every channel of the renders compared (kept out of the report).
KEEP_UI = {}  # State for the Keep User Interface + occupied Paint editor check.


def main_window():
    return bpy.context.window_manager.windows[0]


def render_window(scene=None):
    from angelo_agent import live_windows, render_region
    return next((w for w, a in live_windows.window_areas(bpy.context.window_manager)
                 if render_region.shows_render(a) and (scene is None or w.scene == scene)), None)


_XA_ATOM = 4
_XA_CARDINAL = 6
_XA_WINDOW = 33
_X11_MAX_DEPTH = 8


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


def _x11_lib():
    if not (sys.platform.startswith("linux") and os.environ.get("DISPLAY")):
        return None
    try:
        x11 = ctypes.CDLL("libX11.so.6")
    except OSError:
        return None
    u_long_p = ctypes.POINTER(ctypes.c_ulong)
    x11.XOpenDisplay.argtypes, x11.XOpenDisplay.restype = [ctypes.c_char_p], ctypes.c_void_p
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
    x11.XFree.argtypes = [ctypes.c_void_p]
    x11.XDefaultRootWindow.argtypes, x11.XDefaultRootWindow.restype = [ctypes.c_void_p], ctypes.c_ulong
    x11.XDefaultScreen.argtypes, x11.XDefaultScreen.restype = [ctypes.c_void_p], ctypes.c_int
    x11.XInternAtom.argtypes, x11.XInternAtom.restype = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int], ctypes.c_ulong
    x11.XQueryTree.argtypes = [ctypes.c_void_p, ctypes.c_ulong, u_long_p, u_long_p, ctypes.POINTER(u_long_p),
                               ctypes.POINTER(ctypes.c_uint)]
    x11.XQueryTree.restype = ctypes.c_int
    x11.XFetchName.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_void_p)]
    x11.XFetchName.restype = ctypes.c_int
    x11.XGetWindowAttributes.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(_XWindowAttributes)]
    x11.XGetWindowAttributes.restype = ctypes.c_int
    x11.XGetWindowProperty.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_long, ctypes.c_long, ctypes.c_int, ctypes.c_ulong,
        u_long_p, ctypes.POINTER(ctypes.c_int), u_long_p, u_long_p, ctypes.POINTER(ctypes.c_void_p),
    ]
    x11.XGetWindowProperty.restype = ctypes.c_int
    x11.XLowerWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    x11.XIconifyWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int]
    x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
    return x11


def _x11_prop_ulongs(x11, dpy, xwin, atom, req_type, length=2):
    if not atom or not req_type:
        return []
    t_ret, f_ret, n_ret, b_ret, prop = (ctypes.c_ulong(), ctypes.c_int(), ctypes.c_ulong(),
                                        ctypes.c_ulong(), ctypes.c_void_p())
    rc = x11.XGetWindowProperty(dpy, xwin, atom, 0, length, 0, req_type, ctypes.byref(t_ret), ctypes.byref(f_ret),
                                ctypes.byref(n_ret), ctypes.byref(b_ret), ctypes.byref(prop))
    try:
        if rc != 0 or not prop.value or t_ret.value != req_type or f_ret.value != 32 or n_ret.value < 1:
            return []
        step = ctypes.sizeof(ctypes.c_ulong)
        return [ctypes.c_ulong.from_address(prop.value + i * step).value & 0xFFFFFFFF
                for i in range(int(n_ret.value))]
    finally:
        if prop.value:
            x11.XFree(prop)


def _x11_window_title(x11, dpy, xwin, net_wm_name_atom=0, utf8_atom=0):
    name_ptr = ctypes.c_void_p()
    if x11.XFetchName(dpy, xwin, ctypes.byref(name_ptr)) and name_ptr.value:
        try:
            title = ctypes.string_at(name_ptr.value).decode("utf-8", "replace")
        finally:
            x11.XFree(name_ptr)
        if title:
            return title
    if net_wm_name_atom and utf8_atom:
        t_ret, f_ret, n_ret, b_ret, prop = (ctypes.c_ulong(), ctypes.c_int(), ctypes.c_ulong(),
                                            ctypes.c_ulong(), ctypes.c_void_p())
        rc = x11.XGetWindowProperty(dpy, xwin, net_wm_name_atom, 0, 256, 0, utf8_atom, ctypes.byref(t_ret),
                                    ctypes.byref(f_ret), ctypes.byref(n_ret), ctypes.byref(b_ret),
                                    ctypes.byref(prop))
        try:
            if rc == 0 and prop.value and t_ret.value == utf8_atom and f_ret.value == 8 and n_ret.value >= 1:
                return ctypes.string_at(prop.value, int(n_ret.value)).decode("utf-8", "replace")
        finally:
            if prop.value:
                x11.XFree(prop)
    return ""


def _x11_walk_tree(x11, dpy, root, max_depth=_X11_MAX_DEPTH):
    """Traverse X11 windows below ``root``, keeping each descendant's top-level stacking index and frame XID."""
    found = []

    def walk(parent, top_idx, top_xid, depth):
        if depth > max_depth:
            return
        r, p, ch, n = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.POINTER(ctypes.c_ulong)(), ctypes.c_uint()
        if not x11.XQueryTree(dpy, parent, ctypes.byref(r), ctypes.byref(p), ctypes.byref(ch), ctypes.byref(n)):
            return
        try:
            for i in range(int(n.value)):
                xwin = int(ch[i])
                idx = i if depth == 0 else top_idx
                top = xwin if depth == 0 else top_xid
                found.append((idx, top, xwin))
                walk(xwin, idx, top, depth + 1)
        finally:
            if ch:
                x11.XFree(ch)

    walk(root, -1, 0, 0)
    return found


def _x11_has_ewmh_wm(x11, dpy, root, all_xids):
    """Whether a live EWMH window manager advertises ``_NET_SUPPORTING_WM_CHECK`` (type ``XA_WINDOW``)."""
    ewmh = x11.XInternAtom(dpy, b"_NET_SUPPORTING_WM_CHECK", 1)
    vals = _x11_prop_ulongs(x11, dpy, root, ewmh, _XA_WINDOW, 1)
    if not vals:
        return False
    wm_win = vals[0]
    if wm_win not in all_xids:
        return False
    return _x11_prop_ulongs(x11, dpy, wm_win, ewmh, _XA_WINDOW, 1) == [wm_win]


def _x11_collect_windows(x11, dpy, root, target_xid=None):
    tree = _x11_walk_tree(x11, dpy, root)
    all_xids = {xwin for _idx, _top, xwin in tree}
    has_wm = _x11_has_ewmh_wm(x11, dpy, root, all_xids)
    wm_state_atom = x11.XInternAtom(dpy, b"WM_STATE", 1)
    net_wm_state_atom = x11.XInternAtom(dpy, b"_NET_WM_STATE", 1)
    hidden_atom = x11.XInternAtom(dpy, b"_NET_WM_STATE_HIDDEN", 1)
    net_wm_name_atom = x11.XInternAtom(dpy, b"_NET_WM_NAME", 1)
    utf8_atom = x11.XInternAtom(dpy, b"UTF8_STRING", 1)
    pid_atom = x11.XInternAtom(dpy, b"_NET_WM_PID", 1)
    entries = []
    for top_idx, top_xid, xwin in tree:
        title = _x11_window_title(x11, dpy, xwin, net_wm_name_atom, utf8_atom)
        if not title and xwin != target_xid:
            continue
        wa = _XWindowAttributes()
        if not x11.XGetWindowAttributes(dpy, xwin, ctypes.byref(wa)):
            continue
        viewable = wa.map_state == 2
        if viewable and top_xid != xwin:
            frame_wa = _XWindowAttributes()
            if x11.XGetWindowAttributes(dpy, top_xid, ctypes.byref(frame_wa)):
                viewable = frame_wa.map_state == 2
        wm_vals = _x11_prop_ulongs(x11, dpy, xwin, wm_state_atom, wm_state_atom, 2)
        wm_state = wm_vals[0] if wm_vals else None
        net_states = _x11_prop_ulongs(x11, dpy, xwin, net_wm_state_atom, _XA_ATOM, 32)
        iconic = (wm_state in (0, 3)) or (bool(hidden_atom) and hidden_atom in net_states)
        pid_vals = _x11_prop_ulongs(x11, dpy, xwin, pid_atom, _XA_CARDINAL, 1)
        entries.append({
            "top_idx": top_idx, "top_xid": top_xid, "xid": xwin, "title": title,
            "width": int(wa.width), "height": int(wa.height), "viewable": viewable,
            "iconic": iconic, "pid": pid_vals[0] if pid_vals else None,
        })
    return has_wm, entries


def _select_x11_render_entry(entries, *, target_window=None, target_xid=None, pid=None):
    pid = os.getpid() if pid is None else pid
    own = [e for e in entries if e["pid"] == pid]
    if target_xid is not None:
        return next((e for e in own if e["xid"] == target_xid), None), own
    candidates = [e for e in own if e["title"] == "Render"]
    if not candidates:
        return None, own
    if target_window is not None and len(candidates) > 1:
        want = (getattr(target_window, "width", None), getattr(target_window, "height", None))
        sized = [e for e in candidates if (e["width"], e["height"]) == want]
        if sized:
            candidates = sized
    return max(candidates, key=lambda e: e["top_idx"]), own


_UNSET = object()


def _ghost_backend():
    try:
        import _bpy
    except ImportError:
        return None
    fn = getattr(_bpy, "_ghost_backend", None)
    return fn() if callable(fn) else None


def _no_probe_reason(backend=_UNSET):
    if sys.platform.startswith("linux"):
        if backend is _UNSET:
            backend = _ghost_backend()
        if backend == "WAYLAND":
            return "no native window visibility/hide probe on Wayland (_bpy._ghost_backend() == 'WAYLAND')"
        if backend != "X11":
            return (f"no X11 window probe for non-X11 GHOST backend ({backend})"
                    if backend else "no usable X11 window probe (_bpy._ghost_backend() unavailable)")
        return "no usable X11 window probe (DISPLAY unset, libX11 missing, or XOpenDisplay failed)"
    return f"no native window visibility/hide probe on {sys.platform}"


def native_render_window_state(target_window=None, *, target_xid=None):
    """Inspect OS window state for the Render window before sending synthetic input."""
    if sys.platform.startswith("linux"):
        backend = _ghost_backend()
        if backend != "X11":
            return {"platform": sys.platform, "ghost_backend": backend, "probed": False, "found": False,
                    "visible_and_raised": None, "reason": _no_probe_reason(backend)}
        x11 = _x11_lib()
        dpy = x11.XOpenDisplay(None) if x11 is not None else None
        if not dpy:
            return {"platform": sys.platform, "ghost_backend": backend, "probed": False, "found": False,
                    "visible_and_raised": None, "reason": _no_probe_reason(backend)}
        try:
            root = x11.XDefaultRootWindow(dpy)
            has_wm, entries = _x11_collect_windows(x11, dpy, root, target_xid=target_xid)
            render_entry, own = _select_x11_render_entry(entries, target_window=target_window, target_xid=target_xid)
            if render_entry is None:
                return {"platform": "x11", "probed": True, "found": False, "has_wm": has_wm,
                        "visible_and_raised": False}
            others = [e for e in own if e["xid"] != render_entry["xid"] and e["top_xid"] != render_entry["top_xid"]
                      and e["viewable"] and not e["iconic"]]
            raised = all(render_entry["top_idx"] > other["top_idx"] for other in others)
            viewable, iconic = render_entry["viewable"], render_entry["iconic"]
            return {
                "platform": "x11", "probed": True, "found": True, "has_wm": has_wm,
                "xid": hex(render_entry["xid"]), "raw_xid": render_entry["xid"],
                "top_xid": hex(render_entry["top_xid"]), "viewable": viewable, "iconic": iconic,
                "raised": raised, "visible_and_raised": viewable and not iconic and raised,
            }
        finally:
            x11.XCloseDisplay(dpy)
    if sys.platform == "darwin":
        try:
            objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
        except OSError:
            return {"platform": "darwin", "probed": False, "found": False,
                    "visible_and_raised": None, "reason": "no AppKit window probe (libobjc unavailable)"}
        objc.objc_getClass.argtypes, objc.objc_getClass.restype = [ctypes.c_char_p], ctypes.c_void_p
        objc.sel_registerName.argtypes, objc.sel_registerName.restype = [ctypes.c_char_p], ctypes.c_void_p
        msg = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(("objc_msgSend", objc))
        msg_i = ctypes.CFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p)(("objc_msgSend", objc))
        msg_u = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong)(("objc_msgSend", objc))
        msg_b = ctypes.CFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)(("objc_msgSend", objc))
        app = msg(objc.objc_getClass(b"NSApplication"), objc.sel_registerName(b"sharedApplication"))
        wins = msg(app, objc.sel_registerName(b"windows"))
        count = msg_i(wins, objc.sel_registerName(b"count"))
        s_at, s_title, s_utf8 = (objc.sel_registerName(b"objectAtIndex:"), objc.sel_registerName(b"title"),
                                 objc.sel_registerName(b"UTF8String"))
        s_min, s_vis = objc.sel_registerName(b"isMiniaturized"), objc.sel_registerName(b"isVisible")
        s_num = objc.sel_registerName(b"windowNumber")
        for i in range(count):
            win = msg_u(wins, s_at, i)
            wnum = int(msg_i(win, s_num))
            t_obj = msg(win, s_title)
            cstr = msg(t_obj, s_utf8) if t_obj else None
            title = ctypes.string_at(cstr).decode("utf-8", "replace") if cstr else ""
            if (target_xid is not None and wnum == target_xid) or (target_xid is None and title == "Render"):
                mini, vis = bool(msg_b(win, s_min)), bool(msg_b(win, s_vis))
                return {"platform": "darwin", "probed": True, "found": True, "raw_xid": wnum,
                        "miniaturized": mini, "visible": vis, "visible_and_raised": (not mini) and vis}
        return {"platform": "darwin", "probed": True, "found": False, "visible_and_raised": False}
    return {"platform": sys.platform, "probed": False, "found": False,
            "visible_and_raised": None, "reason": _no_probe_reason()}


def hide_render_window_natively(target_window=None, *, target_xid=None):
    """Minimize (macOS / EWMH X11) or lower (bare Xvfb) the Render window natively before testing raise.

    Limit: under a reparenting X11 window manager without EWMH ``_NET_SUPPORTING_WM_CHECK``, ``has_wm`` is false so
    the fallback lowers the client XID inside its WM frame while ``native_render_window_state`` checks root-level frame
    stacking order; native hide/restore probing does not cover reparenting non-EWMH window managers and the hide wait
    can time out there.
    """
    if sys.platform.startswith("linux"):
        backend = _ghost_backend()
        if backend != "X11":
            return {"probed": False, "hidden_requested": False, "platform": sys.platform,
                    "ghost_backend": backend, "reason": _no_probe_reason(backend)}
        x11 = _x11_lib()
        dpy = x11.XOpenDisplay(None) if x11 is not None else None
        if not dpy:
            return {"probed": False, "hidden_requested": False, "platform": sys.platform,
                    "ghost_backend": backend, "reason": _no_probe_reason(backend)}
        try:
            root = x11.XDefaultRootWindow(dpy)
            has_wm, entries = _x11_collect_windows(x11, dpy, root, target_xid=target_xid)
            render_entry, _own = _select_x11_render_entry(entries, target_window=target_window, target_xid=target_xid)
            if render_entry is None:
                return {"probed": True, "hidden_requested": False, "platform": "x11", "has_wm": has_wm,
                        "reason": "Render window not found in X11 probe"}
            xid = render_entry["xid"]
            if has_wm:
                x11.XIconifyWindow(dpy, xid, x11.XDefaultScreen(dpy))
            else:
                # Bare Xvfb (root-level windows): lowers below sibling root windows. Limit: reparenting non-EWMH WMs
                # lower the client inside its frame without changing root stacking order, so the hide wait can time out.
                x11.XLowerWindow(dpy, xid)
            x11.XSync(dpy, 0)
            return {"probed": True, "hidden_requested": True, "platform": "x11", "xid": xid,
                    "has_wm": has_wm, "action": "iconify" if has_wm else "lower"}
        finally:
            x11.XCloseDisplay(dpy)
    if sys.platform == "darwin":
        try:
            objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
        except OSError:
            return {"probed": False, "hidden_requested": False, "platform": "darwin",
                    "reason": "no AppKit window probe (libobjc unavailable)"}
        objc.objc_getClass.argtypes, objc.objc_getClass.restype = [ctypes.c_char_p], ctypes.c_void_p
        objc.sel_registerName.argtypes, objc.sel_registerName.restype = [ctypes.c_char_p], ctypes.c_void_p
        msg = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(("objc_msgSend", objc))
        msg_i = ctypes.CFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p)(("objc_msgSend", objc))
        msg_u = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong)(("objc_msgSend", objc))
        msg_p = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(("objc_msgSend", objc))
        app = msg(objc.objc_getClass(b"NSApplication"), objc.sel_registerName(b"sharedApplication"))
        wins = msg(app, objc.sel_registerName(b"windows"))
        s_num = objc.sel_registerName(b"windowNumber")
        for i in range(msg_i(wins, objc.sel_registerName(b"count"))):
            win = msg_u(wins, objc.sel_registerName(b"objectAtIndex:"), i)
            wnum = int(msg_i(win, s_num))
            t_obj = msg(win, objc.sel_registerName(b"title"))
            cstr = msg(t_obj, objc.sel_registerName(b"UTF8String")) if t_obj else None
            title = ctypes.string_at(cstr).decode("utf-8", "replace") if cstr else ""
            if (target_xid is not None and wnum == target_xid) or (target_xid is None and title == "Render"):
                msg_p(win, objc.sel_registerName(b"miniaturize:"), None)
                return {"probed": True, "hidden_requested": True, "platform": "darwin",
                        "xid": wnum, "action": "miniaturize"}
        return {"probed": True, "hidden_requested": False, "platform": "darwin",
                "reason": "Render window not found in AppKit probe"}
    return {"probed": False, "hidden_requested": False, "platform": sys.platform, "reason": _no_probe_reason()}


def record_native_window_check(checks_dict, skipped_dict, name, probe, passed):
    """Record a native-window check, or explicitly skip ONLY that check when no OS window probe is available."""
    if not probe.get("probed"):
        skipped_dict[name] = probe.get("reason") or _no_probe_reason()
        return "skipped"
    checks_dict[name] = bool(passed)
    return "checked"


def render_area(window):
    from angelo_agent import render_region
    return next(a for a in window.screen.areas if render_region.shows_render(a))


def capture(name, window=None):
    path = OUT / name
    with bpy.context.temp_override(window=window or main_window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))
    return path


def channels(name):
    """Every layer and pass of the Render Result as float32 channels (a multilayer OpenEXR through OpenImageIO)."""
    import OpenImageIO as oiio
    path = OUT / (name + ".exr")
    bpy.data.images["Render Result"].save_render(filepath=str(path))
    source = oiio.ImageInput.open(str(path))
    found, part = {}, 0
    while source.seek_subimage(part, 0):   # A multilayer OpenEXR is one part per layer and pass.
        spec = source.spec()
        pixels = source.read_image(part, 0, 0, spec.nchannels, "float")
        found.update({channel: pixels[:, :, i].copy() for i, channel in enumerate(spec.channelnames)})
        part += 1
    source.close()
    return found


def differing(a, b, mask=None):
    import numpy
    out = {}
    for name in set(a) | set(b):
        if name not in a or name not in b:
            out[name] = "missing"
            continue
        unequal = a[name].view(numpy.uint32) != b[name].view(numpy.uint32)
        if mask is not None:
            unequal &= ~mask
        if unequal.any():
            out[name] = int(unequal.sum())
    return out


def region_mask(scene):
    import math
    import numpy
    left, bottom, right, top = scene["angelo_render_region"]
    width, height = scene.render.resolution_x, scene.render.resolution_y
    xmin, xmax = math.floor(left * width), math.ceil(right * width)
    ymin, ymax = math.floor(bottom * height), math.ceil(top * height)
    mask = numpy.zeros((height, width), bool)
    mask[height - ymax:height - ymin, xmin:xmax] = True
    return mask


def image_point(window, fx, fy):
    """Window pixel of the image's fraction (fx, fy) in the render window."""
    area = render_area(window)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    return qa_hit.xy(qa_hit.RAW, region, *region.view2d.view_to_region(fx, fy, clip=False))


def pill_point(action):
    from angelo_agent import render_region_pills
    for _area, (_window, rects) in render_region_pills.places.items():
        for name, (x, y, w, h) in rects:
            if name == action:
                return x + w / 2, y + h / 2
    return None


def card_point(action):
    from angelo_agent import card_host
    active = card_host._active
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.session_uid == active.area:
                region = next(r for r in area.regions if r.type == 'WINDOW')
                for rect, name, _value in active.plan.hits:
                    if name == action:
                        return window, qa_hit.point(qa_hit.PIXELS, region, rect)
    return None, None


def finish(error=None):
    if error:
        state["error"] = "".join(traceback.format_exception(error)).replace("Traceback (most recent", "Trace (most recent")
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_RENDER_REGION", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def wait(phase, condition, limit=30):
    since = state.setdefault("since", {}).setdefault(phase, time.monotonic())
    if condition():
        return True
    if time.monotonic() - since > limit:
        raise AssertionError("Timed out in " + phase)
    return False


def rendering():
    return bpy.app.is_job_running('RENDER')


def tick():
    from angelo_agent import card_host, chat_destinations, director, render_region, render_region_draw
    phase = state["phase"]
    scene = bpy.context.scene
    try:
        assert time.monotonic() - started < 300, "Suite timed out"
        if phase == "boot":
            if not (qa_boot.started() and director.is_director(main_window())):
                return .3
            scene, _changed = render_region_scenes.product()
            render_region_scenes.configure(scene, 'CYCLES', denoise=True)
            # Long enough to see the last render kept while the region renders.
            scene.cycles.samples = 256
            scene.render.resolution_x, scene.render.resolution_y = 640, 360
            checks["plus_menu_lists_render_region"] = any(
                row.get("value") == "render_region"   # On the Render group's page (chat_destinations.PARENTS).
                for row in chat_destinations.group_rows(chat_destinations.PARENTS["render_region"]))
            checks["render_menu_has_the_item"] = render_region.render_menu in bpy.types.TOPBAR_MT_render._dyn_ui_initialize()
            capture("render-region-0-director.png")
            with bpy.context.temp_override(window=main_window()):
                bpy.ops.render.render('INVOKE_DEFAULT')
            state["phase"] = "full"
            return .5
        if phase == "full":
            if not wait(phase, lambda: not rendering() and render_window() is not None and pill_point("render")):
                return .3
            PIXELS["full"] = channels("full")
            capture("render-region-1-full-render.png", render_window())
            qa_input.press(render_window(), *pill_point("render"))
            state["phase"] = "tool"
            return .5
        if phase == "tool":
            if not wait(phase, lambda: render_region_draw._tool["op"] is not None):
                return .2
            capture("render-region-2-drag-hint.png", render_window())
            window = render_window()
            qa_input.send(window, qa_input.drag_path(image_point(window, *DRAG[0]), image_point(window, *DRAG[1])))
            state["phase"] = "region"
            return .05
        if phase == "region":
            if rendering() and "during" not in state:
                state["during"] = True   # The last render stays on screen while the region renders.
                capture("render-region-3-rendering.png", render_window())
            if not wait(phase, lambda: not rendering() and card_host.is_active("render_region"), limit=90):
                return .1
            checks["region_render_applied"] = render_region.state(scene) == "APPLIED"
            after = channels("applied")
            state["measured"]["outside_differs"] = differing(PIXELS["full"], after, region_mask(scene))
            checks["outside_the_region_bit_identical"] = not state["measured"]["outside_differs"]
            checks["scene_render_region_untouched"] = not scene.render.use_border
            capture("render-region-4-applied-card.png", render_window())
            window, point = card_point("revert")
            qa_input.press(window, *point)
            state["phase"] = "revert"
            return .5
        if phase == "revert":
            if not wait(phase, lambda: render_region.state(scene) == "REVERTED"):
                return .2
            state["measured"]["revert_differs"] = differing(PIXELS["full"], channels("reverted"))
            checks["revert_gives_the_full_render_back_bit_for_bit"] = not state["measured"]["revert_differs"]
            if card_host.is_active("render_region"):
                card_host.close("done")
            capture("render-region-5-reverted.png", render_window())
            scene.render.engine = 'CYCLES'   # Slow enough for the stop to land while the engine renders.
            scene.cycles.samples, scene.cycles.use_adaptive_sampling = 4096, False
            with bpy.context.temp_override(window=render_window()):
                bpy.ops.angelo.render_region_again('INVOKE_DEFAULT')
            state["phase"] = "cancel"
            return .05
        if phase == "cancel":
            if not wait(phase, rendering, limit=10):
                return .02
            # The job's own stop, as its Cancel does: a simulated Escape never sets Blender's break flag, which only
            # the operating system's key event does (wm_event_add_ghostevent).
            from _bpy import _angelo_jobs
            _angelo_jobs.stop(scene, 'RENDER')
            state["phase"] = "cancelled"
            return .2
        if phase == "cancelled":
            if not wait(phase, lambda: not rendering() and card_host.is_active("render_region"), limit=60):
                return .2
            state["measured"]["cancel_state"] = render_region.state(scene)
            state["measured"]["cancel_differs"] = differing(PIXELS["full"], channels("cancelled"))
            checks["stopping_ends_the_region_render_without_composing_it"] = state["measured"]["cancel_state"] == "NONE"
            checks["a_cancelled_region_render_keeps_the_last_render"] = not state["measured"]["cancel_differs"]
            capture("render-region-6-after-stop.png", render_window())
            if card_host.is_active("render_region"):
                card_host.close("done")
            # Keep Scene A's Render window OPEN, create Scene B, add an occupied Texture Paint editor on B's main
            # window, render Scene B under Keep User Interface, then invoke Render Region from B's perspective view.
            existing = render_window(scene)
            assert existing is not None, "Scene A Render window must stay open for cross-scene Keep UI check"
            scene_a = scene
            scene_b = scene_a.copy()
            scene_b.name = "RegionKeepUISceneB"
            scene_b.cycles.samples = 8
            scene_b.render.resolution_x, scene_b.render.resolution_y = 320, 180
            window = main_window()
            window.scene = scene_b
            view3d = max((a for a in window.screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
            view3d.spaces.active.region_3d.view_perspective = 'PERSP'
            before_areas = {a.as_pointer() for a in window.screen.areas}
            with bpy.context.temp_override(window=window, area=view3d):
                bpy.ops.screen.area_split(direction='VERTICAL', factor=0.35)
            occupied = next(a for a in window.screen.areas if a.as_pointer() not in before_areas)
            occupied.type = 'IMAGE_EDITOR'
            paint_image = bpy.data.images.new("RegionPaintGuard", 32, 32)
            occupied.spaces.active.image = paint_image
            occupied.spaces.active.mode = 'PAINT'
            prefs = bpy.context.preferences
            KEEP_UI.update(
                saved_display=prefs.view.render_display_type,
                scene_a=scene_a.name,
                scene_b=scene_b.name,
                render_win_ptr=existing.as_pointer(),
                paint_area=occupied.as_pointer(),
                paint_image=paint_image.name,
            )
            prefs.view.render_display_type = 'NONE'
            prefs.is_dirty = False
            with bpy.context.temp_override(window=window):
                bpy.ops.render.render('INVOKE_DEFAULT')
            state["phase"] = "keep_ui_render_b"
            return .2
        if phase == "keep_ui_render_b":
            scene_a = bpy.data.scenes[KEEP_UI["scene_a"]]
            scene_b = bpy.data.scenes[KEEP_UI["scene_b"]]
            if not wait(phase, lambda: not rendering() and render_region.last_render_size(scene_b) is not None,
                        limit=60):
                return .2
            scene_a_win = render_window(scene_a)
            checks["keep_ui_scene_a_render_window_stayed_open_during_b_render"] = (
                scene_a_win is not None and scene_a_win.as_pointer() == KEEP_UI["render_win_ptr"])
            window = main_window()
            view3d = max((a for a in window.screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
            region = next(r for r in view3d.regions if r.type == 'WINDOW')
            with bpy.context.temp_override(window=window, area=view3d, region=region):
                bpy.ops.angelo.render_region('INVOKE_DEFAULT')
            state["phase"] = "keep_ui_tool"
            return .2
        if phase == "keep_ui_tool":
            scene_b = bpy.data.scenes[KEEP_UI["scene_b"]]
            if not wait(phase, lambda: render_window(scene_b) is not None and render_region_draw._tool["op"] is not None,
                        limit=15):
                return .2
            window = render_window(scene_b)
            win_state = native_render_window_state(window)
            state["measured"]["keep_ui_window_state"] = win_state
            if win_state.get("probed"):
                if not wait("keep_ui_tool_visible",
                            lambda: bool(win_state.get("found") and win_state.get("visible_and_raised")),
                            limit=10):
                    return .1
                if win_state.get("raw_xid") is not None:
                    KEEP_UI["native_xid"] = win_state["raw_xid"]
            prefs = bpy.context.preferences
            paint_area = next(a for a in main_window().screen.areas if a.as_pointer() == KEEP_UI["paint_area"])
            paint_image = bpy.data.images.get(KEEP_UI["paint_image"])
            checks["keep_ui_rebinds_open_render_window_to_scene_b"] = (
                window.as_pointer() == KEEP_UI["render_win_ptr"]
                and render_region_draw._tool["op"].area_pointer == render_area(window).session_uid)
            record_native_window_check(
                checks, skipped_checks, "keep_ui_render_window_visible_before_input",
                win_state, win_state.get("found") and win_state.get("visible_and_raised"))
            checks["keep_ui_preserves_preference_and_clean_dirty_flag"] = (
                prefs.view.render_display_type == 'NONE' and not prefs.is_dirty)
            checks["keep_ui_preserves_occupied_paint_editor"] = (
                paint_area.type == 'IMAGE_EDITOR' and paint_area.spaces.active.image == paint_image
                and paint_area.spaces.active.mode == 'PAINT')
            qa_input.send(window, qa_input.drag_path(image_point(window, *DRAG[0]), image_point(window, *DRAG[1])))
            state["phase"] = "keep_ui_region"
            return .1
        if phase == "keep_ui_region":
            scene_a = bpy.data.scenes[KEEP_UI["scene_a"]]
            scene_b = bpy.data.scenes[KEEP_UI["scene_b"]]
            if not wait(phase, lambda: not rendering() and render_region.state(scene_b) == "APPLIED"
                        and card_host.is_active("render_region"), limit=60):
                return .2
            card_host.close("done")
            paint_area = next(a for a in main_window().screen.areas if a.as_pointer() == KEEP_UI["paint_area"])
            paint_image = bpy.data.images.get(KEEP_UI["paint_image"])
            checks["keep_ui_drag_renders_scene_b"] = (
                render_region.state(scene_b) == "APPLIED" and render_region.state(scene_a) == "NONE")
            checks["keep_ui_occupied_paint_editor_intact_after_render"] = (
                paint_area.spaces.active.image == paint_image and paint_area.spaces.active.mode == 'PAINT')
            capture("render-region-7-keep-ui.png", render_window(scene_b))
            # Hide/lower Scene B's Render window natively, wait for the observed hidden state, then invoke Render
            # Region under Keep User Interface and wait for the observed restored state BEFORE sending synthetic input.
            hide_info = hide_render_window_natively(render_window(scene_b), target_xid=KEEP_UI.get("native_xid"))
            state["measured"]["hide_request"] = hide_info
            KEEP_UI["hide_info"] = hide_info
            if hide_info.get("probed"):
                if hide_info.get("xid") is not None:
                    KEEP_UI["native_xid"] = hide_info["xid"]
                if not hide_info.get("hidden_requested"):
                    record_native_window_check(
                        checks, skipped_checks, "keep_ui_render_window_hidden_before_invoke", hide_info, False)
                    raise AssertionError(hide_info.get("reason") or "Native hide of Render window failed")
                state["phase"] = "keep_ui_wait_hidden"
                return .1
            record_native_window_check(
                checks, skipped_checks, "keep_ui_render_window_hidden_before_invoke", hide_info, False)
            record_native_window_check(
                checks, skipped_checks, "keep_ui_hidden_render_window_restored_before_input", hide_info, False)
            window = main_window()
            view3d = max((a for a in window.screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
            region = next(r for r in view3d.regions if r.type == 'WINDOW')
            with bpy.context.temp_override(window=window, area=view3d, region=region):
                bpy.ops.angelo.render_region('INVOKE_DEFAULT')
            state["phase"] = "keep_ui_hidden_tool"
            return .2
        if phase == "keep_ui_wait_hidden":
            scene_b = bpy.data.scenes[KEEP_UI["scene_b"]]
            before_hidden = native_render_window_state(render_window(scene_b), target_xid=KEEP_UI.get("native_xid"))
            state["measured"]["hidden_before_invoke"] = before_hidden
            if not wait(phase, lambda: bool(before_hidden.get("found") and not before_hidden.get("visible_and_raised")),
                        limit=10):
                return .1
            record_native_window_check(
                checks, skipped_checks, "keep_ui_render_window_hidden_before_invoke",
                before_hidden, before_hidden.get("found") and not before_hidden.get("visible_and_raised"))
            window = main_window()
            view3d = max((a for a in window.screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
            region = next(r for r in view3d.regions if r.type == 'WINDOW')
            with bpy.context.temp_override(window=window, area=view3d, region=region):
                bpy.ops.angelo.render_region('INVOKE_DEFAULT')
            state["phase"] = "keep_ui_hidden_tool"
            return .1
        if phase == "keep_ui_hidden_tool":
            scene_b = bpy.data.scenes[KEEP_UI["scene_b"]]
            if not wait(phase, lambda: render_region_draw._tool["op"] is not None, limit=15):
                return .2
            window = render_window(scene_b)
            if KEEP_UI["hide_info"].get("probed"):
                after_hidden = native_render_window_state(window, target_xid=KEEP_UI.get("native_xid"))
                state["measured"]["hidden_after_invoke"] = after_hidden
                if not wait("keep_ui_wait_restored",
                            lambda: bool(after_hidden.get("found") and after_hidden.get("visible_and_raised")),
                            limit=15):
                    return .1
                record_native_window_check(
                    checks, skipped_checks, "keep_ui_hidden_render_window_restored_before_input",
                    after_hidden, after_hidden.get("found") and after_hidden.get("visible_and_raised"))
            pt = image_point(window, 0.5, 0.5)
            qa_input.send(window, [('MOUSEMOVE', 'NOTHING', pt), ('RIGHTMOUSE', 'PRESS', pt),
                                   ('RIGHTMOUSE', 'RELEASE', pt)])
            state["phase"] = "keep_ui_ref_guard"
            return .2
        if phase == "keep_ui_ref_guard":
            scene_b = bpy.data.scenes[KEEP_UI["scene_b"]]
            if not wait(phase, lambda: render_region_draw._tool["op"] is None, limit=15):
                return .2
            # MUST-2 live GUI check: switching the Render window to a reference image must preserve that image.
            rwin = render_window(scene_b)
            rarea = render_area(rwin)
            ref_image = bpy.data.images.new("RegionRefGuard", 32, 32)
            rarea.spaces.active.image = ref_image
            window = main_window()
            view3d = max((a for a in window.screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
            region = next(r for r in view3d.regions if r.type == 'WINDOW')
            prefs = bpy.context.preferences
            with bpy.context.temp_override(window=window, area=view3d, region=region):
                ref_result = bpy.ops.angelo.render_region('INVOKE_DEFAULT')
            checks["keep_ui_preserves_reference_image_in_render_window"] = (
                ref_result == {'CANCELLED'} and rarea.spaces.active.image == ref_image
                and render_region_draw._tool["op"] is None
                and prefs.view.render_display_type == 'NONE' and not prefs.is_dirty)
            bpy.context.preferences.view.render_display_type = KEEP_UI["saved_display"]
            state["phase"] = "complete"
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


if __name__ == "__main__":
    product_env.clear('DISABLE_DEFAULT_CHAT')
    OUT.mkdir(parents=True, exist_ok=True)
    bpy.context.preferences.use_preferences_save = False
    bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)
