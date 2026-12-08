/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edobj
 */

#include <cstdint>
#include <fmt/format.h>
#include <sstream>
#include <string>
#include <string_view>

#include "BLI_angelo_writers.hh"
#include "BLI_fileops.hh"
#include "BLI_listbase.hh"
#include "BLI_path_utils.hh"
#include "BLI_string.hh"
#include "BLI_vector.hh"

#include "BLT_translation.hh"

#include "WM_api.hh"
#include "WM_types.hh"

#include "ED_object.hh"
#include "ED_screen.hh"

#include "DNA_array_utils.hh"
#include "DNA_modifier_types.h"
#include "DNA_windowmanager_types.h"

#include "BKE_angelo_writer_inputs.hh"
#include "BKE_bake_geometry_nodes_modifier.hh"
#include "BKE_bake_geometry_nodes_modifier_pack.hh"
#include "BKE_context.hh"
#include "BKE_global.hh"
#include "BKE_lib_id.hh"
#include "BKE_library.hh"
#include "BKE_main.hh"
#include "BKE_modifier.hh"
#include "BKE_node_legacy_types.hh"
#include "BKE_node_runtime.hh"
#include "BKE_packedFile.hh"
#include "BKE_path_templates.hh"
#include "BKE_report.hh"
#include "BKE_scene.hh"

#include "RNA_access.hh"
#include "RNA_define.hh"

#include "DEG_depsgraph.hh"

#include "MOD_nodes.hh"

#include "object_intern.hh"

#include "UI_interface.hh"
#include "UI_interface_layout.hh"

namespace blender {

namespace bake = bke::bake;

namespace ed::object::bake_simulation {

static bool simulate_to_frame_poll(bContext *C)
{
  if (!ED_operator_object_active_editable(C)) {
    return false;
  }
  return true;
}

struct SimulateToFrameJob {
  wmWindowManager *wm;
  Main *bmain;
  Depsgraph *depsgraph;
  Scene *scene;
  Vector<Object *> objects;
  int start_frame;
  int end_frame;
};

static void simulate_to_frame_startjob(void *customdata, wmJobWorkerStatus *worker_status)
{
  SimulateToFrameJob &job = *static_cast<SimulateToFrameJob *>(customdata);
  G.is_rendering = true;
  G.is_break = false;
  WM_locked_interface_set(job.wm, true);

  Vector<Object *> objects_to_calc;
  for (Object *object : job.objects) {
    if (!BKE_id_is_editable(job.bmain, &object->id)) {
      continue;
    }
    for (ModifierData &md : object->modifiers) {
      if (md.type != eModifierType_Nodes) {
        continue;
      }
      NodesModifierData *nmd = reinterpret_cast<NodesModifierData *>(&md);
      if (!nmd->runtime->cache) {
        continue;
      }
      for (auto item : nmd->runtime->cache->simulation_cache_by_id.items()) {
        if (item.value->cache_status != bake::CacheStatus::Baked) {
          item.value->reset();
        }
      }
    }
    objects_to_calc.append(object);
  }

  worker_status->progress = 0.0f;
  worker_status->do_update = true;

  const float frame_step_size = 1.0f;
  const float progress_per_frame = 1.0f /
                                   (float(job.end_frame - job.start_frame + 1) / frame_step_size);
  const int old_frame = job.scene->r.cfra;

  for (float frame_f = job.start_frame; frame_f <= job.end_frame; frame_f += frame_step_size) {
    const SubFrame frame{frame_f};

    if (G.is_break || worker_status->stop) {
      break;
    }

    job.scene->r.cfra = frame.frame();
    job.scene->r.subframe = frame.subframe();

    BKE_scene_graph_update_for_newframe(job.depsgraph);

    worker_status->progress += progress_per_frame;
    worker_status->do_update = true;
  }

  job.scene->r.cfra = old_frame;
  DEG_time_tag_update(job.bmain);

  worker_status->progress = 1.0f;
  worker_status->do_update = true;
}

static void simulate_to_frame_endjob(void *customdata)
{
  SimulateToFrameJob &job = *static_cast<SimulateToFrameJob *>(customdata);
  WM_locked_interface_set(job.wm, false);
  G.is_rendering = false;
  WM_main_add_notifier(NC_OBJECT | ND_MODIFIER, nullptr);
}

static wmOperatorStatus simulate_to_frame_invoke(bContext *C,
                                                 wmOperator *op,
                                                 const wmEvent * /*event*/)
{
  wmWindowManager *wm = CTX_wm_manager(C);
  Scene *scene = CTX_data_scene(C);
  Depsgraph *depsgraph = CTX_data_depsgraph_pointer(C);
  Main *bmain = CTX_data_main(C);

  SimulateToFrameJob *job = MEM_new<SimulateToFrameJob>(__func__);
  job->wm = wm;
  job->bmain = bmain;
  job->depsgraph = depsgraph;
  job->scene = scene;
  job->start_frame = scene->r.sfra;
  job->end_frame = scene->r.cfra;

  if (RNA_boolean_get(op->ptr, "selected")) {
    CTX_DATA_BEGIN (C, Object *, object, selected_objects) {
      job->objects.append(object);
    }
    CTX_DATA_END;
  }
  else {
    if (Object *object = CTX_data_active_object(C)) {
      job->objects.append(object);
    }
  }

  wmJob *wm_job = WM_jobs_get(wm,
                              CTX_wm_window(C),
                              CTX_data_scene(C),
                              "Calculating simulation...",
                              WM_JOB_PROGRESS,
                              WM_JOB_TYPE_CALCULATE_SIMULATION_NODES);

  WM_jobs_customdata_set(
      wm_job, job, [](void *job) { MEM_delete(static_cast<SimulateToFrameJob *>(job)); });
  WM_jobs_timer(wm_job, 0.1, NC_OBJECT | ND_MODIFIER, NC_OBJECT | ND_MODIFIER);
  WM_jobs_callbacks(
      wm_job, simulate_to_frame_startjob, nullptr, nullptr, simulate_to_frame_endjob);

  WM_jobs_start(CTX_wm_manager(C), wm_job);
  WM_event_add_modal_handler(C, op);
  return OPERATOR_RUNNING_MODAL;
}

static wmOperatorStatus simulate_to_frame_modal(bContext *C,
                                                wmOperator * /*op*/,
                                                const wmEvent * /*event*/)
{
  if (!WM_jobs_has_running(
          CTX_wm_manager(C), CTX_data_scene(C), WM_JOB_TYPE_CALCULATE_SIMULATION_NODES))
  {
    return OPERATOR_FINISHED | OPERATOR_PASS_THROUGH;
  }
  return OPERATOR_PASS_THROUGH;
}

static bool bake_simulation_poll(bContext *C)
{
  if (!ED_operator_object_active_editable(C)) {
    return false;
  }
  Object *ob = context_active_object(C);
  const bool use_frame_cache = ob->flag & OB_FLAG_USE_SIMULATION_CACHE;
  if (!use_frame_cache) {
    CTX_wm_operator_poll_msg_set(C, "Cache has to be enabled");
    return false;
  }
  return true;
}

struct NodeBakeRequest {
  Object *object;
  NodesModifierData *nmd;
  int bake_id;
  int node_type;

