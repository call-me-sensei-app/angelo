# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The chat bar's + menu shows every feature without scrolling, drawn in a windowed Angelo in Director Mode, with the
app's own fonts and catalogues (doc/angelo/agent_chat.rst, "The + menu"; 1.0.8).

1.0.8 regression this pins: at a 1440 x 900 screen the menu showed 10 of its 19 features, 6 once a group had been
opened. Real default startup and real input (``Window.event_simulate``). Two kinds of check:

* Drawn, at the window each run is started with (the manifest's variants: 1440 x 875 and 1280 x 775, a 1440 x 900
  and a 1280 x 800 screen less the menu bar; the run fails if the window is not that size), in English, German,
  Japanese and Swedish (Swedish has the least room to spare): a click on + opens the menu at its top level, and every
  feature the top level shows (``chat_destinations.shown()``) has a hit wholly inside the menu with nothing scrolled
  (``qa_plus_menu.fold``), each captured.
* Every group's page (Base meshes, Generation Flows, …) at the top, middle and end of its list: no text crosses from
  the list into the page's header, its pinned toggles, the strip or the footer (qa_plus_menu.crossings: the text's
  visible part, clipped as drawn), captured for the base meshes.
* The keyboard, in English: Tab reaches every feature, Return on Generation Flows opens its page, Esc goes back and
  Esc again closes the menu.
* Laid out at the common laptop sizes and a small window, in every language: the window cannot be resized from
  Python, so the top level is laid out by the draw's own code (``chat_add_draw.top_level``: the canvas's fonts, the
  current language's catalogues) for the chat of a 1440 x 875, a 1280 x 775 and a 1024 x 700 window, at the
  interface scales in ``SCALES``, sized from this window's own layout (the chat's share of the width, the rows above
  and below it); in all 21 languages: every feature placed in view, its own tile or its collapsed section's
  (``chat_add_layout.fit``, 2.2.0: at 1024 x 700 the Model tile was below the fold), nothing scrolled, the menu inside
  the chat, every title whole and within its tile; the full grid, nothing collapsed, at 1440 x 875 and 1280 x 775.
* At 1024 x 700 the keyboard opens Generation Flows through its collapsed section: Return on the section's tile opens
  its page, Return on Flows opens Flows, and Esc goes back to the section's page, then the top, then closes.

* Beyond the promise (Resolution Scale 2 and 4 at 1024 x 700, 1280 x 775 and the default window; 2.2.0: at 4 the
  menu was a sliver past the chat's top and no feature could be reached), in English, German and Arabic: the menu is
  inside the chat with a whole row of tiles in view; real wheel steps reach the end of its list with the last tile
  whole; Generation Flows is reached as a person does (``qa_plus_menu.step``: its collapsed section's page first) with
  a row of its page in view; each captured. A failed run captures the window and what the chat drew.

Run through ``run_native_suites.py --gui --include test_blender_plus_menu_fold`` (its variants: ``@w1440``,
``@w1280``, ``@w1024``, ``@default``, ``@w1024s125``, ``@w1024s2``, ``@w1024s4``, ``@w1280s2``, ``@w1280s4``, ``@s2``,
``@s4``); check each run's ``plus-menu-fold.json`` for ``success`` and ``phase == "complete"``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

import bpy

from angelo_agent import product_env  # noqa: E402  (bundled add-on path)

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2] / "scripts/angelo"))
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_input  # noqa: E402  (synthetic clicks)
import qa_look  # noqa: E402  (interface language and scale, restored on exit)
import qa_plus_menu  # noqa: E402  (the + menu's fold, read from the chat's canvas state)
from i18n import languages  # noqa: E402
import qa_hit
from test_native_menu_marked_words import marked_words_whole

product_env.clear("DISABLE_DEFAULT_CHAT")
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-plus-menu-fold"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "plus-menu-fold.json"
prefs = bpy.context.preferences
START_LOOK = qa_look.current()
prefs.use_preferences_save = False
prefs.view.show_splash = False
DRAWN = ("en_US", "de_DE", "ja_JP", "sv_SE")
# A Resolution Scale this run draws at (the manifest's scaled variants: ANGELO_PLUS_MENU_SCALE), else the person's 1.
SCALE = float(os.environ.get("ANGELO_PLUS_MENU_SCALE") or 1.0)
if SCALE != 1.0:
    DRAWN = ("en_US", "de_DE", "ar_EG")   # Left to right, the longest words, right to left.
