# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every state of the Edit Bevels card, in English, German and Arabic, kept clear of its mesh (doc/angelo/bevel_edit.rst,
"The card"; card-kit rule CK-1).

Real default startup (Director). For each language (``qa_look``, restored to the run's own look after), the card is
opened on its own mesh, framed as View Selected frames it, and captured, named with the language
(``bevel-states-<n>-<state>-<language>.png``; ``-folded`` first where it opened folded, card_fold): no mesh selected; bevels found; a preview (the "As found" line, Apply
offered); a measured shape that is none of the named ones (the Shape row's **As Now**); no bevels found (with **Bevel
the Sharp Edges**); nothing sharp; a sharp box beveled from the card (the "New bevels" line); shape keys (refused,
**Done** only); some bevels refused (a warning, the rest still change); every bevel refused (never "No bevels found");
and the mesh after Apply. Each state checks what it shows; each card over a mesh checks card-kit CK-1 as drawn: at
most ``COVER_LIMIT`` of the mesh hidden, or open over more of it and see-through (``Plan.peek``), as ``card_fold``
draws it. The manifest's
``narrow`` variant runs it all in a 1024 x 700 window.

Run through ``run_native_suites.py --gui --include test_blender_bevel_edit_card_states_gui``; receipt
``bevel-edit-card-states-gui.json``. No provider, account or network.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import time
import traceback
from pathlib import Path

import bmesh
import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-bevel-edit-card-states-qa"))
OUT.mkdir(parents=True, exist_ok=True)
for name, folder in (("ANGELO_STATE_DIR", "state"), ("ANGELO_CONNECTIONS_DIR", "accounts"), ("ANGELO_LIBRARY_DIR", "library")):
    os.environ.setdefault(name, str(OUT / folder))   # run_native_suites sets them before the add-on starts.
from angelo_agent import product_env  # noqa: E402  (bundled add-on path)
sys.path.insert(0, str(Path(__file__).resolve().parent))  # qa_boot, inside the app.
import qa_boot  # noqa: E402
import qa_look  # noqa: E402
import bevel_card_qa as qa  # noqa: E402
import bevel_edit_refused_scene  # noqa: E402

product_env.clear('DISABLE_DEFAULT_CHAT')
REPORT = OUT / "bevel-edit-card-states-gui.json"
bpy.context.preferences.use_preferences_save = False
bpy.context.preferences.edit.use_global_undo = True
state = {"phase": "boot", "success": False, "checks": {}, "details": {}, "screenshots": [], "covers": {}}
checks, details = state["checks"], state["details"]
started = time.monotonic()
LANGUAGES = ("en_US", "de_DE", "ar_EG")
# Control labels each language must translate (German and Arabic): the card's own buttons and choices.
# (label, translation context): each looked up in the context the card draws it in ("As Now" is a Shape choice).
LABELS = (("Bevel the Sharp Edges", None), ("Remove Bevels", None), ("As Now", "Angelo"),
          ("Exact Width", None))


def check(name, value, detail=None):
    checks[name] = bool(value)
    if detail is not None:
        details[name] = detail
    return bool(value)


def lang():
    return state["language"]


def shot(index, name, obj=None):
    """Capture the window as ``bevel-states-<index>-<name>-<language>.png``; with ``obj``, check the card keeps it in
    view (CK-1)."""
    qa.capture(OUT, state["screenshots"], "bevel-states-%02d-%s-%s.png" % (index, name, lang()))
    if obj is not None:
        share, card_rect, mesh_rect = qa.cover(obj)
        plan, card = qa.plan(), qa.card()
        peek = plan is not None and getattr(plan, "peek", None) is not None
        folded = bool(card and card.fold.folded)
        state["covers"]["%s-%s" % (name, lang())] = {"share": share, "card": card_rect, "mesh": mesh_rect,
                                                     "folded": folded, "peek": peek}
        # card-kit CK-1: at most COVER_LIMIT of the mesh hidden; open over more of it than that, the card peeks
        # (see-through while the pointer is elsewhere), as card_fold draws it.
        check("%s_keeps_%s_in_view_%s" % (name, obj.name, lang()), share is not None and (
              share <= qa.COVER_LIMIT or peek),
              detail={"share": share, "card": card_rect, "mesh": mesh_rect, "folded": folded, "peek": peek})


def shown(name):
    """The card's snapshot after a state opened, with a check that the card is up."""
    card = qa.card()
    check("%s_card_is_shown_%s" % (name, lang()), card is not None)
    return card.source.snapshot() if card else None


def actions():
    plan = qa.plan()
    return {(a, v) for _r, a, v in plan.hits} if plan else set()


def show_only(obj):
    """``obj`` alone in view (hidden others), framed as View Selected frames it, and active."""
    layer = qa.main_window().view_layer
    for other in bpy.context.scene.objects:
        other.hide_set(other != obj, view_layer=layer)
    if obj is not None:
        qa.frame([obj], zoom=0)
    qa.activate(obj)


def open_on(name):
    obj = bpy.data.objects[name]
    show_only(obj)
    qa.open_card(obj)
    return obj


# A state is (name, steps): each step runs on its own tick, the last one closes the card or leaves none.
def no_mesh_open():
    show_only(None)
    qa.open_card(None)


def no_mesh_shot():
    snap = shown("no_mesh")
    check("no_mesh_offers_done_" + lang(), snap is not None and not snap.mesh and ("cancel", None) in actions())
    shot(1, "no-mesh")
    qa.click("cancel")


def found_shot():
    snap = shown("found")
    check("found_measures_the_crate_" + lang(), snap is not None and snap.strips == 12, detail=str(snap))
    shot(2, "found", bpy.data.objects["Crate"])
    qa.click("width_step", 2.0)


def preview_shot():
    snap = shown("preview")
    check("preview_is_changed_and_says_as_found_" + lang(), snap is not None and snap.changed and not snap.softened)
    shot(3, "preview", bpy.data.objects["Crate"])
    qa.click("cancel")


def as_now_shot():
    from angelo_agent import bevel_edit_logic as logic
    snap = shown("as_now")
    values = [v for v, label in logic.shape_steps(snap.measured_profile)] if snap else []
    own = [v for v, label in logic.shape_steps(snap.measured_profile) if label == logic.OWN_SHAPE] if snap else []
    check("measured_shape_shows_as_now_" + lang(), own and ("shape", own[0]) in actions(),
          detail={"measured_profile": snap.measured_profile if snap else None, "steps": values})
    shot(4, "as-now", bpy.data.objects["Odd"])
    qa.click("cancel")


def none_found_shot():
    snap = shown("none_found")
    check("none_found_offers_bevel_the_sharp_edges_" + lang(), snap is not None and snap.strips == 0 and
          ("soften", None) in actions())
    shot(5, "none-found", bpy.data.objects["Ball"])
    qa.click("soften")


def nothing_sharp_shot():
    snap = shown("nothing_sharp")
    check("nothing_sharp_after_soften_" + lang(), snap is not None and snap.softened and snap.strips == 0)
    shot(6, "nothing-sharp", bpy.data.objects["Ball"])
    qa.click("cancel")


def soften_click():
    qa.click("soften")


def softened_shot():
    snap = shown("softened")
    check("softened_shows_new_bevels_" + lang(), snap is not None and snap.softened and snap.strips == 12)
    shot(7, "softened", bpy.data.objects["Sharp"])
    qa.click("cancel")


def shape_keys_shot():
    shown("shape_keys")
    # Refused in both modes (its other shapes could not follow): nothing to change, Done to close.
    check("shape_keys_refused_with_done_" + lang(),
          ("cancel", None) in actions() and not {a for a, _v in actions()} & {"apply", "remove", "edit_mode"})
    shot(8, "shape-keys", bpy.data.objects["Keyed"])
    qa.click("cancel")


def refused_shot():
    snap = shown("refused")
    # The controls stay for the bevels that can change (Apply is offered once a choice changes something).
    check("some_refused_warns_and_keeps_the_rest_" + lang(), snap is not None and snap.refused > 0 and
          snap.strips > 0 and ("segments", snap.measured_segments) in actions(), detail=str(snap))
    shot(9, "refused", bpy.data.objects["Mixed"])
    qa.click("cancel")


def all_refused_shot():
    snap = shown("all_refused")
    # Bevels found that none can change: never "No bevels found", and Bevel the Sharp Edges is not offered.
    check("all_refused_is_not_none_found_" + lang(), snap is not None and snap.refused > 0 and snap.strips == 0 and
          ("soften", None) not in actions() and ("cancel", None) in actions(), detail=str(snap))
    shot(10, "all-refused", bpy.data.objects["Warped"])
    qa.click("cancel")


def done_change():
    qa.click("segments", 2)


def done_apply():
    qa.click("apply")


def done_shot():
    crate = bpy.data.objects["Crate"]
    check("apply_closes_the_card_and_keeps_the_change_" + lang(), qa.card() is None and
          qa.positions(crate.data) != state["original"])
    shot(11, "applied")
    with qa.override():
        bpy.ops.ed.undo()


def done_undone():
    check("one_undo_returns_the_crate_" + lang(), qa.positions(bpy.data.objects["Crate"].data) == state["original"])


def unfolded(index, name, obj_name):
    """After a card opened on ``obj_name``: when it opened folded (no corner left the mesh in view), capture and check
    the folded card, then open it with its chevron, as a person would, for the state's own steps."""
    def step():
        card = qa.card()
        if card is not None and card.fold.folded:
            shot(index, name + "-folded", bpy.data.objects[obj_name])
            snap, drawn = shown(name), qa.plan()
            marked = drawn is not None and any(op[0] == "icon" and op[1] == "alert" for op in drawn.ops)
            # Folded to its title bar, the card still says when some bevels can't be changed.
            check("folded_keeps_its_warning_%s_%s" % (name, lang()),
                  marked == bool(snap is not None and snap.mesh and snap.refused),
                  detail={"alert_mark": marked, "refused": bool(snap and snap.refused)})
            qa.click("collapse")
    return step


def opening(index, name, obj_name):
    return (lambda: open_on(obj_name), unfolded(index, name, obj_name))


STATES = (
    ("no_mesh", (no_mesh_open, no_mesh_shot)),
    ("found", opening(2, "found", "Crate") + (found_shot, preview_shot)),
    ("as_now", opening(4, "as-now", "Odd") + (as_now_shot,)),
    ("none_found", opening(5, "none-found", "Ball") + (none_found_shot, nothing_sharp_shot)),
    ("softened", opening(7, "softened", "Sharp") + (soften_click, softened_shot)),
    ("shape_keys", opening(8, "shape-keys", "Keyed") + (shape_keys_shot,)),
    ("refused", opening(9, "refused", "Mixed") + (refused_shot,)),
    ("all_refused", opening(10, "all-refused", "Warped") + (all_refused_shot,)),
    ("applied", opening(11, "applied", "Crate") + (done_change, done_apply, done_shot, done_undone)),
)


def build_scene():
    for obj in list(bpy.context.scene.objects):
        bpy.data.objects.remove(obj)
    crate = qa.make("Crate", qa.crate_bm())
    state["original"] = qa.positions(crate.data)
    qa.make("Odd", qa.crate_bm(profile=0.62), location=(4, 0, 0))   # A profile none of the named shapes match.
    ball = bmesh.new()
    bmesh.ops.create_uvsphere(ball, u_segments=32, v_segments=16, radius=1.0)
    qa.make("Ball", ball, location=(8, 0, 0))
    qa.make("Sharp", qa.crate_bm(width=0), location=(0, 4, 0))
    keyed = qa.make("Keyed", qa.crate_bm(), location=(4, 4, 0))
    keyed.shape_key_add(name="Basis")
    qa.make("Mixed", bevel_edit_refused_scene.mixed_bm(), location=(0, 8, 0))
    qa.make("Warped", bevel_edit_refused_scene.warped_bm(), location=(8, 4, 0))
    with qa.override():
        bpy.ops.ed.undo_push(message="Build the meshes")   # As a person's Add would: Apply's step comes after it.


def languages():
    view = bpy.context.preferences.view
    known = {item.identifier for item in view.bl_rna.properties["language"].enum_items}
    return [code for code in LANGUAGES if code == "en_US" or (bpy.app.build_options.international and code in known)]


def plan_steps():
    steps = []
    for code in languages():
        steps.append(("look", code))
        for name, parts in STATES:
            steps.extend((name, part) for part in parts)
    return steps


def tick():
    try:
        assert time.monotonic() - started < 420, "timed out in " + state["phase"]
        if "steps" not in state:
            import addon_utils
            if not addon_utils.check("angelo_agent")[1]:
                addon_utils.enable("angelo_agent", default_set=False, persistent=False)
            if not (qa_boot.started() and any(a.type == 'VIEW_3D' for a in qa.main_window().screen.areas)):
                return 0.5
            build_scene()
            state["steps"], state["index"], state["start_look"] = plan_steps(), 0, qa_look.current()
            check("german_and_arabic_are_available", len(state["steps"]) > 1 + 3 * len(STATES),
                  detail=[code for kind, code in state["steps"] if kind == "look"])
            return 0.6
        if state["index"] == len(state["steps"]):
            finish()
            return None
        kind, part = state["steps"][state["index"]]
        state["phase"] = "%s:%s" % (kind, getattr(part, "__name__", part))
        state["index"] += 1
        if kind == "look":
            qa_look.restore(state["start_look"])
            qa_look.apply(language=part)
            state["language"] = part
            if part != "en_US":
                from bpy.app.translations import pgettext_iface
                check("card_labels_are_translated_in_" + part,
                      all(pgettext_iface(label, ctx) != label for label, ctx in LABELS),
                      detail=[label for label, ctx in LABELS if pgettext_iface(label, ctx) == label])
            return 0.8
        part()
        return 0.6
    except Exception as error:   # noqa: BLE001  Any failure ends the suite with its reason.
        finish(error)
        return None


def finish(error=None):
    if "start_look" in state:
        qa_look.restore(state["start_look"])
    if error:
        state.update(success=False, error=str(error), traceback=traceback.format_exc())
    else:
        state.update(phase="complete", success=bool(checks) and all(checks.values()))
    state["seconds"] = round(time.monotonic() - started, 1)
    state.pop("start_look", None)
    state.pop("steps", None)
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_BEVEL_EDIT_CARD_STATES_GUI", json.dumps({"success": state["success"], "phase": state["phase"],
                                                          "failed": [k for k, v in checks.items() if not v]}),
          flush=True)
    bpy.ops.wm.quit_blender()


bpy.app.timers.register(tick, first_interval=1.0)
