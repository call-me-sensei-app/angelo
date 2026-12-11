/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 */

/* Allow using deprecated functionality for .blend file I/O. */
#define DNA_DEPRECATED_ALLOW

#include "CLG_log.h"

#include <fmt/format.h>

#include <atomic>
#include <cstring>
#include <optional>

#include "BLI_fileops.hh"
#include "BLI_iterator.hh"
#include "BLI_listbase.hh"
#include "BLI_map.hh"
#include "BLI_math_base_c.hh"
#include "BLI_mutex.hh"
#include "BLI_set.hh"
#include "BLI_string.hh"
#include "BLI_string_utf8.hh"
#include "BLI_string_utils.hh"
#include "BLI_threads.hh"
#include "BLI_vector.hh"

#include "BLT_translation.hh"

#include "BKE_anim_data.hh"
#include "BKE_collection.hh"
#include "BKE_file_handler.hh"
#include "BKE_idprop.hh"
#include "BKE_idtype.hh"
#include "BKE_layer.hh"
#include "BKE_lib_id.hh"
#include "BKE_lib_query.hh"
#include "BKE_lib_remap.hh"
#include "BKE_library.hh"
#include "BKE_main.hh"
#include "BKE_object.hh"
#include "BKE_preview_image.hh"
#include "BKE_report.hh"
#include "BKE_rigidbody.h"
#include "BKE_scene.hh"

#include "DNA_ID.h"
#include "DNA_collection_types.h"
#include "DNA_layer_types.h"
#include "DNA_listBase.h"
#include "DNA_object_types.h"
#include "DNA_rigidbody_types.h"
#include "DNA_scene_types.h"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_query.hh"

#include "MEM_guardedalloc.h"

#include "BLO_read_write.hh"

