# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure JSON schema, safe operator allowlist, and clean-room Workflow Migrator Coach guide (no bpy, no numpy)."""

import json
import re

from .ui_shell.projections import V400_MIGRATOR_ENTRIES, project_safe_angelo_operators
from .ui_text import n_

_OP_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}\.[a-z][a-z0-9_]{0,63}$")

# Strict closed allowlist of verified non-destructive Blender modeling, UV, viewport, and pose operators.
# ZERO delete, unlink, export, save, import, bake, driver, script, or window-manager operators.
SAFE_BLENDER_OPERATORS = frozenset({
    "object.shade_smooth", "object.shade_flat", "object.shade_auto_smooth",
    "object.origin_set", "object.transform_apply", "object.select_all",
    "object.mode_set", "object.join",
    "mesh.subdivide", "mesh.bevel", "mesh.normals_make_consistent",
    "mesh.remove_doubles", "mesh.select_all", "mesh.extrude_region_move",
    "mesh.inset", "mesh.bridge_edge_loops", "mesh.fill",
    "mesh.quads_convert_to_tris", "mesh.tris_convert_to_quads",
    "mesh.vertices_smooth", "mesh.mark_seam", "mesh.mark_sharp",
    "uv.smart_project", "uv.unwrap", "uv.cube_project",
    "uv.pack_islands", "uv.average_islands_scale",
    "view3d.localview", "view3d.view_selected", "view3d.view_all",
    "view3d.snap_cursor_to_selected", "view3d.snap_selected_to_cursor",
    "view3d.view_camera", "view3d.view_axis",
    "anim.keyframe_insert_menu",
    "pose.rot_clear", "pose.loc_clear", "pose.scale_clear", "pose.transforms_clear",
    "curve.subdivide", "curve.switch_direction",
})

# Explicit closed allowlist of safe scene-editing / card-opening Angelo operators (never grants, accounts, or scripts).
SAFE_ANGELO_OPERATORS = frozenset({
    "angelo.char_precision_card", "angelo.char_conform_card", "angelo.rig_transfer_card", "angelo.garment_studio_card", "angelo.volume_array_card",
    "angelo.takes_card", "angelo.light_mixer_card", "angelo.animator_pack_card",
    "angelo.cloth_refit_card", "angelo.stylized_hair_card", "angelo.shape_key_card",
    "angelo.hand_grab_card", "angelo.anime_card", "angelo.detail_card",
    "angelo.jewelry_studio_card", "angelo.jewelry_mm_scene", "angelo.jewelry_ring_build",
    "angelo.jewelry_gem_build", "angelo.jewelry_preflight",
    "angelo.retopo_surface_draw", "angelo.mesh_set_flow", "angelo.mesh_smart_extrude",
    "angelo.pose_rbf_capture", "angelo.ref_board_audit",
    "angelo.char_conform_pin_modal", "angelo.char_conform_run", "angelo.char_conform_restore",
    "angelo.rig_transfer_joints_modal", "angelo.rig_transfer_run", "angelo.rig_transfer_refit", "angelo.rig_transfer_restore", "angelo.rig_transfer_build_studio_donor",
    "angelo.garment_draw_panel", "angelo.garment_sketch_folds", "angelo.garment_pattern_create",
    "angelo.garment_sew_drape", "angelo.garment_quad_finalize", "angelo.garment_trim_shade",
    "angelo.garment_stylized_folds", "angelo.garment_import_pattern", "angelo.garment_extract_patterns",
    "angelo.garment_pattern_edit", "angelo.garment_auto_arrange", "angelo.garment_measure_ease",
    "angelo.garment_diagnose", "angelo.garment_live_drape", "angelo.garment_flat_retopo",
    "angelo.garment_export_pattern", "angelo.garment_procedural_shell",
    "angelo.deformable_simulate", "angelo.deformable_reset", "angelo.wrinkle_tension_maps",
    "angelo.volume_sdf_build", "angelo.parametric_array_build", "angelo.uv_real_world_scale",
    "angelo.snap_25d", "angelo.take_manage",
    "angelo.light_mixer_setup", "angelo.light_mixer_push", "angelo.light_gobo_apply",
    "angelo.anim_space_switch", "angelo.anim_leg_antipop", "angelo.anim_bone_mask", "angelo.anim_ghost_overlay",
    "angelo.anim_slider_scrub", "angelo.anim_slider_apply", "angelo.anim_sliders_toggle",
    "angelo.anim_temp_pivot_create", "angelo.anim_temp_pivot_bake", "angelo.anim_xform",
    "angelo.anim_global_offset", "angelo.anim_repath_extract", "angelo.anim_repath_apply",
    "angelo.anim_apply_ease_preset", "angelo.anim_even_speed", "angelo.anim_face_travel",
    "angelo.anim_mirror_animation", "angelo.anim_selection_set",
    "angelo.tactile_hand_feel", "angelo.tactile_hand_feel_apply", "angelo.puppet_pose_modal",
    "angelo.pose_tween_slider", "angelo.puppet_pose_plant_feet", "angelo.puppet_pose_fit_ground",
    "angelo.puppet_pose_mirror", "angelo.puppet_pose_tween",
    "angelo.set_down", "angelo.place_origin", "angelo.line_up", "angelo.distribute",
    "angelo.mirror_across", "angelo.tidy_mesh", "angelo.toggle_proportional_edit",
}) | project_safe_angelo_operators()

