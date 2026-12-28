# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The feature guide's rigging, motion and face-capture entries (``feature_guide_scene.SCENE_GUIDES`` holds them in
this order, in its own place): kept apart so each module stays within the size rule. Model-visible English. No
Blender."""

from .feature_guide_types import H, Guide

RIGGING_GUIDES = (
    Guide("rigging", "Rig from Markers, retarget, game rigs, root motion, clips and IK",
          "Rigs a standing character (A or T pose) on Rigify from markers the person checks first: the joints found "
          "on its mesh, and guesses for the ones not found. Works on any humanoid armature by the role each bone plays: retargets an animation between unlike rigs; "
          "makes a deform-only, engine-named game rig (Unreal, Unity, Godot) with every action baked and one root; "
          "moves the hips' travel onto the root or keeps a clip in place; exports one clip per action; adds hand "
          "and foot IK controls with an IK/FK switch; poses the whole body from hand, foot, head or hip targets "
          "within a human range of motion, balanced over planted feet.",
          "Chat bar §1 (Rig from Markers: markers, then Enter). Also F3 > Rig from Markers, Pose Body.",
          "Posing, root motion and retargeting are angelo_scene_program operations on the armature's handle (in "
          "write_set): body_pose (targets [RIGHT_HAND...], right_hand [x, y, z] in world space), root_motion_extract "
          "(mode ROOT|IN_PLACE, yaw), rig_retarget (source: the other rig's handle, in read_set; root_motion "
          "KEEP|IN_PLACE|ROOT, limbs FK|IK, limits). An action over about 100 frames is past a program's read limit: "
          "then, like the rest, in a script: bpy.ops.angelo.auto_rig_propose(mesh=, markers=) stores joints as markers "
          "(optional JSON of WRIST_L, KNEE_R, ..., fingertips THUMB_TIP_L..PINKY_TIP_L/_R, HAND_TIP_L to world [x, y, z]; "
          "tell the person which markers to check — they open Rig from Markers and build), retarget_animation(source=, "
          "target=, root_motion=, limbs=, limits=), make_game_rig(source=, target_engine=UNREAL|UNITY|GODOT), "
          "extract_root_motion(armature=, mode=, yaw=), add_ik_controls(armature=, limb=ALL|ARMS|LEGS|AUTO), "
          "set_ik_fk(armature=, mode=IK|FK, limb=ALL|ARMS|LEGS, bake_range=False, frame_start=, frame_end=, "
          "step=1, hide_inactive_ik=False), pose_body(armature=, targets=, ...), set_twist_limits(armature=). "
          "For MikuMikuDance workflows: import_pmx(filepath=, scale=0.08, english=False), "
          "import_vmd(filepath=, frame_offset=1, fps_mode=RAW_FRAMES|RESAMPLE|SET_30FPS, layer_in_time_editor=True), "
          "export_vmd(filepath=, use_scene_range=True, export_ik_states=True), and typed time_editor_clips "
          "(operation LAYER_CLIPS with clip_a_action, face_action, camera_action, face_mesh, camera_object). "
          "Exporting clips writes files: the person picks the file in its browser.",
          paths=(('Rig', ('Rig from Markers',
                          'Pose Body',
                          'Retarget animation',
                          'Make game rig',
                          'Root motion',
                          'Export clips',
                          'IK controls',
                          'Switch IK/FK',
                          'Twist limits')),),
          examples=({"operation": {"kind": "body_pose", "target": H, "parameters": {
              "targets": ["RIGHT_HAND"], "right_hand": [0.35, -0.3, 1.2]}}},
                    {"tool": "angelo_execute_python", "arguments": {
              "description": "Make an Unreal game rig of the control rig, its actions baked",
              "code": "import bpy\nbpy.ops.angelo.make_game_rig(source='rig', target_engine='UNREAL')\n"
                      "result = sorted(o.name for o in bpy.data.objects if o.get('angelo_game_rig_of') == 'rig')"}},),
          menu=("rig_auto", "rig_pose_body", "rig_retarget", "rig_game_rig", "rig_root_motion", "rig_clips",
                "rig_ik_controls", "rig_ik_fk", "rig_twist"),
          doc="rigging", heading="Rigging: Rig from Markers, retarget, game rigs and IK",
          requires=("angelo.retarget_animation",),
          suggest="Before exporting a character to a game engine, or when an animation must move to another rig."),
    Guide("ai_motion", "Motion from Words",
          "Generates human motion from plain words (walking, running, gestures, dancing, everyday actions; realistic "
          "only, and the model doesn't see the scene) on this computer's NVIDIA GPU, as one motion of up to 8 "
          "steps of 0.5-10 s, optionally along a curve or ending a step at an object, and puts it on any humanoid "
          "armature (Angelo IK rigs included) as a new active action; the previous action is kept.",
          "Chat bar §1; F3 > Motion from Words.",
          "angelo_job_start kind MOTION with the rig's handle as target and segments [{text, seconds}], each text "
          "a plain physical description ('a person jumps over a low obstacle'), never names or style words; path (a "
          "curve's handle) or reach [{segment, to}] (an object's handle the hips arrive at when that segment "
          "ends); poses [{frame, keep}] to hold the character's own keyed pose at a scene frame (keep body, or "
          "left_hand/right_hand/left_foot/right_foot to steer only that end; key the pose first); root_motion "
          "KEEP|IN_PLACE|ROOT; seed. The receipt has the action and checks: foot_slide, ground "
          "(penetration, float), path or reach (distance, ok). A check that isn't ok: try another seed or simpler "
          "words. Refused when the computer can't run it or the models aren't downloaded: the person sets it up "
          "on its card, reached as \"where\" says.",
          paths=(('Rig', 'Motion from Words…'),),
          examples=({"tool": "angelo_job_start", "arguments": {
              "kind": "MOTION", "target": H, "segments": [{"text": "a person jogs in place", "seconds": 3},
                                                          {"text": "a person sits down on the floor",
                                                           "seconds": 2}],
              "root_motion": "IN_PLACE"}},),
          menu=("ai_motion",), doc="ai_motion", heading="Motion from Words", requires=("angelo.ai_motion",),
          suggest="The person wants a character to move or act (walk somewhere, gesture, dance) and has a rig."),
    Guide("motion_combo", "Pose Connector",
          "Capture rig controls and armature location, arrange poses, edit timing and holds, and make a new "
          "action. Keeps the previous action. Works locally with existing constraints, including Angelo IK.",
          "Chat bar §1 or F3 > Pose Connector. Start with a few poses and choose Connect Poses. Select a "
          "destination to refine its gap or key a pose inside it. Reroll Gap varies only that transition.",
          "angelo_job_start kind MOTION with target set to the armature handle and combo.poses listing at least "
          "two source frames in its action. Each item takes frame and optionally gap (duration in frames), hold "
          "(frames) and ease (FLOW, EASE, LINEAR or STEP). Set combo.start for a new starting frame. Only when "
          "requested on a humanoid, combo.effects lists TRAILS, ECHOES, ACCENTS or CAMERA. Check the markers "
          "in the receipt. Use combo alone without segments, root_motion, between, seed, poses, path or reach.",
          paths=(("Rig", "Pose Connector…"),),
          examples=({"tool": "angelo_job_start", "arguments": {
              "kind": "MOTION", "target": H,
              "combo": {"poses": [{"frame": 1}, {"frame": 30, "gap": 15, "hold": 4, "ease": "EASE"}]}}},),
          menu=("motion_combo",), doc="ai_motion", heading="Pose Connector", requires=("angelo.motion_combo",),
          suggest="The person wants to sequence their own poses, retime a gesture or connect key poses on a rig."),
    Guide("ai_inbetween", "In-between",
          "Fills the motion between two of a humanoid character's poses: from its pose at one frame to its pose at a "
          "later one 0.57-1.9 s on (MotionBricks, on the CPU, about a second), carrying on from the motion before and "
          "into the motion after. Only keys strictly between the two frames change, in a copy of the action; the "
          "poses at both frames stay exact and the previous action is kept.",
          "Chat bar §1 or F3 > Fill an In-between. In Pose Connector, use Refine Gap and then Reroll Gap.",
          "angelo_job_start kind MOTION with the rig's handle as target and between [from, to] (scene frames where "
          "the character already has the poses it should pass through). Increment seed to vary that gap. The "
          "receipt has the action and checks: ends (0 by construction), foot_slide, ground. A longer gap: key a pose "
          "in the middle and fill each half. Refused when the gap is outside 0.57-1.9 s, the rig has no animation, "
          "or the model isn't downloaded (the person sets it up on its card, reached as \"where\" says).",
          paths=(('Rig', 'In-between…'),),
          examples=({"tool": "angelo_job_start", "arguments": {"kind": "MOTION", "target": H, "between": [120, 140]}},),
          menu=("ai_inbetween",), doc="ai_motion", heading="In-between", requires=("angelo.ai_inbetween",),
          suggest="The person has key poses and wants the motion between them filled in."),
    Guide("face_expressions", "Face expressions (ARKit shape keys) and face capture",
          "Makes the 52 standard expression shape keys under Apple ARKit's names (eyeBlinkLeft, jawOpen, "
          "mouthSmileRight...) on any head mesh from face landmarks, and on its eyeball, teeth and tongue meshes; "
          "then keys a recorded face-tracking take (CSV with ARKit names in any spelling) onto any face whose keys "
          "carry those names. Landmarks are proposed from the mesh and shown as markers, each found or placed by "
          "proportion; checks say whether every shape moves, mirrors its twin, folds nothing and moves only the face.",
          "Chat bar §1 (Face Expressions: a card that walks the steps); F3.",
          "In a script, Object Mode, the face mesh active (its eyeball/teeth/tongue meshes selected too): "
          "bpy.ops.angelo.face_markers() proposes markers; the head's status JSON (the example reads "
          "it) lists their doubts (a given forward, or landmarks you set, are doubts too): any doubt, show the "
          "person the markers and stop; only they can confirm them (Markers Look Right on the card), and Remake "
          "Edited and Allow Large Meshes are theirs (refused to scripts: ask them); bpy.ops.angelo.face_expressions() "
          "makes the keys from the markers, or landmarks=json.dumps("
          "{EYE_L, EYE_R, NOSE_TIP, MOUTH_L, MOUTH_R, CHIN: [x, y, z] in the face mesh's space; optional LIP_UPPER, "
          "LIP_LOWER, BROW_L, BROW_R, JAW, TONGUE}); the face's Key then holds the run's checks and notes as JSON "
          "(the example reads them). bpy.ops.angelo.face_controls() adds a control board (an armature beside the face) driving the "
          "keys. L and R are the character's own sides. A take is a file: the person picks it "
          "(bpy.ops.angelo.face_capture('INVOKE_DEFAULT')). A phone streaming live (Live Link Face, iFacialMocap, "
          "VMC) is the person's own: Go Live on the card opens a network port only at their click, so point them "
          "there; never try to open it.",
          paths=(('Rig', ('Face Expressions', 'Face Controls', 'Face Capture', 'Live Face Capture')),),
          examples=({"tool": "angelo_execute_python", "arguments": {
              "description": "Propose Bust's markers; with no doubts, make its 52 expression keys and read the checks",
              "code": "import bpy, json\nhead = bpy.data.objects['Bust']\n"
                      "ctx = dict(active_object=head, object=head, selected_objects=[head])\n"
                      "with bpy.context.temp_override(**ctx):\n    bpy.ops.angelo.face_markers()\n"
                      "result = json.loads(head['angelo_face_status'])['doubts']  # any: show the markers, stop\n"
                      "if not result:\n    with bpy.context.temp_override(**ctx):\n"
                      "        bpy.ops.angelo.face_expressions()\n"
                      "    result = json.loads(head.data.shape_keys['angelo_face_checks'])['checks']\n"}},),
          menu=("face_expressions", "face_controls", "face_capture", "face_live", "face_eye_motion"), doc="face_expressions",
          heading="Face expressions and capture",
          requires=("angelo.face_expressions",),
          suggest="A character's face will be animated, lip-synced, driven by a phone's face tracking or exported "
                  "to an engine that reads ARKit shapes."),
)
