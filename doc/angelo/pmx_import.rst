.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

===============================
MikuMikuDance (PMX / VMD / VPD)
===============================

MikuMikuDance models (``.pmx``, versions 2.0 and 2.1) and motion/pose files (``.vmd`` v1/v2, ``.vpd``) imported and
exported natively as Blender 5.3 data: meshes, materials, armatures with IK angle limits and 付与 inherited motion,
morphs as shape keys, Bezier-accurate motion & orbit cameras, partial-limb Arm IK + range IK/FK baking, and
multi-slot Slotted-Action Time Editor layering. Angelo 3.0.0. Written from the formats' published layouts; no
third-party add-on code is used.

The readers & writers
=====================

``pmx_format.read_bytes`` (standard library only) reads every section into plain data: the header (signature, version,
text encoding, extra UV count and six index sizes), names and comments, vertices (position, normal, UV, up to four
extra UVs, weights of every kind: BDEF1, BDEF2, BDEF4, SDEF with its C, R0 and R1, QDEF, and the edge scale), faces,
textures, materials (colours, drawing flags, edge, texture, sphere and toon references), bones (tail, inherited rotation
or translation, fixed and local axes, external parent, IK with links and limits), morphs (group, vertex, bone, UV,
material, and 2.1's flip and impulse), display frames, rigid bodies and joints. A 2.1 file's soft bodies are counted,
not read.

``vmd_format`` (standard library only) reads and writes VMD v1/v2 binary files (bones with 64-byte Bezier interpolation
tables, morphs, cameras with 24-byte Bezier curves and orthographic flag, lights, self-shadows, and IK enable/disable
property frames) and linear-time VPD pose files (UTF-8 and Shift-JIS/CP932 with character-boundary truncation).

Nothing in an input file is trusted: every count is bounds-checked against remaining bytes before reading, morph offset
totals are capped, non-finite floats (NaN/Inf) are refused, files over the size limit are refused via bounded reads,
and every refusal names the section being parsed.

The builders & exporters
========================

``pmx_import.import_file(context, path, scale=0.08, english=False)`` (main thread) creates one mesh object (a material
slot per PMX material in file order, linear sRGB diffuse tint and alpha multiplication, batched vertex weights, and
vectorized NumPy vertex/group morph shape keys), an armature (post-scale minimum bone lengths, unweighted IK/helper
bones marked non-deforming, Pose & Edit visibility via ``PoseBone.hide``/``Bone.hide``, Blender IK constraints with
projected local-axis IK angle limits, and local-space Copy Rotation/Location constraints for 付与 inherited motion),
the main UV map, and custom normals.

Texture paths are resolved securely by ``pmx_format.texture_path``: Windows separators and case-insensitive segment
matching are supported within the model's folder and at most one parent folder (for shared sibling texture folders),
while absolute paths, Windows drive prefixes, deeper ``..`` traversals, symlink escapes, and non-image extensions are
refused.

``vmd_import.import_vmd_file`` preserves any previous actions on the armature, shape keys, and camera by stashing them
onto muted NLA tracks, keeps each bone's existing ``rotation_mode`` (Quaternion, Axis-Angle, or Euler), matches
15-byte Shift-JIS truncated names, composes aliased MMD trunk tracks (``センター``, ``グルーブ``, ``腰``, ``下半身``)
on non-MMD rigs, builds a true YXZ orbit camera rig (Target Empty + child Camera with dedicated distance and FOV Bezier
curves), supports 30 fps frame-rate resampling or switching the scene to 30 fps, and optionally layers body, face/lip,
and camera clips into one Blender 5.3 Slotted Action via ``time_editor_ops`` (preserving all Bezier handles).

``vmd_import.export_vmd_file`` evaluates posed bones (including IK, Animation Layers, and Time Editor clips), IK
on/off transitions, and shape keys with lossless plateau pruning (preserving holds and returns to neutral), and
atomically verifies the written VMD on read-back.

Where people and the agent reach it
===================================

* **File > Import / Export**, **View > Angelo > Rig > MikuMikuDance (PMX / VMD)**, **Studio Command Palette
  (Ctrl+Shift+K / Cmd+Shift+K)**, **F3 search**, and drag-and-drop (3D View, Outliner, Dope Sheet, NLA):
  ``angelo.import_pmx``, ``angelo.import_vmd``, ``angelo.export_vmd``.
* **Animator Pack Card** (``angelo.animator_pack_card``): dedicated **IK / FK Controls & Range Bake** section with
  live Arm/Leg IK/FK status chips, limb scope (Auto/Arms/Legs/All), instant Snap, guarded single-pass Range Bake
  (preserving exterior frames with ``CONSTANT`` switch boundary keys), Pose-Mode IK visibility toggle, and an
  MMD-aware 2D Rig Picker.
* **Creature Rig, Groom, Flesh & Time Card** (``angelo.v27_char_card`` → **Time Editor** tab) and typed scene-program
  action ``time_editor_clips`` (``operation: LAYER_CLIPS``): synchronized body, face/lip-sync, and camera Slotted
  Action layering with slot-typed dropdown pickers, synced speed scale, and transactional rollback.

Validation
==========

Synthetic and real Blender 5.3 suites cover PMX 2.0/2.1 parsing & security containment, VMD v1/v2 & VPD parsing,
PMX IK limits & 付与 constraints, skirted split-torso Arm IK, Pose-Mode IK visibility, guarded partial-range IK/FK
baking without exterior leakage, Bezier-preserving ``LAYER_CLIPS`` Time Editor assembly, non-destructive action
stashing, orbit camera arcs, and plateau-preserving VMD export round-trips (``test_native_pmx_format``,
``test_native_vmd_format``, ``test_native_animator_pack``, ``test_blender_mmd_ik_time_editor``).
