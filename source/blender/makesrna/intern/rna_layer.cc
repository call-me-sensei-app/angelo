/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include "DNA_layer_types.h"

#include "ED_object.hh"
#include "ED_render.hh"

#include "WM_api.hh"
#include "WM_types.hh"

#include "RNA_define.hh"

#include "rna_internal.hh"

#ifdef RNA_RUNTIME

#  include <algorithm>

#  include "BLI_string.hh"

#  include "MEM_guardedalloc.h"

#  ifdef WITH_PYTHON
#    include "BPY_extern.hh"
#  endif

#  include "DNA_collection_types.h"
#  include "DNA_object_types.h"

#  include "RNA_access.hh"

#  include "BKE_context.hh"
#  include "BKE_global.hh"
#  include "BKE_idprop.hh"
#  include "BKE_layer.hh"
#  include "BKE_main.hh"
#  include "BKE_mesh.hh"
#  include "BKE_node.hh"
#  include "BKE_node_tree_update.hh"
#  include "BKE_report.hh"
#  include "BKE_scene.hh"
#  include "BKE_undo_system.hh"

#  include "NOD_composite.hh"

#  include "BLI_array.hh"
#  include "BLI_listbase.hh"
#  include "BLI_string.hh"
#  include "BLI_threads.hh"
#  include "BLI_vector.hh"

#  include "BKE_attribute.hh"
#  include "BKE_fcurve_driver.h"
#  include "BKE_material.hh"
#  include "BKE_mesh.hh"
#  include "BKE_object.hh"

#  include "DNA_material_types.h"

#  include "DEG_angelo_upstream.hh"
#  include "DEG_depsgraph.hh"
#  include "DEG_depsgraph_build.hh"
#  include "DEG_depsgraph_query.hh"

#  include "RE_engine.h"

/***********************************/

