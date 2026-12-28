# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Intent-grouped launcher organization for + -> Model and + -> Rig (<=8 intents, <=3 clicks, pure Python)."""

from ..ui_text import n_

# At most 8 intent headings per group so artists scan + -> Model and + -> Rig in one glance
# and click any tool directly without an extra nested submenu hop.
MODEL_INTENTS = (
    ("MODEL_CREATE", n_("Create & Blockout")),
    ("MODEL_EDIT", n_("Edit, Retopo & UV")),
    ("MODEL_DETAIL", n_("Detail, Cut & Fracture")),
    ("MODEL_PAINT", n_("Paint & Materials")),
    ("MODEL_CHAR", n_("Character, Garment & Groom")),
    ("MODEL_SCATTER", n_("Scatter & Motion Graphics")),
    ("MODEL_PHYSICS", n_("Physics & Fluids")),
    ("MODEL_ARCH", n_("Architecture, CAD & Fabrication")),
)

RIG_INTENTS = (
    ("RIG_BUILD", n_("Build & Auto-Rig")),
    ("RIG_SKIN", n_("Skin, Weights & Transfer")),
    ("RIG_POSE", n_("Pose & Animate")),
    ("RIG_FACE", n_("Face, Head & Capture")),
    ("RIG_HANDS", n_("Hands & IK Controls")),
    ("RIG_MOTION", n_("AI Motion & Clips")),
    ("RIG_DEFORM", n_("Cloth, Flesh & Shape Keys")),
    ("RIG_EXPORT", n_("Game Rig & Export")),
)

GROUP_INTENTS = {
    "model": MODEL_INTENTS,
    "rig": RIG_INTENTS,
}

ALL_INTENT_IDS = frozenset(
    intent_id for group_items in GROUP_INTENTS.values() for intent_id, _label in group_items
) | frozenset({"RENDER_LOOKDEV", "RENDER_LIGHT", "RENDER_PIPELINE", "INSPECT_CHECK", "INSPECT_GAME", "VIDEO_SHOT", ""})

# Explicit feature -> intent mapping for every shipped + -> Model and + -> Rig feature.
FEATURE_INTENT_MAP = {
    # + -> Model
    "pro_scene": "MODEL_CREATE",
    "volume_array": "MODEL_CREATE",
    "splat_mesh": "MODEL_CREATE",
    "helpers": "MODEL_CREATE",
    "shelves_migrator": "MODEL_CREATE",
    "retopology": "MODEL_EDIT",
    "uv_layout": "MODEL_EDIT",
    "char_precision": "MODEL_EDIT",
    "shape_cut": "MODEL_DETAIL",
    "bevel_edit": "MODEL_DETAIL",
    "insert_detail": "MODEL_DETAIL",
    "detail_kit": "MODEL_DETAIL",
    "decals": "MODEL_DETAIL",
    "fracture_damage": "MODEL_DETAIL",
    "pbr_paint": "MODEL_PAINT",
    "image_to_pbr": "MODEL_PAINT",
    "pixel_art": "MODEL_PAINT",
    "char_studio": "MODEL_CHAR",
    "char_conform": "MODEL_CHAR",
    "garment_studio": "MODEL_CHAR",
    "stylized_hair": "MODEL_CHAR",
    "hair_card_studio": "MODEL_CHAR",
    "ref_sandbox": "MODEL_CHAR",
    "foliage_studio": "MODEL_SCATTER",
    "mograph_fields": "MODEL_SCATTER",
    "v27_physics": "MODEL_PHYSICS",
    "v30_fluids": "MODEL_PHYSICS",
    "arch_cad": "MODEL_ARCH",
    "jewelry_studio": "MODEL_ARCH",
    "collision_hulls": "MODEL_ARCH",
    # + -> Rig
    "rig_auto": "RIG_BUILD",
    "v27_char": "RIG_BUILD",
    "skin_voxel": "RIG_SKIN",
    "rig_transfer": "RIG_SKIN",
    "rig_pose_body": "RIG_POSE",
    "animator_pack": "RIG_POSE",
    "anim_layers": "RIG_POSE",
    "motion_combo": "RIG_POSE",
    "face_expressions": "RIG_FACE",
    "face_controls": "RIG_FACE",
    "face_capture": "RIG_FACE",
    "face_live": "RIG_FACE",
    "face_eye_motion": "RIG_FACE",
    "hands": "RIG_HANDS",
    "hand_grab": "RIG_HANDS",
    "hand_motion_library": "RIG_HANDS",
    "rig_ik_controls": "RIG_HANDS",
    "rig_ik_fk": "RIG_HANDS",
    "rig_twist": "RIG_HANDS",
    "ai_motion": "RIG_MOTION",
    "ai_inbetween": "RIG_MOTION",
    "rig_retarget": "RIG_MOTION",
    "rig_clips": "RIG_MOTION",
    "rig_root_motion": "RIG_MOTION",
    "shape_keys": "RIG_DEFORM",
    "cloth_refit": "RIG_DEFORM",
    "rig_flesh": "RIG_DEFORM",
    "rig_game_rig": "RIG_EXPORT",
}


def intent_label(group_id, intent_id):
    """Return the translatable section heading for ``intent_id`` in ``group_id``."""
    for iid, label in GROUP_INTENTS.get(group_id, ()):
        if iid == intent_id:
            return label
    return n_("More Tools")


def organize_group_page_rows(group_id, rows, *, min_rows_to_group=6, profile_id=None):
    """Group a long ``+ -> Model`` or ``+ -> Rig`` page into <=8 scannable intent sections.

    Every tool row stays directly clickable on the same page (3-click path: ``+ -> Group -> Tool``).
    When an active Workspace Focus profile is set, matching intent sections are prioritized first
    without ever hiding or dropping any row. Non-grouped pages or short pages return ``rows`` untouched.
    """
    intents = GROUP_INTENTS.get(group_id)
    if not intents or len(rows) < min_rows_to_group:
        return rows
    if any(r.get("kind") == "section" for r in rows):
        return rows

    from .. import workspace_focus
    pid = profile_id if profile_id is not None else workspace_focus.active_profile_id()
    ordered_intents = workspace_focus.prioritize_intent_order(group_id, intents, profile_id=pid)

    buckets = {iid: [] for iid, _ in ordered_intents}
    other = []
    for row in rows:
        if row.get("kind") != "row":
            other.append(row)
            continue
        fid = row.get("feature") or row.get("value") or ""
        iid = FEATURE_INTENT_MAP.get(fid)
        if iid in buckets:
            buckets[iid].append(row)
        else:
            other.append(row)

    non_empty = [(iid, lbl, buckets[iid]) for iid, lbl in ordered_intents if buckets[iid]]
    if len(non_empty) <= 1:
        return rows

    organized = []
    for _iid, lbl, items in non_empty:
        organized.append({"kind": "section", "label": lbl})
        organized.extend(items)
    if other:
        organized.append({"kind": "section", "label": n_("More Tools")})
        organized.extend(other)
    return organized
