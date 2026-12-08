# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Edit Bevels card in a real window (doc/angelo/bevel_edit.rst, "The card").

Real default startup (Director). The card is answered with simulated clicks at its drawn rectangles. Covered, each
with a screenshot:

* the + menu lists Edit Bevels and its operator opens the corner card on a beveled crate, showing what it measures;
* Segments 6, Width 2×, Shape Chamfer, and an exact width typed as "5 cm": after each, the mesh equals Blender's
  bevel of the sharp crate with those values (the preview never compounds); a width that is not one ("abc") shows
  the field's error and changes nothing;
* Cancel puts the mesh back exactly; Apply keeps the change and one Undo returns the original; Remove Bevels gives
  the sharp crate and one Undo returns the original;
* states: a sphere (no bevels found, then nothing sharp), a sharp box beveled from the card, a mesh with shape keys
  (refused: Done only) and the card at twice the interface scale (``qa_look``); every state in English, German
  and Arabic, and the card kept clear of its mesh, is test_blender_bevel_edit_card_states_gui;
* opened in Edit Mode with one face of one of two crates selected: only that crate changes, and the card returns to
  Edit Mode.

Run through ``run_native_suites.py --gui --include test_blender_bevel_edit_card_gui``; receipt
``bevel-edit-card-gui.json``. No provider, account or network.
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

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-bevel-edit-card-qa"))
OUT.mkdir(parents=True, exist_ok=True)
for name, folder in (("ANGELO_STATE_DIR", "state"), ("ANGELO_CONNECTIONS_DIR", "accounts"), ("ANGELO_LIBRARY_DIR", "library")):
    os.environ.setdefault(name, str(OUT / folder))   # run_native_suites sets them before the add-on starts.
from angelo_agent import product_env  # noqa: E402  (bundled add-on path)
sys.path.insert(0, str(Path(__file__).resolve().parent))  # qa_boot, inside the app.
import qa_boot  # noqa: E402

product_env.clear('DISABLE_DEFAULT_CHAT')
REPORT = OUT / "bevel-edit-card-gui.json"
bpy.context.preferences.use_preferences_save = False
bpy.context.preferences.edit.use_global_undo = True
state = {"phase": "boot", "success": False, "checks": {}, "details": {}, "screenshots": []}
checks, details = state["checks"], state["details"]
started = time.monotonic()
WIDTH, SEGMENTS = 0.12, 3


def check(name, value, detail=None):
    checks[name] = bool(value)
    if detail is not None:
        details[name] = detail
    return bool(value)


from bevel_card_qa import (activate, click, key, make, main_window, open_card, override,  # noqa: E402
                           positions, card, equals_bevel)
import bevel_card_qa as qa  # noqa: E402
import qa_look  # noqa: E402


def capture(name):
    qa.capture(OUT, state["screenshots"], name)


def crate_bm(width=WIDTH, segments=SEGMENTS, profile=0.5, offset=(0, 0, 0)):
    return qa.crate_bm(width, segments, profile, offset)


# Each step returns True when it is done; the next step runs on the next tick.
def step_boot():
    import addon_utils
    if not addon_utils.check("angelo_agent")[1]:
        addon_utils.enable("angelo_agent", default_set=False, persistent=False)
    return True


def step_settle():
    if not (qa_boot.started() and any(a.type == 'VIEW_3D' for a in main_window().screen.areas)):
        return False
    from angelo_agent import chat_destinations
    feature = chat_destinations.feature("bevel_edit")
    check("plus_menu_lists_edit_bevels", feature is not None and feature.operator == "angelo.bevel_edit_tool")
    for obj in list(bpy.context.scene.objects):
        bpy.data.objects.remove(obj)
    crate = make("Crate", crate_bm())
    state["original"] = positions(crate.data)
    activate(crate)
    with override():
        bpy.ops.view3d.view_axis(type='FRONT')
        bpy.ops.view3d.view_orbit(angle=0.5, type='ORBITUP')
        bpy.ops.view3d.view_orbit(angle=0.6, type='ORBITLEFT')
        bpy.ops.view3d.view_selected()
        bpy.ops.view3d.zoom(delta=-4)   # Room for the card: the whole crate shows beside it.
        bpy.ops.ed.undo_push(message="Build the crate")   # As a person's Add would: the card's Undo comes after it.
    return True


def step_open():
    open_card(bpy.data.objects["Crate"])
    return True


def step_found():
    shown = card()
    snapshot = shown.source.snapshot() if shown else None
    check("card_measures_the_crate", snapshot is not None and snapshot.strips == 12 and
          abs(snapshot.measured_width - WIDTH) < 1e-3 and snapshot.measured_segments == SEGMENTS,
          detail=str(snapshot))
    capture("1-found.png")
    click("segments", 6)
    return True