namespace blender {

static void rna_ViewLayer_angelo_lifetime_get(PointerRNA *ptr, char *value)
{
  const ViewLayer &layer = *static_cast<const ViewLayer *>(ptr->data);
  BLI_snprintf(value, 17, "%016llx", static_cast<unsigned long long>(layer.runtime->lifetime.hash()));
}

static int rna_ViewLayer_angelo_lifetime_length(PointerRNA * /*ptr*/)
{
  return 16;
}

static PointerRNA rna_ViewLayer_active_layer_collection_get(PointerRNA *ptr)
{
  const Scene *scene = id_cast<const Scene *>(ptr->owner_id);
  ViewLayer *view_layer = static_cast<ViewLayer *>(ptr->data);
  /* FIXME Using G_MAIN is very weak here, and may cause random issues when handling data not in
   * the G_MAIN, though in practice this is _probably_ not a very likely issue for now. */
  BKE_view_layer_synced_ensure(*G_MAIN, scene, view_layer);
  LayerCollection *lc = BKE_view_layer_active_collection_get(view_layer);
  return RNA_pointer_create_with_parent(*ptr, RNA_LayerCollection, lc);
}

static void rna_ViewLayer_active_layer_collection_set(PointerRNA *ptr,
                                                      PointerRNA value,
                                                      ReportList * /*reports*/)
{
  const Scene *scene = id_cast<const Scene *>(ptr->owner_id);
  ViewLayer *view_layer = static_cast<ViewLayer *>(ptr->data);
  LayerCollection *lc = static_cast<LayerCollection *>(value.data);
  /* FIXME Using G_MAIN is very weak here, and may cause random issues when handling data not in
   * the G_MAIN, though in practice this is _probably_ not a very likely issue for now. */
  BKE_view_layer_synced_ensure(*G_MAIN, scene, view_layer);
  const int index = BKE_layer_collection_findindex(view_layer, lc);
  if (index != -1) {
    BKE_layer_collection_activate(view_layer, lc);
  }
}

static PointerRNA rna_LayerObjects_active_object_get(PointerRNA *ptr)
{
  const Scene *scene = id_cast<Scene *>(ptr->owner_id);
  ViewLayer *view_layer = static_cast<ViewLayer *>(ptr->data);
  /* FIXME Using G_MAIN is very weak here, and may cause random issues when handling data not in
   * the G_MAIN, though in practice this is _probably_ not a very likely issue for now. */
  BKE_view_layer_synced_ensure(*G_MAIN, scene, view_layer);
  return RNA_id_pointer_create(
      reinterpret_cast<ID *>(BKE_view_layer_active_object_get(view_layer)));
}

static void rna_LayerObjects_active_object_set(PointerRNA *ptr,
                                               PointerRNA value,
                                               ReportList *reports)
{
  const Scene *scene = id_cast<Scene *>(ptr->owner_id);
  ViewLayer *view_layer = static_cast<ViewLayer *>(ptr->data);
  if (value) {
    Object *ob = static_cast<Object *>(value.data);
    /* FIXME Using G_MAIN is very weak here, and may cause random issues when handling data not in
     * the G_MAIN, though in practice this is _probably_ not a very likely issue for now. */
    BKE_view_layer_synced_ensure(*G_MAIN, scene, view_layer);
    Base *basact_test = BKE_view_layer_base_find(view_layer, ob);
    if (basact_test != nullptr) {
      view_layer->basact = basact_test;
    }
    else {
      BKE_reportf(reports,
                  RPT_ERROR,
                  "ViewLayer '%s' does not contain object '%s'",
                  view_layer->name,
                  ob->id.name + 2);
    }
  }
  else {
    view_layer->basact = nullptr;
  }
}

size_t rna_ViewLayer_path_buffer_get(const ViewLayer *view_layer,
                                     char *r_rna_path,
                                     const size_t r_rna_path_maxncpy)
{
  char name_esc[sizeof(view_layer->name) * 2];
  BLI_str_escape(name_esc, view_layer->name, sizeof(name_esc));

  return BLI_snprintf_rlen(r_rna_path, r_rna_path_maxncpy, "view_layers[\"%s\"]", name_esc);
}

static std::optional<std::string> rna_ViewLayer_path(const PointerRNA *ptr)
{
  const ViewLayer *view_layer = static_cast<ViewLayer *>(ptr->data);
  char rna_path[sizeof(view_layer->name) * 3];
  rna_ViewLayer_path_buffer_get(view_layer, rna_path, sizeof(rna_path));
  return rna_path;
}

static IDProperty **rna_ViewLayer_idprops(PointerRNA *ptr)
{
  ViewLayer *view_layer = static_cast<ViewLayer *>(ptr->data);
  return &view_layer->id_properties;
}

static IDProperty **rna_ViewLayer_system_idprops(PointerRNA *ptr)
{
  ViewLayer *view_layer = static_cast<ViewLayer *>(ptr->data);
  return &view_layer->system_properties;
}

static bool rna_LayerCollection_visible_get(LayerCollection *layer_collection, bContext *C)
{
  View3D *v3d = CTX_wm_view3d(C);

  if ((v3d == nullptr) || ((v3d->flag & V3D_LOCAL_COLLECTIONS) == 0)) {
    return (layer_collection->runtime_flag & LAYER_COLLECTION_VISIBLE_VIEW_LAYER) != 0;
  }

  if (v3d->local_collections_uid & layer_collection->local_collections_bits) {
    return (layer_collection->runtime_flag & LAYER_COLLECTION_HIDE_VIEWPORT) == 0;
  }

  return false;
}

static void rna_ViewLayer_update_render_passes(ID *id, Main *bmain)
{
  Scene *scene = id_cast<Scene *>(id);
  BKE_ntree_update_tag_id_changed(bmain, &scene->id);
  BKE_ntree_update(*bmain);

  RenderEngineType *engine_type = RE_engines_find(scene->r.engine);
  if (engine_type->update_render_passes) {
    RenderEngine *engine = RE_engine_create(engine_type);
    if (engine) {
      for (ViewLayer &view_layer : scene->view_layers) {
        BKE_view_layer_verify_aov(engine, scene, &view_layer);
      }
    }
    RE_engine_free(engine);
    engine = nullptr;
  }
}

static PointerRNA rna_ViewLayer_objects_get(CollectionPropertyIterator *iter)
{
  ListBaseIterator *internal = &iter->internal.listbase;

  /* we are actually iterating a ObjectBase list */
  Base *base = reinterpret_cast<Base *>(internal->link);
  return RNA_id_pointer_create(reinterpret_cast<ID *>(base->object));
}

static bool rna_ViewLayer_objects_selected_skip(CollectionPropertyIterator *iter, void * /*data*/)
{
  ListBaseIterator *internal = &iter->internal.listbase;
  Base *base = reinterpret_cast<Base *>(internal->link);

  if ((base->flag & BASE_SELECTED) != 0) {
    return false;
  }

  return true;
};

static PointerRNA rna_ViewLayer_depsgraph_get(PointerRNA *ptr)
{
  ID *id = ptr->owner_id;
  if (GS(id->name) == ID_SCE) {
    Scene *scene = id_cast<Scene *>(id);
    ViewLayer *view_layer = static_cast<ViewLayer *>(ptr->data);
    Depsgraph *depsgraph = BKE_scene_get_depsgraph(scene, view_layer);
    return RNA_pointer_create_with_parent(*ptr, RNA_Depsgraph, depsgraph);
  }
  return {};
}

static void rna_ViewLayer_remove_aov(ViewLayer *view_layer, ReportList *reports, ViewLayerAOV *aov)
{
  if (BLI_findindex(&view_layer->aovs, aov) == -1) {
    BKE_reportf(reports, RPT_ERROR, "AOV not found in view-layer '%s'", view_layer->name);
    return;
  }
  BKE_view_layer_remove_aov(view_layer, aov);
}

static void rna_LayerObjects_selected_begin(CollectionPropertyIterator *iter, PointerRNA *ptr)
{
  ViewLayer *view_layer = static_cast<ViewLayer *>(ptr->data);
  rna_iterator_listbase_begin(
      iter, ptr, BKE_view_layer_object_bases_get(view_layer), rna_ViewLayer_objects_selected_skip);
}

static void rna_ViewLayer_update_tagged(ID *id_ptr,
                                        ViewLayer *view_layer,
                                        Main *bmain,
                                        ReportList *reports)
{
  if (!BLI_thread_is_main() && BKE_undosys_restore_protects_main(bmain)) {
    BKE_report(reports, RPT_ERROR, BKE_undosys_restore_refusal_message());
    return;
  }
  Scene *scene = id_cast<Scene *>(id_ptr);
  Depsgraph *depsgraph = BKE_scene_ensure_depsgraph(bmain, scene, view_layer);

  if (DEG_is_evaluating(depsgraph)) {
    BKE_report(reports, RPT_ERROR, "Dependency graph update requested during evaluation");
    return;
  }

#  ifdef WITH_PYTHON
  /* Allow drivers to be evaluated */
  BPy_BEGIN_ALLOW_THREADS;
#  endif

  /* NOTE: This is similar to CTX_data_depsgraph_pointer(). Ideally such access would be
   * de-duplicated across all possible cases, but for now this is safest and easiest way to go.
   *
   * The reason for this is that it's possible to have Python operator which asks view layer to
   * be updated. After re-do of such operator view layer's dependency graph will not be marked
   * as active. */
  DEG_make_active(depsgraph);
  BKE_scene_graph_update_tagged(depsgraph, bmain);

#  ifdef WITH_PYTHON
  BPy_END_ALLOW_THREADS;
#  endif
}

static_assert(int(DEGUpstreamStatus::Ok) == 0 && int(DEGUpstreamStatus::NoGraph) == 1 &&
                  int(DEGUpstreamStatus::RelationsStale) == 2 &&
                  int(DEGUpstreamStatus::Evaluating) == 3 &&
                  int(DEGUpstreamStatus::NotInGraph) == 4 &&
                  int(DEGUpstreamStatus::TooLarge) == 5 &&
                  int(DEGUpstreamStatus::NotMainThread) == 6 &&
                  int(DEGUpstreamStatus::UndeclaredReads) == 7,
              "angelo_upstream_status_items values are DEGUpstreamStatus values");

/* Angelo: doc/angelo/scene_intelligence.rst, "Upstream relations". Records are flat triples of
 * (session UID as `ID.session_uid` returns it, ID type code, depsgraph node type), and only when
 * the status is OK. */
static void rna_ViewLayer_angelo_upstream(ID *id_self,
                                          ViewLayer *view_layer,
                                          Main *bmain,
                                          ReportList *reports,
                                          ID *id,
                                          int *r_status,
                                          int **r_records,
                                          int *r_records_num)
{
  *r_records = nullptr;
  *r_records_num = 0;
  if (!BLI_thread_is_main()) {
    *r_status = int(DEGUpstreamStatus::NotMainThread);
    return;
  }
  if (id->tag & ID_TAG_COPIED_ON_EVAL) {
    BKE_report(reports, RPT_ERROR, "Expected an original data-block, not an evaluated copy");
    *r_status = int(DEGUpstreamStatus::NotInGraph);
    return;
  }
  const Scene *scene = id_cast<const Scene *>(id_self);
  Vector<int> records;
  const DEGUpstreamStatus status = DEG_angelo_foreach_upstream(
      bmain, scene, view_layer, id, [&](const DEGUpstreamRecord &record) {
        records.extend({int(record.session_uid), record.id_type, int(record.node_type)});
      });
  *r_status = int(status);
  if (status != DEGUpstreamStatus::Ok || records.is_empty()) {
    return;
  }
  *r_records = MEM_new_array_uninitialized<int>(size_t(records.size()), __func__);
  std::copy(records.begin(), records.end(), *r_records);
  *r_records_num = int(records.size());
}

/* Angelo: doc/angelo/long_jobs.rst, "Node maps". From one render evaluation of an object, as the native bake
 * evaluates it (object_bake_api.cc builds a render graph of the job's view layer; modifiers enabled only for render,
 * and Geometry Nodes' Is Viewport, count; viewport-only modifiers do not):
 * - `materials`: the original materials its faces render with: for each slot a face uses
 *   (#BKE_angelo_bake_mesh_used_material_slots), the material Cycles shades it with
 *   (#BKE_angelo_object_material_shaded), 0 for faces it shades with its default surface (no material). A slot no
 *   face uses (a material Set Material or Replace Material took every face from) is left out.
 * - `image_materials`: the materials of the object's own slots (`Object.totcol`: the bake's image table), each one a
 *   bake writes through if staged, and 0 for a slot faces reach (clamped to the table) that has no material.
 * Both share the bake's own check's readings. Session UIDs (as `ID.session_uid` returns them) in slot order, each
 * once. A graph of the object and what it depends on only is built, evaluated and freed here, without write-back to
 * the original data or depsgraph handlers, and its scripted drivers that need Python keep their current value
 * (#BKE_angelo_driver_python_hold): nothing of the scene's Python runs. */
static void angelo_uids_out(const Vector<int> &found, int **r_uids, int *r_uids_num)
{
  if (found.is_empty()) {
    return;
  }
  *r_uids = MEM_new_array_uninitialized<int>(size_t(found.size()), __func__);
  std::copy(found.begin(), found.end(), *r_uids);
  *r_uids_num = int(found.size());
}

static void rna_ViewLayer_angelo_render_materials(ID *id_self,
                                                  ViewLayer *view_layer,
                                                  Main *bmain,
                                                  ReportList *reports,
                                                  Object *object,
                                                  int **r_materials,
                                                  int *r_materials_num,
                                                  int **r_image_materials,
                                                  int *r_image_materials_num)
{
  *r_materials = nullptr;
  *r_materials_num = 0;
  *r_image_materials = nullptr;
  *r_image_materials_num = 0;
  if (!BLI_thread_is_main()) {
    BKE_report(reports, RPT_ERROR, "Only for the main thread");
    return;
  }
  if ((object->id.tag | id_self->tag) & ID_TAG_COPIED_ON_EVAL) {
    BKE_report(reports, RPT_ERROR, "Expected an original object and view layer, not an evaluated copy");
    return;
  }
  Scene *scene = id_cast<Scene *>(id_self);
  /* Data of this file only (a scene or object of `bpy.data.temp_data()` belongs to another Main; review r21). */
  bool in_main = false;
  for (const Scene &each : bmain->scenes) {
    in_main = in_main || &each == scene;
  }
  bool object_in_main = false;
  for (const Object &each : bmain->objects) {
    object_in_main = object_in_main || &each == object;
  }
  if (!in_main || !object_in_main) {
    BKE_report(reports, RPT_ERROR, "Expected a view layer and object of the current file");
    return;
  }
  Depsgraph *depsgraph = DEG_graph_new(bmain, scene, view_layer, DAG_EVAL_RENDER);
  DEG_disable_visibility_optimization(depsgraph);
  DEG_graph_build_from_ids(depsgraph, {&object->id});
  /* Evaluation copies every scene the graph reached (this one, its background sets) with every view layer, each of
   * which must be in sync with its collections (a layer just added, or objects linked since, is not until something
   * reads its bases). Only those scenes: another's may be read by a bake running meanwhile (reviews r19 to r21). */
  DEG_foreach_ID(depsgraph, [&](ID *id) {
    if (GS(id->name) == ID_SCE) {
      BKE_scene_view_layers_synced_ensure(*bmain, id_cast<Scene *>(id));
    }
  });
  BKE_angelo_driver_python_hold(depsgraph);
  DEG_evaluate_on_refresh(depsgraph);
  BKE_angelo_driver_python_hold(nullptr);
  Vector<int> shaded, table;
  auto add = [](Vector<int> &found, const Material *material) {
    /* 0 (never a session UID): faces shaded by the default surface, or a reached table slot without a material. */
    const int uid = material ? int(DEG_get_original(material)->id.session_uid) : 0;
    if (!found.contains(uid)) {
      found.append(uid);
    }
  };
  if (Object *object_eval = DEG_get_evaluated(depsgraph, object)) {
    const Mesh *mesh = object_eval->type == OB_EMPTY ? nullptr : BKE_object_get_evaluated_mesh(object_eval);
    Array<bool> used(BKE_object_material_count_eval(object_eval), false);
    Array<bool> reached(object_eval->totcol, false);
    BKE_angelo_bake_mesh_used_material_slots(mesh, used, reached);
    for (const int index : used.index_range()) {
      if (used[index]) {
        add(shaded, BKE_angelo_object_material_shaded(object_eval, index));   /* 0: Cycles' default surface. */
      }
    }
    if (used.is_empty() && mesh != nullptr && mesh->faces_num > 0) {
      add(shaded, nullptr); /* Faces and no slot: Cycles shades them all with its default surface. */
    }
    for (const int index : reached.index_range()) {
      /* As the bake's image table reads each slot (ED_object_get_active_image). */
      const Material *material = BKE_object_material_get_eval(object_eval, short(index + 1));
      if (material != nullptr || reached[index]) {
        add(table, material);
      }
    }
  }
  DEG_graph_free(depsgraph);
  angelo_uids_out(shaded, r_materials, r_materials_num);
  angelo_uids_out(table, r_image_materials, r_image_materials_num);
}

static void rna_ObjectBase_select_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  Base *base = static_cast<Base *>(ptr->data);
  short mode = (base->flag & BASE_SELECTED) ? ed::object::BA_SELECT : ed::object::BA_DESELECT;
  ed::object::base_select(base, ed::object::eObjectSelect_Mode(mode));
}

