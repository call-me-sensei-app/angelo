/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * NVIDIA CUDA compute kernels (sm_75..90) for Angelo v4.0.0 Jupitershot Render Silicon
 * (JUPITER-01 PHOTON-ADJOINT, JUPITER-02 NEURAL-RADIANCE-CACHE, JUPITER-03 GAUSSIAN-HYBRID-PROXY).
 */

#ifdef ANGELO_GPUSIM_HAS_CUDA

#define ANGELO_JUPITER_RENDER_INTERNAL
#include "angelo_jupiter_render_api.h"

#if !defined(ANGELO_GPUSIM_HIP_BUILD) && !defined(__HIP_PLATFORM_AMD__)
#  include <cuda_runtime.h>
#endif

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <limits>
#include <mutex>
#include <unordered_map>
#include <vector>

namespace {

constexpr float kCuJupPi = 3.14159265358979323846f;
constexpr float kCuJupInvPi = 0.31830988618379067154f;

struct CuJupiterAdjointParams {
  float p[16];
  int32_t num_pixels;
  int32_t has_mask;
  int32_t has_target;
  int32_t write_rgb;
};

struct CuJupiterNrcParams {
  int32_t num_levels;
  int32_t hashmap_size;
  int32_t hidden_dim;
  int32_t in_dim;
  int32_t num_queries;
  int32_t off_b0;
  int32_t off_w1;
  int32_t off_b1;
  int32_t off_w2;
  int32_t off_b2;
  float bmin[3];
  float inv_extent[3];
  int32_t level_res[8];
};

struct CuJupiterProjSurfel {
  float px, py, z;
  float conic_xx, conic_xy, conic_yy;
  float r, g, b;
  float opacity;
  float pad0, pad1;
};

static_assert(sizeof(CuJupiterProjSurfel) == 48, "CuJupiterProjSurfel layout mismatch");

__device__ __forceinline__ float cu_jup_clamp(float v, float lo, float hi)
{
  return v < lo ? lo : (v > hi ? hi : v);
}

__device__ __forceinline__ float cu_jup_softplus(float z)
{
  if (z > 20.0f) return z;
  const float az = fabsf(z);
  return fmaxf(z, 0.0f) + log1pf(expf(-az));
}

/* ==================== JUPITER-01 CUDA KERNEL ==================== */

__global__ void cu_jupiter_photon_adjoint_eval(const float *gbuf_nrm,
                                               const float *gbuf_view,
                                               const float *gbuf_mask,
                                               const float *target_rgb,
                                               float *out_rgb,
                                               float *out_partials,
                                               CuJupiterAdjointParams P)
{
  const float alb0 = P.p[0];
  const float alb1 = P.p[1];
  const float alb2 = P.p[2];
  const float raw_r = P.p[3];
  const float r = cu_jup_clamp(raw_r, 0.02f, 1.0f);
  const float dr_dp3 = (raw_r > 0.02f && raw_r < 1.0f) ? 1.0f : 0.0f;
  const float met = P.p[4];
  const float dx = P.p[5], dy = P.p[6], dz = P.p[7];
  const float d_len2 = dx * dx + dy * dy + dz * dz;
  const float inv_d_len = (d_len2 > 1e-12f) ? rsqrtf(d_len2) : 0.0f;
  const float Lx = (d_len2 > 1e-12f) ? (dx * inv_d_len) : 0.0f;
  const float Ly = (d_len2 > 1e-12f) ? (dy * inv_d_len) : 0.0f;
  const float Lz = (d_len2 > 1e-12f) ? (dz * inv_d_len) : 1.0f;
  const float lrgb0 = P.p[8];
  const float lrgb1 = P.p[9];
  const float lrgb2 = P.p[10];
  const float env0 = P.p[11];
  const float env1 = P.p[12];
  const float env2 = P.p[13];
  const float exposure = P.p[14];
  const float spec_ior = P.p[15];

  const float f0_diel = 0.08f * spec_ior;
  const float F0_0 = f0_diel * (1.0f - met) + alb0 * met;
  const float F0_1 = f0_diel * (1.0f - met) + alb1 * met;
  const float F0_2 = f0_diel * (1.0f - met) + alb2 * met;

  const float alpha = r * r;
  const float alpha2 = alpha * alpha;
  const float k_ggx = 0.125f * (r + 1.0f) * (r + 1.0f);
  const float spec_env_w = 1.0f - 0.7f * r;

  float acc[18];
  for (int j = 0; j < 18; ++j) {
    acc[j] = 0.0f;
  }

  const uint32_t lid = threadIdx.x;
  const uint32_t stride = blockDim.x * gridDim.x;
  for (uint32_t idx = blockIdx.x * blockDim.x + lid; idx < uint32_t(P.num_pixels); idx += stride) {
    const float mask_v = (P.has_mask != 0) ? gbuf_mask[idx] : 1.0f;
    const size_t b3 = size_t(idx) * 3u;
    if (mask_v <= 0.0f) {
      if (P.write_rgb != 0) {
        out_rgb[b3 + 0u] = 0.0f;
        out_rgb[b3 + 1u] = 0.0f;
        out_rgb[b3 + 2u] = 0.0f;
      }
      continue;
    }

    float nx = gbuf_nrm[b3 + 0u];
    float ny = gbuf_nrm[b3 + 1u];
    float nz = gbuf_nrm[b3 + 2u];
    const float n_len2 = nx * nx + ny * ny + nz * nz;
    if (n_len2 > 1e-12f) {
      const float inv = rsqrtf(n_len2);
      nx *= inv;
      ny *= inv;
      nz *= inv;
    }
    else {
      nx = 0.0f;
      ny = 0.0f;
      nz = 1.0f;
    }

    float vx = gbuf_view[b3 + 0u];
    float vy = gbuf_view[b3 + 1u];
    float vz = gbuf_view[b3 + 2u];
    const float v_len2 = vx * vx + vy * vy + vz * vz;
    if (v_len2 > 1e-12f) {
      const float inv = rsqrtf(v_len2);
      vx *= inv;
      vy *= inv;
      vz *= inv;
    }
    else {
      vx = 0.0f;
      vy = 0.0f;
      vz = 1.0f;
    }

    const float NdotV = fmaxf(nx * vx + ny * vy + nz * vz, 1e-4f);
    const float hemi = 0.5f + 0.5f * nz;
    const float omnv = 1.0f - NdotV;
    const float omnv2 = omnv * omnv;
    const float omnv5 = omnv2 * omnv2 * omnv;

    const float env_diff0 = (1.0f - met) * alb0 * hemi;
    const float env_diff1 = (1.0f - met) * alb1 * hemi;
    const float env_diff2 = (1.0f - met) * alb2 * hemi;

    const float f_env0 = F0_0 + (1.0f - F0_0) * omnv5;
    const float f_env1 = F0_1 + (1.0f - F0_1) * omnv5;
    const float f_env2 = F0_2 + (1.0f - F0_2) * omnv5;

    const float env_spec0 = f_env0 * spec_env_w * hemi;
    const float env_spec1 = f_env1 * spec_env_w * hemi;
    const float env_spec2 = f_env2 * spec_env_w * hemi;

    float rad0 = (env_diff0 + env_spec0) * env0;
    float rad1 = (env_diff1 + env_spec1) * env1;
    float rad2 = (env_diff2 + env_spec2) * env2;

    const float raw_NdotL = nx * Lx + ny * Ly + nz * Lz;
    float diff0 = 0.0f, diff1 = 0.0f, diff2 = 0.0f;
    float spec0 = 0.0f, spec1 = 0.0f, spec2 = 0.0f;
    const float denom_gv = NdotV * (1.0f - k_ggx) + k_ggx;
    const float G_V = NdotV / denom_gv;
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
    float Hx = nx, Hy = ny, Hz = nz;
    float F_0 = 0.0f, F_1 = 0.0f, F_2 = 0.0f;
    float spec_scalar = 0.0f;

    if (raw_NdotL > 0.0f) {
      const float NdotL = raw_NdotL;
      const float hrx = vx + Lx;
      const float hry = vy + Ly;
      const float hrz = vz + Lz;
      h_len2 = hrx * hrx + hry * hry + hrz * hrz;
      if (h_len2 > 1e-10f) {
        h_inv = rsqrtf(h_len2);
        Hx = hrx * h_inv;
        Hy = hry * h_inv;
        Hz = hrz * h_inv;
      }
      raw_NdotH = nx * Hx + ny * Hy + nz * Hz;
      NdotH = fmaxf(raw_NdotH, 0.0f);
      raw_VdotH = vx * Hx + vy * Hy + vz * Hz;
      const float VdotH = cu_jup_clamp(raw_VdotH, 0.0f, 1.0f);

      denom_d = NdotH * NdotH * (alpha2 - 1.0f) + 1.0f;
      D = alpha2 / (kCuJupPi * denom_d * denom_d);

      denom_gl = NdotL * (1.0f - k_ggx) + k_ggx;
      G_L = NdotL / denom_gl;

      const float omv = 1.0f - VdotH;
      const float omv2 = omv * omv;
      omv4 = omv2 * omv2;
      omv5 = omv4 * omv;
      F_0 = F0_0 + (1.0f - F0_0) * omv5;
      F_1 = F0_1 + (1.0f - F0_1) * omv5;
      F_2 = F0_2 + (1.0f - F0_2) * omv5;

      spec_scalar = (D * G_V * G_L) / (4.0f * NdotV);
      spec0 = spec_scalar * F_0;
      spec1 = spec_scalar * F_1;
      spec2 = spec_scalar * F_2;

      const float nl_pi = NdotL * kCuJupInvPi;
      diff0 = (1.0f - F_0) * (1.0f - met) * alb0 * nl_pi;
      diff1 = (1.0f - F_1) * (1.0f - met) * alb1 * nl_pi;
      diff2 = (1.0f - F_2) * (1.0f - met) * alb2 * nl_pi;

      rad0 += (diff0 + spec0) * lrgb0;
      rad1 += (diff1 + spec1) * lrgb1;
      rad2 += (diff2 + spec2) * lrgb2;
    }

    const float out0 = exposure * rad0;
    const float out1 = exposure * rad1;
    const float out2 = exposure * rad2;

    if (P.write_rgb != 0) {
      out_rgb[b3 + 0u] = out0;
      out_rgb[b3 + 1u] = out1;
      out_rgb[b3 + 2u] = out2;
    }

    if (P.has_target == 0) {
      continue;
    }

    const float e0 = out0 - target_rgb[b3 + 0u];
    const float e1 = out1 - target_rgb[b3 + 1u];
    const float e2 = out2 - target_rgb[b3 + 2u];
    acc[0] += e0 * e0 + e1 * e1 + e2 * e2;
    acc[1] += 1.0f;

    const float drgb0 = 2.0f * e0;
    const float drgb1 = 2.0f * e1;
    const float drgb2 = 2.0f * e2;

    acc[2 + 14] += drgb0 * rad0 + drgb1 * rad1 + drgb2 * rad2;

    const float drad0 = drgb0 * exposure;
    const float drad1 = drgb1 * exposure;
    const float drad2 = drgb2 * exposure;

    float d_alb0 = 0.0f, d_alb1 = 0.0f, d_alb2 = 0.0f;
    float d_r = 0.0f;
    float d_met = 0.0f;
    float d_F0_0 = 0.0f, d_F0_1 = 0.0f, d_F0_2 = 0.0f;
    float d_Lx = 0.0f, d_Ly = 0.0f, d_Lz = 0.0f;

    acc[2 + 11] += drad0 * (env_diff0 + env_spec0);
    acc[2 + 12] += drad1 * (env_diff1 + env_spec1);
    acc[2 + 13] += drad2 * (env_diff2 + env_spec2);

    const float det0 = drad0 * env0;
    const float det1 = drad1 * env1;
    const float det2 = drad2 * env2;

    d_alb0 += det0 * (1.0f - met) * hemi;
    d_alb1 += det1 * (1.0f - met) * hemi;
    d_alb2 += det2 * (1.0f - met) * hemi;
    d_met -= (det0 * alb0 + det1 * alb1 + det2 * alb2) * hemi;

    const float d_spec_env_w = (det0 * f_env0 + det1 * f_env1 + det2 * f_env2) * hemi;
    d_r -= 0.7f * d_spec_env_w;

    const float env_f_scale = spec_env_w * hemi * (1.0f - omnv5);
    d_F0_0 += det0 * env_f_scale;
    d_F0_1 += det1 * env_f_scale;
    d_F0_2 += det2 * env_f_scale;

    if (raw_NdotL > 0.0f) {
      const float NdotL = raw_NdotL;
      const float nl_pi = NdotL * kCuJupInvPi;

      acc[2 + 8] += drad0 * (diff0 + spec0);
      acc[2 + 9] += drad1 * (diff1 + spec1);
      acc[2 + 10] += drad2 * (diff2 + spec2);

      const float db0 = drad0 * lrgb0;
      const float db1 = drad1 * lrgb1;
      const float db2 = drad2 * lrgb2;

      const float d_F0 = db0 * (spec_scalar - (1.0f - met) * alb0 * nl_pi);
      const float d_F1 = db1 * (spec_scalar - (1.0f - met) * alb1 * nl_pi);
      const float d_F2 = db2 * (spec_scalar - (1.0f - met) * alb2 * nl_pi);

      d_met -= (db0 * (1.0f - F_0) * alb0 + db1 * (1.0f - F_1) * alb1 + db2 * (1.0f - F_2) * alb2) * nl_pi;
      d_alb0 += db0 * (1.0f - F_0) * (1.0f - met) * nl_pi;
      d_alb1 += db1 * (1.0f - F_1) * (1.0f - met) * nl_pi;
      d_alb2 += db2 * (1.0f - F_2) * (1.0f - met) * nl_pi;

      float d_NdotL = (db0 * (1.0f - F_0) * alb0 + db1 * (1.0f - F_1) * alb1 + db2 * (1.0f - F_2) * alb2) *
                      (1.0f - met) * kCuJupInvPi;

      const float d_spec_scalar = db0 * F_0 + db1 * F_1 + db2 * F_2;

      d_F0_0 += d_F0 * (1.0f - omv5);
      d_F0_1 += d_F1 * (1.0f - omv5);
      d_F0_2 += d_F2 * (1.0f - omv5);

      const float d_omv5 = d_F0 * (1.0f - F0_0) + d_F1 * (1.0f - F0_1) + d_F2 * (1.0f - F0_2);
      const float d_VdotH = (raw_VdotH > 0.0f && raw_VdotH < 1.0f) ? (-5.0f * omv4 * d_omv5) : 0.0f;

      const float inv_4nv = 1.0f / (4.0f * NdotV);
      const float d_D = d_spec_scalar * (G_V * G_L) * inv_4nv;
      const float d_GV = d_spec_scalar * (D * G_L) * inv_4nv;
      const float d_GL = d_spec_scalar * (D * G_V) * inv_4nv;

      float d_alpha2 = d_D / (kCuJupPi * denom_d * denom_d);
      const float d_denom_d = -2.0f * d_D * D / denom_d;
      d_alpha2 += d_denom_d * NdotH * NdotH;
      const float d_NdotH = d_denom_d * 2.0f * NdotH * (alpha2 - 1.0f);
      d_r += d_alpha2 * 4.0f * r * r * r;

      float d_k = d_GV * (NdotV * (NdotV - 1.0f)) / (denom_gv * denom_gv);
      d_NdotL += d_GL * k_ggx / (denom_gl * denom_gl);
      d_k += d_GL * (NdotL * (NdotL - 1.0f)) / (denom_gl * denom_gl);
      d_r += d_k * 0.25f * (r + 1.0f);

      const float nh_g = (raw_NdotH > 0.0f) ? d_NdotH : 0.0f;
      const float dHx = nh_g * nx + d_VdotH * vx;
      const float dHy = nh_g * ny + d_VdotH * vy;
      const float dHz = nh_g * nz + d_VdotH * vz;
      if (h_len2 > 1e-10f) {
        const float dH_dot_H = dHx * Hx + dHy * Hy + dHz * Hz;
        d_Lx += h_inv * (dHx - dH_dot_H * Hx);
        d_Ly += h_inv * (dHy - dH_dot_H * Hy);
        d_Lz += h_inv * (dHz - dH_dot_H * Hz);
      }
      d_Lx += d_NdotL * nx;
      d_Ly += d_NdotL * ny;
      d_Lz += d_NdotL * nz;
    }

    const float d_f0_diel = (d_F0_0 + d_F0_1 + d_F0_2) * (1.0f - met);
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

    if (d_len2 > 1e-12f) {
      const float dL_dot_L = d_Lx * Lx + d_Ly * Ly + d_Lz * Lz;
      acc[2 + 5] += inv_d_len * (d_Lx - dL_dot_L * Lx);
      acc[2 + 6] += inv_d_len * (d_Ly - dL_dot_L * Ly);
      acc[2 + 7] += inv_d_len * (d_Lz - dL_dot_L * Lz);
    }
  }

  __shared__ float s_red[128 * 18];
  for (int j = 0; j < 18; ++j) {
    s_red[lid * 18u + uint32_t(j)] = acc[j];
  }
  __syncthreads();

  for (uint32_t s = 64u; s > 0u; s >>= 1u) {
    if (lid < s) {
      for (int j = 0; j < 18; ++j) {
        s_red[lid * 18u + uint32_t(j)] += s_red[(lid + s) * 18u + uint32_t(j)];
      }
    }
    __syncthreads();
  }

  if (lid == 0u) {
    for (int j = 0; j < 18; ++j) {
      out_partials[blockIdx.x * 18u + uint32_t(j)] = s_red[j];
    }
  }
}

/* ==================== JUPITER-02 CUDA KERNEL ==================== */

__global__ void cu_jupiter_nrc_query(const float *hash_table,
                                     const float *mlp_weights,
                                     const float *pos_xyz,
                                     const float *dir_xyz,
                                     const float *nrm_xyz,
                                     float *out_rgb,
                                     CuJupiterNrcParams P)
{
  const int32_t gid = int32_t(blockIdx.x * blockDim.x + threadIdx.x);
  if (gid >= P.num_queries) {
    return;
  }

  const size_t b3 = size_t(gid) * 3u;
  const float ux = cu_jup_clamp((pos_xyz[b3 + 0u] - P.bmin[0]) * P.inv_extent[0], 0.0f, 1.0f);
  const float uy = cu_jup_clamp((pos_xyz[b3 + 1u] - P.bmin[1]) * P.inv_extent[1], 0.0f, 1.0f);
  const float uz = cu_jup_clamp((pos_xyz[b3 + 2u] - P.bmin[2]) * P.inv_extent[2], 0.0f, 1.0f);

  float x_in[22];
  const uint32_t mask = uint32_t(P.hashmap_size - 1);
  for (int32_t lv = 0; lv < P.num_levels; ++lv) {
    const float res = float(P.level_res[lv]);
    const float gx = ux * res;
    const float gy = uy * res;
    const float gz = uz * res;
    const int32_t ix = int32_t(floorf(gx));
    const int32_t iy = int32_t(floorf(gy));
    const int32_t iz = int32_t(floorf(gz));
    const float fx = gx - float(ix);
    const float fy = gy - float(iy);
    const float fz = gz - float(iz);

    float f0 = 0.0f;
    float f1 = 0.0f;
    const uint32_t level_base = uint32_t(lv) * uint32_t(P.hashmap_size);
    for (int32_t dz = 0; dz < 2; ++dz) {
      const float wz = (dz == 0) ? (1.0f - fz) : fz;
      const uint32_t hz = uint32_t(iz + dz) * 805459861u;
      for (int32_t dy = 0; dy < 2; ++dy) {
        const float wyz = ((dy == 0) ? (1.0f - fy) : fy) * wz;
        const uint32_t hyz = (uint32_t(iy + dy) * 2654435761u) ^ hz;
        for (int32_t dx = 0; dx < 2; ++dx) {
          const float w = ((dx == 0) ? (1.0f - fx) : fx) * wyz;
          const uint32_t h = (uint32_t(ix + dx) * 1u) ^ hyz;
          const size_t idx = size_t(level_base + (h & mask)) * 2u;
          f0 += w * hash_table[idx + 0u];
          f1 += w * hash_table[idx + 1u];
        }
      }
    }
    x_in[lv * 2 + 0] = f0;
    x_in[lv * 2 + 1] = f1;
  }

  const int32_t base_aux = P.num_levels * 2;
  x_in[base_aux + 0] = dir_xyz[b3 + 0u];
  x_in[base_aux + 1] = dir_xyz[b3 + 1u];
  x_in[base_aux + 2] = dir_xyz[b3 + 2u];
  x_in[base_aux + 3] = nrm_xyz[b3 + 0u];
  x_in[base_aux + 4] = nrm_xyz[b3 + 1u];
  x_in[base_aux + 5] = nrm_xyz[b3 + 2u];

  const int32_t H = P.hidden_dim;
  const int32_t D = P.in_dim;
  float h0[32];
  for (int32_t j = 0; j < H; ++j) {
    float s = mlp_weights[P.off_b0 + j];
    const int32_t row = j * D;
    for (int32_t k = 0; k < D; ++k) {
      s += mlp_weights[row + k] * x_in[k];
    }
    h0[j] = fmaxf(s, 0.0f);
  }

  float h1[32];
  for (int32_t j = 0; j < H; ++j) {
    float s = mlp_weights[P.off_b1 + j];
    const int32_t row = P.off_w1 + j * H;
    for (int32_t k = 0; k < H; ++k) {
      s += mlp_weights[row + k] * h0[k];
    }
    h1[j] = fmaxf(s, 0.0f);
  }

  for (int32_t c = 0; c < 3; ++c) {
    float s = mlp_weights[P.off_b2 + c];
    const int32_t row = P.off_w2 + c * H;
    for (int32_t k = 0; k < H; ++k) {
      s += mlp_weights[row + k] * h1[k];
    }
    out_rgb[b3 + size_t(c)] = cu_jup_softplus(s);
  }
}

/* ==================== JUPITER-03 CUDA KERNEL ==================== */

__global__ void cu_jupiter_splat_render(const CuJupiterProjSurfel *surfels,
                                        const int32_t *tile_offsets,
                                        const int32_t *tile_indices,
                                        int32_t width,
                                        int32_t height,
                                        int32_t tiles_x,
                                        int32_t write_depth,
                                        float *out_rgb,
                                        float *out_depth)
{
  const int32_t x = int32_t(blockIdx.x * blockDim.x + threadIdx.x);
  const int32_t y = int32_t(blockIdx.y * blockDim.y + threadIdx.y);
  if (x >= width || y >= height) {
    return;
  }

  const int32_t tile_id = (y >> 4) * tiles_x + (x >> 4);
  const int32_t beg = tile_offsets[tile_id];
  const int32_t end = tile_offsets[tile_id + 1];

  const float fx = float(x) + 0.5f;
  const float fy = float(y) + 0.5f;
  float T = 1.0f;
  float acc_r = 0.0f;
  float acc_g = 0.0f;
  float acc_b = 0.0f;
  float acc_d = 0.0f;
  float acc_w = 0.0f;

  for (int32_t k = beg; k < end; ++k) {
    const CuJupiterProjSurfel s = surfels[tile_indices[k]];
    const float dx = fx - s.px;
    const float dy = fy - s.py;
    const float power = 0.5f * (s.conic_xx * dx * dx + 2.0f * s.conic_xy * dx * dy + s.conic_yy * dy * dy);
    if (power > 4.0f) {
      continue;
    }
    const float alpha = fminf(0.99f, s.opacity * expf(-power));
    if (alpha < (1.0f / 255.0f)) {
      continue;
    }
    const float w = T * alpha;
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

  const size_t pix = size_t(y) * size_t(width) + size_t(x);
  out_rgb[pix * 3u + 0u] = acc_r;
  out_rgb[pix * 3u + 1u] = acc_g;
  out_rgb[pix * 3u + 2u] = acc_b;
  if (write_depth != 0 && out_depth) {
    out_depth[pix] = (acc_w > 1e-6f) ? (acc_d / acc_w) : 0.0f;
  }
}

/* ==================== CUDA POOL + HOST SPLAT PROJECTION ==================== */

struct JupiterCudaPool {
  struct Entry {
    void *ptr = nullptr;
    size_t cap = 0;
  };
  struct LeaseInfo {
    int dev = 0;
    size_t cap = 0;
  };
  struct DevPool {
    std::vector<Entry> free_list;
    size_t bytes = 0;
  };
  std::mutex mtx;
  std::unordered_map<int, DevPool> by_dev;
  std::unordered_map<void *, LeaseInfo> leased;
  static constexpr size_t kMaxBytes = 256ULL * 1024ULL * 1024ULL;

  void *acquire(size_t req)
  {
    int dev = 0;
    if (cudaGetDevice(&dev) != cudaSuccess) {
      return nullptr;
    }
    const size_t sz = std::max<size_t>(req, 256u);
    std::lock_guard<std::mutex> lk(mtx);
    DevPool &dp = by_dev[dev];
    size_t best_i = SIZE_MAX;
    size_t best_c = SIZE_MAX;
    for (size_t i = 0; i < dp.free_list.size(); ++i) {
      if (dp.free_list[i].cap >= sz && dp.free_list[i].cap <= sz * 2 && dp.free_list[i].cap < best_c) {
        best_c = dp.free_list[i].cap;
        best_i = i;
      }
    }
    if (best_i != SIZE_MAX) {
      void *p = dp.free_list[best_i].ptr;
      const size_t actual_cap = dp.free_list[best_i].cap;
      dp.bytes -= actual_cap;
      dp.free_list[best_i] = dp.free_list.back();
      dp.free_list.pop_back();
      leased[p] = {dev, actual_cap};
      return p;
    }
    void *p = nullptr;
    if (cudaMalloc(&p, sz) != cudaSuccess) {
      return nullptr;
    }
    try {
      leased[p] = {dev, sz};
    }
    catch (...) {
      cudaFree(p);
      return nullptr;
    }
    return p;
  }

  void release(void *p, size_t req) noexcept
  {
    if (!p) {
      return;
    }
    try {
      std::lock_guard<std::mutex> lk(mtx);
      int dev = 0;
      size_t sz = std::max<size_t>(req, 256u);
      auto lit = leased.find(p);
      if (lit != leased.end()) {
        dev = lit->second.dev;
        sz = lit->second.cap;
        leased.erase(lit);
      }
      else if (cudaGetDevice(&dev) != cudaSuccess) {
        cudaFree(p);
        return;
      }
      if (sz > kMaxBytes / 2) {
        cudaFree(p);
        return;
      }
      DevPool &dp = by_dev[dev];
      while (!dp.free_list.empty() && dp.bytes + sz > kMaxBytes) {
        cudaFree(dp.free_list.front().ptr);
        dp.bytes -= dp.free_list.front().cap;
        dp.free_list.erase(dp.free_list.begin());
      }
      dp.free_list.push_back({p, sz});
      dp.bytes += sz;
    }
    catch (...) {
      cudaFree(p);
    }
  }

  /* Leave process teardown CUDA-free (NVIDIA runtime destruction rule P0-07). */
  ~JupiterCudaPool() = default;
};

static JupiterCudaPool &jupiter_cuda_pool()
{
  static JupiterCudaPool pool;
  return pool;
}

struct JupiterCudaScopedBuf {
  void *ptr = nullptr;
  size_t req = 0;

  explicit JupiterCudaScopedBuf(size_t bytes) : ptr(jupiter_cuda_pool().acquire(bytes)), req(bytes)
  {
  }
  ~JupiterCudaScopedBuf()
  {
    jupiter_cuda_pool().release(ptr, req);
  }
  JupiterCudaScopedBuf(const JupiterCudaScopedBuf &) = delete;
  JupiterCudaScopedBuf &operator=(const JupiterCudaScopedBuf &) = delete;
};

static inline float host_clampf(float v, float lo, float hi)
{
  return v < lo ? lo : (v > hi ? hi : v);
}

static inline void host_norm3(const float in[3], float out[3])
{
  const float len2 = in[0] * in[0] + in[1] * in[1] + in[2] * in[2];
  if (len2 > 1e-12f) {
    const float inv = 1.0f / std::sqrt(len2);
    out[0] = in[0] * inv;
    out[1] = in[1] * inv;
    out[2] = in[2] * inv;
  }
  else {
    out[0] = 0.0f;
    out[1] = 0.0f;
    out[2] = 1.0f;
  }
}

static inline void host_shade_surfel_pbr(const AngeloJupiterSurfel &s,
                                         const float cam_pos[3],
                                         const float L[3],
                                         const float light_rgb[3],
                                         const float env_rgb[3],
                                         float out_rgb[3])
{
  float N[3];
  host_norm3(s.normal, N);
  float v_raw[3] = {cam_pos[0] - s.pos[0], cam_pos[1] - s.pos[1], cam_pos[2] - s.pos[2]};
  float V[3];
  host_norm3(v_raw, V);

  const float r = host_clampf(s.roughness, 0.04f, 0.99f);
  const float met = host_clampf(s.metallic, 0.0f, 1.0f);
  const float NdotV = std::max(N[0] * V[0] + N[1] * V[1] + N[2] * V[2], 1e-4f);
  const float hemi = 0.5f + 0.5f * N[2];
  const float omnv = 1.0f - NdotV;
  const float omnv2 = omnv * omnv;
  const float omnv5 = omnv2 * omnv2 * omnv;
  const float spec_env_w = 1.0f - 0.7f * r;

  float F0[3];
  for (int c = 0; c < 3; ++c) {
    F0[c] = 0.04f * (1.0f - met) + s.albedo[c] * met;
    const float env_diff = (1.0f - met) * s.albedo[c] * hemi;
    const float f_env = F0[c] + (1.0f - F0[c]) * omnv5;
    const float env_spec = f_env * spec_env_w * hemi;
    out_rgb[c] = (env_diff + env_spec) * env_rgb[c];
  }

  const float NdotL = N[0] * L[0] + N[1] * L[1] + N[2] * L[2];
  if (NdotL > 0.0f) {
    float H_raw[3] = {V[0] + L[0], V[1] + L[1], V[2] + L[2]};
    float H[3];
    host_norm3(H_raw, H);
    const float NdotH = std::max(N[0] * H[0] + N[1] * H[1] + N[2] * H[2], 0.0f);
    const float VdotH = host_clampf(V[0] * H[0] + V[1] * H[1] + V[2] * H[2], 0.0f, 1.0f);
    const float alpha = r * r;
    const float alpha2 = alpha * alpha;
    const float denom_d = NdotH * NdotH * (alpha2 - 1.0f) + 1.0f;
    const float D = alpha2 / (kCuJupPi * denom_d * denom_d);
    const float k_ggx = 0.125f * (r + 1.0f) * (r + 1.0f);
    const float G_V = NdotV / (NdotV * (1.0f - k_ggx) + k_ggx);
    const float G_L = NdotL / (NdotL * (1.0f - k_ggx) + k_ggx);
    const float spec_scalar = (D * G_V * G_L) / (4.0f * NdotV);
    const float omv = 1.0f - VdotH;
    const float omv2 = omv * omv;
    const float omv5 = omv2 * omv2 * omv;
    const float nl_pi = NdotL * kCuJupInvPi;
    for (int c = 0; c < 3; ++c) {
      const float F = F0[c] + (1.0f - F0[c]) * omv5;
      const float spec = spec_scalar * F;
      const float diff = (1.0f - F) * (1.0f - met) * s.albedo[c] * nl_pi;
      out_rgb[c] += (diff + spec) * light_rgb[c];
    }
  }
}

struct CuProjectedSortItem {
  CuJupiterProjSurfel s;
  int32_t min_tx;
  int32_t max_tx;
  int32_t min_ty;
  int32_t max_ty;
  int32_t orig_idx;
};

static bool cu_project_and_bin_surfels(const AngeloJupiterSurfel *surfels,
                                       int32_t num_surfels,
                                       const float cam_pos[3],
                                       const float cam_fwd_in[3],
                                       const float cam_right_in[3],
                                       const float cam_up_in[3],
                                       float tan_half_fov_x,
                                       float tan_half_fov_y,
                                       const float light_dir_in[3],
                                       const float light_rgb[3],
                                       const float env_rgb[3],
                                       int32_t width,
                                       int32_t height,
                                       std::vector<CuJupiterProjSurfel> &out_proj,
                                       std::vector<int32_t> &out_tile_offsets,
                                       std::vector<int32_t> &out_tile_indices)
{
  out_proj.clear();
  out_tile_indices.clear();
  if (width <= 0 || height <= 0 || num_surfels < 0) {
    return false;
  }
  const int64_t tx64 = (int64_t(width) + 15LL) / 16LL;
  const int64_t ty64 = (int64_t(height) + 15LL) / 16LL;
  if (tx64 <= 0 || ty64 <= 0 || tx64 > 65536LL || ty64 > 65536LL || tx64 * ty64 > 16777216LL) {
    return false;
  }
  const int32_t tiles_x = int32_t(tx64);
  const int32_t tiles_y = int32_t(ty64);
  const int32_t num_tiles = int32_t(tx64 * ty64);
  out_tile_offsets.assign(size_t(num_tiles + 1), 0);

  if (num_surfels == 0) {
    return true;
  }

  float cam_fwd[3], cam_right[3], cam_up[3], L[3];
  host_norm3(cam_fwd_in, cam_fwd);
  host_norm3(cam_right_in, cam_right);
  host_norm3(cam_up_in, cam_up);
  host_norm3(light_dir_in, L);

  const float thx = std::max(tan_half_fov_x, 1e-4f);
  const float thy = std::max(tan_half_fov_y, 1e-4f);
  const float fx = 0.5f * float(width) / thx;
  const float fy = 0.5f * float(height) / thy;

  std::vector<CuProjectedSortItem> items;
  items.reserve(size_t(num_surfels));

  for (int32_t i = 0; i < num_surfels; ++i) {
    const AngeloJupiterSurfel &s = surfels[i];
    if (!std::isfinite(s.opacity) || !(s.opacity > 1e-4f) ||
        !std::isfinite(s.pos[0]) || !std::isfinite(s.pos[1]) || !std::isfinite(s.pos[2]) ||
        !std::isfinite(s.normal[0]) || !std::isfinite(s.normal[1]) || !std::isfinite(s.normal[2]) ||
        !std::isfinite(s.scale[0]) || !std::isfinite(s.scale[1]))
    {
      continue;
    }
    const float rx = s.pos[0] - cam_pos[0];
    const float ry = s.pos[1] - cam_pos[1];
    const float rz = s.pos[2] - cam_pos[2];
    const float z = rx * cam_fwd[0] + ry * cam_fwd[1] + rz * cam_fwd[2];
    if (!std::isfinite(z) || !(z > 1e-4f)) {
      continue;
    }
    const float cx = rx * cam_right[0] + ry * cam_right[1] + rz * cam_right[2];
    const float cy = rx * cam_up[0] + ry * cam_up[1] + rz * cam_up[2];
    const float inv_z = 1.0f / z;
    const float px = (0.5f * (cx * inv_z / thx) + 0.5f) * float(width);
    const float py = (0.5f - 0.5f * (cy * inv_z / thy)) * float(height);
    if (!std::isfinite(px) || !std::isfinite(py)) {
      continue;
    }

    float N[3];
    host_norm3(s.normal, N);
    const float sign = (N[2] >= 0.0f) ? 1.0f : -1.0f;
    const float a = -1.0f / (sign + N[2]);
    const float b = N[0] * N[1] * a;
    const float Tx = 1.0f + sign * N[0] * N[0] * a;
    const float Ty = sign * b;
    const float Tz = -sign * N[0];
    const float Bx = b;
    const float By = sign + N[1] * N[1] * a;
    const float Bz = -N[1];

    const float s0 = std::max(s.scale[0], 1e-5f);
    const float s1 = std::max(s.scale[1], 1e-5f);
    const float a0x = s0 * Tx, a0y = s0 * Ty, a0z = s0 * Tz;
    const float a1x = s1 * Bx, a1y = s1 * By, a1z = s1 * Bz;

    const float a0_cx = a0x * cam_right[0] + a0y * cam_right[1] + a0z * cam_right[2];
    const float a0_cy = a0x * cam_up[0] + a0y * cam_up[1] + a0z * cam_up[2];
    const float a0_cz = a0x * cam_fwd[0] + a0y * cam_fwd[1] + a0z * cam_fwd[2];

    const float a1_cx = a1x * cam_right[0] + a1y * cam_right[1] + a1z * cam_right[2];
    const float a1_cy = a1x * cam_up[0] + a1y * cam_up[1] + a1z * cam_up[2];
    const float a1_cz = a1x * cam_fwd[0] + a1y * cam_fwd[1] + a1z * cam_fwd[2];

    const double inv_z_d = 1.0 / double(z);
    const double inv_z2_d = inv_z_d * inv_z_d;
    const double ux = double(fx) * inv_z_d * double(a0_cx) - double(fx) * double(cx) * inv_z2_d * double(a0_cz);
    const double uy = -double(fy) * inv_z_d * double(a0_cy) + double(fy) * double(cy) * inv_z2_d * double(a0_cz);
    const double vx = double(fx) * inv_z_d * double(a1_cx) - double(fx) * double(cx) * inv_z2_d * double(a1_cz);
    const double vy = -double(fy) * inv_z_d * double(a1_cy) + double(fy) * double(cy) * inv_z2_d * double(a1_cz);

    const double cov_xx = ux * ux + vx * vx + 0.3;
    const double cov_xy = ux * uy + vx * vy;
    const double cov_yy = uy * uy + vy * vy + 0.3;
    const double cross_uv = ux * vy - uy * vx;
    const double det = cross_uv * cross_uv + 0.3 * (ux * ux + uy * uy + vx * vx + vy * vy) + 0.09;
    if (!std::isfinite(det) || !(det > 1e-8)) {
      continue;
    }
    const double inv_det = 1.0 / det;
    const double rx_px = std::sqrt(8.0 * std::max(cov_xx, 0.3));
    const double ry_px = std::sqrt(8.0 * std::max(cov_yy, 0.3));
    if (!std::isfinite(rx_px) || !std::isfinite(ry_px)) {
      continue;
    }

    const double bx0 = std::floor(double(px) - rx_px);
    const double bx1 = std::ceil(double(px) + rx_px);
    const double by0 = std::floor(double(py) - ry_px);
    const double by1 = std::ceil(double(py) + ry_px);
    if (bx1 < 0.0 || bx0 >= double(width) || by1 < 0.0 || by0 >= double(height)) {
      continue;
    }
    const int32_t min_x = int32_t(std::max(0.0, std::min(bx0, double(width - 1))));
    const int32_t max_x = int32_t(std::max(0.0, std::min(bx1, double(width - 1))));
    const int32_t min_y = int32_t(std::max(0.0, std::min(by0, double(height - 1))));
    const int32_t max_y = int32_t(std::max(0.0, std::min(by1, double(height - 1))));

    CuProjectedSortItem it{};
    it.s.px = px;
    it.s.py = py;
    it.s.z = z;
    it.s.conic_xx = float(cov_yy * inv_det);
    it.s.conic_xy = float(-cov_xy * inv_det);
    it.s.conic_yy = float(cov_xx * inv_det);
    float rgb[3];
    host_shade_surfel_pbr(s, cam_pos, L, light_rgb, env_rgb, rgb);
    it.s.r = std::isfinite(rgb[0]) ? rgb[0] : 0.0f;
    it.s.g = std::isfinite(rgb[1]) ? rgb[1] : 0.0f;
    it.s.b = std::isfinite(rgb[2]) ? rgb[2] : 0.0f;
    it.s.opacity = host_clampf(s.opacity, 0.0f, 1.0f);
    it.s.pad0 = 0.0f;
    it.s.pad1 = 0.0f;
    it.min_tx = std::max<int32_t>(0, min_x >> 4);
    it.max_tx = std::min<int32_t>(tiles_x - 1, max_x >> 4);
    it.min_ty = std::max<int32_t>(0, min_y >> 4);
    it.max_ty = std::min<int32_t>(tiles_y - 1, max_y >> 4);
    it.orig_idx = i;
    items.push_back(it);
  }

  std::sort(items.begin(), items.end(), [](const CuProjectedSortItem &a, const CuProjectedSortItem &b) {
    if (a.s.z != b.s.z) {
      return a.s.z < b.s.z;
    }
    return a.orig_idx < b.orig_idx;
  });

  const int32_t n_vis = int32_t(items.size());
  out_proj.resize(size_t(n_vis));
  std::vector<uint64_t> counts(size_t(num_tiles), 0ULL);
  for (int32_t i = 0; i < n_vis; ++i) {
    out_proj[size_t(i)] = items[size_t(i)].s;
    for (int32_t ty = items[size_t(i)].min_ty; ty <= items[size_t(i)].max_ty; ++ty) {
      const size_t row = size_t(ty) * size_t(tiles_x);
      for (int32_t tx = items[size_t(i)].min_tx; tx <= items[size_t(i)].max_tx; ++tx) {
        counts[row + size_t(tx)] += 1ULL;
      }
    }
  }

  constexpr uint64_t kMaxTileRefs = 64ULL * 1024ULL * 1024ULL;
  uint64_t total_refs64 = 0ULL;
  for (int32_t t = 0; t < num_tiles; ++t) {
    if (total_refs64 > kMaxTileRefs || counts[size_t(t)] > kMaxTileRefs - total_refs64) {
      out_proj.clear();
      out_tile_offsets.clear();
      return false;
    }
    out_tile_offsets[size_t(t)] = int32_t(total_refs64);
    total_refs64 += counts[size_t(t)];
  }
  out_tile_offsets[size_t(num_tiles)] = int32_t(total_refs64);

  out_tile_indices.resize(size_t(std::max<uint64_t>(total_refs64, 1ULL)));
  std::vector<int32_t> cursor(out_tile_offsets.begin(), out_tile_offsets.begin() + num_tiles);
  for (int32_t i = 0; i < n_vis; ++i) {
    for (int32_t ty = items[size_t(i)].min_ty; ty <= items[size_t(i)].max_ty; ++ty) {
      const size_t row = size_t(ty) * size_t(tiles_x);
      for (int32_t tx = items[size_t(i)].min_tx; tx <= items[size_t(i)].max_tx; ++tx) {
        const size_t t = row + size_t(tx);
        out_tile_indices[size_t(cursor[t]++)] = i;
      }
    }
  }
  return true;
}

}  // namespace

extern "C" {

int32_t angelo_jupiter_cuda_render_available(void)
{
  int32_t count = 0;
  if (cudaGetDeviceCount(&count) != cudaSuccess || count <= 0) {
    return 0;
  }
  return 1;
}

int32_t angelo_jupiter_cuda_photon_adjoint_eval(const float *gbuf_pos_xyz,
                                                const float *gbuf_nrm_xyz,
                                                const float *gbuf_view_xyz,
                                                const float *gbuf_mask,
                                                const float *target_rgb,
                                                int32_t num_pixels,
                                                const float params[16],
                                                float *out_rendered_rgb,
                                                float *out_loss,
                                                float out_grads[16])
{
  (void)gbuf_pos_xyz;
  if (!angelo_jupiter_cuda_render_available()) {
    return -20;
  }
  if (!gbuf_nrm_xyz || !gbuf_view_xyz || !params || num_pixels <= 0) {
    return -1;
  }

  const size_t n_pix = size_t(num_pixels);
  const size_t vec3_bytes = n_pix * 3u * sizeof(float);
  const size_t mask_bytes = gbuf_mask ? (n_pix * sizeof(float)) : 64u;
  const size_t tgt_bytes = target_rgb ? vec3_bytes : 64u;
  const size_t out_rgb_bytes = out_rendered_rgb ? vec3_bytes : 64u;

  const uint32_t blk_size = 128u;
  const uint32_t num_blocks = std::min<uint32_t>((uint32_t(num_pixels) + blk_size - 1u) / blk_size, 1024u);
  const size_t part_bytes = size_t(num_blocks) * 18u * sizeof(float);

  JupiterCudaScopedBuf d_nrm(vec3_bytes);
  JupiterCudaScopedBuf d_view(vec3_bytes);
  JupiterCudaScopedBuf d_mask(mask_bytes);
  JupiterCudaScopedBuf d_tgt(tgt_bytes);
  JupiterCudaScopedBuf d_out(out_rgb_bytes);
  JupiterCudaScopedBuf d_part(part_bytes);
  if (!d_nrm.ptr || !d_view.ptr || !d_mask.ptr || !d_tgt.ptr || !d_out.ptr || !d_part.ptr) {
    return -21;
  }

  bool ok = (cudaMemcpy(d_nrm.ptr, gbuf_nrm_xyz, vec3_bytes, cudaMemcpyHostToDevice) == cudaSuccess) &&
            (cudaMemcpy(d_view.ptr, gbuf_view_xyz, vec3_bytes, cudaMemcpyHostToDevice) == cudaSuccess);
  if (ok && gbuf_mask) {
    ok = (cudaMemcpy(d_mask.ptr, gbuf_mask, n_pix * sizeof(float), cudaMemcpyHostToDevice) == cudaSuccess);
  }
  if (ok && target_rgb) {
    ok = (cudaMemcpy(d_tgt.ptr, target_rgb, vec3_bytes, cudaMemcpyHostToDevice) == cudaSuccess);
  }

  if (ok) {
    CuJupiterAdjointParams P{};
    std::memcpy(P.p, params, 16u * sizeof(float));
    P.num_pixels = num_pixels;
    P.has_mask = gbuf_mask ? 1 : 0;
    P.has_target = target_rgb ? 1 : 0;
    P.write_rgb = out_rendered_rgb ? 1 : 0;

    cu_jupiter_photon_adjoint_eval<<<num_blocks, blk_size>>>(
        static_cast<const float *>(d_nrm.ptr),
        static_cast<const float *>(d_view.ptr),
        static_cast<const float *>(d_mask.ptr),
        static_cast<const float *>(d_tgt.ptr),
        static_cast<float *>(d_out.ptr),
        static_cast<float *>(d_part.ptr),
        P);
    ok = (cudaGetLastError() == cudaSuccess && cudaDeviceSynchronize() == cudaSuccess);
  }

  if (ok && out_rendered_rgb) {
    ok = (cudaMemcpy(out_rendered_rgb, d_out.ptr, vec3_bytes, cudaMemcpyDeviceToHost) == cudaSuccess);
  }

  if (ok && target_rgb) {
    std::vector<float> parts(size_t(num_blocks) * 18u, 0.0f);
    ok = (cudaMemcpy(parts.data(), d_part.ptr, part_bytes, cudaMemcpyDeviceToHost) == cudaSuccess);
    if (ok) {
      double sum[18];
      for (int j = 0; j < 18; ++j) {
        sum[j] = 0.0;
      }
      for (uint32_t g = 0; g < num_blocks; ++g) {
        for (int j = 0; j < 18; ++j) {
          sum[j] += double(parts[size_t(g) * 18u + size_t(j)]);
        }
      }
      if (sum[1] > 0.5) {
        const double inv_3n = 1.0 / (3.0 * sum[1]);
        if (out_loss) {
          *out_loss = float(sum[0] * inv_3n);
        }
        if (out_grads) {
          for (int k = 0; k < 16; ++k) {
            out_grads[k] = float(sum[2 + k] * inv_3n);
          }
        }
      }
      else {
        if (out_loss) {
          *out_loss = 0.0f;
        }
        if (out_grads) {
          std::memset(out_grads, 0, 16u * sizeof(float));
        }
      }
    }
  }
  else if (ok) {
    if (out_loss) {
      *out_loss = 0.0f;
    }
    if (out_grads) {
      std::memset(out_grads, 0, 16u * sizeof(float));
    }
  }

  return ok ? ANGELO_GPUSIM_BACKEND_CUDA : -23;
}

int32_t angelo_jupiter_cuda_nrc_query(const float *hash_table,
                                      int32_t num_levels,
                                      int32_t hashmap_size,
                                      const float bmin[3],
                                      const float inv_extent[3],
                                      const float *w0,
                                      const float *b0,
                                      const float *w1,
                                      const float *b1,
                                      const float *w2,
                                      const float *b2,
                                      int32_t hidden_dim,
                                      const float *pos_xyz,
                                      const float *dir_xyz,
                                      const float *nrm_xyz,
                                      int32_t num_queries,
                                      float *out_rgb)
{
  if (!angelo_jupiter_cuda_render_available()) {
    return -20;
  }
  if (!hash_table || !bmin || !inv_extent || !w0 || !b0 || !w1 || !b1 || !w2 || !b2 || !pos_xyz ||
      !dir_xyz || !nrm_xyz || !out_rgb || num_queries <= 0 || num_levels < 2 || num_levels > 8 ||
      hashmap_size < 256 || hashmap_size > 65536 || (hashmap_size & (hashmap_size - 1)) != 0 ||
      (hidden_dim != 16 && hidden_dim != 32))
  {
    return -1;
  }

  const int32_t in_dim = num_levels * 2 + 6;
  const size_t hash_bytes = size_t(num_levels) * size_t(hashmap_size) * 2u * sizeof(float);
  const int32_t sz_w0 = hidden_dim * in_dim;
  const int32_t sz_b0 = hidden_dim;
  const int32_t sz_w1 = hidden_dim * hidden_dim;
  const int32_t sz_b1 = hidden_dim;
  const int32_t sz_w2 = 3 * hidden_dim;
  const int32_t sz_b2 = 3;
  const int32_t total_w = sz_w0 + sz_b0 + sz_w1 + sz_b1 + sz_w2 + sz_b2;
  const size_t w_bytes = size_t(total_w) * sizeof(float);
  const size_t q_bytes = size_t(num_queries) * 3u * sizeof(float);

  std::vector<float> packed_w(static_cast<size_t>(total_w));
  int32_t off = 0;
  std::memcpy(packed_w.data() + off, w0, size_t(sz_w0) * sizeof(float));
  off += sz_w0;
  const int32_t off_b0 = off;
  std::memcpy(packed_w.data() + off, b0, size_t(sz_b0) * sizeof(float));
  off += sz_b0;
  const int32_t off_w1 = off;
  std::memcpy(packed_w.data() + off, w1, size_t(sz_w1) * sizeof(float));
  off += sz_w1;
  const int32_t off_b1 = off;
  std::memcpy(packed_w.data() + off, b1, size_t(sz_b1) * sizeof(float));
  off += sz_b1;
  const int32_t off_w2 = off;
  std::memcpy(packed_w.data() + off, w2, size_t(sz_w2) * sizeof(float));
  off += sz_w2;
  const int32_t off_b2 = off;
  std::memcpy(packed_w.data() + off, b2, size_t(sz_b2) * sizeof(float));

  JupiterCudaScopedBuf d_hash(hash_bytes);
  JupiterCudaScopedBuf d_w(w_bytes);
  JupiterCudaScopedBuf d_pos(q_bytes);
  JupiterCudaScopedBuf d_dir(q_bytes);
  JupiterCudaScopedBuf d_nrm(q_bytes);
  JupiterCudaScopedBuf d_out(q_bytes);
  if (!d_hash.ptr || !d_w.ptr || !d_pos.ptr || !d_dir.ptr || !d_nrm.ptr || !d_out.ptr) {
    return -21;
  }

  bool ok = (cudaMemcpy(d_hash.ptr, hash_table, hash_bytes, cudaMemcpyHostToDevice) == cudaSuccess) &&
            (cudaMemcpy(d_w.ptr, packed_w.data(), w_bytes, cudaMemcpyHostToDevice) == cudaSuccess) &&
            (cudaMemcpy(d_pos.ptr, pos_xyz, q_bytes, cudaMemcpyHostToDevice) == cudaSuccess) &&
            (cudaMemcpy(d_dir.ptr, dir_xyz, q_bytes, cudaMemcpyHostToDevice) == cudaSuccess) &&
            (cudaMemcpy(d_nrm.ptr, nrm_xyz, q_bytes, cudaMemcpyHostToDevice) == cudaSuccess);

  if (ok) {
    CuJupiterNrcParams P{};
    P.num_levels = num_levels;
    P.hashmap_size = hashmap_size;
    P.hidden_dim = hidden_dim;
    P.in_dim = in_dim;
    P.num_queries = num_queries;
    P.off_b0 = off_b0;
    P.off_w1 = off_w1;
    P.off_b1 = off_b1;
    P.off_w2 = off_w2;
    P.off_b2 = off_b2;
    for (int a = 0; a < 3; ++a) {
      P.bmin[a] = bmin[a];
      P.inv_extent[a] = inv_extent[a];
    }
    for (int l = 0; l < 8; ++l) {
      if (l < num_levels) {
        const float t = float(l) / float(std::max(1, num_levels - 1));
        P.level_res[l] = int32_t(std::floor(4.0f * std::exp2(5.0f * t) + 1e-4f));
      }
      else {
        P.level_res[l] = 4;
      }
    }

    const uint32_t blk = 128u;
    const uint32_t grd = (uint32_t(num_queries) + blk - 1u) / blk;
    cu_jupiter_nrc_query<<<grd, blk>>>(static_cast<const float *>(d_hash.ptr),
                                       static_cast<const float *>(d_w.ptr),
                                       static_cast<const float *>(d_pos.ptr),
                                       static_cast<const float *>(d_dir.ptr),
                                       static_cast<const float *>(d_nrm.ptr),
                                       static_cast<float *>(d_out.ptr),
                                       P);
    ok = (cudaGetLastError() == cudaSuccess && cudaDeviceSynchronize() == cudaSuccess &&
          cudaMemcpy(out_rgb, d_out.ptr, q_bytes, cudaMemcpyDeviceToHost) == cudaSuccess);
  }

  return ok ? ANGELO_GPUSIM_BACKEND_CUDA : -23;
}

int32_t angelo_jupiter_cuda_splat_render(const AngeloJupiterSurfel *surfels,
                                         int32_t num_surfels,
                                         const float cam_pos[3],
                                         const float cam_fwd[3],
                                         const float cam_right[3],
                                         const float cam_up[3],
                                         float tan_half_fov_x,
                                         float tan_half_fov_y,
                                         const float light_dir[3],
                                         const float light_rgb[3],
                                         const float env_rgb[3],
                                         int32_t width,
                                         int32_t height,
                                         float *out_rgb,
                                         float *out_depth)
{
  if (!angelo_jupiter_cuda_render_available()) {
    return -20;
  }
  if (!cam_pos || !cam_fwd || !cam_right || !cam_up || !light_dir || !light_rgb || !env_rgb ||
      !out_rgb || width <= 0 || height <= 0 || num_surfels < 0)
  {
    return -1;
  }

  const int64_t total_pix64 = int64_t(width) * int64_t(height);
  if (total_pix64 <= 0 || total_pix64 > 67108864LL) {
    return -1;
  }
  const size_t total_pix = size_t(total_pix64);
  if (num_surfels == 0 || !surfels) {
    std::memset(out_rgb, 0, total_pix * 3u * sizeof(float));
    if (out_depth) {
      std::memset(out_depth, 0, total_pix * sizeof(float));
    }
    return ANGELO_GPUSIM_BACKEND_CUDA;
  }

  std::vector<CuJupiterProjSurfel> proj;
  std::vector<int32_t> tile_offsets;
  std::vector<int32_t> tile_indices;
  try {
    if (!cu_project_and_bin_surfels(surfels,
                                    num_surfels,
                                    cam_pos,
                                    cam_fwd,
                                    cam_right,
                                    cam_up,
                                    tan_half_fov_x,
                                    tan_half_fov_y,
                                    light_dir,
                                    light_rgb,
                                    env_rgb,
                                    width,
                                    height,
                                    proj,
                                    tile_offsets,
                                    tile_indices))
    {
      return -21;
    }
  }
  catch (...) {
    return -21;
  }

  if (proj.empty()) {
    std::memset(out_rgb, 0, total_pix * 3u * sizeof(float));
    if (out_depth) {
      std::memset(out_depth, 0, total_pix * sizeof(float));
    }
    return ANGELO_GPUSIM_BACKEND_CUDA;
  }

  const size_t proj_bytes = proj.size() * sizeof(CuJupiterProjSurfel);
  const size_t off_bytes = tile_offsets.size() * sizeof(int32_t);
  const size_t idx_bytes = tile_indices.size() * sizeof(int32_t);
  const size_t rgb_bytes = total_pix * 3u * sizeof(float);
  const size_t dep_bytes = out_depth ? (total_pix * sizeof(float)) : 64u;

  JupiterCudaScopedBuf d_proj(proj_bytes);
  JupiterCudaScopedBuf d_off(off_bytes);
  JupiterCudaScopedBuf d_idx(idx_bytes);
  JupiterCudaScopedBuf d_rgb(rgb_bytes);
  JupiterCudaScopedBuf d_dep(dep_bytes);
  if (!d_proj.ptr || !d_off.ptr || !d_idx.ptr || !d_rgb.ptr || !d_dep.ptr) {
    return -21;
  }

  bool ok = (cudaMemcpy(d_proj.ptr, proj.data(), proj_bytes, cudaMemcpyHostToDevice) == cudaSuccess) &&
            (cudaMemcpy(d_off.ptr, tile_offsets.data(), off_bytes, cudaMemcpyHostToDevice) == cudaSuccess) &&
            (cudaMemcpy(d_idx.ptr, tile_indices.data(), idx_bytes, cudaMemcpyHostToDevice) == cudaSuccess);

  if (ok) {
    const int32_t tiles_x = (width + 15) / 16;
    dim3 blk(16, 16, 1);
    dim3 grd(uint32_t((width + 15) / 16), uint32_t((height + 15) / 16), 1);
    cu_jupiter_splat_render<<<grd, blk>>>(static_cast<const CuJupiterProjSurfel *>(d_proj.ptr),
                                          static_cast<const int32_t *>(d_off.ptr),
                                          static_cast<const int32_t *>(d_idx.ptr),
                                          width,
                                          height,
                                          tiles_x,
                                          out_depth ? 1 : 0,
                                          static_cast<float *>(d_rgb.ptr),
                                          static_cast<float *>(d_dep.ptr));
    ok = (cudaGetLastError() == cudaSuccess && cudaDeviceSynchronize() == cudaSuccess &&
          cudaMemcpy(out_rgb, d_rgb.ptr, rgb_bytes, cudaMemcpyDeviceToHost) == cudaSuccess);
    if (ok && out_depth) {
      ok = (cudaMemcpy(out_depth, d_dep.ptr, total_pix * sizeof(float), cudaMemcpyDeviceToHost) == cudaSuccess);
    }
  }

  return ok ? ANGELO_GPUSIM_BACKEND_CUDA : -23;
}

}  // extern "C"

#endif /* ANGELO_GPUSIM_HAS_CUDA */
