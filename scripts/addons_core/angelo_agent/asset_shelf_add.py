# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Media Studio and Generation Flows on every Asset Shelf (1.0.5; doc/angelo/studio_entry_points.rst rev 3).

Two permanent pills (*Media Studio*, *Generation Flows*, 6 px apart; ``PANEL`` / ``PANEL_HOVER`` / ``TEAL_SOFT`` pressed,
icons only when narrow) over every shown 3D-view/Image Asset Shelf (plus collapse chevron on Object mode's Angelo shelf),
handled by a per-window passive modal (``input_policy.CANVAS_INPUTS``) shared with ``shelf_empty``."""

import bpy
from bpy.app.handlers import persistent
from bpy.types import Operator

from . import app_hooks, card_kit as kit, input_policy, live_windows, shelf_empty
from .ui_text import iface_, n_

IDENTITY = "angelo.asset_shelf_add_input"
PILLS = ("studio", "flows")
FOLD = "fold"      # The collapse chevron, icon only, first on Object mode's Angelo shelf.
LABELS = {"studio": n_("Media Studio"), "flows": n_("Generation Flows")}
TIPS = {"studio": n_("Media Studio: generate images and 3D models in one step"),
        "flows": n_("Generation Flows: go further, chain generation steps into a flow you can rerun")}
FOLD_TIPS = {True: n_("Show the shelf's assets"), False: n_("Collapse the shelf to its tabs")}   # By collapsed.
HEIGHT, PAD, ICON, GAP, BETWEEN = 28.0, 12.0, 16.0, 8.0, 6.0   # Pill metrics at UI scale 1 (px).
TEXT_SIZE, MARGIN, LIFT = 12.0, 8.0, 6.0
SHADOW, OBSTACLES = (0.0, 0.0, 0.0, 0.28), shelf_empty.OBSTACLES

# places: area number -> (window number, ((action, rect), ...), labelled, kind); _drawn_in / _drawn_header: area /
# header rects; _hover / _pressed: (area number, action) -> window number; _starting: window numbers with a pending
# modal start. Session numbers, never addresses (a freed area's address can be reused).
places, _drawn_in, _drawn_header, _hover, _pressed, _starting = {}, {}, {}, {}, {}, set()
_handlers, _view, _icons = [], None, {}
draws, opened, last_error = 0, [], None   # Fixtures: pills drawn, openings asked ("3d", "image", "flows").


def enabled():
    return not bpy.app.background


def overlaps(a, b):
    return a[0] < b[0] + b[2] and a[0] + a[2] > b[0] and a[1] < b[1] + b[3] and a[1] + a[3] > b[1]


def place(header, view, obstacles, size, scale):
    """Joint ``(x, y, w, h)`` in window pixels clear of ``obstacles``, or None where it does not fit. Pure."""
    width, height = size
    x, y = header[0] + MARGIN * scale, header[1] + header[3] + LIFT * scale
    for other in sorted(obstacles, key=lambda r: r[0]):
        if overlaps((x, y, width, height), other):
            x = other[0] + other[2] + MARGIN * scale
    if x + width <= min(header[0] + header[2], view[0] + view[2]) - MARGIN * scale and y + height <= view[1] + view[3] - MARGIN * scale:
        return (x, y, width, height)
    return None


def pill_width(text_width, scale, labelled):
    return (PAD * 2 + ICON) * scale + ((GAP * scale + text_width) if labelled else 0)


def layout(header, view, obstacles, text_widths, scale, actions=PILLS):
    """``(((action, rect), ...), labelled)`` for ``actions``, labelled where they fit, else icon only, else None."""
    height = HEIGHT * scale
    for labelled in (True, False):
        widths = [height if action == FOLD else pill_width(text_widths[action], scale, labelled)
                  for action in actions]
        joint = place(header, view, obstacles, (sum(widths) + BETWEEN * scale * (len(widths) - 1), height), scale)
        if joint is not None:
            rects, x = [], joint[0]
            for action, width in zip(actions, widths):
                rects.append((action, (x, joint[1], width, height)))
                x += width + BETWEEN * scale
            return tuple(rects), labelled
    return None


def holds(region, header):
    """Whether ``region`` is the one of its editor directly above the shelf header's left end."""
    x, y = header.x + MARGIN, header.y + header.height + LIFT
    return region.x <= x < region.x + region.width and region.y <= y < region.y + region.height


def shown(region):
    if region is None:
        return False
    return bool(v) if (v := getattr(region, "angelo_is_visible", None)) is not None else (region.width > 1 and region.height > 1)


def _rect(item):
    return (item.x, item.y, item.width, item.height)


def _shown_region(area, kind):
    return next((r for r in area.regions if r.type == kind and shown(r)), None)


def shelf_header(area):
    """The area's shelf header while its Asset Shelf is shown (expanded or collapsed to its tab strip), else None."""
    return _shown_region(area, 'ASSET_SHELF_HEADER')


def shelf_rows(area):
    return _shown_region(area, 'ASSET_SHELF')


def collapsed(area):
    return shelf_rows(area) is None


def folds(area, mode):
    """Whether this view's shelf has the collapse chevron (Object mode's Angelo shelf on a binary that collapses)."""
    rna = getattr(getattr(bpy.types, "AssetShelf", None), "bl_rna", None)
    return area.type == 'VIEW_3D' and mode == 'OBJECT' and rna is not None and "angelo_set_collapsed" in rna.functions


def obstacle_rects(area, window_pointer):
    rects = [(r.x, r.y, r.width, r.height) for r in area.regions if r.type in OBSTACLES and shown(r)]
    from . import chat_launcher
    corner = chat_launcher._places.get(window_pointer)
    if corner and corner[0] == area.session_uid and window_pointer in chat_launcher._shown:
        _area, cx, cy, radius = corner
        rects.append((cx - radius, cy - radius, 2 * radius, 2 * radius))
    return rects


def label_width(label, scale):
    """The label's width in pixels as ``_paint`` draws it (``chat_view.measure``: shaped, at the drawn size)."""
    from . import chat_view
    return chat_view.measure(label, TEXT_SIZE, scale=scale) * scale


def _covered(area):
    from . import chat_launcher
    return chat_launcher._covered(area) or chat_launcher.moving()


# -- drawing --------------------------------------------------------------------------------------------------
def _draw():
    global draws, _view, last_error
    area, region, window = bpy.context.area, bpy.context.region, bpy.context.window
    if area is None or region is None or window is None or region.type != 'WINDOW':
        return
    pointer, win_ptr = area.session_uid, window.session_uid
    covered = _covered(area)
    header = shelf_header(area) if enabled() and not covered else None
    if header is None:
        rows = shelf_rows(area) if enabled() and not covered else None
        _forget(pointer, win_ptr, keep_empty=rows is not None)
        if rows is not None:
            shelf_empty.sync_view(pointer, win_ptr, rows)
        return None
    if not holds(region, header):
        return None   # Another view of a split (Quad View) whose region is not above the shelf's left end.
    import gpu
    try:
        from . import chat_view, studio_toggle, ui_tokens
        with ui_tokens.themed():
            scale = chat_view.ui_scale()
            labels = {action: iface_(LABELS[action]) for action in PILLS}
            actions = ((FOLD,) if folds(area, bpy.context.mode) else ()) + PILLS
            placed = layout(_rect(header), _rect(region), obstacle_rects(area, win_ptr),
                            {action: label_width(labels[action], scale) for action in PILLS}, scale, actions)
            # No room for a pill: the view stays known with none, so ``shelf_empty`` keeps working in a narrow view.
            rects, labelled = placed if placed is not None else ((), False)
            places[pointer] = (win_ptr, rects, labelled, studio_toggle.kind_for(area.type, bpy.context.mode))
            _drawn_in[pointer], _drawn_header[pointer] = _rect(area), _rect(header)
            rows = shelf_rows(area)
            folded = rows is None
            shelf_empty.sync_view(pointer, win_ptr, rows)
            if folded:
                _pressed.pop((pointer, "empty"), None)
                if _hover.pop((pointer, "empty"), None) == win_ptr and win_ptr not in _hover.values():
                    _cursor(window)
            for action, rect in rects:
                _paint(rect, region, labels[action] if labelled and action != FOLD else None, action, scale,
                       (pointer, action) in _hover, (pointer, action) in _pressed, folded)
            hovered = next(((a, r) for a, r in rects if (pointer, a) in _hover), None)
            if hovered is not None:
                from . import canvas_controls, card_host
                _view = _view or card_host._View()
                action, rect = hovered
                canvas_controls.tip(_view, (rect[0] - region.x, rect[1] - region.y, rect[2], rect[3]),
                                    iface_(FOLD_TIPS[folded] if action == FOLD else TIPS[action]), scale, region.width, region.height)
            draws += 1
            _ensure_input(window)
    except Exception as error:   # A failed pill never breaks the editor's own draw.
        last_error = str(error)
        print("Angelo: asset shelf pills draw:", error)
    finally:
        gpu.state.blend_set('NONE')


def _texture(action):
    """The pill's icon (premultiplied RGBA floats from ``studio_toggle`` / ``flow_open``) as a GPU texture."""
    texture = _icons.get(action)
    if texture is None:
        import gpu
        from . import flow_open, studio_toggle
        size, pixels = ((studio_toggle.ICON_SIZE, studio_toggle.frame_icon(False, studio_toggle.ICON_SIZE))
                        if action == "studio" else (flow_open.ICON_SIZE, flow_open.flow_icon(flow_open.ICON_SIZE)))
        texture = _icons[action] = gpu.types.GPUTexture(
            (size, size), format='RGBA16F', data=gpu.types.Buffer('FLOAT', size * size * 4, pixels))
    return texture


def _paint(rect, region, label, action, scale, hover, pressed, folded=False):
    import blf, gpu
    from . import canvas_rtl, chat_view as canvas
    x, y, w, h = rect[0] - region.x, rect[1] - region.y, rect[2], rect[3]
    radius, edge = h / 2, max(1.0, scale)
    gpu.state.blend_set('ALPHA')
    canvas.shape(x, y - 2 * scale, w, h, SHADOW, radius)
    canvas.shape(x, y, w, h, kit.LINE, radius)
    canvas.shape(x + edge, y + edge, w - 2 * edge, h - 2 * edge, kit.PANEL_HOVER if hover else kit.PANEL, radius - edge)
    if pressed:   # TEAL_SOFT over the fill: never teal-filled (teal fill is one primary action per surface).
        canvas.shape(x + edge, y + edge, w - 2 * edge, h - 2 * edge, kit.TEAL_SOFT, radius - edge)
    if action == FOLD:   # A chevron: up to expand a collapsed shelf, down to collapse it.
        cx, cy, arm, rise = x + w / 2, y + h / 2, 4.5 * scale, (2.5 if folded else -2.5) * scale
        canvas.stroke(cx - arm, cy - rise, cx, cy + rise, kit.TEXT, 1.6 * scale)
        canvas.stroke(cx, cy + rise, cx + arm, cy - rise, kit.TEXT, 1.6 * scale)
        return
    mirrored, icon, cy = canvas_rtl.mirrored(), ICON * scale, y + h / 2
    icon_x = x + (w - icon) / 2 if label is None else (x + w - PAD * scale - icon if mirrored else x + PAD * scale)
    shelf_empty.draw_icon(_texture(action), icon_x, cy - icon / 2, icon, kit.TEXT)
    if label is None:
        return
    font = canvas._font
    blf.size(font, TEXT_SIZE * scale)
    text_x = icon_x - GAP * scale - label_width(label, scale) if mirrored else icon_x + icon + GAP * scale
    blf.position(font, text_x, cy - TEXT_SIZE * scale * 0.35, 0)
    blf.color(font, *kit.TEXT)
    blf.draw(font, canvas_rtl.visual(label))


# -- state ----------------------------------------------------------------------------------------------------
def _area(pointer):
    for window, area in live_windows.window_areas(bpy.context.window_manager):
        if area.session_uid == pointer:
            return window, area
    return None, None


def _redraw(pointer, window=None):
    area = (_area(pointer)[1] if window is None
            else next((a for a in live_windows.areas(window) if a.session_uid == pointer), None))
    if area is not None:
        area.tag_redraw()


def _redraw_windows(area):
    [r.tag_redraw() for r in area.regions if r.type == 'WINDOW']


def sync_header(area, window_pointer, *, pointer=None):
    """Redraw this area's viewport when shelf rows draw after the header moved or hid (Region Overlap)."""
    p = area.session_uid if pointer is None else pointer
    if places.get(p, (None,))[0] != window_pointer:
        return
    header = shelf_header(area)
    if header is None or _drawn_header.get(p) != _rect(header) or _drawn_in.get(p) != _rect(area):
        _redraw_windows(area)


def _cursor(window, kind=None):
    try:
        window.cursor_modal_restore() if kind is None else window.cursor_modal_set(kind)
    except (RuntimeError, TypeError):
        pass


def _forget(pointer, window_pointer=None, *, keep_empty=False):
    place = places.pop(pointer, None)
    _drawn_in.pop(pointer, None)
    _drawn_header.pop(pointer, None)
    for key in [k for k in _hover if k[0] == pointer and not (keep_empty and k[1] == "empty")]:
        _leave(key)
    for key in [k for k in _pressed if k[0] == pointer and not (keep_empty and k[1] == "empty")]:
        _pressed.pop(key, None)
    if not keep_empty:
        shelf_empty.forget(pointer, window_pointer if window_pointer is not None else (place[0] if place else None))


def _leave(key, window=None):
    owner = _hover.pop(key, None)
    if owner is None:
        return
    target = window if window is not None and window.session_uid == owner else _area(key[0])[0]
    if target is not None and owner not in _hover.values():
        _cursor(target)
    _redraw(key[0], target)


def _clear_window(win, window=None, *, drop=False):
    if win is None:
        return
    redraw = None if drop else (lambda p: _redraw(p, window))
    for key in [k for k, owner in _hover.items() if owner == win]:
        _hover.pop(key, None) if drop else _leave(key, window)
    for key in [k for k, owner in _pressed.items() if owner == win]:
        _pressed.pop(key, None)
        if redraw is not None:
            redraw(key[0])
    if not drop:
        return shelf_empty.clear_hover(win, redraw)
    _starting.discard(win)
    gone = [p for p, entry in places.items() if entry[0] == win]
    for p in gone:
        for table in (places, _drawn_in, _drawn_header):
            table.pop(p, None)
    shelf_empty.drop_window(win, gone)


def _ensure_input(window):
    """Start this window's input handler after the draw (an operator never starts inside one)."""
    pointer = window.session_uid
    if pointer in _starting or input_policy.handler_running(window, IDENTITY):
        return
    _starting.add(pointer)

    def start(target):   # The live window (live_windows.deferred waits while it is between screens), or None: gone.
        _starting.discard(pointer)
        if target is None:
            return _clear_window(pointer, drop=True)
        if input_policy.handler_running(target, IDENTITY) or not (any(p[0] == pointer for p in places.values()) or shelf_empty.has_window(pointer)):
            return None
        try:
            with bpy.context.temp_override(window=target):
                bpy.ops.angelo.asset_shelf_add_input('INVOKE_DEFAULT')
        except RuntimeError as error:
            print("Angelo: asset shelf pills input:", error)
        return None
    bpy.app.timers.register(live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(pointer), start), first_interval=0.0)


