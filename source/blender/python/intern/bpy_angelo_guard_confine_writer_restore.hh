/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <cstdint>
#include <memory>
#include <mutex>
#include <optional>
#include <string>

#include "BLI_map.hh"

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_value_history.hh"

namespace blender {
struct Main;
struct NodeCompositorFileOutputItem;
struct PointerRNA;
struct PropertyRNA;
struct bNode;
}  // namespace blender

namespace blender::angelo_guard {

/* One declared property of one owner. Its address is stable in the process history. */
struct WriterPropertySetters {
  RawMap<std::string, ValueHistory, 1> instances;
  uint64_t revision = 0;
  int pending = 0;
};

/** In-memory undo of the entry vote for an input put back by one native script call. */
class WriterRestoreScope {
 public:
  explicit WriterRestoreScope(int chat_handle);
  ~WriterRestoreScope();
  void finish();

  /* The setter transfers the history lock to store_started, which can release it before reading
   * the first store's path context. The declaration stays pending until store_committed. */
  static void store_started(WriterPropertySetters &setters,
                            int chat,
                            const PointerRNA &ptr,
                            PropertyRNA *property,
                            const std::string &instance,
                            const std::optional<WriterValueDigest> &value,
                            std::unique_lock<std::mutex> lock);
  static void store_committed(WriterPropertySetters &setters,
                              const std::string &instance,
                              const ValueHistory &history,
                              int chat,
                              std::optional<uint64_t> voted_value);

 private:
  struct State;
  static thread_local WriterRestoreScope *current_;
  std::unique_ptr<State> state_;
  int chat_;
};

struct FileOutputWriterInstance {
  const bNode *node;
  const NodeCompositorFileOutputItem *item;
};

std::optional<FileOutputWriterInstance> writer_file_output_instance(const PointerRNA &ptr);
bool writer_instance_still_owned(const PointerRNA &ptr);
/* Input-specific context. The scope compares the document path separately for every input. */
std::optional<WriterValueDigest> writer_path_context(const Main &main,
                                                    PointerRNA &ptr,
                                                    PropertyRNA *property);

}  // namespace blender::angelo_guard
