# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Scatter card on an existing system: its wind, Paint, Make Editable and Rebuild (doc/angelo/scatter.rst, "The
card").

``angelo.scatter`` opens ``scatter_card.ScatterCard`` with ``system`` when the active object is a scatter system or its
wind (``scatter_wind.system_of``). The card is bound to what it was opened on: the window it was invoked in (it shows
only there, ``ScatterCard.bound_window``) and the system's ``session_uid`` (a rename keeps it; another object taking
the name does not have it). Every read and edit resolves both again, requires the system in that window's view
layer, and runs in that window's scene and view layer with its Undo step pushed there. This module lays out the
card's ``system`` phase (centred) and its ``realized`` result (corner) and runs their actions; split from
``scatter_card`` (500-line rule). ``read_info`` gathers what the layout shows, so the layouts are host-tested.

* **Wind**: strength (Off removes the wind object), direction as a compass seen from above, gust speed, one switch
  per layer. Each change runs ``scatter_wind.apply`` at once and is one Undo step.
* **Paint**: closes the card and starts the foliage brush on the system in the card's 3D view
  (``scatter_paint_ui``); offered with the reason it cannot paint when it cannot (``scatter_paint.check``).
* **Make Editable**: its count and every refusal come from ``scatter_realize.plan``, the checks the operator runs.
  Above ``scatter_realize.ASK_ABOVE`` objects the first click shows the measured estimate and a second click makes
  them. Once editable, **Bring Back Scatter**.
* **Rebuild Scatter**: offered, with the reason, on a system an earlier Angelo built (``scatter_system.outdated``).

A refusal shows in the interface language (``scatter_spec.refusal``'s template, and its reason's); the agent reads the
English.
"""

from . import card_kit as kit
from .ui_text import iface_, is_rtl, join, n_, plural_

STRENGTHS = (("off", n_("Off"), 0.0), ("gentle", n_("Gentle"), 3.0), ("moderate", n_("Moderate"), 7.0),
             ("strong", n_("Strong"), 14.0))           # Degrees of lean at a full gust.
SPEEDS = (("slow", n_("Slow"), 0.2), ("medium", n_("Medium"), 0.4), ("fast", n_("Fast"), 0.9))   # Gusts a second.
# A compass seen from above (+Y up): each arrow points where the wind blows, its key the degrees around Z from +X.
COMPASS = ((("135", "↖"), ("90", "↑"), ("45", "↗")), (("180", "←"), ("0", "→")),
           (("225", "↙"), ("270", "↓"), ("315", "↘")))
DIRECTIONS = tuple(cell for row in COMPASS for cell in row)
COMPASS_CELL = 52   # Logical pixels per arrow: wide enough at any card width the host allows.
SUBTITLE = n_("Add wind, or turn its instances into objects you can move or delete one by one.")
WIND, DIRECTION, SPEED = n_("Wind"), n_("Direction, seen from above"), n_("Gust speed")
SWAYS = n_("Sways in the wind")
EDITABLE = n_("Make editable")
EDITABLE_TEXT = n_("Places each instance as its own object (sharing its asset's mesh and materials) in a new "
                   "collection beside the scatter, one collection per layer. The scatter is hidden, and Undo or "
                   "Bring Back Scatter shows it again.")
MAKE_EDITABLE, BRING_BACK, REBUILD = n_("Make Editable"), n_("Bring Back Scatter"), n_("Rebuild Scatter")
PAINT = n_("Paint", "Angelo")
PAINT_TEXT = n_("Paint instances of a layer by hand, erase them or thin clumps; the scatter keeps placing its own "
                "around them.")
MAKE_THEM = n_("Make {count} Objects")
OUTDATED = n_("An earlier Angelo made this scatter: each point places every asset of a layer, large seeds repeat and "
              "culling can drop what the camera sees. Rebuild Scatter places it again with today's rules, keeping "
              "its settings.")
DONE_TEXT = n_("In the {collection} collection. Undo brings the scatter back.")
REALIZED = n_("These instances were made editable: their objects are in {collection}. Bring Back Scatter deletes "
              "those objects, with any changes to them, and shows the scatter again.")
RENDER_STALE = n_("Renders may drop instances of {layers}: an asset there now renders differently from the "
                  "viewport (a render-only modifier or setting added after scattering), and this scatter set up its "
                  "render culling before that. Scatter again to update it, or turn off Cull Render.")
GONE = n_("This scatter system is no longer in this window's scene.")
WINDOW_GONE = n_("The window this card was opened in has closed.")


def window_of(card):
    """The window the card was opened in, if it is still open."""
    import bpy
    from . import live_windows
    return live_windows.find(bpy.context.window_manager, live_windows.session(card.window_pointer)) if card.window_pointer else None


def where(card, window):
    """``(scene, view layer)`` the card reads and writes: its launch's (``card_scene.Scope``, held by identity,
    whatever its window shows now; W-20 r2 MUST-2), else ``window``'s; ``(None, None)`` once that scene is gone."""
    scope = getattr(card, "scene_scope", None)
    if scope is not None:   # Its own layer, None once deleted (never the scene's other one; W-20 r2 MUST-3).
        scene, layer = scope.scene, scope.layer_ref()
        return (scene, layer) if scene is not None and layer is not None else (None, None)
    return (window.scene, window.view_layer) if window is not None else (None, None)