# The window this run was started at (the manifest's variants: ANGELO_PLUS_MENU_WINDOW = "1440x875"), else None.
REQUESTED = tuple(int(v) for v in os.environ["ANGELO_PLUS_MENU_WINDOW"].split("x")) \
    if os.environ.get("ANGELO_PLUS_MENU_WINDOW") else None
TAG = ("%dx%d" % REQUESTED if REQUESTED else "default") + ("" if SCALE == 1.0 else "-s%g" % SCALE)
# Beyond the promise (doc/angelo/agent_chat.rst, "Small windows and large interface scales"): the list scrolls with a
# fold cue, inside the chat, nothing cut. The promise: 1024 x 700 up to 1.25, the larger windows up to 1.5.
BEYOND = SCALE > (1.25 if REQUESTED and REQUESTED[0] <= 1024 else 1.5)
LAID_OUT = ("en_US",) + tuple(language.locale for language in languages.LANGUAGES)
WINDOWS = ((1440, 875), (1280, 775), (1024, 700))
# Interface scales the sweep lays each window out at besides the person's (Resolution Scale on top of the display's):
# where the full grid has no room, sections collapse into tiles (chat_add_layout.fit) and nothing scrolls. 1.5 at
# 1024 x 700, and 2 anywhere, leave too little room for any launcher with words (2.2.0 measurements): not promised.
SCALES = {(1440, 875): (1.0, 1.25, 1.5), (1280, 775): (1.0, 1.25, 1.5), (1024, 700): (1.0, 1.25)}
# Beyond the promise (2.2.0, Resolution Scale 2 and 4): laid out too, in every language, for what holds at any size:
# every feature has a control, the menu is inside the chat, and no line ends inside a word.
BEYOND_SCALES = (2.0, 4.0)
# At these the full grid fits: nothing collapses, every feature is one click (1.0.8's promise, kept).
FULL_GRID = {"1440x875@1", "1280x775@1"}
state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [], "drawn": {}, "laid_out": {},
         "queue": list(DRAWN)}
checks = state["checks"]
started = time.monotonic()


def window():
    return bpy.context.window_manager.windows[0]


def chat():
    from angelo_agent import console
    area = next((a for a in window().screen.areas if console.is_chat(a)), None)
    return area, (next(r for r in area.regions if r.type == 'WINDOW') if area else None)


def view():
    from angelo_agent import chat_view
    area, _ = chat()
    return chat_view._views.get(area.session_uid, {}) if area else {}


def chat_region_height():
    """The chat's height in the canvas's layout units (region pixels over its scale), or None before it exists."""
    from angelo_agent import chat_view
    _, region = chat()
    return region.height / chat_view.ui_scale() if region else None


def hit_point(action, value=None):
    _, region = chat()
    rect = next((r for r, a, v in view().get("popup_hits", []) + view().get("hits", [])
                 if a == action and (value is None or v == value)), None)
    from qa_input import chat_point   # The chat's points as window pixels (its scale, right to left mirrored).
    return None if rect is None else chat_point(region, rect)


def key(kind):
    """A key press over the chat, as a person's keyboard sends it while the menu is open."""
    x, y = (int(v) for v in hit_point("attach"))   # Over the open menu, above the composer's + (as feedback_gui).
    y += 80
    for value in ('PRESS', 'RELEASE'):
        window().event_simulate(type=kind, value=value, x=x, y=y)


def wheel(rect, kind):
    """One wheel step over the middle of ``rect`` (the chat's layout units), as a mouse sends it."""
    x, y = (int(v) for v in qa_input.chat_point(chat()[1], (rect[0], rect[1], rect[2], rect[3])))
    for value in ('PRESS', 'RELEASE'):
        window().event_simulate(type=kind, value=value, x=x, y=y)


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))


def language(locale):
    available = {item.identifier for item in prefs.view.bl_rna.properties["language"].enum_items}
    if locale not in available:
        raise AssertionError("this build offers no %s interface" % locale)
    qa_look.apply(language=locale)