static void rna_ObjectBase_hide_viewport_update(bContext *C, PointerRNA * /*ptr*/)
{
  Scene *scene = CTX_data_scene(C);
  ViewLayer *view_layer = CTX_data_view_layer(C);
  BKE_view_layer_need_resync_tag(view_layer);
  DEG_id_tag_update(&scene->id, ID_RECALC_BASE_FLAGS);
  WM_event_add_notifier(C, NC_SCENE | ND_OB_SELECT, scene);
}

static void rna_LayerCollection_name_get(PointerRNA *ptr, char *value)
{
  ID *id = id_cast<ID *>((static_cast<LayerCollection *>(ptr->data))->collection);
  strcpy(value, id->name + 2);
}

int rna_LayerCollection_name_length(PointerRNA *ptr)
{
  ID *id = id_cast<ID *>((static_cast<LayerCollection *>(ptr->data))->collection);
  return strlen(id->name + 2);
}

static void rna_LayerCollection_flag_set(PointerRNA *ptr,
                                         const bool value,
                                         const eLayerCollection_Flag flag)
{
  LayerCollection *layer_collection = static_cast<LayerCollection *>(ptr->data);
  Collection *collection = layer_collection->collection;

  if (collection->flag & COLLECTION_IS_MASTER) {
    return;
  }

  if (value) {
    layer_collection->flag |= flag;
  }
  else {
    layer_collection->flag &= ~flag;
  }
}

