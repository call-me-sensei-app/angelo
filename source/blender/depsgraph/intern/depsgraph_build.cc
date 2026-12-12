/* SPDX-FileCopyrightText: 2013 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup depsgraph
 *
 * Methods for constructing depsgraph.
 */

#include "BLI_listbase.hh"
#include "BLI_set.hh"
#include "BLI_threads.hh"
#include "BLI_utildefines.hh"
#include "BLI_vector.hh"

#include "DNA_cachefile_types.h"
#include "DNA_camera_types.h"
#include "DNA_collection_types.h"
#include "DNA_layer_types.h"
#include "DNA_node_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"
#include "DNA_sound_types.h"
#include "DNA_vfont_types.h"

#include "BKE_collection.hh"
#include "BKE_global.hh"
#include "BKE_idtype.hh"
#include "BKE_layer.hh"
#include "BKE_main.hh"
#include "BKE_scene.hh"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_build.hh"
#include "DEG_depsgraph_debug.hh"

#include "builder/deg_builder_relations.h"
#include "builder/pipeline_all_objects.h"
#include "builder/pipeline_compositor.h"
#include "builder/pipeline_from_collection.h"
#include "builder/pipeline_from_ids.h"
#include "builder/pipeline_render.h"
#include "builder/pipeline_view_layer.h"

#include "intern/debug/deg_debug.h"
#include "intern/eval/deg_eval_transform_fast_lane.hh"

#include "intern/eval/deg_eval_copy_on_write.h"

#include "intern/node/deg_node.hh"
#include "intern/node/deg_node_component.hh"
#include "intern/node/deg_node_id.hh"
#include "intern/node/deg_node_operation.hh"
#include "intern/node/deg_node_time.hh"

#include "intern/depsgraph_registry.hh"
#include "intern/depsgraph_relation.hh"
#include "intern/depsgraph_tag.hh"
#include "intern/depsgraph_type.hh"

