/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "eevee_defines.hh"
#include "eevee_gbuffer_types.bsl.hh"
#include "gpu_shader_fullscreen.bsl.hh"

namespace eevee::deferred::tiles {

[[vertex]]
void fullscreen_vert([[vertex_id]] const int vert_id, [[position]] float4 &out_position)
{
  fullscreen_vertex(vert_id, out_position);
}

struct TileSubpassIn {
  [[subpass_input(1, usampler2DArray),
    raster_order_group(DEFERRED_GBUFFER_ROG_ID)]] uint in_gbuffer_header;
};

struct TileClassificationConstants {
  [[compilation_constant]] bool use_stencil_ref_out;
};

struct TileClassification {
  [[resource_table]] TileClassificationConstants constants;
  [[push_constant]] int current_bit;
  [[push_constant]] int2 adaptive_tile_extent;
  [[push_constant]] int2 adaptive_film_extent;
  [[push_constant]] int adaptive_overscan;
  [[push_constant]] bool use_adaptive_tiles;
  [[storage(0, read)]] const uint (&adaptive_tile_buf)[];
};

/**
 * This pass load Gbuffer data and output a stencil of pixel to process for each
 * lighting complexity.
 */
[[fragment]]
void classify_tiles([[resource_table]] const TileClassification &srt,
                    [[subpass_in]] const TileSubpassIn &frag_in,
                    [[frag_coord]] const float4 frag_co,
                    [[frag_stencil_ref, condition(use_stencil_ref_out)]] int &stencil_ref)
{
  gbuffer::Header header = gbuffer::Header::from_data(frag_in.in_gbuffer_header);
  const bool has_sss = any(equal(header.bin_types(), uint3(gbuffer::GBUF_SUBSURFACE)));

  if (srt.use_adaptive_tiles && !has_sss) {
    int2 p = int2(frag_co.xy) - srt.adaptive_overscan;
    if (all(greaterThanEqual(p, int2(0))) && all(lessThan(p, srt.adaptive_film_extent))) {
      int2 ft = p / FILM_GROUP_SIZE;
      if (srt.adaptive_tile_buf[ft.y * srt.adaptive_tile_extent.x + ft.x] >= 2u) {
        if (srt.constants.use_stencil_ref_out) [[static_branch]] {
#if defined(GPU_ARB_shader_stencil_export) || defined(GPU_METAL) || defined(GLSL_CPP_STUBS)
          stencil_ref = 0;
#endif
          return;
        }
        else {
          gpu_discard_fragment();
          return;
        }
      }
    }
  }

  int closure_count = int(header.closure_len());
  int is_transmission = 0;
  if (header.has_transmission()) {
    is_transmission = 1 << 2;
  }

  if (srt.constants.use_stencil_ref_out) [[static_branch]] {
    /* We have this additional guard in order for test compilation to pass on all platforms. */
#if defined(GPU_ARB_shader_stencil_export) || defined(GPU_METAL) || defined(GLSL_CPP_STUBS)
    stencil_ref = closure_count | is_transmission;
#endif
  }
  else {
    /* Instead of setting the stencil at once, we do it (literally) bit by bit.
     * Discard fragments that do not have a number of closure whose bit-pattern
     * overlap the current stencil un-masked bit. */
    if ((srt.current_bit & (closure_count | is_transmission)) == 0) {
      gpu_discard_fragment();
      return;
    }
  }
}

struct FeedbackCopy {
  [[sampler(0)]] sampler2D src_combined_tx;
  [[image(0, write, SFLOAT_16_16_16_16)]] image2D dst_feedback_img;
  [[storage(0, read)]] const uint (&adaptive_tile_buf)[];
  [[push_constant]] int2 adaptive_tile_extent;
  [[push_constant]] int2 adaptive_film_extent;
  [[push_constant]] int adaptive_overscan;
};

/* Copy active tiles from combined_tx into radiance_feedback_img, preserving previously converged
 * tiles in radiance_feedback_img so reflections/refractions on active tiles stay accurate. */
[[compute, local_size(FILM_GROUP_SIZE, FILM_GROUP_SIZE)]]
void feedback_copy([[resource_table]] FeedbackCopy &srt,
                   [[global_invocation_id]] const uint3 global_id)
{
  int2 texel = int2(global_id.xy);
  int2 extent = imageSize(srt.dst_feedback_img);
  if (any(greaterThanEqual(texel, extent))) {
    return;
  }
  int2 p = texel - srt.adaptive_overscan;
  if (all(greaterThanEqual(p, int2(0))) && all(lessThan(p, srt.adaptive_film_extent))) {
    int2 ft = p / FILM_GROUP_SIZE;
    if (srt.adaptive_tile_buf[ft.y * srt.adaptive_tile_extent.x + ft.x] >= 2u) {
      return;
    }
  }
  imageStoreFast(srt.dst_feedback_img, texel, texelFetch(srt.src_combined_tx, texel, 0));
}

struct AdaptiveGbufMask {
  [[storage(0, read)]] const uint (&adaptive_tile_buf)[];
  [[push_constant]] int2 adaptive_tile_extent;
  [[push_constant]] int2 adaptive_film_extent;
  [[push_constant]] int adaptive_overscan;
  [[push_constant]] int adaptive_halo_tiles;
};

/* Marks stencil bit ADAPTIVE_SKIP on deeply converged adaptive tiles (tile and its entire
 * neighborhood within `adaptive_halo_tiles` have state >= 2, guaranteeing >= 32px fresh GBuffer
 * halo around every active tile when aligned, or >= 48px when overscan is not 16px-aligned, so
 * 1:1 / 1:2 raytracing and spatial denoisers always see valid GBuffer data while converged
 * interior tiles skip material shading with zero TBDR GBuffer load). */
[[fragment]]
void adaptive_gbuf_mask([[resource_table]] const AdaptiveGbufMask &srt,
                        [[frag_coord]] const float4 frag_co)
{
  int2 p = int2(frag_co.xy) - srt.adaptive_overscan;
  if (all(greaterThanEqual(p, int2(0))) && all(lessThan(p, srt.adaptive_film_extent))) {
    int2 ft = p / FILM_GROUP_SIZE;
    int2 ext = srt.adaptive_tile_extent;
    if (srt.adaptive_tile_buf[ft.y * ext.x + ft.x] >= 2u) {
      bool all_neighbors_converged = true;
      int halo = srt.adaptive_halo_tiles;
      for (int dy = -halo; dy <= halo; dy++) {
        int ny = clamp(ft.y + dy, 0, ext.y - 1);
        int row = ny * ext.x;
        for (int dx = -halo; dx <= halo; dx++) {
          int nx = clamp(ft.x + dx, 0, ext.x - 1);
          if (srt.adaptive_tile_buf[row + nx] < 2u) {
            all_neighbors_converged = false;
          }
        }
      }
      if (all_neighbors_converged) {
        return;
      }
    }
  }
  gpu_discard_fragment();
}

}  // namespace eevee::deferred::tiles

PipelineGraphic eevee_deferred_tile_classify(eevee::deferred::tiles::fullscreen_vert,
                                             eevee::deferred::tiles::classify_tiles,
                                             eevee::deferred::tiles::TileClassificationConstants{
                                                 .use_stencil_ref_out = true,
                                             });
PipelineGraphic eevee_deferred_tile_classify_fallback(
    eevee::deferred::tiles::fullscreen_vert,
    eevee::deferred::tiles::classify_tiles,
    eevee::deferred::tiles::TileClassificationConstants{
        .use_stencil_ref_out = false,
    });
PipelineCompute eevee_deferred_feedback_copy(eevee::deferred::tiles::feedback_copy);
PipelineGraphic eevee_deferred_adaptive_gbuf_mask(eevee::deferred::tiles::fullscreen_vert,
                                                  eevee::deferred::tiles::adaptive_gbuf_mask);
