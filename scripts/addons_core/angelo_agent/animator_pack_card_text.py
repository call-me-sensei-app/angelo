# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Labels, choices, state snapshot, and spatial rig-picker grouping for the Animator Pack card.

Imports NO ``bpy`` and NO ``numpy`` (host-tested in LTR & RTL).
"""

from dataclasses import dataclass

from . import card_keep_clear as keep
from .animator_pack_spec import classify_bone_region
from .ui_text import n_

KIND = "animator_pack"
WIDTH = 430
PICKER_PAGE_SIZE = 9
PICKER_ROWS_PER_PAGE = 5

TITLE = n_("Animator Pack")
NO_RIG_HINT = n_("Select an armature (or animated mesh) for Live Puppet Pose, IK/FK Range Bake, Space Switch, Trails, Ghosts, and 2D Rig Picker.")
CHIP_RIG = n_("Rig: {rig}")
CHIP_BONE = n_("Bone: {bone}")
CHIP_TARGET = n_("Target: {name}")
CHIP_NEED_TARGET = n_("Select target object")
CHIP_NEED_PARENT = n_("Bone has no parent")
CHIP_NEED_CAMERA = n_("Set active camera")
CHIP_OVERLAY_ON = n_("Overlay Active")
CHIP_ARMS_MODE = n_("Arms: {mode}")
CHIP_LEGS_MODE = n_("Legs: {mode}")
FRAME_RANGE_LABEL = n_("Frame Range")
RANGE_AROUND_BTN = n_("±24 Around Current")
RANGE_SCENE_BTN = n_("Scene Range")
RANGE_ACTION_BTN = n_("Action Range")
IK_FK_SECTION = n_("IK / FK Controls & Range Bake")
IK_LIMB_LABEL = n_("Limb Scope")
IK_STEP_LABEL = n_("Bake Frame Step")
ADD_IK_BTN = n_("Add IK Controls")
SHOW_IK_BTN = n_("Show IK Controls")
HIDE_IK_BTN = n_("Hide IK Controls")
SNAP_IK_BTN = n_("Snap → IK")
SNAP_FK_BTN = n_("Snap → FK")
BAKE_IK_BTN = n_("Bake → IK")
BAKE_FK_BTN = n_("Bake → FK")
HIDE_INACTIVE_TOGGLE = n_("Hide Inactive IK Controls")
ANTIPOP_SECTION = n_("Limb Anti-Pop (Soft IK)")
ANTIPOP_THRESHOLD_LABEL = n_("Soft Reach Onset")
ANTIPOP_LEGS_LABEL = n_("Target Limbs")
ANTIPOP_MODE_LABEL = n_("Compensation Mode")
ANTIPOP_MORE_SECTION = n_("More Options")
ANTIPOP_CONTACT_LABEL = n_("Stance Detection")
ANTIPOP_PIN_LABEL = n_("Range Ends")
ANTIPOP_CHECK_BTN = n_("Check Knees")
ANTIPOP_CHECK_ARMS_BTN = n_("Check Arms")
ANTIPOP_CHECK_LIMBS_BTN = n_("Check Limbs")
ANTIPOP_BTN = n_("Soften Knee Pop")
ANTIPOP_BTN_ARMS = n_("Soften Elbow Pop")
ANTIPOP_BTN_LIMBS = n_("Soften Limb Pop")
ANTIPOP_PRESET_SOFT = "94%"
ANTIPOP_PRESET_BALANCED = "95.5%"
ANTIPOP_PRESET_CRISP = "97%"
ANTIPOP_PRESET_SUBTLE = "98.5%"
ANTIPOP_LEG_BOTH = n_("Both")
ANTIPOP_LEG_LEFT = n_("Left")
ANTIPOP_LEG_RIGHT = n_("Right")
ANTIPOP_SCOPE_FMT = n_("{scope}")
ANTIPOP_SCOPE_LEGS = n_("Legs")
ANTIPOP_SCOPE_ARMS = n_("Arms")
ANTIPOP_SCOPE_ALL = n_("All")
ANTIPOP_LIVE_SOFT_ON_BTN = n_("Live Soft-IK: On")
ANTIPOP_LIVE_SOFT_MIX_BTN = n_("Live Soft-IK: Mix")
ANTIPOP_LIVE_SOFT_OFF_BTN = n_("Live Soft-IK: Off")
ANTIPOP_LIVE_SOFT_REMOVE_BTN = n_("Remove Helpers")
ANTIPOP_STRENGTH_LABEL = n_("Live Strength")
ANTIPOP_HUD_ON_BTN = n_("Reach HUD: On")
ANTIPOP_HUD_OFF_BTN = n_("Reach HUD: Off")
CHIP_SOFT_IK = n_("Soft-IK")
CHIP_HUD = n_("Reach HUD")
CHIP_PIVOT = n_("Pivot: {name}")
ANTIPOP_JITTER_LABEL = n_("Micro-Jitter Damping")
ANTIPOP_JITTER_OFF = n_("Off")
ANTIPOP_JITTER_MED = "35%"
ANTIPOP_JITTER_HIGH = "70%"
ANTIPOP_PIN_AUTO = n_("Auto Pin")
ANTIPOP_PIN_LOCK = n_("Pin Ends")
ANTIPOP_PIN_FREE = n_("Free Ends")
ANTIPOP_JUMP_PREV_BTN = n_("Prev Issue")
ANTIPOP_JUMP_WORST_BTN = n_("Worst Frame")
ANTIPOP_JUMP_NEXT_BTN = n_("Next Issue")
SPACE_MASK_SECTION = n_("Space Switch & Action Layer Masks")
SPACE_LABEL = n_("Target Space")
SWITCH_BTN = n_("Zero-Pop Space Switch")
MASK_LABEL = n_("Action Layer Bone Mask")
MASK_LAYER_LABEL = n_("Target Action Layer")
MASK_COLLECTION_LABEL = n_("Bone Collection Filter")
MASK_LAYER_AUTO = n_("Auto (Top Override Layer)")
MASK_COL_ALL = n_("Preset Only (All Collections)")
APPLY_MASK_BTN = n_("Apply Bone Mask")
TRAIL_SECTION = n_("Motion Trail, Ghosts, Timing & Ref Deck")
TRAIL_TAB_TRAIL = n_("Trail")
TRAIL_TAB_GHOSTS = n_("Ghosts")
TRAIL_TAB_TIMING = n_("Timing")
TRAIL_SCOPE_FMT = n_("Applies to {target} · {range}")
GHOST_STEP_LABEL = n_("Ghost Frame Step")
GHOST_MODE_LABEL = n_("Ghost Display Mode")
GHOST_RANGE_TOGGLE = n_("Range Mode (Every N Frames)")
GHOST_SPEED_COLOR_TOGGLE = n_("Color Ghosts by Speed")
TRAIL_SPACE_LABEL = n_("Arc Space")
TRAIL_LIVE_TOGGLE = n_("Live Auto-Refresh Trail")
TRAIL_SPEED_LABELS_TOGGLE = n_("Show Speed Badges (m/s)")
TRAIL_BTN = n_("Show Motion Trail")
EDIT_TRAIL_BTN = n_("Edit Trail & Handles")
GHOST_BTN = n_("Capture Speed Ghosts")
CLEAR_OVERLAY_BTN = n_("Clear Overlay")
PATH_TIMING_LABEL = n_("Path Easing & Even Speed")
EASE_LOCK_SHAPE_TOGGLE = n_("Lock 3D Path Shape")
EASE_PER_SEGMENT_TOGGLE = n_("Per Keyframe Segment")
APPLY_EASE_BTN = n_("Apply Ease")
EVEN_SPEED_BTN = n_("Even Speed")
FACE_TRAVEL_SECTION_LABEL = n_("Face Travel Direction")
FACE_FORWARD_LABEL = n_("Forward Axis")
FACE_BANK_LABEL = n_("Turn Banking")
FACE_FULL_3D_TOGGLE = n_("Full 3D Pitch & Yaw")
FACE_TRAVEL_BTN = n_("Face Travel")
RESTORE_TRAVEL_BTN = n_("Restore Rotation")
PRO_TOOLS_SECTION = n_("Sliders, Pivot, Xform & Repath")
SLIDER_MODE_LABEL = n_("Animation Slider")
SCRUB_SLIDER_BTN = n_("Scrub Slider")
TOGGLE_BAR_BTN = n_("Timeline Bar")
PIVOT_XFORM_LABEL = n_("Temp Pivot & World Xform")
PIVOT_CREATE_BTN = n_("Create Pivot")
PIVOT_BAKE_BTN = n_("Bake Pivot")
XFORM_COPY_BTN = n_("Copy World")
XFORM_PASTE_BTN = n_("Paste World")
XFORM_HOLD_BTN = n_("Pin World")
OFFSET_REPATH_LABEL = n_("Global Offset, Repath & Mirror")
OFFSET_SPACE_LABEL = n_("Offset Space")
OFFSET_APPLY_BTN = n_("Apply Offset")
REPATH_EXTRACT_BTN = n_("Extract Path")
REPATH_APPLY_BTN = n_("Apply Repath")
MIRROR_CLIP_BTN = n_("Mirror Clip")
MIRROR_CYCLE_BTN = n_("Half-Cycle Flip")
PICKER_SECTION = n_("2D Rig Picker & Selection Sets")
SELSETS_LABEL = n_("Custom Selection Sets")
SELSET_SAVE_BTN = n_("Save Selection")
SELSET_AUTO_BTN = n_("Auto Sets")
SELSET_KEY_BTN = n_("Key")
SELSET_RESET_BTN = n_("Reset")
BUILD_PICKER_BTN = n_("Auto-Build 2D Picker")
PICKER_GRP_HEAD_TORSO = n_("Head / Torso")
PICKER_GRP_ARMS = n_("Right Arm / Left Arm")
PICKER_GRP_LEGS = n_("Right Leg / Left Leg")
PICKER_GRP_OTHER = n_("Other Bones")
PUPPET_SECTION = n_("Puppet Pose & Tactile Hand Feel")
LIVE_PUPPET_BTN = n_("Live Puppet Pose")
LIVE_HAND_BTN = n_("Live Hand Feel")
TWEEN_SLIDER_BTN = n_("Tween Slider")
PLANT_FEET_BTN = n_("Plant Feet")
MIRROR_POSE_BTN = n_("Mirror Pose")
PAGE_PREV_BTN = n_("Prev")
PAGE_NEXT_BTN = n_("Next")
PAGE_STATUS = n_("Page {page} / {pages}")
DONE = n_("Done")

IK_LIMB_CHOICES = (
    ("AUTO", n_("Auto (Unconstrained Limbs)")),
    ("ARMS", n_("Arms Only (MMD Friendly)")),
    ("LEGS", n_("Legs Only")),
    ("ALL", n_("All Limbs")),
)

IK_STEP_CHOICES = (
    ("1", n_("Every Frame (1)")),
    ("2", n_("Every 2 Frames")),
    ("4", n_("Every 4 Frames")),
)

ANTIPOP_THRESHOLD_CHOICES = (
    ("0.94", n_("Soft Cushion (94%)")),
    ("0.955", n_("Balanced (95.5%)")),
    ("0.97", n_("Crisp Stand (97%)")),
    ("0.985", n_("Subtle (98.5%)")),
)

ANTIPOP_LEG_CHOICES = (
    ("BOTH", n_("Both Legs")),
    ("LEFT", n_("Left Leg")),
    ("RIGHT", n_("Right Leg")),
)

ANTIPOP_LIMB_SCOPE_CHOICES = (
    ("LEGS", n_("Legs Only")),
    ("ARMS", n_("Arms Only")),
    ("ALL", n_("Legs + Arms")),
)

ANTIPOP_MODE_CHOICES = (
    ("AUTO", n_("Lower Hips (Keep Feet)")),
    ("PELVIS_3D", n_("Shift Hips 3D")),
    ("SOFT_IK_EFFECTOR", n_("Pull Feet (Keep Hips)")),
)

ANTIPOP_CONTACT_CHOICES = (
    ("AUTO", n_("Auto Stance")),
    ("GROUNDED", n_("Grounded Only")),
    ("ALL_FRAMES", n_("All Frames")),
)

SPACE_CHOICES = (
    ("WORLD", n_("World Space")),
    ("ROOT", n_("Root Bone")),
    ("BONE", n_("Parent Bone")),
    ("OBJECT", n_("Object Target")),
    ("CAMERA", n_("Camera Space")),
)
TRAIL_SPACE_CHOICES = (
    ("WORLD", n_("World Arc")),
    ("CAMERA", n_("Camera-Space Arc")),
)
OFFSET_SPACE_CHOICES = (
    ("WORLD", n_("World")),
    ("LOCAL", n_("Local (Sparse)")),
    ("CAMERA", n_("Camera")),
)
SLIDER_CARD_CHOICES = (
    ("TWEEN", n_("Tween")),
    ("BLEND_NEIGHBOR", n_("Blend to Neighbor")),
    ("BLEND_EASE", n_("Blend to Ease")),
    ("PUSH_PULL", n_("Push / Pull")),
    ("SMOOTH_HARSH", n_("Smooth | Harsh")),
    ("TIME_OFFSET_STAGGER", n_("Time Offset Stagger")),
    ("SCALE_LEFT", n_("Scale Left")),
    ("SCALE_RIGHT", n_("Scale Right")),
    ("SCALE_AVERAGE", n_("Scale Average")),
    ("CONNECT_NEIGHBOR", n_("Connect to Neighbor")),
    ("BLEND_INFINITY", n_("Blend to Infinity")),
    ("SIMPLIFY_BAKE", n_("Simplify | Bake")),
    ("TIME_OFFSET", n_("Time Offset")),
    ("WAVE_NOISE", n_("Wave | Noise")),
    ("BLEND_DEFAULT", n_("Blend to Default")),
    ("SCALE_DEFAULT", n_("Scale Default")),
    ("EASE_TANGENTS", n_("Ease Tangents")),
)

MASK_CHOICES = (
    ("ALL", n_("All Bones")),
    ("UPPER_BODY", n_("Upper Body")),
    ("LOWER_BODY", n_("Lower Body")),
    ("ARMS_ONLY", n_("Arms Only")),
    ("HANDS_ONLY", n_("Hands Only")),
    ("HEAD_FACE", n_("Head & Face")),
    ("SPINE_ONLY", n_("Spine Only")),
)

GHOST_STEP_CHOICES = (
    ("1", n_("Step 1 Frame")),
    ("2", n_("Step 2 Frames")),
    ("4", n_("Step 4 Frames")),
    ("8", n_("Step 8 Frames")),
)

GHOST_MODE_CHOICES = (
    ("WIREFRAME", n_("Edges (Wireframe)")),
    ("SILHOUETTE", n_("Silhouette Edges")),
    ("FACES", n_("Faces (Shaded)")),
    ("POINTS", n_("Points (Cloud)")),
    ("BOTH", n_("Silhouette + Faces")),
)

FACE_FORWARD_CHOICES = (
    ("+Y", n_("+Y (Default Front)")),
    ("-Y", n_("-Y (Character Front)")),
    ("+X", n_("+X")),
    ("-X", n_("-X")),
    ("+Z", n_("+Z")),
    ("-Z", n_("-Z")),
)

FACE_BANK_CHOICES = (
    ("0.0", n_("Off (0.0)")),
    ("0.35", n_("Subtle Inward (0.35)")),
    ("0.75", n_("Dynamic Inward (0.75)")),
    ("-0.35", n_("Outward Body Roll (-0.35)")),
)

EASE_CARD_CHOICES = (
    ("LINEAR", n_("Linear (Uniform)")),
    ("SINE_IN", n_("Smooth · Sine In")),
    ("SINE_OUT", n_("Smooth · Sine Out")),
    ("SINE_IN_OUT", n_("Smooth · Sine In-Out")),
    ("QUAD_IN", n_("Smooth · Quad In")),
    ("QUAD_OUT", n_("Smooth · Quad Out")),
    ("QUAD_IN_OUT", n_("Smooth · Quad In-Out")),
    ("CUBIC_IN", n_("Smooth · Cubic In")),
    ("CUBIC_OUT", n_("Smooth · Cubic Out")),
    ("CUBIC_IN_OUT", n_("Smooth · Cubic In-Out")),
    ("QUART_IN", n_("Snappy · Quart In")),
    ("QUART_OUT", n_("Snappy · Quart Out")),
    ("QUART_IN_OUT", n_("Snappy · Quart In-Out")),
    ("QUINT_IN", n_("Snappy · Quint In")),
    ("QUINT_OUT", n_("Snappy · Quint Out")),
    ("QUINT_IN_OUT", n_("Snappy · Quint In-Out")),
    ("EXPO_IN", n_("Snappy · Expo In")),
    ("EXPO_OUT", n_("Snappy · Expo Out")),
    ("EXPO_IN_OUT", n_("Snappy · Expo In-Out")),
    ("CIRC_IN", n_("Snappy · Circ In")),
    ("CIRC_OUT", n_("Snappy · Circ Out")),
    ("CIRC_IN_OUT", n_("Snappy · Circ In-Out")),
    ("BACK_IN", n_("Dynamic · Back In (Anticipate)")),
    ("BACK_OUT", n_("Dynamic · Back Out (Overshoot)")),
    ("BACK_IN_OUT", n_("Dynamic · Back In-Out")),
    ("BOUNCE_IN", n_("Dynamic · Bounce In")),
    ("BOUNCE_OUT", n_("Dynamic · Bounce Out")),
    ("BOUNCE_IN_OUT", n_("Dynamic · Bounce In-Out")),
    ("ELASTIC_OUT", n_("Dynamic · Elastic Out (Spring)")),
    ("GRAVITY_ARC", n_("Dynamic · Gravity Arc (Apex Hang)")),
)

POSE_LIB_SECTION = n_("Poses, Jiggle, Rig & Traversal")
POSE_LIB_TAB_POSE = n_("Poses")
POSE_LIB_TAB_JIGGLE = n_("Jiggle")
POSE_LIB_TAB_RIG = n_("Rig/Cage")
POSE_LIB_TAB_PROC_MOTION = n_("Traversal")
POSE_LIB_TAB_CHOICES = (
    ("POSE", POSE_LIB_TAB_POSE),
    ("JIGGLE", POSE_LIB_TAB_JIGGLE),
    ("RIG_SCULPT", POSE_LIB_TAB_RIG),
    ("PROC_MOTION", POSE_LIB_TAB_PROC_MOTION),
)
RIG_STUDIO_PRESET_LABEL = n_("Rig Template")
RIG_STUDIO_PRESET_CHOICES = (
    ("HUMANOID_FACE_CURVES", n_("Humanoid + Face Curves")),
    ("HUMANOID_FULL", n_("Humanoid (IK/FK)")),
    ("QUADRUPED_MODULAR", n_("Quadruped")),
    ("STYLIZED_CREATURE", n_("Creature (Wings/Tail)")),
)
RIG_BUILD_BTN = n_("Build Rig")
RIG_REBUILD_BTN = n_("Rebuild")
RIG_REF_LAYER_BTN = n_("Add Layer")
SHOT_SCULPT_BTN = n_("Sculpt Here")
STICKY_PIN_BTN = n_("Pin Here")
DELTA_MUSH_BTN = n_("Delta Mush")
SKIN_COMPILE_BTN = n_("Bake Weights")
ZM_CACHE_BUILD_BTN = n_("Cache Play")
ZM_CACHE_CLEAR_BTN = n_("Clear")
CAGE_STREAM_OFF_BTN = n_("UE Stream: Off")
CAGE_STREAM_ON_BTN = n_("UE Stream: Live")
SEQ_ADD_SHOT_BTN = n_("+ Shot")
SEQ_SYNC_VSE_BTN = n_("Sync VSE")
RIG_STATUS_FMT = n_("Layers {rl} · Skin {sk} · Sculpts {sc} · Cache {cf}f{stale} · Shots {sh}")
POSE_ENTRY_LABEL = n_("Saved Pose / Clip")
POSE_NONE_LABEL = n_("No saved poses yet")
STARTER_POSE_LABEL = n_("Starter 3D Pose Bank (84)")
STARTER_POSE_APPLY_BTN = n_("Apply Starter")
STARTER_POSE_MIRROR_BTN = n_("Mirror")
STARTER_POSE_RANDOM_BTN = n_("Random")
POSE_BLEND_LABEL = n_("Blend Strength")
POSE_SAVE_BTN = n_("Save Pose")
CLIP_SAVE_BTN = n_("Save Clip")
POSE_BLEND_BTN = n_("Blend Pose")
POSE_MIRROR_BTN = n_("Mirror Blend")
COM_HUD_BTN = n_("CoM Balance HUD")
OVERLAP_BTN = n_("Spring Overlap")
POSE_BLEND_CHOICES = (
    ("0.25", "25%"),
    ("0.5", "50%"),
    ("0.75", "75%"),
    ("1.0", "100%"),
)

MOCAP_SECTION = n_("MoCap, Loops & Vehicle Rig")
MOCAP_TAB_PERFORM = n_("Perform")
MOCAP_TAB_VIDEO = n_("Video")
MOCAP_TAB_CLEAN = n_("Clean")
MOCAP_TAB_LOOPS = n_("Loops")
MOCAP_TAB_MECH = n_("Vehicle")
MOCAP_TAB_CHOICES = (
    ("PERFORM", MOCAP_TAB_PERFORM),
    ("VIDEO", MOCAP_TAB_VIDEO),
    ("CLEAN", MOCAP_TAB_CLEAN),
    ("LOOPS", MOCAP_TAB_LOOPS),
    ("MECH", MOCAP_TAB_MECH),
)
MOCAP_VID_LICENCE_TOGGLE = n_("Accept Apache-2.0 Licence (Video Capture Pack)")
MOCAP_VID_DOWNLOAD_BTN = n_("Download Video Capture (109 MB + Runtime)")
MOCAP_VID_HANDS_TOGGLE = n_("Include Hands (42 joints)")
MOCAP_VID_FACE_TOGGLE = n_("Include Face, Eyes & Tongue (GLR)")
MOCAP_VID_PREVIEW_TOGGLE = n_("Green GNM Body Preview")
MOCAP_VID_SPRINGS_TOGGLE = n_("Bake Secondary Motion (VRM Springs)")
MOCAP_VID_CAPTURE_BTN = n_("Capture Video…")
MOCAP_VID_CANCEL_BTN = n_("Cancel Capture")
MOCAP_GRANT_APPROVE_BTN = n_("Approve Request")
MOCAP_GRANT_DISMISS_BTN = n_("Dismiss")
MOCAP_PROTO_LABEL = n_("Live Source Protocol")
MOCAP_PROTO_CHOICES = (
    ("VMC", n_("VMC / OSC (SlimeVR / VSeeFace)")),
    ("ROKOKO", n_("Rokoko Studio Live (Built-in LZ4)")),
    ("XSENS_MVN", n_("Xsens / Movella MVN (UDP 9763)")),
    ("NATNET", n_("OptiTrack NatNet (UDP 1511)")),
    ("MOCOPI", n_("Sony Mocopi (UDP 12351)")),
    ("VRC_TRACKERS", n_("SlimeVR / VRChat 6-DoF Trackers")),
    ("COMPANION_WEB", n_("Browser / Phone / WebXR Companion")),
)
MOCAP_CALIBRATE_BTN = n_("Calibrate T-Pose")
MOCAP_LIVE_START_BTN = n_("Go Live")
MOCAP_LIVE_STOP_BTN = n_("Stop Live")
MOCAP_REC_START_BTN = n_("Record (3-2-1)")
MOCAP_REC_STOP_BTN = n_("Stop & Bake")
MOCAP_CHECK_BTN = n_("Check Take")
MOCAP_FIX_BTN = n_("Clean & Repair")
MOCAP_CLEAN_FACE_BTN = n_("Stabilize Face")
MOCAP_FACE_TOGGLE_RAW_BTN = n_("Raw | Smooth")
MOCAP_FACE_REVERT_BTN = n_("Revert Raw")
MOCAP_FACE_SMOOTH_LABEL = n_("Face Stabilization")
MOCAP_FACE_PRESET_CHOICES = (
    ("LIGHT", n_("Subtle")),
    ("ADAPTIVE", n_("Adaptive")),
    ("STRONG", n_("Strong")),
)
MOCAP_FACE_STRENGTH_CHOICES = (
    ("0.5", "50%"),
    ("0.8", "80%"),
    ("1.0", "100%"),
)
MOCAP_CONTACTS_BTN = n_("Pin Contacts")
MOCAP_BALANCE_BTN = n_("XCoM Balance")
MOCAP_LOOP_BTN = n_("Make Loop")
MOCAP_MIRROR_BTN = n_("Mirror Take")
MOCAP_OFFSET_BTN = n_("Offset Layer")
MOCAP_BAKE_OFFSET_BTN = n_("Bake Offset")

INFO_KIND, WARN_KIND, ERROR_KIND, SUCCESS_KIND = "info", "warn", "error", "success"  # i18n: ui_kit_status notice kinds
CHIP_DONE, CHIP_PREVIEW, CHIP_WARN = "done", "preview", "needs_you"  # i18n: ui_kit_status chip kinds


# Body Jiggle Studio UI strings (hosted in Animator Pack; lives in root module for i18n pot extraction)
JIGGLE_SECTION = n_("Body Jiggle (Breast & Butt)")
JIGGLE_MORE_SECTION = n_("Advanced Tuning & Engine Export")
JIGGLE_REGIONS_LABEL = n_("Regions")
JIGGLE_BREAST_BTN = n_("Breast")
JIGGLE_GLUTE_BTN = n_("Butt / Glutes")
JIGGLE_PRESET_LABEL = n_("Feel Preset")
JIGGLE_SUPPORT_LABEL = n_("Clothing Support")
JIGGLE_AMOUNT_LABEL = n_("Amount")
JIGGLE_MODE_LABEL = n_("Deform Mode")
JIGGLE_CLOTH_FABRIC_LABEL = n_("Coupled Cloth Fabric")
JIGGLE_FABRIC_ZONE_LABEL = n_("Fabric Stiffness Zones")
JIGGLE_ADD_BTN = n_("Add Jiggle")
JIGGLE_UPDATE_BTN = n_("Update")
JIGGLE_BOUNCE_BTN = n_("Test Bounce")
JIGGLE_ADJUST_BTN = n_("Adjust Regions")
JIGGLE_REMOVE_BTN = n_("Remove")
JIGGLE_LOOP_TOGGLE = n_("Seamless Loop")
JIGGLE_ASYM_TOGGLE = n_("Natural L/R Asymmetry")
JIGGLE_EXPORT_LABEL = n_("Runtime Physics Export (Bone Mode)")
JIGGLE_EXP_VRM_BTN = n_("VRM")
JIGGLE_EXP_VRC_BTN = n_("VRChat")
JIGGLE_EXP_GODOT_BTN = n_("Godot")
JIGGLE_EXP_UE_BTN = n_("Unreal (Exp)")
JIGGLE_STALE_NOTICE = n_("Animation changed — click Update to refresh jiggle curves.")
JIGGLE_CHECK_NOTICE = n_("Flat or loosely clothed region detected — click Adjust Regions to verify placement.")
JIGGLE_ZERO_ENABLED_NOTICE = n_("No regions active — enable Breast/Butt or click Adjust Regions to place manually.")
JIGGLE_SWITCH_BONE_HINT = n_("Click Update to convert to Bone mode and unlock runtime engine exports.")
JIGGLE_NO_RIG_HINT = n_("Select a rigged character mesh or armature.")
JIGGLE_CHIP_MODE = n_("Mode: {mode}")
JIGGLE_CHIP_RANGE = n_("Bake: {span}")
JIGGLE_CHIP_STALE = n_("Animation changed")
JIGGLE_CHIP_CHECK = n_("Check placement")
JIGGLE_NONE_LABEL = n_("none")

JIGGLE_PRESET_CHOICES = (
    ("FIRM", n_("Firm")),
    ("NATURAL", n_("Natural")),
    ("SOFT", n_("Soft")),
    ("STYLIZED", n_("Stylized")),
)
JIGGLE_SUPPORT_CHOICES = (
    ("NONE", n_("None")),
    ("LIGHT", n_("Light")),
    ("FITTED", n_("Fitted")),
    ("TIGHT", n_("Tight")),
)
JIGGLE_MODE_CHOICES = (
    ("MESH", n_("Mesh Only (Safe)")),
    ("BONE", n_("Bones (Game Export)")),
    ("COUPLED_IPC", n_("Cloth + Tissue (IPC)")),
)
JIGGLE_CLOTH_FABRIC_CHOICES = (
    ("SILK_CHIFFON", n_("Silk")),
    ("MEASURED_JERSEY", n_("Jersey")),
    ("COTTON_POPLIN", n_("Cotton")),
    ("HEAVY_DENIM", n_("Denim")),
)
JIGGLE_FABRIC_ZONE_CHOICES = (
    ("UNIFORM", n_("Uniform")),
    ("ANATOMICAL", n_("Anatomical")),
)
JIGGLE_AMOUNT_CHOICES = (
    ("0.35", n_("Subtle")),
    ("0.70", n_("Moderate")),
    ("1.0", n_("Full")),
    ("1.4", n_("Strong")),
)


@dataclass(frozen=True)
class Snapshot:
    armature_name: str = ""
    active_bone: str = ""
    parent_bone: str = ""
    target_object: str = ""
    mesh_name: str = ""
    active_object_name: str = ""
    action_range_text: str = ""
    scene_range_text: str = ""
    around_range_text: str = ""
    picker_bones: tuple = ()
    picker_layout: tuple = ()
    action_layers: tuple = ()
    bone_collections: tuple = ()
    overlay_active: bool = False
    keep_clear: tuple = keep.NOTHING
    ik_limb_states: tuple = ()
    ik_controls_visible: bool = True
    has_existing_leg_ik: bool = False
    has_camera: bool = False
    has_temp_pivot: bool = False
    has_repath_curve: bool = False
    has_xform_clip: bool = False
    has_face_travel_backup: bool = False
    live_trail: bool = False
    speed_labels_on: bool = True
    selection_sets: tuple = ()   # ((name, count), ...)
    pose_entries: tuple = ()     # ((name, kind), ...)
    has_rig_blueprint: bool = False
    ref_layer_count: int = 0
    skin_layer_count: int = 0
    shot_sculpt_count: int = 0
    sticky_pin_count: int = 0
    cage_stream_on: bool = False
    cache_frame_count: int = 0
    cache_stale: bool = False
    sequence_shot_count: int = 0
    pivot_session_count: int = 0
    live_soft_ik_on: bool = False
    live_soft_ik_state: str = "OFF"  # "OFF" | "ON" | "MIXED"
    live_soft_ik_installed: bool = False
    limb_hud_on: bool = False
    bank_pivots: tuple = ()
    active_bank_pivot: str = ""
    ref_deck_clip_count: int = 0
    ref_deck_open: bool = False
    ref_deck_board_name: str = "Main"
    ref_deck_active_board_id: str = "main"
    ref_deck_boards: tuple = ()
    ref_deck_grid: str = "2X2"
    ref_deck_opacity: float = 0.92
    ref_deck_selected_clip: tuple = ()
    ref_deck_flip_h: bool = False
    video_capture_ready: bool = False
    video_setup_running: bool = False
    video_setup_failed: bool = False
    video_setup_status: str = ""
    video_job_id: str = ""
    video_job_status: str = ""
    video_last_result: str = ""
    video_last_warning: str = ""
    video_last_error: str = ""
    video_face_mesh: str = ""
    gnm_body_ready: bool = False
    pending_mocap_grants: tuple = ()  # ((request_id, grant_class, reason), ...)
    jiggle_configured: bool = False
    jiggle_mode: str = ""
    jiggle_preset: str = "NATURAL"
    jiggle_support: str = "NONE"
    jiggle_amount: str = "1.0"
    jiggle_breast: bool = True
    jiggle_glute: bool = True
    jiggle_loop: bool = False
    jiggle_asym: bool = True
    jiggle_cloth_fabric: str = "SILK_CHIFFON"
    jiggle_fabric_zone_mode: str = "UNIFORM"
    jiggle_anim_changed: bool = False
    jiggle_needs_check: bool = False
    jiggle_enabled_count: int = 0
    jiggle_state_sig: str = ""

    @property
    def has_rig(self):
        return bool(self.armature_name)

    @property
    def has_ik(self):
        return bool(self.ik_limb_states)


def _spatial_picker_rows(state):
    """Group picker bones into spatial body rows ordered by computed (u, v) coordinates."""
    if state.picker_layout:
        entries = [(str(b[0]), str(b[1]), float(b[2]), float(b[3])) for b in state.picker_layout]
    else:
        n = max(1, len(state.picker_bones))
        entries = []
        for idx, bn in enumerate(state.picker_bones):
            reg = classify_bone_region(bn)
            u = 0.25 if reg.endswith("_R") else (0.75 if reg.endswith("_L") else 0.5)
            entries.append((bn, reg, u, idx / n))
    if not entries:
        return []

    rows = []
    center = sorted((e for e in entries if e[1] in ("HEAD", "SPINE")), key=lambda e: (e[3], e[2], e[0]))
    for i in range(0, len(center), 3):
        rows.append((PICKER_GRP_HEAD_TORSO, [e[0] for e in center[i:i + 3]]))

    def _add_bilateral(label, regs):
        grp = [e for e in entries if e[1] in regs]
        if not grp:
            return
        left_col = sorted((e for e in grp if e[1].endswith("_R") or (not e[1].endswith("_L") and e[2] <= 0.5)), key=lambda e: (e[3], e[2], e[0]))
        right_col = sorted((e for e in grp if e[1].endswith("_L") or (not e[1].endswith("_R") and e[2] > 0.5)), key=lambda e: (e[3], e[2], e[0]))
        for i in range(max(len(left_col), len(right_col))):
            pair = []
            if i < len(left_col):
                pair.append(left_col[i][0])
            if i < len(right_col):
                pair.append(right_col[i][0])
            if pair:
                rows.append((label, pair))

    _add_bilateral(PICKER_GRP_ARMS, {"ARM_L", "HAND_L", "ARM_R", "HAND_R", "ARM", "HAND"})
    _add_bilateral(PICKER_GRP_LEGS, {"LEG_L", "LEG_R", "LEG"})

    known = {"HEAD", "SPINE", "ARM_L", "HAND_L", "ARM_R", "HAND_R", "ARM", "HAND", "LEG_L", "LEG_R", "LEG"}
    other = sorted((e for e in entries if e[1] not in known), key=lambda e: (e[3], e[2], e[0]))
    for i in range(0, len(other), 3):
        rows.append((PICKER_GRP_OTHER, [e[0] for e in other[i:i + 3]]))
    return rows