  /** Store bake in this location if available, otherwise pack the baked data. */
  std::optional<bake::BakePath> path;
  std::string directory_setting;
  int frame_start;
  int frame_end;
  std::unique_ptr<bake::BlobWriteSharing> blob_sharing;
  /** Frames before this index in the bake cache were freed after being written to disk. */
  int64_t frames_freed_end = 0;
};

struct BakeGeometryNodesJob {
  wmWindowManager *wm;
  Main *bmain;
  Depsgraph *depsgraph;
  Scene *scene;
  Vector<NodeBakeRequest> bake_requests;
  wmOperator *op;
  std::string error_message;
  /** Unlike #error_message, this keeps the frames that have been written already. */
  std::string write_error_message;
  bool write_refused = false;
};

static bool try_delete_bake(
    Main *bmain, Object &object, NodesModifierData &nmd, int bake_id, ReportList *reports);
static void reset_old_bake_cache(NodeBakeRequest &request);

static void request_bakes_in_modifier_cache(BakeGeometryNodesJob &job)
{
  for (NodeBakeRequest &request : job.bake_requests) {
    request.nmd->runtime->cache->requested_bakes.add(request.bake_id);
    /* Using #DEG_id_tag_update would tag this as user-modified which is not the case here and has
     * the issue that it invalidates simulation caches. */
    DEG_id_tag_update_for_side_effect_request(
        job.depsgraph, &request.object->id, ID_RECALC_GEOMETRY);
  }
}

static void clear_requested_bakes_in_modifier_cache(BakeGeometryNodesJob &job)
{
  for (NodeBakeRequest &request : job.bake_requests) {
    request.nmd->runtime->cache->requested_bakes.clear();
  }
}

/**
 * The existence of a meta data file means that a frame has been baked. Therefore it is written
 * with a temporary name first, so that it can only be found once it is complete.
 */
[[nodiscard]] static bool write_meta_file(const StringRefNull meta_path, const StringRef meta_data)
{
  const std::string temp_path = meta_path + ".tmp";
  fstream meta_file{temp_path, std::ios::out};
  meta_file.write(meta_data.data(), meta_data.size());
  meta_file.flush();
  const bool flushed = meta_file.good();
  meta_file.close();
  if (!flushed || meta_file.fail() || meta_file.bad() ||
      BLI_rename_overwrite(temp_path.c_str(), meta_path.c_str()) != 0)
  {
    BLI_delete(temp_path.c_str(), false, false);
    return false;
  }
  return true;
}

/**
 * Remember where the last frame has been written to, so that it can be loaded again lazily. Frames
 * before #up_to_frame_exclusive that are on disk are freed.
 */
static void free_frames_written_to_disk(bake::ModifierCache &modifier_cache,
                                        bake::NodeBakeCache &bake_cache,
                                        const bake::BakePath &path,
                                        std::string meta_path,
                                        const SubFrame up_to_frame_exclusive,
                                        int64_t &frames_freed_end)
{
  /* Free the values outside of the lock because freeing volume grids is multi-threaded. */
  Vector<bake::BakeValues> values_to_free;
  {
    std::lock_guard lock{modifier_cache.mutex};
    bake::FrameCache &last_frame = *bake_cache.frames.last();
    if (!last_frame.values.is_empty()) {
      last_frame.meta_data_source = std::move(meta_path);
    }
    if (!bake_cache.blob_sharing) {
      bake_cache.blobs_dir = path.blobs_dir;
      bake_cache.blob_sharing = std::make_unique<bake::BlobReadSharing>();
    }
    /* Frames are appended in time order and only the last one gets its meta data source, so the
     * frames before `frames_freed_end` hold nothing more to free: continue from there instead of
     * scanning every frame after each written one (quadratic in the frame count). */
    if (frames_freed_end > bake_cache.frames.size()) {
      frames_freed_end = 0;
    }
    for (; frames_freed_end < bake_cache.frames.size(); frames_freed_end++) {
      bake::FrameCache &frame_cache = *bake_cache.frames[frames_freed_end];
      if (!(frame_cache.frame < up_to_frame_exclusive)) {
        break;
      }
      if (frame_cache.meta_data_source && !frame_cache.values.is_empty()) {
        values_to_free.append(std::exchange(frame_cache.values, {}));
      }
    }
  }
}

/** Angelo: what a geometry-nodes bake's folder is built from (BKE_angelo_bake_inputs, BLI_angelo_writers.hh). */
static AngeloWriterInputs angelo_bake_inputs(const Object &object,
                                             const NodesModifierData &nmd,
                                             const int bake_id)
{
  return BKE_angelo_bake_inputs(object, nmd, nmd.find_bake(bake_id));
}

static void bake_geometry_nodes_startjob(void *customdata, wmJobWorkerStatus *worker_status)
{
  BakeGeometryNodesJob &job = *static_cast<BakeGeometryNodesJob *>(customdata);
  angelo_writers::RefusalScope writes;
  G.is_rendering = true;
  G.is_break = false;

  int global_bake_start_frame = INT32_MAX;
  int global_bake_end_frame = INT32_MIN;

  for (NodeBakeRequest &request : job.bake_requests) {
    global_bake_start_frame = std::min(global_bake_start_frame, request.frame_start);
    global_bake_end_frame = std::max(global_bake_end_frame, request.frame_end);
  }

  worker_status->progress = 0.0f;
  worker_status->do_update = true;

  const int frames_to_bake = global_bake_end_frame - global_bake_start_frame + 1;

  const float frame_step_size = 1.0f;
  const float progress_per_frame = frame_step_size / frames_to_bake;
  const int old_frame = job.scene->r.cfra;

  struct MemoryBakeFile {
    std::string name;
    std::string data;
  };

  struct PackedBake {
    Vector<MemoryBakeFile> meta_files;
    Vector<MemoryBakeFile> blob_files;
  };

  Map<NodeBakeRequest *, PackedBake> packed_data_by_bake;
  Map<NodeBakeRequest *, int64_t> size_by_bake;

  for (float frame_f = global_bake_start_frame; frame_f <= global_bake_end_frame;
       frame_f += frame_step_size)
  {
    const SubFrame frame{frame_f};

    if (G.is_break || worker_status->stop) {
      break;
    }

    job.scene->r.cfra = frame.frame();
    job.scene->r.subframe = frame.subframe();

    request_bakes_in_modifier_cache(job);

    BKE_scene_graph_update_for_newframe(job.depsgraph);

    clear_requested_bakes_in_modifier_cache(job);
    if (writes.message()) {
      break;
    }

    const std::string frame_file_name = bake::frame_to_file_name(frame);

    for (NodeBakeRequest &request : job.bake_requests) {
      NodesModifierData &nmd = *request.nmd;
      bake::ModifierCache &modifier_cache = *nmd.runtime->cache;
      bake::NodeBakeCache *bake_cache = modifier_cache.get_node_bake_cache(request.bake_id);
      if (bake_cache == nullptr) {
        continue;
      }
      if (bake_cache->frames.is_empty()) {
        continue;
      }
      const bake::FrameCache &frame_cache = *bake_cache->frames.last();
      if (frame_cache.frame != frame) {
        continue;
      }

      int64_t &written_size = size_by_bake.lookup_or_add(&request, 0);

      if (request.path.has_value()) {
        char meta_path[FILE_MAX];
        BLI_path_join(meta_path,
                      sizeof(meta_path),
                      request.path->meta_dir.c_str(),
                      (frame_file_name + ".json").c_str());
        /* Angelo: each frame's files, judged where they are written, by what their folder is built from
         * (BLI_angelo_writers.hh); its blobs where #bake::DiskBlobWriter opens them, in this scope. */
        const angelo_writers::DerivedPath output{
            request.directory_setting.c_str(),
            request.path->bake_dir ? std::string_view(*request.path->bake_dir) : std::string_view(),
            true};
        const angelo_writers::InputScope inputs(
            angelo_bake_inputs(*request.object, *request.nmd, request.bake_id), false, &output);
        const std::string temp_path = std::string(meta_path) + ".tmp";
        if (angelo_writers::refusal(meta_path) || angelo_writers::refusal(temp_path.c_str())) {
          std::unique_ptr<bake::FrameCache> unwritten_frame;
          {
            std::lock_guard lock{modifier_cache.mutex};
            unwritten_frame = bake_cache->frames.pop_last();
          }
          break;
        }
        BLI_file_ensure_parent_dir_exists(meta_path);
        bake::DiskBlobWriter blob_writer{request.path->blobs_dir, frame_file_name};
        std::ostringstream meta_stream;
        bake::serialize_bake(frame_cache.values, blob_writer, *request.blob_sharing, meta_stream);
        const std::string meta_data = meta_stream.str();
        if (!blob_writer.finish() || !write_meta_file(meta_path, meta_data)) {
          blob_writer.remove_files();
          /* The cache should only contain frames that are on disk. Free the frame outside of the
           * lock because freeing volume grids is multi-threaded. */
          std::unique_ptr<bake::FrameCache> unwritten_frame;
          {
            std::lock_guard lock{modifier_cache.mutex};
            unwritten_frame = bake_cache->frames.pop_last();
          }
          if (!writes.message()) {
            /* Angelo: named fields, so a translation (Arabic, stored in visual order) can place
             * each one; two unnamed "{}" fill left to right and swapped there. */
            job.write_error_message = fmt::format(
                fmt::runtime(TIP_(
                    "Stopped baking because frame {frame} could not be written to {folder}")),
                fmt::arg("frame", frame.frame()),
                fmt::arg("folder", request.path->bake_dir.value_or(request.path->meta_dir)));
          }
          break;
        }
        written_size += blob_writer.written_size();
        written_size += meta_data.size();
        /* Keep the current frame in memory, it is the input of the next simulation step. */
        free_frames_written_to_disk(
            modifier_cache, *bake_cache, *request.path, meta_path, frame, request.frames_freed_end);
      }
      else {
        PackedBake &packed_data = packed_data_by_bake.lookup_or_add_default(&request);

        bake::MemoryBlobWriter blob_writer{frame_file_name};
        std::ostringstream meta_file{std::ios::binary};
        bake::serialize_bake(frame_cache.values, blob_writer, *request.blob_sharing, meta_file);

        packed_data.meta_files.append({frame_file_name + ".json", meta_file.str()});
        const Map<std::string, bake::MemoryBlobWriter::OutputStream> &blob_stream_by_name =
            blob_writer.get_stream_by_name();
        for (auto &&item : blob_stream_by_name.items()) {
          std::string data = item.value.stream->str();
          if (data.empty()) {
            continue;
          }
          if (data.size() > PACKED_FILE_MAX_SIZE) {
            job.error_message = TIP_("A file is too large to be packed (>2GB).");
            return;
          }
          packed_data.blob_files.append({item.key, std::move(data)});
        }
        written_size += blob_writer.written_size();
        written_size += meta_file.tellp();
      }
    }

    if (writes.message() || !job.write_error_message.empty()) {
      break;
    }

    worker_status->progress += progress_per_frame;
    worker_status->do_update = true;
  }

  /* Update bake sizes. */
  for (NodeBakeRequest &request : job.bake_requests) {
    NodesModifierBake *bake = request.nmd->find_bake(request.bake_id);
    bake->bake_size = size_by_bake.lookup_default(&request, 0);
  }

  job.scene->r.cfra = old_frame;
  DEG_time_tag_update(job.bmain);

  if (const char *message = writes.message()) {
    BKE_angelo_report_write_error(worker_status->reports, message, writes.path());
    job.write_refused = true;
  }
  if (job.write_refused || !job.write_error_message.empty()) {
    for (NodeBakeRequest &request : job.bake_requests) {
      reset_old_bake_cache(request);
      if (bake::NodeBakeCache *cache = request.nmd->runtime->cache->get_node_bake_cache(
              request.bake_id))
      {
        /* Completed files can be inspected on disk. This job has no completed cache to load. */
        cache->failed_finding_bake = true;
      }
    }
    worker_status->stop = true;
    return;
  }

  /* Store gathered data as packed data. */
  for (NodeBakeRequest &request : job.bake_requests) {
    NodesModifierBake *bake = request.nmd->find_bake(request.bake_id);

    PackedBake *packed_data = packed_data_by_bake.lookup_ptr(&request);
    if (!packed_data) {
      continue;
    }

    NodesModifierPackedBake *packed_bake = MEM_new<NodesModifierPackedBake>(__func__);

    packed_bake->meta_files_num = packed_data->meta_files.size();
    packed_bake->blob_files_num = packed_data->blob_files.size();

    packed_bake->meta_files = MEM_new_array<NodesModifierBakeFile>(packed_bake->meta_files_num,
                                                                   __func__);
    packed_bake->blob_files = MEM_new_array<NodesModifierBakeFile>(packed_bake->blob_files_num,
                                                                   __func__);

    auto transfer_to_bake = [&](NodesModifierBakeFile *bake_files,
                                MemoryBakeFile *memory_bake_files,
                                const int num) {
      for (const int i : IndexRange(num)) {
        NodesModifierBakeFile &bake_file = bake_files[i];
        MemoryBakeFile &memory = memory_bake_files[i];
        bake_file.name = BLI_strdup_null(memory.name.c_str());
        const int64_t data_size = memory.data.size();
        if (data_size == 0) {
          continue;
        }
        const auto *sharing_info = new ImplicitSharedValue<std::string>(std::move(memory.data));
        const void *data = sharing_info->data.data();
        bake_file.packed_file = BKE_packedfile_new_from_memory(data, data_size, sharing_info);
      }
    };

    transfer_to_bake(
        packed_bake->meta_files, packed_data->meta_files.data(), packed_bake->meta_files_num);
    transfer_to_bake(
        packed_bake->blob_files, packed_data->blob_files.data(), packed_bake->blob_files_num);

    /* Should have been freed before. */
    BLI_assert(bake->packed == nullptr);
    bake->packed = packed_bake;
  }

  /* Tag simulations as being baked. */
  for (NodeBakeRequest &request : job.bake_requests) {
    if (request.node_type != GEO_NODE_SIMULATION_OUTPUT) {
      continue;
    }
    NodesModifierData &nmd = *request.nmd;
    if (bake::SimulationNodeCache *node_cache = nmd.runtime->cache->get_simulation_node_cache(
            request.bake_id))
    {
      if (!node_cache->bake.frames.is_empty()) {
        /* Tag the caches as being baked so that they are not changed anymore. */
        node_cache->cache_status = bake::CacheStatus::Baked;
      }
    }
    DEG_id_tag_update(&request.object->id, ID_RECALC_GEOMETRY);
  }

  worker_status->progress = 1.0f;
  worker_status->do_update = true;
}

static void bake_geometry_nodes_endjob(void *customdata)
{
  BakeGeometryNodesJob &job = *static_cast<BakeGeometryNodesJob *>(customdata);
  WM_locked_interface_set(job.wm, false);
  G.is_rendering = false;
  WM_main_add_notifier(NC_OBJECT | ND_MODIFIER, nullptr);
  WM_main_add_notifier(NC_NODE | ND_DISPLAY, nullptr);
  WM_main_add_notifier(NC_SPACE | ND_SPACE_VIEW3D | NS_VIEW3D_SHADING, nullptr);

  if (!job.error_message.empty()) {
    for (NodeBakeRequest &request : job.bake_requests) {
      reset_old_bake_cache(request);
      try_delete_bake(job.bmain, *request.object, *request.nmd, request.bake_id, job.op->reports);
    }
    BKE_report(job.op->reports, RPT_ERROR, job.error_message.c_str());
  }
  if (!job.write_error_message.empty()) {
    BKE_report(job.op->reports, RPT_ERROR, job.write_error_message.c_str());
  }
}

static void clear_data_block_references(NodesModifierBake &bake)
{
  dna::array::clear<NodesModifierDataBlock>(&bake.data_blocks,
                                            &bake.data_blocks_num,
                                            &bake.active_data_block,
                                            [](NodesModifierDataBlock *data_block) {
                                              nodes_modifier_data_block_destruct(data_block, true);
                                            });
}

static void reset_old_bake_cache(NodeBakeRequest &request)
{
  switch (request.node_type) {
    case GEO_NODE_SIMULATION_OUTPUT: {
      if (bake::SimulationNodeCache *node_cache =
              request.nmd->runtime->cache->get_simulation_node_cache(request.bake_id))
      {
        node_cache->reset();
      }
      break;
    }
    case GEO_NODE_BAKE: {
      if (bake::BakeNodeCache *node_cache = request.nmd->runtime->cache->get_bake_node_cache(
              request.bake_id))
      {
        node_cache->reset();
      }
      break;
    }
  }
}

static bool check_disk_bake_delete_allowed(const bake::BakePath &path,
                                           Span<angelo_writers::Input> inputs,
                                           const angelo_writers::DerivedPath &output,
                                           ReportList *reports)
{
  for (const std::string *dir : {&path.meta_dir, &path.blobs_dir}) {
    if (BLI_exists(dir->c_str())) {
      if (const char *refusal = angelo_writers::refusal_folder(
              dir->c_str(), inputs, nullptr, &output))
      {
        BKE_angelo_report_write_error(reports, refusal, dir->c_str());
        return false;
      }
    }
  }
  if (path.bake_dir && BLI_exists(path.bake_dir->c_str())) {
    if (const char *refusal = angelo_writers::refusal_folder(
            path.bake_dir->c_str(), inputs, nullptr, &output))
    {
      BKE_angelo_report_write_error(reports, refusal, path.bake_dir->c_str());
      return false;
    }
  }
  return true;
}

struct BakeResetTarget {
  NodesModifierData *nmd = nullptr;
  int bake_id = 0;
};

/**
 * Disk-bake removal that deletes each bake's `meta` and `blobs` directly by the path its setting names while keeping
 * the bake root and modifier directory in place (so rebaking into a provisioned directory whose parent denies directory
 * creation still works, and deleting a custom-path bake never touches an unchecked modifier directory), with the writer
 * gate asked for every bake first: a batch that any bake's gate refuses deletes nothing (`stage_bake` checks and
 * records, `commit` deletes). The transactional staging of Angelo's later rounds (rename aside, verify, roll back) is
 * the 2.4.0 hardening branch's.
 */
class StagedBakeRemoval {
 private:
  struct Pending {
    bake::BakePath path;
  };
  ReportList *reports_ = nullptr;
  Vector<Pending> pending_;
  Vector<BakeResetTarget> reset_targets_;