def chat_sizes():
    """The chat's (width, height) in a window of each size in ``WINDOWS``, from this window's own layout: the chat's
    share of the window's width, and the window's height less what sits above and below the chat."""
    from angelo_agent import chat_view
    w = window()
    _, region = chat()
    # Window sizes are the screen's points; the canvas lays out region pixels / its scale. A point is the display's
    # own scale in pixels: the Retina pixel size on macOS, the DPI's on Linux and Windows (a 150% display at 144 dpi),
    # which is the interface scale less the person's own Resolution Scale. Counting a point as one pixel shrank each
    # window by that factor off scale 1 (Xvfb at 100 dpi: 1.04, and every feature fell out at 144 dpi).
    scale = chat_view.ui_scale()
    pixels = prefs.system.ui_scale / (prefs.view.ui_scale or 1.0)
    share, rest = region.width / w.width, w.height - region.height
    state["layout_basis"] = {"window": [w.width, w.height], "chat": [region.width, region.height],
                             "share": round(share, 4), "rest": rest, "pixel_size": prefs.system.pixel_size,
                             "points_to_pixels": round(pixels, 4), "ui_scale": scale}
    return {"%dx%d@%g" % (size + (factor,)): (int(size[0] * pixels * share / (scale * factor)),
                                               int((size[1] * pixels - rest * factor) / (scale * factor)))
            for size in WINDOWS for factor in SCALES[size] + BEYOND_SCALES}


def holder_of():
    """Feature id -> the collapsed tile (or More link) that holds it in the last draw (chat_add_layout.fit)."""
    collapsed = (view().get("popover") or {}).get("collapsed") or {}
    return {member: page for page, members in collapsed.items() for member in members}


def reading(lines):
    """Drawn lines as the text they read, without spaces or word marks (Arabic lines are visual, each on its own)."""
    from angelo_agent import rtl_text
    text = "".join(rtl_text.to_logical(line) if rtl_text.is_visual(line) else line for line in lines)
    return "".join(text.split()).replace("\u200b", "")


def words_fit(lines, title, room, size, scale=None):
    from angelo_agent import chat_view, rtl_text
    measure = lambda part: chat_view.measure(part, size, scale=scale)   # noqa: E731
    if "\u200b" in title:
        def logical(text):
            return rtl_text.to_logical(text) if rtl_text.is_visual(text) else text
        whole = marked_words_whole([logical(line) for line in lines], logical(title), measure, room)
    else:
        whole = qa_plus_menu.words_whole(lines, title)
    return whole and all(measure(line) <= room + 0.5 for line in lines)


def tile_words_fit(cell, title, geometry, scale):
    from angelo_agent import chat_add_layout as layout
    title_x = geometry["title_x"]
    room = cell["rect"][2] - title_x - layout._end(cell["action"] == "popup_add_group", title_x)
    return words_fit(cell["lines"], title, room, layout.TITLE, scale)


def laid_out(locale):
    """Every feature placed in view (its own tile, or its collapsed section's), nothing scrolled, the menu inside the
    chat, every title whole in its tile, at each window size and scale; the full grid where there is room for it."""
    from angelo_agent import chat_add_draw, chat_add_layout as layout, chat_destinations, chat_view
    bottom = view().get("add_bottom", 120)
    found = {}
    for name, (width, height) in chat_sizes().items():
        _, items, geometry = chat_add_draw.top_level(chat_view, width, height, bottom)
        placed = {items[cell["index"]]["feature"]: layout.in_view(cell["rect"], geometry["list_rect"])
                  for cell in geometry["cells"]}
        placed.update({items[i]["feature"]: layout.in_view(rect, geometry["rect"])
                       for i, rect in geometry["attach"] + geometry["links"]})
        for item in items:   # A collapsed section's features are reached through its tile (or the More link).
            for member in item.get("members", ()):
                placed[member] = placed.get(item["feature"], False)
        cut = []
        for cell in geometry["cells"]:
            item, width_of = items[cell["index"]], cell["rect"][2]
            title_x = geometry["title_x"]   # No picture in a menu too narrow for a word beside it.
            room = width_of - title_x - layout._end(item["kind"] == "group", title_x)
            whole = reading(cell["lines"]) == reading([item["title"]]) or (   # Or a word wider than a bare tile,
                cell.get("elided") and geometry["bare"])                      # shortened (text_layout.word_lines).
            if not whole or not words_fit(cell["lines"], item["title"], room, layout.TITLE):
                cut.append(item["feature"])
        popup = geometry["rect"]
        if float(name.rsplit("@", 1)[1]) in BEYOND_SCALES:   # Reachable, inside the chat, no word broken.
            found[name] = {"chat": [width, height], "popup": [round(v, 1) for v in popup], "cut": cut,
                           "ok": not cut and popup[0] >= 0 and popup[0] + popup[2] <= width + 0.5
                           and popup[1] >= -0.5 and popup[1] + popup[3] <= height + 0.5
                           and all(member in placed for member in chat_destinations.shown())}
            continue
        found[name] = {"chat": [width, height], "popup": [round(v, 1) for v in popup], "max_scroll": geometry["max_scroll"],
                       "collapsed": geometry["collapsed"], "dense": geometry["dense"],
                       "missing": [f for f in chat_destinations.shown() if not placed.get(f)], "cut": cut,
                       "ok": geometry["max_scroll"] == 0 and geometry["fits"] and popup[1] + popup[3] <= height
                       and popup[0] >= 0 and popup[0] + popup[2] <= width
                       and (name not in FULL_GRID or not geometry["collapsed"])
                       and all(placed.get(f) for f in chat_destinations.shown()) and not cut}
    state["laid_out"][locale] = found
    return all(entry["ok"] for entry in found.values())


