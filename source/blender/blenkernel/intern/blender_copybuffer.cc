/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 *
 * Used for copy/paste operator, (using a temporary file).
 */

#include <cstdlib>

#include "BLI_listbase.hh"
#include "BLI_set.hh"
#include "BLI_string.hh"
#include "BLI_utildefines.hh"

#include "BKE_blender_copybuffer.hh" /* own include */
#include "BKE_blendfile_link_append.hh"
#include "BKE_collection.hh"
#include "BKE_context.hh"
#include "BKE_layer.hh"
#include "BKE_lib_id.hh"
#include "BKE_library.hh"
#include "BKE_main.hh"

#include "DNA_object_types.h"

#include "DEG_depsgraph_build.hh"

#include "BLO_readfile.hh"
#include "BLO_writefile.hh"

#include "IMB_colormanagement.hh"

namespace blender {

/* -------------------------------------------------------------------- */
/** \name Paste API based on 'partial' blend-files.
 * \{ */

/* Common helper for paste functions. */
/** Angelo: the directly pasted objects that a collection of any scene of `bmain` holds (one an
 * imported scene brought in counts too): what Paste reports as pasted. From the resolved IDs (an
 * entry the linking could not resolve counts nothing), after placement and before
 * #BKE_blendfile_link_append_context_finalize, whose post-import handlers may remove imported IDs:
 * every ID read here is still live. One pass over the scenes' objects. */
static int copybuffer_placed_objects(BlendfileLinkAppendContext *lapp_context, Main *bmain)
{
  int placed = 0;
  Set<Object *> in_scenes;
  bool scenes_read = false;
  BKE_blendfile_link_append_context_item_foreach(
      lapp_context,
      [&](BlendfileLinkAppendContext *context, BlendfileLinkAppendContextItem *item) {
        ID *id = BKE_blendfile_link_append_context_item_newid_get(context, item);
        if (!id || GS(id->name) != ID_OB || ID_IS_LINKED(id)) {
          return true;
        }
        if (!scenes_read) {   /* Read once, on the first pasted object; one set for every scene. */
          for (Scene &scene : bmain->scenes) {
            BKE_scene_objects_as_set(&scene, &in_scenes);
          }
          scenes_read = true;
        }
        if (in_scenes.contains(id_cast<Object *>(id))) {
          placed++;
        }
        return true;
      },
      BKE_BLENDFILE_LINK_APPEND_FOREACH_ITEM_FLAG_DO_DIRECT);
  return placed;
}

static void copybuffer_append(BlendfileLinkAppendContext *lapp_context,
                              Main *bmain,
                              ReportList *reports,
                              const bool allow_local_id_references,
                              const char *post_link_filepath = nullptr,
                              int *r_placed_objects = nullptr)
{
  /* Tag existing IDs in given `bmain_dst` as already existing. */
  BKE_main_id_tag_all(bmain, ID_TAG_PRE_EXISTING, true);

  if (allow_local_id_references) {
    lapp_context->params->flag |= BLO_LIBLINK_ALLOW_LOCAL_ID_REFERENCES;
  }

  BKE_blendfile_link_append_context_init_done(lapp_context);

  BKE_blendfile_link(lapp_context, reports);

  /* For isolated temporary-Main reads (`BKE_copybuffer_read`), keep `bmain->filepath` empty while
   * linking so clipboard placeholders referring back to `reference_bmain.filepath` stay preserved
   * as linked IDs from that library rather than being discarded as missing local IDs in the empty
   * temporary Main. If no library in the temp Main matches `post_link_filepath`, restore the
   * reference filepath before append so relative paths rebase normally; otherwise leave it empty
   * so `BKE_main_merge()` can bind those linked IDs to the destination's local IDs cleanly. */
  if (post_link_filepath != nullptr && post_link_filepath[0] != '\0') {
    bool has_circular_ref_lib = false;
    for (Library &lib : bmain->libraries) {
      if (lib.runtime != nullptr && STREQ(lib.runtime->filepath_abs, post_link_filepath)) {
        has_circular_ref_lib = true;
        break;
      }
    }
    if (!has_circular_ref_lib) {
      STRNCPY(bmain->filepath, post_link_filepath);
    }
  }

  /* Mark all library linked objects to be updated. */
  BKE_main_lib_objects_recalc_all(bmain);
  IMB_colormanagement_check_file_config(bmain);

  /* Append, rather than linking */
  BKE_blendfile_append(lapp_context, reports);

  /* Instantiate loose data in the scene (e.g. add object to the active collection). */
  BKE_blendfile_link_append_instantiate_loose(lapp_context, reports);

  if (r_placed_objects) {
    *r_placed_objects = copybuffer_placed_objects(lapp_context, bmain);
  }

  BKE_blendfile_link_append_context_finalize(lapp_context);

  /* This must be unset, otherwise these object won't link into other scenes from this blend
   * file. */
  BKE_main_id_tag_all(bmain, ID_TAG_PRE_EXISTING, false);

  /* Recreate dependency graph to include new objects. */
  DEG_relations_tag_update(bmain);
}

Main *BKE_copybuffer_read(Main &reference_bmain,
                          const char *libname,
                          ReportList *reports,
                          const uint64_t id_types_mask)
{
  Main *bmain_src = BKE_main_new();
  /* Copy colorspace for proper working-space conversion, but leave `bmain_src->filepath` empty
   * during linking so references back to `reference_bmain.filepath` are preserved as linked IDs
   * for `BKE_main_merge()` to bind to destination local IDs. */
  bmain_src->colorspace = reference_bmain.colorspace;

  /* NOTE: No recursive append here (no `BLO_LIBLINK_APPEND_RECURSIVE`), external linked data
   * should remain linked. */
  const int flag = 0;
  const int id_tag_extra = 0;
  LibraryLink_Params liblink_params;
  BLO_library_link_params_init(&liblink_params, bmain_src, flag, id_tag_extra);

  BlendfileLinkAppendContext *lapp_context = BKE_blendfile_link_append_context_new(
      &liblink_params);
  BKE_blendfile_link_append_context_library_add(lapp_context, libname, nullptr);

  const int num_pasted = BKE_blendfile_link_append_context_item_idtypes_from_library_add(
      lapp_context, reports, id_types_mask, 0);
  if (num_pasted == BLENDFILE_LINK_APPEND_INVALID) {
    BKE_blendfile_link_append_context_free(lapp_context);
    BKE_main_free(bmain_src);
    return nullptr;
  }

  copybuffer_append(lapp_context, bmain_src, reports, false, reference_bmain.filepath);

  BKE_blendfile_link_append_context_free(lapp_context);
  return bmain_src;
}

int BKE_copybuffer_paste(bContext *C,
                         const char *libname,
                         const int flag,
                         ReportList *reports,
                         const uint64_t id_types_mask,
                         int *r_placed_objects)
{
  if (r_placed_objects) {
    *r_placed_objects = 0;
  }
  Main *bmain = CTX_data_main(C);
  Scene *scene = CTX_data_scene(C);
  ViewLayer *view_layer = CTX_data_view_layer(C);
  View3D *v3d = CTX_wm_view3d(C); /* may be nullptr. */
  const int id_tag_extra = 0;

  /* NOTE: No recursive append here, external linked data should remain linked. */
  BLI_assert((flag & BLO_LIBLINK_APPEND_RECURSIVE) == 0);

  LibraryLink_Params liblink_params;
  BLO_library_link_params_init_with_context(
      &liblink_params, bmain, flag, id_tag_extra, scene, view_layer, v3d);

  BlendfileLinkAppendContext *lapp_context = BKE_blendfile_link_append_context_new(
      &liblink_params);
  BKE_blendfile_link_append_context_library_add(lapp_context, libname, nullptr);

  const int num_pasted = BKE_blendfile_link_append_context_item_idtypes_from_library_add(
      lapp_context, reports, id_types_mask, 0);
  /* Angelo: nothing to paste (no ID of the requested types in the buffer) changes nothing, the
   * selection included: the caller cancels without an Undo step. */
  if (ELEM(num_pasted, BLENDFILE_LINK_APPEND_INVALID, 0)) {
    BKE_blendfile_link_append_context_free(lapp_context);
    return 0;
  }

  BKE_view_layer_base_deselect_all(*bmain, scene, view_layer);

  copybuffer_append(lapp_context, bmain, reports, true, nullptr, r_placed_objects);

  /* When doing regular, basic pasting of IDs, clear the CLIPBOARD_MARK flag. */
  BKE_main_id_flag_all(bmain, ID_FLAG_CLIPBOARD_MARK, false);

  BKE_blendfile_link_append_context_free(lapp_context);
  return num_pasted;
}

/** \} */

}  // namespace blender
