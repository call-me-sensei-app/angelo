/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Metal Shading Language (MSL) compute shaders for Angelo v4.0.0 Jupitershot Render Silicon:
 *  - k_jupiter_photon_adjoint_eval: Analytic forward Cook-Torrance GGX PBR + exact reverse-mode AD
 *  - k_jupiter_nrc_query: Instant-NGP multiresolution spatial hash-grid + 2-hidden-layer MLP
 *  - k_jupiter_splat_render: Tile-binned front-to-back elliptical 2D/3D Gaussian surfel rasterizer
 */

#pragma once

static const char *kAngeloJupiterRenderMSL = R"MSL(
#include <metal_stdlib>
using namespace metal;

constant float kJupPi = 3.14159265358979323846f;
constant float kJupInvPi = 0.31830988618379067154f;

/* ==================== JUPITER-01: PHOTON-ADJOINT ==================== */

struct JupiterAdjointParams {
  float p[16];
  int num_pixels;
  int has_mask;
  int has_target;
  int write_rgb;
};

kernel void k_jupiter_photon_adjoint_eval(
    device const float *gbuf_pos [[buffer(0)]],
    device const float *gbuf_nrm [[buffer(1)]],
    device const float *gbuf_view [[buffer(2)]],
    device const float *gbuf_mask [[buffer(3)]],
    device const float *target_rgb [[buffer(4)]],
    device float *out_rgb [[buffer(5)]],
    device float *out_partials [[buffer(6)]],
    constant JupiterAdjointParams &P [[buffer(7)]],
    uint lid [[thread_position_in_threadgroup]],
    uint gid_group [[threadgroup_position_in_grid]],
    uint tg_size [[threads_per_threadgroup]],
    uint num_groups [[threadgroups_per_grid]])
{
  (void)gbuf_pos;

  float alb0 = P.p[0];
  float alb1 = P.p[1];
  float alb2 = P.p[2];
  float raw_r = P.p[3];
  float r = clamp(raw_r, 0.02f, 1.0f);
  float dr_dp3 = (raw_r > 0.02f && raw_r < 1.0f) ? 1.0f : 0.0f;
  float met = P.p[4];
  float3 d_vec = float3(P.p[5], P.p[6], P.p[7]);
  float d_len2 = dot(d_vec, d_vec);
  float inv_d_len = (d_len2 > 1e-12f) ? rsqrt(d_len2) : 0.0f;
  float3 L = (d_len2 > 1e-12f) ? (d_vec * inv_d_len) : float3(0.0f, 0.0f, 1.0f);
  float lrgb0 = P.p[8];
  float lrgb1 = P.p[9];
  float lrgb2 = P.p[10];
  float env0 = P.p[11];
  float env1 = P.p[12];
  float env2 = P.p[13];
  float exposure = P.p[14];
  float spec_ior = P.p[15];

  float f0_diel = 0.08f * spec_ior;
  float F0_0 = f0_diel * (1.0f - met) + alb0 * met;
  float F0_1 = f0_diel * (1.0f - met) + alb1 * met;
  float F0_2 = f0_diel * (1.0f - met) + alb2 * met;

  float alpha = r * r;
  float alpha2 = alpha * alpha;
  float k_ggx = 0.125f * (r + 1.0f) * (r + 1.0f);
  float spec_env_w = 1.0f - 0.7f * r;

  float acc[18];
  for (uint j = 0; j < 18; ++j) {
    acc[j] = 0.0f;
  }

  uint stride = tg_size * num_groups;
  for (uint idx = gid_group * tg_size + lid; idx < uint(P.num_pixels); idx += stride) {
    float mask_v = (P.has_mask != 0) ? gbuf_mask[idx] : 1.0f;
    ulong b3 = ulong(idx) * 3ul;
    if (mask_v <= 0.0f) {
      if (P.write_rgb != 0) {
        out_rgb[b3 + 0u] = 0.0f;
        out_rgb[b3 + 1u] = 0.0f;
        out_rgb[b3 + 2u] = 0.0f;
      }
      continue;
    }

    float3 n_raw = float3(gbuf_nrm[b3 + 0u], gbuf_nrm[b3 + 1u], gbuf_nrm[b3 + 2u]);
    float n_len2 = dot(n_raw, n_raw);
    float3 N = (n_len2 > 1e-12f) ? (n_raw * rsqrt(n_len2)) : float3(0.0f, 0.0f, 1.0f);

    float3 v_raw = float3(gbuf_view[b3 + 0u], gbuf_view[b3 + 1u], gbuf_view[b3 + 2u]);
    float v_len2 = dot(v_raw, v_raw);
    float3 V = (v_len2 > 1e-12f) ? (v_raw * rsqrt(v_len2)) : float3(0.0f, 0.0f, 1.0f);

    float NdotV = max(dot(N, V), 1e-4f);
    float hemi = 0.5f + 0.5f * N.z;
    float omnv = 1.0f - NdotV;
    float omnv2 = omnv * omnv;
    float omnv5 = omnv2 * omnv2 * omnv;

    /* Environment lighting */
    float env_diff0 = (1.0f - met) * alb0 * hemi;
    float env_diff1 = (1.0f - met) * alb1 * hemi;
    float env_diff2 = (1.0f - met) * alb2 * hemi;

    float f_env0 = F0_0 + (1.0f - F0_0) * omnv5;
    float f_env1 = F0_1 + (1.0f - F0_1) * omnv5;
    float f_env2 = F0_2 + (1.0f - F0_2) * omnv5;

    float env_spec0 = f_env0 * spec_env_w * hemi;
    float env_spec1 = f_env1 * spec_env_w * hemi;
    float env_spec2 = f_env2 * spec_env_w * hemi;

    float rad0 = (env_diff0 + env_spec0) * env0;
    float rad1 = (env_diff1 + env_spec1) * env1;
    float rad2 = (env_diff2 + env_spec2) * env2;

    /* Direct Cook-Torrance GGX + Lambert */
    float raw_NdotL = dot(N, L);
    float diff0 = 0.0f, diff1 = 0.0f, diff2 = 0.0f;
    float spec0 = 0.0f, spec1 = 0.0f, spec2 = 0.0f;
    float denom_gv = NdotV * (1.0f - k_ggx) + k_ggx;
    float G_V = NdotV / denom_gv;
    float denom_gl = 1.0f;
    float G_L = 0.0f;
    float D = 0.0f;
    float denom_d = 1.0f;
    float NdotH = 0.0f;
    float raw_NdotH = 0.0f;
    float raw_VdotH = 0.0f;
    float omv4 = 0.0f;
    float omv5 = 0.0f;
    float h_inv = 0.0f;
    float h_len2 = 0.0f;
    float3 H = N;
    float F_0 = 0.0f, F_1 = 0.0f, F_2 = 0.0f;
    float spec_scalar = 0.0f;

    if (raw_NdotL > 0.0f) {
      float NdotL = raw_NdotL;
      float3 H_raw = V + L;
      h_len2 = dot(H_raw, H_raw);
      if (h_len2 > 1e-10f) {
        h_inv = rsqrt(h_len2);
        H = H_raw * h_inv;
      }
      raw_NdotH = dot(N, H);
      NdotH = max(raw_NdotH, 0.0f);
      raw_VdotH = dot(V, H);
      float VdotH = clamp(raw_VdotH, 0.0f, 1.0f);

      denom_d = NdotH * NdotH * (alpha2 - 1.0f) + 1.0f;
      D = alpha2 / (kJupPi * denom_d * denom_d);

      denom_gl = NdotL * (1.0f - k_ggx) + k_ggx;
      G_L = NdotL / denom_gl;

      float omv = 1.0f - VdotH;
      float omv2 = omv * omv;
      omv4 = omv2 * omv2;
      omv5 = omv4 * omv;
      F_0 = F0_0 + (1.0f - F0_0) * omv5;
      F_1 = F0_1 + (1.0f - F0_1) * omv5;
      F_2 = F0_2 + (1.0f - F0_2) * omv5;

      spec_scalar = (D * G_V * G_L) / (4.0f * NdotV);
      spec0 = spec_scalar * F_0;
      spec1 = spec_scalar * F_1;
      spec2 = spec_scalar * F_2;

      float nl_pi = NdotL * kJupInvPi;
      diff0 = (1.0f - F_0) * (1.0f - met) * alb0 * nl_pi;
      diff1 = (1.0f - F_1) * (1.0f - met) * alb1 * nl_pi;
      diff2 = (1.0f - F_2) * (1.0f - met) * alb2 * nl_pi;

      rad0 += (diff0 + spec0) * lrgb0;
      rad1 += (diff1 + spec1) * lrgb1;
      rad2 += (diff2 + spec2) * lrgb2;
    }

    float out0 = exposure * rad0;
    float out1 = exposure * rad1;
    float out2 = exposure * rad2;

    if (P.write_rgb != 0) {
      out_rgb[b3 + 0u] = out0;
      out_rgb[b3 + 1u] = out1;
      out_rgb[b3 + 2u] = out2;
    }

    if (P.has_target == 0) {
      continue;
    }

    float e0 = out0 - target_rgb[b3 + 0u];
    float e1 = out1 - target_rgb[b3 + 1u];
    float e2 = out2 - target_rgb[b3 + 2u];
    acc[0] += e0 * e0 + e1 * e1 + e2 * e2;
    acc[1] += 1.0f;

    /* Exact reverse-mode adjoint (scaled by 2; host divides by 3 * active_count) */
    float drgb0 = 2.0f * e0;
    float drgb1 = 2.0f * e1;
    float drgb2 = 2.0f * e2;

    /* Exposure */
    acc[2 + 14] += drgb0 * rad0 + drgb1 * rad1 + drgb2 * rad2;

    float drad0 = drgb0 * exposure;
    float drad1 = drgb1 * exposure;
    float drad2 = drgb2 * exposure;

    float d_alb0 = 0.0f, d_alb1 = 0.0f, d_alb2 = 0.0f;
    float d_r = 0.0f;
    float d_met = 0.0f;
    float d_F0_0 = 0.0f, d_F0_1 = 0.0f, d_F0_2 = 0.0f;
    float3 d_L = float3(0.0f);

    /* Env backprop */
    acc[2 + 11] += drad0 * (env_diff0 + env_spec0);
    acc[2 + 12] += drad1 * (env_diff1 + env_spec1);
    acc[2 + 13] += drad2 * (env_diff2 + env_spec2);

    float det0 = drad0 * env0;
    float det1 = drad1 * env1;
    float det2 = drad2 * env2;

    d_alb0 += det0 * (1.0f - met) * hemi;
    d_alb1 += det1 * (1.0f - met) * hemi;
    d_alb2 += det2 * (1.0f - met) * hemi;
    d_met -= (det0 * alb0 + det1 * alb1 + det2 * alb2) * hemi;

    float d_spec_env_w = (det0 * f_env0 + det1 * f_env1 + det2 * f_env2) * hemi;
    d_r -= 0.7f * d_spec_env_w;

    float env_f_scale = spec_env_w * hemi * (1.0f - omnv5);
    d_F0_0 += det0 * env_f_scale;
    d_F0_1 += det1 * env_f_scale;
    d_F0_2 += det2 * env_f_scale;

    /* Direct backprop */
    if (raw_NdotL > 0.0f) {
      float NdotL = raw_NdotL;
      float nl_pi = NdotL * kJupInvPi;

      acc[2 + 8] += drad0 * (diff0 + spec0);
      acc[2 + 9] += drad1 * (diff1 + spec1);
      acc[2 + 10] += drad2 * (diff2 + spec2);

      float db0 = drad0 * lrgb0;
      float db1 = drad1 * lrgb1;
      float db2 = drad2 * lrgb2;

      float d_F0 = db0 * (spec_scalar - (1.0f - met) * alb0 * nl_pi);
      float d_F1 = db1 * (spec_scalar - (1.0f - met) * alb1 * nl_pi);
      float d_F2 = db2 * (spec_scalar - (1.0f - met) * alb2 * nl_pi);

      d_met -= (db0 * (1.0f - F_0) * alb0 + db1 * (1.0f - F_1) * alb1 + db2 * (1.0f - F_2) * alb2) * nl_pi;
      d_alb0 += db0 * (1.0f - F_0) * (1.0f - met) * nl_pi;
      d_alb1 += db1 * (1.0f - F_1) * (1.0f - met) * nl_pi;
      d_alb2 += db2 * (1.0f - F_2) * (1.0f - met) * nl_pi;

      float d_NdotL = (db0 * (1.0f - F_0) * alb0 + db1 * (1.0f - F_1) * alb1 + db2 * (1.0f - F_2) * alb2) *
                      (1.0f - met) * kJupInvPi;

      float d_spec_scalar = db0 * F_0 + db1 * F_1 + db2 * F_2;

      d_F0_0 += d_F0 * (1.0f - omv5);
      d_F0_1 += d_F1 * (1.0f - omv5);
      d_F0_2 += d_F2 * (1.0f - omv5);

      float d_omv5 = d_F0 * (1.0f - F0_0) + d_F1 * (1.0f - F0_1) + d_F2 * (1.0f - F0_2);
      float d_VdotH = (raw_VdotH > 0.0f && raw_VdotH < 1.0f) ? (-5.0f * omv4 * d_omv5) : 0.0f;

      float inv_4nv = 1.0f / (4.0f * NdotV);
      float d_D = d_spec_scalar * (G_V * G_L) * inv_4nv;
      float d_GV = d_spec_scalar * (D * G_L) * inv_4nv;
      float d_GL = d_spec_scalar * (D * G_V) * inv_4nv;

      float d_alpha2 = d_D / (kJupPi * denom_d * denom_d);
      float d_denom_d = -2.0f * d_D * D / denom_d;
      d_alpha2 += d_denom_d * NdotH * NdotH;
      float d_NdotH = d_denom_d * 2.0f * NdotH * (alpha2 - 1.0f);
      d_r += d_alpha2 * 4.0f * r * r * r;

      float d_k = d_GV * (NdotV * (NdotV - 1.0f)) / (denom_gv * denom_gv);
      d_NdotL += d_GL * k_ggx / (denom_gl * denom_gl);
      d_k += d_GL * (NdotL * (NdotL - 1.0f)) / (denom_gl * denom_gl);
      d_r += d_k * 0.25f * (r + 1.0f);

      float3 d_H = ((raw_NdotH > 0.0f) ? d_NdotH : 0.0f) * N + d_VdotH * V;
      if (h_len2 > 1e-10f) {
        d_L += h_inv * (d_H - dot(d_H, H) * H);
      }
      d_L += d_NdotL * N;
    }

    /* F0 backprop */
    float d_f0_diel = (d_F0_0 + d_F0_1 + d_F0_2) * (1.0f - met);
    d_met += d_F0_0 * (alb0 - f0_diel) + d_F0_1 * (alb1 - f0_diel) + d_F0_2 * (alb2 - f0_diel);
    d_alb0 += d_F0_0 * met;
    d_alb1 += d_F0_1 * met;
    d_alb2 += d_F0_2 * met;

    acc[2 + 0] += d_alb0;
    acc[2 + 1] += d_alb1;
    acc[2 + 2] += d_alb2;
    acc[2 + 3] += d_r * dr_dp3;
    acc[2 + 4] += d_met;
    acc[2 + 15] += 0.08f * d_f0_diel;

    /* Normalization Jacobian for L = d / ||d|| */
    if (d_len2 > 1e-12f) {
      float3 d_d = inv_d_len * (d_L - dot(d_L, L) * L);
      acc[2 + 5] += d_d.x;
      acc[2 + 6] += d_d.y;
      acc[2 + 7] += d_d.z;
    }
  }

  /* Threadgroup tree reduction (fixed 128 threads/group) */
  threadgroup float s_red[128 * 18];
  for (uint j = 0; j < 18; ++j) {
    s_red[lid * 18u + j] = acc[j];
  }
  threadgroup_barrier(mem_flags::mem_threadgroup);

  for (uint s = 64u; s > 0u; s >>= 1u) {
    if (lid < s) {
      for (uint j = 0; j < 18; ++j) {
        s_red[lid * 18u + j] += s_red[(lid + s) * 18u + j];
      }
    }
    threadgroup_barrier(mem_flags::mem_threadgroup);
  }

  if (lid == 0u) {
    for (uint j = 0; j < 18; ++j) {
      out_partials[gid_group * 18u + j] = s_red[j];
    }
  }
}

