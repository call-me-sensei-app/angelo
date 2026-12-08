# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Replay Edit Bevels and Insert Detail in one isolated Angelo window.

Run with ``run_native_suites.py --gui --include test_blender_bevel_edit_proof_gui``. Read the named checks,
observations and before/preview/after/Undo/Redo screenshots in ``bevel-edit-proof-gui.json``. No provider,
account or network. A failing check leaves evidence and the replay proceeds to the next action.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import time
import traceback
from pathlib import Path

import addon_utils
import bpy

import bevel_card_qa as qa  # noqa: E402
import bevel_proof_steps as steps  # noqa: E402
import qa_boot  # noqa: E402
import qa_input  # noqa: E402
import qa_waits  # noqa: E402
from angelo_agent import live_windows, product_env  # noqa: E402

assert not bpy.app.background
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-bevel-edit-proof-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "bevel-edit-proof-gui.json"
product_env.clear('DISABLE_DEFAULT_CHAT')
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
bpy.context.preferences.edit.use_global_undo = True

DRAG_OPERATOR = "MESH_OT_bevel_edit"
INSERT_OPERATOR = "ANGELO_OT_insert_detail"
DRAG_SETTINGS = ("width_scale", "segments", "profile")
INSERT_SETTINGS = ("conform", "keep_detail")
EXACT_STATE = "ordered geometry, sampled UVs, face indices, corner normals and weights, facts, and scene state"
SOURCE_FINDINGS = {
    "drag_apply.facts_record_applied_settings": {
        "source": ["source/blender/bmesh/tools/bmesh_bevel_edit_rebevel.cc (rebevel)",
                   "source/blender/editors/mesh/editmesh_bevel_edit_run.cc (store_facts)"],
        "scenario": "Confirm after two wheel steps and an upward profile drag.",
        "failed_invariant": "The rebuilt extrema must describe the passes that produced bevel faces.",
    },
    "drag_apply.undo_exact": {
        "source": ["source/blender/editors/mesh/editmesh_bevel_edit_modal.cc (bevel_edit_confirm)",
                   "source/blender/editors/mesh/editmesh_bevel_edit_run.cc (store_facts)",
                   "source/blender/editors/mesh/editmesh_undo.cc",
                   "source/blender/editors/undo/ed_undo.cc (ED_undo_push_op)"],
        "scenario": "Undo a confirmed drag in Edit Mode without switching modes.",
        "failed_invariant": "Undo must restore the original edit mesh and Object receipt together.",
    },
}
started = time.monotonic()
state = {"phase": "boot", "success": False, "checks": {}, "details": {}, "screenshots": []}


class Trial:
    """The start checkpoint and read-only observations for one action in the replay."""

    def __init__(self, name):
        self.name = name

    def check(self, key, condition, expected, observed):
        name = f"{self.name}.{key}"
        assert name in state["checks"], name
        state["checks"][name] = bool(condition)
        state["details"][name] = {"expected": expected, "observed": observed}

    def capture(self, stage):
        path = qa.capture(OUT, state["screenshots"], f"{self.name.replace('_', '-')}-{stage}.png")
        assert path.is_file() and path.stat().st_size, f"Screenshot missing or empty: {path.name}"

    def begin(self):
        # Seed the state produced by fixture construction, as the person's preceding operation would have done.
        # The baseline is already in the action's mode, with the actual input selection and facts.
        qa.main_window().view_layer.update()
        with qa.override():
            assert bpy.ops.ed.undo_push(message="Prepare " + self.name) == {'FINISHED'}
        self.history = steps.undo_stack()
        self.before = steps.snapshot()
        self.capture("before")

    def after(self):
        self.capture("after")
        return steps.snapshot()

    def compare(self, key, expected, actual, description, result=None):
        diffs = steps.differences(expected, actual)
        observed = {"differences": diffs, "active_object": actual["active_object"], "objects": actual["object_ids"]}
        if result is not None:
            observed["operator_result"] = result
        self.check(key, not diffs and (result is None or result == ['FINISHED']), description, observed)

    def no_change(self, after):
        self.compare("state_unchanged", self.before, after, f"Cancel leaves the same {EXACT_STATE}.")
        current = steps.undo_stack()
        self.check("no_undo_step", current == self.history, "The Undo stack and its active position are unchanged.",
                   {"before": steps.undo_position(self.history), "after": steps.undo_position(current),
                    "entries_equal": self.history[1] == current[1]})

    def round_trip(self, after):
        baseline = steps.undo_position(self.history)
        saved = steps.undo_position(steps.undo_stack())
        self.check("one_undo_step", saved["visible_through_active"] == baseline["visible_through_active"] + 1,
                   "The confirmed action adds one user-visible Undo step.", {"before": baseline, "after": saved})
        for action, expected, target in (("undo", self.before, "pre-action"), ("redo", after, "post-action")):
            with qa.override():
                op = getattr(bpy.ops.ed, action)
                result = sorted(op()) if op.poll() else ["POLL_FAILED"]
            yield action
            self.capture(action)
            self.compare(action + "_exact", expected, steps.snapshot(),
                         f"One {action.title()} returns FINISHED and restores the {target} {EXACT_STATE}.", result)