  static void reset_bake_state(NodesModifierData &nmd, const int bake_id)
  {
    if (!nmd.runtime->cache) {
      return;
    }
    bake::ModifierCache &modifier_cache = *nmd.runtime->cache;
    std::lock_guard lock{modifier_cache.mutex};
    NodesModifierBake *bake = nmd.find_bake(bake_id);
    if (!bake) {
      return;
    }
    if (auto *node_cache = modifier_cache.simulation_cache_by_id.lookup_ptr(bake_id)) {
      (*node_cache)->reset();
    }
    else if (auto *node_cache = modifier_cache.bake_cache_by_id.lookup_ptr(bake_id)) {
      (*node_cache)->reset();
    }
    clear_data_block_references(*bake);
    if (bake->packed) {
      nodes_modifier_packed_bake_free(bake->packed);
      bake->packed = nullptr;
    }
    bake->bake_size = 0;
  }

 public:
  explicit StagedBakeRemoval(ReportList *reports) : reports_(reports) {}
  StagedBakeRemoval(const StagedBakeRemoval &) = delete;
  StagedBakeRemoval &operator=(const StagedBakeRemoval &) = delete;

  /** Ask the writer gate whether this bake's folders may be removed, and record it; nothing is removed yet. */
  bool stage_bake(Main *bmain, Object &object, NodesModifierData &nmd, const int bake_id)
  {
    if (!nmd.runtime->cache) {
      return true;
    }
    std::optional<bake::BakePath> path;
    std::string directory_setting;
    {
      bake::ModifierCache &modifier_cache = *nmd.runtime->cache;
      std::lock_guard lock{modifier_cache.mutex};
      NodesModifierBake *bake = nmd.find_bake(bake_id);
      if (!bake) {
        return true;
      }
      path = bake::get_node_bake_path(*bmain, object, nmd, bake_id);
      if (path) {
        directory_setting = BKE_angelo_bake_directory_setting(nmd, *bake);
      }
    }
    if (path) {
      const angelo_writers::DerivedPath output{
          directory_setting.c_str(),
          path->bake_dir ? std::string_view(*path->bake_dir) : std::string_view(),
          true,
          false};
      const AngeloWriterInputs inputs = angelo_bake_inputs(object, nmd, bake_id);
      if (!check_disk_bake_delete_allowed(*path, inputs, output, reports_)) {
        return false;
      }
      pending_.append({*path});
    }
    reset_targets_.append({&nmd, bake_id});
    return true;
  }

