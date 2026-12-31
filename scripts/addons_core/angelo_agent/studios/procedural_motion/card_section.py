# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Hosted Procedural Motion & Traversal section inside ``animator_pack_card.py`` (NO_NUMPY_OK, no top-level bpy)."""

from __future__ import annotations

from ... import card_kit as kit
from ...ui_text import iface_, n_

PROC_MOTION_SECTION = n_("Procedural Motion & Traversal")
PROC_MOTION_HINT = n_("Exact-time curved arrival, scene-BVH stairs & jumps, 15 MIT tracks, gestures & Pose Connector solver.")

PM_MODE_CHOICES = (
    ("ARRIVE", n_("Arrive Path")),
    ("STAIRS_JUMP", n_("Stairs & Jump")),
    ("BANK", n_("MIT Bank (15)")),
    ("SPARSE", n_("Sparse Keys")),
)

PM_GAIT_CHOICES = (
    ("auto", n_("Auto")),
    ("walk", n_("Walk")),
    ("run", n_("Run")),
    ("sprint", n_("Sprint")),
)

PM_TERRAIN_CHOICES = (
    ("AUTO_SCENE", n_("Auto Scene BVH")),
    ("OBJECTS", n_("Selected Meshes")),
    ("FLAT", n_("Flat")),
)

PM_ARRIVAL_CHOICES = (
    ("1.5", n_("1.5 s (Quick)")),
    ("2.5", n_("2.5 s (Brisk)")),
    ("4.0", n_("4.0 s (Standard)")),
    ("6.0", n_("6.0 s (Relaxed)")),
    ("8.0", n_("8.0 s (Long)")),
)

PM_TRAVERSAL_PRESET_CHOICES = (
    ("STAIRS_UP", n_("Climb Stairs (Up)")),
    ("STAIRS_DOWN", n_("Descend Stairs (Down)")),
    ("RUN_STAIRS_JUMP", n_("Run + Stairs + Jump")),
    ("STANDING_JUMP", n_("Standing Jump")),
    ("RUNNING_LEAP", n_("Running Leap")),
    ("DROP_DOWN", n_("Ledge Drop-Down")),
)

PM_PROFILE_CHOICES = (
    ("THIRD_PERSON", n_("3rd Person")),
    ("FPS_STANDARD", n_("FPS")),
    ("PLATFORMER", n_("Platformer")),
)

PM_SPARSE_STRENGTH_CHOICES = (
    ("0.5", n_("50% Subtle")),
    ("0.75", n_("75% Balanced")),
    ("1.0", n_("100% Full")),
)

PM_ROOT_MOTION_ORDER = ("KEEP", "IN_PLACE", "ROOT")
PM_LAYER_MODE_ORDER = ("REPLACE", "OFFSET", "SOURCE_ONLY")

PM_ROOT_MOTION_LABELS = {
    "KEEP": n_("Root: World Travel"),
    "IN_PLACE": n_("Root: In Place"),
    "ROOT": n_("Root: Root Bone"),
}

PM_LAYER_MODE_LABELS = {
    "REPLACE": n_("Layer: Replace"),
    "OFFSET": n_("Layer: NLA Offset"),
    "SOURCE_ONLY": n_("Layer: Source Only"),
}