static void rna_LayerCollection_exclude_set(PointerRNA *ptr, bool value)
{
  rna_LayerCollection_flag_set(ptr, value, LAYER_COLLECTION_EXCLUDE);
}

static void rna_LayerCollection_holdout_set(PointerRNA *ptr, bool value)
{
  rna_LayerCollection_flag_set(ptr, value, LAYER_COLLECTION_HOLDOUT);
}

static void rna_LayerCollection_indirect_only_set(PointerRNA *ptr, bool value)
{
  rna_LayerCollection_flag_set(ptr, value, LAYER_COLLECTION_INDIRECT_ONLY);
}

static void rna_LayerCollection_hide_viewport_set(PointerRNA *ptr, bool value)
{
  rna_LayerCollection_flag_set(ptr, value, LAYER_COLLECTION_HIDE);
}

static void rna_LayerCollection_exclude_update(Main *bmain, Scene * /*scene*/, PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  LayerCollection *lc = static_cast<LayerCollection *>(ptr->data);
  ViewLayer *view_layer = BKE_view_layer_find_from_collection(scene, lc);

  /* Set/Unset it recursively to match the behavior of excluding via the menu or shortcuts. */
  const bool exclude = (lc->flag & LAYER_COLLECTION_EXCLUDE) != 0;
  BKE_layer_collection_set_flag(lc, LAYER_COLLECTION_EXCLUDE, exclude);

  BKE_view_layer_need_resync_tag(view_layer);

  DEG_id_tag_update(&scene->id, ID_RECALC_BASE_FLAGS);
  if (!exclude) {
    /* We need to update animation of objects added back to the scene through enabling this view
     * layer. */
    FOREACH_OBJECT_BEGIN (bmain, scene, view_layer, ob) {
      DEG_id_tag_update(&ob->id, ID_RECALC_ANIMATION);
    }
    FOREACH_OBJECT_END;
  }

  DEG_relations_tag_update(bmain);
  WM_main_add_notifier(NC_SCENE | ND_LAYER_CONTENT, nullptr);
  if (exclude) {
    ed::object::base_active_refresh(bmain, scene, view_layer);
  }
}

static void rna_LayerCollection_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  LayerCollection *lc = static_cast<LayerCollection *>(ptr->data);
  ViewLayer *view_layer = BKE_view_layer_find_from_collection(scene, lc);

  BKE_view_layer_need_resync_tag(view_layer);

  DEG_id_tag_update(&scene->id, ID_RECALC_BASE_FLAGS);

  WM_main_add_notifier(NC_SCENE | ND_LAYER_CONTENT, nullptr);
  WM_main_add_notifier(NC_IMAGE | ND_LAYER_CONTENT, nullptr);
}