/* ==================== JUPITER-02: NEURAL RADIANCE CACHE QUERY ==================== */

struct JupiterNrcParams {
  int num_levels;
  int hashmap_size;
  int hidden_dim;
  int in_dim;
  int num_queries;
  int off_b0;
  int off_w1;
  int off_b1;
  int off_w2;
  int off_b2;
  float bmin[3];
  float inv_extent[3];
  int level_res[8];
};

inline float jup_softplus(float z)
{
  if (z > 20.0f) return z;
  float az = fabs(z);
  float ex = exp(-az);
  return max(z, 0.0f) + ((ex < 1e-4f) ? (ex - 0.5f * ex * ex) : log(1.0f + ex));
}

kernel void k_jupiter_nrc_query(
    device const float *hash_table [[buffer(0)]],
    device const float *mlp_weights [[buffer(1)]],
    device const float *pos_xyz [[buffer(2)]],
    device const float *dir_xyz [[buffer(3)]],
    device const float *nrm_xyz [[buffer(4)]],
    device float *out_rgb [[buffer(5)]],
    constant JupiterNrcParams &P [[buffer(6)]],
    uint gid [[thread_position_in_grid]])
{
  if (int(gid) >= P.num_queries) {
    return;
  }

  ulong b3 = ulong(gid) * 3ul;
  float ux = clamp((pos_xyz[b3 + 0ul] - P.bmin[0]) * P.inv_extent[0], 0.0f, 1.0f);
  float uy = clamp((pos_xyz[b3 + 1ul] - P.bmin[1]) * P.inv_extent[1], 0.0f, 1.0f);
  float uz = clamp((pos_xyz[b3 + 2ul] - P.bmin[2]) * P.inv_extent[2], 0.0f, 1.0f);

  float x_in[22];
  uint mask = uint(P.hashmap_size - 1);
  for (int lv = 0; lv < P.num_levels; ++lv) {
    float res = float(P.level_res[lv]);
    float gx = ux * res;
    float gy = uy * res;
    float gz = uz * res;
    int ix = int(floor(gx));
    int iy = int(floor(gy));
    int iz = int(floor(gz));
    float fx = gx - float(ix);
    float fy = gy - float(iy);
    float fz = gz - float(iz);

    float f0 = 0.0f;
    float f1 = 0.0f;
    uint level_base = uint(lv) * uint(P.hashmap_size);
    for (int dz = 0; dz < 2; ++dz) {
      float wz = (dz == 0) ? (1.0f - fz) : fz;
      uint hz = uint(iz + dz) * 805459861u;
      for (int dy = 0; dy < 2; ++dy) {
        float wyz = ((dy == 0) ? (1.0f - fy) : fy) * wz;
        uint hyz = (uint(iy + dy) * 2654435761u) ^ hz;
        for (int dx = 0; dx < 2; ++dx) {
          float w = ((dx == 0) ? (1.0f - fx) : fx) * wyz;
          uint h = (uint(ix + dx) * 1u) ^ hyz;
          uint idx = (level_base + (h & mask)) * 2u;
          f0 += w * hash_table[idx + 0u];
          f1 += w * hash_table[idx + 1u];
        }
      }
    }
    x_in[lv * 2 + 0] = f0;
    x_in[lv * 2 + 1] = f1;
  }

  int base_aux = P.num_levels * 2;
  x_in[base_aux + 0] = dir_xyz[b3 + 0u];
  x_in[base_aux + 1] = dir_xyz[b3 + 1u];
  x_in[base_aux + 2] = dir_xyz[b3 + 2u];
  x_in[base_aux + 3] = nrm_xyz[b3 + 0u];
  x_in[base_aux + 4] = nrm_xyz[b3 + 1u];
  x_in[base_aux + 5] = nrm_xyz[b3 + 2u];

  int H = P.hidden_dim;
  int D = P.in_dim;
  float h0[32];
  for (int j = 0; j < H; ++j) {
    float s = mlp_weights[P.off_b0 + j];
    int row = j * D;
    for (int k = 0; k < D; ++k) {
      s += mlp_weights[row + k] * x_in[k];
    }
    h0[j] = max(s, 0.0f);
  }

  float h1[32];
  for (int j = 0; j < H; ++j) {
    float s = mlp_weights[P.off_b1 + j];
    int row = P.off_w1 + j * H;
    for (int k = 0; k < H; ++k) {
      s += mlp_weights[row + k] * h0[k];
    }
    h1[j] = max(s, 0.0f);
  }

  for (int c = 0; c < 3; ++c) {
    float s = mlp_weights[P.off_b2 + c];
    int row = P.off_w2 + c * H;
    for (int k = 0; k < H; ++k) {
      s += mlp_weights[row + k] * h1[k];
    }
    out_rgb[b3 + uint(c)] = jup_softplus(s);
  }
}

