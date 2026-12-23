/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup draw_engine
 */

#include "workbench_private.hh"

#include "BLI_jitter_2d.hh"
#include "BLI_math_geom_c.hh"
#include "BLI_smaa_textures.hh"

namespace blender::workbench {

class TaaSamples {
  void init_samples(MutableSpan<float2> samples)
  {
    BLI_jitter_init(reinterpret_cast<float (*)[2]>(samples.data()), samples.size());

    /* Find closest element to center */
    int closest_index = 0;
    float closest_squared_distance = 1.0f;
    for (int i : samples.index_range()) {
      const float2 sample = samples[i];
      const float squared_dist = math::length_squared(sample);
      if (squared_dist < closest_squared_distance) {
        closest_squared_distance = squared_dist;
        closest_index = i;
      }
    }

    const float2 closest_sample = samples[closest_index];

    for (float2 &sample : samples) {
      /* Move jitter samples so that closest sample is in center */
      sample -= closest_sample;
      /* Avoid samples outside range (wrap around). */
      sample = {fmodf(sample.x + 0.5f, 1.0f), fmodf(sample.y + 0.5f, 1.0f)};
      /* Recenter the distribution[-1..1]. */
      sample = (sample * 2.0f) - 1.0f;
    }

    /* Swap center sample to the start of the array */
    if (closest_index != 0) {
      std::swap(samples[0], samples[closest_index]);
    }

    /* Sort list based on farthest distance with previous. */
    for (int i = 0; i < samples.size() - 2; i++) {
      float squared_dist = 0.0;
      int index = i;
      for (int j = i + 1; j < samples.size(); j++) {
        const float _squared_dist = math::length_squared(samples[i] - samples[j]);
        if (_squared_dist > squared_dist) {
          squared_dist = _squared_dist;
          index = j;
        }
      }
      std::swap(samples[i + 1], samples[index]);
    }
  }

 public:
  std::array<float2, 5> x5;
  std::array<float2, 8> x8;
  std::array<float2, 11> x11;
  std::array<float2, 16> x16;
  std::array<float2, 32> x32;

