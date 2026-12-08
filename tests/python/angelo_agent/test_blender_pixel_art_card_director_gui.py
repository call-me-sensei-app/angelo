# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Pixel Art card in Director, the view people start in (doc/angelo/pixel_art.rst, "By hand").

Real default startup (Director Mode with the chat) and real input (``Window.event_simulate``); no provider, account
or network. A crate with a brick material and a cube with no UV map; a palette "Rock" in the file. The scenario:

* the chat bar's + menu: the Model group's tile, then its Pixel Art row, opens the card on the active crate;
* clicks on the card: Pixel size 16 (the caption says 16 pixels per metre and 6.2 cm), the Palette list (Automatic
  from the current look, and Rock), Rock (Colours greyed: the palette brings its own), Automatic again, Colours 16,
  the UVs disclosure;
* Make Pixel Art: the crate set up at 16 pixels per metre in at most 16 colours, every check passing, Texture Paint
  with the Pixel Pencil, and the result in the corner with the texture drawn texel for texel, hiding none of the
  shelf's pills and at most ``card_keep_clear.COVER_LIMIT`` of the crate, in every variant (2.2.0 UI/UX audit PX-7:
  at 1024 x 700 it hid the crate and the Generation Flows pill); its Done;
* F3's route to the operator on the cube with no UV map, Keep UVs, Make: the refusal stays on the card, in the
  interface's language; Escape closes it and the cube is unchanged.

``ANGELO_PIXEL_QA_LANGUAGE`` (a Blender locale such as de_DE) runs it in another language and
``ANGELO_PIXEL_QA_SCALE`` at another Resolution Scale; the suite's variants run English, German, Japanese, Arabic
(mirrored), a narrow 1024 x 700 window and Resolution Scale 2x (each click first scrolls its control into view when
the card scrolls below its heading). Every click waits until the card stands where it stood a tick ago. No 4x variant
yet: at 4x the chat's + menu leaves its list no room and an open list in a scrolled card is clipped while its options
still take clicks (both shared surfaces, reported 2026-11-27 with captures).
Screenshots: pixel-art-card-*.png.
Run through ``run_native_suites.py --gui --include test_blender_pixel_art_card_director_gui``; check
``pixel-art-card.json`` for ``success`` and ``phase == "complete"``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import time
import traceback
from pathlib import Path

import bpy

from angelo_agent import product_env  # noqa: E402  (bundled add-on path)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_hit  # noqa: E402  (window pixels of a surface's points: scale and right to left)
import qa_look  # noqa: E402  (the suite's language and scale, restored when it finishes)
import qa_plus_menu  # noqa: E402  (the + menu's pages, read from the chat's canvas state)
import qa_waits  # noqa: E402  (the runner's --timeout-scale)

product_env.clear('DISABLE_DEFAULT_CHAT')
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-pixel-art-card-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "pixel-art-card.json"
LANGUAGE = os.environ.get("ANGELO_PIXEL_QA_LANGUAGE", "")
UI_SCALE = float(os.environ.get("ANGELO_PIXEL_QA_SCALE", "0") or 0)   # Preferences > Interface > Resolution Scale.
bpy.context.preferences.use_preferences_save = False
state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [], "measured": {}, "language": LANGUAGE}
checks = state["checks"]
started = time.monotonic()


def window():
    return bpy.context.window_manager.windows[0]


def largest_view():
    return max((a for a in window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)


def capture(name):
    path = OUT / ("pixel-art-card-%s.png" % name)
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))
    return path


def press(x, y):
    import qa_input
    qa_input.press(window(), x, y)


def key(kind):
    area = largest_view()
    x, y = area.x + area.width // 2, area.y + area.height // 2
    for value in ('PRESS', 'RELEASE'):
        window().event_simulate(type=kind, value=value, x=x, y=y)


def chat():
    from angelo_agent import console
    area = next(a for a in window().screen.areas if console.is_chat(a))
    return area, next(r for r in area.regions if r.type == 'WINDOW')


def view():
    from angelo_agent import chat_view
    return chat_view._views.get(chat()[0].session_uid, {})


def at(rect, region=None):
    from qa_input import chat_point   # The chat's points as window pixels (its scale, right to left mirrored).
    return chat_point(region or chat()[1], rect)


def card_region():
    from angelo_agent import card_host
    area = next(a for a in window().screen.areas if a.session_uid == card_host._active.area)
    return next(r for r in area.regions if r.type == 'WINDOW')


# Where a card's hit is drawn: mirrored about the card's own rectangle right to left where card_room's rule holds
# (qa_hit.CARD, bugfix/v2.2.0-card-rtl-corner), else about the region's width (qa_hit.PIXELS).
CARD_SURFACE = getattr(qa_hit, "CARD", qa_hit.PIXELS)


