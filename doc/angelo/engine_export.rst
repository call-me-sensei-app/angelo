.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

#############
Engine export
#############

An export for Unity, Unreal Engine or Godot that proves its file: the engine's preset, the preflight
(``engine_preflight.rst``), the write, and a read-back that imports the written file the way the engine's importer
reads it and compares it with the scene. The same path serves a person (File > Export > Game Engine, and chat bar
:menuselection:`+ --> Inspect --> Export for a Game Engine`) and the agent (``angelo_engine_export``). It builds on
Angelo's fixes to Blender's FBX import
and export (:doc:`fbx_io`).

Modules: ``engine_export`` (presets, the export, the read-back), ``engine_export_files`` (the byte witness and
publication), ``engine_reimport_detail`` (the deeper comparison),
``engine_reimport_channels`` (channel and motion evidence),
``engine_export_ui`` (the operator, the File > Export entry, the + menu row and the approval card),
``engine_export_card`` (the report card) and ``engine_export_menu`` (what shows before first use).

.. contents::
   :local:

Real-Time Fur
=============

For :doc:`Real-Time Fur <anime_toolkit>`, use **Game Engine** with **glTF (.glb)** selected
explicitly, including for Unity where Auto selects FBX. The GLB embeds 512 × 512
albedo and tangent normal maps. Sheen and anisotropy depend on importer support.

For a fuzzy silhouette choose **Open Engine Shaders** in the material's **Surface Effects**
panel. Copy the folder for Godot 4 or Unity 6 URP with its license. Follow the included
README to attach the script to the skinned mesh. Unity requires a glTF importer and the
fur surface must be the last submesh. Each shell renders the same coated triangles
again. Three shells cost four passes including the base. At a distance the supplied
scripts switch back to the base material. These extra passes run in the engine.

Procedural motion
=================

Connect poses on a humanoid in :doc:`ai_motion`. With the take active, select the armature or a bound mesh
in Object or Pose Mode. Choose **File > Export > Procedural Motion (.zip)** and the destination engine.
An agent can request the same ZIP with ``angelo_engine_export``, for example
``{"target": "GODOT", "format": "PROCEDURAL"}``. This format is specific to export.

The ZIP contains the player source, ``Motion.json`` and setup instructions with the pose times.
Angelo verifies the files by reading the archive back. Test playback in the destination project.
Import the matching character separately in its bind pose, with the same deform bone names, hierarchy,
scale and proportions. Keep the character upright and disable other animation writers on those bones.

* **Unity** — Use a Generic rig with Optimize Game Objects off. Attach ``AngeloMotion`` to the parent
  of the skeleton and assign the JSON asset.
* **Godot** — Attach ``angelo_motion.gd`` to a Node3D, assign the Skeleton3D and set the JSON path.
  Include ``*.json`` in the project's non-resource export filter.
* **Unreal Engine** — Copy ``AngeloMotion`` into a C++ project's Plugins directory and rebuild the editor.
  Enable the plugin and add a Poseable Mesh and an Angelo Motion component to the same actor.

The player interpolates evaluated reference samples, including approved MotionBricks transitions.
It lets game code seek, loop, adjust speed, offset individual poses and rotate a joint and its children
with ``SetPoseTurn`` (Godot uses ``set_pose_turn``). Pose indices start at zero. Use metres in Unity
and Godot and centimetres in Unreal. Reroll gaps in Angelo and export again. The game runs without an AI model.

Set travel to 0.7 to cover 70% of the horizontal distance. Motion stays inside the character.
The game controls the owner and its collision. The player anchors stationary feet during detected contacts.
Enable floor tracing for ground colliders or apply a lift per foot. Targets beyond leg reach are clamped.

Use a single active action without competing NLA strips, external constraint targets, animated scale
or shear. The limits are 512 deform bones, 10,000 frames and 250,000 bone samples per take.

Where it runs
=============

