/* SPDX-FileCopyrightText: 2013 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup depsgraph
 *
 * Methods for constructing depsgraph's nodes
 */

#include "intern/builder/deg_builder_nodes.h"

#include <cstdlib>

#include "DNA_anim_types.h"
#include "DNA_collection_types.h"
#include "DNA_freestyle_types.h"
#include "DNA_layer_types.h"
#include "DNA_node_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"

#include "BLI_listbase.hh"

#include "BKE_anim_data.hh"
#include "BKE_angelo_stage_links.hh"
#include "BKE_layer.hh"
#include "BKE_main.hh"
#include "BKE_node.hh"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_build.hh"

#include "intern/builder/deg_builder.h"
#include "intern/depsgraph.hh"
#include "intern/node/deg_node.hh"
#include "intern/node/deg_node_component.hh"
#include "intern/node/deg_node_operation.hh"

namespace blender::deg {

void DepsgraphNodeBuilder::build_layer_collections(ListBaseT<LayerCollection> *lb)
{
  const int visibility_flag = (graph_->mode == DAG_EVAL_VIEWPORT) ? COLLECTION_HIDE_VIEWPORT :
                                                                    COLLECTION_HIDE_RENDER;

  for (LayerCollection &lc : *lb) {
    if (lc.collection->flag & visibility_flag) {
      continue;
    }
    if ((lc.flag & LAYER_COLLECTION_EXCLUDE) == 0) {
      build_collection(&lc, lc.collection);
    }
    build_layer_collections(&lc.layer_collections);
  }
}

void DepsgraphNodeBuilder::build_freestyle_lineset(FreestyleLineSet *fls)
{
  if (fls->group != nullptr) {
    build_collection(nullptr, fls->group);
  }
  if (fls->linestyle != nullptr) {
    build_freestyle_linestyle(fls->linestyle);
  }
}

void DepsgraphNodeBuilder::build_view_layer(Scene *scene,
                                            ViewLayer *view_layer,
                                            eDepsNode_LinkedState_Type linked_state)
{
  /* NOTE: Pass view layer index of 0 since after scene evaluated copy there is
   * only one view layer in there. */
  view_layer_index_ = 0;
  /* Scene ID block. */
  IDNode *id_node = add_id_node(&scene->id);
  id_node->linked_state = linked_state;

  add_operation_node(&scene->id, NodeType::HIERARCHY, OperationCode::HIERARCHY);

  /* Time source. */
  add_time_source();
  /* Setup currently building context. */
  scene_ = scene;
  view_layer_ = view_layer;
  /* Get pointer to an evaluated version of scene ID. */
  Scene *scene_cow = get_cow_datablock(scene);
  /* Scene objects. */
  /* NOTE: Base is used for function bindings as-is, so need to pass evaluated base,
   * but object is expected to be an original one. Hence we go into some
   * tricks here iterating over the view layer. */
  int base_index = 0;
  BKE_view_layer_synced_ensure(*bmain_, scene, view_layer);
  const ListBaseT<Base> *bases_lb = BKE_view_layer_object_bases_get(view_layer);

  /* One lightweight pre-scan at the top-level view layer determines whether the database uses
   * light linking, instancing/modifiers, or drivers, allowing per-object no-op elision and
   * exact container reservation on massive scenes. */
  if (linked_state == DEG_ID_LINKED_DIRECTLY && bmain_ != nullptr &&
      !graph_->is_render_pipeline_depsgraph)
  {
    bool has_light_linking = false;
    bool has_instancers = !bmain_->particles.is_empty() || (scene->set != nullptr);
    if (!has_instancers) {
      for (const FreestyleLineSet &fls : view_layer->freestyle_config.linesets) {
        if (fls.group != nullptr) {
          has_instancers = true;
          break;
        }
      }
    }
    if (!has_instancers) {
      for (const bNodeTree &ntree : bmain_->nodetrees) {
        if (ntree.type == NTREE_GEOMETRY) {
          has_instancers = true;
          break;
        }
      }
    }
    bool has_drivers = false;
    for (Object &ob : bmain_->objects) {
      if (ob.light_linking != nullptr) {
        has_light_linking = true;
      }
      if (!has_instancers &&
          (ob.instance_collection != nullptr || (ob.transflag & OB_DUPLI) != 0 ||
           !ob.modifiers.is_empty() || !ob.greasepencil_modifiers.is_empty()))
      {
        has_instancers = true;
      }
      if (!has_drivers && ob.adt != nullptr && !ob.adt->drivers.is_empty()) {
        has_drivers = true;
      }
      if (has_light_linking && has_instancers && has_drivers) {
        break;
      }
    }
    if (!has_drivers) {
      ID *id_iter = nullptr;
      FOREACH_MAIN_ID_BEGIN (bmain_, id_iter) {
        if (id_iter->id_type() == ID_OB) {
          continue;
        }
        const AnimData *adt = BKE_animdata_from_id(id_iter);
        if (adt != nullptr && !adt->drivers.is_empty()) {
          has_drivers = true;
          break;
        }
        const bNodeTree *ntree = bke::node_tree_from_id(id_iter);
        if (ntree != nullptr && ntree->adt != nullptr && !ntree->adt->drivers.is_empty()) {
          has_drivers = true;
          break;
        }
      }
      FOREACH_MAIN_ID_END;
    }
    scene_has_light_linking_ = has_light_linking;
    scene_has_instancers_ = has_instancers;
    scene_has_drivers_ = has_drivers;
  }

  int64_t base_count = 0;
  for (const Base &base : *bases_lb) {
    if (need_pull_base_into_graph(&base)) {
      base_count++;
    }
  }
  if (base_count > 64) {
    graph_->id_nodes.reserve(graph_->id_nodes.size() + base_count + 16);
    graph_->id_hash.reserve(graph_->id_hash.size() + base_count + 16);
    graph_->operations.reserve(graph_->operations.size() + base_count * 10);
  }

  for (Base &base : *bases_lb) {
    /* object itself */
    if (!need_pull_base_into_graph(&base)) {
      continue;
    }

    /* NOTE: We consider object visible even if it's currently
     * restricted by the base/restriction flags. Otherwise its drivers
     * will never be evaluated.
     *
     * TODO(sergey): Need to go more granular on visibility checks. */
    build_object(base_index, base.object, linked_state, true);
    base_index++;

    if (!graph_->has_animated_visibility) {
      graph_->has_animated_visibility |= is_object_visibility_animated(base.object);
    }
  }
  build_layer_collections(&view_layer->layer_collections);
  build_scene_camera(scene);
  /* Rigidbody. */
  if (scene->rigidbody_world != nullptr) {
    build_rigidbody(scene);
  }
  /* Scene's animation and drivers. */
  if (scene->adt != nullptr) {
    build_animdata(&scene->id);
  }
  /* World. */
  if (scene->world != nullptr) {
    build_world(scene->world);
  }
  /* Every cache file, mask and movie clip of Main. Angelo: not for an agent's private stage
   * scene, whose graph builds only what its own IDs link to (BKE_angelo_is_stage_scene): built
   * there, a live one's animation was evaluated and written back to the person's data. */
  if (!BKE_angelo_is_stage_scene(*scene)) {
    /* Cache file. */
    for (CacheFile &cachefile : bmain_->cachefiles) {
      build_cachefile(&cachefile);
    }
    /* Masks. */
    for (Mask &mask : bmain_->masks) {
      build_mask(&mask);
    }
    /* Movie clips. */
    for (MovieClip &clip : bmain_->movieclips) {
      build_movieclip(&clip);
    }
  }
  /* Material override. */
  if (view_layer->mat_override != nullptr) {
    build_material(view_layer->mat_override);
  }
  /* World override */
  if (view_layer->world_override != nullptr) {
    build_world(view_layer->world_override);
  }
  /* Freestyle linesets. */
  for (FreestyleLineSet &fls : view_layer->freestyle_config.linesets) {
    build_freestyle_lineset(&fls);
  }
  /* Sequencer. */
  if (linked_state == DEG_ID_LINKED_DIRECTLY) {
    build_scene_audio(scene);
    build_scene_sequencer(scene);
  }
  /* Collections. */
  add_operation_node(
      &scene->id,
      NodeType::LAYER_COLLECTIONS,
      OperationCode::VIEW_LAYER_EVAL,
      [view_layer_index = view_layer_index_, scene_cow](blender::Depsgraph *depsgraph) {
        BKE_layer_eval_view_layer_indexed(depsgraph, scene_cow, view_layer_index);
      });
  /* Parameters evaluation for scene relations mainly. */
  build_scene_compositor(scene);
  build_scene_parameters(scene);
  /* Build all set scenes. */
  if (scene->set != nullptr) {
    ViewLayer *set_view_layer = BKE_view_layer_default_render(scene->set);
    build_view_layer(scene->set, set_view_layer, DEG_ID_LINKED_VIA_SET);
  }
}

}  // namespace blender::deg