def step_segments():
    check("segments_6_previews", equals_bevel(None, WIDTH, 6, 0.5),
          detail={"expected_segments": 6, "preview_faces": len(qa.preview_geometry()[2])})
    click("width_step", 2.0)
    return True


def step_width():
    check("width_2x_previews", equals_bevel(None, 2 * WIDTH, 6, 0.5),
          detail={"expected_width": 2 * WIDTH, "width": card().source.snapshot().width})
    click("shape", 0.25)
    return True


def step_shape():
    check("chamfer_previews", equals_bevel(None, 2 * WIDTH, 6, 0.25),
          detail={"expected_profile": 0.25, "profile": card().source.snapshot().profile})
    capture("2-changed.png")
    shown = card()
    shown.act("width_field", None, _Host())
    shown.width_field.text = "5 cm"
    key('RET')
    return True


def step_typed():
    check("typed_width_previews", equals_bevel(None, 0.05, 6, 0.25),
          detail={"expected_width": 0.05, "width": card().source.snapshot().width_exact})
    shown = card()
    shown.act("width_field", None, _Host())
    shown.width_field.text = "abc"
    key('RET')
    return True


def step_bad_width():
    shown = card()
    check("bad_width_shows_its_error_and_changes_nothing",
          shown is not None and shown.width_field.error and equals_bevel(None, 0.05, 6, 0.25))
    capture("3-bad-width.png")
    click("cancel")
    return True


def step_cancelled():
    check("cancel_puts_the_mesh_back", card() is None and positions(bpy.data.objects["Crate"].data) ==
          state["original"])
    open_card(bpy.data.objects["Crate"])
    return True


def step_apply_open():
    click("segments", 2)
    return True


def step_apply():
    click("apply")
    return True


def step_applied():
    crate = bpy.data.objects["Crate"]
    check("apply_keeps_the_change", card() is None and equals_bevel(crate, WIDTH, 2, 0.5))
    with override():
        bpy.ops.ed.undo()
    return True


def step_undone():
    check("one_undo_returns_the_original", positions(bpy.data.objects["Crate"].data) == state["original"])
    open_card(bpy.data.objects["Crate"])
    return True


def step_remove():
    click("remove")
    return True


def step_removed():
    crate = bpy.data.objects["Crate"]
    check("remove_gives_the_sharp_crate", card() is None and len(crate.data.polygons) == 6)
    with override():
        bpy.ops.ed.undo()
    return True


def step_remove_undone():
    check("one_undo_returns_the_bevels", positions(bpy.data.objects["Crate"].data) == state["original"])
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=32, v_segments=16, radius=1.0)
    ball = make("Ball", bm, location=(4, 0, 0))
    open_card(ball)
    return True


def step_none_found():
    shown = card()
    check("sphere_shows_no_bevels_found", shown is not None and shown.source.snapshot().strips == 0)
    capture("4-none-found.png")
    click("soften")
    return True


def step_nothing_sharp():
    shown = card()
    snapshot = shown.source.snapshot() if shown else None
    check("sphere_has_nothing_sharp_to_bevel", snapshot is not None and snapshot.softened and snapshot.strips == 0)
    capture("4b-nothing-sharp.png")
    click("cancel")
    return True


def step_open_sharp():
    open_card(make("Sharp", crate_bm(width=0), location=(0, 4, 0)))
    return True


def step_soften():
    click("soften")
    return True


def step_softened():
    shown = card()
    snapshot = shown.source.snapshot() if shown else None
    check("softened_box_shows_its_new_bevels", snapshot is not None and snapshot.strips == 12 and
          snapshot.measured_segments == 3, detail=str(snapshot))
    capture("4c-softened.png")
    click("apply")
    return True


def step_softened_applied():
    sharp = bpy.data.objects["Sharp"]
    width = 0.01 * (2 * 3 ** 0.5)   # One percent of the box's diagonal.
    check("soften_applies_a_round_bevel", card() is None and equals_bevel(sharp, width, 3, 0.5))
    bpy.data.objects.remove(sharp)
    return True


def step_open_keyed():
    keyed = make("Keyed", crate_bm(), location=(-4, 0, 0))
    keyed.shape_key_add(name="Basis")
    open_card(keyed)
    return True


def step_shape_keys():
    shown = card()
    drawn = qa.plan()
    offered = {a for _r, a, _v in drawn.hits} if drawn is not None else set()
    # Refused in both modes (its other shapes could not follow): Done only, nothing that would change it.
    check("shape_keys_refused", shown is not None and shown.source.shape_keys() and "cancel" in offered
          and not offered & {"apply", "remove", "edit_mode", "width_step", "segments", "shape"},
          detail=sorted(offered))
    capture("5-shape-keys.png")
    click("cancel")
    return True


