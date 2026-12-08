# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The add-on modules that declare typed wrapped operations (``WRAPPED_OPS``), which ``wrapped_ops`` registers, and
the kinds among them the agent may call (``AGENT_KINDS``).

A lane adds its module's name here with its declarations. A host test (``test_native_wrapped_ops.py``) fails when a
module declares ``WRAPPED_OPS`` and is not listed, so no declaration ships unchecked. Listing them, rather than
reading every add-on file at startup, keeps registration's cost to the declaring modules.
"""

MODULES = (
    "scatter_ops",   # Scatter (scatter_ui).
    "look_ops",   # Camera Look (look_ui).
    "autofocus_ops",   # Camera autofocus (look_autofocus).
    "shape_cut_ops",   # Shape Cut (shape_cut_tool).
    "uv_layout_ops",   # UV Layout (uv_layout_ui).
    "rigging_wrapped_ops",   # Rigging (rigging_ops, ik_controls).
    "detail_ops",   # Detail Kit (detail_ui).
    "detail_pieces_ops",   # Detail Kit fasteners, grilles and cloth (detail_pieces_ui).
    "bevel_edit_ops",   # Edit Bevels (bevel_edit_tool).
    "detail_insert_ops",   # Insert Detail (detail_insert_tool).
    "face_rig_wrapped_ops",   # Face Expressions (face_rig_ui).
    "light_sky_ops",   # Sky and Sun (sky_ui), Light Rig, Place Light and the Lights card (light_ui).
    "decal_ops",   # Decals (decal_tool).
    "helpers_ops",   # Quick Helpers (helpers_ui).
    "pixel_art_ops",   # Pixel Art (pixel_art_ui).
)

# The registered kinds the agent may call, as program operations inside angelo_scene_program (wrapped_op_kinds). A
# lane lists its kind here only when its Blender suite has run it through the runner (stage, run, checks, commit, one
# Undo) on real scenes: doc/angelo/wrapped_ops.rst, "How a lane enables its operation". Until then the declaration
# registers and is checked, and the agent reaches the operator only through a reviewed script.
AGENT_KINDS = (
    "body_pose",   # Pose Body: a pose on any humanoid rig, by role (rigging_wrapped_ops; test_blender_wrapped_ops).
    "root_motion_extract",   # Root motion: in place or onto the root bone (the same).
    "rig_retarget",   # Retarget: one armature's animation onto another, by role (the same).
)

# The add-on modules whose ``register`` registers the operators of AGENT_KINDS: ``wrapped_op_seal.ensure_sealed``
# registers them where no deferred stage did (a worker Blender), so a worker seals the same operators a window does
# (AUD-PB-01). A host test (``test_native_wrapped_ops.py``) fails when an AGENT_KINDS operator is defined elsewhere.
OPERATOR_MODULES = (
    "rigging_ops",   # angelo.pose_body, angelo.extract_root_motion, angelo.retarget_animation.
)