====================================================================  ========================================  =====================
Surface                                                               What runs                                 Changes the scene?
====================================================================  ========================================  =====================
File > Export > Game Engine (.fbx, .glb)                              ``engine_export.export``, then the card   no (one file written)
File > Export > Procedural Motion (.zip)                              active take and player source             no (one file written)
File > Import > VRM Avatar (.vrm) / VRM Animation (.vrma)             ``vrm_sandbox`` / ``vrm_vrma_import``     yes (undoable; drag-and-drop)
File > Export > VRM (.vrm) / VRM Animation (.vrma)                    ``vrm_export`` (VRM 1.0, 0.x, VRMA)       no (one file written)
Chat bar :menuselection:`+ --> Inspect --> Export for a Game Engine`  the same operator                         no
``angelo_engine_export``                                              the same export into the chat's file      no, after a card
                                                                      workspace, staged and published under a
                                                                      free name (never over a file)
====================================================================  ========================================  =====================

Nothing runs on the everyday path: the module registers an operator, a menu entry and a + menu row, and no handler,
timer or draw callback (``test_native_engine_preflight``, "Everyday path"). The tool is deferred
(``plan_kinds.DEFERRED_TOOLS``) and needs a window, as the web export does (``windowless_tools.WINDOW_ONLY``).

The tool and web export write into Angelo's private scratch. A completed file is transferred to the held workspace
staging directory, then published under an available name. This uses a hard link on compatible volumes and a
descriptor-to-descriptor copy otherwise. A confined script is refused writes to both staging locations.

For the agent tool and File > Export, Angelo holds the completed scratch file and streams its SHA-256 at the
start of read-back. It checks that the filename still identifies the held file and that the file's stamp is
stable on both sides of Blender's comparison. The digest stays with that scratch file's publication receipt.
Both routes require the transferred and installed bytes to match it. A scratch digest mismatch detected before
publication refuses it with ``readback_changed``. Verification of the scene comparison remains a separate report field.
If the workspace file fails installed-byte verification and rollback cannot confirm its removal, the result
reports ``unpublish_unconfirmed`` and lists its workspace-relative name in ``left_published`` with ``verified``
set to ``false``. A staging cleanup failure adds ``cleanup_error`` to that result. The report card and Copy Report
show the affected names.

File > Export keeps a name that already ends in the selected format's suffix. A suffix change uses the swapped
name if it is free, or appends the suffix to the original name when the swapped name is occupied. If both names
are occupied, export asks for a name ending in the selected format's suffix.
The file browser follows a selected shortcut or alias to its target, as in Blender's other exporters.

For an existing file, Angelo opens the picked file for writing and keeps the export in private scratch. It verifies
the held scratch descriptor against the read-back digest and rechecks the destination's authorization, folder
identity and file stamp. It then truncates the picked handle, copies from the same scratch descriptor, flushes and
syncs the write, and reads the chosen file back to verify its identity and digest. The write can succeed in a folder
that denies creation. Read-back requires read access to the file. The file keeps its ACL, owner, group, ordinary
permission bits and hard links, as with Blender's writers. The in-place write leaves any AppleDouble companion
in place. On Windows, opening through a storage provider can hydrate a data reparse point. Angelo refuses name
surrogates such as symbolic links, junctions and mount points.

For a new name, Angelo creates a temporary entry exclusively in the held destination folder. On POSIX it requests
mode ``0666`` so the filesystem applies the folder's default ACL or the umask, as appropriate. It records the mode,
sets ``0600`` before copying and verifying the bytes, and restores the recorded mode and its POSIX ACL mask before
publication. On Windows, the copy inherits the folder's ACL at creation and keeps it through the same-folder rename,
giving it the ACL a new file would inherit at the chosen name. Angelo creates the temporary file with a handle that
requests ``DELETE`` access and renames or removes it through that handle, so publishing a new name needs Windows to
grant that access when the file is created. If Windows refuses the request, export to a new name stops before writing
anything into the destination folder. Inherited ACL entries on Windows and macOS can allow reads while the temporary
file is being written. Angelo rechecks the destination before publishing with one rename and verifies the installed
identity and digest afterward. On macOS volumes with AppleDouble pairing, an occupied companion at the temporary name
blocks creating, renaming or removing that entry. An occupied companion at the chosen name blocks the rename.

A failure before the in-place write leaves the chosen file intact. An I/O failure during the write can leave a
partial file, as with Blender's writers. A verification failure after the write or rename reports that the export
was published and verification failed. If cleanup also fails, the operator reports it alongside the file outcome.
For a temporary entry in the destination folder it includes the remaining basename. Concurrent changes to the folder
or file can affect the result, including a name taken between the final check and the POSIX rename.