static bool rna_LayerCollection_has_objects(LayerCollection *lc)
{
  return (lc->runtime_flag & LAYER_COLLECTION_HAS_OBJECTS) != 0;
}

static bool rna_LayerCollection_has_selected_objects(LayerCollection *lc,
                                                     Main *bmain,
                                                     ViewLayer *view_layer)
{
  for (Scene &scene : bmain->scenes) {
    for (ViewLayer &scene_view_layer : scene.view_layers) {
      if (&scene_view_layer == view_layer) {
        return BKE_layer_collection_has_selected_objects(*bmain, &scene, view_layer, lc);
      }
    }
  }
  return false;
}

void rna_LayerCollection_children_begin(CollectionPropertyIterator *iter, PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  LayerCollection *lc = static_cast<LayerCollection *>(ptr->data);
  ViewLayer *view_layer = BKE_view_layer_find_from_collection(scene, lc);
  /* FIXME Using G_MAIN is very weak here, and may cause random issues when handling data not in
   * the G_MAIN, though in practice this is _probably_ not a very likely issue for now. */
  BKE_view_layer_synced_ensure(*G_MAIN, scene, view_layer);

  rna_iterator_listbase_begin(iter, ptr, &lc->layer_collections, nullptr);
}

static bool rna_LayerCollection_children_lookupint(PointerRNA *ptr, int key, PointerRNA *r_ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  LayerCollection *lc = static_cast<LayerCollection *>(ptr->data);
  /* TODO: replace by using RNA ancestors. */
  ViewLayer *view_layer = BKE_view_layer_find_from_collection(scene, lc);
  /* FIXME Using G_MAIN is very weak here, and may cause random issues when handling data not in
   * the G_MAIN, though in practice this is _probably_ not a very likely issue for now. */
  BKE_view_layer_synced_ensure(*G_MAIN, scene, view_layer);

  LayerCollection *child = static_cast<LayerCollection *>(
      BLI_findlink(&lc->layer_collections, key));
  if (!child) {
    return false;
  }
  rna_pointer_create_with_ancestors(*ptr, RNA_LayerCollection, child, *r_ptr);
  return true;
}

static bool rna_LayerCollection_children_lookupstring(PointerRNA *ptr,
                                                      const char *key,
                                                      PointerRNA *r_ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  LayerCollection *lc = static_cast<LayerCollection *>(ptr->data);
  /* TODO: replace by using RNA ancestors. */
  ViewLayer *view_layer = BKE_view_layer_find_from_collection(scene, lc);
  /* FIXME Using G_MAIN is very weak here, and may cause random issues when handling data not in
   * the G_MAIN, though in practice this is _probably_ not a very likely issue for now. */
  BKE_view_layer_synced_ensure(*G_MAIN, scene, view_layer);

  for (LayerCollection &child : lc->layer_collections) {
    if (STREQ(child.collection->id.name + 2, key)) {
      rna_pointer_create_with_ancestors(*ptr, RNA_LayerCollection, &child, *r_ptr);
      return true;
    }
  }
  return false;
}

}  // namespace blender

#else

namespace blender {

static void rna_def_layer_collection(BlenderRNA *brna)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *prop;

  srna = RNA_def_struct(brna, "LayerCollection", nullptr);
  RNA_def_struct_ui_text(srna, "Layer Collection", "Layer collection");
  RNA_def_struct_ui_icon(srna, ICON_OUTLINER_COLLECTION);

  prop = RNA_def_property(srna, "collection", PROP_POINTER, PROP_NONE);
  RNA_def_property_flag(prop, PROP_NEVER_NULL);
  RNA_def_property_clear_flag(prop, PROP_EDITABLE | PROP_ANIMATABLE);
  RNA_def_property_struct_type(prop, "Collection");
  RNA_def_property_ui_text(prop, "Collection", "Collection this layer collection is wrapping");

  prop = RNA_def_property(srna, "name", PROP_STRING, PROP_NONE);
  RNA_def_property_string_sdna(prop, nullptr, "collection->id.name");
  RNA_def_property_clear_flag(prop, PROP_EDITABLE | PROP_ANIMATABLE);
  RNA_def_property_ui_text(
      prop, "Name", "Name of this layer collection (same as its collection one)");
  RNA_def_property_string_funcs(
      prop, "rna_LayerCollection_name_get", "rna_LayerCollection_name_length", nullptr);
  RNA_def_struct_name_property(srna, prop);

  prop = RNA_def_property(srna, "children", PROP_COLLECTION, PROP_NONE);
  RNA_def_property_collection_sdna(prop, nullptr, "layer_collections", nullptr);
  RNA_def_property_struct_type(prop, "LayerCollection");
  RNA_def_property_ui_text(prop, "Children", "Layer collection children");
  RNA_def_property_collection_funcs(prop,
                                    "rna_LayerCollection_children_begin",
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    "rna_LayerCollection_children_lookupint",
                                    "rna_LayerCollection_children_lookupstring",
                                    nullptr);

  /* Restriction flags. */
  prop = RNA_def_property(srna, "exclude", PROP_BOOLEAN, PROP_NONE);
  RNA_def_property_boolean_sdna(prop, nullptr, "flag", LAYER_COLLECTION_EXCLUDE);
  RNA_def_property_boolean_funcs(prop, nullptr, "rna_LayerCollection_exclude_set");
  RNA_def_property_clear_flag(prop, PROP_ANIMATABLE);
  RNA_def_property_ui_text(prop, "Exclude from View Layer", "Exclude from view layer");
  RNA_def_property_ui_icon(prop, ICON_CHECKBOX_HLT, -1);
  RNA_def_property_update(prop, NC_SCENE | ND_LAYER, "rna_LayerCollection_exclude_update");