def system_of(card, window):
    """The card's system by its session id (rename-stable), if it is still a scatter system in the card's view
    layer (``where``)."""
    import bpy
    from . import scatter_wind
    obj = next((obj for obj in bpy.data.objects if obj.session_uid == card.system_uid), None)
    if obj is None or window is None or scatter_wind.system_of(obj) is not obj:
        return None
    layer = where(card, window)[1]
    return obj if layer is not None and any(other == obj for other in layer.objects) else None   # By identity.


def read_info(card):
    """What the card shows about its system, read in its window's scene (None when the system is gone)."""
    import bpy
    from . import scatter_paint, scatter_realize, scatter_spec, scatter_system, scatter_wind
    window = window_of(card)
    system = system_of(card, window)
    if system is None:
        return None
    layers = scatter_system._layers(system)
    wind = scatter_wind.wind_of(system)
    info = {"name": system.name, "instances": 0, "estimate": None, "editable": "", "refusal": "", "problem": "",
            "outdated": scatter_system.outdated(system), "sway": {},
            "layers": [{"name": layer["name"], "wind": layer.get("wind", 1.0)} for layer in layers],
            "wind": None, "render_stale": [] if scatter_system.outdated(system)
            else scatter_system.render_stale(system), "paint_refusal": ""}
    if scatter_realize.record(system) is not None:
        collection = scatter_realize.realized_collection(system)
        info["editable"] = collection.name if collection is not None else "?"
    elif not info["outdated"]:
        # A window override resets the scene, so the card's scene and view layer go in a nested one.
        scene, layer = where(card, window)
        with bpy.context.temp_override(window=window), \
                bpy.context.temp_override(scene=scene, view_layer=layer):
            try:
                info["instances"], info["estimate"] = scatter_realize.count(bpy.context, system)
            except scatter_spec.ScatterError as error:
                info["refusal"] = shown(error)
        try:
            scatter_paint.check(system)
        except scatter_spec.ScatterError as error:
            info["paint_refusal"] = shown(error)
    if wind is not None:
        try:
            info["wind"] = scatter_wind.settings(wind, system)
            info["sway"] = scatter_wind.sway_of(system, wind)
        except scatter_spec.ScatterError as error:
            info["problem"] = shown(error)
    return info


def shown(error):
    """A refusal as the card shows it: translated from its template and its reason's, else its own words
    (``scatter_spec.shown``)."""
    from . import scatter_spec
    return scatter_spec.shown(error)


def strength_key(info):
    wind = info["wind"]
    if wind is None:
        return "off"
    return next((key for key, _label, degrees in STRENGTHS if abs(degrees - wind["strength"]) < 1e-3), None)


def direction_key(info):
    if info["wind"] is None:
        return None
    degrees = info["wind"]["direction"] % 360.0
    return next((key for key, _arrow in DIRECTIONS if abs(float(key) - degrees) < 1e-3), None)


def speed_key(info):
    if info["wind"] is None:
        return None
    return next((key for key, _label, rate in SPEEDS if abs(rate - info["wind"]["frequency"]) < 1e-4), None)


def subtitle(info):
    if info is None or info["editable"] or info["outdated"] or info["refusal"]:
        return iface_(SUBTITLE)
    return join([plural_(info["instances"], "{count} instance in {layers}", "{count} instances in {layers}",
                         layers=plural_(len(info["layers"]), "{count} layer", "{count} layers")),
                 iface_(SUBTITLE)], separator=" ")