  /** Reset every recorded bake and delete its `meta` and `blobs` directories, keeping parent roots in place. */
  void commit()
  {
    for (const BakeResetTarget &target : reset_targets_) {
      reset_bake_state(*target.nmd, target.bake_id);
    }
    for (const Pending &item : pending_) {
      const char *meta_dir = item.path.meta_dir.c_str();
      if (BLI_exists(meta_dir) && BLI_delete(meta_dir, true, true)) {
        BKE_reportf(reports_, RPT_ERROR, "Failed to remove metadata directory %s", meta_dir);
      }
      const char *blobs_dir = item.path.blobs_dir.c_str();
      if (BLI_exists(blobs_dir) && BLI_delete(blobs_dir, true, true)) {
        BKE_reportf(reports_, RPT_ERROR, "Failed to remove blobs directory %s", blobs_dir);
      }
    }
    pending_.clear();
    reset_targets_.clear();
  }
};

static bool can_bake_request(Main *bmain, const NodeBakeRequest &request, ReportList *reports)
{
  const AngeloWriterInputs inputs = angelo_bake_inputs(
      *request.object, *request.nmd, request.bake_id);
  if (request.nmd->runtime->cache) {
    bake::ModifierCache &modifier_cache = *request.nmd->runtime->cache;
    std::lock_guard lock{modifier_cache.mutex};
    if (const NodesModifierBake *bake = request.nmd->find_bake(request.bake_id)) {
      if (const auto path = bake::get_node_bake_path(
              *bmain, *request.object, *request.nmd, request.bake_id))
      {
        const angelo_writers::DerivedPath output{
            BKE_angelo_bake_directory_setting(*request.nmd, *bake),
            path->bake_dir ? std::string_view(*path->bake_dir) : std::string_view(),
            true,
            false};
        if (!check_disk_bake_delete_allowed(*path, inputs, output, reports)) {
          return false;
        }
      }
    }
  }
  if (request.path.has_value()) {
    const angelo_writers::DerivedPath output{
        request.directory_setting.c_str(),
        request.path->bake_dir ? std::string_view(*request.path->bake_dir) : std::string_view(),
        true,
        false};
    if (request.path->bake_dir) {
      if (const char *refusal = angelo_writers::refusal_folder_check(
              request.path->bake_dir->c_str(), inputs, nullptr, &output))
      {
        BKE_angelo_report_write_error(reports, refusal, request.path->bake_dir->c_str());
        return false;
      }
    }
    for (const std::string *dir : {&request.path->meta_dir, &request.path->blobs_dir}) {
      if (const char *refusal = angelo_writers::refusal_folder_check(
              dir->c_str(), inputs, nullptr, &output))
      {
        BKE_angelo_report_write_error(reports, refusal, dir->c_str());
        return false;
      }
    }
  }
  return true;
}

static bool try_delete_bake(Main *bmain,
                            Object &object,
                            NodesModifierData &nmd,
                            const int bake_id,
                            ReportList *reports)
{
  StagedBakeRemoval staged(reports);
  if (!staged.stage_bake(bmain, object, nmd, bake_id)) {
    return false;
  }
  staged.commit();
  return true;
}

enum class BakeRequestsMode {
  /**
   * Bake all requests before returning from the function.
   */
  Sync,
  /**
   * Start a parallel job and return before the baking is done.
   */
  Async
};

static wmOperatorStatus start_bake_job(bContext *C,
                                       Vector<NodeBakeRequest> requests,
                                       wmOperator *op,
                                       const BakeRequestsMode mode)
{
  Main *bmain = CTX_data_main(C);
  const angelo_writers::OwnJob angelo_writer;
  /* Validate every request before deleting any existing bake or resetting caches. */
  for (const NodeBakeRequest &request : requests) {
    if (!can_bake_request(bmain, request, op->reports)) {
      return OPERATOR_CANCELLED;
    }
  }
  StagedBakeRemoval staged(op->reports);
  for (NodeBakeRequest &request : requests) {
    if (!staged.stage_bake(bmain, *request.object, *request.nmd, request.bake_id)) {
      return OPERATOR_CANCELLED;
    }
  }
  staged.commit();

  BakeGeometryNodesJob *job = MEM_new<BakeGeometryNodesJob>(__func__);
  job->wm = CTX_wm_manager(C);
  job->bmain = CTX_data_main(C);
  job->depsgraph = CTX_data_depsgraph_pointer(C);
  job->scene = CTX_data_scene(C);
  job->bake_requests = std::move(requests);
  job->op = op;
  WM_locked_interface_set(job->wm, true);

  if (mode == BakeRequestsMode::Sync) {
    wmJobWorkerStatus worker_status{};
    worker_status.reports = op->reports;
    bake_geometry_nodes_startjob(job, &worker_status);
    bake_geometry_nodes_endjob(job);
    const bool ok = !job->write_refused && job->error_message.empty() && job->write_error_message.empty();
    MEM_delete(job);
    return ok ? OPERATOR_FINISHED : OPERATOR_CANCELLED;
  }

  wmJob *wm_job = WM_jobs_get(job->wm,
                              CTX_wm_window(C),
                              job->scene,
                              "Baking nodes...",
                              WM_JOB_PROGRESS,
                              WM_JOB_TYPE_BAKE_GEOMETRY_NODES);

  WM_jobs_customdata_set(
      wm_job, job, [](void *job) { MEM_delete(static_cast<BakeGeometryNodesJob *>(job)); });
  /* Angelo: its end reports into the operator's reports; they are its own
   * (#WM_jobs_reports_attach). */
  WM_jobs_reports_attach(wm_job, op->reports);
  WM_jobs_timer(wm_job, 0.1, NC_OBJECT | ND_MODIFIER, NC_OBJECT | ND_MODIFIER);
  WM_jobs_callbacks(
      wm_job, bake_geometry_nodes_startjob, nullptr, nullptr, bake_geometry_nodes_endjob);

  WM_jobs_start(CTX_wm_manager(C), wm_job);
  WM_event_add_modal_handler(C, op);
  return OPERATOR_RUNNING_MODAL;
}

static Vector<NodeBakeRequest> collect_simulations_to_bake(Main &bmain,
                                                           Scene &scene,
                                                           const Span<Object *> objects)
{
  Vector<NodeBakeRequest> requests;
  for (Object *object : objects) {
    if (!BKE_id_is_editable(&bmain, &object->id)) {
      continue;
    }
    for (ModifierData &md : object->modifiers) {
      if (md.type != eModifierType_Nodes) {
        continue;
      }
      if (!BKE_modifier_is_enabled(&scene, &md, eModifierMode_Realtime)) {
        continue;
      }
      NodesModifierData *nmd = reinterpret_cast<NodesModifierData *>(&md);
      if (!nmd->node_group || ID_MISSING(nmd->node_group)) {
        continue;
      }
      if (!nmd->runtime->cache) {
        continue;
      }
      for (const bNestedNodeRef &nested_node_ref : nmd->node_group->nested_node_refs_span()) {
        const int id = nested_node_ref.id;
        const bNode *node = nmd->node_group->find_nested_node(id);
        if (node->type_legacy != GEO_NODE_SIMULATION_OUTPUT) {
          continue;
        }
        NodeBakeRequest request;
        request.object = object;
        request.nmd = nmd;
        request.bake_id = id;
        request.node_type = node->type_legacy;
        request.blob_sharing = std::make_unique<bake::BlobWriteSharing>();
        if (bake::get_node_bake_target(*object, *nmd, id) == NODES_MODIFIER_BAKE_TARGET_DISK) {
          request.path = bake::get_node_bake_path(bmain, *object, *nmd, id);
          request.directory_setting = BKE_angelo_bake_directory_setting(*nmd, *nmd->find_bake(id));
        }
        std::optional<IndexRange> frame_range = bake::get_node_bake_frame_range(
            scene, *object, *nmd, id);
        if (!frame_range) {
          continue;
        }
        request.frame_start = frame_range->first();
        request.frame_end = frame_range->last();

        requests.append(std::move(request));
      }
    }
  }
  return requests;
}

static Vector<NodeBakeRequest> bake_simulation_gather_requests(bContext *C, wmOperator *op)
{
  Scene *scene = CTX_data_scene(C);
  Main *bmain = CTX_data_main(C);

  Vector<Object *> objects;
  if (RNA_boolean_get(op->ptr, "selected")) {
    CTX_DATA_BEGIN (C, Object *, object, selected_objects) {
      objects.append(object);
    }
    CTX_DATA_END;
  }
  else {
    if (Object *object = CTX_data_active_object(C)) {
      objects.append(object);
    }
  }

  return collect_simulations_to_bake(*bmain, *scene, objects);
}

static wmOperatorStatus bake_simulation_exec(bContext *C, wmOperator *op)
{
  Vector<NodeBakeRequest> requests = bake_simulation_gather_requests(C, op);
  return start_bake_job(C, std::move(requests), op, BakeRequestsMode::Sync);
}

struct PathStringHash {
  uint64_t operator()(const StringRef s) const
  {
    /* Normalize the paths so we can compare them. */
    DynamicStackBuffer<256> norm_buf(s.size() + 1, 8);
    memcpy(norm_buf.buffer(), s.data(), s.size() + 1);
    char *norm = static_cast<char *>(norm_buf.buffer());

    BLI_path_slash_native(norm);

    /* Strip ending slash. */
    BLI_path_slash_rstrip(norm);

    BLI_path_normalize(norm);
    return get_default_hash(norm);
  }
};

struct PathStringEquality {
  bool operator()(const StringRef a, const StringRef b) const
  {
    return BLI_path_cmp_normalized(a.data(), b.data()) == 0;
  }
};

static bool bake_directory_has_data(const StringRefNull absolute_bake_dir)
{
  char meta_dir[FILE_MAX];
  BLI_path_join(meta_dir, sizeof(meta_dir), absolute_bake_dir.c_str(), "meta");
  char blobs_dir[FILE_MAX];
  BLI_path_join(blobs_dir, sizeof(blobs_dir), absolute_bake_dir.c_str(), "blobs");

  if (!BLI_is_dir(meta_dir) || !BLI_is_dir(blobs_dir)) {
    return false;
  }

  return true;
}

static bool may_have_disk_bake(const NodesModifierData &nmd)
{
  if (nmd.bake_target == NODES_MODIFIER_BAKE_TARGET_DISK) {
    return true;
  }
  for (const NodesModifierBake &bake : Span{nmd.bakes, nmd.bakes_num}) {
    if (bake.bake_target == NODES_MODIFIER_BAKE_TARGET_DISK) {
      return true;
    }
  }
  return false;
}

static void initialize_modifier_bake_directory_if_necessary(bContext *C,
                                                            Object &object,
                                                            NodesModifierData &nmd,
                                                            wmOperator *op)
{
  const bool bake_directory_set = !StringRef(nmd.bake_directory).is_empty();
  if (bake_directory_set) {
    return;
  }
  if (!may_have_disk_bake(nmd)) {
    return;
  }

  Main *bmain = CTX_data_main(C);

  BKE_reportf(op->reports,
              RPT_INFO,
              "Bake directory of object %s, modifier %s is empty, setting default path",
              object.id.name + 2,
              nmd.modifier.name);

  nmd.bake_directory = BLI_strdup(
      BKE_path_template_escape(bake::get_default_modifier_bake_directory(*bmain, object, nmd))
          .c_str());
}

static void bake_simulation_validate_paths(bContext *C,
                                           wmOperator *op,
                                           const Span<Object *> objects)
{
  Main *bmain = CTX_data_main(C);

  for (Object *object : objects) {
    if (!BKE_id_is_editable(bmain, &object->id)) {
      continue;
    }

    for (ModifierData &md : object->modifiers) {
      if (md.type != eModifierType_Nodes) {
        continue;
      }
      NodesModifierData *nmd = reinterpret_cast<NodesModifierData *>(&md);
      initialize_modifier_bake_directory_if_necessary(C, *object, *nmd, op);
    }
  }
}

/* Map for counting path references. */
using PathUsersMap = Map<std::string,
                         int,
                         default_inline_buffer_capacity(sizeof(std::string)),
                         DefaultProbingStrategy,
                         PathStringHash,
                         PathStringEquality>;

static PathUsersMap bake_simulation_get_path_users(bContext *C, const Span<Object *> objects)
{
  Main *bmain = CTX_data_main(C);

  PathUsersMap path_users;
  for (const Object *object : objects) {
    for (const ModifierData &md : object->modifiers) {
      if (md.type != eModifierType_Nodes) {
        continue;
      }
      const NodesModifierData *nmd = reinterpret_cast<const NodesModifierData *>(&md);

      /* If bakes have a custom directory, report that instead of the modifier data directory. */
      bool all_bakes_have_custom_dir = true;
      for (NodesModifierBake &bake : MutableSpan{nmd->bakes, nmd->bakes_num}) {
        auto bake_path = bke::bake::get_node_bake_path(*bmain, *object, *nmd, bake.id);
        if (!bake_path || !bake_path.value().bake_dir ||
            bake_path.value().bake_dir.value().empty())
        {
          all_bakes_have_custom_dir = false;
          continue;
        }
        path_users.add_or_modify(
            bake_path.value().bake_dir.value(),
            [](int *value) { *value = 1; },
            [](int *value) { ++(*value); });
      }

      /* If all bakes have a custom directory, we're done. */
      if (all_bakes_have_custom_dir) {
        continue;
      }

      const std::optional<std::string> modifier_bake_dir = bake::get_modifier_bake_path(
          *bmain, *object, *nmd);
      if (!modifier_bake_dir) {
        continue;
      }

      path_users.add_or_modify(
          *modifier_bake_dir, [](int *value) { *value = 1; }, [](int *value) { ++(*value); });
    }
  }

  return path_users;
}

static wmOperatorStatus bake_simulation_invoke(bContext *C,
                                               wmOperator *op,
                                               const wmEvent * /*event*/)
{
  Vector<Object *> objects;
  if (RNA_boolean_get(op->ptr, "selected")) {
    CTX_DATA_BEGIN (C, Object *, object, selected_objects) {
      objects.append(object);
    }
    CTX_DATA_END;
  }
  else {
    if (Object *object = CTX_data_active_object(C)) {
      objects.append(object);
    }
  }

  /* Set empty paths to default if necessary. */
  bake_simulation_validate_paths(C, op, objects);

  PathUsersMap path_users = bake_simulation_get_path_users(C, objects);
  bool has_path_conflict = false;
  bool has_existing_bake_data = false;
  for (const auto &item : path_users.items()) {
    /* Check if multiple caches are writing to the same bake directory. */
    if (item.value > 1) {
      BKE_reportf(op->reports,
                  RPT_ERROR,
                  "Path conflict: %d caches set to path %s",
                  item.value,
                  item.key.data());
      has_path_conflict = true;
    }

    /* Check if path exists and contains bake data already. */
    if (bake_directory_has_data(item.key.data())) {
      has_existing_bake_data = true;
    }
  }

  if (has_path_conflict) {
    ui::popup_menu_reports(C, op->reports);
    return OPERATOR_CANCELLED;
  }
  if (has_existing_bake_data) {
    return WM_operator_confirm_ex(C,
                                  op,
                                  IFACE_("Overwrite existing bake data?"),
                                  nullptr,
                                  IFACE_("Bake"),
                                  ui::AlertIcon::None,
                                  false);
  }
  Vector<NodeBakeRequest> requests = bake_simulation_gather_requests(C, op);
  return start_bake_job(C, std::move(requests), op, BakeRequestsMode::Async);
}

static wmOperatorStatus bake_simulation_modal(bContext *C,
                                              wmOperator * /*op*/,
                                              const wmEvent * /*event*/)
{
  if (!WM_jobs_has_running(CTX_wm_manager(C), CTX_data_scene(C), WM_JOB_TYPE_BAKE_GEOMETRY_NODES))
  {
    return OPERATOR_FINISHED | OPERATOR_PASS_THROUGH;
  }
  return OPERATOR_PASS_THROUGH;
}

static wmOperatorStatus delete_baked_simulation_exec(bContext *C, wmOperator *op)
{
  Main *bmain = CTX_data_main(C);
  const angelo_writers::OwnJob angelo_writer;

  Vector<Object *> objects;
  if (RNA_boolean_get(op->ptr, "selected")) {
    CTX_DATA_BEGIN (C, Object *, object, selected_objects) {
      objects.append(object);
    }
    CTX_DATA_END;
  }
  else {
    if (Object *object = CTX_data_active_object(C)) {
      objects.append(object);
    }
  }

  if (objects.is_empty()) {
    return OPERATOR_CANCELLED;
  }

  StagedBakeRemoval staged(op->reports);
  for (Object *object : objects) {
    for (ModifierData &md : object->modifiers) {
      if (md.type == eModifierType_Nodes) {
        NodesModifierData *nmd = reinterpret_cast<NodesModifierData *>(&md);
        for (const NodesModifierBake &bake : Span(nmd->bakes, nmd->bakes_num)) {
          if (!staged.stage_bake(bmain, *object, *nmd, bake.id)) {
            return OPERATOR_CANCELLED;
          }
        }
      }
    }
  }
  staged.commit();
  for (Object *object : objects) {
    DEG_id_tag_update(&object->id, ID_RECALC_GEOMETRY);
  }

  WM_event_add_notifier(C, NC_OBJECT | ND_MODIFIER, nullptr);

  return OPERATOR_FINISHED;
}

static Vector<NodeBakeRequest> bake_single_node_gather_bake_request(bContext *C, wmOperator *op)
{
  Main *bmain = CTX_data_main(C);
  Scene *scene = CTX_data_scene(C);
  Object *object = reinterpret_cast<Object *>(
      WM_operator_properties_id_lookup_from_name_or_session_uid(bmain, op->ptr, ID_OB));
  if (object == nullptr) {
    return {};
  }
  std::string modifier_name = RNA_string_get(op->ptr, "modifier_name");
  ModifierData *md = BKE_modifiers_findby_name(object, modifier_name.c_str());
  if (md == nullptr) {
    return {};
  }
  NodesModifierData &nmd = *reinterpret_cast<NodesModifierData *>(md);
  if (!nmd.node_group || ID_MISSING(nmd.node_group)) {
    return {};
  }
  if (!BKE_modifier_is_enabled(scene, md, eModifierMode_Realtime)) {
    BKE_report(op->reports, RPT_ERROR, "Modifier containing the node is disabled");
    return {};
  }

  initialize_modifier_bake_directory_if_necessary(C, *object, nmd, op);

  const int bake_id = RNA_int_get(op->ptr, "bake_id");
  const bNode *node = nmd.node_group->find_nested_node(bake_id);
  if (node == nullptr) {
    return {};
  }
  if (!ELEM(node->type_legacy, GEO_NODE_SIMULATION_OUTPUT, GEO_NODE_BAKE)) {
    return {};
  }

  NodeBakeRequest request;
  request.object = object;
  request.nmd = &nmd;
  request.bake_id = bake_id;
  request.node_type = node->type_legacy;
  request.blob_sharing = std::make_unique<bake::BlobWriteSharing>();

  const NodesModifierBake *bake = nmd.find_bake(bake_id);
  if (!bake) {
    return {};
  }
  if (bake::get_node_bake_target(*object, nmd, bake_id) == NODES_MODIFIER_BAKE_TARGET_DISK) {
    request.path = bake::get_node_bake_path(*bmain, *object, nmd, bake_id);
    request.directory_setting = BKE_angelo_bake_directory_setting(nmd, *bake);
    if (!request.path) {
      BKE_report(op->reports,
                 RPT_INFO,
                 "Cannot determine bake location on disk. Falling back to packed bake.");
    }
  }

  if (node->type_legacy == GEO_NODE_BAKE && bake->bake_mode == NODES_MODIFIER_BAKE_MODE_STILL) {
    const int current_frame = scene->r.cfra;
    request.frame_start = current_frame;
    request.frame_end = current_frame;
  }
  else {
    const std::optional<IndexRange> frame_range = bake::get_node_bake_frame_range(
        *scene, *object, nmd, bake_id);
    if (!frame_range.has_value()) {
      return {};
    }
    if (frame_range->is_empty()) {
      return {};
    }
    request.frame_start = frame_range->first();
    request.frame_end = frame_range->last();
  }

  Vector<NodeBakeRequest> requests;
  requests.append(std::move(request));
  return requests;
}

static wmOperatorStatus bake_single_node_invoke(bContext *C,
                                                wmOperator *op,
                                                const wmEvent * /*event*/)
{
  Vector<NodeBakeRequest> requests = bake_single_node_gather_bake_request(C, op);
  if (requests.is_empty()) {
    return OPERATOR_CANCELLED;
  }
  return start_bake_job(C, std::move(requests), op, BakeRequestsMode::Async);
}

static wmOperatorStatus bake_single_node_exec(bContext *C, wmOperator *op)
{
  Vector<NodeBakeRequest> requests = bake_single_node_gather_bake_request(C, op);
  if (requests.is_empty()) {
    return OPERATOR_CANCELLED;
  }
  return start_bake_job(C, std::move(requests), op, BakeRequestsMode::Sync);
}

static wmOperatorStatus bake_single_node_modal(bContext *C,
                                               wmOperator * /*op*/,
                                               const wmEvent * /*event*/)
{
  if (!WM_jobs_has_running(CTX_wm_manager(C), CTX_data_scene(C), WM_JOB_TYPE_BAKE_GEOMETRY_NODES))
  {
    return OPERATOR_FINISHED | OPERATOR_PASS_THROUGH;
  }
  return OPERATOR_PASS_THROUGH;
}

static wmOperatorStatus delete_single_bake_exec(bContext *C, wmOperator *op)
{
  Main *bmain = CTX_data_main(C);
  Object *object = reinterpret_cast<Object *>(
      WM_operator_properties_id_lookup_from_name_or_session_uid(bmain, op->ptr, ID_OB));
  if (object == nullptr) {
    return OPERATOR_CANCELLED;
  }
  std::string modifier_name = RNA_string_get(op->ptr, "modifier_name");
  ModifierData *md = BKE_modifiers_findby_name(object, modifier_name.c_str());
  if (md == nullptr) {
    return OPERATOR_CANCELLED;
  }
  NodesModifierData &nmd = *reinterpret_cast<NodesModifierData *>(md);
  const int bake_id = RNA_int_get(op->ptr, "bake_id");

  const angelo_writers::OwnJob angelo_writer;
  if (!try_delete_bake(bmain, *object, nmd, bake_id, op->reports)) {
    return OPERATOR_CANCELLED;
  }

  DEG_id_tag_update(&object->id, ID_RECALC_GEOMETRY);
  WM_main_add_notifier(NC_OBJECT | ND_MODIFIER, nullptr);
  WM_main_add_notifier(NC_NODE, nullptr);
  return OPERATOR_FINISHED;
}

static wmOperatorStatus pack_single_bake_exec(bContext *C, wmOperator *op)
{
  Main *bmain = CTX_data_main(C);
  Object *object = reinterpret_cast<Object *>(
      WM_operator_properties_id_lookup_from_name_or_session_uid(bmain, op->ptr, ID_OB));
  if (object == nullptr) {
    return OPERATOR_CANCELLED;
  }
  std::string modifier_name = RNA_string_get(op->ptr, "modifier_name");
  ModifierData *md = BKE_modifiers_findby_name(object, modifier_name.c_str());
  if (md == nullptr) {
    return OPERATOR_CANCELLED;
  }
  NodesModifierData &nmd = *reinterpret_cast<NodesModifierData *>(md);
  const int bake_id = RNA_int_get(op->ptr, "bake_id");

  const std::optional<bake::BakePath> bake_path = bake::get_node_bake_path(
      *bmain, *object, nmd, bake_id);
  if (!bake_path) {
    return OPERATOR_CANCELLED;
  }
  NodesModifierBake *bake = nmd.find_bake(bake_id);
  if (!bake) {
    return OPERATOR_CANCELLED;
  }

  bake::pack_geometry_nodes_bake(*bmain, op->reports, *object, nmd, *bake);

  WM_main_add_notifier(NC_OBJECT | ND_MODIFIER, nullptr);
  WM_main_add_notifier(NC_NODE, nullptr);
  return OPERATOR_FINISHED;
}

static wmOperatorStatus unpack_single_bake_invoke(bContext *C,
                                                  wmOperator *op,
                                                  const wmEvent * /*event*/)
{
  ui::PopupMenu *pup = ui::popup_menu_begin(C, IFACE_("Unpack"), ICON_NONE);
  ui::Layout &layout = *popup_menu_layout(pup);

  layout.operator_context_set(wm::OpCallContext::ExecDefault);
  layout.op_enum(op->type->idname,
                 "method",
                 static_cast<IDProperty *>(op->ptr->data),
                 wm::OpCallContext::ExecRegionWin,
                 UI_ITEM_NONE);

  popup_menu_end(C, pup);

  return OPERATOR_INTERFACE;
}

static wmOperatorStatus unpack_single_bake_exec(bContext *C, wmOperator *op)
{
  Main *bmain = CTX_data_main(C);
  Object *object = reinterpret_cast<Object *>(
      WM_operator_properties_id_lookup_from_name_or_session_uid(bmain, op->ptr, ID_OB));
  if (object == nullptr) {
    return OPERATOR_CANCELLED;
  }
  std::string modifier_name = RNA_string_get(op->ptr, "modifier_name");
  ModifierData *md = BKE_modifiers_findby_name(object, modifier_name.c_str());
  if (md == nullptr) {
    return OPERATOR_CANCELLED;
  }
  NodesModifierData &nmd = *reinterpret_cast<NodesModifierData *>(md);
  const int bake_id = RNA_int_get(op->ptr, "bake_id");
  NodesModifierBake *bake = nmd.find_bake(bake_id);
  if (!bake) {
    return OPERATOR_CANCELLED;
  }

  const ePF_FileStatus method = ePF_FileStatus(RNA_enum_get(op->ptr, "method"));

  bake::UnpackGeometryNodesBakeResult result = bake::unpack_geometry_nodes_bake(
      *bmain, op->reports, *object, nmd, *bake, method);
  if (result != bake::UnpackGeometryNodesBakeResult::Success) {
    return OPERATOR_CANCELLED;
  }

  WM_main_add_notifier(NC_OBJECT | ND_MODIFIER, nullptr);
  WM_main_add_notifier(NC_NODE, nullptr);
  return OPERATOR_FINISHED;
}

void OBJECT_OT_simulation_nodes_cache_calculate_to_frame(wmOperatorType *ot)
{
  ot->name = "Calculate Simulation to Frame";
  ot->description =
      "Calculate simulations in geometry nodes modifiers from the start to current frame";
  ot->idname = __func__;

  ot->invoke = simulate_to_frame_invoke;
  ot->modal = simulate_to_frame_modal;
  ot->poll = simulate_to_frame_poll;

  RNA_def_boolean(ot->srna,
                  "selected",
                  false,
                  "Selected",
                  "Calculate all selected objects instead of just the active object");
}

void OBJECT_OT_simulation_nodes_cache_bake(wmOperatorType *ot)
{
  ot->name = "Bake Simulation";
  ot->description = "Bake simulations in geometry nodes modifiers";
  ot->idname = __func__;

  ot->exec = bake_simulation_exec;
  ot->invoke = bake_simulation_invoke;
  ot->modal = bake_simulation_modal;
  ot->poll = bake_simulation_poll;

  RNA_def_boolean(ot->srna, "selected", false, "Selected", "Bake cache on all selected objects");
}

void OBJECT_OT_simulation_nodes_cache_delete(wmOperatorType *ot)
{
  ot->name = "Delete Cached Simulation";
  ot->description = "Delete cached/baked simulations in geometry nodes modifiers";
  ot->idname = __func__;

  ot->exec = delete_baked_simulation_exec;
  ot->poll = ED_operator_object_active_editable;

  RNA_def_boolean(ot->srna, "selected", false, "Selected", "Delete cache on all selected objects");
}

static void single_bake_operator_props(wmOperatorType *ot)
{
  WM_operator_properties_id_lookup(ot, false);

  RNA_def_string(ot->srna,
                 "modifier_name",
                 nullptr,
                 0,
                 "Modifier Name",
                 "Name of the modifier that contains the node");
  RNA_def_int(
      ot->srna, "bake_id", 0, 0, INT32_MAX, "Bake ID", "Nested node id of the node", 0, INT32_MAX);
}

void OBJECT_OT_geometry_node_bake_single(wmOperatorType *ot)
{
  ot->name = "Bake Geometry Node";
  ot->description = "Bake a single bake node or simulation";
  ot->idname = "OBJECT_OT_geometry_node_bake_single";

  ot->invoke = bake_single_node_invoke;
  ot->exec = bake_single_node_exec;
  ot->modal = bake_single_node_modal;
  ot->poll = ED_operator_object_active_editable;

  single_bake_operator_props(ot);
}

void OBJECT_OT_geometry_node_bake_delete_single(wmOperatorType *ot)
{
  ot->name = "Delete Geometry Node Bake";
  ot->description = "Delete baked data of a single bake node or simulation";
  ot->idname = "OBJECT_OT_geometry_node_bake_delete_single";

  ot->exec = delete_single_bake_exec;
  ot->poll = ED_operator_object_active_editable;

  single_bake_operator_props(ot);
}

void OBJECT_OT_geometry_node_bake_pack_single(wmOperatorType *ot)
{
  ot->name = "Pack Geometry Node Bake";
  ot->description = "Pack baked data from disk into the .blend file";
  ot->idname = "OBJECT_OT_geometry_node_bake_pack_single";

  ot->exec = pack_single_bake_exec;
  ot->poll = ED_operator_object_active_editable;

  single_bake_operator_props(ot);
}

void OBJECT_OT_geometry_node_bake_unpack_single(wmOperatorType *ot)
{
  ot->name = "Unpack Geometry Node Bake";
  ot->description = "Unpack baked data from the .blend file to disk";
  ot->idname = "OBJECT_OT_geometry_node_bake_unpack_single";

  ot->exec = unpack_single_bake_exec;
  ot->invoke = unpack_single_bake_invoke;
  ot->poll = ED_operator_object_active_editable;

  single_bake_operator_props(ot);

  static const EnumPropertyItem method_items[] = {
      {PF_USE_LOCAL,
       "USE_LOCAL",
       0,
       "Use bake from current directory (create when necessary)",
       ""},
      {PF_WRITE_LOCAL,
       "WRITE_LOCAL",
       0,
       "Write bake to current directory (overwrite existing bake)",
       ""},
      {PF_USE_ORIGINAL,
       "USE_ORIGINAL",
       0,
       "Use bake in original location (create when necessary)",
       ""},
      {PF_WRITE_ORIGINAL,
       "WRITE_ORIGINAL",
       0,
       "Write bake to original location (overwrite existing file)",
       ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  RNA_def_enum(ot->srna, "method", method_items, PF_USE_LOCAL, "Method", "How to unpack");
}

}  // namespace ed::object::bake_simulation

}  // namespace blender