# A model chosen, its name long (as a German effort makes it): the chip the toolbar shortens and folds (uiux CW-6:
# at 1024 x 700 and Resolution Scale 2 it covered + and the approval control; earlier runs had no model chosen).
LONG_MODEL = "GPT-6.1 Sol Mittel"


def overlaps(a, b):
    return a[0] < b[0] + b[2] - 0.5 and b[0] < a[0] + a[2] - 0.5 and a[1] < b[1] + b[3] - 0.5 and b[1] < a[1] + a[3] - 0.5


def toolbar():
    """With a long model name chosen: + and Send whole (28 px) and clear of every other control; the rest inside the
    composer, clear of each other; what folded is listed (``composer_folded``). False until drawn so."""
    from angelo_agent import ui, chat_layout
    if not state.get("connected"):   # The chip shows for a connected chat: test data, no provider is reached.
        ui.connection_available, ui.prepare_controller = (lambda: True), (lambda: None)
        controller = ui.get_controller()
        controller.state.setdefault("options", {})["model"] = LONG_MODEL
        controller.version += 1
        state["connected"] = True
    v, loc = view(), state["locale"]
    if not wait("toolbar" + loc, lambda: v.get("model_label") == LONG_MODEL, limit=10):
        redraw()
        return False
    from angelo_agent import canvas_controls
    bar = [(rect, action) for rect, action, value in v.get("hits", ())
           if action in ("attach", "approval", "model", "fast", "voice", "send", "stop")
           or (action == canvas_controls.DISABLED and value == canvas_controls.SEND_EMPTY)]
    plus = next((rect for rect, action in bar if action == "attach"), None)
    send = next((rect for rect, action in bar if action not in ("attach", "approval", "model", "fast", "voice")), None)
    whole = bool(plus and send) and all(abs(r[2] - chat_layout.BUTTON) < 0.5 for r in (plus, send))
    checks["toolbar_plus_and_send_are_whole_" + loc] = whole
    checks["toolbar_nothing_covers_plus_or_send_" + loc] = whole and not any(
        overlaps(rect, fixed) for rect, action in bar if action not in ("attach", "send", "stop", canvas_controls.DISABLED)
        for fixed in (plus, send)) and not overlaps(plus, send)
    hint = v.get("hint") or ""   # Review C-S2/C-S3: the empty draft's hint never breaks inside a word.
    from angelo_agent.text_layout import word_spans   # Words as the wrapper breaks them (spaces, ZWSPs, CJK).

    def words(text):
        return [text[start:end] for start, end in word_spans(text)]
    checks["composer_hint_never_breaks_a_word_" + loc] = all(
        word in words(hint) or word.endswith("\u2026") or word.startswith("\u2026")   # Arabic: shortened at the left.
        for row in v.get("hint_rows") or () for word in words(row.strip()))
    card = v.get("composer")   # (x, y, w, h): the composer's card, under the usage bar however tall the chat.
    from angelo_agent import chat_usage
    top = chat_region_height()
    usage = v.get("usage_bar_height", chat_usage.BAR_HEIGHT)   # The usage bar, where it has room (else it gives way).
    checks["composer_stays_under_the_header_" + loc] = bool(card) and (
        top is None or card[1] + card[3] <= top - usage + 0.5)
    others = [rect for rect, action in bar if action in ("approval", "voice")] + [
        rect for rect, action in bar if action == "model"]
    checks["toolbar_its_controls_are_clear_of_each_other_" + loc] = not any(
        overlaps(a, b) for i, a in enumerate(others) for b in others[i + 1:])
    folded = [control for control, _ in v.get("composer_folded", ())]
    shown = {action for _, action in bar}
    checks["toolbar_each_control_is_shown_or_folded_" + loc] = (
        ("approval" in shown) != ("approval" in folded) and ("model" in shown) != ("model" in folded))
    state.setdefault("toolbar", {})[loc] = {"folded": folded, "hits": [(list(r), a) for r, a in bar],
                                           "model_label": v.get("model_label")}
    capture("composer-%s-%s.png" % (TAG, loc))
    return True