def _live_area(pointer, window_pointer):
    window, area = _area(pointer)
    return area if window is not None and window.session_uid == window_pointer else None


def current(pointer, window_pointer):
    """Whether ``pointer``'s view stands as it drew (not closed, moved, resized, or its shelf header hidden)."""
    area = _live_area(pointer, window_pointer)
    header = shelf_header(area) if area is not None else None
    return (header is not None and _drawn_in.get(pointer) == _rect(area)
            and _drawn_header.get(pointer) == _rect(header))


def pill_at(window_pointer, x, y):
    """``(area pointer, action)`` of the pill holding (``x``, ``y``), else None; ``"empty"`` hits ``shelf_empty``."""
    for pointer, (window, rects, _labelled, _kind) in list(places.items()):
        for action, rect in (rects if window == window_pointer else ()):
            if rect[0] <= x < rect[0] + rect[2] and rect[1] <= y < rect[1] + rect[3]:
                if current(pointer, window_pointer):
                    return pointer, action
                area = _live_area(pointer, window_pointer)
                _forget(pointer, window_pointer, keep_empty=(area is not None and shelf_rows(area) is not None))
                if area is not None:
                    _redraw_windows(area)
                break
    while (pointer := shelf_empty.hit(window_pointer, x, y)) is not None:
        area = _live_area(pointer, window_pointer)
        rows = shelf_rows(area) if area is not None else None
        if rows is not None and shelf_empty.is_fresh(pointer, _rect(rows)):
            sync_header(area, window_pointer, pointer=pointer)
            return pointer, "empty"
        _forget(pointer, window_pointer) if area is None and pointer in places else shelf_empty.forget(pointer, window_pointer)
    return None