def select_bevels(trial):
    steps.edit(steps.CRATE)
    yield "prepare Edit Mode"
    trial.begin()
    menu = "VIEW3D_MT_select_edit_mesh"
    item = yield from steps.native_menu(menu, "mesh.select_bevels")
    trial.capture("menu")
    qa_input.press(qa.main_window(), *steps.centre(item))
    yield "click Select Bevels"
    after = trial.after()
    crate = after["meshes"][steps.CRATE]
    selected = crate["selection"][2]
    expected = state["fixture_bevel_faces"]
    operator = steps.last_operator()
    trial.check("menu_selects_bevel_faces", selected == expected and operator == "MESH_OT_select_bevels",
                "Select > Select Bevels selects exactly the faces produced by the fixture's stock bevel.",
                {"menu": menu, "button": item, "operator": operator, "expected_faces": expected,
                 "selected_faces": selected})
    original = trial.before["meshes"][steps.CRATE]
    trial.check("geometry_and_facts_unchanged",
                original["geometry"] == crate["geometry"] and original["bevel_facts"] == crate["bevel_facts"],
                "Selection leaves the exact geometry and existing bevel facts alone.",
                {"geometry_equal": original["geometry"] == crate["geometry"], "before_facts": original["bevel_facts"],
                 "after_facts": crate["bevel_facts"]})
    yield from trial.round_trip(after)


def select_miss(trial):
    steps.edit(steps.BOX, active_face=True)
    yield "prepare a sharp box with a selected active face"
    trial.begin()
    box = trial.before["meshes"][steps.BOX]
    # Invoke the Select menu's operator in its regular context to read its actual return status.
    with qa.override():
        result = sorted(bpy.ops.mesh.select_bevels('INVOKE_DEFAULT', True))
    yield "Select Bevels on the sharp box"
    active = box["active_face"]
    trial.check("cancelled_with_active_selection", result == ['CANCELLED'] and active in box["selection"][2]
                and ("BMFace", active) in box["selection_history"],
                "A sharp mesh with an active selected face in its selection history returns CANCELLED.",
                {"result": result, "active_face": active, "selected_faces": box["selection"][2],
                 "selection_history": box["selection_history"]})
    trial.no_change(trial.after())


