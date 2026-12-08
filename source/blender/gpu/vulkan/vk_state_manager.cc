/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup gpu
 */

#include "vk_state_manager.hh"
#include "vk_context.hh"
#include "vk_index_buffer.hh"
#include "vk_shader.hh"
#include "vk_storage_buffer.hh"
#include "vk_texture.hh"
#include "vk_uniform_buffer.hh"
#include "vk_vertex_buffer.hh"

#include "GPU_capabilities.hh"

namespace blender::gpu {

void VKStateManager::apply_state()
{
  /* Intentionally empty. State is polled during pipeline creation and doesn't need to be applied.
   * If this leads to issues we should have an active state. */
}

void VKStateManager::force_state()
{
  /* Intentionally empty. State is polled during pipeline creation and is always forced. */
}

void VKStateManager::issue_barrier(GPUBarrier barrier_bits)
{
  /**
   * Workaround for EEVEE ThicknessFromShadow shader.
   *
   * EEVEE light evaluation uses layered sub-pass tracking. Currently, the tracking supports
   * transitioning a layer to a different layout once per rendering scope. When using the thickness
   * from shadow, the layers need to be transitioned twice: once to image load/store for the
   * thickness from shadow shader and then to a sampler for the light evaluation shader. We work
   * around this limitation by suspending the rendering.
   *
   * The reason we need to suspend the rendering is that Vulkan, by default, doesn't support layout
   * transitions between the begin and end of rendering. By suspending the render, the graph will
   * create a new node group that allows the necessary image layout transition.
   *
   * This limitation could also be addressed in the render graph scheduler, but that would be quite
   * a hassle to track and might not be worth the effort.
   */
  if (bool(barrier_bits & GPU_BARRIER_SHADER_IMAGE_ACCESS)) {
    VKContext &context = *VKContext::get();
    context.rendering_end();
  }
}

void VKStateManager::texture_bind(Texture *texture, GPUSamplerState sampler, int binding)
{
  textures_.bind(BindSpaceTextures::Type::Texture, texture, sampler, binding);
  is_dirty = true;
}

void VKStateManager::texture_unbind(Texture *texture)
{
  if (textures_.unbind(texture)) {
    is_dirty = true;
  }
}

void VKStateManager::texture_unbind_all()
{
  if (textures_.unbind_all()) {
    is_dirty = true;
  }
}

void VKStateManager::image_bind(Texture *texture_, int binding)
{
  VKTexture *texture = unwrap(texture_);
  if (images_.bind(texture, binding, TextureWriteFormat(texture->format_get()), this)) {
    is_dirty = true;
  }
}

void VKStateManager::image_unbind(Texture *texture_)
{
  VKTexture *texture = unwrap(texture_);
  if (images_.unbind(texture, this)) {
    is_dirty = true;
  }
}

void VKStateManager::image_unbind_all()
{
  if (images_.unbind_all()) {
    image_formats.fill(TextureWriteFormat::Invalid);
    is_dirty = true;
  }
}

void VKStateManager::uniform_buffer_bind(VKUniformBuffer *uniform_buffer, int binding)
{
  const VkBuffer vk_handle = uniform_buffer ? uniform_buffer->vk_handle() : VK_NULL_HANDLE;
  if (uniform_buffers_.bind(uniform_buffer, vk_handle, binding)) {
    is_dirty = true;
  }
}

void VKStateManager::uniform_buffer_unbind(VKUniformBuffer *uniform_buffer)
{
  if (uniform_buffers_.unbind(uniform_buffer)) {
    is_dirty = true;
  }
}

void VKStateManager::uniform_buffer_unbind_all()
{
  if (uniform_buffers_.unbind_all()) {
    is_dirty = true;
  }
}

void VKStateManager::texel_buffer_bind(VKVertexBuffer &vertex_buffer, int binding)
{
  textures_.bind(BindSpaceTextures::Type::VertexBuffer,
                 &vertex_buffer,
                 GPUSamplerState::default_sampler(),
                 binding);
  is_dirty = true;
}

void VKStateManager::texel_buffer_unbind(VKVertexBuffer &vertex_buffer)
{
  if (textures_.unbind(&vertex_buffer)) {
    is_dirty = true;
  }
}

void VKStateManager::storage_buffer_bind(BindSpaceStorageBuffers::Type resource_type,
                                         void *resource,
                                         int binding,
                                         VkDeviceSize offset)
{
  VkBuffer vk_handle = VK_NULL_HANDLE;
  VkDeviceSize size = 0;
  if (resource != nullptr) {
    switch (resource_type) {
      case BindSpaceStorageBuffers::Type::StorageBuffer: {
        const VKStorageBuffer *storage_buffer = static_cast<const VKStorageBuffer *>(resource);
        vk_handle = storage_buffer->vk_handle();
        size = storage_buffer->usage_size_get();
        break;
      }
      case BindSpaceStorageBuffers::Type::UniformBuffer: {
        const VKUniformBuffer *uniform_buffer = static_cast<const VKUniformBuffer *>(resource);
        vk_handle = uniform_buffer->vk_handle();
        const VkDeviceSize ubo_size = uniform_buffer->size_in_bytes();
        size = (ubo_size > offset) ? (ubo_size - offset) : 0;
        break;
      }
      case BindSpaceStorageBuffers::Type::Buffer: {
        const VKBuffer *buffer = static_cast<const VKBuffer *>(resource);
        vk_handle = buffer->vk_handle();
        const VkDeviceSize buffer_size = VkDeviceSize(buffer->size_in_bytes());
        size = (buffer_size > offset) ? (buffer_size - offset) : 0;
        break;
      }
      case BindSpaceStorageBuffers::Type::VertexBuffer:
      case BindSpaceStorageBuffers::Type::IndexBuffer:
      case BindSpaceStorageBuffers::Type::Unused:
        break;
    }
  }
  if (storage_buffers_.bind(resource_type, resource, vk_handle, binding, offset, size)) {
    is_dirty = true;
  }
}

void VKStateManager::storage_buffer_unbind(void *resource)
{
  if (storage_buffers_.unbind(resource)) {
    is_dirty = true;
  }
}

void VKStateManager::storage_buffer_unbind_all()
{
  if (storage_buffers_.unbind_all()) {
    is_dirty = true;
  }
}

void VKStateManager::toplevelas_bind(VKTopLevelAS &tlas, int slot)
{
  acceleration_structures_.bind(&tlas, slot);
  is_dirty = true;
}

void VKStateManager::toplevelas_unbind(void *resource)
{
  if (acceleration_structures_.unbind(resource)) {
    is_dirty = true;
  }
}

}  // namespace blender::gpu