DENIED_OPERATORS = frozenset({
    "object.delete",
})

MAX_SHELVES = 12
MAX_ITEMS_PER_SHELF = 24
MAX_PIE_SLOTS = 8


def is_safe_shelf_operator(op_idname):
    """Return True strictly when ``op_idname`` is a well-formed, safe non-grant scene/card operator."""
    if not isinstance(op_idname, str):
        return False
    op = op_idname.strip()
    if not _OP_ID_RE.match(op) or op in DENIED_OPERATORS:
        return False
    return op in SAFE_ANGELO_OPERATORS or op in SAFE_BLENDER_OPERATORS


def default_shelves_config():
    """Curated starter custom shelves and 8-slot radial pie menu."""
    return {
        "version": 1,
        "active_shelf": n_("Modeling Essentials"),
        "shelves": {
            n_("Modeling Essentials"): [
                {"label": n_("Manual Retopo"), "operator": "angelo.retopo_surface_draw"},
                {"label": n_("Set Flow"), "operator": "angelo.mesh_set_flow"},
                {"label": n_("Smart Extrude"), "operator": "angelo.mesh_smart_extrude"},
                {"label": n_("Volume SDF"), "operator": "angelo.volume_sdf_build"},
                {"label": n_("Parametric Array"), "operator": "angelo.parametric_array_build"},
                {"label": n_("Metric UV (1 m)"), "operator": "angelo.uv_real_world_scale"},
            ],
            n_("Character & Garment"): [
                {"label": n_("Garment Studio"), "operator": "angelo.garment_studio_card"},
                {"label": n_("Clothing Refit"), "operator": "angelo.cloth_refit_card"},
                {"label": n_("Character Precision"), "operator": "angelo.char_precision_card"},
                {"label": n_("Stylized Hair"), "operator": "angelo.stylized_hair_card"},
                {"label": n_("Animator Pack"), "operator": "angelo.animator_pack_card"},
                {"label": n_("5-View Audit"), "operator": "angelo.ref_board_audit"},
            ],
            n_("Lookdev & Render"): [
                {"label": n_("Takes & Overrides"), "operator": "angelo.takes_card"},
                {"label": n_("Light Mixer & Gobos"), "operator": "angelo.light_mixer_card"},
                {"label": n_("Setup Light Groups"), "operator": "angelo.light_mixer_setup"},
                {"label": n_("Push Light Mixer"), "operator": "angelo.light_mixer_push"},
                {"label": n_("Apply Gobo / IES"), "operator": "angelo.light_gobo_apply"},
                {"label": n_("Anime & Stylized"), "operator": "angelo.anime_card"},
            ],
        },
        "pie": [
            {"label": n_("Character Precision"), "operator": "angelo.char_precision_card"},
            {"label": n_("Garment Studio"), "operator": "angelo.garment_studio_card"},
            {"label": n_("Volume & Array"), "operator": "angelo.volume_array_card"},
            {"label": n_("Takes & Overrides"), "operator": "angelo.takes_card"},
            {"label": n_("Light Mixer"), "operator": "angelo.light_mixer_card"},
            {"label": n_("Animator Pack"), "operator": "angelo.animator_pack_card"},
            {"label": n_("Set Flow"), "operator": "angelo.mesh_set_flow"},
            {"label": n_("Metric UV"), "operator": "angelo.uv_real_world_scale"},
        ],
    }


