/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bke
 *
 * Angelo (doc/angelo/detail_kit.rst, "Native frame"): a Geometry Nodes modifier whose node group carries the ID
 * property #BKE_OBJECT_ANGELO_FRAME_TAG (a true int or boolean) keeps its object's world axes at enrollment in its
 * first "Axis X/Y/Z" vector inputs. Blender keeps that frame right at every one of its own operations that would
 * break it, at the moment it makes the change, and changes the add-on's record of it (#BKE_OBJECT_ANGELO_FRAME_RECORD,
 * a JSON string, and the kept matrix #BKE_OBJECT_ANGELO_FRAME_BASIS) with it. Local mesh objects only: an operation
 * that would have to write the frame of a linked or overridden object holding panels is refused or skips it.
 */

#include "BLI_math_matrix_types.hh"
#include "BLI_span.hh"

struct Main;
struct bNodeTree;
struct ModifierData;
struct Object;

#define BKE_OBJECT_ANGELO_FRAME_TAG "angelo_detail_frame"
#define BKE_OBJECT_ANGELO_FRAME_RECORD "angelo_detail_seen"
#define BKE_OBJECT_ANGELO_FRAME_BASIS "angelo_detail_basis"

namespace blender {

/** Whether \a md is a panels modifier (its group tagged), whether or not its frame inputs are usable. */
bool BKE_object_angelo_frame_is_panels(Object &ob, ModifierData &md);
/** Whether \a md is a panels modifier whose three axis inputs are generated constant vectors Blender can read and
 * write (not missing after an interface edit, not read from an attribute). */
bool BKE_object_angelo_frame_is_usable(Object &ob, ModifierData &md);
/** Whether any modifier of \a ob is a panels modifier. */
bool BKE_object_angelo_frame_holds_panels(Object &ob);
/** Whether Blender keeps \a ob's frames: a local mesh object (not linked, not a library override). */
bool BKE_object_angelo_frame_eligible(const Object &ob);

/** The one rule a frame must meet, here, in the add-on and for Add: each axis finite with a length within
 * [1e-8, 1e8] and the axes independent as stored (|det| > 1e-6 times the product of their lengths, computed in
 * double from the floats), so the node's float inverse exists and is finite. */
bool BKE_object_angelo_frame_admissible(const float3x3 &axes);
bool BKE_object_angelo_frame_world_admissible(const float4x4 &world);

/** Apply Transform: plan the frames of \a users (the objects whose shared mesh \a transform is about to move
 * into, their own matrices compensated) before anything changes, then commit after the mesh moved and their
 * channels were set. Planning refuses (returns false, nothing planned) when a user that is not local holds panels or
 * a corrected frame would not be admissible; the caller reports and skips the bake. */
struct AngeloFrameBake;
enum class AngeloFrameRefusal { None, NotLocal, Inadmissible };
AngeloFrameBake *BKE_object_angelo_frame_bake_plan(Span<Object *> users,
                                                   const float4x4 &transform,
                                                   AngeloFrameRefusal &r_refusal);
/** Writes the planned frames and records of the users among \a completed (those the bake moved and compensated;
 * one Blender skipped takes nothing) and frees \a bake (null is fine). */
void BKE_object_angelo_frame_bake_commit(AngeloFrameBake *bake, Span<Object *> completed);
void BKE_object_angelo_frame_bake_free(AngeloFrameBake *bake);

/** Affect Only Origins and the operations sharing its data-transform container. begin captures every object
 * using \a ob's mesh (\a ob first, holding panels or not) and returns null when none holds usable panels; it sets
 * \a r_blocked when an object using the mesh that is not local holds panels (the caller leaves the data alone).
 * Each admitted step moves the frames from their start by \a transform (the matrix moved into the mesh relative to
 * its start) and flips the mesh's winding with a reflection so faces keep their side; the start gives them back. */
struct AngeloFrameXform;
AngeloFrameXform *BKE_object_angelo_frame_xform_begin(Main &bmain, Object &ob, bool &r_blocked);
/** Whether \a transform is the start (within 1e-7: a cancel or a step back), which restores exactly. */
bool BKE_object_angelo_frame_xform_is_start(const float4x4 &transform);
/** Whether every frame can follow \a transform (the start always can). The caller moves the data only then, so a
 * step that cannot be followed (a lost axis) leaves data, frames and records at the last admitted step. */
bool BKE_object_angelo_frame_xform_admits(const AngeloFrameXform &xform, const float4x4 &transform);
void BKE_object_angelo_frame_xform_step(AngeloFrameXform &xform, const float4x4 &transform);
void BKE_object_angelo_frame_xform_end(AngeloFrameXform *xform);

/** \a ob's world matrix from its own transform and plain parent chain, when nothing that needs evaluation (animation,
 * drivers, constraints, rigid body, a bone, vertex or curve-path parent) decides it. */
bool BKE_object_angelo_frame_world_static(const Object &ob, float4x4 &r_world);

/** Enrollment: \a md (a usable panels modifier on local \a ob) takes \a world's axes, as if added there, and the
 * record notes it at the object's state now. The caller resolved and admitted \a world. */
void BKE_object_angelo_frame_enroll(Object &ob, ModifierData &md, const float4x4 &world);
/** Duplicate Modifier made \a copy on \a ob from \a source: the copy's frame is the source's, and so is its entry. */
void BKE_object_angelo_frame_duplicated(Object &ob, const ModifierData &source, ModifierData &copy);
/** \a md is being removed from \a ob: its entry goes, so a later modifier given the same uid starts afresh. */
void BKE_object_angelo_frame_removed(Object &ob, const ModifierData &md);
/** Before \a md's node group is replaced: its usable frame is kept aside, so a replacement panels group whose Axis
 * sockets have other identifiers (Blender regenerates them, dropping the old values) gets it back by name. */
void BKE_object_angelo_frame_group_changing(Object &ob, ModifierData &md);
/** Whether \a tree carries the panels tag (a true int or boolean). */
bool BKE_object_angelo_frame_group_tagged(const bNodeTree *tree);
/** \a md's node group was replaced by another. From one panels group to another (a coherent copy such as the
 * template's Make Single User, or a variant) the modifier keeps its frame and entry; into a panels group from none
 * or another kind, its entry starts pending (enrollment); out of panels, its entry goes. */
void BKE_object_angelo_frame_group_changed(Object &ob, ModifierData &md, bool was_panels);
/** After \a md's inputs were generated for its group: a pending entry is enrolled from the static world matrix when
 * there is one (otherwise it stays pending for the add-on, or for Apply Modifier, which has a scene to evaluate). */
void BKE_object_angelo_frame_group_assigned(Object &ob, ModifierData &md);
/** A consumer about to place \a md's pending frame and bake it: the frame and record as they are now, to give back
 * if the bake does not happen (null when \a md is not pending). restore gives them back and frees; free only frees. */
struct AngeloFrameRestore;
AngeloFrameRestore *BKE_object_angelo_frame_restore_point(Object &ob, ModifierData &md);
void BKE_object_angelo_frame_restore(AngeloFrameRestore *point);
void BKE_object_angelo_frame_restore_free(AngeloFrameRestore *point);
/** Whether \a md's entry is pending. */
bool BKE_object_angelo_frame_pending(Object &ob, ModifierData &md);
/** The frame check's quiet case (detail_frame._quiet): \a ob (a local mesh object, main thread) only moved, turned
 * or scaled, and its record is whole with entries none pending or of its own state, and still describes the mesh
 * (same mesh, vertex count and sampled positions). Then the kept matrix follows (written only when it differs) and
 * true is returned; otherwise nothing is touched and the add-on's full check decides. Never call it while a person's
 * operation is in progress (the add-on's hold). */
bool BKE_object_angelo_frame_quiet(Object &ob);
/** Whether a multi-user Apply Transform with \a active active keeps \a ob (another user of the mesh) where it is:
 * Blender gives \a ob the channels decomposed from its own matrix times the inverse of \a active's and bakes
 * \a active's applied channels (\a loc, \a rot, \a scale) into the mesh. Decided in double precision from the
 * channels (real arithmetic, not float rounding); false for a shear the channels cannot hold, a zero or non-finite
 * axis, or a lost zero Delta Scale axis. Constraints and parent lookups are not part of it (each user's own channels
 * are judged). */
bool BKE_object_angelo_frame_shared_apply_keeps(
    const Object &ob, const Object &active, bool loc, bool rot, bool scale);
/** Whether \a md's face choice can go to \a ob_dst: false for a panels modifier choosing faces by one of the
 * kit's private per-mesh attributes (the Selected choice) that \a ob_dst's mesh does not have. */
bool BKE_object_angelo_frame_mask_transfers(Object &ob_src, ModifierData &md, const Object &ob_dst);

}  // namespace blender