def activate(key, window_pointer):
    """Open what a pill names, after this event (opening a window or switching a tab changes the screen)."""
    pointer, action = key
    place = places.get(pointer)
    if place is None and action != "empty":
        return
    kind = place[3] if place is not None else "3d"

    def run(target):   # The live window (live_windows.deferred waits while it is between screens), or None: gone.
        window, area = _area(pointer)
        window = window or target
        if window is None:
            return None
        if action == "flows":   # Routes by mode itself: Manual's Generation Flows tab, Director's Flows popup.
            opened.append("flows")
            with bpy.context.temp_override(window=window):
                bpy.ops.angelo.show_flows()
            return None
        from . import media_shelf
        if action == FOLD:
            if area is not None:
                media_shelf.set_collapsed(window, area, not collapsed(area))
            return None
        tab = (media_shelf.shelf_kind(window, area) if area is not None else None) or kind
        opened.append(tab)
        with bpy.context.temp_override(window=window):   # The operator reports a failure in the status bar.
            bpy.ops.angelo.open_media_studio('EXEC_DEFAULT', kind=tab.upper())
        return None
    # settle: a pill opens Media Studio or the Flows; a window between screens could already hold it.
    bpy.app.timers.register(live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(window_pointer), run, settle=True),
                            first_interval=0.01)