PM_PATH_LABEL = n_("Path & Timing")
PM_TERRAIN_LABEL = n_("Terrain & Foot Placement")
PM_GAIT_LABEL = n_("Gait Speed")
PM_ARRIVAL_LABEL = n_("Arrival Time")
PM_PRESET_LABEL = n_("Traversal Choreography")
PM_PROFILE_LABEL = n_("Player Metrics Profile")
PM_BANK_CLIP_LABEL = n_("Curated MIT Motion Track")
PM_SPARSE_LABEL = n_("PhaseNetwork In-Between Blend")
PM_PATH_DEFAULT_HINT = n_("Path: Default curved arc (select a Curve or 2+ Empties to bind)")
PM_PATH_BOUND_FMT = n_("Bound Path: {label}")
PM_PICK_PATH_BTN = n_("Use Curve / Empties")
PM_CLEAR_PATH_BTN = n_("Reset Path")
PM_STOP_END_BTN = n_("Stop at End")
PM_FOOTSTEPS_BTN = n_("Footstep Markers")
PM_PROPS_BTN = n_("Create Props")
PM_FACIAL_BTN = n_("7-Ch Facial")
PM_NETWORK_BTN = n_("Use PhaseNetwork")
PM_PREVIEW_BTN = n_("Preview Critic")
PM_APPLY_BTN = n_("Generate / Apply")
PM_SPARSE_BTN = n_("Solve Sparse Keys")
PM_JUMP_PREV_BTN = n_("Prev Fault")
PM_JUMP_WORST_BTN = n_("Worst Frame")
PM_JUMP_NEXT_BTN = n_("Next Fault")

PM_CARD_ACTIONS = frozenset({
    "pm_pick_path",
    "pm_clear_path",
    "pm_preview_critic",
    "pm_apply",
    "pm_solve_sparse",
    "pm_jump_prev",
    "pm_jump_worst",
    "pm_jump_next",
})


def _mit_bank_choices():
    """Load the 15 curated MIT clip choices lazily (pure stdlib JSON, NO_NUMPY_OK)."""
    try:
        from ...procedural_motion import bank
        items = bank.search_bank(limit=20).get("clips") or ()
        if items:
            return tuple((str(c["id"]), f"{c['title']} ({c.get('group', 'Motion')})") for c in items)  # i18n: clip catalog titles
    except Exception:
        pass
    return (
        ("walk_forward", n_("Walk Forward")),
        ("run_forward", n_("Run Forward")),
    )


def init_pm_state(card):
    """Initialize Procedural Motion & Traversal UI state on ``AnimatorPackCard``."""
    clips = _mit_bank_choices()
    card.pm_open = False
    card.pm_mode = "ARRIVE"
    card.pm_gait = "auto"
    card.pm_arrival_s = "2.5"
    card.pm_terrain = "AUTO_SCENE"
    card.pm_stop_at_end = True
    card.pm_root_motion = "KEEP"
    card.pm_emit_footsteps = False
    card.pm_layer_mode = "REPLACE"
    card.pm_traversal_preset = "STAIRS_UP"
    card.pm_player_profile = "THIRD_PERSON"
    card.pm_bank_clip = clips[0][0] if clips else "walk_forward"
    card.pm_create_props = True
    card.pm_apply_facial = True
    card.pm_sparse_strength = "0.75"
    card.pm_use_network = True
    card.pm_bound_curve = ""
    card.pm_bound_objs = ()
    card.pm_bound_path_label = ""
    card.pm_critic_diag = None  # (kind, summary, worst_frame, fault_frames)


def pm_version_tuple(card):
    """Return hashable tuple reflecting Procedural Motion card state."""
    return (
        card.pm_open, card.pm_mode, card.pm_gait, card.pm_arrival_s, card.pm_terrain,
        card.pm_stop_at_end, card.pm_root_motion, card.pm_emit_footsteps, card.pm_layer_mode,
        card.pm_traversal_preset, card.pm_player_profile, card.pm_bank_clip,
        card.pm_create_props, card.pm_apply_facial, card.pm_sparse_strength, card.pm_use_network,
        card.pm_bound_curve, card.pm_bound_objs, card.pm_bound_path_label, card.pm_critic_diag,
    )


