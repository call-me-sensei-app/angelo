/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup gpu
 */

#pragma once

#include "gpu_state_private.hh"

#include "BLI_array.hh"

#include "render_graph/vk_resource_access_info.hh"

namespace blender::gpu {
class VKTexture;
class VKUniformBuffer;
class VKVertexBuffer;
class VKStorageBuffer;
class VKIndexBuffer;
class VKContext;
class VKDescriptorSetTracker;
class VKTopLevelAS;

/**
 * Offset when searching for bindings.
 *
 * When shaders combine images and samplers, the images have to be offset to find the correct
 * shader input. Both textures and images are stored in the uniform list and their ID can be
 * overlapping.
 */
static constexpr int BIND_SPACE_IMAGE_OFFSET = 512;

/** Bind space for a uniform buffers. */
class BindSpaceUniformBuffers {
 public:
  struct Elem {
    VKUniformBuffer *resource = nullptr;
    VkBuffer vk_handle = VK_NULL_HANDLE;
  };
  Vector<Elem> bound_resources;

  bool bind(VKUniformBuffer *resource, VkBuffer vk_handle, int binding)
  {
    if (bound_resources.size() <= binding) {
      bound_resources.resize(binding + 1, {});
    }
    Elem &slot = bound_resources[binding];
    if (vk_handle != VK_NULL_HANDLE && slot.resource == resource && slot.vk_handle == vk_handle) {
      return false;
    }
    slot.resource = resource;
    slot.vk_handle = vk_handle;
    return true;
  }

  VKUniformBuffer *get(int binding) const
  {
    return bound_resources[binding].resource;
  }

  bool unbind(void *resource)
  {
    bool changed = false;
    for (int index : IndexRange(bound_resources.size())) {
      if (bound_resources[index].resource == resource) {
        bound_resources[index] = {};
        changed = true;
      }
    }
    return changed;
  }

  bool unbind_all()
  {
    if (bound_resources.is_empty()) {
      return false;
    }
    bound_resources.clear();
    return true;
  }
};

/**
 * Bind space for image resources.
 */
template<int Offset> class BindSpaceImages {
 public:
  Vector<VKTexture *> bound_resources;

  bool bind(VKTexture *resource,
            int binding,
            TextureWriteFormat format,
            StateManager *state_manager)
  {
    if (binding >= Offset) {
      binding -= Offset;
    }
    BLI_assert(binding >= 0 && binding < GPU_MAX_IMAGE);
    if (binding < 0 || binding >= GPU_MAX_IMAGE) {
      return false;
    }
    if (bound_resources.size() <= binding) {
      bound_resources.resize(binding + 1, nullptr);
    }
    bound_resources[binding] = resource;
    state_manager->image_formats[binding] = format;
    return true;
  }

  VKTexture *get(int binding) const
  {
    if (binding >= Offset) {
      binding -= Offset;
    }
    if (binding < 0 || binding >= bound_resources.size()) {
      return nullptr;
    }
    return bound_resources[binding];
  }

  bool unbind(void *resource, StateManager *state_manager)
  {
    bool changed = false;
    for (int index : IndexRange(bound_resources.size())) {
      if (bound_resources[index] == resource) {
        bound_resources[index] = nullptr;
        state_manager->image_formats[index] = TextureWriteFormat::Invalid;
        changed = true;
      }
    }
    return changed;
  }

  bool unbind_all()
  {
    if (bound_resources.is_empty()) {
      return false;
    }
    bound_resources.clear();
    return true;
  }
};

/** Bind space for storage buffers. */
class BindSpaceStorageBuffers {
 public:
  enum class Type {
    Unused,
    UniformBuffer,
    VertexBuffer,
    IndexBuffer,
    StorageBuffer,
    Buffer,
  };
  struct Elem {
    Type resource_type = Type::Unused;
    void *resource = nullptr;
    VkDeviceSize offset = 0;
    VkDeviceSize size = 0;
    VkBuffer vk_handle = VK_NULL_HANDLE;
  };
  Vector<Elem> bound_resources;

  bool bind(Type resource_type,
            void *resource,
            VkBuffer vk_handle,
            int binding,
            VkDeviceSize offset,
            VkDeviceSize size)
  {
    if (bound_resources.size() <= binding) {
      bound_resources.resize(binding + 1, {});
    }
    Elem &slot = bound_resources[binding];
    if (vk_handle != VK_NULL_HANDLE && slot.resource_type == resource_type &&
        slot.resource == resource && slot.offset == offset && slot.size == size &&
        slot.vk_handle == vk_handle)
    {
      return false;
    }
    slot.resource_type = resource_type;
    slot.resource = resource;
    slot.offset = offset;
    slot.size = size;
    slot.vk_handle = vk_handle;
    return true;
  }