def _clean_item(raw):
    if not isinstance(raw, dict):
        return None
    op = str(raw.get("operator") or "").strip()
    if not is_safe_shelf_operator(op):
        return None
    label = " ".join(str(raw.get("label") or op.split(".", 1)[-1].replace("_", " ").title()).split())[:48]
    if not label:
        return None
    return {"label": label, "operator": op}


def normalize_shelves_config(raw):
    """Validate and sanitize a loaded JSON config, stripping any unsafe or malformed entries."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return default_shelves_config()
    if not isinstance(raw, dict):
        return default_shelves_config()

    raw_shelves = raw.get("shelves")
    shelves = {}
    if isinstance(raw_shelves, dict):
        for sname, items in list(raw_shelves.items())[:MAX_SHELVES]:
            clean_name = " ".join(str(sname or "").split())[:48]
            if not clean_name or not isinstance(items, list):
                continue
            cleaned = [ci for ci in (_clean_item(it) for it in items) if ci is not None][:MAX_ITEMS_PER_SHELF]
            shelves[clean_name] = cleaned

    if not shelves:
        return default_shelves_config()

    active = raw.get("active_shelf")
    if active not in shelves:
        active = next(iter(shelves))

    raw_pie = raw.get("pie")
    pie = []
    if isinstance(raw_pie, list):
        pie = [ci for ci in (_clean_item(it) for it in raw_pie) if ci is not None][:MAX_PIE_SLOTS]
    if not pie:
        pie = default_shelves_config()["pie"]

    return {"version": 1, "active_shelf": active, "shelves": shelves, "pie": pie}


def serialize_shelves_config(cfg):
    return json.dumps(normalize_shelves_config(cfg), indent=2, sort_keys=True)


def add_shelf_item(cfg, shelf_name, label, operator):
    """Append an allowlisted item to ``shelf_name`` (creating the shelf if needed)."""
    if not is_safe_shelf_operator(operator):
        raise ValueError(f"Operator {operator!r} is not allowed on a custom shelf")
    norm = normalize_shelves_config(cfg)
    sname = " ".join(str(shelf_name or "").split())[:48]
    if not sname:
        raise ValueError("Shelf name must be non-empty")
    if sname not in norm["shelves"]:
        if len(norm["shelves"]) >= MAX_SHELVES:
            raise ValueError(f"Maximum of {MAX_SHELVES} custom shelves reached")
        norm["shelves"][sname] = []
    items = norm["shelves"][sname]
    if len(items) >= MAX_ITEMS_PER_SHELF:
        raise ValueError(f"Shelf {sname!r} already has {MAX_ITEMS_PER_SHELF} items")
    clean_lbl = " ".join(str(label or "").split())[:48] or operator
    items.append({"label": clean_lbl, "operator": operator})
    norm["active_shelf"] = sname
    return norm


def remove_shelf_item(cfg, shelf_name, index):
    norm = normalize_shelves_config(cfg)
    items = norm["shelves"].get(shelf_name)
    if items is None or not (0 <= int(index) < len(items)):
        raise IndexError("Shelf item index out of range")
    del items[int(index)]
    return norm


def reorder_shelf_item(cfg, shelf_id, index, delta):
    """Move a shelf item up (``delta < 0``) or down (``delta > 0``) within ``shelf_id``."""
    norm = normalize_shelves_config(cfg)
    items = norm["shelves"].get(shelf_id)
    if items is None or not (0 <= int(index) < len(items)):
        raise IndexError("Shelf item index out of range")
    idx = int(index)
    target = max(0, min(len(items) - 1, idx + int(delta)))
    if target != idx:
        item = items.pop(idx)
        items.insert(target, item)
    return norm


def create_shelf(cfg, name):
    """Create a new empty custom shelf and make it active."""
    norm = normalize_shelves_config(cfg)
    sname = " ".join(str(name or "").split())[:48]
    if not sname:
        raise ValueError("Shelf name must be non-empty")
    if sname in norm["shelves"]:
        raise ValueError(f"Shelf {sname!r} already exists")
    if len(norm["shelves"]) >= MAX_SHELVES:
        raise ValueError(f"Maximum of {MAX_SHELVES} custom shelves reached")
    norm["shelves"][sname] = []
    norm["active_shelf"] = sname
    return norm


def rename_shelf(cfg, old_name, new_name):
    """Rename an existing custom shelf while preserving shelf order and items."""
    norm = normalize_shelves_config(cfg)
    if old_name not in norm["shelves"]:
        raise KeyError(f"Unknown shelf: {old_name!r}")
    sname = " ".join(str(new_name or "").split())[:48]
    if not sname:
        raise ValueError("Shelf name must be non-empty")
    if sname != old_name and sname in norm["shelves"]:
        raise ValueError(f"Shelf {sname!r} already exists")
    rebuilt = {}
    for k, v in norm["shelves"].items():
        rebuilt[sname if k == old_name else k] = v
    norm["shelves"] = rebuilt
    if norm["active_shelf"] == old_name:
        norm["active_shelf"] = sname
    return norm


def delete_shelf(cfg, name):
    """Delete a custom shelf (at least one shelf must remain)."""
    norm = normalize_shelves_config(cfg)
    if name not in norm["shelves"]:
        raise KeyError(f"Unknown shelf: {name!r}")
    if len(norm["shelves"]) <= 1:
        raise ValueError("Cannot delete the last remaining custom shelf")
    del norm["shelves"][name]
    if norm["active_shelf"] == name:
        norm["active_shelf"] = next(iter(norm["shelves"]))
    return norm


def set_pie_slot(cfg, slot_index, label, operator):
    if not is_safe_shelf_operator(operator):
        raise ValueError(f"Operator {operator!r} is not allowed in the custom pie menu")
    norm = normalize_shelves_config(cfg)
    idx = int(slot_index)
    if not (0 <= idx < MAX_PIE_SLOTS):
        raise IndexError(f"Pie slot index must be in 0..{MAX_PIE_SLOTS - 1}")
    entry = {"label": " ".join(str(label or "").split())[:48] or operator, "operator": operator}
    while len(norm["pie"]) <= idx:
        norm["pie"].append(entry)
    norm["pie"][idx] = entry
    return norm


# Clean-room Workflow Migrator Coach dictionary (generic 3D concepts -> Angelo UI & Blender 5.3 shortcuts).
WORKFLOW_CATEGORIES = (
    "ALL",
    "BOX_SUBD_MODELING",
    "CAD_ARCHITECTURAL",
    "CHARACTER_RIGGING",
    "LOOKDEV_RENDER",
    "ANIMATION_LAYOUT",
)

WORKFLOW_MIGRATOR_ENTRIES = (
    {"category": "BOX_SUBD_MODELING", "concept": n_("Freeze / Reset Transforms"),
     "keywords": ("freeze", "freeze transformations", "reset xform", "apply transforms", "zero transform", "maya", "3ds max"),
     "angelo_path": n_("Object > Apply > All Transforms (or + > Model > Quick Helpers)"),
     "shortcut": n_("Ctrl+A"), "operator": "object.transform_apply"},
    {"category": "BOX_SUBD_MODELING", "concept": n_("Edit Pivot / Anchor Point"),
     "keywords": ("pivot", "origin", "anchor", "center pivot"),
     "angelo_path": n_("+ > Model > Quick Helpers > Place Origin"),
     "shortcut": n_("Ctrl+. (Affect Only Origins)"), "operator": "angelo.place_origin"},
    {"category": "BOX_SUBD_MODELING", "concept": n_("Edge Bevel & Chamfer"),
     "keywords": ("bevel", "chamfer", "fillet", "round edge", "crease"),
     "angelo_path": n_("Edit Mode > Edge > Bevel Edges"),
     "shortcut": n_("Ctrl+B (Scroll adjusts segments)"), "operator": "mesh.bevel"},
    {"category": "BOX_SUBD_MODELING", "concept": n_("Symmetry & Axis Mirror"),
     "keywords": ("mirror", "symmetry", "flip", "reflect", "mirror across"),
     "angelo_path": n_("+ > Model > Quick Helpers > Mirror Across"),
     "shortcut": n_("F3 > Mirror Across"), "operator": "angelo.mirror_across"},
    {"category": "BOX_SUBD_MODELING", "concept": n_("Surface-Snapped Quad Retopology"),
     "keywords": ("retopo", "retopology", "quad", "quad draw", "make live", "surface draw", "shrinkwrap", "maya"),
     "angelo_path": n_("+ > Model > Character Precision > Manual Retopo"),
     "shortcut": n_("F3 > Manual Surface Retopo"), "operator": "angelo.retopo_surface_draw"},
    {"category": "BOX_SUBD_MODELING", "concept": n_("Fit Edge Loop to Curvature (Set Flow)"),
     "keywords": ("set flow", "edge flow", "loop curvature", "smooth loop"),
     "angelo_path": n_("+ > Model > Character Precision > Set Flow"),
     "shortcut": n_("F3 > Set Loop Flow"), "operator": "angelo.mesh_set_flow"},
    {"category": "BOX_SUBD_MODELING", "concept": n_("Manifold Push-Pull Extrude"),
     "keywords": ("smart extrude", "push pull", "boolean extrude", "extrude", "extrude weld"),
     "angelo_path": n_("+ > Model > Character Precision > Smart Extrude"),
     "shortcut": n_("Alt+E / F3 > Smart Extrude"), "operator": "angelo.mesh_smart_extrude"},
    {"category": "BOX_SUBD_MODELING", "concept": n_("Soft Selection / Proportional Falloff"),
     "keywords": ("soft selection", "proportional", "falloff"),
     "angelo_path": n_("3D Viewport Header > Proportional Editing"),
     "shortcut": n_("O (Scroll wheel adjusts radius)"), "operator": "angelo.toggle_proportional_edit"},
    {"category": "BOX_SUBD_MODELING", "concept": n_("Isolate Selected Object"),
     "keywords": ("isolate", "solo object", "local view"),
     "angelo_path": n_("View > Local View > Toggle Local View"),
     "shortcut": n_("/ (Numpad Slash)"), "operator": "view3d.localview"},
    {"category": "CAD_ARCHITECTURAL", "concept": n_("Volume SDF CSG + Smooth / Dilate"),
     "keywords": ("sdf", "volume", "voxel", "dynamesh", "remesh", "zbrush", "csg", "boolean", "smooth boolean", "dilate", "cinema 4d"),
     "angelo_path": n_("+ > Model > Volume, Array & Metric UV > Run Volume SDF"),
     "shortcut": n_("F3 > Volume Builder SDF"), "operator": "angelo.volume_sdf_build"},
    {"category": "CAD_ARCHITECTURAL", "concept": n_("Grid / Radial / Spline / Phyllotaxis Array"),
     "keywords": ("array", "radial", "spline", "spiral", "cloner", "instance pattern"),
     "angelo_path": n_("+ > Model > Volume, Array & Metric UV > Build Parametric Array"),
     "shortcut": n_("F3 > Parametric Array"), "operator": "angelo.parametric_array_build"},
    {"category": "CAD_ARCHITECTURAL", "concept": n_("Real-World Map Size UV (1:1 Metric)"),
     "keywords": ("real-world", "metric uv", "texel", "uv scale", "tile size"),
     "angelo_path": n_("+ > Model > Volume, Array & Metric UV > Real-World UV"),
     "shortcut": n_("F3 > Real-World Map Size UV"), "operator": "angelo.uv_real_world_scale"},
    {"category": "CAD_ARCHITECTURAL", "concept": n_("Plane-Locked 2.5D Surface Snap"),
     "keywords": ("2.5d", "snap", "plan snap", "lock axis", "align plane"),
     "angelo_path": n_("+ > Model > Volume, Array & Metric UV > Snap 2.5D"),
     "shortcut": n_("F3 > 2.5D Surface Snap"), "operator": "angelo.snap_25d"},
    {"category": "CHARACTER_RIGGING", "concept": n_("Tailored 2D-to-3D Pattern Cloth Drafting"),
     "keywords": ("garment", "pattern", "sew", "sewing", "drape", "cloth", "pleat", "skirt", "blazer", "marvelous"),
     "angelo_path": n_("+ > Model > Garment Studio"),
     "shortcut": n_("F3 > Garment Studio"), "operator": "angelo.garment_studio_card"},
    {"category": "CHARACTER_RIGGING", "concept": n_("Transfer Donor Rig, Skin Weights & Correctives"),
     "keywords": ("rig", "transfer rig", "skinning", "weights", "weight transfer", "cor", "helper bones", "corrective", "studio donor", "retarget rig"),
     "angelo_path": n_("+ > Rig > Transfer Rig & Skinning"),
     "shortcut": n_("F3 > Transfer Rig & Skinning"), "operator": "angelo.rig_transfer_card"},
    {"category": "CHARACTER_RIGGING", "concept": n_("Interactive Joint Pivot Adjustment & Refit"),
     "keywords": ("rig", "joint", "joint pivot", "adjust joints", "refit", "fingers", "skeleton pivot"),
     "angelo_path": n_("+ > Rig > Transfer Rig & Skinning > Adjust Joints"),
     "shortcut": n_("F3 > Adjust Transfer Joints"), "operator": "angelo.rig_transfer_joints_modal"},
    {"category": "CHARACTER_RIGGING", "concept": n_("Pose-Space RBF Corrective Shape Keys"),
     "keywords": ("rbf", "corrective", "pose space", "joint deform", "blendshape"),
     "angelo_path": n_("+ > Model > Character Precision > Capture Pose Corrective"),
     "shortcut": n_("F3 > Capture Pose-Space RBF"), "operator": "angelo.pose_rbf_capture"},
    {"category": "CHARACTER_RIGGING", "concept": n_("5-View Reference Silhouette Audit"),
     "keywords": ("reference", "silhouette", "orthographic", "turnaround", "audit"),
     "angelo_path": n_("+ > Model > Character Precision > Run 5-View Audit"),
     "shortcut": n_("F3 > 5-View Reference Audit"), "operator": "angelo.ref_board_audit"},
    {"category": "LOOKDEV_RENDER", "concept": n_("Scene Variations & Render Takes"),
     "keywords": ("takes", "render layer", "override", "clay", "batch render"),
     "angelo_path": n_("+ > Render > Takes & Overrides"),
     "shortcut": n_("F3 > Takes & Overrides"), "operator": "angelo.takes_card"},
    {"category": "LOOKDEV_RENDER", "concept": n_("Post-Render Light Mixer & Light Groups"),
     "keywords": ("light mixer", "light group", "exposure", "relight", "solo light"),
     "angelo_path": n_("+ > Render > Light Mixer & Gobos"),
     "shortcut": n_("F3 > Light Mixer & Gobos"), "operator": "angelo.light_mixer_card"},
    {"category": "LOOKDEV_RENDER", "concept": n_("Procedural Gobo & IES Light Projectors"),
     "keywords": ("gobo", "ies", "projector", "blinds", "caustic", "photometric"),
     "angelo_path": n_("+ > Render > Light Mixer & Gobos > Gobo / IES Projector"),
     "shortcut": n_("F3 > Apply Light Gobo / IES"), "operator": "angelo.light_gobo_apply"},
    {"category": "ANIMATION_LAYOUT", "concept": n_("Full-Body Puppet Pose & Tactile Hand Feel"),
     "keywords": ("puppet", "body pose", "full body ik", "hand feel", "tactile", "pose"),
     "angelo_path": n_("+ > Rig > Animator Pack > Puppet Body Pose"),
     "shortcut": n_("F3 > Puppet Body Pose"), "operator": "angelo.puppet_pose_modal"},
    {"category": "ANIMATION_LAYOUT", "concept": n_("Zero-Pop Parent / Space Switching"),
     "keywords": ("space switch", "parent switch", "zero pop", "ik space", "child of"),
     "angelo_path": n_("+ > Rig > Animator Pack > Zero-Pop Space Switch"),
     "shortcut": n_("F3 > Zero-Pop Space Switch"), "operator": "angelo.anim_space_switch"},
    {"category": "ANIMATION_LAYOUT", "concept": n_("Soft IK / Knee Pop & Hyperextension Fix"),
     "keywords": ("knee pop", "soft ik", "leg pop", "hyperextension", "straight leg", "anti-pop", "knee snap"),
     "angelo_path": n_("+ > Rig > Animator Pack > Soften Knee Pop"),
     "shortcut": n_("F3 > Soften Leg Knee Pop"), "operator": "angelo.anim_leg_antipop"},
    {"category": "ANIMATION_LAYOUT", "concept": n_("Action Layer Per-Bone / Body Masks"),
     "keywords": ("bone mask", "animation layer", "upper body", "override layer"),
     "angelo_path": n_("+ > Rig > Animator Pack > Apply Bone Mask"),
     "shortcut": n_("F3 > Apply Action Layer Bone Mask"), "operator": "angelo.anim_bone_mask"},
    {"category": "ANIMATION_LAYOUT", "concept": n_("Editable 3D Motion Trails & Bezier Handles"),
     "keywords": ("motion trail", "motion path", "bezier handle", "arc", "trajectory", "camera space arc", "m/s", "speed badge"),
     "angelo_path": n_("+ > Rig > Animator Pack > 3D Motion Trail, Speed Ghosts & Path Timing"),
     "shortcut": n_("F3 > Edit 3D Motion Trail & Handles"), "operator": "angelo.anim_motion_trail_edit"},
    {"category": "ANIMATION_LAYOUT", "concept": n_("3D Speed Ghosts (Onion Skinning)"),
     "keywords": ("ghost", "speed ghost", "onion skin", "mesh ghost", "silhouette", "faces ghost", "points ghost"),
     "angelo_path": n_("+ > Rig > Animator Pack > 3D Motion Trail, Speed Ghosts & Path Timing"),
     "shortcut": n_("F3 > 3D Mesh Ghosting & Motion Trail"), "operator": "angelo.anim_ghost_overlay"},
    {"category": "ANIMATION_LAYOUT", "concept": n_("30-Preset Path Ease Library"),
     "keywords": ("ease preset", "easing library", "gravity arc", "bounce ease", "elastic ease", "shape lock", "cubic bezier"),
     "angelo_path": n_("+ > Rig > Animator Pack > 3D Motion Trail, Speed Ghosts & Path Timing"),
     "shortcut": n_("F3 > Apply Path Ease Preset"), "operator": "angelo.anim_apply_ease_preset"},
    {"category": "ANIMATION_LAYOUT", "concept": n_("Even Speed Arc-Length Re-Timing"),
     "keywords": ("even speed", "uniform speed", "constant speed", "arc length", "retime"),
     "angelo_path": n_("+ > Rig > Animator Pack > 3D Motion Trail, Speed Ghosts & Path Timing"),
     "shortcut": n_("F3 > Make Motion Even Speed"), "operator": "angelo.anim_even_speed"},
    {"category": "ANIMATION_LAYOUT", "concept": n_("Face Travel Direction (Auto-Orient & Banking)"),
     "keywords": ("face travel", "auto rotate", "orient to path", "follow path", "turn banking", "restore rotation"),
     "angelo_path": n_("+ > Rig > Animator Pack > 3D Motion Trail, Speed Ghosts & Path Timing"),
     "shortcut": n_("F3 > Face Travel Direction"), "operator": "angelo.anim_face_travel"},
    {"category": "ANIMATION_LAYOUT", "concept": n_("Animation Sliders & Overlapping Action Stagger"),
     "keywords": ("slider", "tween", "blend neighbor", "ease", "push pull", "stagger", "wave", "noise", "animbot", "animo"),
     "angelo_path": n_("Graph Editor / Timeline > Sliders (or + > Rig > Animator Pack)"),
     "shortcut": n_("F3 > Scrub Animation Slider"), "operator": "angelo.anim_slider_scrub"},
    {"category": "ANIMATION_LAYOUT", "concept": n_("Temporary Pivot & World-Space Xform"),
     "keywords": ("temp pivot", "temporary pivot", "pivot", "xform", "world space", "copy world", "pin world"),
     "angelo_path": n_("+ > Rig > Animator Pack > Sliders, Pivot, Xform & Repath"),
     "shortcut": n_("F3 > Create Temporary Pivot"), "operator": "angelo.anim_temp_pivot_create"},
    {"category": "ANIMATION_LAYOUT", "concept": n_("Global Offset, Animation Repathing & Mirror Clip"),
     "keywords": ("global offset", "repath", "path bend", "spline repath", "mirror animation", "half cycle"),
     "angelo_path": n_("+ > Rig > Animator Pack > Sliders, Pivot, Xform & Repath"),
     "shortcut": n_("F3 > Extract Repath Curve"), "operator": "angelo.anim_repath_extract"},
    {"category": "ANIMATION_LAYOUT", "concept": n_("Custom Bone Selection Sets"),
     "keywords": ("selection set", "pickify", "rig picker", "bone set", "key set"),
     "angelo_path": n_("+ > Rig > Animator Pack > 2D Rig Picker & Selection Sets"),
     "shortcut": n_("F3 > Manage Bone Selection Sets"), "operator": "angelo.anim_selection_set"},
) + V400_MIGRATOR_ENTRIES


def search_migrator_guide(query="", category="ALL", profile_id=None):
    """Search the clean-room Workflow Migrator Coach entries by category and free-text concept query,
    prioritizing entries relevant to the active Workspace Focus without hiding any entries."""
    from . import workspace_focus

    q = str(query or "").strip().lower()
    cat = str(category or "ALL").upper()
    out = []
    for entry in WORKFLOW_MIGRATOR_ENTRIES:
        if cat != "ALL" and entry["category"] != cat:
            continue
        if not q:
            out.append(entry)
            continue
        hay = " ".join((
            entry["concept"],
            " ".join(entry["keywords"]),
            entry["angelo_path"],
            entry["shortcut"],
            entry["operator"],
        )).lower()
        if all(tok in hay for tok in q.split()):
            out.append(entry)
    pid = profile_id if profile_id is not None else workspace_focus.active_profile_id()
    return workspace_focus.rank_migrator_entries(out, profile_id=pid)


search_migrator_entries = search_migrator_guide