  prop = RNA_def_property(srna, "holdout", PROP_BOOLEAN, PROP_NONE);
  RNA_def_property_boolean_sdna(prop, nullptr, "flag", LAYER_COLLECTION_HOLDOUT);
  RNA_def_property_boolean_funcs(prop, nullptr, "rna_LayerCollection_holdout_set");
  RNA_def_property_clear_flag(prop, PROP_ANIMATABLE);
  RNA_def_property_ui_icon(prop, ICON_HOLDOUT_OFF, 1);
  RNA_def_property_ui_text(prop, "Holdout", "Mask out objects in collection from view layer");
  RNA_def_property_update(prop, NC_SCENE | ND_LAYER, "rna_LayerCollection_update");

  prop = RNA_def_property(srna, "indirect_only", PROP_BOOLEAN, PROP_NONE);
  RNA_def_property_boolean_sdna(prop, nullptr, "flag", LAYER_COLLECTION_INDIRECT_ONLY);
  RNA_def_property_boolean_funcs(prop, nullptr, "rna_LayerCollection_indirect_only_set");
  RNA_def_property_clear_flag(prop, PROP_ANIMATABLE);
  RNA_def_property_ui_icon(prop, ICON_INDIRECT_ONLY_OFF, 1);
  RNA_def_property_ui_text(
      prop,
      "Indirect Only",
      "Objects in collection only contribute indirectly (through shadows and reflections) "
      "in the view layer");
  RNA_def_property_update(prop, NC_SCENE | ND_LAYER, "rna_LayerCollection_update");

  prop = RNA_def_property(srna, "hide_viewport", PROP_BOOLEAN, PROP_NONE);
  RNA_def_property_boolean_sdna(prop, nullptr, "flag", LAYER_COLLECTION_HIDE);
  RNA_def_property_boolean_funcs(prop, nullptr, "rna_LayerCollection_hide_viewport_set");
  RNA_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  RNA_def_property_ui_icon(prop, ICON_HIDE_OFF, -1);
  RNA_def_property_ui_text(prop, "Hide in Viewport", "Temporarily hide in viewport");
  RNA_def_property_update(prop, NC_SCENE | ND_LAYER_CONTENT, "rna_LayerCollection_update");

  func = RNA_def_function(srna, "visible_get", "rna_LayerCollection_visible_get");
  RNA_def_function_ui_description(func,
                                  "Whether this collection is visible, take into account the "
                                  "collection parent and the viewport");
  RNA_def_function_flag(func, FUNC_USE_CONTEXT);
  RNA_def_function_return(func, RNA_def_boolean(func, "result", false, "", ""));

  /* Run-time flags. */
  prop = RNA_def_property(srna, "is_visible", PROP_BOOLEAN, PROP_NONE);
  RNA_def_property_boolean_sdna(
      prop, nullptr, "runtime_flag", LAYER_COLLECTION_VISIBLE_VIEW_LAYER);
  RNA_def_property_clear_flag(prop, PROP_EDITABLE);
  RNA_def_property_ui_text(prop,
                           "Visible",
                           "Whether this collection is visible for the view layer, take into "
                           "account the collection parent");

  func = RNA_def_function(srna, "has_objects", "rna_LayerCollection_has_objects");
  RNA_def_function_ui_description(func, "");
  RNA_def_function_return(func, RNA_def_boolean(func, "result", false, "", ""));

  func = RNA_def_function(
      srna, "has_selected_objects", "rna_LayerCollection_has_selected_objects");
  RNA_def_function_flag(func, FUNC_USE_MAIN);
  RNA_def_function_ui_description(func, "");
  prop = RNA_def_pointer(
      func, "view_layer", "ViewLayer", "", "View layer the layer collection belongs to");
  RNA_def_parameter_flags(prop, PropertyFlag(0), PARM_REQUIRED);
  RNA_def_function_return(func, RNA_def_boolean(func, "result", false, "", ""));
}

static void rna_def_layer_objects(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  PropertyRNA *prop;

  RNA_def_property_srna(cprop, "LayerObjects");
  srna = RNA_def_struct(brna, "LayerObjects", nullptr);
  RNA_def_struct_sdna(srna, "ViewLayer");
  RNA_def_struct_ui_text(srna, "Layer Objects", "Collections of objects");

  prop = RNA_def_property(srna, "active", PROP_POINTER, PROP_NONE);
  RNA_def_property_struct_type(prop, "Object");
  RNA_def_property_pointer_funcs(prop,
                                 "rna_LayerObjects_active_object_get",
                                 "rna_LayerObjects_active_object_set",
                                 nullptr,
                                 nullptr);
  RNA_def_property_flag(prop, PROP_EDITABLE | PROP_NEVER_UNLINK);
  RNA_def_property_ui_text(prop, "Active Object", "Active object for this layer");
  /* Could call: `ed::object::base_activate(C, view_layer->basact);`
   * but would be a bad level call and it seems the notifier is enough */
  RNA_def_property_update(prop, NC_SCENE | ND_OB_ACTIVE, nullptr);

  prop = RNA_def_property(srna, "selected", PROP_COLLECTION, PROP_NONE);
  RNA_def_property_collection_sdna(prop, nullptr, "object_bases", nullptr);
  RNA_def_property_struct_type(prop, "Object");
  RNA_def_property_collection_funcs(prop,
                                    "rna_LayerObjects_selected_begin",
                                    "rna_iterator_listbase_next",
                                    "rna_iterator_listbase_end",
                                    "rna_ViewLayer_objects_get",
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr);
  RNA_def_property_ui_text(prop, "Selected Objects", "All the selected objects of this layer");
}