  TaaSamples()
  {
    init_samples(x5);
    init_samples(x8);
    init_samples(x11);
    init_samples(x16);
    init_samples(x32);
  }
};

static const TaaSamples &get_taa_samples()
{
  static const TaaSamples taa_samples;
  return taa_samples;
}

static float filter_blackman_harris(float x, const float width)
{
  if (x > width * 0.5f) {
    return 0.0f;
  }
  x = 2.0f * M_PI * clamp_f((x / width + 0.5f), 0.0f, 1.0f);
  return 0.35875f - 0.48829f * math::cos(x) + 0.14128f * math::cos(2.0f * x) -
         0.01168f * math::cos(3.0f * x);
}

/* Compute weights for the 3x3 neighborhood using a 1.5px filter. */
static void setup_taa_weights(const float2 offset, float r_weights[9], float &r_weight_sum)
{
  /* NOTE: If filter width is bigger than 2.0f, then we need to sample more neighborhood. */
  const float filter_width = 2.0f;
  r_weight_sum = 0.0f;
  int i = 0;
  for (int x = -1; x <= 1; x++) {
    for (int y = -1; y <= 1; y++, i++) {
      float2 sample_co = float2(x, y) - offset;
      float r = len_v2(sample_co);
      /* fclem: Is radial distance ok here? */
      float weight = filter_blackman_harris(r, filter_width);
      r_weight_sum += weight;
      r_weights[i] = weight;
    }
  }
}

AntiAliasingPass::AntiAliasingPass()
{
  smaa_search_tx_.ensure_2d(gpu::TextureFormat::UNORM_8,
                            {SEARCHTEX_WIDTH, SEARCHTEX_HEIGHT},
                            GPU_TEXTURE_USAGE_SHADER_READ);
  GPU_texture_update(smaa_search_tx_, GPU_DATA_UBYTE, searchTexBytes);
  GPU_texture_filter_mode(smaa_search_tx_, true);

  smaa_area_tx_.ensure_2d(gpu::TextureFormat::UNORM_8_8,
                          {AREATEX_WIDTH, AREATEX_HEIGHT},
                          GPU_TEXTURE_USAGE_SHADER_READ);
  GPU_texture_update(smaa_area_tx_, GPU_DATA_UBYTE, areaTexBytes);
  GPU_texture_filter_mode(smaa_area_tx_, true);
}

void AntiAliasingPass::init(const SceneState &scene_state)
{
  enabled_ = scene_state.draw_aa;
}

void AntiAliasingPass::update_sample(const SceneState &scene_state)
{
  if (!enabled_) {
    return;
  }
  smaa_mix_factor_ = 1.0f - clamp_f(scene_state.sample / 4.0f, 0.0f, 1.0f);
}

void AntiAliasingPass::sync(const SceneState &scene_state, SceneResources &resources)
{
  overlay_depth_ps_.init();
  overlay_depth_ps_.state_set(DRW_STATE_WRITE_DEPTH | DRW_STATE_DEPTH_ALWAYS |
                              DRW_STATE_STENCIL_EQUAL);
  overlay_depth_ps_.state_stencil(0x00, 0xFF, uint8_t(StencilBits::OBJECT_IN_FRONT));
  overlay_depth_ps_.shader_set(ShaderCache::get().overlay_depth.get());
  overlay_depth_ps_.draw_procedural(GPU_PRIM_TRIS, 1, 3);

  if (!enabled_) {
    taa_accumulation_tx_.free();
    sample0_depth_tx_.free();
    return;
  }

  smaa_viewport_metrics_ = float4(float2(1.0f / float2(scene_state.resolution)),
                                  scene_state.resolution);
  smaa_mix_factor_ = 1.0f - clamp_f(scene_state.sample / 4.0f, 0.0f, 1.0f);

  taa_accumulation_tx_.ensure_2d(gpu::TextureFormat::SFLOAT_16_16_16_16,
                                 scene_state.resolution,
                                 GPU_TEXTURE_USAGE_SHADER_READ | GPU_TEXTURE_USAGE_ATTACHMENT);

  gpu::Shader *taa_sh = ShaderCache::get().taa_accumulation.get();
  taa_accumulation_first_ps_.init();
  taa_accumulation_first_ps_.state_set(DRW_STATE_WRITE_COLOR);
  taa_accumulation_first_ps_.shader_set(taa_sh);
  taa_accumulation_first_ps_.bind_texture("color_buffer", &resources.color_tx);
  taa_accumulation_first_ps_.push_constant("samplesWeights", weights_, 9);
  taa_accumulation_first_ps_.draw_procedural(GPU_PRIM_TRIS, 1, 3);

  taa_accumulation_ps_.init();
  taa_accumulation_ps_.state_set(DRW_STATE_WRITE_COLOR | DRW_STATE_BLEND_ADD_FULL);
  taa_accumulation_ps_.shader_set(taa_sh);
  taa_accumulation_ps_.bind_texture("color_buffer", &resources.color_tx);
  taa_accumulation_ps_.push_constant("samplesWeights", weights_, 9);
  taa_accumulation_ps_.draw_procedural(GPU_PRIM_TRIS, 1, 3);

  /* Defer optional convergence compute shader compilation & pass recording until draw() actually
   * requests convergence checks on an eligible image render (never compiles in live viewports). */
  taa_converge_ready_ = false;
  converge_expected_wg_cnt_ = 0u;
  converge_expected_pix_cnt_ = 0u;

  smaa_edge_detect_ps_.init();
  smaa_edge_detect_ps_.state_set(DRW_STATE_WRITE_COLOR);
  smaa_edge_detect_ps_.shader_set(ShaderCache::get().smaa_edge_detect.get());
  smaa_edge_detect_ps_.bind_texture("color_tx", &taa_accumulation_tx_);
  smaa_edge_detect_ps_.push_constant("viewport_metrics", &smaa_viewport_metrics_, 1);
  smaa_edge_detect_ps_.draw_procedural(GPU_PRIM_TRIS, 1, 3);

  smaa_aa_weight_ps_.init();
  smaa_aa_weight_ps_.state_set(DRW_STATE_WRITE_COLOR);
  smaa_aa_weight_ps_.shader_set(ShaderCache::get().smaa_aa_weight.get());
  smaa_aa_weight_ps_.bind_texture("edges_tx", &smaa_edge_tx_);
  smaa_aa_weight_ps_.bind_texture("area_tx", smaa_area_tx_);
  smaa_aa_weight_ps_.bind_texture("search_tx", smaa_search_tx_);
  smaa_aa_weight_ps_.push_constant("viewport_metrics", &smaa_viewport_metrics_, 1);
  smaa_aa_weight_ps_.draw_procedural(GPU_PRIM_TRIS, 1, 3);

  smaa_resolve_ps_.init();
  smaa_resolve_ps_.state_set(DRW_STATE_WRITE_COLOR);
  smaa_resolve_ps_.shader_set(ShaderCache::get().smaa_resolve.get());
  smaa_resolve_ps_.bind_texture("blend_tx", &smaa_weight_tx_);
  smaa_resolve_ps_.bind_texture("color_tx", &taa_accumulation_tx_);
  smaa_resolve_ps_.push_constant("viewport_metrics", &smaa_viewport_metrics_, 1);
  smaa_resolve_ps_.push_constant("mix_factor", &smaa_mix_factor_, 1);
  smaa_resolve_ps_.push_constant("taa_accumulated_weight", &weight_accum_, 1);
  smaa_resolve_ps_.draw_procedural(GPU_PRIM_TRIS, 1, 3);
}

bool AntiAliasingPass::setup_view(JitteredView &view,
                                  const SceneState &scene_state,
                                  bool reuse_visibility)
{
  const View &default_view = View::default_get();
  const float4x4 &viewmat = default_view.viewmat();
  const float4x4 &base_winmat = default_view.winmat();
  float4x4 winmat = base_winmat;
  float4x4 persmat = default_view.persmat();

  if (!enabled_) {
    can_reuse_visibility_ = false;
    view.sync(viewmat, winmat);
    return false;
  }

  const TaaSamples &taa_samples = get_taa_samples();

  Span<float2> sample_table;
  switch (scene_state.samples_len) {
    default:
    case 5:
      sample_table = taa_samples.x5;
      break;
    case 8:
      sample_table = taa_samples.x8;
      break;
    case 11:
      sample_table = taa_samples.x11;
      break;
    case 16:
      sample_table = taa_samples.x16;
      break;
    case 32:
      sample_table = taa_samples.x32;
      break;
  }
  const float2 sample_offset = sample_table[scene_state.sample];

  setup_taa_weights(sample_offset, weights_, weights_sum_);

  window_translate_m4(winmat.ptr(),
                      persmat.ptr(),
                      sample_offset.x / scene_state.resolution.x,
                      sample_offset.y / scene_state.resolution.y);

  if (reuse_visibility) {
    if (scene_state.sample == 0) {
      float2 max_ndc_shift(1.0f);
      if (scene_state.resolution.x > 0 && scene_state.resolution.y > 0) {
        float2 max_off(0.0f);
        for (const float2 &off : sample_table) {
          max_off.x = max_ff(max_off.x, fabsf(off.x));
          max_off.y = max_ff(max_off.y, fabsf(off.y));
        }
        const float dx = max_off.x / float(scene_state.resolution.x);
        const float dy = max_off.y / float(scene_state.resolution.y);
        if (base_winmat[2][3] == -1.0f) {
          const float len1 = math::length(float3(persmat[0][0], persmat[1][0], persmat[2][0]));
          const float len2 = math::length(float3(persmat[0][1], persmat[1][1], persmat[2][1]));
          if (len1 > 1e-8f && len2 > 1e-8f) {
            max_ndc_shift.x = (fabsf(base_winmat[0][0]) / len1) * dx;
            max_ndc_shift.y = (fabsf(base_winmat[1][1]) / len2) * dy;
          }
        }
        else {
          max_ndc_shift = float2(dx, dy);
        }
      }
      can_reuse_visibility_ = view.sync_with_culling_pad(
          viewmat, base_winmat, winmat, max_ndc_shift, scene_state.resolution);
      return can_reuse_visibility_;
    }
    if (can_reuse_visibility_) {
      view.update_jitter(winmat);
      return true;
    }
  }
  can_reuse_visibility_ = false;
  view.sync(viewmat, winmat);
  return false;
}

void AntiAliasingPass::draw(const DRWContext *draw_ctx,
                            Manager &manager,
                            View &view,
                            const SceneState &scene_state,
                            SceneResources &resources,
                            gpu::Texture *depth_in_front_tx,
                            bool needs_output_depth,
                            bool check_convergence)
{
  const bool preserve_depth = !draw_ctx->is_scene_render() || needs_output_depth;

  if (preserve_depth && resources.depth_in_front_tx.is_valid() && scene_state.sample == 0) {
    overlay_depth_fb_.ensure(GPU_ATTACHMENT_TEXTURE(resources.depth_tx));
    overlay_depth_fb_.bind();
    manager.submit(overlay_depth_ps_);
  }

  if (!enabled_) {
    return;
  }

  const bool last_sample = scene_state.sample + 1 == scene_state.samples_len;

  if (preserve_depth && scene_state.samples_len > 1) {
    if (scene_state.sample == 0) {
      sample0_depth_tx_.ensure_2d(gpu::TextureFormat::SFLOAT_32_DEPTH_UINT_8,
                                  scene_state.resolution,
                                  GPU_TEXTURE_USAGE_SHADER_READ | GPU_TEXTURE_USAGE_ATTACHMENT);
      GPU_texture_copy(sample0_depth_tx_, resources.depth_tx);
      if (resources.depth_in_front_tx.is_valid()) {
        sample0_depth_in_front_tx_.ensure_2d(gpu::TextureFormat::SFLOAT_32_DEPTH_UINT_8,
                                             scene_state.resolution,
                                             GPU_TEXTURE_USAGE_ATTACHMENT);
        GPU_texture_copy(sample0_depth_in_front_tx_, resources.depth_in_front_tx);
      }
      else {
        sample0_depth_in_front_tx_.free();
      }
    }
    else if (!draw_ctx->is_scene_render() || last_sample) {
      /* Copy back the saved depth buffer for correct overlays. */
      GPU_texture_copy(resources.depth_tx, sample0_depth_tx_);
      if (sample0_depth_in_front_tx_.is_valid()) {
        GPU_texture_copy(depth_in_front_tx, sample0_depth_in_front_tx_);
      }
    }
  }

  /**
   * We always do SMAA on top of TAA accumulation, unless the number of samples of TAA is already
   * high. This ensure a smoother transition.
   * If TAA accumulation is finished, we only blit the result.
   */
  const bool taa_finished = scene_state.sample >= scene_state.samples_len;
  if (!taa_finished) {
    if (check_convergence && scene_state.sample > 0 && weight_accum_ > 0.0f) {
      if (!taa_converge_ready_) {
        if (gpu::Shader *converge_sh = ShaderCache::get().taa_converge.get()) {
          converge_buf_.resize(8);
          converge_resolution_ = scene_state.resolution;
          const int res_x = max_ii(1, scene_state.resolution.x);
          const int res_y = max_ii(1, scene_state.resolution.y);
          const double total_pixels = double(res_x) * double(res_y);
          converge_stride_ = max_ii(1, int(std::ceil(std::sqrt(total_pixels / (256.0 * 256.0)))));
          const int grid_x = divide_ceil_u(res_x, converge_stride_);
          const int grid_y = divide_ceil_u(res_y, converge_stride_);
          const int wg_x = divide_ceil_u(grid_x, 16);
          const int wg_y = divide_ceil_u(grid_y, 16);
          converge_expected_pix_cnt_ = uint(grid_x) * uint(grid_y);
          converge_expected_wg_cnt_ = uint(wg_x) * uint(wg_y);
          /* Scale per-pixel squared error sum dynamically so uint32 atomicAdd can never wrap on
           * any resolution or extreme panoramic aspect ratio. */
          const double max_unscaled_sum = std::max(1.0,
                                                   double(converge_expected_pix_cnt_) * 0.25);
          converge_err_scale_ = float(std::floor(std::min(4194304.0, 2.0e9 / max_unscaled_sum)));

          taa_converge_ps_.init();
          taa_converge_ps_.shader_set(converge_sh);
          taa_converge_ps_.bind_texture("color_buffer", &resources.color_tx);
          taa_converge_ps_.bind_texture("taa_accum_tx", &taa_accumulation_tx_);
          taa_converge_ps_.bind_ssbo("converge_buf", &converge_buf_);
          taa_converge_ps_.push_constant("samplesWeights", weights_, 9);
          taa_converge_ps_.push_constant("inv_prev_weight", &converge_inv_prev_weight_, 1);
          taa_converge_ps_.push_constant("inv_new_weight", &converge_inv_new_weight_, 1);
          taa_converge_ps_.push_constant("err_scale", &converge_err_scale_, 1);
          taa_converge_ps_.push_constant("outlier_threshold", &converge_outlier_threshold_, 1);
          taa_converge_ps_.push_constant("resolution", &converge_resolution_, 1);
          taa_converge_ps_.push_constant("probe_offset", &converge_probe_offset_, 1);
          taa_converge_ps_.push_constant("stride", &converge_stride_, 1);
          taa_converge_ps_.dispatch(int3(wg_x, wg_y, 1));
          taa_converge_ps_.barrier(GPU_BARRIER_SHADER_STORAGE | GPU_BARRIER_BUFFER_UPDATE);
          taa_converge_ready_ = true;
        }
      }

      if (taa_converge_ready_) {
        converge_inv_prev_weight_ = 1.0f / weight_accum_;
        converge_inv_new_weight_ = 1.0f / (weight_accum_ + weights_sum_);
        converge_outlier_threshold_ = 0.25f / float(max_ii(1, scene_state.sample + 1));
        const int probe_phase = (scene_state.sample == 6) ? (converge_stride_ >> 1) :
                                                            (converge_stride_ >> 2);
        converge_probe_offset_ = int2(min_ii(probe_phase, max_ii(0, converge_stride_ - 1)));
        GPU_storagebuf_clear(converge_buf_, 0u);
        manager.submit(taa_converge_ps_, view);
        converge_buf_.async_flush_to_host();
      }
    }

    /* Accumulate result to the TAA buffer. */
    taa_accumulation_fb_.ensure(GPU_ATTACHMENT_NONE, GPU_ATTACHMENT_TEXTURE(taa_accumulation_tx_));
    if (scene_state.sample == 0) {
      weight_accum_ = 0;
      GPU_framebuffer_bind_ex(taa_accumulation_fb_,
                              {
                                  NULL_LOAD_STORE,
                                  {GPU_LOADACTION_DONT_CARE, GPU_STOREACTION_STORE},
                              });
      manager.submit(taa_accumulation_first_ps_, view);
    }
    else {
      taa_accumulation_fb_.bind();
      manager.submit(taa_accumulation_ps_, view);
    }
    weight_accum_ += weights_sum_;
  }

  if (!draw_ctx->is_image_render() || last_sample || taa_finished) {
    smaa_weight_tx_.acquire_2d(scene_state.resolution,
                               gpu::TextureFormat::UNORM_8_8_8_8,
                               GPU_TEXTURE_USAGE_SHADER_READ | GPU_TEXTURE_USAGE_ATTACHMENT);

    /* After a certain point SMAA is no longer necessary. */
    if (smaa_mix_factor_ > 0.0f) {
      smaa_edge_tx_.acquire_2d(scene_state.resolution,
                               gpu::TextureFormat::UNORM_8_8,
                               GPU_TEXTURE_USAGE_SHADER_READ | GPU_TEXTURE_USAGE_ATTACHMENT);

      smaa_edge_fb_.ensure(GPU_ATTACHMENT_NONE, GPU_ATTACHMENT_TEXTURE(smaa_edge_tx_));
      GPU_framebuffer_bind_ex(smaa_edge_fb_,
                              {
                                  NULL_LOAD_STORE,
                                  {GPU_LOADACTION_CLEAR, GPU_STOREACTION_STORE, {0.0, 0.0, 0.0, 0.0}},
                              });
      manager.submit(smaa_edge_detect_ps_, view);

      smaa_weight_fb_.ensure(GPU_ATTACHMENT_NONE, GPU_ATTACHMENT_TEXTURE(smaa_weight_tx_));
      GPU_framebuffer_bind_ex(smaa_weight_fb_,
                              {
                                  NULL_LOAD_STORE,
                                  {GPU_LOADACTION_CLEAR, GPU_STOREACTION_STORE, {0.0, 0.0, 0.0, 0.0}},
                              });
      manager.submit(smaa_aa_weight_ps_, view);

      smaa_edge_tx_.release();
    }
    smaa_resolve_fb_.ensure(GPU_ATTACHMENT_NONE, GPU_ATTACHMENT_TEXTURE(resources.color_tx));
    GPU_framebuffer_bind_ex(smaa_resolve_fb_,
                            {
                                NULL_LOAD_STORE,
                                {GPU_LOADACTION_DONT_CARE, GPU_STOREACTION_STORE},
                            });
    manager.submit(smaa_resolve_ps_, view);

    smaa_weight_tx_.release();
  }
}

bool AntiAliasingPass::is_converged(const SceneState &scene_state)
{
  if (!taa_converge_ready_ || converge_expected_wg_cnt_ == 0u ||
      converge_expected_pix_cnt_ == 0u || converge_err_scale_ <= 0.0f)
  {
    return false;
  }

  /* Zero the CPU mirror before readback so any failed transfer takes the safe non-converged path. */
  converge_buf_.as_span().fill(0u);
  converge_buf_.read();

  const uint global_err_sum = converge_buf_[0];
  const uint total_valid_pixels = converge_buf_[1];
  const uint outlier_cnt = converge_buf_[2];
  const uint worst_tile_err_max = converge_buf_[3];
  const uint severe_veto_flag = converge_buf_[4];
  const uint wg_cnt = converge_buf_[5];
  if (severe_veto_flag != 0u || wg_cnt != converge_expected_wg_cnt_ ||
      total_valid_pixels != converge_expected_pix_cnt_)
  {
    return false;
  }

  const double step_mse = (double(global_err_sum) / double(converge_err_scale_)) /
                          double(total_valid_pixels);
  const double worst_tile_step_mse = double(worst_tile_err_max) / 4194304.0;
  /* The convergence metric was recorded on sample `sample - 1` (pipelined 1 sample ahead so
   * reading `converge_buf_` overlaps with encoding `sample`). Evaluate remaining error at
   * `k_done = sample + 1` samples completed. */
  const int k_meas = scene_state.sample;
  const int k_done = scene_state.sample + 1;
  const int n = scene_state.samples_len;
  const double scale_to_rem = double(k_meas) * double(max_ii(1, k_meas - 1)) *
                              (double(n - k_done) / (double(n) * double(k_done)));
  const double est_rem_mse = step_mse * scale_to_rem;
  const double worst_tile_est_rem_mse = worst_tile_step_mse * scale_to_rem;
  const double outlier_frac = double(outlier_cnt) / double(total_valid_pixels);

  /* Require BOTH global pixel-weighted PSNR >= 48 dB AND worst 16x16 tile PSNR >= 48 dB
   * (MSE <= 1.585e-5), zero severe-delta/non-finite vetoes, and <= 0.5% active edge outliers. */
  return (est_rem_mse <= 1.585e-5) && (worst_tile_est_rem_mse <= 1.585e-5) &&
         (outlier_frac <= 0.005);
}

void AntiAliasingPass::finalize_early(const DRWContext *draw_ctx,
                                      Manager &manager,
                                      View &view,
                                      const SceneState &scene_state,
                                      SceneResources &resources,
                                      gpu::Texture *depth_in_front_tx,
                                      bool needs_output_depth)
{
  const bool preserve_depth = !draw_ctx->is_scene_render() || needs_output_depth;
  if (preserve_depth && scene_state.samples_len > 1) {
    GPU_texture_copy(resources.depth_tx, sample0_depth_tx_);
    if (sample0_depth_in_front_tx_.is_valid()) {
      GPU_texture_copy(depth_in_front_tx, sample0_depth_in_front_tx_);
    }
  }

  smaa_weight_tx_.acquire_2d(scene_state.resolution,
                             gpu::TextureFormat::UNORM_8_8_8_8,
                             GPU_TEXTURE_USAGE_SHADER_READ | GPU_TEXTURE_USAGE_ATTACHMENT);
  if (smaa_mix_factor_ > 0.0f) {
    smaa_edge_tx_.acquire_2d(scene_state.resolution,
                             gpu::TextureFormat::UNORM_8_8,
                             GPU_TEXTURE_USAGE_SHADER_READ | GPU_TEXTURE_USAGE_ATTACHMENT);

    smaa_edge_fb_.ensure(GPU_ATTACHMENT_NONE, GPU_ATTACHMENT_TEXTURE(smaa_edge_tx_));
    GPU_framebuffer_bind_ex(smaa_edge_fb_,
                            {
                                NULL_LOAD_STORE,
                                {GPU_LOADACTION_CLEAR, GPU_STOREACTION_STORE, {0.0, 0.0, 0.0, 0.0}},
                            });
    manager.submit(smaa_edge_detect_ps_, view);

    smaa_weight_fb_.ensure(GPU_ATTACHMENT_NONE, GPU_ATTACHMENT_TEXTURE(smaa_weight_tx_));
    GPU_framebuffer_bind_ex(smaa_weight_fb_,
                            {
                                NULL_LOAD_STORE,
                                {GPU_LOADACTION_CLEAR, GPU_STOREACTION_STORE, {0.0, 0.0, 0.0, 0.0}},
                            });
    manager.submit(smaa_aa_weight_ps_, view);

    smaa_edge_tx_.release();
  }
  smaa_resolve_fb_.ensure(GPU_ATTACHMENT_NONE, GPU_ATTACHMENT_TEXTURE(resources.color_tx));
  GPU_framebuffer_bind_ex(smaa_resolve_fb_,
                          {
                              NULL_LOAD_STORE,
                              {GPU_LOADACTION_DONT_CARE, GPU_STOREACTION_STORE},
                          });
  manager.submit(smaa_resolve_ps_, view);
  smaa_weight_tx_.release();
}

}  // namespace blender::workbench
