.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

#################
Motion from Words
#################

Describe what a character does, step by step ("a person walks to the door", "then waves with the right hand"), and
the motion is made on this computer and put on the person's own rig as a new action. The motion model is NVIDIA's
Kimodo (controllable kinematic motion diffusion, SOMA skeleton); 2.1.0's role-based retargeting carries it onto any
humanoid armature whose limb bones take keys directly: Mixamo, a game engine's mannequin, a VRoid or hand-made rig,
Angelo's IK rigs. A generated Rigify rig takes it on its own controls, in the IK or FK modes it is in (`Control
rigs`_); a control rig Angelo can't work out is refused while the motion is being made, before anything changes, with
what to do: animate its deform-only game rig (Rig > Make Game Rig), or bake its controls first.

And **in-betweens**: key the character's pose at two frames and NVIDIA's MotionBricks makes the motion from one to the
other, put between them in the character's own animation (`In-between`_). It runs on the processor, on Windows,
Linux and Apple silicon Macs.

Angelo 2.2.0. Status: both are proven in the running app with the real models (`Measurement`_): motion from words on
an NVIDIA T4 with the real text encoder, in-betweens on the CPU.

.. contents::
   :local:

Where to find it
================

* Chat bar :menuselection:`+ --> Rig --> Motion from Words…` and F3 > Motion from Words (``angelo.ai_motion``): the card
  (`The card`_) on the selected rig, or the rig of the selected mesh.
* Chat bar :menuselection:`+ --> Rig --> Pose Connector…` or F3 > Pose Connector
  (``angelo.motion_combo``) opens the `Pose Connector`_ panel. You can also find it under
  **Character & Groom** in the Studio command palette.
* Chat bar :menuselection:`+ --> Rig --> In-between…` and F3 > Fill an In-between (``angelo.ai_inbetween``): the
  in-between card on the selected rig, with the keys around the playhead.
* **The agent**: ``angelo_job_start`` with ``kind: MOTION`` (`The job`_), ``between`` for an in-between.

Pose Connector
==============

Select an armature or a mesh bound to it. Open **Pose Connector** and place the playhead at the start
of the shot. You can leave this panel beside the character while you pose it. No model or account is required.
Begin with the two poses that define the movement. Add poses only where you want to direct the path or
timing more closely. **Connect Poses** interpolates the controls. AI generation is a separate choice per gap.

#. Enter Pose Mode and use the rig's own controls, including IK targets and poles. Choose **Capture Pose**.
   You can change the controls and capture again on this same frame. Each capture stores the control
   values in the draft. With Auto Keying on, moving controls can also key the current action.
#. To move through the scene, move the rig's root in Pose Mode or the armature in Object Mode between captures.
   The panel shows changes to armature location along each local axis. Moving both adds both motions.
   Plan each foot contact with the IK targets. Moving the rig alone carries the feet with it.
#. Drag the thumbnails to reorder poses. Select one and use **Recall** to put it back on the rig.
   On an unchanged connected take, **Recall F …** also goes to that frame so the camera follows the pose.
   While editing a draft, **Recall** leaves the playhead where it is.
   Adjust the controls, then use **Replace**. **Duplicate**, **Remove**, **Undo Edit** and **Redo** edit the sequence.
#. Select a destination pose. **Travel time** sets the frames from the previous hold to this pose.
   **Flow** uses clamped Bézier handles, **Ease** slows at both ends, **Linear** keeps an even rate on
   each channel, and **Step** holds the previous pose until the change. Under **Edit pose**, add a hold
   or move the sequence start to the playhead with **Start Here**.
#. **Connect Poses** creates an action with pose markers and editable curves grouped by bone.
   **Play Take** previews the range. Choose **Edit Poses** to revise the sequence. The previous action
   stays available. On humanoids you can also add effects and a camera in a separate collection.
   With effects off, **Refine Gap** opens MotionBricks for the selected transition of 0.57 to 1.9 seconds.
   Model setup and generation are separate choices.

For **Flow** transitions shorter than the model minimum, **Connect Poses** uses the feet in your
two poses to estimate which leg carries the weight on supported Angelo IK rigs. It keys the
foot controls and adjusts the hips for reach. These generated keys do not add poses to the strip.
Use **Linear**, **Ease** or **Step** for direct interpolation without this contact pass.

Connect before saving the file. To resume, make the connected action active and choose **Load Action Poses**
in a fresh panel. This samples only the saved poses, even after generating motion. For a local change, use
the gap tools below. **Connect Poses** rebuilds the entire sequence from the poses and keeps the old action.
The connector keys local bone transforms, numeric pose-bone properties and constraint influences.
It also keys armature location on axes that moved or were already animated, in the parent's coordinates.
The rig evaluates its own constraints. Object rotation, scale and external constraint targets are separate.

To adjust travel, poses and foot placement in a game, select the connected rig and choose
**File > Export > Procedural Motion (.zip)**. See :doc:`engine_export` for Unity, Godot and Unreal setup.

Revise one transition
---------------------

Select the pose **at the end** of the transition. The gap starts after the previous pose's hold.
On a connected take with effects off, the panel offers two ways to direct that gap.

* On a compatible humanoid, use **Refine Gap** to fill a supported interval with MotionBricks. Confirm
  the frame range. **Reroll Gap** requests another variation of that interval, keeping the end poses,
  the motion outside them and the previous action. **Edit Gap** goes back to the same pair of poses.
* For a specific correction, move to a whole frame strictly inside the gap and pose the rig. Choose
  **Key Pose at F …**. This keys the current controls in a copy, retains existing keys on other frames
  and splits the transition at that frame. Select the new pose to work on the first half or the original
  destination to work on the second half. Each half has its own duration check. Short intervals can
  still be keyed and played. In a draft, **Insert Pose at F …** splits the timing before you connect.

To change a detail on a generated take, key the pose in the panel so the connector remembers the new
boundary. A key inserted in the Graph Editor alone does not add a pose to the strip. Turning off Auto
Keying while posing avoids changing the active action before you create the copy.

The agent can connect existing action frames with ``angelo_job_start``, ``kind`` set to ``MOTION``, the rig's
handle as ``target`` and a ``combo`` such as
``{"poses":[{"frame":1},{"frame":30,"gap":16,"ease":"EASE","hold":5},{"frame":1,"gap":20}]}``.
Supply at least two frames in playback order. Repeats and reversals are allowed. Travel defaults to the
positive source frame difference or 12 frames. The first source frame sets the start unless ``combo.start``
is given. Valid easing values are ``FLOW``, ``EASE``, ``LINEAR`` and ``STEP``. Optional ``combo.effects``
entries are ``TRAILS``, ``ECHOES``, ``ACCENTS`` and ``CAMERA``. The receipt lists the action, range,
channels and pose markers. To vary one existing gap, use a separate ``MOTION`` request with ``between``
and the next ``seed``. The GUI suites are ``test_blender_motion_combo`` and ``test_blender_motion_gap``.

Who can run it
==============

The model runs on the person's own NVIDIA GPU; nothing about the scene or the words leaves the computer. The one
capability check (``motion_capability``) decides, and below the bar the card says what is missing, in plain words,
with no download and no degraded mode (the maintainer, 2026-10-24):

* Windows or Linux on x86-64 with an NVIDIA GPU of compute capability 7.5 or newer (RTX 20-series, T4 and newer),
  6 GB of video memory and a driver new enough for CUDA 12 (525.60 on Linux, 528.33 on Windows);
* the text encoder (an 8-billion-parameter model) runs on the GPU when it has 20 GB, otherwise on the CPU, which then
  needs 32 GB of system memory;
* the download's size plus the runtime plus 2 GB free on the motion folder's disk.

A Mac has no local Kimodo in 2.2.0 (NVIDIA ships it for CUDA only, and the encoder alone needs 16 GB). The card says
so. Running the worker on the person's own NVIDIA PC, paired over the network, is the planned Mac route.

**In-betweens** need no GPU: ONNX Runtime on the CPU, on x86-64 Windows and Linux and Apple silicon Macs on macOS 14 or
later (Arm Linux is not offered: the private Python is x86-64 there) (ONNX Runtime's Mac wheels), with 8 GB of memory.
One in-between takes 40 to 60 ms on a cloud vCPU (25 ms on a T4 GPU, measured 2026-11-27), so a GPU build would save
nothing a person notices and would need CUDA 13 drivers (PyPI's onnxruntime-gpu); there is one CPU runtime everywhere.

Models and licences
===================

Nothing ships in the installer. The person downloads on the card after accepting each licence; the card shows each
licence's name, a one-line summary, Read (its full text), the size, and "Built with Meta Llama 3". A licence's
checkbox accepts only while it, its name and its summary are wholly in view (the card kit's whole-only controls,
``disclosure_gate``): partly scrolled away or under a side strip it is drawn unavailable; where no window at this
size can hold the group, the card says "Enlarge this view to accept the license." Known limit (2.2.0): at 4x in a
small view a licence that base showed clipped (and acceptable) is withheld with that hint; a layout that scrolls the
card's buttons with its licences in every fallback is a 2.3.0 item.

============================================  ==========================================  =======================
Model                                         Licence                                     Commercial output
============================================  ==========================================  =======================
Kimodo-SOMA-RP-v1.2 (NVIDIA)                  NVIDIA Open Model License                   Yes; NVIDIA claims none
Meta-Llama-3-8B-Instruct (text encoder base)  Meta Llama 3 Community License, AUP          Yes (under 700 M MAU)
LLM2Vec adapters (McGill NLP)                 MIT                                         Yes
MotionBricks-SOMA-RP-v1 ONNX (NVIDIA)         NVIDIA Open Model Agreement                 Yes; NVIDIA claims none
============================================  ==========================================  =======================

Never offered: Kimodo-SMPLX-RP (NVIDIA's internal research licence forbids production use and distribution), the
SEED and G1 checkpoints, and MotionBricks' sample clips (an evaluation-only licence).

The mirror
----------

Every file is an exact copy of the upstream file at a pinned revision, served from Angelo's download domain:
``https://downloads.angelo.studio/models/<model id>/<revision[:12]>/<upstream path>``, each folder with ``LICENSE``
(the licence's full text), ``NOTICE`` where the licence asks for one ("Licensed by NVIDIA Corporation under the NVIDIA
Open Model License"; Meta's notice and "Built with Meta Llama 3") and ``SHA256SUMS``. Objects are immutable. Every
file's size and SHA-256 are also pinned in the app (``motion_models``): a model whose files aren't all pinned is not
offered. ``scripts/angelo/publish_models.sh`` makes the mirror: it checks each file against upstream's own record
(the pinned digest, or Hugging Face's LFS SHA-256 or git blob SHA-1), refuses a folder without its LICENSE or NOTICE,
uploads with ``If-None-Match: *`` and downloads every object again over the public domain to compare. The Hugging
Face token goes only to Hugging Face's own host: a redirect to another host (a gated file's signed CDN address) is
followed without it. It reads its
credentials from the environment only, so it can run where the upload is fast (the 15 GB Llama 3 folder was made on a
cloud VM, its credentials sent over ssh's standard input into the process environment, never onto a command line or
into a file); the gated repository needs a Hugging Face account that Meta approved.

Download
--------

``motion_install``: the files land in Angelo's motion folder (``<Angelo's user folder>/motion``, beside its version
folders so an update keeps it; ``ANGELO_MOTION_DIR`` overrides), laid out as a Hugging Face cache with each model's
``refs/main``, so the worker loads them offline with upstream code unchanged. Downloads resume, and a file is kept
only when its size and digest are the pinned ones. The record notes which licences were accepted and when. Agent
scripts can't write the motion folder (the runtime runs Python from it): it is registered at startup and listed as
write-only for scripts, as the updates folder is.

One setup per pack runs at a time for the whole app (``motion_setup``): the models, then the runtime, on one worker
thread. A card closed and reopened adopts the setup already running instead of offering a second download, and a lock
file (``<pack>.setup.lock``, the process id inside, taken with exclusive create) keeps a second Angelo from racing it;
a lock whose process is gone is taken over. **Remove Models** (on the card, after a confirmation) stops the pack's
workers and deletes its models and its runtime, then checks the machine again, so a broken runtime can be set up anew.
Closing Angelo or turning the add-on off stops every setup and worker.

The runtime
-----------

``motion_runtime``: Angelo's private Python (python-build-standalone CPython 3.12.16, its archive pinned), the packages
from a hash-locked list per platform (``motion_runtime_kimodo-<platform>.lock``, made with ``uv pip compile
--generate-hashes`` from ``motion_runtime_kimodo.in``; ``pip --require-hashes --only-binary :all: --no-deps``, from
PyPI and download.pytorch.org, so no file passes through Angelo's servers) and NVIDIA's Apache-2.0 ``kimodo`` source at
a pinned commit, unpacked from its pinned archive (no build step). The interpreter is vouched for as a program before
it starts. pip fetches the locked wheels into ``wheels/`` first (60 s per connection, 5 retries; a retry fetches only
those still missing, with a count on the card), installs them offline (``--no-index``), imports the engine's main
packages to prove the install, records it and only then deletes the wheels. pip never reads the person's own pip
configuration (``PIP_CONFIG_FILE`` is the null device), and every step can be stopped.

pip and the worker get an allowlist of Angelo's environment (``essential_environment`` plus ``motion_engine.CHILD_ENV``:
the system's own variables, the temp folders, the proxy, ``CUDA_VISIBLE_DEVICES`` and a CA bundle the person set for
pip; on Windows names match whatever their case and are passed upper-case, elsewhere exactly), never Angelo's tokens
or its bundled Python's paths. MotionBricks has its own, smaller runtime
(``motion_runtime_motionbricks-<platform>.lock`` from ``motion_runtime_motionbricks.in``: ONNX Runtime and NumPy, ~640
MB installed, 10 s on a cloud VM), the same way.

In-between
==========

The worker uses ``seed`` to select model inputs. Zero uses the nearest native duration with full context.
Successive seeds try nearby durations within four model frames, then shorter windows of follow-through
after the target. The target itself and all four lead-in poses stay fixed. The clip rate fits the original
scene frames. This finite set cycles, and different inputs can produce similar results. On a connected
take the action remembers the last seed for each filled gap, including across save, reopen and Undo.

``between`` [from, to]: the character's pose at ``from`` and at ``to`` (scene frames 0.57 to 1.9 s apart, what one
MotionBricks generation spans) and the motion between them. It goes on rigs whose bones carry their own keys (FK, with
or without Angelo IK on them) and on rigs moved by their controls (IK, or a control rig such as Rigify, the kind
Angelo's auto-rig builds; "In-between on a control rig" below). Motion from Words works on both.

1. **Poses to SOMA.** The character's animation is carried onto MotionBricks' SOMA skeleton by role
   (``motion_poses.world_poses``, the inverse of how motion comes back) and read at four poses up to ``from`` (the
   motion so far, at 30 per second) and four from ``to`` on. Each arm's and leg's bones reach the model with their
   turn about their own length set from the limb, not from the rig (``motion_poses.canonical_twist``: the elbow's or
   knee's hinge square to the bone's rest direction and the model's facing; no joint moves): an IK rig's solve leaves
   a thigh twisted tens of degrees where an FK rig has none, and the model, reading joint turns, made another motion
   of it (a hand-built IK rig's in-between settled 7.5 cm into the floor where its FK twin settled 2.4 cm). SOMA's
   rest pose is NVIDIA's runtime skeleton
   (``soma_base_skel_minimal_no_root.usd``, Apache-2.0) with each joint's rest orientation: the model's rotations are
   world orientations of those joints, so a rotation "from rest" R is the model's ``R @ SOMA_ORIENT``. Checked against
   the model's own position output: within 2 cm on the trunk and legs, a few cm at the hands (the network's position
   head disagrees with its rotations by its arm proportions; the motion is rebuilt from the rotations, as NVIDIA's
   engine does).
2. **The worker** (``motion_worker/motionbricks_worker.py`` with ``motionbricks_pose.py``, NumPy over ONNX Runtime) is a
   port of NVIDIA's SOMA engine (TensorRT only upstream): heading alignment, the seven input tensors, the token count
   whose length is nearest the gap (the clip's fps set so its ends fall exactly on the two poses; Blender sets it
   again from the scene's rate, ``job_motion_spec.fit_to_gap``, since a whole number of model frames can end a scene
   frame short at 60 fps), decoding, endpoint
   correction, then **foot locking**: on each contact stretch the ankle holds its place by a two-bone solve and the foot
   its orientation, fading in and out over three frames, the two ends untouched. ``model_foot_slide`` reports what is
   left.
3. **Into the character's action.** Its planted feet first come down onto the floor (``settle_on_floor`` pinned: the
   model plants a joint's width above its own floor; the shift eases in over 0.25 s from each end, so the ends stay the
   person's poses; the receipt's ``ground.settled``). The clip is retargeted onto the character with its feet planted
   (``motion_plant``, below) and only the frames strictly between ``from`` and ``to`` of the channels it keys replace
   the character's keys there, in a copy of its action. Each channel meets the character's own curve exactly at both
   frames (the difference fades across the gap; an Euler angle by whole turns, a quaternion's sign first) and gets a key
   at both. Nothing outside the gap plays differently (``motion_seam``): each end's outer segment is kept exactly (its
   handles as they were, or the original curve split at the end where it had no key, the touched handles made Free).
   The neighbour's opposite handle is kept too. If smoothing changes more distant handles when the curve
   updates, Angelo restores and checks them, including on an action with earlier fills. This also applies
   to a reroll. Equivalent whole turns and quaternion signs are accounted for on the far side of the gap;
   where nothing is keyed outside an end, its extrapolation is kept (Constant holds the end's value; for Linear the
   end key becomes Bezier with its outer handle on the original line, and a Linear end key starting the gap keeps its
   segment straight with thirds handles), at the curve's own first and last keys too, kept or not (a Linear last key
   takes its slope from the key before it, which the gap may replace); each is sampled again after (100 frames
   beyond each end), the job refused if it moved; a channel with an F-Curve modifier is refused (its keys can't
   hold values the modifier then changes). A channel the character never keyed holds its unkeyed value there, read
   before retargeting (which writes the rig's values as it bakes) and restored after.

   With both Angelo leg IK chains fully active and independent foot controls, a final pass evaluates the
   merged action including armature travel. It holds the ankle and foot orientation in world space during
   each model contact, eases corrections through the swing and shifts the hips for reach. Boundary poses
   take priority over conflicting contacts. This pass requires a uniformly scaled rig and directly
   writable controls. The final checks measure the evaluated rig using its transform at each frame.
   The original action is kept (named in
   the receipt; as Motion from Words keeps one, never writing linked data). The fill is absolute poses, so it goes into the action's bottom layer whatever layer is
   active (``motion_layers``), and only while that layer is all that plays: it plays (not muted, influence above 0,
   soloed or nothing soloed; only layer index 0 is read raw, as Blender evaluates layers) and no other playing
   layer keys the character. A new, empty layer (Add Layer makes one active) changes nothing; a layer with keys of the
   character's would add to the fill (an Offset layer counted twice), so the job refuses until the layers are merged, at
   admission and again before it writes. Layered authoring is on in 2.3.0: the work copy's starting values read only
   the layers that play (``motion_layers.playing_curves``), and so do a control rig's world bound and (from the bottom
   layer) an In-between's switch checks; because Blender reads only layer index 0 raw and blends every playing layer
   above it (over lower layers or channel defaults when the bottom layer is muted or empty), the world bound refuses
   any transform of the rig or a parent keyed on a playing layer above layer index 0 (``motion_layers.blended``).

The receipt adds ``ends`` (how far any joint moved at the two frames: 0 by construction) to the feet and ground
checks. Refused at admission, each saying what to do: a scene whose Time Stretching plays frames at another time
(both jobs), a rig shown in its Rest Position (both jobs), an action with a curve that has a modifier or baked samples, a gap outside 0.57 to 1.9 s (said in
seconds), a rig with no animation, a rig that isn't
a humanoid Angelo can read, an action whose bottom layer isn't all that plays (above). What a job is made under
that it can't be re-based onto (``motion_conditions``) holds to the end: Time Stretching turned on, the rig put in
Rest Position, or the scene's frame rate changed while the model runs is refused with the same translated words when
the motion goes onto the copy and again at the hand-over (an in-between's samples are fitted and staged at the frame
rate it was asked at). A made motion waits for its hand-over only while an object is in Edit, Sculpt or Paint mode
(its Undo step couldn't record the swap there) and only once every check passed; with Undo turned off, or a failed
check, it ends at once. The frame rate is the one the job started with, kept as a value (a project-wide change to every
scene is refused too); a pose is read only while the person's rig is in Pose Position with nothing animating that (an
action, driver or NLA strip on the armature, a meta strip's included), else the job is refused there, and the job's
work copies always play the action's poses (Pose Position, with no animation of their armature data); motion is timed
at the job's own frame rate throughout (``motion_workspace.scene_fps``: a work scene answers the rate its job started
with, whatever a frame handler sets on it mid-slice; the work scene's own is also put back at every slice). Of the actions made while
a job's slice runs, the job owns only those only its work scene's objects use, or that it registered where it made
them, and nobody kept with a fake user (a frame handler of the person's may make one); every removal of an action the
job made (its end, a Cancel's rollback, its temporary sources) removes only one nobody else holds by then, worked out
together: one that stays keeps what it references (another of the job's actions in its custom property). A
constraint's animated settings are found by resolving each animation path to the constraint, by name or index.

In-between on a control rig
---------------------------

The model's motion, retargeted and planted, doesn't land exactly on the person's poses at the gap's two frames (on a
generated Rigify rig the chest 30 degrees and the shoulders 10 cm off, the feet 2 to 5 cm). An FK rig takes that
difference away channel by channel. A control rig can't: its controls are redundant (a spine twist and the shoulders
that undo it place the same chest) and an IK limb answers a 2 cm move of its target near full reach with a 7 degree
swing of the thigh and a 9 cm knee, so a difference faded in the controls' numbers plays a pose neither end shows (the
first real Rigify run, 2.3.0). So the difference is taken away in the poses, before the bake
(``motion_between_seam``):

* **Seamed**: each body bone of the planted motion is corrected by its two ends' differences from the person's poses,
  relative to its parent in the planted poses' own hierarchy (place and scale faded, turn slerped in the bone's own
  frame so a twist stays a twist), composed from the root down through each parent's rigid frame (a deforming bone's
  own stretch is its own), with the evaluated authored endpoint matrices pinned directly at ``first`` and ``last`` so
  shear is preserved. Each IK limb's hand or foot is faded in armature space by how far it travels, not by time, so a
  standing foot keeps one correction while it stands.
* **Baked** onto the controls as Motion from Words is (`Control rigs`_: every body role's handle, each IK limb's root,
  end, signed plane about each limb's own axis when well-conditioned, and positional fallback when ill-conditioned),
  with a job-owned copy of the person's action playing directly on the work copy (``use_nla = False``) through its
  bound slot—retaining only the playing layers that hold curves, with a top ``REPLACE`` layer (``Angelo bake``) made
  active for the baked keys (preserving unkeyed channels, partially keyed quaternions, and playing-layer semantics
  regardless of ``use_nla``, distinct shared-Action slot ranges, or manual Action range limits; control scale curves
  are left untouched so animated scales play as authored). Each frame is placed and measured at its own time, turning
  IK planes even on near-straight limbs above the noise floor.
* **Merged**: the baked keys go into the person's action inside the gap as they are, the person's keys at both
  frames, preserving rotation continuity at both joins (unwrapping whole ``2*pi`` Euler turns or negating all four
  quaternion channels together at and after ``last`` when needed, without changing exterior 3D playback). Every channel
  the fill doesn't write keeps the person's keys.
* **Measured** (``motion_between_control.verify_steps``): the merged action, played on the work copy, must match what
  the bake played at every whole frame and affected fractional time (seam quarters and interior midpoints), and match
  the seamed reference at whole frames: every body bone within its two ends' turn, distance (share of height and world
  metres evaluated or conservatively bounded at that exact time), box residual, and scale, and every IK limb within its
  two ends' signed bend about its own axis. Anything else fails the job (naming the bone, frame, and failed tolerance)
  and changes nothing.

The receipt's ``control`` gives ``inside`` and ``ends`` (the largest turn in degrees, share of the height and metres
over all bones) and ``worst``: the bone, the frame and its normalized scores (turn, distance as a share of the height,
distance in the world, box residual as a share, box residual in the world, scale, and for an IK limb's middle joint its
signed bend), each the amount beyond what its two ends allow divided by its match tolerance: above 1 refuses and names
which tolerance(s) failed.

Refused at the rig stage, while the model runs: a driver of the rig or its armature that reads the scene or runs a
Python expression (``SCENE_INPUTS``, naming the drivers: the job works in its own scene, whose inputs are not the
person's); and a switch that changes the bones the gap writes and doesn't hold one exact value through the gap
(``SWITCHES``, naming it; 2.3.0 coordinator ruling). A switch is any animated input across both playback owners (the
rig Object and its Armature datablock, including ``data.`` paths) that can change how the bones the gap writes are
driven, walked transitively through intermediate unkeyed helper properties and transform-reading drivers: a property a
driver reads (Rigify's IK/FK, pole toggle, IK stretch and parent switches, on a pose bone, the object, or the armature
datablock), a bone transform a driver reads (a slider bone with what places it in its read space), and any keyed
setting of a constraint or armature bone setting on a bone the body depends on. A control the fill writes is verified
frame by frame instead, and another data-block's inputs stay the r13 limit below. It changes the written bones when
that driver or constraint sets something the body bones depend on in the solve evaluated at the actual gap start
(``affecting``, skipping zero-influence constraints and zero-weight Armature targets so genuinely inactive branches
change freely), and it holds only when every overlapping segment is proven flat with exact equality on keys and level
Bezier handles, Constant extrapolation beyond curve ends, and no active modifiers or baked samples (``held``: no
tolerance that a thresholded driver such as ``v >= 0.5`` could cross). The fill is baked in that mode, so a switch
that changes the written bones is refused rather than measured; one on a genuinely inactive branch changes freely.
A rig whose bones carry their own keys has no measure inside
the gap, so a constraint there with any animated setting (keyed, driven or played by the NLA) is refused
(``TAKEOVER``), except the influence of the switch constraints Angelo IK installed: found by the mechanism its
installer made (marker and chain, so a name cut to Blender's 63-byte limit still matches) and by bone, type and target
(its pole on the same rig), never by name. The IK on Angelo IK's mechanism tip is not exempt, nor a switch's mute or
enable: nothing of Angelo's animates them.

Not yet supported: a limb whose IK follows a pole control (Rigify's IK with Pole Vector on) is refused at the rig
stage by both jobs, with what to do (``POLE_ON``: turn the pole off for those frames, or bake the controls first): the
probe finds the controls that turn a limb's plane, not a pole that places it. Pose Body reaches such a limb by
switching it to FK, which an In-between can't do to the person's animation.

The motion worker
=================

``motion_worker/kimodo_worker.py`` runs in the runtime, never in Blender's Python: PyTorch and CUDA never load into
Angelo, a crash in them never takes it down, and Stop can always end it. ``motion_engine`` starts it on first use and
keeps it (loading the encoder is the slow part). One JSON object per line each way: ``load``, ``generate`` (segments,
constraints, seed, steps, ``out``, ``units``) with ``progress`` lines, ``quit``. A failure answers a code and the
worker keeps serving. Offline always: ``HF_HUB_OFFLINE=1``, ``LOCAL_CACHE=true``. The answer lines go over a copy of
the worker's own standard output; ``sys.stdout`` points at its log, so a library that prints can't corrupt them. The
worker runs on the GPU the capability check chose (``CUDA_VISIBLE_DEVICES`` set to its nvidia-smi index, in PCI bus
order), unless the person set ``CUDA_VISIBLE_DEVICES`` themselves. A worker that dies is reaped before the job reports,
and the end of its log goes to Angelo's log.

The clip
--------

The worker writes an **Angelo motion clip** (``motion_clip``): ``<name>.json`` (joints, parents, fps, up axis,
facing, units) and ``<name>.npz`` (world positions and world rotations from rest per joint and frame, foot contact
labels), read with ``allow_pickle=False``. The rest pose is recovered from the motion itself (a child's offset in its
parent's rest frame is the same on every frame of a rigid skeleton); a clip whose bones stretch, with a mirrored or
non-finite rotation or bad parents is refused with a code before it becomes a rig. Nothing in the reader knows a model
by name.

Paths and targets
=================

The model generates at its own origin, facing its own forward; retargeting puts the motion where the character stands,
turned to its facing, with travel scaled by the two hip heights. So a place in the scene reaches the model by the
inverse of exactly that (``motion_constraints.Placement``), in the character's **hip heights**; the worker turns them
into its own skeleton's meters (``units: "hips"``). A path (a curve the hips follow) becomes a ``root2d`` constraint
on every frame, spread by distance at an even speed; a place to reach when a step ends becomes a ``root2d`` waypoint
on that step's last frame.

**Poses** (``poses``: a scene frame and what to keep there: the whole ``body``, or one hand or foot) come from the
person posing their own character: its animation is carried onto the model's skeleton by the same role-based
retargeting, in reverse (``motion_poses``; the skeleton standing on the floor, so it lands in the model's own start
frame: at the origin, facing +Z, travel scaled by the hip heights, exactly as ``Placement`` maps places), and read at
each frame as Kimodo's ``fullbody`` keyframe or a ``left-hand`` / ``right-hand`` / ``left-foot`` / ``right-foot``
target (local joint rotations and the root position). The job asks the worker for its skeleton first, then sends the
generation with the poses (``job_motion``'s two stages); a pose outside the motion's span is refused at admission.
The motion begins at the frame the playhead was on when the job started, not when it finished.

The job
=======

``angelo_job_start`` ``kind: MOTION`` (``job_motion_spec``, ``job_motion``): ``target`` (the rig), ``segments``
(1 to 8 of ``{text, seconds}``, 0.5 to 10 s each, 60 s in all), ``path`` (a curve) or ``reach`` (``{segment, to}``
per step), ``poses`` (up to 8 ``{frame, keep}``), ``root_motion`` (``KEEP``, ``IN_PLACE``, ``ROOT``) and
``seed``. Admission refuses a rig that isn't a humanoid Angelo can read, a linked rig, and a computer without the
models or the runtime (the person sets it up on the card). A control rig Angelo can't work out (`Control rigs`_; the
bones it couldn't place are named), or one asked for root motion on its root bone, is refused by the job's rig stage,
which runs while the model generates. Each refusal is worded from a
translatable template: the agent reads it in English, the card in the person's language. The job runs through the shared
manager: one queue, progress, Cancel, the chat's job card. The machine check a job needs is the card's own when it is
under ten minutes old (``motion_capability.recent``); otherwise it runs on a worker thread, never on Blender's.

**The work scene** (``motion_workspace``). A job works in a temporary scene of its own holding a copy of the rig (its
own armature data; drivers and constraints that point at the rig point at the copy): every evaluation it makes
(working out a control rig, retargeting, planting, writing the controls, measuring) happens there, so the person's
meshes, simulations and other characters never evaluate for it, and the person's rig is never posed, its switches and
other actions never written, its mode, the active object and the frame left as they are. The copy starts at the rig's
rest for every bone channel the active action keys (so nothing of the old action at the current frame becomes a
constant in the new one), and the new action keys each such channel it doesn't move at that rest value, before a
control rig's playback is measured, so the measure plays the action exactly as it lands. What the motion is made from
is recorded as the copy is made (``motion_revision``): the rig's record (its parents and parenting, every setting of
its object and bone constraints, its drivers, bones and pose bone settings and custom properties, the scene's unit
scale; read from each struct's RNA properties), the values of the channels the new action won't key, and for an
in-between every key, curve setting and layer of the action. If the person changes any of it while a new motion is
made, the copy is made again first; an in-between, which the model made from the action's own poses, is refused
instead. All of it runs in time slices on a timer (``motion_steps``): each slice runs its steps until about 40 ms have
passed (a single step can run longer), then Angelo redraws and takes input, with progress on the job card, and Cancel
ends it at once.

**The hand-over** (``job_motion_apply.hand_over_ready``). Nothing of the person's rig changes in the slices: the
finished action (an in-between's merged copy of the person's action) waits on the work copy, and the job's finish puts
it on the rig in the same main-thread step that pushes the job's Undo step, so nothing (a file load, a quit, a Restore)
can come between them. It waits while any object is in Edit Mode or a sculpt or paint mode (an Undo step pushed
then records that object, not the action), and is refused, nothing changed, when anything the motion was made from
no longer holds (the records above, a control rig's size in the world as its match was measured) or Undo is off
(Undo Steps 0). Everything the job staged is removed before the Undo step, so Redo never brings it back; and it is
all or nothing: if the assignment or the Undo step fails, the rig's animation assignment is put back exactly. A
Cancel at any point before it, the motion made or not, puts nothing on the character. A job a file load, a Restore or
a quit ends (``job_ui.document_changing``: at ``load_pre`` and before a Restore's safety capture; ``quit_cleanup``
at ``exit_pre``, before the session file is written) removes only what it made: its work scene, copies and
collections, and the actions made during its own time slices (a slice runs alone on the main thread), registered by
their exact ID and a token of the job, never an action the person made, copied or picked meanwhile; one a crash
leaves is swept at the next load. A quit leaves the rig as the person had it; a work scene it writes into the session file, as one a
crash leaves, is removed after undo, redo or a file load, and Edit Mode toggles inside it push no undo step. A work
scene gone between slices (removed with its file) stops the job as an interruption.

When the clip arrives: its feet stand on the floor (``motion_clip.settle_on_floor``: a model puts planted
joints a joint's width above its own floor, about 2 cm for Kimodo's toes, while the rest pose puts the lowest joint on
it, so the whole motion moves down by the median height its contact-labelled joints keep above their rest heights while
planted, at most 5% of the height; the rest pose, travel and places are unchanged) and none goes into it
(``motion_clip.keep_on_floor``: on a frame where a contact joint is still below its rest height the skeleton is lifted
by that much, eased over 0.1 s on each side); the receipt's ``ground.settled`` and ``ground.lifted`` say by how much.
Then a temporary source armature plays it, retargeting puts it on the copy (feet planted where the model labels
contacts, by ``motion_plant``: through the rig's own Angelo IK when it has it; otherwise temporary IK controls plant
them, the planted legs are baked into the legs' own FK keys and the controls, their constraints and curves are removed,
so nothing is added to the rig and its other actions play as before), the source, its action and collection are removed,
the new action becomes the person's rig's active action (its slot named for the rig) and the previous one is kept
(named in the receipt): this file's own by its fake user; a linked or overridden one, which a job never writes, by a
reference from the job's new action (``motion_job_safety.keep``), so it stays linked across a save.

**A failure changes nothing** (``motion_job_safety``; a job writes only this file's own data, never a linked or
overridden one, a rollback included): the rig's active action, slot and fake user and the file's
actions are recorded before the clip is applied; a failure or Cancel puts them back and removes the actions the job made
(never one the person made meanwhile: an action someone uses or keeps is left); the receipt then says
``scene_changed: false``, or names what couldn't be restored. A finished motion is one undo step ("Motion from Words",
"In-between"). A failure's text names no folder of the person's: the motion folder reads ``<motion folder>`` and any
other path its file name; the whole text goes to Angelo's log. Out of video memory while the encoder is on the GPU, the
job is tried once more with the encoder on the CPU; a full disk says so. The clip holds the person's words, so it is
deleted once read, whatever the outcome, and leftovers older than an hour (a crash) are deleted when the next job
starts.

Control rigs
------------

A rig whose body bones don't follow their own keys (``motion_control_rig.keys_not_shown``: each body bone with a
constraint or driver of its own is turned a little both ways about two axes and the evaluated bone watched; a Limit
Rotation or a locked hinge axis still lets keys show, a Copy Transforms, a Damped Track or a Spline IK doesn't; Angelo's
own IK is the person's controls and is keyed directly), as a generated Rigify rig's, takes the motion on its own
controls, as an animator would key it, in the modes the rig is in (``motion_control_rig``,
``motion_control_transfer``). Nothing is found by bone name; everything by evaluating the copy, on every job, in time
slices while the model generates (about 2.5 s of work for a generated Rigify rig on a cloud vCPU, adding no wait):

* **Modes**: the switches (every custom property a driver of a constraint's influence reads, in either quote style:
  Rigify's ``IK_FK``, ``IK_Stretch``, parent switches) are never set or keyed; the rig is worked out as they are, so
  the person's other actions, other characters and NLA tracks play exactly as before.
* **Handles**: each body role's deforming bone follows one control rigidly when swung (an unconstrained bone with a
  custom shape), the one moving the fewest body bones, in the parent role's FK chain when there is one; the deforming
  bone itself only when no control moves it. An IK limb (its bones follow an active IK) is placed by its hand or foot
  control, put where the hand or foot goes (``Bone.convert_local_to_pose``: Local Location as the bone has it), and
  the control that turns the limb's plane, turned until the elbow or knee lies in the motion's plane. The travel is the
  deepest control every body bone depends on (Rigify: the root in IK mode, the torso in FK). A bone that swings with
  its handle but takes its twist elsewhere is compared by direction.
* **Follows**: each control's parent takes its turn from one earlier control and its place from one; a parent that
  blends several (Rigify's neck, shoulders and IK swing bones) is placed by its relation to the deepest control that
  moves it, learned again whenever a frame is evaluated.
* **The copy of the body**: the motion is retargeted and planted onto a plain copy of the body's deforming bones, each
  reaching the next body bone's head (Rigify's thigh is two half-length segments) and the torso's parts under the body
  bone that carries them on the rig, found by evaluation (``_carriers``).

Each frame of the planted copy becomes the controls' keys, measured as it is keyed (``motion_control_bake``): the
frame is placed from what the last refined frame learned (each role's offset from its handle, each blended parent's
place, each IK limb's plane turn), the rig is evaluated (the plane pass's own evaluation on an IK rig, one more on an
FK one) and every body role that has a control (``plan.handles``; an optional role without one, such as a second neck
bone, is left as the rig poses it) compared with the planted pose. A frame within half the match is keyed; any other
is refined (placed again from what the evaluation shows, up to three times, keeping the pass within both limits, else
the closest) and learned from, and so are the first eight frames, at most every eighth while the blended parents hold
still, and the last. Nothing is predicted, so a cut, a bend that speeds up or a repeat between refines is caught on
the frame it shows on. The match: every such role on every keyed frame within 1 degree and 0.6% of the height of the
planted pose, never more than 1 cm in the world at that key (``motion_world``, read from the person's rig without
evaluating its scene: the exact world transform when nothing turns or scales it over time, else at each key a bound,
the product of its and its parents' largest stretch from their keyed scale, which no turn, shear or nonuniform scale
exceeds; for a new motion, the rig's own scale as it holds it once its action is replaced; the scene's unit scale
included; a control rig the bound doesn't cover is refused by the rig stage, which runs while the model does: any
constraint on it or a parent, a driver on a scale, NLA strips, a bone parent while anything moves, a vertex parent on a
mesh that deforms as it plays (its shape keys or mesh animated by an action, a driver or, while it is on, the NLA), or a limit or
remapping constraint that acts (a Limit Location or Scale with a limit turned on, any Limit Rotation, which removes
shear; an influence above 0 or animated) on a bone the motion depends on (its body bones, controls, their parents and
the rig's bones their enabled constraints read as a target, pole or custom space, such as a Copy Transforms helper) whose world or custom space lies outside the rig and moves; measured on standard rigs: Rigify (and the Rigify
rig Angelo's auto-rig builds), the AI Motion test characters with and without Angelo IK and two imported FBX
characters, standing, moving as an object or under an animated parent, 0 of 21 refused), an IK
limb by
its hand or foot and its plane (how far an elbow or knee
stands off the limb's line is the rig's own IK solve: Rigify's IK stretches a little, so a knee may land up to about
2% of the height from the motion's, as it would for any IK animation on the rig). The bake works at one time of the
work scene, so the finished action is then played at every keyed frame, each at its own time, and measured again:
whatever on the rig depends on time (a driver on the frame, an animated constraint) is measured as the person will see
it. Otherwise the job fails and nothing changes; the receipt's ``match`` says what was measured.
Root motion "On the Root Bone" is refused for a control rig (its travel stays on its own controls); an in-between on a
control rig fills through its controls (see "In-between on a control rig"; refused when a switch that changes the
written bones doesn't hold through its gap, as it is written in the mode the gap plays in). Refused while the model
runs: a body role with no control it follows, a parent no earlier control places, a copy of the body that doesn't find
the same roles. A driver is read only when it is a single-property variable of the rig's own pose bone; handles must
have a custom shape and no constraint of their own; a turn is compared the short way round (a quaternion and its
negative are one turn: before 2.2.0's v6 fix a toe that turned with its control by 12 degrees read as 348 and Rigify's
IK toes were left out on some rigs). Developed on Blender's bundled Rigify human rig with a walk, the walk joined to
itself (a cut) and the walk edited four ways (a bend spread over the torso under 2 degrees a joint, a bow that speeds
up, a sway repeating every 8 frames, two walks cross-faded at 60 fps: over 300 frames, in IK and FK); held out (never
tuned on): the same rig in FK, the Basic Human rig, a rig generated from the human metarig with longer legs (the same
spine, neck and head found, the walk landing on its controls), and three other kinds of change (the walk 4x slower
over 300 frames with a one-frame glitch in the arms, in IK and FK; capture noise on every joint; a steady turn with
the chest twisting back about its own axis). Auto-Rig Pro and other
control rigs are used when the same probe finds every body role's control (untested: Auto-Rig Pro is a paid add-on).
Blender 5.3's Rigify can't Re-generate into the same rig object in a background run, with or without Angelo; a
re-generated rig is always probed afresh, since nothing is cached.

**Reading the character's poses** (the in-between's eight, Keep My Key Poses) bakes only the times asked for, each as a
key (a fractional one as a subframe), so each pose is exactly the character's there and the cost does not grow with the
shot's length.

**Applying takes main-thread time** in proportion to the motion's length, in slices that each run their steps until
40 ms have passed (one step can take longer), with the card's progress and Cancel live between them (measured
2026-11-27 on a cloud vCPU, a Kimodo walk with planted feet, the checks included): on a 1.6 m FK humanoid 0.6 s for 6 s
of motion and 5.6 s for 60 s; on a generated Rigify rig in IK with a skinned, subdivided body bound, every keyed frame
measured, 5.0 s and 46 s at 24 fps and 95 s for 60 s at 60 fps (3600 frames, 3.9 rig evaluations a frame), after the
rig stage's 2.7 s, which runs while the model does. The longest single slice was 105 ms at 24 fps (a Rigify Edit Mode
round trip, which can't be split) and 157 ms at 60 fps (the first frame played from 3600 frames of new keys); the
person's other meshes never evaluate. Finding foot contacts was quadratic in the frames before 2.2.0's v6 (a 284 ms
slice at 60 fps).

Stated limits (2.3.0)
---------------------

Each in the list below fails safe: the job refuses (translated, nothing changed on the character) or leaves the rig
untouched; none writes a pose it didn't measure. Kept by the 2.2.0 ruling on unusual combinations, carried into 2.3.0.
The setups after it are the exception: a job may finish without refusing and put on a motion that plays
differently from the one it measured (2.2.0 coordinator ruling, review r13; still limits in 2.3.0).

* Refused: an In-between on a rig whose bones carry their own keys (an FK rig) where any setting of a constraint (a bone's, or
  the armature object's own, such as a keyed Child Of) is animated, by its action, a driver or any NLA track (muted ones
  included) (``TAKEOVER``, naming the constraint and setting; checked at the rig stage and again just before the
  hand-over),
  except the influence of the switch
  constraints Angelo IK installed: found by the mechanism its installer made (marker and chain, so a name cut to
  Blender's 63-byte limit still matches) and by bone, type and target (its pole on the same rig), never by name; the IK
  on Angelo IK's mechanism tip and a switch's mute or enable count. An In-between on a rig whose drivers (on the rig or
  its armature) read the scene or run a Python expression (``SCENE_INPUTS``, naming them: the job's work scene can't
  reproduce their inputs; checked at admission, before anything is evaluated there, and again before the hand-over). A rig whose Pose Position is animated by its armature or by any object that shares that
  armature (a linked duplicate); a frame rate changed in any way (the ``fps``/``fps_base`` pair) while a job runs. The
  work copy's starting values and the world bound read only the action's layers that play
  (``motion_layers.playing_curves``; a muted layer's solo hides none), and because only layer index 0 is read raw,
  any transform of the rig or a parent keyed on a playing layer above layer index 0 is refused by a control rig's world
  bound (Blender blends it over lower layers or channel defaults). An In-between fills the active action only, so no NLA strip may play beside it, on the armature object or
  its armature (``motion_revision.playback_owners``: a bone's own settings, such as Inherit Rotation, play from the
  armature): a strip on an unmuted track, NLA on or off (``NLA_STRIPS``: bake or merge them into the action, mute
  their tracks or remove them), a soloed track, an empty one too, since Blender then skips the active action
  (``NLA_SOLO``, naming the track), and tweak mode (``NLA_TWEAK``) are refused at admission and again before the
  hand-over, since a playing strip's inputs (timing, fades, modifiers, held time, its action's keys) can change while
  the job waits. A muted, unsoloed track plays nothing, whatever its strips hold, so stashed actions (Blender's
  Action editor stashes the previous action in a muted track when New makes another) are admitted, unless something
  makes the NLA reach the bones anyway: an animation setting (a track's mute, a strip's influence, the NLA switch;
  any path through ``animation_data``) keyed by the owner's active action or driven, or a driver that reads animation
  data or an action, such as a muted strip's scale (``TAKEOVER``, naming the setting or driver). A constraint setting
  keyed in a muted track's strip still counts for ``TAKEOVER`` (conservative). What else plays beyond the
  action's keys is part of what the job is measured under
  (``motion_revision.playback_print``: the NLA switch, the action's blend, influence and extrapolation, the armature's
  own action and drivers with their curves; an action group's mute in ``action_print``): changed while it waits, the
  job ends as stale. Copies the job writes into (its action,
  its work copy's armature) are this file's own data, even of a library override (``motion_job_safety.own_copy``).
* Refused, with what to do, by both jobs: a limb whose IK follows a pole control (Rigify's IK with Pole Vector on;
  ``POLE_ON``: turn the pole off for those frames, or bake the controls first): the probe finds the controls that turn
  a limb's plane, not a pole that places it.
* On a control rig (IK, Rigify) a constraint's animated settings are its switches' ("In-between on a control
  rig": held through the gap, or refused as ``SWITCHES``), and the person's other animation moving the body inside the
  gap fails the job at its measure. Time Stretching (both jobs); an In-between on curves with an active modifier or
  baked samples; a control
  rig whose world placement the bound doesn't cover (see "Control rigs"; a muted constraint whose enable is keyed
  counts, and a zero-influence constraint that reads a helper still brings the helper in: conservative); a rig shown
  in Rest Position, or whose Pose Position animation could switch (checked again wherever poses are read); a frame-rate
  change, Time Stretching or Rest Position while a job runs; a rig whose NLA suppresses or blends the active Action
  (soloed track, tweak mode, or active unmuted strips while NLA is enabled: muting an inactive stash track or turning
  off NLA satisfies the FK publication gate, whereas control rigs still fail the world guard while any NLA strip exists
  and direct-channel validation remains inconclusive); an In-between on an action whose bottom layer isn't all that
  plays.
* **Constrained control rigs with animated carrier rotation or scale (2.3.0 limit)**: a control rig with active world-
  or custom-space bone constraints whose solve depends on orientation or scale ratios (such as Copy Rotation, Copy
  Scale, Armature with Preserve Volume, Track/Damped Track/Stretch To, partial-axis Copy Location, or partial-influence
  constraints) requires a provably static 3x3 linear carrier chain (unsheared static hierarchies, including static
  non-uniform or mirrored scales, or pure-translation positive-determinant ``OBJECT`` hierarchies; moving mirrored
  Preserve Volume is also refused because Blender's dual-quaternion skinning diverges under world translation when
  ``det < 0``). Any playing rotation or scale curve or active rotation/scale driver on the rig (when its action is kept)
  or on an ancestor is refused cleanly (*keep rotation and scale unkeyed on the character and its parents for the
  motion's frames, or animate a deform-only copy*); ``VERTEX`` and ``VERTEX_3`` parents under any moving ancestor are
  likewise refused, and ancestor ``matrix_world``, slot keys and drivers are fingerprinted in
  ``motion_revision.rig_print`` so mid-job parent edits are caught as stale before hand-over. On a 3,600-frame rig the
  guard and ancestor fingerprint run in ``< 7 ms`` on the main thread (no curve evaluation or frame stepping); admitting
  animated rotation/scale carriers via a sliced depsgraph job stage is left for a later release.
* A made motion waits for its hand-over while an object is in Edit, Sculpt or Paint mode; the card shows the job at
  99% without naming the object.
* The In-between's check of the curve outside its gap samples, in one step, the segment next to each end of the gap
  and points beyond the curve's ends, each sample judged against its own size: a very long, sparse action (thousands
  of frames next to the gap across many channels) can hold the interface for that step. A seam the merge can't keep
  exactly (an eased segment the gap splits) is refused.
* A job's work scene removed by hand while its copy of the rig survives: the control-rig probe's cleanup may update
  the person's view layer once (no value on their rig changes).
* A hand-over whose Undo step Blender rejects puts the action and slot back but not Blender's remembered slot name
  (``last_slot_identifier``), which only steers a later automatic slot pick.
* Deleting a soloed NLA track, from Python (``nla_tracks.remove``), the NLA editor or the Action editor's cleanup
  of a stash, keeps the animation data's own Solo state true to the tracks that remain
  (``BKE_nlatrack_remove_and_free_from_animdata``, a fork fix): it is cleared only when no remaining track is soloed
  (joining armatures can leave several). A file saved by an earlier version after a Python delete can still carry
  that state with no soloed track, which Python can't read: while another track remains, the active action doesn't
  play, before the In-between and after it alike. Toggling Solo on any track and off again clears it.
* Job-manager coverage of the late paths (a failed apply, Undo off while a mode blocks, a refusal at a queued
  job's start reaching the card) is by unit and source checks, not yet a GUI run.
* Coverage still by stand-ins: Quit's recovery file is checked by running the exit handlers and saving a copy, not by
  a second launch reading ``quit.blend``; an odd 60 fps gap and a Rigify rig under an animated parent are checked
  for admission and fitting, not by playing a finished In-between (a Rigify In-between itself is played and measured
  on the T4, ``test_blender_motion_between_live``).

May publish without refusing (2.2.0), and how to avoid it:

* **A frame-change handler (an add-on or script) that changes the scene's frame rate while the job samples poses and
  changes it back**, on a rig whose drivers read the frame rate: Keep My Key Poses can send a pose sampled at the other
  rate. Avoid it by not running such handlers during a motion job.
* **An armature driver on the character that reads another animated rig**: while the job samples poses, that other
  rig can be evaluated at the job's frame and show the pose of that frame until you change frames; the motion's own
  keys aren't affected unless the driver feeds back into the character. Avoid it by running the job with that other
  rig's driver muted, or by baking the driver first.
* **Keyed ``rotation_mode`` changes through an In-between gap**: the starting snapshot reads numeric curve values that
  Blender's enum property setter rejects, so the work copy keeps the playhead's rotation mode and can publish rotation
  curves the live rig ignores inside the gap. Avoid it by keeping each bone's rotation mode constant across the gap.
* **Limits between sampled times (constructed)**:
  * A simple constraint driver using Blender's implicit ``frame`` variable (``fcurve_driver.cc``) has no F-Curve for
    ``motion_between_switches.held`` to inspect, so a narrow pulse strictly between sampled times can bypass the
    switch hold check (changes at sampled whole or fractional times are still caught by playback verification). Avoid
    implicit-``frame`` pulses on switch drivers during an in-between, or bake them to keyed F-Curves.
  * For scale curves with active F-Curve modifiers, baked samples, or non-Bezier easing (such as Elastic or Back),
    ``motion_world.World`` has no analytic interval bound and cannot guarantee against a parent-scale peak at an
    unlisted time between samples. Callers must supply every time they will query to ``motion_world.of`` (as the
    In-between verifier supplies ``sample_times(first, last)``); queries at unlisted times are admitted only within
    the covered ``[min(frames), max(frames)]`` interval and only when the scale curve form has a proven convex-hull
    bound (Bezier, Linear, or Constant without modifiers or baked samples), and are refused outside that covered
    interval or on unproven curve forms.
  * **Axis-angle alternate representations**: ``motion_seam_rotation`` normalizes quaternion hemisphere sign and Euler
    ``2*pi`` turns, not equivalent axis-angle sign pairs ``(-angle, +axis)`` vs ``(+angle, -axis)``. If an axis-angle
    control pins an authored ``-30°`` about ``+X`` beside baked keys at ``+30°`` about ``-X``, fractional interpolation
    across the seam can diverge and be cleanly refused by playback verification (leaving the rig unchanged).
  * **Local Space driver on a connected helper with World Replace Copy Transforms**: if a solver driver reads the
    ``LOCAL_SPACE`` transform of a connected (``use_connect``) helper bone whose only reach path is that driver, and
    that helper carries a full-influence World-space ``REPLACE`` Copy Transforms constraint while its parent carries a
    keyed space switch, ``motion_between_switches._placing`` excludes the helper's parent from ``SWITCHES`` even though
    Blender converts the constrained pose through the inverse parent transform. Pose divergence on measured bones that
    exceeds playback verification tolerances at a sampled whole or fractional time is still caught by playback
    verification; avoid this setup or keep the helper's parent switches constant through the gap.
  * **Duplicate channels in one channelbag**: if a channelbag holds two F-Curves for the same switch data path and
    array index (for example, a held curve followed by a changing curve) and that input lands after the first
    switch-check batch, Blender evaluates both and retains the later curve's value while resumed lookup
    (``motion_between_switches._resolve_batch`` via ``fcurves.find``) returns only the first matching curve, so the
    changing duplicate can bypass the ``SWITCHES`` hold check (pose divergence on measured bones exceeding playback
    verification tolerances at a sampled time is still caught). Remove duplicate channels from the channelbag before
    running Fill.

Checks
------

Measured on the character's own evaluated bones (``motion_checks``; for Motion from Words on a control rig, on the
planted pose its every keyed frame was measured to match, see "Control rigs"; for an In-between, on the copy playing
the merged action), each with ``ok`` against a share of the character's height, so
any size is judged alike: ``foot_slide`` (the farthest a labelled planted foot drifts from where it landed),
``ground`` (below or above each foot joint's standing height at rest), ``path`` (mean and worst distance of the hips'
track, end gap) and ``reach`` (the hips' distance from each place when its step ends). Every number is finite or the job
fails.

The card
========

``motion_card`` (with ``motion_card_actions``, ``motion_card_checks`` and ``motion_text``): checking, unavailable (what
is missing), setup (licences, size, attribution, Download only when every licence is accepted, the runtime after the
models), downloading (progress, Stop keeps what arrived), compose (the character; the steps, each a text field and its
seconds, Add a Step, Remove; where it goes: Its Own Way, along the selected curve or to the selected object; Keep My Key
Poses (the character's keyed frames inside the motion, held whole-body; up to 8, spread evenly when there are more);
root motion; Make the Motion (a refusal shown in the person's language); each step's text is kept to 400 characters,
pasted or typed), running, done (each check as a plain line), failed (the reason in plain words, never a raw code alone)
and Remove Models (confirm, removing). Every string is translated at display time; a licence's required attribution
("Built with Meta Llama 3") is shown verbatim. A check that fails says so instead of staying on "Checking". At any
interface scale the card keeps the person's scale: in a window too short for it, its body scrolls (the setup's licences,
the compose steps, a corner card's words) above buttons that stay in view.

``motion_between_card`` (``motion_between_text``) is the same card with the in-between's pack, words and compose step:
the character and the two frames, by default the keys around the playhead (the last key at or before it and the first
after it), each moved a frame at a time (One Frame Earlier, One Frame Later), "Use the Keys Around the Playhead", the
span in seconds, and Fill the In-between off (with the allowed span said) while it is outside 0.57 to 1.9 s; no
animation, not a humanoid and no character each say what to do.

v3.3.0 Motion Studio Upgrades
=============================

* **Universal Local GGML Backend (``kimodo_ggml`` / ``motion_ggml`` / ``motion_ggml_import`` /
  ``motion_worker/kimodo_ggml_worker.py`` / ``motion_worker/kimodo_ggml_math.py``):**
  Supports local quantized GGUF ``kimodo.cpp`` bundles (~5.6 GB vs ~23.5 GB PyTorch CUDA) on Apple Silicon Macs
  (Metal/CPU, macOS 14+, ≥8 GB unified memory) and AMD/Intel/NVIDIA Windows & Linux PCs (Vulkan/CPU, ≥8 GB RAM;
  software Mesa Vulkan ICDs ignored) with configurable ``KIMODO_TEXT_LAYER_CHUNK``, automatic GPU-to-CPU single retry
  on GPU/OOM faults, canonical NVIDIA SOMA30 rigid FK stitching and endpoint constraints (0% bone stretch, exact frame
  counts, half-turn-safe slerp), rest-relative foot-contact labeling (so ``settle_on_floor`` and ``motion_plant`` IK
  foot locking still prevent foot sliding while airborne feet remain unplanted), upstream ``kmd-generate`` float32
  stream & GLB parsing, and fail-closed SHA-256 + explicit licence consent local pack/bundle import
  (``motion_ggml.import_local_pack`` / ``import_ggml_bundle``, symlink/escape/library-only refusal, atomic swap with
  backup preservation, dedicated ``setup_local`` UI in ``motion_card_local.py``). Refuses non-commercial
  ``SMPLX``/``SEED``/``G1`` checkpoints just like ``motion_models``. Build helper: ``scripts/angelo/build_kimodo_cpp.sh``.
* **Incremental Prompt Timeline (``motion_prompt_timeline``, ``motion_prompt_job``, Pose Connector ``Prompt timeline``
  section, ``motion_prompt_timeline`` scene-program verb):** Adds ``kind="prompt"`` cards alongside locked ``clip`` and
  ``pose`` slots on Pose Connector's NLA-synced timeline. Each prompt strip supports inline text editing, continuous
  0.5–10.0 s durations, per-strip or global seeds, automatic start-pose chaining from the preceding strip, sequential
  pending-strip execution (``motion_prompt_job.submit_prompt_sequence``), content-addressed SHA-256 caching (unchanged
  strips stay ``CACHED`` while edited or chain-dependent strips regenerate selectively), Blender 5.3 NLA slot binding,
  and continuous reflow on resize/reorder.
* **Motion from Words Authoring & Audition Controls (``motion_card_extras``, ``motion_card_local``,
  ``motion_preview_rig``, ``motion_job_ext``):** Exposes explicit reproducible **Seed** controls (global and
  per-segment ``segments[i].seed``), continuous 0.5–10.0 s duration stepping (``-0.5 s`` / ``+0.5 s`` with live
  readout), non-modal docked viewport **Start / End Pose** capture (supporting parented rigs and simultaneous **Keep My
  Key Poses** without touching user rig keys/actions), **Zero-Rig SOMA Preview Mannequin** auditioning with 1-click
  **Apply to Character** retargeting + isolated workspace foot planting and rollback safety
  (``motion_preview_mannequin``), inline **Play Take / Stop** (preserving playhead/preview range) and **Compare
  Previous** A/B toggle (protecting both takes with fake users and Blender 5.3 slot restoration), and strictly read-only
  ``motion_backend_inspect`` / ``motion_prompt_timeline(PLAN_INCREMENTAL)`` dispatch plus atomic journaled scene-program
  commit hooks (``motion_studio_v330_ops``).

Measurement
===========

* ``test_blender_motion_clip`` (background): a synthetic clip in centimeters with its own joint names onto 0.9, 1.26
  and 1.9 m rigs (T/A pose, clavicles, root, turned 90 degrees, IK with planted feet): limbs within 0.07 degrees of the
  source, travel within 0.2% of the hip-height scale, a placed path followed with 0 mm mean error.
* ``test_blender_motion_job`` (GUI): walk to the door, then wave, on a turned 1.4 m character away from the origin,
  through admission, a separate worker process and the manager; the hips at the door when the walk ends.
* ``test_blender_motion_file_change`` (GUI): a MOTION job ended through Blender's own handlers: a File > Open that
  fails while the motion goes on the character (an action the person picked meanwhile stays active, and a shape key
  action the person made meanwhile stays), the same once the motion is made but not yet handed over, a Cancel then
  (nothing put on the character), a load that succeeds, a Restore of a Sculpt (version 4) snapshot that completes,
  and a quit whose session file keeps the person's action; no work scene, timer or job action left.
* ``test_blender_motion_world`` (background): the world measure on one-bone rigs 6 mm (armature space) from the
  planted pose: within at scale 1, refused at a uniform 2x, along the stretched axis of a (2, 1, 1) scale (within along
  another) and under a 2x parent, at the last key of a scale keyed 1 to 2 whatever the playhead, at 2x on every key
  once a replaced action leaves the rig there; a keyed turn stretches nothing; a driver on scale, any constraint (a
  Copy Scale keyed on later, a Copy Rotation) and a bone parent on a moving armature are named.
* ``test_blender_motion_identity`` (background): the job keeps track of IDs by ``ID.session_uid``, never by address
  (Blender can give a freed ID's address to the next one it makes): a slice that frees one of the job's actions and
  makes another leaves nothing of the job's after ``close``; the person's copy of a job's action (it carries the job's
  token), made right after the job freed one, survives the job's ``close``; ``Rollback``'s fallback for a job on the
  rig itself (``owned=None``) removes the action it made where a pre-job one was freed and keeps the rig's action and
  an NLA strip's. Each case reports in how many of its 20 trials the address was reused, and ``inconclusive`` when
  never (a pass that proved nothing about reuse). ``test_native_motion_identity`` guards the class at the source
  whatever the allocator does: no AI Motion module mentions ``as_pointer`` (IDs are named by ``session_uid``, an
  action's layers compared by RNA equality; the scene motion facts' reads too, since a frame change inside one read
  can free an object and make another).
* ``test_blender_motion_job_gpu`` (live, NVIDIA GPU, ``ANGELO_MOTION_DIR``): three walk-to-the-door-then-wave jobs
  with the real model and text encoder. On a T4 (15 GB, so the 8-billion-parameter encoder runs on the CPU), 2026-11-27:
  3/3 done, hips at the door within 1 mm, the hand the words name raised (right: 0.45 m over the left; left: 0.29 m
  over the right), foot slide 2.1 to 3.2 cm worst (bound 3% of height), on the ground; per 6 s job ~6.5 s of text
  encoding (CPU) and ~16 s of denoising, the first job 69 s with the encoder's load.
* ``test_blender_motion_poses_gpu`` (live, NVIDIA GPU, ``ANGELO_MOTION_DIR``): the character's own poses steering a
  walk: with ``keep: body`` at mid-walk every deforming bone within 5.1 cm of the pose (bound 5% of height); with
  ``keep: left_hand`` at a wave's highest left hand, the hand within 3.2 cm of it; a pose outside the motion refused.
* ``test_blender_motion_setup_live`` (live, NVIDIA GPU, an empty ``ANGELO_MOTION_DIR``, the network): both packs set
  up from the mirror through their cards (every licence's title and summary drawn with Read and Built with Meta Llama
  3, Download off until each licence is clicked, the files verified, the acceptance and each notice on disk), then 14 s
  of Kimodo motion (336 frames at 24 fps) onto a generated Rigify rig, every frame of the person's rig within the
  match.
* ``test_blender_motion_between_live`` (live, CPU, ``ANGELO_MOTION_DIR``): a second of a real walk (a Kimodo-made
  fixture) refilled on a 1.4 m FK rig and a turned 1.9 m rig with a root and Angelo IK (on those two: ends exact,
  nothing outside the gap changed, foot slide 1.8 cm; 60 ms of inference, 1.2 s per job once the worker runs, 4 s for
  the first); a generated Rigify rig walking on its own controls filled through its solve (every check above, the
  receipt's ``control`` measure), the animator's heel roll keyed at both poses playing through, both knees never
  behind their hip-to-ankle lines inside the gap (measured apart from the job), then its IK/FK switch keyed inside the
  gap refused (``SWITCHES``) with its action, slot and keys untouched; a two-second gap refused.
* ``test_blender_motion_card_gui`` and ``test_blender_motion_between_card_gui`` (GUI): every state of each card in
  four languages, default and narrow windows and 2x and 4x interface scale (no state below the scale, every string
  translated).
* ``test_blender_motion_control_rig`` (background): the job's rig stage and apply (``motion_job_harness``) on a
  generated Rigify rig in IK mode with a real walk, the walk joined to itself (a cut) and edited four ways
  (``motion_held_clips``: a bend spread over the torso, a bow that speeds up, a sway repeating every 8 frames, two walks
  cross-faded at 60 fps, over 300 frames, in IK and FK), the cases the every-frame measurement was developed on; held
  out, in FK mode, on the Basic Human rig and a longer-legged metarig, and with ``motion_held_clips``' held-out set (a
  4x slower walk over 300 frames with a one-frame arm glitch in IK and FK, capture noise, a counter-twisting turn); each
  planted and matched, then measured again on every frame of the person's rig playing it; frames carried with an
  injected error refined, the bake's rig evaluations a frame pinned; the person's rig changed only in its active action,
  its Pose Mode kept, its other action, a second character and an NLA stack playing exactly as before; a skinned,
  subdivided mesh making no difference to the time; an injected failure leaving everything as it was; detection (Limit
  Rotation plain, Damped Track head controlled, an unknown control rig refused) and a switch change inside an
  in-between's gap caught (IK Stretch on a leg held in FK free; the switches its body depends on are its custom
  properties, so its keyed walk never counts as one).
* ``test_blender_motion_between_control`` (background): the merged-action measure through a small control rig (each
  bone within its own ends, the box, distance and limb bend, a bent limb moved whole vs its plane turned 2 degrees), the
  switch rule and every input of a switch (directly keyed constraint settings, a slider read by its transform, a
  written control free), the layers that play, and the guards (scene drivers, NLA, linked data).
* ``test_blender_motion_plant`` (background): planted retargeting on FK, Angelo-IK, driven and toe-less rigs
  (nothing added to the rig, the FK bake within 1 mm of the IK planting, a switch back to FK unchanged, a failure rolled
  back), and the few-times pose bake (exact at every time asked, each time independent of the others).
* ``test_blender_retarget_feet`` (background): target feet keep their own slope and toe height across shallower,
  steeper and high-heeled feet, a turned-out source, a source whose rest isn't standing, a toe-less foot and a held-out
  rig.
* The live eval (``eval_live_agent.py``) has a set for each: ``motion`` (eval_motion_tasks: a real walk with a gap in
  its keys, filled on request; ends and frames outside within 1 cm, a walk's alternating planted steps), and
  ``motion-words`` (eval_motion_words_tasks, NVIDIA GPU machines: a standing rig asked to walk then wave, and a held-out
  taller turned rig asked to walk to a door; hips travel 1 m, alternating planted steps, the hand 10% of the height
  over its upper arm, the hips ending within 0.5 m of the door). Each holds a held-out layout; the requests describe
  the result, never a tool. On a signed-in Windows GPU machine ``motion-words`` runs as the opt-in bench step
  ``motion-opus-words`` (final_runs_plan ``motion_steps``: one trial of each task, never in a release campaign), with
  the pack and runtime installed beforehand, so that proof does not exercise the card's licences and download
  (``test_blender_motion_setup_live`` does).
* ``test_blender_motion_v330`` (background): end-to-end Blender 5.3 verification of the v3.3.0 Motion Studio upgrades —
  SOMA Preview Mannequin creation + retarget/foot-plant application onto a humanoid character, live viewport Start/End
  pose snapshot capture & constraint conversion without touching user rig keys/actions, Prompt Timeline strip
  add/edit/resize/NLA sync/incremental cache reuse, and typed scene-program execution (``motion_backend_inspect``,
  ``motion_prompt_timeline``, ``motion_preview_mannequin``).
* Host tests: ``test_native_motion_clip``, ``test_native_motion_models``, ``test_native_motion_install``,
  ``test_native_motion_inbetween``, ``test_native_motion_job_safety``, ``test_native_motion_identity``,
  ``test_native_motion_v330``, ``test_native_eval_motion_tasks``,
  ``test_native_motion_layers`` (the in-between's layer rule on stand-ins of an Action's layers: an empty Offset layer
  made active, keyed layers above, a bottom layer that doesn't play, mute and solo).
