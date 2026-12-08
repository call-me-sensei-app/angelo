/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

struct _object;

namespace blender {
/* The ``_angelo_stage`` link functions (BKE_angelo_stage_links.hh). Each runs on the main thread
 * only and is refused while Undo restores Main; an invalid request is a ValueError and writes
 * nothing. */

/** ``relink(ids, pairs) -> (outside, journal)``: #BKE_angelo_stage_relink (replays once). */
_object *BPY_angelo_stage_relink(_object *self, _object *args);
/** ``unrelink(journal) -> (restored, skipped)``: #BKE_angelo_stage_unrelink. */
_object *BPY_angelo_stage_unrelink(_object *self, _object *journal);
/** ``links(ids) -> [(owner, holder, target, flags)]``: #BKE_angelo_stage_links. */
_object *BPY_angelo_stage_links(_object *self, _object *ids);
/** ``persisted_link_counts(root, owned_ids) -> (totals, per_id)``: #BKE_angelo_stage_persisted_link_counts. */
_object *BPY_angelo_stage_persisted_link_counts(_object *self, _object *args);
/** ``reach(roots, exclude, limit) -> (reached or None, animated)``: #BKE_angelo_stage_reach. */
_object *BPY_angelo_stage_reach(_object *self, _object *args);
/** ``stand_in(like)``: #BKE_angelo_stage_stand_in, or None. */
_object *BPY_angelo_stage_stand_in(_object *self, _object *like);
/** ``copy_plain(id)``: #BKE_angelo_stage_copy_plain, or None. */
_object *BPY_angelo_stage_copy_plain(_object *self, _object *id);
/** Copy the source Scene's saved settings into a held stage. */
_object *BPY_angelo_stage_seed_scene_settings(_object *self, _object *args);
/** ``copy_isolated(id)``: isolated stage copy of an original ID in Main, or None. */
_object *BPY_angelo_stage_copy_isolated(_object *self, _object *id);
/** ``copy_isolated_batch(sources, count=1)``: isolated copies, validating distinct sources once. */
_object *BPY_angelo_stage_copy_isolated_batch(_object *self, _object *args);
_object *BPY_angelo_stage_session_uid_last(_object *self, _object *args);
/** Add the ``LINK_*`` flag constants to the ``_angelo_stage`` module; false with an error set. */
bool BPY_angelo_stage_add_link_flags(_object *module);
}  // namespace blender
