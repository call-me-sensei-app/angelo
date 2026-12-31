/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file Operator preflights for writers called by Angelo's own code. */

#include <cstring>
#include <string>

#include "BKE_blender_project.hh"
#include "BKE_context.hh"
#include "BKE_image_format.hh"
#include "BKE_lib_id.hh"
#include "BKE_main.hh"
#include "BKE_path_templates.hh"

#include "BLI_path_utils.hh"
#include "BLI_string.hh"
#include "BLI_utildefines.hh"

#include "DNA_scene_types.h"

#include "RNA_access.hh"

#include "WM_types.hh"

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_writer_ops.hh"

namespace blender::angelo_guard {

/** The absolute form of a path as Blender's writers read it (`//` is the open file's folder). */
std::string operator_absolute_path(const char *value)
{
  char path[FILE_MAX];
  STRNCPY(path, value);
  const std::string document = global_blendfile_path();
  BLI_path_abs(path, document.c_str());
  return path;
}

/** Whether a Blender writer may write `value` for Angelo's own code: the open document over itself, or where C says
 * Angelo may write (writable.cc). */
static bool angelo_may_write(const char *value)
{
  if (value == nullptr || value[0] == '\0') {
    return true;
  }
  const std::string path = operator_absolute_path(value);
  const std::string document = global_blendfile_path();
  if (!document.empty() && BLI_path_cmp(document.c_str(), path.c_str()) == 0) {
    return true; /* Saving the open document to its own path. */
  }
  return may_write_for(path, nullptr, true);
}

/** A writer operator Angelo's own (unconfined) Python called: every file or folder it is given must be one C says
 * Angelo may write, whatever Python state named it (the review of piece 10, ruling 5). A writer is an operator whose
 * file browser saves (`check_existing` defaults on: `FILE_SAVE`, Python's `ExportHelper`), every exporter included,
 * decided here for all of them rather than per operator. */
/** What a render writes for the scene's current frame: `render.filepath` with its frame, extension and template
 * values (the scene's and its camera's names now). Empty when it can't be expanded. */
static std::string render_output_now(Main *bmain, Scene *scene)
{
  bke::path_templates::VariableMap variables;
  BKE_blender_project_read_callback(bmain, [&](const bke::BlenderProject *project) {
    BKE_add_template_variables_general(variables, &scene->id, project);
  });
  BKE_add_template_variables_for_render_path(variables, *scene);
  char filepath[FILE_MAX];
  const Vector<bke::path_templates::Error> errors = BKE_image_path_from_imformat(filepath,
                                                                                 scene->r.pic,
                                                                                 BKE_main_blendfile_path(bmain),
                                                                                 &variables,
                                                                                 scene->r.cfra,
                                                                                 &scene->r.im_format,
                                                                                 (scene->r.scemode & R_EXTENSION) != 0,
                                                                                 true,
                                                                                 nullptr);
  return errors.is_empty() ? std::string(filepath) : std::string();
}

/** Resolve the scene `RENDER_OT_render` / `RENDER_OT_opengl` actually renders, matching
 * `screen_render_exec` (`use_sequencer_scene` -> `CTX_data_sequencer_scene`, then `scene` override
 * via `screen_render_single_layer_set`) and `screen_opengl_render_init` (`sequencer` ->
 * `CTX_data_sequencer_scene`). */
Scene *render_target_scene(bContext *C, const wmOperatorType *ot, PointerRNA *ptr)
{
  const bool is_opengl = ot != nullptr && STREQ(ot->idname, "RENDER_OT_opengl");
  bool use_seq_scene = false;
  if (ptr != nullptr) {
    const char *seq_prop = is_opengl ? "sequencer" : "use_sequencer_scene";
    if (PropertyRNA *prop = RNA_struct_find_property(ptr, seq_prop);
        prop != nullptr && RNA_property_type(prop) == PROP_BOOLEAN)
    {
      use_seq_scene = RNA_property_boolean_get(ptr, prop);
    }
  }
  Scene *scene = use_seq_scene ? CTX_data_sequencer_scene(C) : CTX_data_scene(C);
  if (scene == nullptr || is_opengl || ptr == nullptr) {
    return scene;
  }
  if (PropertyRNA *prop = RNA_struct_find_property(ptr, "scene");
      prop != nullptr && RNA_property_type(prop) == PROP_STRING && RNA_property_is_set(ptr, prop))
  {
    const std::string name = RNA_property_string_get(ptr, prop);
    if (!name.empty()) {
      if (Main *bmain = CTX_data_main(C)) {
        if (Scene *named = reinterpret_cast<Scene *>(
                BKE_libblock_find_name(bmain, ID_SCE, name.c_str())))
        {
          return named;
        }
      }
    }
  }
  return scene;
}

/** Blender's render writers write the scene's own output path (`render.filepath`), a value from scene data. */
const char *render_writer_refusal(bContext *C, wmOperatorType *ot, PointerRNA *ptr)
{
  if (!STREQ(ot->idname, "RENDER_OT_render") && !STREQ(ot->idname, "RENDER_OT_opengl")) {
    return nullptr;
  }
  const bool writes = (RNA_struct_find_property(ptr, "write_still") && RNA_boolean_get(ptr, "write_still")) ||
                      (RNA_struct_find_property(ptr, "animation") && RNA_boolean_get(ptr, "animation"));
  Scene *scene = render_target_scene(C, ot, ptr);
  if (!writes || scene == nullptr || scene->r.pic[0] == '\0') {
    return nullptr;
  }
  if (strchr(scene->r.pic, '{') != nullptr) {
    /* Template values (the scene's or camera's name) are data a script changes without setting this path: what it
     * expands to now is judged, never the text the person typed (the re-read of 9dcfb883ebb, SHOULD-3). */
    const std::string now = render_output_now(CTX_data_main(C), scene);
    return !now.empty() && may_write_for(now, nullptr, true) ? nullptr : WRITE;
  }
  /* The person's own output path counts here, for this property only (the re-review of piece 10, SHOULD 2). */
  const std::string tag = typed_tag(&scene->id, &scene->r, "filepath");
  return may_write_for(operator_absolute_path(scene->r.pic), &tag, true) ? nullptr : WRITE;
}

const char *writer_refusal(PointerRNA *ptr)
{
  PropertyRNA *check = RNA_struct_find_property(ptr, "check_existing");
  if (check == nullptr || RNA_property_type(check) != PROP_BOOLEAN || !RNA_property_boolean_get_default(ptr, check)) {
    return nullptr;
  }
  std::string directory;
  bool refused = false;
  RNA_STRUCT_BEGIN (ptr, prop) { /* `break`, never `return`: the macro's end frees its iterator. */
    if (RNA_property_type(prop) == PROP_STRING && (RNA_property_subtype(prop) == PROP_FILEPATH ||
                                            RNA_property_subtype(prop) == PROP_DIRPATH)) {
      const std::string value = RNA_property_string_get(ptr, prop);
      if (!angelo_may_write(value.c_str())) {
        refused = true;
        break;
      }
      if (STREQ(RNA_property_identifier(prop), "directory")) {
        directory = value;
      }
    }
  }
  RNA_STRUCT_END;
  if (!refused && !directory.empty()) {
    PropertyRNA *files = RNA_struct_find_property(ptr, "files");
    if (files != nullptr && RNA_property_type(files) == PROP_COLLECTION) {
      RNA_PROP_BEGIN (ptr, item, files) {
        const std::string joined = directory + SEP_STR + RNA_string_get(&item, "name");
        if (!angelo_may_write(joined.c_str())) {
          refused = true;
          break;
        }
      }
      RNA_PROP_END;
    }
  }
  return refused ? WRITE : nullptr;
}

}  // namespace blender::angelo_guard