static void rna_def_object_base(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = RNA_def_struct(brna, "ObjectBase", nullptr);
  RNA_def_struct_sdna(srna, "Base");
  RNA_def_struct_ui_text(
      srna,
      "Object Base",
      "An object instance in a View Layer (currently never exposed in Python API)");
  RNA_def_struct_ui_icon(srna, ICON_OBJECT_DATA);

  prop = RNA_def_property(srna, "object", PROP_POINTER, PROP_NONE);
  RNA_def_property_pointer_sdna(prop, nullptr, "object");
  RNA_def_property_ui_text(prop, "Object", "Object this base links to");

  prop = RNA_def_property(srna, "select", PROP_BOOLEAN, PROP_NONE);
  RNA_def_property_boolean_sdna(prop, nullptr, "flag", BASE_SELECTED);
  RNA_def_property_ui_text(prop, "Select", "Object base selection state");
  RNA_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_ObjectBase_select_update");

  prop = RNA_def_property(srna, "hide_viewport", PROP_BOOLEAN, PROP_NONE);
  RNA_def_property_boolean_sdna(prop, nullptr, "flag", BASE_HIDDEN);
  RNA_def_property_flag(prop, PROP_LIB_EXCEPTION);
  RNA_def_property_flag(prop, PROP_NO_DEG_UPDATE); /* The update callback does tagging. */
  RNA_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  RNA_def_property_ui_icon(prop, ICON_HIDE_OFF, -1);
  RNA_def_property_ui_text(prop, "Hide in Viewport", "Temporarily hide in viewport");
  RNA_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  RNA_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_ObjectBase_hide_viewport_update");
}