# -- input ----------------------------------------------------------------------------------------------------
class ANGELO_OT_asset_shelf_add_input(Operator):
    bl_idname = "angelo.asset_shelf_add_input"   # IDENTITY
    bl_label = "Media Studio"
    bl_description = "Media Studio and Generation Flows from this shelf"
    bl_options = {'INTERNAL'} | input_policy.modal_options(bl_idname)   # Auto-save never waits for it (input_policy).

    def invoke(self, context, event):
        self.window = context.window.session_uid
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def cancel(self, _context):
        _clear_window(getattr(self, "window", None), drop=True)

    def modal(self, context, event):
        window = context.window
        if window is None or window.session_uid != self.window:
            return {'PASS_THROUGH'}
        if event.type == 'WINDOW_DEACTIVATE':
            _clear_window(self.window, window)
            return {'PASS_THROUGH'}
        if input_policy.overlay_passes(event, context.window_manager):
            return {'PASS_THROUGH'}
        if not (any(p[0] == self.window for p in places.values()) or shelf_empty.has_window(self.window)):
            _clear_window(self.window, window)
            return {'FINISHED', 'PASS_THROUGH'}   # No pill or empty button in this window: not ours.
        if input_policy.canvas_blocking(window):
            _clear_window(self.window, window)
            return {'PASS_THROUGH'}   # A real tool holds the window.
        over = pill_at(self.window, event.mouse_x, event.mouse_y)
        if event.type in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}:
            for key in [k for k, w in _hover.items() if k != over and w == self.window]:
                _leave(key, window)
            shelf_empty.set_hover(self.window, over, event.mouse_x, event.mouse_y, lambda p: _redraw(p, window))
            if over is not None and over not in _hover:
                _hover[over] = self.window
                _cursor(window, 'HAND')
                _redraw(over[0], window)
            return {'PASS_THROUGH'}
        if event.type == 'LEFTMOUSE':
            if event.value in {'PRESS', 'DOUBLE_CLICK'} and over is not None:
                _pressed[over] = self.window
                _redraw(over[0], window)
                return {'RUNNING_MODAL'}   # Never a brush stroke or a selection behind a pill.
            if event.value == 'RELEASE':
                was = [k for k, w in _pressed.items() if w == self.window]
                for key in was:
                    _pressed.pop(key, None)
                    _redraw(key[0], window)
                if over in was:
                    self.click(over, window)
                return {'RUNNING_MODAL'} if was else {'PASS_THROUGH'}
        if event.type == 'RIGHTMOUSE' and over is not None:
            return {'RUNNING_MODAL'}   # No context menu for what is behind a pill.
        if event.type in {'RET', 'NUMPAD_ENTER'} and event.value == 'PRESS' and over is not None:
            self.click(over, window)
            return {'RUNNING_MODAL'}
        return {'PASS_THROUGH'}

    def click(self, key, window=None):
        _leave(key, window)
        if key[1] == "empty":
            shelf_empty.clear_hover(self.window, lambda p: _redraw(p, window))
        activate(key, self.window)


@persistent
def _load_post(_):
    """A file load drops modal handlers and replaces windows and areas."""
    for table in (places, _drawn_in, _drawn_header, _hover, _pressed, _starting):
        table.clear()


def register():
    bpy.utils.register_class(ANGELO_OT_asset_shelf_add_input)
    if not bpy.app.background:
        for name in ("SpaceView3D", "SpaceImageEditor"):
            space = getattr(bpy.types, name)
            _handlers.append((space, space.draw_handler_add(_draw, (), 'WINDOW', 'POST_PIXEL')))
    app_hooks.add_handler(bpy.app.handlers.load_post, _load_post)


def unregister():
    global _view
    app_hooks.remove_handler(bpy.app.handlers.load_post, _load_post)
    for key in list(_hover):
        _leave(key)
    for space, handler in _handlers:
        space.draw_handler_remove(handler, 'WINDOW')
    _handlers.clear()
    _load_post(None)
    _view = None
    _icons.clear()
    bpy.utils.unregister_class(ANGELO_OT_asset_shelf_add_input)