Across export and read-back, including failures, Angelo restores the window's scene and view layer, mode, selection,
active object, frame and subframe. A snapshot of driven RNA values and the active scene camera is restored after
frame evaluation. Unkeyed edits to animated values and a manual camera choice survive a timeline marker update in
normal use; values animated through unusual bindings (:doc:`fbx_io`) are not covered.

Presets
=======

``engine_export.preset(target, fmt)`` is the engine profile the preflight already reads
(``engine_preflight.profile``: Unity's own Blender conversion, Godot's import settings, Blender's defaults) with the
conventions of ``engine_export.PRESETS`` over it, FBX only (the glTF profiles are the engines' own):

======================  ==================================================  ========================================
Option                  Value and why                                       Evidence
======================  ==================================================  ========================================
``add_leaf_bones``      off: a ``<bone>_end`` becomes a real joint in        held-out corpus: 20 of 20 rigged files
                        Unity's, Unreal's and Godot's skeletons              gained leaf bones with Blender's default
``path_mode``           ``STRIP``: image file names only; the engines        46 of 46 files carried a local path
                        relink textures by name, and no folder of this      (below, "Privacy")
                        computer is in the file
``bake_anim_use_all_    on: a take per action, each timed from its own      Unity's one-take profile cut a 547-frame
actions``               start (an engine lists each take as a clip)          clip at the scene's 250 and shifted
                                                                            every clip a frame
``bake_anim_use_nla_    off: with strips and actions both on, the exporter  read-back: a rig's two clips arrived
strips``                writes each clip twice; with strips on and          four times; with no strip, none
                        actions off it writes none when there is no strip
``mesh_smooth_type``    ``FACE`` for Unreal: without smoothing groups UE    UE 5.8 Interchange ``FbxMesh.cpp``
                        5.8's FBX parser reports an unsupported mapping     (smoothing layer handling, read for
                        and guesses hard edges; Unity and Godot import      behaviour), engine proof below
                        the file's normals (``OFF``, their profiles')
======================  ==================================================  ========================================