def compass_rows(rtl):
    """The compass's rows in drawing order: reversed in a right-to-left language, whose draw mirrors the card, so
    every arrow still sits on the side it points to."""
    return [tuple(reversed(row)) if rtl else row for row in COMPASS]


def _compass(b, info):
    width = min(b.inner, 3 * COMPASS_CELL * b.s)
    selected = direction_key(info)
    for row in compass_rows(is_rtl()):
        b.segmented("direction", list(row), selected, width=width)
        b.gap(4)


def _wind(b, info):
    from . import scatter_card
    b.paragraph(iface_(WIND), 15, kit.TEXT)
    b.gap(6)
    if info["problem"]:   # A wind that cannot be read (its layers or inputs changed): only Off still works.
        b.segmented("strength", [(key, iface_(label)) for key, label, _value in STRENGTHS[:1]], None)
    else:
        b.segmented("strength", [(key, iface_(label)) for key, label, _value in STRENGTHS], strength_key(info))
    if info["wind"] is not None and not info["problem"]:
        b.gap(12)
        b.paragraph(iface_(DIRECTION), 12.5, x=b.pad + 2 * b.s)
        b.gap(4)
        _compass(b, info)
        b.gap(8)
        b.paragraph(iface_(SPEED), 12.5, x=b.pad + 2 * b.s)
        b.gap(4)
        b.segmented("speed", [(key, iface_(label)) for key, label, _value in SPEEDS], speed_key(info))
        b.gap(10)
        for layer in info["layers"]:
            b.toggle("sway", layer["name"], scatter_card.label(layer["name"]),
                     info["sway"].get(layer["name"], 0.0) > 0.0, caption=iface_(SWAYS))
            b.gap(4)
    elif info["problem"]:
        b.gap(8)
        b.notice(scatter_card.WARN, info["problem"])


def large(info):
    """Whether Make Editable asks first at this size (``scatter_spec.ASK_ABOVE``)."""
    from . import scatter_spec
    return info["instances"] > scatter_spec.ASK_ABOVE


def compose(card, b):
    """The ``system`` phase below the card's heading."""
    from . import scatter_card
    info = card.info
    if info is None:
        b.notice(scatter_card.WARN, iface_(GONE if card.window_pointer is None or window_of(card) is not None
                                           else WINDOW_GONE))
        b.gap(18)
        b.buttons([("close", None, iface_(scatter_card.CLOSE), "primary", True)])
        return
    actions = [("close", None, iface_(scatter_card.CLOSE), "secondary", True)]
    if not info["editable"]:
        _wind(b, info)
        b.gap(16)
        b.rule()
        b.gap(14)
    if info.get("render_stale"):
        b.notice(scatter_card.WARN, iface_(RENDER_STALE, layers=", ".join(
            scatter_card.label(name) for name in info["render_stale"])))
        b.gap(10)
    if info["outdated"]:
        b.notice(scatter_card.WARN, iface_(OUTDATED))
        actions.append(("rebuild", None, iface_(REBUILD), "primary", True))
    elif info["editable"]:
        b.notice(scatter_card.INFO, iface_(REALIZED, collection=info["editable"]))
        actions.append(("restore", None, iface_(BRING_BACK), "primary", True))
    else:
        b.paragraph(iface_(PAINT), 15, kit.TEXT)
        b.gap(6)
        b.paragraph(iface_(PAINT_TEXT), 12.5, kit.MUTED)
        if info.get("paint_refusal"):
            b.gap(8)
            b.notice(scatter_card.WARN, info["paint_refusal"])
        b.gap(8)
        b.buttons([("paint", None, iface_(PAINT), "secondary", not info.get("paint_refusal"))])
        b.gap(16)
        b.paragraph(iface_(EDITABLE), 15, kit.TEXT)
        b.gap(6)
        b.paragraph(iface_(EDITABLE_TEXT), 12.5, kit.MUTED)
        if info["refusal"]:
            b.gap(8)
            b.notice(scatter_card.WARN, info["refusal"])
        if card.confirming and large(info):
            b.gap(8)
            b.notice(scatter_card.WARN, card.estimate_text)
            actions.append(("realize", "confirm", iface_(MAKE_THEM, count=info["instances"]), "primary", True))
        else:
            actions.append(("realize", None, iface_(MAKE_EDITABLE), "primary",
                            info["instances"] > 0 and not info["refusal"]))
    if getattr(card, "left_note", ""):   # What Bring Back left, emptied, for the person.
        b.gap(10)
        b.notice(scatter_card.INFO, card.left_note)
    if card.error:
        b.gap(10)
        b.notice(scatter_card.ERROR, card.error)
    b.gap(18)
    b.buttons(actions)