def pm_options(card):
    """Collect Procedural Motion options passed into ``source.apply(...)``."""
    return {
        "pm_mode": card.pm_mode,
        "pm_gait": card.pm_gait,
        "pm_arrival_s": float(card.pm_arrival_s),
        "pm_terrain": card.pm_terrain,
        "pm_stop_at_end": bool(card.pm_stop_at_end),
        "pm_root_motion": card.pm_root_motion,
        "pm_emit_footsteps": bool(card.pm_emit_footsteps),
        "pm_layer_mode": card.pm_layer_mode,
        "pm_traversal_preset": card.pm_traversal_preset,
        "pm_player_profile": card.pm_player_profile,
        "pm_bank_clip": card.pm_bank_clip,
        "pm_create_props": bool(card.pm_create_props),
        "pm_apply_facial": bool(card.pm_apply_facial),
        "pm_sparse_strength": float(card.pm_sparse_strength),
        "pm_use_network": bool(card.pm_use_network),
        "pm_bound_curve": card.pm_bound_curve,
        "pm_bound_objs": tuple(card.pm_bound_objs),
    }


def handle_pm_ui_action(card, action, value):
    """Handle local UI-only state changes for Procedural Motion; return True if consumed."""
    if action == "toggle_proc_motion":
        card.pm_open, card.open_choice = not card.pm_open, None
        return True
    if action == "pm_mode" and value in ("ARRIVE", "STAIRS_JUMP", "BANK", "SPARSE"):
        card.pm_mode, card.open_choice = value, None
        return True
    if action == "pm_gait" and value in ("auto", "walk", "run", "sprint"):
        card.pm_gait, card.open_choice = value, None
        return True
    if action == "pm_terrain" and value in ("AUTO_SCENE", "OBJECTS", "FLAT"):
        card.pm_terrain, card.open_choice = value, None
        return True
    if action == "pm_arrival_s" and value in ("1.5", "2.5", "4.0", "6.0", "8.0"):
        card.pm_arrival_s, card.open_choice = value, None
        return True
    if action == "pm_traversal_preset":
        card.pm_traversal_preset, card.open_choice = str(value or "STAIRS_UP"), None
        return True
    if action == "pm_player_profile" and value in ("THIRD_PERSON", "FPS_STANDARD", "PLATFORMER"):
        card.pm_player_profile, card.open_choice = value, None
        return True
    if action == "pm_bank_clip":
        card.pm_bank_clip, card.open_choice = str(value or "walk_forward"), None
        return True
    if action == "pm_sparse_strength" and value in ("0.5", "0.75", "1.0"):
        card.pm_sparse_strength, card.open_choice = value, None
        return True
    if action == "pm_toggle_stop":
        card.pm_stop_at_end = not card.pm_stop_at_end
        return True
    if action == "pm_cycle_root_motion":
        idx = PM_ROOT_MOTION_ORDER.index(card.pm_root_motion) if card.pm_root_motion in PM_ROOT_MOTION_ORDER else 0
        card.pm_root_motion = PM_ROOT_MOTION_ORDER[(idx + 1) % len(PM_ROOT_MOTION_ORDER)]
        return True
    if action == "pm_toggle_footsteps":
        card.pm_emit_footsteps = not card.pm_emit_footsteps
        return True
    if action == "pm_cycle_layer_mode":
        idx = PM_LAYER_MODE_ORDER.index(card.pm_layer_mode) if card.pm_layer_mode in PM_LAYER_MODE_ORDER else 0
        card.pm_layer_mode = PM_LAYER_MODE_ORDER[(idx + 1) % len(PM_LAYER_MODE_ORDER)]
        return True
    if action == "pm_toggle_props":
        card.pm_create_props = not card.pm_create_props
        return True
    if action == "pm_toggle_facial":
        card.pm_apply_facial = not card.pm_apply_facial
        return True
    if action == "pm_toggle_network":
        card.pm_use_network = not card.pm_use_network
        return True
    return False