def drag(trial, cancel=None):
    steps.edit(steps.CRATE, measure=cancel is None)
    yield "prepare the Edit Mode drag"
    trial.begin()
    original = trial.before["meshes"][steps.CRATE]
    anchor, wide_point, profile_point = steps.drag_points()
    steps.move(anchor)
    yield "place the drag pointer"
    with qa.override():
        result = sorted(bpy.ops.mesh.bevel_edit('INVOKE_DEFAULT', True, action='REBUILD'))
    live = steps.operator_settings(DRAG_OPERATOR, DRAG_SETTINGS, modal=True)
    trial.check("starts_modal", result == ['RUNNING_MODAL'] and bool(live),
                "The Edge menu's Edit Bevels operator starts a real Edit Mode drag.",
                {"result": result, "modal_settings": live})

    steps.move(wide_point)
    yield "move away to widen"
    wide = steps.mesh_state(bpy.data.objects[steps.CRATE])["geometry"]
    width_settings = steps.operator_settings(DRAG_OPERATOR, DRAG_SETTINGS, modal=True)
    steps.tap('WHEELUPMOUSE', wide_point)
    yield "wheel up once"
    steps.tap('WHEELUPMOUSE', wide_point)
    yield "wheel up twice"
    scrolled = steps.mesh_state(bpy.data.objects[steps.CRATE])["geometry"]
    steps.tap('P', wide_point)
    yield "enter profile mode"
    steps.move(profile_point)
    yield "move up to round the profile"
    preview = steps.mesh_state(bpy.data.objects[steps.CRATE])["geometry"]
    adjusted = steps.operator_settings(DRAG_OPERATOR, DRAG_SETTINGS, modal=True)
    trial.capture("during")

    steps.tap(cancel or 'LEFTMOUSE', profile_point)
    yield "cancel the drag" if cancel else "keep the drag"
    after = trial.after()
    closed = not steps.operator_settings(DRAG_OPERATOR, DRAG_SETTINGS, modal=True)
    if cancel:
        trial.check("preview_changes_geometry", preview != original["geometry"] and bool(adjusted),
                    "The drag has changed live geometry before being cancelled.",
                    {"settings": adjusted, "before": steps.geometry_counts(original["geometry"]),
                     "preview": steps.geometry_counts(preview)})
        trial.check("preview_closed", closed, f"{cancel} dismisses the running drag.", {"modal_closed": closed})
        trial.no_change(after)
        return

    baseline = original["bevel_facts"] or {}
    segments = baseline.get("measured_segments", 0)
    profile = baseline.get("measured_profile", -1)
    trial.check("widens_preview", width_settings.get("width_scale", 0) > 1 and wide != original["geometry"],
                "Moving away raises Width Scale above 1 and changes the live mesh.",
                {"settings": width_settings, "geometry_changed": wide != original["geometry"]})
    trial.check("adds_two_segments", segments > 0 and adjusted.get("segments") == segments + 2
                and len(scrolled[2]) > len(wide[2]),
                "The two wheel steps add two segments to the measured starting count and create more preview faces.",
                {"starting_segments": segments, "settings": adjusted, "faces_before_wheel": len(wide[2]),
                 "faces_after_wheel": len(scrolled[2])})
    trial.check("p_rounds_preview", 0 <= profile < adjusted.get("profile", -1) and len(scrolled[2]) == len(preview[2])
                and sorted(scrolled[0]) != sorted(preview[0]),
                "P and an upward move increase the profile and move vertices at the same segment count.",
                {"starting_profile": profile, "settings": adjusted, "faces_before_p": len(scrolled[2]),
                 "faces_after_p": len(preview[2]), "positions_changed": sorted(scrolled[0]) != sorted(preview[0])})
    kept = after["meshes"][steps.CRATE]
    facts = kept["bevel_facts"] or {}
    trial.check("writes_rebuild_facts", closed and kept["geometry"] == preview and facts.get("action") == "REBUILD"
                and facts.get("faces_made", 0) > 0,
                "Confirm closes the drag, keeps the preview geometry and writes a REBUILD receipt.",
                {"modal_closed": closed, "geometry_kept": kept["geometry"] == preview, "facts": facts})
    applied = {key: facts.get("rebuilt_" + key) for key in ("segments_min", "segments_max", "profile_min",
                                                             "profile_max")}
    trial.check("facts_record_applied_settings",
                segments > 0 and applied["segments_min"] == applied["segments_max"] == adjusted.get("segments")
                and applied["profile_min"] is not None
                and abs(applied["profile_min"] - adjusted.get("profile", -1)) < 1e-4
                and abs(applied["profile_max"] - adjusted.get("profile", -1)) < 1e-4
                and facts.get("measured_segments") == segments,
                "The receipt records what the rebuilt bevels were made with (rebuilt_*: the drag's segments and "
                "profile) next to what they measured before (measured_*).",
                {"starting_segments": segments, "starting_profile": profile, "modal_settings": adjusted,
                 "rebuilt": applied, "measured_segments": facts.get("measured_segments")})
    yield from trial.round_trip(after)


