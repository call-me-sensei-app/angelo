/* SPDX-FileCopyrightText: 2022 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup gpu
 */
#include "vk_shader.hh"
#include "vk_shader_interface.hh"
#include "vk_staging_buffer.hh"
#include "vk_state_manager.hh"
#include "vk_vertex_buffer.hh"

#include "vk_storage_buffer.hh"

#include "CLG_log.h"

namespace blender {

static CLG_LogRef LOG = {"gpu.vulkan"};

namespace gpu {

VKStorageBuffer::VKStorageBuffer(size_t size, GPUUsageType usage, const char *name)
    : StorageBuf(size, name), usage_(usage)
{
  UNUSED_VARS(usage_);
}
VKStorageBuffer::~VKStorageBuffer()
{
  unbind();
  if (async_read_buffer_) {
    MEM_delete(async_read_buffer_);
    async_read_buffer_ = nullptr;
  }
}

void VKStorageBuffer::update(const void *data)
{
  VKContext &context = *VKContext::get();
  ensure_allocated();
  if (!buffer_.is_allocated()) {
    CLOG_WARN(&LOG,
              "Unable to upload data to storage buffer as the storage buffer could not be "
              "allocated on GPU.");
    return;
  }
  if (usage_size_in_bytes_ == 0) {
    return;
  }

  if (usage_ == GPU_USAGE_STREAM) {
    const VKDevice &device = VKBackend::get().device;
    VKStreamingBuffer &streaming_buffer = *context.get_or_create_streaming_buffer(
        buffer_, device.physical_device_properties_get().limits.minStorageBufferOffsetAlignment);
    offset_ = streaming_buffer.update(context, data, usage_size_in_bytes_);
    return;
  }

  /* Fast path for small non-streaming SSBO uploads: inline `vkCmdUpdateBuffer` via the render
   * graph avoids per-update VMA staging buffer allocation/free overhead (matches VKUniformBuffer). */
  if (usage_size_in_bytes_ <= 65536 && (usage_size_in_bytes_ % 4) == 0 &&
      usage_size_in_bytes_ == size_t(buffer_.size_in_bytes()))
  {
    void *data_copy = MEM_new_uninitialized(usage_size_in_bytes_, __func__);
    memcpy(data_copy, data, usage_size_in_bytes_);
    buffer_.update_render_graph(context, data_copy);
    return;
  }

  VKStagingBuffer staging_buffer(
      buffer_, VKStagingBuffer::Direction::HostToDevice, 0, usage_size_in_bytes_);
  VKBuffer &buffer = staging_buffer.host_buffer_get();
  if (buffer.is_allocated()) {
    buffer.update_immediately(data);
    staging_buffer.copy_to_device(context);
  }
  else {
    CLOG_ERROR(
        &LOG,
        "Unable to upload data to storage buffer via a staging buffer as the staging buffer "
        "could not be allocated. Storage buffer will be filled with on zeros to reduce "
        "drawing artifacts due to read from uninitialized memory.");
    buffer_.clear(context, 0u);
  }
}

void VKStorageBuffer::update_sub(size_t offset, size_t size, const void *data)
{
  BLI_assert(usage_ != GPU_USAGE_STREAM);
  if (size == 0 || data == nullptr) {
    return;
  }
  VKContext &context = *VKContext::get();
  ensure_allocated();
  if (!buffer_.is_allocated()) {
    return;
  }
  BLI_assert(offset + size <= size_in_bytes_);
  VKStagingBuffer staging_buffer(
      buffer_, VKStagingBuffer::Direction::HostToDevice, offset, size);
  VKBuffer &host_buffer = staging_buffer.host_buffer_get();
  if (host_buffer.is_allocated()) {
    host_buffer.update_immediately(data);
    staging_buffer.copy_to_device(context);
  }
}

void VKStorageBuffer::ensure_allocated()
{
  if (!buffer_.is_allocated()) {
    allocate();
  }
}

void VKStorageBuffer::allocate()
{
  const VkBufferUsageFlags buffer_usage_flags = VK_BUFFER_USAGE_INDIRECT_BUFFER_BIT |
                                                VK_BUFFER_USAGE_STORAGE_BUFFER_BIT |
                                                VK_BUFFER_USAGE_TRANSFER_SRC_BIT |
                                                VK_BUFFER_USAGE_TRANSFER_DST_BIT;
  buffer_.create(size_in_bytes_,
                 buffer_usage_flags,
                 VMA_MEMORY_USAGE_AUTO_PREFER_DEVICE,
                 VmaAllocationCreateFlags(0),
                 0.8f,
                 false,
                 name_);
}

void VKStorageBuffer::bind(int slot)
{
  VKContext &context = *VKContext::get();
  context.state_manager_get().storage_buffer_bind(
      BindSpaceStorageBuffers::Type::StorageBuffer, this, slot, offset_);
}

void VKStorageBuffer::unbind()
{
  VKContext *context = VKContext::get();
  if (context) {
    context->state_manager_get().storage_buffer_unbind(this);
  }
}

void VKStorageBuffer::clear(uint32_t clear_value)
{
  ensure_allocated();
  VKContext &context = *VKContext::get();
  buffer_.clear(context, clear_value);
}

void VKStorageBuffer::copy_sub(VertBuf *src, uint dst_offset, uint src_offset, uint copy_size)
{
  ensure_allocated();
  if (copy_size == 0) {
    return;
  }

  VKVertexBuffer &src_vertex_buffer = *unwrap(src);
  src_vertex_buffer.upload();

  render_graph::VKCopyBufferNode::CreateInfo copy_buffer = {};
  copy_buffer.src_buffer = src_vertex_buffer.resource();
  copy_buffer.dst_buffer = resource();
  copy_buffer.region.srcOffset = src_offset;
  copy_buffer.region.dstOffset = dst_offset;
  copy_buffer.region.size = copy_size;

  VKContext &context = *VKContext::get();
  context.render_graph().add_node(copy_buffer);
}

void VKStorageBuffer::flush_to_host(bool is_explicit)
{
  ensure_allocated();

  /* Allocating huge buffers can fail, in that case we skip copying data. */
  if (!buffer_.is_allocated()) {
    return;
  }

  if (async_read_pending_) {
    /* Re-flush requested before a previous async read was consumed: discard the in-flight staging
     * buffer (deferred-freed safely by `VKBuffer::free`) and capture fresh device contents. */
    MEM_delete(async_read_buffer_);
    async_read_buffer_ = nullptr;
    async_read_pending_ = false;
    async_read_explicit_ = false;
    async_read_size_ = 0;
  }

  const VkDeviceSize total_size = VkDeviceSize(buffer_.size_in_bytes());
  const VkDeviceSize src_offset = (usage_ == GPU_USAGE_STREAM) ? offset_ : 0;
  VkDeviceSize copy_size = 0;
  if (usage_ == GPU_USAGE_STREAM) {
    if (src_offset < total_size) {
      copy_size = std::min(VkDeviceSize(usage_size_in_bytes_), total_size - src_offset);
    }
  }
  else {
    copy_size = total_size;
  }

  if (copy_size == 0) {
    return;
  }

  /* Reuse previously completed staging buffer (when large enough) to avoid per-sample VMA
   * allocation churn on small recurring readbacks (e.g., EEVEE shadow statistics). */
  if (async_read_buffer_ != nullptr &&
      VkDeviceSize(async_read_buffer_->host_buffer_get().size_in_bytes()) < copy_size)
  {
    MEM_delete(async_read_buffer_);
    async_read_buffer_ = nullptr;
  }
  if (async_read_buffer_ == nullptr) {
    const VkDeviceSize staging_size = (is_explicit && total_size <= 65536) ? total_size : copy_size;
    async_read_buffer_ = MEM_new<VKStagingBuffer>(
        __func__, buffer_, VKStagingBuffer::Direction::DeviceToHost, src_offset, staging_size);
    if (!async_read_buffer_->host_buffer_get().is_mapped()) {
      CLOG_ERROR(
          &LOG,
          "Unable to read data from storage buffer via a staging buffer as the staging buffer "
          "could not be allocated.");
      MEM_delete(async_read_buffer_);
      async_read_buffer_ = nullptr;
      return;
    }
  }

  VKContext &context = *VKContext::get();
  async_read_buffer_->copy_from_device(context, src_offset, copy_size);
  async_read_buffer_->host_buffer_get().async_flush_to_host(context);
  async_read_pending_ = true;
  async_read_explicit_ = is_explicit;
  async_read_size_ = size_t(copy_size);
}

void VKStorageBuffer::async_flush_to_host()
{
  flush_to_host(true);
}

void VKStorageBuffer::read(void *data)
{
  if (data == nullptr) {
    return;
  }

  if (!async_read_pending_) {
    flush_to_host(false);
  }

  /* Skip reading when the device or staging buffer could not be allocated or range is empty. */
  if (!async_read_pending_ || async_read_buffer_ == nullptr) {
    return;
  }

  VKContext &context = *VKContext::get();
  const bool wait_ok = async_read_buffer_->host_buffer_get().read_async(
      context, data, async_read_size_);
  /* Cap persistent staging reuse to explicit async readbacks <= 64 KiB; release immediately after
   * one-off synchronous reads, large buffers, or failed waits. */
  const bool keep_reusable = wait_ok && async_read_explicit_ &&
                             (buffer_.size_in_bytes() <= 65536);
  async_read_pending_ = false;
  async_read_explicit_ = false;
  async_read_size_ = 0;

  if (!keep_reusable) {
    MEM_delete(async_read_buffer_);
    async_read_buffer_ = nullptr;
  }
}

}  // namespace gpu
}  // namespace blender