def card_hit(action, value=None):
    from angelo_agent import card_host
    for rect, name, found in reversed(card_host._active.plan.hits):
        if name == action and (value is None or found == value):
            return qa_hit.point(CARD_SURFACE, card_region(), rect)
    raise AssertionError("No %s %s on the card" % (action, value))


def has_hit(action, value=None):
    from angelo_agent import card_host
    return any(name == action and (value is None or found == value) for _, name, found in card_host._active.plan.hits)


def reveal(action, value=None):
    """True once the control is on the card; otherwise one wheel step over the card's scroll box toward it (a card
    taller than its view scrolls below its heading, as at a large Resolution Scale), down first, then back up."""
    from angelo_agent import card_host
    if has_hit(action, value):
        return True
    shown = card_host._active
    if shown is None or shown.plan is None or not shown.plan.scroll:
        return False
    key, box = next(iter(shown.plan.scroll.items()))
    offset, room = shown.ui.scroll.get(key, 0.0), box["content"] - box["visible"]
    down = state.setdefault("scroll_down", {}).get(key, True)
    if (down and offset >= room - 0.5) or (not down and offset <= 0.5):
        down = state["scroll_down"][key] = not down
    x, y = (int(v) for v in qa_hit.point(CARD_SURFACE, card_region(), box["rect"]))
    win = window()
    win.event_simulate(type="MOUSEMOVE", value="NOTHING", x=x, y=y)
    win.event_simulate(type="WHEELDOWNMOUSE" if down else "WHEELUPMOUSE", value="PRESS", x=x, y=y)
    return False


def settled():
    """True when the card stands where it stood a tick ago: a keep-clear card can move to another corner as the view
    reframes, so a click aimed at rects read before the move would miss (flesh-220's suite, 2.2.0)."""
    from angelo_agent import card_host
    shown = card_host._active
    rect = tuple(round(v) for v in shown.plan.card) if shown is not None and shown.plan is not None else None
    last, state["last_rect"] = state.get("last_rect"), rect
    return rect is not None and rect == last


def card():
    from angelo_agent import card_host
    shown = card_host.active_card()
    return shown if shown is not None and shown.kind == "pixel_art" else None


def fits():
    """The shown card lies wholly inside its 3D view's region and above the asset shelf Texture Paint overlays."""
    from angelo_agent import card_host
    from angelo_agent.card_host_input import bottom_inset
    x, y, w, h = card_host._active.plan.card
    region = card_region()
    area = next(a for a in window().screen.areas if a.session_uid == card_host._active.area)
    return x >= -0.5 and y >= bottom_inset(area, region) - 0.5 and x + w <= region.width + 0.5 and \
        y + h <= region.height + 0.5


