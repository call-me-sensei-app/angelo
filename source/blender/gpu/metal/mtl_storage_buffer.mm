/* SPDX-FileCopyrightText: 2022 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup gpu
 */

#include "BLI_string.hh"
#include "BLI_time.hh"

#include "GPU_state.hh"
#include "gpu_backend.hh"
#include "gpu_context_private.hh"

#include "mtl_backend.hh"
#include "mtl_context.hh"
#include "mtl_debug.hh"
#include "mtl_index_buffer.hh"
#include "mtl_memory.hh"
#include "mtl_storage_buffer.hh"
#include "mtl_uniform_buffer.hh"
#include "mtl_vertex_buffer.hh"
#include <cstdio>

namespace blender::gpu {

static CLG_LogRef LOG = {"gpu.metal"};

/* -------------------------------------------------------------------- */
/** \name Creation & Deletion
 * \{ */

MTLStorageBuf::MTLStorageBuf(size_t size) : StorageBuf(size, "Immediate")
{
  usage_ = GPU_USAGE_STREAM;
  storage_source_ = MTL_STORAGE_BUF_TYPE_DEFAULT;
  metal_buffer_ = MTLContext::get_global_memory_manager()->allocate_aligned(size, 256, true);
}

MTLStorageBuf::MTLStorageBuf(size_t size, GPUUsageType usage, const char *name)
    : StorageBuf(size, name)
{
  usage_ = usage;
  /* Do not create SSBO MTL buffer here to allow allocation from any thread. */
  storage_source_ = MTL_STORAGE_BUF_TYPE_DEFAULT;
  metal_buffer_ = nullptr;
}

MTLStorageBuf::MTLStorageBuf(MTLUniformBuf *uniform_buf, size_t size)
    : StorageBuf(size, "UniformBuffer_as_SSBO")
{
  usage_ = GPU_USAGE_DYNAMIC;
  storage_source_ = MTL_STORAGE_BUF_TYPE_UNIFORMBUF;
  uniform_buffer_ = uniform_buf;
  BLI_assert(uniform_buffer_ != nullptr);
}

MTLStorageBuf::MTLStorageBuf(MTLVertBuf *vert_buf, size_t size)
    : StorageBuf(size, "VertexBuffer_as_SSBO")
{
  usage_ = GPU_USAGE_DYNAMIC;
  storage_source_ = MTL_STORAGE_BUF_TYPE_VERTBUF;
  vertex_buffer_ = vert_buf;
  BLI_assert(vertex_buffer_ != nullptr);
}

MTLStorageBuf::MTLStorageBuf(MTLIndexBuf *index_buf, size_t size)
    : StorageBuf(size, "IndexBuffer_as_SSBO")
{
  usage_ = GPU_USAGE_DYNAMIC;
  storage_source_ = MTL_STORAGE_BUF_TYPE_INDEXBUF;
  index_buffer_ = index_buf;
  BLI_assert(index_buffer_ != nullptr);
}

MTLStorageBuf::MTLStorageBuf(MTLTexture *texture, size_t size)
    : StorageBuf(size, "Texture_as_SSBO")
{
  usage_ = GPU_USAGE_DYNAMIC;
  storage_source_ = MTL_STORAGE_BUF_TYPE_TEXTURE;
  texture_ = texture;
  BLI_assert(texture_ != nullptr);
}

MTLStorageBuf::~MTLStorageBuf()
{
  if (storage_source_ == MTL_STORAGE_BUF_TYPE_DEFAULT) {
    if (metal_buffer_ != nullptr) {
      metal_buffer_->free();
      metal_buffer_ = nullptr;
    }
    has_data_ = false;
  }

  if (gpu_write_fence_ != nil) {
    [gpu_write_fence_ release];
    gpu_write_fence_ = nil;
  }

  if (flush_cmd_buf_ != nil) {
    [flush_cmd_buf_ release];
    flush_cmd_buf_ = nil;
  }

  /* Ensure SSBO is not bound to active CTX.
   * SSBO bindings are reset upon Context-switch so we do not need
   * to check deactivated context's. */
  MTLContext *ctx = MTLContext::get();
  if (ctx) {
    for (MTLStorageBufferBinding &slot : ctx->pipeline_state.ssbo_bindings) {
      if (slot.bound && slot.ssbo == this) {
        slot.bound = false;
        slot.ssbo = nullptr;
      }
    }
  }
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Data upload / update
 * \{ */

void MTLStorageBuf::init()
{
  /* We only need to initialize the storage buffer for default buffer types. */
  if (storage_source_ != MTL_STORAGE_BUF_TYPE_DEFAULT) {
    return;
  }

  /* Invalidate any prior async flush handle since buffer contents are being replaced. */
  if (flush_cmd_buf_ != nil) {
    [flush_cmd_buf_ release];
    flush_cmd_buf_ = nil;
  }
  BLI_assert(this);
  BLI_assert(size_in_bytes_ > 0);

  /* Allocate MTL buffer */
  MTLContext *ctx = MTLContext::get();
  BLI_assert(ctx);
  BLI_assert(ctx->device);
  UNUSED_VARS_NDEBUG(ctx);

  metal_buffer_ = MTLContext::get_global_memory_manager()->allocate(
      size_in_bytes_, (usage_ == GPU_USAGE_DEVICE_ONLY) ? false : true);

#ifndef NDEBUG
  static std::atomic<int> global_counter = 0;
  int index = global_counter.fetch_add(1);
  metal_buffer_->set_label([NSString stringWithFormat:@"SSBO %i %s", index, name_]);
#endif
  BLI_assert(metal_buffer_ != nullptr);
  BLI_assert(metal_buffer_->get_metal_buffer() != nil);

  has_data_ = false;
}

void MTLStorageBuf::update(const void *data)
{
  /* We only need to initialize the storage buffer for default buffer types. */
  if (storage_source_ != MTL_STORAGE_BUF_TYPE_DEFAULT) {
    return;
  }

  /* Invalidate any prior async flush handle since buffer contents are being replaced. */
  if (flush_cmd_buf_ != nil) {
    [flush_cmd_buf_ release];
    flush_cmd_buf_ = nil;
  }

  /* For device-only Storage buffers, update private resource via staging buffer in command
   * stream. */
  bool device_only = (usage_ == GPU_USAGE_DEVICE_ONLY);
  bool do_upload_data = (data != nullptr);

  /* If host-visible, upload data to new buffer, as previous data may still be in-use by executing
   * GPU commands. */
  if (!device_only && do_upload_data) {
    if (metal_buffer_ != nullptr) {
      metal_buffer_->free();
      metal_buffer_ = nullptr;
    }
  }

  /* Ensure buffer has been allocated. */
  if (metal_buffer_ == nullptr) {
    init();
  }

  BLI_assert(do_upload_data);
  if (do_upload_data) {
    const size_t upload_size = (usage_size_in_bytes_ > 0 && usage_size_in_bytes_ <= size_in_bytes_) ?
                                   usage_size_in_bytes_ :
                                   size_in_bytes_;
    if (device_only) {

      /* Fetch active context. */
      MTLContext *ctx = MTLContext::get();
      BLI_assert(ctx);

      /* Ensure destination buffer. */
      id<MTLBuffer> dst_buf = this->metal_buffer_->get_metal_buffer();
      BLI_assert(dst_buf != nil);

      /* Route small staging uploads through the lock-free per-frame scratch ring buffer (matching
       * MTLVertBuf::update_sub) to avoid MTLBufferPool mutex + SafeFreeList churn. */
      constexpr size_t kScratchStagingLimit = 256 * 1024;
      if (upload_size <= kScratchStagingLimit) {
        id<MTLBlitCommandEncoder> blit_encoder =
            ctx->main_command_buffer.ensure_begin_blit_encoder();
        MTLTemporaryBuffer scratch =
            ctx->get_scratch_buffer_manager().scratch_buffer_allocate_range_aligned(upload_size,
                                                                                    256);
        memcpy(scratch.data, data, upload_size);
        if ([scratch.metal_buffer storageMode] == MTLStorageModeManaged) {
          [scratch.metal_buffer didModifyRange:NSMakeRange(scratch.buffer_offset, upload_size)];
        }
        [blit_encoder copyFromBuffer:scratch.metal_buffer
                        sourceOffset:scratch.buffer_offset
                            toBuffer:dst_buf
                   destinationOffset:0
                                size:upload_size];
      }
      else {
        /* Prepare staging buffer from global pool for larger uploads. */
        gpu::MTLBuffer *staging_buf = MTLContext::get_global_memory_manager()->allocate(
            upload_size, true);
        memcpy(staging_buf->get_host_ptr(), data, upload_size);
        staging_buf->flush_range(0, upload_size);
        id<MTLBuffer> staging_buf_mtl = staging_buf->get_metal_buffer();
        BLI_assert(staging_buf_mtl != nil);

        id<MTLBlitCommandEncoder> blit_encoder =
            ctx->main_command_buffer.ensure_begin_blit_encoder();
        [blit_encoder copyFromBuffer:staging_buf_mtl
                        sourceOffset:0
                            toBuffer:dst_buf
                   destinationOffset:0
                                size:upload_size];
        staging_buf->free();
      }
    }
    else {
      /* Upload data. */
      BLI_assert(data != nullptr);
      BLI_assert(!(metal_buffer_->get_resource_options() & MTLResourceStorageModePrivate));
      BLI_assert(upload_size <= metal_buffer_->get_size());
      BLI_assert(upload_size <= [metal_buffer_->get_metal_buffer() length]);
      memcpy(metal_buffer_->get_host_ptr(), data, upload_size);
      metal_buffer_->flush_range(0, upload_size);
    }
    has_data_ = true;
  }
}

void MTLStorageBuf::update_sub(size_t offset, size_t size, const void *data)
{
  if (storage_source_ != MTL_STORAGE_BUF_TYPE_DEFAULT || size == 0 || data == nullptr) {
    return;
  }

  BLI_assert(offset + size <= size_in_bytes_);
  if (offset + size > size_in_bytes_) {
    return;
  }

  if (flush_cmd_buf_ != nil) {
    [flush_cmd_buf_ release];
    flush_cmd_buf_ = nil;
  }

  if (metal_buffer_ == nullptr) {
    init();
  }

  /* Flush any deferred initial upload before applying a partial sub-update so a subsequent bind()
   * cannot overwrite the patched range. */
  if (data_ != nullptr) {
    this->update(data_);
    MEM_SAFE_DELETE_VOID(data_);
  }

  /* Copy via a small transient staging buffer inside the active command stream so in-flight GPU
   * reads of this SSBO are never raced by host writes, while uploading only `size` bytes. */
  MTLContext *ctx = MTLContext::get();
  BLI_assert(ctx);

  id<MTLBuffer> dst_buf = this->metal_buffer_->get_metal_buffer();
  BLI_assert(dst_buf != nil);

  constexpr size_t kScratchStagingLimit = 256 * 1024;
  if (size <= kScratchStagingLimit) {
    id<MTLBlitCommandEncoder> blit_encoder = ctx->main_command_buffer.ensure_begin_blit_encoder();
    MTLTemporaryBuffer scratch =
        ctx->get_scratch_buffer_manager().scratch_buffer_allocate_range_aligned(size, 256);
    memcpy(scratch.data, data, size);
    if ([scratch.metal_buffer storageMode] == MTLStorageModeManaged) {
      [scratch.metal_buffer didModifyRange:NSMakeRange(scratch.buffer_offset, size)];
    }
    [blit_encoder copyFromBuffer:scratch.metal_buffer
                    sourceOffset:scratch.buffer_offset
                        toBuffer:dst_buf
               destinationOffset:offset
                            size:size];
  }
  else {
    gpu::MTLBuffer *staging_buf = MTLContext::get_global_memory_manager()->allocate(size, true);
    memcpy(staging_buf->get_host_ptr(), data, size);
    staging_buf->flush_range(0, size);
    id<MTLBuffer> staging_buf_mtl = staging_buf->get_metal_buffer();
    BLI_assert(staging_buf_mtl != nil);

    id<MTLBlitCommandEncoder> blit_encoder = ctx->main_command_buffer.ensure_begin_blit_encoder();
    [blit_encoder copyFromBuffer:staging_buf_mtl
                    sourceOffset:0
                        toBuffer:dst_buf
               destinationOffset:offset
                            size:size];
    staging_buf->free();
  }
  has_data_ = true;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Usage
 * \{ */

void MTLStorageBuf::bind(int slot)
{
  if (slot >= MTL_MAX_SSBO) {
    CLOG_ERROR(&LOG,
               "Error: Trying to bind \"%s\" ssbo to slot %d which is above the reported limit of "
               "%d.",
               name_,
               slot,
               MTL_MAX_SSBO);
    BLI_assert(false);
    return;
  }

  if (metal_buffer_ == nullptr) {
    this->init();
  }

  if (data_ != nullptr) {
    this->update(data_);
    MEM_SAFE_DELETE_VOID(data_);
  }

  /* Bind current UBO to active context. */
  MTLContext *ctx = MTLContext::get();
  BLI_assert(ctx);

  MTLStorageBufferBinding &ctx_ssbo_bind_slot = ctx->pipeline_state.ssbo_bindings[slot];
  ctx_ssbo_bind_slot.ssbo = this;
  ctx_ssbo_bind_slot.bound = true;

  bind_slot_ = slot;
  bound_ctx_ = ctx;
}

void MTLStorageBuf::unbind()
{
  /* Unbind in debug mode to validate missing binds.
   * Otherwise, only perform a full unbind upon destruction
   * to ensure no lingering references. */
#ifndef NDEBUG
  if (true)
#else
  if (G.debug & G_DEBUG_GPU)
#endif
  {
    if (bound_ctx_ != nullptr && bind_slot_ > -1) {
      MTLStorageBufferBinding &ctx_ssbo_bind_slot =
          bound_ctx_->pipeline_state.ssbo_bindings[bind_slot_];
      if (ctx_ssbo_bind_slot.bound && ctx_ssbo_bind_slot.ssbo == this) {
        ctx_ssbo_bind_slot.bound = false;
        ctx_ssbo_bind_slot.ssbo = nullptr;
      }
    }
  }

  /* Reset bind index. */
  bind_slot_ = -1;
  bound_ctx_ = nullptr;
}

void MTLStorageBuf::clear(uint32_t clear_value)
{
  /* Invalidate any prior async flush handle since buffer contents are being modified. */
  if (flush_cmd_buf_ != nil) {
    [flush_cmd_buf_ release];
    flush_cmd_buf_ = nil;
  }

  /* Fetch active context. */
  MTLContext *ctx = MTLContext::get();
  BLI_assert_msg(ctx, "Clears should always be performed while a valid context exists.");

  if (metal_buffer_ == nullptr) {
    this->init();
  }

  if (ctx) {
    /* If all 4 bytes within clear value are equal, use the builtin fast-path for clearing. */
    uint clear_byte = clear_value & 0xFF;
    bool clear_value_bytes_equal = (clear_byte == ((clear_value >> 8) & 0xFF)) &&
                                   (clear_byte == ((clear_value >> 16) & 0xFF)) &&
                                   (clear_byte == ((clear_value >> 24) & 0xFF));
    if (clear_value_bytes_equal) {
      id<MTLBlitCommandEncoder> blit_encoder =
          ctx->main_command_buffer.ensure_begin_blit_encoder();
      [blit_encoder fillBuffer:metal_buffer_->get_metal_buffer()
                         range:NSMakeRange(0, size_in_bytes_)
                         value:clear_byte];
    }
    else {
      /* We need a special compute routine to update 32 bit values efficiently. */
      id<MTLComputePipelineState> pso = ctx->get_compute_utils().get_buffer_clear_pso();
      id<MTLComputeCommandEncoder> compute_encoder =
          ctx->main_command_buffer.ensure_begin_compute_encoder();

      MTLComputeState &cs = ctx->main_command_buffer.get_compute_state();
      cs.bind_pso(pso);
      cs.bind_compute_bytes(&clear_value, sizeof(uint32_t), 0);
      cs.bind_compute_buffer(metal_buffer_->get_metal_buffer(), 0, 1);
      [compute_encoder dispatchThreads:MTLSizeMake(size_in_bytes_ / sizeof(uint32_t), 1, 1)
                 threadsPerThreadgroup:MTLSizeMake(128, 1, 1)];
    }
  }
}

void MTLStorageBuf::copy_sub(VertBuf *src_, uint dst_offset, uint src_offset, uint copy_size)
{
  MTLVertBuf *src = static_cast<MTLVertBuf *>(src_);
  MTLStorageBuf *dst = this;

  if (dst->metal_buffer_ == nullptr) {
    dst->init();
  }
  if (copy_size == 0) {
    return;
  }
  /* Invalidate any prior async flush handle since buffer contents are being modified. */
  if (dst->flush_cmd_buf_ != nil) {
    [dst->flush_cmd_buf_ release];
    dst->flush_cmd_buf_ = nil;
  }
  if (src->vbo_ == nullptr) {
    src->bind();
  }

  /* Fetch active context. */
  MTLContext *ctx = MTLContext::get();
  BLI_assert(ctx);

  /* Fetch Metal buffers. */
  id<MTLBuffer> src_buf = src->vbo_->get_metal_buffer();
  id<MTLBuffer> dst_buf = dst->metal_buffer_->get_metal_buffer();
  BLI_assert(src_buf != nil);
  BLI_assert(dst_buf != nil);

  id<MTLBlitCommandEncoder> blit_encoder = ctx->main_command_buffer.ensure_begin_blit_encoder();
  [blit_encoder copyFromBuffer:src_buf
                  sourceOffset:src_offset
                      toBuffer:dst_buf
             destinationOffset:dst_offset
                          size:copy_size];
}

void MTLStorageBuf::async_flush_to_host()
{
  bool device_only = (usage_ == GPU_USAGE_DEVICE_ONLY);
  BLI_assert_msg(!device_only,
                 "Storage buffers with usage GPU_USAGE_DEVICE_ONLY cannot have their data "
                 "synchronized to the host.");
  if (device_only) {
    return;
  }

  MTLContext *ctx = MTLContext::get();
  BLI_assert(ctx);

  if (metal_buffer_ == nullptr) {
    this->init();
  }

  /* Unified memory: GPU writes are host-visible after command-buffer completion, so the
   * sync blit and signal event are unnecessary. Track the active (or last submitted) command
   * buffer so pipelined read() can wait on that specific command buffer with zero stall once
   * completed, avoiding both GPU_finish() stalls and AGXMetalG17X encodeSignalEvent crashes. */
  id<MTLBuffer> storage_buf_mtl = this->metal_buffer_->get_metal_buffer();
  if (storage_buf_mtl.storageMode != MTLStorageModeManaged) {
    id<MTLCommandBuffer> cmd_buf = ctx->main_command_buffer.get_active_command_buffer();
    if (cmd_buf == nil) {
      cmd_buf = ctx->main_command_buffer.get_last_submitted_command_buffer();
    }
    if (flush_cmd_buf_ != nil) {
      [flush_cmd_buf_ release];
      flush_cmd_buf_ = nil;
    }
    if (cmd_buf != nil) {
      flush_cmd_buf_ = [cmd_buf retain];
    }
    return;
  }

  if (gpu_write_fence_ == nil) {
    gpu_write_fence_ = [ctx->device newSharedEvent];
  }

  id<MTLBlitCommandEncoder> blit_encoder = ctx->main_command_buffer.ensure_begin_blit_encoder();
  [blit_encoder synchronizeResource:storage_buf_mtl];

  ctx->main_command_buffer.encode_signal_event(gpu_write_fence_, ++host_read_signal_value_);
  ctx->flush();
}

void MTLStorageBuf::read(void *data)
{
  if (data == nullptr) {
    return;
  }

  if (metal_buffer_ == nullptr) {
    this->init();
  }

  /* Device-only storage buffers cannot be read directly and require staging.
   * This path should only be used for unit testing. */
  bool device_only = (usage_ == GPU_USAGE_DEVICE_ONLY);
  if (device_only) {
    /** Read storage buffer contents via staging buffer. */
    /* Fetch active context. */
    MTLContext *ctx = MTLContext::get();
    BLI_assert(ctx);

    /* Prepare staging buffer. */
    gpu::MTLBuffer *staging_buf = MTLContext::get_global_memory_manager()->allocate(size_in_bytes_,
                                                                                    true);
    id<MTLBuffer> staging_buf_mtl = staging_buf->get_metal_buffer();
    BLI_assert(staging_buf_mtl != nil);

    /* Ensure destination buffer. */
    id<MTLBuffer> storage_buf_mtl = this->metal_buffer_->get_metal_buffer();
    BLI_assert(storage_buf_mtl != nil);

    id<MTLBlitCommandEncoder> blit_encoder = ctx->main_command_buffer.ensure_begin_blit_encoder();
    [blit_encoder copyFromBuffer:storage_buf_mtl
                    sourceOffset:0
                        toBuffer:staging_buf_mtl
               destinationOffset:0
                            size:size_in_bytes_];
    if (staging_buf_mtl.storageMode == MTLStorageModeManaged) {
      [blit_encoder synchronizeResource:staging_buf_mtl];
    }

    /* Device-only reads will always stall the GPU pipe. */
    GPU_finish();
    MTL_LOG_WARNING(
        "Device-only storage buffer being read. This will stall the GPU pipeline. Ensure this "
        "path is only used in testing.");

    /* Read contents back to data. */
    memcpy(data, staging_buf->get_host_ptr(), size_in_bytes_);
    staging_buf->free();
  }
  else {
    /** Direct storage buffer read. */
    /* If we have a synchronization event from a prior memory sync, ensure memory is fully synced.
     * Otherwise, assume read is synchronous and stall until in-flight work is complete. */
    if (gpu_write_fence_ != nil) {
      /* Ensure the GPU updates are visible to the host before reading. */
      while (gpu_write_fence_.signaledValue < host_read_signal_value_) {
        BLI_time_sleep_ms(1);
      }
    }
    else if (flush_cmd_buf_ != nil) {
      if (flush_cmd_buf_.status < MTLCommandBufferStatusCommitted) {
        MTLContext *ctx = MTLContext::get();
        if (ctx) {
          ctx->flush();
        }
      }
      if (flush_cmd_buf_.status >= MTLCommandBufferStatusCommitted) {
        [flush_cmd_buf_ waitUntilCompleted];
        if (flush_cmd_buf_.status == MTLCommandBufferStatusError) {
          CLOG_ERROR(&LOG,
                     "MTLStorageBuf::read(%s): flushed command buffer completed with error.",
                     name_);
        }
      }
      else {
        GPU_finish();
      }
      [flush_cmd_buf_ release];
      flush_cmd_buf_ = nil;
    }
    else {
      /* In the case of unified memory. Wait for all pending operation. */
      GPU_finish();
    }

    /* Managed buffers need to be explicitly flushed back to host. */
    if (metal_buffer_->get_resource_options() & MTLResourceStorageModeManaged) {
      /* Fetch active context. */
      MTLContext *ctx = MTLContext::get();
      BLI_assert(ctx);

      /* Ensure GPU updates are flushed back to CPU. */
      id<MTLBlitCommandEncoder> blit_encoder =
          ctx->main_command_buffer.ensure_begin_blit_encoder();
      [blit_encoder synchronizeResource:metal_buffer_->get_metal_buffer()];

      /* Wait for the blit to finish. */
      GPU_finish();
    }

    /* Read data. NOTE: Unless explicitly synchronized with GPU work, results may not be ready. */
    memcpy(data, metal_buffer_->get_host_ptr(), size_in_bytes_);
  }
}

id<MTLBuffer> MTLStorageBuf::get_metal_buffer()
{

  gpu::MTLBuffer *source_buffer = nullptr;
  switch (storage_source_) {
    /* Default SSBO buffer comes from own allocation. */
    case MTL_STORAGE_BUF_TYPE_DEFAULT: {
      /* NOTE: We should always ensure that the data is primed prior to requiring fetching of the
       * buffer. If get_metal_buffer is called during a resource bind phase, invoking a blit
       * command encoder to upload data would override the active encoder state being prepared.
       * Resource generation and data upload should happen earlier as a resource is bound. */
      BLI_assert_msg(metal_buffer_ != nullptr,
                     "Storage Buffer backing resource does not yet exist. Ensure the resource is "
                     "bound with data before the calling code requires its underlying MTLBuffer.");
      BLI_assert_msg(
          data_ == nullptr,
          "Storage Buffer backing resource data has not yet been uploaded. Ensure the resource is "
          "bound with data before the calling code requires its underlying MTLBuffer.");
      source_buffer = metal_buffer_;
    } break;
    /* SSBO buffer comes from Uniform Buffer. */
    case MTL_STORAGE_BUF_TYPE_UNIFORMBUF: {
      source_buffer = uniform_buffer_->metal_buffer_;
    } break;
    /* SSBO buffer comes from Vertex Buffer. */
    case MTL_STORAGE_BUF_TYPE_VERTBUF: {
      source_buffer = vertex_buffer_->vbo_;
    } break;
    /* SSBO buffer comes from Index Buffer. */
    case MTL_STORAGE_BUF_TYPE_INDEXBUF: {
      source_buffer = index_buffer_->ibo_;
    } break;
    /* SSBO buffer comes from Texture. */
    case MTL_STORAGE_BUF_TYPE_TEXTURE: {
      BLI_assert(texture_);
      /* Fetch metal texture to ensure it has been initialized. */
      id<MTLTexture> tex = texture_->get_metal_handle_base();
      BLI_assert(tex != nil);
      UNUSED_VARS_NDEBUG(tex);
      source_buffer = texture_->backing_buffer_;
    }
  }

  /* Return Metal allocation handle and flag as used. */
  BLI_assert(source_buffer != nullptr);
  source_buffer->debug_ensure_used();
  return source_buffer->get_metal_buffer();
}

size_t MTLStorageBuf::get_size()
{
  BLI_assert(this);
  return size_in_bytes_;
}

/** \} */

}  // namespace blender::gpu