namespace blender {

static CLG_LogRef LOG = {"object.collection"};

/**
 * Extra asserts that #Collection.gobject_hash is valid which are too slow even for debug mode.
 */
// #define USE_DEBUG_EXTRA_GOBJECT_ASSERT

/* -------------------------------------------------------------------- */
/** \name Prototypes
 * \{ */

/** \param id_create_flag: Creation/Copy ID management flags, e.g. #LIB_ID_CREATE_NO_MAIN. */
static bool collection_child_add(Main *bmain,
                                 Collection *parent,
                                 Collection *collection,
                                 const CollectionLightLinking *light_linking,
                                 const int id_create_flag,
                                 const bool add_us,
                                 const bool check_cycle = true);
/** \param id_create_flag: Creation/Copy ID management flags, e.g. #LIB_ID_CREATE_NO_MAIN. */
static bool collection_child_remove(Main *bmain,
                                    Collection *parent,
                                    Collection *collection,
                                    const int id_create_flag);
/** \param id_create_flag: Creation/Copy ID management flags, e.g. #LIB_ID_CREATE_NO_MAIN. */
static bool collection_object_add(Main *bmain,
                                  Collection *collection,
                                  Object *ob,
                                  CollectionLightLinking *light_linking,
                                  const int id_create_flag,
                                  const bool add_us,
                                  const bool check_cycle = true);

/** \param id_create_flag: Creation/Copy ID management flags, e.g. #LIB_ID_CREATE_NO_MAIN. */
static void collection_object_remove_no_gobject_hash(Main *bmain,
                                                     Collection *collection,
                                                     CollectionObject *cob,
                                                     const int id_create_flag,
                                                     const bool free_us);
/** \param id_create_flag: Creation/Copy ID management flags, e.g. #LIB_ID_CREATE_NO_MAIN. */
static bool collection_object_remove(
    Main *bmain, Collection *collection, Object *ob, const int id_create_flag, const bool free_us);

static CollectionParent *collection_find_parent(Collection *child, Collection *collection);

/**
 * Angelo: whether `target` is `from` or inside what `from` shows, through child collections and
 * the collections their objects instance, at any depth. Blender's own checks followed child
 * collections and one level of instancing only, so a collection could be put inside what it shows
 * through a nested instancer (a script, a paste, a rigid-body collection), and evaluating it then
 * recursed without end.
 */
static bool collection_shows(const Collection *from, const Collection *target);

static bool collection_find_child_recursive(const Collection *parent,
                                            const Collection *collection);

/** \param id_create_flag: Creation/Copy ID management flags, e.g. #LIB_ID_CREATE_NO_MAIN. */
static void collection_object_cache_free(const Main *bmain,
                                         Collection *collection,
                                         const int id_create_flag,
                                         const uint id_recalc_flag);

static void collection_gobject_hash_ensure(Collection *collection);
static void collection_gobject_hash_update_object(Collection *collection,
                                                  Object *ob_old,
                                                  CollectionObject *cob);
static void collection_importer_copy(Collection *collection, const CollectionImport *data);
static void collection_exporter_copy(Collection *collection, CollectionExport *data);

/** \} */

/* -------------------------------------------------------------------- */
/** \name Collection Data-Block
 * \{ */

static void collection_init_data(ID *id)
{
  Collection *collection = id_cast<Collection *>(id);
  INIT_DEFAULT_STRUCT_AFTER(collection, id);
  collection->runtime = MEM_new<bke::CollectionRuntime>(__func__);
}

/**
 * Only copy internal data of Collection ID from source
 * to already allocated/initialized destination.
 * You probably never want to use that directly,
 * use #BKE_id_copy or #BKE_id_copy_ex for typical needs.
 *
 * WARNING! This function will not handle ID user count!
 *
 * \param flag: Copying options (see BKE_lib_id.hh's LIB_ID_COPY_... flags for more).
 */
static void collection_copy_data(Main *bmain,
                                 std::optional<Library *> /*owner_library*/,
                                 ID *id_dst,
                                 const ID *id_src,
                                 const int flag)
{
  Collection *collection_dst = id_cast<Collection *>(id_dst);
  const Collection *collection_src = id_cast<const Collection *>(id_src);

  collection_dst->runtime = MEM_new<bke::CollectionRuntime>(__func__);

  BLI_assert(((collection_src->flag & COLLECTION_IS_MASTER) != 0) ==
             ((collection_src->id.flag & ID_FLAG_EMBEDDED_DATA) != 0));

  if ((flag & LIB_ID_COPY_NO_PREVIEW) == 0) {
    BKE_previewimg_id_copy(&collection_dst->id, &collection_src->id);
  }
  else {
    collection_dst->preview = nullptr;
  }

  collection_dst->flag &= ~(COLLECTION_HAS_OBJECT_CACHE | COLLECTION_HAS_OBJECT_CACHE_INSTANCED);

  collection_dst->gobject.clear_no_delete();
  collection_dst->children.clear_no_delete();
  collection_dst->exporters.clear_no_delete();
  collection_dst->importer = nullptr;

  /* Angelo: no cycle check: nothing shows the new copy yet, and a copy-on-evaluation of a
   * collection holding many instancers of a large kit would walk the kit once per instancer. */
  for (CollectionChild &child : collection_src->children) {
    collection_child_add(
        bmain, collection_dst, child.collection, &child.light_linking, flag, false, false);
  }
  for (CollectionObject &cob : collection_src->gobject) {
    collection_object_add(bmain, collection_dst, cob.ob, &cob.light_linking, flag, false, false);
  }
  for (CollectionExport &data : collection_src->exporters) {
    collection_exporter_copy(collection_dst, &data);
  }
  if (collection_src->importer) {
    collection_importer_copy(collection_dst, collection_src->importer);
  }
}

static void collection_free_data(ID *id)
{
  Collection *collection = id_cast<Collection *>(id);

  /* No animation-data here. */
  BKE_previewimg_id_free(&collection->id);

  collection->gobject.free_no_destruct();
  if (collection->runtime->gobject_hash) {
    MEM_delete(collection->runtime->gobject_hash);
    collection->runtime->gobject_hash = nullptr;
  }

  collection->children.free_no_destruct();
  collection->runtime->parents.free_no_destruct();

  for (CollectionExport &data : collection->exporters) {
    BKE_collection_exporter_free_data(&data);
  }
  collection->exporters.free_no_destruct();

  if (collection->importer) {
    BKE_collection_importer_free_data(collection->importer);
    MEM_delete(collection->importer);
    collection->importer = nullptr;
  }

  /* No need for depsgraph tagging here, since the data is being deleted. */
  collection_object_cache_free(nullptr, collection, LIB_ID_CREATE_NO_DEG_TAG, 0);

  MEM_delete(collection->runtime);
}

static void collection_foreach_id(ID *id, LibraryForeachIDData *data)
{
  Collection *collection = id_cast<Collection *>(id);
  const int data_flags = BKE_lib_query_foreachid_process_flags_get(data);

  BKE_LIB_FOREACHID_PROCESS_ID(
      data,
      collection->owner_id,
      (IDWALK_CB_LOOPBACK | IDWALK_CB_NEVER_SELF | IDWALK_CB_READFILE_IGNORE));

  for (CollectionObject &cob : collection->gobject) {
    Object *cob_ob_old = cob.ob;

    BKE_LIB_FOREACHID_PROCESS_IDSUPER(
        data, cob.ob, IDWALK_CB_USER | IDWALK_CB_OVERRIDE_LIBRARY_HIERARCHY_DEFAULT);

    if (collection->runtime->gobject_hash) {
      /* If the remapping does not create inconsistent data (nullptr object pointer or duplicate
       * CollectionObjects), keeping the ghash consistent is also possible. Otherwise, this call
       * will take care of tagging the collection objects list as dirty. */
      collection_gobject_hash_update_object(collection, cob_ob_old, &cob);
    }
    else if (cob_ob_old != cob.ob || cob.ob == nullptr) {
      /* If there is no reference GHash, duplicates cannot be reliably detected, so assume that any
       * nullptr pointer or changed pointer may create an invalid collection object list. */
      collection->runtime->tag |= COLLECTION_TAG_COLLECTION_OBJECT_DIRTY;
    }
  }
  for (CollectionChild &child : collection->children) {
    BKE_LIB_FOREACHID_PROCESS_IDSUPER(data,
                                      child.collection,
                                      IDWALK_CB_NEVER_SELF | IDWALK_CB_USER |
                                          IDWALK_CB_OVERRIDE_LIBRARY_HIERARCHY_DEFAULT);
  }
  for (CollectionParent &parent : collection->runtime->parents) {
    /* XXX This is very weak. The whole idea of keeping pointers to private IDs is very bad
     * anyway... */
    const LibraryForeachIDCallbackFlag cb_flag =
        ((parent.collection != nullptr && (data_flags & IDWALK_NO_ORIG_POINTERS_ACCESS) == 0 &&
          (parent.collection->id.flag & ID_FLAG_EMBEDDED_DATA) != 0) ?
             IDWALK_CB_EMBEDDED_NOT_OWNING :
             IDWALK_CB_NOP);
    BKE_LIB_FOREACHID_PROCESS_IDSUPER(
        data, parent.collection, IDWALK_CB_NEVER_SELF | IDWALK_CB_LOOPBACK | cb_flag);
  }

  /* Clear the archive library pointer when the library is deleted. */
  if (collection->importer && collection->importer->runtime) {
    BKE_LIB_FOREACHID_PROCESS_IDSUPER(data,
                                      collection->importer->runtime->archive_library,
                                      IDWALK_CB_NEVER_SELF | IDWALK_CB_READFILE_IGNORE |
                                          IDWALK_CB_WRITEFILE_IGNORE);
  }
}

static ID **collection_owner_pointer_get(ID *id, const bool debug_relationship_assert)
{
  if ((id->flag & ID_FLAG_EMBEDDED_DATA) == 0) {
    return nullptr;
  }

  Collection *master_collection = id_cast<Collection *>(id);
  BLI_assert((master_collection->flag & COLLECTION_IS_MASTER) != 0);
  if (debug_relationship_assert) {
    BLI_assert(master_collection->owner_id != nullptr);
    BLI_assert(GS(master_collection->owner_id->name) == ID_SCE);
    BLI_assert(((Scene *)master_collection->owner_id)->master_collection == master_collection);
  }

  return &master_collection->owner_id;
}

void BKE_collection_blend_write_prepare_nolib(BlendWriter * /*writer*/, Collection *collection)
{
  collection->runtime = nullptr;
  /* Clean up, important in undo case to reduce false detection of changed data-blocks. */
  collection->flag &= ~COLLECTION_FLAG_ALL_RUNTIME;
}

void BKE_collection_blend_write_nolib(BlendWriter *writer, Collection *collection)
{
  BKE_id_blend_write(writer, &collection->id);

  /* Shared function for collection data-blocks and scene master collection. */
  BKE_previewimg_blend_write(writer, collection->preview);

  for (CollectionObject &cob : collection->gobject) {
    writer->write_struct(&cob);
  }

  for (CollectionChild &child : collection->children) {
    writer->write_struct(&child);
  }

  writer->write_struct(collection->importer,
                       [](BlendStructWriter<CollectionImport> &struct_writer) {
                         struct_writer.shallow_data.runtime = nullptr;
                       });
  if (collection->importer && collection->importer->import_properties) {
    IDP_BlendWrite(writer, collection->importer->import_properties);
  }

  for (CollectionExport &data : collection->exporters) {
    writer->write_struct(&data);
    if (data.export_properties) {
      IDP_BlendWrite(writer, data.export_properties);
    }
    writer->write_struct_list(&data.layout_panel_states);
    for (const LayoutPanelState &state : data.layout_panel_states) {
      writer->write_string(state.idname);
    }
  }
}

static void collection_blend_write(BlendWriter *writer, ID *id, const void *id_address)
{
  Collection *collection = id_cast<Collection *>(id);

  BKE_collection_blend_write_prepare_nolib(writer, collection);

  /* write LibData */
  writer->write_id_struct(id_address, collection);

  BKE_collection_blend_write_nolib(writer, collection);
}

void BKE_collection_blend_read_data(BlendDataReader *reader, Collection *collection, ID *owner_id)
{
  /* Special case for this pointer, do not rely on regular `lib_link` process here. Avoids needs
   * for do_versioning, and ensures coherence of data in any case.
   *
   * NOTE: Old versions are very often 'broken' here, just fix it silently in these cases.
   */
  if (BLO_read_fileversion_get(reader) > 300) {
    BLI_assert((collection->id.flag & ID_FLAG_EMBEDDED_DATA) != 0 || owner_id == nullptr);
  }
  BLI_assert(owner_id == nullptr || owner_id->lib == collection->id.lib);
  if (owner_id != nullptr && (collection->id.flag & ID_FLAG_EMBEDDED_DATA) == 0) {
    /* This is unfortunate, but currently a lot of existing files (including startup ones) have
     * missing `ID_FLAG_EMBEDDED_DATA` flag.
     *
     * NOTE: Using do_version is not a solution here, since this code will be called before any
     * do_version takes place. Keeping it here also ensures future (or unknown existing) similar
     * bugs won't go easily unnoticed. */
    if (BLO_read_fileversion_get(reader) > 300) {
      CLOG_WARN(&LOG,
                "Fixing root node tree '%s' owned by '%s' missing EMBEDDED tag, please consider "
                "re-saving your (startup) file",
                collection->id.name,
                owner_id->name);
    }
    collection->id.flag |= ID_FLAG_EMBEDDED_DATA;
  }

  collection->runtime = MEM_new<bke::CollectionRuntime>(__func__);
  collection->flag &= ~COLLECTION_FLAG_ALL_RUNTIME;

  collection->owner_id = owner_id;

  BLO_read_struct_list(reader, CollectionObject, &collection->gobject);
  BLO_read_struct_list(reader, CollectionChild, &collection->children);

  BLO_read_struct(reader, CollectionImport, &collection->importer);
  if (collection->importer) {
    collection->importer->runtime = MEM_new<bke::CollectionImportRuntime>(
        "CollectionImportRuntime");

    BLO_read_struct(reader, IDProperty, &collection->importer->import_properties);
    IDP_BlendDataRead(reader, &collection->importer->import_properties);
  }

  BLO_read_struct_list(reader, CollectionExport, &collection->exporters);
  for (CollectionExport &data : collection->exporters) {
    BLO_read_struct(reader, IDProperty, &data.export_properties);
    IDP_BlendDataRead(reader, &data.export_properties);
    BLO_read_struct_list(reader, LayoutPanelState, &data.layout_panel_states);
    for (LayoutPanelState &state : data.layout_panel_states) {
      BLO_read_string(reader, &state.idname);
    }
  }

  BLO_read_struct(reader, PreviewImage, &collection->preview);
  BKE_previewimg_blend_read(reader, collection->preview);
}

static void collection_blend_read_data(BlendDataReader *reader, ID *id)
{
  Collection *collection = id_cast<Collection *>(id);
  BKE_collection_blend_read_data(reader, collection, nullptr);
}

static void collection_blend_read_after_liblink(BlendLibReader * /*reader*/, ID *id)
{
  Collection *collection = reinterpret_cast<Collection *>(id);

  /* Sanity check over Collection/Object data. */
  BLI_assert(collection->runtime->gobject_hash == nullptr);
  /* Angelo: also drop duplicates, keeping the first entry as #collection_gobject_hash_ensure_fix
   * does. Files saved while upstream d3c650aa17d's inverted duplicate test (Blender 5.1 to 5.3)
   * left a remap's duplicate unrepaired hold the same object twice, which the object map built
   * later can not represent. Reading a file recomputes user counts afterwards. */
  Set<const Object *> objects;
  for (CollectionObject &cob : collection->gobject.items_mutable()) {
    if (cob.ob == nullptr || !objects.add(cob.ob)) {
      BLI_freelinkN(&collection->gobject, &cob);
    }
  }

  /* foreach_id code called by generic lib_link process has most likely set this flag, however it
   * is not needed during readfile process since the runtime data is affects are not yet built, so
   * just clear it here. */
  BLI_assert(collection->runtime->gobject_hash == nullptr);
  collection->runtime->tag &= ~COLLECTION_TAG_COLLECTION_OBJECT_DIRTY;

  /* Restore the collection importer's archive library by using the first object's library. */
  if (collection->importer) {
    if (!collection->gobject.is_empty()) {
      const CollectionObject *cob = collection->gobject.first_as<CollectionObject>();
      Library *lib = cob->ob->id.lib;

      BLI_assert((lib->flag & (LIBRARY_FLAG_IS_ARCHIVE | LIBRARY_FLAG_IS_EXTERNAL)) != 0);
      collection->importer->runtime->archive_library = lib;
    }
  }
}

IDTypeInfo IDType_ID_GR = {
    .id_code = Collection::id_type,
    .id_filter = FILTER_ID_GR,
    .dependencies_id_types = FILTER_ID_OB | FILTER_ID_GR | FILTER_ID_LI,
    .main_listbase_index = INDEX_ID_GR,
    .struct_size = sizeof(Collection),
    .name = "Collection",
    .name_plural = N_("collections"),
    .translation_context = BLT_I18NCONTEXT_ID_COLLECTION,
    .flags = IDTYPE_FLAGS_NO_ANIMDATA | IDTYPE_FLAGS_APPEND_IS_REUSABLE,
    .asset_type_info = nullptr,

    .init_data = collection_init_data,
    .copy_data = collection_copy_data,
    .free_data = collection_free_data,
    .make_local = nullptr,
    .foreach_id = collection_foreach_id,
    .foreach_cache = nullptr,
    .foreach_path = nullptr,
    .foreach_working_space_color = nullptr,
    .foreach_asset_weak_reference = nullptr,
    .owner_pointer_get = collection_owner_pointer_get,

    .blend_write = collection_blend_write,
    .blend_read_data = collection_blend_read_data,
    .blend_read_after_liblink = collection_blend_read_after_liblink,

    .blend_read_undo_preserve = nullptr,

    .lib_override_apply_post = nullptr,
};

/** \} */

/* -------------------------------------------------------------------- */
/** \name Add Collection
 * \{ */

/* Add new collection, without view layer syncing. */
static Collection *collection_add(Main *bmain,
                                  Collection *collection_parent,
                                  const char *name_custom)
{
  /* Determine new collection name. */
  char name[MAX_ID_NAME - 2];

  if (name_custom) {
    STRNCPY_UTF8(name, name_custom);
  }
  else {
    BKE_collection_new_name_get(collection_parent, name);
  }

  /* Create new collection. */
  Collection *collection = BKE_id_new<Collection>(bmain, name);

  /* We increase collection user count when linking to Collections. */
  id_us_min(&collection->id);

  /* Optionally add to parent collection. */
  if (collection_parent) {
    collection_child_add(bmain, collection_parent, collection, nullptr, 0, true);
    collection->color_tag = collection_parent->color_tag;
  }

  return collection;
}

Collection *BKE_collection_add(Main *bmain, Collection *collection_parent, const char *name_custom)
{
  Collection *collection = collection_add(bmain, collection_parent, name_custom);
  BKE_main_collection_sync(bmain);
  return collection;
}

void BKE_collection_add_from_object(Main *bmain,
                                    Scene *scene,
                                    const Object *ob_src,
                                    Collection *collection_dst)
{
  bool is_instantiated = false;

  FOREACH_SCENE_COLLECTION_BEGIN (scene, collection) {
    if (!ID_IS_LINKED(collection) && !ID_IS_OVERRIDABLE_LIBRARY(collection) &&
        BKE_collection_has_object(collection, ob_src))
    {
      collection_child_add(bmain, collection, collection_dst, nullptr, 0, true);
      is_instantiated = true;
    }
  }
  FOREACH_SCENE_COLLECTION_END;

  if (!is_instantiated) {
    collection_child_add(bmain, scene->master_collection, collection_dst, nullptr, 0, true);
  }

  BKE_main_collection_sync(bmain);
}

void BKE_collection_add_from_collection(Main *bmain,
                                        Scene *scene,
                                        Collection *collection_src,
                                        Collection *collection_dst)
{
  bool is_instantiated = false;

  FOREACH_SCENE_COLLECTION_BEGIN (scene, collection) {
    if (BKE_collection_is_content_editable(collection) &&
        BKE_collection_child_find(collection, collection_src))
    {
      collection_child_add(bmain, collection, collection_dst, nullptr, 0, true);
      is_instantiated = true;
    }
    else if (!is_instantiated && BKE_collection_child_find(collection, collection_dst)) {
      /* If given collection_dst is already instantiated in scene, even if its 'model'
       * collection_src one is not, do not add it to master scene collection. */
      is_instantiated = true;
    }
  }
  FOREACH_SCENE_COLLECTION_END;

  if (!is_instantiated) {
    collection_child_add(bmain, scene->master_collection, collection_dst, nullptr, 0, true);
  }

  BKE_main_collection_sync(bmain);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Free and Delete Collection
 * \{ */

void BKE_collection_free_data(Collection *collection)
{
  BKE_libblock_free_data(&collection->id, false);
  collection_free_data(&collection->id);
}

void BKE_collection_exporter_name_set(const ListBaseT<CollectionExport> *exporters,
                                      CollectionExport *data,
                                      const char *newname)
{
  /* Only use the new name if it's not empty. */
  if (newname && newname[0] != '\0') {
    ListBaseT<CollectionExport> list = exporters ? *exporters : BLI_listbase_from_link(data);

    STRNCPY(data->name, newname);
    BLI_uniquename(
        &list, data, newname, '.', offsetof(CollectionExport, name), sizeof(data->name));
  }
}

void BKE_collection_importer_free_data(CollectionImport *data)
{
  if (data->import_properties) {
    IDP_FreeProperty(data->import_properties);
  }

  MEM_delete(data->runtime);
}

void BKE_collection_exporter_free_data(CollectionExport *data)
{
  if (data->export_properties) {
    IDP_FreeProperty(data->export_properties);
  }
  for (const LayoutPanelState &state : data->layout_panel_states.items_mutable()) {
    MEM_delete(state.idname);
    MEM_delete(&state);
  }
}

bool BKE_collection_delete(Main *bmain, Collection *collection, bool hierarchy)
{
  /* Master collection is not real datablock, can't be removed. */
  if (collection->flag & COLLECTION_IS_MASTER) {
    BLI_assert_msg(0, "Scene master collection cannot be deleted");
    return false;
  }

  /* This is being deleted, no need to handle each item.
   * NOTE: While it might seem an advantage to use the hash instead of the list-lookup
   * it is in fact slower because the items are removed in-order,
   * so the list-lookup succeeds on the first test. */
  if (collection->runtime->gobject_hash) {
    MEM_delete(collection->runtime->gobject_hash);
    collection->runtime->gobject_hash = nullptr;
  }

  if (hierarchy) {
    /* Remove child objects. */
    CollectionObject *cob = collection->gobject.first();
    while (cob != nullptr) {
      collection_object_remove_no_gobject_hash(
          bmain, collection, cob, LIB_ID_CREATE_NO_DEG_TAG, true);
      cob = collection->gobject.first();
    }

    /* Delete all child collections recursively. */
    CollectionChild *child = collection->children.first();
    while (child != nullptr) {
      BKE_collection_delete(bmain, child->collection, hierarchy);
      child = collection->children.first();
    }
  }
  else {
    /* Link child collections into parent collection. */
    for (CollectionChild &child : collection->children) {
      for (CollectionParent &cparent : collection->runtime->parents) {
        Collection *parent = cparent.collection;
        collection_child_add(bmain, parent, child.collection, nullptr, 0, true);
      }
    }

    CollectionObject *cob = collection->gobject.first();
    while (cob != nullptr) {
      /* Link child object into parent collections. */
      for (CollectionParent &cparent : collection->runtime->parents) {
        Collection *parent = cparent.collection;
        collection_object_add(bmain, parent, cob->ob, nullptr, 0, true);
      }

      /* Remove child object. */
      collection_object_remove_no_gobject_hash(
          bmain, collection, cob, LIB_ID_CREATE_NO_DEG_TAG, true);
      cob = collection->gobject.first();
    }
  }

  BKE_id_delete(bmain, collection);

  BKE_main_collection_sync(bmain);

  return true;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Collection Copy
 * \{ */

static Collection *collection_duplicate_recursive(Main *bmain,
                                                  Collection *parent,
                                                  Collection *collection_old,
                                                  CollectionChild *child_old,
                                                  const int id_create_flag,
                                                  const eDupli_ID_Flags duplicate_flags,
                                                  const eLibIDDuplicateFlags duplicate_options)
{
  Collection *collection_new;
  bool do_full_process = false;
  const bool is_collection_master = (collection_old->flag & COLLECTION_IS_MASTER) != 0;

  const bool do_objects = (duplicate_flags & USER_DUP_OBJECT) != 0;

  if (is_collection_master) {
    /* We never duplicate master collections here, but we can still deep-copy their objects and
     * collections. */
    BLI_assert(parent == nullptr);
    collection_new = collection_old;
    do_full_process = true;
  }
  else if (collection_old->id.newid == nullptr) {
    collection_new = id_cast<Collection *>(BKE_id_copy_for_duplicate(
        bmain, id_cast<ID *>(collection_old), duplicate_flags, id_create_flag));

    if (collection_new == collection_old) {
      return collection_new;
    }

    do_full_process = true;
  }
  else {
    collection_new = id_cast<Collection *>(collection_old->id.newid);
  }

  /* Optionally add to parent (we always want to do that,
   * even if collection_old had already been duplicated). */
  if (parent != nullptr) {
    if (collection_child_add(bmain,
                             parent,
                             collection_new,
                             child_old ? &child_old->light_linking : nullptr,
                             id_create_flag,
                             true))
    {
      /* Put collection right after existing one.
       * NOTE: Lookup child in the actual parent, as the parent might be different
       * one when duplicating collection in a linked parent. */
      CollectionChild *child = BKE_collection_child_find(parent, collection_old);
      CollectionChild *child_new = BKE_collection_child_find(parent, collection_new);

      if (child && child_new) {
        BLI_remlink(&parent->children, child_new);
        BLI_insertlinkafter(&parent->children, child, child_new);
      }
    }
  }

  /* If we are not doing any kind of deep-copy, we can return immediately.
   * False do_full_process means collection_old had already been duplicated,
   * no need to redo some deep-copy on it. */
  if (!do_full_process) {
    return collection_new;
  }

  if (do_objects) {
    /* We need to first duplicate the objects in a separate loop, to support the master collection
     * case, where both old and new collections are the same.
     * Otherwise, depending on naming scheme and sorting, we may end up duplicating the new objects
     * we just added, in some infinite loop. */
    for (CollectionObject &cob : collection_old->gobject) {
      Object *ob_old = cob.ob;

      if (ob_old->id.newid == nullptr) {
        BKE_object_duplicate(
            bmain, ob_old, duplicate_flags, duplicate_options | LIB_ID_DUPLICATE_IS_SUBPROCESS);
      }
    }

    /* We can loop on collection_old's objects, but have to consider it mutable because with master
     * collections collection_old and collection_new are the same data here. */
    for (CollectionObject &cob : collection_old->gobject.items_mutable()) {
      Object *ob_old = cob.ob;
      Object *ob_new = id_cast<Object *>(ob_old->id.newid);

      /* New object can be nullptr in master collection case, since new and old objects are in same
       * collection. */
      if (ELEM(ob_new, ob_old, nullptr)) {
        continue;
      }

      collection_object_add(
          bmain, collection_new, ob_new, &cob.light_linking, id_create_flag, true);
      collection_object_remove(bmain, collection_new, ob_old, id_create_flag, false);
    }
  }

  /* We can loop on collection_old's children,
   * that list is currently identical the collection_new' children, and won't be changed here. */
  for (CollectionChild &child_iter : collection_old->children.items_mutable()) {
    Collection *child_collection_old = child_iter.collection;

    Collection *child_collection_new = collection_duplicate_recursive(bmain,
                                                                      collection_new,
                                                                      child_collection_old,
                                                                      &child_iter,
                                                                      id_create_flag,
                                                                      duplicate_flags,
                                                                      duplicate_options);
    if (child_collection_new != child_collection_old) {
      collection_child_remove(bmain, collection_new, child_collection_old, id_create_flag);
    }
  }

  return collection_new;
}

Collection *BKE_collection_duplicate(Main *bmain,
                                     Collection *parent,
                                     CollectionChild *child_old,
                                     Collection *collection,
                                     eDupli_ID_Flags duplicate_flags,
                                     /*eLibIDDuplicateFlags*/ uint duplicate_options)
{
  const bool is_subprocess = (duplicate_options & LIB_ID_DUPLICATE_IS_SUBPROCESS) != 0;
  const bool is_root_id = (duplicate_options & LIB_ID_DUPLICATE_IS_ROOT_ID) != 0;
  const int id_create_flag = (collection->id.tag & ID_TAG_NO_MAIN) ? LIB_ID_CREATE_NO_MAIN : 0;

  if (!is_subprocess) {
    BKE_main_id_newptr_and_tag_clear(bmain);
  }
  if (is_root_id) {
    /* In case root duplicated ID is linked, assume we want to get a local copy of it and duplicate
     * all expected linked data. */
    if (ID_IS_LINKED(collection)) {
      duplicate_flags |= USER_DUP_LINKED_ID;
    }
    duplicate_options &= ~LIB_ID_DUPLICATE_IS_ROOT_ID;
  }

  Collection *collection_new = collection_duplicate_recursive(
      bmain,
      parent,
      collection,
      child_old,
      id_create_flag,
      duplicate_flags,
      eLibIDDuplicateFlags(duplicate_options));

  if (!is_subprocess) {
    /* `collection_duplicate_recursive` will also tag our 'root' collection, which is not required
     * unless its duplication is a sub-process of another one. */
    collection_new->id.tag &= ~ID_TAG_NEW;

    /* This code will follow into all ID links using an ID tagged with ID_TAG_NEW. */
    /* Unfortunate, but with some types (e.g. meshes), an object is considered in Edit mode if its
     * obdata contains edit mode runtime data. This can be the case of all newly duplicated
     * objects, as even though duplicate code move the object back in Object mode, they are still
     * using the original obdata ID, leading to them being falsely detected as being in Edit mode,
     * and therefore not remapping their obdata to the newly duplicated one.
     * See #139715. */
    BKE_libblock_relink_to_newid(
        bmain, &collection_new->id, ID_REMAP_FORCE_OBDATA_IN_EDITMODE | ID_REMAP_SKIP_USER_CLEAR);

#ifndef NDEBUG
    /* Call to `BKE_libblock_relink_to_newid` above is supposed to have cleared all those flags. */
    ID *id_iter;
    FOREACH_MAIN_ID_BEGIN (bmain, id_iter) {
      if (id_iter->tag & ID_TAG_NEW) {
        BLI_assert((id_iter->tag & ID_TAG_NEW) == 0);
      }
    }
    FOREACH_MAIN_ID_END;
#endif

    /* Cleanup. */
    BKE_main_id_newptr_and_tag_clear(bmain);

    BKE_main_collection_sync(bmain);
  }

  return collection_new;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Collection Naming
 * \{ */

void BKE_collection_new_name_get(Collection *collection_parent, char r_name[MAX_ID_NAME - 2])
{
  const size_t name_maxncpy = MAX_ID_NAME - 2;
  if (!collection_parent) {
    BLI_strncpy_utf8(r_name, DATA_("Collection"), name_maxncpy);
  }
  else if (collection_parent->flag & COLLECTION_IS_MASTER) {
    BLI_snprintf_utf8(
        r_name, name_maxncpy, DATA_("Collection %d"), collection_parent->children.count() + 1);
  }
  else {
    const int number = collection_parent->children.count() + 1;
    const int digits = integer_digits_i(number);
    const size_t name_part_maxncpy = name_maxncpy - (1 + digits);
    const size_t name_part_len = BLI_strncpy_utf8_rlen(
        r_name, collection_parent->id.name + 2, name_part_maxncpy);
    BLI_snprintf(r_name + name_part_len, name_maxncpy - name_part_len, " %d", number);
  }
}

const char *BKE_collection_ui_name_get(Collection *collection)
{
  if (collection->flag & COLLECTION_IS_MASTER) {
    return IFACE_("Scene Collection");
  }

  return collection->id.name + 2;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Object List Cache
 * \{ */

static void collection_object_cache_fill(ListBaseT<Base> *lb,
                                         Collection *collection,
                                         int parent_restrict,
                                         bool with_instances)
{
  int child_restrict = collection->flag | parent_restrict;

  for (CollectionObject &cob : collection->gobject) {
    Base *base = static_cast<Base *>(BLI_findptr(lb, cob.ob, offsetof(Base, object)));

    if (base == nullptr) {
      base = MEM_new<Base>("Object Base");
      base->object = cob.ob;
      BLI_addtail(lb, base);
      if (with_instances && cob.ob->instance_collection) {
        collection_object_cache_fill(
            lb, cob.ob->instance_collection, child_restrict, with_instances);
      }
    }

    /* Only collection flags are checked here currently, object restrict flag is checked
     * in FOREACH_COLLECTION_VISIBLE_OBJECT_RECURSIVE_BEGIN since it can be animated
     * without updating the cache. */
    if ((child_restrict & COLLECTION_HIDE_VIEWPORT) == 0) {
      base->flag |= BASE_ENABLED_VIEWPORT;
    }
    if ((child_restrict & COLLECTION_HIDE_RENDER) == 0) {
      base->flag |= BASE_ENABLED_RENDER;
    }
  }

  for (CollectionChild &child : collection->children) {
    collection_object_cache_fill(lb, child.collection, child_restrict, with_instances);
  }
}

ListBaseT<Base> BKE_collection_object_cache_get(Collection *collection)
{
  if (!(collection->flag & COLLECTION_HAS_OBJECT_CACHE)) {
    static Mutex cache_lock;

    std::scoped_lock lock(cache_lock);
    if (!(collection->flag & COLLECTION_HAS_OBJECT_CACHE)) {
      collection_object_cache_fill(&collection->runtime->object_cache, collection, 0, false);
      collection->flag |= COLLECTION_HAS_OBJECT_CACHE;
    }
  }

  return collection->runtime->object_cache;
}

ListBaseT<Base> BKE_collection_object_cache_instanced_get(Collection *collection)
{
  if (!(collection->flag & COLLECTION_HAS_OBJECT_CACHE_INSTANCED)) {
    static Mutex cache_lock;

    std::scoped_lock lock(cache_lock);
    if (!(collection->flag & COLLECTION_HAS_OBJECT_CACHE_INSTANCED)) {
      collection_object_cache_fill(
          &collection->runtime->object_cache_instanced, collection, 0, true);
      collection->flag |= COLLECTION_HAS_OBJECT_CACHE_INSTANCED;
    }
  }

  return collection->runtime->object_cache_instanced;
}

static void collection_object_cache_free(const Main *bmain,
                                         Collection *collection,
                                         const int id_create_flag,
                                         const uint id_recalc_flag)
{
  collection->flag &= ~(COLLECTION_HAS_OBJECT_CACHE | COLLECTION_HAS_OBJECT_CACHE_INSTANCED);
  collection->runtime->object_cache.free_no_destruct();
  collection->runtime->object_cache_instanced.free_no_destruct();
  collection->runtime->shown_generation = 0; /* Angelo: its objects or children changed. */

  /* Although it may seem abusive to call depsgraph updates from this utility function,
   * it is called from any code-path modifying the collections hierarchy and/or their objects.
   * Including the reversed-hierarchy walked by #collection_object_cache_free_parent_recursive.
   *
   * Plus, the main reason to tag the hierarchy of parents for deg update is because their object
   * caches are being freed.
   *
   * Having this code here avoids the need for another utility tagging function processing the
   * parent hierarchy as well. */
  if (id_recalc_flag && (id_create_flag & (LIB_ID_CREATE_NO_MAIN | LIB_ID_CREATE_NO_DEG_TAG)) == 0)
  {
    BLI_assert(bmain != nullptr);
    DEG_id_tag_update_ex(const_cast<Main *>(bmain), &collection->id, id_recalc_flag);
  }
}

/** Utils to recursively tag the parent hierarchy of a collection, matching the   */
static void collection_object_cache_free_parent_recursive(const Main *bmain,
                                                          Collection *collection,
                                                          const int id_create_flag,
                                                          const uint id_recalc_flag)
{
  collection_object_cache_free(bmain, collection, id_create_flag, id_recalc_flag);

  /* Clear cache in all parents recursively, since those are affected by changes as well. */
  for (CollectionParent &parent : collection->runtime->parents) {
    /* In theory there should be no nullptr pointer here. However, this code can be called from
     * non-valid temporary states (e.g. indirectly from #BKE_collections_object_remove_invalids
     * as part of ID remapping process). */
    if (parent.collection == nullptr) {
      continue;
    }
    collection_object_cache_free_parent_recursive(
        bmain, parent.collection, id_create_flag, id_recalc_flag);
  }
}

void BKE_collection_object_cache_free(const Main *bmain,
                                      Collection *collection,
                                      const int id_create_flag)
{
  BLI_assert(collection != nullptr);
  collection_object_cache_free_parent_recursive(
      bmain, collection, id_create_flag, ID_RECALC_HIERARCHY | ID_RECALC_GEOMETRY);
}

void BKE_main_collections_object_cache_free(const Main *bmain)
{
  for (Scene *scene = bmain->scenes.first(); scene != nullptr;
       scene = static_cast<Scene *>(scene->id.next))
  {
    collection_object_cache_free(
        bmain, scene->master_collection, 0, ID_RECALC_HIERARCHY | ID_RECALC_GEOMETRY);
  }

  for (Collection *collection = bmain->collections.first(); collection != nullptr;
       collection = static_cast<Collection *>(collection->id.next))
  {
    collection_object_cache_free(bmain, collection, 0, ID_RECALC_HIERARCHY | ID_RECALC_GEOMETRY);
  }
}

Base *BKE_collection_or_layer_objects(const Main &bmain,
                                      const Scene *scene,
                                      ViewLayer *view_layer,
                                      Collection *collection)
{
  if (collection) {
    return BKE_collection_object_cache_get(collection).first();
  }
  BKE_view_layer_synced_ensure(bmain, scene, view_layer);
  return BKE_view_layer_object_bases_get(view_layer)->first();
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Scene Master Collection
 * \{ */

Collection *BKE_collection_master_add(Scene *scene)
{
  BLI_assert(scene != nullptr && scene->master_collection == nullptr);

  /* Not an actual datablock, but owned by scene. */
  Collection *master_collection = static_cast<Collection *>(BKE_libblock_alloc_in_lib(
      nullptr, scene->id.lib, ID_GR, BKE_SCENE_COLLECTION_NAME, LIB_ID_CREATE_NO_MAIN));
  master_collection->id.flag |= ID_FLAG_EMBEDDED_DATA;
  master_collection->owner_id = &scene->id;
  master_collection->flag |= COLLECTION_IS_MASTER;
  master_collection->color_tag = COLLECTION_COLOR_NONE;

  BLI_assert(scene->id.lib == master_collection->id.lib);
  master_collection->runtime = MEM_new<bke::CollectionRuntime>(__func__);

  return master_collection;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Cyclic Checks
 * \{ */

bool BKE_collection_object_cyclic_check(Main * /*bmain*/, Object *object, Collection *collection)
{
  /* Angelo: complete, as #collection_object_add refuses it: the object's instance collection
   * shows `collection` through child collections or nested instancers at any depth. The tag walk
   * this replaces compared instanced collections only, so a child collection path was missed. */
  return object->instance_collection && collection_shows(object->instance_collection, collection);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Collection Object Membership
 * \{ */

bool BKE_collection_has_object(Collection *collection, const Object *ob)
{
  if (ELEM(nullptr, collection, ob)) {
    return false;
  }
  collection_gobject_hash_ensure(collection);
  return collection->runtime->gobject_hash->contains(ob);
}

bool BKE_collection_has_object_recursive(Collection *collection, Object *ob)
{
  if (ELEM(nullptr, collection, ob)) {
    return false;
  }

  const ListBaseT<Base> objects = BKE_collection_object_cache_get(collection);
  return BLI_findptr(&objects, ob, offsetof(Base, object));
}

bool BKE_collection_has_object_recursive_instanced(Collection *collection, Object *ob)
{
  if (ELEM(nullptr, collection, ob)) {
    return false;
  }

  const ListBaseT<Base> objects = BKE_collection_object_cache_instanced_get(collection);
  return BLI_findptr(&objects, ob, offsetof(Base, object));
}

bool BKE_collection_has_object_recursive_instanced_orig_id(Collection *collection_eval,
                                                           Object *object_eval)
{
  BLI_assert(collection_eval->id.tag & ID_TAG_COPIED_ON_EVAL);
  const Object *ob_orig = DEG_get_original(object_eval);
  const ListBaseT<Base> objects = BKE_collection_object_cache_instanced_get(collection_eval);
  for (Base &base : objects) {
    if (DEG_get_original(base.object) == ob_orig) {
      return true;
    }
  }
  return false;
}

bool BKE_collection_contains_geometry_recursive(const Collection *collection)
{
  for (CollectionObject &col_ob : collection->gobject) {
    if (col_ob.ob->visibility_flag & OB_HIDE_RENDER) {
      continue;
    }
    if (DEG_object_has_geometry_component(col_ob.ob)) {
      return true;
    }
  }

  for (CollectionChild &child_col : collection->children) {
    if (child_col.collection->flag & COLLECTION_HIDE_RENDER) {
      continue;
    }
    if (BKE_collection_contains_geometry_recursive(child_col.collection)) {
      return true;
    }
  }

  return false;
}

static Collection *collection_next_find(Main *bmain, Scene *scene, Collection *collection)
{
  if (scene && collection == scene->master_collection) {
    return bmain->collections.first();
  }

  return static_cast<Collection *>(collection->id.next);
}

Collection *BKE_collection_object_find(Main *bmain,
                                       Scene *scene,
                                       Collection *collection,
                                       Object *ob)
{
  if (collection) {
    collection = collection_next_find(bmain, scene, collection);
  }
  else if (scene) {
    collection = scene->master_collection;
  }
  else {
    collection = bmain->collections.first();
  }

  while (collection) {
    if (BKE_collection_has_object(collection, ob)) {
      return collection;
    }
    collection = collection_next_find(bmain, scene, collection);
  }
  return nullptr;
}

bool BKE_collection_is_empty(const Collection *collection)
{
  return collection->gobject.is_empty() && collection->children.is_empty();
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Collection Objects
 * \{ */

static void collection_gobject_assert_internal_consistency(Collection *collection,
                                                           const bool do_extensive_check);

static CollectionObjectMap *collection_gobject_hash_alloc(const Collection *collection)
{
  auto *gobject_hash = MEM_new<CollectionObjectMap>(__func__);
  gobject_hash->reserve(collection->gobject.count());
  return gobject_hash;
}

static void collection_gobject_hash_create(Collection *collection)
{
  CollectionObjectMap *gobject_hash = collection_gobject_hash_alloc(collection);
  for (CollectionObject &cob : collection->gobject) {
    if (cob.ob == nullptr) [[unlikely]] {
      BLI_assert(collection->runtime->tag & COLLECTION_TAG_COLLECTION_OBJECT_DIRTY);
      continue;
    }
    /* Do not overwrite an already existing entry. */
    if (!gobject_hash->add(cob.ob, &cob)) {
      BLI_assert(collection->runtime->tag & COLLECTION_TAG_COLLECTION_OBJECT_DIRTY);
    }
  }
  collection->runtime->gobject_hash = gobject_hash;
}

static void collection_gobject_hash_ensure(Collection *collection)
{
  if (collection->runtime->gobject_hash) {
#ifdef USE_DEBUG_EXTRA_GOBJECT_ASSERT
    collection_gobject_assert_internal_consistency(collection, true);
#endif
    return;
  }

  collection_gobject_hash_create(collection);

  collection_gobject_assert_internal_consistency(collection, true);
}

/**
 * Angelo: give back the user a repaired link held, as #CollectionRepairUsers says (the remapping
 * that made the link counted it as ID remapping counts users: IDs outside Main only when forced).
 */
static void collection_repair_user_give_back(ID *id, const CollectionRepairUsers users)
{
  if (id == nullptr || users == CollectionRepairUsers::Keep) {
    return;
  }
  if (users == CollectionRepairUsers::GiveBackForced || (id->tag & ID_TAG_NO_MAIN) == 0) {
    id_us_min(id);
  }
}

/**
 * Similar to #collection_gobject_hash_ensure/#collection_gobject_hash_create, but does fix
 * inconsistencies in the collection objects list. A freed duplicate's user is given back as
 * \a users says.
 */
static void collection_gobject_hash_ensure_fix(Main *bmain,
                                               Collection *collection,
                                               const CollectionRepairUsers users)
{
  bool changed = false;

  if ((collection->runtime->tag & COLLECTION_TAG_COLLECTION_OBJECT_DIRTY) == 0) {
#ifdef USE_DEBUG_EXTRA_GOBJECT_ASSERT
    collection_gobject_assert_internal_consistency(collection, true);
#endif
    return;
  }

  CollectionObjectMap *gobject_hash = collection->runtime->gobject_hash;
  if (gobject_hash) {
    gobject_hash->clear_and_keep_capacity();
  }
  else {
    collection->runtime->gobject_hash = gobject_hash = collection_gobject_hash_alloc(collection);
  }

  for (CollectionObject &cob : collection->gobject.items_mutable()) {
    if (cob.ob == nullptr) {
      BLI_freelinkN(&collection->gobject, &cob);
      changed = true;
      continue;
    }

    if (!gobject_hash->add(cob.ob, &cob)) {
      collection_repair_user_give_back(&cob.ob->id, users);
      BLI_freelinkN(&collection->gobject, &cob);
      changed = true;
      continue;
    }
  }

  if (changed) {
    BKE_collection_object_cache_free(bmain, collection, 0);
  }

  collection->runtime->tag &= ~COLLECTION_TAG_COLLECTION_OBJECT_DIRTY;
  collection_gobject_assert_internal_consistency(collection, true);
}

/**
 * Update the collections object hash, removing `ob_old`, inserting `cob->ob` as the new key.
 *
 * \note This function is called from #IDTypeInfo::foreach_id callback,
 * and a difference of Object pointers is only expected in case ID remapping is happening.
 * This code is the only are in Blender allowed to (temporarily) leave the #CollectionObject list
 * in an inconsistent/invalid state (with nullptr object pointers, or duplicates of
 * #CollectionObjects). If such invalid cases are encountered,
 * it will tag the collection objects list as dirty.
 *
 * \param ob_old: The existing key to `cob` in the hash, not removed when nullptr.
 * \param cob: The `cob->ob` is to be used as the new key,
 * when nullptr it's not added back into the hash.
 */
static void collection_gobject_hash_update_object(Collection *collection,
                                                  Object *ob_old,
                                                  CollectionObject *cob)
{
  if (ob_old == cob->ob) {
    return;
  }

  if (ob_old) {
    CollectionObject *cob_old = collection->runtime->gobject_hash->pop_default(ob_old, nullptr);
    if (cob_old != cob) {
      /* Old object already removed from the #GHash. */
      collection->runtime->tag |= COLLECTION_TAG_COLLECTION_OBJECT_DIRTY;
    }
  }

  if (cob->ob) {
    /* Angelo: `Map::add` returns false when the key is already there, the opposite of the
     * `BLI_ghash_ensure_p` call it replaced (upstream d3c650aa17d inverted this test). */
    if (!collection->runtime->gobject_hash->add(cob->ob, cob)) {
      /* Duplicate #CollectionObject entries. */
      collection->runtime->tag |= COLLECTION_TAG_COLLECTION_OBJECT_DIRTY;
    }
  }
  else {
    /* #CollectionObject with nullptr object pointer. */
    collection->runtime->tag |= COLLECTION_TAG_COLLECTION_OBJECT_DIRTY;
  }
}

/**
 * Validate the integrity of the collection's #CollectionObject list, and of its mapping.
 *
 * Simple test is very fast, as it only checks that the 'dirty' tag for collection's objects is not
 * set.
 *
 * The extensive check is expensive. This should not be done from within loops over collections
 * items, or from low-level operations that can be assumed safe (like adding or removing an object
 * from a collection). It ensures that:
 * - There is a `gobject_hash` mapping.
 * - There is no nullptr-object #CollectionObject items.
 * - there is no duplicate #CollectionObject items (two or more referencing the same Object).
 */
static void collection_gobject_assert_internal_consistency(Collection *collection,
                                                           const bool do_extensive_check)
{
  BLI_assert((collection->runtime->tag & COLLECTION_TAG_COLLECTION_OBJECT_DIRTY) == 0);
  if (!do_extensive_check) {
    return;
  }

  if (collection->runtime->gobject_hash == nullptr) {
    /* NOTE: If the `ghash` does not exist yet, it's creation will assert on errors,
     * so in theory the second loop below could be skipped. */
    collection_gobject_hash_create(collection);
  }
#ifndef NDEBUG
  CollectionObjectMap *gobject_hash = collection->runtime->gobject_hash;
  for (CollectionObject &cob : collection->gobject) {
    BLI_assert(cob.ob != nullptr);
    /* If there are more than one #CollectionObject for the same object,
     * at most one of them will pass this test. */
    BLI_assert(gobject_hash->lookup_default(cob.ob, nullptr) == &cob);
  }
#endif
}

/**
 * Check if a collection is editable, i.e. if its lists of objects and sub-collections can be
 * modified.
 *
 * \note LibOverride collections are currently not editable in that sense.
 * \note If a view layer is given, then the collection must also belong to it and not be excluded
 * from it to be considered as editable.
 */
static bool collection_is_editable_in_viewlayer(const ViewLayer *view_layer,
                                                Collection *collection,
                                                bool &r_is_in_viewlayer)
{
  LayerCollection *layer_collection = view_layer ?
                                          BKE_layer_collection_first_from_scene_collection(
                                              view_layer, collection) :
                                          nullptr;
  r_is_in_viewlayer = layer_collection != nullptr;

  if (!BKE_collection_is_content_editable(collection)) {
    return false;
  }
  if (!view_layer) {
    return true;
  }

  if (!layer_collection) {
    return false;
  }
  if (layer_collection->flag & LAYER_COLLECTION_EXCLUDE) {
    return false;
  }
  return true;
}

Collection *BKE_collection_parent_editable_find_recursive(const ViewLayer *view_layer,
                                                          Collection *collection)
{
  bool is_in_viewlayer = false;
  if (collection_is_editable_in_viewlayer(view_layer, collection, is_in_viewlayer)) {
    return collection;
  }
  if (view_layer && !is_in_viewlayer) {
    /* In case the collection is not in given view_layer, there is no point in searching in its
     * ancestors either. */
    return nullptr;
  }

  if (collection->flag & COLLECTION_IS_MASTER) {
    return nullptr;
  }

  for (CollectionParent &collection_parent : collection->runtime->parents) {
    Collection *editable_collection = BKE_collection_parent_editable_find_recursive(
        view_layer, collection_parent.collection);
    if (editable_collection) {
      return editable_collection;
    }
  }

  return nullptr;
}

CollectionObject *BKE_collection_object_find_in(const Collection &collection, const Object &ob)
{
  collection_gobject_hash_ensure(const_cast<Collection *>(&collection));
  return collection.runtime->gobject_hash->lookup_default(&ob, nullptr);
}

void BKE_collection_object_parented_sort_index_reset(Main &bmain, Object &ob)
{
  Collection *collection = nullptr;
  while ((collection = BKE_collection_object_find(&bmain, nullptr, collection, &ob))) {
    CollectionObject *cob = BKE_collection_object_find_in(*collection, ob);
    if (cob != nullptr) {
      cob->parented_sort_index = -1;
    }
  }
}

void BKE_collection_object_parent_clear_sort_index_reset(Main &bmain, Object &ob)
{
  Collection *collection = nullptr;
  while ((collection = BKE_collection_object_find(&bmain, nullptr, collection, &ob))) {
    CollectionObject *cob = BKE_collection_object_find_in(*collection, ob);
    if (cob != nullptr) {
      cob->parented_sort_index = -1;
      if (ob.parent != nullptr) {
        for (Object *parent_iter = ob.parent; parent_iter != nullptr;
             parent_iter = parent_iter->parent)
        {
          if (BKE_collection_object_find_in(*collection, *parent_iter) != nullptr) {
            cob->sort_index = -1;
            break;
          }
        }
      }
    }
  }
}

static bool collection_object_add(Main *bmain,
                                  Collection *collection,
                                  Object *ob,
                                  CollectionLightLinking *light_linking,
                                  const int id_create_flag,
                                  const bool add_us,
                                  const bool check_cycle)
{
  /* Cyclic dependency check. Angelo: through nested instancers too (#collection_shows). */
  if (check_cycle && ob->instance_collection &&
      collection_shows(ob->instance_collection, collection))
  {
    return false;
  }

  collection_gobject_hash_ensure(collection);

  bool newly_added = false;
  CollectionObject *cob = collection->runtime->gobject_hash->lookup_or_add_cb(ob, [&]() {
    newly_added = true;
    return MEM_new<CollectionObject>("collection_object_add");
  });
  if (!newly_added) {
    return false;
  }

  cob->ob = ob;
  if (light_linking) {
    cob->light_linking = *light_linking;
  }
  BLI_addtail(&collection->gobject, cob);
  BKE_collection_object_cache_free(bmain, collection, id_create_flag);

  if (add_us && (id_create_flag & LIB_ID_CREATE_NO_USER_REFCOUNT) == 0) {
    id_us_plus(&ob->id);
  }

  if ((id_create_flag & LIB_ID_CREATE_NO_MAIN) == 0) {
    BKE_rigidbody_main_collection_object_add(bmain, collection, ob);
  }

  return true;
}

/**
 * A version of #collection_object_remove that does not handle `collection->runtime->gobject_hash`,
 * Either the caller must have removed the object from the hash or the hash may be nullptr.
 */
static void collection_object_remove_no_gobject_hash(Main *bmain,
                                                     Collection *collection,
                                                     CollectionObject *cob,
                                                     const int id_create_flag,
                                                     const bool free_us)
{
  Object *ob = cob->ob;
  BLI_freelinkN(&collection->gobject, cob);
  BKE_collection_object_cache_free(bmain, collection, id_create_flag);

  if (free_us) {
    BKE_id_free_us(bmain, ob);
  }
  else {
    id_us_min(&ob->id);
  }
}

static bool collection_object_remove(
    Main *bmain, Collection *collection, Object *ob, const int id_create_flag, const bool free_us)
{
  collection_gobject_hash_ensure(collection);
  CollectionObject *cob = collection->runtime->gobject_hash->pop_default(ob, nullptr);
  if (cob == nullptr) {
    return false;
  }
  collection_object_remove_no_gobject_hash(bmain, collection, cob, id_create_flag, free_us);
  return true;
}

bool BKE_collection_is_content_editable(const Collection *collection, std::string *r_reason)
{
  if (ID_IS_OVERRIDE_LIBRARY(collection)) {
    if (r_reason) {
      *r_reason = fmt::format(fmt::runtime(RPT_("Collection '{}' is overridden.")),
                              collection->id.name + 2);
    }
    return false;
  }

  if (!ID_IS_EDITABLE(collection)) {
    if (r_reason) {
      *r_reason = fmt::format(fmt::runtime(RPT_("Collection '{}' is linked.")),
                              collection->id.name + 2);
    }
    return false;
  }

  if (collection->importer != nullptr) {
    if (r_reason) {
      *r_reason = fmt::format(
          fmt::runtime(RPT_("Collection '{}' belongs to a collection importer.")),
          collection->id.name + 2);
    }
    return false;
  }

  return true;
}

CollectionImport *BKE_collection_importer_add(Collection *collection, const char *idname)
{
  /* Add a new #CollectionExport item to our handler list and fill it with #FileHandlerType
   * information. Also load in the operator's properties now as well. */
  CollectionImport *data = MEM_new<CollectionImport>("CollectionImport");
  STRNCPY(data->fh_idname, idname);

  IDPropertyTemplate val{};
  data->import_properties = IDP_New(IDP_GROUP, &val, "import_properties");
  data->flag |= IO_HANDLER_PANEL_OPEN;

  data->runtime = MEM_new<bke::CollectionImportRuntime>("CollectionImportRuntime");

  collection->importer = data;

  return data;
}

CollectionExport *BKE_collection_exporter_add(Collection *collection, char *idname, char *label)
{
  /* Add a new #CollectionExport item to our handler list and fill it with #FileHandlerType
   * information. Also load in the operator's properties now as well. */
  CollectionExport *data = MEM_new<CollectionExport>("CollectionExport");
  STRNCPY(data->fh_idname, idname);

  BKE_collection_exporter_name_set(&collection->exporters, data, label);

  IDPropertyTemplate val{};
  data->export_properties = IDP_New(IDP_GROUP, &val, "export_properties");
  data->flag |= IO_HANDLER_PANEL_OPEN;

  BLI_addtail(&collection->exporters, data);
  collection->active_exporter_index = collection->exporters.count() - 1;

  if (BLI_angelo_agent_origin_active()) {
    BLI_angelo_propagate_property_provenance(
        0, collection->id.session_uid, "CollectionExport", "filepath");
    BLI_angelo_propagate_property_provenance(
        0, collection->id.session_uid, "CollectionExport", "directory");
  }

  return data;
}

void BKE_collection_exporter_remove(Collection *collection, CollectionExport *data)
{
  ListBaseT<CollectionExport> *exporters = &collection->exporters;
  BLI_remlink(exporters, data);
  BKE_collection_exporter_free_data(data);

  MEM_delete(data);

  const int count = exporters->count();
  const int new_index = count == 0 ? 0 : std::min(collection->active_exporter_index, count - 1);
  collection->active_exporter_index = new_index;
}

bool BKE_collection_exporter_move(Collection *collection, const int from, const int to)
{
  if (from == to) {
    return false;
  }

  return BLI_listbase_move_index(&collection->exporters, from, to);
}

static void collection_importer_copy(Collection *collection, const CollectionImport *data)
{
  CollectionImport *new_data = MEM_new<CollectionImport>("CollectionImport");
  STRNCPY(new_data->fh_idname, data->fh_idname);
  new_data->import_properties = IDP_CopyProperty(data->import_properties);
  new_data->flag = data->flag;
  new_data->runtime = MEM_new<bke::CollectionImportRuntime>("CollectionImportRuntime");
  new_data->runtime->archive_library = data->runtime->archive_library;
  collection->importer = new_data;
}

static void collection_exporter_copy(Collection *collection, CollectionExport *data)
{
  CollectionExport *new_data = MEM_new<CollectionExport>("CollectionExport");
  STRNCPY(new_data->fh_idname, data->fh_idname);
  new_data->export_properties = IDP_CopyProperty(data->export_properties);
  new_data->flag = data->flag;

  /* Clear the `filepath` property. */
  IDProperty *filepath = IDP_GetPropertyFromGroup(new_data->export_properties, "filepath");
  if (filepath) {
    IDP_AssignString(filepath, "");
  }
  for (LayoutPanelState &state : data->layout_panel_states) {
    LayoutPanelState *new_state = MEM_new<LayoutPanelState>(__func__, state);
    new_state->idname = BLI_strdup(state.idname);
    BLI_addtail(&new_data->layout_panel_states, new_state);
  }
  BLI_addtail(&collection->exporters, new_data);
}

bool BKE_collection_object_add_notest(Main *bmain, Collection *collection, Object *ob)
{
  if (ob == nullptr) {
    return false;
  }

  /* Only case where this pointer can be nullptr is when scene itself is linked, this case should
   * never be reached. */
  BLI_assert(collection != nullptr);
  if (collection == nullptr) {
    return false;
  }

  const int id_create_flag = (collection->id.tag & ID_TAG_NO_MAIN) ? LIB_ID_CREATE_NO_MAIN : 0;
  if (!collection_object_add(bmain, collection, ob, nullptr, id_create_flag, true)) {
    return false;
  }

  if (BKE_collection_is_in_scene(collection)) {
    BKE_main_collection_sync(bmain);
  }

  return true;
}

bool BKE_collection_object_add(Main *bmain, Collection *collection, Object *ob)
{
  return BKE_collection_viewlayer_object_add(bmain, nullptr, collection, ob);
}

bool BKE_collection_viewlayer_object_add(Main *bmain,
                                         const ViewLayer *view_layer,
                                         Collection *collection,
                                         Object *ob)
{
  if (collection == nullptr) {
    return false;
  }

  collection = BKE_collection_parent_editable_find_recursive(view_layer, collection);

  if (collection == nullptr) {
    return false;
  }

  return BKE_collection_object_add_notest(bmain, collection, ob);
}

void BKE_collection_object_add_from(Main *bmain, Scene *scene, Object *ob_src, Object *ob_dst)
{
  bool is_instantiated = false;

  FOREACH_SCENE_COLLECTION_BEGIN (scene, collection) {
    if (BKE_collection_is_content_editable(collection) &&
        BKE_collection_has_object(collection, ob_src))
    {
      /* Angelo: count only a collection that holds the object afterwards. The instancing cycle
       * guard can refuse one, and a caller then finds no base for an object it was told was
       * placed. */
      collection_object_add(bmain, collection, ob_dst, nullptr, 0, true);
      is_instantiated |= BKE_collection_has_object(collection, ob_dst);
    }
  }
  FOREACH_SCENE_COLLECTION_END;

  if (!is_instantiated) {
    /* In case we could not find any non-linked collections in which instantiate our ob_dst,
     * fall back to scene's master collection... Angelo: no collection contains the master
     * collection, so no instancer reaches it and the cycle guard never refuses this add. */
    collection_object_add(bmain, scene->master_collection, ob_dst, nullptr, 0, true);
  }

  BKE_main_collection_sync(bmain);
}

bool BKE_collection_object_remove(Main *bmain,
                                  Collection *collection,
                                  Object *ob,
                                  const bool free_us)
{
  if (ELEM(nullptr, collection, ob)) {
    return false;
  }

  const int id_create_flag = (collection->id.tag & ID_TAG_NO_MAIN) ? LIB_ID_CREATE_NO_MAIN : 0;
  if (!collection_object_remove(bmain, collection, ob, id_create_flag, free_us)) {
    return false;
  }

  if (BKE_collection_is_in_scene(collection)) {
    BKE_main_collection_sync(bmain);
  }

  return true;
}

bool BKE_collection_object_replace(Main *bmain,
                                   Collection *collection,
                                   Object *ob_old,
                                   Object *ob_new)
{
  collection_gobject_hash_ensure(collection);
  CollectionObject *cob;
  cob = collection->runtime->gobject_hash->pop_default(ob_old, nullptr);
  if (cob == nullptr) {
    return false;
  }

  collection->runtime->shown_generation = 0; /* Angelo: its objects change here. */
  if (!collection->runtime->gobject_hash->contains(ob_new)) {
    id_us_min(&cob->ob->id);
    cob->ob = ob_new;
    id_us_plus(&cob->ob->id);

    collection->runtime->gobject_hash->add(cob->ob, cob);
  }
  else {
    collection_object_remove_no_gobject_hash(bmain, collection, cob, 0, false);
  }

  if (BKE_collection_is_in_scene(collection)) {
    BKE_main_collection_sync(bmain);
  }

  return true;
}

/**
 * Remove object from all collections of scene
 * \param collection_skip: Don't remove base from this collection.
 */
static bool scene_collections_object_remove(
    Main *bmain, Scene *scene, Object *ob, const bool free_us, Collection *collection_skip)
{
  bool removed = false;
  const int id_create_flag = (scene->id.tag & ID_TAG_NO_MAIN) ? LIB_ID_CREATE_NO_MAIN : 0;

  /* If given object is removed from all collections in given scene, then it can also be safely
   * removed from rigidbody world for given scene. */
  if (collection_skip == nullptr) {
    BKE_scene_remove_rigidbody_object(bmain, scene, ob, free_us);
  }

  FOREACH_SCENE_COLLECTION_BEGIN (scene, collection) {
    if (!BKE_collection_is_content_editable(collection)) {
      continue;
    }
    if (collection == collection_skip) {
      continue;
    }

    removed |= collection_object_remove(bmain, collection, ob, id_create_flag, free_us);
  }
  FOREACH_SCENE_COLLECTION_END;

  BKE_main_collection_sync(bmain);

  return removed;
}

bool BKE_scene_collections_object_remove(Main *bmain, Scene *scene, Object *ob, const bool free_us)
{
  return scene_collections_object_remove(bmain, scene, ob, free_us, nullptr);
}

void BKE_collections_object_remove_invalids(Main *bmain, const CollectionRepairUsers users)
{
  for (Scene &scene : bmain->scenes) {
    collection_gobject_hash_ensure_fix(bmain, scene.master_collection, users);
  }

  for (Collection &collection : bmain->collections) {
    collection_gobject_hash_ensure_fix(bmain, &collection, users);
  }
}

static void collection_null_children_remove(Collection *collection)
{
  for (CollectionChild &child : collection->children.items_mutable()) {
    if (child.collection == nullptr) {
      BLI_freelinkN(&collection->children, &child);
    }
  }
}

static void collection_missing_parents_remove(Collection *collection)
{
  for (CollectionParent &parent : collection->runtime->parents.items_mutable()) {
    if ((parent.collection == nullptr) ||
        !BKE_collection_child_find(parent.collection, collection))
    {
      BLI_freelinkN(&collection->runtime->parents, &parent);
    }
  }
}

void BKE_collections_child_remove_nulls(Main *bmain,
                                        Collection *parent_collection,
                                        Collection *child_collection)
{
  if (child_collection == nullptr) {
    if (parent_collection != nullptr) {
      collection_null_children_remove(parent_collection);
    }
    else {
      /* We need to do the checks in two steps when more than one collection may be involved,
       * otherwise we can miss some cases...
       * Also, master collections are not in bmain, so we also need to loop over scenes.
       */
      for (Collection &collection : bmain->collections) {
        collection_null_children_remove(&collection);
      }
      for (Scene &scene : bmain->scenes) {
        collection_null_children_remove(scene.master_collection);
      }
    }

    for (Collection &collection : bmain->collections) {
      collection_missing_parents_remove(&collection);
    }
    for (Scene &scene : bmain->scenes) {
      collection_missing_parents_remove(scene.master_collection);
    }
  }
  else {
    for (CollectionParent &parent : child_collection->runtime->parents.items_mutable()) {
      collection_null_children_remove(parent.collection);

      if (!BKE_collection_child_find(parent.collection, child_collection)) {
        BLI_freelinkN(&child_collection->runtime->parents, &parent);
      }
    }
  }
}

void BKE_collection_object_move(
    Main *bmain, Scene *scene, Collection *collection_dst, Collection *collection_src, Object *ob)
{
  /* In both cases we first add the object, then remove it from the other collections.
   * Otherwise we lose the original base and whether it was active and selected. */
  if (collection_src != nullptr) {
    if (BKE_collection_object_add(bmain, collection_dst, ob)) {
      BKE_collection_object_remove(bmain, collection_src, ob, false);
    }
  }
  else {
    /* Adding will fail if object is already in collection.
     * However we still need to remove it from the other collections. */
    BKE_collection_object_add(bmain, collection_dst, ob);
    /* Angelo: an add refused for a dependency cycle leaves the object where it was, never in no
     * collection at all. The add goes to `collection_dst` or its nearest editable parent (a
     * library importer's); that one keeps the object, whichever it is. */
    Collection *placed = BKE_collection_parent_editable_find_recursive(nullptr, collection_dst);
    if (placed && BKE_collection_has_object(placed, ob)) {
      scene_collections_object_remove(bmain, scene, ob, false, placed);
    }
  }
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Collection Scene Membership
 * \{ */

bool BKE_collection_is_in_scene(Collection *collection)
{
  if (collection->flag & COLLECTION_IS_MASTER) {
    return true;
  }

  for (CollectionParent &cparent : collection->runtime->parents) {
    if (BKE_collection_is_in_scene(cparent.collection)) {
      return true;
    }
  }

  return false;
}

void BKE_collections_after_lib_link(Main *bmain)
{
  /* Need to update layer collections because objects might have changed
   * in linked files, and because undo push does not include updated base
   * flags since those are refreshed after the operator completes. */
  BKE_main_collection_sync(bmain);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Collection Children
 * \{ */

/**
 * Angelo: bumped by #BKE_collection_instancing_changed; 0 never matches it. Release on the bump and
 * acquire on the read: a list recomputed after a bump sees the write that caused it.
 */
static std::atomic<uint64_t> instancing_generation = 1;

void BKE_collection_instancing_changed()
{
  instancing_generation.fetch_add(1, std::memory_order_release);
}

/** Whether `collection` holds `ob`, by its object list: no object map is built or read. */
static bool collection_holds_object(const Collection *collection, const Object *ob)
{
  for (const CollectionObject &cob : collection->gobject) {
    if (cob.ob == ob) {
      return true;
    }
  }
  return false;
}

void BKE_collection_object_instancing_changed(Main *bmain, const Object *ob)
{
  if (ID_REAL_USERS(&ob->id) == 0 &&
      (ob->id.tag & (ID_TAG_NO_MAIN | ID_TAG_NO_USER_REFCOUNT)) == 0)
  {
    return; /* A counted object with no user is in no collection (a new object): no list shows it. */
  }
  if (bmain == nullptr || !BLI_thread_is_main()) {
    /* No Main to find its collections in, or not the main thread (a USD import's worker): the
     * lists and the collections' object maps are the main thread's to read and build. */
    BKE_collection_instancing_changed();
    return;
  }
  for (Collection &collection : bmain->collections) {
    if (BKE_collection_has_object(&collection, ob)) {
      collection.runtime->shown_generation = 0;
    }
  }
  for (Scene &scene : bmain->scenes) {
    if (scene.master_collection && BKE_collection_has_object(scene.master_collection, ob)) {
      scene.master_collection->runtime->shown_generation = 0;
    }
  }
}

/** The collections `collection` shows directly, appended to `r_shown`. */
static void collection_shown_compute(const Collection *collection,
                                     Vector<const Collection *> &r_shown)
{
  for (const CollectionChild &child : collection->children) {
    if (child.collection) {
      r_shown.append(child.collection);
    }
  }
  for (const CollectionObject &cob : collection->gobject) {
    if (cob.ob && cob.ob->instance_collection) {
      r_shown.append(cob.ob->instance_collection);
    }
  }
}

/**
 * The collections `collection` shows directly: its #CollectionRuntime::shown, recomputed when
 * stale, on the main thread; elsewhere (an icon preview's worker adding an instancer to its own
 * scene) a list of `scratch`'s own, never the cache, which the main thread may be rewriting.
 */
static Span<const Collection *> collection_shown(const Collection *collection,
                                                 Vector<const Collection *> &scratch)
{
  if (!BLI_thread_is_main()) {
    scratch.clear();
    collection_shown_compute(collection, scratch);
    return scratch;
  }
  bke::CollectionRuntime &runtime = *collection->runtime;
  const uint64_t generation = instancing_generation.load(std::memory_order_acquire);
  if (runtime.shown_generation != generation) {
    runtime.shown.clear();
    collection_shown_compute(collection, runtime.shown);
    runtime.shown_generation = generation;
  }
  return runtime.shown;
}

/**
 * Angelo: whether `from`, or anything it shows through child collections and the collections their
 * objects instance at any depth, is one of `targets`, or holds an object instancing the very
 * collection it is in. One walk: `seen` is shared by every branch, so a kit instanced by many
 * objects is visited once (Blender's own walk followed one level of instancing only).
 */
static bool collection_reaches_any(const Collection *from,
                                   const Set<const Collection *> &targets,
                                   Set<const Collection *> &seen)
{
  /* An explicit stack: a deeply nested kit costs heap, never native stack. */
  Vector<const Collection *> stack = {from};
  Vector<const Collection *> scratch;
  while (!stack.is_empty()) {
    const Collection *current = stack.pop_last();
    if (!seen.add(current)) {
      continue;
    }
    for (const Collection *shown : collection_shown(current, scratch)) {
      /* An object of a collection should never instantiate that collection either. */
      if (shown == current || targets.contains(shown)) {
        return true;
      }
      stack.append(shown);
    }
  }
  return false;
}

static bool collection_shows(const Collection *from, const Collection *target)
{
  if (from == target) {
    return true;
  }
  const Set<const Collection *> targets = {target};
  Set<const Collection *> seen;
  return collection_reaches_any(from, targets, seen);
}

bool BKE_collection_shows(const Collection *from, const Collection *target)
{
  return collection_shows(from, target);
}

bool BKE_object_instance_collection_cycle_check(const Object *ob, const Collection *collection)
{
  if (collection == nullptr) {
    return false;
  }
  /* One walk from `collection`: a collection it shows (itself included) that holds `ob`. No Main
   * needed, so data outside G_MAIN (a temporary Main) is checked the same. Off the main thread the
   * collections' object maps (built lazily, unsynchronised) are neither built nor read. */
  const bool main_thread = BLI_thread_is_main();
  Vector<const Collection *> stack = {collection};
  Vector<const Collection *> scratch;
  Set<const Collection *> seen;
  while (!stack.is_empty()) {
    const Collection *current = stack.pop_last();
    if (!seen.add(current)) {
      continue;
    }
    if (main_thread ? BKE_collection_has_object(const_cast<Collection *>(current), ob) :
                      collection_holds_object(current, ob))
    {
      return true;
    }
    stack.extend(collection_shown(current, scratch));
  }
  return false;
}

namespace {

/** One link of the collection graph: a child link, or an object of `owner` instancing `target`. */
struct CollectionEdge {
  Collection *owner = nullptr;
  CollectionChild *child = nullptr; /* A child link. */
  Object *ob = nullptr;             /* Or an object's instance collection. */
  Collection *target = nullptr;
};

/**
 * The links of one dependency cycle among `bmain`'s collections (its scenes' own included), in
 * order, the last closing it; empty when there is none. An iterative depth-first walk: unseen,
 * gray (on the current path), black (done).
 */
Vector<CollectionEdge> collection_cycle_find_any(Main *bmain)
{
  enum { GRAY = 1, BLACK = 2 };
  Map<Collection *, int> state;
  struct Frame {
    Collection *collection;
    CollectionChild *child;
    CollectionObject *cob;
    CollectionEdge entry; /* How the walk came here (no owner for a root). */
  };
  Vector<CollectionEdge> cycle;
  auto walk = [&](Collection *root) {
    if (state.contains(root)) {
      return false;
    }
    Vector<Frame> stack;
    state.add(root, GRAY);
    stack.append({root, root->children.first(), root->gobject.first(), {}});
    while (!stack.is_empty()) {
      Frame &frame = stack.last();
      CollectionEdge edge;
      edge.owner = frame.collection;
      if (frame.child) {
        edge.child = frame.child;
        edge.target = frame.child->collection;
        frame.child = frame.child->next;
      }
      else if (frame.cob) {
        edge.ob = frame.cob->ob;
        edge.target = edge.ob ? edge.ob->instance_collection : nullptr;
        frame.cob = frame.cob->next;
      }
      else {
        state.add_overwrite(frame.collection, BLACK);
        stack.remove_last();
        continue;
      }
      if (edge.target == nullptr) {
        continue;
      }
      const int seen = state.lookup_default(edge.target, 0);
      if (seen == GRAY) {
        int first = stack.size() - 1;
        while (stack[first].collection != edge.target) {
          first--;
        }
        for (int i = first + 1; i < stack.size(); i++) {
          cycle.append(stack[i].entry);
        }
        cycle.append(edge);
        return true;
      }
      if (seen == 0) {
        state.add(edge.target, GRAY);
        /* `frame` may move with the stack's growth: nothing reads it after this. */
        stack.append(
            {edge.target, edge.target->children.first(), edge.target->gobject.first(), edge});
      }
    }
    return false;
  };
  for (Scene &scene : bmain->scenes) {
    if (scene.master_collection && walk(scene.master_collection)) {
      return cycle;
    }
  }
  for (Collection &collection : bmain->collections) {
    if (walk(&collection)) {
      return cycle;
    }
  }
  return cycle;
}

}  // namespace

/**
 * How many collections of `bmain` (its scenes' own included) hold `ob`, by their object lists: a
 * remap runs the repair while it has left collections' object maps dirty, which may not be read.
 */
static int collection_holders_count(Main *bmain, const Object *ob)
{
  int count = 0;
  for (Collection &collection : bmain->collections) {
    count += collection_holds_object(&collection, ob);
  }
  for (Scene &scene : bmain->scenes) {
    count += scene.master_collection && collection_holds_object(scene.master_collection, ob);
  }
  return count;
}

/**
 * Whether any collection (a scene's own included) lists `collection` as a child, or any object
 * instances it: the links that keep a kit outside every scene alive.
 */
static bool collection_is_linked_in_graph(Main *bmain, const Collection *collection)
{
  auto lists_it = [&](const Collection &parent) {
    for (const CollectionChild &child : parent.children) {
      if (child.collection == collection) {
        return true;
      }
    }
    return false;
  };
  for (const Collection &parent : bmain->collections) {
    if (lists_it(parent)) {
      return true;
    }
  }
  for (const Scene &scene : bmain->scenes) {
    if (scene.master_collection && lists_it(*scene.master_collection)) {
      return true;
    }
  }
  for (const Object &ob : bmain->objects) {
    if (ob.instance_collection == collection) {
      return true;
    }
  }
  return false;
}

/** The reports of the innermost #CollectionInstancingRepairReports alive (main thread only). */
static ReportList *scoped_repair_reports = nullptr;

CollectionInstancingRepairReports::CollectionInstancingRepairReports(ReportList *reports)
    : previous_(nullptr), active_(reports != nullptr && BLI_thread_is_main())
{
  /* A script thread calling ID.user_remap (unsupported, but reachable) must neither abort an
   * assert build nor point a concurrent main-thread remap's reports at its own list. A caller
   * without a list (an RNA call from C) leaves an outer scope's list in place. */
  if (active_) {
    previous_ = scoped_repair_reports;
    scoped_repair_reports = reports;
  }
}

CollectionInstancingRepairReports::~CollectionInstancingRepairReports()
{
  if (active_) {
    scoped_repair_reports = previous_;
  }
}

/** Where a repair is reported: the list given, else the caller's scope's; none: only logged. */
static ReportList *collection_repair_reports(ReportList *reports)
{
  if (reports) {
    return reports;
  }
  return BLI_thread_is_main() ? scoped_repair_reports : nullptr;
}

void BKE_collection_self_link_removed_report(const Collection *owner, const ID *child)
{
  /* The repair's own wording (translated): the child is what the link pointed at before. */
  if (ReportList *to = collection_repair_reports(nullptr)) {
    BKE_reportf(to,
                RPT_WARNING,
                "Removed child collection '%s' of '%s': a dependency cycle",
                child->name + 2,
                owner->id.name + 2);
  }
  CLOG_WARN(&LOG,
            "Removed child collection '%s' of '%s': remapped to its parent, a dependency cycle",
            child->name + 2,
            owner->id.name + 2);
}

/**
 * Remove every link of `ob` from `owner`, by its list: a remap runs the cycle repair before
 * #BKE_collections_object_remove_invalids, so `owner`'s object map may be missing (after a file
 * read) or stale and tagged dirty, and building or trusting it here would assert or miss a
 * duplicate link. Whatever map exists loses `ob`'s entry (no link of `ob` remains); a dirty tag is
 * left for #BKE_collections_object_remove_invalids. The object cache is left to the caller, after
 * the parents are rebuilt (freeing it walks them). Returns whether anything was removed.
 */
static bool collection_object_unlink_all(Collection *owner,
                                         Object *ob,
                                         const bool users_counted)
{
  bool removed = false;
  for (CollectionObject &cob : owner->gobject.items_mutable()) {
    if (cob.ob == ob) {
      BLI_freelinkN(&owner->gobject, &cob);
      if (users_counted) {
        id_us_min(&ob->id);
      }
      removed = true;
    }
  }
  if (removed && owner->runtime->gobject_hash) {
    owner->runtime->gobject_hash->remove(ob);
  }
  return removed;
}

/** The ID memfile undo stores `collection` in: its own, or its scene's for a scene's own one. */
static const ID *collection_undo_owner(const Collection *collection)
{
  if ((collection->flag & COLLECTION_IS_MASTER) && collection->owner_id) {
    return collection->owner_id;
  }
  return &collection->id;
}

/** Whether `edge`'s link is one `changed` lists, and which: its membership (or child link) or the
 * object's instance collection. */
struct ChangedLink {
  bool membership = false; /* The child link, or the object in `owner`. */
  bool instance = false;   /* The object's instance collection. */
};

static ChangedLink collection_edge_changed(const CollectionEdge &edge,
                                           const CollectionLinks &changed)
{
  ChangedLink found;
  if (edge.child) {
    found.membership = changed.contains({&edge.owner->id, &edge.target->id});
  }
  else {
    found.membership = changed.contains({&edge.owner->id, &edge.ob->id});
    found.instance = changed.contains({&edge.ob->id, &edge.target->id});
  }
  return found;
}

int BKE_main_collections_instancing_cycles_fix(Main *bmain,
                                               const bool users_counted,
                                               const CollectionLinks *changed,
                                               ReportList *reports)
{
  int broken = 0;
  /* The owners whose object caches go stale: freed only after the parents are rebuilt. */
  Vector<Collection *> touched;
  /* Each break removes a link of the graph, so this ends; a file with many cycles is rare. */
  for (Vector<CollectionEdge> cycle = collection_cycle_find_any(bmain); !cycle.is_empty();
       cycle = collection_cycle_find_any(bmain))
  {
    /* A link the remap rewrote (the last one on the cycle), else the one closing it. */
    const CollectionEdge *edge = &cycle.last();
    ChangedLink which;
    if (changed) {
      for (const CollectionEdge &candidate : cycle) {
        const ChangedLink found = collection_edge_changed(candidate, *changed);
        if (found.membership || found.instance) {
          edge = &candidate;
          which = found;
        }
      }
    }
    Collection *owner = edge->owner, *target = edge->target;
    /* An object the remap put into `owner` (its own instance collection untouched) that another
     * collection holds too leaves `owner`, keeping its instance collection, valid where else it
     * is. Held by `owner` alone, it keeps its place and loses its instance collection below: a
     * repair never leaves an object in no collection (lost on save). */
    if (edge->ob && which.membership && !which.instance &&
        collection_holders_count(bmain, edge->ob) > 1 &&
        collection_object_unlink_all(owner, edge->ob, users_counted))
    {
      if (ReportList *to = collection_repair_reports(reports)) {
        BKE_reportf(to,
                    RPT_WARNING,
                    "Removed object '%s' from collection '%s': it instances what shows that "
                    "collection, a dependency cycle",
                    edge->ob->id.name + 2,
                    owner->id.name + 2);
      }
      CLOG_WARN(&LOG,
                "Removed object '%s' from collection '%s': a dependency cycle",
                edge->ob->id.name + 2,
                owner->id.name + 2);
      BKE_main_memfile_undo_id_changed_in_place(bmain, collection_undo_owner(owner));
      touched.append(owner);
      broken++;
      continue;
    }
    if (edge->child) {
      if (ReportList *to = collection_repair_reports(reports)) {
        BKE_reportf(to,
                    RPT_WARNING,
                    "Removed child collection '%s' of '%s': a dependency cycle",
                    target->id.name + 2,
                    owner->id.name + 2);
      }
      CLOG_WARN(&LOG,
                "Removed child collection '%s' of '%s': a dependency cycle",
                target->id.name + 2,
                owner->id.name + 2);
      BLI_freelinkN(&owner->children, edge->child);
      BKE_main_memfile_undo_id_changed_in_place(bmain, collection_undo_owner(owner));
      touched.append(owner);
    }
    else {
      if (ReportList *to = collection_repair_reports(reports)) {
        BKE_reportf(to,
                    RPT_WARNING,
                    "Cleared the instance collection '%s' of object '%s': a dependency cycle",
                    target->id.name + 2,
                    edge->ob->id.name + 2);
      }
      CLOG_WARN(&LOG,
                "Cleared the instance collection '%s' of object '%s': a dependency cycle",
                target->id.name + 2,
                edge->ob->id.name + 2);
      edge->ob->instance_collection = nullptr;
      BKE_main_memfile_undo_id_changed_in_place(bmain, &edge->ob->id);
      BKE_collection_instancing_changed();
      DEG_id_tag_update(&edge->ob->id, ID_RECALC_SYNC_TO_EVAL);
    }
    /* A collection kept alive only by a link that was there before (two kits outside every scene
     * that instance each other in a file, an unplaced instancer's kit) would have no user left and
     * be dropped on the next save: it gets a fake user, so a repair never loses data. Only the link
     * removed counts: the child link, or the instance pointer cleared (an object the remap placed
     * keeps its place and loses its own, older pointer). A link the remap itself made only returns
     * its target to how it was before. Other references (nodes, modifiers) are not looked for, so
     * it may keep one it did not need, never the reverse. */
    const bool removed_rewritten = edge->child ? which.membership : which.instance;
    if (!removed_rewritten && !ID_IS_LINKED(&target->id) && !ID_FAKE_USERS(&target->id) &&
        !collection_is_linked_in_graph(bmain, target))
    {
      id_fake_user_set(&target->id);
      BKE_main_memfile_undo_id_changed_in_place(bmain, &target->id);
      CLOG_WARN(&LOG,
                "Kept collection '%s' with a fake user: the removed link was its last",
                target->id.name + 2);
    }
    if (users_counted) {
      id_us_min(&target->id);
    }
    broken++;
  }
  if (broken) {
    /* The graph is acyclic now: the parents follow the child links again, and freeing a cache
     * (which walks them up) ends. */
    BKE_main_collections_parent_relations_rebuild(
        bmain, users_counted ? CollectionRepairUsers::GiveBack : CollectionRepairUsers::Keep);
    for (Collection *collection : touched) {
      BKE_collection_object_cache_free(bmain, collection, 0);
    }
  }
  return broken;
}

bool BKE_collection_cycle_find(Collection *new_ancestor, Collection *collection)
{
  if (collection == new_ancestor) {
    return true;
  }

  if (collection == nullptr) {
    collection = new_ancestor;
  }

  /* `new_ancestor` and every collection above it. */
  Set<const Collection *> ancestors;
  Vector<const Collection *> stack = {new_ancestor};
  while (!stack.is_empty()) {
    const Collection *current = stack.pop_last();
    if (!ancestors.add(current)) {
      continue;
    }
    for (const CollectionParent &parent : current->runtime->parents) {
      stack.append(parent.collection);
    }
  }

  /* `collection` is above the new ancestor already. */
  if (collection != new_ancestor && ancestors.contains(collection)) {
    return true;
  }

  /* Find possible objects in collection or its children, that would instantiate the given ancestor
   * collection (that would also make a fully invalid cycle of dependencies). Angelo: through
   * nested instancers too, and any ancestor (#collection_reaches_any). */
  Set<const Collection *> seen;
  return collection_reaches_any(collection, ancestors, seen);
}

static bool collection_instance_fix_recursive(Collection *parent_collection,
                                              Collection *collection,
                                              Set<const Collection *> &visited)
{
  bool cycles_found = false;
  if (parent_collection == nullptr || !visited.add(parent_collection)) {
    return cycles_found;
  }

  for (CollectionObject &collection_object : parent_collection->gobject) {
    if (collection_object.ob != nullptr && collection_object.ob->instance_collection == collection)
    {
      id_us_min(&collection->id);
      collection_object.ob->instance_collection = nullptr;
      BKE_collection_instancing_changed();
      cycles_found = true;
    }
  }

  for (CollectionChild &collection_child : parent_collection->children) {
    if (collection_instance_fix_recursive(collection_child.collection, collection, visited)) {
      cycles_found = true;
    }
  }

  return cycles_found;
}

static bool collection_cycle_fix_recursive(Main *bmain,
                                           Collection *parent_collection,
                                           Collection *collection)
{
  bool cycles_found = false;

  for (CollectionParent &parent : parent_collection->runtime->parents.items_mutable()) {
    if (BKE_collection_cycle_find(parent.collection, collection)) {
      BKE_collection_child_remove(bmain, parent.collection, parent_collection);
      cycles_found = true;
    }
    else if (collection_cycle_fix_recursive(bmain, parent.collection, collection)) {
      cycles_found = true;
    }
  }

  return cycles_found;
}

bool BKE_collection_cycles_fix(Main *bmain, Collection *collection)
{
  Set<const Collection *> visited;
  return collection_cycle_fix_recursive(bmain, collection, collection) ||
         collection_instance_fix_recursive(collection, collection, visited);
}

CollectionChild *BKE_collection_child_find(Collection *parent, Collection *collection)
{
  return static_cast<CollectionChild *>(
      BLI_findptr(&parent->children, collection, offsetof(CollectionChild, collection)));
}

static bool collection_find_child_recursive(const Collection *parent, const Collection *collection)
{
  for (const CollectionChild &child : parent->children) {
    if (child.collection == collection) {
      return true;
    }

    if (collection_find_child_recursive(child.collection, collection)) {
      return true;
    }
  }

  return false;
}

bool BKE_collection_has_collection(const Collection *parent, const Collection *collection)
{
  return collection_find_child_recursive(parent, collection);
}

static CollectionParent *collection_find_parent(Collection *child, Collection *collection)
{
  return static_cast<CollectionParent *>(
      BLI_findptr(&child->runtime->parents, collection, offsetof(CollectionParent, collection)));
}

static bool collection_child_add(Main *bmain,
                                 Collection *parent,
                                 Collection *collection,
                                 const CollectionLightLinking *light_linking,
                                 const int id_create_flag,
                                 const bool add_us,
                                 const bool check_cycle)
{
  CollectionChild *child = BKE_collection_child_find(parent, collection);
  if (child) {
    return false;
  }
  if (check_cycle && BKE_collection_cycle_find(parent, collection)) {
    return false;
  }

  child = MEM_new<CollectionChild>("CollectionChild");
  child->collection = collection;
  if (light_linking) {
    child->light_linking = *light_linking;
  }
  BLI_addtail(&parent->children, child);

  /* Don't add parent links for depsgraph datablocks, these are not kept in sync. */
  if ((id_create_flag & LIB_ID_CREATE_NO_MAIN) == 0) {
    CollectionParent *cparent = MEM_new_zeroed<CollectionParent>("CollectionParent");
    cparent->collection = parent;
    BLI_addtail(&collection->runtime->parents, cparent);
  }

  if (add_us) {
    id_us_plus(&collection->id);
  }

  BKE_collection_object_cache_free(bmain, parent, id_create_flag);

  return true;
}

static bool collection_child_remove(Main *bmain,
                                    Collection *parent,
                                    Collection *collection,
                                    const int id_create_flag)
{
  CollectionChild *child = BKE_collection_child_find(parent, collection);
  if (child == nullptr) {
    return false;
  }

  CollectionParent *cparent = collection_find_parent(collection, parent);
  BLI_freelinkN(&collection->runtime->parents, cparent);
  BLI_freelinkN(&parent->children, child);

  id_us_min(&collection->id);

  BKE_collection_object_cache_free(bmain, parent, id_create_flag);

  return true;
}

bool BKE_collection_child_add(Main *bmain, Collection *parent, Collection *child)
{
  if (!collection_child_add(bmain, parent, child, nullptr, 0, true)) {
    return false;
  }

  BKE_main_collection_sync(bmain);
  return true;
}

bool BKE_collection_child_add_no_sync(Main *bmain, Collection *parent, Collection *child)
{
  return collection_child_add(bmain, parent, child, nullptr, 0, true);
}

bool BKE_collection_child_remove(Main *bmain, Collection *parent, Collection *child)
{
  if (!collection_child_remove(bmain, parent, child, 0)) {
    return false;
  }

  BKE_main_collection_sync(bmain);
  return true;
}

/** Angelo: set while a whole-Main parent rebuild runs on a graph one walk found acyclic: each
 * child link then needs no reachability walk of its own (one per link was O(links x kit size)). */
static thread_local bool parents_rebuild_known_acyclic = false;

void BKE_collection_parent_relations_rebuild(Collection *collection,
                                             const CollectionRepairUsers users)
{
  /* Angelo: children may be dropped below, after cycle checks filled the cached lists. */
  collection->runtime->shown_generation = 0;
  for (CollectionChild &child : collection->children.items_mutable()) {
    /* Invalid child without a collection: it holds no user. (Angelo: handled before the duplicate
     * check, so a second null child never reaches the give-back below.) */
    if (child.collection == nullptr) {
      BLI_freelinkN(&collection->children, &child);
      continue;
    }

    /* Check for duplicated children (can happen with remapping e.g.). */
    CollectionChild *other_child = BKE_collection_child_find(collection, child.collection);
    if (other_child != &child) {
      collection_repair_user_give_back(&child.collection->id, users);
      BLI_freelinkN(&collection->children, &child);
      continue;
    }

    /* Invalid child, because it creates a dependency cycle. */
    if (!parents_rebuild_known_acyclic && BKE_collection_cycle_find(collection, child.collection)) {
      /* Angelo: a safety net; #BKE_main_collections_instancing_cycles_fix runs first on file read
       * and remap and accounts for the links it breaks. */
      collection_repair_user_give_back(&child.collection->id, users);
      BLI_freelinkN(&collection->children, &child);
      continue;
    }

    /* Can happen when remapping data partially out-of-Main (during advanced ID management
     * operations like lib-override resync e.g.). */
    if ((child.collection->id.tag & (ID_TAG_NO_MAIN | ID_TAG_COPIED_ON_EVAL)) != 0) {
      continue;
    }

    BLI_assert(collection_find_parent(child.collection, collection) == nullptr);
    CollectionParent *cparent = MEM_new_zeroed<CollectionParent>(__func__);
    cparent->collection = collection;
    BLI_addtail(&child.collection->runtime->parents, cparent);
  }
}

static void collection_parents_rebuild_recursive(Collection *collection,
                                                 const CollectionRepairUsers users)
{
  /* A same collection may be child of several others, no need to process it more than once. */
  if ((collection->runtime->tag & COLLECTION_TAG_RELATION_REBUILD) == 0) {
    return;
  }

  BKE_collection_parent_relations_rebuild(collection, users);
  collection->runtime->tag &= ~COLLECTION_TAG_RELATION_REBUILD;

  for (CollectionChild &child : collection->children) {
    /* See comment above in `BKE_collection_parent_relations_rebuild`. */
    if ((child.collection->id.tag & (ID_TAG_NO_MAIN | ID_TAG_COPIED_ON_EVAL)) != 0) {
      continue;
    }
    collection_parents_rebuild_recursive(child.collection, users);
  }
}

void BKE_main_collections_parent_relations_rebuild(Main *bmain, const CollectionRepairUsers users)
{
  /* Angelo: a file read, an undo step or a remap may have changed any instance collection. */
  BKE_collection_instancing_changed();
  /* Angelo: one walk of the whole graph; acyclic (as after every repair), no child link needs a
   * reachability walk of its own below. */
  parents_rebuild_known_acyclic = collection_cycle_find_any(bmain).is_empty();
  /* Only collections not in bmain (master ones in scenes) have no parent... */
  for (Collection &collection : bmain->collections) {
    collection.runtime->parents.free_no_destruct();

    collection.runtime->tag |= COLLECTION_TAG_RELATION_REBUILD;
  }

  /* Scene's master collections will be 'root' parent of most of our collections, so start with
   * them. */
  for (Scene &scene : bmain->scenes) {
    /* This function can be called from `readfile.cc`, when this pointer is not guaranteed to be
     * nullptr.
     */
    if (scene.master_collection != nullptr) {
      BLI_assert(scene.master_collection->runtime->parents.is_empty());
      scene.master_collection->runtime->tag |= COLLECTION_TAG_RELATION_REBUILD;
      collection_parents_rebuild_recursive(scene.master_collection, users);
    }
  }

  /* We may have parent chains outside of scene's master_collection context? At least, readfile's
   * #collection_blend_read_after_liblink() seems to assume that, so do the same here. */
  for (Collection &collection : bmain->collections) {
    if (collection.runtime->tag & COLLECTION_TAG_RELATION_REBUILD) {
      /* NOTE: we do not have easy access to 'which collections is root' info in that case, which
       * means test for cycles in collection relationships may fail here. I don't think that is an
       * issue in practice here, but worth keeping in mind... */
      collection_parents_rebuild_recursive(&collection, users);
    }
  }
  parents_rebuild_known_acyclic = false;
}

bool BKE_collection_validate(Collection *collection)
{
  if (!BLI_listbase_validate(&collection->children)) {
    return false;
  }
  if (!BLI_listbase_validate(&collection->runtime->parents)) {
    return false;
  }
  if (BKE_collection_cycle_find(collection, nullptr)) {
    return false;
  }

  bool is_ok = true;

  /* Check that children have each collection used/referenced only once. */
  Set<Collection *> processed_collections;
  for (CollectionChild &child : collection->children) {
    if (!processed_collections.add(child.collection)) {
      is_ok = false;
    }
  }

  /* Check that parents have each collection used/referenced only once. */
  processed_collections.clear();
  for (CollectionParent &parent : collection->runtime->parents) {
    if (!processed_collections.add(parent.collection)) {
      is_ok = false;
    }
  }

  return is_ok;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Collection Index
 * \{ */

static Collection *collection_from_session_uid_recursive(Collection *collection,
                                                         uint64_t session_uid)
{

  for (CollectionChild &child : collection->children) {
    if (child.collection->id.session_uid == session_uid) {
      return child.collection;
    }
    Collection *nested = collection_from_session_uid_recursive(child.collection, session_uid);
    if (nested != nullptr) {
      return nested;
    }
  }
  return nullptr;
}

Collection *BKE_collection_from_session_uid(Scene *scene, uint64_t session_uid)
{
  Collection *master_collection = scene->master_collection;
  if (master_collection->id.session_uid == session_uid) {
    return scene->master_collection;
  }
  return collection_from_session_uid_recursive(master_collection, session_uid);
}

Collection *BKE_collection_from_session_uid(Main *bmain, uint64_t session_uid, Scene **r_scene)
{
  for (Scene &scene : bmain->scenes) {
    Collection *collection = BKE_collection_from_session_uid(&scene, session_uid);
    if (collection) {
      if (r_scene) {
        *r_scene = &scene;
      }
      return collection;
    }
  }
  return nullptr;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Collection move (outliner drag & drop)
 * \{ */

bool BKE_collection_move(Main *bmain,
                         Collection *to_parent,
                         Collection *from_parent,
                         Collection *relative,
                         bool relative_after,
                         Collection *collection)
{
  if (collection->flag & COLLECTION_IS_MASTER) {
    return false;
  }
  if (BKE_collection_cycle_find(to_parent, collection)) {
    return false;
  }

  /* Move to new parent collection */
  if (from_parent) {
    collection_child_remove(bmain, from_parent, collection, 0);
  }

  collection_child_add(bmain, to_parent, collection, nullptr, 0, true);

  /* Move to specified location under parent. */
  if (relative) {
    CollectionChild *child = BKE_collection_child_find(to_parent, collection);
    CollectionChild *relative_child = BKE_collection_child_find(to_parent, relative);

    if (relative_child) {
      BLI_remlink(&to_parent->children, child);

      if (relative_after) {
        BLI_insertlinkafter(&to_parent->children, relative_child, child);
      }
      else {
        BLI_insertlinkbefore(&to_parent->children, relative_child, child);
      }

      BKE_collection_object_cache_free(bmain, to_parent, 0);
    }
  }

  /* Update layer collections. */
  BKE_main_collection_sync(bmain);

  return true;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Iterators
 * \{ */

/* Scene collection iterator. */

struct CollectionsIteratorData {
  Scene *scene;
  void **array;
  int tot, cur;
};

static void scene_collection_callback(Collection *collection,
                                      BKE_scene_collections_Cb callback,
                                      void *data)
{
  callback(collection, data);

  for (CollectionChild &child : collection->children) {
    scene_collection_callback(child.collection, callback, data);
  }
}

static void scene_collections_count(Collection * /*collection*/, void *data)
{
  int *tot = static_cast<int *>(data);
  (*tot)++;
}

static void scene_collections_build_array(Collection *collection, void *data)
{
  Collection ***array = static_cast<Collection ***>(data);
  **array = collection;
  (*array)++;
}

static void scene_collections_array(Scene *scene,
                                    Collection ***r_collections_array,
                                    int *r_collections_array_len)
{
  *r_collections_array = nullptr;
  *r_collections_array_len = 0;

  if (scene == nullptr) {
    return;
  }

  Collection *collection = scene->master_collection;
  BLI_assert(collection != nullptr);
  scene_collection_callback(collection, scene_collections_count, r_collections_array_len);

  BLI_assert(*r_collections_array_len > 0);

  Collection **array = MEM_new_array_uninitialized<Collection *>(size_t(*r_collections_array_len),
                                                                 "CollectionArray");
  *r_collections_array = array;
  scene_collection_callback(collection, scene_collections_build_array, &array);
}

void BKE_scene_collections_iterator_begin(BLI_Iterator *iter, void *data_in)
{
  Scene *scene = static_cast<Scene *>(data_in);
  CollectionsIteratorData *data = MEM_new_zeroed<CollectionsIteratorData>(__func__);

  data->scene = scene;

  BLI_ITERATOR_INIT(iter);
  iter->data = data;

  scene_collections_array(scene, reinterpret_cast<Collection ***>(&data->array), &data->tot);
  BLI_assert(data->tot != 0);

  data->cur = 0;
  iter->current = data->array[data->cur];
}

void BKE_scene_collections_iterator_next(BLI_Iterator *iter)
{
  CollectionsIteratorData *data = static_cast<CollectionsIteratorData *>(iter->data);

  if (++data->cur < data->tot) {
    iter->current = data->array[data->cur];
  }
  else {
    iter->valid = false;
  }
}

void BKE_scene_collections_iterator_end(BLI_Iterator *iter)
{
  CollectionsIteratorData *data = static_cast<CollectionsIteratorData *>(iter->data);

  if (data) {
    if (data->array) {
      MEM_delete(data->array);
    }
    MEM_delete(data);
  }
  iter->valid = false;
}

/* scene objects iterator */

struct SceneObjectsIteratorData {
  Set<Object *> *visited;
  CollectionObject *cob_next;
  BLI_Iterator scene_collection_iter;
};

static void scene_objects_iterator_begin(BLI_Iterator *iter,
                                         Scene *scene,
                                         Set<Object *> *visited_objects)
{
  SceneObjectsIteratorData *data = MEM_new_zeroed<SceneObjectsIteratorData>(__func__);

  BLI_ITERATOR_INIT(iter);
  iter->data = data;

  /* Lookup list to make sure that each object is only processed once. */
  if (visited_objects != nullptr) {
    data->visited = visited_objects;
  }
  else {
    data->visited = MEM_new<Set<Object *>>(__func__);
  }

  /* We wrap the scene-collection iterator here to go over the scene collections. */
  BKE_scene_collections_iterator_begin(&data->scene_collection_iter, scene);

  Collection *collection = static_cast<Collection *>(data->scene_collection_iter.current);
  data->cob_next = collection->gobject.first();

  BKE_scene_objects_iterator_next(iter);
}

void BKE_scene_objects_iterator_begin(BLI_Iterator *iter, void *data_in)
{
  Scene *scene = static_cast<Scene *>(data_in);

  scene_objects_iterator_begin(iter, scene, nullptr);
}

static void scene_objects_iterator_skip_invalid_flag(BLI_Iterator *iter)
{
  if (!iter->valid) {
    return;
  }

  /* Unpack the data. */
  SceneObjectsIteratorExData *data = static_cast<SceneObjectsIteratorExData *>(iter->data);
  iter->data = data->iter_data;

  Object *ob = static_cast<Object *>(iter->current);
  if (ob && (ob->flag & data->flag) == 0) {
    iter->skip = true;
  }

  /* Pack the data. */
  data->iter_data = iter->data;
  iter->data = data;
}

void BKE_scene_objects_iterator_begin_ex(BLI_Iterator *iter, void *data_in)
{
  SceneObjectsIteratorExData *data = static_cast<SceneObjectsIteratorExData *>(data_in);

  BKE_scene_objects_iterator_begin(iter, data->scene);

  /* Pack the data. */
  data->iter_data = iter->data;
  iter->data = data_in;

  scene_objects_iterator_skip_invalid_flag(iter);
}

void BKE_scene_objects_iterator_next_ex(BLI_Iterator *iter)
{
  /* Unpack the data. */
  SceneObjectsIteratorExData *data = static_cast<SceneObjectsIteratorExData *>(iter->data);
  iter->data = data->iter_data;

  BKE_scene_objects_iterator_next(iter);

  /* Pack the data. */
  data->iter_data = iter->data;
  iter->data = data;

  scene_objects_iterator_skip_invalid_flag(iter);
}

void BKE_scene_objects_iterator_end_ex(BLI_Iterator *iter)
{
  /* Unpack the data. */
  SceneObjectsIteratorExData *data = static_cast<SceneObjectsIteratorExData *>(iter->data);
  iter->data = data->iter_data;

  BKE_scene_objects_iterator_end(iter);

  /* Pack the data. */
  data->iter_data = iter->data;
  iter->data = data;
}

/**
 * Ensures we only get each object once, even when included in several collections.
 */
static CollectionObject *object_base_unique(Set<Object *> &gs, CollectionObject *cob)
{
  for (; cob != nullptr; cob = cob->next) {
    if (gs.add(cob->ob)) {
      return cob;
    }
  }
  return nullptr;
}

void BKE_scene_objects_iterator_next(BLI_Iterator *iter)
{
  SceneObjectsIteratorData *data = static_cast<SceneObjectsIteratorData *>(iter->data);
  CollectionObject *cob = data->cob_next ? object_base_unique(*data->visited, data->cob_next) :
                                           nullptr;

  if (cob) {
    data->cob_next = cob->next;
    iter->current = cob->ob;
  }
  else {
    /* if this is the last object of this ListBaseT look at the next Collection */
    Collection *collection;
    BKE_scene_collections_iterator_next(&data->scene_collection_iter);
    do {
      collection = static_cast<Collection *>(data->scene_collection_iter.current);
      /* get the first unique object of this collection */
      CollectionObject *new_cob = object_base_unique(*data->visited, collection->gobject.first());
      if (new_cob) {
        data->cob_next = new_cob->next;
        iter->current = new_cob->ob;
        return;
      }
      BKE_scene_collections_iterator_next(&data->scene_collection_iter);
    } while (data->scene_collection_iter.valid);

    if (!data->scene_collection_iter.valid) {
      iter->valid = false;
    }
  }
}

void BKE_scene_objects_iterator_end(BLI_Iterator *iter)
{
  SceneObjectsIteratorData *data = static_cast<SceneObjectsIteratorData *>(iter->data);
  if (data) {
    BKE_scene_collections_iterator_end(&data->scene_collection_iter);
    if (data->visited != nullptr) {
      MEM_delete(data->visited);
    }
    MEM_delete(data);
  }
}

Set<Object *> *BKE_scene_objects_as_set(Scene *scene, Set<Object *> *objects_set)
{
  BLI_Iterator iter;
  scene_objects_iterator_begin(&iter, scene, objects_set);
  while (iter.valid) {
    BKE_scene_objects_iterator_next(&iter);
  }

  /* `return_set` is either given `objects_set` (if non-nullptr), or the Set allocated by the
   * iterator. Either way, we want to get it back, and prevent `BKE_scene_objects_iterator_end`
   * from freeing it. */
  Set<Object *> *return_set = (static_cast<SceneObjectsIteratorData *>(iter.data))->visited;
  (static_cast<SceneObjectsIteratorData *>(iter.data))->visited = nullptr;
  BKE_scene_objects_iterator_end(&iter);

  return return_set;
}

/** \} */

}  // namespace blender
