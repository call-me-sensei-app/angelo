/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup gpu
 */

#include "vk_staging_buffer.hh"
#include "vk_context.hh"

namespace blender::gpu {

VKStagingBuffer::VKStagingBuffer(const VKBuffer &device_buffer,
                                 Direction direction,
                                 VkDeviceSize device_buffer_offset,
                                 VkDeviceSize region_size)
    : device_buffer_(device_buffer),
      device_buffer_offset_(device_buffer_offset),
      region_size_(region_size == UINT64_MAX ? device_buffer.size_in_bytes() : region_size)
{
  VkBufferUsageFlags usage = 0;
  VmaMemoryUsage memory_usage = VMA_MEMORY_USAGE_AUTO;
  VmaAllocationCreateFlags alloc_flags = 0;
  switch (direction) {
    case Direction::HostToDevice:
      usage = VK_BUFFER_USAGE_TRANSFER_SRC_BIT;
      memory_usage = VMA_MEMORY_USAGE_AUTO_PREFER_DEVICE;
      alloc_flags = VMA_ALLOCATION_CREATE_MAPPED_BIT |
                    VMA_ALLOCATION_CREATE_HOST_ACCESS_SEQUENTIAL_WRITE_BIT;
      break;
    case Direction::DeviceToHost:
      usage = VK_BUFFER_USAGE_TRANSFER_DST_BIT;
      /* Prefer cached host-visible system RAM for GPU->CPU readbacks to avoid uncached WC VRAM
       * reads over PCIe (matches `VKTexture::read_sub`). */
      memory_usage = VMA_MEMORY_USAGE_AUTO_PREFER_HOST;
      alloc_flags = VMA_ALLOCATION_CREATE_MAPPED_BIT |
                    VMA_ALLOCATION_CREATE_HOST_ACCESS_RANDOM_BIT;
      break;
    default:
      BLI_assert_unreachable();
      break;
  }

  host_buffer_.create(
      region_size_, usage, memory_usage, alloc_flags, 0.4f, false, "StagingBuffer");
}

void VKStagingBuffer::copy_to_device(VKContext &context)
{
  if (region_size_ == 0) {
    return;
  }
  BLI_assert(host_buffer_.is_allocated() && host_buffer_.is_mapped());
  /* Ensure host writes are visible to the device on non-coherent memory types. */
  host_buffer_.flush_mapped_memory();
  render_graph::VKCopyBufferNode::CreateInfo copy_buffer = {};
  copy_buffer.src_buffer = host_buffer_.resource();
  copy_buffer.dst_buffer = device_buffer_.resource();
  copy_buffer.region.dstOffset = device_buffer_offset_;
  copy_buffer.region.size = region_size_;

  context.render_graph().add_node(copy_buffer);
}

void VKStagingBuffer::copy_from_device(VKContext &context)
{
  copy_from_device(context, device_buffer_offset_, region_size_);
}

void VKStagingBuffer::copy_from_device(VKContext &context,
                                       VkDeviceSize src_offset,
                                       VkDeviceSize copy_size)
{
  if (copy_size == 0) {
    return;
  }
  BLI_assert(host_buffer_.is_allocated() && host_buffer_.is_mapped());
  BLI_assert(copy_size <= VkDeviceSize(host_buffer_.size_in_bytes()));
  render_graph::VKCopyBufferNode::CreateInfo copy_buffer = {};
  copy_buffer.src_buffer = device_buffer_.resource();
  copy_buffer.dst_buffer = host_buffer_.resource();
  copy_buffer.region.srcOffset = src_offset;
  copy_buffer.region.dstOffset = 0;
  copy_buffer.region.size = copy_size;
  copy_buffer.host_read_barrier = true;

  context.render_graph().add_node(copy_buffer);
}

void VKStagingBuffer::free()
{
  host_buffer_.free();
}

}  // namespace blender::gpu
