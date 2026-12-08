/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup overlay
 *
 * Angelo: the UV editor's inspection overlay (doc/angelo/uv_inspect.rst). Faces whose UVs overlap, sit closer to
 * another island than the padding, are mirrored or leave their tile are filled in the UV editor, one colour per
 * problem (overlap red, too close cyan, flipped violet hatched, out of bounds yellow hatched; the first that
 * applies, in that order). The analysis is #ed::uv_inspect::for_space, recomputed only when the edited meshes'
 * UVs change and off the drawing thread; this pass only uploads its triangles when a new result arrives. The
 * problem toggles are a push constant, so switching one makes nothing new.
 */

#pragma once

#include "BKE_global.hh"

#include "DNA_space_types.h"

#include "DEG_depsgraph_query.hh"

#include "GPU_batch.hh"

#include "ED_uv_inspect.hh"

#include "DRW_render.hh"

#include "overlay_base.hh"

namespace blender::draw::overlay {

class UVInspect : Overlay {
 private:
  PassSimple ps_ = {"UV Inspect"};
  /* Evaluated edit objects, one per original mesh (objects sharing a mesh would read it twice). */
  Vector<Object *> objects_;
  Vector<const ID *> object_meshes_;
  gpu::Batch *batch_ = nullptr;
  uint64_t batch_generation_ = 0;
  bool has_draw_ = false;

 public:
  ~UVInspect()
  {
    GPU_BATCH_DISCARD_SAFE(batch_);
  }

  void begin_sync(Resources &res, const State &state) final
  {
    objects_.clear();
    object_meshes_.clear();
    has_draw_ = false;
    enabled_ = false;
    if (!state.is_space_image() || state.hide_overlays || res.is_selection()) {
      return;
    }
    const SpaceImage *sima = reinterpret_cast<const SpaceImage *>(state.space_data);
    /* Outside Edit Mode too: with no edit mesh the editor still asks, so its counts become current (all zero)
     * instead of keeping another layout's or document's. */
    enabled_ = sima->mode == SI_MODE_UV && (sima->uv_inspect.flag & SI_UV_INSPECT_SHOW);
  }

  void edit_object_sync(Manager & /*manager*/,
                        const ObjectRef &ob_ref,
                        Resources & /*res*/,
                        const State & /*state*/) final
  {
    Object *ob = ob_ref.object;
    if (!enabled_ || ob->type != OB_MESH || !DRW_object_is_in_edit_mode(ob)) {
      return;
    }
    const ID *mesh_orig = static_cast<const ID *>(DEG_get_original(ob)->data);
    if (object_meshes_.contains(mesh_orig)) {
      return;
    }
    object_meshes_.append(mesh_orig);
    objects_.append(ob);
  }

  void end_sync(Resources &res, const State &state) final
  {
    if (!enabled_) {
      return;
    }
    const SpaceImage *sima = reinterpret_cast<const SpaceImage *>(state.space_data);
    /* A draw with no next redraw (offscreen) analyses in place. */
    const bool wait = DRW_context_get()->mode != DRWContext::VIEWPORT;
    bool pending = false, current = false;
    /* A pending result is published by the cache's own timer, which redraws the image editors when it is in. */
    const ed::uv_inspect::Result *result = ed::uv_inspect::for_space(
        *sima, *state.scene, *state.depsgraph, objects_, wait, pending, current);
    UNUSED_VARS(pending);
    /* An outdated result is shown while the next one is made, but not while UVs are dragged: it would lag. */
    has_draw_ = result && (current || !G.moving) && !result->draw_flags.is_empty();
    if (!has_draw_) {
      return;
    }
    if (batch_ == nullptr || batch_generation_ != result->generation) {
      upload(*result);
    }
    ps_.init();
    ps_.state_set(DRW_STATE_WRITE_COLOR | DRW_STATE_DEPTH_ALWAYS | DRW_STATE_BLEND_ALPHA);
    ps_.shader_set(res.shaders->uv_inspect.get());
    ps_.push_constant("show_mask", int((sima->uv_inspect.flag >> 1) & 0xF));
    ps_.push_constant("opacity", sima->uv_inspect.opacity);
    ps_.draw(batch_);
  }

  void draw(Framebuffer &framebuffer, Manager &manager, View &view) final
  {
    if (!enabled_ || !has_draw_) {
      return;
    }
    GPU_debug_group_begin("UV Inspect");
    GPU_framebuffer_bind(framebuffer);
    manager.submit(ps_, view);
    GPU_debug_group_end();
  }

 private:
  void upload(const ed::uv_inspect::Result &result)
  {
    GPU_BATCH_DISCARD_SAFE(batch_);
    static const GPUVertFormat format = []() {
      GPUVertFormat format{};
      GPU_vertformat_attr_add(&format, "au", gpu::VertAttrType::SFLOAT_32_32);
      GPU_vertformat_attr_add(&format, "flag", gpu::VertAttrType::UINT_32);
      return format;
    }();
    struct Vert {
      float2 uv;
      uint32_t flag;
    };
    gpu::VertBuf *vbo = GPU_vertbuf_create_with_format(format);
    GPU_vertbuf_data_alloc(*vbo, result.draw_tris.size());
    MutableSpan<Vert> verts = vbo->data<Vert>();
    for (const int i : result.draw_tris.index_range()) {
      verts[i] = {result.draw_tris[i], uint32_t(result.draw_flags[i / 3])};
    }
    batch_ = GPU_batch_create_ex(GPU_PRIM_TRIS, vbo, nullptr, GPU_BATCH_OWNS_VBO);
    batch_generation_ = result.generation;
  }
};

}  // namespace blender::draw::overlay