Unity's preset starts from Unity's own ``Unity-BlenderToFBX.py`` profile (``unity_link_assets.UNITY_FBX``), so
everything else imports as a .blend would; the engine link's write-back keeps that profile unchanged. Godot takes
FBX from 4.3 (its own ufbx importer): ``engine_rules.TARGET_FORMATS["GODOT"]`` is ``("GLB", "FBX")``, ``AUTO`` stays
glTF (Godot's recommended format), and the Godot rules apply to its FBX as to its glTF where its source says so
(``godot_fbx``: 4 or 8 weights per vertex, empties as plain nodes, the same name rules). ``AUTO`` is FBX for Unity
and Unreal.

The read-back
=============

``engine_export.readback`` describes the exported objects before the read, imports the file into a temporary
collection with the importer that reads it as the engine does, compares, and removes everything the import made
(``engine_reimport.read_back``). Unity and Unreal read FBX
with Autodesk's SDK, which Blender's Python importer follows; Godot reads FBX with ufbx, Blender's native importer
(``READBACK``); a .glb goes through the glTF importer. A skipped or failed comparison leaves the file available
and records ``reimport_skipped`` or ``reimport_failed``.

Before the animated GLB writer evaluates its first frame, ``engine_export_state`` saves live object and shape-key
values across scenes, including paths from their existing action bindings, NLA strips and drivers. The writer
builds its tree from the evaluated scene and can reach objects in other scenes through parenting or instances.
While the writer gathers animation ranges, Angelo uses its actual object and shape-key bindings to save values
from each binding's slot, including custom properties and pose-bone RNA driven by an inactive action. Angelo
restores the action slots, NLA evaluation, solo tracks and tweak bindings before restoring the frame, then puts
back the live properties, object transforms, shape-key values and pose transforms. Strip timing survives the
temporary exit from tweak mode. The same restoration runs after an exception during sampling.

``engine_reimport`` compares hierarchy, bounds, bones added or lost, skin influences, materials, colour spaces and
local paths (``engine_preflight.rst``, "Re-import comparison"); objects without geometry now pair by their origin
(same-named empties paired by name order before). ``engine_reimport_detail`` adds, per paired object:

================================  ==================================================================================
Code                              Looks for
================================  ==================================================================================
``reimport_rotation``,            a static object's world rotation (0.5 degrees) and scale (1 %); a light's or a
``reimport_scale``                camera's scale draws nothing and is not compared
``reimport_bone_rest``,           each bone's rest head (0.5 % of the skeleton, 1 mm), direction and roll (1 degree;
``reimport_bone_axes``,           info: engines don't draw bones), parent
``reimport_bone_parent``
``reimport_topology``,            vertex and corner counts; corner normals in the rest pose (more than 1 % of 4,000
``reimport_normals``              evenly spaced corners turned by more than 5 degrees: smoothing changed). Rest pose,
                                  because a file's normals arrive as custom normals, which a pose carries differently
                                  from recomputed ones: a posed comparison reported shading that is the same in the
                                  engine
``reimport_uv_maps``              the number of UV maps
``reimport_shape_keys``,          every shape key by name, and how far each moves the mesh (1 %, 0.1 mm)
``reimport_shape_key_reach``
``reimport_media_missing``        each linked image's bytes at the corresponding material input. GLB can bind one
                                  embedded payload to metallic, roughness and occlusion inputs. An FBX reference
                                  carries the texture's name. The engine needs the image separately when embedding
                                  is off.
``reimport_clip_length``,         every take's length (one frame), measured from its own start, and where
``reimport_pose``,                every bone or the object is at five points of it. Samples compare position,
``reimport_animation_lost``,      rotation and scale, with bones compared in world deformation axes (1 degree;
``reimport_clips``                0.5 degrees for objects, 1 % scale). FBX take identities come from AnimationStack
                                  names, including numbered names and names shortened by the importer.
``reimport_take_slot``            a keyed imported slot for every contributing object, camera data-block and shape
                                  key data-block in each take. Several imported actions of one take count once.
``reimport_take_channel``         each keyed path and array index within a slot, with sampled values where pose
                                  comparison does not cover the property.
``reimport_take_evidence``        incomplete source or motion evidence for a binding or take. The verdict warns.
``reimport_take_slot_conflict``   competing source slots for one owner in an FBX take. Each slot is reported.
``reimport_nla_track_skipped``    NLA tracks with several unmuted action strips skipped by the GLB Actions preset.
================================  ==================================================================================

FBX expectations come from active actions, stored actions in NLA tweak mode, NLA strips and named action slots.
Claims include owners without animation data and owners in NLA tweak mode. If a multi-object take
survives under an unambiguous single-object stack name, Angelo checks the surviving binding and reports the
missing ones. Each distinct explicit slot counts once per owner and take. When slots compete on one owner,
the comparison still has a reference binding and the report marks independent verification of those slots
incomplete. The FBX preset writes one slot per owner in a take. Matching property paths supply an intended take
when they fit exactly one exported owner and there are no claims or uses outside the export set. The writer and
inventory both apply that rule. The glTF Actions preset keeps distinct slots of the same action on one owner.
The first binding uses the action name and each additional binding uses the action name followed by a hyphen
and the slot name. The report follows the writer's Actions-mode warnings
for tracks with several unmuted action strips, even when one of their actions exports through another binding.
This includes tracks the writer inspects on objects, shape keys, materials and shader node trees while preparing
animation ranges, including variant-only materials. Each finding identifies the track, its owner and the total
strip count recorded by the writer.

Engines play each clip from its own start. FBX pose samples use the writer's frame grid starting at the exact
fractional source time. The comparison reuses those offsets after re-basing and evaluates the source with the
same action and NLA state as the bake, including parents and constraint targets. A changed rotation representation
requires a complete keyed rotation and matching poses. Camera data, shape keys and other paths without a pose
comparison use sampled channel values. Both formats compare motion at up to five offsets per take. Motion
between those offsets can differ even when the channel and clip duration match. This comparison adds scene
evaluations as the number of takes grows. Scalar channels require no additional scene evaluation. The GLB media
check compares bound payload presence at each input.

The report and the card
-----------------------

``export`` returns the preset, preflight and read-back findings, the measured size, and ``verified`` as
``true``, ``false`` or ``"skipped"``. A verified comparison can have ``clean``, ``warnings`` or ``errors``
as its verdict. For compared motion, ``readback.motion_sample_offsets`` records the limit of five and the card,
Copy Report and tool result describe the sampling limit. An incomplete comparison reports ``unverified``.
The tool reports ``published`` and gives the workspace-relative ``output`` when available. Failures carry a closed
code and phase. A cleanup report follows the publication state, including partial publication. Exporter diagnostics
stay in the local log. ``for_agent`` groups both lists by rule as ``angelo_engine_check`` does
(``engine_findings.summarize``). The card and Copy Report show the verdict and each rule's count. The card shows
problems first and folds notes. Animation findings identify the affected owner and take or NLA track, and the
affected slot or channels when available. The card and Copy Report use the interface language's list separator
and reading order for channel names.
Every finding code has a translated title
(``engine_export_card.TITLES``, kept complete by ``test_native_engine_export``). The agent's export opens no card: its
step's row says the verdict ("Done, with problems") and offers Show Report (``step_reports``), which builds the same
card from the step's result using the rule examples supplied by ``for_agent``, with Show in Folder while the file
is still in the chat's workspace.

The FBX import and export it builds on
======================================

The native importer's Bone Orientation (bones that point at their children), the Python importer's moving tips,
Angelo's ASCII and pre-7.1 FBX imports, Takes by Action Slot and the FBX and Alembic exports without local folders
are fixes to Blender's own FBX IO, described with their held-out measurements in :doc:`fbx_io`. The presets use
them; the Godot read-back imports with the native importer and ``NODE``, joints as written, as Godot's own ufbx
importer reads them.

Validation
==========

* ``test_native_engine_export`` (host): the tool's arguments and refusals, its place in the families, titles,
  activity, approvals and window-only list, every preset, the rules following the preset, the comparison's decisions,
  and the card laid out with a fake view. The report tests include incomplete FBX bindings, skipped GLB tracks,
  and localized channel lists in both cards and Copy Report.
* ``test_native_engine_export_routes`` (host) checks confinement, same-size scratch edits after read-back on both
  routes, direct writes in a folder that denies creation, new-name permissions and rename, destination and
  AppleDouble checks, cleanup errors alongside publication outcomes, and closed web failures on immediate and
  deferred chat rows.
* ``test_native_engine_preflight`` (host): Godot FBX in every rule's scope where its source covers it.
* ``test_blender_engine_export`` (background) checks FBX and glTF before and after changing an asset. It covers
  a new browser FBX and an overwritten GLB, packed GLB bindings, channel loss within inactive takes, FBX
  contributions in tweak mode, excluded claims in Selected Only, competing slots and repeated uses of one slot,
  distinct glTF slots and skipped multi-strip tracks, motion loss between samples, fractional and long names,
  scene values from inactive actions on success and after a sampling failure, both export routes refusing FBX and
  GLB byte changes after read-back, a filename rewritten after the picker check, and native staging retention and
  disposal.
* ``test_blender_fbx_e2e_gui`` (window) checks folder-scoped FBX imports, approved Unity and web exports, Unity
  texture findings, the web read-back, and replacement through the engine export operator with a one-call vouch.
* ``eval_engine_export_tasks`` (live, billed): the ``engine-export`` set, two held-out requests graded on the file
  whatever route the agent takes (below, "Agent proof").
* ``fbx_engine_e2e`` (manual): ``fetch_fbx_corpus.py`` fetches the corpus (46 public files pinned by commit and
  sha256; fixed before any run: 9 DEV, 37 HELD_OUT), ``probe_corpus.py`` probes both importers and every engine
  export, ``make_exports.py`` records the source mesh and take inventory before writing each file, and
  ``run_engines.py`` imports them in Godot, Unity and Unreal. A missing mesh, missing required evidence or a failed
  comparison makes the runner exit unsuccessfully after writing its summary. The expected take inventory
  follows source action assignments, NLA strips and named slots independently of exporter discovery.

Held-out results
----------------

These measurements predate the current read-back checks and independent source inventory. They record the earlier
comparison with origin/main 0f4226a16eb on all 46 files (37 held out).

==========================================  ======================  ==============================================
Class                                       Before                  After
==========================================  ======================  ==============================================
Python importer can't read the file         8 of 46 (6 ASCII, 2     Angelo's own imports send them to the native
(ASCII, older than FBX 7.1)                 FBX 5000 to 6100)       importer, which reads all 46
Bones don't point at their children         Biped 0/48, Maya        46/48, 47/49, 43/52, 19/28; skin, pose and
                                            HumanIK 4/49, Mixamo    every vertex unchanged on all 20 rigged files
                                            4/52, Warrior 1/28      (largest gap 7.4e-7 m)