def folded_offered(locale):
    """Each composer control folded for this chat is a row of the open menu (or of a collapsed section's page)."""
    from angelo_agent import chat_destinations as cd
    popup = view().get("popover") or {}
    offered = {entry.get("feature") for entry in popup.get("entries") or ()}
    for members in (popup.get("collapsed") or {}).values():
        offered |= set(members)
    folded = [control for control, _ in view().get("composer_folded", ())]
    checks["toolbar_what_folded_is_in_the_plus_menu_" + locale] = all(cd.FOLD_PREFIX + c in offered for c in folded)
    cells = {cell.get("value"): cell for cell in (popup.get("layout") or {}).get("cells") or ()
             if cell.get("action") == "popup_add_composer"}
    names = popup.get("names") or {}   # Each tile's accessible name (and its tooltip where it is shortened).

    def says(control, shown):   # uiux CW-7: under its title; in a list too short for that, in its name and tooltip.
        cell = cells.get(control) or {}
        return bool(cell.get("choice")) or (bool(cell.get("elided")) and bool(shown)
                                            and shown in names.get(("popup_add_composer", control), ""))
    checks["toolbar_a_folded_control_says_its_current_choice_" + locale] = all(
        says(control, shown) for control, shown in view().get("composer_folded", ()))
    layout_now = popup.get("layout") or {}
    from angelo_agent import chat_add_layout
    area, every = layout_now.get("list_rect") or (0, 0, 0, 0), layout_now.get("cells") or ()
    tops = sorted({round(cell["rect"][1], 1) for cell in every}, reverse=True)
    first = tops[min(chat_add_layout.LEAST_ROWS, len(tops)) - 1] if tops else 0
    # uiux CW-9: the menu opens above the composer only where its first rows show there; else it covers the composer.
    checks["plus_menu_shows_its_first_rows_or_covers_the_composer_" + locale] = bool(every) and (
        bool(layout_now.get("covers_composer")) or popup.get("scroll", 0) > 0 or first >= area[1] - 0.5)
    # uiux CW-10: a choice line only under a whole title (a shortened one leaves it to the tooltip).
    checks["plus_menu_a_choice_shows_only_under_a_whole_title_" + locale] = not any(
        cell.get("choice") and any(line.endswith("\u2026") or line.startswith("\u2026") for line in cell["lines"])
        for cell in cells.values())
    tipped = next((value for value, cell in cells.items() if cell.get("elided") and not cell.get("choice")), None)
    if tipped and not popup.get("scroll"):   # CW-7's other half: the choice in the tooltip, captured where it is.
        popup["hover"] = ("popup_add_composer", tipped)
        redraw()
        capture("plus-menu-%s-%s-folded-tooltip.png" % (TAG, locale))
        popup.pop("hover", None)
        redraw()
    model = cells.get("model")
    if model and not popup.get("scroll"):   # The folded model row in view, captured (CW-7's evidence), then back.
        need = min(layout_now.get("max_scroll", 0), max(0.0, area[1] - model["rect"][1]))
        popup["scroll"] = need
        redraw()
        capture("plus-menu-%s-%s-folded-model.png" % (TAG, locale))
        popup["scroll"] = 0
        redraw()


def redraw():
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=1)


def idle_section_page(locale):
    """At the end of a section's page, compare two actual draws with no intervening input."""
    from angelo_agent import chat_add_menu, chat_view
    popup = view()["popover"]
    scroll = popup["scroll"]
    frames, redrawn = [], True
    try:
        popup["scroll"] = popup["layout"]["max_scroll"]
        for _ in range(2):
            count = chat_view.draw_count
            redraw()
            redrawn &= chat_view.draw_count > count
            canvas, layout = view(), popup["layout"]
            frames.append({"input": canvas.get("input_serial"), "page": popup["drawn_page"],
                           "scroll": layout["drawn_scroll"], "max_scroll": layout["max_scroll"],
                           "area": layout["area"], "stops": popup["stops"], "hits": canvas["popup_hits"],
                           "rows": [(row.get("value"), chat_add_menu.row_height(row), row.get("title_lines"),
                                     row.get("subtitle_lines")) for row in popup["rows"]]})
    finally:
        popup["scroll"] = scroll
        redraw()
    state.setdefault("idle_pages", {})[locale] = frames
    checks["section_page_layout_is_stable_without_input_" + locale] = redrawn and frames[0] == frames[1]


