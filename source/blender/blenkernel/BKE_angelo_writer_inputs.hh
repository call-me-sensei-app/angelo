/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bke
 * What Blender's render writers build their output paths from (Angelo, `BLI_angelo_writers.hh`): each input is a
 * property of data in a data-block; the first is the property the path is read from (the tag).
 */

#include "BLI_angelo_writers.hh"
#include "BLI_function_ref.hh"
#include "BLI_string_ref.hh"
#include "BLI_vector.hh"

namespace blender {

struct ID;
struct NodesModifierBake;
struct NodesModifierData;
struct Object;
struct ReportList;
struct Scene;
struct bNode;
struct bNodeTree;

namespace bke::path_templates {
class VariableMap;
}

using AngeloWriterInputs = Vector<angelo_writers::Input, 16>;

/** Report the localized write failure to the person and retain its English text for job readers. */
void BKE_angelo_report_write_error(ReportList *reports, const char *reason, const char *path);
/** Format the same diagnostic for writers that report through the window manager. */
void BKE_angelo_report_write_error(const char *reason,
                                    const char *path,
                                    FunctionRef<void(const char *shown, const char *english)> report);

/** The render output of `scene`: its output path (the tag), extension and format, view suffixes and, when the path
 * holds templates, the values they expand to (the scene's and its cameras' names, resolution, frame rate). */
AngeloWriterInputs BKE_angelo_render_inputs(const Scene &scene);

/** Length of the resolved Directory prefix in the compositor's image path. -1 when the name
 * leaves Directory, or the expanded Directory cannot be established. */
int BKE_angelo_file_output_directory_prefix(StringRefNull directory,
                                            const char *blendfile_path,
                                            const bke::path_templates::VariableMap &variables,
                                            const char *image_path);

/** A File Output node's paths: its folder (the tag), file name, item names and format, and the scene values its
 * templates and view suffixes expand to. A single-layer file names its item by index and socket identifier.
 * Pass a negative index for a multilayer file. `path_view` names the view already expanded in the
 * compositor path (empty for a single file). Null lets the image writer add separate-view suffixes.
 * `joined_name_leaves_directory` is determined from the evaluated path built by the compositor. */
AngeloWriterInputs BKE_angelo_file_output_inputs(const Scene &scene,
                                                const bNodeTree &tree,
                                                const bNode &node,
                                                int item_index,
                                                int item_identifier,
                                                const char *path_view,
                                                bool joined_name_leaves_directory);

/** The external file of `id`'s custom data (a mesh's multires displacements, written on every save and autosave):
 * the `filepath` of each Multires modifier on an object that uses `id` (where a script sets it, the tag), and `id`
 * itself (judged when a script made it). */
AngeloWriterInputs BKE_angelo_custom_data_external_inputs(const ID &id);

/** A geometry-nodes bake's folders (its bakes, their packed files unpacked), from the path the bake will use
 * (#bke::bake::get_node_bake_path): with `bake` given, its own folder when it uses a custom path (the tag), else the
 * modifier's bake folder (the tag) and the names the default folder is made of; plus whether it uses a custom path
 * and its target. Without `bake` (a writer for every bake of the modifier), the union of both. */
AngeloWriterInputs BKE_angelo_bake_inputs(const Object &object,
                                          const NodesModifierData &nmd,
                                          const NodesModifierBake *bake = nullptr);

/** The effective directory setting read by get_node_bake_path, or an empty string. */
const char *BKE_angelo_bake_directory_setting(const NodesModifierData &nmd,
                                             const NodesModifierBake &bake);

}  // namespace blender