def card_apply(trial):
    steps.frame(steps.CARD_CRATE, zoom=-4)
    yield "frame the card's crate"
    trial.begin()
    route = yield from steps.open_card()
    previous = trial.before["meshes"][steps.CARD_CRATE]["geometry"]
    for action, value, field in (("width_step", 1.5, "width_scale"), ("segments", 6, "segments"),
                                 ("shape", 0.25, "profile")):
        yield from steps.click_card(action, value)
        card = qa.card().source.snapshot()
        geometry = qa.preview_geometry()
        actual = getattr(card, field)
        positions_changed = sorted(geometry[0]) != sorted(previous[0])
        trial.check(action + "_previews", card.changed and actual == value and positions_changed,
                    f"The drawn {action} control applies its value and rebuilds the preview.",
                    {"plus_menu_route": route, "requested": value, "setting": actual, "changed": card.changed,
                     "before": steps.geometry_counts(previous), "preview": steps.geometry_counts(geometry),
                     "positions_changed": positions_changed})
        previous = geometry
    yield from apply_preview(trial)


def apply_preview(trial):
    name = qa.card().source.name
    preview = qa.preview_geometry()
    live_diffs = steps.differences(trial.before, steps.snapshot())
    trial.capture("during")
    yield from steps.click_card("apply")
    after = trial.after()
    committed = after["meshes"][name]
    same = qa.spatial_geometry(preview) == qa.spatial_geometry(committed["geometry"])
    facts = committed["bevel_facts"] or {}
    expected_action = "SOFTEN" if trial.name == "card_soften" else "REBUILD"
    trial.check("apply_keeps_preview", qa.card() is None and not live_diffs and same
                and facts.get("action") == expected_action,
                "The preview leaves the scene intact. Apply commits the previewed geometry and its receipt.",
                {"card_closed": qa.card() is None, "preview_live_differences": live_diffs, "same_geometry": same,
                 "expected_action": expected_action, "facts": facts})
    yield from trial.round_trip(after)


def card_cancel(trial):
    crate = steps.frame(steps.CARD_CRATE, zoom=-4)
    rail = steps.rail_hook(crate)
    yield "bind a Hook to a rail vertex"
    trial.begin()
    route = yield from steps.open_card()
    yield from steps.click_card("segments", 1)
    original = trial.before["meshes"][steps.CARD_CRATE]
    preview = qa.preview_geometry()
    live = steps.mesh_state(bpy.data.objects[steps.CARD_CRATE])
    trial.check("hooked_preview_changes_geometry", any(indices == (rail,) for _, indices, _ in original["hooks"])
                and preview != original["geometry"] and live == original and qa.card().source.snapshot().changed,
                "The staged preview changes geometry while the live mesh, receipt and Hook retain their values.",
                {"plus_menu_route": route, "rail_vertex": rail, "before_hooks": original["hooks"],
                 "live_hooks": live["hooks"], "geometry_changed": preview != original["geometry"],
                 "before_facts": original["bevel_facts"], "live_facts": live["bevel_facts"]})
    trial.capture("during")
    yield from steps.click_card("cancel")
    trial.check("preview_closed", qa.card() is None, "Cancel dismisses the card.", {"closed": qa.card() is None})
    trial.no_change(trial.after())


def card_soften(trial):
    steps.frame(steps.BOX, zoom=-4)
    yield "frame the sharp box"
    trial.begin()
    route = yield from steps.open_card()
    starting = qa.card().source.snapshot()
    yield from steps.click_card("soften")
    preview = qa.card().source.snapshot()
    geometry = qa.preview_geometry()
    trial.check("soften_makes_bevels", starting.strips == 0 and preview.softened and preview.strips > 0
                and len(geometry[2]) > len(trial.before["meshes"][steps.BOX]["geometry"][2]),
                "The sharp box opens with zero bevels. Soften makes new strips and increases the mesh's face count.",
                {"plus_menu_route": route, "starting_strips": starting.strips, "new_strips": preview.strips,
                 "preview_softened": preview.softened, "preview": steps.geometry_counts(geometry)})
    yield from apply_preview(trial)


