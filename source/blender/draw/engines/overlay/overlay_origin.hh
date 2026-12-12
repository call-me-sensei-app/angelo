/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup overlay
 */

#pragma once

#include "BKE_layer.hh"

#include "overlay_base.hh"

namespace blender::draw::overlay {

/**
 * Display object origins as dots.
 * The option can be found under (Viewport Overlays > Objects > Origins).
 */
class Origins : Overlay {
 private:
  StorageVectorBuffer<VertexData> point_buf_;
  select::SelectBuf select_buf_;
  Map<const Object *, int64_t> origin_index_map_;

  PassSimple ps_ = {"Origins"};

 public:
  Origins(SelectionType selection_type) : select_buf_(selection_type) {}

  void begin_sync(Resources & /*res*/, const State &state) final
  {
    const bool is_paint_mode = (state.object_mode & (OB_MODE_ALL_PAINT)) != 0;
    enabled_ = state.is_space_v3d() && !is_paint_mode && state.show_object_origins();
    point_buf_.clear();
    if (origin_index_map_.capacity() > 64 &&
        origin_index_map_.size() * 4 < origin_index_map_.capacity())
    {
      origin_index_map_.clear();
    }
    else {
      origin_index_map_.clear_and_keep_capacity();
    }
  }

  void object_sync(Manager & /*manager*/,
                   const ObjectRef &ob_ref,
                   Resources &res,
                   const State &state) final
  {
    if (!enabled_) {
      return;
    }

    /* Don't show object extras in set's. */
    if (is_from_dupli_or_set(ob_ref)) {
      return;
    }

    const Object *ob = ob_ref.object;
    const bool is_library = ID_REAL_USERS(&ob->id) > 1 || ID_IS_LINKED(ob);
    const float4 location = float4(ob->object_to_world().location(), 0.0f);

    if (ob == state.object_active) {
      origin_index_map_.add_overwrite(ob, int64_t(point_buf_.size()));
      select_buf_.select_append(res.select_id(ob_ref));
      point_buf_.append(VertexData{location, res.theme.colors.active_object});
    }
    else if (ob->base_flag & BASE_SELECTED) {
      origin_index_map_.add_overwrite(ob, int64_t(point_buf_.size()));
      select_buf_.select_append(res.select_id(ob_ref));
      point_buf_.append(VertexData{location,
                                   is_library ? res.theme.colors.library_select :
                                                res.theme.colors.object_select});
    }
    else if (state.v3d_flag & V3D_DRAW_CENTERS) {
      origin_index_map_.add_overwrite(ob, int64_t(point_buf_.size()));
      select_buf_.select_append(res.select_id(ob_ref));
      point_buf_.append(
          VertexData{location, is_library ? res.theme.colors.library : res.theme.colors.deselect});
    }
  }

  bool can_delta_sync_transforms(Span<Object *> moved_objects, const State &state) const
  {
    if (!enabled_) {
      return true;
    }
    for (const Object *ob : moved_objects) {
      const bool should_have = (ob == state.object_active) ||
                               ((ob->base_flag & BASE_SELECTED) != 0) ||
                               ((state.v3d_flag & V3D_DRAW_CENTERS) != 0);
      const int64_t *idx_ptr = origin_index_map_.lookup_ptr(ob);
      if (should_have != (idx_ptr != nullptr)) {
        return false;
      }
    }
    return true;
  }

  void delta_sync_transforms(Span<Object *> moved_objects)
  {
    if (!enabled_) {
      return;
    }
    bool any_updated = false;
    for (const Object *ob : moved_objects) {
      if (const int64_t *idx_ptr = origin_index_map_.lookup_ptr(ob)) {
        if (!any_updated) {
          DRW_submission_start();
          any_updated = true;
        }
        const int64_t idx = *idx_ptr;
        point_buf_[idx].pos_ = float4(ob->object_to_world().location(), 0.0f);
        point_buf_.push_update_sub(size_t(idx), 1);
      }
    }
    if (any_updated) {
      GPU_memory_barrier(GPU_BARRIER_SHADER_STORAGE);
      DRW_submission_end();
    }
  }

  void end_sync(Resources &res, const State &state) final
  {
    if (!enabled_) {
      return;
    }
    ps_.init();
    ps_.state_set(DRW_STATE_WRITE_COLOR | DRW_STATE_BLEND_ALPHA, state.clipping_plane_count);
    res.select_bind(ps_);
    ps_.shader_set(res.shaders->extra_point.get());
    ps_.bind_ubo(OVERLAY_GLOBALS_SLOT, &res.globals_buf);
    ps_.bind_ubo(DRW_CLIPPING_UBO_SLOT, &res.clip_planes_buf);
    select_buf_.select_bind(ps_);
    point_buf_.push_update();
    ps_.bind_ssbo("data_buf", &point_buf_);
    ps_.draw_procedural(GPU_PRIM_POINTS, 1, point_buf_.size());
  }

  void draw_color_only(Framebuffer &framebuffer, Manager &manager, View &view) final
  {
    if (!enabled_) {
      return;
    }

    GPU_framebuffer_bind(framebuffer);
    manager.submit(ps_, view);
  }
};
}  // namespace blender::draw::overlay
