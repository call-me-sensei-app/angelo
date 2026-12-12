/* SPDX-FileCopyrightText: 2013 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup depsgraph
 *
 * Evaluation engine entry-points for Depsgraph Engine.
 */

#include "BKE_angelo_document_resume.hh"
#include "BKE_camera_autofocus.hh"
#include "BKE_object_types.hh"
#include "BKE_scene.hh"

#include "DNA_camera_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"

#include "BLI_vector.hh"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_query.hh"
#include "DEG_depsgraph_writeback_sync.hh"

#include "intern/eval/deg_eval.h"
#include "intern/eval/deg_eval_copy_on_write.h"
#include "intern/eval/deg_eval_flush.h"
#include "intern/eval/deg_eval_transform_fast_lane.hh"

#include "intern/node/deg_node.hh"
#include "intern/node/deg_node_id.hh"
#include "intern/node/deg_node_operation.hh"

#include "intern/depsgraph.hh"
#include "intern/depsgraph_tag.hh"

namespace blender {

/**
 * The Angelo camera autofocus pass (BKE_camera_autofocus.hh): after an evaluation, so every
 * surface a camera's frame point can hit is final. Only reads this graph's evaluated data and
 * writes its own evaluated cameras' runtime: never original data, whatever the write-back mode.
 */
static void evaluate_camera_autofocus(deg::Depsgraph *deg_graph)
{
  if (!deg_graph->has_autofocus_camera) {
    return; /* No camera in this graph can use autofocus: one flag test, nothing else. */
  }
  /* Only cameras that ask for autofocus, or still hold a result to clear: with none, the pass
   * ends here after one lookup per camera object in the graph. */
  Vector<Object *, 4> cameras_eval;
  for (Object *camera_object : deg_graph->camera_objects) {
    const deg::IDNode *id_node = deg_graph->find_id_node(&camera_object->id);
    if (id_node == nullptr || !deg::deg_eval_copy_is_expanded(id_node->id_cow)) {
      continue;
    }
    Object *camera_eval = reinterpret_cast<Object *>(id_node->id_cow);
    const bool asks = camera_eval->type == OB_CAMERA && camera_eval->data != nullptr &&
                      bke::camera_autofocus::is_active(*id_cast<const Camera *>(camera_eval->data));
    if (asks || camera_eval->runtime->camera_autofocus.has_distance) {
      cameras_eval.append(camera_eval);
    }
  }
  if (cameras_eval.is_empty()) {
    return;
  }
  bke::camera_autofocus::evaluate(*reinterpret_cast<::blender::Depsgraph *>(deg_graph), cameras_eval);
}

static void deg_flush_updates_and_refresh(deg::Depsgraph *deg_graph,
                                          const DepsgraphEvaluateSyncWriteback sync_writeback)
{
  /* Angelo: drivers and other code the evaluation runs never replace the document the caller
   * resumes in (every caller: scene updates, motion paths, renders, previews, bakes). */
  const bke::angelo::DocumentResumeScope resume_scope;
  BLI_assert(!deg_graph->need_update_relations);

  /* Update the time on the cow scene. */
  if (deg_graph->scene_cow) {
    BKE_scene_frame_set(deg_graph->scene_cow, deg_graph->frame);
  }

  /* Tier 2 compiled transform fast-lane: when ONLY opt-in pure Object transforms are dirty and
   * all runtime fail-closed invariants hold, evaluate contiguous DFS-preorder subtrees directly
   * without FlushQueue, entry_tags, or operation scheduling. Any failure promotes pending roots
   * into `entry_tags` and falls through cleanly to standard flush + evaluation. */
  if (deg_graph->has_fast_lane_dirty()) {
    const uint64_t update_count = deg_graph->update_count;
    if (deg::try_evaluate_transform_fast_lane(deg_graph)) {
      if (deg_graph->update_count != update_count && !deg_graph->checkpoint_evaluation_aborted) {
        evaluate_camera_autofocus(deg_graph);
      }
      return;
    }
  }

  deg::graph_tag_ids_for_visible_update(deg_graph);
  deg::deg_graph_flush_updates(deg_graph);
  BLI_assert(deg_graph->sync_writeback_callbacks.is_empty());
  deg_graph->sync_writeback = sync_writeback;
  const uint64_t update_count = deg_graph->update_count;
  deg::deg_evaluate_on_refresh(deg_graph);
  if (deg_graph->update_count != update_count) {
    deg_graph->invalidate_transform_delta_ring();
    if (!deg_graph->checkpoint_evaluation_aborted) {
      evaluate_camera_autofocus(deg_graph);
    }
  }

  if ((deg_graph->sync_writeback == DEG_EVALUATE_SYNC_WRITEBACK_YES) && deg_graph->is_active) {
    for (std::function<void()> &fn : deg_graph->sync_writeback_callbacks) {
      fn();
    }
  }
  deg_graph->sync_writeback = DEG_EVALUATE_SYNC_WRITEBACK_NO;
  deg_graph->sync_writeback_callbacks.clear();
}

void DEG_evaluate_on_refresh(Depsgraph *graph, const DepsgraphEvaluateSyncWriteback sync_writeback)
{
  deg::Depsgraph *deg_graph = reinterpret_cast<deg::Depsgraph *>(graph);
  const Scene *scene = DEG_get_input_scene(graph);
  const float frame = BKE_scene_frame_get(scene);
  const float ctime = BKE_scene_ctime_get(scene);

  if (deg_graph->frame != frame || ctime != deg_graph->ctime) {
    deg_graph->tag_time_source();
    deg_graph->frame = frame;
    deg_graph->ctime = ctime;
  }
  else if (scene->id.recalc & ID_RECALC_FRAME_CHANGE) {
    /* Comparing depsgraph & scene frame fails in the case of undo,
     * since the undo state is stored before updates from the frame change have been applied.
     * In this case reading back the undo state will behave as if no updates on frame change
     * is needed as the #Depsgraph.ctime & frame will match the values in the input scene.
     * Use #ID_RECALC_FRAME_CHANGE to detect that recalculation is necessary. see: #66913. */
    deg_graph->tag_time_source();
  }

  deg_flush_updates_and_refresh(deg_graph, sync_writeback);
}

void DEG_evaluate_on_framechange(Depsgraph *graph,
                                 float frame,
                                 const DepsgraphEvaluateSyncWriteback sync_writeback)
{
  deg::Depsgraph *deg_graph = reinterpret_cast<deg::Depsgraph *>(graph);
  const Scene *scene = DEG_get_input_scene(graph);

  deg_graph->tag_time_source();
  deg_graph->frame = frame;
  deg_graph->ctime = BKE_scene_frame_to_ctime(scene, frame);
  deg_flush_updates_and_refresh(deg_graph, sync_writeback);
}

}  // namespace blender