namespace blender {

/* ****************** */
/* External Build API */

static deg::NodeType deg_build_scene_component_type(eDepsSceneComponentType component)
{
  switch (component) {
    case DEG_SCENE_COMP_PARAMETERS:
      return deg::NodeType::PARAMETERS;
    case DEG_SCENE_COMP_ANIMATION:
      return deg::NodeType::ANIMATION;
    case DEG_SCENE_COMP_SEQUENCER:
      return deg::NodeType::SEQUENCER;
    case DEG_SCENE_COMP_COMPOSITOR:
      return deg::NodeType::COMPOSITOR;
  }
  return deg::NodeType::UNDEFINED;
}

static deg::DepsNodeHandle *get_node_handle(DepsNodeHandle *node_handle)
{
  return reinterpret_cast<deg::DepsNodeHandle *>(node_handle);
}

void DEG_add_scene_relation(DepsNodeHandle *node_handle,
                            Scene *scene,
                            eDepsSceneComponentType component,
                            const char *description)
{
  deg::NodeType type = deg_build_scene_component_type(component);
  deg::ComponentKey comp_key(&scene->id, type);
  deg::DepsNodeHandle *deg_node_handle = get_node_handle(node_handle);
  deg_node_handle->builder->add_node_handle_relation(comp_key, deg_node_handle, description);
}

static void add_camera_parameters_relation(DepsNodeHandle *node_handle,
                                           Camera *camera,
                                           const char *description)
{
  deg::DepsNodeHandle *deg_node_handle = get_node_handle(node_handle);
  deg::ComponentKey parameters_key(&camera->id, deg::NodeType::PARAMETERS);
  deg_node_handle->builder->add_node_handle_relation(parameters_key, deg_node_handle, description);
}

void DEG_add_scene_camera_relation(DepsNodeHandle *node_handle,
                                   Scene *scene,
                                   eDepsObjectComponentType component,
                                   const char *description)
{
  if (scene->camera != nullptr) {
    DEG_add_object_relation(node_handle, scene->camera, component, description);
    if (scene->camera->type == OB_CAMERA) {
      add_camera_parameters_relation(
          node_handle, reinterpret_cast<Camera *>(scene->camera->data), description);
    }
  }

  /* Like DepsgraphNodeBuilder::build_scene_camera(), we also need to account for other cameras
   * referenced by markers. */
  for (TimeMarker &marker : scene->markers) {
    if (!ELEM(marker.camera, nullptr, scene->camera)) {
      DEG_add_object_relation(node_handle, marker.camera, component, description);
      if (marker.camera->type == OB_CAMERA) {
        add_camera_parameters_relation(
            node_handle, reinterpret_cast<Camera *>(marker.camera->data), description);
      }
    }
  }
}

void DEG_add_object_relation(DepsNodeHandle *node_handle,
                             Object *object,
                             eDepsObjectComponentType component,
                             const char *description)
{
  deg::NodeType type = deg::nodeTypeFromObjectComponent(component);
  deg::ComponentKey comp_key(&object->id, type);
  deg::DepsNodeHandle *deg_node_handle = get_node_handle(node_handle);
  deg_node_handle->builder->add_node_handle_relation(comp_key, deg_node_handle, description);
}

bool DEG_object_has_geometry_component(Object *object)
{
  return deg::geometry_tag_to_component(&object->id) == deg::NodeType::GEOMETRY;
}

void DEG_add_collection_geometry_relation(DepsNodeHandle *node_handle,
                                          Collection *collection,
                                          const char *description)
{
  deg::OperationKey operation_key{
      &collection->id, deg::NodeType::GEOMETRY, deg::OperationCode::GEOMETRY_EVAL_DONE};
  deg::DepsNodeHandle *deg_node_handle = get_node_handle(node_handle);
  deg_node_handle->builder->add_node_handle_relation(operation_key, deg_node_handle, description);
}

void DEG_add_collection_hierarchy_relation(DepsNodeHandle *node_handle,
                                           Collection *collection,
                                           const char *description)
{
  /* Collections flush a copy-on-evaluation tag to their hierarchy (the exception in
   * #DepsgraphRelationBuilder::build_copy_on_eval_relations), which an unlink or link sets. */
  deg::OperationKey operation_key{
      &collection->id, deg::NodeType::HIERARCHY, deg::OperationCode::HIERARCHY};
  deg::DepsNodeHandle *deg_node_handle = get_node_handle(node_handle);
  /* A partial graph (the render pipeline's, built from a camera's dependencies) may hold the
   * dependent without the collection: nothing there can change its lists, so no relation. */
  if (!deg_node_handle->builder->has_operation(operation_key)) {
    return;
  }
  deg_node_handle->builder->add_node_handle_relation(operation_key, deg_node_handle, description);
}

void DEG_add_collection_geometry_customdata_mask(DepsNodeHandle *node_handle,
                                                 Collection *collection,
                                                 const CustomData_MeshMasks *masks)
{
  FOREACH_COLLECTION_OBJECT_RECURSIVE_BEGIN (collection, ob) {
    DEG_add_customdata_mask(node_handle, ob, masks);
    if (ob->type == OB_EMPTY && ob->instance_collection != nullptr) {
      DEG_add_collection_geometry_customdata_mask(node_handle, ob->instance_collection, masks);
    }
  }
  FOREACH_COLLECTION_OBJECT_RECURSIVE_END;
}

void DEG_add_node_tree_output_relation(DepsNodeHandle *node_handle,
                                       bNodeTree *node_tree,
                                       const char *description)
{
  deg::OperationKey ntree_output_key(
      &node_tree->id, deg::NodeType::NTREE_OUTPUT, deg::OperationCode::NTREE_OUTPUT);
  deg::OperationKey ntree_preprocess_key(&node_tree->id,
                                         deg::NodeType::NTREE_GEOMETRY_PREPROCESS,
                                         deg::OperationCode::NTREE_GEOMETRY_PREPROCESS);
  deg::DepsNodeHandle *deg_node_handle = get_node_handle(node_handle);
  deg_node_handle->builder->add_node_handle_relation(
      ntree_output_key, deg_node_handle, description);
  deg_node_handle->builder->add_node_handle_relation(
      ntree_preprocess_key, deg_node_handle, description, deg::RELATION_FLAG_NO_FLUSH);
}

void DEG_add_object_cache_relation(DepsNodeHandle *node_handle,
                                   CacheFile *cache_file,
                                   eDepsObjectComponentType component,
                                   const char *description)
{
  deg::NodeType type = deg::nodeTypeFromObjectComponent(component);
  deg::ComponentKey comp_key(&cache_file->id, type);
  deg::DepsNodeHandle *deg_node_handle = get_node_handle(node_handle);
  deg_node_handle->builder->add_node_handle_relation(comp_key, deg_node_handle, description);
}

void DEG_add_bone_relation(DepsNodeHandle *node_handle,
                           Object *object,
                           const char *bone_name,
                           eDepsObjectComponentType component,
                           const char *description)
{
  deg::NodeType type = deg::nodeTypeFromObjectComponent(component);
  deg::ComponentKey comp_key(&object->id, type, bone_name);
  deg::DepsNodeHandle *deg_node_handle = get_node_handle(node_handle);
  deg_node_handle->builder->add_node_handle_relation(comp_key, deg_node_handle, description);
}

void DEG_add_vfont_relation(DepsNodeHandle *handle, VFont *vfont, const char *description)
{
  deg::OperationKey operation_key(
      &vfont->id, deg::NodeType::PARAMETERS, deg::OperationCode::PARAMETERS_EXIT);
  deg::DepsNodeHandle *deg_node_handle = get_node_handle(handle);
  deg_node_handle->builder->add_node_handle_relation(operation_key, deg_node_handle, description);
}

void DEG_add_sound_relation(DepsNodeHandle *handle, bSound *sound, const char *description)
{
  deg::OperationKey operation_key(
      &sound->id, deg::NodeType::AUDIO, deg::OperationCode::SOUND_EVAL);
  deg::DepsNodeHandle *deg_node_handle = get_node_handle(handle);
  deg_node_handle->builder->add_node_handle_relation(operation_key, deg_node_handle, description);
}

void DEG_add_object_pointcache_relation(DepsNodeHandle *node_handle,
                                        Object *object,
                                        eDepsObjectComponentType component,
                                        const char *description)
{
  deg::NodeType type = deg::nodeTypeFromObjectComponent(component);
  deg::ComponentKey comp_key(&object->id, type);
  deg::DepsNodeHandle *deg_node_handle = get_node_handle(node_handle);
  deg::DepsgraphRelationBuilder *relation_builder = deg_node_handle->builder;
  /* Add relation from source to the node handle. */
  relation_builder->add_node_handle_relation(comp_key, deg_node_handle, description);
  /* Node deduct point cache component and connect source to it. */
  ID *id = DEG_get_id_from_handle(node_handle);
  deg::ComponentKey point_cache_key(id, deg::NodeType::POINT_CACHE);
  deg::Relation *rel = relation_builder->add_relation(comp_key, point_cache_key, "Point Cache");
  if (rel != nullptr) {
    rel->flag |= deg::RELATION_FLAG_FLUSH_USER_EDIT_ONLY;
  }
  else {
    fprintf(stderr, "Error in point cache relation from %s to ^%s.\n", object->id.name, id->name);
  }
}

void DEG_add_generic_id_relation(DepsNodeHandle *node_handle, ID *id, const char *description)
{
  deg::OperationKey operation_key(
      id, deg::NodeType::GENERIC_DATABLOCK, deg::OperationCode::GENERIC_DATABLOCK_UPDATE);
  deg::DepsNodeHandle *deg_node_handle = get_node_handle(node_handle);
  deg_node_handle->builder->add_node_handle_relation(operation_key, deg_node_handle, description);
}

void DEG_add_depends_on_transform_relation(DepsNodeHandle *node_handle, const char *description)
{
  deg::DepsNodeHandle *deg_node_handle = get_node_handle(node_handle);
  deg_node_handle->builder->add_depends_on_transform_relation(deg_node_handle, description);
}

void DEG_add_time_source_relation(DepsNodeHandle *node_handle, const char *description)
{
  const deg::TimeSourceKey time_src_key;
  deg::DepsNodeHandle *deg_node_handle = get_node_handle(node_handle);
  deg_node_handle->builder->add_node_handle_relation(time_src_key, deg_node_handle, description);
}

void DEG_add_special_eval_flag(DepsNodeHandle *node_handle, ID *id, uint32_t flag)
{
  deg::DepsNodeHandle *deg_node_handle = get_node_handle(node_handle);
  deg_node_handle->builder->add_special_eval_flag(id, flag);
}

void DEG_add_customdata_mask(DepsNodeHandle *node_handle,
                             Object *object,
                             const CustomData_MeshMasks *masks)
{
  deg::DepsNodeHandle *deg_node_handle = get_node_handle(node_handle);
  deg_node_handle->builder->add_customdata_mask(object, deg::DEGCustomDataMeshMasks(masks));
}

ID *DEG_get_id_from_handle(DepsNodeHandle *node_handle)
{
  deg::DepsNodeHandle *deg_handle = get_node_handle(node_handle);
  return deg_handle->node->owner->owner->id_orig;
}

Depsgraph *DEG_get_graph_from_handle(DepsNodeHandle *node_handle)
{
  deg::DepsNodeHandle *deg_node_handle = get_node_handle(node_handle);
  deg::DepsgraphRelationBuilder *relation_builder = deg_node_handle->builder;
  return reinterpret_cast<Depsgraph *>(relation_builder->getGraph());
}

/* ******************** */
/* Graph Building API's */

void DEG_graph_build_from_view_layer(Depsgraph *graph)
{
  deg::ViewLayerBuilderPipeline builder(graph);
  builder.build();
}

void DEG_graph_build_for_all_objects(Depsgraph *graph)
{
  deg::AllObjectsBuilderPipeline builder(graph);
  builder.build();
}

void DEG_graph_build_for_render_pipeline(Depsgraph *graph)
{
  deg::RenderBuilderPipeline builder(graph);
  builder.build();
}

void DEG_graph_build_for_compositor_preview(Depsgraph *graph)
{
  deg::CompositorBuilderPipeline builder(graph);
  builder.build();
}

void DEG_graph_build_from_ids(Depsgraph *graph, Span<ID *> ids)
{
  deg::FromIDsBuilderPipeline builder(graph, ids);
  builder.build();
}

void DEG_graph_build_from_collection(Depsgraph *graph, Collection *collection)
{
  deg::FromCollectionBuilderPipeline builder(graph, collection);
  builder.build();
}

void DEG_graph_tag_relations_update(Depsgraph *graph)
{
  DEG_DEBUG_PRINTF(graph, TAG, "%s: Tagging relations for update.\n", __func__);
  deg::Depsgraph *deg_graph = reinterpret_cast<deg::Depsgraph *>(graph);
  deg_graph->need_update_relations = true;
  deg_graph->need_full_relations_rebuild = true;
  deg_graph->pending_removed_ids.clear();
  if (BLI_thread_is_main()) {
    deg::promote_transform_fast_lane_to_entry_tags(deg_graph);
    deg_graph->transform_fast_lane.reset();
    deg_graph->transform_fast_lane_compiled = false;
    deg_graph->invalidate_transform_delta_ring();
  }

  /* NOTE: When relations are updated, it's quite possible that we've got new bases in the scene.
   * This means, we need to re-create flat array of bases in view layer. */
  /* TODO(sergey): It is expected that bases manipulation tags scene for update to tag bases array
   * for re-creation. Once it is ensured to happen from all places this implicit tag can be
   * removed. */
  deg::IDNode *id_node = deg_graph->find_id_node(&deg_graph->scene->id);
  if (id_node != nullptr) {
    graph_id_tag_update(deg_graph->bmain,
                        deg_graph,
                        &deg_graph->scene->id,
                        ID_RECALC_BASE_FLAGS | ID_RECALC_HIERARCHY,
                        deg::DEG_UPDATE_SOURCE_RELATIONS);
  }
}

namespace {

bool deg_graph_has_physics_relations(const deg::Depsgraph *deg_graph)
{
  if (deg_graph->physics_relations_effector != nullptr &&
      !deg_graph->physics_relations_effector->is_empty())
  {
    return true;
  }
  for (int i = 0; i < DEG_PHYSICS_COLLISION_NUM; i++) {
    if (deg_graph->physics_relations_collision[i] != nullptr &&
        !deg_graph->physics_relations_collision[i]->is_empty())
    {
      return true;
    }
  }
  return false;
}

bool deg_id_type_forbids_incremental_remove(const short id_type)
{
  /* Whitelist ONLY standalone `ID_OB` removals: objects own no embedded IDs (unlike `ID_MA`,
   * `ID_LA`, `ID_TE`, `ID_LS` which own embedded `bNodeTree`s freed by `id_free()` without a Main
   * remap entry), and standalone object deletion is the massive-scene rebuild bottleneck. */
  return id_type != ID_OB;
}

/**
 * Angelo: fail-closed incremental removal of deleted IDs from a built view-layer depsgraph.
 *
 * Returns true if all pending removed IDs were cleanly removed in-place without rebuilding the
 * graph; returns false if any condition requires a full rebuild (leaving graph state completely
 * unmodified).
 *
 * CRITICAL: `DEGRemovedID::id` and `id_node->id_orig` of removed IDs may ALREADY have been freed
 * by `id_free()` before `DEG_graph_relations_update()` runs; this function NEVER dereferences
 * `entry.id` or `id_node->id_orig` for any removed ID.
 */
bool deg_graph_try_incremental_remove(deg::Depsgraph *deg_graph)
{
  if (!deg_graph->has_built_graph || deg_graph->need_full_relations_rebuild ||
      deg_graph->pending_removed_ids.is_empty())
  {
    DEG_DEBUG_PRINTF(reinterpret_cast<Depsgraph *>(deg_graph),
                     BUILD,
                     "Incremental remove skipped: built=%d full=%d pending=%d\n",
                     int(deg_graph->has_built_graph),
                     int(deg_graph->need_full_relations_rebuild),
                     int(deg_graph->pending_removed_ids.size()));
    return false;
  }
  if (deg_graph->bmain == nullptr || deg_graph->scene == nullptr ||
      deg_graph->view_layer == nullptr || deg_graph->scene_cow == nullptr)
  {
    DEG_DEBUG_PRINTF(reinterpret_cast<Depsgraph *>(deg_graph),
                     BUILD,
                     "Incremental remove skipped: null graph state\n");
    return false;
  }
  if (!BLI_thread_is_main() || deg_graph->mode != DAG_EVAL_VIEWPORT ||
      deg_graph->is_render_pipeline_depsgraph || deg_graph->scene->set != nullptr ||
      deg_graph->scene->rigidbody_world != nullptr || deg_graph->has_animated_visibility ||
      !deg_graph->bmain->metaballs.is_empty() || !deg_graph->light_linking_cache.is_empty() ||
      deg_graph->checkpoint_materialize_cookie != 0 || deg_graph_has_physics_relations(deg_graph))
  {
    DEG_DEBUG_PRINTF(reinterpret_cast<Depsgraph *>(deg_graph),
                     BUILD,
                     "Incremental remove skipped: global scene guard (main=%d mode=%d render=%d "
                     "set=%d rb=%d animvis=%d mb=%d ll=%d ckpt=%d phys=%d)\n",
                     int(BLI_thread_is_main()),
                     int(deg_graph->mode),
                     int(deg_graph->is_render_pipeline_depsgraph),
                     int(deg_graph->scene->set != nullptr),
                     int(deg_graph->scene->rigidbody_world != nullptr),
                     int(deg_graph->has_animated_visibility),
                     int(!deg_graph->bmain->metaballs.is_empty()),
                     int(!deg_graph->light_linking_cache.is_empty()),
                     int(deg_graph->checkpoint_materialize_cookie != 0),
                     int(deg_graph_has_physics_relations(deg_graph)));
    return false;
  }
  if (BLI_findindex(&deg_graph->scene->view_layers, deg_graph->view_layer) == -1) {
    return false;
  }

  struct RemovedNodeEntry {
    deg::IDNode *id_node;
    short id_type;
  };
  Vector<RemovedNodeEntry> removed_nodes;
  removed_nodes.reserve(deg_graph->pending_removed_ids.size());

  auto clear_removal_marks = [&]() {
    for (const RemovedNodeEntry &entry : removed_nodes) {
      entry.id_node->is_being_removed = false;
      for (deg::ComponentNode *comp : entry.id_node->components.values()) {
        for (deg::OperationNode *op : comp->operations) {
          op->is_being_removed = false;
        }
      }
    }
  };

  /* Pass 1 (read-only validation + temporary removal marking): verify every removed ID. */
  for (const DEGRemovedID &entry : deg_graph->pending_removed_ids) {
    if (entry.id == nullptr || deg_id_type_forbids_incremental_remove(entry.id_type)) {
      clear_removal_marks();
      return false;
    }

    deg::IDNode *id_node = deg_graph->find_id_node(entry.id);
    if (id_node == nullptr) {
      /* ID was not present in this depsgraph (e.g. another scene or unused datablock). */
      continue;
    }
    if (id_node->id_orig_session_uid != entry.session_uid) {
      /* Address mismatch / recycled ID pointer: fail closed. */
      clear_removal_marks();
      return false;
    }
    if (id_node->is_being_removed) {
      /* Duplicate entry in pending_removed_ids. */
      continue;
    }

    if (entry.id_type == ID_OB) {
      if (id_node->linked_state != deg::DEG_ID_LINKED_DIRECTLY) {
        DEG_DEBUG_PRINTF(reinterpret_cast<Depsgraph *>(deg_graph),
                         BUILD,
                         "Incremental remove skipped: %s linked_state=%d\n",
                         id_node->name.c_str(),
                         int(id_node->linked_state));
        clear_removal_marks();
        return false;
      }
      /* Pointer comparison only — never dereference `entry.id`. Also check `scene_cow` camera and
       * markers against `id_node->id_cow`, because `BKE_libblock_remap` already cleared original
       * `scene->camera` / `marker.camera` before `DEG_graph_relations_update()` runs. */
      Object *ob_ptr = reinterpret_cast<Object *>(const_cast<ID *>(entry.id));
      const bool scene_cow_expanded = deg::deg_eval_copy_is_expanded(&deg_graph->scene_cow->id);
      if (deg_graph->camera_objects.contains(ob_ptr) || deg_graph->scene->camera == ob_ptr ||
          (scene_cow_expanded &&
           reinterpret_cast<ID *>(deg_graph->scene_cow->camera) == id_node->id_cow))
      {
        DEG_DEBUG_PRINTF(reinterpret_cast<Depsgraph *>(deg_graph),
                         BUILD,
                         "Incremental remove skipped: %s is camera\n",
                         id_node->name.c_str());
        clear_removal_marks();
        return false;
      }
      if (scene_cow_expanded) {
        for (const TimeMarker &marker : deg_graph->scene_cow->markers) {
          if (reinterpret_cast<ID *>(marker.camera) == id_node->id_cow) {
            clear_removal_marks();
            return false;
          }
        }
      }
      for (const deg::ComponentNode *comp : id_node->components.values()) {
        const bool is_instancer_comp =
            (comp->type == deg::NodeType::INSTANCING &&
             comp->find_operation(deg::OperationCode::INSTANCER) != nullptr);
        if (is_instancer_comp || ELEM(comp->type,
                                      deg::NodeType::PARTICLE_SYSTEM,
                                      deg::NodeType::PARTICLE_SETTINGS,
                                      deg::NodeType::AUDIO,
                                      deg::NodeType::POINT_CACHE,
                                      deg::NodeType::EVAL_POSE,
                                      deg::NodeType::BONE))
        {
          DEG_DEBUG_PRINTF(reinterpret_cast<Depsgraph *>(deg_graph),
                           BUILD,
                           "Incremental remove skipped: %s has component %d\n",
                           id_node->name.c_str(),
                           int(comp->type));
          clear_removal_marks();
          return false;
        }
      }
      if (id_node->id_cow != nullptr && id_node->id_cow != id_node->id_orig &&
          deg::deg_eval_copy_is_expanded(id_node->id_cow))
      {
        const Object *ob_cow = reinterpret_cast<const Object *>(id_node->id_cow);
        if (ELEM(ob_cow->type,
                 OB_CAMERA,
                 OB_MBALL,
                 OB_LIGHTPROBE,
                 OB_SPEAKER,
                 OB_GREASE_PENCIL) ||
            ob_cow->instance_collection != nullptr || ob_cow->light_linking != nullptr ||
            !ob_cow->particlesystem.is_empty() || ob_cow->rigidbody_object != nullptr ||
            ob_cow->rigidbody_constraint != nullptr || ob_cow->pd != nullptr)
        {
          DEG_DEBUG_PRINTF(reinterpret_cast<Depsgraph *>(deg_graph),
                           BUILD,
                           "Incremental remove skipped: %s ob_cow guard (type=%d inst=%d ll=%d "
                           "psys=%d rb=%d rbc=%d pd=%d)\n",
                           id_node->name.c_str(),
                           int(ob_cow->type),
                           int(ob_cow->instance_collection != nullptr),
                           int(ob_cow->light_linking != nullptr),
                           int(!ob_cow->particlesystem.is_empty()),
                           int(ob_cow->rigidbody_object != nullptr),
                           int(ob_cow->rigidbody_constraint != nullptr),
                           int(ob_cow->pd != nullptr));
          clear_removal_marks();
          return false;
        }
      }
      else {
        /* Object whose evaluated copy was never expanded (including hidden/excluded objects):
         * fail closed rather than skipping object type/physics guards. */
        DEG_DEBUG_PRINTF(reinterpret_cast<Depsgraph *>(deg_graph),
                         BUILD,
                         "Incremental remove skipped: %s cow not expanded\n",
                         id_node->name.c_str());
        clear_removal_marks();
        return false;
      }
    }

    id_node->is_being_removed = true;
    for (deg::ComponentNode *comp : id_node->components.values()) {
      BLI_assert(comp->operations_map == nullptr);
      for (deg::OperationNode *op : comp->operations) {
        op->is_being_removed = true;
      }
    }
    removed_nodes.append({id_node, entry.id_type});
  }

  /* If none of the deleted IDs existed in this depsgraph, no graph mutation is required,
   * but still ensure all view layers on `scene` are synced before `Scene::COPY_ON_WRITE`. */
  if (removed_nodes.is_empty()) {
    if (!BKE_scene_view_layers_synced_ensure(*deg_graph->bmain, deg_graph->scene)) {
      return false;
    }
    deg_graph->pending_removed_ids.clear();
    deg_graph->need_update_relations = false;
    return true;
  }

  /* Pass 2 (read-only edge validation): ensure ZERO surviving nodes depend on any removed node,
   * and collect every surviving upstream node whose `outlinks` must be compacted plus every
   * surviving `Collection` that referenced a removed object. */
  Set<deg::LinkedNode *> touched_from_nodes;
  Set<Collection *> touched_collections;

  for (const RemovedNodeEntry &entry : removed_nodes) {
    for (deg::ComponentNode *comp : entry.id_node->components.values()) {
      for (deg::OperationNode *op : comp->operations) {
        for (const deg::Relation *rel : op->outlinks) {
          if (rel->to == nullptr || rel->to->type != deg::NodeType::OPERATION) {
            clear_removal_marks();
            return false;
          }
          const deg::OperationNode *to_op = static_cast<const deg::OperationNode *>(rel->to);
          const deg::IDNode *to_id = to_op->owner->owner;
          if (!to_id->is_being_removed) {
            /* A surviving node depends on this removed ID (parent, modifier, constraint, driver,
             * Collection Info / instancer, etc.): fail closed to a full rebuild. */
            DEG_DEBUG_PRINTF(reinterpret_cast<Depsgraph *>(deg_graph),
                             BUILD,
                             "Incremental remove skipped: outlink from %s::%s to surviving %s::%s\n",
                             entry.id_node->name.c_str(),
                             op->identifier().c_str(),
                             to_id->name.c_str(),
                             to_op->identifier().c_str());
            clear_removal_marks();
            return false;
          }
        }
        for (const deg::Relation *rel : op->inlinks) {
          if (rel->from == nullptr ||
              !ELEM(rel->from->type, deg::NodeType::OPERATION, deg::NodeType::TIMESOURCE))
          {
            clear_removal_marks();
            return false;
          }
          if (rel->from->type == deg::NodeType::OPERATION) {
            const deg::OperationNode *from_op = static_cast<const deg::OperationNode *>(rel->from);
            const deg::IDNode *from_id = from_op->owner->owner;
            if (!from_id->is_being_removed) {
              touched_from_nodes.add(rel->from);
              if (from_id->id_type == ID_GR) {
                touched_collections.add(id_cast<Collection *>(from_id->id_orig));
              }
            }
          }
          else {
            touched_from_nodes.add(rel->from);
          }
        }
      }
    }
  }

  /* Sync ALL original view layers on `scene` BEFORE Scene::COPY_ON_WRITE runs (which copies
   * every ViewLayer in `scene->view_layers` via `BKE_view_layer_copy_data`). Fail closed if
   * resync is forbidden (`bmain->no_resync > 0`). */
  if (!BKE_scene_view_layers_synced_ensure(*deg_graph->bmain, deg_graph->scene)) {
    clear_removal_marks();
    return false;
  }

  /* ---- Point of no return: commit single-pass in-place removal ---- */

  /* Drain any off-thread entry tags so no dangling OperationNode* remains staged. */
  deg_graph->drain_pending_entry_tags();

  /* Purge removed nodes/operations from auxiliary graph tables. */
  for (const RemovedNodeEntry &entry : removed_nodes) {
    if (deg_graph->node_eval_times) {
      deg_graph->node_eval_times->remove(entry.id_node);
    }
    for (deg::ComponentNode *comp : entry.id_node->components.values()) {
      if (deg_graph->node_eval_times) {
        deg_graph->node_eval_times->remove(comp);
      }
      for (deg::OperationNode *op : comp->operations) {
        deg_graph->entry_tags.remove(op);
        deg_graph->angelo_path_reads.remove(op);
        if (deg_graph->node_eval_times) {
          deg_graph->node_eval_times->remove(op);
        }
      }
    }
  }

  /* Compact each unique surviving upstream node's `outlinks` ONCE (avoids O(D * N) erasure). */
  for (deg::LinkedNode *from : touched_from_nodes) {
    deg::Relation **rels = from->outlinks.data();
    const int64_t count = from->outlinks.size();
    int64_t dst = 0;
    for (int64_t i = 0; i < count; i++) {
      deg::Relation *rel = rels[i];
      if (rel->to->type == deg::NodeType::OPERATION &&
          static_cast<deg::OperationNode *>(rel->to)->is_being_removed)
      {
        continue;
      }
      rels[dst++] = rel;
    }
    from->outlinks.resize(dst);
  }

  /* Compact dense operation / ID vectors in-place. */
  auto compact_ops = [](deg::Depsgraph::OperationNodes &vec) {
    int64_t dst = 0;
    for (int64_t i = 0; i < vec.size(); i++) {
      if (!vec[i]->is_being_removed) {
        vec[dst++] = vec[i];
      }
    }
    vec.resize(dst);
  };
  auto compact_ids = [](deg::Depsgraph::IDDepsNodes &vec) {
    int64_t dst = 0;
    for (int64_t i = 0; i < vec.size(); i++) {
      if (!vec[i]->is_being_removed) {
        vec[dst++] = vec[i];
      }
    }
    vec.resize(dst);
  };

  BLI_spin_lock(&deg_graph->lock);
  compact_ops(deg_graph->dirty_operations);
  compact_ids(deg_graph->dirty_id_nodes);
  BLI_spin_unlock(&deg_graph->lock);
  compact_ops(deg_graph->operations);

  /* Compact `id_nodes` and recompute exact `id_type_exist` bitmask in one pass. */
  memset(deg_graph->id_type_exist, 0, sizeof(deg_graph->id_type_exist));
  {
    int64_t dst = 0;
    for (int64_t i = 0; i < deg_graph->id_nodes.size(); i++) {
      deg::IDNode *id_node = deg_graph->id_nodes[i];
      if (!id_node->is_being_removed) {
        deg_graph->id_nodes[dst++] = id_node;
        deg_graph->id_type_exist[BKE_idtype_idcode_to_index(id_node->id_type)] = 1;
      }
    }
    deg_graph->id_nodes.resize(dst);
  }

  /* Remove from `id_hash`, mark `id_type_updated` for renderers/viewports, and destroy nodes. */
  for (const RemovedNodeEntry &entry : removed_nodes) {
    deg_graph->id_hash.remove(entry.id_node->id_orig);
    deg_graph->id_type_updated[BKE_idtype_idcode_to_index(entry.id_type)] = 1;
    deg::destroy_node(entry.id_node);
  }

  /* Collect master_collection and all ancestor collections of touched collections so no
   * evaluated `collection_cow` retains stale `gobject` or cached `object_cache` references. */
  if (deg_graph->scene->master_collection != nullptr) {
    touched_collections.add(deg_graph->scene->master_collection);
  }
  Vector<Collection *> collection_worklist;
  collection_worklist.reserve(touched_collections.size());
  for (Collection *collection : touched_collections) {
    collection_worklist.append(collection);
  }
  for (int64_t i = 0; i < collection_worklist.size(); i++) {
    Collection *collection = collection_worklist[i];
    if (collection->runtime != nullptr) {
      for (CollectionParent &parent : collection->runtime->parents) {
        if (parent.collection != nullptr && touched_collections.add(parent.collection)) {
          collection_worklist.append(parent.collection);
        }
      }
    }
  }

  /* Tag Scene and touched Collections for re-sync to evaluated domain. */
  graph_id_tag_update(deg_graph->bmain,
                      deg_graph,
                      &deg_graph->scene->id,
                      ID_RECALC_SYNC_TO_EVAL | ID_RECALC_BASE_FLAGS | ID_RECALC_HIERARCHY,
                      deg::DEG_UPDATE_SOURCE_RELATIONS);
  for (Collection *collection : touched_collections) {
    if (deg_graph->find_id_node(&collection->id) != nullptr) {
      graph_id_tag_update(deg_graph->bmain,
                          deg_graph,
                          &collection->id,
                          ID_RECALC_SYNC_TO_EVAL,
                          deg::DEG_UPDATE_SOURCE_RELATIONS);
    }
  }

  deg_graph->has_shifted_base_indices = true;
  deg_graph->need_update_relations = false;
  deg_graph->pending_removed_ids.clear();
  deg_graph->incremental_remove_count++;

  DEG_DEBUG_PRINTF(reinterpret_cast<Depsgraph *>(deg_graph),
                   BUILD,
                   "Incremental remove succeeded: removed %d ID nodes.\n",
                   int(removed_nodes.size()));

#ifndef NDEBUG
  BLI_assert(DEG_debug_consistency_check(reinterpret_cast<Depsgraph *>(deg_graph)));
#endif

  return true;
}

}  // namespace

void DEG_graph_relations_update(Depsgraph *graph)
{
  deg::Depsgraph *deg_graph = reinterpret_cast<deg::Depsgraph *>(graph);
  if (!deg_graph->need_update_relations) {
    /* Graph is up to date, nothing to do. */
    return;
  }
  if (deg_graph_try_incremental_remove(deg_graph)) {
    return;
  }
  DEG_graph_build_from_view_layer(graph);
}

void DEG_relations_tag_ids_removed(Main *bmain, Span<DEGRemovedID> removed_ids)
{
  if (bmain == nullptr || removed_ids.is_empty()) {
    return;
  }
  for (deg::Depsgraph *deg_graph : deg::get_all_registered_graphs(bmain)) {
    deg_graph->need_update_relations = true;
    if (!deg_graph->has_built_graph || deg_graph->need_full_relations_rebuild) {
      /* Already scheduled for a full rebuild (or never built yet): stay fail-closed. */
      deg_graph->pending_removed_ids.clear();
      continue;
    }
    deg_graph->pending_removed_ids.extend(removed_ids);
  }
}

void DEG_relations_tag_update_for_deleted_ids(Main *bmain)
{
  if (bmain == nullptr) {
    return;
  }
  for (deg::Depsgraph *deg_graph : deg::get_all_registered_graphs(bmain)) {
    if (deg_graph->has_built_graph && !deg_graph->need_full_relations_rebuild &&
        !deg_graph->pending_removed_ids.is_empty())
    {
      deg_graph->need_update_relations = true;
      continue;
    }
    DEG_graph_tag_relations_update(reinterpret_cast<Depsgraph *>(deg_graph));
  }
}

bool DEG_view_layer_base_indices_shifted(const Depsgraph *graph)
{
  const deg::Depsgraph *deg_graph = reinterpret_cast<const deg::Depsgraph *>(graph);
  return deg_graph != nullptr && deg_graph->has_shifted_base_indices;
}

void DEG_relations_tag_update(Main *bmain)
{
  DEG_GLOBAL_DEBUG_PRINTF(TAG, "%s: Tagging relations for update.\n", __func__);
  for (deg::Depsgraph *depsgraph : deg::get_all_registered_graphs(bmain)) {
    DEG_graph_tag_relations_update(reinterpret_cast<Depsgraph *>(depsgraph));
  }
}

void DEG_relations_tag_update_for_scene(Main *bmain, const Scene *scene)
{
  if (scene == nullptr) {
    DEG_relations_tag_update(bmain);
    return;
  }
  DEG_GLOBAL_DEBUG_PRINTF(
      TAG, "%s: Tagging relations for update for scene %s.\n", __func__, scene->id.name);
  for (deg::Depsgraph *depsgraph : deg::get_all_registered_graphs(bmain)) {
    /* Walk the Scene.set background-scene chain (depth-bounded against cycles, matching SETLOOPER)
     * so any depsgraph consuming `scene` as a background set is also tagged. */
    int depth = 0;
    for (const Scene *iter = depsgraph->scene; iter != nullptr && depth < 64;
         iter = iter->set, depth++)
    {
      if (iter == scene) {
        DEG_graph_tag_relations_update(reinterpret_cast<Depsgraph *>(depsgraph));
        break;
      }
    }
  }
}

}  // namespace blender
