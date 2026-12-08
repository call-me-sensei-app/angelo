/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Angelo GTests only: the scene a captured Undo memfile records (its FileGlobal's curscene), read back
 * from the memfile's own bytes as a file read would. Shared by angelo_undo_capture_window_test.cc and
 * angelo_checkpoint_undo_test.cc. */

#pragma once

#include <memory>
#include <string>
#include <variant>

#include "testing/testing.h"

#include "BLI_filereader.hh"

#include "DNA_fileglobal_types.h"

#include "BLO_core_bhead.hh"
#include "BLO_core_blend_header.hh"
#include "BLO_undofile.hh"

#include "undo_intern.hh"

namespace blender::ed::undo::tests {

inline const Scene *memfile_recorded_scene(const MemFileUndoStep &step)
{
  std::string bytes;
  const MemFile &file = step.data->memfile;
  for (const MemFileChunk *chunk = static_cast<const MemFileChunk *>(file.chunks.first()); chunk;
       chunk = static_cast<const MemFileChunk *>(chunk->next))
  {
    bytes.append(chunk->buf, size_t(chunk->size));
  }
  auto close = [](FileReader *reader) { reader->close(reader); };
  std::unique_ptr<FileReader, decltype(close)> reader(
      BLI_filereader_new_memory(bytes.data(), bytes.size()), close);
  const auto decoded = BLO_readfile_blender_header_decode(reader.get());
  if (!std::holds_alternative<BlenderHeader>(decoded)) {
    ADD_FAILURE() << "Not a blend header";
    return nullptr;
  }
  const BlenderHeader header = std::get<BlenderHeader>(decoded);
  while (size_t(reader->offset) < bytes.size()) {
    const auto block = BLO_readfile_read_bhead(reader.get(), header.bhead_type());
    if (!block.has_value() || block->code == BLO_CODE_ENDB) {
      break;
    }
    if (block->code == BLO_CODE_GLOB && block->len == sizeof(FileGlobal)) {
      FileGlobal global;
      if (reader->read(reader.get(), &global, sizeof(global)) != int64_t(sizeof(global))) {
        ADD_FAILURE() << "Short FileGlobal in the captured snapshot";
        return nullptr;
      }
      return global.curscene;
    }
    reader->seek(reader.get(), block->len, SEEK_CUR);
  }
  ADD_FAILURE() << "No FileGlobal in the captured snapshot";
  return nullptr;
}

}  // namespace blender::ed::undo::tests