  const Elem &get(int binding) const
  {
    return bound_resources[binding];
  }

  bool unbind(void *resource)
  {
    bool changed = false;
    for (int index : IndexRange(bound_resources.size())) {
      if (bound_resources[index].resource == resource) {
        bound_resources[index] = {};
        changed = true;
      }
    }
    return changed;
  }

  bool unbind_all()
  {
    if (bound_resources.is_empty()) {
      return false;
    }
    bound_resources.clear();
    return true;
  }
};

/** Bind space for textures. */
class BindSpaceTextures {
 public:
  enum class Type {
    Unused,
    Texture,
    VertexBuffer,
  };
  struct Elem {
    Type resource_type;
    void *resource;
    GPUSamplerState sampler;
  };
  Vector<Elem> bound_resources;

  void bind(Type resource_type, void *resource, GPUSamplerState sampler, int binding)
  {
    if (bound_resources.size() <= binding) {
      bound_resources.resize(binding + 1, {});
    }
    bound_resources[binding].resource_type = resource_type;
    bound_resources[binding].resource = resource;
    bound_resources[binding].sampler = sampler;
  }

  const Elem *get(int binding) const
  {
    if (binding >= bound_resources.size()) {
      /* TODO: Check with @Jeroen-Bakker.
       * Could we ensure state_manager adds default initialized bindings for each ShaderInterface
       * resource? (See #142097). */
      return nullptr;
    }
    return &bound_resources[binding];
  }

  bool unbind(void *resource)
  {
    bool changed = false;
    for (int index : IndexRange(bound_resources.size())) {
      if (bound_resources[index].resource == resource) {
        bound_resources[index].resource = nullptr;
        bound_resources[index].resource_type = Type::Unused;
        bound_resources[index].sampler = GPUSamplerState::default_sampler();
        changed = true;
      }
    }
    return changed;
  }

  bool unbind_all()
  {
    if (bound_resources.is_empty()) {
      return false;
    }
    bound_resources.clear();
    return true;
  }
};

class BindSpaceTopLevelAS {
 public:
  Vector<VKTopLevelAS *> bound_resources;

  void bind(VKTopLevelAS *resource, int binding)
  {
    if (bound_resources.size() <= binding) {
      bound_resources.resize(binding + 1);
    }
    bound_resources[binding] = resource;
  }

  VKTopLevelAS *get(int binding) const
  {
    return bound_resources[binding];
  }

  bool unbind(void *resource)
  {
    bool changed = false;
    for (int index : IndexRange(bound_resources.size())) {
      if (bound_resources[index] == resource) {
        bound_resources[index] = nullptr;
        changed = true;
      }
    }
    return changed;
  }

  bool unbind_all()
  {
    if (bound_resources.is_empty()) {
      return false;
    }
    bound_resources.clear();
    return true;
  }
};

class VKStateManager : public StateManager {
  friend class VKDescriptorSetUpdator;
  friend class VKDescriptorSetTracker;

  BindSpaceTextures textures_;
  BindSpaceImages<BIND_SPACE_IMAGE_OFFSET> images_;
  BindSpaceUniformBuffers uniform_buffers_;
  BindSpaceStorageBuffers storage_buffers_;
  BindSpaceTopLevelAS acceleration_structures_;

 public:
  bool is_dirty = false;

  void apply_state() override;
  void force_state() override;

  void issue_barrier(GPUBarrier barrier_bits) override;

  void texture_bind(Texture *texture, GPUSamplerState sampler, int binding) override;
  void texture_unbind(Texture *texture) override;
  void texture_unbind_all() override;

  void image_bind(Texture *texture, int binding) override;
  void image_unbind(Texture *texture) override;
  void image_unbind_all() override;

  void uniform_buffer_bind(VKUniformBuffer *uniform_buffer, int binding);
  void uniform_buffer_unbind(VKUniformBuffer *uniform_buffer);
  void uniform_buffer_unbind_all();

  void texel_buffer_bind(VKVertexBuffer &vertex_buffer, int binding);
  void texel_buffer_unbind(VKVertexBuffer &vertex_buffer);

  void storage_buffer_bind(BindSpaceStorageBuffers::Type resource_type,
                           void *resource,
                           int binding)
  {
    storage_buffer_bind(resource_type, resource, binding, 0);
  }
  void storage_buffer_bind(BindSpaceStorageBuffers::Type resource_type,
                           void *resource,
                           int binding,
                           VkDeviceSize offset);
  void storage_buffer_unbind(void *resource);
  void storage_buffer_unbind_all();

  void toplevelas_bind(VKTopLevelAS &tlas, int slot);
  void toplevelas_unbind(void *resource);
};
}  // namespace blender::gpu
