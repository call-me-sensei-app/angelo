# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""An Asset Shelf that shows nothing says so, and offers Media Studio (1.0.5).

Evidence: the welcome's "Show my assets" on a fresh profile opened Object mode's shelf as an empty strip with only
"All" and Search, which read as broken (Part F's run 3, 2026-10-23). The shelf's count comes from Angelo's RNA
(``AssetShelf.angelo_shown_count``: the assets its last build listed after its asset poll and catalog tab, before the
name search; ``angelo_list_ready``: its library has finished loading), so the state shows only when it is true, never
while the list is still being read, and never on a build without the count.

One line, centred in the shelf (it is one row tall): Media Studio's spark-frame glyph, "Your generated images and
models appear here" in ``MUTED``, and a teal **Generate in Media Studio** (the Asset Browser's empty-state button,
``asset_browser_states``), which opens Media Studio on the shelf's tab through the shared opener. The shelf's own
Media Studio and Generation Flows pills (``asset_shelf_add``) stay, as in every state. Where the line does not fit, the
message goes and the button stays. ``asset_shelf_add``'s input handler takes the button's clicks (``hit``).

Only Angelo Media Studio's own view says this (``shows_studio``): Angelo's Object-mode shelf on the Angelo Media
Studio tab (or a catalog under it), from every library or that library alone, or on that library's All tab. Any other
empty shelf (a brush shelf, a person's own catalog, Current File, another library) shows no Angelo state at all and
keeps Blender's own empty shelf: there, generating in Media Studio would not fill it.
"""

import bpy

from . import app_hooks, card_kit as kit, media_shelf, ui_tokens as tk
from .ui_text import iface_, join, n_

MESSAGE = n_("Your generated images and models appear here")
GENERATE = n_("Generate in Media Studio")
GLYPH, GAP, PAD, TEXT, BUTTON_TEXT = 20.0, 10.0, 14.0, 13.0, 12.0
# The regions drawn over a view's main region (region overlap): the toolbar, last-operation panel and sidebar. The
# shelf's pills (``asset_shelf_add.OBSTACLES``) keep clear of them.
OBSTACLES = frozenset({'TOOLS', 'HUD', 'UI'})
places = {}   # area pointer -> (window pointer, button rect in window pixels) as last painted.
_generation = {}   # area pointer -> current shelf draw generation (advanced on draw or invalidation).
_painted = {}   # area pointer -> (generation, rows region rect) stamped when ``places`` was painted.
hovered = set()   # Area pointers whose painted button the pointer is over.
_hover_at = {}   # window pointer -> (area pointer, box, x, y, pending) saved empty-button hover for that window.
_retry_hover = set()   # Area pointers awaiting one post-viewport-draw shelf redraw to restore hover after a resize.
tips = {}   # Area pointer -> (what its narrow view cut, the button's window rect) or None, as last drawn.
texts = {}   # area pointer -> whether its message drew beside the button (False: too narrow), as last drawn.
_handlers = []


def empty(shelf):
    """Whether ``shelf`` (an AssetShelf) has finished loading and lists nothing; False on a build without the count."""
    if shelf is None or not getattr(shelf, "angelo_list_ready", False):
        return False
    return getattr(shelf, "angelo_shown_count", -1) == 0


def _loading(shelf):
    """Whether ``shelf`` is an AssetShelf whose library is currently loading (transient async refresh)."""
    return (shelf is not None and hasattr(shelf, "angelo_list_ready")
            and not getattr(shelf, "angelo_list_ready", False))


def _inside(box, x, y):
    return box is not None and box[0] <= x < box[0] + box[2] and box[1] <= y < box[1] + box[3]


def _next_generation(pointer):
    gen = _generation.get(pointer, 0) + 1
    _generation[pointer] = gen
    return gen


def is_fresh(pointer, region_rect=None):
    """Whether ``pointer``'s cached button was painted in the current draw generation (and matches ``region_rect``)."""
    stamp = _painted.get(pointer)
    if stamp is None or stamp[0] != _generation.get(pointer):
        return False
    return region_rect is None or stamp[1] == region_rect


def has_window(window_pointer):
    return any(entry[0] == window_pointer for entry in places.values())


def sync_view(pointer, window_pointer, rows):
    """Reconcile ``pointer``'s empty-button state when ``asset_shelf_add`` draws its viewport: drop cached state when
    the shelf rows are hidden or changed geometry, or queue one shelf redraw if a resize frame deferred hover."""
    if rows is None:
        forget(pointer, window_pointer)
        return
    rect = (rows.x, rows.y, rows.width, rows.height)
    if pointer in places and not is_fresh(pointer, rect):
        forget(pointer, window_pointer)
        return
    if pointer in _retry_hover:
        _retry_hover.discard(pointer)
        seen = _hover_at.get(window_pointer)
        if seen is not None and seen[0] == pointer and is_fresh(pointer, rect):
            rows.tag_redraw()


def shows_studio(shelf_idname, library, tab, studio_library, studio_paths):
    """Whether a shelf (its ``bl_idname``, ``asset_library_reference`` and ``active_catalog_path``) shows Angelo Media
    Studio's assets: Angelo's shelf on a ``studio_paths`` catalog (or under one) from every library or the Angelo Media
    Studio library (``studio_library``, its name in the Preferences), or on that library's All tab. Pure."""
    if shelf_idname != media_shelf.ANGELO_AST_object_assets.__name__ or not studio_library:
        return False
    if not tab:
        return library == studio_library
    under = any(path and (tab == path or tab.startswith(path + "/")) for path in studio_paths)
    return under and library in ('ALL', studio_library)


def owns(shelf):
    """Whether this state takes the place of Blender's own empty-shelf hint on ``shelf`` (the shelf type's
    ``angelo_own_empty_state``, asked by Blender when a build lists nothing): on Angelo Media Studio's own view."""
    try:
        return _studio_view(shelf)
    except Exception as error:   # Asked from Blender's build: never breaks it; Blender's hint shows instead.
        print("Angelo: shelf empty state ownership:", error)
        return False


def _studio_view(shelf):
    paths = [media_shelf.studio_tab_path(), *media_shelf.studio_catalogs().values()]
    return shows_studio(getattr(shelf, "bl_idname", ""), getattr(shelf, "asset_library_reference", ""),
                        getattr(shelf, "active_catalog_path", ""), media_shelf.library_name(), paths)


def layout(width, height, text_width, button_text_width, scale):
    """``(glyph x or None, text x or None, button rect)`` in region pixels, the line centred. What gives way where the
    view is narrow, in order: the message, then the glyph, then the button's width (its label is shortened to fit,
    ``label``): the button never leaves the view (uiux CW-5: at 1024 x 700 and 2x it ran past both views). Pure."""
    room = max(0.0, width - 2 * PAD * scale)
    glyph = (GLYPH + GAP) * scale
    button_w = button_text_width + 2 * PAD * scale
    button_h = tk.BUTTON_HEIGHT_SMALL * scale
    show_text = glyph + text_width + GAP * scale + button_w <= room
    show_glyph = show_text or glyph + button_w <= room
    if not show_glyph:
        button_w = min(button_w, room)
    lead = (glyph if show_glyph else 0) + ((text_width + GAP * scale) if show_text else 0)
    x = max(PAD * scale, (width - lead - button_w) / 2)
    return (x if show_glyph else None, x + glyph if show_text else None,
            (x + lead, (height - button_h) / 2, button_w, button_h))


def tip_text(message, caption, message_shown, caption_whole):
    """The tooltip for what a narrow view cut (the message it dropped, the label it shortened), whole; None when
    nothing was cut."""
    parts = ([] if message_shown else [message]) + ([] if caption_whole else [caption])
    return join(parts, "\n") or None


def label(text, width, measure):
    """``text`` as the button draws it in ``width`` pixels of label room: whole, or shortened with an ellipsis."""
    from . import canvas_rtl
    return canvas_rtl.elide(text, measure, width)


def hit(window_pointer, x, y):
    """The area pointer whose empty-state button was painted in the current draw generation and holds window pixel
    (``x``, ``y``) in this window, else None."""
    for pointer, (window, rect) in places.items():
        if window == window_pointer and _inside(rect, x, y) and is_fresh(pointer):
            return pointer
    return None


def set_hover(window_pointer, over, x, y, redraw):
    """Update ``window_pointer``'s empty-button hover from ``asset_shelf_add``'s modal move. Never touches another
    window's record. While a refresh hid the painted button (``pending``), in-bounds motion keeps and updates the
    hover-only record without highlighting or enabling clicks; leaving or moving to another control drops it."""
    prev = _hover_at.get(window_pointer)
    prev_area = prev[0] if prev is not None else None
    if over is not None and over[1] == "empty":
        target = over[0]
        place = places.get(target)
        box = place[1] if place is not None and place[0] == window_pointer else (
            prev[1] if prev is not None and prev[0] == target else None)
        _hover_at[window_pointer] = (target, box, x, y, False)
        if prev_area is not None and prev_area != target and prev_area in hovered:
            hovered.discard(prev_area)
            redraw(prev_area)
        if target not in hovered:
            hovered.add(target)
            redraw(target)
        return
    if prev is not None and prev[4] and over is None and _inside(prev[1], x, y):
        _hover_at[window_pointer] = (prev[0], prev[1], x, y, True)
        return
    _hover_at.pop(window_pointer, None)
    if prev_area is not None and prev_area in hovered:
        hovered.discard(prev_area)
        redraw(prev_area)


def suspend_hover(pointer, window_pointer=None):
    """Clear the painted button during an async library refresh while keeping a hover-only record for it."""
    place = places.pop(pointer, None)
    _painted.pop(pointer, None)
    _generation.pop(pointer, None)
    _retry_hover.discard(pointer)
    texts.pop(pointer, None)
    tips.pop(pointer, None)
    hovered.discard(pointer)
    win = window_pointer if window_pointer is not None else (place[0] if place is not None else None)
    seen = _hover_at.get(win)
    if seen is not None and seen[0] == pointer:
        box = seen[1] if seen[1] is not None else (place[1] if place is not None else None)
        if box is not None:
            _hover_at[win] = (pointer, box, seen[2], seen[3], True)
        else:
            _hover_at.pop(win, None)


def restore_hover(pointer, window_pointer, box, valid):
    """Check ``window_pointer``'s saved hover against the draw context's area (``valid``) and repainted ``box``.
    Looks up by window first so an unhovered shelf never walks live windows or areas. If the viewport has not yet
    redrawn on a resize frame while the pointer stays inside ``box``, queue one post-viewport-draw retry."""
    _retry_hover.discard(pointer)
    seen = _hover_at.get(window_pointer)
    if seen is None or seen[0] != pointer:
        return
    if not valid():
        hovered.discard(pointer)
        if _inside(box, seen[2], seen[3]):
            _retry_hover.add(pointer)
        return
    if _inside(box, seen[2], seen[3]):
        _hover_at[window_pointer] = (pointer, box, seen[2], seen[3], False)
        hovered.add(pointer)
    else:
        _hover_at.pop(window_pointer, None)
        hovered.discard(pointer)


def clear_hover(window_pointer, redraw=None):
    """Drop ``window_pointer``'s hover and saved hover record (deactivation, blocking tool, or click)."""
    seen = _hover_at.pop(window_pointer, None)
    if seen is not None:
        _retry_hover.discard(seen[0])
        if seen[0] in hovered:
            hovered.discard(seen[0])
            if redraw is not None:
                redraw(seen[0])


def drop_window(window_pointer, areas=()):
    """Drop every shelf-empty record owned by a closed or torn-down window."""
    clear_hover(window_pointer)
    gone = set(areas) | {p for p, entry in places.items() if entry[0] == window_pointer}
    for pointer in gone:
        places.pop(pointer, None)
        _painted.pop(pointer, None)
        _generation.pop(pointer, None)
        _retry_hover.discard(pointer)
        texts.pop(pointer, None)
        tips.pop(pointer, None)
        hovered.discard(pointer)


def forget(pointer, window_pointer=None):
    """Drop what ``pointer``'s view recorded: it shows no empty state, or is not as it stands (``asset_shelf_add``)."""
    place = places.pop(pointer, None)
    _painted.pop(pointer, None)
    _generation.pop(pointer, None)
    _retry_hover.discard(pointer)
    texts.pop(pointer, None)
    tips.pop(pointer, None)
    hovered.discard(pointer)
    win = window_pointer if window_pointer is not None else (place[0] if place is not None else None)
    if win is not None:
        seen = _hover_at.get(win)
        if seen is not None and seen[0] == pointer:
            _hover_at.pop(win, None)
    else:
        for win in [w for w, seen in _hover_at.items() if seen[0] == pointer]:
            _hover_at.pop(win, None)


def _draw():
    area, region, window = bpy.context.area, bpy.context.region, bpy.context.window
    if area is None or region is None or window is None or region.type != 'ASSET_SHELF':
        return
    from . import asset_shelf_add
    pointer, win_ptr = area.session_uid, window.session_uid
    asset_shelf_add.sync_header(area, win_ptr, pointer=pointer)
    gen = _next_generation(pointer)
    shelf = getattr(bpy.context, "asset_shelf", None)
    if not empty(shelf):
        seen = _hover_at.get(win_ptr)
        if (seen is not None and seen[0] == pointer and _loading(shelf)
                and asset_shelf_add.shown(region) and not asset_shelf_add._covered(area) and _studio_view(shelf)):
            suspend_hover(pointer, win_ptr)
        else:
            forget(pointer, win_ptr)
        return
    if not asset_shelf_add.shown(region) or asset_shelf_add._covered(area) or not _studio_view(shelf):
        forget(pointer, win_ptr)
        return
    import gpu
    from . import canvas_rtl, chat_view as canvas
    try:
        with tk.themed():   # Follow Blender's Asset Shelf background in Light and Dark themes.
            scale = canvas.ui_scale()
            message, caption = iface_(MESSAGE), canvas_rtl.visual(iface_(GENERATE))
            text_w = canvas.measure(message, TEXT, scale=scale) * scale
            label_w = canvas.measure(caption, BUTTON_TEXT, scale=scale) * scale
            glyph_x, text_x, rect = layout(region.width, region.height, text_w, label_w, scale)
            if rect[2] > 0:   # No room at all: no button, so no zero-wide target either (NIT-4).
                box = (region.x + rect[0], region.y + rect[1], rect[2], rect[3])
                restore_hover(pointer, win_ptr, box,
                              lambda: asset_shelf_add.shown(region) and not asset_shelf_add._covered(area))
            else:
                forget(pointer, win_ptr)
                texts[pointer] = False
                return
            cy = region.height / 2
            # Blender leaves out its own "No assets in this catalog." here (``owns``, the shelf type's
            # angelo_own_empty_state): nothing is painted over it, so the shelf keeps its theme's look (the review of
            # a0c5bef5904, S2).
            if glyph_x is not None:
                draw_icon(asset_shelf_add._texture("studio"), glyph_x, cy - GLYPH * scale / 2, GLYPH * scale, kit.MUTED)
            gpu.state.blend_set('ALPHA')
            import blf
            font = canvas._font
            if text_x is not None:
                blf.size(font, TEXT * scale)
                blf.position(font, text_x, cy - TEXT * scale * 0.35, 0)
                blf.color(font, *kit.MUTED)
                blf.draw(font, canvas_rtl.visual(message))
            x, y, w, h = rect
            canvas.shape(x, y, w, h, kit.TEAL_HOVER if pointer in hovered else kit.TEAL, h / 2)
            blf.size(font, BUTTON_TEXT * scale)
            blf.position(font, x + PAD * scale, cy - BUTTON_TEXT * scale * 0.35, 0)
            blf.color(font, *kit.INK)
            shown = label(caption, w - 2 * PAD * scale, lambda value: canvas.measure(value, BUTTON_TEXT, scale=scale) * scale)
            blf.draw(font, shown)
            places[pointer] = (win_ptr, box)
            _painted[pointer] = (gen, (region.x, region.y, region.width, region.height))
            texts[pointer] = text_x is not None
            asset_shelf_add._ensure_input(window)
            # What the narrow view left out, whole, in the window's own tooltip beside the button (``_tip_for``): inside
            # this short region it could only cover the button it explains, and above it the view's toolbar, sidebar and
            # the shelf's own pills cover a tooltip drawn in the view (uiux CW-5's audit of a0c5bef5904 and 73a2f152c67).
            cut = tip_text(message, caption, text_x is not None, shown == caption)
            tips[pointer] = (cut, box) if cut else None
            # A passive hover tip, so Preferences > Interface > Tooltips decides, as for every other canvas
            # (canvas_controls.hover_tip; review r4 MUST-1).
            if cut and pointer in hovered and _tooltips_on():
                _tip_for(window, (x, y, w, h), box, cut, scale, region)
    except Exception as error:   # The shelf's own draw never breaks for this.
        forget(pointer, win_ptr)
        print("Angelo: shelf empty state draw:", error)
    finally:
        gpu.state.blend_set('NONE')


def draw_icon(texture, x, y, size, color):
    """Draw a premultiplied icon texture tinted by ``color`` so white-baked glyphs read in both Light and Dark themes."""
    import gpu
    from gpu_extras.batch import batch_for_shader
    shader = gpu.shader.from_builtin('IMAGE_COLOR')
    quad = {"pos": [(x, y), (x + size, y), (x + size, y + size), (x, y + size)],
            "texCoord": [(0, 0), (1, 0), (1, 1), (0, 1)]}
    batch = batch_for_shader(shader, 'TRIS', quad, indices=[(0, 1, 2), (0, 2, 3)])
    gpu.state.blend_set('ALPHA_PREMULT')
    shader.bind()
    shader.uniform_sampler("image", texture)
    shader.uniform_float("color", color)
    batch.draw(shader)
    gpu.state.blend_set('ALPHA')


def _tooltips_on():
    from . import canvas_controls
    return canvas_controls.tooltips_on()


def _tip_for(window, rect, box, text, scale, region):
    """Ask ``window``'s own tooltip to show ``text`` for the button at ``box`` (window pixels; ``rect`` in this region)
    on this draw of its region. Nothing is kept between draws: a draw of the region that does not ask again closes it
    (renew or close, wm_tooltip.cc; the review of 6254b053a1c, MUST-2 and SHOULD-1). Without the window's tooltip
    (a build without it), a bubble in this region instead: it covers the button, but says what was cut (NIT-3)."""
    from . import canvas_controls, window_tips
    if window_tips.window_tip(window, box, text):
        return
    from .card_host import _View
    canvas_controls.tip(_View(), rect, text, scale, region.width, region.height, allow_window=False)


@bpy.app.handlers.persistent
def _load_post(_):
    """A file load replaces windows and areas: nothing recorded for the old ones is kept (the review of 6254b053a1c,
    MUST-2)."""
    for table in (places, _generation, _painted, tips, texts, hovered, _hover_at, _retry_hover):
        table.clear()


def register():
    if not bpy.app.background:
        for name in ("SpaceView3D", "SpaceImageEditor"):
            space = getattr(bpy.types, name)
            _handlers.append((space, space.draw_handler_add(_draw, (), 'ASSET_SHELF', 'POST_PIXEL'), 'ASSET_SHELF'))
    app_hooks.add_handler(bpy.app.handlers.load_post, _load_post)


def unregister():
    for space, handler, region_type in _handlers:
        space.draw_handler_remove(handler, region_type)
    _handlers.clear()
    app_hooks.remove_handler(bpy.app.handlers.load_post, _load_post)
    _load_post(None)
