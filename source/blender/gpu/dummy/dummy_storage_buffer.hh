/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup gpu
 */

#pragma once

#include <cstring>

#include "gpu_storage_buffer_private.hh"

namespace blender::gpu {

class DummyStorageBuf : public StorageBuf {
 public:
  DummyStorageBuf(size_t size, const char *name) : StorageBuf(size, name) {}
  ~DummyStorageBuf() override = default;

  void update(const void * /*data*/) override {}
  void update_sub(size_t /*offset*/, size_t /*size*/, const void * /*data*/) override {}
  void bind(int /*slot*/) override {}
  void unbind() override {}
  void clear(uint32_t /*clear_value*/) override {}
  void copy_sub(VertBuf * /*src*/,
                uint /*dst_offset*/,
                uint /*src_offset*/,
                uint /*copy_size*/) override
  {
  }
  void read(void *data) override
  {
    if (data != nullptr && size_in_bytes_ > 0) {
      memset(data, 0, size_in_bytes_);
    }
  }
  void async_flush_to_host() override {}
  void sync_as_indirect_buffer() override {}
};

}  // namespace blender::gpu