def pages(locale):
    """Every group's page at the top, middle and end of its list: no text the menu draws crosses from one band into
    another (a row over the page's header or pinned toggles, over the strip or the footer). Back to the top level."""
    from angelo_agent import chat_add_nav, chat_destinations
    popup, crossed = view()["popover"], {}
    for entry in chat_destinations.entries():
        if entry["kind"] != "group":
            continue
        chat_add_nav.open_page(popup, entry["value"])
        redraw()
        end = (popup.get("layout") or {}).get("max_scroll", 0)
        for name, part in (("top", 0.0), ("middle", 0.5), ("end", 1.0)):
            popup["scroll"] = end * part
            found = qa_plus_menu.crossings(view(), qa_plus_menu.recorded_draw(redraw))
            if found:
                crossed["%s@%s" % (entry["value"], name)] = found[:6]
            if entry["value"] == "base_mesh" and name == "middle":
                capture("plus-menu-%s-%s-base-meshes-scrolled.png" % (TAG, locale))
    chat_add_nav.back(popup)
    redraw()
    state.setdefault("pages", {})[locale] = crossed
    checks["no_row_draws_over_a_header_the_strip_or_the_footer_" + locale] = not crossed


def finish(error=None):
    if error:
        state["error"] = "".join(traceback.format_exception(error)).replace("Traceback (most recent", "Trace (most recent")
        try:   # What the window showed when it failed, and what the chat had drawn (its hits and the menu's layout).
            capture("plus-menu-%s-failed-%s.png" % (TAG, state["phase"]))
            drawn = view()
            state["failed_view"] = {"hits": [(rect, action) for rect, action, _ in drawn.get("hits", [])],
                                    "popover": {key: (drawn.get("popover") or {}).get(key)
                                                for key in ("kind", "page", "query", "layout")}}
        except Exception as problem:   # noqa: BLE001  The report still says why the run failed.
            state["failed_capture"] = repr(problem)
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_PLUS_MENU_FOLD", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    qa_look.restore(START_LOOK)
    bpy.ops.wm.quit_blender()


def wait(phase, condition, limit=20):
    since = state.setdefault("since", {}).setdefault(phase, time.monotonic())
    if condition():
        return True
    if time.monotonic() - since > limit:
        raise AssertionError("Timed out in " + phase)
    return False


def go(phase, delay=0.4):
    state["phase"] = phase
    return delay


