/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 */

#include <cstddef>
#include <cstring>
#include <initializer_list>
#include <string>
#include <string_view>

#include "MEM_guardedalloc.h"

#include "BLI_angelo_writers.hh"
#include "BLI_listbase_iterator.hh"
#include "BLI_path_utils.hh"
#include "BLI_span.hh"
#include "BLI_string.hh"
#include "BLI_string_ref.hh"
#include "BLI_utildefines.hh"

#include "BLT_translation.hh"

#include "DNA_ID.h"
#include "DNA_image_types.h"
#include "DNA_modifier_types.h"
#include "DNA_node_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"

#include "BKE_angelo_writer_inputs.hh"
#include "BKE_global.hh"
#include "BKE_main.hh"
#include "BKE_path_templates.hh"
#include "BKE_report.hh"
#include "BKE_scene.hh"

#include "DEG_depsgraph_query.hh"

namespace blender {

using angelo_writers::InputKind;
using angelo_writers::Property;

void BKE_angelo_report_write_error(const char *reason,
                                    const char *path,
                                    FunctionRef<void(const char *, const char *)> report)
{
  constexpr const char *format = N_("%s: '%s'");
  char *english = BLI_sprintfN(format, reason, path);
  char *shown = BLI_sprintfN(RPT_(format), RPT_(reason), path);
  report(shown, english);
  MEM_delete(shown);
  MEM_delete(english);
}

void BKE_angelo_report_write_error(ReportList *reports, const char *reason, const char *path)
{
  BKE_angelo_report_write_error(reason, path, [&](const char *shown, const char *english) {
    BKE_report_translated(reports, RPT_ERROR, shown, english);
  });
}

static void render_view_inputs(const Scene &scene, AngeloWriterInputs &inputs)
{
  for (const SceneRenderView &view : scene.r.views) {
    if (BKE_scene_multiview_is_render_view_active(&scene.r, &view)) {
      inputs.append({InputKind::NamePart, &scene.id, &view, Property::SceneRenderView_file_suffix});
    }
  }
}

/** What a scene adds to an output path when the path uses templates. */
static void scene_value_inputs(const Scene &scene, const bool templates, AngeloWriterInputs &inputs)
{
  const ID *owner = &scene.id;
  inputs.append({InputKind::Refinement, owner, &scene.r, Property::RenderSettings_use_multiview});
  inputs.append({InputKind::Refinement, owner, &scene.r, Property::RenderSettings_views_format});
  inputs.append({InputKind::Refinement, owner, &scene.r.im_format, Property::ImageFormatSettings_views_format});
  if (!templates) {
    return;
  }
  inputs.append({InputKind::NamePart, owner, owner, Property::ID_name});
  inputs.append({InputKind::Refinement, owner, &scene, Property::Scene_camera});
  for (const Property property : {Property::RenderSettings_resolution_x,
                                  Property::RenderSettings_resolution_y,
                                  Property::RenderSettings_resolution_percentage,
                                  Property::RenderSettings_fps,
                                  Property::RenderSettings_fps_base}) {
    inputs.append({InputKind::Refinement, owner, &scene.r, property});
  }
  /* `{camera_name}`: the scene's camera and every camera a marker binds (a person's render with camera markers). */
  if (scene.camera != nullptr) {
    inputs.append({InputKind::NamePart, &scene.camera->id, &scene.camera->id, Property::ID_name});
  }
  for (const TimeMarker &marker : scene.markers) {
    inputs.append({InputKind::Refinement, owner, &marker, Property::TimelineMarker_camera});
    if (marker.camera != nullptr) {
      inputs.append({InputKind::NamePart, &marker.camera->id, &marker.camera->id, Property::ID_name});
    }
  }
}

AngeloWriterInputs BKE_angelo_render_inputs(const Scene &scene)
{
  AngeloWriterInputs inputs;
  const Scene &original = *DEG_get_original(&scene);
  const ID *owner = &original.id;
  const RenderData &render = original.r;
  inputs.append({InputKind::Location, owner, &render, Property::RenderSettings_filepath});
  inputs.append({InputKind::Refinement, owner, &render, Property::RenderSettings_use_file_extension});
  inputs.append({InputKind::Refinement, owner, &render.im_format, Property::ImageFormatSettings_file_format});
  inputs.append({InputKind::Refinement, owner, &render.im_format, Property::ImageFormatSettings_media_type});
#ifdef WITH_FFMPEG
  inputs.append({InputKind::Refinement, owner, &render.ffcodecdata, Property::FFmpegSettings_format});
#endif
  if (render.im_format.views_format == R_IMF_VIEWS_INDIVIDUAL &&
      (BKE_scene_multiview_num_views_get(&render) > 1 || render.im_format.media_type == MEDIA_TYPE_VIDEO))
  {
    render_view_inputs(original, inputs);
  }
  scene_value_inputs(original, strchr(scene.r.pic, '{') != nullptr, inputs);
  return inputs;
}

static bool uses_node_name(const StringRef pattern)
{
  size_t offset = 0;
  while (const auto expression = bke::path_templates::next_template_variable_expression(pattern, offset)) {
    if (expression->variable_name == "node_name") {
      return true;
    }
    offset = expression->byte_range.one_after_last();
  }
  return false;
}

int BKE_angelo_file_output_directory_prefix(const StringRefNull directory,
                                            const char *blendfile_path,
                                            const bke::path_templates::VariableMap &variables,
                                            const char *image_path)
{
  char expanded_directory[FILE_MAX];
  STRNCPY(expanded_directory, directory.c_str());
  /* The writer's join ensures this separator before substitution, even for an empty directory. */
  BLI_path_slash_ensure(expanded_directory, sizeof(expanded_directory));
  if (BKE_path_contains_template_syntax(directory) &&
      !BKE_path_apply_template(expanded_directory, sizeof(expanded_directory), variables).is_empty())
  {
    return -1;
  }
  BLI_path_abs(expanded_directory, blendfile_path);
  BLI_path_abs_from_cwd(expanded_directory, sizeof(expanded_directory));

  char absolute_image_path[FILE_MAX];
  STRNCPY(absolute_image_path, image_path);
  BLI_path_abs_from_cwd(absolute_image_path, sizeof(absolute_image_path));
  char relative_path[FILE_MAX];
  if (!BLI_path_relative_to(absolute_image_path,
                            expanded_directory,
                            false,
                            relative_path,
                            sizeof(relative_path)) ||
      relative_path[0] == '\0')
  {
    return -1;
  }
  const std::string_view image(image_path), relative(relative_path);
  return image.ends_with(relative) ? int(image.size() - relative.size()) : -1;
}

AngeloWriterInputs BKE_angelo_file_output_inputs(const Scene &scene,
                                                const bNodeTree &tree,
                                                const bNode &node,
                                                const int item_index,
                                                const int item_identifier,
                                                const char *path_view,
                                                const bool joined_name_leaves_directory)
{
  AngeloWriterInputs inputs;
  const ID *owner = &tree.id;
  inputs.append({InputKind::Location, owner, &node, Property::CompositorNodeOutputFile_directory});
  inputs.append({InputKind::NamePart, owner, &node, Property::CompositorNodeOutputFile_file_name});
  inputs.last().joined_name_leaves_folder = joined_name_leaves_directory;
  inputs.append({InputKind::Refinement, owner, &node, Property::CompositorNodeOutputFile_use_file_extension});
  const NodeCompositorFileOutput *storage = static_cast<const NodeCompositorFileOutput *>(node.storage);
  if (storage == nullptr) {
    return inputs;
  }
  const ImageFormatData *format = &storage->format;
  const Span<NodeCompositorFileOutputItem> items(storage->items, storage->items_count);
  const char *file_name = storage->file_name ? storage->file_name : "";
  const char *item_name = "";
  if (item_index < 0) {
    /* The multilayer writer puts these names in the EXR. Its filename comes from the node. */
    for (const NodeCompositorFileOutputItem &item : items) {
      inputs.append({InputKind::Refinement, owner, &item, Property::NodeCompositorFileOutputItem_name});
    }
  }
  else {
    /* The evaluated item usually has the same index. Match its identity if the original was reordered. */
    const NodeCompositorFileOutputItem *item = nullptr;
    if (items.index_range().contains(item_index) && items[item_index].identifier == item_identifier) {
      item = &items[item_index];
    }
    else {
      for (const NodeCompositorFileOutputItem &candidate : items) {
        if (candidate.identifier == item_identifier) {
          item = &candidate;
          break;
        }
      }
    }
    if (item != nullptr) {
      item_name = item->name ? item->name : "";
      inputs.append({InputKind::NamePart, owner, item, Property::NodeCompositorFileOutputItem_name});
      inputs.last().joined_name_leaves_folder = joined_name_leaves_directory;
      if (item->override_node_format) {
        format = &item->format;
      }
    }
    else {
      /* The evaluated output has an item that the original no longer has. Its setter is unknown. */
      inputs.append({InputKind::NamePart, owner, nullptr, Property::UnknownPath});
    }
  }
  inputs.append({InputKind::Refinement, owner, format, Property::ImageFormatSettings_file_format});
  inputs.append({InputKind::Refinement, owner, format, Property::ImageFormatSettings_media_type});
  const bool templates = strchr(storage->directory, '{') || strchr(file_name, '{') || strchr(item_name, '{');
  if (templates) {
    /* The file name and item name are concatenated before the template is expanded. */
    if (uses_node_name(storage->directory) || uses_node_name(std::string(file_name) + item_name)) {
      inputs.append({InputKind::NamePart, owner, &node, Property::Node_name});
      /* Template string values are sanitized. The joined path already accounts for the node name. */
      inputs.last().joined_name_leaves_folder = false;
    }
  }
  if (path_view && path_view[0]) {
    for (const SceneRenderView &view : scene.r.views) {
      if (STREQ(view.name, path_view)) {
        inputs.append({InputKind::NamePart, &scene.id, &view, Property::SceneRenderView_file_suffix});
        break;
      }
    }
  }
  else if (!path_view && format->views_format == R_IMF_VIEWS_INDIVIDUAL &&
           BKE_scene_multiview_num_views_get(&scene.r) > 1)
  {
    /* The image writer adds suffixes for the separate views after compositing. */
    render_view_inputs(scene, inputs);
  }
  scene_value_inputs(scene, templates, inputs);
  return inputs;
}

AngeloWriterInputs BKE_angelo_custom_data_external_inputs(const ID &id)
{
  AngeloWriterInputs inputs;
  /* `MultiresModifier.filepath` is kept in the mesh's custom data but set through the object's modifier: its tag is
   * the object's. Only meshes keep external data; a save writes the document in G_MAIN. */
  if (GS(id.name) == ID_ME && G_MAIN != nullptr) {
    /* By session uid, never by address: a .blend write hands its writers a temporary copy of the mesh
     * (writefile.cc's ID buffer), with the original's uid. */
    for (const Object &object : G_MAIN->objects) {
      const ID *data = static_cast<const ID *>(object.data);
      if (data == nullptr || data->session_uid != id.session_uid) {
        continue;
      }
      for (const ModifierData &md : object.modifiers) {
        if (md.type == eModifierType_Multires) {
          inputs.append({InputKind::Location, &object.id, &md, Property::MultiresModifier_filepath});
        }
      }
    }
  }
  inputs.append({InputKind::Location, &id, nullptr, Property::None});
  return inputs;
}

AngeloWriterInputs BKE_angelo_bake_inputs(const Object &object,
                                          const NodesModifierData &nmd,
                                          const NodesModifierBake *bake)
{
  AngeloWriterInputs inputs;
  /* Only the path the bake reads (get_node_bake_path): a custom path makes the bake's own folder the one written,
   * and the modifier's folder no input of it (a custom path set by the writing chat on data another chat made was
   * refused through the modifier's unused folder: the review of 09b0db7e4be's lane, the GN custom-path case). */
  const bool custom_path = bake && (bake->flag & NODES_MODIFIER_BAKE_CUSTOM_PATH);
  if (custom_path) {
    inputs.append({InputKind::Location, &object.id, bake, Property::NodesModifierBake_directory});
  }
  else {
    inputs.append({InputKind::Location, &object.id, &nmd, Property::NodesModifier_bake_directory});
  }
  const bool inherits_target = bake == nullptr ||
                               bake->bake_target == NODES_MODIFIER_BAKE_TARGET_INHERIT;
  if (inherits_target) {
    inputs.append({InputKind::Refinement, &object.id, &nmd, Property::NodesModifier_bake_target});
  }
  if (bake != nullptr) {
    inputs.append({InputKind::Refinement, &object.id, bake, Property::NodesModifierBake_use_custom_path});
    inputs.append({InputKind::Refinement, &object.id, bake, Property::NodesModifierBake_bake_target});
  }
  /* The default folder is named after the object and the modifier: their names only while it is the one used (no
   * folder set; the re-read of cf5befe2877, M6: a name is an input only where the path uses it). */
  if (!custom_path && (nmd.bake_directory == nullptr || nmd.bake_directory[0] == '\0')) {
    inputs.append({InputKind::NamePart, &object.id, &nmd, Property::Modifier_name});
    inputs.append({InputKind::NamePart, &object.id, &object.id, Property::ID_name});
  }
  return inputs;
}

const char *BKE_angelo_bake_directory_setting(const NodesModifierData &nmd,
                                             const NodesModifierBake &bake)
{
  const char *setting = (bake.flag & NODES_MODIFIER_BAKE_CUSTOM_PATH) ? bake.directory :
                                                                      nmd.bake_directory;
  return setting ? setting : "";
}

}  // namespace blender
