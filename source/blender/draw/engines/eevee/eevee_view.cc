/* SPDX-FileCopyrightText: 2021 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup eevee
 *
 * A view is either:
 * - The entire main view.
 * - A fragment of the main view (for panoramic projections).
 * - A shadow map view.
 * - A light-probe view (either planar, cube-map, irradiance grid).
 *
 * A pass is a container for scene data. It is view agnostic but has specific logic depending on
 * its type. Passes are shared between views.
 */

#include <cstdlib>

#include "DRW_render.hh"

#include "draw_common.hh"

#include "GPU_debug.hh"

#include "eevee_instance.hh"

#include "eevee_view.hh"

namespace blender::eevee {

/* -------------------------------------------------------------------- */
/** \name ShadingView
 * \{ */

void ShadingView::init()
{
  gbuf_reuse_stride_ = 2;
  gbuf_reuse_base_warmup_ = 18;
  gbuf_warmup_override_ = false;
  if (const char *env = std::getenv("ANGELO_EEVEE_GBUF_STRIDE")) {
    gbuf_reuse_stride_ = clamp_i(std::atoi(env), 1, 8);
  }
  if (const char *env = std::getenv("ANGELO_EEVEE_GBUF_WARMUP")) {
    gbuf_reuse_base_warmup_ = clamp_i(std::atoi(env), 0, 64);
    gbuf_warmup_override_ = true;
  }
  if (const char *env = std::getenv("ANGELO_EEVEE_GBUF_REUSE")) {
    if (std::atoi(env) == 0) {
      gbuf_reuse_stride_ = 1;
    }
  }
  allow_adaptive_gbuf_skip_ = true;
  if (const char *env = std::getenv("ANGELO_EEVEE_ADAPTIVE_GBUF")) {
    allow_adaptive_gbuf_skip_ = (std::atoi(env) != 0);
  }
  gbuf_reuse_warmup_ = gbuf_reuse_base_warmup_;
  use_gbuf_reuse_ = false;
  use_adaptive_gbuf_skip_ = false;
  release_cached_gbuffer();
}

void ShadingView::release_cached_gbuffer()
{
  if (gbuf_held_) {
    inst_.gbuffer.release();
    gbuf_held_ = false;
  }
  if (rbufs_held_) {
    inst_.render_buffers.release();
    rbufs_held_ = false;
  }
  cached_emission_tx_.free();
  gbuf_sample_counter_ = 0;
  cached_gbuf_extent_ = int2(0);
}

void ShadingView::sync()
{
  release_cached_gbuffer();
  use_gbuf_reuse_ = false;
  use_adaptive_gbuf_skip_ = false;

  extent_ = inst_.film.render_extent_get();
  const CameraData &cam = inst_.camera.data_get();

  if (inst_.camera.is_panoramic()) {
    is_enabled_ = (cam.panoramic_view_mask & (1u << uint(face_id_))) != 0u;
  }
  else {
    /* Only enable -Z view. */
    is_enabled_ = (face_id_ == PANORAMIC_FACE_NEG_Z);
  }

  if (!is_enabled_) {
    return;
  }

  /* Create views. */
  float4x4 viewmat, winmat;
  if (inst_.camera.is_panoramic()) {
    /* panoramic_view_overscan has included the 5% overscan (see Camera::sync). */
    float side = cam.clip_near * cam.panoramic_view_overscan;
    if (face_id_ == PANORAMIC_FACE_NEG_Z) {
      side *= cam.panoramic_front_face_extent;
    }
    float near = cam.clip_near;
    float far = cam.clip_far;
    winmat = math::projection::perspective(-side, side, -side, side, near, far);
    viewmat = face_matrix_ * cam.viewmat;
  }
  else {
    viewmat = cam.viewmat;
    winmat = cam.winmat;
  }

  main_view_.sync(viewmat, winmat);

  inst_.uniform_data.pipeline.is_main_view_inverted = main_view_.is_inverted();
}

void ShadingView::end_sync()
{
  release_cached_gbuffer();
  gbuf_reuse_warmup_ = gbuf_reuse_base_warmup_;

  const RenderBuffers &rbufs = inst_.render_buffers;
  const bool needs_renderpass_clear =
      (rbufs.data.color_len + rbufs.data.aovs.color_len) > 0 ||
      (rbufs.data.value_len + rbufs.data.aovs.value_len) > 0 ||
      (inst_.film.enabled_passes_get() &
       (EEVEE_RENDER_PASS_CRYPTOMATTE_OBJECT | EEVEE_RENDER_PASS_CRYPTOMATTE_ASSET |
        EEVEE_RENDER_PASS_CRYPTOMATTE_MATERIAL)) != 0;

  const bool single_layer_static_f12 =
      is_enabled_ && (face_id_ == PANORAMIC_FACE_NEG_Z) && inst_.is_image_render &&
      !inst_.is_viewport() && !inst_.is_baking() && !inst_.camera.is_panoramic() &&
      (inst_.scene->r.mode & R_MBLUR) == 0 && !inst_.motion_blur.enabled() &&
      !inst_.motion_blur.postfx_enabled() && !inst_.depth_of_field.enabled() &&
      !inst_.planar_probes.enabled() && !inst_.pipelines.has_raycast && !needs_renderpass_clear &&
      inst_.film.scaling_factor_get() == 1 && inst_.debug_mode == eDebugMode::DEBUG_NONE &&
      inst_.pipelines.deferred.can_reuse_opaque_gbuffer() && inst_.pipelines.forward.is_empty();

  use_gbuf_reuse_ = single_layer_static_f12 && gbuf_reuse_stride_ > 1 &&
                    gbuf_reuse_stride_ <= int(inst_.sampling.sample_count()) / 4;

  /* Spatial ray denoising reaches 7 tracing pixels; only 1:1 and 1:2 fit safely inside the
   * adaptive GBuffer protection halo without risking missing closures at convergence borders. */
  const bool rt_scale_supported = inst_.raytracing.max_resolution_scale_get() <= 2;

  use_adaptive_gbuf_skip_ =
      single_layer_static_f12 && allow_adaptive_gbuf_skip_ && inst_.film.adaptive_enabled() &&
      rt_scale_supported && !(inst_.pipelines.deferred.closure_bits_get() & CLOSURE_SSS) &&
      GPU_stencil_export_support() &&
      !GPU_type_matches(
          GPU_DEVICE_ATI | GPU_DEVICE_INTEL | GPU_DEVICE_INTEL_UHD, GPU_OS_MAC, GPU_DRIVER_ANY);
}

void ShadingView::render()
{
  if (!is_enabled_) {
    return;
  }

  if ((gbuf_held_ || rbufs_held_) && (!use_gbuf_reuse_ || extent_ != cached_gbuf_extent_)) {
    release_cached_gbuffer();
  }

  const bool is_last_sample = inst_.sampling.finished();
  bool reuse_gbuffer = false;
  bool keep_rbufs = false;
  bool save_emission = false;
  if (use_gbuf_reuse_) {
    const int idx = gbuf_sample_counter_++;
    /* Data-driven adaptive subpixel-variance guard: at the end of the warmup window (when Stage 2A
     * has read back real per-tile convergence without stalling), if a large fraction of tiles
     * remain unconverged due to high-frequency procedural/geometric subpixel detail, extend the
     * GBuffer warmup to preserve >= 45 dB subpixel anti-aliasing accuracy. */
    if (!gbuf_warmup_override_ && inst_.film.adaptive_enabled() &&
        idx == (gbuf_reuse_base_warmup_ - 1) && inst_.film.adaptive_total_tiles() > 0)
    {
      const float active_frac = float(inst_.film.adaptive_last_active_tiles()) /
                                float(inst_.film.adaptive_total_tiles());
      if (active_frac > 0.65f) {
        gbuf_reuse_warmup_ = 40;
      }
    }
    reuse_gbuffer = rbufs_held_ && gbuf_held_ && cached_emission_tx_.is_valid() &&
                    !sample_updates_gbuffer(idx);
    keep_rbufs = !is_last_sample && !sample_updates_gbuffer(idx + 1);
    save_emission = !reuse_gbuffer && keep_rbufs;
    if (!reuse_gbuffer) {
      /* Defensive release if previous cycle ended unexpectedly. */
      if (gbuf_held_) {
        inst_.gbuffer.release();
        gbuf_held_ = false;
      }
      if (rbufs_held_) {
        inst_.render_buffers.release();
        rbufs_held_ = false;
      }
    }
  }
  bool keep_gbuf = !is_last_sample && keep_rbufs;
  cached_gbuf_extent_ = extent_;

  update_view();
  inst_.volume.set_view(main_view_, extent_, true);
  inst_.shadows.set_view(render_view_, extent_, true, reuse_gbuffer);
  inst_.uniform_data.data.push_update();
  /* Need to be set early for planar probe rendering (if using ray-cast node) and ray-cast nodes in
   * deferred / forward pipelines. */
  inst_.raytracing.thickness_parameters_setup(render_view_.winmat(), extent_);
  inst_.uniform_data.raytrace.push_update();

  GPU_debug_group_begin(name_);

  /* Needs to be before anything else because it queries (and releases) its own gbuffer.
   * When reusing or preserving the GBuffer, planar probes are guaranteed disabled. */
  if (!reuse_gbuffer && !gbuf_held_) {
    inst_.planar_probes.set_view(render_view_, extent_);
  }

  /* Hand off gsplat compute workload for the current view before draws. */
  DRW_gsplat_ensure_radiance(*inst_.manager, render_view_);

  RenderBuffers &rbufs = inst_.render_buffers;
  if (!rbufs_held_) {
    rbufs.acquire(extent_);
    rbufs_held_ = true;
  }

  combined_fb_.ensure(GPU_ATTACHMENT_TEXTURE(rbufs.depth_tx),
                      GPU_ATTACHMENT_TEXTURE(rbufs.combined_tx));

  const bool with_raycast = inst_.pipelines.has_raycast;
  const bool with_vector = rbufs.needs_vector_tx();
  prepass_fb_.ensure(
      GPU_ATTACHMENT_TEXTURE(rbufs.depth_tx),
      with_raycast ? GPU_ATTACHMENT_TEXTURE(rbufs.prepass_normal_tx) : GPU_ATTACHMENT_NONE,
      with_raycast ? GPU_ATTACHMENT_TEXTURE(rbufs.object_id_tx) : GPU_ATTACHMENT_NONE,
      with_vector ? GPU_ATTACHMENT_TEXTURE(rbufs.vector_tx) : GPU_ATTACHMENT_NONE);
  prepass_hide_from_raycast_fb_.ensure(
      GPU_ATTACHMENT_TEXTURE(rbufs.depth_tx),
      GPU_ATTACHMENT_NONE,
      GPU_ATTACHMENT_NONE,
      with_vector ? GPU_ATTACHMENT_TEXTURE(rbufs.vector_tx) : GPU_ATTACHMENT_NONE);

  GBuffer &gbuf = inst_.gbuffer;
  if (!gbuf_held_) {
    gbuf.acquire(extent_,
                 inst_.pipelines.deferred.header_layer_count(),
                 inst_.pipelines.deferred.closure_layer_count(),
                 inst_.pipelines.deferred.normal_layer_count());
    gbuf_held_ = true;
  }

  gbuffer_fb_.ensure(GPU_ATTACHMENT_TEXTURE(rbufs.depth_tx),
                     GPU_ATTACHMENT_TEXTURE(rbufs.combined_tx),
                     GPU_ATTACHMENT_TEXTURE_LAYER(gbuf.header_tx.layer_view(0), 0),
                     GPU_ATTACHMENT_TEXTURE_LAYER(gbuf.normal_tx.layer_view(0), 0),
                     GPU_ATTACHMENT_TEXTURE_LAYER(gbuf.closure_tx.layer_view(0), 0),
                     GPU_ATTACHMENT_TEXTURE_LAYER(gbuf.closure_tx.layer_view(1), 0));

  if (!reuse_gbuffer) {
    if (with_vector) {
      /* If camera has any motion, compute motion vector in the film pass. Otherwise, we avoid
       * float precision issue by setting the motion of all static geometry to 0. */
      /* TODO: Clear using GPU_framebuffer. */
      float4 clear_velocity = float4(inst_.velocity.camera_has_motion() ? VELOCITY_INVALID : 0.0f);
      GPU_texture_clear(rbufs.vector_tx, GPU_DATA_FLOAT, &clear_velocity);
    }
    if (with_raycast) {
      rbufs.object_id_tx.clear(uint4(0));
      rbufs.prepass_normal_tx.clear(float4(0.0f));
    }

    const bool needs_renderpass_clear =
        (rbufs.data.color_len + rbufs.data.aovs.color_len) > 0 ||
        (rbufs.data.value_len + rbufs.data.aovs.value_len) > 0 ||
        (inst_.film.enabled_passes_get() &
         (EEVEE_RENDER_PASS_CRYPTOMATTE_OBJECT | EEVEE_RENDER_PASS_CRYPTOMATTE_ASSET |
          EEVEE_RENDER_PASS_CRYPTOMATTE_MATERIAL)) != 0;

    GPU_framebuffer_bind(combined_fb_);
    if (needs_renderpass_clear) {
      /* Alpha stores transmittance. So start at 1. */
      GPU_framebuffer_clear_color_depth(
          combined_fb_, {0.0, 0.0, 0.0, 1.0}, inst_.film.depth.clear_value);
      inst_.pipelines.background.clear(render_view_);
    }
    else {
      /* Matches `renderpass_clear_frag` which overwrites `combined_tx` with `float4(0.0f)`. */
      GPU_framebuffer_clear_color_depth(
          combined_fb_, {0.0, 0.0, 0.0, 0.0}, inst_.film.depth.clear_value);
    }
  }
  else {
    /* Restore saved surface emission while keeping depth, stencil, vector, HiZ, and GBuffer. */
    if (cached_emission_tx_.is_valid()) {
      GPU_texture_copy(rbufs.combined_tx, cached_emission_tx_);
    }
    GPU_framebuffer_bind(combined_fb_);
  }

  /* TODO(fclem): Move it after the first prepass (and hiz update) once pipeline is stabilized. */
  inst_.lights.set_view(render_view_, extent_);

  if (!reuse_gbuffer) {
    inst_.hiz_buffer.set_source(&inst_.render_buffers.depth_tx);
  }

  inst_.volume.draw_prepass(main_view_);

  const bool adaptive_gbuf_skip = use_adaptive_gbuf_skip_ && !reuse_gbuffer &&
                                  inst_.film.adaptive_skip_active();

  inst_.pipelines.deferred.render(main_view_,
                                  render_view_,
                                  prepass_fb_,
                                  prepass_hide_from_raycast_fb_,
                                  combined_fb_,
                                  gbuffer_fb_,
                                  extent_,
                                  rt_buffer_opaque_,
                                  rt_buffer_refract_,
                                  reuse_gbuffer,
                                  save_emission ? std::addressof(cached_emission_tx_) : nullptr,
                                  adaptive_gbuf_skip);

  if (save_emission && !cached_emission_tx_.is_valid()) {
    /* Emission cache allocation failed (OOM): release cached render buffers and disable reuse for
     * the remainder of this frame. */
    keep_rbufs = false;
    use_gbuf_reuse_ = false;
    keep_gbuf = false;
  }

  inst_.pipelines.background.render(render_view_, combined_fb_);

  if (!keep_gbuf) {
    inst_.gbuffer.release();
    gbuf_held_ = false;
  }

  inst_.volume.draw_compute(main_view_, extent_);

  inst_.volume.draw_resolve(main_view_);

  inst_.ambient_occlusion.render_pass(render_view_);

  inst_.pipelines.forward.render(render_view_,
                                 rbufs.depth_tx,
                                 prepass_fb_,
                                 prepass_hide_from_raycast_fb_,
                                 transparent_fb_,
                                 combined_fb_,
                                 extent_);

  inst_.lights.shape_display_draw(render_view_, combined_fb_);

  inst_.lights.debug_draw(render_view_, combined_fb_);
  inst_.hiz_buffer.debug_draw(render_view_, combined_fb_);
  inst_.shadows.debug_draw(render_view_, combined_fb_);
  inst_.volume_probes.viewport_draw(render_view_, combined_fb_);
  inst_.sphere_probes.viewport_draw(render_view_, combined_fb_);
  inst_.planar_probes.viewport_draw(render_view_, combined_fb_);

  gpu::Texture *combined_final_tx = render_postfx(rbufs.combined_tx);
  inst_.film.accumulate(jitter_view_, combined_final_tx);

  if (!keep_rbufs) {
    rbufs.release();
    rbufs_held_ = false;
  }
  postfx_tx_.release();

  GPU_debug_group_end();
}

gpu::Texture *ShadingView::render_postfx(gpu::Texture *input_tx)
{
  if (!inst_.depth_of_field.postfx_enabled() && !inst_.motion_blur.postfx_enabled()) {
    return input_tx;
  }
  postfx_tx_.acquire_2d(extent_, gpu::TextureFormat::SFLOAT_16_16_16_16);

  /* Fix a sync bug on AMD + Mesa when volume + motion blur create artifacts
   * except if there is a clear event between them. */
  if (inst_.volume.enabled() && inst_.motion_blur.postfx_enabled() &&
      !inst_.depth_of_field.postfx_enabled() &&
      GPU_type_matches_ex(GPU_DEVICE_ATI, GPU_OS_UNIX, GPU_DRIVER_OFFICIAL, GPU_BACKEND_OPENGL))
  {
    postfx_tx_.clear(float4(0.0f));
  }

  gpu::Texture *output_tx = postfx_tx_;

  /* Swapping is done internally. Actual output is set to the next input. */
  inst_.motion_blur.render(render_view_, &input_tx, &output_tx);
  inst_.depth_of_field.render(render_view_, &input_tx, &output_tx, dof_buffer_);

  return input_tx;
}

void ShadingView::update_view()
{
  const Film &film = inst_.film;

  float4x4 viewmat = main_view_.viewmat();
  float4x4 winmat = main_view_.winmat();

  if (film.scaling_factor_get() > 1) {
    /* This whole section ensures that the render target pixel grid will match the film pixel grid.
     * Otherwise the weight computation inside the film accumulation will be wrong. */

    float left, right, bottom, top, near, far;
    projmat_dimensions(winmat.ptr(), &left, &right, &bottom, &top, &near, &far);
    const float2 bottom_left_with_overscan = float2(left, bottom);
    const float2 top_right_with_overscan = float2(right, top);
    const float2 render_size_with_overscan = top_right_with_overscan - bottom_left_with_overscan;

    float2 bottom_left = bottom_left_with_overscan;
    float2 top_right = top_right_with_overscan;
    float2 render_size = render_size_with_overscan;

    float overscan = inst_.camera.overscan();
    if (overscan > 0.0f) {
      /* Size of overscan on the screen. */
      const float max_size_with_overscan = math::reduce_max(render_size);
      const float max_size_original = max_size_with_overscan / (1.0f + 2.0f * overscan);
      const float overscan_size = (max_size_with_overscan - max_size_original) / 2.0f;
      /* Undo overscan to get the initial dimension of the screen. */
      bottom_left = bottom_left_with_overscan + overscan_size;
      top_right = top_right_with_overscan - overscan_size;
      /* Render target size on the screen (without overscan). */
      render_size = top_right - bottom_left;
    }

    /* Final pixel size on the screen. */
    const float2 pixel_size = render_size / float2(film.film_extent_get());

    /* Render extent in final film pixel unit. */
    const int2 render_extent = film.render_extent_original_get() * film.scaling_factor_get();
    const int overscan_pixels = film.render_overscan_get() * film.scaling_factor_get();

    const float2 render_bottom_left = bottom_left - pixel_size * float(overscan_pixels);
    const float2 render_top_right = render_bottom_left + pixel_size * float2(render_extent);

    if (main_view_.is_persp()) {
      winmat = math::projection::perspective(render_bottom_left.x,
                                             render_top_right.x,
                                             render_bottom_left.y,
                                             render_top_right.y,
                                             near,
                                             far);
    }
    else {
      winmat = math::projection::orthographic(render_bottom_left.x,
                                              render_top_right.x,
                                              render_bottom_left.y,
                                              render_top_right.y,
                                              near,
                                              far);
    }
  }

  /* Anti-Aliasing / Super-Sampling jitter. */
  float2 jitter = inst_.film.pixel_jitter_get() / float2(extent_);
  /* Transform to NDC space. */
  jitter *= 2.0f;

  window_translate_m4(winmat.ptr(), winmat.ptr(), UNPACK2(jitter));
  jitter_view_.sync(viewmat, winmat);

  /* FIXME(fclem): The offset may be noticeably large and the culling might make object pop
   * out of the blurring radius. To fix this, use custom enlarged culling matrix. */
  inst_.depth_of_field.jitter_apply(winmat, viewmat);
  render_view_.sync(viewmat, winmat);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Capture View
 * \{ */

void CaptureView::render_world()
{
  const auto update_info = inst_.sphere_probes.world_update_info_pop();
  if (!update_info.has_value()) {
    return;
  }

  View view = {"Capture.View"};
  GPU_debug_group_begin("World.Capture");

  if (update_info->do_render) {
    inst_.sphere_probes.ensure_cubemap_render_target(update_info->cube_target_extent);

    auto render_cubemap = [&](RayPipelineType ray_type) {
      if (assign_if_different(inst_.pipelines.data.ray_type, ray_type)) {
        inst_.uniform_data.pipeline.push_update();
      }

      for (int face : IndexRange(6)) {
        float4x4 view_m4 = cubeface_mat(face);
        float4x4 win_m4 = math::projection::perspective(-update_info->clipping_distances.x,
                                                        update_info->clipping_distances.x,
                                                        -update_info->clipping_distances.x,
                                                        update_info->clipping_distances.x,
                                                        update_info->clipping_distances.x,
                                                        update_info->clipping_distances.y);
        view.sync(view_m4, win_m4);

        combined_fb_.ensure(
            GPU_ATTACHMENT_NONE,
            GPU_ATTACHMENT_TEXTURE_CUBEFACE(inst_.sphere_probes.cubemap_tx_, face));
        GPU_framebuffer_bind(combined_fb_);
        inst_.pipelines.world.render(view);
      }
    };

    if (inst_.pipelines.world.use_lightpath_node()) {
      render_cubemap(RAY_TYPE_DIFFUSE);
      inst_.sphere_probes.remap_to_octahedral_projection(
          update_info->atlas_coord, false, true, WORLD_SUN_DIFFUSE);

      render_cubemap(RAY_TYPE_GLOSSY);
      inst_.sphere_probes.remap_to_octahedral_projection(
          update_info->atlas_coord, true, false, WORLD_SUN_GLOSSY);
    }
    else {
      render_cubemap(RAY_TYPE_GLOSSY);
      inst_.sphere_probes.remap_to_octahedral_projection(
          update_info->atlas_coord, true, true, WORLD_SUN_COMBINED);
    }

    /* All volume probe that needs to composite the world probe need to be updated. */
    inst_.volume_probes.update_world_irradiance();
  }

  inst_.sphere_probes.release_render_target();

  if (assign_if_different(inst_.pipelines.data.ray_type, RAY_TYPE_CAMERA)) {
    inst_.uniform_data.pipeline.push_update();
  }

  GPU_debug_group_end();
}

void CaptureView::render_probes()
{
  Framebuffer prepass_fb;
  Framebuffer prepass_hide_from_raycast_fb;
  View view = {"Capture.View"};

  /* Any 90 degree FOV view will do it. */
  float4x4 win_m4 = math::projection::perspective(-0.1f, 0.1f, -0.1f, 0.1f, 0.1f, 10.0f);
  /* Check if uniform_data needs to be updated. */
  int prev_extent = 0;

  while (const auto update_info = inst_.sphere_probes.probe_update_info_pop()) {
    inst_.main_view.release_cached_gbuffer();
    GPU_debug_group_begin("Probe.Capture");

    inst_.sphere_probes.ensure_cubemap_render_target(update_info->cube_target_extent);

    if (assign_if_different(inst_.pipelines.data.ray_type, RAY_TYPE_GLOSSY)) {
      inst_.uniform_data.pipeline.push_update();
    }
    if (prev_extent != update_info->cube_target_extent) {
      /* Set correct thickness for raycast node in probe pipelines. */
      inst_.raytracing.thickness_parameters_setup(win_m4, int2(update_info->cube_target_extent));
      inst_.uniform_data.raytrace.push_update();
    }

    prev_extent = update_info->cube_target_extent;

    int2 extent = int2(update_info->cube_target_extent);
    RenderBuffers &rbufs = inst_.render_buffers;
    rbufs.acquire(extent);

    const bool with_raycast = inst_.pipelines.has_raycast;
    prepass_fb.ensure(
        GPU_ATTACHMENT_TEXTURE(rbufs.depth_tx),
        with_raycast ? GPU_ATTACHMENT_TEXTURE(rbufs.prepass_normal_tx) : GPU_ATTACHMENT_NONE,
        with_raycast ? GPU_ATTACHMENT_TEXTURE(rbufs.object_id_tx) : GPU_ATTACHMENT_NONE,
        GPU_ATTACHMENT_NONE /* Motion vectors not supported. */);
    prepass_hide_from_raycast_fb.ensure(GPU_ATTACHMENT_TEXTURE(rbufs.depth_tx),
                                        GPU_ATTACHMENT_NONE,
                                        GPU_ATTACHMENT_NONE,
                                        GPU_ATTACHMENT_NONE);

    inst_.gbuffer.acquire(extent,
                          inst_.pipelines.probe.header_layer_count(),
                          inst_.pipelines.probe.closure_layer_count(),
                          inst_.pipelines.probe.normal_layer_count());

    for (int face : IndexRange(6)) {
      float4x4 view_m4 = cubeface_mat(face);
      view_m4 = math::translate(view_m4, -update_info->probe_pos);
      float4x4 win_m4 = math::projection::perspective(-update_info->clipping_distances.x,
                                                      update_info->clipping_distances.x,
                                                      -update_info->clipping_distances.x,
                                                      update_info->clipping_distances.x,
                                                      update_info->clipping_distances.x,
                                                      update_info->clipping_distances.y);
      view.sync(view_m4, win_m4);

      /* Hand off gsplat compute workload for the capture before draws. */
      DRW_gsplat_ensure_radiance(*inst_.manager, view);

      inst_.shadows.set_view(view, extent);
      inst_.volume.set_view(view, extent);
      inst_.uniform_data.data.push_update();

      combined_fb_.ensure(GPU_ATTACHMENT_TEXTURE(inst_.render_buffers.depth_tx),
                          GPU_ATTACHMENT_TEXTURE_CUBEFACE(inst_.sphere_probes.cubemap_tx_, face));

      gbuffer_fb_.ensure(GPU_ATTACHMENT_TEXTURE(inst_.render_buffers.depth_tx),
                         GPU_ATTACHMENT_TEXTURE_CUBEFACE(inst_.sphere_probes.cubemap_tx_, face),
                         GPU_ATTACHMENT_TEXTURE_LAYER(inst_.gbuffer.header_tx.layer_view(0), 0),
                         GPU_ATTACHMENT_TEXTURE_LAYER(inst_.gbuffer.normal_tx.layer_view(0), 0),
                         GPU_ATTACHMENT_TEXTURE_LAYER(inst_.gbuffer.closure_tx.layer_view(0), 0),
                         GPU_ATTACHMENT_TEXTURE_LAYER(inst_.gbuffer.closure_tx.layer_view(1), 0));

      /* TODO: Clear from gbuffer.bind ? */
      GPU_framebuffer_bind(combined_fb_);
      /* Alpha stores transmittance. So start at 1. */
      GPU_framebuffer_clear_color(combined_fb_, {0.0, 0.0, 0.0, 1.0});
      inst_.pipelines.probe.render(
          view, prepass_fb, prepass_hide_from_raycast_fb, combined_fb_, gbuffer_fb_, extent);
    }

    inst_.render_buffers.release();
    inst_.gbuffer.release();
    GPU_debug_group_end();
    inst_.sphere_probes.remap_to_octahedral_projection(update_info->atlas_coord, true, false);
  }

  inst_.sphere_probes.release_render_target();

  if (assign_if_different(inst_.pipelines.data.ray_type, RAY_TYPE_CAMERA)) {
    inst_.uniform_data.pipeline.push_update();
  }
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Lookdev View
 * \{ */

void LookdevView::render()
{
  if (!inst_.lookdev.use_reference_spheres_) {
    return;
  }
  GPU_debug_group_begin("Lookdev");

  const float radius = inst_.lookdev.sphere_radius_;
  const float clip = inst_.camera.data_get().clip_near;
  const float4x4 win_m4 = math::projection::orthographic_infinite(
      -radius, radius, -radius, radius, clip);
  const float4x4 &view_m4 = inst_.camera.data_get().viewmat;
  view_.sync(view_m4, win_m4);

  inst_.lookdev.draw(view_);
  inst_.lookdev.display();

  GPU_debug_group_end();
}

/** \} */

}  // namespace blender::eevee
