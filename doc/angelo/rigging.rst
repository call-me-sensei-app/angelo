.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
..
.. SPDX-License-Identifier: GPL-2.0-or-later

Rigging: retargeting, game rigs, root motion, clips and IK
**********************************************************

Angelo retargets animation between humanoids, turns a control rig into an engine game rig with root motion and one
clip per action, and adds IK controls with an IK/FK switch. It is written from public behaviour, the engines' public
skeleton documentation and published research. Every piece pairs bones by the **role** each plays, found from the
rig's layout by the rig check's mapper (``skeleton_roles.map_roles``, ``engine_skeleton.rst``), never by name, so
Rigify, Mixamo, Auto-Rig Pro, VRoid, a 3ds Max Biped, a BVH and a hand-made rig are handled alike. The rig check
(``angelo_skeleton_check``) is the gate before and after.

Status: retargeting, game rigs and IK are built and proven in a built app (2.1.0). Rig from Markers (2.2.0 work in
progress) is built and covered by fail-first suites; its proofs in a built app are owed (see the end).

Modules
=======

.. list-table::
   :header-rows: 1

   * - Module
     - Responsibility
   * - ``retarget.py``
     - Retargeting by role, the IK/FK choice and the foot-contact pass
   * - ``game_rig.py``
     - The engine game rig: build, bake, mesh copies, the rig check's verdict
   * - ``game_rig_names.py``
     - The game rig's names, parents and filler bones, as plain data (no Blender)
   * - ``root_motion.py``
     - Root motion from the hips
   * - ``action_clips.py``
     - One clip per action, glTF and Unity's FBX convention
   * - ``clip_set.py``, ``clip_stage.py``
     - What one clip is, for both formats; the stage of copies the clips play on (the person's scene never changes)
   * - ``ik_controls.py``
     - IK controls and the IK/FK switch
   * - ``body_ik_solve.py``
     - The full-body pose solver, as plain data (no Blender)
   * - ``body_pose.py``
     - Full-body posing on a rig: its pose by role in, the solved rotations out
   * - ``body_pose_turn.py``
     - The hips' turn squared in the frame the written bone's channels act in
   * - ``rig_pose_write.py``
     - Writing a pose by armature-space matrices without side effects
   * - ``rig_edit.py``
     - Edit Mode from a tool, NLA off, actions and slots, the shared error codes
   * - ``rig_auto_body.py``, ``rig_auto_landmarks.py``
     - Rig from Markers' landmarks from a standing character's mesh, as plain data (no Blender)
   * - ``rig_auto_fit.py``
     - Rigify's human metarig fitted to the landmarks, as plain data (no Blender)
   * - ``rig_auto_digits.py``, ``rig_auto_fingers.py``
     - Separated finger geometry, hand frames and fingertip marker overrides
   * - ``rig_auto_grip.py``
     - Native hand grip drivers and one-time travel calibration on the evaluated skin
   * - ``rig_auto_limits.py``, ``rig_twist_pose.py``, ``rig_twist_ui.py``
     - Joint and twist limits, finger master curl, hinge-aware retargeting and armature panels
   * - ``rig_auto_review.py``
     - Rig from Markers' markers for the person's review: every marker completed, the doubtful ones named, the opening view
       framed, presses on stacked markers cycled (no Blender)
   * - ``rig_auto.py``, ``rig_auto_markers.py``
     - Rig from Markers in Blender (metarig, Rigify's generate, skinning) and its marker modal
   * - ``rigging_ops.py``
     - The F3 operators

Operators: ``angelo.retarget_animation``, ``angelo.make_game_rig``, ``angelo.extract_root_motion``,
``angelo.export_action_clips``, ``angelo.add_ik_controls``, ``angelo.set_ik_fk``, ``angelo.pose_body``,
``angelo.auto_rig``, the marker modal ``angelo.auto_rig_markers`` and the agent's ``angelo.auto_rig_propose``. Each
refuses with a translated
message from ``rig_edit.explain`` (no hips, no root, no action, an excluded armature, a driven limb, an NLA track of
several strips) and changes nothing when it refuses.

How poses are written
=====================

Every step that knows where a bone should end up (retargeting, the game rig's bake, root motion, the IK/FK snap)
writes it with ``rig_pose_write.write``: parents first from the rest pose and the bones' current local values, so no
view-layer update runs per bone. It writes and keys only the bones it is told to; every other bone keeps its values
and curves. Each bone is written in its own rotation mode (quaternion, axis-angle, any Euler order, continuous with
the value it had), so a rig keyed in Euler keeps playing its curves; quaternions keep the previous key's side.
A bake works out the bones' order and each rest in its parent's space once (``Layout``, held by the bake's ``Keys``;
worked out again only when bones are added or removed), and each curve's paths once, instead of on every frame: a third
less time for a long retarget with planted feet.

Retargeting
===========

``retarget(source, target, root_motion, limbs, plant_feet, limits)`` bakes the source's active action onto the target
as a new action; the source never changes.

* **Pose matching.** Each paired bone takes the source bone's change from its rest pose, turned into the target's
  facing (the rigs may face different ways), after the target's rest direction is turned onto the source's, joint to
  joint (``Rig.ends``, never bone tails, which imported rigs set anywhere). A T-pose source drives an A-pose target.
  Feet and toes keep only that turn's yaw (``GROUND_ROLES``): a standing foot's rest slope is the rig's shape, so each
  keeps its own slope and its toes point where the source's do; a flat source foot stays flat on any rig. A foot
  within 20 degrees of vertical at rest on either rig (``STANDING_PITCH``: a BVH whose zero pose points the foot down
  the shin, a toe-less foot whose tail points up) isn't standing there and keeps the full turn.
* **Hips.** Their travel scales by the rigs' hip heights above their floors, turned into the target's facing. Root
  motion: **Keep**; **In Place** (the travel along the floor is dropped); **On the Root** (the bone above the hips
  carries it).
* **Unpaired target bones** (extra fingers, twist bones, props) keep their own values.
* **Twist limits** (``limits``, on by default): each paired bone's twist in the pose asked for is held within its
  range, and what the rig still turns past it on the frames read back is reported ("Twist limits").
* **Rigs that drive their own bones** (``rig_drive``). On a control rig the paired deforming bones follow other bones
  (a generated Rigify rig's DEF bones follow tweak and ORG bones, which follow its FK or IK controls), so a key on them
  is overwritten. For each such bone the control that moves it is found by layout and by trying, never by name: an
  unpinned, non-deforming bone among the twelve nearest its joint (within a quarter of the height); turned 0.2
  radians it must turn the bone by the same rotation; of those, one starting at the bone's joint (2% of the height)
  that moves the most deforming bones (an FK control carries the limb, a tweak one bone), else the nearest (Rigify's
  torso turns its pelvis bone from the belly). When none does, the custom properties that drivers read for
  the influence of the constraints on the bone's way up are tried at their ends (an IK/FK switch set to FK), and the
  value kept is keyed at the first frame. The controls are posed parents first with the rig evaluated between levels,
  and only they are keyed; a bone no control moves is left as the rig poses it, with a note. Proof:
  ``test_blender_retarget`` (Rigify's generated rig and a hand-made rig whose deforming bones copy separate controls)
  and ``test_blender_rig_auto_engine`` (Rig from Markers' rigs).

  **Its cost** is the rig's own evaluations: one per candidate probed (each control is put back without an update of
  its own; the next probe's update covers it) and one per hierarchy level per frame. On the Linux lane VM
  (2026-11-27) a 250-frame walk onto a generated Rigify rig took 21-23 s, of which the probing 6.6 s; keeping the
  skinned mesh out of the evaluation changed nothing (59k vertices: 23.3 s either way; 237k vertices, 60 frames:
  7.0-7.2 s against 7.1 s), so the rig itself is the cost. Before any work ``rig_drive.seconds`` prices it (those
  evaluations times the rig's measured evaluation time) and agent code past one turn's budget is refused
  (``too_long``: retarget a shorter clip, or the person runs it); the person's own retarget always runs.
* **IK controls on the target.** ``limbs='FK'`` keys them off; ``'IK'`` keys each effector where the retargeted hand
  or foot is and each pole on the side that limb bends, so IK bends it the way the source does (with the poles
  left at rest, limbs strayed up to 8 degrees from the source).
* **Feet planted** (``plant_feet``). Stretches of at least two frames where a source foot is within 3% of the
  source's height of its lowest point and moves less than 0.6% of the height per frame are contacts. On the target,
  that foot's effector holds one world-floor place for the stretch (the stretch's mean, in the travelling frame when
  the clip plays in place, so the foot moves back with the floor). The rest of a contact is planted by its roll: where
  the source's toe joint stands still on the floor by the same measure while its ankle doesn't (the heel lifting off,
  or a foot coming down toes first), each toe-only stretch moves the effector along the world floor (never shifting it
  vertically even on a tilted armature) so the target's toe joint (its ball) holds the played toe contact at its
  hand-off with the ankle hold (bridged smoothly when bounded by two ankle holds, or its own mean when no ankle frame
  is held). The legs are in IK for it, and IK controls are added when the rig has none (the receipt says so).

Game rig
========

``make_game_rig(control, engine)`` makes a deform-only, engine-named copy of a control rig. Nothing on the control
rig changes. Each action the control rig plays is read through a slot an armature object can play
(``rig_edit.usable_slot``: an object slot, else an untyped one, as a legacy action has; Blender binds an untyped slot
on assignment and leaves a linked one as it is). A source action linked from another file or a library override that
has neither is refused before anything is made (``source_no_slot``; ``rig_edit.check_sources``), since reading it
would make a slot in library data, lost when the file is reopened. Every ``use_action`` caller follows the same rule,
and a refusal leaves the rig's action and slot as they were. Afterwards the control rig's action, slot (an
unassigned one too: assigning the action back would pick an untyped slot and start it playing), remembered slot
name and the scene's time (a negative fractional frame too) are restored, and then, last, every property the played
actions key (``keyed_snapshot``: bones, switches such as IK/FK, object and delta transforms, constraint modes).
Sampling writes each one back to the rig and an unassigned slot would not put it back, so each is read whole from its
owner before and written back after the final frame evaluation, as the raw value it had: 270 degrees stays 270, a
custom double keeps its precision and a custom array all its elements, an enum its identifier, a keyed rotation mode
first and its rotation channels after (its setter converts them), and a pose edit not keyed yet survives as it does
in Blender. Every finished bake is kept in the file (a fake user), not only the one the game rig plays. Extract
Root Motion checks every clip it writes before the first write (doc/angelo/animation_layers.rst): a linked clip with
an assigned slot is refused without touching the others, and a clip with no slot assigned plays nothing and is
skipped.

**The skeleton** (``game_rig_names.plan``, plain data):

* The control rig's deforming bones, at their rest placement, each under its nearest deforming ancestor (the hierarchy
  a deform-only export writes): Rigify's DEF bones hang from DEF bones, not ORG bones.
* A bone that plays a role takes the engine's name for it. Any other bone keeps its name unless the engine's skeleton
  uses it (a prop bone called ``pelvis``), which would put two bones under one name: it becomes ``pelvis_extra`` and
  the receipt says so.
* A deforming bone above the hips with no role is the rig's root and takes the root's name.
* **Unreal** finds bones by exact name under their exact parent. The plan therefore lays the rig on the UE5
  Mannequin's skeleton (``skeleton_profiles.UE_SKELETON``):

  * a role bone below twist or helper bones (Rigify's forearm below an upper-arm twist segment) hangs from its
    Mannequin parent directly; the helpers stay below that parent;
  * role-less bones between two Mannequin bones take the Mannequin's names on that path in order (a five-bone spine
    is ``spine_01``..``spine_05``);
  * a Mannequin bone the rig lacks is inserted as a **filler** between its parent and the bones that hang below it:
    ``spine_03``..``spine_05`` for a two-bone spine, ``neck_02``, clavicles, metacarpals, ``root``. A filler deforms
    nothing (no vertex group), so skinning is unchanged; a run of fillers is spaced evenly between the bones it joins,
    and a root sits at the armature's origin.

* **Godot** gets a ``Root`` above the hips when the rig has none, and every bone it requires that the rig lacks
  (both shoulders on a rig without clavicles), as fillers from the role tree; nothing optional is added. **Unity**
  gets no root (a Humanoid avatar ignores bones above the hips and reads root motion from the body): a role-less
  deforming bone above the hips is left out, the hips carry its motion, and its vertex group merges into theirs.

**The bake.** Every action the control rig plays (the active one and each NLA strip's) is baked, one action each,
from its evaluated pose (constraints and IK included), with the rig's NLA off so other tracks never blend in.

**Meshes.** Each mesh skinned to the control rig is copied in place (its world placement kept), bound to the game
rig, with its vertex groups renamed (two passes, so a new name may be another group's old one). The game rig and its
meshes go in one collection of their own (``<rig> <engine> rig``) beside the control rig.

**The receipt** carries the game rig, the bones and fillers, the notes, the baked actions, the mesh copies and the
engine's rig check verdict with any warning or failure by check.

Root motion
===========

``extract_root_motion(armature, mode, yaw)``, for every action the armature plays, each with its NLA off:

* **On the Root**: the hips' travel along the floor moves to the bone above the hips; with ``yaw``, their turn about
  the vertical too (a turning clip turns the root, as Unreal and Godot read it). The root's other children (foot
  effectors, props) keep their place in the world, so planted feet stay planted.
* **In Place**: the travel (and with ``yaw`` the turn) is taken out of the hips; the root, if any, is left alone.

The hips' rest place is the reference, so a clip that starts away from the origin keeps that offset on the root, and
running it again changes nothing.

Stated limit (2.3.0): **Turn** (``yaw=True``) refuses ``AXIS_ANGLE`` rotation mode on any bone whose rotation it
rewrites (the root and its direct children in **On the Root**, or the hips in **In Place**), whether set on the bone
now (or evaluated) or keyed/animated to ``AXIS_ANGLE`` in any destination ``(action, slot)``. The check runs atomically
before the first write (``RigError("axis_angle_turn")``), leaving every action and pose unchanged and telling the person
to switch the affected bone to Quaternion or XYZ Euler first. Runs with **Turn** off (``yaw=False``) still accept
``AXIS_ANGLE`` bones.

Known limits of that detection (2.3.0, review-tk-w10): a keyed mode value out of the enum's range is compared as
its raw integer, while Blender clamps it on write, so a key that clamps to ``AXIS_ANGLE`` is not seen; a driver on
the mode is read once, at the current frame, so one that switches to ``AXIS_ANGLE`` at another frame is not seen;
and a mode curve is probed only at the clip's frames and its key times, so a curve modifier that reaches
``AXIS_ANGLE`` only between those times is not seen (``root_motion._check_axis_angle``). In each case the run goes on
as for a Quaternion or Euler bone.

Afterwards the armature's action, slot and the scene's time (a negative fractional frame too, ``rig_edit.set_time``)
are as they were, and every property the clips key, and every transform of the bones the extraction keys (its writer
sets them, keyed or not), comes back as the person left it (``keyed_snapshot.restore_after_rewrite``): read before
the extraction, together with what playback showed then, and after it Blender evaluates the rewritten clips at the
same time; a value whose evaluation changed shows the new keys (the bake keeps what it only re-expresses: each
sample's own local values are read while sampling, and a value the write moved by no more than sixteen float steps of
the magnitudes it went through keeps that sample's value, so a 0.1 on a rig 1000 units tall stays 0.1, and a quaternion or
axis-angle the write gives as the same rotation within that bound (compared with the decomposed quaternion itself,
before an axis-angle's float conversion) keeps the sample's own components whole, since a matrix decomposition returns
them normalized and a sparse quaternion clip plays them unnormalized between its keys; a quaternion's sign is chosen
continuous from frame to frame (from the sample's own sign on the first), so a turned spin never crosses through zero
between frames (q and -q are one rotation when the pose is put back, so an edit at a frame whose sign the bake turned
survives); stated limits: an existing fractional-frame quaternion key can interrupt sign continuity between baked
frames, and a zero-length quaternion or axis (which Blender plays as a half turn about X or as no
rotation) is compared element by element, so an unchanged one can be keyed again in another form; a
curve that then plays every sampled value already, by its keys or a modifier that generates values (Blender's own
playable test, so a Generator-only curve gets no keys its modifier would add to again), is left as it is, keys,
modifiers and interpolation, ``Keys(keep_played)``; only Extract
Root Motion does either, so no other bake holds a real movement; a travel below float resolution of the rig's size
counts as none; the comparison is then exact), every other one the pose as left (element by element for a vector, so an X edit stays
while the new Z shows; whole for a quaternion or axis-angle subtype, this restore's policy, delta rotations and a
custom array with that UI subtype included), so a pose edit not keyed yet and a channel nothing plays back keep their values. Neither the baseline
evaluation nor an earlier clip feeds a bake: the pose as left is put back before each clip is sampled. The pose is
read from every Action the rig can play (``keyed_snapshot.all_actions``: the active one and each NLA strip's, a meta
strip's children included), so a helper animated only inside a meta strip comes back as it was too. What plays is Blender's own
evaluation (the NLA on or off, solo, a strip's extrapolation and influence, muted groups, quaternions blended whole),
never a copy of its rules. A channel the extraction keys for the first time shows what that evaluation gives it (in a
muted clip, its default, as at every frame change after). A rotation mode changed by hand and not keyed wins over a
rotation the extraction rewrote in another representation: the bone keeps the mode the person chose. A value already
in place is not written again (a setter can convert even an unchanged rotation mode).

Clips
=====

``export_action_clips(armature, filepath, fmt, replace)`` writes the armature and the meshes skinned to it with one
animation per clip (``clip_set``). A clip is the active action (with the armature's slot) or the one unmuted strip
of an unmuted track (with the strip's own slot, trim, scale and repeat); muted strips and tracks are not clips, a
track with several unmuted strips is a sequence and is refused by name, and two clips of one action take the track's
name beside the action's. A clip lasts what it plays: the strip's frames, or the action's own range, subframes and
frames below 0 included. A clip without a slot for the armature is refused by name: nothing adds a slot to the
person's action. A hidden or excluded object is refused by name rather than left out of a file that says it was
written, and so is data linked from another file or a library override (the stage cannot rename or copy it).

Both formats play the clips on a stage of copies (``clip_stage``): a copy of the armature (its armature data) and
of each skinned mesh (its own mesh data and shape keys; two objects sharing one mesh get a mesh each, in the file
too), under the originals' names while the originals are renamed aside, one NLA track per clip. The copies keep no
action or track of the person's but keep their drivers, pointed at the copies, so a corrective shape key driven by a
bone plays in every clip. Each clip's strip carries the clip's slot, frames, trim, scale, repeat, blend in and out
and animated influence and time. A scene's range cannot start below frame 0, so each clip plays from a non-negative
whole frame (the first at or after its start). The person's actions, NLA, slots, drivers and selection are never
changed; the names, the scene's frame range and its current frame (subframe included) are put back, each step on its
own whatever another raised, and the copies removed.

* **glTF** (Godot, Unreal, the web): one file whose animations are exactly the clips (Blender's exporter writes one
  animation per track of the stage). A mesh whose shape keys have an unmuted track named like a clip plays it in that
  clip. Options: ``engine_link_assets.GLTF_DURABLE``.
* **FBX** (Unity's convention for clips in separate files): ``<model>.fbx`` with the meshes and skeleton and no
  animation, posed as the first clip's first frame, and one ``<model>@<clip>.fbx`` per clip, baked over every whole
  frame of the clip (the scene's range is the clip's while it plays), holding the armature alone and the meshes whose
  shape keys play in that clip (a track named like it, or drivers). Unity's FBX
  options (``unity_link_assets.UNITY_FBX``). The model file is the file picked when it already ends in ``.fbx``. Two
  clips that would write one clip file (their names clean to one, or differ only in case: one file on macOS and
  Windows) are refused by name, never one clip lost.

Where the export writes (the 2.1.0 exports review; the clip export break-it review of 980206f3f0a): the save browser
starts in the document's folder with one clean file name (``export_names.default_export_path``), never a folder
taken from the armature's name. C counts the person's pick for that operator's run only, and nothing in the export
promotes it. A clip file already beside the picked one that Angelo did not make this session is the person's: the
browser's own panel lists those files with a **Replace Existing Clip Files** box (unticked whenever the browser
opens; eight names, the last line counting any more), and only with it ticked are they replaced, in that same run,
vouched for that one call (``owned_paths.vouched_during``); unticked, the export is refused naming them. Replace
covers exactly the files the box showed when it last drew (``clip_paths.confirmed``): one that appeared after is
asked about again. A folder or a link at a clip name is
never a file to replace: it is not offered, and the export is refused naming it (``clip_paths.NotAFile``). That is
the same whether or not an assistant script has run (before one, C itself allows every path). An assistant script's export has no pick: C
refuses it the picked file and any file of the person's; it cannot make new clip files beside one (C makes those
only for Angelo's own code, never while a script runs), and can replace only clip files Angelo made this session.
The refusals in the running, confined app are ``test_blender_clip_export_director_gui``'s; what each clip holds is
``test_blender_clip_export``'s, and its edges (frames below 0, drivers, linked data, a failed restore step, subframes,
long names, strip blends, the model's pose) ``test_blender_clip_export_edges``'s.

IK controls
===========

``add_ik_controls`` adds, per arm and leg found by role:

* an **effector** at the hand's or foot's joint, oriented like it, hanging from the bone above the hips (or from
  nothing), never from the hips, so moving the hips leaves planted feet where they are;
* a **pole** off the elbow or knee on the side the limb bends to (for a straight limb, by the rig's facing: knees
  forward, elbows back), hanging from the hips so knees and elbows follow the body;
* an **IK mechanism**: hidden, non-deforming exact rest copies of the upper and lower bone and of the hand or foot.
  The IK sits on the copied hand or foot, reaching its head for the effector over the two copies above it (without
  the tail, Blender's solver leaves the owner out), so it doesn't depend on where an imported rig's tails point; the
  pole angle is measured, not predicted: with each effector moved a fifth of the way in, it is turned until the
  bent elbow or knee lies toward its pole, so neither a rig's bone roll nor the solver's frame matters. The copied
  forearm or shin starts bent by a degree in its own pose: Blender's IK can't shorten a perfectly straight chain,
  and an imported T-pose limb often is one. The deforming upper and lower bones follow their copies (Copy Transforms) and the hand or foot
  turns with the effector (Copy Rotation): those three constraints are what the IK/FK switch sets and keys.

Controls and the mechanism are built at their bone's rest place with their length first: a new bone given a matrix
while it has no length loses its direction. The game rig copies its bones the same way.

A limb whose bones are already driven by the rig's own constraints or drivers (a generated Rigify rig's deforming
bones follow its control bones) is refused by name: that rig has its own IK/FK switch. A hidden armature is shown for
the edit and hidden again; one in an excluded collection is refused. A rerun replaces the controls.

``set_ik_fk(obj, mode, ends, snap, frame)`` switches limbs through the constraints' influence. With ``snap`` the limb
keeps its pose: to FK the bones take the pose IK gave them; to IK the effector moves to the hand or foot and the pole
to the side the limb bends. With ``frame`` the switch is keyed.

Full-body pose
==============

``body_pose.pose_body(obj, targets, pin_feet)`` poses the whole body from targets for any of the hands, the feet, the
head and the hips, the feet held where they are unless targeted. A hand reaching past the arm's reach pulls the chest
and moves the hips as far as the planted legs allow.

* **The solver** (``body_ik_solve.solve``, plain data) is the multi-effector form of FABRIK (Aristidou and Lasenby,
  Graphical Models 73(5), 2011, section 5) on the role tree: backward from every target and pinned joint to the hips
  (a joint with several children, the chest or the hips, takes the mean of what each asks), then forward from the
  hips, which float. The children of a joint with several (the hips' spine and legs, the chest's neck and arms) hang
  from one bone, so the forward pass places them by one rotation, the best fit to where those on a path ask to be
  (Horn's quaternion fit): placed one by one, the branch's shape would deform and no rotation of the bone could
  reproduce the solve. Joints on no path to a target keep their place relative to their parent. Elbows and knees keep
  bending the side they bend at rest (by the rig's facing for a straight limb): a bend that flips is mirrored back
  across the limb's base-to-end line, which keeps both bone lengths. Bone lengths never change. A target out of reach
  is reported with the distance left, never faked; the iteration count is bounded.
* **On the rig** the solve starts from the current pose (posing is incremental). A bone with one child on the role
  tree turns by the smallest rotation that points it at its child's new place; the hips and the chest by the
  rotation that turns all their children's offsets (Kabsch; exact, since the solve kept the branch rigid); the hips
  also move. A pinned foot keeps its
  orientation; a hand and the head turn with the bone they hang from. Other bones keep their values. The root bone
  (which carries travel) is not part of the body. ``apply`` writes it (``rig_pose_write``, each bone in its own
  rotation mode).
* **Rigs whose role bones constraints drive.** A value written on a bone a constraint drives is overridden (2.1.0
  release film run: an IK rig's limbs stayed put while the report said every target was reached). Limbs Angelo's own
  IK controls drive are written in FK, then ``ik_controls.set_ik_fk`` snaps the effector and pole, and each switch
  keeps the influence it had (a half-IK blend stays one; with a frame only the effector and pole are keyed, never an
  influence; with a frame the effector and pole of each limb in IK now are keyed at the posed hand or foot). A keyed
  call (``apply(..., frame=...)``, agent code only: F3 and the agent's tool pose unkeyed) takes each limb's IK/FK mode
  as it is now: a limb whose mode changes at the keyed frame is switched there first. A role bone the rig's own controls drive (an internal constraint or driver, ``body_pose._own_driven``:
  a generated Rigify rig's deforming bones follow its control bones) is posed through the control that moves it,
  found as retargeting finds it (``rig_drive.controls``) and placed by its rest offset, parents first
  (``rig_drive.write`` with ``live``: a turn keeps the control's own local scale, never one read back from the armature,
  and an Euler control takes the triple nearest its last one; retargeting's bake writes each frame as asked), keyed
  with a
  frame through Blender's own keying (an action and its slot made when the rig has none; the scene frame mapped into
  an action tweaked in the NLA). A rig with both is posed through both; Angelo's own effectors and poles are never
  taken for the rig's controls. A switch set (an IK/FK switch to FK) stays set
  and the report names it with its bone ("IK_FK (upper_arm_parent.L)"). Constraints aimed at another object (a world
  anchor) stay on the direct path, so the read-back names the bone they hold. A role bone no control moves is refused
  before anything changes. Agent code is priced as retargeting is, for worst-case write/retry passes (2 for one
  target/pin, 3 for multi-target/pin) plus explicit snap, read-back, and restore updates (``body_pose_turn.write_budget``)
  and by the same code: before any probe (``rig_drive.within_a_turn``) and once
  the controls are known (``rig_drive.priced``: the probing measured plus the writes and extra updates), plus upfront in the wrapped
  runner (``rigging_wrapped_ops.pose_price``); past one turn it is refused (``pose_too_long`` / ``TURN_BUDGET``). Every
  refusal puts the switches back and re-evaluates
  the rig (``rig_drive.put_back``); probing puts each control's own channels back exactly, and a probe that fails
  partway puts every switch it tried back (to the value it had before its first write) before the error is raised,
  provided that re-evaluation succeeds. The body's root (the hips) is turned in the frame its written bone's channels
  act in, as the writer that writes it sees it. With no control involved, the plain pose writer's own frame (its
  parent's pose times its rest there). Otherwise ``rig_drive.write`` sets 2.2.0's exact matrix when the bone is
  written (its parent as evaluated then, a parent written first included), on the hips themselves or on the control
  that drives them. The control is moved by the hips' own change (``body_pose_turn._moved_by``: the new pose times the
  old one's inverse, so whatever lies between them, a scaled parent, Remove Target Shear or a rest offset, stays as it
  was); a control the hips copy in Local space to Local space is converted when it is written, through the hips'
  evaluated frame and the control's parent as written then (``body_pose_turn.local_to_control``: Blender's own Pose
  to Local conversion on the hips, Local to Pose on the control), so it is exact whatever its rest axes, its parent's
  scale, or a torso above it turned first. Stated limits (constructed): a limb's Local-to-Local control keeps
  2.2.0's rest-offset placement; and a pelvis whose own parent follows a torso control written at the same or a later
  hierarchy level is converted against that parent before the torso's write, so it can drift during a reach. ``rig_drive.write`` keeps Blender's rotation for it and
  the bone's own scale and its signs (``rig_drive._keep_scale``) where the pose the solve measured shows that scale:
  its evaluated size on every axis equals the one its channels give under its parent as evaluated then
  (``body_pose_turn.measured``, before anything is written or switched), so a size a constraint gives a parent is in
  effect and kept; a dormant one (an FK scale under active IK, a rig's inactive FK control) keeps Blender's
  decomposition, as in 2.2.0. Only a turn an unevenly scaled armature makes a shear is squared there
  (``body_pose_turn.squared_for``). Its direction and roll plane follow the turn, it keeps its own scale
  magnitudes and handedness, and a scale or shear it inherits (a Root scaled unevenly) stays its parent's, so no turn
  leaves it as it was. The plain writer squares only hips that inherit full scale and whose channels give their
  evaluated pose (else 2.2.0's entry, below), in the frame Blender evaluates their channels in
  (``body_pose_turn.evaluated_frame``); hips set to inherit less keep 2.2.0's matrix and its decomposition, a stated limit under an unevenly
  scaled parent, except that a turn an unevenly scaled armature shears is squared for them too. Hips whose
  own axes are collapsed (a zero scale) keep 2.2.0's matrix; the plain writer refuses a frame with no inverse (a
  parent scaled to zero: ``scaled_flat``), while ``rig_drive`` writes through Blender's evaluated frame. After the IK
  snap, the effector of each limb the person targeted or pinned is put, location only, on the end joint where the
  solve put it (in range, reachable), its rotation and Euler winding as the snap left them (a scaled FK bone may have
  moved the FK end it snaps to); every other limb keeps the snap's result, as in 2.2.0 (a foot follows the body it
  hangs from). Through the rig's own controls, a limb no one targeted or pinned stays in IK, its effector untouched,
  as in 2.2.0 (an IK hand holding a prop keeps it). Control discovery chooses exactly as 2.2.0 does. Stated limits,
  as in 2.2.0: a pelvis control's scaled parent can be taken for the Spine's control, so a hips-only lift can turn
  that parent. Pose Body never takes Angelo's own IK effectors and poles for the rig's controls (its IK/FK snap poses
  them); retargeting's bake discovers as 2.2.0 does, so a wrist a Copy Rotation ties to the hand effector is turned
  through it. Stated limit (constructed; 2.2.0 took the effector): through Pose Body, if a wrist's own constraint
  (such as a Copy Rotation) uses Angelo's generated hand effector as its only eligible control, the probe marks the
  wrist ``unmoved`` and cancels the whole pose before the snap, naming the wrist (``constrained``). Every other body bone, and the control that
  drives it, is turned (a ``("turned", M)`` entry): the world turn is applied to its posed matrix and squared in the
  frame its own channels act in, against its parent's new pose (``rig_pose_write.turned``; live, Blender's own
  conversion through ``body_pose_turn.squared_for``), keeping its own scale magnitudes and handedness. A scale or
  shear it inherits from a parent scaled unevenly (a Spine under a Root scaled (2, 1, 1)) or from a constraint stays
  its parent's, so a bone the pose does not turn looks exactly as it did. A dormant own scale (above) keeps 2.2.0's
  turn-only write. With no control involved, fallback to 2.2.0's entry is chosen per reached or pinned chain
  (``body_pose_turn.plain_plan`` / ``_planned_mismatches``: an Aligned forearm under a widened upper arm or an unmapped
  elbow helper with Inherit Rotation off) and independently for each untargeted snapped IK limb (only its own limb
  bones, reconciling only ancestors shared by chains that actually need 2.2.0's write): unrelated branches and
  untargeted IK legs never trigger 2.2.0's fallback on an unrelated FK wrist, and any unrelated branch bone whose
  inheritance or constraint disagrees with the channel model is left untouched so its local channels stay intact
  (an unrelated Head on Inherit Scale None under a unit or ``(1.25, 1, 1)`` Neck keeps both its own channels and a
  stretched arm's reach). On either path, if the written pose leaves any targeted or pinned joint past numerical noise
  (``max(5e-5, 0.02 * tolerance)``) relative to where the solve placed it, Pose Body compares **each** evaluated goal
  and pin individually against 2.2.0's write on the asked chains from the pre-write channels, applies 2.2.0 only to the
  improved chain(s) coherently through any shared ancestors (leaving unrelated limbs' local channels and scales
  intact, while preserving the nearest Euler winding on every live write including winning 2.2.0 entries), verifies the
  final pose against that per-goal/per-pin floor, and reuses the final evaluated read-back when unkeyed
  (``body_pose_turn.write_or_r1``: catches both large and sub-tolerance ``1.04`` Fix Shear misses, prevents an anchored
  goal from hiding another goal's regression, and preserves an untargeted stretched arm). Stated limits
  (constructed): when two targeted or pinned reaches conflict over a shared ancestor — the live write misses one while
  2.2.0's write misses the other, so no hybrid without that ancestor can meet every goal's per-goal floor jointly —
  Pose Body keeps the live pose (preserving the goal the live write met rather than regressing it, leaving the
  conflicting reach at its live error, which the read-back reports); shared ancestors with non-uniform scale and a
  child that doesn't inherit scale can be normalized by the R1 fallback; a dormant FK scale that is a
  mirror of the active pose's handedness, (-1, 1, 1), has the same axis lengths and is kept when an FK switch makes it
  show; a Local-to-Local copy onto a limb under a parent scaled differently from its control's can read the limb's
  scale as dormant and write it turn-only. Retargeting's bake still writes 2.2.0's ``("rotation", M)`` entries. One
  singular whatever its size (an axis scaled to zero, two axes made one) is refused before its roles are read
  (``scaled_flat``). Limits: through the agent's
  wrapped ``body_pose`` (a program), a pose that needs the rig's own switch set is refused (``POSE_DATA``: the commit
  does not carry a pose bone's custom properties yet; a script or the menu poses it); a wrapped ``rig_retarget`` that
  needs IK controls the target lacks (planting feet no IK limb ends at, retargeting's own rule
  ``skeleton_profiles.adds_foot_ik``, nothing to plant on a rig with no feet; IK limbs on a rig with none) is
  refused at measure time, naming the way out (``bpy.ops.angelo.add_ik_controls`` in a script of its own; the
  person: chat bar :menuselection:`+ --> Rig --> IK controls`), or, for a rig that cannot take them
  (``ik_controls.can_add``: its own
  constraints drive its legs, as Rigify's do), to bake with feet unplanted and FK limbs; a program's stage never
  enters Edit Mode (``rig_edit.edit_bones`` refuses in the scene it runs in). The solver works in world space, so
  on an unevenly scaled armature a solved target can miss by the scale's stretch along the turned link; the
  read-back reports the miss.
* **Range of motion** (``body_ik_limits.enforce``; ``limits=False`` turns it off): the constrained form of FABRIK
  (Aristidou and Lasenby 2011, section 4) as swing cones. A link's frame is carried down the body, its parent's frame
  turned by the smallest arc onto where the link points; a link points at most its role's range from its rest
  direction in that frame, and what hangs below turns with it. The chest turns its neck and arms as one bone, held to
  the tightest of their ranges; the hips' children are free. Ranges (``body_pose.RANGE``) are typical active ranges
  of motion (elbow 150, knee 135 degrees from straight, less the rest bend; hip 120; neck 45; clavicle 30). Pinned
  chains are left to their pins. The receipt names the joints a limit held.
* **Balance** (``balance=False`` turns it off; only with a foot planted): the centre of mass of the body's segments
  (``body_pose.MASS``, de Leva 1996 fractions; a missing role's share goes to the nearest present one above it), seen
  from above, stays over the planted feet and toes widened by half a foot's breadth (0.055 of the height). Each
  iteration the hips are shifted by the deficit summed so far, before the pins' reach is enforced: pins first, then
  balance, then the range of motion, then the targets. A pose that already balances is unchanged. The receipt gives
  the distance the centre of mass is left outside.

**Where Pose Body differs from 2.3.0's release R1** (7cb3a85ccff). ``test_blender_body_pose_r1`` builds every case Pose Body's
reviews raised (``qa_pose_cases``: mixed FK/IK scale, an inactive FK chain switched in, Range of Motion through the IK
snap, an untargeted hand, Euler windings across keys, an Inherit Scale None roll, an Aligned-inherit forearm, a Fix Shear
forearm under a separate head control — large and sub-tolerance width, Euler winding across frames, multi-goal floor,
conflicting shared-ancestor reaches, and stretched untargeted arm — an unmapped elbow helper with Inherit Rotation off,
an unrelated Head Inherit Scale None under a unit or scaled Neck with stay-put and nonzero reaches, an untargeted or
pinned bent IK leg beside a stretched FK wrist, sheared hips, Local-space and control-driven pelvises, a mirrored wrist),
poses each through the operator, and compares what a person sees (each listed bone's evaluated world matrix and own
channels) with R1's to 2e-4 (``body_pose_r1_baseline.json``, recorded by running the same suite on the signed R1 build).
Twenty-three cases keep R1's result exactly, and one keeps R1's stated limit within 1e-3 of R1's result (below).
Fourteen differ on purpose; each is held instead to the property below, which R1 fails, and every later change keeps
the suite green:

* **A pelvis control under a scaled parent** (``control_scaled_parent``): R1 placed the control by its rest offset, so
  a 1 cm lift under a parent scaled (2, 1, 1) changed the hips' size and turn. Every bone keeps its look; the hips
  and their control move by the lift alone.
* **A Local-space copy under a parent scaled 2** (``local_parent_frames``): R1 moved the hips half the asked distance.
  The hips reach the target and keep their look.
* **A Local-to-Local pelvis control under a torso that turns** (``local_copy_torso_turn``): R1 placed the control by
  its rest offset before the torso above it turned, so hips asked to stay moved 4.8 mm. The control is converted
  when written, and the hips stay within the solve's tolerance.
* **A hips turn under a sheared Root** (``shear_turn``): R1's own hips scale drifted 0.2% and the lifted foot slid
  13 mm sideways and turned. The hips keep their own scale and the foot its look, ending nearer the target than it
  started; it still stops short of a 1 cm lift there (the solver's world-space stated limit above, reported).
* **Hips asked to stay under a sheared Root** (``shear_uniform``): R1 changed the spine's look. Every bone stays as it
  was.
* **Hips scaled 1.25 with Head Inherit Scale None** (``head_inherit_none``): R1 wrote unit-size turns on the Spine,
  shrinking the 1.25 torso to 1.0 and dropping the Head 9 cm on a 1 cm hips lift. Scoping inheritance checks to the
  targeted chain keeps every bone's look and lifts all three by 1 cm.
* **An unrelated Head Inherit Scale None under a unit or scaled Neck** (``unrelated_head_inherit_none``,
  ``unrelated_scaled_neck``, ``unrelated_scaled_neck_reach``): R1 cleared a stretched upper arm's scale (pulling the
  wrist 13.5–14 cm off) and cleared an unrelated scaled Neck. Scoping current and planned inheritance checks to the
  reached limb and its ancestors keeps the stretched arm on target (stay-put and nonzero reach) and preserves the
  independent Neck/Head branch's local channels.
* **A winning Fix Shear retry beside a stretched untargeted arm** (``fix_shear_stretched_other_arm``): R1 cleared the
  untargeted left upper arm's ``(1, 1.25, 1)`` stretch, shortening its span by 14 cm. Applying R1 only to the affected
  right-arm chain reaches the right wrist while keeping the left arm's stretch and span.
* **An untargeted or pinned bent IK leg beside a stretched FK wrist** (``untargeted_ik_leg_fk_wrist``,
  ``untargeted_ik_leg_fk_wrist_reach``): R1 cleared the stretched FK right upper arm's scale and pulled the wrist 14 cm
  off. Choosing fallback per reached/pinned chain and handling untargeted IK snaps independently keeps the stretched FK
  arm on target (stay-put and nonzero reach) and holds the bent IK leg.
* **A winning sub-tolerance Fix Shear retry with wrapped Euler winding** (``fix_shear_small_euler_winding``): R1 wrote
  through Blender's matrix setter without Euler compatibility, spinning the upper arm ~355 degrees between frames.
  Live Pose Body writes preserve the nearest Euler winding (including winning R1 entries) while keeping R1's exact reach.
* **Conflicting reaches over a scaled shared ancestor** (``conflicting_shared_ancestor``): R1 cleared the shared
  Chest's ``(1, 1, 1.08)`` scale to reach RightHand and regressed LeftHand by 4.5 cm. When no hybrid without the shared
  ancestor can meet every goal's per-goal floor jointly, Pose Body keeps the live pose (stated known limit above).

R1's stated limit, kept (``remove_shear_and_mirror``): control discovery, R1's, takes the pelvis control's scaled
parent for the Spine's control, so a hips-only lift turns that parent and the pelvis loses the size Remove Target Shear
gives it, in R1 too. Pose Body's result is R1's to 1e-3 (it writes the hips whole where R1 turned them).

Twist limits
============

A joint's **twist** is its turn about the bone's own length, split from the swing that points the bone elsewhere
(swing-twist, the twist applied first in the bone's own frame), measured from its role parent as it was at rest (twist
segments between, as in a Rigify forearm, ride along). The swing cones above never bound it.

* **Ranges** (``twist_limits.RANGE``, degrees each way from rest), one per joint: typical active ranges of motion (the
  American Academy of Orthopaedic Surgeons' published values): upper arm 90 (internal 70, external 90), forearm and
  hand 80 (pronation and supination 80), neck and head 80 (cervical rotation), each spine bone 45 (thoracolumbar
  rotation), thigh 45 (hip rotation), shin 40 (tibial rotation, knee bent), foot 35 (inversion). A range is symmetric
  at the larger of its two sides, so a rest at the body's neutral never has a valid twist cut; it always includes the
  rest pose. The hips, clavicles, toes and fingers are not limited. Rigs put one anatomical turn in different bones
  (pronation on the forearm in a Mixamo rig, on the hand in a Rigify one; looking aside on the neck, the head or both;
  the trunk's turn over up to three spine bones), so each of those bones may carry all of its turn: a turn split over
  several bones is bounded bone by bone, not in total (cutting a valid turn is the worse error).
* **The forearm's rest.** Neutral is the thumb toward the side the elbow flexes to (thumb up with the elbow bent at a
  right angle; palm down in a T pose; toward the thigh with the arm down). With the elbow bent at rest (10 degrees or
  more) neutral is read from its flexion plane, which no roll of the whole arm about the upper arm changes, and with
  the hand's thumb side (the index finger's knuckle against the little or ring finger's, the thumb on that side) gives
  the rest's supination: the forearm and hand ranges shift by it, however far (a range can reach past the half-turn
  seam). A straight elbow, a hand that shows no thumb side, or no forearm to read gives no neutral: the hand's turn at
  rest could be the forearm's or the upper arm's roll in any split, so the range is a provisional whole arc (160
  degrees each way: wide, though a rest far from neutral can still need more) and the bones are marked with a question
  mark in the panel and named in the setup's report for the person to set. Everything is read in the armature's own
  frame: the object's scale cannot bend the angles, and where its transform mirrors, a left arm reads as a right one.
* **The seam.** A twist is read on its range's side of the half-turn seam (the representation nearest the range), so a
  single pose goes to the nearer end; a bake reads each later frame's request continuing from the previous frame's
  request (never from the value held), so a turn that sweeps through the seam stays at the end it reached; the
  read-back accepts any representation within the range.
* **The pose asked for.** Twist limits shape the pose Angelo asks the rig for: before a frame (or Pose Body's pose) is
  written, its bones are turned back within range each against its role parent as the request stands
  (``rig_twist.clamp_desired``): a joint's frame moves only with the one written bone nearest above its reference (a
  clavicle hanging below the other arm moves with that arm), so the holds are made in that order, each once against
  its final reference, where it always stands; a cycle of such references (a clavicle hanging below its own upper arm,
  or each below the other arm) is settled first and kept only when it settles (a pass moves nothing) with all of it
  within range, otherwise it stays as asked (what the rig then still turns past a range is reported by the read-back),
  and the joints whose frames hang from it are then held around it; a role the caller does not write (an unpaired bone
  in a retarget) keeps its own values and moves with its parent, as the writer places it. What a rig's own
  constraints, controls or IK then make of that request is not assumed: the evaluated rig is read back afterwards and
  each joint still past its range is named with how many degrees past (``rig_twist.past``; the receipt's
  ``twist_left_degrees``, the report's "bone (12°)"), never claimed held; a joint whose twist is undefined there (a
  frame scaled to nothing, a half-turn swing) is named unmeasured (``twist_unmeasured_bones``), never held either.
  Which bones are read is decided by the generator's mark and names alone, never inferred
  (``rig_twist.joint_bones``): on a Rigify-generated rig (its
  armature carries the generator's ``rig_id``; Rig from Markers builds one) a ``DEF-`` role bone with an ``ORG-``
  original is read on that original, the joint its FK and IK controls turn; the joint and the joint it is measured
  against each use their own original where they have one and their role bone otherwise (so a role with no original
  is read itself, possibly against its parent's original). On any other rig each role bone is read against its role
  parent's bone, so a twist bone between them counts toward the child joint. Only a role with a range and a role parent
  is measured, sampled or counted (``rig_twist.measurable``). The receipt's ``twist_read`` says what was measured
  (``Prepared.read_kind``): "controls" when a measured joint or its reference was read on an original (the report then
  says so first, as information, naming both limits below for those originals), "bones", or "none" when nothing was
  read. Why the
  original: a Rigify limb's deforming bones spread its turn over twist segments (measured on a generated Rigify
  human, FK upper arm, forearm and hand each turned 60 degrees: the ``ORG-`` chain reads 60, 60, 60, the ``DEF-``
  chain 55, 92, 31), so only the originals give each joint's own turn. Stated limits: a tweak control's own roll of
  the deforming bones is not in the read-back (it reports the joint the controls turn); and a generated rig edited
  so its ``DEF-`` bones no longer follow their ``ORG-`` originals' turn is still read on the originals. Nothing is
  written twice; the
  read-back's frame changes (at most 24 a bake) are the only evaluation it adds. The ranges live in Angelo's own
  properties (``angelo_twist_*``): Retarget and Pose Body clamp what Angelo writes and report the rest; Blender's own
  IK does not enforce them; posing by hand does with **Limit While Posing** (below).
* **On the rig** (``rig_twist``): a role-space range is not the frame Blender's own IK limits use (the bone's
  immediate parent, on the bones an IK chain solves), so Angelo keeps its ranges in its own properties on the role's
  pose bone (``angelo_twist_role``, ``_on``, ``_min``, ``_max``, ``_check``). The person edits them in the armature's
  **Twist Limits** panel (Properties > Armature: each marked bone, its switch and its range) or as the bone's custom
  properties; Undo and saving are Blender's. Rig from Markers writes them on the rig it builds (its receipt says so,
  or that it could not); **Set Twist Limits** (``angelo.set_twist_limits``; the panel's button, F3, chat bar
  :menuselection:`+ --> Rig --> Twist limits`) writes them on any humanoid, found by role, replacing a broken set whole;
  a write that fails puts every bone's properties back exactly; a rig linked from another file or overridden from a
  library is refused. What posing uses (``rig_twist.limits``): a marked bone's range while its switch is on and none
  when the person switched it off; a marked bone whose set is incomplete or unusable (the role missing or another's, a
  switch that isn't one, an end missing or not a number, the rest outside it, a full turn) is refused, naming the bone,
  before anything changes; on an unmarked bone, an artist's own IK Y limit where the bone hangs from its role parent's
  bone itself (the frames agree); else the role's range, so a rig nobody set any on keeps a body's ranges anyway, as
  with the swing cones.
* **Limit While Posing** (``rig_twist_pose``; the Twist Limits panel's toggle, ``angelo.twist_limits_posing``) is on
  for new Rig from Markers builds and opt-in on other rigs. It holds twist while posing using a Limit Rotation in its **Swing Twist (Y)** mode (a native
  mode of Angelo's Blender: ``use_swing_twist_y``, the twist about the bone's own length taken apart from the swing,
  so it holds when the joint bends past a right angle (short of a half-turn swing, where twist is undefined), where an
  Euler Y limit reads such a pose half a turn away), in local space, on each marked bone that hangs from its role
  parent's bone in the armature's whole role map and inherits its rotation (the frame the ranges are measured in). On
  a bone with a parent the mode measures the bone's evaluated frame against its parent's at their rest turn, each
  taken along its own length, exactly as Angelo reads twist back (a parent's non-uniform scale or a mirror changes
  nothing), and applies only a corrective roll about the bone's own length, the rest of its basis kept, scaled by the
  influence, in the constraint stack itself (a pose that needs no roll is left exactly as it came); a bone with no
  parent, or with Inherit Rotation off (an artist's own use of the mode), is measured in Blender's own Local space.
  The mode does not limit the Rotate tool itself (Affect Transform does not apply): the evaluated pose holds the range
  while the channel may go past it. A bone's frame is read on its basis rescaled by its largest component and is
  undefined where its Y column, or both its X candidates, are then under a millionth (a uniformly small bone keeps its
  frame, and the roll uses the same axis); the twist is undefined there and where the swing is a half turn, and the
  read-back uses the very same rule (``rig_twist_read.frame_q``), naming such a joint unmeasured, never held. A bone
  inheriting rotation from a parent whose frame is undefined is left as it came. In Blender's Local space (no parent, or
  Inherit Rotation off) a bone is left as it came where the parent scale it inherits is under 1e-5 on an axis (Full or
  Fix Shear: the parent's per-axis scale; Average: its volume): a degenerate scale, where float rounding can hide or
  invent part of the frame (a stated limit), decided from those factors rather than the composed matrix. When nothing
  earlier in the stack changed the bone, its pose is read exactly as it came, with no round trip through the object's
  world matrix (a translation-only change before it included). The mode is solved by itself in every owner space: in a
  space other than a bone's Local one the roll is scaled by the influence in that space (keeping volume, where Blender's
  world-space matrix blend would stretch a scaled custom space), and a bone is left as it came where the conversion does
  not come back to within 1e-5. On an armature object, or a Custom Space object, whose linear transform is
  ill-conditioned (an estimated reciprocal condition under 1e-3, no inverse included) the mode leaves the bone as it
  came, in any owner space. The roll is the shortest one to the held angle (reduced in double precision, so a bound just
  under a half turn keeps its direction), and it moves no origin: only the basis is converted and written, the stack's
  translation kept exactly. Stated limits (degenerate inputs, which fail safe: the pose is left as it came): an
  inherited parent scale under 1e-5, an ill-conditioned object or custom space, a frame under a millionth of its largest
  component. As in Blender, coordinates near the float limit (around 1e38) can produce invalid poses with any
  constraint, this one included. Endpoints are always real and the range a directed arc, as Blender's other rotation
  limits read it (a range across the half turn loops; a stored half-turn end holds cyclically). Rigify rigs use
  aligned FK controls. New Rig from Markers limbs use their original joints after the IK/FK blend. The marked
  deforming bone supplies the range and switch through simple-expression drivers,
  evaluated natively, so an edit in the panel holds at once and nothing runs in Python while posing; the influence
  driver reads the switch and both endpoints, so a property deleted later turns the limit off (a missing variable's
  fallback). A binding the limit already has, however made or edited, is the person's and is never rewritten. On other rigs a
  bone hanging from a helper or skipping rotation inheritance is skipped and named. A limit precedes Angelo's
  IK constraints so the solver can still place its targets. A constraint is the feature's by the mark it is made with
  (``is_twist_posing_limit``), whatever its name, mode or drivers become; every copy of constraints alone (Duplicate,
  Copy to Selected, Copy Constraints to Selected Bones, Link Constraints, an Edit Mode duplicate) drops the mark, while
  a copy of the whole armature keeps it with its drivers;
  Reset brings the limits to the bones marked now in place (a kept one stays in its slot with its name and any extra
  drivers, a missing one is added, an obsolete one removed); an armature with nothing to limit changes nothing, and
  one whose roles cannot be read (more bones than are read) is refused, its limits kept. Measured on a Mixamo-style
  rig with 11 limited bones: one evaluation of the rig 2.46 ms without, 2.62 ms with. Files from older versions are
  unchanged (the mode and the mark are new flags, off); an older version ignores them and limits Euler angles as
  before. On an armature object scaled to zero on an axis, a bone whose constraint stack changes nothing (muted, zero
  influence, already within range, or a Swing Twist limit, which leaves such a rig alone) keeps its pose; stated
  limit: a stack another constraint changes still goes through Blender's own constraint write-back, which cannot
  invert that object.
* **When they apply.** No playback handler, and no constraint unless Limit While Posing is on (its limits then hold on
  playback and in every evaluated bake too): Retarget holds each frame it asks for and Pose Body the pose it asks for.
  Retarget (``limits``, on by default; the person's Retarget, from F3 or chat bar
  :menuselection:`+ --> Rig --> Retarget animation`, shows its options with the
  Twist Limits checkbox before it bakes, a script's runs at once) turns each paired bone of the pose it asks for back
  within its range, and the bone keeps pointing where it did (the limbs still follow the source);
  ``twist_held`` lists the roles held in the request. After everything is keyed (IK limbs, planted feet), it reads the
  evaluated rig back on up to 24 baked frames (``twist_limits.pick_frames``: the clip's ends, then held frames by
  priority within that budget, frames between; ``twist_checked``), every paired bone with a range and a role parent
  included (one no control moves is listed in ``unpaired``, since nothing was written to it, and still read back),
  and names in
  ``twist_left`` the roles past a range there, with ``twist_left_degrees`` how far. A target outside the working view
  layer is not read back (``twist_unverified``); one hidden at some sampled frames (visibility can be animated) is
  read on the others, those named in ``twist_skipped``, and the person is told how many of the sampled frames were
  read. The person is told only what is still past. The read-back never refuses an agent's bake: it reads as many
  frames as fit in what the bake's own priced cost leaves of the turn, one evaluation of the rig each, down to none
  (``twist_sampled``, the frames picked, those in ``twist_skipped`` included; with none, ``twist_out_of_time`` and
  ``twist_unverified``, and the person is told; with one, the clip's last frame), and pricing adds no probe of its own.
  AI Motion's bakes retarget through it. Pose Body turns every bone of the pose it asks for back within range, keeping
  where it points, except where that would move a joint the solve placed (``body_pose._moves_solved``: the chest,
  whose turn its cone already bounds, a pinned foot, a bone with a body joint off its own axis); ``apply`` reads the
  evaluated rig back: each target and planted foot against where it should be (a bone the rig's own constraints pose
  stays where they put it: the person is told which targets the rig holds away) and what is still past a range, at the
  frame it keyed. Angelo's IK controls: a retarget in IK keys the effectors where the held hands and feet are; a hand
  turned by hand with its effector is not bounded while it plays (that would be a constraint evaluated every frame).
  Blender's own IK limits are never written.
* **Proof** (the Blender suites' results are in the lane's notes once run): ``test_native_twist_limits`` (the math:
  swing-twist read back and set without moving the bone, clamping, kept and following bones, the seam for one pose, a
  bake and a far rest, the forearm's rest on both sides in three facings and three arm drops, neutral unchanged by a
  roll of the whole arm, the range's sign checked against the thumb's motion) and ``test_blender_twist_limits`` (a
  source turned past every range retargeted onto a Mixamo-style rig, a generated Rigify rig (its forearm or hand
  ending at the range's edge) and a rig whose hand bone points back up the forearm: every joint within range on the
  evaluated rig, the limbs following, nothing left in the receipt, Blender's own swing-twist as the oracle; without
  limits the turn is carried; a narrowed range kept, a switched-off one not limited; an artist's own IK Y limit read
  only where its frame agrees; a forearm a constraint turns past a known range reported, Blender's swing-twist
  agreeing; a clavicle a constraint turns, the upper arm held in the request and read back within range; a forearm
  whose constraint adds a fixed roll held at the range's end in the request and the rig's roll past it reported; an
  unusable, incomplete or stale saved range refused before any change, Reset repairing or clearing it (a cleanup alone
  one Undo step) and refusing, every range kept, on a rig past the bones roles are read from, a failed write or
  snapshot restored exactly; the read-back at the seam on [0, 200]; a source forearm winding to 292 degrees held at the
  range's end without a jump; holds settling in reverse order and only standing ones kept; a cycle that cannot be
  held left as asked while the joint hanging from it is held, and each frame's history taken against the final
  reference; on a Rigify-marked rig the original read, on an unmarked one the role bone, each against Blender's own
  swing-twist of that pair, Rigify human and basic human alike whatever a tweak's roll; the
  straight-elbow arc; Rig from Markers on a held-out character stores them; Pose Body brings a turned forearm back and
  the evaluated hand still reaches, leaves an off-axis forearm as solved and names it, reports a hand a constraint
  holds, and reads a pose keyed at another frame at that frame; a hold waits for the holds that move its frame (a
  clavicle below the other arm) and keeps a sheared request's axis; only a range on a role with a parent is read
  back (a hips-only range samples nothing); an agent's refused bake leaves the rig, a negative fractional playhead
  and an unkeyed value as they were, and an admitted one puts the time back; Set Twist Limits is one Undo step, every
  property gone), and ``test_blender_twist_limits_gui`` (the + menu row clicked through its dispatch, the panel empty
  and filled, a field edit and two Undo steps). Retarget's time with and without is in the suite's ``seconds``.

Where a person finds them
=========================

Chat bar :menuselection:`+ --> Rig` (the group in the hands tile's place) holds :menuselection:`+ --> Rig --> Rig from
Markers` (the marker modal, then Enter), :menuselection:`+ --> Rig --> Retarget animation` (the active armature takes
the other selected one's animation), :menuselection:`+ --> Rig --> Make game rig`, :menuselection:`+ --> Rig --> Root
motion`, :menuselection:`+ --> Rig --> Export clips` (a save browser), :menuselection:`+ --> Rig --> IK controls`,
:menuselection:`+ --> Rig --> Switch IK/FK` and :menuselection:`+ --> Rig --> Twist limits`, each also in F3 (Rig from
Markers opens the marker modal on the selected mesh the same way). :menuselection:`+ --> Rig --> Pose Body` and F3 open a dialog pre-filled from the active armature's current role-bone
positions so you can adjust where the hands, feet, head or hips go; the agent's typed ``body_pose`` operation takes
explicit targets directly. Each operator's rig or mesh name, left empty, means the active (or selected)
object, and is never remembered for the next click (``SKIP_SAVE``): run from F3 or a menu, it always acts on what is
active now, never on a rig an earlier call named (pinned add-on-wide by ``test_native_operator_empty_name``).

Rig from Markers
================

**Rig from Markers** (``angelo.auto_rig``: F3 and chat bar :menuselection:`+ --> Rig --> Rig from Markers`; its marker
modal ``angelo.auto_rig_markers``
is internal, never a second F3 entry) gives a standing character's mesh a Rigify rig. The name is Angelo's own,
describing what the person does (the break-it of cbf0cb68986, S6); internal ids keep ``auto_rig``. Rigify's own human
metarig is fitted to the character, ``pose.rigify_generate`` builds
the rig (Rigify's IK/FK switches and snapping in its own panel), and the mesh is skinned to it. The metarig is kept,
hidden, so the person can adjust it and generate again, Rigify's own workflow. The character stands upright in an A or
T pose with its arms away from the body; any facing in the ground plane works.

**Only through the person's review**: nothing is rigged from what Rig from Markers finds alone, because a body unlike
the ones it was built on (steep arms, sleeves, wings, wide shoulders, a cape or a skirt) can be measured wrong without
a sign. The person's Rig from Markers (F3, or chat bar :menuselection:`+ --> Rig --> Rig from Markers`, which runs in
the chat's own area and opens in the window's 3D view) always opens the marker modal first, on the selected mesh (or,
with no mesh active, the one mesh an agent proposed markers for), switching Edit Mode to Object Mode; every refusal of
the build (below) and
markers already open are said in a translated message before anything opens, never raised. It shows every
marker the rig needs (``rig_auto_review.complete``). **Hollow** markers are the ones to look at: guessed (not found:
mirrored from the other side or put in proportion to the height), or **to check**: out of proportion for any standing
A or T pose (``rig_auto_review.doubtful``: segment and limb lengths for the height, a limb's two segments against
each other, the legs against the trunk, left against right, an elbow or knee folded back, an arm climbing or turning
back, a shoulder off the trunk, a joint far in front of or behind the trunk's plane, markers of different limbs on
one spot, a joint off the mesh), or stored on the mesh but neither found there nor placed by the person. The hint
says "check every marker", with the hollow counts; a count of guesses is never a promise about the rest. Enter with
hollow markers never moved warns once; Enter again builds, and the receipt names the hollow markers built unmoved.

**An agent never opens or builds it.** Agent code (an agent script, a timer or handler one left, or the modal of an
operator one started, ``script_confinement.agent_modal`` from C's tag on that modal's handler) is refused by both
invokes and by ``angelo.auto_rig`` (``review_first``), and ``rig_auto.build`` and its inner ``_build`` are
``grant_guard.entry`` points, so a script reaching them through ``sys.modules`` is refused too. The agent calls
``angelo.auto_rig_propose``: it stores the markers found (keeping every one the person placed), leaves the person's
selection as it is, rigs nothing, names the guessed and doubtful markers (by id) for the agent to tell the person
which to check, and passes the finder's own notes on in a second report (a robe's legs, a facing assumed).
The person then opens :menuselection:`+ --> Rig --> Rig from Markers` from the chat bar, or Rig from Markers in F3.

**The agent's own markers.** ``angelo.auto_rig_propose(markers=...)`` also takes a JSON object of marker names
(``rig_auto_landmarks.MARKERS``: ``WRIST_L``, ``KNEE_R``, ...) to world positions ``[x, y, z]``: where the agent saw
a joint on a render of the character, or worked one out. They take the place of what was found or guessed, never of
a marker the person placed; the marker modal shows them hollow, to check, like any marker it did not find; the
plausibility rules judge them as they judge found ones. Wrong names or points are refused by name and store nothing
(``rig_auto_review.given_markers``). The stored markers are on the mesh as ``angelo_rig_markers``, in its own space,
for the agent to read back and compare with what it sees. The receipt names the markers placed where the agent said.
``rigging_wrapped_ops`` declares the proposal as the typed operation ``auto_rig_propose`` (its checks: no object
added, no armature changed, the mesh's data unchanged, no other object changed). Python the person runs themselves (the console, a background
``--python`` script, an add-on they installed) may still call ``angelo.auto_rig`` to build directly; its receipt
names the hollow markers it used unchecked. An agent writing its own metarig and calling ``pose.rigify_generate`` is
its own rigging, like any modelling it does.

**Hands and fingertip markers** (``rig_auto_digits``, ``rig_auto_fingers``, ``rig_auto_hands``).
Press **F** over either hand to frame it. Check the wrist, middle fingertip and four smaller rings.
An extended hand with four distinct shafts and a shorter thumb gets a measured fan. Successive cuts
across the hand separate the connected surfaces beyond the webs. The thumb identifies the index
side even on a rolled palm. The fitted knuckles and tips move with the wrist and middle fingertip
in both the preview and the build. An open ring remains unstored until placed. Drag it to override
the measured tip, with **M** for mirroring. Press **F** again to frame the body.

A mitten, a hand without five clear branches or a hand with over 60,000 vertices in the search
region uses the fitted reference hand. Check all fingertips on curled, crossed or partly fused hands.
A fingertip cannot create an independent finger where the skin is joined. The agent may propose
``THUMB_TIP_L``, ``INDEX_TIP_L``, ``RING_TIP_L``, ``PINKY_TIP_L`` and their ``_R`` partners.
The same human review and marker ownership checks apply.

**Default joint limits** (``rig_auto_limits``, ``rig_twist_ui``). Rig from Markers enables limits
on newly generated humans. Select the rig and open :menuselection:`Armature Data --> Joint Limits`.
**Use Joint Limits** bypasses or restores the generated bend limits, live twist limits and finger
coupling together. Each joint has an enable checkbox and editable local minimum and maximum angles.
Use **Twist Limits** for the body's separate axial ranges. Edits use Blender's regular Undo, animation
and save/load paths. The switch leaves stored values intact. Pose Body and Retarget retain their own
options for limiting requests. Previously saved rigs and imported armatures stay as they were.

* **Left Grip** and **Right Grip** close each measured hand with a keyable slider. Grip adds
  knuckle bend, finger curl and thumb opposition to the individual controls. **Grip Travel**
  in each hand section sets the endpoint. The build samples up to 16 closing steps on the
  actual skin and stops each hand at the last clear sample before a new triangle crossing.
  This is a starting pose. Retest contact after changing the mesh, the individual controls or
  the ranges. Existing crossings are excluded and contacts between samples can be missed.
  Calibration needs separated digits, a mesh with up to 150,000 vertices and up to 12,000
  hand triangles per side, and a viewport stack containing only armature deformation.
  Other meshes keep the joint limits and individual finger controls.
* Scale a finger master along its own Y to curl, and turn it to bend at the knuckle. The middle
  joint can curl to 110 degrees. **Tip Follow** sets how much the end joint follows the master,
  initially 0.67 for fingers and 1 for the thumb. Detail controls remain additive. The three
  joint ranges per digit come from ``hand_rig.DEFAULT_LIMITS``, with mirrored spread and separate
  thumb ranges. The local rotation limits see the combined master and detail pose.
* The palm control can fan the fingers outward by 15 degrees. Its inward stop starts at the
  fitted rest pose to keep the fingers from crossing. Edit the palm's Z range in **Joint Limits**
  to change either stop. The two hands have mirrored ranges. Each finger still has its own spread.
* The pelvis, chest, spine, neck, head, clavicles, palms, arms, legs, feet and toes have local
  ranges. Root and torso placement remain free. Each hinge's straight endpoint accounts for
  the bend in the fitted rest pose. The wrist and ankle are measured from the forearm and shin
  after Rigify blends IK and FK. Rigify's **IK Stretch** starts at zero and is separately editable.
  Rigify's own controls and the evaluated skin can diverge at a limit. Extreme poses still need
  review for contact, self-intersection and the character's style.
* Each foot keeps a shared hinge at the ball. It starts with 12 degrees of downward travel, 50 degrees
  upward, 12 degrees of twist and 6 degrees of side motion in either direction. These are editable animation
  defaults. In **Joint Limits**, expand **Left Arm and Leg** or **Right Arm and Leg** and edit the
  toe's X range. To raise the heel while keeping the toe pads planted, use the foot's IK heel
  control.
* **Toe Controls** appears in **Joint Limits** for each foot with five distinct toes. Key **All toes**
  for a shared gesture or key the five sliders separately. Negative values lift, zero returns to rest
  and positive values curl. The shared and individual values add before the joint stops apply. For
  example, set **All toes** to 0.4 and **Big toe** to -0.4 to leave the big toe straight.
  **Left Toe Limits** and **Right Toe Limits** expose separate stops for the base and tip of the
  big toe and the base, middle and tip of each smaller toe. **Use Joint Limits** bypasses the stops
  without turning off the animation. Check floor and toe contact when combining gestures.
* With limits enabled, Retarget projects an out-of-plane elbow or knee bend onto its permitted
  arc and shares the angular difference between the two segments. A reachable direction is left
  alone. A muted hinge or a customised off-axis range opts out. Retarget never treats a twist range
  or its on/off setting as a possible IK/FK switch.

**Individual toe fitting** (``rig_auto_toes``, ``rig_auto_toe_controls``). Rig from Markers looks for
five connected branches beyond the ball after the shared foot weights are in place. It checks each
side independently on the base mesh, using 50 to 12,000 vertices with at least half their weight
on that side's shared toe bone. Shoes, fused tips, ambiguous shapes, out-of-range vertex counts
and conflicting group or bone names can leave a foot with just the shared hinge. Check the build
report for the fitted sides. Existing rigs are unchanged.

The new joints inherit the common hinge. Only its weight is redistributed, with a transition across
the toe pads and a fixed seam at the webbing. Bone drivers and constraints run without Python at
playback. The ranges are editable animation defaults. There is no live collision solver. Game rigs
keep the shared left and right toe roles and bake the extra deform bones with the rest of the pose.

**Landmarks** (``rig_auto_landmarks``) come from the mesh alone, as a point cloud (the vertices, at most 40 000 of
them evenly through the list plus the outermost along each axis, and 60 000 points spread over the faces by area,
seeded) turned so the character faces -Y. The hand pass also examines local triangle connectivity. A single
mesh evaluation serves the landmarks and the mesh's signature. The standing gate is on
length and legs, never on width or depth alone (each extent between the 1st and 99th percentiles, so a prop held out
never counts). The shin band's separate leg-sized cross-sections are counted (cells of 0.02 of the height joined
within two cells, so one shin's hollow ring of samples is one section; a section wider than 0.25 of the height, a
gown's hem or a lying body's slice, is no leg). Two legs are two sections that part into two compact legs and part
again at the ankles. Three or more (four legs, or two and a tail crossing them) open with every marker to check (the
``upright`` rule), however long or tall the body: a horse, dog, deer, cat, cow, giraffe and bear in every facing
(``rig_auto_shapes.QUADRUPEDS``). Legs that touch at the shins read as one section. A body more than 2.5 times longer
than tall without two legs and on fewer than three is lying, a Y-up import lying along Y or X, and is refused
(``not_standing``) saying to stand it upright, Z up; one longer than tall that is not that long opens with every marker
to check. Two legs at the shins that do not part at the ankles (one is a tail) are doubted the same way. A ball gown is
deep but not longer than tall, and wings or a tail held back reach past the height on a character standing on two
legs, so its markers open as usual (``test_native_rig_auto_standing``). A body lying on its side with its arms spread
has a standing body's extents; the finder's "no two legs" note reaches the receipt instead. Known limit (Owed): a body
lying on its back with a long tail held straight up is no longer than tall; where its tail passes for a leg the
ankles give it away (doubted), but where no two legs show at all it reads like a gown, and only the finder's notes
reach the receipt. The plausibility rules still flag most of its markers (13-14 of 24 on the recorded shapes), so the
modal opens them hollow and an unmoved second Enter asks again; Esc cancels, and a build is one undo step. The
outcome per shape is recorded in ``test_native_rig_auto_standing``. The legs and feet decide the facing: the
shins part into two legs, forward is square to the line between them, and it is the side each foot reaches furthest
past its own shin (no clear answer means -Y, with a note). The finder keeps the measured turn for diagonal stances.
The receipt still names the nearest axis. If the limb is bent, the finder fits two centre lines through consecutive
cross-sections between shoulder and wrist or hip and ankle. Their intersection gives the elbow or knee when the
change of direction is clear and both sides have enough samples. Straight or ambiguous limbs use the proportions
below. The fitter reduces small sideways offsets from the line between the limb endpoints, preserving depth
and the position along the limb. This keeps a slight measuring error from turning a knee or elbow sideways.
The shoulder sits under the deltoid cap at a depth estimated from the upper arm. Placed markers take precedence.
The front silhouette and cross-sections give the groin
where the legs part; each leg followed down from it (hip joint 0.055 of the height above the groin; ankle where the
leg's front-to-back depth has grown half way from the shin's to the foot's length, the middle of the foot's rise;
heel, ball at 0.7 of the foot, toe endpoint on the forefoot's centre line, knee half way). Each arm is
followed in from its furthest point until its
outline jumps into the trunk (the shoulder joint), the fingertips then the point furthest along the arm, the elbow
at 0.42 of shoulder to fingertip and the wrist at the narrowest cross-section between 0.62 and 0.86 (else 0.755:
Drillis & Contini 1966); the head top, the neck where the head joins it, the neck's base at the top of the
shoulders, the chin. At the top of the neck, the nape and neck width keep a dense mouth interior
from pulling the head pivot forward. Every guess (a robe that hides the groin, a wrist with no narrowing, a leg with no foot) is a
note.

**The marker modal** shows the landmarks as markers joined like a stick figure, in the front orthographic view,
framed so the whole body and its arms fit at any region shape and lens, clear of the hint's band at the view's bottom
and the Library's search pill at its top; F's framed hand keeps the same bands (``rig_auto_review.fit_view``; the view
is restored after). Drag a marker to move it in the view's plane at its depth; markers on one spot take turns on
repeated presses (Blender's select-cycle). Orbit, pan, zoom and the numpad views work as always, so a side view sets
depth. **M** mirrors left and right (on at the start), **R** finds the markers again, **Enter** builds the rig,
**Esc** or right click leaves with nothing changed. Keys count only with the pointer over the view (with it over the
chat, they are the chat's), and Enter builds only after the person's own pointer moved or pressed in the view, so a
Return typed for anything else never builds; with the pointer away, the hint says to point at the 3D view for the
keys. A mesh removed or shrunk while it is open ends it with a message. The modal ends with its file and its view:
``cancel`` and a ``load_pre`` handler end the session on New File, Open or a closed window, and a view closed or
joined ends it, so it never stays "already open". On Enter the markers go and "Building the rig…" is drawn (and set
in the status bar, with Blender's progress) before the build holds the window; the hover label stays inside the view.

**Whose markers.** The markers are kept on the mesh (``angelo_rig_markers``) in the object's own space, so they move
with it, with the evaluated mesh they were placed on (``angelo_rig_markers_mesh``: vertex count and bounds). The
markers the person moved are recorded, on their Enter, in the grant authority's ledger in C (``rig_markers_checked``,
per object and marker), which no agent script can write, and come back solid next time; any other stored marker that
is not where it is found is shown to check, and an edit of the mesh makes them all to check again. Provenance is
recomputed each time, never read from a property a script could set.

**The fit** (``rig_auto_fit``) moves each metarig bone with its part of the body: the limbs joint to joint, the
torso, neck and head by the similarity that takes the metarig's own joints onto the measured ones (the spine's curve
kept), the face stretched to the head's measured width and depth, the hands and fingers with the
wrist-to-fingertip line; the head's base moves with the Chin marker and the pelvis with the Groin marker, as far as
each was moved from where it was found, so every marker shown drives the rig. When the fitter has the chin
and crown, it keeps the face upright in the character's frame. A sloping neck can then turn the head without
moving the eyelids at rest. Rigify reads an elbow's or knee's
bend direction from the chain, so a limb straighter than
half the metarig's bend gets that bend. Roll axes turn with their bone.

Rigify must be on to build the rig. The person's Rig from Markers turns it on in Preferences (Add-ons) when it is off, as
they would there, and its report says so. An agent script's Rig from Markers never changes a preference: with Rigify off it
is refused, saying Rigify must be turned on (as 2.0.0 refuses a script any preference that widens what Angelo may
do, ``grant_guard.setting_allowed``).

**Refused first** (``rig_auto_skin.refusal_code``, by the modal before it opens and by the build): not a mesh; a mesh
linked from another file or a library override (make it local); mesh data other objects share (rigging would change
them: Make Single User); an Armature modifier, with or without a rig; a parent that is an armature (it already follows
a rig: clear the parent).

**The mesh never moves.** Skinning parents it to the rig keeping its place; a mesh that had a parent (an empty, a glTF
or FBX root) gets that parent back, and the rig and its metarig are parented under it too, keeping their places, so
moving the parent moves the character whole; the receipt says so. The build checks the mesh's world placement after
skinning (``moved``): a change is an error, never a rig that looks right and is wrong.

**Skinning** uses Blender's automatic weights; where they leave vertices unweighted (heat weighting fails on meshes
that are not closed) the weights come from a stand-in through Data Transfer, nearest face interpolated, onto the
deform bones' groups only. The stand-in is the mesh as evaluated (its modifiers applied, no shape keys, its own data),
voxel remeshed at the character's height over 560 in world units, so an unapplied object scale (a centimetre FBX at
0.01) changes nothing, and never more than 2240 voxels along any of its axes. The stand-in is then removed.
Remaining gaps use distance to bone segments in world units. At knees and elbows the two adjoining deform
segments share a smooth transition across the joint, scaled by the limb's thickness and capped at the shorter
segment's length. It affects only vertices already weighted mainly to that pair. Around each shoulder the
fitter blends nearby weights in space and favours the torso below the joint. At shoulders and hips,
``rig_auto_transitions`` smooths the share of weight carried by the limb along mesh edges, keeping the
relative weights of its twist bones. At the neck it eases rotation across the two neck segments and the
head, fading jaw influence towards the collar. These adjustments run during the build. They add no
playback handlers and leave existing rigs alone. Across the ball of each foot
the weights follow the fitted toe axis. The transition is centred on the ball. A thick pad can
widen the transition up to the first quarter of the toe segment, leaving room for individual toe joints. On skin mainly
weighted to the foot and toe pair, the foot takes the toe's share behind this transition to
keep the arch still. These are rest-pose weights.
They cannot prevent every collision during animation. The final skin uses Preserve Volume and up to four
normalized deform weights per vertex. A useful check is to bend an elbow past a right angle and look at the
inside crease and the outside arc.

**The person's
vertex groups stay**: only groups named for the rig's deform bones are written, and a group of the person's with
such a name has its weights kept and put back if the build fails. A build that fails after Rigify ran removes
everything it made and puts the mesh's groups and weights, modifiers and parent back (a cancelled operator gets no
Undo step). Each built-in step's failure (a shape-keyed or shared mesh, say) is a translated message naming the step,
never a Python error. Visible meshes inside the character's bounds that are separate objects (a head, eyes, hair,
clothes) are named in a second report as left out: join them first (Ctrl+J) or parent them to the rig's bones.

Validation
==========

* Host (``test_native_game_rig_names``): the plan on rigs shaped the ways real rigs differ (two-, three- and five-bone
  spines, one- and two-bone necks, no clavicles, no root, a root of another name, twist bones, DEF under ORG, a prop
  named like an engine bone): every Mannequin name under its Mannequin parent, fillers deform nothing, runs spaced
  between their ends, Godot's Root, Unity's none.
* Background suites: ``test_blender_retarget`` (unlike rigs, T/A pose, facing, root motion modes, feet slide, planted
  feet), ``test_blender_game_rig`` (NLA isolation, the prop name, mesh copy placement, the collection, all three
  engines' rig checks, clips with an existing track, Unity's FBX set, the multi-strip refusal),
  ``test_blender_root_motion`` (Euler-keyed walks: in place with a root, on the root with a prop, reruns, yaw),
  ``test_blender_ik_controls`` (rest unchanged, reach, poles, the IK/FK snap, retargeting onto the controls, the
  driven-limb refusal, a hidden armature).
* Full-body pose: host (``test_native_body_ik_solve``: an adult in T and A pose and a chibi; lengths, pinned feet,
  knees forward, out of reach reported, joints off every path rigid, no pins, determinism; ``test_native_body_ik_limits``:
  elbow, neck and chest-branch cones, wide limits change nothing, the centre of mass over two feet and one on far
  reaches forward, sideways and back, a balanced pose unchanged) and background (``test_blender_body_pose``: two
  unlike rigs, a hand past the arm's reach, feet planted, rotation modes kept, balance on a far reach against the
  same pose without it, the elbow's fold within range; ``test_blender_body_pose_r1``: R1's result kept on every case
  the reviews raised, or the stated property where Pose Body differs on purpose).
* ``test_blender_rig_auto_body_motion`` checks the evaluated skin on two bundled bodies from head to toes.
  It exercises individual controls and both ends of the joint limits. The eight sequences cover a
  planted-foot squat, elbow and knee bends through 120 degrees, an arm raise, a stride, a torso turn,
  outward palm spread, toe bends in both directions and an IK heel lift. It measures individual toe
  tips and checks for movement under the arch and sliding during the lift. Surface checks exclude intersecting pairs
  already present at rest and track touches within one float32 step at body scale separately.
  The report lists larger contacts under ``unresolved`` only when the original gap, neutral gap,
  penetration and error of fitting a single rigid motion to both triangles all fit within the measured
  neutral skin displacement. The suite fails if that displacement reaches 0.001% of body height.
  Another 22 motions include nods, side bends, shrugs, carrying poses and steps on both sides.
  Across all 30 motions the suite flags edges shorter than one quarter or longer than three times
  their original length. These are screens for severe distortion. Inspect the creases in motion as well.
  It checks all 52 expression keys for movement outside the head and neck and evaluates ten
  expressions through a head turn on each rig. Run with
  ``--include test_blender_rig_auto_body_motion`` in the native suite runner. Set ``ANGELO_QA_BODY_PREVIEW=1``
  to save evaluated pose arrays or ``ANGELO_QA_BODY_PREVIEW=render`` for Workbench frames as well.
* ``test_blender_rig_auto_motion`` checks both hands on two bundled bodies, using labelled skin regions
  independent of the geometry finder. It checks single-digit movement, side bends, combined turns,
  IK and FK, a 65-frame close and release, contact between finger surfaces and reopening a saved pose with scripts disabled. Set
  ``ANGELO_QA_HAND_PREVIEW=all`` for Workbench frames on a graphics-capable host.
  ``test_blender_twist_limits_gui`` checks the panel, Undo of finger and toe ranges and restoring
  the skin after a toe slider edit.
* ``test_native_rig_auto_toes`` checks rotated, mirrored and reordered forefeet, joined shoes,
  missing tips and disconnected trim. ``test_blender_rig_auto_toes`` checks a separate realistic
  foot and both feet on two complete characters. It samples big-toe lift, simultaneous curl,
  opposing motion and individual lifts. It records changes in triangle contacts, checks for new
  intersections between previously separate skin regions, and measures edge stretch and arch drift.
  On the standalone foot it checks each triangle pair. It also tests keyframes, edited stops,
  reopening with scripts disabled and Unity, Unreal and Godot game-rig bakes. Set
  ``ANGELO_QA_TOE_PREVIEW=1`` for pose arrays or ``ANGELO_QA_TOE_PREVIEW=render`` for Workbench frames.
* Rig from Markers: host (``test_native_rig_auto_landmarks``: standing characters built from known joints, every landmark
  within 3% of height and the facing right, on development shapes, three seen sets (each ran once before the rules
  last changed) and held-out shapes fixed after the rules passed and before any run of them;
  a robe's groin is a note; ``test_native_rig_auto_fit``: Rigify's metarig fitted to its own landmarks is unchanged,
  a similarity of them moves every bone the same way, chains land on the joints, a straight limb keeps the bend, a
  missing landmark is refused, Chin and Groin move the head's base and the pelvis, moving any marker moves a bone;
  ``test_native_rig_auto_review``: correct bodies have no doubtful marker and each kind of misplacement is named, the
  view fits any region shape, stacked presses cycle, both invokes refuse agent code first and the builder is an entry;
  ``test_native_holding_tool_confirms``: no holding tool commits on a key an agent's opening could send) and
  background (``test_blender_rig_auto``: the rig check's role map finds every body role within 3% of height on a
  development and two held-out characters, the skin follows the rig, the remeshed stand-in, a placed marker wins,
  refusals and a failed build leave nothing; under the real ``grant_guard.agent_script()`` Rig from Markers, its invoke and
  the builder are refused and a proposal rigs nothing; stored markers move with the object, an agent's marker is to
  check and cannot be recorded as the person's, a proposal keeps the person's, an edited mesh makes them to check).
  GUI: ``test_blender_rig_auto_markers_gui`` (in Director: F3 opens framed between the hint and the Library pill,
  every hint and marker label translated in the Arabic and Japanese runs, an unarmed Enter and an Enter over the
  chat build nothing, Esc, Edit Mode, a non-mesh, an agent's invokes, the + menu route, an agent's marker to check,
  hover, drag with and without mirroring, stacked presses cycle, Enter warns once with a hollow marker left, Enter
  builds and records the person's moves). ``test_blender_rig_auto_inputs`` (background), each class on a shape it was
  never developed on: a character under a turned, moved, scaled empty rigged where it stands with the mesh and rig
  under the empty, the skin following the rig and the empty carrying both; a bone parent, an empty Armature modifier
  and shared data refused with nothing made; two groups of the person's and their weights through the stand-in and
  through a failed build (a deform-named group's weights back too); object scale 0.01 and 100 through the stand-in in
  bounded time; shape keys kept (stand-in and automatic weights); a separate part named as left out. Host
  ``test_native_rig_auto_inputs``: the refusal classes, the voxel at any scale and the per-axis cap, every shape stands
  and lying bodies are refused, a four-legged one opens with every marker to check (``test_native_rig_auto_standing``:
  bare, in a gown, with wings or a tail each shape stands; seven four-legged bodies in every facing, narrow stances
  and bodies no longer than tall included, are doubted and never refused), the vertex cap keeps the extremes, every code raised has its own message, and the modal's cancel, load_pre and closed-view ends. The plausibility rules' evidence (the reviewer's independent bodies as
  development, a held-out set frozen before its one run: every misplaced marker flagged, about 6% of correct ones
  flagged, mostly hands of bodies turned 15-20 degrees off a cardinal facing) is in the lane's notes.
* End to end: ``test_blender_rig_auto_engine`` (background): on two characters the rig_auto suites never built (a
  chibi facing +X, a long-limbed body facing -Y), Rig from Markers' rig weights every vertex, a walk from an unlike rig
  (other names, T pose, clavicles, no root) retargets onto it with every limb within 12 degrees and the skin moving,
  the source unchanged; game rigs for Unreal, Unity and Godot pass their engines' rig checks with one root, and the
  Unreal rig's clips export one per baked action. Each step's time is recorded.
* Loose parts (``test_native_rig_auto_body``): ``rig_auto_body.parts`` is linear (a few lowest-label passes, then
  union-find: a 160 000-vertex tube in random order about 1 s, was 24 s) and the voxel stand-in keeps every part a
  deform bone passes through, and the largest (``bone_pieces``): one speck no bone passes through made heat
  weighting fail for every bone at once.
* The live trial's character (``rig_auto_shapes.LIVE_HELD_OUT``) is built by nothing else, so its first run is the
  trial's; ``heavy_a30_py`` moved to the seen set after its live run drove the Hips tie rule.
* Owed: real rigs held out from development (frozen manifest before the first run), the engine imports
  (``skeleton_engine_e2e``) with root motion and clips.

Owed
====

* The agent runs the rigging operators in its scripts today, as the ``feature_guide`` entry "rigging" tells it. Their
  typed operations (declared in ``rigging_wrapped_ops``; their time bounds are the Linux VM's, provisional, until
  Mac 1 and the Windows VM measure them) reach the agent once the wrapped-operation runner calls them, gated by
  held-out scenario runs on Opus 5.5 and GPT 6.1 Sol with identical grading. Condition for that runner: the retarget's
  ``too_long`` gate keys on ``grant_guard.script_running()`` (``retarget.py``), so the typed ``rig_retarget`` must run
  inside the agent's script scope, or its declaration must carry the cost hook (``price``) the runner adds, before it
  reaches the agent; otherwise an agent retarget onto a driven rig skips both price checks.
* Rig from Markers: the face's eyes and jaw from the head's front (the face lane's shape-key rig is separate), seated or
  crouching characters, a character of several meshes rigged together (today the separate parts are named as left
  out), a body lying on its side with its arms spread (refused today only through its note), a body lying on its back
  with a tail held straight up where no two legs show (only its notes and the plausibility rules warn), a character in
  a floor-length robe with wings spanning past 2.5 times its height (refused as lying), and real held-out meshes
  (CC0 characters, generated meshes) graded by landmark error: every landmark claim rests on built bodies until then.
* A filler whose only bones below are other fillers (a rig with clavicles' children but no neck) is placed at the
  origin; no tested rig has that shape.
