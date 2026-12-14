/* SPDX-FileCopyrightText: 2022 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup gpu
 */

#pragma once

#include "GPU_texture.hh"

#include "GPU_vertex_buffer.hh"
#include "gpu_storage_buffer_private.hh"

#include "vk_buffer.hh"
#include "vk_staging_buffer.hh"

namespace blender::gpu {
class VertBuf;

class VKStorageBuffer : public StorageBuf {
  GPUUsageType usage_;
  VKBuffer buffer_;

  /** Reusable staging buffer that is used when doing an async read-back. */
  VKStagingBuffer *async_read_buffer_ = nullptr;
  /** True when `async_read_buffer_` holds an unconsumed/in-flight async flush snapshot. */
  bool async_read_pending_ = false;
  /** True when the pending snapshot came from an explicit `async_flush_to_host()` call. */
  bool async_read_explicit_ = false;
  /** Logical byte count captured by the pending snapshot. */
  size_t async_read_size_ = 0;
  VkDeviceSize offset_ = 0;

 public:
  VKStorageBuffer(size_t size, GPUUsageType usage, const char *name);
  ~VKStorageBuffer();

  void update(const void *data) override;
  void update_sub(size_t offset, size_t size, const void *data) override;
  void bind(int slot) override;
  void unbind() override;
  void clear(uint32_t clear_value) override;
  void copy_sub(VertBuf *src, uint dst_offset, uint src_offset, uint copy_size) override;
  void read(void *data) override;
  void async_flush_to_host() override;
  void sync_as_indirect_buffer() override { /* No-Op. */ };

  VkBuffer vk_handle() const
  {
    return buffer_.vk_handle();
  }
  const VKResourceWithHandle<VkBuffer> &resource() const
  {
    return buffer_.resource();
  }
  inline VkDeviceAddress device_address_get() const
  {
    return buffer_.device_address_get();
  }

  int64_t size_in_bytes() const
  {
    return buffer_.size_in_bytes();
  }
  VkDeviceSize offset_get() const
  {
    return offset_;
  }

  void ensure_allocated();

 private:
  void allocate();
  void flush_to_host(bool is_explicit);
};

BLI_INLINE VKStorageBuffer *unwrap(StorageBuf *storage_buffer)
{
  return static_cast<VKStorageBuffer *>(storage_buffer);
}

}  // namespace blender::gpu