def insert(trial, placement, conform):
    detail = steps.build_detail(placement)
    yield f"place the detail on the tank {placement}"
    trial.begin()
    initial = steps.topology(bpy.data.objects[steps.TANK].data)
    item = yield from steps.native_menu("VIEW3D_MT_object", "angelo.insert_detail")
    trial.capture("menu")
    qa_input.press(qa.main_window(), *steps.centre(item))
    yield "click Object > Insert Detail"
    initial_settings = steps.operator_settings(INSERT_OPERATOR, INSERT_SETTINGS)
    if not conform:
        steps.move()
        yield "aim inside the viewport"
        steps.tap('F9')
        yield "open Adjust Last Operation"
        checkbox = yield from steps.wait_for(steps.follow_button, "Follow Surface in Adjust Last Operation")
        trial.capture("during")
        qa_input.press(qa.main_window(), *steps.centre(checkbox))
        yield "turn off Follow Surface"
        if steps.follow_button() is not None:
            steps.tap('ESC', steps.centre(checkbox))
            yield "close Adjust Last Operation"

    after = trial.after()
    settings = steps.operator_settings(INSERT_OPERATOR, INSERT_SETTINGS)
    operator = steps.last_operator()
    tank = after["meshes"][steps.TANK]
    facts = tank["insert_facts"] or {}
    joined = steps.topology(bpy.data.objects[steps.TANK].data)
    vertices_followed = facts.get("conformed_vertices")
    used_follow = vertices_followed is not None and (vertices_followed > 0 if conform else vertices_followed == 0)
    trial.check("follow_surface_mode", operator == INSERT_OPERATOR and initial_settings.get("conform") is True
                and settings.get("conform") is conform and used_follow,
                "The Object menu runs Insert Detail with the requested Follow Surface setting and matching facts.",
                {"operator": operator, "menu_button": item, "requested_follow_surface": conform,
                 "on_menu_invoke": initial_settings, "after_controls": settings, "conformed_vertices": vertices_followed})
    actual = tank["geometry"]
    measurable = ("shells", "faces", "non_manifold")
    facts_match = all(facts.get(key + "_before") == initial[key] and facts.get(key + "_after") == joined[key]
                      for key in measurable)
    trial.check("joined_without_more_shells", actual != trial.before["meshes"][steps.TANK]["geometry"]
                and 0 < joined["shells"] <= initial["shells"] and joined["non_manifold"] <= initial["non_manifold"]
                and joined["volume"] > initial["volume"] and facts_match,
                "The resulting mesh grows in volume without adding shells or non-manifold edges, as its receipt reports.",
                {"before": initial, "after": joined, "facts": facts, "topology_matches_receipt": facts_match})
    detail_after = after["meshes"].get(detail)
    hidden = detail_after is not None and detail_after["visibility"][0]
    removed = detail not in after["object_ids"]
    keep = settings.get("keep_detail")
    trial.check("detail_disposition", (keep is True and hidden) or (keep is False and removed),
                "The source detail is hidden when Keep Detail is on and removed when it is off.",
                {"keep_detail": keep, "detail": detail, "hidden": hidden, "removed": removed})
    yield from trial.round_trip(after)


def insert_miss(trial):
    steps.build_detail("clear")
    yield "place the detail clear of the tank"
    trial.begin()
    refused, observed = steps.disjoint_insert()
    yield "invoke Insert Detail with disjoint geometry"
    trial.check("cancelled_with_disjoint_reason", refused,
                "A separated detail returns CANCELLED and tells the person to move it into the surface.", observed)
    trial.no_change(trial.after())