/* ==================== JUPITER-03: GAUSSIAN SPLAT RENDER ==================== */

struct JupiterProjSurfel {
  float px, py, z;
  float conic_xx, conic_xy, conic_yy;
  float r, g, b;
  float opacity;
  float pad0, pad1;
};

struct JupiterSplatParams {
  int width;
  int height;
  int tiles_x;
  int tiles_y;
  int write_depth;
};

kernel void k_jupiter_splat_render(
    device const JupiterProjSurfel *surfels [[buffer(0)]],
    device const int *tile_offsets [[buffer(1)]],
    device const int *tile_indices [[buffer(2)]],
    device float *out_rgb [[buffer(3)]],
    device float *out_depth [[buffer(4)]],
    constant JupiterSplatParams &P [[buffer(5)]],
    uint2 gid [[thread_position_in_grid]])
{
  int x = int(gid.x);
  int y = int(gid.y);
  if (x >= P.width || y >= P.height) {
    return;
  }

  int tx = x >> 4;
  int ty = y >> 4;
  int tile_id = ty * P.tiles_x + tx;
  int beg = tile_offsets[tile_id];
  int end = tile_offsets[tile_id + 1];

  float fx = float(x) + 0.5f;
  float fy = float(y) + 0.5f;
  float T = 1.0f;
  float acc_r = 0.0f;
  float acc_g = 0.0f;
  float acc_b = 0.0f;
  float acc_d = 0.0f;
  float acc_w = 0.0f;

  for (int k = beg; k < end; ++k) {
    JupiterProjSurfel s = surfels[tile_indices[k]];
    float dx = fx - s.px;
    float dy = fy - s.py;
    float power = 0.5f * (s.conic_xx * dx * dx + 2.0f * s.conic_xy * dx * dy + s.conic_yy * dy * dy);
    if (power > 4.0f) {
      continue;
    }
    float alpha = min(0.99f, s.opacity * exp(-power));
    if (alpha < (1.0f / 255.0f)) {
      continue;
    }
    float w = T * alpha;
    acc_r += w * s.r;
    acc_g += w * s.g;
    acc_b += w * s.b;
    acc_d += w * s.z;
    acc_w += w;
    T *= (1.0f - alpha);
    if (T < 1e-4f) {
      break;
    }
  }

  ulong pix = ulong(y) * ulong(P.width) + ulong(x);
  out_rgb[pix * 3ul + 0ul] = acc_r;
  out_rgb[pix * 3ul + 1ul] = acc_g;
  out_rgb[pix * 3ul + 2ul] = acc_b;
  if (P.write_depth != 0) {
    out_depth[pix] = (acc_w > 1e-6f) ? (acc_d / acc_w) : 0.0f;
  }
}
)MSL";
