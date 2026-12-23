# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""AI motion's native suites (doc/angelo/ai_motion.rst, "Checks"), kept out of native_suite_manifest.py (already far
over the 500-line limit); ``native_suite_manifest.SUITES`` includes them in place. Imported by the manifest once the
names below are defined there."""

from native_suite_manifest import BACKGROUND, GUI, LIVE, Report, Suite, TimingHeadroom, Variant  # noqa: F401

MOTION_SUITES = (
    Suite("test_blender_motion_v330.py", BACKGROUND,
          "Angelo v3.3.0 Motion Studio improvements: zero-rig SOMA preview mannequin create/reuse and retarget apply, "
          "incremental Prompt Timeline strips (add/edit/resize/reorder/cache reuse/NLA sync), live unkeyed start/end "
          "pose capture into fullbody constraints, MotionCard seed/duration/A-B compare extras, and backend inspect",
          Report("motion-v330.json"),
          notes="Background; procedural humanoids and SOMA preview mannequin; no model, GPU, account or network."),
    Suite("test_blender_motion_procedural.py", BACKGROUND,
          "Procedural Motion ZIPs through the file browser and agent on a rootless character, "
          "including held poses, axes, scene preservation and refused exports.",
          Report("procedural.json"), notes="Synthetic walk. No model, engine, account or network."),
    Suite("test_blender_motion_clip.py", BACKGROUND,
          "Generated motion onto unlike characters: a model's clip (Y up, centimeters, its own joints) becomes a "
          "source armature exactly where the clip puts each joint, retargets by role onto 0.9, 1.26 and 1.9 m rigs "
          "(T/A pose, clavicles, root, turned, IK with planted feet) with limbs and scaled travel along each one's "
          "forward, and a path placed for each character is the track its hips follow",
          Report("motion_clip.json"),
          notes="Background; synthetic clips by forward kinematics; no model, GPU, account or network."),
    Suite("test_blender_retarget_feet.py", BACKGROUND,
          "Retargeted feet across foot shapes: a standing source onto targets with shallower, steeper and high-heel "
          "feet keeps each target's own slope and toe height; the source's toe direction carries over; a source "
          "whose rest foot points down the shin gives its standing pitch; a toe-less foot pointing up stays put; a "
          "held-out T-pose rig",
          Report("retarget-feet.json"),
          notes="Background; procedural rigs; no model, GPU, account or network."),
    Suite("test_blender_motion_plant.py", BACKGROUND,
          "Generated motion with planted feet leaves the person's rig as it was: on a plain FK rig no bone or "
          "constraint is added and the previous action plays exactly as before; an Angelo IK rig plants through its "
          "own IK; a rig whose leg another controller drives (no control to animate) is refused before "
          "generating; a rig without feet; a held-out taller turned rig with a root",
          Report("motion-plant.json"),
          notes="Background; Kimodo's own walk fixture with contact labels; no model, GPU, account or network."),
    Suite("test_blender_motion_control_rig.py", BACKGROUND,
          "Generated motion onto control rigs as the job puts it there (a work scene, a copy of the rig, time "
          "slices): a generated Rigify rig in IK mode and, held out, in FK, the Basic Human rig and a longer-legged "
          "metarig; the walk on each rig's own controls, matched, feet planted; only the active action changes, Pose "
          "Mode kept, other actions, a second character and NLA play as before; a skinned mesh costs nothing; an "
          "injected failure leaves everything; detection by evaluation; a switch change inside an in-between gap",
          Report("motion-control-rig.json"),
          timing_headroom=TimingHeadroom(1.0, 0.638, 0.682, "skinned_over_bound", "ratio"),
          notes="Background; Blender's bundled Rigify and Kimodo's own walk fixture; no model, GPU, account or "
                "network."),
    Suite("test_blender_motion_world.py", BACKGROUND,
          "A control rig's match held in the world at every key: a pose 6 mm off within at scale 1 and refused at a "
          "uniform 2x, along the stretched axis of a (2, 1, 1) scale and under a 2x parent, at the last key of a "
          "scale keyed 1 to 2 whatever the playhead, at the scale a replaced action leaves; a turn stretches nothing; "
          "a driver on scale, any constraint (a Copy Scale keyed on later, a Copy Rotation) and a bone parent on a "
          "moving armature are named for the rig stage to refuse; the independent turn is the short way round",
          Report("motion-world.json"), serial=True,
          notes="Background; one-bone rigs; no model, GPU, account or network."),
    Suite("test_blender_motion_polish_regressions.py", BACKGROUND,
          "Humanoid motion/retargeting polish regressions: SOMA identity rest neutral head/pelvis/shoulders/wrists on "
          "Rigify and 2-segment FK rigs, full-length 2-segment FK IK sizing, near-straight control-rig bake without "
          "soft-IK false failures, clip contact vertical floor Z lock under pin_root drift, clavicle breast exclusion, "
          "keyed external Rigify torso tracking, and grounded FK seam steps",
          Report("motion-polish-regressions.json"),
          notes="Background; procedural Rigify and FK rigs; no model, GPU, account or network."),
    Suite("test_blender_motion_between_control.py", BACKGROUND,
          "The In-between's control-rig checks through the rig's own solve: each body bone within the box its two "
          "ends span, including scale, limb root, ill-conditioned IK knee fallback, fractional-time seam continuity "
          "(Euler 0..2pi and opposite quaternion signs without changing exterior playback) and exact/bounded world "
          "distance; switches proven exactly constant across both rig and Armature datablocks and transitive helper "
          "drivers from the gap-start solve (a constant step, threshold-crossing step, Bezier dip, Elastic curve, "
          "ramp, or object/armature switch: refused; inactive branch and zero-weight Armature targets: free); "
          "muted Action Editor stashes admitted end-to-end; temporary underlay under NLA off, distinct slot ranges "
          "and manual Action ranges; seam slerp and sheared endpoint invariants; dense-Action functional check; "
          "drivers reading the scene or running Python named; NLA bound-slot takeover, Pose Position, rate pair, "
          "and linked-action preservation",
          Report("motion-between-control.json"),
          notes="Background; control rigs and hand-built IK rigs; no model, GPU, account or network."),
    Suite("test_blender_motion_identity.py", BACKGROUND,
          "IDs tracked by session_uid, never by address (Blender reuses a freed ID's address): a slice that frees one "
          "of the job's actions and makes another leaves nothing after close; the person's copy of a job's action made "
          "right after a free stays; Rollback's fallback (a job on the rig itself, owned=None) removes the action made "
          "where a pre-job one was freed and keeps the rig's own; each case says in how many trials the address was "
          "reused",
          Report("motion-identity.json", required_checks=("a_slice_that_frees_and_makes_leaves_nothing",
                                                          "the_persons_copy_at_a_freed_address_is_theirs",
                                                          "rollback_fallback_removes_its_own_and_keeps_the_rigs")),
          notes="Background; plain actions and an empty armature; no model, GPU, account or network."),
    Suite("test_blender_motion_handlers.py", BACKGROUND,
          "A motion read stays truthful when a scene handler acts during opening, sampling, or restoration: a removed "
          "top, measured child, or unread child is named (not_measured) across at_frames and after_edit with "
          "frame_not_restored preserved and overflow counts beside the names, an offset keeps the parent it was "
          "sampled under, a removed owner leaves the others' unkeyed edits restored, and a removed scene camera "
          "does not crash restoration",
          Report("motion-handlers.json", required_checks=(
              "a_handler_removing_a_sampled_top_or_child_is_named",
              "a_handler_removing_an_unread_child_is_named",
              "a_handler_removing_a_requested_object_at_opening_is_named",
              "frame_not_restored_is_kept_when_a_removal_invalidates_the_read",
              "four_removals_place_the_overflow_count_beside_the_names",
              "an_offset_names_the_parent_it_was_sampled_under",
              "a_vanished_owner_leaves_the_others_edits_restored",
              "a_removed_scene_camera_does_not_crash_restoration")),
          notes="Background; cubes and a depsgraph_update_post handler; no model, GPU, account or network."),
    Suite("test_blender_motion_file_change.py", GUI, "A MOTION job ended by the file changing under it, through "
          "Blender's handlers: a failed File > Open while the motion goes on the character (the person's newly "
          "picked action and a shape key action made meanwhile kept), the same once it is made but not handed over, "
          "a Cancel once it is made, a successful load, a Restore of a "
          "Sculpt (version 4) snapshot that completes, and a quit whose session file keeps the person's action; "
          "nothing of the job left each time",
          Report("motion-file-change.json", require_complete_phase=True), default_chat=True, timeout=480,
          notes="A stand-in worker (motion_stand_in_worker.py) in place of the model; no GPU, account or network."),
    Suite("test_blender_motion_gap.py", GUI,
          "Pose Connector inserts a guide pose, rerolls one side, retains other keys and reopens the take",
          Report("motion-gap.json", require_complete_phase=True), default_chat=True, timeout=180,
          notes="Procedural humanoid and the local stand-in motion worker. No model, provider or network."),
    Suite("test_blender_motion_combo.py", GUI,
          "Connect poses on Angelo IK and arbitrary rigs, checking timing, holds, keys, cancellation and Undo",
          Report("motion-combo.json", require_complete_phase=True), default_chat=True, timeout=240,
          notes="Rig from Markers on a bundled base mesh and two procedural rigs. No provider, model or network."),
    Suite("test_blender_motion_job.py", GUI, "Motion from Words as a job in the running app: walk to the door, then "
          "wave, on a turned 1.4 m character away from the origin, through the person's admission, a separate worker "
          "process and the job manager; the new action active, the previous one kept and named, the temporary source "
          "gone, the hips at the door when the walk ends, finite checks, and a stopped job that changes nothing",
          Report("motion-job.json", require_complete_phase=True), default_chat=True, timeout=300,
          notes="A stand-in worker (motion_stand_in_worker.py) in place of the model; no GPU, account or network."),
    Suite("test_blender_motion_card_gui.py", GUI, "The Motion from Words card: opened from the + menu's Rig page on "
          "the selected rig and its destination; every state (unavailable, setup with each licence, downloading, "
          "download failed, compose empty and with two steps, not a humanoid, no character, running, done with its "
          "checks, failed) in English, German, Japanese and Arabic, each plan inside its region, every capture "
          "written for review",
          Report("motion-card.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=420,
          variants=(Variant("default", (), "The default window"),
                    Variant("narrow", (("ANGELO_MOTION_CARD_VARIANT", "narrow"),), "A narrow 900 x 760 window",
                            (900, 760)),
                    Variant("scale2", (("ANGELO_MOTION_CARD_VARIANT", "scale2"),), "Interface scale 2x"),
                    Variant("scale4", (("ANGELO_MOTION_CARD_VARIANT", "scale4"),), "Interface scale 4x")),
          notes="The machine and the models stood in for; no GPU, account or network."),
    Suite("test_blender_motion_between_card_gui.py", GUI, "The In-between card: opened from the + menu's Rig page on "
          "the selected rig with the keys around the playhead; every state (unavailable on an old macOS and on an "
          "Intel Mac, setup, downloading, installing, download failed, compose with a fillable second and with a span "
          "too long, Earlier/Later, no animation, not a humanoid, no character, running, done with its checks, "
          "failed) in English, German, Japanese and Arabic, each plan inside its region, every capture written for "
          "review",
          Report("motion-between-card.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=420,
          variants=(Variant("default", (), "The default window"),
                    Variant("narrow", (("ANGELO_MOTION_BETWEEN_CARD_VARIANT", "narrow"),), "A narrow 900 x 760 window",
                            (900, 760)),
                    Variant("scale2", (("ANGELO_MOTION_BETWEEN_CARD_VARIANT", "scale2"),), "Interface scale 2x"),
                    Variant("scale4", (("ANGELO_MOTION_BETWEEN_CARD_VARIANT", "scale4"),), "Interface scale 4x")),
          notes="The machine and the model stood in for; no GPU, account or network."),
    Suite("test_blender_motion_job_gpu.py", LIVE, "Motion from Words on an NVIDIA GPU with the real model and text "
          "encoder: three walk-to-the-door-then-wave jobs (right hand twice, then left) through admission, the real "
          "capability check, Angelo's runtime and worker, each done, at the door, the named hand the raised one, feet "
          "planted and on the ground, finite, timed",
          Report("motion-job-gpu.json", require_complete_phase=True), window=True, default_chat=True, timeout=900,
          live_env=("ANGELO_MOTION_DIR",),
          notes="Needs ANGELO_MOTION_DIR with the kimodo pack and runtime installed and an NVIDIA GPU; no account."),
    Suite("test_blender_motion_poses_gpu.py", LIVE, "The character's own poses steering motion from words with the "
          "real model: a walk then a wave, then a walk holding the mid-walk body pose and a walk reaching the wave's "
          "raised left hand, each within 5% of the character's height at its frame; a pose outside the motion refused",
          Report("motion-poses-gpu.json", require_complete_phase=True), window=True, default_chat=True, timeout=900,
          live_env=("ANGELO_MOTION_DIR",),
          notes="Needs ANGELO_MOTION_DIR with the kimodo pack and runtime installed and an NVIDIA GPU; no account."),
    Suite("test_blender_motion_between_live.py", LIVE, "In-betweens with the real MotionBricks model on the CPU: a "
          "second of a walk refilled on a 1.4 m and a turned 1.9 m rig with a root, the walk kept, every joint on the "
          "walk at both ends, nothing outside the gap changed, feet planted and on the ground; a generated Rigify rig "
          "filled through its controls with the same checks and its measured control receipt; a two-second gap "
          "refused",
          Report("motion-between.json", require_complete_phase=True), window=True, default_chat=True, timeout=600,
          live_env=("ANGELO_MOTION_DIR",),
          notes="Needs ANGELO_MOTION_DIR with the motionbricks pack and runtime installed; no GPU, account or network."),
    Suite("test_blender_motion_setup_live.py", LIVE, "Both motion packs set up from Angelo's mirror through their "
          "cards on an empty motion folder: every licence and its summary drawn with Read and the Llama attribution, "
          "Download off until each is accepted by a click, the download verified and the card ready, the acceptance "
          "and every notice on disk; then 14 s of Kimodo motion (336 frames) onto a generated Rigify rig, every frame "
          "of the person's rig within the match",
          Report("motion-setup-live.json", require_complete_phase=True), window=True, default_chat=True, timeout=3900,
          event_simulate=True,
          live_env=("ANGELO_MOTION_DIR",),
          notes="Needs an EMPTY ANGELO_MOTION_DIR, an NVIDIA GPU and the network (about 18 GB from the mirror); no "
                "account."),
)