Leaf bones added by every engine export     20 of 20 rigged files   none (preset)
A local path in every FBX Blender wrote     46 of 46                none
Unity clip cut at the scene range, shifted  13 of 20 animated       none (a take per action)
a frame
A clip of several objects as a take per     64 takes, 22.9 s        one take, 1.3 s
object
Read-back findings on all 46 x 3 engines    every file              one: an FBX 5000 3ds Max rig whose mesh (local
                                                                    scale 100 under a 0.01 armature) reads back
                                                                    100 times larger through ufbx (Godot's
                                                                    importer) but not through the Python one;
                                                                    "Engine proof" says which engines agree
==========================================  ======================  ==============================================

The remaining warnings are preflight facts of the source files themselves (an armature at 0.01 scale and 90
degrees from Mixamo and Maya, several root bones for Unreal, hidden helpers), each with its fix.

Engine proof
------------

``run_engines.py`` imports every export in Godot 4.7.2 (headless), Unity 6000.5.6f1 (batchmode) and Unreal Engine
5.8 (``-nullrhi``) with each engine's defaults and compares what the engine made with Angelo's expectations, written
before any engine saw a file, in terms no engine's axes or handedness change: the model's height on the engine's up
axis in metres, its other two extents, each rig's own bone map and distances with no added leaf bones, the length
of each named clip, and every shape key. One imported skeleton can satisfy one source rig. Unity reports skin
roots and transform parent identities so the grader can also identify distinct unskinned rig subtrees. Generate
fresh source and engine receipts to grade multiple Unity rigs by this evidence.