def result(card, b):
    """The ``realized`` phase's corner card."""
    from . import scatter_card
    receipt = card.receipt or {}
    lines = ["%s: %d" % (scatter_card.label(layer["name"]), layer["objects"]) for layer in receipt.get("layers", ())]
    count = receipt.get("objects", 0)
    card._heading(b, "check", plural_(count, "Made {count} object editable", "Made {count} objects editable"),
                  "\n".join(lines))
    b.paragraph(iface_(DONE_TEXT, collection=receipt.get("collection", "")), 12.5, kit.MUTED)
    b.gap(12)


def act(card, action, value):
    """Run a ``system`` phase action; True when it was one."""
    card.left_note = ""   # Bring Back's note on what it left belongs to its own result only.
    if action == "strength":
        degrees = next(amount for key, _label, amount in STRENGTHS if key == value)
        _apply_wind(card, strength=degrees)
    elif action == "direction":
        _apply_wind(card, direction=float(value))
    elif action == "speed":
        _apply_wind(card, frequency=next(rate for key, _label, rate in SPEEDS if key == value))
    elif action == "sway":
        layer = next(item for item in card.info["layers"] if item["name"] == value)
        on = card.info["sway"].get(value, 0.0) > 0.0
        _apply_wind(card, sway={value: 0.0 if on else (layer["wind"] or 1.0)})
    elif action == "realize":
        if value != "confirm" and card.info and large(card.info):
            _ask(card)   # The first click on a large scatter shows what it costs; the second makes them.
        else:
            _realize(card, confirm=card.info["instances"] if value == "confirm" else False)   # Only what it showed.
    elif action in {"restore", "rebuild"}:
        _system_action(card, action)
    else:
        return False
    return True


def paint(card, host):
    """Paint: the card closes and the brush starts on its system in the card's 3D view."""
    from . import scatter_paint_ui
    window = window_of(card)
    system = system_of(card, window)
    area = card.target_area(window) if window is not None else None
    if system is None or area is None:
        card.info = read_info(card)
        return
    host.close("closed")
    scatter_paint_ui.start(window, area, system.name)


def _run(card, message, work):
    """``work(context, system)`` in the card's own window, scene and view layer, then one Undo step named
    ``message`` there; a refusal stays on the card in the interface language."""
    import bpy
    from . import scatter_spec
    window = window_of(card)
    system = system_of(card, window)
    try:
        if window is None:
            raise scatter_spec.refusal(WINDOW_GONE, code="STALE_CONTEXT")
        if system is None:
            raise scatter_spec.refusal(GONE, code="STALE_CONTEXT")
        scene, layer = where(card, window)   # Its launch's, never the window's other layer (W-20 r2 MUST-2).
        with bpy.context.temp_override(window=window), \
                bpy.context.temp_override(scene=scene, view_layer=layer):
            outcome = work(bpy.context, system)
            bpy.ops.ed.undo_push(message=message)
        card.error = ""
        return outcome
    except scatter_spec.ScatterError as error:
        card.error = shown(error)
        return None
    finally:
        card.confirming = False
        card.info = read_info(card)


def _ask(card):
    from . import scatter_spec
    cost = card.info["estimate"] or scatter_spec.estimate(card.info["instances"], 0)
    card.estimate_text = shown(scatter_spec.ask(card.info["instances"], cost))
    card.confirming = True


def _apply_wind(card, **values):
    from . import scatter_wind
    _run(card, "Scatter Wind", lambda context, system: scatter_wind.apply(context, system, **values))  # i18n: undo


def _realize(card, confirm):
    from . import scatter_realize
    receipt = _run(card, "Make Scatter Editable",   # i18n: undo history entry, named in English
                   lambda context, system: scatter_realize.realize(context, system, confirm=confirm))
    if receipt is not None:
        card.receipt, card.phase = receipt, "realized"


def _system_action(card, action):
    from . import scatter_realize, scatter_system
    if action == "restore":
        from .scatter_restore import left_text
        receipt = _run(card, "Bring Back Scatter",   # i18n: undo history entry, named in English
                       lambda context, system: scatter_realize.restore(context, system))
        card.left_note = left_text(receipt) if receipt is not None else ""
    else:
        _run(card, "Rebuild Scatter",   # i18n: undo history entry, named in English
             lambda context, system: scatter_system.rebuild(context, system))