def step_open_scaled():
    state["look"] = qa_look.apply(scale=2.0)   # Restored to the run's own look, never to a fixed one.
    open_card(bpy.data.objects["Crate"])
    return True


def step_scaled():
    shown, drawn = card(), qa.plan()
    _area, region = qa.view3d()
    x, y, w, h = drawn.card if drawn is not None else (0, 0, 0, 0)
    # At twice the interface scale the whole card is inside the 3D view (card_kit.fit shrinks it only to fit).
    check("card_fits_the_view_at_twice_the_scale", shown is not None and drawn is not None and w > 0
          and x >= 0 and y >= 0 and x + w <= region.width + 0.5 and y + h <= region.height + 0.5,
          detail={"card": [x, y, w, h], "region": [region.width, region.height],
                  "scale": getattr(drawn, "scale", None)})
    capture("7-scale-2.png")
    click("cancel")
    return True


def step_open_pair():
    qa_look.restore(state.pop("look"))
    for name in ("Ball", "Keyed", "Crate"):
        bpy.data.objects.remove(bpy.data.objects[name])
    bm = crate_bm()
    mesh = bpy.data.meshes.new("second")
    crate_bm(offset=(4, 0, 0)).to_mesh(mesh)   # Freed with the mesh: to_mesh keeps no reference.
    bm.from_mesh(mesh)
    bpy.data.meshes.remove(mesh)
    pair = make("Pair", bm)
    qa.bind_vertices(pair, tuple(v.index for v in pair.data.vertices if v.co.x > 3.0)[:3])
    activate(pair)
    with override():
        bpy.ops.ed.undo_push(message="Build the pair")
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_mode(type='FACE')
        bpy.ops.mesh.select_all(action='DESELECT')
        bpy.ops.object.mode_set(mode='OBJECT')
    face = next(p for p in pair.data.polygons if p.center.x < 1.5 and p.area < 0.02)
    face.select = True
    with override():
        bpy.ops.object.mode_set('EXEC_DEFAULT', True, mode='EDIT')
        bpy.ops.ed.undo_push(message="Select a face")   # As a person's selection would: Apply's step comes after it.
        state["pair_before"] = qa.geometry_and_bindings(pair)
        bpy.ops.angelo.bevel_edit_tool('EXEC_DEFAULT')
    return True


def step_edit_mode():
    shown = card()
    check("edit_mode_selection_scopes_the_card", shown is not None and shown.source.snapshot().strips == 12)
    click("segments", 1)
    return True


def step_edit_mode_apply():
    click("apply")
    return True


def step_edit_mode_done():
    pair = bpy.data.objects["Pair"]
    one_crate = len(crate_bm().faces)
    chamfered = len(crate_bm(WIDTH, 1).faces)
    check("only_the_selected_crate_changed", len(pair.data.polygons) == one_crate + chamfered,
          detail=[len(pair.data.polygons), one_crate + chamfered])
    check("card_returns_to_edit_mode", pair.mode == 'EDIT')
    state["pair_committed"] = qa.geometry_and_bindings(pair)
    return True


def step_edit_mode_undo():
    with override():
        result = bpy.ops.ed.undo()
    pair = bpy.data.objects.get("Pair")
    after = qa.geometry_and_bindings(pair) if pair is not None else None
    before = state.pop("pair_before")
    check("one_undo_after_edit_mode_apply_restores_geometry_and_bindings",
          result == {'FINISHED'} and pair is not None and pair.mode == 'EDIT' and after == before,
          detail={"geometry_restored": after is not None and after[:3] == before[:3],
                  "bindings_restored": after is not None and after[3:] == before[3:]})
    return True


def step_edit_mode_redo():
    with override():
        result = bpy.ops.ed.redo()
    pair = bpy.data.objects.get("Pair")
    check("redo_after_edit_mode_apply_restores_committed_geometry_bindings_and_mode",
          result == {'FINISHED'} and pair is not None and pair.mode == 'EDIT' and
          qa.geometry_and_bindings(pair) == state.pop("pair_committed"))
    return True


