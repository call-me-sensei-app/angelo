# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python Garment Studio card helpers for Tailor Craft, Finished View & Multi-Pass IPC (NO_NUMPY_OK).

Mounted strictly inside existing Garment Studio disclosures via ``studios.yarn_tailoring.card_section``
so collapsed card height delta stays 0.0 px across LTR & RTL and zero floating cards are added.
"""

from ...ui_text import iface_, n_
from ..ipc_refine.spec import COARSE_BACKUP_PROP, REFINE_BUDGET_CHOICES, REFINE_PASS_CHOICES
from .spec import FINISHED_VIEW_META_PROP, SEAM_ALLOWANCE_CHOICES

TAILOR_SECTION_LABEL = n_("Tailor Craft & Multi-Pass IPC")
SEAM_ALLOWANCE_LABEL = n_("Seam Allowance")
REFINE_PASSES_LABEL = n_("Adaptive IPC Passes & Budget")
FINISHED_VIEW_LABEL = n_("Finished View (Non-Destructive)")

PICK_SEAMS_BTN = n_("Pick Seams (3D)")
APPLY_ALLOWANCE_BTN = n_("Apply Allowance")
START_FRAME_BTN = n_("Start From Frame")
FIRST_START_BTN = n_("First Start")
CHECK_FIT_BTN = n_("Check Fit")
HOLD_WAIST_BTN = n_("Hold Waist")
RELEASE_WAIST_BTN = n_("Release Waist")
REFINE_NOW_BTN = n_("Refine Folds")
RESTORE_COARSE_BTN = n_("Restore Coarse")
OPEN_NODE_GRAPH_BTN = n_("Open Node Graph")
FV_BUILD_BTN = n_("Build Finished View")
FV_REBUILD_BTN = n_("Update Finished View")
FV_REMOVE_BTN = n_("Remove Finished")

FV_THICK_CHOICES = (("1.0", n_("1.0 mm")), ("2.0", n_("2.0 mm")), ("3.5", n_("3.5 mm")), ("5.0", n_("5.0 mm")))
FV_PLIES_CHOICES = (("1", n_("1 Ply")), ("2", n_("2 Plies")), ("3", n_("3 Plies")))
FV_GROOVE_CHOICES = (("0.0", n_("No Groove")), ("0.8", n_("0.8 mm Groove")), ("1.5", n_("1.5 mm Groove")))
FV_DENTS_CHOICES = (("0.0", n_("No Dents")), ("0.5", n_("50% Dents")), ("1.0", n_("100% Dents")))
FV_HANDMADE_CHOICES = (("0.0", n_("Crisp")), ("0.35", n_("Hand-Sewn")), ("0.75", n_("Artisan")))

TAILOR_CARD_ACTIONS = frozenset({
    "tailor_pick_seams",
    "tailor_apply_allowance",
    "tailor_start_from_frame",
    "tailor_first_start",
    "tailor_check_fit",
    "tailor_hold_waist",
    "tailor_release_waist",
    "tailor_refine_now",
    "tailor_restore_coarse",
    "tailor_open_node_graph",
    "tailor_fv_build",
    "tailor_fv_remove",
})

_TAILOR_CHOICE_KEYS = ("seam_allowance_mode", "ipc_refine_passes", "ipc_refine_budget")
_FV_CYCLE_CHOICES = {
    "fv_thickness_mm": FV_THICK_CHOICES,
    "fv_plies": FV_PLIES_CHOICES,
    "fv_seam_groove_mm": FV_GROOVE_CHOICES,
    "fv_stitch_dents": FV_DENTS_CHOICES,
    "fv_handmade": FV_HANDMADE_CHOICES,
}


def init_tailor_craft_state(card):
    card.seam_allowance_mode = "PRESSED_OPEN"
    card.ipc_refine_passes = "2"
    card.ipc_refine_budget = "2.0"
    card.fv_thickness_mm = "2.0"
    card.fv_plies = "1"
    card.fv_seam_groove_mm = "0.8"
    card.fv_stitch_dents = "0.5"
    card.fv_handmade = "0.0"


def tailor_craft_version_tuple(card):
    return (
        getattr(card, "seam_allowance_mode", "PRESSED_OPEN"),
        getattr(card, "ipc_refine_passes", "2"),
        getattr(card, "ipc_refine_budget", "2.0"),
        getattr(card, "fv_thickness_mm", "2.0"),
        getattr(card, "fv_plies", "1"),
        getattr(card, "fv_seam_groove_mm", "0.8"),
        getattr(card, "fv_stitch_dents", "0.5"),
        getattr(card, "fv_handmade", "0.0"),
    )


def tailor_craft_options(card):
    return {
        "seam_allowance_mode": str(getattr(card, "seam_allowance_mode", "PRESSED_OPEN")),
        "ipc_refine_passes": int(getattr(card, "ipc_refine_passes", "2") or 2),
        "ipc_refine_budget": float(getattr(card, "ipc_refine_budget", "2.0") or 2.0),
        "fv_thickness_mm": float(getattr(card, "fv_thickness_mm", "2.0") or 2.0),
        "fv_plies": int(getattr(card, "fv_plies", "1") or 1),
        "fv_seam_groove_mm": float(getattr(card, "fv_seam_groove_mm", "0.8") or 0.8),
        "fv_stitch_dents": float(getattr(card, "fv_stitch_dents", "0.5") or 0.5),
        "fv_handmade": float(getattr(card, "fv_handmade", "0.0") or 0.0),
    }


def _cycle_label(choices, key):
    for k, lbl in choices:
        if k == str(key):
            return iface_(lbl)
    return str(key)


def handle_tailor_craft_ui_action(card, action, value):
    if action in _TAILOR_CHOICE_KEYS and value is not None:
        setattr(card, action, str(value))
        card.open_choice = None
        return True
    if action in _FV_CYCLE_CHOICES and value is None:
        opts = [k for k, _lbl in _FV_CYCLE_CHOICES[action]]
        cur = str(getattr(card, action, opts[0]))
        nxt = opts[(opts.index(cur) + 1) % len(opts)] if cur in opts else opts[0]
        setattr(card, action, nxt)
        card.open_choice = None
        return True
    return False


def build_tailor_craft_controls(card, b, kit, has_garment, *, state=None):
    """Render Tailor seam picker, allowance, layered dressing, fit-check & multi-pass IPC inside Patterns disclosure."""
    has_coarse = bool(getattr(state, "has_coarse_backup", True)) if state is not None else has_garment
    b.gap(4)
    b.paragraph(iface_(TAILOR_SECTION_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
    b.gap(2)
    card._choice(b, "seam_allowance_mode", SEAM_ALLOWANCE_CHOICES, getattr(card, "seam_allowance_mode", "PRESSED_OPEN"))
    b.gap(2)
    b.buttons([
        ("tailor_apply_allowance", None, iface_(APPLY_ALLOWANCE_BTN), "secondary", has_garment),
        ("tailor_pick_seams", None, iface_(PICK_SEAMS_BTN), "secondary", has_garment),
    ], align="left", height=25)
    b.gap(2)
    b.buttons([
        ("tailor_check_fit", None, iface_(CHECK_FIT_BTN), "secondary", has_garment),
        ("tailor_hold_waist", None, iface_(HOLD_WAIST_BTN), "secondary", has_garment),
        ("tailor_release_waist", None, iface_(RELEASE_WAIST_BTN), "secondary", has_garment),
    ], align="left", height=25)
    b.gap(2)
    b.buttons([
        ("tailor_start_from_frame", None, iface_(START_FRAME_BTN), "secondary", has_garment),
        ("tailor_first_start", None, iface_(FIRST_START_BTN), "secondary", has_garment),
    ], align="left", height=25)
    b.gap(3)
    b.paragraph(iface_(REFINE_PASSES_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.2)
    b.gap(1)
    card._choice(b, "ipc_refine_passes", REFINE_PASS_CHOICES, getattr(card, "ipc_refine_passes", "2"))
    b.gap(1)
    card._choice(b, "ipc_refine_budget", REFINE_BUDGET_CHOICES, getattr(card, "ipc_refine_budget", "2.0"))
    b.gap(2)
    b.buttons([
        ("tailor_refine_now", None, iface_(REFINE_NOW_BTN), "secondary", has_garment),
        ("tailor_restore_coarse", None, iface_(RESTORE_COARSE_BTN), "secondary", has_garment and has_coarse),
        ("tailor_open_node_graph", None, iface_(OPEN_NODE_GRAPH_BTN), "secondary", True),
    ], align="left", height=25)


def build_finished_view_controls(card, b, kit, has_garment, *, state=None):
    """Render non-destructive Finished View controls & live knobs inside Trim & Shade disclosure."""
    is_active = bool(getattr(state, "has_finished_view", False)) if state is not None else False
    b.gap(4)
    b.paragraph(iface_(FINISHED_VIEW_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
    b.gap(2)
    b.buttons([
        ("fv_thickness_mm", None, _cycle_label(FV_THICK_CHOICES, getattr(card, "fv_thickness_mm", "2.0")), "secondary", True),
        ("fv_plies", None, _cycle_label(FV_PLIES_CHOICES, getattr(card, "fv_plies", "1")), "secondary", True),
        ("fv_seam_groove_mm", None, _cycle_label(FV_GROOVE_CHOICES, getattr(card, "fv_seam_groove_mm", "0.8")), "secondary", True),
    ], align="left", height=23)
    b.gap(1)
    b.buttons([
        ("fv_stitch_dents", None, _cycle_label(FV_DENTS_CHOICES, getattr(card, "fv_stitch_dents", "0.5")), "secondary", True),
        ("fv_handmade", None, _cycle_label(FV_HANDMADE_CHOICES, getattr(card, "fv_handmade", "0.0")), "secondary", True),
    ], align="left", height=23)
    b.gap(2)
    b.buttons([
        ("tailor_fv_build", None, iface_(FV_REBUILD_BTN if is_active else FV_BUILD_BTN), "secondary", has_garment),
        ("tailor_fv_remove", None, iface_(FV_REMOVE_BTN), "secondary", has_garment and is_active),
    ], align="left", height=25)


def has_active_finished_view(obj):
    if obj is None or getattr(obj, "type", "") != "MESH" or obj.data is None:
        return False
    return FINISHED_VIEW_META_PROP in obj.data


def has_saved_coarse_backup(obj):
    if obj is None or getattr(obj, "type", "") != "MESH" or obj.data is None:
        return False
    return COARSE_BACKUP_PROP in obj.data


def dispatch_tailor_craft_action(scene, body, garment, action, options, card_mod):
    """Execute Tailor Craft, Finished View, Multi-Pass IPC, or Node Graph action from Garment Studio card."""
    import json
    import bpy
    from ...display_text import operator_reason
    from ..ipc_refine.ops import refine_shells_from_animation, restore_coarse_mesh_op
    from .allowance import set_seam_allowance_spec
    from .dressing import back_to_first_start, check_fit_slide, hold_waist_to_body, start_from_solved_frame
    from .finished_view import build_finished_view, remove_finished_view

    if action == "tailor_open_node_graph":
        bpy.ops.angelo.sim_pipeline_open("EXEC_DEFAULT")
        return True, card_mod.SUCCESS_KIND, iface_(n_("Opened Angelo Simulation Pipeline Node Graph")), ""

    if garment is None:
        return False, card_mod.ERROR_KIND, iface_(card_mod.SELECT_GARMENT_HINT), ""

    def _push_undo(label):
        try:
            bpy.ops.ed.undo_push(message=label)
        except Exception as exc:
            import logging
            logging.getLogger(__name__).debug("Tailor card undo_push(%s) skipped: %s", label, exc)

    dg = None
    try:
        dg = bpy.context.evaluated_depsgraph_get()
    except Exception:
        dg = None

    try:
        if action == "tailor_pick_seams":
            res = bpy.ops.angelo.garment_tailor_seam_modal("INVOKE_DEFAULT", garment_name=garment.name)
            if res & {"RUNNING_MODAL", "FINISHED"}:
                return True, card_mod.INFO_KIND, iface_(n_("Tailor Seam Picker active on {name}"), name=garment.name), ""
        elif action == "tailor_apply_allowance":
            mode = str(options.get("seam_allowance_mode") or "PRESSED_OPEN")
            set_seam_allowance_spec(garment, allowance_mode=mode)
            _push_undo(iface_(n_("Tailor Seam Allowance")))
            return True, card_mod.SUCCESS_KIND, iface_(n_("Set seam allowance ({mode}) on {name}"), mode=mode, name=garment.name), ""
        elif action == "tailor_start_from_frame":
            res = start_from_solved_frame(garment, scene, depsgraph=dg)
            _push_undo(iface_(n_("Tailor Start From Frame")))
            return True, card_mod.SUCCESS_KIND, iface_(n_("Captured frame {f} as layered start on {name}"), f=res["started_from_frame"], name=garment.name), ""
        elif action == "tailor_first_start":
            back_to_first_start(garment)
            _push_undo(iface_(n_("Tailor Back To First Start")))
            return True, card_mod.INFO_KIND, iface_(n_("Restored original start pose on {name}"), name=garment.name), ""
        elif action == "tailor_check_fit":
            if body is None or body == garment:
                return False, card_mod.ERROR_KIND, iface_(n_("Select both avatar body and garment to Check Fit")), ""
            res = check_fit_slide(garment, body, depsgraph=dg)
            msg = iface_(n_("Fit check: ease {e:+.1f} mm, predicted slide {s:.1f} mm"), e=res["circumferential_ease_mm"], s=res["predicted_slide_mm"])
            return True, (card_mod.WARN_KIND if res["will_slide"] else card_mod.SUCCESS_KIND), msg, ""
        elif action == "tailor_hold_waist":
            if body is None or body == garment:
                return False, card_mod.ERROR_KIND, iface_(n_("Select both avatar body and garment to Hold Waist")), ""
            res = hold_waist_to_body(garment, body)
            _push_undo(iface_(n_("Tailor Hold Waist")))
            return True, card_mod.SUCCESS_KIND, iface_(n_("Held {n} waist vertices to {body}"), n=res["held_vertices"], body=body.name), ""
        elif action == "tailor_release_waist":
            hold_waist_to_body(garment, body, clear=True)
            _push_undo(iface_(n_("Release Waist Hold")))
            return True, card_mod.INFO_KIND, iface_(n_("Released waist hold on {name}"), name=garment.name), ""
        elif action == "tailor_refine_now":
            passes = max(1, min(4, int(options.get("ipc_refine_passes", 2) or 2)))
            max_inc = max(1.2, min(4.0, float(options.get("ipc_refine_budget", 2.0) or 2.0)))
            cols = [body] if (body is not None and body != garment) else []
            # Inherit garment's real fabric, pin group, saved sim frames & active scene airflow recipe!
            req_fab = options.get("fabric_preset")
            eff_fab = None if (not req_fab or str(req_fab).upper() == "AUTO") else str(req_fab)
            pin_grp = "angelo_pin" if garment.vertex_groups.get("angelo_pin") is not None else ("Pin" if garment.vertex_groups.get("Pin") is not None else None)
            sim_frames = 16
            if "angelo_deformable_sim" in garment.data:
                try:
                    prev_m = json.loads(str(garment.data["angelo_deformable_sim"]))
                    if isinstance(prev_m, dict) and int(prev_m.get("frames", 0)) >= 4:
                        sim_frames = min(120, int(prev_m["frames"]))
                except (ValueError, TypeError):
                    pass
            from ..airflow.ops import resolve_scene_airflow_config
            air_cfg = resolve_scene_airflow_config(scene, None)
            eff_air = air_cfg if (isinstance(air_cfg, dict) and air_cfg and bool(air_cfg.get("enabled", False))) else None
            if passes > 1:
                from ...deformable_solver_ops import run_deformable_simulation
                from ..ipc_refine.ops import run_multipass_ipc_refinement
                res = run_multipass_ipc_refinement(
                    garment, scene, passes=passes, max_increase=max_inc, fabric_preset=eff_fab,
                    sim_runner=run_deformable_simulation,
                    sim_kwargs={
                        "colliders": cols, "solver_mode": "IPC_EXACT", "frames": sim_frames,
                        "fabric_preset": eff_fab, "pin_group": pin_grp, "airflow": eff_air,
                        "bake_mode": "SHAPE_KEYS",
                    },
                )
                mp = res.get("multipass_refinement") or {}
                _push_undo(iface_(n_("Adaptive IPC Refine Folds")))
                if int(mp.get("final_tris", 0)) > int(mp.get("initial_tris", 0)):
                    return True, card_mod.SUCCESS_KIND, iface_(n_("Refined {name}: {a} -> {b} tris"), name=garment.name, a=mp["initial_tris"], b=mp["final_tris"]), ""
                return True, card_mod.INFO_KIND, iface_(n_("Mesh already within fold & IPC edge-length targets")), ""
            res = refine_shells_from_animation(garment, max_increase=max_inc, fabric_preset=eff_fab, colliders=cols)
            if res.get("refined"):
                _push_undo(iface_(n_("Adaptive IPC Refine Folds")))
                return True, card_mod.SUCCESS_KIND, iface_(n_("Refined {name}: {a} -> {b} tris"), name=garment.name, a=res["orig_tris"], b=res["new_tris"]), ""
            return True, card_mod.INFO_KIND, iface_(n_("Mesh already within fold & IPC edge-length targets")), ""
        elif action == "tailor_restore_coarse":
            res = restore_coarse_mesh_op(garment)
            _push_undo(iface_(n_("Restore Coarse Cloth Mesh")))
            return True, card_mod.INFO_KIND, iface_(n_("Restored coarse mesh ({v} verts) on {name}"), v=res["verts"], name=garment.name), ""
        elif action == "tailor_fv_build":
            res = build_finished_view(
                garment, depsgraph=dg,
                thickness_mm=float(options.get("fv_thickness_mm", 2.0)),
                plies=int(options.get("fv_plies", 1)),
                seam_groove_mm=float(options.get("fv_seam_groove_mm", 0.8)),
                stitch_dents=float(options.get("fv_stitch_dents", 0.5)),
                handmade=float(options.get("fv_handmade", 0.0)),
            )
            _push_undo(iface_(n_("Build Finished View")))
            return True, card_mod.SUCCESS_KIND, iface_(n_("Built non-destructive Finished View ({m} closed seams welded)"), m=res["closed_seam_pairs"]), ""
        elif action == "tailor_fv_remove":
            remove_finished_view(garment)
            _push_undo(iface_(n_("Remove Finished View")))
            return True, card_mod.INFO_KIND, iface_(n_("Removed Finished View modifiers from {name}"), name=garment.name), ""
    except (ValueError, KeyError, ReferenceError, RuntimeError) as err:
        return False, card_mod.ERROR_KIND, operator_reason(err), ""
    return False, card_mod.ERROR_KIND, iface_(n_("Action could not run")), ""