def keep_clear_view():
    """What the shown card hides, measured from the view itself (not from what the card read): the share of the
    crate's screen rect and whether it covers any of the asset shelf's pills; the card is in the mirrored canvas of
    a right-to-left language, the rects are not."""
    from angelo_agent import card_host, card_keep_clear as keep, session_rail_place
    from angelo_agent.ui_text import is_rtl
    region = card_region()
    area = next(a for a in window().screen.areas if a.session_uid == card_host._active.area)
    if area.type != 'VIEW_3D':   # The kit handed it to the chat (card_host_area.recheck: the 3D view left it no band
        view = max((a for a in window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
        view_region = next(r for r in view.regions if r.type == 'WINDOW')   # at 2x in Texture Paint): hides none.
        crate = keep.screen_rect(view_region, view.spaces.active.region_3d, [bpy.data.objects["Crate"]])
        return {"crate": list(crate) if crate else None, "card": list(card_host._active.plan.card), "pills": [],
                "hidden": 0.0, "pills_hidden": False, "host": area.ui_type}
    crate = keep.screen_rect(region, area.spaces.active.region_3d, [bpy.data.objects["Crate"]])
    card_rect, rtl = card_host._active.plan.card, is_rtl()
    pills = [keep.canvas(rect, region.width, rtl) for rect in session_rail_place.pill_rects(window(), area, region)]
    return {"crate": list(crate) if crate else None, "card": list(card_rect), "pills": [list(p) for p in pills],
            "hidden": round(keep.covered(card_rect, keep.canvas(crate, region.width, rtl)) if crate else 0.0, 3),
            "pills_hidden": any(keep.overlap(card_rect, p) for p in pills)}


def well():
    """The result's texture as the shown card draws it (``pixel_art_well``, a card item) with its painter, or None."""
    from angelo_agent import card_host
    return next((op for op in card_host._active.plan.ops if op[0] == "kit" and op[1] == "pixel_art_well"
                 and op[3].get("painter") is not None), None)


def build_scene():
    scene = bpy.context.scene
    for obj in [o for o in scene.objects if o.type == 'MESH']:
        bpy.data.objects.remove(obj)
    bpy.ops.mesh.primitive_cube_add(size=2.0, location=(-1.6, 0.0, 1.0))
    crate = bpy.context.active_object
    crate.name = "Crate"
    material = bpy.data.materials.new("Planks")
    tree = material.node_tree
    bricks = tree.nodes.new("ShaderNodeTexBrick")
    bricks.inputs["Color1"].default_value = (0.45, 0.25, 0.1, 1.0)
    bricks.inputs["Color2"].default_value = (0.3, 0.15, 0.05, 1.0)
    bsdf = next(n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED')   # Its name follows the interface language.
    tree.links.new(bricks.outputs["Color"], bsdf.inputs["Base Color"])
    crate.data.materials.append(material)
    bpy.ops.mesh.primitive_cube_add(size=1.4, location=(1.8, 0.0, 0.7))
    bare = bpy.context.active_object
    bare.name = "NoUVs"
    while bare.data.uv_layers:
        bare.data.uv_layers.remove(bare.data.uv_layers[0])
    rock = bpy.data.palettes.new("Rock")
    for hex_colour in ("1f1d1a", "3b3631", "5e554b", "857a6b", "b0a38f", "d9cdb8"):
        rock.colors.new().color = [int(hex_colour[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    for obj in scene.objects:
        obj.select_set(obj is crate)
    bpy.context.view_layer.objects.active = crate
    largest_view().spaces.active.shading.type = 'SOLID'


def finish(error=None):
    look = state.pop("starting_look", None)
    if look is not None:
        qa_look.restore(look)
    if error:
        trace = "".join(traceback.format_exception(error))
        state["error"] = trace.replace("Traceback (most recent", "Trace (most recent")
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_PIXEL_ART_CARD", json.dumps({"success": state["success"], "phase": state["phase"],
                                               "failed": state["failed_checks"]}), flush=True)
    bpy.ops.wm.quit_blender()


def wait(phase, condition, limit=30):
    since = state.setdefault("since", {}).setdefault(phase, time.monotonic())
    if condition():
        return True
    if time.monotonic() - since > limit * qa_waits.timeout_scale():
        capture("timeout-" + phase)   # What the window showed when the wait gave up.
        raise AssertionError("Timed out in " + phase)
    return False


def card_shown():
    from angelo_agent import card_host
    return card() is not None and card_host._active.plan is not None


# (phase, the card click (action, value), the next phase): a person's clicks on the compose card, one per pass.
CLICKS = {
    "size": (("density", 16), "palette"),
    "palette": (("palette_open", None), "palette_list"),
    "palette_list": (("palette_pick", "Rock"), "rock"),
    "rock": (("palette_open", None), "palette_again"),
    "palette_again": (("palette_pick", ""), "colours"),
    "colours": (("colours", 16), "uvs"),
    "uvs": (("uvs", None), "make"),
    "make": (("make", None), "made"),
}


def drawn():
    """One draw of the window now: the card's plan (its hits) is rebuilt only when it draws, so a check read before
    the draw after the last click sees the frame before it (v12i ar_EG@de, 2026-11-27: Rock picked and Colours drawn
    greyed, yet the stale plan still listed Colours' hit)."""
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=1)


def before_click(phase):
    """What each click's phase checks and captures, from the state the previous click left, as last drawn."""
    drawn()
    c = card()
    if phase == "size":
        checks["the_plus_menu_opens_the_card_on_the_crate"] = c.name == "Crate" and c.phase == "compose" and c.modal
        checks["the_compose_card_fits_the_view"] = fits()
        state["measured"]["compose_hides_of_the_crate"] = keep_clear_view()["hidden"]
        capture("1-compose")
    elif phase == "palette":
        checks["pixel_size_16"] = c.spec["density"] == 16
    elif phase == "palette_list":
        capture("2-palette-list")
    elif phase == "rock":
        state["measured"]["rock"] = {"from_palette": c.spec["from_palette"], "colours_hit": has_hit("colours")}
        checks["a_palette_greys_the_colours"] = c.spec["from_palette"] == "Rock" and not has_hit("colours")
        capture("3-palette-rock")
    elif phase == "uvs":
        checks["automatic_again_and_16_colours"] = c.spec["from_palette"] == "" and c.spec["colours"] == 16
    elif phase == "make":
        checks["the_uvs_open"] = c.uvs_open and has_hit("snap", "CORNERS")
        checks["the_open_card_fits_the_view"] = fits()
        capture("4-uvs")


def tick():
    from angelo_agent import card_host, director, pixel_art, pixel_art_ops
    phase = state["phase"]
    try:
        assert time.monotonic() - started < 360 * qa_waits.timeout_scale(), "Suite timed out in " + phase
        if phase == "boot":
            if not (qa_boot.started() and director.is_director(window())):
                return .3
            state["starting_look"] = qa_look.apply(language=LANGUAGE or None, scale=UI_SCALE or None)
            if UI_SCALE:
                state["measured"]["ui_scale"] = bpy.context.preferences.view.ui_scale
            build_scene()
            state["phase"] = "open_plus"
            return 1.0   # The chat lays itself out again at the scale and in the language set here.
        if phase == "open_plus":
            rect = next((r for r, a, v in view().get("hits", []) if a == "attach"), None)
            if not wait(phase, lambda: rect is not None, limit=10):
                return .2
            press(*at(rect))   # The chat bar's + button.
            state["phase"] = "plus"
            return 1.0
        if phase == "plus":
            opened = wait(phase, lambda: qa_plus_menu.is_open(view()), limit=8)
            if not opened:
                return .2
            kind, rect = qa_plus_menu.step(view(), "popup_add_open", "pixel_art")   # Model's tile, then the row.
            state.setdefault("plus_steps", []).append(kind)
            if state["plus_steps"].count("scroll") > 30:   # Scrolled the menu past every page: say what it showed.
                capture("plus-stuck")
                raise AssertionError("the + menu never shows Pixel Art after 30 scrolls: %r" % qa_plus_menu.miss(
                    view(), "popup_add_open", "pixel_art"))
            if kind == "missing":
                raise AssertionError("the + menu offers no Pixel Art: %r" % qa_plus_menu.miss(view(), "popup_add_open",
                                                                                            "pixel_art"))
            if kind in ("scroll", "scroll_up"):
                wheel = 'WHEELUPMOUSE' if kind == "scroll_up" else 'WHEELDOWNMOUSE'
                for value in ('PRESS', 'RELEASE'):
                    window().event_simulate(type=wheel, value=value, x=at(rect)[0], y=at(rect)[1])
                return .4
            if kind in ("open", "back"):
                press(*at(rect))
                return .5
            if kind == "wait":
                return .3
            capture("0-plus-menu")
            checks["the_model_group_offers_pixel_art"] = kind == "click" and "open" in state["plus_steps"]
            press(*at(rect))
            state["phase"] = "card"
            return .8
        if phase == "card":
            if not wait(phase, card_shown):
                return .2
            state["phase"] = "size"
            return .3
        if phase in CLICKS:
            (action, value), following = CLICKS[phase]
            # Make's check reads the opened UVs' Snap row, which a short card shows only scrolled down (narrow, 2x).
            shown = (lambda: reveal("snap", "CORNERS")) if phase == "make" else (lambda: True)
            if not wait(phase, lambda: card_shown() and shown() and reveal(action, value) and settled(), limit=10):
                return .2   # The last click's change draws first (a list opening): never click by the clock alone.
            before_click(phase)
            press(*card_hit(action, value))
            state["phase"] = following
            return .6
        if phase == "made":
            if not wait(phase, lambda: card() is not None and (card().phase == "done" or card().error), limit=60):
                return .2
            state["phase"] = "result"
            return 1.0   # The card lays the result out at its next draw.
        if phase == "result":   # Open in its corner, or folded to its title bar where no corner is clear (CK-1).
            if not wait(phase, lambda: card() is not None and settled() and (
                    card().fold.folded or (reveal("done") and well() is not None)), limit=10):
                return .2
            from angelo_agent.card_keep_clear import COVER_LIMIT
            if card().fold.folded:
                clear = state["measured"]["folded_keeps_clear"] = keep_clear_view()
                checks["folded_it_leaves_the_crate_and_the_pills_in_view"] = clear["crate"] is not None and \
                    clear["hidden"] <= COVER_LIMIT and not clear["pills_hidden"]
                capture("5-result-folded")
                press(*card_hit("expand"))   # The whole title row opens it.
                state["phase"], state["opened_from_fold"] = "result_open", True
                return .6
            state["phase"] = "result_open"
            return .1
        if phase == "result_open":
            if not wait(phase, lambda: card() is not None and not card().fold.folded and reveal("done")
                        and well() is not None and settled(), limit=10):
                return .2
            c, crate = card(), bpy.data.objects["Crate"]
            checks["make_succeeds"] = c.phase == "done" and c.error is None
            facts = pixel_art.facts(crate)
            results = pixel_art_ops.checks_from_facts(facts, 16, 16, "ISLANDS")
            state["measured"]["facts"] = facts
            state["measured"]["checks"] = results
            checks["the_crate_is_pixel_art_at_16_in_16_colours"] = all(r["passed"] for r in results)
            tool = bpy.context.workspace.tools.from_space_view3d_mode("PAINT_TEXTURE", create=False)
            checks["texture_paint_with_the_pixel_pencil"] = crate.mode == "TEXTURE_PAINT" and tool is not None \
                and tool.idname == "angelo.pixel_pencil"
            result = {"modal": c.modal, "fits": fits(), "painter": c.painter is not None,
                      "painted": well() is not None, "opened_from_fold": bool(state.get("opened_from_fold")),
                      "card": list(card_host._active.plan.card), "region": [card_region().width, card_region().height]}
            state["measured"]["result"] = result
            checks["the_result_waits_in_the_corner"] = not result["modal"] and result["fits"] and \
                result["painter"] and result["painted"]
            from angelo_agent.card_keep_clear import COVER_LIMIT
            clear = state["measured"]["result_keeps_clear"] = keep_clear_view()
            # Open, it hides at most COVER_LIMIT of the crate, or it peeks (see-through while the pointer is off it):
            # card_fold opens it so only when no corner hides a quarter or less; otherwise it opened folded above.
            clear["peek"] = card_host._active.plan.peek is not None
            checks["the_result_leaves_the_crate_and_the_pills_in_view"] = clear["crate"] is not None and \
                (clear["hidden"] <= COVER_LIMIT or clear["peek"]) and not clear["pills_hidden"]
            capture("5-result")
            press(*card_hit("done"))
            state["phase"] = "refusal"
            return .6
        if phase == "refusal":
            if not wait(phase, lambda: card() is None):
                return .2
            area = largest_view()
            region = next(r for r in area.regions if r.type == 'WINDOW')
            bare = bpy.data.objects["NoUVs"]
            state["bare_before"] = (len(bare.data.uv_layers), len(bare.data.materials), len(bpy.data.images))
            with bpy.context.temp_override(window=window(), area=area, region=region):
                bpy.ops.object.mode_set(mode='OBJECT')
                for obj in bpy.context.view_layer.objects:
                    obj.select_set(obj is bare)
                bpy.context.view_layer.objects.active = bare
                bpy.ops.angelo.pixel_art('INVOKE_DEFAULT')   # F3 > Pixel Art, as a person runs it.
            state["phase"] = "refusal_card"
            return .6
        if phase == "refusal_card":
            if not wait(phase, lambda: card_shown() and reveal("uvs") and settled()):
                return .2
            press(*card_hit("uvs"))
            state["phase"] = "keep_open"
            return .5
        if phase == "keep_open":
            if not wait(phase, lambda: reveal("unwrap_open") and settled(), limit=10):
                return .2
            press(*card_hit("unwrap_open"))
            state["phase"] = "keep"
            return .5
        if phase == "keep":
            if not wait(phase, lambda: reveal("unwrap_pick", "KEEP") and settled(), limit=10):
                return .2
            capture("6-unwrap-list")
            press(*card_hit("unwrap_pick", "KEEP"))
            state["phase"] = "keep_make"
            return .5
        if phase == "keep_make":
            if not wait(phase, lambda: card().spec["unwrap"] == "KEEP" and reveal("make") and settled(), limit=10):
                return .2
            press(*card_hit("make"))
            state["phase"] = "refused"
            return .8
        if phase == "refused":
            if not wait(phase, lambda: card() is not None and card().error is not None and reveal("make")):
                return .2
            c = card()
            checks["the_refusal_stays_on_the_card"] = c.phase == "compose" and c.error[0] == pixel_art.NO_UVS and \
                has_hit("make")
            state["measured"]["refusal"] = bpy.app.translations.pgettext_iface(c.error[0]).format(**c.error[1])
            capture("7-refusal")
            key('ESC')
            state["phase"] = "escaped"
            return .6
        if phase == "escaped":
            if not wait(phase, lambda: card() is None, limit=6):
                return .2
            bare = bpy.data.objects["NoUVs"]
            checks["escape_closes_and_the_cube_is_unchanged"] = \
                (len(bare.data.uv_layers), len(bare.data.materials), len(bpy.data.images)) == state["bare_before"]
            state["phase"] = "complete"
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


import qa_input  # noqa: E402  (synthetic clicks; after_clicks)
bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)
