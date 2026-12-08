/* SPDX-FileCopyrightText: 2018-2022 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "gpu_shader_fullscreen.bsl.hh"

namespace workbench::taa {

[[vertex]]
void vert([[vertex_id]] const int vert_id, [[position]] float4 &position)
{
  fullscreen_vertex(vert_id, position);
}

struct FragOut {
  [[frag_color(0)]] float4 color;
};

struct TemporalAA {
  [[push_constant]] float samplesWeights[9];

  [[sampler(0)]] sampler2D color_buffer;
};

[[fragment]]
void frag([[resource_table]] const TemporalAA &srt,
          [[frag_coord]] const float4 frag_co,
          [[out]] FragOut &frag_out)
{
  float2 texel_size = 1.0f / float2(textureSize(srt.color_buffer, 0));
  float2 uv = frag_co.xy * texel_size;

  frag_out.color = float4(0.0f);
  int i = 0;
  for (int x = -1; x <= 1; x++) [[unroll]] {
    for (int y = -1; y <= 1; y++) [[unroll]] {
      float weight = srt.samplesWeights[i];
      if (weight > 0.0f) {
        float4 color = texture(srt.color_buffer, uv + float2(x, y) * texel_size);
        /* Clamp infinite inputs (See #112211). */
        color = clamp(color, float4(0.0f), float4(1e10f));
        /* Use log2 space to avoid highlights creating too much aliasing. */
        color.rgb = log2(color.rgb + 1.0f);

        frag_out.color += color * weight;
      }
      i++;
    }
  }
}

struct TaaConverge {
  [[push_constant]] float samplesWeights[9];
  [[push_constant]] float inv_prev_weight;
  [[push_constant]] float inv_new_weight;
  [[push_constant]] float err_scale;
  [[push_constant]] float outlier_threshold;
  [[push_constant]] int2 resolution;
  [[push_constant]] int2 probe_offset;
  [[push_constant]] int stride;

  [[sampler(0)]] sampler2D color_buffer;
  [[sampler(1)]] sampler2D taa_accum_tx;
  /* [0]: pixel-weighted sum of per-pixel RGBA squared deltas (fixed-point * err_scale),
   * [1]: total valid sampled pixel count,
   * [2]: count of sampled pixels whose max RGBA channel delta exceeds outlier_threshold,
   * [3]: worst 16x16 tile mean RGBA squared delta (fixed-point * 4194304 via atomicMax),
   * [4]: severe-delta / non-finite veto flag (atomicOr 1u),
   * [5]: active workgroup count. */
  [[storage(0, read_write)]] uint (&converge_buf)[];

  [[shared]] float wg_err_sum[256];
  [[shared]] uint wg_pix_cnt;
  [[shared]] uint wg_outlier_cnt;
  [[shared]] uint wg_severe_veto;
};

[[compute, local_size(16, 16)]]
void converge_main([[resource_table]] TaaConverge &srt,
                   [[global_invocation_id]] const uint3 global_id,
                   [[local_invocation_index]] const uint local_index)
{
  if (local_index == 0u) {
    srt.wg_pix_cnt = 0u;
    srt.wg_outlier_cnt = 0u;
    srt.wg_severe_veto = 0u;
  }
  srt.wg_err_sum[local_index] = 0.0f;
  barrier();

  int2 cell = int2(global_id.xy) * srt.stride;
  if (cell.x < srt.resolution.x && cell.y < srt.resolution.y) {
    int2 px = min(cell + srt.probe_offset, srt.resolution - int2(1));
    float2 texel_size = 1.0f / float2(srt.resolution);
    float2 uv = (float2(px) + 0.5f) * texel_size;

    float4 filt_rgba = float4(0.0f);
    int i = 0;
    for (int x = -1; x <= 1; x++) [[unroll]] {
      for (int y = -1; y <= 1; y++) [[unroll]] {
        float weight = srt.samplesWeights[i];
        if (weight > 0.0f) {
          float4 c = textureLod(srt.color_buffer, uv + float2(x, y) * texel_size, 0.0f);
          c = clamp(c, float4(0.0f), float4(1e10f));
          c.rgb = log2(c.rgb + 1.0f);
          filt_rgba += c * weight;
        }
        i++;
      }
    }

    float4 accum_prev = texelFetch(srt.taa_accum_tx, px, 0);
    float4 accum_new = accum_prev + filt_rgba;
    float4 prev_lin = float4(max(exp2(accum_prev.rgb * srt.inv_prev_weight) - 1.0f, float3(0.0f)),
                             accum_prev.a * srt.inv_prev_weight);
    float4 new_lin = float4(max(exp2(accum_new.rgb * srt.inv_new_weight) - 1.0f, float3(0.0f)),
                            accum_new.a * srt.inv_new_weight);
    float4 diff = abs(new_lin - prev_lin);
    bool is_non_finite = any(isnan(diff)) || any(isinf(diff));
    float max_delta = is_non_finite ? 1.0f : max(max(diff.r, diff.g), max(diff.b, diff.a));
    if (is_non_finite || max_delta > 0.25f) {
      atomicOr(srt.wg_severe_veto, 1u);
    }
    float4 safe_diff = is_non_finite ? float4(0.5f) : min(diff, float4(0.5f));
    float err_sq = min(dot(safe_diff, safe_diff) * 0.25f, 0.25f);
    srt.wg_err_sum[local_index] = err_sq;
    atomicAdd(srt.wg_pix_cnt, 1u);
    if (max_delta > srt.outlier_threshold) {
      atomicAdd(srt.wg_outlier_cnt, 1u);
    }
  }
  barrier();

  for (uint offset = 128u; offset > 0u; offset >>= 1u) {
    if (local_index < offset) {
      srt.wg_err_sum[local_index] += srt.wg_err_sum[local_index + offset];
    }
    barrier();
  }

  if (local_index == 0u && srt.wg_pix_cnt > 0u) {
    float wg_sum = srt.wg_err_sum[0];
    float wg_mean = wg_sum / float(srt.wg_pix_cnt);
    uint fixed_sum = uint(wg_sum * srt.err_scale + 0.5f);
    uint tile_fixed = uint(min(wg_mean, 0.25f) * 4194304.0f + 0.5f);
    atomicAdd(srt.converge_buf[0], fixed_sum);
    atomicAdd(srt.converge_buf[1], srt.wg_pix_cnt);
    atomicAdd(srt.converge_buf[2], srt.wg_outlier_cnt);
    atomicMax(srt.converge_buf[3], tile_fixed);
    if (srt.wg_severe_veto != 0u) {
      atomicOr(srt.converge_buf[4], 1u);
    }
    atomicAdd(srt.converge_buf[5], 1u);
  }
}

}  // namespace workbench::taa

PipelineGraphic workbench_taa(workbench::taa::vert, workbench::taa::frag);
PipelineCompute workbench_taa_converge(workbench::taa::converge_main);
