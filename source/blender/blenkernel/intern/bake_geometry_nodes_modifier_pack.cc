/* SPDX-FileCopyrightText: 2024 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 */

#include <initializer_list>
#include <string_view>

#include "BKE_angelo_writer_inputs.hh"
#include "BKE_bake_geometry_nodes_modifier.hh"
#include "BKE_bake_geometry_nodes_modifier_pack.hh"
#include "BKE_library.hh"
#include "BKE_main.hh"
#include "BKE_packedFile.hh"
#include "BKE_path_templates.hh"
#include "BKE_report.hh"

#include "DNA_modifier_types.h"
#include "DNA_object_types.h"

#include "MOD_nodes.hh"

#include "BLI_fileops.hh"
#include "BLI_path_utils.hh"
#include "BLI_string.hh"

#include "DEG_depsgraph.hh"

namespace blender::bke::bake {

static Vector<NodesModifierBakeFile> pack_files_from_directory(const StringRefNull directory,
                                                               const StringRef required_suffix,
                                                               ReportList *reports)
{
  if (!BLI_is_dir(directory.c_str())) {
    BKE_reportf(reports, RPT_ERROR, "%s is not a directory", directory.c_str());
    return {};
  }

  direntry *dir_entries = nullptr;
  const int dir_entries_num = BLI_filelist_dir_contents(directory.c_str(), &dir_entries);
  BLI_SCOPED_DEFER([&]() { BLI_filelist_free(dir_entries, dir_entries_num); });

  Vector<NodesModifierBakeFile> bake_files;
  for (const int i : IndexRange(dir_entries_num)) {
    const direntry &dir_entry = dir_entries[i];
    const StringRefNull dir_entry_path = dir_entry.path;
    const StringRefNull name = dir_entry.relname;
    if (FILENAME_IS_CURRPAR(name.c_str()) || !name.endswith(required_suffix)) {
      continue;
    }
    NodesModifierBakeFile bake_file;
    bake_file.name = BLI_strdup_null(name.c_str());
    bake_file.packed_file = BKE_packedfile_new(reports, dir_entry_path.c_str(), "");
    if (bake_file.packed_file) {
      bake_files.append(bake_file);
    }
  }

  return bake_files;
}

NodesModifierPackedBake *pack_bake_from_disk(const BakePath &bake_path, ReportList *reports)
{
  /* Other files in this directory are not frames, see #find_sorted_meta_files. */
  const Vector<NodesModifierBakeFile> meta_bake_files = pack_files_from_directory(
      bake_path.meta_dir, ".json", reports);
  if (meta_bake_files.is_empty()) {
    return nullptr;
  }

  const Vector<NodesModifierBakeFile> blob_bake_files = pack_files_from_directory(
      bake_path.blobs_dir, "", reports);

  NodesModifierPackedBake *packed_bake = MEM_new<NodesModifierPackedBake>(__func__);
  packed_bake->meta_files_num = meta_bake_files.size();
  packed_bake->blob_files_num = blob_bake_files.size();

  packed_bake->meta_files = MEM_new_array<NodesModifierBakeFile>(packed_bake->meta_files_num,
                                                                 __func__);
  packed_bake->blob_files = MEM_new_array<NodesModifierBakeFile>(packed_bake->blob_files_num,
                                                                 __func__);

  uninitialized_copy_n(meta_bake_files.data(), meta_bake_files.size(), packed_bake->meta_files);
  uninitialized_copy_n(blob_bake_files.data(), blob_bake_files.size(), packed_bake->blob_files);

  return packed_bake;
}

bool unpack_bake_to_disk(const NodesModifierPackedBake &packed_bake,
                         const BakePath &bake_path,
                         ReportList *reports)
{
  auto unpack_file = [&](const StringRefNull directory, const NodesModifierBakeFile &bake_file) {
    const char *name = bake_file.name;
    if (!name || !name[0] || BLI_path_slash_find(name) || STREQ(name, ".") ||
        angelo_writers::leaves_its_folder(name))
    {
      BKE_reportf(reports, RPT_ERROR, "Cannot write file: %s", name ? name : "");
      return false;
    }
    char file_path[FILE_MAX];
    BLI_path_join(file_path, sizeof(file_path), directory.c_str(), name);
    if (const char *refusal = angelo_writers::refusal(file_path)) {
      BKE_angelo_report_write_error(reports, refusal, file_path);
      return false;
    }
    if (!BLI_file_ensure_parent_dir_exists(file_path)) {
      BKE_reportf(reports, RPT_ERROR, "Cannot ensure directory: %s", directory.c_str());
      return false;
    }
    fstream fs(file_path, std::ios::out | std::ios::binary);
    if (bake_file.packed_file) {
      fs.write(static_cast<const char *>(bake_file.packed_file->data),
               bake_file.packed_file->size);
    }
    fs.close();
    if (fs.fail()) {
      BKE_reportf(reports, RPT_ERROR, "Cannot write file: %s", file_path);
      return false;
    }
    return true;
  };

  for (const NodesModifierBakeFile &bake_file :
       Span{packed_bake.meta_files, packed_bake.meta_files_num})
  {
    if (!unpack_file(bake_path.meta_dir, bake_file)) {
      return false;
    }
  }
  for (const NodesModifierBakeFile &bake_file :
       Span{packed_bake.blob_files, packed_bake.blob_files_num})
  {
    if (!unpack_file(bake_path.blobs_dir, bake_file)) {
      return false;
    }
  }
  return true;
}

PackGeometryNodesBakeResult pack_geometry_nodes_bake(Main &bmain,
                                                     ReportList *reports,
                                                     Object &object,
                                                     NodesModifierData &nmd,
                                                     NodesModifierBake &bake)
{
  if (bake.packed) {
    return PackGeometryNodesBakeResult::PackedAlready;
  }
  const std::optional<bake::BakePath> bake_path = get_node_bake_path(bmain, object, nmd, bake.id);
  if (!bake_path) {
    return PackGeometryNodesBakeResult::NoDataFound;
  }
  bake.packed = bake::pack_bake_from_disk(*bake_path, reports);
  if (!bake.packed) {
    return PackGeometryNodesBakeResult::NoDataFound;
  }
  nmd.runtime->cache->reset_cache(bake.id);
  bake.bake_target = NODES_MODIFIER_BAKE_TARGET_PACKED;
  DEG_id_tag_update(&object.id, ID_RECALC_GEOMETRY);
  return PackGeometryNodesBakeResult::Success;
}

static bool disk_bake_exists(const bke::bake::BakePath &path)
{
  return !find_sorted_meta_files(path.meta_dir).is_empty();
}

UnpackGeometryNodesBakeResult unpack_geometry_nodes_bake(Main &bmain,
                                                         ReportList *reports,
                                                         Object &object,
                                                         NodesModifierData &nmd,
                                                         NodesModifierBake &bake,
                                                         ePF_FileStatus how)
{
  if (!bake.packed) {
    return UnpackGeometryNodesBakeResult::NoPackedData;
  }
  if (StringRef(BKE_main_blendfile_path(&bmain)).is_empty()) {
    BKE_report(reports, RPT_ERROR, "Can only unpack bake if the current .blend file is saved");
    return UnpackGeometryNodesBakeResult::BlendFileNotSaved;
  }

  /* Angelo: a path resolved first, and the bake's own folder changed to a local one only once the confinement allows
   * the unpack: a refused unpack leaves the bake exactly as it was (the re-read of cf5befe2877, M2's class). */
  struct Resolved {
    bake::BakePath path;
    std::optional<std::string> local_directory; /* Adopted as the bake's folder when the unpack may go ahead. */
  };
  auto prepare_local_path = [&]() {
    const std::string directory = bake::get_default_node_bake_directory(
        bmain, object, nmd, bake.id);
    const char *base_path = ID_BLEND_PATH(&bmain, &object.id);
    char absolute_dir[FILE_MAX];
    STRNCPY(absolute_dir, directory.c_str());
    BLI_path_abs(absolute_dir, base_path);
    return Resolved{bake::BakePath::from_single_root(absolute_dir), directory};
  };
  auto prepare_original_path = [&]() {
    if (const std::optional<bake::BakePath> bake_path = bake::get_node_bake_path(
            bmain, object, nmd, bake.id))
    {
      return Resolved{*bake_path, std::nullopt};
    }
    return prepare_local_path();
  };
  auto adopt = [&](const Resolved &resolved) {
    if (resolved.local_directory) {
      bake.flag |= NODES_MODIFIER_BAKE_CUSTOM_PATH;
      MEM_SAFE_DELETE(bake.directory);
      bake.directory = BLI_strdup(BKE_path_template_escape(*resolved.local_directory).c_str());
    }
  };
  const AngeloWriterInputs inputs = BKE_angelo_bake_inputs(object, nmd, &bake);
  const auto writer_output = [&](const Resolved &resolved) -> angelo_writers::DerivedPath {
    const std::optional<std::string> &root = resolved.path.bake_dir;
    return {resolved.local_directory ? nullptr : BKE_angelo_bake_directory_setting(nmd, bake),
            root ? std::string_view(*root) : std::string_view(),
            true};
  };
  const auto write_bake_on_disk = [&](const Resolved &resolved) {
    const angelo_writers::DerivedPath output = writer_output(resolved);
    const angelo_writers::InputScope scope(inputs, false, &output);
    return bake::unpack_bake_to_disk(*bake.packed, resolved.path, reports);
  };
  /* Angelo: unpacking removes and writes the bake's folders, named by data (a script may have set the modifier's
   * folder): judged by what names them first (BLI_angelo_writers.hh; the re-read of 0a0d4e95743, MUST-3). */
  auto angelo_refused = [&](const Resolved &resolved) {
    const bake::BakePath &bake_path = resolved.path;
    const angelo_writers::DerivedPath output = writer_output(resolved);
    for (const std::string *folder : {&bake_path.meta_dir, &bake_path.blobs_dir}) {
      if (const char *refusal = angelo_writers::refusal_folder(folder->c_str(), inputs, nullptr, &output)) {
        BKE_angelo_report_write_error(reports, refusal, folder->c_str());
        return true;
      }
    }
    return false;
  };
  auto delete_bake_on_disk = [&](const bake::BakePath &bake_path) {
    const char *meta_dir = bake_path.meta_dir.c_str();
    if (BLI_exists(meta_dir) && BLI_delete(meta_dir, true, true) != 0) {
      BKE_reportf(reports, RPT_ERROR, "Failed to remove metadata directory %s", meta_dir);
      return false;
    }
    const char *blobs_dir = bake_path.blobs_dir.c_str();
    if (BLI_exists(blobs_dir) && BLI_delete(blobs_dir, true, true) != 0) {
      BKE_reportf(reports, RPT_ERROR, "Failed to remove blobs directory %s", blobs_dir);
      return false;
    }
    return true;
  };
  auto free_packed_bake = [&]() {
    nodes_modifier_packed_bake_free(bake.packed);
    bake.packed = nullptr;
    nmd.runtime->cache->reset_cache(bake.id);
  };
  auto finalize_on_success = [&]() {
    bake.bake_target = NODES_MODIFIER_BAKE_TARGET_DISK;
    DEG_id_tag_update(&object.id, ID_RECALC_GEOMETRY);
    return UnpackGeometryNodesBakeResult::Success;
  };

  switch (how) {
    case PF_USE_ORIGINAL: {
      const Resolved resolved = prepare_original_path();
      const bake::BakePath &bake_path = resolved.path;
      if (angelo_refused(resolved)) {
        return UnpackGeometryNodesBakeResult::Error;
      }
      if (!disk_bake_exists(bake_path) &&
          (!delete_bake_on_disk(bake_path) || !write_bake_on_disk(resolved)))
      {
        return UnpackGeometryNodesBakeResult::Error;
      }
      adopt(resolved);
      free_packed_bake();
      return finalize_on_success();
    }
    case PF_WRITE_ORIGINAL: {
      const Resolved resolved = prepare_original_path();
      const bake::BakePath &bake_path = resolved.path;
      if (angelo_refused(resolved)) {
        return UnpackGeometryNodesBakeResult::Error;
      }
      if (!delete_bake_on_disk(bake_path) || !write_bake_on_disk(resolved)) {
        return UnpackGeometryNodesBakeResult::Error;
      }
      adopt(resolved);
      free_packed_bake();
      return finalize_on_success();
    }
    case PF_USE_LOCAL: {
      const Resolved resolved = prepare_local_path();
      const bake::BakePath &bake_path = resolved.path;
      if (angelo_refused(resolved)) {
        return UnpackGeometryNodesBakeResult::Error;
      }
      if (!disk_bake_exists(bake_path) &&
          (!delete_bake_on_disk(bake_path) || !write_bake_on_disk(resolved)))
      {
        return UnpackGeometryNodesBakeResult::Error;
      }
      adopt(resolved);
      free_packed_bake();
      return finalize_on_success();
    }
    case PF_WRITE_LOCAL: {
      const Resolved resolved = prepare_local_path();
      const bake::BakePath &bake_path = resolved.path;
      if (angelo_refused(resolved)) {
        return UnpackGeometryNodesBakeResult::Error;
      }
      if (!delete_bake_on_disk(bake_path) || !write_bake_on_disk(resolved)) {
        return UnpackGeometryNodesBakeResult::Error;
      }
      adopt(resolved);
      free_packed_bake();
      return finalize_on_success();
    }
    case PF_KEEP: {
      return finalize_on_success();
    }
    case PF_REMOVE: {
      free_packed_bake();
      return finalize_on_success();
    }
    default: {
      break;
    }
  }
  return UnpackGeometryNodesBakeResult::Error;
}

}  // namespace blender::bke::bake
