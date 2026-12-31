# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Offline Interactive Guided Lesson Engine, Teachable Control Registry & Catalog (pure Python, NO_NUMPY_OK, no bpy).

Implements interactive "Watch, or take over at any moment" tutorials natively across
Angelo's studios (macOS, Windows, Linux) with zero LLM or network dependency:

* Declarative, frozen built-in lessons covering Stylized Hair (sketch -> shape panels ->
  paint marker strands -> silhouette review -> compile & migrate), Virtual Hair Salon,
  Dynamic Flex Folds, Game Level Blockout, Weighted Cine Camera, and Layered Winter Snow.
* Single-source validated ``TEACHABLE_CONTROLS`` registry mapping every spotlightable
  ``<card_kind>:<action>`` control to its owning studio card, launch operator, and section.
* Deterministic ``LessonSession`` state machine supporting live "Show Me" playback,
  seamless user takeover on viewport or card interaction, ``< Back`` checkpoint rewind,
  ``Next >`` step advance, distinct per-step verification predicates, and ``FAILED`` error handling.
* Clean-room GPL-2.0-or-later architecture; all user-visible strings use ``n_()`` / ``iface_()``
  so ``scripts/angelo/i18n/cli.py`` extracts every string across all 20 Angelo locales.
"""

import copy
import difflib
import re

from . import read_only
from .ui_text import iface_, n_

STATES = ("IDLE", "WATCHING", "TAKEOVER", "STEP_DONE", "FAILED", "COMPLETED")
WATCH_PROMPT = n_("Watch, or take over at any moment")
_CONTROL_RE = re.compile(r"^[a-z0-9_]{1,48}:[a-z0-9_]{1,48}(?::[A-Za-z0-9_.-]{1,48})?$")


def _ctrl(card_kind, action, value=""):
    return f"{card_kind}:{action}:{value}" if value else f"{card_kind}:{action}"


def _teach(card_kind, action, card_operator, section, label, *, state_hint=""):
    spec = _ctrl(card_kind, action)
    return {
        "spec": spec,
        "card_kind": card_kind,
        "action": action,
        "card_operator": card_operator,
        "section": section,
        "label": label,
        "state_hint": state_hint,
    }


TEACHABLE_CONTROLS = read_only.frozen((
    # Stylized Hair card (HairCard)
    _teach("stylized_hair", "draw_guides", "angelo.stylized_hair_card", "guides", n_("Draw Hair Guides")),
    _teach("stylized_hair", "bridge_wall", "angelo.stylized_hair_card", "guides", n_("Bridge Curves (F)")),
    _teach("stylized_hair", "thicken_wall", "angelo.stylized_hair_card", "guides", n_("Thicken Wall (E)")),
    _teach("stylized_hair", "apply_highlight", "angelo.stylized_hair_card", "highlight", n_("Apply Highlight")),
    _teach("stylized_hair", "hair_texture", "angelo.stylized_hair_card", "highlight", n_("Hair Texture")),
    _teach("stylized_hair", "add_panel", "angelo.stylized_hair_card", "panels", n_("Add Drawing Panel")),
    _teach("stylized_hair", "make_braid", "angelo.stylized_hair_card", "panels", n_("Generate Braid")),
    _teach("stylized_hair", "hair_panel_sculpt", "angelo.stylized_hair_card", "panels", n_("Shape Panel")),
    _teach("stylized_hair", "hair_panel_marker", "angelo.stylized_hair_card", "panels", n_("Panel Marker")),
    _teach("stylized_hair", "hair_panel_compile", "angelo.stylized_hair_card", "panels", n_("Compile Strands")),
    _teach("stylized_hair", "hair_sketch_plan", "angelo.stylized_hair_card", "panels", n_("3D Sketch")),
    _teach("stylized_hair", "hair_sketch_draw", "angelo.stylized_hair_card", "panels", n_("Freehand (T)")),
    _teach("stylized_hair", "hair_sketch_clear", "angelo.stylized_hair_card", "panels", n_("Clear Sketch")),
    _teach("stylized_hair", "hair_migrate_part", "angelo.stylized_hair_card", "panels", n_("Migrate Part")),
    _teach("stylized_hair", "hair_migrate_blend", "angelo.stylized_hair_card", "panels", n_("From .blend…")),
    _teach("stylized_hair", "hair_head_proxy", "angelo.stylized_hair_card", "panels", n_("Head Proxy")),
    _teach("stylized_hair", "guide_cage_build", "angelo.stylized_hair_card", "pipeline", n_("Build Cage")),
    _teach("stylized_hair", "guide_cage_apply", "angelo.stylized_hair_card", "pipeline", n_("Apply Sliders")),
    _teach("stylized_hair", "guide_cage_mode", "angelo.stylized_hair_card", "pipeline", n_("Both")),
    _teach("stylized_hair", "guide_cage_4view", "angelo.stylized_hair_card", "pipeline", n_("4-View Sheet…")),
    _teach("stylized_hair", "salon_compile", "angelo.stylized_hair_card", "pipeline", n_("Salon Updo")),
    _teach("stylized_hair", "salon_patch", "angelo.stylized_hair_card", "pipeline", n_("Loosen Braid")),
    _teach("stylized_hair", "salon_apply_dye", "angelo.stylized_hair_card", "pipeline", n_("Zone Dye")),
    _teach("stylized_hair", "pose_lock", "angelo.stylized_hair_card", "pose", n_("Lock Pose")),
    # Garment Studio card (GarmentStudioCard)
    _teach("garment_studio", "draft", "angelo.garment_studio_card", "main", n_("Draft Pattern")),
    _teach("garment_studio", "drape", "angelo.garment_studio_card", "main", n_("Sew & Drape")),
    _teach("garment_studio", "flex_quick_setup", "angelo.garment_studio_card", "flex_folds", n_("Add Flex Folds"), state_hint="not_installed"),
    _teach("garment_studio", "flex_place_zone", "angelo.garment_studio_card", "flex_folds", n_("Place Fold Zone"), state_hint="installed"),
    _teach("garment_studio", "flex_preview_bend", "angelo.garment_studio_card", "flex_folds", n_("Preview Bend"), state_hint="installed"),
    _teach("garment_studio", "flex_reset_pose", "angelo.garment_studio_card", "flex_folds", n_("Reset Pose"), state_hint="installed"),
    _teach("garment_studio", "pleat_style", "angelo.garment_studio_card", "patterns", n_("Pleat Style")),
    _teach("garment_studio", "cloth_sweep_grid", "angelo.garment_studio_card", "patterns", n_("Sweep Grid")),
    _teach("garment_studio", "cloth_sweep_apply", "angelo.garment_studio_card", "patterns", n_("Apply Selected")),
    _teach("garment_studio", "cloth_sweep_clear", "angelo.garment_studio_card", "patterns", n_("Clear Sweep")),
    _teach("garment_studio", "yarn_weave_add", "angelo.garment_studio_card", "trim", n_("Bind 3D Yarn Weave")),
    _teach("garment_studio", "yarn_weave_remove", "angelo.garment_studio_card", "trim", n_("Remove Yarn Weave")),
    _teach("garment_studio", "multitier_skirt_build", "angelo.garment_studio_card", "patterns", n_("Build Multi-Tier Skirt")),
    _teach("garment_studio", "costume_trim_add", "angelo.garment_studio_card", "trim", n_("Add Trim")),
    _teach("garment_studio", "costume_trim_remove", "angelo.garment_studio_card", "trim", n_("Remove Trims")),
    _teach("garment_studio", "secondary_chains_build", "angelo.garment_studio_card", "trim", n_("Build Secondary Bones")),
    _teach("garment_studio", "secondary_chains_remove", "angelo.garment_studio_card", "trim", n_("Remove Secondary Bones")),
    # Game Dev Studio card (GameDevCard)
    _teach("game_dev", "ld_spawn_dummy", "angelo.game_dev_card", "BLOCKOUT", n_("Scale Dummy")),
    _teach("game_dev", "ld_create_shape", "angelo.game_dev_card", "BLOCKOUT", n_("Add Ramp / Stairs")),
    _teach("game_dev", "ld_check_traversal", "angelo.game_dev_card", "BLOCKOUT", n_("Check Traversal")),
    _teach("game_dev", "ld_sync_booleans", "angelo.game_dev_card", "BLOCKOUT", n_("Sync Booleans")),
    _teach("game_dev", "ld_apply_grid", "angelo.game_dev_card", "BLOCKOUT", n_("Triplanar Grid")),
    _teach("game_dev", "ld_place_marker", "angelo.game_dev_card", "BLOCKOUT", n_("Spawn Marker")),
    _teach("game_dev", "ld_toggle_walkability", "angelo.game_dev_card", "BLOCKOUT", n_("Walkability Overlay")),
    # Light Mixer & Weighted Cine Camera card (LightMixerCard)
    _teach("light_mixer", "setup_groups", "angelo.light_mixer_card", "MIXER", n_("Set Up Light Groups")),
    _teach("light_mixer", "cine_compile_shot", "angelo.light_mixer_card", "CAMERA", n_("Compile Weighted Shot")),
    _teach("light_mixer", "cine_apply_lens_kit", "angelo.light_mixer_card", "CAMERA", n_("Apply Lens Kit")),
    _teach("light_mixer", "cine_audit_camera", "angelo.light_mixer_card", "CAMERA", n_("Audit 96 Hz")),
    _teach("light_mixer", "cine_auto_fix", "angelo.light_mixer_card", "CAMERA", n_("Auto-Fix Timing")),
    # Fluids & Winter Snow card (V30FluidsCard)
    _teach("v30_fluids", "snow_setup", "angelo.v30_fluids_card", "SNOW", n_("Setup Winter Snow")),
    _teach("v30_fluids", "snow_stamp_boot", "angelo.v30_fluids_card", "SNOW", n_("Stamp Boot Track")),
    _teach("v30_fluids", "snow_refill", "angelo.v30_fluids_card", "SNOW", n_("Refill Tracks")),
    _teach("v30_fluids", "snow_cap", "angelo.v30_fluids_card", "SNOW", n_("Add Snow Cap")),
    _teach("v30_fluids", "snow_airborne", "angelo.v30_fluids_card", "SNOW", n_("Enable Snowfall")),
    _teach("v30_fluids", "smoke_sim", "angelo.v30_fluids_card", "SIM", n_("Smoke Sim")),
    _teach("v30_fluids", "liquid_sim", "angelo.v30_fluids_card", "SIM", n_("Liquid Sim")),
))

TEACHABLE_CONTROL_BY_SPEC = read_only.frozen({item["spec"]: item for item in TEACHABLE_CONTROLS})


def list_teachable_controls(card_kind=None):
    """Return a JSON-safe list of registered teachable controls (optionally filtered by ``card_kind``)."""
    out = []
    want = str(card_kind or "").strip()
    for item in TEACHABLE_CONTROLS:
        if want and item["card_kind"] != want:
            continue
        out.append({
            "spec": item["spec"],
            "card_kind": item["card_kind"],
            "action": item["action"],
            "card_operator": item["card_operator"],
            "section": item["section"],
            "label": item["label"],
        })
    return out


def get_teachable_control(spec):
    """Look up a registered teachable control by ``'<card_kind>:<action>'`` (ignoring optional ``:value``)."""
    parsed = parse_control_spotlight(spec) if isinstance(spec, str) and spec.strip() else None
    if parsed is None:
        return None
    base = _ctrl(parsed["card_kind"], parsed["action"])
    return TEACHABLE_CONTROL_BY_SPEC.get(base)


def suggest_teachable_controls(raw_spec, *, limit=3):
    """Return self-healing ``did_you_mean`` control specs for an unknown or mistyped ``highlight_control``."""
    text = str(raw_spec or "").strip()
    all_specs = [item["spec"] for item in TEACHABLE_CONTROLS]
    matches = difflib.get_close_matches(text, all_specs, n=limit, cutoff=0.45)
    if ":" in text:
        card_kind = text.split(":", 1)[0]
        same_card = [item["spec"] for item in TEACHABLE_CONTROLS if item["card_kind"] == card_kind]
        if same_card:
            local = difflib.get_close_matches(text, same_card, n=limit, cutoff=0.30)
            for sp in local:
                if sp not in matches:
                    matches.insert(0, sp)
            if not matches:
                matches = same_card[:limit]
    return matches[:limit]


def parse_control_spotlight(raw):
    """Parse ``"<card_kind>:<action>"`` or ``"<card_kind>:<action>:<value>"`` into a dict, or raise ``ValueError``."""
    if not isinstance(raw, str):
        raise ValueError("highlight_control must be a string")
    text = raw.strip()
    if not text:
        return None
    if len(text) > 128 or not _CONTROL_RE.fullmatch(text):
        raise ValueError("highlight_control must match '<card_kind>:<action>' or '<card_kind>:<action>:<value>'")
    parts = text.split(":", 2)
    return {
        "spec": text,
        "card_kind": parts[0],
        "action": parts[1],
        "value": parts[2] if len(parts) == 3 else None,
    }


def _step(
    step_id, title, body, *, hint="", highlight_control="", spotlight_hint="",
    highlight_object="", shortcut_operator="", shortcut_fallback="",
    guide_overlay=None, demo_action=None, verify=None,
):
    return {
        "id": step_id,
        "title": title,
        "body": body,
        "hint": hint,
        "watch_prompt": WATCH_PROMPT,
        "highlight_control": highlight_control,
        "spotlight_hint": spotlight_hint,
        "highlight_object": highlight_object,
        "shortcut_operator": shortcut_operator,
        "shortcut_fallback": shortcut_fallback,
        "guide_overlay": guide_overlay or {},
        "demo_action": demo_action or {"kind": "noop"},
        "verify": verify or {"kind": "always"},
    }


BUILTIN_LESSONS = read_only.frozen((
    {
        "id": "stylized_hair_panels",
        "title": n_("Stylized Hair: Panels & Marker"),
        "subtitle": n_("Sketch a hairstyle plan, shape curved panels with soft falloff, paint strands, and compile quad locks"),
        "studio_id": "stylized_hair",
        "card_operator": "angelo.stylized_hair_card",
        "category": n_("Hair & Character"),
        "estimated_seconds": 90,
        "starter_scene": "STYLIZED_HEAD",
        "steps": (
            _step(
                "tree_mental_model",
                n_("Like a Tree: Trunk & Branches"),
                n_("Build stylized hair like a tree: start with large trunk locks, grow medium branches beside them, then finish with thin accent twigs."),
                hint=n_("Orbit around the starter head to inspect crown, brow, and ear proportions before drawing."),
                highlight_object="Angelo_LessonHead",
                guide_overlay={
                    "curves": (
                        {"points": ((0.0, -0.108, 1.605), (0.0, -0.122, 1.545), (0.005, -0.118, 1.485)), "label": n_("Trunk")},
                        {"points": ((-0.032, -0.100, 1.595), (-0.044, -0.112, 1.540), (-0.040, -0.106, 1.490)), "label": n_("Branch")},
                        {"points": ((0.032, -0.100, 1.595), (0.044, -0.112, 1.540), (0.040, -0.106, 1.490)), "label": n_("Branch")},
                    ),
                    "color": "TEAL",
                },
                demo_action={"kind": "frame_head", "target": "Angelo_LessonHead"},
                verify={"kind": "object_exists", "name": "Angelo_LessonHead", "label": n_("Starter head framed")},
            ),
            _step(
                "sketch_plan",
                n_("Sketch Hairstyle Plan"),
                n_("Before placing geometry, sketch loose hairstyle guide lines right over the 3D head from front and side views."),
                hint=n_("Use 3D Sketch (or Freehand hotkey T) to draw quick white silhouette strokes around the head."),
                highlight_control=_ctrl("stylized_hair", "hair_sketch_plan"),
                spotlight_hint=n_("Click 3D Sketch to draw guide lines over the head"),
                highlight_object="Angelo_LessonHead",
                shortcut_operator="angelo.stylized_hair_draw",
                shortcut_fallback="T",
                guide_overlay={
                    "curves": (
                        {"points": ((0.0, -0.118, 1.615), (-0.020, -0.126, 1.545), (-0.015, -0.120, 1.480)), "label": "1"},
                        {"points": ((0.0, -0.118, 1.615), (0.024, -0.126, 1.545), (0.020, -0.120, 1.482)), "label": "2"},
                        {"points": ((0.0, 0.088, 1.610), (0.0, 0.135, 1.470), (0.0, 0.145, 1.320)), "label": n_("Back")},
                    ),
                    "color": "FOCUS",
                },
                demo_action={"kind": "hair_sketch_plan", "preset": "ANIME_BOB"},
                verify={"kind": "prop_exists", "prop": "angelo_hair_sketch", "label": n_("3D hair sketch plan")},
            ),
            _step(
                "shape_panels",
                n_("Place & Shape Drawing Panels"),
                n_("Add curved Drawing Panels for bangs and back hair, then pull the green control points with soft falloff until they follow your sketch."),
                hint=n_("Press S for Panel Sculpt; use [ and ] to resize the yellow soft-falloff reach circle."),
                highlight_control=_ctrl("stylized_hair", "add_panel"),
                spotlight_hint=n_("Add Bangs and Back panels, then drag green control points"),
                shortcut_operator="angelo.stylized_hair_panel",
                shortcut_fallback="S",
                guide_overlay={
                    "rings": ({"center": (0.0, -0.125, 1.545), "normal": (0.0, -1.0, 0.0), "radius": 0.045, "label": n_("Soft")},),
                    "arrows": ({"start": (0.0, -0.118, 1.545), "end": (0.0, -0.142, 1.535), "label": n_("Pull")},),
                    "color": "AMBER",
                },
                demo_action={
                    "kind": "hair_panel_create_and_shape",
                    "preset": "FRONT_BANGS",
                    "also_back": True,
                    "pull_delta": (0.0, -0.014, -0.008),
                },
                verify={"kind": "prop_exists", "prop": "angelo_hair_panel", "label": n_("Shaped Drawing Panels")},
            ),
            _step(
                "paint_strands",
                n_("Paint Strands on Panels"),
                n_("Switch to Panel Marker and paint locks directly onto the panel from root to tip. Outline wide locks and right-click inside to fill; hold Ctrl to erase; X mirrors symmetrically."),
                hint=n_("Paint root-to-tip strokes on the shaped panel; Q cycles Trunk/Branch/Twig tiers."),
                highlight_control=_ctrl("stylized_hair", "hair_panel_marker"),
                spotlight_hint=n_("Paint colored locks directly on the panel; Ctrl erases, X mirrors"),
                shortcut_operator="angelo.stylized_hair_draw",
                shortcut_fallback="A",
                guide_overlay={
                    "curves": (
                        {"points": ((0.0, -0.128, 1.595), (0.0, -0.138, 1.545), (0.0, -0.132, 1.490)), "label": n_("Center")},
                        {"points": ((-0.042, -0.116, 1.590), (-0.052, -0.124, 1.540), (-0.046, -0.118, 1.488)), "label": n_("Sym L")},
                        {"points": ((0.042, -0.116, 1.590), (0.052, -0.124, 1.540), (0.046, -0.118, 1.488)), "label": n_("Sym R")},
                    ),
                    "color": "TEAL",
                },
                demo_action={"kind": "hair_panel_paint_demo", "mirror_x": True},
                verify={"kind": "panel_has_strands", "min_strands": 2, "label": n_("Painted panel strands")},
            ),
            _step(
                "compile_and_review",
                n_("Review Silhouette & Compile"),
                n_("Orbit around the head to inspect all panels and painted strands together, then compile them into clean thickened quad locks with Strip UVs and Lock-ID colors."),
                hint=n_("Check crown volume and side silhouette before clicking Compile Strands."),
                highlight_control=_ctrl("stylized_hair", "hair_panel_compile"),
                spotlight_hint=n_("Compile painted panel strands into clean 3D quad hair locks"),
                shortcut_fallback="Enter",
                guide_overlay={
                    "rings": ({"center": (0.0, 0.0, 1.56), "normal": (0.0, 0.0, 1.0), "radius": 0.16, "label": n_("Orbit")},),
                    "color": "TEAL",
                },
                demo_action={"kind": "hair_panel_compile_demo"},
                verify={"kind": "prop_exists", "prop": "angelo_hair_wall", "label": n_("Compiled quad hair locks")},
            ),
            _step(
                "migrate_and_finish",
                n_("Migrate a Tail & Highlight"),
                n_("Drop in a reusable hair or tail sub-assembly card (or another project) with automatic head refit, then finish with an Anime Hair Highlight."),
                hint=n_("Migrate Part appends and auto-refits sub-assemblies directly onto your character."),
                highlight_control=_ctrl("stylized_hair", "hair_migrate_part"),
                spotlight_hint=n_("Import and auto-refit a reusable hair or tail sub-assembly"),
                demo_action={"kind": "hair_migrate_demo", "preset": "FLUFFY_TAIL", "apply_highlight": True},
                verify={"kind": "prop_exists", "prop": "angelo_hair_subassembly", "label": n_("Migrated hair sub-assembly")},
            ),
        ),
    },
    {
        "id": "hair_salon_updo",
        "title": n_("Hair Salon: Braid & Zone Dye"),
        "subtitle": n_("Compose a non-destructive salon updo graph, toggle steps cleanly, and apply semantic zone dye"),
        "studio_id": "stylized_hair",
        "card_operator": "angelo.stylized_hair_card",
        "category": n_("Hair & Character"),
        "estimated_seconds": 60,
        "starter_scene": "STYLIZED_HEAD",
        "steps": (
            _step(
                "salon_compile",
                n_("Start From a Base Salon Recipe"),
                n_("Compile a starter salon graph onto the head so parting, ties, braids, and buns stay editable as ordered steps."),
                hint=n_("Every salon stage emits clean Strip-UV quad locks rather than stretching one mesh."),
                highlight_control=_ctrl("stylized_hair", "salon_compile"),
                spotlight_hint=n_("Click Salon Updo to compile the base updo stack"),
                highlight_object="Angelo_LessonHead",
                demo_action={"kind": "hair_salon_demo", "preset": "HALF_UP_BUN"},
                verify={"kind": "prop_exists", "prop": "angelo_hair_salon_v1", "label": n_("Compiled Hair Salon stack")},
            ),
            _step(
                "salon_patch",
                n_("Add & Loosen a Braid Step"),
                n_("Patch the ordered stack to add or loosen a braid without rebuilding earlier parts manually."),
                hint=n_("Toggle or untie any step later to derive alternate hairstyles from one base groom."),
                highlight_control=_ctrl("stylized_hair", "salon_patch"),
                spotlight_hint=n_("Click Loosen Braid to patch a braid step into the stack"),
                demo_action={"kind": "hair_salon_patch_demo"},
                verify={"kind": "prop_json_contains", "prop": "angelo_hair_salon_v1", "needle": "braid", "label": n_("Patched braid step")},
            ),
            _step(
                "salon_dye",
                n_("Apply Semantic Zone Dye"),
                n_("Target INNER undercolor, TIPS ombré, or face-framing STREAKS with non-destructive bleach lift."),
                hint=n_("Reset or re-tint zones anytime without repainting UVs."),
                highlight_control=_ctrl("stylized_hair", "salon_apply_dye"),
                spotlight_hint=n_("Click Zone Dye to apply semantic undercolor & bleach lift"),
                demo_action={"kind": "hair_salon_dye_demo"},
                verify={"kind": "mesh_attr_exists", "attr": "angelo_salon_dye", "label": n_("Zone Dye vertex colors")},
            ),
        ),
    },
    {
        "id": "flex_folds_garment",
        "title": n_("Flex Folds: Pose-Driven Creases"),
        "subtitle": n_("Add real-time bend creases and sheer stretching with zero mesh edits or cloth simulation"),
        "studio_id": "garment_studio",
        "card_operator": "angelo.garment_studio_card",
        "category": n_("Garments & Shading"),
        "estimated_seconds": 60,
        "starter_scene": "RIGGED_SLEEVE",
        "steps": (
            _step(
                "ff_setup",
                n_("Quick Setup on Rigged Cloth"),
                n_("Attach post-armature anisotropic strain and a fabric crease preset (Stockings, Denim, Latex, or Cotton)."),
                hint=n_("Works identically in EEVEE Next and Cycles without hijacking your UV channels."),
                highlight_control=_ctrl("garment_studio", "flex_quick_setup"),
                spotlight_hint=n_("Click Add Flex Folds to attach live bend-driven creases"),
                highlight_object="Angelo_LessonSleeve",
                demo_action={"kind": "flex_folds_setup_demo"},
                verify={"kind": "modifier_prefix", "object": "Angelo_LessonSleeve", "prefix": "Angelo_FlexFolds", "label": n_("Flex Folds modifier active")},
            ),
            _step(
                "ff_zone",
                n_("Place a Localized Fold Zone"),
                n_("Add a 3D fold zone around the elbow joint to focus creases and opposite-side sheer stretch."),
                hint=n_("Move, rotate, or scale the zone gizmo freely; L/R mirror copies across the body."),
                highlight_control=_ctrl("garment_studio", "flex_place_zone"),
                spotlight_hint=n_("Click Place Fold Zone to focus fold density around the bend"),
                demo_action={"kind": "flex_folds_zone_demo"},
                verify={"kind": "prop_json_contains", "prop": "angelo_flex_folds_v1", "needle": "lesson_elbow", "label": n_("Localized elbow fold zone")},
            ),
            _step(
                "ff_preview",
                n_("Safe Preview Bend & Restore"),
                n_("Test live creases by bending the joint safely, then restore the exact rest pose cleanly."),
                hint=n_("Preview Bend snapshots the pre-test pose so nothing gets stuck bent."),
                highlight_control=_ctrl("garment_studio", "flex_preview_bend"),
                spotlight_hint=n_("Click Bend to preview live joint creases safely"),
                demo_action={"kind": "flex_folds_bend_demo"},
                verify={"kind": "prop_exists", "prop": "angelo_flex_folds_pose_backup", "label": n_("Preview bend pose active")},
            ),
        ),
    },
    {
        "id": "level_blockout_traversal",
        "title": n_("Level Blockout: Stairs & Jump Audit"),
        "subtitle": n_("Block out metric-locked stairs, carve multi-solid rooms, and verify player traversal arcs"),
        "studio_id": "game_dev",
        "card_operator": "angelo.game_dev_card",
        "category": n_("Game Level Design"),
        "estimated_seconds": 60,
        "starter_scene": "BLOCKOUT_ARENA",
        "steps": (
            _step(
                "ld_metrics",
                n_("Set Player Metrics & Scale Dummy"),
                n_("Pick FPS, Third-Person, or Platformer player metrics and drop a scale dummy so every ledge matches real ergonomics."),
                hint=n_("World-aligned triplanar grid shaders keep 1 m ticks crisp at any scale."),
                highlight_control=_ctrl("game_dev", "ld_spawn_dummy"),
                spotlight_hint=n_("Click Scale Dummy to anchor player proportions"),
                demo_action={"kind": "level_blockout_dummy_demo"},
                verify={"kind": "name_prefix", "prefix": "Angelo_LD_ScaleDummy", "label": n_("Player Scale Dummy")},
            ),
            _step(
                "ld_stairs",
                n_("Create Metric-Locked Stairs"),
                n_("Add parametric stairs locked to your step-up height with an automatic smooth Ramp Collision proxy."),
                hint=n_("Keep blockout primitives live until final Bake to Static Mesh."),
                highlight_control=_ctrl("game_dev", "ld_create_shape"),
                spotlight_hint=n_("Click Add Ramp / Stairs for metric-locked stairs"),
                demo_action={"kind": "level_blockout_stairs_demo"},
                verify={"kind": "name_prefix", "prefix": "Angelo_LD_Stairs", "label": n_("Parametric metric stairs")},
            ),
            _step(
                "ld_audit",
                n_("Verify Jump-Arc & Slope Traversal"),
                n_("Run a deterministic traversal check to verify every gap and ramp reports WALKABLE, STEP_UP, or JUMPABLE."),
                hint=n_("Parabolic jump-arc checks run identically in viewport and headless AI audits."),
                highlight_control=_ctrl("game_dev", "ld_check_traversal"),
                spotlight_hint=n_("Click Check Traversal to verify slope and jump reachability"),
                demo_action={"kind": "level_blockout_audit_demo"},
                verify={"kind": "scene_prop_exists", "prop": "angelo_ld_last_traversal", "label": n_("Traversal jump-arc audit")},
            ),
        ),
    },
    {
        "id": "cine_camera_weighted",
        "title": n_("Cine Camera: Rigs & 96 Hz Critic"),
        "subtitle": n_("Compile weighted physical camera moves, apply Cinema Lens Kits, and auto-fix motion faults"),
        "studio_id": "light_mixer",
        "card_operator": "angelo.light_mixer_card",
        "category": n_("Camera & Layout"),
        "estimated_seconds": 60,
        "starter_scene": "CAMERA_STAGE",
        "steps": (
            _step(
                "cam_compile",
                n_("Compile a Weighted Support Shot"),
                n_("Choose a physical camera rig (Shoulder, Steadicam, Dolly, Crane, or FPV) to compile 120 Hz damped inertia and gait."),
                hint=n_("Non-destructive parent rigs let you switch supports or bake cleanly at any time."),
                highlight_control=_ctrl("light_mixer", "cine_compile_shot"),
                spotlight_hint=n_("Click Compile Weighted Shot to build a 120 Hz physical rig"),
                highlight_object="Angelo_LessonCamera",
                demo_action={"kind": "cine_camera_compile_demo"},
                verify={"kind": "prop_exists", "prop": "angelo_cine_rig_v1", "label": n_("Weighted camera rig compiled")},
            ),
            _step(
                "cam_lens",
                n_("Apply a Cinema Lens Kit"),
                n_("Lock true sensor gate width, discrete prime focal snapping, and optical focus breathing."),
                hint=n_("Chains directly into Angelo Camera Look for cross-platform bokeh and vignette."),
                highlight_control=_ctrl("light_mixer", "cine_apply_lens_kit"),
                spotlight_hint=n_("Click Apply Lens Kit to lock prime optics & sensor gate"),
                demo_action={"kind": "cine_camera_lens_demo"},
                verify={"kind": "camera_data_prop", "prop": "angelo_cine_lens_v1", "label": n_("Cinema Lens Kit applied")},
            ),
            _step(
                "cam_audit",
                n_("Audit at 96 Hz & Auto-Fix"),
                n_("Run the 96 Hz kinematic & BVH clearance critic to flag speed kicks, clipping, or soft focus and relax timing automatically."),
                hint=n_("Works on any animated camera or full Storyboard Previs sequence."),
                highlight_control=_ctrl("light_mixer", "cine_audit_camera"),
                spotlight_hint=n_("Click Audit 96 Hz to check camera motion and clearance"),
                demo_action={"kind": "cine_camera_audit_demo"},
                verify={"kind": "camera_data_prop", "prop": "angelo_cine_audit_v1", "label": n_("96 Hz camera audit complete")},
            ),
        ),
    },
    {
        "id": "winter_snow_scene",
        "title": n_("Winter Snow: Glints, Tracks & Halo"),
        "subtitle": n_("Layer optical crystal-glint snow, boot tracks with refill, snow caps, and a 22-degree ice halo"),
        "studio_id": "v30_fluids",
        "card_operator": "angelo.v30_fluids_card",
        "category": n_("Environments & FX"),
        "estimated_seconds": 60,
        "starter_scene": "SNOW_GROUND",
        "steps": (
            _step(
                "snow_setup",
                n_("Build Arctic Sky & Optical Snow"),
                n_("Set up the 22-degree ice halo sky and native two-stream optical snow with view-stable crystal glints."),
                hint=n_("Toggle any of the 12 winter layers independently without rebuilding graphs."),
                highlight_control=_ctrl("v30_fluids", "snow_setup"),
                spotlight_hint=n_("Click Setup Winter Snow to build the optical snow & ice halo"),
                highlight_object="Angelo_LessonGround",
                demo_action={"kind": "snow_env_setup_demo"},
                verify={"kind": "scene_prop_exists", "prop": "angelo_snow_env_v1", "label": n_("Optical winter snow setup")},
            ),
            _step(
                "snow_tracks",
                n_("Stamp Boot Tracks & Wind Refill"),
                n_("Stamp swept footprints with raised compacted rims and angle-of-repose slumping, then advance wind-sheltered refill."),
                hint=n_("Deterministic heightfield tracks render identically in EEVEE Next and Cycles."),
                highlight_control=_ctrl("v30_fluids", "snow_stamp_boot"),
                spotlight_hint=n_("Click Stamp Boot Track to impress footprints with raised rims"),
                demo_action={"kind": "snow_env_tracks_demo"},
                verify={"kind": "snow_tracks_stamped", "label": n_("Boot tracks stamped into snow")},
            ),
            _step(
                "snow_air",
                n_("Enable Zero-Bake Snowfall"),
                n_("Turn on Scene-Time Geometry Nodes snowfall and spindrift for instant playback with zero cache baking."),
                hint=n_("All 12 layers run cross-platform across macOS, Windows, and Linux."),
                highlight_control=_ctrl("v30_fluids", "snow_airborne"),
                spotlight_hint=n_("Click Enable Snowfall for zero-bake falling snow & spindrift"),
                demo_action={"kind": "snow_env_air_demo"},
                verify={"kind": "snow_airborne_enabled", "label": n_("Zero-bake snowfall active")},
            ),
        ),
    },
))

LESSON_BY_ID = read_only.frozen({lesson["id"]: lesson for lesson in BUILTIN_LESSONS})
LESSON_IDS = tuple(lesson["id"] for lesson in BUILTIN_LESSONS)


def list_lessons():
    """Return a lightweight, JSON-safe catalog summary of all built-in interactive lessons."""
    return [
        {
            "id": ls["id"],
            "title": ls["title"],
            "subtitle": ls["subtitle"],
            "studio_id": ls["studio_id"],
            "card_operator": ls["card_operator"],
            "category": ls["category"],
            "estimated_seconds": int(ls["estimated_seconds"]),
            "step_count": len(ls["steps"]),
            "steps": [
                {
                    "id": st["id"],
                    "title": st["title"],
                    "highlight_control": st["highlight_control"],
                }
                for st in ls["steps"]
            ],
        }
        for ls in BUILTIN_LESSONS
    ]


def get_lesson(lesson_id):
    """Look up a built-in lesson by exact id (case-insensitive trimmed), or raise ``KeyError``."""
    key = str(lesson_id or "").strip().lower()
    if key not in LESSON_BY_ID:
        raise KeyError(f"Unknown interactive lesson {lesson_id!r}; available: {', '.join(LESSON_IDS)}")
    return LESSON_BY_ID[key]


def evaluate_predicate(predicate, scene_facts):
    """Pure-Python step verification predicate against a ``scene_facts`` dict.

    ``scene_facts`` keys (all optional):
    - ``objects``: list of ``{"name": str, "props": set/list[str], "prop_values": dict[str, str], "modifiers": list[str], "mesh_attrs": set/list[str], "data_props": set/list[str]}``
    - ``scene_props``: set/dict of scene custom properties
    - ``panel_strand_counts``: dict ``panel_name -> int``
    - ``snow_tracks_stamped``: bool
    - ``snow_airborne_enabled``: bool
    """
    pred = predicate or {"kind": "always"}
    kind = str(pred.get("kind", "always"))
    label = iface_(pred["label"]) if pred.get("label") else ""
    facts = scene_facts or {}
    objs = list(facts.get("objects") or ())
    scene_props = facts.get("scene_props") or {}

    def _done_msg(fallback):
        return iface_("{label} ✓", label=label) if label else fallback

    def _wait_msg(fallback):
        return iface_("Waiting: {label}", label=label) if label else fallback

    if kind == "always":
        return True, _done_msg(iface_("Ready"))
    if kind == "object_exists":
        target = str(pred.get("name", ""))
        found = any(o.get("name") == target for o in objs)
        return found, (_done_msg(iface_("Found {target}", target=target)) if found else _wait_msg(iface_("Waiting for {target}", target=target)))
    if kind == "prop_exists":
        prop = str(pred.get("prop", ""))
        min_count = int(pred.get("min_count", 1))
        count = sum(1 for o in objs if prop in (o.get("props") or ()))
        ok = count >= min_count
        return ok, (_done_msg(iface_("Verified ({count})", count=count)) if ok else _wait_msg(iface_("Waiting for step result")))
    if kind == "prop_json_contains":
        prop = str(pred.get("prop", ""))
        needle = str(pred.get("needle", "")).lower()
        found = any(
            needle in str((o.get("prop_values") or {}).get(prop, "")).lower()
            for o in objs if prop in (o.get("props") or ())
        )
        return found, (_done_msg(iface_("Verified")) if found else _wait_msg(iface_("Waiting for step update")))
    if kind == "mesh_attr_exists":
        attr = str(pred.get("attr", ""))
        found = any(attr in (o.get("mesh_attrs") or ()) for o in objs)
        return found, (_done_msg(iface_("Verified")) if found else _wait_msg(iface_("Waiting for attribute")))
    if kind == "camera_data_prop":
        prop = str(pred.get("prop", ""))
        found = any(prop in (o.get("data_props") or ()) for o in objs)
        return found, (_done_msg(iface_("Verified")) if found else _wait_msg(iface_("Waiting for camera update")))
    if kind == "scene_prop_exists":
        prop = str(pred.get("prop", ""))
        found = prop in scene_props
        return found, (_done_msg(iface_("Verified")) if found else _wait_msg(iface_("Waiting for scene setup")))
    if kind == "snow_tracks_stamped":
        found = bool(facts.get("snow_tracks_stamped", False))
        return found, (_done_msg(iface_("Boot tracks stamped")) if found else _wait_msg(iface_("Stamp boot tracks into the snow")))
    if kind == "snow_airborne_enabled":
        found = bool(facts.get("snow_airborne_enabled", False))
        return found, (_done_msg(iface_("Snowfall active")) if found else _wait_msg(iface_("Enable snowfall & spindrift")))
    if kind == "name_prefix":
        prefix = str(pred.get("prefix", ""))
        min_count = int(pred.get("min_count", 1))
        count = sum(1 for o in objs if str(o.get("name", "")).startswith(prefix))
        ok = count >= min_count
        return ok, (_done_msg(iface_("Verified ({count})", count=count)) if ok else _wait_msg(iface_("Waiting for step object")))
    if kind == "modifier_prefix":
        obj_name = str(pred.get("object", ""))
        prefix = str(pred.get("prefix", ""))
        for o in objs:
            if not obj_name or o.get("name") == obj_name:
                if any(str(m).startswith(prefix) for m in (o.get("modifiers") or ())):
                    return True, _done_msg(iface_("Modifier active"))
        return False, _wait_msg(iface_("Waiting for modifier"))
    if kind == "panel_has_strands":
        min_strands = int(pred.get("min_strands", 1))
        counts = facts.get("panel_strand_counts") or {}
        total = sum(int(v) for v in counts.values())
        ok = total >= min_strands
        return ok, (
            iface_("{total} painted strands ✓", total=total)
            if ok
            else iface_("Paint at least {count} strands", count=min_strands)
        )
    return False, iface_("Unknown predicate {kind}", kind=kind)


class LessonSession:
    """Deterministic pure-Python state machine for a single interactive guided lesson."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.state = "IDLE"
        self.lesson_id = ""
        self.step_index = 0
        self.demo_progress = 0.0
        self.demo_applied_steps = set()
        self.demo_succeeded_steps = set()
        self.completed_steps = set()
        self.takeover_reason = ""
        self.verify_detail = ""
        self.last_error = ""
        self.checkpoints = {}  # step_index -> reversible scene snapshot managed by runtime runner

    @property
    def active(self):
        return self.state not in ("IDLE", "COMPLETED") and bool(self.lesson_id)

    def current_lesson(self):
        return LESSON_BY_ID.get(self.lesson_id) if self.lesson_id else None

    def current_step(self):
        ls = self.current_lesson()
        if ls is None or not (0 <= self.step_index < len(ls["steps"])):
            return None
        return ls["steps"][self.step_index]

    def step_count(self):
        ls = self.current_lesson()
        return len(ls["steps"]) if ls is not None else 0

    def start(self, lesson_id, *, auto_watch=True):
        ls = get_lesson(lesson_id)
        self.reset()
        self.lesson_id = ls["id"]
        self.step_index = 0
        self.state = "WATCHING" if auto_watch else "TAKEOVER"
        self.demo_progress = 0.0
        return self.snapshot()

    def toggle_watch(self):
        if not self.active:
            return self.snapshot()
        if self.state == "WATCHING":
            self.state = "TAKEOVER"
            self.takeover_reason = "paused"
        else:
            self.state = "WATCHING"
            self.takeover_reason = ""
            self.last_error = ""
            if self.demo_progress >= 1.0 or self.state == "FAILED":
                self.demo_progress = 0.0
            self.demo_applied_steps.discard(self.step_index)
            self.demo_succeeded_steps.discard(self.step_index)
        return self.snapshot()

    def notify_user_takeover(self, reason="viewport_input"):
        """Immediately pause Watch playback and hand full control to the user."""
        if self.state == "WATCHING":
            self.state = "TAKEOVER"
            self.takeover_reason = str(reason or "viewport_input")
            return True
        return False

    def advance_demo_progress(self, dt, *, duration_s=3.2, require_apply_ack=False):
        """Advance Watch animation timer; returns ``should_apply_demo: bool`` when crossing the apply threshold."""
        if self.state != "WATCHING" or not self.active:
            return False
        step_dt = max(0.0, float(dt))
        self.demo_progress = min(1.0, self.demo_progress + step_dt / max(0.25, float(duration_s)))
        should_apply = self.demo_progress >= 0.55 and self.step_index not in self.demo_applied_steps
        if should_apply:
            self.demo_applied_steps.add(self.step_index)
        if self.demo_progress >= 1.0:
            if not require_apply_ack or self.step_index in self.demo_succeeded_steps:
                self.completed_steps.add(self.step_index)
                self.state = "STEP_DONE"
            else:
                self.state = "TAKEOVER"
        return should_apply

    def mark_demo_applied(self, step_index=None, *, succeeded=True):
        idx = self.step_index if step_index is None else int(step_index)
        self.demo_applied_steps.add(idx)
        if succeeded:
            self.demo_succeeded_steps.add(idx)
            self.last_error = ""

    def mark_demo_failed(self, error_msg):
        """Transition into FAILED without awarding step completion when a demo action fails."""
        self.state = "FAILED"
        self.last_error = str(error_msg or "Step action failed")
        self.verify_detail = self.last_error[:80]
        self.demo_succeeded_steps.discard(self.step_index)
        self.completed_steps.discard(self.step_index)

    def check_step_complete(self, scene_facts, *, complete_watch=False):
        step = self.current_step()
        if step is None:
            return False, ""
        ok, detail = evaluate_predicate(step.get("verify"), scene_facts)
        self.verify_detail = detail
        if ok and self.state in ("TAKEOVER", "WATCHING", "FAILED"):
            self.completed_steps.add(self.step_index)
            self.last_error = ""
            if self.state in ("TAKEOVER", "FAILED") or complete_watch:
                self.state = "STEP_DONE"
                self.demo_progress = 1.0
        return ok, detail

    def next_step(self, *, auto_watch=True):
        if not self.active:
            return self.snapshot()
        total = self.step_count()
        self.completed_steps.add(self.step_index)
        if self.step_index + 1 >= total:
            self.state = "COMPLETED"
            self.demo_progress = 1.0
            return self.snapshot()
        self.step_index += 1
        self.demo_progress = 0.0
        self.takeover_reason = ""
        self.verify_detail = ""
        self.last_error = ""
        self.state = "WATCHING" if auto_watch else "TAKEOVER"
        return self.snapshot()

    def prev_step(self, *, auto_watch=False):
        """Rewind to the previous step; drops forward demo-applied flags so ``< Back`` replays cleanly."""
        if not self.active:
            return self.snapshot()
        if self.step_index > 0:
            self.demo_applied_steps = {i for i in self.demo_applied_steps if i < self.step_index - 1}
            self.demo_succeeded_steps = {i for i in self.demo_succeeded_steps if i < self.step_index - 1}
            self.completed_steps = {i for i in self.completed_steps if i < self.step_index - 1}
            self.step_index -= 1
        else:
            self.demo_applied_steps.discard(0)
            self.demo_succeeded_steps.discard(0)
            self.completed_steps.discard(0)
        self.demo_progress = 0.0
        self.takeover_reason = ""
        self.verify_detail = ""
        self.last_error = ""
        self.state = "WATCHING" if auto_watch else "TAKEOVER"
        return self.snapshot()

    def exit(self):
        self.reset()
        return self.snapshot()

    def snapshot(self):
        ls = self.current_lesson()
        st = self.current_step()
        return {
            "active": self.active,
            "state": self.state,
            "lesson_id": self.lesson_id,
            "lesson_title": ls["title"] if ls is not None else "",
            "studio_id": ls["studio_id"] if ls is not None else "",
            "card_operator": ls["card_operator"] if ls is not None else "",
            "step_index": self.step_index,
            "step_number": (self.step_index + 1) if st is not None else 0,
            "step_count": self.step_count(),
            "step_id": st["id"] if st is not None else "",
            "step_title": st["title"] if st is not None else "",
            "body": st["body"] if st is not None else "",
            "hint": st["hint"] if st is not None else "",
            "watch_prompt": st["watch_prompt"] if st is not None else WATCH_PROMPT,
            "highlight_control": st["highlight_control"] if st is not None else "",
            "spotlight_hint": st["spotlight_hint"] if st is not None else "",
            "highlight_object": st["highlight_object"] if st is not None else "",
            "demo_progress": round(float(self.demo_progress), 3),
            "demo_applied": self.step_index in self.demo_applied_steps,
            "step_done": self.step_index in self.completed_steps,
            "can_prev": self.active and self.step_index > 0,
            "can_next": self.active and self.state != "COMPLETED",
            "takeover_reason": self.takeover_reason,
            "verify_detail": self.verify_detail,
            "last_error": self.last_error,
            "step_titles": [s["title"] for s in ls["steps"]] if ls is not None else [],
        }

    def copy_state(self):
        return copy.deepcopy(self.snapshot())