def tick():
    from angelo_agent import chat_destinations, director
    phase = state["phase"]
    try:
        assert time.monotonic() - started < 240, "Suite timed out"
        if phase == "boot":
            if not (qa_boot.started() and director.is_director(window()) and hit_point("attach")):
                return .3
            checks["starts_in_director_mode"] = director.is_director(window())
            if REQUESTED:   # A variant's window (--window-geometry): drawn at that size, or the run fails.
                w, pixels = window(), prefs.system.pixel_size
                state["window"] = {"requested": list(REQUESTED), "actual": [w.width, w.height], "pixel_size": pixels,
                                   "ui_scale": prefs.system.ui_scale}
                checks["the_window_is_the_requested_size"] = (
                    abs(w.width - REQUESTED[0] * pixels) <= 1 and abs(w.height - REQUESTED[1] * pixels) <= 1)
            if SCALE != 1.0:   # After the window check: Blender's pixel size follows the scale (2 at 2).
                qa_look.apply(scale=SCALE)
                return go("next", 1.0)
            return go("next")
        if phase == "next":   # The next drawn language, or the laid-out sweep once all are drawn.
            if not state["queue"]:
                return go("sweep" if SCALE == 1.0 else "complete", .1)   # The sweep lays out every scale itself.
            state["locale"] = state["queue"].pop(0)
            view().pop("popover", None)
            language(state["locale"])
            return go("toolbar" if SCALE != 1.0 else "open", .6)
        if phase == "toolbar":   # The composer's toolbar with a model chosen (uiux CW-6), then the menu.
            if not toolbar():
                return .2
            return go("open")
        if phase == "open":
            qa_input.press(window(), *hit_point("attach"))
            return go("opened")
        if phase == "opened":
            if not wait(phase + state["locale"], lambda: qa_plus_menu.at_top(view()) and view().get("popup_hits")):
                return .2
            _, region = chat()
            from angelo_agent import chat_view
            units = chat_view.ui_scale()   # The popup's rect is in the canvas's units: the region too (2x: half).
            fold = qa_plus_menu.fold(view(), (region.width / units, region.height / units))
            state["drawn"][state["locale"]] = fold
            if BEYOND:   # Inside the chat, a whole row in view, every tile can be wheeled wholly into view; captured.
                layout_now = view()["popover"].get("layout") or {}
                loc = state["locale"]
                checks["beyond_the_promise_inside_the_chat_" + loc] = fold["popup_inside_region"]
                area, cells = layout_now.get("list_rect") or (0, 0, 0, 0), layout_now.get("cells") or []
                tallest = max((cell["rect"][3] for cell in cells), default=0)
                checks["beyond_the_promise_a_whole_row_shows_" + loc] = bool(cells) and area[3] >= tallest - 0.5
                names = view()["popover"].get("titles") or {}   # Each tile's whole title, as drawn.
                checks["beyond_the_promise_no_tile_breaks_a_word_" + loc] = bool(cells) and all(
                    tile_words_fit(cell, names.get((cell.get("action"), cell.get("value")), ""), layout_now, units)
                    for cell in cells)
                checks["beyond_the_promise_it_fits_or_scrolls_" + loc] = (
                    layout_now.get("max_scroll", 0) > 0 or all(qa_plus_menu.inside(cell["rect"], area, 1)
                                                               for cell in cells))
                state.setdefault("beyond", {})[loc] = {
                    key: layout_now.get(key) for key in ("rect", "list_rect", "max_scroll", "collapsed", "strip_shown",
                                                         "bare", "covers_composer", "cue")}
                folded_offered(loc)
                capture("plus-menu-%s-%s.png" % (TAG, loc))
                state["wheels"] = 0
                return go("wheel", .1)
            folded_offered(state["locale"])
            checks["drawn_every_feature_in_view_" + state["locale"]] = fold["ok"]
            capture("plus-menu-%s-%s.png" % (TAG, state["locale"]))
            pages(state["locale"])
            if state["locale"] == "en_US" and SCALE == 1.0:   # The keyboard, once: every feature, a page and back.
                state["visited"] = []
                return go("tab", .1)
            view().pop("popover", None)
            return go("next")
        if phase == "wheel":   # Beyond the promise: real wheel steps over the menu down to the end of its list.
            if not qa_plus_menu.drawn(view()):   # The last wheel step is not drawn yet: its rows are not on screen.
                return .1
            popup, loc = view().get("popover") or {}, state["locale"]
            layout_now = popup.get("layout") or {}
            if popup.get("scroll", 0) < layout_now.get("max_scroll", 0) - 0.5 and state["wheels"] < 80:
                state["wheels"] += 1
                wheel(layout_now["rect"], 'WHEELDOWNMOUSE')
                return .1
            area = layout_now.get("list_rect") or (0, 0, 0, 0)
            last = min((cell["rect"] for cell in layout_now.get("cells") or ()), key=lambda rect: rect[1],
                       default=None)
            checks["beyond_the_promise_the_wheel_reaches_the_end_" + loc] = (
                popup.get("scroll", 0) >= layout_now.get("max_scroll", 0) - 0.5)
            checks["beyond_the_promise_the_last_tile_shows_whole_" + loc] = bool(
                last and qa_plus_menu.inside(last, area, 1))
            capture("plus-menu-%s-%s-end.png" % (TAG, loc))
            state["reached"] = []
            return go("reach", .1)
        if phase == "reach":   # A feature inside a collapsed section, reached as a person does: its section's page.
            loc = state["locale"]
            section = qa_plus_menu.drawn_page(view()) or ""
            if section.startswith(chat_destinations.SECTION_PAGE) and loc not in state.get("idle_pages", {}):
                idle_section_page(loc)
            kind, rect = qa_plus_menu.step(view(), None, None, group="flows")
            state["reached"].append(kind)
            if kind == "there" or kind == "missing" or len(state["reached"]) > 40:
                checks["beyond_the_promise_flows_is_reached_" + loc] = kind == "there"
                state["page_wheels"] = 0
                return go("page_row", .2)
            if kind in ("scroll", "scroll_up"):
                wheel(rect, 'WHEELDOWNMOUSE' if kind == "scroll" else 'WHEELUPMOUSE')
            elif kind in ("open", "back") and rect is not None:
                qa_input.press(window(), *qa_input.chat_point(chat()[1], rect))
            return .4
        if phase == "page_row":   # A row of the page to click, wheeling down as a person does if the header fills it.
            if not qa_plus_menu.drawn(view()):
                return .1
            loc, page_now = state["locale"], view().get("popover") or {}
            area = (page_now.get("layout") or {}).get("area") or (0, 0, 0, 0)
            rows = [rect for rect, action, _ in view().get("popup_hits", []) if action != "popup_add_back"]
            shown = any(qa_plus_menu.inside(rect, area, 1) and rect[3] >= min(30, area[3] - 1) for rect in rows)
            if not shown and state["page_wheels"] < 12 and (page_now.get("layout") or {}).get("max_scroll"):
                state["page_wheels"] += 1
                wheel(page_now["layout"]["rect"], 'WHEELDOWNMOUSE')
                return .15
            checks["beyond_the_promise_a_page_row_shows_" + loc] = shown
            names = page_now.get("names") or {}
            from angelo_agent import chat_view
            from angelo_agent.chat_add_menu import INDENT
            checks["beyond_the_promise_no_page_row_breaks_a_word_" + loc] = all(
                words_fit(row["title_lines"], names[(row["action"], row["value"])],
                          area[2] - row["text_x"] - (INDENT if row.get("depth") else 0)
                          - (24 if not row["bare"] or row["kind"] == "group" or row.get("selected") else 8), 13,
                          chat_view.ui_scale())
                for row in page_now.get("rows") or () if row.get("title_lines") and (row["action"], row["value"]) in names)
            capture("plus-menu-%s-%s-flows.png" % (TAG, loc))
            view().pop("popover", None)
            return go("next")
        if phase == "tab":   # Tab walks every stop: each top-level feature is one of them.
            popup = view().get("popover") or {}
            stops, cursor = popup.get("stops") or [], popup.get("cursor")
            if popup.get("keyboard") and cursor is not None and cursor < len(stops):
                state["visited"].append(stops[cursor][1])
            if len(state["visited"]) < len(stops) + 1 and len(state["visited"]) < 80:
                key('TAB')
                return .15
            from angelo_agent import chat_destinations
            holders = holder_of()
            reached = {feature for feature in chat_destinations.shown()
                       if feature in state["visited"] or holders.get(feature) in state["visited"]}
            checks["the_keyboard_reaches_every_feature"] = set(chat_destinations.shown()) <= reached
            state["missed_by_keyboard"] = sorted(set(chat_destinations.shown()) - reached)
            state["through_section"] = holders.get("flows")   # Flows inside a collapsed section: open it first.
            return go("to_section" if state["through_section"] else "to_flows", .1)
        if phase in ("to_section", "to_flows"):   # Tab on to Generation Flows (or its section), then Return opens it.
            popup = view().get("popover") or {}
            stops, cursor = popup.get("stops") or [], popup.get("cursor")
            target = state["through_section"] if phase == "to_section" else "flows"
            if cursor is not None and cursor < len(stops) and stops[cursor][1] == target:
                key('RET')
                return go("section_page" if phase == "to_section" else "flows_page")
            if not wait(phase, lambda: False, limit=12):
                key('TAB')
                return .15
        if phase == "section_page":
            if not wait(phase, lambda: qa_plus_menu.drawn_page(view()) == state["through_section"]):
                return .2
            checks["return_opens_a_collapsed_section_as_a_page"] = True
            capture("plus-menu-%s-section-page.png" % TAG)
            return go("to_flows", .1)
        if phase == "flows_page":
            if not wait(phase, lambda: qa_plus_menu.drawn_page(view()) == "flows"):
                return .2
            checks["return_opens_a_group_page"] = True
            key('ESC')
            return go("esc_section" if state["through_section"] else "esc_back")
        if phase == "esc_section":   # Back from a group opened on a section's page: to that page, then the top.
            if not wait(phase, lambda: qa_plus_menu.drawn_page(view()) == state["through_section"]):
                return .2
            checks["esc_from_a_group_goes_back_to_its_section"] = True
            key('ESC')
            return go("esc_back")
        if phase == "esc_back":
            if not wait(phase, lambda: qa_plus_menu.at_top(view())):
                return .2
            checks["esc_on_a_page_goes_back"] = True
            key('ESC')
            return go("esc_close")
        if phase == "esc_close":
            if not wait(phase, lambda: not view().get("popover")):
                return .2
            checks["esc_at_the_top_level_closes"] = True
            return go("next")
        if phase == "sweep":
            failed = [locale for locale in LAID_OUT if (language(locale) or True) and not laid_out(locale)]
            checks["laid_out_every_feature_in_view_at_every_window_and_scale_in_21_languages"] = not failed
            state["laid_out_failed"] = failed
            checks["the_sweep_covered_21_languages"] = len(state["laid_out"]) == 21
            return go("complete", .1)
        if phase == "complete":
            finish()
            return None
        raise AssertionError("unknown phase " + phase)
    except Exception as error:  # Report and quit: a GUI suite never hangs.
        finish(error)
        return None


bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=0.5, persistent=True)