void RNA_def_view_layer(BlenderRNA *brna)
{
  FunctionRNA *func;
  StructRNA *srna;
  PropertyRNA *prop;
  PropertyRNA *parm;

  srna = RNA_def_struct(brna, "ViewLayer", nullptr);
  RNA_def_struct_ui_text(srna, "View Layer", "View layer");
  RNA_def_struct_ui_icon(srna, ICON_RENDER_RESULT);
  RNA_def_struct_path_func(srna, "rna_ViewLayer_path");
  RNA_def_struct_idprops_func(srna, "rna_ViewLayer_idprops");
  RNA_def_struct_system_idprops_func(srna, "rna_ViewLayer_system_idprops");

  rna_def_view_layer_common(brna, srna, true);

  prop = RNA_def_property(srna, "angelo_lifetime", PROP_STRING, PROP_NONE);
  RNA_def_property_clear_flag(prop, PROP_EDITABLE | PROP_ANIMATABLE);
  RNA_def_property_flag(prop, PROP_HIDDEN);
  RNA_def_property_string_funcs(
      prop, "rna_ViewLayer_angelo_lifetime_get", "rna_ViewLayer_angelo_lifetime_length", nullptr);

  func = RNA_def_function(srna, "update_render_passes", "rna_ViewLayer_update_render_passes");
  RNA_def_function_ui_description(func,
                                  "Requery the enabled render passes from the render engine");
  RNA_def_function_flag(func, FUNC_USE_SELF_ID | FUNC_USE_MAIN | FUNC_NO_SELF);

  prop = RNA_def_property(srna, "layer_collection", PROP_POINTER, PROP_NONE);
  RNA_def_property_struct_type(prop, "LayerCollection");
  RNA_def_property_pointer_sdna(prop, nullptr, "layer_collections.first_");
  RNA_def_property_flag(prop, PROP_NEVER_NULL);
  RNA_def_property_ui_text(
      prop,
      "Layer Collection",
      "Root of collections hierarchy of this view layer, "
      "its 'collection' pointer property is the same as the scene's master collection");

  prop = RNA_def_property(srna, "active_layer_collection", PROP_POINTER, PROP_NONE);
  RNA_def_property_struct_type(prop, "LayerCollection");
  RNA_def_property_pointer_funcs(prop,
                                 "rna_ViewLayer_active_layer_collection_get",
                                 "rna_ViewLayer_active_layer_collection_set",
                                 nullptr,
                                 nullptr);
  RNA_def_property_flag(prop, PROP_EDITABLE | PROP_NEVER_NULL);
  RNA_def_property_ui_text(
      prop, "Active Layer Collection", "Active layer collection in this view layer's hierarchy");
  RNA_def_property_update(prop, NC_SCENE | ND_LAYER, nullptr);

  prop = RNA_def_property(srna, "objects", PROP_COLLECTION, PROP_NONE);
  RNA_def_property_collection_sdna(prop, nullptr, "object_bases", nullptr);
  RNA_def_property_struct_type(prop, "Object");
  RNA_def_property_collection_funcs(prop,
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    "rna_ViewLayer_objects_get",
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr);
  RNA_def_property_ui_text(prop, "Objects", "All the objects in this layer");
  rna_def_layer_objects(brna, prop);

  /* layer options */
  prop = RNA_def_property(srna, "use", PROP_BOOLEAN, PROP_NONE);
  RNA_def_property_boolean_sdna(prop, nullptr, "flag", VIEW_LAYER_RENDER);
  RNA_def_property_ui_text(prop, "Enabled", "Enable or disable rendering of this View Layer");
  RNA_def_property_update(prop, NC_SCENE | ND_LAYER, nullptr);

  /* Cached flag indicating if any Collection in this ViewLayer has an Exporter set. */
  prop = RNA_def_property(srna, "has_export_collections", PROP_BOOLEAN, PROP_NONE);
  RNA_def_property_clear_flag(prop, PROP_EDITABLE);
  RNA_def_property_boolean_sdna(prop, nullptr, "flag", VIEW_LAYER_HAS_EXPORT_COLLECTIONS);
  RNA_def_property_ui_text(prop,
                           "Has export collections",
                           "At least one Collection in this View Layer has an exporter");

  prop = RNA_def_property(srna, "use_freestyle", PROP_BOOLEAN, PROP_NONE);
  RNA_def_property_boolean_sdna(prop, nullptr, "flag", VIEW_LAYER_FREESTYLE);
  RNA_def_property_ui_text(prop, "Freestyle", "Render stylized strokes in this Layer");
  RNA_def_property_update(prop, NC_SCENE | ND_LAYER, nullptr);

  /* Freestyle */
  rna_def_freestyle_settings(brna);

  prop = RNA_def_property(srna, "freestyle_settings", PROP_POINTER, PROP_NONE);
  RNA_def_property_flag(prop, PROP_NEVER_NULL);
  RNA_def_property_pointer_sdna(prop, nullptr, "freestyle_config");
  RNA_def_property_struct_type(prop, "FreestyleSettings");
  RNA_def_property_ui_text(prop, "Freestyle Settings", "");

  /* Grease Pencil */
  prop = RNA_def_property(srna, "use_pass_grease_pencil", PROP_BOOLEAN, PROP_NONE);
  RNA_def_property_boolean_sdna(
      prop, nullptr, "grease_pencil_flags", GREASE_PENCIL_AS_SEPARATE_PASS);
  RNA_def_property_ui_text(
      prop, "Grease Pencil", "Deliver Grease Pencil render result in a separate pass");
  RNA_def_property_update(prop, NC_SCENE | ND_RENDER_OPTIONS, "rna_ViewLayer_pass_update");

  /* debug update routine */
  func = RNA_def_function(srna, "update", "rna_ViewLayer_update_tagged");
  RNA_def_function_flag(func, FUNC_USE_SELF_ID | FUNC_USE_MAIN | FUNC_USE_REPORTS);
  RNA_def_function_ui_description(
      func, "Update data tagged to be updated from previous access to data or operators");

  /* Dependency Graph */
  prop = RNA_def_property(srna, "depsgraph", PROP_POINTER, PROP_NONE);
  RNA_def_property_struct_type(prop, "Depsgraph");
  RNA_def_property_flag_hide_from_ui_workaround(prop);
  RNA_def_property_override_flag(prop, PROPOVERRIDE_NO_COMPARISON);
  RNA_def_property_ui_text(prop, "Dependency Graph", "Dependencies in the scene data");
  RNA_def_property_pointer_funcs(prop, "rna_ViewLayer_depsgraph_get", nullptr, nullptr, nullptr);

  /* Angelo: doc/angelo/scene_intelligence.rst, "Upstream relations" (DEG_angelo_upstream.hh). */
  static const EnumPropertyItem angelo_upstream_status_items[] = {
      {0, "OK", 0, "OK", "Every component upstream of the data-block was listed"},
      {1, "NO_GRAPH", 0, "No Graph", "The view layer has no dependency graph yet"},
      {2,
       "RELATIONS_STALE",
       0,
       "Relations Stale",
       "The dependency graph's relations are waiting for a rebuild"},
      {3, "EVALUATING", 0, "Evaluating", "The dependency graph is evaluating"},
      {4, "NOT_IN_GRAPH", 0, "Not in Graph", "This view layer does not evaluate the data-block"},
      {5, "TOO_LARGE", 0, "Too Large", "Too many operations are upstream to list"},
      {6, "NOT_MAIN_THREAD", 0, "Not Main Thread", "Called off the main thread"},
      {7,
       "UNDECLARED_READS",
       0,
       "Undeclared Reads",
       "Something upstream reads data no relation names (a Python driver expression)"},
      {0, nullptr, 0, nullptr, nullptr},
  };
  func = RNA_def_function(srna, "angelo_upstream", "rna_ViewLayer_angelo_upstream");
  RNA_def_function_flag(func, FUNC_USE_SELF_ID | FUNC_USE_MAIN | FUNC_USE_REPORTS);
  RNA_def_function_ui_description(
      func,
      "List the data-block components the evaluation of an ID depends on, read from the "
      "relations this view layer's dependency graph already has. Never builds, updates or "
      "evaluates a graph. Only for the main thread");
  parm = RNA_def_pointer(func, "id", "ID", "", "Original data-block whose inputs are listed");
  RNA_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);
  parm = RNA_def_enum(
      func, "status", angelo_upstream_status_items, 0, "Status", "Records are given only when OK");
  RNA_def_function_output(func, parm);
  parm = RNA_def_int_array(func,
                           "records",
                           1,
                           nullptr,
                           0,
                           0,
                           "Records",
                           "Flat triples: session UID (as ID.session_uid), ID type code, "
                           "dependency graph node type",
                           0,
                           0);
  RNA_def_parameter_flags(parm, PROP_DYNAMIC, PARM_OUTPUT);

  func = RNA_def_function(srna, "angelo_render_materials", "rna_ViewLayer_angelo_render_materials");
  RNA_def_function_flag(func, FUNC_USE_SELF_ID | FUNC_USE_MAIN | FUNC_USE_REPORTS);
  RNA_def_function_ui_description(
      func,
      "List the original materials an object's faces render with in this view layer, evaluated "
      "for render as a bake evaluates it (modifiers enabled for render count). Builds and frees a "
      "graph of the object and its dependencies. Only for the main thread");
  parm = RNA_def_pointer(func, "object", "Object", "", "Original object");
  RNA_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);
  parm = RNA_def_int_array(func,
                           "materials",
                           1,
                           nullptr,
                           0,
                           0,
                           "Materials",
                           "Session UIDs (as ID.session_uid) of the materials, in slot order; 0 for faces that "
                           "render with no material",
                           0,
                           0);
  RNA_def_parameter_flags(parm, PROP_DYNAMIC, PARM_OUTPUT);
  parm = RNA_def_int_array(func,
                           "image_materials",
                           1,
                           nullptr,
                           0,
                           0,
                           "Image Materials",
                           "Session UIDs of the materials in the object's own slots, which a bake's image table "
                           "reads, in slot order; 0 for a slot its faces reach that has no material",
                           0,
                           0);
  RNA_def_parameter_flags(parm, PROP_DYNAMIC, PARM_OUTPUT);

  /* Nested Data. */
  /* *** Non-Animated *** */
  RNA_define_animate_sdna(false);
  rna_def_layer_collection(brna);
  rna_def_object_base(brna);
  RNA_define_animate_sdna(true);
  /* *** Animated *** */
}

}  // namespace blender

#endif
