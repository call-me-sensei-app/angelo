.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

#####################
FBX import and export
#####################

Angelo's fixes to Blender 5.3's FBX import and export, and to the FBX checks of the engine preflight
(:doc:`engine_preflight`). Each fixes a failure found on 46 public FBX files (three.js examples, assimp and ufbx test
data; Maya, 3ds Max, MotionBuilder, Blender 2.7 to 4.0, ZBrush, Marvelous, Cinema 4D, Revit and Mixamo exports; FBX
5000 to 7700, binary and ASCII), split before any run into 9 development and 37 held-out files.

Modules: in C++ ``source/blender/io/fbx`` (the native importer's bone orientation) and
``source/blender/io/alembic/exporter/abc_archive.cc``; ``io_scene_fbx`` (the Python exporter and importer);
``angelo_agent.fbx_import`` (Angelo's FBX import route); ``engine_rules``, ``engine_facts``, ``engine_fixes`` and
``engine_reimport`` (the preflight).

.. contents::
   :local:

Import
======

Bone orientation
----------------

FBX joints carry no bone direction. Blender bones point along +Y of the joint's frame, which is right for files
Blender wrote and wrong for joints whose primary axis is X (Maya, MotionBuilder, 3ds Max Biped, most engines) or Z:
both importers left 0 of 48 bones pointing at their children on a Biped character, 4 of 49 on two Maya characters
and 4 of 52 on a Mixamo one.

File > Import > FBX (``wm.fbx_import``) gains **Bone Orientation** (``bone_orientation``): ``CHILDREN``, Point at
Children (Angelo's default), or ``NODE``, Joint Y Axis (upstream's behaviour, which Blender's own regression test
``io_fbx_import_test.py`` pins). With ``CHILDREN`` each bone's frame is the joint's turned by one constant rotation C
(90 degrees about Z or X, or 180 about Z: ``bone_axis_correction_for``), chosen from the mean offset of its child
joints: kept when +Y is within 45 degrees of it, else the signed axis within 37 degrees, else kept. A bone whose
children all sit at its head, and a leaf, continues its parent's turn, so a chain keeps one roll. The rest becomes
``bind * C``; every pose and animation basis is ``inv(C) * basis * C`` (``calc_bone_pose_matrix``), and an object
parented to a bone gets ``inv(C)`` before the bone-tail offset, so the skinned and posed result is the same either
way. A connected child must meet the parent's actual tail in rest and current poses, including the parent's turn.
Its local translation must stay within 1e-4 of its rest offset at every imported transform sample: the bind offset,
or, for a leaf without its own bind matrix, the translation of its FBX local transform (its rest is the parent's
rest matrix times that transform, before the Point at Children turn).

The original orientation comparison sampled every vertex of every skinned mesh (up to 20,000 per mesh), every posed
bone head and every object origin at five points of the clips' range. ``NODE`` and ``CHILDREN`` agreed within 7.4e-7 m
(20 of 20). Bones pointing at their children afterwards: Biped 46 of 48, Maya HumanIK 47 of 49, Maya character 47 of
49, Mixamo Samba 43 of 52, Warrior 19 of 28 (the rest have children in several directions, such as hips, or none
within 37 degrees). The measured median import times were 270.4 ms for ``CHILDREN`` and 270.6 ms for ``NODE``.

Hierarchy and bind transforms
-----------------------------

The native importer accepts hierarchies up to 128 nodes deep. It rejects a deeper hierarchy before creating
scene data. If a bone's bind or offset transform has unusable axes or non-finite values, the importer reports a
warning and gives the bone its parent's orientation, or the armature's orientation at the root. It keeps a usable
head position and leaves that bone at rest.

The Python importer reports when a hierarchy exceeds its recursion budget. It only connects a child if its local
translation stays at the bind offset in every imported take. The Force Connect Children option applies the same
check. Both importers include rotation and scale pivots when checking the imported transform samples.

Angelo's own FBX imports
------------------------

Blender's Python importer reads binary FBX 7.1 and later only: an ASCII FBX or an older binary one fails, 8 of the
46 files (6 ASCII, 2 FBX 5000 to 6100). ``fbx_file`` classifies the binary header or recognizes an ASCII version
comment, header node or top-level ``Objects`` block within the same 64 KiB prefix used by Fab. The Python importer
handles little-endian binary FBX 7.1 and later. The native importer handles ASCII, including a leading UTF-8 signature, big-endian binary and
older FBX. A caller can choose the importer explicitly, as engine read-back does. One-file imports apply their
format and size checks before this choice.

Both import operators take a per-import ``angelo_texture_access`` setting.

* ``ALL`` is the standard FBX texture search and the default for File > Import.
* ``FOLDER`` holds ``angelo_texture_root``, which defaults to the FBX's folder. Linux opens the root one
  component at a time from ``/`` without following links. macOS opens it in one lookup with ``O_NOFOLLOW_ANY``,
  which refuses a link in any component and needs only search (lookup) access to the root's ancestors, not read
  access: the Fab converter's sandbox can look those up but not open them. A Python without ``os.O_NOFOLLOW_ANY``
  keeps the walk. A root spelled through ``/tmp`` or ``/var`` (links on macOS) is refused either way; Fab passes
  its resolved folder. It opens a local reference one
  component at a time relative to that handle. References with ``..`` and lookups through symbolic links,
  junctions or other reparse points are skipped, even if the target is inside the folder. On POSIX, both importers
  check the mount of each opened entry beneath the root before reading texture bytes. A lookup can still trigger
  an automount. Linux compares descriptor mount IDs, including for same-device bind mounts, using
  ``statx`` with a fallback to ``/proc/self/fdinfo``. macOS compares device IDs. An unavailable mount identity
  leaves the texture unresolved. A foreign absolute path can supply a safe basename for a lookup beside the
  FBX. The full spelling is never opened. Files with multiple hard links are skipped. The Python importer's
  optional recursive search enumerates held directories and applies the same checks to each match. Both importers
  pack the bytes from the checked file handle into a pathless image. Later image decoding uses those packed bytes.
  An unresolved texture keeps
  its material links on an empty image node. Alpha detection requires a loaded image. A confined script call can
  import the model and embedded media with this setting. External folder reads take place in the import host.
* ``EMBEDDED`` uses embedded textures only. The Python importer's ``angelo_embedded_textures_only`` option
  also selects this mode.
* ``REFERENCES`` keeps embedded textures and records other texture file names in generated, pathless image
  placeholders. The custom property ``angelo_fbx_texture_reference`` holds the basename for read-back.

Scoped imports (every policy but ``ALL``) read a texture's reference as the file wrote it, in both importers: the
Texture's relative then absolute filename, then its Video's (a Video's absolute name gets the same beside-the-FBX
retry as a Texture's). The two importers look up a reference differently beyond that: the native importer tries the
relative name, then the absolute name and its trailing components beneath the FBX's folder (``maps/ink.png`` for
``/artist/maps/ink.png``), never a recursive search; the Python importer tries the one name it picked (the relative
name when the file has one) as written and beside the FBX, then, with Image Search on, that file name anywhere
beneath the folder. So with a Video naming only ``/artist/ink.png`` and the picture at ``maps/ink.png``, Python's
search finds it and the native importer leaves the slot empty; with ``missing.png`` as the relative name and
``/artist/maps/ink.png`` as the absolute one, the native importer finds ``maps/ink.png`` and Python, searching for
``missing.png``, doesn't. Both read only inside the held folder. With no reference written anywhere, the texture's node name only labels an embedded image: it
is never looked up, recorded or matched by name. The native importer sets ufbx's
``keep_written_relative_filenames`` (an Angelo option, ``extern/ufbx/README.blender``), so an empty relative
filename is never made up from the absolute one and the file's ``DocumentUrl``. The file name a reference names is
read as Python's ``ntpath.basename`` reads it in both: a UNC share root (``//server/name.png``, either slash, after
a ``\\?\UNC\`` prefix too) names no file, so ``FOLDER`` leaves it out and ``REFERENCES`` records nothing; a full
UNC path names its last component.

Scoped imports create their own materials and images. They keep embedded textures as pathless packed images.
Both importers skip embedded payloads larger than Blender's packed-file limit and report a warning.

Team library and attachment imports use ``EMBEDDED``. Fab uses ``FOLDER`` with the download folder, and
engine-link imports use ``FOLDER`` with the asset's own folder. Their working files carry accepted texture bytes
in the imported images. Engine read-back uses ``REFERENCES`` with the engine's chosen importer and bone orientation.

Empty imports and invalid transforms
------------------------------------

Both importers cancel a parsed file with no importable objects before changing frame rate, selection, or mode.
Both importers' file failure reports use the basename when they name the file. Detailed open and parse errors
go to the local log or Python traceback.

The native importer checks the composed pose matrix and its decomposed channels before applying the pose.
An unusable pose stays at bind. Animation checks each sampled transform, scalar value and frame position before
writing float channels. An unusable bone transform uses the bind pose. An unusable object transform uses the
static transform, and an unusable scalar uses the imported static value. If the static value is unusable too,
the importer uses the identity object transform or zero for a scalar. An unrepresentable frame position is
skipped. A handle that overflows is set to its key's coordinates. The import reports these adjustments.
An unusable file frame rate uses the scene's existing frame rate for timing.

Native node depth is capped at 128 before entering Blender's recursive armature walks. The background fixture
imports a 128-joint chain and a depth-128 hierarchy with both object ancestors and bones. The lane can measure
stack use with ``-fstack-usage`` on the development build and inspect the stack pointer at the deepest call of
each walk. The two recursive bone walks run in sequence below the armature-discovery ancestors.

Export
======

No local folder in the file
---------------------------

Every FBX Blender wrote carried the absolute path of the .blend (``Original|ApplicationNativeFile``), a leak of the
user's folder names to anyone who gets the file: 46 of 46. The exporter now writes the .blend's name only, and with
Path Mode Strip Path image file names only (it still wrote each image's absolute name). Alembic wrote the .blend's
path as the archive's user description; it now writes the name. glTF, USD, OBJ, PLY and STL record no .blend
location (an image path in OBJ's or FBX's Absolute or Auto path mode is the user's choice of path mode).

Takes by Action Slot
--------------------

With All Actions, the FBX exporter wrote a take for each object and each action that could drive it, so one clip of
64 objects (one action, a slot per object, as Blender 5 makes it) became 64 takes and took 22.9 s, and an action was
written onto objects it was never made for. **Takes by Action Slot** (``bake_anim_use_action_slots``, off by
default) writes one take per action. An exported object or its camera or shape-key data claims a slot through an
assignment, a matching typed slot name or a recorded use. When there are no exported claims, the action can
contribute a take if its curves resolve on exactly one exported owner and no data-block outside the export
uses or claims it. Named slots on excluded data-blocks and action references with no assigned slot both block
this fallback. The take is named after the action, or ``object|action`` when one object contributes, as Blender
names takes. The 64-object clip exported as one take in 1.3 s.

Each take evaluates the action's claimed slots at full influence with NLA evaluation disabled. The camera and
shape-key channels sampled belong to the take's contributing objects, including takes with a slot on their data.
Owners with no animation data and owners in NLA tweak mode contribute their claimed slots, including the action
assignment stored while a strip is being tweaked. The bake creates animation data for owners that need it and
temporarily exits tweak mode as needed. The writer and source pose comparison share this evaluation. They assign an
untyped (``UNSPECIFIED``) slot on a disposable action copy, preserving the original slot's type and identifier for
future use. An active action with no slot is kept when the take only needs to suppress animation on that owner. In
normal use, on exit, including when baking raises, the bake removes the temporary actions and animation data it made
and restores each owner's action and slot assignments (active, tweaked and parked), the strips' slots, NLA state,
blend mode and influence, the animated values it saved, the frame, subframe and the scene camera. A slotless binding
is restored by remapping a private empty action to the original after assignment, which keeps Blender from
auto-assigning a remaining untyped slot; NLA tweak re-entry uses the same method. A slot created by keying in tweak
mode remains pending until the artist leaves tweak mode. Unusual bindings are not covered, for example a slot handle
that no longer names a slot of its action or names one that does not suit its owner (after a slot was deleted, after
Remap Users, or set by a script): such a binding can come back changed, or the export reports a restoration failure.
The engine export keeps a snapshot across the write and subsequent read-back. It inventories intended contributors
from their assignments, slot names, slot users and the same single-fit rule. Read-back checks keyed channels on
inactive takes and compares their motion at up to five offsets per take.

The engine preflight
====================

The FBX rules read the exporter options they are given (:doc:`engine_preflight`, "Rules"):

* ``leaf_bones`` fires only when ``add_leaf_bones`` is on (the exporter's default);
* ``absolute_paths`` does not fire with ``path_mode`` ``STRIP``;
* ``actions_one_take`` does not fire with ``bake_anim_use_all_actions`` (a take per action);
* ``clip_outside_range`` (new): a profile that writes one take of the scene's frame range (animation on, neither a
  take per NLA strip nor per action, as Unity's own Blender conversion does) cuts any animation outside it. Samba's
  547 frames became the scene's 250; 13 of 20 animated files differed after a Unity read-back. The finding names the
  object and its frames; its typed fix ``fit_scene_range`` widens the scene's frame range to hold every exported
  object's animation and never narrows it.

The read-back comparison pairs objects without geometry (empties, lights, armatures) by their origin: same-named
empties (Maya HumanIK's "Untitled" nodes) were paired by name order and reported false parent and rotation findings.

Validation
==========

* ``test_native_fbx_fixes`` (host): the import route on real headers (binary 7400, 6100 and 5000, ASCII, neither)
  and every Angelo FBX import through it; the leaf-bone, image-path and one-take findings following the options;
  ``clip_outside_range`` before, after and inside the range, and not with a take per action or per strip, without
  animation, with the FBX defaults or as glTF; same-named empties paired by place; the native alpha probe's image
  guard, independent of stack contents.
* ``test_blender_fbx_fixes`` (background): no FBX (Auto and Strip Path), Alembic, glTF, USD, OBJ, PLY or STL export
  names the .blend's folder; Strip Path writes the image's file name; an ASCII and a binary FBX import through
  ``fbx_import``; native bones point at their children by default with the mesh, the pose and a bone-parented prop
  unchanged at five frames; the Python importer keeps a moved fingertip unconnected; Takes by Action Slot writes
  ``Open`` (two objects) and ``Lamp|Blink``; a cut clip found and fixed through ``angelo_engine_fix``; basename-only
  file failure reports and local Python parse diagnostics. Claimed object, camera and shape-key slots with cleared
  animation data read back with their motion. A mixed-owner take keeps both contributors. Tweaked and stored slots
  are exported. Successful and interrupted sampling preserve a pending strip slot and the live animation state.
  A single unused slot can fit an exported owner. The slotless object fixture checks the binding and its untyped
  slot metadata after successful and interrupted bakes and source sampling. The shape-key fixture also checks
  imported motion. The fixtures exercise the legacy FBX bake modes and slotless actions in NLA tweak mode.
* ``test_blender_fbx_texture_access`` (background): texture policies through both operators, including empty slots,
  companion names from foreign absolute references, and mount refusal on Linux or macOS when the host supports
  temporary test mounts.
* ``io_fbx_import_test.py`` (Blender's): its expectations pin ``NODE``, upstream's orientation.
