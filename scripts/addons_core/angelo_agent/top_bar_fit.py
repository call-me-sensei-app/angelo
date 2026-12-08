# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Top-bar buttons as wide as their label in the current language: Chat, Studio, Flows, the engine and the mode menu.

Blender sizes a header button from its own estimate, which clipped Angelo's custom-icon buttons (1.0.5: Director's
*Flows* drew as "Flo…" even in a wide window), and a translated label is often longer than the English one. Each
button is drawn in a row whose width is measured from the label it shows now (``chat_toggle.button_units``: icon,
label, padding), so no language clips it. What was fitted is recorded per window (``widths``) for the GUI check.
"""

widths = {}   # window session number -> {name: (label, units, unit)}, as last drawn.
rooms = {}    # window session number -> {"level", "left", "right", "width"} in pixels, as last decided (GUI suites).
# The scene and view layer selectors at the right (template_ID: browse 1.6 units, the name 5, New and Delete one each;
# the view layer's browse one unit less), in UI units as drawn (2.2.0 GUI calibration, test_blender_workspace_tabs).
SELECTOR_UNITS, VIEW_LAYER_UNITS = 8.6, 7.6
# What gives way first when the top bar lacks room, least important first. Studio and Flows are permanent: they only
# ever lose their label (level 3), never their button, whatever the width, scale or language (maintainer, 1.0.5).
# In less still, Blender's menus fold into its collapsed menu (MENUS_FOLDED), then the mode menu shows its icon alone
# (MODE_ICON: the mode's name is Angelo's own, so it goes after Blender's menus), and last the scene selector narrows,
# its name shortened (its tooltip names it; SELECTOR_NARROW). 2.2.0 review T-S2: at 1024 x 700 and Resolution Scale 2
# or 4 the right side covered Blender's menus ("Ren", or none at all). Then the scene selector is a scene button whose
# menu lists the scenes (SCENE_MENU; review N1: at 1280 x 775 and Resolution Scale 4 "+" was cut). Last, the tab row's
# active tab is shortened to the room left, its name in its tooltip, or goes behind "+N" too (TAB_SHORT:
# template_ID_tabs does it by itself, so nothing here draws differently; review T-S4).
(FULL, CHAT_SHORT, NO_VIEW_LAYER, STUDIO_ICONS, CHAT_ICON, MENUS_FOLDED, MODE_ICON, SELECTOR_NARROW, SCENE_MENU,
 TAB_SHORT) = range(10)
NARROW_SELECTOR_UNITS = 3   # The scene selector at SELECTOR_NARROW: its search's icon and the start of its name.
ICON_UNITS = 1.0   # An icon-only header button is drawn one UI unit wide (UI_UNIT_X) at its row's left.
# Between a header's root items, Blender's layout puts its template spacing (about a quarter unit,
# interface_layout.cc), and ``layout.separator()`` adds its own (review N2: the model had no gaps).
ITEM_GAP, SEPARATOR = 0.25, 0.3
HEADER_PAD = 0.2   # A header region's own margin at each end of its buttons (4 px at the UI scale), in UI units.
REGION_ROUND = 0.025   # region_rect_recursive (area.cc:1779) adds + 0.5f * UI_SCALE_FAC to header width.
# An icon-only button's row: the icon and a quarter unit, which with the layout's own quarter unit between items
# (ITEM_GAP) keeps them as far apart as Blender's header icons. 2.2.0 review T-S4: a label's padding (1.75 units)
# around each icon left the narrowest bar wider than the window.
ICON_ROW_UNITS = 1.25


def scene_with_uid(scenes, uid):
    """The scene of ``scenes`` whose ``session_uid`` is ``uid``, or None: what the top bar's scene menu picks, never
    by name (a linked scene can share a local scene's name)."""
    return next((scene for scene in scenes if scene.session_uid == uid), None)


def drawn_units(label, units):
    """How wide a button drawn in a ``fitted_row`` of ``units`` is on screen: the row's width with a label, one unit
    without (Blender does not stretch an icon-only button to its row; the row keeps its width as the gap before the
    next). The chat hint's arrow and the GUI suites aim at the button as drawn: a 1.75-unit rectangle around a one-unit
    icon put the arrow 7 px right of the Chat button (2.2.0 i18n run, test_blender_chat_hint)."""
    return units if label else min(units, ICON_UNITS)


def compact(context, director, labels):
    """The top bar's compaction level (FULL .. CHAT_ICON): the lowest whose measured widths fit the window.

    ``labels`` holds the full labels: chat (with its shortcut), chat_short, studio, flows and (Director) engine. The
    left side is Blender's menus and, in Manual, what the tab row needs at least (``left_width``); the right side
    Angelo's buttons, the mode
    menu and the scene (and in Manual the view layer) selectors, all measured at the widget font. At UI scale 2 the
    full labels pushed the right-hand region over the workspace tabs (1.0.5 review: "UV Editinc"). The other tabs are
    not reserved: the tab row puts what does not fit behind "+N" (template_ID_tabs), and reserving every tab
    (fifteen in Manual) left Studio and Flows
    without their labels in every window and language (2.2.0, test_blender_studio_discoverability)."""
    import blf
    from bpy.app.translations import pgettext_iface
    if context.window is None:
        return FULL
    system = context.preferences.system
    unit = round(18.0 * system.ui_scale) + 2 * system.pixel_size
    blf.size(0, context.preferences.ui_styles[0].widget.points * system.ui_scale)

    def text(value):
        return blf.dimensions(0, value)[0]

    def button(label):
        return label_units(context, (label,))[0] * unit
    workspace = None if director else getattr(context.window.workspace, "name", "")
    lefts = left_widths(text, menu_labels(), workspace, unit, len(context.blend_data.workspaces))
    widths = right_widths(button, labels, director, unit)
    level = level_for(lefts, widths, context.window.width)
    pointer = context.window.session_uid   # A new record each time (a suite keeps the last one it read).
    room = rooms[pointer] = dict(rooms.get(pointer, {}), level=level, left=round(lefts[level]),
                                 right=round(widths[level]), width=context.window.width)
    region = context.region   # Each side as the last layout sized it, for the GUI suites to hold the model to.
    if region is not None and region.type == 'HEADER':
        room["right_drawn" if region.alignment == 'RIGHT' else "left_drawn"] = region.width
    return level


def level(context):
    """The top bar's compaction level for this window now (``compact`` with the labels the right side draws). Both
    regions ask it, because it depends only on the window: the left region is laid out before the right one, and a
    redraw the right side asks of it while drawing is ignored (``RGN_DRAWING``), so a level the left side read from
    the right side's last draw folded the menus one layout late, covered after a resize (2.2.0 review T-S3)."""
    from . import director
    active = director.is_director(context.window)
    return compact(context, active, director.topbar_labels(context, active))


def menus_folded(context):
    """Whether the top bar's left side shows Blender's menus folded into its collapsed menu, decided now for this
    window (``level``; read by ``TOPBAR_HT_upper_bar.draw_left`` and Director's left side)."""
    return context.window is not None and level(context) >= MENUS_FOLDED


def menu_labels():
    """The labels of the menus Blender's top bar draws after its application menu, as drawn (translated), from the
    menu that draws them (``TOPBAR_MT_editor_menus.menus``: Project too, while a project is open)."""
    import bpy
    from bpy.app.translations import pgettext_iface
    from bl_ui.space_topbar import TOPBAR_MT_editor_menus
    return [pgettext_iface(getattr(bpy.types, idname).bl_label) for idname in TOPBAR_MT_editor_menus.menus()
            if hasattr(bpy.types, idname)]


def left_width(text, menus, workspace, unit, count=1, active_tab=True):
    """The top bar's left side in pixels, as ``template_ID_tabs`` (interface_template_id.cc) needs it at least: the
    application menu and ``menus`` (an aligned row: ``text`` measures a label), the gaps around the row, and, when
    ``workspace`` names one, the active workspace's tab (its name and a unit), the "+N" button (its label, padding
    and menu arrow; reserved as the C++ reserves it, "+" and the number of all ``count`` tabs, 2.2.0 review N-a) and
    the add button, with the half unit the row keeps free. Every other tab gives way to Angelo's labels (Blender's tab
    row shows the tabs that fit whole, the rest behind "+N"). ``active_tab`` False: what the row needs once its
    active tab, too, gives way (TAB_SHORT)."""
    width = 1.5 * unit + sum(text(name) + unit for name in menus) + unit
    if workspace is None:
        return width
    tab = text(workspace) + unit if active_tab else 0
    return width + tab + text("+%d" % max(1, count)) + 2 * unit + unit + 0.5 * unit


def left_widths(text, menus, workspace, unit, count=1):
    """Level -> the left side's width: ``left_width``, with Blender's menus folded into one collapsed-menu unit from
    MENUS_FOLDED on, and at TAB_SHORT without the active tab (the least the tab row shrinks to)."""
    full, folded = left_width(text, menus, workspace, unit, count), left_width(text, (), workspace, unit, count) + unit
    lefts = {level: folded if level >= MENUS_FOLDED else full for level in range(TAB_SHORT)}
    lefts[TAB_SHORT] = left_width(text, (), workspace, unit, count, active_tab=False) + unit
    return lefts


def right_widths(button, labels, director, unit):
    """Level -> the right side's width in pixels at that compaction (``button(label)``: a fitted button's width)."""
    widths = {}
    for level in range(TAB_SHORT + 1):
        chat = labels["chat"] if level < CHAT_SHORT else labels["chat_short"] if level < CHAT_ICON else ""
        studio_flows = ("", "") if level >= STUDIO_ICONS else (labels["studio"], labels["flows"])
        if "engine" in labels:   # Director's engine switcher gives way with Studio and Flows (icon only).
            studio_flows += ("" if level >= STUDIO_ICONS else labels["engine"],)
        selectors = 1 if director or level >= NO_VIEW_LAYER else 2
        mode = ICON_UNITS * unit if level >= MODE_ICON else max(6 * unit, button(labels.get("mode", "")))
        selector = (ICON_UNITS if level >= SCENE_MENU else NARROW_SELECTOR_UNITS if level >= SELECTOR_NARROW
                    else SELECTOR_UNITS)
        items = 1 + len(studio_flows) + 1 + selectors   # Chat, Studio, Flows (and the engine), the mode, selectors.
        view_layer = VIEW_LAYER_UNITS * unit if selectors == 2 else 0
        widths[level] = (sum(button(label) if label else ICON_ROW_UNITS * unit for label in (chat,) + studio_flows)
                         + mode + selector * unit + view_layer
                         + (items * ITEM_GAP + SEPARATOR + 2 * HEADER_PAD + REGION_ROUND) * unit)
    return widths


def level_for(left, widths, width):
    """The least compaction whose right side fits beside the left side (``left``: its width, or level -> width) in a
    window ``width`` wide (the last level in none)."""
    lefts = left if isinstance(left, dict) else {level: left for level in widths}
    return next((level for level, right in sorted(widths.items()) if lefts[level] + right <= width), max(widths))


def label_units(context, labels):
    """``(units, unit)``: the width in UI units the widest of ``labels`` needs beside an icon, and the UI unit in
    pixels, at the current UI scale and widget font."""
    import blf
    from .chat_toggle import button_units
    system = context.preferences.system
    unit = round(18.0 * system.ui_scale) + 2 * system.pixel_size   # UI_UNIT_X (wm_window.cc).
    if not any(labels):   # Icon only.
        return ICON_ROW_UNITS, unit
    blf.size(0, context.preferences.ui_styles[0].widget.points * system.ui_scale)
    return max(button_units(blf.dimensions(0, label)[0], unit) for label in labels), unit


def fitted_row(layout, context, name, label, also=(), minimum=0.0):
    """A row as wide as ``label`` needs (and every label in ``also`` that the same button can show, so it never
    changes width), at least ``minimum`` units. Draw the button into the returned row."""
    units, unit = label_units(context, (label,) + tuple(also))
    units = max(units, minimum)
    row = layout.row()
    row.ui_units_x = units
    if context.window is not None:
        widths.setdefault(context.window.session_uid, {})[name] = (label, units, unit)
    return row


def menu_units(context, label):
    """A header menu's width in UI units for ``label`` beside an icon: Blender's estimate (text + 1.1 units: the
    menu's 0.75 text and 0.35 icon padding in a header) plus a quarter unit, so the label is never clipped and stays
    beside its icon (a menu draws its label centred in the button)."""
    import blf
    system = context.preferences.system
    unit = round(18.0 * system.ui_scale) + 2 * system.pixel_size
    blf.size(0, context.preferences.ui_styles[0].widget.points * system.ui_scale)
    return blf.dimensions(0, label)[0] / unit + 1.35


def widget_text(context, labels):
    """``(widths, unit)``: each of ``labels``' width in pixels at the widget font and UI scale (what a header button
    or menu of Blender's own draws its label at), and the UI unit in pixels."""
    import blf
    system = context.preferences.system
    unit = round(18.0 * system.ui_scale) + 2 * system.pixel_size
    blf.size(0, context.preferences.ui_styles[0].widget.points * system.ui_scale)
    return [blf.dimensions(0, label)[0] for label in labels], unit