Measurements
============

GCP c2d-highcpu-56 (Linux, AMD EPYC 7B13), Angelo built from this branch, shared with another lane's builds (load
average 7 to 10): treat the times as contended. Medians over the 46 corpus files, each engine's FBX preset:

=============================================  ==============  ==============  ==============
Step                                           Unity           Unreal          Godot
=============================================  ==============  ==============  ==============
Export (``export_ms``), median / p90 / max     12 / 331 /      11 / 320 /      11 / 319 /
                                               1,437 ms        1,518 ms        1,664 ms
Read-back (``readback.ms``), median / p90 /    20 / 248 /      19 / 352 /      12 / 192 /
max                                            2,271 ms        2,157 ms        1,193 ms
=============================================  ==============  ==============  ==============

The largest file (Mixamo Samba, 3.7 MB, 52 bones, 547 frames) exports in 1.4 to 1.7 s and reads back in 0.4 to
0.7 s. The read-back is the export's own cost: what it adds to an engine export the agent asks for is a second
import, against the turns a model spends writing an exporter script and a check by itself (the agent proof,
below). Nothing runs on the everyday path.

Native import with ``CHILDREN`` against ``NODE`` over the 20 rigged files, 5 alternating repetitions, medians:
270.4 ms against 270.6 ms in total: the bone turn costs nothing measurable. The native importer against the Python
one on the 38 files both read: 378 ms against 1,732 ms in total (4.6 times faster). Takes by Action Slot on the
64-object clip: 22.9 s to 1.3 s.

Agent proof
===========

One billed trial of the ``engine-export`` live set (``eval_engine_export_tasks``: two held-out requests written before
the run, graded on the file whatever route the agent takes), Opus 5.5 on the Angelo Agent Test profile's
subscription, on Mac 1: pending.

Limits
======

* Bones whose children point in several directions (hips, chest) keep their joint axis when no axis is within 37
  degrees of the mean; their skinning is unaffected.
* The read-back stands in for the engine's importer; the engine proof is what shows the engine's own result.