ROUND_TRIP = ("one_undo_step", "undo_exact", "redo_exact")
NO_CHANGE = ("state_unchanged", "no_undo_step")
DRAG_CANCEL = ("starts_modal", "preview_changes_geometry", "preview_closed") + NO_CHANGE
INSERT_JOIN = ("follow_surface_mode", "joined_without_more_shells", "detail_disposition") + ROUND_TRIP
CASES = (
    ("select_bevels", select_bevels, (), ("menu_selects_bevel_faces", "geometry_and_facts_unchanged") + ROUND_TRIP),
    ("select_bevels_miss", select_miss, (), ("cancelled_with_active_selection",) + NO_CHANGE),
    ("drag_apply", drag, (), ("starts_modal", "widens_preview", "adds_two_segments", "p_rounds_preview",
                              "writes_rebuild_facts", "facts_record_applied_settings") + ROUND_TRIP),
    ("drag_esc", drag, ('ESC',), DRAG_CANCEL),
    ("drag_right_click", drag, ('RIGHTMOUSE',), DRAG_CANCEL),
    ("card_apply", card_apply, (), ("width_step_previews", "segments_previews", "shape_previews",
                                    "apply_keeps_preview") + ROUND_TRIP),
    ("card_cancel", card_cancel, (), ("hooked_preview_changes_geometry", "preview_closed") + NO_CHANGE),
    ("card_soften", card_soften, (), ("soften_makes_bevels", "apply_keeps_preview") + ROUND_TRIP),
    ("card_edit_tab", steps.card_in_edit_mode, ("tab",), ("edit_mode_preview", "returned_to_edit_mode") + NO_CHANGE),
    ("card_edit_tab_elsewhere", steps.card_in_edit_mode, ("tab_elsewhere",),
     ("edit_mode_preview", "returned_to_edit_mode", "deferred_tab_preserves_uv_sync")),
    ("card_edit_remove", steps.card_in_edit_mode, ("remove",),
     ("edit_mode_preview", "returned_to_edit_mode", "removed_bevel_geometry") + ROUND_TRIP),
    ("card_edit_apply", steps.card_in_edit_mode, ("apply",),
     ("edit_mode_preview", "returned_to_edit_mode", "apply_with_authored_edit_normals") + ROUND_TRIP),
    ("insert_follow_on", insert, ("side", True), INSERT_JOIN),
    ("insert_follow_off", insert, ("cap", False), INSERT_JOIN),
    ("insert_disjoint", insert_miss, (), ("cancelled_with_disjoint_reason",) + NO_CHANGE),
)
for case, _action, _args, names in CASES:
    for key in names:
        name = f"{case}.{key}"
        state["checks"][name] = False
        state["details"][name] = {"status": "not reached"}


def save():
    state["suspected_product_defects"] = [
        {"check": name, **finding, "observed": state["details"][name]}
        for name, finding in SOURCE_FINDINGS.items() if not state["checks"][name]
    ]
    REPORT.write_text(json.dumps(state, indent=2), encoding="utf-8")


def replay():
    if not addon_utils.check("angelo_agent")[1]:
        addon_utils.enable("angelo_agent", default_set=False, persistent=False)
    yield from steps.wait_for(lambda: qa_boot.started() and live_windows.first(bpy.context.window_manager),
                              "Director startup", seconds=90)
    state["fixture_bevel_faces"] = steps.build_scene()
    for name, action, args, _checks in CASES:
        state["phase"] = name
        for stage in action(Trial(name), *args):
            state["phase"] = f"{name}: {stage}"
            yield
        save()


def finish(error=None):
    if error is None:
        state.update(phase="complete", success=all(state["checks"].values()))
    else:
        state.update(error=str(error), traceback=traceback.format_exc())
    state["elapsed_seconds"] = round(time.monotonic() - started, 1)
    save()
    print("ANGELO_BEVEL_EDIT_PROOF_GUI", json.dumps({"success": state["success"], "phase": state["phase"],
                                                    "failed": [key for key, ok in state["checks"].items() if not ok]}),
          flush=True)
    bpy.ops.wm.quit_blender()


scenario = replay()
deadline = started + 300 * qa_waits.timeout_scale()


def tick():
    try:
        assert time.monotonic() < deadline, "Timed out in " + state["phase"]
        next(scenario)
        return 0.35
    except StopIteration:
        finish()
    except Exception as error:   # noqa: BLE001  Preserve the check list and evidence from an interrupted replay.
        finish(error)
    return None


save()
bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=1.0)