def build_procedural_motion_section(card, b, state, *, embed=False):
    """Draw the Procedural Motion & Traversal disclosure inside ``AnimatorPackCard`` (NO_NUMPY_OK)."""
    if not embed:
        b.disclosure("toggle_proc_motion", iface_(PROC_MOTION_SECTION), card.pm_open, size=12.5)
        if not card.pm_open:
            return
    b.gap(3)
    b.paragraph(iface_(PROC_MOTION_HINT), 11.0, kit.MUTED, x=b.pad, leading=1.2)
    b.gap(3)
    b.segmented(
        "pm_mode",
        [(k, iface_(lbl)) for k, lbl in PM_MODE_CHOICES],
        card.pm_mode,
        width=b.inner,
    )
    b.gap(4)

    if card.pm_mode == "ARRIVE":
        path_txt = (
            iface_(PM_PATH_BOUND_FMT, label=card.pm_bound_path_label)
            if card.pm_bound_path_label
            else iface_(PM_PATH_DEFAULT_HINT)
        )
        b.paragraph(path_txt, 11.0, kit.TEXT if card.pm_bound_path_label else kit.MUTED, x=b.pad, leading=1.2)
        b.gap(2)
        b.buttons([
            ("pm_pick_path", None, iface_(PM_PICK_PATH_BTN), "secondary", True),
            ("pm_clear_path", None, iface_(PM_CLEAR_PATH_BTN), "secondary", bool(card.pm_bound_path_label)),
        ], align="left", height=24)
        b.gap(3)
        b.paragraph(iface_(PM_GAIT_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
        b.gap(2)
        b.segmented(
            "pm_gait",
            [(k, iface_(lbl)) for k, lbl in PM_GAIT_CHOICES],
            card.pm_gait,
            width=b.inner,
        )
        b.gap(3)
        b.paragraph(iface_(PM_ARRIVAL_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
        b.gap(2)
        card._choice(b, "pm_arrival_s", PM_ARRIVAL_CHOICES, card.pm_arrival_s)
        b.gap(3)
        b.paragraph(iface_(PM_TERRAIN_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
        b.gap(2)
        b.segmented(
            "pm_terrain",
            [(k, iface_(lbl)) for k, lbl in PM_TERRAIN_CHOICES],
            card.pm_terrain,
            width=b.inner,
        )
        b.gap(3)
        b.buttons([
            ("pm_toggle_stop", None, iface_(PM_STOP_END_BTN), "selected" if card.pm_stop_at_end else "secondary", True),
            ("pm_cycle_root_motion", None, iface_(PM_ROOT_MOTION_LABELS.get(card.pm_root_motion, PM_ROOT_MOTION_LABELS["KEEP"])), "secondary", True),
        ], align="left", height=23)
        b.gap(2)
        b.buttons([
            ("pm_toggle_footsteps", None, iface_(PM_FOOTSTEPS_BTN), "selected" if card.pm_emit_footsteps else "secondary", True),
            ("pm_cycle_layer_mode", None, iface_(PM_LAYER_MODE_LABELS.get(card.pm_layer_mode, PM_LAYER_MODE_LABELS["REPLACE"])), "secondary", True),
        ], align="left", height=23)
        b.gap(4)
        b.buttons([
            ("pm_preview_critic", None, iface_(PM_PREVIEW_BTN), "secondary", True),
            ("pm_apply", None, iface_(PM_APPLY_BTN), "primary", True),
        ], align="left", height=28)

    elif card.pm_mode == "STAIRS_JUMP":
        b.paragraph(iface_(PM_PRESET_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
        b.gap(2)
        card._choice(b, "pm_traversal_preset", PM_TRAVERSAL_PRESET_CHOICES, card.pm_traversal_preset)
        b.gap(3)
        b.paragraph(iface_(PM_PROFILE_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
        b.gap(2)
        b.segmented(
            "pm_player_profile",
            [(k, iface_(lbl)) for k, lbl in PM_PROFILE_CHOICES],
            card.pm_player_profile,
            width=b.inner,
        )
        b.gap(3)
        b.paragraph(iface_(PM_TERRAIN_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
        b.gap(2)
        b.segmented(
            "pm_terrain",
            [(k, iface_(lbl)) for k, lbl in PM_TERRAIN_CHOICES],
            card.pm_terrain,
            width=b.inner,
        )
        b.gap(3)
        b.buttons([
            ("pm_toggle_footsteps", None, iface_(PM_FOOTSTEPS_BTN), "selected" if card.pm_emit_footsteps else "secondary", True),
            ("pm_cycle_layer_mode", None, iface_(PM_LAYER_MODE_LABELS.get(card.pm_layer_mode, PM_LAYER_MODE_LABELS["REPLACE"])), "secondary", True),
        ], align="left", height=23)
        b.gap(4)
        b.buttons([
            ("pm_preview_critic", None, iface_(PM_PREVIEW_BTN), "secondary", True),
            ("pm_apply", None, iface_(PM_APPLY_BTN), "primary", True),
        ], align="left", height=28)

    elif card.pm_mode == "BANK":
        clips = _mit_bank_choices()
        b.paragraph(iface_(PM_BANK_CLIP_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
        b.gap(2)
        b.choice(
            "pm_bank_clip",
            list(clips),
            card.pm_bank_clip,
            "choice_open",
            open=lambda: not card.fold.folded and card.open_choice == "pm_bank_clip",
            enabled=True,
            close_action="choice_close",
        )
        b.gap(3)
        b.buttons([
            ("pm_toggle_props", None, iface_(PM_PROPS_BTN), "selected" if card.pm_create_props else "secondary", True),
            ("pm_toggle_facial", None, iface_(PM_FACIAL_BTN), "selected" if card.pm_apply_facial else "secondary", True),
            ("pm_cycle_layer_mode", None, iface_(PM_LAYER_MODE_LABELS.get(card.pm_layer_mode, PM_LAYER_MODE_LABELS["REPLACE"])), "secondary", True),
        ], align="left", height=23)
        b.gap(4)
        b.buttons([
            ("pm_preview_critic", None, iface_(PM_PREVIEW_BTN), "secondary", True),
            ("pm_apply", None, iface_(PM_APPLY_BTN), "primary", True),
        ], align="left", height=28)

    else:  # SPARSE
        b.paragraph(iface_(PM_SPARSE_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
        b.gap(2)
        card._choice(b, "pm_sparse_strength", PM_SPARSE_STRENGTH_CHOICES, card.pm_sparse_strength)
        b.gap(3)
        b.buttons([
            ("pm_toggle_network", None, iface_(PM_NETWORK_BTN), "selected" if card.pm_use_network else "secondary", True),
            ("pm_cycle_layer_mode", None, iface_(PM_LAYER_MODE_LABELS.get(card.pm_layer_mode, PM_LAYER_MODE_LABELS["REPLACE"])), "secondary", True),
        ], align="left", height=23)
        b.gap(4)
        b.buttons([
            ("pm_solve_sparse", None, iface_(PM_SPARSE_BTN), "primary", bool(state.has_rig)),
        ], align="left", height=28)

    # Persistent Traversal Critic HUD Strip + Fault Frame Jumps
    if card.pm_critic_diag is not None:
        dkind, dsummary, worst_f, fault_frames = card.pm_critic_diag
        b.gap(4)
        b.notice(dkind, dsummary)
        if fault_frames or worst_f is not None:
            b.gap(2)
            b.buttons([
                ("pm_jump_prev", None, iface_(PM_JUMP_PREV_BTN), "secondary", bool(fault_frames)),
                ("pm_jump_worst", None, iface_(PM_JUMP_WORST_BTN), "secondary", worst_f is not None),
                ("pm_jump_next", None, iface_(PM_JUMP_NEXT_BTN), "secondary", bool(fault_frames)),
            ], align="left", height=23)


def _sample_curve_world_points(scene, curve_obj, max_points=24):
    """Sample an evaluated Blender Curve object into world-space [x, y, z] waypoints."""
    import bpy
    deps = bpy.context.evaluated_depsgraph_get()
    eval_obj = curve_obj.evaluated_get(deps)
    mesh = None
    pts = []
    try:
        mesh = eval_obj.to_mesh()
        if mesh is not None and len(mesh.vertices) >= 2:
            mw = eval_obj.matrix_world
            raw = [mw @ v.co for v in mesh.vertices]
            if len(raw) > max_points:
                step = (len(raw) - 1) / float(max_points - 1)
                raw = [raw[int(round(i * step))] for i in range(max_points)]
            pts = [[round(float(p.x), 4), round(float(p.y), 4), round(float(p.z), 4)] for p in raw]
    finally:
        if mesh is not None:
            eval_obj.to_mesh_clear()
    return pts


def dispatch_pm_card_action(source, scene, vl, arm, action, opts):
    """Execute a Procedural Motion & Traversal card action cleanly (lazy bpy import)."""
    from types import SimpleNamespace
    import bpy
    from .ops import apply_proc_motion_ops

    card = getattr(source, "card", None)
    opts = opts or {}

    if action == "pm_clear_path":
        if card is not None:
            card.pm_bound_curve = ""
            card.pm_bound_objs = ()
            card.pm_bound_path_label = ""
        return True, "info", iface_(n_("Cleared bound path (using default curved arc).")), ""

    if action == "pm_pick_path":
        sel = list(vl.objects.selected) if vl is not None else []
        act = getattr(vl.objects, "active", None) if vl is not None else None
        curve = act if (act is not None and act.type == "CURVE") else next((o for o in sel if o.type == "CURVE"), None)
        if curve is not None:
            if card is not None:
                card.pm_bound_curve = curve.name
                card.pm_bound_objs = ()
                card.pm_bound_path_label = f"Curve '{curve.name}'"  # i18n: object reference badge
            return True, "success", iface_(n_("Bound path to curve '{name}'."), name=curve.name), ""
        markers = [o.name for o in sel if o.type in ("EMPTY", "MESH") and o != arm]
        if len(markers) >= 2:
            if card is not None:
                card.pm_bound_curve = ""
                card.pm_bound_objs = tuple(markers[:16])
                card.pm_bound_path_label = iface_(n_("{count} waypoint objects"), count=len(card.pm_bound_objs))
            return True, "success", iface_(n_("Bound {count} selected waypoint objects."), count=len(markers[:16])), ""
        return False, "warn", iface_(n_("Select a Curve or at least 2 Empties/markers first.")), ""

    if action in ("pm_jump_prev", "pm_jump_worst", "pm_jump_next"):
        diag = card.pm_critic_diag if card is not None else None
        if diag is None:
            return True, "info", iface_(n_("Run Preview Critic or Generate first.")), ""
        _dk, _ds, worst_f, frames = diag
        cur = int(scene.frame_current)
        tgt_f = None
        if action == "pm_jump_worst":
            tgt_f = worst_f if worst_f is not None else (frames[0] if frames else None)
        elif action == "pm_jump_prev" and frames:
            earlier = [f for f in frames if f < cur]
            tgt_f = earlier[-1] if earlier else frames[-1]
        elif action == "pm_jump_next" and frames:
            later = [f for f in frames if f > cur]
            tgt_f = later[0] if later else frames[0]
        if tgt_f is None:
            return True, "info", iface_(n_("No fault frames recorded.")), ""
        scene.frame_set(int(tgt_f))
        return True, "info", iface_(n_("Jumped to fault frame {frame}."), frame=int(tgt_f)), ""

    mode = str(opts.get("pm_mode", "ARRIVE")).upper()
    dry_run = (action == "pm_preview_critic")
    layer_mode = str(opts.get("pm_layer_mode", "REPLACE")).upper()
    terrain_mode = str(opts.get("pm_terrain", "AUTO_SCENE")).upper()
    sel_objs = list(vl.objects.selected) if vl is not None else []
    sel_meshes = [o.name for o in sel_objs if o.type == "MESH" and o != arm]

    base_params = {
        "start_frame": int(scene.frame_current),
        "layer_mode": layer_mode,
        "emit_footsteps": bool(opts.get("pm_emit_footsteps", False)),
        "dry_run": dry_run,
    }
    if arm is not None and layer_mode != "SOURCE_ONLY":
        base_params["target"] = arm.name
    if terrain_mode == "OBJECTS" and sel_meshes:
        base_params["ground_objects"] = sel_meshes[:16]

    if action == "pm_solve_sparse" or mode == "SPARSE":
        if arm is None:
            return False, "error", iface_(n_("Select a rigged armature for Sparse Pose Connector solving.")), ""
        f0 = int(scene.frame_start)
        f1 = int(scene.frame_end)
        fmid = (f0 + f1) // 2
        params = {
            **base_params,
            "operation": "SOLVE_SPARSE_POSES",
            "key_frames": sorted({f0, fmid, max(f0 + 2, f1)}),
            "strength": float(opts.get("pm_sparse_strength", 0.75)),
            "use_network": bool(opts.get("pm_use_network", True)),
        }
    elif mode == "BANK":
        params = {
            **base_params,
            "operation": "APPLY_BANK_CLIP",
            "clip_id": str(opts.get("pm_bank_clip", "walk_forward")),
            "create_props": bool(opts.get("pm_create_props", True)),
            "apply_facial": bool(opts.get("pm_apply_facial", True)),
        }
    elif mode == "STAIRS_JUMP":
        preset = str(opts.get("pm_traversal_preset", "STAIRS_UP")).upper()
        prof = str(opts.get("pm_player_profile", "THIRD_PERSON")).upper()
        origin = [round(float(v), 3) for v in arm.matrix_world.translation] if arm is not None else [0.0, 0.0, 0.0]
        ox, oy, oz = origin
        if preset == "STAIRS_UP":
            segs = [{"kind": "stairs", "stairs": {"start": [ox, oy, oz], "heading_deg": 0.0, "steps": 8, "tread": 0.30, "rise": 0.17, "width": 1.6, "landing_length": 1.2}}]
        elif preset == "STAIRS_DOWN":
            segs = [{"kind": "stairs", "stairs": {"start": [ox, oy, oz], "heading_deg": 0.0, "steps": 8, "tread": 0.30, "rise": -0.17, "width": 1.6, "landing_length": 1.2}}]
        elif preset == "RUN_STAIRS_JUMP":
            segs = [
                {"kind": "arrive", "gait": "run", "waypoints": [[ox, oy, oz], [ox + 0.8, oy + 2.0, oz], [ox, oy + 4.0, oz]], "arrival_seconds": 2.2},
                {"kind": "stairs", "stairs": {"start": [ox, oy + 4.0, oz], "heading_deg": 0.0, "steps": 6, "tread": 0.30, "rise": 0.17, "width": 1.6, "landing_length": 1.2}},
                {"kind": "jump", "landing": [ox, oy + 8.6, oz + 1.02], "style": "RUNNING_LEAP"},
            ]
        elif preset == "STANDING_JUMP":
            segs = [{"kind": "jump", "start": [ox, oy, oz], "landing": [ox, oy + 1.8, oz + 0.35], "style": "STANDING_JUMP"}]
        elif preset == "DROP_DOWN":
            segs = [{"kind": "jump", "start": [ox, oy, oz], "landing": [ox, oy + 1.6, oz - 0.9], "style": "DROP_DOWN"}]
        else:  # RUNNING_LEAP
            segs = [
                {"kind": "arrive", "gait": "run", "waypoints": [[ox, oy, oz], [ox, oy + 2.8, oz]], "arrival_seconds": 1.4, "stop_at_end": False},
                {"kind": "jump", "landing": [ox, oy + 5.4, oz + 0.25], "style": "RUNNING_LEAP"},
            ]
        params = {
            **base_params,
            "operation": "COMPOSE_TRAVERSAL",
            "segments": segs,
            "terrain_mode": terrain_mode,
            "player_profile": prof,
        }
    else:  # ARRIVE
        waypoints = None
        bound_curve = str(opts.get("pm_bound_curve") or "")
        bound_objs = list(opts.get("pm_bound_objs") or ())
        if bound_curve and scene.objects.get(bound_curve) is not None and scene.objects[bound_curve].type == "CURVE":
            pts = _sample_curve_world_points(scene, scene.objects[bound_curve])
            if len(pts) >= 2:
                waypoints = pts
        elif len(bound_objs) >= 2:
            valid_objs = [nm for nm in bound_objs if scene.objects.get(nm) is not None]
            if len(valid_objs) >= 2:
                waypoints = valid_objs
        if waypoints is None:
            origin = [round(float(v), 3) for v in arm.matrix_world.translation] if arm is not None else [0.0, 0.0, 0.0]
            ox, oy, oz = origin
            waypoints = [[ox, oy, oz], [ox + 1.4, oy + 2.4, oz], [ox, oy + 5.0, oz]]
        params = {
            **base_params,
            "operation": "COMPOSE_TRAVERSAL",
            "terrain_mode": terrain_mode,
            "root_motion": str(opts.get("pm_root_motion", "KEEP")),
            "segments": [{
                "kind": "arrive",
                "gait": str(opts.get("pm_gait", "auto")),
                "waypoints": waypoints,
                "arrival_seconds": float(opts.get("pm_arrival_s", 2.5)),
                "stop_at_end": bool(opts.get("pm_stop_at_end", True)),
            }],
        }

    live_ctx = SimpleNamespace(
        scene=scene, view_layer=vl,
        active_object=getattr(vl.objects, "active", None) if vl is not None else None,
        selected_objects=sel_objs,
        is_live_card=True,
    )
    rec = apply_proc_motion_ops(live_ctx, {"kind": "proc_motion_ops", "target": arm.name if arm is not None else None, "parameters": params})
    if not rec.get("ok"):
        return False, "error", str(rec.get("message") or rec.get("error") or action), ""
    if rec.get("scene_changed"):
        bpy.ops.ed.undo_push(message=f"Procedural Motion {params['operation']}")  # i18n: Blender undo step label

    m = rec.get("measured") or {}
    crit = m.get("critic") or {}
    if crit:
        passed = bool(crit.get("passed", True))
        faults = list(crit.get("faults") or ())
        fault_frames = tuple(sorted({int(f["frame"]) for f in faults if isinstance(f, dict) and f.get("frame") is not None}))
        worst_f = fault_frames[0] if fault_frames else None
        if passed:
            summary = iface_(
                n_("Critic PASS · slip {slip:.1f} mm · arrival {arr:.1f} mm · {frames} frames"),
                slip=float(crit.get("max_foot_slip_mm", 0.0)),
                arr=float(crit.get("arrival_error_mm") or 0.0),
                frames=int(m.get("frames", 0)),
            )
            dkind = "success"
        else:
            first_f = faults[0] if faults and isinstance(faults[0], dict) else {}
            detail = str(first_f.get("detail") or first_f.get("code") or "")
            summary = iface_(
                n_("Critic FAIL ({n} fault): {detail}"),
                n=len(faults),
                detail=detail[:110],
            )
            dkind = "warn"
        if card is not None:
            card.pm_critic_diag = (dkind, summary, worst_f, fault_frames)
        msg = iface_(n_("Preview: {summary}"), summary=summary) if dry_run else summary
        return True, dkind, msg, str((faults[0].get("suggested_fix") if faults and isinstance(faults[0], dict) else "") or "")

    verb = iface_(n_("Preview ready")) if dry_run else iface_(n_("Applied"))
    return True, "success", iface_(n_("Procedural Motion {verb} ({frames} frames)."), verb=verb, frames=int(m.get("frames", 0))), ""
