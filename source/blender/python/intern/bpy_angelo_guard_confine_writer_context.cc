/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <bit>
#include <cstddef>
#include <cstdint>
#include <optional>
#include <set>
#include <string>

#include "BLI_fileops.hh"
#include "BLI_index_range.hh"
#include "BLI_listbase_iterator.hh"
#include "BLI_path_utils.hh"
#include "BLI_span.hh"
#include "BLI_string.hh"
#include "BLI_string_ref.hh"

#include "BKE_blender_project.hh"
#include "BKE_main.hh"
#include "BKE_path_templates.hh"

#include "DNA_ID.h"
#include "DNA_node_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"

#include "RNA_access.hh"
#include "RNA_prototypes.hh"
#include "RNA_types.hh"

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_writer_restore.hh"
#include "bpy_angelo_guard_sha256.hh"

namespace blender::angelo_guard {
namespace {

using bke::path_templates::Error;
using bke::path_templates::ErrorType;
using bke::path_templates::VariableMap;
using TemplateNames = std::set<std::string>;

void append_field(std::string &context, const StringRef value)
{
  if (!value.is_empty()) {
    context.append(value.data(), value.size());
  }
  context.push_back('\0');
}

bool add_template_names(TemplateNames &names, const StringRef pattern)
{
  if (!BKE_path_contains_template_syntax(pattern)) {
    return true;
  }
  /* Unknown variables can be compared at both endpoints. Invalid syntax cannot establish which
   * variables the writer reads, e.g. a File Output still may substitute frame digits first. */
  for (const Error &error : BKE_path_validate_template(pattern, VariableMap{})) {
    if (error.type != ErrorType::UNKNOWN_VARIABLE) {
      return false;
    }
  }
  size_t offset = 0;
  while (const auto expression = bke::path_templates::next_template_variable_expression(pattern, offset)) {
    const StringRef name = expression->variable_name;
    names.emplace(name.data(), name.size());
    offset = expression->byte_range.one_after_last();
  }
  return true;
}

bool add_file_output_template_names(TemplateNames &names, const FileOutputWriterInstance &input)
{
  const auto &storage = *static_cast<const NodeCompositorFileOutput *>(input.node->storage);
  const char *prefix = storage.file_name ? storage.file_name : "";
  /* File Output substitutes the joined pattern, including item names even though their RNA
   * property does not carry the path template flag. Multilayer output uses the prefix alone. */
  const auto add_pattern = [&](const char *suffix) {
    const std::string filename = std::string(prefix) + suffix;
    char path[FILE_MAX];
    STRNCPY(path, storage.directory);
    BLI_path_append(path, sizeof(path), filename.c_str());
    return add_template_names(names, path);
  };
  if (!add_pattern("")) {
    return false;
  }
  if (input.item) {
    return add_pattern(input.item->name ? input.item->name : "");
  }
  for (const NodeCompositorFileOutputItem &item : Span(storage.items, storage.items_count)) {
    if (!add_pattern(item.name ? item.name : "")) {
      return false;
    }
  }
  return true;
}

void append_template_values(std::string &context,
                            const TemplateNames &names,
                            const VariableMap &variables)
{
  for (const std::string &name : names) {
    if (const auto text = variables.get_string(name)) {
      append_field(context, "string");
      append_field(context, *text);
    }
    else if (const auto path = variables.get_filepath(name)) {
      append_field(context, "path");
      append_field(context, *path);
    }
    else if (const auto integer = variables.get_integer(name)) {
      append_field(context, "integer");
      append_field(context, std::to_string(*integer));
    }
    else if (const auto real = variables.get_float(name)) {
      append_field(context, "float");
      append_field(context, std::to_string(std::bit_cast<uint64_t>(*real)));
    }
    else {
      append_field(context, "missing");
    }
  }
}

void append_render_context(std::string &context,
                           const TemplateNames &names,
                           const VariableMap &general,
                           const Scene &scene,
                           const bNode *node)
{
  VariableMap variables = general;
  BKE_add_template_variables_for_render_path(variables, scene);
  if (node) {
    BKE_add_template_variables_for_node(variables, *node);
  }
  append_field(context, std::to_string(scene.id.session_uid));
  append_template_values(context, names, variables);
  if (names.contains("camera_name") && !general.contains("camera_name")) {
    /* The render may select any of these cameras as it advances through the timeline. */
    for (const TimeMarker &marker : scene.markers) {
      if (marker.camera) {
        append_field(context, std::to_string(marker.frame));
        append_field(context, marker.camera->id.name + 2);
      }
    }
    append_field(context, "");
  }
}

}  // namespace

std::optional<WriterValueDigest> writer_path_context(const Main &main,
                                                    PointerRNA &ptr,
                                                    PropertyRNA *property)
{
  std::string context;
  if (ptr.owner_id->lib) {
    append_field(context, "library");
    append_field(context, BKE_main_blendfile_path_from_library(*ptr.owner_id->lib));
  }
  if (ptr.type == RNA_MultiresModifier) {
    /* The modifier's filepath actually lives on its object's mesh. */
    const auto *mesh = static_cast<const ID *>(id_cast<const Object *>(ptr.owner_id)->data);
    if (!mesh) {
      return std::nullopt;
    }
    append_field(context, "multires mesh");
    append_field(context, std::to_string(mesh->session_uid));
    append_field(context, ID_BLEND_PATH(&main, mesh));
  }

  const auto output = writer_file_output_instance(ptr);
  const PropertySubType subtype = RNA_property_subtype(property);
  const bool is_path = subtype == PROP_FILEPATH || subtype == PROP_DIRPATH || subtype == PROP_FILENAME;
  const bool supports_templates = RNA_property_flag(property) & PROP_PATH_SUPPORTS_TEMPLATES;
  if (!output && !is_path && !supports_templates && context.empty()) {
    return WriterValueDigest{};
  }
  bool needs_cwd = bool(output);
  TemplateNames names;
  if (output) {
    if (!add_file_output_template_names(names, *output)) {
      return std::nullopt;
    }
  }
  else if ((is_path || supports_templates) && RNA_property_type(property) == PROP_STRING) {
    const std::string path = RNA_property_string_get(&ptr, property);
    if (supports_templates && !add_template_names(names, path)) {
      return std::nullopt;
    }
    /* Filepaths can be resolved from the working directory. For other inputs, the writer's
     * separate path properties carry that context. Templates can expand into a relative path. */
    needs_cwd = !names.empty() || BLI_path_is_rel(path.c_str()) ||
                !BLI_path_is_abs_from_cwd(path.c_str()) ||
                (BLI_path_is_win32_drive(path.c_str()) && !BLI_path_is_win32_drive_with_slash(path.c_str()));
  }
  if (needs_cwd) {
    char cwd[FILE_MAX];
    if (BLI_current_working_dir(cwd, sizeof(cwd)) == nullptr) {
      return std::nullopt;
    }
    append_field(context, "working directory");
    append_field(context, cwd);
  }
  if (!names.empty()) {
    append_field(context, "templates");
    append_field(context, std::to_string(names.size()));
    for (const std::string &name : names) {
      append_field(context, name);
    }
    VariableMap general;
    BKE_blender_project_read_callback(&main, [&](const bke::BlenderProject *project) {
      BKE_add_template_variables_general(general, ptr.owner_id, project);
    });
    if (output) {
      /* A compositor tree may produce output for more than the script's active scene. */
      if (main.scenes.is_empty()) {
        BKE_add_template_variables_for_node(general, *output->node);
        append_template_values(context, names, general);
      }
      else {
        for (const Scene &scene : main.scenes) {
          append_render_context(context, names, general, scene, output->node);
        }
      }
    }
    else if (RNA_property_path_template_type(property) == PROP_VARIABLES_RENDER_OUTPUT &&
             ptr.owner_id->id_type() == ID_SCE)
    {
      append_render_context(context, names, general, *id_cast<const Scene *>(ptr.owner_id), nullptr);
    }
    else {
      append_template_values(context, names, general);
    }
  }

  WriterValueDigest digest{};
  if (!context.empty()) {
    sha256(context.data(), context.size(), digest.data());
  }
  return digest;
}

}  // namespace blender::angelo_guard