def step_cancel_after_rename():
    pair = bpy.data.objects["Pair"]
    if pair.mode == 'EDIT':
        with override():
            bpy.ops.object.mode_set(mode='OBJECT')
    obj = make("Preview target", crate_bm())
    qa.bind_vertices(obj)
    before = qa.geometry_and_bindings(obj)
    # A separate mesh remains untouched across replacement and a later Undo/Redo.
    shared = bpy.data.objects.new("Neighbor preview mesh", obj.data.copy())
    bpy.context.scene.collection.objects.link(shared)
    qa.bind_vertices(shared)
    shared_before = qa.geometry_and_bindings(shared)
    open_card(obj)
    source = card().source
    source.set(segments=1)
    staged = qa.preview_geometry()
    private = qa.geometry_and_bindings(obj) == before and qa.geometry_and_bindings(shared) == shared_before
    check("preview_draws_changed_geometry_with_untouched_hooks", source.changed and staged != before[:3] and private,
          detail={"expected": "changed preview, original users unchanged", "preview_faces": len(staged[2]),
                  "original_faces": len(before[2]), "users_unchanged": private})
    obj.name = "Renamed preview target"
    obj.data.name = "Renamed preview mesh"
    # Reusing the old name must not redirect a restoration.
    decoy = make("Preview target", crate_bm(width=0))
    decoy_before = qa.geometry_and_bindings(decoy)
    card().act("cancel", None, _HostForClose())
    check("cancel_after_rename_restores_the_bound_geometry_and_bindings",
          card() is None and qa.geometry_and_bindings(obj) == before and
          qa.geometry_and_bindings(shared) == shared_before and qa.geometry_and_bindings(decoy) == decoy_before)
    return True


def step_foreign_undo_and_active_base():
    for name, case in (("undo_and_redo_during_preview", qa.undo_with_previews),
                       ("edit_mode_apply_refuses_changed_active_base", qa.apply_after_active_change)):
        passed, observed = case(bpy.data.objects["Renamed preview target"], bpy.data.objects["Preview target"])
        check(name, passed, detail=observed)
    return True


def step_cancel_after_replacement():
    obj = bpy.data.objects["Renamed preview target"]
    shared = bpy.data.objects["Neighbor preview mesh"]
    shared_before = qa.geometry_and_bindings(shared)
    obj["_angelo_bevel_edit"] = {"existing": 35}
    open_card(obj)
    shown = card()
    shown.source.set(segments=1)
    replacement = make("Replacement", crate_bm(width=0)).data
    obj.data = replacement
    before = qa.geometry_and_bindings(obj)
    shown.act("cancel", None, _HostForClose())
    check("cancel_after_replacing_data_closes_and_reports_without_writing",
          card() is None and shown.source.closed and bool(shown.source.error) and
          obj.data == replacement and qa.geometry_and_bindings(obj) == before and
          qa.geometry_and_bindings(shared) == shared_before and obj["_angelo_bevel_edit"].get("existing") == 35,
          detail={"expected_receipt": 35, "receipt": obj["_angelo_bevel_edit"].to_dict(),
                  "replacement_kept": obj.data == replacement, "closed": shown.source.closed})
    return True


class _Host:
    """For calling a card's act directly where a click is not the point (typing a width)."""
    def redraw(self):
        pass

    def close(self, how):
        pass


class _HostForClose(_Host):
    def close(self, how):
        from angelo_agent import card_host
        card_host.close(how)


STEPS = [step_boot, step_settle, step_open, step_found, step_segments, step_width, step_shape, step_typed,
         step_bad_width, step_cancelled, step_apply_open, step_apply, step_applied, step_undone, step_remove,
         step_removed, step_remove_undone, step_none_found, step_nothing_sharp, step_open_sharp,
         step_soften, step_softened, step_softened_applied, step_open_keyed, step_shape_keys,
         step_open_scaled, step_scaled, step_open_pair, step_edit_mode,
         step_edit_mode_apply, step_edit_mode_done, step_edit_mode_undo, step_edit_mode_redo,
         step_cancel_after_rename, step_foreign_undo_and_active_base, step_cancel_after_replacement]


def finish(error=None):
    if error:
        state.update(success=False, error=str(error), traceback=traceback.format_exc())
    else:
        state.update(phase="complete", success=bool(checks) and all(checks.values()))
    state["seconds"] = round(time.monotonic() - started, 1)
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_BEVEL_EDIT_CARD_GUI", json.dumps({"success": state["success"], "phase": state["phase"],
                                                   "failed": [k for k, v in checks.items() if not v]}), flush=True)
    bpy.ops.wm.quit_blender()


def tick():
    try:
        assert time.monotonic() - started < 240, "timed out in " + state["phase"]
        index = state.setdefault("step", 0)
        state["phase"] = STEPS[index].__name__
        if STEPS[index]():
            state["step"] = index + 1
            if state["step"] == len(STEPS):
                finish()
                return None
        return 0.6
    except Exception as error:   # noqa: BLE001  Any failure ends the suite with its reason.
        finish(error)
        return None


bpy.app.timers.register(tick, first_interval=1.0)
